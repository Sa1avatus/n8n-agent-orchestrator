"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const path = require("node:path");
const fs = require("node:fs");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
require(path.join(__dirname, "i18n_stub.js"));
const MODULES = ["board_view_kanban.js", "board_dnd.js", "board_actions.js", "board_logic.js"];
// Every freshKanban() call reloads the module, so each instance keeps its own
// detail timer; teardown must stop the timer of every instance, not just the last.
const KANBAN_INSTANCES = [];

// --- a tiny DOM node: attributes, dataset, classes, listeners, children ---

function attrValue(node, name) {
  if (name.startsWith("data-")) {
    const key = name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
    if (node.dataset && node.dataset[key] !== undefined) return node.dataset[key];
    if (node.attrs && node.attrs[name] !== undefined) return node.attrs[name];
    return undefined;
  }
  if (node.attrs && node.attrs[name] !== undefined) return node.attrs[name];
  if (node.dataset && node.dataset[name] !== undefined) return node.dataset[name];
  return undefined;
}

// Matches one simple selector against a node: a tag, then any number of
// .class and [attr] / [attr="value"] segments (the board views only use
// that subset).
function matchSel(node, sel) {
  const s = String(sel).trim();
  let rest = s;
  const tagM = rest.match(/^[a-z][a-z0-9-]*/i);
  const tag = tagM ? tagM[0] : null;
  if (tag) rest = rest.slice(tag.length);
  const segs = [];
  const re = /^(\.[A-Za-z0-9_-]+|\[([A-Za-z0-9_-]+)(?:="([^"]*)")?\])/y;
  let m;
  while ((m = re.exec(rest)) !== null) {
    if (m[1].startsWith(".")) segs.push({ type: "class", value: m[1].slice(1) });
    else segs.push({ type: "attr", name: m[2], value: m[3] !== undefined ? m[3] : null });
  }
  if (tag && node.tag !== tag) return false;
  for (const seg of segs) {
    if (seg.type === "class") {
      if (!node.classes || !node.classes.has(seg.value)) return false;
    } else if (attrValue(node, seg.name) !== seg.value) return false;
  }
  return true;
}

// Real-DOM tree semantics: appending a node that already has a parent moves
// it out of the old parent (the kanban view moves action nodes into
// .card-details with details.append(node)).
function moveInto(parent, child) {
  const from = child.parentNode;
  if (from) {
    const at = from.children.indexOf(child);
    if (at >= 0) from.children.splice(at, 1);
  }
  child.parentNode = parent;
  parent.children.push(child);
}

function makeNode(tag) {
  const node = {
    tag,
    children: [],
    parentNode: null,
    attrs: {},
    dataset: {},
    classes: new Set(),
    listeners: {},
    textContent: "",
    classList: {
      add: (c) => node.classes.add(c),
      remove: (c) => node.classes.delete(c),
      toggle: (c, force) => {
        const on = force === undefined ? !node.classes.has(c) : !!force;
        if (on) node.classes.add(c);
        else node.classes.delete(c);
        return on;
      },
      contains: (c) => node.classes.has(c),
    },
    get className() {
      return [...node.classes].join(" ");
    },
    set className(value) {
      node.classes = new Set(String(value).split(" ").filter(Boolean));
    },
    setAttribute(k, v) {
      node.attrs[k] = String(v);
      if (k.startsWith("data-")) {
        const key = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
        node.dataset[key] = String(v);
      }
    },
    getAttribute: (k) => (k in node.attrs ? node.attrs[k] : null),
    append: (...nodes) => { for (const n of nodes) moveInto(node, n); },
    appendChild: (child) => moveInto(node, child),
    replaceChildren: (...nodes) => {
      for (const c of node.children) c.parentNode = null;
      node.children = nodes;
      for (const n of nodes) n.parentNode = node;
    },
    // The card toggle guard asks the event target for closest("button, a, ...");
    // matchSel understands one selector at a time, so the list is split here.
    closest(sel) {
      let cur = node;
      while (cur) {
        for (const one of String(sel).split(",")) {
          if (matchSel(cur, one.trim())) return cur;
        }
        cur = cur.parentNode;
      }
      return null;
    },
    addEventListener(type, fn) {
      (node.listeners[type] = node.listeners[type] || []).push(fn);
    },
    dispatch(type, extra) {
      const event = {
        stopped: false,
        preventDefault() {},
        stopPropagation() { event.stopped = true; },
        ...(extra || {}),
      };
      for (const fn of node.listeners[type] || []) fn(event);
      return event;
    },
    querySelector(sel) {
      const out = [];
      (function walk(n) {
        if (matchSel(n, sel)) out.push(n);
        for (const c of n.children) walk(c);
      })(node);
      return out[0] || null;
    },
    querySelectorAll(sel) {
      const out = [];
      (function walk(n) {
        if (matchSel(n, sel)) out.push(n);
        for (const c of n.children) walk(c);
      })(node);
      return out;
    },
  };
  return node;
}

function makeEl(counter) {
  return (tag, attrs, children) => {
    counter.calls += 1;
    const node = makeNode(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") {
        for (const c of String(value).split(" ")) if (c) node.classes.add(c);
      } else if (key === "text") {
        node.textContent = String(value);
      } else {
        node.setAttribute(key, value === true ? "" : value);
      }
    }
    for (const child of [].concat(children || [])) if (child) node.children.push(child);
    return node;
  };
}

function walk(node, pred, out = []) {
  if (pred(node)) out.push(node);
  for (const child of node.children) walk(child, pred, out);
  return out;
}

function byClass(node, cls) {
  return walk(node, (n) => n.classes && n.classes.has(cls));
}

// The queued column and the document event bus the kanban view re-renders
// through.  reset() clears both so each test starts from a clean view.
let boardviewBody = null;
let docListeners = {};

function resetDom() {
  boardviewBody = null;
  docListeners = {};
  globalThis.document = {
    createElement: (tag) => makeNode(tag),
    getElementById: (id) => (id === "boardviewbody" ? boardviewBody : null),
    querySelectorAll: () => [],
    addEventListener: (type, fn) => {
      (docListeners[type] = docListeners[type] || []).push(fn);
    },
    dispatchEvent: (event) => {
      for (const fn of docListeners[event.type] || []) fn(event);
    },
  };
  class CustomEvent {
    constructor(type, init = {}) {
      this.type = type;
      Object.assign(this, init);
    }
  }
  globalThis.CustomEvent = CustomEvent;
}

function registerBody(body) {
  boardviewBody = body;
}

function freshKanban() {
  for (const name of MODULES) delete require.cache[require.resolve(path.join(SRC, name))];
  globalThis.BoardLogic = require(path.join(SRC, "board_logic.js"));
  const views = require(path.join(SRC, "board_view_kanban.js"));
  KANBAN_INSTANCES.push(views);
  return views;
}

function ctxFor(overrides) {
  const counter = { calls: 0 };
  return {
    counter,
    ctx: Object.assign({
      data: { missions: [], projects: [] },
      missions: [],
      projects: [],
      project: null,
      query: "",
      el: makeEl(counter),
      card: null,
      tr: (key) => key,
    }, overrides),
  };
}

function stubFetch(handler) {
  const calls = [];
  globalThis.fetch = async (url, opts = {}) => {
    calls.push({ url, method: opts.method || "GET", body: opts.body });
    const r = handler(url, opts);
    return { ok: r.status < 400, status: r.status, json: async () => r.body };
  };
  return calls;
}

function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

const MISSIONS = [
  {
    mission_id: "r1", name: "Running one", state_group: "running",
    project: { key: "p1", name: "Proj One" }, tasks: [{ id: "T1", status: "accepted" }, { id: "T2", status: "running" }],
  },
  {
    mission_id: "q1", name: "Queued one", state_group: "queued",
    project: { key: "p1", name: "Proj One" }, tasks: [],
  },
  {
    mission_id: "q2", name: "Queued two", state_group: "queued",
    project: null, tasks: [],
  },
  {
    mission_id: "o1", name: "Done one", state_group: "completed",
    project: { key: "p2", name: "Proj Two" }, tasks: [{ id: "T9", status: "accepted_retry" }],
  },
  {
    mission_id: "b1", name: "Broken one", state_group: "not_completed",
    project: { key: "p2", name: "Proj Two" }, tasks: [],
  },
  {
    mission_id: "d1", name: "Off one", state_group: "disabled",
    project: { key: "p2", name: "Proj Two" }, tasks: [],
  },
];

// The queue load: /api/board/missions (empty) + /api/board/queue (order and
// version).
const QUEUE_VERSION = 7;
function queueHandler(url) {
  if (url === "/api/board/missions?brief=1") return { status: 200, body: { missions: [] } };
  if (url === "/api/board/queue") return {
    status: 200,
    body: {
      missions: [],
      queue: [
        { mission_id: "q1", enabled: true, position: 0 },
        { mission_id: "q2", enabled: true, position: 1 },
      ],
      groups: { running: [], queued: ["q1", "q2"] },
      version: QUEUE_VERSION,
    },
  };
  return { status: 200, body: {} };
}

// A queue that actually reorders on a POST move: the queued column must be
// rebuilt from the fresh order, not from the order it was drawn with.
function movableQueueHandler(initial) {
  let order = initial.slice();
  return (url, opts) => {
    if (opts && opts.method === "POST" && url === "/api/board/queue/move") {
      const body = JSON.parse(opts.body);
      const rest = order.filter((id) => id !== body.mission_id);
      order = rest.slice();
      order.splice(body.to_position, 0, body.mission_id);
      return { status: 200, body: { ok: true } };
    }
    if (url === "/api/board/queue") return {
      status: 200,
      body: {
        missions: [],
        queue: order.map((id, i) => ({ mission_id: id, enabled: true, position: i })),
        groups: { running: [], queued: order.slice() },
        version: QUEUE_VERSION,
      },
    };
    if (url === "/api/board/missions?brief=1") return { status: 200, body: { missions: [] } };
    return { status: 200, body: {} };
  };
}

function renderWith(views, overrides) {
  const { ctx, counter } = ctxFor(overrides);
  const body = makeNode("div");
  registerBody(body);
  views.render(body, ctx);
  return { body, ctx, counter };
}

test("render draws six state columns in order with their cards", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  const cols = byClass(body, "kcol");
  assert.deepEqual(cols.map((c) => c.dataset.col), ["run", "q", "stp", "ok", "bad", "off"]);
  assert.deepEqual(byClass(cols[1], "kcard").map((c) => c.dataset.id), ["q1", "q2"]);
  assert.deepEqual(byClass(cols[3], "kcard").map((c) => c.dataset.id), ["o1"]);
  assert.deepEqual(byClass(cols[5], "kcard").map((c) => c.dataset.id), ["d1"], "disabled missions have their column");
});

test("a stopped mission is in the Stopped column, not in Not completed", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const stopped = { mission_id: "s1", name: "s1", state_group: "stopped", tasks: [] };
  const { body } = renderWith(views, { data: {}, missions: [stopped] });
  const column = (key) => byClass(body, "kcol").find((c) => c.dataset.col === key);
  assert.deepEqual(byClass(column("stp"), "kcard").map((c) => c.dataset.id), ["s1"]);
  assert.equal(byClass(column("bad"), "kcard").length, 0);
});

test("the completed column lists the newest finished mission first", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const done = (id, last_at) => ({ mission_id: id, name: id, state_group: "completed", last_at, tasks: [] });
  const missions = [done("old", "2026-11-01T10:00:00"), done("new", "2026-11-10T10:00:00"), done("mid", "2026-11-05T10:00:00")];
  const { body } = renderWith(views, { data: {}, missions });
  const column = byClass(body, "kcol").find((c) => c.dataset.col === "ok");
  assert.deepEqual(byClass(column, "kcard").map((c) => c.dataset.id), ["new", "mid", "old"]);
});

test("each card carries its project chip and mission data attributes", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  const card = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  assert.equal(card.dataset.project, "p1");
  assert.equal(card.dataset.missionId, "q1");
  assert.equal(card.dataset.group, "queued");
  assert.equal(card.dataset.position, "0");
  assert.equal(card.dataset.search, "queued one q1");
  assert.equal(byClass(card, "kchip")[0].textContent, "Proj One");
  const noProject = byClass(body, "kcard").find((c) => c.dataset.id === "q2");
  assert.equal(byClass(noProject, "kchip").length, 0);
});

test("the figure chips come from the translator", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const tr = (key, params) => (params ? key + ":" + JSON.stringify(params) : key);
  const { body } = renderWith(views, { data: {}, missions: MISSIONS, tr });
  const running = byClass(body, "kcard").find((c) => c.dataset.id === "r1");
  // A running card has no detail cache yet: its first render paints the live-count
  // placeholder "…" and the translator chip only appears after the detail fetch.
  assert.equal(byClass(running, "ch")[0].textContent, "…", "running card shows the live placeholder");
  const completed = byClass(body, "kcard").find((c) => c.dataset.id === "o1");
  assert.equal(byClass(completed, "ch")[0].textContent, 'of:{"a":1,"b":1}', "completed card shows done of total");
  const queued = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  assert.equal(byClass(queued, "ch")[0].textContent, 'of:{"a":0,"b":0}', "queued card shows zero of zero");
  assert.equal(byClass(running, "mono")[0].textContent, "r1");
  const heads = byClass(body, "kcol").map((c) => byClass(c, "mono")[0].textContent);
  assert.deepEqual(heads, ["1", "2", "0", "1", "1", "1"]);
});

test("the queued column header carries the new-mission button, labelled from t()", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  const btn = byClass(body, "qnew")[0];
  assert.ok(btn, "the button is present in the queued column");
  assert.equal(btn.textContent, "kan.new", "the label is the t() key");
});

test("clicking the new-mission button calls toggleNewMission exactly once", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const actions = require(path.join(SRC, "board_actions.js"));
  const realToggle = actions.toggleNewMission;
  let toggleCalls = 0;
  actions.toggleNewMission = () => { toggleCalls += 1; };
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  const btn = byClass(body, "qnew")[0];
  btn.dispatch("click");
  assert.equal(toggleCalls, 1, "one click toggles once");
  actions.toggleNewMission = realToggle;
});

test("a failed queue load shows board.load_failed in the queued column", async () => {
  resetDom();
  stubFetch(() => ({ status: 503, body: { error: "down" } }));
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  await flush();
  const col = body.querySelector('[data-col="q"]');
  const notes = byClass(col, "bv-note");
  assert.equal(notes.length, 1, "the queued column shows the failure note");
  assert.equal(notes[0].textContent, "board.load_failed");
});

test("a move re-renders the queued column from the fresh order without waiting 15 s", async () => {
  resetDom();
  const calls = stubFetch(movableQueueHandler(["q1", "q2"]));
  const views = freshKanban();
  const { body, counter } = renderWith(views, { data: {}, missions: MISSIONS });
  await flush();
  const before = counter.calls;
  const first = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  byClass(first, "qmove-down")[0].dispatch("click");
  await flush();
  const post = calls.find((c) => c.method === "POST");
  assert.equal(post.url, "/api/board/queue/move");
  assert.deepEqual(JSON.parse(post.body), { mission_id: "q1", to_position: 1, expected_version: QUEUE_VERSION });
  const col = body.querySelector('[data-col="q"]');
  const order = byClass(col, "kcard").map((c) => c.dataset.id);
  assert.deepEqual(order, ["q2", "q1"], "the queued column was re-rendered from the new queue order");
  assert.ok(counter.calls > before, "new cards were built on the re-render");
});

test("drag and up/down on queued cards send the same move request as the queue", async () => {
  resetDom();
  const calls = stubFetch((url, opts) => {
    if (opts && opts.method === "POST") return { status: 200, body: { ok: true } };
    return queueHandler(url);
  });
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  await flush();
  const first = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  const second = byClass(body, "kcard").find((c) => c.dataset.id === "q2");
  assert.equal(first.dataset.dndReady, "1");
  assert.equal(first.getAttribute("draggable"), "true");
  byClass(first, "qmove-down")[0].dispatch("click");
  await flush();
  const post = calls.find((c) => c.method === "POST");
  assert.equal(post.url, "/api/board/queue/move");
  assert.deepEqual(JSON.parse(post.body), { mission_id: "q1", to_position: 1, expected_version: QUEUE_VERSION });
  assert.ok(second.dataset.dndReady === "1");
});

test("queued cards are controlled only after the queue data loads", async () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  const first = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  assert.equal(first.dataset.dndReady, undefined, "nothing is attached before the data arrives");
  await flush();
  assert.equal(first.dataset.dndReady, "1");
  assert.equal(byClass(first, "qmove").length, 1);
});

test("a render that lands while the queue loads gets the controls too", async () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  renderWith(views, { data: {}, missions: MISSIONS });
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  await flush();
  const first = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  assert.equal(first.dataset.dndReady, "1");
  assert.equal(first.getAttribute("draggable"), "true");
});

test("a failed queue load leaves the columns rendered without controls", async () => {
  resetDom();
  stubFetch(() => ({ status: 503, body: { error: "down" } }));
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  await flush();
  assert.equal(byClass(body, "kcol").length, 6);
  assert.equal(byClass(body, "qmove").length, 0);
});

test("empty board still shows the six columns with zero counts", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: [] });
  const cols = byClass(body, "kcol");
  assert.equal(cols.length, 6);
  assert.equal(byClass(body, "kcard").length, 0);
  assert.deepEqual(cols.map((c) => byClass(c, "mono")[0].textContent), ["0", "0", "0", "0", "0", "0"]);
});

test("missing data shows the offline note", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body } = renderWith(views, { data: null, missions: [] });
  const notes = byClass(body, "bv-note");
  assert.equal(notes.length, 1);
  assert.equal(notes[0].textContent, "board.offline");
  assert.equal(byClass(body, "kcol").length, 0);
});

test("hostile mission and project names are shown as text, never as markup", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const hostile = '<img src=x onerror="alert(1)"><b>x</b>';
  const { body } = renderWith(views, {
    data: {},
    missions: [{ mission_id: "h1", name: hostile, state_group: "queued", project: { key: "h", name: hostile }, tasks: [] }],
  });
  const title = walk(body, (n) => n.tag === "b" && n.textContent === hostile);
  assert.equal(title.length, 1);
  assert.equal(title[0].children.length, 0);
  assert.equal(walk(body, (n) => n.tag === "img").length, 0);
  assert.equal(walk(body, (n) => n.tag === "b" && n.textContent === "x").length, 0);
  const chip = byClass(body, "kchip")[0];
  assert.equal(chip.textContent, hostile);
  assert.equal(chip.children.length, 0);
});

test("clicking a card selects it without redrawing", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body, counter } = renderWith(views, { data: {}, missions: MISSIONS });
  const card = byClass(body, "kcard")[0];
  const before = counter.calls;
  const childrenBefore = body.children.slice();
  assert.equal(views.select(card), "r1");
  assert.equal(counter.calls, before, "no element was created, so nothing was redrawn");
  assert.deepEqual(body.children, childrenBefore);
});

test("double-clicking a card opens the runs dashboard filtered by the mission, with a back target", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  globalThis.location = { hash: "#board/view/kan" };
  views.open("q1");
  assert.equal(globalThis.location.href, "/#mission=q1&from=board%2Fview%2Fkan");
  delete globalThis.location;
});

test("dropping a not-completed card on the queued column puts the mission back in the queue", async () => {
  resetDom();
  let order = ["q1", "q2"];
  const calls = stubFetch((url, opts) => {
    if (opts && opts.method === "POST" && url === "/api/board/queue/add") {
      order = order.concat(JSON.parse(opts.body).mission_id);
      return { status: 200, body: { ok: true } };
    }
    if (opts && opts.method === "POST") return { status: 200, body: { ok: true } };
    if (url === "/api/board/queue") return {
      status: 200,
      body: {
        missions: [],
        queue: order.map((id, i) => ({ mission_id: id, enabled: true, retry_failed: false, position: i })),
        groups: {
          running: [],
          queued: order.includes("b1") ? ["q1", "q2", "b1"] : ["q1", "q2"],
          not_completed: order.includes("b1") ? [] : ["b1"],
        },
        version: QUEUE_VERSION,
      },
    };
    return { status: 200, body: { missions: [] } };
  });
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  await flush();
  const broken = byClass(body, "kcard").find((c) => c.dataset.id === "b1");
  assert.equal(broken.getAttribute("draggable"), "true");
  const data = { getData: () => "b1", setData() {} };
  broken.dispatch("dragstart", { dataTransfer: data });
  body.querySelector('[data-col="q"]').dispatch("drop", { dataTransfer: data });
  await flush();
  const posts = calls.filter((c) => c.method === "POST");
  assert.equal(posts[0].url, "/api/board/queue/add");
  assert.deepEqual(JSON.parse(posts[0].body), {
    mission_id: "b1", enabled: true, retry_failed: true, expected_version: QUEUE_VERSION,
  });
  assert.equal(posts[1].url, "/api/board/queue/move");
  assert.equal(JSON.parse(posts[1].body).to_position, 2);
  const queued = byClass(body.querySelector('[data-col="q"]'), "kcard").map((c) => c.dataset.id);
  assert.ok(queued.includes("b1"), "the card moved into the Queued column at once");
  assert.ok(
    !byClass(body.querySelector('[data-col="bad"]'), "kcard").some((c) => c.dataset.id === "b1"),
    "and left the Not completed column",
  );
});

// --- Disabled column: a drop disables, a card moves at once ---

async function renderForDisable() {
  resetDom();
  const calls = stubFetch((url, opts) => {
    if (opts && opts.method === "POST") return { status: 200, body: { ok: true } };
    if (url === "/api/board/queue") return {
      status: 200,
      body: {
        missions: [],
        queue: ["q1", "q2"].map((id, i) => ({ mission_id: id, enabled: true, retry_failed: false, position: i })),
        groups: {
          running: ["r1"], queued: ["q1", "q2"], completed: ["o1"], not_completed: ["b1"],
          stopped: ["s1"], disabled: ["d1"],
        },
        version: QUEUE_VERSION,
      },
    };
    return { status: 200, body: { missions: [] } };
  });
  const views = freshKanban();
  globalThis.BoardKanban = views;
  const missions = MISSIONS.concat([{
    mission_id: "s1", name: "Stopped one", state_group: "stopped", project: null, tasks: [],
  }]);
  const { body } = renderWith(views, { data: {}, missions });
  await flush();
  return { body, calls, views };
}

function idsIn(body, key) {
  return byClass(body.querySelector('[data-col="' + key + '"]'), "kcard").map((c) => c.dataset.id);
}

for (const [id, from] of [["q1", "q"], ["b1", "bad"], ["s1", "stp"]]) {
  test("dropping a card of the " + from + " column on Disabled disables it and moves it at once", async () => {
    const { body, calls } = await renderForDisable();
    const data = { getData: () => id, setData() {} };
    const card = byClass(body, "kcard").find((c) => c.dataset.id === id);
    card.dispatch("dragstart", { dataTransfer: data });
    const over = { prevented: false };
    over.preventDefault = () => { over.prevented = true; };
    body.querySelector('[data-col="off"]').dispatch("dragover", over);
    assert.equal(over.prevented, true, "the Disabled column accepts the card");
    body.querySelector('[data-col="off"]').dispatch("drop", { dataTransfer: data });
    // no flush: the card is already in Disabled while the request is still in flight
    assert.ok(idsIn(body, "off").includes(id), "the card is in Disabled before the server answers");
    assert.ok(!idsIn(body, from).includes(id), "and left its column");
    await flush();
    const posts = calls.filter((c) => c.method === "POST");
    assert.equal(posts[0].url, "/api/board/missions/" + id + "/disable?confirm=true");
  });
}

test("a running card is not accepted by the Disabled column", async () => {
  const { body } = await renderForDisable();
  const data = { getData: () => "r1", setData() {} };
  const card = byClass(body, "kcard").find((c) => c.dataset.id === "r1");
  card.dispatch("dragstart", { dataTransfer: data });
  const over = { prevented: false };
  over.preventDefault = () => { over.prevented = true; };
  body.querySelector('[data-col="off"]').dispatch("dragover", over);
  assert.equal(over.prevented, false);
});

test("moveCardAtOnce moves the card, both counters and the group lists", async () => {
  const { body, views } = await renderForDisable();
  assert.equal(views.moveCardAtOnce("b1", "off"), true);
  assert.deepEqual(idsIn(body, "off"), ["b1", "d1"]);
  assert.equal(body.querySelector('[data-col="off"]').querySelector("h3 .mono").textContent, "2");
  assert.equal(body.querySelector('[data-col="bad"]').querySelector("h3 .mono").textContent, "0");
  const groups = require(path.join(SRC, "board_dnd.js")).DndState.data.groups;
  assert.deepEqual(groups.disabled, ["b1", "d1"]);
  assert.deepEqual(groups.not_completed, []);
  assert.equal(views.moveCardAtOnce("nope", "off"), false, "an unknown card changes nothing");
});

test("the Disable and Stop buttons move the card before the request is answered", async () => {
  const { body, calls } = await renderForDisable();
  const actions = require(path.join(SRC, "board_actions.js"));
  const pending = actions.doAction("disable", "q2");
  assert.ok(idsIn(body, "off").includes("q2"), "Disable: the card is already in Disabled");
  await pending;
  const stopping = actions.doAction("stop", "r1");
  assert.ok(idsIn(body, "stp").includes("r1"), "Stop: the card is already in Stopped");
  await stopping;
  const urls = calls.filter((c) => c.method === "POST").map((c) => c.url);
  assert.ok(urls.includes("/api/board/missions/q2/disable?confirm=true"));
  assert.ok(urls.includes("/api/board/missions/r1/stop?confirm=true"));
});

test("a queue move shows the new order before the server has answered", async () => {
  resetDom();
  stubFetch(queueHandler);
  const answered = globalThis.fetch;
  globalThis.fetch = (url, opts = {}) => (
    opts.method === "POST" ? new Promise(() => {}) : answered(url, opts) // the answer never comes
  );
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  await flush();
  const first = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  byClass(first, "qmove-down")[0].dispatch("click");
  await flush();
  assert.deepEqual(idsIn(body, "q"), ["q2", "q1"], "q1 moved down although the request is pending");
});

// ---------------------------------------------------------------------------
// Navigation of the top-level tabs of the dashboard shell: Runs, Missions,
// Providers, Guards, Control. The tab code is inline in dashboard.html (the
// same extraction as in dashboard_srcstate.test.js), so the harness runs the
// real blocks against the stub DOM of this file: clicks, direct hash values,
// reload restoring the pane, empty/error API fixtures, Back/Forward of
// location.hash.
// ---------------------------------------------------------------------------

const PAGE = fs.readFileSync(path.join(SRC, "dashboard.html"), "utf8");
const escLine = PAGE.match(/^const esc = .*$/m)[0];
const setHtmlLine = PAGE.match(/^function setHTML\(el, html\) \{.*$/m)[0];
const guardHelpers = PAGE.slice(PAGE.indexOf("let guardStrings = null;"), PAGE.indexOf('let TAB = "runs";'));
const hashChangeLine = 'window.addEventListener("hashchange", syncTab);';
const tabBlock = PAGE.slice(PAGE.indexOf('let TAB = "runs";'), PAGE.indexOf(hashChangeLine) + hashChangeLine.length);
const opsText = PAGE.slice(PAGE.indexOf("<!--ops-tab-->"), PAGE.indexOf("<!--/ops-tab-->"));
const opsBlock = opsText.slice(opsText.indexOf("(async function () {"), opsText.lastIndexOf("})();") + 4);

// board_control.js reads its model from globalThis, so the view module is required first
globalThis.BoardControlView = require(path.join(SRC, "board_control_view.js"));
require(path.join(SRC, "board_control.js"));

// guardT falls back to GUARD_TEXT.en before the inline fallbacks; the stub keeps
// that lookup safe and lets every text come from the fallback string in the page.
const GUARD_TEXT_STUB = { en: {} };

// Node has no global listener API, so the shell stubs it: the handlers the views
// register on globalThis (Control's pagehide, its hashchange forward) land in the
// registry of the shell that is running.
let shellListeners = null;
globalThis.addEventListener = (type, fn) => {
  if (shellListeners) (shellListeners[type] = shellListeners[type] || []).push(fn);
};
globalThis.removeEventListener = (type, fn) => {
  if (shellListeners) shellListeners[type] = (shellListeners[type] || []).filter((f) => f !== fn);
};

// A fresh shell page: the tab code runs exactly as in dashboard.html, the API
// fixtures come from the fetch stub, and location.hash fires hashchange like
// the browser. The await waits for the Control (ops) IIFE so its listeners are
// registered before the test touches the shell.
async function tabShell(opts = {}) {
  const root = makeNode("div");
  const mk = (tag, id) => {
    const node = makeNode(tag);
    node.id = id;
    root.appendChild(node);
    return node;
  };
  const main = mk("div", "main");
  const guardstrip = mk("div", "guardstrip");
  mk("nav", "viewtabs");
  mk("button", "tabruns").classList.add("on");
  mk("button", "tabboard");
  mk("button", "tabprov");
  const boardpane = mk("div", "boardpane");
  boardpane.hidden = true;
  const boardframe = mk("iframe", "boardframe");
  boardframe.hidden = true;
  // the shell puts the Guards/Control panes after the board pane; the position is irrelevant here
  boardpane.insertAdjacentElement = (_position, node) => { root.appendChild(node); };

  const listeners = {};
  const fire = (type, event) => {
    for (const fn of listeners[type] || []) fn(event || { type });
  };
  const addListener = (type, fn) => { (listeners[type] = listeners[type] || []).push(fn); };
  const removeListener = (type, fn) => {
    listeners[type] = (listeners[type] || []).filter((f) => f !== fn);
  };

  const location = { pathname: "/", origin: "http://runner.local", _hash: opts.initialHash || "" };
  Object.defineProperty(location, "hash", {
    get: () => location._hash,
    set: (value) => {
      if (location._hash === value) return; // assigning the same hash fires no event in the browser
      location._hash = value;
      fire("hashchange");
    },
  });
  // replaceState drops the fragment without firing hashchange, like the browser
  const history = { replaceState: (_title, _url, _href) => { location._hash = ""; } };

  const api = {
    "/api/guards": opts.guards || { ok: true, status: 200, body: { tab: false, enabled: false } },
    "/api/board/i18n": { ok: true, status: 200, body: {} },
    "/api/board/ops/status": opts.controlStatus || { ok: true, status: 200, body: {} },
    "/api/board/ops/commands?limit=20": opts.controlHistory || { ok: true, status: 200, body: { commands: [] } },
  };
  const fetchStub = (url) => {
    const entry = api[url] || { ok: true, status: 200, body: {} };
    return Promise.resolve({ ok: entry.ok, status: entry.status, json: () => Promise.resolve(entry.body) });
  };

  const document = {
    createElement: (tag) => {
      const node = makeNode(tag);
      // board_control.js unmount removes its click listener from the pane
      node.removeEventListener = (type, fn) => {
        node.listeners[type] = (node.listeners[type] || []).filter((f) => f !== fn);
      };
      return node;
    },
    getElementById: (id) => walk(root, (node) => node.id === id)[0] || null,
    head: makeNode("head"),
    documentElement: { dataset: {} },
    addEventListener: () => {},
  };
  const window = { addEventListener: addListener };

  const guardMounts = [];
  globalThis.BoardGuards = {
    mount: () => guardMounts.push("mount"),
    unmount: () => guardMounts.push("unmount"),
    rerender: () => {},
  };
  shellListeners = listeners;

  let shell;
  try {
    shell = new Function(
      "document", "window", "location", "history", "fetch", "GUARD_TEXT", "shellLang", "API", "FIRE", "MOUNTS", "GUARDSTRIP",
      "closeShellListeners",
      escLine + "\n" +
      setHtmlLine + "\n" +
      guardHelpers + "\n" +
      'const boardframe = document.getElementById("boardframe");\n' +
      'const main = document.getElementById("main");\n' +
      'function boardFrameUrl() { return "/static/board.html" + (location.hash || "#board"); }\n' +
      tabBlock + "\n" +
      // the browser <script> tag cannot fetch modules here; the real ones are required above
      "loadScript = async () => {};\n" +
      "const opsReady = " + opsBlock + "\n" +
      "return {\n" +
      "  opsReady,\n" +
      "  syncTab, location, history, api: API, fire: FIRE, guardMounts: MOUNTS, guardstrip: GUARDSTRIP,\n" +
      "  boardframe, boardpane: document.getElementById(\"boardpane\"), main,\n" +
      "  tab: () => TAB,\n" +
      "  guardsOn: () => guardsTabOn,\n" +
      "  get: (id) => document.getElementById(id),\n" +
      "  close: () => {\n" +
      "    // safe even when Control was never mounted: clears the poll timer if still armed\n" +
      "    globalThis.BoardControl.unmount();\n" +
      "    closeShellListeners();\n" +
      "  },\n" +
      "}"
    )(
      document, window, location, history, fetchStub, GUARD_TEXT_STUB, () => "en",
      api, fire, guardMounts, guardstrip, () => { shellListeners = null; },
    );
  } catch (err) {
    // the ops IIFE may already have armed the Control poll timer before the throw
    globalThis.BoardControl.unmount();
    shellListeners = null;
    throw err;
  }
  await shell.opsReady;
  return shell;
}

test("Runs tab: the empty hash activates Runs, the click clears the board hash", async () => {
  const shell = await tabShell();
  try {
    await flush();
    shell.syncTab(); // the shell calls syncTab when the page loads
    assert.equal(shell.tab(), "runs", "Runs is the tab of the empty hash");
    assert.ok(shell.get("tabruns").classList.contains("on"), "Runs is marked active");
    shell.get("tabboard").dispatch("click");
    shell.get("tabruns").dispatch("click");
    assert.equal(shell.location.hash, "", "the Runs click clears the board hash");
    assert.equal(shell.tab(), "runs", "Runs is active again");
    assert.ok(!shell.main.hidden, "the runs column is visible");
    assert.ok(shell.get("boardpane").hidden, "the board pane stays hidden");
  } finally {
    shell.close();
  }
});

test("Missions tab: the click and the direct #board hash open the board pane and the frame", async () => {
  const shell = await tabShell();
  try {
    await flush();
    shell.get("tabboard").dispatch("click");
    assert.equal(shell.location.hash, "#board");
    assert.equal(shell.tab(), "board");
    assert.ok(!shell.get("boardpane").hidden, "the board pane is visible");
    assert.ok(!shell.boardframe.hidden, "the frame is visible");
    assert.equal(shell.boardframe.src, "/static/board.html#board");
    assert.ok(shell.main.hidden, "the runs column is hidden so the board is not squeezed");
    shell.location.hash = "#board/view/kan"; // the hash arrives directly, without a click
    assert.equal(shell.tab(), "board");
    assert.ok(shell.get("tabboard").classList.contains("on"));
  } finally {
    shell.close();
  }
});

test("Providers tab: the frame open message marks Providers, the close message returns to Missions", async () => {
  const shell = await tabShell({ initialHash: "#board" });
  try {
    await flush();
    shell.syncTab();
    shell.get("tabprov").dispatch("click");
    shell.fire("message", { origin: shell.location.origin, data: { ahawr: "providers", open: true } });
    assert.ok(shell.get("tabprov").classList.contains("on"), "Providers is marked active");
    assert.ok(!shell.get("tabboard").classList.contains("on"));
    assert.ok(!shell.get("boardpane").hidden, "Providers keeps the frame visible, not a blank panel");
    shell.fire("message", { origin: shell.location.origin, data: { ahawr: "providers", open: false } });
    assert.ok(shell.get("tabboard").classList.contains("on"), "closing Providers returns to Missions");
    assert.ok(!shell.get("tabprov").classList.contains("on"));
  } finally {
    shell.close();
  }
});

// The Providers page of the frame: the real view module rendered against the stub
// DOM so the empty and error fixtures assert the message elements they paint,
// not a blank frame.
function providersFrame() {
  delete require.cache[require.resolve(path.join(SRC, "board_providers_view.js"))];
  const board = makeNode("div");
  board.id = "board";
  globalThis.document = {
    createElement: (tag) => makeNode(tag),
    getElementById: (id) => (id === "board" ? board : null),
    body: makeNode("body"),
  };
  return { view: require(path.join(SRC, "board_providers_view.js")), board };
}

test("Providers empty fixture: the page paints the 'No providers yet' message, not a blank frame", async () => {
  const shell = await tabShell();
  try {
    await flush();
    shell.get("tabprov").dispatch("click");
    assert.ok(!shell.get("boardpane").hidden, "the Providers pane is open");
    const { view, board } = providersFrame();
    stubFetch((url) => (url === "/api/board/providers"
      ? { status: 200, body: { providers: [], engines: [] } }
      : { status: 200, body: { proposals: [], templates: [] } }));
    await view.open();
    const panel = walk(board, (n) => n.classes && n.classes.has("bvprov"))[0];
    assert.ok(panel && !panel.hidden, "the Providers panel exists and is visible");
    const message = walk(board, (n) => n.tag === "p" && n.textContent === "No providers yet.");
    assert.equal(message.length, 1, "the empty state paints the message element: " + panel.children.length);
  } finally {
    shell.close();
  }
});

test("Providers error fixture: a failing /api/board/providers paints the error message, not a blank frame", async () => {
  const shell = await tabShell();
  try {
    await flush();
    shell.get("tabprov").dispatch("click");
    const { view, board } = providersFrame();
    stubFetch((url) => (url === "/api/board/providers"
      ? { status: 503, body: { error: { message: "providers store unavailable" } } }
      : { status: 200, body: { proposals: [], templates: [] } }));
    await view.open();
    const panel = walk(board, (n) => n.classes && n.classes.has("bvprov"))[0];
    assert.ok(panel && !panel.hidden, "the Providers panel exists and is visible");
    const banner = walk(board, (n) => n.classes.has("bad") && n.textContent.includes("providers store unavailable"));
    assert.equal(banner.length, 1, "the error state paints the message element instead of an empty pane");
  } finally {
    shell.close();
  }
});

test("Guards tab: the flag from /api/guards adds the button and the pane, the click sets #guards", async () => {
  const shell = await tabShell({
    guards: { ok: true, status: 200, body: { tab: true, enabled: true, guards: [], heartbeats: [] } },
  });
  try {
    await flush();
    assert.ok(shell.guardsOn(), "the tab flag from the API enables the Guards tab");
    const btn = shell.get("tabguards");
    assert.ok(btn, "the Guards button exists");
    assert.equal(btn.textContent, "Guards");
    const pane = shell.get("guardspane");
    assert.ok(pane.hidden, "the Guards pane waits for the hash");
    // the empty fixture: the pane carries the i18n none marker, it does not stay blank
    assert.ok(pane.innerHTML.includes("gt-loading") && pane.innerHTML.includes("—"), pane.innerHTML);
    btn.dispatch("click");
    assert.equal(shell.location.hash, "#guards");
    assert.ok(!pane.hidden, "Guards became active");
    assert.ok(btn.classList.contains("on"));
    assert.ok(shell.guardMounts.includes("mount"), "the guards view mounted on activation");
    assert.ok(shell.guardstrip.hidden, "the tab replaces the strip");
    shell.get("tabruns").dispatch("click");
    assert.ok(shell.guardMounts.includes("unmount"), "leaving the tab unmounts the guards view");
    assert.ok(pane.hidden);
  } finally {
    shell.close();
  }
});

test("Guards error fixture: a failing /api/guards keeps the disabled message, not a blank screen", async () => {
  const shell = await tabShell({ guards: { ok: false, status: 500, body: {} } });
  try {
    await flush();
    assert.ok(!shell.guardsOn(), "no tab without the flag");
    assert.ok(shell.guardstrip.innerHTML.includes("guards disabled"), shell.guardstrip.innerHTML);
    assert.ok(!shell.main.hidden, "the Runs pane stays visible");
  } finally {
    shell.close();
  }
});

test("Control tab: the button opens #control, the empty fixture paints the strip, the error fixture a banner", async () => {
  const shell = await tabShell({
    controlStatus: {
      ok: true,
      status: 200,
      body: { agent: { heartbeat_at: new Date().toISOString() }, process_panel: { queue: { alive: true, mission: "r1", task: "T1" } } },
    },
  });
  try {
    await flush();
    const btn = shell.get("tabcontrol");
    assert.ok(btn, "the Control button exists");
    assert.equal(btn.textContent, "Control");
    btn.dispatch("click"); // sets #control, the hashchange listener opens the pane
    assert.equal(shell.location.hash, "#control");
    const pane = shell.get("controlpane");
    assert.ok(!pane.hidden, "the Control pane is visible");
    assert.ok(shell.main.hidden, "Control hides the runs column");
    assert.ok(shell.boardpane.hidden, "Control hides the board pane");
    await flush(); // mount -> refresh renders the fixture
    assert.ok(pane.innerHTML.includes("ct-strip"), pane.innerHTML.slice(0, 160));
    assert.ok(pane.innerHTML.includes("Host agent") && pane.innerHTML.includes("r1"), pane.innerHTML.slice(0, 200));
    // the error fixture: the next status fetch fails, the pane keeps the message instead of blanking
    shell.api["/api/board/ops/status"] = { ok: false, status: 503, body: { error: { message: "host agent unavailable" } } };
    await globalThis.BoardControl.refresh();
    assert.ok(pane.innerHTML.includes("ct-banner"), "the error state paints a banner, not an empty pane");
    assert.ok(pane.innerHTML.includes("host agent unavailable"), pane.innerHTML.slice(0, 200));
    // the empty fixture: a status answer without fields still paints rows with the agent label
    shell.api["/api/board/ops/status"] = { ok: true, status: 200, body: {} };
    await globalThis.BoardControl.refresh();
    assert.ok(pane.innerHTML.includes("Agent not running"), pane.innerHTML.slice(0, 200));
    shell.location.hash = ""; // Back: leaving the tab unmounts the Control view and its poll timer
    assert.ok(pane.hidden, "leaving Control hides the pane");
    assert.ok(!btn.classList.contains("on"));
  } finally {
    shell.close();
  }
});

test("reload restores the active tab: Runs, Providers, Missions, Guards and Control reopen from the hash", async () => {
  const runs = await tabShell(); // a reload with an empty hash: syncTab lands on Runs
  const providers = await tabShell({ initialHash: "#board" }); // the Providers reload keeps the #board hash
  const mission = await tabShell({ initialHash: "#board/view/kan" });
  const guards = await tabShell({
    initialHash: "#guards",
    guards: { ok: true, status: 200, body: { tab: true, enabled: true, guards: [], heartbeats: [] } },
  });
  const control = await tabShell({
    initialHash: "#control",
    controlStatus: { ok: true, status: 200, body: { agent: { heartbeat_at: new Date().toISOString() }, process_panel: { queue: { alive: false } } } },
  });
  try {
    await flush();
    runs.syncTab();
    assert.equal(runs.tab(), "runs", "Runs is restored from the empty hash");
    assert.ok(!runs.main.hidden, "the runs column is restored");
    assert.ok(runs.get("boardpane").hidden, "no other pane is open on the Runs reload");
    providers.syncTab(); // the frame reopens against the kept #board hash
    assert.ok(!providers.get("boardpane").hidden, "the Providers pane is restored from the hash");
    assert.equal(providers.boardframe.src, "/static/board.html#board", "the frame points at the board page");
    providers.fire("message", { origin: providers.location.origin, data: { ahawr: "providers", open: true } });
    assert.ok(providers.get("tabprov").classList.contains("on"), "Providers is active after the reload");
    mission.syncTab(); // on reload the shell runs syncTab against the kept hash
    assert.ok(!mission.get("boardpane").hidden, "Missions is restored");
    assert.ok(!guards.get("guardspane").hidden, "Guards is restored once the flag answer arrives");
    assert.ok(!control.get("controlpane").hidden, "Control is restored");
    await flush(); // the Control refresh paints the status strip from its fixture
    assert.ok(control.get("controlpane").innerHTML.includes("ct-strip"), control.get("controlpane").innerHTML.slice(0, 160));
    control.location.hash = ""; // leave the tab, clear the poll timer
  } finally {
    runs.close();
    providers.close();
    mission.close();
    guards.close();
    control.close();
  }
});

test("Back/Forward: the #guards and #control hashes restore the tab after leaving it", async () => {
  const shell = await tabShell({
    guards: { ok: true, status: 200, body: { tab: true, enabled: true, guards: [], heartbeats: [] } },
  });
  try {
    await flush();
    shell.get("tabguards").dispatch("click");
    assert.ok(!shell.get("guardspane").hidden);
    shell.get("tabruns").dispatch("click"); // Runs drops the hash
    assert.equal(shell.location.hash, "");
    assert.ok(shell.get("guardspane").hidden);
    shell.location.hash = "#guards"; // Forward: the history entry comes back
    assert.ok(!shell.get("guardspane").hidden, "Guards restored from the history entry");
    assert.ok(shell.get("tabguards").classList.contains("on"));
    shell.location.hash = "#control";
    assert.ok(!shell.get("controlpane").hidden, "Control is open");
    shell.get("tabruns").dispatch("click");
    assert.ok(shell.get("controlpane").hidden, "Runs closes the Control pane");
    // the Runs button keeps the #control entry in the URL (it only clears #board/#guards),
    // so Back drops it without a hashchange and Forward re-adds it
    shell.history.replaceState(null, "", shell.location.pathname);
    shell.location.hash = "#control"; // Forward: the history entry comes back
    assert.ok(!shell.get("controlpane").hidden, "Control restored from the history entry");
    shell.location.hash = ""; // leave, clear the Control poll timer
  } finally {
    shell.close();
  }
});

// ---------------------------------------------------------------------------
// T006: collapsed/expanded mission cards. A collapsed card shows only the
// name, the mission code and the progress; the rest lives in the hidden
// .card-details section. A single click toggles after the double-click
// threshold, a double click cancels the pending toggle, Enter/Space on the
// focusable header toggles at once.
// ---------------------------------------------------------------------------

const TOGGLE_WAIT_MS = 300; // above TOGGLE_DELAY_MS (250) of the view
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function cardParts(card) {
  return { head: card.children[0], details: card.children[1] };
}

test("a collapsed card shows only name, code and progress, the details stay hidden", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const rich = {
    mission_id: "rich", name: "Rich one", state_group: "completed",
    project: { key: "p1", name: "Proj One" },
    tasks: [{ id: "T1", status: "accepted" }],
    attempts: 2, hours: 3, cost: 1.5,
  };
  const { body } = renderWith(views, { data: {}, missions: [rich] });
  const card = byClass(body, "kcard").find((c) => c.dataset.id === "rich");
  const { head, details } = cardParts(card);
  assert.equal(details.classes.has("card-details"), true);
  assert.equal(details.hidden, true, "the details section is hidden when collapsed");
  assert.equal(head.children[0].textContent, "Rich one", "the mission name");
  assert.equal(head.children[1].textContent, "rich", "the mission code");
  assert.equal(head.children[1].classes.has("mono"), true);
  assert.equal(head.children[2].classes.has("bar"), true, "the progress bar");
  assert.equal(byClass(head, "ch").length, 1, "only the completed/total count stays on the collapsed card");
  // The details carry everything else: the project chip and the figure chips.
  assert.equal(byClass(details, "kchip")[0].textContent, "Proj One");
  assert.equal(byClass(details, "ch").length, 3, "attempts, hours and cost chips are in the details");
});

test("a single click toggles the card with one DOM update and back", async () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body, counter } = renderWith(views, { data: {}, missions: MISSIONS });
  const card = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  const { head, details } = cardParts(card);
  const before = counter.calls;
  const childrenBefore = body.children.slice();
  card.dispatch("click");
  assert.equal(counter.calls, before, "the toggle creates no element: nothing was redrawn");
  assert.deepEqual(body.children, childrenBefore);
  await wait(TOGGLE_WAIT_MS);
  assert.equal(card.classes.has("open"), true, "the card is expanded");
  assert.equal(details.hidden, false);
  assert.equal(head.getAttribute("aria-expanded"), "true");
  card.dispatch("click");
  await wait(TOGGLE_WAIT_MS);
  assert.equal(card.classes.has("open"), false, "the card is collapsed again");
  assert.equal(details.hidden, true);
  assert.equal(head.getAttribute("aria-expanded"), "false");
});

test("a click on an embedded control does not toggle the card", async () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  const card = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  const { details } = cardParts(card);
  const embedded = { closest: () => ({}) }; // any button, link or input inside the card
  card.dispatch("click", { target: embedded });
  await wait(TOGGLE_WAIT_MS);
  assert.equal(details.hidden, true, "the embedded control kept its click");
});

test("a double click cancels the pending toggle and leaves the card collapsed", async () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  const card = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  const { details } = cardParts(card);
  card.dispatch("click");
  card.dispatch("dblclick");
  await wait(TOGGLE_WAIT_MS);
  assert.equal(details.hidden, true, "the double click produced no net toggle");
});

test("the card header is focusable: Enter and Space toggle, aria reflects the state", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  const card = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  const { head, details } = cardParts(card);
  assert.equal(head.getAttribute("tabindex"), "0");
  assert.equal(head.getAttribute("role"), "button");
  assert.equal(head.getAttribute("aria-controls"), details.getAttribute("id"));
  assert.equal(head.getAttribute("aria-expanded"), "false");
  head.dispatch("keydown", { key: "Enter" });
  assert.equal(card.classes.has("open"), true);
  assert.equal(details.hidden, false);
  assert.equal(head.getAttribute("aria-expanded"), "true");
  head.dispatch("keydown", { key: " " });
  assert.equal(card.classes.has("open"), false);
  assert.equal(details.hidden, true);
  assert.equal(head.getAttribute("aria-expanded"), "false");
  head.dispatch("keydown", { key: "a" });
  assert.equal(details.hidden, true, "any other key leaves the card alone");
});

test("the expanded state survives a re-render of the view", () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const first = renderWith(views, { data: {}, missions: MISSIONS });
  const card1 = byClass(first.body, "kcard").find((c) => c.dataset.id === "q1");
  cardParts(card1).head.dispatch("keydown", { key: "Enter" });
  const second = renderWith(views, { data: {}, missions: MISSIONS });
  const card2 = byClass(second.body, "kcard").find((c) => c.dataset.id === "q1");
  const { head, details } = cardParts(card2);
  assert.equal(card2.classes.has("open"), true, "q1 is still expanded on the new card");
  assert.equal(details.hidden, false);
  assert.equal(head.getAttribute("aria-expanded"), "true");
});

// T006 review: the nodes BoardDnd.attachCard and BoardActions.attachCardActions
// append to the card (the .qmove and .qactions groups) move into the hidden
// .card-details section. DndState.data is stubbed before the render so
// attachColumnActions and attachQueuedCards run for real.
test("action buttons land in the hidden details, the head stays button-free and a click on them does not toggle", async () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const dnd = require(path.join(SRC, "board_dnd.js"));
  dnd.DndState.data = {
    missions: [],
    queue: [
      { mission_id: "q1", enabled: true, position: 0 },
      { mission_id: "q2", enabled: true, position: 1 },
      { mission_id: "r1", enabled: true, position: 2 },
    ],
    groups: { running: ["r1"], queued: ["q1", "q2"] },
    version: QUEUE_VERSION,
  };
  const { body } = renderWith(views, { data: {}, missions: MISSIONS });
  const queued = byClass(body, "kcard").find((c) => c.dataset.id === "q1");
  const running = byClass(body, "kcard").find((c) => c.dataset.id === "r1");
  for (const card of [queued, running]) {
    const { head, details } = cardParts(card);
    assert.equal(details.hidden, true, "the card is collapsed");
    assert.deepEqual(card.children.map((n) => n.className), ["kcard-head", "card-details"],
      "head and details are the only direct children of the card");
    assert.equal(walk(head, (n) => n.tag === "button").length, 0, "the head carries no button");
    const qacts = details.querySelectorAll(".qact");
    assert.ok(qacts.length > 0, "the card carries action buttons");
    assert.equal(walk(card, (n) => n.classes.has("qact")).length, qacts.length,
      "every action button sits inside the details section");
  }
  const { details } = cardParts(queued);
  const qact = details.querySelector(".qact");
  // A click whose target is an action button reaches the card by bubbling and
  // must not arm the toggle.
  queued.dispatch("click", { target: qact });
  await wait(TOGGLE_WAIT_MS);
  assert.equal(details.hidden, true, "clicking an action button does not toggle the card");
  assert.equal(queued.classes.has("open"), false);
});

// T006 review: BoardActions.attachRunButtons is async (it awaits the run-flag
// fetch before it appends the .qrun group), so the move into the details has
// to wait for the attach promise. The stub appends after one await turn, like
// the real module does after its flag fetch.
test("the run buttons appended by an async attachRunButtons move into the hidden details", async () => {
  resetDom();
  stubFetch(queueHandler);
  const views = freshKanban();
  const dnd = require(path.join(SRC, "board_dnd.js"));
  dnd.DndState.data = {
    missions: [],
    queue: [
      { mission_id: "q1", enabled: true, position: 0 },
      { mission_id: "r1", enabled: true, position: 1 },
    ],
    groups: { running: ["r1"], queued: ["q1"] },
    version: QUEUE_VERSION,
  };
  const actions = require(path.join(SRC, "board_actions.js"));
  const realAttachRunButtons = actions.attachRunButtons;
  actions.attachRunButtons = async (card) => {
    await null;
    const g = document.createElement("span");
    g.className = "qactions qrun";
    const b = document.createElement("button");
    b.className = "qact qact-run-next";
    g.appendChild(b);
    card.appendChild(g);
  };
  try {
    const { body } = renderWith(views, { data: {}, missions: MISSIONS });
    const running = byClass(body, "kcard").find((c) => c.dataset.id === "r1");
    // One macrotask turn: every pending microtask (the stub's append and the
    // move chained on its promise) has run by then.
    await flush();
    const { head, details } = cardParts(running);
    assert.deepEqual(running.children.map((n) => n.className), ["kcard-head", "card-details"],
      "the card keeps only the head and the details as direct children");
    assert.equal(details.hidden, true, "the details stay hidden");
    assert.ok(details.querySelector(".qrun"), "the asynchronously appended .qrun group sits in the details");
    assert.ok(details.querySelector(".qact-run-next"), "the run button sits in the details");
    const inDetails = details.querySelectorAll(".qact").length;
    assert.ok(inDetails > 0, "the run button is inside the details section");
    assert.equal(walk(running, (n) => n.classes.has("qact")).length, inDetails,
      "no run button stays a direct child of the card");
  } finally {
    actions.attachRunButtons = realAttachRunButtons;
  }
});

// Teardown: the timers the views armed above must not outlive the run, node --test
// waits while a timer is pending.
test("teardown: the kanban detail timer, the queue auto-refresh and the Control poll are cleared", () => {
  const kanban = require(path.join(SRC, "board_view_kanban.js"));
  const actions = require(path.join(SRC, "board_actions.js"));
  assert.equal(typeof kanban.stopDetailRefresh, "function", "the kanban view can stop its detail timer");
  kanban.stopDetailRefresh();
  kanban.stopDetailRefresh(); // idempotent: the second call clears nothing
  // Every freshKanban() reload armed its own detail timer; a running node --test
  // process waits for any still-pending one, so stop each tracked instance.
  for (const instance of KANBAN_INSTANCES) {
    assert.equal(typeof instance.stopDetailRefresh, "function", "each kanban instance can stop its detail timer");
    instance.stopDetailRefresh();
  }
  actions.stopAutoRefresh();
  globalThis.BoardControl.unmount();
});
