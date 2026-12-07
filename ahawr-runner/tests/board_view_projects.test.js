"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const path = require("node:path");
const { FEATURE_ROUTE_DEFAULTS } = require("./features_route_defaults.js");

const views = require(path.join(__dirname, "..", "src", "ahawr_runner", "board_view_projects.js"));

function makeNode(tag) {
  const node = {
    tag,
    children: [],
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
    setAttribute(k, v) {
      node.attrs[k] = String(v);
      if (k.startsWith("data-")) node.dataset[k.slice(5)] = String(v);
    },
    getAttribute: (k) => (k in node.attrs ? node.attrs[k] : null),
    append: (...nodes) => node.children.push(...nodes),
    appendChild: (child) => { node.children.push(child); return node; },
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

const MISSIONS = [
  {
    mission_id: "m1", name: "Alpha", state_group: "running", hours: 2,
    project: { key: "p1", name: "Proj One", rule: "rule-a" },
    tasks: [{ id: "T1", status: "accepted" }, { id: "T2", status: "accepted_retry" }, { id: "T3", status: "running" }],
    tokens: 1500000, cost: 1.5,
  },
  {
    mission_id: "m2", name: "Beta", state_group: "queued", hours: 1,
    project: { key: "p1", name: "Proj One", rule: "rule-a" },
    tasks: [], tokens: 2000, cost: 0.25,
  },
  {
    mission_id: "m3", name: "Gamma", state_group: "completed", hours: 4,
    project: { key: "p2", name: "Proj Two", rule: "rule-b" },
    tasks: [{ id: "T9", status: "accepted" }], tokens: 0, cost: 0,
  },
];
const PROJECTS = [
  { key: "p1", name: "Proj One", rule: "rule-a" },
  { key: "p2", name: "Proj Two", rule: "rule-b" },
];

function renderWith(overrides) {
  const { ctx, counter } = ctxFor(overrides);
  const body = makeNode("div");
  views.render(body, ctx);
  return { body, ctx, counter };
}

test("render draws one card per project with mission rows", () => {
  const { body } = renderWith({ data: {}, missions: MISSIONS, projects: PROJECTS });
  const cards = byClass(body, "pr");
  assert.equal(cards.length, 2);
  assert.equal(cards[0].dataset.id, "p1");
  assert.equal(cards[0].dataset.project, "p1");
  assert.equal(cards[0].dataset.search, "proj one p1");
  assert.equal(byClass(cards[0], "kc").length, 2);
  assert.equal(byClass(cards[1], "kc").length, 1);
  const pills = byClass(cards[0], "pill").map((n) => n.textContent);
  assert.deepEqual(pills, ["st.run", "st.q"]);
});

test("hostile project name is shown as text, never as markup", () => {
  const hostile = '<img src=x onerror="alert(1)"><b>x</b>';
  const { body } = renderWith({
    data: {},
    missions: [{ mission_id: "m1", name: "A", state_group: "running", project: { key: "h", name: hostile }, tasks: [] }],
    projects: [{ key: "h", name: hostile }],
  });
  const title = walk(body, (n) => n.tag === "b" && n.textContent === hostile);
  assert.equal(title.length, 1);
  assert.equal(title[0].children.length, 0);
  assert.equal(walk(body, (n) => n.tag === "img").length, 0);
  assert.equal(walk(body, (n) => n.tag === "b" && n.textContent === "x").length, 0);
});

test("clicking a mission row selects it without redrawing", () => {
  const { body, counter } = renderWith({ data: {}, missions: MISSIONS, projects: PROJECTS });
  const rows = byClass(body, "kc");
  const before = counter.calls;
  const childrenBefore = body.children.slice();
  const event = rows[0].dispatch("click");
  assert.equal(event.stopped, true, "row click must not reach the shared card handler");
  assert.equal(rows[0].classes.has("sel"), true);
  rows[1].dispatch("click");
  assert.equal(rows[0].classes.has("sel"), false);
  assert.equal(rows[1].classes.has("sel"), true);
  assert.equal(counter.calls, before, "no element was created, so nothing was redrawn");
  assert.deepEqual(body.children, childrenBefore);
});

test("double-clicking a mission row opens the mission", () => {
  globalThis.location = { hash: "" };
  const { body } = renderWith({ data: {}, missions: MISSIONS, projects: PROJECTS });
  const row = byClass(body, "kc")[0];
  const event = row.dispatch("dblclick");
  assert.equal(event.stopped, true);
  assert.equal(globalThis.location.hash, "#board/m1");
});

test("double-clicking a project opens the kanban filtered by it", () => {
  globalThis.location = { hash: "" };
  views.open("p1");
  assert.equal(globalThis.location.hash, "#board/view/kan?project=p1");
  views.open("a b");
  assert.equal(globalThis.location.hash, "#board/view/kan?project=a%20b");
});

test("arrow toggles the open state of a project card", () => {
  const { body } = renderWith({
    data: {},
    missions: [{ mission_id: "m9", name: "Z", state_group: "queued", project: { key: "arrow-p" }, tasks: [] }],
    projects: [{ key: "arrow-p", name: "Arrow" }],
  });
  const card = byClass(body, "pr")[0];
  const arrow = byClass(card, "arr")[0];
  assert.equal(card.classes.has("open"), false);
  arrow.dispatch("click");
  assert.equal(card.classes.has("open"), true);
  assert.equal(arrow.getAttribute("aria-expanded"), "true");
  arrow.dispatch("click");
  assert.equal(card.classes.has("open"), false);
});

test("no projects shows the hint note", () => {
  const { body } = renderWith({ data: {}, missions: [], projects: [] });
  const notes = byClass(body, "bv-note");
  assert.equal(notes.length, 1);
  assert.equal(notes[0].textContent, "proj.hint");
  assert.equal(byClass(body, "pr").length, 0);
});

test("missing data shows the offline note", () => {
  const { body } = renderWith({ data: null, missions: [], projects: [] });
  const notes = byClass(body, "bv-note");
  assert.equal(notes.length, 1);
  assert.equal(notes[0].textContent, "board.offline");
});

test("labels come from the translator passed in the context", () => {
  const tr = (key, params) => "X:" + key + (params ? JSON.stringify(params) : "");
  const { body } = renderWith({ data: null, tr });
  assert.equal(byClass(body, "bv-note")[0].textContent, "X:board.offline");
  const withData = renderWith({ data: {}, missions: MISSIONS, projects: PROJECTS, tr });
  const pill = byClass(withData.body, "pill")[0];
  assert.equal(pill.textContent, "X:st.run");
});

test("state and task helpers map the summary fields", () => {
  assert.equal(views.stateOf({ state_group: "running" }), "run");
  assert.equal(views.stateOf({ state_group: "not_completed" }), "bad");
  assert.equal(views.stateOf({ state_group: "disabled" }), "off");
  assert.equal(views.stateOf({ state_group: "unknown" }), "off");
  assert.deepEqual(views.taskCounts(MISSIONS[0]), { done: 2, total: 3 });
  assert.equal(views.formatTokens(1500000), "1.5M");
  assert.equal(views.formatTokens(2000), "2.0k");
});

// --- T011: the Statistics button on the project card, gated by stats_popup ---
const POPUP_PATH = path.join(__dirname, "..", "src", "ahawr_runner", "board_stats_popup.js");

async function renderWithStats(featuresJson) {
  const saved = {
    fetch: globalThis.fetch,
    document: globalThis.document,
    BoardStatsPopup: globalThis.BoardStatsPopup,
  };
  // fresh module per call: the flag cache would otherwise carry the first features
  delete require.cache[require.resolve(POPUP_PATH)];
  globalThis.BoardStatsPopup = require(POPUP_PATH);
  globalThis.document = { createElement: makeNode };
  globalThis.fetch = async () => ({ ok: true, json: async () => ({ ...FEATURE_ROUTE_DEFAULTS, features_json: featuresJson }) });
  try {
    const { ctx } = ctxFor({ data: {}, missions: MISSIONS, projects: PROJECTS });
    const body = makeNode("div");
    await views.render(body, ctx);
    return body;
  } finally {
    for (const key of Object.keys(saved)) {
      if (saved[key] === undefined) delete globalThis[key];
      else globalThis[key] = saved[key];
    }
  }
}

test("no Statistics button on project cards when stats_popup is off", async () => {
  const body = await renderWithStats('{"stats_popup":{"enabled":false}}');
  assert.equal(byClass(body, "pr").length, 2, "the existing cards are still rendered");
  assert.equal(walk(body, (n) => n.className === "sp-btn").length, 0,
    "the flag is off: no button is added anywhere");
});

test("one Statistics button per project card when stats_popup is on", async () => {
  const body = await renderWithStats('{"stats_popup":{"enabled":true}}');
  const buttons = walk(body, (n) => n.className === "sp-btn");
  assert.equal(buttons.length, 2, "exactly one button per project card");
  assert.equal(byClass(body, "pr").length, 2, "the existing cards are unchanged");
  assert.equal(buttons[0].textContent, "Statistics", "the button reads Statistics");
  assert.equal(buttons[0].listeners.click.length, 1, "the button carries a click handler");
  assert.equal(walk(body, (n) => n.classes.has("kc")).length, 3,
    "the mission rows of the cards are untouched by the button");
});

// --- T006: collapsed/expanded mission rows ---

// A fresh module per call: the expanded-state map and the pending toggle
// timers stay out of the tests above.
function freshProjects() {
  const p = path.join(__dirname, "..", "src", "ahawr_runner", "board_view_projects.js");
  delete require.cache[require.resolve(p)];
  return require(p);
}

const TOGGLE_WAIT_MS = 300; // above TOGGLE_DELAY_MS (250) of the view
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function renderFresh(views, overrides) {
  const { ctx } = ctxFor(overrides);
  const body = makeNode("div");
  views.render(body, ctx);
  return body;
}

function detailsOf(row) {
  return row.children.find((c) => c.classes.has("card-details"));
}

test("a collapsed mission row shows only name, code and progress, the details stay hidden", () => {
  const views = freshProjects();
  const body = renderFresh(views, { data: {}, missions: MISSIONS, projects: PROJECTS });
  const row = byClass(body, "kc")[0];
  const details = detailsOf(row);
  assert.ok(details, "the details section exists");
  assert.equal(details.hidden, true, "the details are hidden when collapsed");
  const visible = row.children.filter((c) => c !== details);
  assert.deepEqual(visible.map((n) => n.tag), ["b", "span", "div", "span"],
    "only name, code, progress bar and count are on the collapsed row");
  assert.equal(visible[0].textContent, "Alpha", "the mission name");
  assert.equal(visible[1].textContent, "m1", "the mission code");
  assert.equal(byClass(details, "pill")[0].textContent, "st.run", "the state pill moved into the details");
  assert.equal(byClass(details, "mono").length, 1, "the hours moved into the details");
});

test("a single click on a mission row toggles its details", async () => {
  const views = freshProjects();
  const body = renderFresh(views, { data: {}, missions: MISSIONS, projects: PROJECTS });
  const row = byClass(body, "kc")[0];
  const details = detailsOf(row);
  row.dispatch("click");
  await wait(TOGGLE_WAIT_MS);
  assert.equal(row.classes.has("open"), true);
  assert.equal(details.hidden, false);
  assert.equal(row.getAttribute("aria-expanded"), "true");
  row.dispatch("click");
  await wait(TOGGLE_WAIT_MS);
  assert.equal(row.classes.has("open"), false);
  assert.equal(details.hidden, true);
  assert.equal(row.getAttribute("aria-expanded"), "false");
});

test("a click from an embedded control does not toggle the row", async () => {
  const views = freshProjects();
  const body = renderFresh(views, { data: {}, missions: MISSIONS, projects: PROJECTS });
  const row = byClass(body, "kc")[0];
  const details = detailsOf(row);
  row.dispatch("click", { target: { closest: () => ({}) } }); // any button, link or input
  await wait(TOGGLE_WAIT_MS);
  assert.equal(details.hidden, true, "the embedded control kept its click");
});

test("a double click opens the mission and produces no net toggle", async () => {
  globalThis.location = { hash: "" };
  const views = freshProjects();
  const body = renderFresh(views, { data: {}, missions: MISSIONS, projects: PROJECTS });
  const row = byClass(body, "kc")[0];
  const details = detailsOf(row);
  row.dispatch("click");
  row.dispatch("dblclick");
  await wait(TOGGLE_WAIT_MS);
  assert.equal(globalThis.location.hash, "#board/m1", "the double click still navigates");
  assert.equal(details.hidden, true, "the double click produced no net toggle");
});

test("the mission row is focusable: Enter and Space toggle, aria reflects the state", () => {
  const views = freshProjects();
  const body = renderFresh(views, { data: {}, missions: MISSIONS, projects: PROJECTS });
  const row = byClass(body, "kc")[0];
  const details = detailsOf(row);
  assert.equal(row.getAttribute("tabindex"), "0");
  assert.equal(row.getAttribute("aria-controls"), details.getAttribute("id"));
  assert.equal(row.getAttribute("aria-expanded"), "false");
  row.dispatch("keydown", { key: "Enter" });
  assert.equal(row.classes.has("open"), true);
  assert.equal(details.hidden, false);
  assert.equal(row.getAttribute("aria-expanded"), "true");
  row.dispatch("keydown", { key: " " });
  assert.equal(row.classes.has("open"), false);
  assert.equal(details.hidden, true);
  assert.equal(row.getAttribute("aria-expanded"), "false");
  row.dispatch("keydown", { key: "a" });
  assert.equal(details.hidden, true, "any other key leaves the row alone");
});

test("the expanded state survives a re-render of the view", () => {
  const views = freshProjects();
  const first = renderFresh(views, { data: {}, missions: MISSIONS, projects: PROJECTS });
  byClass(first, "kc")[0].dispatch("keydown", { key: "Enter" });
  const second = renderFresh(views, { data: {}, missions: MISSIONS, projects: PROJECTS });
  const row = byClass(second, "kc")[0];
  const details = detailsOf(row);
  assert.equal(row.classes.has("open"), true, "m1 is still expanded on the new row");
  assert.equal(details.hidden, false);
  assert.equal(row.getAttribute("aria-expanded"), "true");
});
