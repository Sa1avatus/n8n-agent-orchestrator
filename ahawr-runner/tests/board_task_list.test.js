// Tests pinning down the four unavailable states of the Tasks panel (docs/task-list-panel.md
// section 5, T019): loading, empty, unsupported and error each render their own text through
// L() and their own tl-state class, and each class has its own rule in board.css mirrored on
// the dashboard page. The behaviour of the states is painted in run_task_list.test.js with a
// fake DOM; these assertions keep the states apart at the source, CSS and dictionary level:
// an unsupported engine that fell back to a decorative empty panel with rows, a state class
// with no rule, or a missing key in one language each fail here.
// Run: node --test tests/board_task_list.test.js
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const assert = require("node:assert/strict");

// The mockup expectations of the panel (qa/references/ahawr-tasklist-qa-mockup.html) are checked
// against the real panel script through the shared fake DOM of tests/panel_dom_stub.js: the run
// header carries no Tasks button, valid task records float the panel open, the regression fixture
// of eight records paints four rows, the totals line reads "4 of 4 completed", completed names are
// struck through, the fold and close buttons behave, and the closed panel reopens only on a new
// task event.
const { FakeElement, loadPanel, panelEnv, autoShowPanel } = require("./panel_dom_stub");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const PANEL_SOURCE = fs.readFileSync(path.join(SRC, "board_task_list.js"), "utf8");
const CSS = fs.readFileSync(path.join(SRC, "board.css"), "utf8");
const HTML = fs.readFileSync(path.join(SRC, "dashboard.html"), "utf8");
const I18N_JS = fs.readFileSync(path.join(SRC, "board_i18n.js"), "utf8");
const EN = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_en.json"), "utf8"));
const RU = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_ru.json"), "utf8"));

// the completed-row strike as it must read in board.css and its mirror in dashboard.html:
// attribute-scoped to data-status="completed", colored only by theme tokens (T022)
const STRIKE_RULE = '.run-task-list-panel li.tl-completed[data-status="completed"] .tl-title { text-decoration: line-through; text-decoration-color: var(--muted); }';

const STATES = ["loading", "empty", "unsupported", "error"];
const TEXT_KEYS = {
  loading: "run_task_list_loading",
  empty: "run_task_list_empty",
  unsupported: "run_task_list_unavailable",
  error: "run_task_list_error",
};

// The state branch of panelHTML: from the "if" line up to the closing brace of the branch.
function stateBranch(state) {
  const start = PANEL_SOURCE.indexOf(`if (p.state === "${state}") {`);
  assert.ok(start >= 0, `panelHTML has no branch for the ${state} state`);
  return PANEL_SOURCE.slice(start, PANEL_SOURCE.indexOf("\n    }", start));
}

test("each state paints its own tl-state class exactly once, driven by the payload state", () => {
  for (const state of STATES) {
    const marker = `class="tl-state tl-${state}"`;
    const hits = PANEL_SOURCE.split(marker).length - 1;
    assert.equal(hits, 1, `panelHTML emits the tl-${state} class ${hits} times, expected 1`);
  }
  const branches = PANEL_SOURCE.match(/if \(p\.state === "(loading|empty|unsupported|error)"\) \{/g);
  assert.equal(branches && branches.length, STATES.length,
    "panelHTML must branch on each of the four unavailable states exactly once");
});

test("each state text goes through L() with its own key", () => {
  for (const [state, key] of Object.entries(TEXT_KEYS)) {
    assert.ok(PANEL_SOURCE.includes(`L("${key}"`),
      `the ${state} state does not read its text via L("${key}")`);
  }
});

test("the state keys exist in both dictionaries and in the bundled English of board_i18n.js", () => {
  for (const key of Object.values(TEXT_KEYS)) {
    assert.ok(EN[key], `board_i18n_en.json has no key ${key}`);
    assert.ok(RU[key], `board_i18n_ru.json has no key ${key}`);
    assert.ok(I18N_JS.includes(`"${key}"`), `BUNDLED_EN of board_i18n.js has no key ${key}`);
  }
});

test("the four texts are distinct in English and carry their placeholders", () => {
  const texts = Object.values(TEXT_KEYS).map((key) => EN[key]);
  assert.equal(new Set(texts).size, texts.length, "two states share the same English text");
  assert.ok(EN[TEXT_KEYS.empty].includes("{provider}"), "the empty text dropped {provider}");
  assert.ok(EN[TEXT_KEYS.unsupported].includes("{engine}"), "the unsupported text dropped {engine}");
  assert.ok(EN[TEXT_KEYS.error].includes("{error}"), "the error text dropped {error}");
  assert.ok(RU[TEXT_KEYS.empty].includes("{provider}"), "the Russian empty text dropped {provider}");
  assert.ok(RU[TEXT_KEYS.unsupported].includes("{engine}"), "the Russian unsupported text dropped {engine}");
  assert.ok(RU[TEXT_KEYS.error].includes("{error}"), "the Russian error text dropped {error}");
});

test("board.css has a rule per state class, not one shared placeholder line", () => {
  assert.ok(CSS.includes(".run-task-list-panel .tl-state {"),
    "board.css has no base rule for the state line");
  for (const state of STATES) {
    assert.ok(CSS.includes(`.run-task-list-panel .tl-${state} {`),
      `board.css has no rule for the tl-${state} state, so the states are not visually distinct`);
  }
});

test("the dashboard page mirrors the state rules, because it does not load board.css", () => {
  for (const state of STATES) {
    assert.ok(HTML.includes(`.run-task-list-panel .tl-${state} {`),
      `dashboard.html does not mirror the tl-${state} rule`);
  }
});

test("the unsupported branch shows no rows and no totals behind an engine without a task source", () => {
  const branch = stateBranch("unsupported");
  assert.ok(branch.includes("tl-unsupported"), "the unsupported branch does not paint its own class");
  assert.ok(!branch.includes("<ul"), "the unsupported branch paints task rows");
  assert.ok(!branch.includes("tl-count"), "the unsupported branch paints a total for an unsupported engine");
});

test("a failed read records the error state with its reason, never an empty payload", () => {
  assert.ok(PANEL_SOURCE.includes('lastPayload = { state: "error", error:'),
    "a failed fetch does not record the error state and its reason");
  assert.ok(PANEL_SOURCE.includes('p.state === "error"'),
    "panelHTML does not render the error state the loader produces");
});

// --- The mockup expectations, painted against the fake DOM -------------------------------

const FIXTURE = JSON.parse(fs.readFileSync(path.join(__dirname, "fixtures", "tasklist_dedup_regression.json"), "utf8"));
const FIXTURE_IDS = ["task-01", "task-02", "task-03", "task-04"];

// One record per task-tool call, exactly as the provider reported it: the create event carries the
// title and "pending", the update event of the same task id carries only "completed".
function recordsPerEvent(events) {
  return events.flatMap((event) => (event.message.content || [])
    .filter((call) => call.type === "tool_use")
    .map((call) => ({
      task_id: call.input.task_id,
      title: call.input.title || "",
      status: call.input.raw_status || "unknown",
      raw_status: call.input.raw_status || "",
    })));
}

// The fold the route applies before the payload leaves (_panel_task_entities, board_api.py:1645):
// one entity per task id, the create title surviving a status-only update, the other reported
// fields (owner, dependencies, source) carried by the record that named them last.
function foldByTaskId(records) {
  const byTaskId = new Map();
  for (const record of records) {
    const previous = byTaskId.get(record.task_id) || {};
    byTaskId.set(record.task_id, {
      ...previous,
      ...record,
      task_id: record.task_id,
      title: record.title || previous.title || "",
      status: record.status || previous.status || "unknown",
      raw_status: record.raw_status || previous.raw_status || "",
    });
  }
  return [...byTaskId.values()];
}

// The payload the panel reads: the route hands the folded entities in `tasks` and the counters
// counted from the very same set (_panel_task_entities, board_api.py:1670), so the mockup feeds
// the panel that exact shape.
function readyPayload(records) {
  const entities = foldByTaskId(records);
  return {
    run_id: "run-1", session_id: "sess-1", state: "ready",
    tasks: entities,
    completed_count: entities.filter((row) => row.status === "completed").length,
    total_count: entities.length,
  };
}

function countMatches(html, marker) {
  return html.split(marker).length - 1;
}

function rowCount(html) {
  return countMatches(html, '<li class="tl-row');
}

test("valid task records float the panel open without a click, pinned to the screen edge", async () => {
  const env = panelEnv(readyPayload(recordsPerEvent(FIXTURE.events)));
  try {
    loadPanel();
    assert.equal(env.panel.hidden, true, "the panel does not start hidden in the shell markup");
    env.window.RunTaskListPanel.syncAfterRender(); // the render hook of dashboard.html:1095
    await env.settle();
    assert.equal(env.panel.hidden, false, "valid task records left the panel hidden");
    assert.equal(env.panel.getAttribute("role"), "dialog", "the floating panel is not a dialog");
    assert.ok(CSS.includes("@media (min-width: 761px) {"),
      "board.css has no desktop placement block for the floating panel");
    assert.ok(CSS.includes(".run-task-list-panel { position: fixed; top: 164px; right: calc(440px + 12px); z-index: 8;"),
      "board.css does not pin the desktop panel clear of the inspector column and the header row");
    assert.ok(HTML.includes(".run-task-list-shell { position: fixed; top: 12px; right: 12px;"),
      "dashboard.html does not put the shell top-right of the run view");
  } finally {
    env.restore();
  }
});

test("the run view paints no standalone Tasks button: the panel surfaces from the render cycle", () => {
  const headStart = HTML.indexOf('<div class="meta">');
  const shellStart = HTML.indexOf("<!--run-task-list-panel-->", headStart);
  assert.ok(headStart >= 0 && shellStart > headStart, "the run header markup with the panel shell is missing");
  assert.ok(!HTML.includes('class="tasks"'), "the run view still paints a standalone Tasks button");
  assert.ok(
    /<div class="run-task-list-shell">\s*<div class="run-task-list-panel" id="run-task-list"/.test(HTML),
    "the panel container is not the first child of the shell after the header button removal",
  );
});

test("the regression fixture paints exactly four rows, one per task id, never one per event", async () => {
  const records = recordsPerEvent(FIXTURE.events);
  assert.equal(records.length, 8, "the fixture no longer reports eight task records for four tasks");
  const env = panelEnv(readyPayload(records));
  try {
    loadPanel();
    await autoShowPanel(env);
    const rows = rowCount(env.panel.innerHTML);
    assert.equal(rows, 4, `the panel painted ${rows} rows for four task ids, expected 4`);
    for (const taskId of FIXTURE_IDS) {
      assert.equal(countMatches(env.panel.innerHTML, `<span class="tl-id">${taskId}</span>`), 1,
        `task ${taskId} is listed more than once in the panel`);
    }
    assert.equal(countMatches(env.panel.innerHTML, "<li"), 4, "the panel paints more or fewer list items than rows");
  } finally {
    env.restore();
  }
});

test("the totals line paints the mockup text 4 of 4 completed · 100%", async () => {
  const env = panelEnv(readyPayload(recordsPerEvent(FIXTURE.events)));
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "the ready payload left the panel hidden");
    assert.ok(env.panel.innerHTML.includes("<p class=\"tl-count\">4 of 4 completed · 100%</p>"),
      "the panel totals line does not read the mockup text \"4 of 4 completed · 100%\"");
  } finally {
    env.restore();
  }
});

// T023: the route already reconciles the provider rows into canonical entities (_panel_task_entities,
// board_api.py), so the renderer must print the payload rows one per row and derive the totals line
// from the payload counters alone.
test("the renderer keeps no fold of its own: it paints the payload entities in the order they arrive", () => {
  assert.ok(!PANEL_SOURCE.includes("uniqueRows"), "the renderer still folds the payload rows before painting");
  assert.ok(!PANEL_SOURCE.includes("byTaskId"), "the renderer still rebuilds its own task-id map");
  assert.ok(PANEL_SOURCE.includes("(Array.isArray(p.tasks) ? p.tasks : []).map((row, index) => rowHTML(row, index + 1))"),
    "the rows are not painted straight from the payload entities");
});

test("the painted rows are exactly the payload rows, and the totals line is the payload counters", async () => {
  const env = panelEnv({
    run_id: "run-1", session_id: "sess-1", state: "ready",
    tasks: [
      { task_id: "t-1", title: "Draft", status: "completed" },
      { task_id: "t-2", title: "Review", status: "in_progress" },
      { task_id: "t-3", title: "Ship", status: "pending" },
    ],
    completed_count: 1,
    total_count: 3,
  });
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(rowCount(env.panel.innerHTML), 3, "the panel painted a number of rows other than the payload rows");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">1 of 3 completed · 33%</p>'),
      "the visible totals line does not match the payload completed/total counters");
  } finally {
    env.restore();
  }
});

test("every completed row carries the struck-through class and the title of its task", async () => {
  const env = panelEnv(readyPayload(foldByTaskId(recordsPerEvent(FIXTURE.events))));
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(countMatches(env.panel.innerHTML, '<li class="tl-row tl-completed" data-status="completed">'), 4,
      "the four completed rows do not carry the tl-completed class and their data-status");
    for (const row of foldByTaskId(recordsPerEvent(FIXTURE.events))) {
      assert.equal(countMatches(env.panel.innerHTML, `<span class="tl-title">${row.title}</span>`), 1,
        `the name of task ${row.task_id} is not painted exactly once`);
    }
    assert.ok(CSS.includes(STRIKE_RULE),
      "board.css has no struck-through rule scoped to data-status=completed for a completed task name");
    assert.ok(HTML.includes(STRIKE_RULE),
      "dashboard.html does not mirror the struck-through rule for a completed task name");
  } finally {
    env.restore();
  }
});

// the completed strike of the panel: every text-decoration rule of the task list
function panelStruckRules(css) {
  return css.split("\n").filter((line) => line.includes(".run-task-list-panel") && line.includes("text-decoration"));
}

test("only a row whose data-status attribute says completed is struck, never another status", () => {
  const struck = panelStruckRules(CSS);
  assert.ok(struck.length, "board.css has no text-decoration rule for the task panel, so nothing is struck at all");
  for (const rule of struck) {
    assert.ok(rule.includes('[data-status="completed"]'),
      `the rule "${rule.trim()}" strikes rows without the data-status="completed" guard, so a pending, in_progress, blocked, unknown or cancelled row would be struck through`);
    assert.ok(!rule.includes("#"),
      `the rule "${rule.trim()}" carries a raw color literal instead of a theme token`);
  }
  for (const status of ["pending", "in_progress", "blocked", "unknown", "cancelled", "deleted"]) {
    assert.ok(!CSS.includes(`[data-status="${status}"] .tl-title`),
      `board.css has a title rule for ${status} rows, which could strike them through`);
  }
});

test("an unknown or pending row paints without the completed class and without the check marker", async () => {
  const statuses = ["pending", "in_progress", "blocked", "unknown", "cancelled"];
  const rows = statuses.map((status, index) => ({ task_id: `t-${index}`, title: `${status} work`, status }));
  const env = panelEnv({
    run_id: "run-1", session_id: "sess-1", state: "ready", tasks: rows,
    completed_count: 0, total_count: rows.length,
  });
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(rowCount(env.panel.innerHTML), statuses.length, "the panel did not paint one row per status");
    for (const status of statuses) {
      assert.equal(countMatches(env.panel.innerHTML, `<li class="tl-row" data-status="${status}">`), 1,
        `the ${status} row is not painted with its own data-status attribute`);
    }
    assert.ok(!env.panel.innerHTML.includes("tl-completed"),
      "a row whose data-status is not completed carries the completed strike class");
    assert.ok(!env.panel.innerHTML.includes('<span class="tl-mark"'),
      "a row that is not completed paints the completed check marker");
  } finally {
    env.restore();
  }
});

test("the completed row keeps its status text beside the check mark, the strike lands on the title only", async () => {
  const env = panelEnv(readyPayload(foldByTaskId(recordsPerEvent(FIXTURE.events))));
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(countMatches(env.panel.innerHTML, '<span class="tl-mark" aria-hidden="true">✓</span>'), 4,
      "the completed rows do not each paint the check marker");
    assert.equal(countMatches(env.panel.innerHTML, '<span class="tl-status tl-completed">completed</span>'), 4,
      "the completed rows lost the status text that sits next to the marker");
    for (const rule of panelStruckRules(CSS)) {
      assert.ok(rule.includes(".tl-title") && !rule.includes(".tl-status"),
        `the rule "${rule.trim()}" strikes the status chip instead of the title text`);
    }
  } finally {
    env.restore();
  }
});

test("a task update repaints the row in place: four rows stay four, pending turns to completed", async () => {
  const createEvents = FIXTURE.events.filter((event) => event.seq % 2 === 1);
  const env = panelEnv([
    readyPayload(recordsPerEvent(createEvents)),   // four creates, all pending
    readyPayload(recordsPerEvent(FIXTURE.events)), // the same four tasks, all completed
  ]);
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(rowCount(env.panel.innerHTML), 4, "the panel did not paint one row per created task");
    assert.equal(countMatches(env.panel.innerHTML, '<span class="tl-status tl-pending">pending</span>'), 4,
      "the created tasks are not painted with the pending status chip");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">0 of 4 completed · 0%</p>'),
      "the totals line did not start at 0 of 4 completed");
    env.S.next = 8; // the run-poll cycle delivered the four TaskUpdate events
    env.window.RunTaskListPanel.syncAfterRender();
    await env.settle();
    assert.equal(rowCount(env.panel.innerHTML), 4,
      `the update painted ${rowCount(env.panel.innerHTML)} rows instead of repainting the four in place`);
    assert.equal(countMatches(env.panel.innerHTML, '<span class="tl-status tl-pending">pending</span>'), 0,
      "a row kept the pending status after the task was completed");
    assert.equal(countMatches(env.panel.innerHTML, '<li class="tl-row tl-completed" data-status="completed">'), 4,
      "the updated rows did not turn into completed rows with their data-status");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">4 of 4 completed · 100%</p>'),
      "the totals line did not follow the updated totals");
  } finally {
    env.restore();
  }
});

test("rows are exactly the route's folded entities: the four-row panel equals the four API rows", async () => {
  const records = recordsPerEvent(FIXTURE.events);
  const apiRows = foldByTaskId(records); // one row per task id, the last record winning (board_api.py:1645)
  assert.equal(apiRows.length, 4, "the route folds the fixture into four entity rows");
  const env = panelEnv(readyPayload(records));
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(rowCount(env.panel.innerHTML), apiRows.length,
      `the panel painted ${rowCount(env.panel.innerHTML)} rows for ${apiRows.length} API entity rows`);
  } finally {
    env.restore();
  }
});

test("every row carries its status text and a matching data-status attribute", async () => {
  const env = panelEnv([
    readyPayload(recordsPerEvent(FIXTURE.events.filter((event) => event.seq % 2 === 1))), // pending
    readyPayload(recordsPerEvent(FIXTURE.events)), // then completed
  ]);
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(countMatches(env.panel.innerHTML, '<li class="tl-row" data-status="pending">'), 4,
      "the pending rows do not carry data-status=matching their status text");
    assert.equal(countMatches(env.panel.innerHTML, '<span class="tl-status tl-pending">pending</span>'), 4,
      "the status chip text does not match the data-status attribute");
    env.S.next = 8;
    env.window.RunTaskListPanel.syncAfterRender();
    await env.settle();
    assert.equal(countMatches(env.panel.innerHTML, '<li class="tl-row tl-completed" data-status="completed">'), 4,
      "the updated rows lost their data-status attribute or its canonical value");
  } finally {
    env.restore();
  }
});

test("a row omits the optional fields it does not carry instead of printing them blank", async () => {
  const env = panelEnv({
    run_id: "run-1", session_id: "sess-1", state: "ready", final: true,
    tasks: [{ task_id: "t-9", status: "blocked", provider_fields: { reason: "waiting on task-02" } }],
    completed_count: 0, total_count: 1,
  });
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(rowCount(env.panel.innerHTML), 1, "the blocked row is not painted");
    assert.ok(env.panel.innerHTML.includes('<li class="tl-row" data-status="blocked">'),
      "the row without a completed class has no data-status attribute");
    assert.ok(!env.panel.innerHTML.includes('<span class="tl-title">'), "a row with no title prints a blank title span");
    assert.ok(!env.panel.innerHTML.includes('<span class="tl-desc">'), "a row with no description prints a blank desc span");
    assert.ok(!env.panel.innerHTML.includes('<span class="tl-owner">'), "a row with no owner prints a blank owner span");
    assert.ok(!env.panel.innerHTML.includes('<span class="tl-deps">'), "a row with no dependencies prints a blank deps span");
    assert.ok(env.panel.innerHTML.includes('<span class="tl-blocked">Blocked: waiting on task-02</span>'),
      "the blocked reason the record carries is not painted");
  } finally {
    env.restore();
  }
});

test("provenance prints only when the record names its source, never as an empty source span", async () => {
  const records = recordsPerEvent(FIXTURE.events); // the fixture records carry no source fields
  const bare = panelEnv(readyPayload(records));
  try {
    loadPanel();
    await autoShowPanel(bare);
    assert.equal(rowCount(bare.panel.innerHTML), 4, "the bare fixture rows are not painted");
    assert.equal(countMatches(bare.panel.innerHTML, '<span class="tl-provenance">'), 0,
      "rows print provenance for records whose source the provider never named");
  } finally {
    bare.restore();
  }
  const sourced = records.map((record, index) => ({ ...record, source_kind: "event", source_reference: String(index + 1) }));
  const env = panelEnv(readyPayload(sourced));
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(rowCount(env.panel.innerHTML), 4, "the sourced rows are not painted");
    assert.equal(countMatches(env.panel.innerHTML, '<span class="tl-provenance">via event '), 4,
      "a row carrying a source kind and reference does not print its provenance");
    // task-01 is last named by the seq-2 update event: the folded row keeps that record's source.
    assert.ok(env.panel.innerHTML.includes('<span class="tl-provenance">via event 2</span>'),
      "the provenance span does not name the record the fold kept");
  } finally {
    env.restore();
  }
});

test("a record with one half of the provenance prints that half, not a blank remainder", async () => {
  const env = panelEnv({
    run_id: "run-1", session_id: "sess-1", state: "ready", final: true,
    tasks: [{ task_id: "t-10", status: "pending", source_kind: "artifact", source_reference: "" }],
    completed_count: 0, total_count: 1,
  });
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.ok(env.panel.innerHTML.includes('<span class="tl-provenance">via artifact</span>'),
      "the artifact-only provenance is not painted as just the source kind");
    assert.ok(!env.panel.innerHTML.includes("via artifact "),
      "the missing reference is printed as a blank instead of omitted");
  } finally {
    env.restore();
  }
});

test("the fold button hides the rows but keeps the totals line and the progress bar painted", async () => {
  const env = panelEnv(readyPayload(recordsPerEvent(FIXTURE.events)));
  try {
    loadPanel();
    await autoShowPanel(env);
    env.click(new FakeElement("button", { class: "run-task-list-collapse" }));
    await env.settle();
    assert.ok(env.panel.className.includes("collapsed"), "the fold click did not set the collapsed class");
    assert.equal(env.panel.hidden, false, "the fold closed the panel instead of folding the rows");
    assert.ok(env.panel.innerHTML.includes("4 of 4 completed"), "the totals line vanished behind the fold");
    assert.ok(env.panel.innerHTML.includes('<progress class="tl-progress"'),
      "the progress bar vanished behind the fold");
    assert.ok(CSS.includes(".run-task-list-panel.collapsed ul, .run-task-list-panel.collapsed .tl-provenance { display: none; }"),
      "board.css does not hide the rows of a folded panel");
    assert.ok(HTML.includes(".run-task-list-panel.collapsed ul, .run-task-list-panel.collapsed .tl-provenance { display: none; }"),
      "dashboard.html does not mirror the folded-rows rule");
  } finally {
    env.restore();
  }
});

test("the close button hides the panel and repaints nothing on the way out", async () => {
  const env = panelEnv(readyPayload(recordsPerEvent(FIXTURE.events)));
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "the auto-shown panel did not open before the close");
    const painted = env.panel.setHtmlCalls;
    env.click(new FakeElement("button", { class: "run-task-list-close" }));
    await env.settle();
    assert.equal(env.panel.hidden, true, "the close button left the panel visible");
    assert.equal(env.panel.setHtmlCalls, painted, "closing repainted the panel instead of only hiding it");
  } finally {
    env.restore();
  }
});

test("a closed panel stays closed on an ordinary render cycle and reopens only on a new task event", async () => {
  const env = panelEnv(readyPayload(recordsPerEvent(FIXTURE.events)));
  try {
    loadPanel();
    await autoShowPanel(env);
    env.click(new FakeElement("button", { class: "run-task-list-close" }));
    await env.settle();
    env.window.RunTaskListPanel.syncAfterRender(); // the next render of the same run, no new events
    await env.settle();
    assert.equal(env.panel.hidden, true, "an ordinary render cycle reopened the panel the operator closed");
    env.S.next = env.S.next + 1; // a genuinely new task event arrived
    env.window.RunTaskListPanel.syncAfterRender();
    await env.settle();
    assert.equal(env.panel.hidden, false, "a panel with new task events did not reopen");
    assert.equal(rowCount(env.panel.innerHTML), 4, "the reopened panel did not repaint the four rows");
  } finally {
    env.restore();
  }
});

test("the panel keeps its dialog aria attributes and the counter values of the native progress in step with the rows", async () => {
  const env = panelEnv(readyPayload(foldByTaskId(recordsPerEvent(FIXTURE.events))));
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(env.panel.getAttribute("aria-label"), "Run task list", "the panel has no aria-label");
    assert.equal(env.panel.closest(".run-task-list-shell"), env.shell, "the panel is not the child of the shell");
    assert.ok(env.panel.innerHTML.includes('<progress class="tl-progress" value="4" max="4"'),
      "the native progress does not report 4 of 4 completed");
    assert.ok(env.panel.innerHTML.includes('<span class="tl-mark" aria-hidden="true">✓</span>'),
      "the completed mark is painted without aria-hidden");
  } finally {
    env.restore();
  }
});

test("the dark and light theme rules resolve the panel through the theme tokens", () => {
  assert.ok(CSS.includes(':root[data-theme="dark"] .run-task-list-panel {'),
    "board.css has no dark-theme rule for the floating panel");
  // T036: the panel surfaces and radii come from the shared glass tokens, not a local palette.
  const basePanel = CSS.match(/\.run-task-list-panel \{ background: var\(--glass-surface\); color: var\(--glass-ink\); border: 1px solid var\(--glass-border\); border-radius: var\(--glass-radius\);/);
  assert.ok(basePanel, "the panel base rule does not take the glass surface, border and radius");
  assert.ok(CSS.includes(':root[data-theme="dark"] .run-task-list-panel li.tl-completed[data-status="completed"] .tl-title {'),
    "board.css has no dark-theme rule for a struck-through completed name");
  const panelStart = HTML.indexOf("#run-task-list {");
  const panelRule = HTML.slice(panelStart, HTML.indexOf("}", panelStart));
  assert.ok(panelRule.includes("var(--bg)") && panelRule.includes("var(--line)"),
    "the panel colors of dashboard.html do not come from the theme tokens");
  assert.ok(HTML.includes(':root[data-theme="dark"] {'), "dashboard.html defines no dark theme tokens");
  assert.ok(HTML.includes(':root[data-theme="light"] {'), "dashboard.html defines no light theme tokens");
});

test("the narrow-width media rule repins the panel as a token-only bottom sheet (T025)", () => {
  const sheetBlock = CSS.match(/@media \(max-width: 760px\) \{[^{}]*\.run-task-list-panel \{([^}]*)\}/);
  assert.ok(sheetBlock, "board.css has no @media (max-width: 760px) rule for the panel");
  const sheetProps = sheetBlock[1];
  for (const prop of ["position: fixed", "top: auto", "left: 0", "right: 0", "bottom: 0",
    "max-height: 45vh", "border-radius: 10px 10px 0 0", "box-shadow: 0 -6px 16px var(--shadow)"]) {
    assert.ok(sheetProps.includes(prop), `the bottom sheet rule lacks ${prop}`);
  }
  assert.ok(!/#[0-9a-fA-F]{3,6}/.test(sheetProps), "the bottom sheet rule hardcodes a color");
  const darkPanel = CSS.match(/:root\[data-theme="dark"\] \.run-task-list-panel \{([^}]*)\}/);
  assert.ok(darkPanel, "the dark panel variant is gone from board.css");
  assert.ok(darkPanel[1].includes("var(--line2)"), "the dark variant does not swap the border token");
  assert.ok(!darkPanel[1].includes("box-shadow"),
    "the dark variant overrides the sheet drop, so dark and light diverge at the narrow breakpoint");
});

// T037 responsive placement: the desktop block pins the panel clear of the bands and controls
// (toolbar, timeline, inspector column, #run-stop) and caps its height to the viewport, while
// the 760px rule above turns it into a bottom sheet. A selector overlap with #run-stop would
// make the panel geometry address the stop control, so the placement rules must stay apart.
test("the desktop media rule pins the panel beside the inspector, capped to the viewport (T037)", () => {
  const desktopBlock = CSS.match(/@media \(min-width: 761px\) \{[^{}]*\.run-task-list-panel \{([^}]*)\}/);
  assert.ok(desktopBlock, "board.css has no @media (min-width: 761px) block for the desktop panel");
  const desktopProps = desktopBlock[1];
  for (const prop of ["position: fixed", "top: 164px", "right: calc(440px + 12px)", "z-index: 8",
    "max-width: min(320px, calc(100vw - 464px))",
    "max-height: clamp(120px, 240px, calc(100vh - 176px))"]) {
    assert.ok(desktopProps.includes(prop), `the desktop panel rule lacks ${prop}`);
  }
  assert.ok(!/\.run-task-list-panel[^{}]*#run-stop/.test(CSS),
    "a panel placement selector reaches the stop control, so the panel geometry overlaps #run-stop");
  const sheetProps = CSS.match(/@media \(max-width: 760px\) \{[^{}]*\.run-task-list-panel \{([^}]*)\}/)[1];
  assert.ok(sheetProps.includes("bottom: 0"), "the mobile rule no longer pins the sheet to the bottom edge");
  assert.ok(sheetProps.includes("z-index: 8"), "the bottom sheet has no stacking order above the ledger");
});

// The scroll position inside the panel survives the full rebuild paint() performs when rows
// change (T037): the fake DOM resets scrollTop when innerHTML replaces the children, like the
// browser does, so a paint that does not restore the offset fails here.
test("a row update that rebuilds the panel keeps the scroll position the operator reached (T037)", async () => {
  const first = { run_id: "run-1", session_id: "sess-1", state: "ready",
    tasks: [{ title: "Draft", status: "completed" }], completed_count: 1, total_count: 1 };
  const second = { run_id: "run-1", session_id: "sess-1", state: "ready",
    tasks: [{ title: "Draft", status: "completed" }, { title: "Review", status: "in_progress" }],
    completed_count: 1, total_count: 2 };
  const env = panelEnv([first, second]);
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.ok(env.panel.innerHTML.includes("Draft"), "the first payload did not paint its rows");
    env.panel.scrollTop = 44; // a reader scrolled down the task list
    env.S.next = 8;          // the run-poll cycle delivered a new event (dashboard.html:1064)
    env.window.RunTaskListPanel.syncAfterRender();
    await env.settle();
    assert.ok(env.panel.innerHTML.includes("Review"), "the row update did not rebuild the panel");
    assert.equal(env.panel.scrollTop, 44, "the panel rebuild dropped the scroll position");
  } finally {
    env.restore();
  }
});

test("the container a dashboard render recreates, hidden, gets the scroll position back", async () => {
  const env = panelEnv();
  try {
    loadPanel();
    await autoShowPanel(env);
    env.panel.scrollTop = 44;
    env.scroll(env.panel);
    const fresh = new FakeElement("div", { id: "run-task-list", class: "run-task-list-panel", hidden: true });
    fresh.parent = env.shell;
    env.document.getElementById = (id) => (id === "run-task-list" ? fresh : null);
    env.window.RunTaskListPanel.syncAfterRender();
    await env.settle();
    assert.equal(fresh.hidden, false, "the recreated panel stayed hidden");
    assert.equal(fresh.scrollTop, 44, "the recreated panel jumped back to the top");
  } finally {
    env.restore();
  }
});

// --- T036: the compact panel head, the sync word and the glass styling of the panel ----------

// The three marker regions of dashboard.html: the panel style block (dashboard.html:365-438),
// the toolbar toggle (dashboard.html:1116) and the shell markup the run head emits
// (dashboard.html:1374-1378). Every one of them is stripped while the flag is off, so the off
// page carries no run-task-list text at all. Each step advances pos or breaks, so the loop
// cannot spin.
function markerSections(html) {
  const open = "<!--run-task-list-panel-->";
  const close = "<!--/run-task-list-panel-->";
  const sections = [];
  let pos = 0;
  while (pos < html.length) {
    const start = html.indexOf(open, pos);
    if (start < 0) break;
    const end = html.indexOf(close, start);
    assert.ok(end > start, "a panel marker block is never closed");
    sections.push(html.slice(start, end));
    pos = end + close.length;
  }
  assert.equal(sections.length, 3, "dashboard.html carries the panel markers once per gated block");
  return sections;
}

const PANEL_SECTIONS = markerSections(HTML);

test("the panel markup carries no inline style, no inline handler and no inline script (T036)", () => {
  assert.equal((PANEL_SOURCE.match(/style="/g) || []).length, 0,
    "the panel script emits an inline style attribute");
  assert.equal((PANEL_SOURCE.match(/onclick=/g) || []).length, 0,
    "the panel script emits an inline click handler");
  for (const section of PANEL_SECTIONS) {
    assert.equal((section.match(/style="/g) || []).length, 0,
      "the panel block of dashboard.html carries an inline style attribute");
    assert.equal((section.match(/onclick=/g) || []).length, 0,
      "the panel block of dashboard.html carries an inline click handler");
    assert.ok(!/<script>[^<]/.test(section), "the panel block of dashboard.html carries inline script content");
  }
  assert.ok(!PANEL_SOURCE.includes("text-decoration"),
    "the completed strike is written inline instead of by the CSS rule");
});

test("the head line is built once and holds the title, the sync word and the two controls", () => {
  const count = (pattern) => PANEL_SOURCE.split(pattern).length - 1;
  assert.equal(count('<div class="tl-head">'), 1, "the head line is emitted more than once");
  assert.equal(count('<h2 class="tl-panel-title">'), 1, "the panel title tag is not singular");
  assert.equal(count('<div class="tl-tools">'), 1, "the head tools are not a single container");
  assert.equal(count('<span class="tl-sync tl-sync-'), 1, "the sync word is emitted more than once");
  assert.equal(PANEL_SOURCE.split("return head + `").length - 1, 4,
    "a non-ready state does not put the head line above its own state line");
  assert.ok(PANEL_SOURCE.includes("return `${head}<p class=\"tl-count\""),
    "the ready state paints the totals line without the head line");
});

test("the sync word is one short word per state, keyed in both dictionaries and BUNDLED_EN", () => {
  const syncKeys = ["run_task_list_title", "run_task_list_sync_ready", "run_task_list_sync_loading",
    "run_task_list_sync_unsupported", "run_task_list_sync_error"];
  for (const key of syncKeys) {
    assert.ok(EN[key], `board_i18n_en.json has no key ${key}`);
    assert.ok(RU[key], `board_i18n_ru.json has no key ${key}`);
    assert.ok(I18N_JS.includes(`"${key}"`), `BUNDLED_EN of board_i18n.js has no key ${key}`);
  }
  assert.ok(EN["run_task_list_title"] === "Task list", "the panel title is not the mockup text");
  const words = ["run_task_list_sync_ready", "run_task_list_sync_loading",
    "run_task_list_sync_unsupported", "run_task_list_sync_error"].map((key) => EN[key]);
  assert.equal(new Set(words).size, words.length, "two states share the same sync word");
  for (const word of words) {
    assert.ok(word.split(" ").length <= 3, `the sync word "${word}" is longer than a short state word`);
  }
});

test("a ready panel paints the title, the Synced word and a native progress with the counters", async () => {
  const env = panelEnv(readyPayload(recordsPerEvent(FIXTURE.events)));
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.ok(env.panel.innerHTML.includes('<h2 class="tl-panel-title">Task list</h2>'),
      "the painted panel has no visible title");
    assert.ok(env.panel.innerHTML.includes('<span class="tl-sync tl-sync-ready" aria-live="polite">'),
      "the painted sync indicator is not the ready state of the sync word");
    assert.ok(env.panel.innerHTML.includes("Synced"), "the ready panel paints no sync word");
    assert.ok(env.panel.innerHTML.includes('<progress class="tl-progress" value="4" max="4"'),
      "the painted progress bar is not native with the counter values");
    assert.equal((env.panel.innerHTML.match(/style="/g) || []).length, 0,
      "the painted panel carries an inline style");
  } finally {
    env.restore();
  }
});

test("the head line, the sync dot and the native progress have rules in board.css and its mirror", () => {
  for (const selector of [".tl-head", ".tl-panel-title", ".tl-tools", ".tl-sync", ".tl-sync-dot",
    ".tl-sync-ready", ".tl-sync-loading", ".tl-sync-unsupported", ".tl-sync-error", ".tl-progress"]) {
    assert.ok(CSS.includes(`.run-task-list-panel ${selector}`),
      `board.css has no rule for the panel ${selector}`);
    assert.ok(HTML.includes(`.run-task-list-panel ${selector}`),
      `dashboard.html does not mirror the rule for the panel ${selector}`);
  }
  assert.ok(!CSS.includes("tl-progressfill"), "board.css still styles the removed inline fill");
  assert.ok(!HTML.includes("tl-progressfill"), "dashboard.html still mirrors the removed inline fill");
  assert.ok(!PANEL_SOURCE.includes("tl-progressfill"), "the panel script still emits the inline fill");
});

test("the panel surfaces, borders, radii and text sizes come from the glass tokens (T036)", () => {
  const glassProps = (selector) => {
    const match = CSS.match(new RegExp(`\\.run-task-list-panel ${selector} \\{([^}]*)\\}`));
    assert.ok(match, `board.css has no glass rule for ${selector}`);
    return match[1];
  };
  assert.ok(glassProps(".tl-panel-title").includes("var(--glass-text-md)"),
    "the panel title size is not a glass token");
  assert.ok(glassProps(".tl-sync").includes("var(--glass-text-xs)"),
    "the sync word size is not a glass token");
  assert.ok(glassProps(".tl-status").includes("var(--glass-border)"),
    "the status chip border is not the glass border");
  assert.ok(!/#[0-9a-fA-F]{3,6}/.test(glassProps(".tl-panel-title") + glassProps(".tl-sync")),
    "the head rules hardcode a color");
});

// T038: the keyboard and aria layer of the panel, pinned at the paint level through the shared
// fake DOM: the gate paints the panel only when the flag answers on (the server-side strip of
// the marked block is tested in tests/test_dashboard.py), every panel control is a native
// button with its aria state in every paint state, folding repaints aria-expanded, and Escape
// and an outside click dismiss the panel. Escape's focus hand-back is driven in
// tests/run_task_list.test.js, which already pins both close paths against the same stub.

const READY_FIXTURE = readyPayload(recordsPerEvent(FIXTURE.events));
const NON_READY_PAYLOADS = {
  loading: { run_id: "run-1", session_id: "sess-1", state: "loading" },
  empty: { run_id: "run-1", session_id: "sess-1", state: "empty", provider: "claude", engine: "claude" },
  unsupported: { run_id: "run-1", session_id: "sess-1", state: "unsupported", engine: "shell" },
  error: { run_id: "run-1", session_id: "sess-1", state: "error", error: "adapter timeout" },
};

test("the gate paints the rows on the flag-ON side and nothing on the flag-OFF side (T038)", async () => {
  const off = panelEnv(READY_FIXTURE, null, { flagOff: true });
  try {
    loadPanel();
    await autoShowPanel(off);
    assert.equal(off.panel.hidden, true, "the panel surfaced with run_task_list_panel off");
    assert.equal(off.panel.innerHTML, "", "the flag-off path painted panel markup into the hidden container");
    assert.equal(off.taskFetches(), 0, "the flag-off path fetched task rows before the gate closed the panel");
  } finally {
    off.restore();
  }
  const on = panelEnv(READY_FIXTURE);
  try {
    loadPanel();
    await autoShowPanel(on);
    assert.equal(on.panel.hidden, false, "the flag-on panel did not paint");
    assert.ok(on.panel.innerHTML.includes('<ul class="tl-rows" id="run-task-list-rows">'),
      "the flag-on panel painted no rows container the aria-controls can name");
    assert.ok(on.panel.innerHTML.includes('<p class="tl-count">4 of 4 completed · 100%</p>'),
      "the flag-on panel painted no ready totals line");
  } finally {
    on.restore();
  }
});

test("the fold and close controls are native buttons with their aria state in every paint state (T038)", async () => {
  for (const [state, payload] of Object.entries(NON_READY_PAYLOADS)) {
    const env = panelEnv(payload);
    try {
      loadPanel();
      await autoShowPanel(env);
      assert.ok(env.panel.innerHTML.includes(`<p class="tl-state tl-${state}"`),
        `the ${state} payload painted no state line of its own`);
      assert.ok(env.panel.innerHTML.includes('<button type="button" class="run-task-list-collapse" aria-expanded="true">'),
        `the fold button of the ${state} panel is not a native button with its expanded state`);
      assert.ok(!env.panel.innerHTML.includes('aria-controls="run-task-list-rows"'),
        `the ${state} panel names a rows container it never paints`);
      assert.ok(env.panel.innerHTML.includes(`<span class="tl-sync tl-sync-${state}" aria-live="polite">`),
        `the sync word of the ${state} panel is not announced through aria-live`);
      assert.ok(env.panel.innerHTML.includes('<button type="button" class="run-task-list-close">Close task list</button>'),
        `the close button of the ${state} panel lost its accessible name`);
      // Each state also gets its own CSS rule, so the four lines are told apart by more than
      // their text (T038 criterion 3).
      const rule = CSS.match(new RegExp(`\\.run-task-list-panel \\.tl-${state} \\{([^}]*)\\}`));
      assert.ok(rule, `board.css has no rule of its own for the ${state} state line`);
      assert.notEqual(rule[1].trim(), "", `the ${state} state line carries no style of its own`);
    } finally {
      env.restore();
    }
  }
});

test("folding the rows repaints aria-expanded false while the ready panel stays open (T038)", async () => {
  const env = panelEnv(READY_FIXTURE);
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.ok(env.panel.innerHTML.includes('aria-expanded="true" aria-controls="run-task-list-rows"'),
      "the fold button of the ready panel paints no expanded state or names no rows it hides");
    env.click(new FakeElement("button", { class: "run-task-list-collapse" }));
    await env.settle();
    assert.ok(env.panel.className.includes("collapsed"), "the fold click set no collapsed class");
    assert.equal(env.panel.hidden, false, "the fold hid the panel instead of folding the rows");
    assert.ok(env.panel.innerHTML.includes('aria-expanded="false" aria-controls="run-task-list-rows"'),
      "the fold button did not repaint aria-expanded with the collapsed rows");
    assert.ok(env.panel.innerHTML.includes('<progress class="tl-progress" value="4" max="4" aria-label="Task progress">'),
      "the header repaint lost the aria-label of the progress bar");
  } finally {
    env.restore();
  }
});

test("Escape and an outside click dismiss the panel, a click on panel markup does not (T038)", async () => {
  const env = panelEnv(READY_FIXTURE);
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "the panel did not surface before the dismiss tests");
    env.click(new FakeElement("div", { class: "run-view-body" }));
    await env.settle();
    assert.equal(env.panel.hidden, true, "a click outside the panel left it open");
    env.S.next = env.S.next + 1; // a genuinely new task event, so the dismissed panel reopens
    env.window.RunTaskListPanel.syncAfterRender();
    await env.settle();
    assert.equal(env.panel.hidden, false, "the panel did not reopen for the Escape test");
    const inside = new FakeElement("li", { class: "tl-row" });
    inside.parent = env.panel;
    env.click(inside);
    await env.settle();
    assert.equal(env.panel.hidden, false, "a click on panel markup closed the panel");
    env.keydown("Escape");
    await env.settle();
    assert.equal(env.panel.hidden, true, "Escape left the panel open");
  } finally {
    env.restore();
  }
});

test("the panel controls get a focus outline and the toolbar toggle opens on its aria state (T038)", () => {
  const focusRule = ".run-task-list-panel :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }";
  assert.ok(CSS.includes(focusRule), "board.css gives the panel controls no visible focus outline");
  assert.ok(HTML.includes(focusRule), "dashboard.html does not mirror the focus outline rule");
  assert.ok(HTML.includes('#run-task-list-toggle[aria-expanded="true"]'),
    "the toolbar toggle styles its open state on a class instead of its aria-expanded state");
  assert.ok(HTML.includes('<button type="button" id="run-task-list-toggle" aria-controls="run-task-list" aria-expanded="false">'),
    "the toolbar toggle button ships without aria-controls and its closed aria-expanded state");
  // The toggle sits inside its own marker pair: the flag-off page build strips every marked
  // region, so with the gate off the toolbar paints no task-list control (T038 criterion 2).
  assert.ok(HTML.includes('<!--run-task-list-panel-->${window.RunTaskListPanel ? `<button type="button" id="run-task-list-toggle"'),
    "the toolbar toggle is outside the marker block, so the flag-off page still paints it");
});

// The panel is see-through until the operator works in it: a press inside the shell marks it
// active (opaque), a press anywhere else clears the mark, and the CSS gives the two looks.
test("the panel turns opaque on a press inside it and see-through again on a press outside", async () => {
  const env = panelEnv([{ run_id: "run-1", session_id: "sess-1", state: "ready",
    tasks: [{ title: "Draft", status: "completed" }], completed_count: 1, total_count: 1 }]);
  try {
    loadPanel();
    await autoShowPanel(env);
    env.press(env.panel);
    assert.ok(env.shell.classList.contains("tl-active"), "a press inside the panel did not mark it active");
    env.press(new FakeElement("div", { class: "elsewhere" }));
    assert.ok(!env.shell.classList.contains("tl-active"), "a press outside the panel kept it active");
  } finally {
    env.restore();
  }
});

test("dashboard.html gives the panel a see-through look and an opaque active look", () => {
  assert.ok(/\.run-task-list-shell #run-task-list \{[^}]*color-mix\(in srgb, var\(--bg\)/.test(HTML),
    "the idle panel has no see-through background");
  assert.ok(/\.run-task-list-shell\.tl-active #run-task-list \{ background: var\(--bg\);/.test(HTML),
    "the active panel is not opaque");
});

test("a drag that loses its pointerup ends on the next move without a button or on window blur", () => {
  assert.ok(/e\.buttons === 0/.test(PANEL_SOURCE), "a move with no button pressed does not end the drag");
  assert.ok(PANEL_SOURCE.includes('window.addEventListener("blur", stop)'), "a window blur does not end the drag");
  assert.ok(PANEL_SOURCE.includes("if (endDrag) endDrag();"), "a new drag does not end the old one first");
});

// The shell is written into #head by every render; #head has a backdrop-filter, which makes it the
// containing block of the fixed shell (the panel was clipped by the page frame and painted under the
// timeline). After each render the fresh shell is moved to <body> and the copy an earlier render left
// there is dropped.
test("a render moves the fresh shell to the body and drops the shell an earlier render left there", async () => {
  const env = panelEnv([{ run_id: "run-1", session_id: "sess-1", state: "ready",
    tasks: [{ title: "Draft", status: "completed" }], completed_count: 1, total_count: 1 }]);
  try {
    loadPanel();
    await autoShowPanel(env);
    const body = { appended: [], appendChild(node) { node.parentNode = body; this.appended.push(node); } };
    const fresh = env.shell;
    fresh.parentNode = { tag: "head" };
    const stale = { parentNode: body, removed: false, remove() { this.removed = true; } };
    globalThis.document.body = body;
    globalThis.document.querySelectorAll = (selector) => (selector === ".run-task-list-shell" ? [fresh, stale] : []);
    env.window.RunTaskListPanel.syncAfterRender();
    assert.deepEqual(body.appended, [fresh], "the fresh shell was not moved to the body");
    assert.ok(stale.removed, "the shell of the earlier render stayed on the page");
    env.window.RunTaskListPanel.syncAfterRender();
    assert.equal(body.appended.length, 1, "a shell already on the body was moved again");
  } finally {
    delete globalThis.document.body;
    env.restore();
  }
});
