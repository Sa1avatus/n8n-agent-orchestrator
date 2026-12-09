// The fake DOM the Tasks-panel tests drive: the panel script loaded with new Function against
// a document stub, the shell and panel container, and the run-view parts a refresh must not
// redraw. Shared by tests/run_task_list.test.js and tests/board_task_list.test.js so neither file
// carries its own copy of the harness.
// Run: node --test tests/run_task_list.test.js tests/board_task_list.test.js
"use strict";
const fs = require("node:fs");
const path = require("node:path");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const PANEL_SOURCE = fs.readFileSync(path.join(SRC, "board_task_list.js"), "utf8");
const EN = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_en.json"), "utf8"));

// Sentinels for the run-view parts the panel refresh must never redraw (dashboard.html:1058,
// 1059): the timeline lanes and the ledger rows keep this markup if the panel only repaints
// the popover itself.
const TIMELINE_MARKUP = '<span class="lab">Input</span><div class="lane"><span class="span in"></span></div>';
const LEDGER_MARKUP = '<div class="row">ledger row one</div><div class="row">ledger row two</div>';

// The containers the panel markup defines (T021 split paint in board_task_list.js): paint can
// rewrite the header alone and leave the rows node untouched, so the tests can assert the rows
// node identity through a counter-only update.
const PANEL_CONTAINERS = new Set(["tl-header", "tl-rows"]);

// [start, end) of the body of `<div class="cls">...</div>` / `<ul class="cls">...</ul>` inside
// html, tracked by tag depth so the nested progress-bar div does not cut the header block short.
// Every step advances pos or returns, so the loop cannot spin. Returns null when the container
// is not in the markup.
function containerBlock(html, cls) {
  const open = new RegExp(`<(div|ul) class="${cls}"`).exec(html);
  if (!open) return null;
  const tag = open[1];
  const openClose = html.indexOf(">", open.index);
  if (openClose < 0) return null;
  let pos = open.index;
  let depth = 0;
  while (pos < html.length) {
    const nested = html.indexOf(`<${tag}`, pos + 1);
    const close = html.indexOf(`</${tag}>`, pos + 1);
    if (close < 0) return null;
    if (nested >= 0 && nested < close) {
      depth += 1;
      pos = nested;
      continue;
    }
    if (depth === 0) return { tag, start: openClose + 1, end: close };
    depth -= 1;
    pos = close;
  }
  return null;
}

// One fake DOM node: closest() walks the parent chain for the class selectors the panel
// script uses, focus() counts the calls, setHTML/scrollIntoView record how often the panel
// touched the node, and setAttribute/getAttribute hold the aria state.
class FakeElement {
  constructor(tag, attrs = {}) {
    this.tag = tag;
    this.className = attrs.class || "";
    this.id = attrs.id || "";
    this.attrs = { ...attrs };
    this.hidden = Boolean(attrs.hidden);
    this.textContent = "";
    this.innerHTML = "";
    this.parent = null;
    this.focused = 0;
    this.value = attrs.value != null ? attrs.value : "";
    this._scrollTop = 0;
    this.scrolls = 0;
    this.setHtmlCalls = 0;
  }
  // The innerHTML setter clears the cache of emulated child containers: assigning innerHTML
  // replaces the child nodes like the browser does, so a full panel repaint yields fresh nodes
  // and resets the scroll offset of the replaced container, as in a real browser (T037).
  get innerHTML() { return this._innerHTML; }
  set innerHTML(value) { this._innerHTML = value; this._kidCache = null; this._scrollTop = 0; }
  // a hidden node has no box, so a browser ignores a scroll offset written to it
  get scrollTop() { return this._scrollTop; }
  set scrollTop(value) { if (!this.hidden) this._scrollTop = value; }
  setAttribute(name, value) {
    this.attrs[name] = String(value);
  }
  getAttribute(name) {
    return name in this.attrs ? this.attrs[name] : null;
  }
  focus() {
    this.focused += 1;
  }
  scrollIntoView() {
    this.scrolls += 1;
  }
  closest(selector) {
    let node = this;
    while (node) {
      if (selector.startsWith("#") ? node.id === selector.slice(1)
        : node.className.split(/\s+/).includes(selector.slice(1))) return node;
      node = node.parent;
    }
    return null;
  }
  // Only the panel containers are selectable: the first query materialises the containers
  // present in the inner markup string as child nodes, and those nodes persist until
  // innerHTML is reassigned. A header-only paint never touches the panel string, so the
  // rows node captured before a counter-only update is still what the next query finds.
  querySelector(selector) {
    const cls = String(selector).startsWith(".") ? selector.slice(1) : "";
    if (!PANEL_CONTAINERS.has(cls)) return null;
    if (!this._kidCache) {
      this._kidCache = {};
      for (const containerCls of PANEL_CONTAINERS) {
        const block = containerBlock(this._innerHTML, containerCls);
        if (!block) continue;
        const kid = new FakeElement(block.tag, { class: containerCls });
        kid._innerHTML = this._innerHTML.slice(block.start, block.end);
        kid.parent = this;
        this._kidCache[containerCls] = kid;
      }
    }
    return this._kidCache[cls] || null;
  }
  // classList mirrors className so paint's collapsed toggle keeps working and
  // closest() still sees the classes a fold click added.
  get classList() {
    const self = this;
    const has = (cls) => self.className.split(/\s+/).includes(cls);
    const set = (cls, on) => {
      self.className = on ? (has(cls) ? self.className : (self.className + " " + cls).trim())
        : self.className.split(/\s+/).filter((c) => c !== cls).join(" ");
    };
    return {
      add: (cls) => set(cls, true),
      remove: (cls) => set(cls, false),
      toggle: (cls, on) => set(cls, on === undefined ? !has(cls) : Boolean(on)),
      contains: has,
    };
  }
}

// One panel instance with the dashboard's helpers. taskAnswer is a single payload or an array
// served one payload per task-list fetch (the live-update tests feed the next payload as the
// run grows); the default is a ready payload of two tasks, one done. failWith makes the fetch
// throw. opts.pending lists run ids whose task-list fetch stays in flight until release()
// hands it a payload (the cross-run switch tests); opts.echoRun makes every other fetch answer
// with a payload tagged with the run the URL asked for; opts.flagOff answers the features route
// with the run_task_list_panel flag disabled. The timeline, ledger and search
// elements mirror the run view (dashboard.html:1058, 1059, 888) so the refresh tests can
// assert the panel never redraws them.
function panelEnv(taskAnswer = null, failWith = null, opts = {}) {
  const saved = {
    document: globalThis.document, window: globalThis.window, Element: globalThis.Element,
    getJSON: globalThis.getJSON, esc: globalThis.esc, setHTML: globalThis.setHTML,
    oneLine: globalThis.oneLine, L: globalThis.L, S: globalThis.S, isActive: globalThis.isActive,
    setTimeout: globalThis.setTimeout, clearTimeout: globalThis.clearTimeout,
  };
  // Mirrors dashboard.html:1162-1163: the floating shell holds only the panel container, since
  // the run header lost its Tasks trigger (T017) and nothing else sits in the shell.
  const shell = new FakeElement("div", { class: "run-task-list-shell" });
  // Mirrors dashboard.html:1163: the hidden panel the render cycle fills.
  const panel = new FakeElement("div", {
    id: "run-task-list", class: "run-task-list-panel", role: "dialog",
    "aria-label": "Run task list", hidden: true,
  });
  panel.parent = shell;
  // The run-view parts a task refresh must leave alone: the timeline lanes and the ledger
  // rows (renderOverview/renderLedger, dashboard.html:1181, 1263) and the search input
  // (dashboard.html:972). Their scroll positions start mid-page like a real reader left them.
  const timeline = new FakeElement("div", { id: "run-timeline", class: "overview" });
  timeline.innerHTML = TIMELINE_MARKUP;
  timeline.scrollTop = 30;
  const ledger = new FakeElement("div", { id: "run-ledger", class: "ledger" });
  ledger.innerHTML = LEDGER_MARKUP;
  ledger.scrollTop = 240;
  const search = new FakeElement("input", { id: "o-q", type: "search" });
  const listeners = { click: [], keydown: [], input: [], pointerdown: [] };
  const document = {
    activeElement: null,
    getElementById: (id) => {
      if (id === "run-task-list") return panel;
      if (id === "run-timeline") return timeline;
      if (id === "run-ledger") return ledger;
      if (id === "o-q") return search;
      return null;
    },
    // Only the shell is a selectable container: the header trigger and its counter are gone, so
    // a query for ".tasks" finds no node, exactly as the live run view does after T017.
    querySelector: (selector) => (selector === ".run-task-list-shell" ? shell : null),
    addEventListener: (type, fn) => { (listeners[type] ||= []).push(fn); },
  };
  globalThis.document = document;
  globalThis.window = { addEventListener: () => {} };
  globalThis.Element = FakeElement;
  globalThis.esc = (v) => String(v ?? "")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll("\"", "&quot;").replaceAll("'", "&#39;");
  globalThis.setHTML = (el, html) => {
    el.setHtmlCalls += 1;
    el.innerHTML = html;
    // When an emulated split-paint container (the T021 header) is rewritten, splice its new
    // markup into the parent panel string so panel.innerHTML mirrors what the browser would
    // render; the rows container block is left untouched and keeps its node.
    const parent = el.parent;
    const cls = String(el.className).split(/\s+/).find((c) => PANEL_CONTAINERS.has(c));
    if (parent && cls) {
      const block = containerBlock(parent._innerHTML, cls);
      if (block) {
        parent._innerHTML = parent._innerHTML.slice(0, block.start) + html + parent._innerHTML.slice(block.end);
      }
    }
  };
  globalThis.oneLine = (s, maxChars) => String(s ?? "").replace(/\s+/g, " ").trim().slice(0, maxChars || 200);
  globalThis.L = (key, fallback) => EN[key] || fallback;
  globalThis.S = { sel: "run-1", run: { run_id: "run-1", session_id: "sess-1" }, next: 7 };
  globalThis.isActive = (run) => Boolean(run && run.run_id);
  // The loading and error states schedule the bounded 3 s retry timer (POLL_SECONDS in
  // board_task_list.js). In the fake DOM the long timer is only counted, never fired: a live
  // timer would keep the --test process alive until MAX_POLLS is exhausted; a test that wants to
  // see a pending timer act calls firePendingPolls. The poll bound itself is checked server-side
  // in tests/test_task_list_adapters.py.
  const realSetTimeout = globalThis.setTimeout;
  const realClearTimeout = globalThis.clearTimeout;
  let pollsScheduled = 0;
  // The handle of a counted poll is kept so a test can fire the pending callback and prove a
  // timer closePanel cleared really is gone (T024 criterion 4): counting alone cannot tell a
  // cleared timer from one that was never cleared.
  const pendingPolls = new Map(); // handle -> the retry callback still scheduled
  let pollHandle = 0;
  globalThis.setTimeout = (fn, ms) => {
    if (Number(ms) >= 1000) {
      pollsScheduled += 1;
      pollHandle += 1;
      pendingPolls.set(pollHandle, fn);
      return pollHandle;
    }
    return realSetTimeout(fn, ms);
  };
  globalThis.clearTimeout = (handle) => {
    pendingPolls.delete(handle);
    if (handle && typeof handle === "object") realClearTimeout(handle);
  };
  let taskFetches = 0;
  const fetchRunIds = [];
  const inFlight = new Map(); // runId -> resolver of a task-list fetch held open by opts.pending
  globalThis.getJSON = async (url) => {
    if (String(url).startsWith("/api/board/features")) {
      const enabled = opts.flagOff ? false : true;
      return { features_json: JSON.stringify({ run_task_list_panel: { enabled } }), feature_defaults: {} };
    }
    if (failWith) throw new Error(failWith);
    taskFetches += 1;
    const asked = String(url).match(/\/runs\/([^?]+)\/task-list/);
    const askedRun = asked ? decodeURIComponent(asked[1]) : "";
    fetchRunIds.push(askedRun);
    if (opts.pending && opts.pending.includes(askedRun)) {
      return new Promise((resolve) => { inFlight.set(askedRun, resolve); });
    }
    if (opts.echoRun) {
      // A correct server tags the payload with the run the request asked for.
      return {
        run_id: askedRun,
        session_id: (opts.sessions || {})[askedRun] || "sess-1",
        state: "ready",
        tasks: [{ title: "task-of-" + askedRun, status: "completed" }],
        completed_count: 1, total_count: 1,
      };
    }
    if (Array.isArray(taskAnswer)) {
      // Serve the next payload per fetch; the last one sticks once the queue is drained.
      if (taskAnswer.length > 1) return taskAnswer.shift();
      return taskAnswer[0];
    }
    return taskAnswer || {
      run_id: "run-1", session_id: "sess-1", state: "ready",
      tasks: [{ title: "Draft", status: "completed" }, { title: "Review", status: "in_progress" }],
      completed_count: 1, total_count: 2,
    };
  };
  return {
    shell, panel, document, timeline, ledger, search, window, S: globalThis.S,
    taskFetches: () => taskFetches,
    pollsScheduled: () => pollsScheduled,
    pendingPolls: () => pendingPolls.size,
    // Fire every retry timer the panel still holds and settle the fetches it makes: taskFetches
    // and pendingPolls then report what a timer left behind after the panel closed really does.
    firePendingPolls: async () => {
      for (const fn of [...pendingPolls.values()]) fn();
      pendingPolls.clear();
      await new Promise((resolve) => realSetTimeout(resolve, 0));
      await new Promise((resolve) => realSetTimeout(resolve, 0));
    },
    fetchRunIds: () => fetchRunIds.slice(),
    release: (runId, payload) => {
      const resolve = inFlight.get(runId);
      if (resolve) {
        inFlight.delete(runId);
        resolve(payload);
      }
    },
    // click() hands every listener one event whose preventDefault/stopPropagation calls are
    // counted: a panel close that swallows a run-view control's click (Stop, a row toggle,
    // an export link) fails the T036 tests below.
    click: (target) => {
      const event = {
        target,
        preventDefaultCalls: 0,
        stopPropagationCalls: 0,
        preventDefault: () => { event.preventDefaultCalls += 1; },
        stopPropagation: () => { event.stopPropagationCalls += 1; },
      };
      for (const fn of listeners.click) fn(event);
      return event;
    },
    keydown: (key) => { for (const fn of listeners.keydown) fn({ key }); },
    scroll: (target) => { for (const fn of listeners.scroll || []) fn({ target }); },
    // a press or a focus on a node: the panel turns opaque while the operator works inside it
    press: (target) => { for (const fn of listeners.pointerdown || []) fn({ target, button: 2 }); },
    shell,
    // A typing pass in the search box dispatches the input event the run view's oninput uses
    // (dashboard.html:895); the panel script never registers an input listener.
    input: (target) => { for (const fn of listeners.input) fn({ target }); },
    // open() is async: the flag fetch and the payload paint settle one microtask later.
    settle: () => new Promise((resolve) => setTimeout(resolve, 0)),
    restore: () => {
      for (const key of Object.keys(saved)) {
        if (saved[key] === undefined) delete globalThis[key];
        else globalThis[key] = saved[key];
      }
    },
  };
}

function loadPanel() {
  new Function(PANEL_SOURCE)();
}

// The run header has no trigger of the panel (T017), so the tests surface it the way the
// dashboard does: one render cycle goes through syncAfterRender, which auto-shows the panel of
// the selected run behind the reopen gate.
async function autoShowPanel(env) {
  env.window.RunTaskListPanel.syncAfterRender();
  await env.settle();
}

module.exports = {
  FakeElement, panelEnv, loadPanel, autoShowPanel,
  TIMELINE_MARKUP, LEDGER_MARKUP, PANEL_SOURCE,
};
