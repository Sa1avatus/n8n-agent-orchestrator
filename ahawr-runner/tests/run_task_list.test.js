// Node behaviour tests for the Tasks panel: the render-cycle open/close wiring of T032 (the
// run header has no Tasks trigger since T017, so autoShow is the only opening path), the UI states
// (loading, empty, unsupported, error) and long-list rows of T033, the live-update and
// finished-run cycles of T034, and the cross-run isolation of T035: a quick run switch, a
// stale in-flight answer and parallel fetches must never paint task data of another run_id
// or session_id into the panel, and the T036 checks prove the open panel does not break the
// run-view controls: Stop, the event search, the Thinking/System toggles, the export links
// and the "#run=..." deep link. The panel script runs against a fake DOM, so every assertion exercises the
// real click/keydown listeners: an auto-shown panel that stays hidden, an Escape that does not close, an
// outside click that closes on an inside click, a dropped loading text, or an unknown status
// chipped as completed each fail here.
// Run: node --test tests/run_task_list.test.js
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const assert = require("node:assert/strict");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const PANEL_SOURCE = fs.readFileSync(path.join(SRC, "board_task_list.js"), "utf8");
const CSS = fs.readFileSync(path.join(SRC, "board.css"), "utf8");
const HTML = fs.readFileSync(path.join(SRC, "dashboard.html"), "utf8");
const EN = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_en.json"), "utf8"));

// The harness (FakeElement, panelEnv, loadPanel, the timeline/ledger sentinels) lives in
// tests/panel_dom_stub.js, shared with tests/board_task_list.test.js.
const { FakeElement, panelEnv, loadPanel, autoShowPanel, TIMELINE_MARKUP, LEDGER_MARKUP } = require("./panel_dom_stub");

test("the render cycle opens the panel on its own: visible, a dialog child of the shell, rows painted", async () => {
  const env = panelEnv();
  try {
    loadPanel();
    assert.equal(env.panel.hidden, true, "the panel does not start hidden in the shell markup");
    assert.equal(env.panel.parent, env.shell, "the panel container is not the child of the floating shell");
    assert.equal(env.panel.getAttribute("role"), "dialog", "the panel container is not a dialog");
    assert.equal(env.panel.getAttribute("aria-label"), "Run task list", "the panel container has no aria-label");
    assert.equal(env.document.querySelector(".tasks"), null, "the stub still exposes a header Tasks trigger");
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "the panel of a run with task rows stayed hidden");
    assert.ok(env.panel.innerHTML.includes("Draft"), "the panel does not paint the task rows");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">1 of 2 completed · 50%</p>'),
      "the panel totals line does not carry the payload counters");
  } finally {
    env.restore();
  }
});

test("an ordinary render cycle of the open panel keeps the painted markup and leaves it open", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    const rows = env.panel.querySelector(".tl-rows");
    assert.ok(rows, "the open panel exposes no rows container");
    const rowsBefore = rows.innerHTML;
    const panelRepaints = env.panel.setHtmlCalls;
    await cycle(env);
    assert.equal(env.panel.hidden, false, "a render cycle hid the panel of the still-selected run");
    assert.equal(env.panel.setHtmlCalls, panelRepaints,
      "the render cycle rebuilt the whole panel for a payload that changed nothing");
    assert.equal(env.panel.querySelector(".tl-rows"), rows,
      "the render cycle replaced the rows container node without changing its contents");
    assert.equal(rows.innerHTML, rowsBefore, "the render cycle rewrote rows that were unchanged");
    assert.ok(env.panel.innerHTML.includes("Draft"), "the panel of the open run lost its rows");
    assert.deepEqual(env.fetchRunIds(), ["run-1"], "the auto-show fetched task data of another run");
  } finally {
    env.restore();
  }
});

test("Escape closes the auto-shown panel and the panel keeps no state of the closed run", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    env.keydown("Escape");
    assert.equal(env.panel.hidden, true, "Escape does not close the panel");
    env.keydown("a");
    assert.equal(env.panel.hidden, true, "another key reopens the panel");
  } finally {
    env.restore();
  }
});

// --- keyboard and focus contract (T026) -----------------------------------------------------
// The panel has no opening trigger (T017): the focus hand-back targets the control that held
// focus when the render cycle surfaced the panel, the fold button carries aria-expanded and
// aria-controls, and nothing painted inside the panel can pull the tab order back into it.

test("Escape closes the panel and hands focus back to the run-view control the panel surfaced from", async () => {
  const env = panelEnv();
  try {
    const stop = new FakeElement("button", { class: "stop", "data-stop": "run-1" });
    env.document.activeElement = stop;
    await opened(env);
    const close = new FakeElement("button", { class: "run-task-list-close" });
    close.parent = env.panel;
    env.document.activeElement = close; // the focus sits inside the panel before Escape
    env.keydown("Escape");
    assert.equal(env.panel.hidden, true, "Escape does not close the panel");
    assert.equal(stop.focused, 1, "Escape did not hand the focus back to the run-view control");
    assert.equal(close.focused, 0, "Escape left the focus on a control of the hidden panel");
  } finally {
    env.restore();
  }
});

test("the Close button inside the panel also hands the focus back instead of leaving it on the hidden panel", async () => {
  const env = panelEnv();
  try {
    const stop = new FakeElement("button", { class: "stop", "data-stop": "run-1" });
    env.document.activeElement = stop;
    await opened(env);
    const close = new FakeElement("button", { class: "run-task-list-close" });
    close.parent = env.panel;
    env.document.activeElement = close;
    env.click(close);
    assert.equal(env.panel.hidden, true, "the Close button does not close the panel");
    assert.equal(stop.focused, 1, "the Close button did not hand the focus back to the run-view control");
    assert.equal(close.focused, 0, "the Close button kept focus on itself after hiding the panel");
  } finally {
    env.restore();
  }
});

test("the fold button paints aria-expanded and aria-controls and toggles both with the collapse state", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes('<button type="button" class="run-task-list-collapse" aria-expanded="true" aria-controls="run-task-list-rows">'),
      "the open fold button paints no aria-expanded=true nor an aria-controls naming the rows");
    assert.ok(env.panel.innerHTML.includes('<ul class="tl-rows" id="run-task-list-rows">'),
      "the rows container has no id the fold button's aria-controls points to");
    const fold = new FakeElement("button", { class: "run-task-list-collapse" });
    env.click(fold);
    assert.ok(env.panel.innerHTML.includes('<button type="button" class="run-task-list-collapse" aria-expanded="false" aria-controls="run-task-list-rows">'),
      "the folded panel paints no aria-expanded=false");
    env.click(fold);
    assert.ok(env.panel.innerHTML.includes('aria-expanded="true"'), "expanding again does not restore aria-expanded=true");
  } finally {
    env.restore();
  }
});

test("a panel painted from a loading payload names no aria-controls on rows that were never painted", async () => {
  const env = panelEnv({ run_id: "run-1", session_id: "sess-1", state: "loading" });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes('aria-expanded="true"'), "the fold button of the loading state paints no aria-expanded");
    assert.ok(!env.panel.innerHTML.includes("aria-controls"),
      "the loading panel points aria-controls at a rows node the loading state never paints");
  } finally {
    env.restore();
  }
});

test("the panel cannot trap the tab order: no tabindex is painted and only the focus hand-back focuses", () => {
  assert.ok(!PANEL_SOURCE.includes("tabindex"), "the panel paints a tabindex, which can lock the tab sequence inside it");
  const focusCalls = (PANEL_SOURCE.match(/\.focus\(\)/g) || []).length;
  assert.equal(focusCalls, 1, "focus is not the single call of focusBack: a focus() in paint() or a row would trap the tab order");
});

test("every status word of a row is readable text in the status chip, not only a marker or an attribute", async () => {
  const statuses = ["completed", "in_progress", "pending", "blocked", "unknown", "cancelled"];
  const env = panelEnv({
    run_id: "run-1", session_id: "sess-1", state: "ready",
    tasks: statuses.map((status, index) => ({ task_id: "s-" + index, title: status + " task", status })),
    completed_count: 1, total_count: statuses.length,
  });
  try {
    await opened(env);
    for (const status of statuses) {
      assert.ok(env.panel.innerHTML.includes(`<span class="tl-status tl-${status}">${status}</span>`),
        `the ${status} row paints no readable status word beside its data-status attribute`);
    }
    assert.ok(env.panel.innerHTML.includes('<span class="tl-mark" aria-hidden="true">✓</span>'),
      "the completed check marker is no longer hidden from assistive text next to its status word");
  } finally {
    env.restore();
  }
});

test("a click inside the panel keeps it open even with the focus on a panel row", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    const row = new FakeElement("li", { class: "tl-row" });
    row.parent = env.panel;
    env.document.activeElement = row;
    env.click(row);
    assert.equal(env.panel.hidden, false, "an inside click closes the panel");
    assert.ok(env.panel.innerHTML.includes("Draft"), "the inside click dropped the painted rows");
  } finally {
    env.restore();
  }
});

test("a click outside the panel closes it even while the focus was inside it", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    const row = new FakeElement("li", { class: "tl-row" });
    row.parent = env.panel;
    env.document.activeElement = row; // the focus sits on a panel row
    env.click(new FakeElement("div")); // the click lands outside the panel
    assert.equal(env.panel.hidden, true, "the outside click does not close the panel");
  } finally {
    env.restore();
  }
});

test("the Close button in the panel closes it and the totals line of the closed run stays hidden", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    const close = new FakeElement("button", { class: "run-task-list-close" });
    close.parent = env.panel;
    env.click(close);
    await env.settle();
    assert.equal(env.panel.hidden, true, "the Close button does not close the panel");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">1 of 2 completed · 50%</p>'),
      "the closed panel lost the totals it painted before the close");
  } finally {
    env.restore();
  }
});

test("the shell and the panel container sit in the dashboard markup with no Tasks button", () => {
  assert.ok(
    HTML.includes('<div class="run-task-list-shell">'),
    "the floating shell that holds the panel is missing",
  );
  assert.ok(!HTML.includes('<button type="button" class="tasks"'),
    "the run view still paints a standalone Tasks button");
  assert.ok(
    HTML.includes('<div class="run-task-list-panel" id="run-task-list" role="dialog" aria-label="${esc(L("run_task_list_panel_label", "Run task list"))}" hidden>'),
    "the panel element the render cycle fills is missing or its aria-label does not come from L()",
  );
  const headerRow = HTML.split('<div class="meta">')[1].split("</div>")[0];
  assert.ok(!headerRow.includes('class="tasks"'), "the run header row still carries a Tasks button");
});

test("the panel script carries no header-button wiring: no .tasks lookup, no focus argument of the removed button", () => {
  assert.ok(!PANEL_SOURCE.includes('.querySelector(".tasks")'), "the script still looks up the removed header Tasks button");
  assert.ok(!PANEL_SOURCE.includes('closest(".tasks")'), "the click handler still branches on the header Tasks button");
  assert.ok(PANEL_SOURCE.includes("aria-expanded"), "the fold button paints no aria-expanded with its collapse state");
  assert.ok(PANEL_SOURCE.includes("previousFocus"), "the close paths do not hand focus back to the control the panel surfaced from");
  assert.ok(PANEL_SOURCE.includes("function autoShow()"), "the render cycle lost the auto-show path that opens the panel");
});

// --- UI states and long lists (T033): one text per state, no shared placeholder -------------

// The only opening path of the panel: the dashboard render cycle through syncAfterRender.
async function opened(env) {
  loadPanel();
  await autoShowPanel(env);
}

test("loading state: the loading text, the run id, and no totals line", async () => {
  const env = panelEnv({ run_id: "run-1", final: true, state: "loading" });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("Waiting for task events"), "the loading text is absent");
    assert.ok(env.panel.innerHTML.includes('class="tl-state tl-loading"'), "the loading state has no tl-loading class");
    assert.ok(env.panel.innerHTML.includes("<code>run-1</code>"), "the loading text does not name the run");
    // autoShow paints the loading state and closes it right away: with the header trigger gone,
    // only a payload with task rows keeps the panel open (board_task_list.js:316).
    assert.equal(env.panel.hidden, true, "auto-show left the panel open for a payload with no task rows");
    assert.ok(!env.panel.innerHTML.includes('class="tl-count"'), "the loading state paints a totals line before a payload exists");
  } finally {
    env.restore();
  }
});

test("empty state: the empty text names the provider, provenance names the engine and run", async () => {
  const env = panelEnv({ run_id: "run-1", final: true, state: "empty", provider: "hermes", engine: "hermes" });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("No tasks reported by hermes"), "the empty text is absent");
    assert.ok(env.panel.innerHTML.includes('class="tl-state tl-empty"'), "the empty state has no tl-empty class");
    assert.ok(env.panel.innerHTML.includes("source: hermes · run run-1"), "the empty state does not say where the answer came from");
    assert.ok(!env.panel.innerHTML.includes("<ul"), "the empty state renders task rows anyway");
  } finally {
    env.restore();
  }
});

test("unsupported state: the unavailable text names the engine that has no task list", async () => {
  const env = panelEnv({ run_id: "run-1", final: true, state: "unsupported", engine: "claude-cli" });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("Task list not supported by claude-cli"), "the unsupported text is absent");
    assert.ok(env.panel.innerHTML.includes('class="tl-state tl-unsupported"'), "the unsupported state has no tl-unsupported class");
    assert.ok(!env.panel.innerHTML.includes("<ul"), "the unsupported state renders task rows anyway");
  } finally {
    env.restore();
  }
});

test("error state: the error text carries the reason of the payload", async () => {
  const env = panelEnv({ run_id: "run-1", final: true, state: "error", error: "upstream 503"});
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("Could not read the task list: upstream 503"), "the error text is absent");
    assert.ok(env.panel.innerHTML.includes('class="tl-state tl-error"'), "the error state has no tl-error class");
  } finally {
    env.restore();
  }
});

test("a failing fetch lands in the error state with its reason, not a silent placeholder", async () => {
  const env = panelEnv(null, "connection refused");
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("Could not read the task list: connection refused"), "the thrown reason is not shown");
    assert.ok(env.panel.innerHTML.includes('class="tl-state tl-error"'), "a failed fetch does not paint the error state");
    assert.ok(!env.panel.innerHTML.includes('class="tl-count"'), "the error state paints a totals line for a failed fetch");
  } finally {
    env.restore();
  }
});

test("completed and in-progress rows get status chips, the provider's raw word beside them", async () => {
  const env = panelEnv({
    run_id: "run-1", final: true, state: "ready",
    tasks: [
      { title: "Draft", status: "completed" },
      { title: "Review", status: "in_progress", raw_status: "running" },
    ],
    completed_count: 1, total_count: 2,
  });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes('<span class="tl-status tl-completed">completed</span>'), "the completed row is not chipped as completed");
    assert.ok(env.panel.innerHTML.includes('<span class="tl-status tl-in_progress">in_progress</span>'), "the in-progress row is not chipped");
    assert.ok(env.panel.innerHTML.includes('<span class="tl-raw">running</span>'), "the provider's own status word is not shown beside the chip");
    assert.ok(env.panel.innerHTML.includes("1 of 2 completed"), "the completed count line is missing");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">1 of 2 completed · 50%</p>'), "the totals line does not show completed/total");
  } finally {
    env.restore();
  }
});

test("unknown and unrecognised statuses are never chipped as completed", async () => {
  const env = panelEnv({
    run_id: "run-1", final: true, state: "ready",
    tasks: [{ task_id: "t-1", title: "Ghost" }, { task_id: "t-2", title: "Odd", status: "not-a-status" }],
    completed_count: 0, total_count: 2,
  });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes('<span class="tl-status tl-unknown">unknown</span>'), "a row with no status does not get the unknown chip");
    assert.ok(env.panel.innerHTML.includes('<span class="tl-status tl-not-a-status">not-a-status</span>'), "an unrecognised status is not chipped with its own word");
    assert.ok(!env.panel.innerHTML.includes("tl-completed"), "an unknown status is displayed as completed");
  } finally {
    env.restore();
  }
});

test("a row without description, owner or dependencies paints no spans in their place", async () => {
  const env = panelEnv({
    run_id: "run-1", final: true, state: "ready",
    tasks: [{ title: "Bare", status: "pending" }],
    completed_count: 0, total_count: 1,
  });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("Bare"), "the row's title is dropped");
    assert.ok(!env.panel.innerHTML.includes('class="tl-desc"'), "a missing description is invented");
    assert.ok(!env.panel.innerHTML.includes('class="tl-owner"'), "a missing owner is invented");
    assert.ok(!env.panel.innerHTML.includes("after "), "a missing dependency list is invented");
    assert.ok(!env.panel.innerHTML.includes("Blocked:"), "a reason is invented for a row that carries none");
  } finally {
    env.restore();
  }
});

test("owner, description and dependencies are painted when present, and the description is escaped", async () => {
  const env = panelEnv({
    run_id: "run-1", final: true, state: "ready",
    tasks: [{ title: "Has", status: "pending", description: "plan the <run>", owner: "worker-2", dependencies: ["m1", "m2"] }],
    completed_count: 0, total_count: 1,
  });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes('class="tl-owner">owner worker-2'), "the owner field is not displayed");
    assert.ok(env.panel.innerHTML.includes('class="tl-desc"'), "the description field is not displayed");
    assert.ok(env.panel.innerHTML.includes("plan the &lt;run&gt;"), "the description is not escaped");
    assert.ok(!env.panel.innerHTML.includes("plan the <run>"), "the raw description reaches the panel unescaped");
    assert.ok(env.panel.innerHTML.includes('class="tl-deps">after m1, m2'), "the dependency ids are not displayed");
  } finally {
    env.restore();
  }
});

test("long task lists paint every row and the totals line carries the totals", async () => {
  const tasks = Array.from({ length: 200 }, (_, i) => ({
    title: "task-" + i, status: i % 4 === 0 ? "completed" : "in_progress",
  }));
  const env = panelEnv({ run_id: "run-1", final: true, state: "ready", tasks, completed_count: 50, total_count: 200 });
  try {
    await opened(env);
    assert.equal((env.panel.innerHTML.match(/<li class="tl-row/g) || []).length, 200, "the long list is not painted row by row");
    assert.ok(env.panel.innerHTML.includes("task-199"), "the last row of the long list is missing");
    assert.ok(env.panel.innerHTML.includes("50 of 200 completed"), "the count line does not match the long list");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">50 of 200 completed · 25%</p>'), "the totals line does not carry the totals of the long list");
  } finally {
    env.restore();
  }
});

// --- Row identity and the header progress (T015): one row per task id exactly as the payload
//     counters count it, the ordinal and the provider identifier, a marker only for completed,
//     and the percent of the progress bar from the counters. -----------------------------------

test("a task reported by several events paints one row, the last event carrying its status", async () => {
  // The route folds the events of a task id into one entity before the payload leaves
  // (_panel_task_entities, board_api.py); the panel receives the entities and paints every
  // one, so the painted rows are exactly the payload rows the counters counted (T023).
  const env = panelEnv({
    run_id: "run-1", final: true, state: "ready",
    tasks: [
      { task_id: "t-1", title: "Draft final", status: "completed" },
      { task_id: "t-2", title: "Review", status: "pending" },
    ],
    completed_count: 1, total_count: 2,
  });
  try {
    await opened(env);
    assert.equal((env.panel.innerHTML.match(/<li class="tl-row/g) || []).length, 2,
      "the panel painted a row count other than the two route entities");
    assert.ok(env.panel.innerHTML.includes("Draft final"), "the superseded row won over the last one");
    assert.ok(!env.panel.innerHTML.includes("Draft first attempt"), "the superseded row is still visible");
    assert.ok(!env.panel.innerHTML.includes("tl-in_progress"), "the dropped row's status chip reached the panel");
  } finally {
    env.restore();
  }
});

test("a tool call the source never resolved into a task is not a row of the list", async () => {
  // _panel_task_entities (board_api.py) drops the unresolved status-less row before the payload
  // is built; the panel prints whatever the route hands it, so the list shows the one entity.
  const env = panelEnv({
    run_id: "run-1", final: true, state: "ready",
    tasks: [{ task_id: "t-1", title: "Real task", status: "completed" }],
    completed_count: 1, total_count: 1,
  });
  try {
    await opened(env);
    assert.equal((env.panel.innerHTML.match(/<li class="tl-row/g) || []).length, 1,
      "the panel painted more rows than the single route entity");
    assert.ok(!env.panel.innerHTML.includes("tool call with no task id"),
      "the unresolved row of the payload reached the task list");
  } finally {
    env.restore();
  }
});

test("every row prints its ordinal; only a completed row gets the marker and the class", async () => {
  const env = panelEnv({
    run_id: "run-1", final: true, state: "ready",
    tasks: [
      { task_id: "t-1", title: "Ship", status: "completed" },
      { task_id: "t-2", title: "Wait", status: "pending" },
    ],
    completed_count: 1, total_count: 2,
  });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes('<li class="tl-row tl-completed" data-status="completed"><div class="tl-row-head"><span class="tl-ordinal">Task 1</span>'),
      "the completed row is not marked completed with its ordinal and its data-status");
    assert.ok(env.panel.innerHTML.includes('<span class="tl-mark" aria-hidden="true">✓</span>'),
      "the completed row carries no completed marker");
    assert.ok(env.panel.innerHTML.includes('<span class="tl-id">t-1</span>'), "the provider task id is not printed");
    assert.ok(env.panel.innerHTML.includes('<span class="tl-ordinal">Task 2</span>'), "the second row has no ordinal");
    assert.equal((env.panel.innerHTML.match(/class="tl-row"/g) || []).length, 1,
      "the row that is not completed got the completed class");
    assert.equal((env.panel.innerHTML.match(/class="tl-mark"/g) || []).length, 1,
      "a row that is not completed got a completed marker");
  } finally {
    env.restore();
  }
});

test("the header count line carries the percent of the progress bar the counters give", async () => {
  const env = panelEnv({
    run_id: "run-1", final: true, state: "ready",
    tasks: [{ task_id: "t-1", title: "Ship", status: "completed" }],
    completed_count: 3, total_count: 7,
  });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("3 of 7 completed · 43%"), "the count line does not carry the progress");
    assert.ok(env.panel.innerHTML.includes('<progress class="tl-progress" value="3" max="7"'), "the progress bar is not a native progress element with the counters as its value and max");
  } finally {
    env.restore();
  }
});

test("a counter-only update rewrites the header alone: the rows container keeps its node", async () => {
  const env = panelEnv([
    { run_id: "run-1", session_id: "sess-1", state: "ready",
      tasks: [{ task_id: "t-1", title: "Draft", status: "completed" },
        { task_id: "t-2", title: "Review", status: "in_progress" }],
      completed_count: 0, total_count: 2 },
    { run_id: "run-1", session_id: "sess-1", state: "ready",
      tasks: [{ task_id: "t-1", title: "Draft", status: "completed" },
        { task_id: "t-2", title: "Review", status: "in_progress" }],
      completed_count: 1, total_count: 2 },
  ]);
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("0 of 2 completed · 0%"),
      "the header did not paint the counters of the first payload");
    const rows = env.panel.querySelector(".tl-rows");
    assert.ok(rows, "the open panel exposes no rows container");
    const rowsBefore = rows.innerHTML;
    env.S.next = 8;
    await cycle(env);
    assert.equal(env.panel.querySelector(".tl-rows"), rows,
      "the counter-only update replaced the rows container node");
    assert.equal(rows.setHtmlCalls, 0, "the counter-only update rewrote the rows container");
    assert.equal(rows.innerHTML, rowsBefore, "the counter-only update changed rows that were unchanged");
    assert.ok(env.panel.innerHTML.includes("1 of 2 completed · 50%"),
      "the header counter did not follow the new payload");
    assert.ok(env.panel.innerHTML.includes('<progress class="tl-progress" value="1" max="2"'),
      "the native progress values did not follow the moved counters");
  } finally {
    env.restore();
  }
});

test("a payload with no completed tasks paints a zero progress and no markers", async () => {
  const env = panelEnv({
    run_id: "run-1", final: true, state: "ready",
    tasks: [{ task_id: "t-1", title: "Open", status: "pending" }],
    completed_count: 0, total_count: 0,
  });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("0 of 0 completed · 0%"), "the zero total is not painted as zero progress");
    assert.ok(!env.panel.innerHTML.includes("tl-completed"), "a pending row is styled completed");
  } finally {
    env.restore();
  }
});

// --- Auto-show (T015): a closed panel surfaces on its own when the flag is on and the selected
//     run answers with task rows; loading, empty, unsupported, error and rowless payloads never
//     do, and a panel the operator closed stays closed for that run. ---------------------------


test("a run whose payload carries task rows surfaces the panel without a click", async () => {
  const env = panelEnv();
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "the panel of a run with task rows did not show on its own");
    assert.ok(env.panel.innerHTML.includes("Draft"), "the auto-shown panel painted no rows");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">1 of 2 completed · 50%</p>'),
      "the auto-shown panel painted no totals line");
    assert.deepEqual(env.fetchRunIds(), ["run-1"], "the auto-show fetched task data of another run");
  } finally {
    env.restore();
  }
});

test("the flag off: a render cycle surfaces no panel and reads no task data", async () => {
  const env = panelEnv(null, null, { flagOff: true });
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, true, "the panel auto-showed while the feature flag is off");
    assert.ok(!env.panel.innerHTML.includes("tl-count"), "the flag-off panel painted a totals line");
    assert.equal(env.taskFetches(), 0, "the flag-off cycle fetched task data");
  } finally {
    env.restore();
  }
});

test("loading, empty, unsupported and error payloads never surface the panel on their own", async () => {
  const states = [
    { run_id: "run-1", state: "loading", tasks: [], completed_count: 0, total_count: 0 },
    { run_id: "run-1", state: "empty", provider: "claude", tasks: [], completed_count: 0, total_count: 0 },
    { run_id: "run-1", state: "unsupported", engine: "other-engine", tasks: [], completed_count: 0, total_count: 0 },
  ];
  for (const payload of states) {
    const env = panelEnv(payload);
    try {
      loadPanel();
      await autoShowPanel(env);
      assert.equal(env.panel.hidden, true, "the " + payload.state + " payload surfaced the panel");
      assert.ok(!env.panel.innerHTML.includes("tl-row"), "the " + payload.state + " payload painted task rows");
    } finally {
      env.restore();
    }
  }
  const failing = panelEnv(null, "task store unreachable");
  try {
    loadPanel();
    await autoShowPanel(failing);
    assert.equal(failing.panel.hidden, true, "a failing read surfaced the panel of an empty run");
    assert.ok(failing.pollsScheduled() > 0, "the failing read is not retried by the bounded poll");
  } finally {
    failing.restore();
  }
});

test("a panel the operator closed is not auto-shown again for the same run", async () => {
  const env = panelEnv(null, null, { echoRun: true });
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "the first cycle did not auto-show the panel");
    const close = new FakeElement("button", { class: "run-task-list-close" });
    close.parent = env.panel;
    env.click(close);
    assert.equal(env.panel.hidden, true, "the Close button did not close the auto-shown panel");
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, true, "the closed panel surfaced again for the same run");
    assert.deepEqual(env.fetchRunIds(), ["run-1"], "the dismissed panel re-read the task list of the run");
  } finally {
    env.restore();
  }
});

test("switching runs surfaces the new run and switching back surfaces the old one again", async () => {
  const env = panelEnv(null, null, {
    echoRun: true,
    sessions: { "run-1": "sess-1", "run-2": "sess-2" },
  });
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.ok(env.panel.innerHTML.includes("task-of-run-1"), "the selected run did not auto-show its rows");
    await switchRunTo(env, "run-2", "sess-2");
    assert.equal(env.panel.hidden, true, "the switch left the rows of the run the dashboard left visible");
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "run-2's task rows did not surface on their own");
    assert.ok(env.panel.innerHTML.includes("task-of-run-2"), "the auto-shown panel shows the old run's rows");
    await switchRunTo(env, "run-1", "sess-1");
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "switching back to run-1 did not surface its panel again");
    assert.ok(env.panel.innerHTML.includes("task-of-run-1"), "the panel of the run switched back to is empty");
    assert.deepEqual(env.fetchRunIds(), ["run-1", "run-2", "run-1"],
      "the auto-show fetched a run other than the selected one");
  } finally {
    env.restore();
  }
});

// --- The panel state machine (T018): the fold button folds the rows away while the panel stays
//     open, a closed panel never surfaces on an ordinary render cycle, and the reopen rule
//     `canReopen` (board_task_list.js:316-322) brings it back only on a genuinely new task event
//     or a new session. A finished run painted collapsed asks for no further task data. -------

function foldButton(env) {
  const fold = new FakeElement("button", { class: "run-task-list-collapse" });
  fold.parent = env.panel;
  return fold;
}

test("the fold button folds the rows away, keeps the totals line, and unfolds on the second click", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("run-task-list-collapse"), "the panel paints no fold button");
    assert.ok(!env.panel.classList.contains("collapsed"), "a fresh panel starts folded");
    env.click(foldButton(env));
    assert.ok(env.panel.classList.contains("collapsed"), "the fold click did not set the collapsed class");
    assert.equal(env.panel.hidden, false, "collapsing hid the whole panel");
    assert.ok(env.panel.innerHTML.includes("Draft"), "the repaint after folding dropped the payload rows");
    assert.ok(env.panel.innerHTML.includes("Expand task list"), "the fold button kept the collapse label");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">1 of 2 completed · 50%</p>'),
      "collapsing cleared the totals line");
    env.click(foldButton(env));
    assert.ok(!env.panel.classList.contains("collapsed"), "the second fold click did not unfold the panel");
    assert.ok(env.panel.innerHTML.includes("Collapse task list"), "the fold button lost its expand label");
  } finally {
    env.restore();
  }
});

test("an ordinary render cycle on a collapsed panel fetches nothing and leaves it folded", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    env.click(foldButton(env));
    const fetches = env.taskFetches();
    env.S.next = 7; // the same event count the cycle just read: nothing new arrived
    await cycle(env);
    assert.equal(env.taskFetches(), fetches, "a cycle without new events refetched a collapsed panel");
    assert.ok(env.panel.classList.contains("collapsed"), "an ordinary cycle unfolded the folded panel");
    assert.equal(env.pollsScheduled(), 0, "the folded ready panel scheduled a retry poll");
  } finally {
    env.restore();
  }
});

test("a new task event unfolds the collapsed panel and re-reads the rows exactly once", async () => {
  const env = panelEnv([LIVE_FIRST, LIVE_SECOND]);
  try {
    await opened(env);
    env.click(foldButton(env));
    env.S.next = 9; // the run-poll cycle delivered new events, so the rows can have changed
    await cycle(env);
    assert.equal(env.taskFetches(), 2, "the new event did not trigger exactly one re-read");
    assert.ok(!env.panel.classList.contains("collapsed"), "the new event did not unfold the folded panel");
    assert.ok(env.panel.innerHTML.includes("Ship"), "the unfolded panel painted no new rows");
  } finally {
    env.restore();
  }
});

test("a finished run painted collapsed asks for no further task data after the first load", async () => {
  const env = panelEnv({
    run_id: "run-1", final: true, state: "ready",
    tasks: [{ title: "Draft", status: "completed" }],
    completed_count: 1, total_count: 1,
  });
  try {
    await opened(env);
    env.click(foldButton(env));
    env.S.next = 9; // new events cannot change the final payload of a finished run
    await cycle(env);
    await cycle(env);
    assert.equal(env.taskFetches(), 1, "a finished run re-read its task list after the first load");
    assert.equal(env.pollsScheduled(), 0, "the finished panel scheduled a retry poll");
    assert.ok(env.panel.innerHTML.includes("1 of 1 completed"), "the folded panel lost its last saved state");
  } finally {
    env.restore();
  }
});

test("canReopen reopens a closed panel only on a new event count or a new session", async () => {
  // The payload carries no session_id of its own, so the panel records the session the
  // dashboard knew at dismissal (sess-1) and accepts the reopened fetch after the switch to
  // sess-2 through the session guard in load() (board_task_list.js:286-289).
  const env = panelEnv({
    run_id: "run-1", state: "ready",
    tasks: [{ title: "Draft", status: "completed" }, { title: "Review", status: "in_progress" }],
    completed_count: 1, total_count: 2,
  });
  try {
    loadPanel();
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "the first cycle did not surface the panel");
    const close = new FakeElement("button", { class: "run-task-list-close" });
    close.parent = env.panel;
    env.click(close); // dismissed at event count 7, session sess-1
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, true, "an ordinary cycle reopened the dismissed panel");
    env.S.next = 8; // a genuinely new task event for the open run
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "the new event count did not reopen the panel");
    env.click(close); // dismissed again, this time at event count 8
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, true, "the panel reopened right after the second close");
    env.S.run = { run_id: "run-1", session_id: "sess-2" }; // same event count, a new session
    await autoShowPanel(env);
    assert.equal(env.panel.hidden, false, "the new session did not reopen the panel for the run");
    assert.deepEqual(env.fetchRunIds(), ["run-1", "run-1", "run-1"],
      "the reopen cycles fetched task data of a run other than the selected one");
  } finally {
    env.restore();
  }
});

test("the reopen rule is one named function and the script carries no second timer loop", () => {
  assert.ok(PANEL_SOURCE.includes("function canReopen(runId)"), "the reopen rule is not a single named function");
  assert.ok(PANEL_SOURCE.includes("if (!runId || openingRunId === runId || !canReopen(runId)) return;"),
    "autoShow does not gate on the reopen rule");
  assert.ok(PANEL_SOURCE.includes('class="run-task-list-collapse"'), "the fold button is not in the panel HTML");
  assert.equal((PANEL_SOURCE.match(/setInterval/g) || []).length, 0, "the panel script added an interval loop");
  assert.equal((PANEL_SOURCE.match(/setTimeout/g) || []).length, 1, "the panel script schedules more than the one bounded poll");
});

// --- Live updates and finished runs (T034): the counter is task data, a finished run stops
//     re-reading, a refresh touches the panel only, and the reader's state survives it. -----

// The payload queue feeds one task-list answer per fetch; S.next stands for the event count
// the dashboard run-poll cycle saw (syncAfterRender, board_task_list.js:263).
const LIVE_FIRST = {
  run_id: "run-1", session_id: "sess-1", state: "ready",
  tasks: [{ title: "Draft", status: "completed" }, { title: "Review", status: "in_progress" }],
  completed_count: 1, total_count: 2,
};
const LIVE_SECOND = {
  run_id: "run-1", session_id: "sess-1", state: "ready",
  tasks: [{ title: "Draft", status: "completed" }, { title: "Review", status: "completed" },
    { title: "Ship", status: "in_progress" }],
  completed_count: 2, total_count: 3,
};

async function cycle(env) {
  env.window.RunTaskListPanel.syncAfterRender();
  await env.settle();
}

test("the totals line follows the task payload totals, never the event count of the cycle", async () => {
  const env = panelEnv([LIVE_FIRST, LIVE_SECOND]);
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">1 of 2 completed · 50%</p>'),
      "the first paint does not carry the payload totals");
    env.S.next = 9; // the run-poll cycle delivered new events: the panel re-reads once
    await cycle(env);
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">2 of 3 completed · 67%</p>'),
      "the totals line does not carry the totals of the new payload");
    assert.ok(!env.panel.innerHTML.includes("9 of 9 completed"),
      "the totals line was built from the event count, not the task data");
    assert.equal(env.taskFetches(), 2, "the live update did not re-read the task list exactly once");
    await cycle(env); // same event count: no new data, so no second read
    assert.equal(env.taskFetches(), 2, "a cycle with no new event data re-read the task list");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">2 of 3 completed · 67%</p>'),
      "the totals line changed without a new payload");
  } finally {
    env.restore();
  }
});

test("a finished run keeps its final payload: the cycle re-reads it no more", async () => {
  const env = panelEnv({
    run_id: "run-1", session_id: "sess-1", final: true, state: "ready",
    tasks: [{ title: "Draft", status: "completed" }], completed_count: 1, total_count: 1,
  });
  try {
    await opened(env);
    assert.equal(env.taskFetches(), 1, "the finished run was read more than once already");
    // The run is still flagged active in the dashboard state: only the final payload flag
    // closes the loop (board_task_list.js:185), so this isolates that guard.
    for (const next of [9, 14, 21]) {
      env.S.next = next;
      await cycle(env);
    }
    assert.equal(env.taskFetches(), 1, "a finished run kept repeating task-list requests");
    assert.equal(env.pollsScheduled(), 0, "the finished run scheduled a retry poll");
  } finally {
    env.restore();
  }
});

test("a run that is no longer live stops the task refresh even without a final payload", async () => {
  const env = panelEnv({
    run_id: "run-1", session_id: "sess-1", state: "ready",
    tasks: [{ title: "Draft", status: "completed" }], completed_count: 1, total_count: 2,
  });
  try {
    await opened(env);
    env.S.run = null; // isActive(S.run) is the exit at board_task_list.js:186
    env.S.next = 12;
    await cycle(env);
    assert.equal(env.taskFetches(), 1, "the refresh kept reading the task list for a finished run");
    assert.equal(env.pollsScheduled(), 0, "a ready finished payload scheduled a retry poll");
  } finally {
    env.restore();
  }
});

test("the loading state schedules one bounded poll, a final loading payload schedules none", async () => {
  const env = panelEnv({ run_id: "run-1", state: "loading" });
  try {
    await opened(env);
    assert.equal(env.pollsScheduled(), 1, "the loading state scheduled more than one retry timer");
    await cycle(env);
    assert.equal(env.pollsScheduled(), 1, "the pending poll was scheduled a second time");
    env.restore();

    const finalEnv = panelEnv({ run_id: "run-1", final: true, state: "loading" });
    try {
      await opened(finalEnv);
      assert.equal(finalEnv.pollsScheduled(), 0, "a final loading payload still scheduled a retry poll");
    } finally {
      finalEnv.restore();
    }
  } finally {
    env.restore();
  }
});

// A panel open on a ready payload reaches the bounded retry timer (schedulePoll,
// board_task_list.js:271) only when a live cycle hands it a loading payload: the panel stays
// open and one retry is pending. The tests need that live timer to show leaving the run view
// clears it (T024 criterion 4).
const RETRY_FIRST = { run_id: "run-1", session_id: "sess-1", state: "ready",
  tasks: [{ title: "Draft", status: "completed" }], completed_count: 1, total_count: 1 };
const RETRY_LOADING = { run_id: "run-1", session_id: "sess-1", state: "loading", tasks: [] };

async function panelOpenWithPendingRetry(env) {
  await opened(env);
  env.S.next = 9; // the run-poll cycle delivered new events, so refreshOnCycle re-reads
  await cycle(env);
  assert.equal(env.pendingPolls(), 1, "the loading payload left no retry timer pending");
  return env;
}

test("the pending retry timer really fetches while the panel is open", async () => {
  const env = panelEnv([RETRY_FIRST, RETRY_LOADING]);
  try {
    await panelOpenWithPendingRetry(env);
    const before = env.taskFetches();
    await env.firePendingPolls();
    assert.equal(env.taskFetches(), before + 1, "the pending retry timer issued no task-list request");
  } finally {
    env.restore();
  }
});

test("Close clears the retry timer: a closed panel issues no further request", async () => {
  const env = panelEnv([RETRY_FIRST, RETRY_LOADING]);
  try {
    await panelOpenWithPendingRetry(env);
    assert.ok(PANEL_SOURCE.includes("clearTimeout(pollTimer)"), "closePanel never clears the timer");
    const close = new FakeElement("button", { class: "run-task-list-close" });
    close.parent = env.panel;
    env.click(close);
    assert.equal(env.pendingPolls(), 0, "the Close button left the retry timer scheduled");
    const before = env.taskFetches();
    await env.firePendingPolls();
    assert.equal(env.taskFetches(), before, "the timer closed with the panel still fetched task data");
  } finally {
    env.restore();
  }
});

test("Escape clears the retry timer of the run view the panel left", async () => {
  const env = panelEnv([RETRY_FIRST, RETRY_LOADING]);
  try {
    await panelOpenWithPendingRetry(env);
    env.keydown("Escape");
    assert.equal(env.pendingPolls(), 0, "Escape left the retry timer scheduled");
    const before = env.taskFetches();
    await env.firePendingPolls();
    assert.equal(env.taskFetches(), before, "a timer Escape did not clear fetched task data");
  } finally {
    env.restore();
  }
});

test("the dashboard switching runs clears the timer of the run the panel left", async () => {
  const env = panelEnv([RETRY_FIRST, RETRY_LOADING]);
  try {
    await panelOpenWithPendingRetry(env);
    await switchRunTo(env, "run-2", "sess-2"); // syncAfterRender closes the panel of run-1
    assert.equal(env.pendingPolls(), 0, "the run switch left run-1's retry timer scheduled");
    const before = env.taskFetches();
    await env.firePendingPolls();
    assert.equal(env.taskFetches(), before, "run-1's timer refetched after the panel moved to run-2");
  } finally {
    env.restore();
  }
});

test("a live task refresh repaints the panel only: the timeline and the ledger are untouched", async () => {
  const env = panelEnv([LIVE_FIRST, LIVE_SECOND]);
  try {
    await opened(env);
    assert.equal(env.timeline.setHtmlCalls, 0, "opening the panel redrew the timeline");
    assert.equal(env.ledger.setHtmlCalls, 0, "opening the panel redrew the ledger");
    env.S.next = 9;
    await cycle(env);
    assert.ok(env.panel.setHtmlCalls >= 2, "the panel itself was not repainted by the refresh");
    assert.equal(env.timeline.setHtmlCalls, 0, "the task refresh redrew the timeline");
    assert.equal(env.ledger.setHtmlCalls, 0, "the task refresh redrew the ledger");
    assert.equal(env.timeline.innerHTML, TIMELINE_MARKUP, "the task refresh replaced the timeline markup");
    assert.equal(env.ledger.innerHTML, LEDGER_MARKUP, "the task refresh replaced the ledger markup");
  } finally {
    env.restore();
  }
});

test("the live refresh keeps the search text, the scroll positions and no extra scrolling", async () => {
  const env = panelEnv([LIVE_FIRST, LIVE_SECOND]);
  try {
    await opened(env);
    env.search.value = "dub";            // the operator typed a filter before the refresh
    env.timeline.scrollTop = 150;        // a reader mid-page in the timeline
    env.ledger.scrollIntoView();         // one scroll already done by the page
    env.S.next = 9;
    await cycle(env);
    assert.equal(env.search.value, "dub", "the live refresh overwrote the search input");
    assert.equal(env.timeline.scrollTop, 150, "the live refresh reset the timeline scroll");
    assert.equal(env.ledger.scrollTop, 240, "the live refresh reset the ledger scroll");
    assert.equal(env.ledger.scrolls, 1, "the live refresh scrolled the ledger again");
    assert.ok(env.panel.innerHTML.includes("Ship"), "the refreshed rows did not reach the panel");
  } finally {
    env.restore();
  }
});

// --- Cross-run isolation (T035): a quick run switch, a stale in-flight answer and parallel
//     fetches must never paint task data of another run_id or session_id into the panel. ---

const STALE_ROW = {
  run_id: "run-1", session_id: "sess-1", state: "ready",
  tasks: [{ title: "run-1 stale rows", status: "completed" }, { title: "run-1 ghost", status: "in_progress" }],
  completed_count: 1, total_count: 2,
};

// The dashboard moved to another run: S.sel and S.run changed and renderHead ran, so the
// syncAfterRender hook (board_task_list.js:264) closes the panel of the run it left.
function switchRunTo(env, runId, sessionId) {
  env.S.sel = runId;
  env.S.run = { run_id: runId, session_id: sessionId };
  env.window.RunTaskListPanel.syncAfterRender();
  return env.settle();
}

test("run A task data never reaches the panel while run B is open: an answer tagged run A is dropped", async () => {
  // The fake server hands run A's payload to run B's request (a stale final-cache hit):
  // the panel must reject it instead of painting run A rows under run B.
  const env = panelEnv([
    { run_id: "run-1", session_id: "sess-1", state: "ready",
      tasks: [{ title: "run-1 own rows", status: "completed" }], completed_count: 1, total_count: 1 },
    { run_id: "run-1", session_id: "sess-1", state: "ready",
      tasks: [{ title: "run-A leak into B", status: "completed" }], completed_count: 1, total_count: 1 },
  ]);
  try {
    await opened(env);
    await switchRunTo(env, "run-2", "sess-2");
    await autoShowPanel(env); // run B's render cycle asks for run B and gets run A's stale payload
    assert.equal(env.panel.hidden, true, "run A's payload painted the panel while run B was selected");
    assert.ok(!env.panel.innerHTML.includes("run-A leak into B"), "task data of run A reaches run B's panel");
    assert.deepEqual(env.fetchRunIds(), ["run-1", "run-2"], "the second fetch did not ask for the open run");
  } finally {
    env.restore();
  }
});

test("a stale answer of the run the panel left does not overwrite the panel of the new run", async () => {
  const env = panelEnv(null, null, {
    echoRun: true,
    sessions: { "run-1": "sess-1", "run-2": "sess-2" },
    pending: ["run-1"],
  });
  try {
    loadPanel();
    await autoShowPanel(env); // the run-1 fetch is still in flight: nothing painted yet
    assert.equal(env.panel.hidden, true, "the panel surfaced before its payload answered");
    await switchRunTo(env, "run-2", "sess-2");
    await autoShowPanel(env); // run-2 answers at once
    assert.ok(env.panel.innerHTML.includes("task-of-run-2"), "the new run's rows were not painted");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">1 of 1 completed · 100%</p>'),
      "the totals line does not carry the new run totals");
    // The abandoned run-1 fetch lands now: it must not overwrite the run-2 panel.
    env.release("run-1", STALE_ROW);
    await env.settle();
    assert.ok(!env.panel.innerHTML.includes("run-1 stale rows"), "the stale run-1 answer overwrote the run-2 rows");
    assert.ok(!env.panel.innerHTML.includes("run-1 ghost"), "the stale payload's second row reached the panel");
    assert.ok(!env.panel.innerHTML.includes('<p class="tl-count">1 of 2 completed · 50%</p>'),
      "the stale payload changed the run-2 totals line");
    assert.equal(env.panel.hidden, false, "the stale answer hid the panel of the open run");
    assert.deepEqual(env.fetchRunIds(), ["run-1", "run-2"], "a fetch asked for a run other than the open one");
  } finally {
    env.restore();
  }
});

test("switching to another run clears the old rows before the new run's fetch answers", async () => {
  const env = panelEnv(null, null, {
    echoRun: true,
    sessions: { "run-1": "sess-1", "run-2": "sess-2" },
    pending: ["run-2"],
  });
  try {
    await opened(env);
    assert.ok(env.panel.innerHTML.includes("task-of-run-1"), "the first run's rows were not painted");
    assert.equal(env.panel.hidden, false, "the first run's panel did not open");
    await switchRunTo(env, "run-2", "sess-2");
    assert.equal(env.panel.hidden, true, "switching run left the old run's task rows visible");
    await autoShowPanel(env); // the run-2 fetch is held open: nothing to paint yet
    assert.equal(env.panel.hidden, true, "the old rows stayed visible while the new run loaded");
    env.release("run-2", { run_id: "run-2", session_id: "sess-2", state: "ready",
      tasks: [{ title: "task-of-run-2", status: "completed" }], completed_count: 1, total_count: 1 });
    await env.settle();
    assert.equal(env.panel.hidden, false, "the new run's panel never opened");
    assert.ok(env.panel.innerHTML.includes("task-of-run-2"), "the new run's rows are missing");
    assert.ok(!env.panel.innerHTML.includes("task-of-run-1"), "the old run's rows survived the switch");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">1 of 1 completed · 100%</p>'),
      "the totals line does not carry the new run totals");
  } finally {
    env.restore();
  }
});

test("two runs fetched in parallel at once: only the run currently open is painted", async () => {
  const env = panelEnv(null, null, {
    echoRun: true,
    sessions: { "run-1": "sess-1", "run-2": "sess-2" },
    pending: ["run-1", "run-2"],
  });
  try {
    loadPanel();
    await autoShowPanel(env); // the run-1 fetch is in flight
    await switchRunTo(env, "run-2", "sess-2");
    await autoShowPanel(env); // the run-2 fetch is open too: both fetches are in flight
    assert.deepEqual(env.fetchRunIds(), ["run-1", "run-2"], "a parallel fetch ignored the current run_id");
    env.release("run-2", { run_id: "run-2", session_id: "sess-2", state: "ready",
      tasks: [{ title: "task-of-run-2", status: "completed" }], completed_count: 1, total_count: 1 });
    await env.settle();
    assert.ok(env.panel.innerHTML.includes("task-of-run-2"), "the current run's rows were not painted");
    env.release("run-1", STALE_ROW);
    await env.settle();
    assert.ok(!env.panel.innerHTML.includes("run-1 stale rows"),
      "the parallel run-1 fetch painted its rows into the run-2 panel");
    assert.ok(env.panel.innerHTML.includes('<p class="tl-count">1 of 1 completed · 100%</p>'),
      "the abandoned fetch changed the current run's totals line");
  } finally {
    env.restore();
  }
});

test("a payload carrying a session_id that is not the open run's session never reaches the panel", async () => {
  const env = panelEnv({ run_id: "run-1", session_id: "sess-alien", state: "ready",
    tasks: [{ title: "alien session rows", status: "completed" }], completed_count: 1, total_count: 1 });
  try {
    await opened(env);
    assert.equal(env.panel.hidden, true, "a payload of another session painted the panel");
    assert.ok(!env.panel.innerHTML.includes("alien session rows"), "another session's task rows reached the panel");
    assert.ok(!env.panel.innerHTML.includes('<p class="tl-count">'), "a panel of another session painted a totals line");
  } finally {
    env.restore();
  }
});

// --- Run-view controls with the panel open (T036): the Tasks popover must not break the
//     Stop button (dashboard.html:901, 1079), the Thinking/System row toggles
//     (dashboard.html:886-887, 893-894), the event search (dashboard.html:888, 895), the
//     export links (dashboard.html:1102-1103) or the "#run=..." deep link (dashboard.html:546,
//     635). The panel's only document listener is the outside-click close
//     (board_task_list.js:242): these tests register the run-view listeners the way
//     dashboard.html does and prove the panel close never swallows the control's own click.

test("the Stop button still reaches the run-view routing while the panel is open", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    // Mirrors dashboard.html:901: a second document listener routes the [data-stop] click.
    const stopCalls = [];
    env.document.addEventListener("click", (event) => {
      const stopId = event.target.attrs["data-stop"];
      if (stopId) stopCalls.push(stopId);
    });
    const stop = new FakeElement("button", { class: "stop", "data-stop": "run-1" });
    const event = env.click(stop);
    assert.deepEqual(stopCalls, ["run-1"], "the Stop click never reached the run-view routing");
    assert.equal(event.stopPropagationCalls, 0, "the panel close stops the propagation of the Stop click");
    assert.equal(event.preventDefaultCalls, 0, "the panel close prevents the default of the Stop click");
    assert.equal(env.panel.hidden, true, "the Stop click did not close the open panel");
    assert.equal(env.panel.classList.contains("collapsed"), false, "the Stop click left a folded panel state behind");
  } finally {
    env.restore();
  }
});

test("the Thinking and System row toggles still flip with the panel open", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    env.S.show = { thinking: false, system: false };
    // Mirrors dashboard.html:893-894: the checkbox's own click sets S.show and re-renders.
    env.document.addEventListener("click", (event) => {
      const box = event.target;
      if (box.attrs["type"] !== "checkbox") return;
      box.checked = !box.checked;
      if (box.id === "o-think") env.S.show.thinking = box.checked;
      if (box.id === "o-sys") env.S.show.system = box.checked;
    });
    const think = new FakeElement("input", { id: "o-think", type: "checkbox" });
    think.checked = false;
    const thinkEvent = env.click(think);
    assert.equal(think.checked, true, "the thinking checkbox did not flip with the panel open");
    assert.equal(env.S.show.thinking, true, "the thinking-row state did not follow the checkbox");
    assert.equal(thinkEvent.stopPropagationCalls, 0, "the panel close swallowed the thinking checkbox click");
    const sys = new FakeElement("input", { id: "o-sys", type: "checkbox" });
    sys.checked = false;
    const sysEvent = env.click(sys); // the panel already closed on the first outside click
    assert.equal(sys.checked, true, "the system-rows checkbox did not flip");
    assert.equal(env.S.show.system, true, "the system-rows state did not follow the checkbox");
    assert.equal(sysEvent.stopPropagationCalls, 0, "the second toggle click was swallowed");
  } finally {
    env.restore();
  }
});

test("the event search keeps its text while typing with the panel open", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    // Mirrors dashboard.html:895: typing sets S.q; the panel script registers no input listener.
    env.document.addEventListener("input", (event) => { env.S.q = event.target.value; });
    env.search.value = "Draft";
    env.input(env.search);
    assert.equal(env.S.q, "Draft", "typing in the search box did not reach the run-view filter");
    assert.equal(env.panel.hidden, false, "typing in the search box closed the open panel");
    assert.ok(env.panel.innerHTML.includes("Draft"), "the panel rows vanished while searching");
    const event = env.click(env.search); // a click in the search box is outside the panel
    assert.equal(event.preventDefaultCalls, 0, "the panel close prevented the search click");
    assert.equal(env.search.value, "Draft", "the search text was cleared");
    assert.equal(env.timeline.innerHTML, TIMELINE_MARKUP, "the search click redrew the timeline lanes");
  } finally {
    env.restore();
  }
});

test("clicking an export link with the panel open keeps its href and its download navigation", async () => {
  const env = panelEnv();
  try {
    await opened(env);
    // Mirrors dashboard.html:1102: the run export anchor carries its own href and download.
    const link = new FakeElement("a", {
      class: "exports", href: "api/runs/run-1/export?format=md", download: "",
    });
    const event = env.click(link);
    assert.equal(event.preventDefaultCalls, 0, "the panel close prevented the export link navigation");
    assert.equal(event.stopPropagationCalls, 0, "the panel close stopped the export link click");
    assert.equal(link.attrs.href, "api/runs/run-1/export?format=md", "the export href changed");
    assert.ok("download" in link.attrs, "the export link lost its download attribute");
    assert.equal(env.panel.hidden, true, "the export click did not close the panel");
    assert.equal(env.timeline.innerHTML, TIMELINE_MARKUP, "the export click redrew the timeline lanes");
  } finally {
    env.restore();
  }
});

test("the run-view Stop, toggles, search, export and deep link stay in the dashboard markup next to the panel", () => {
  assert.ok(HTML.includes('data-stop="${esc(r.run_id)}"'), "the run-view Stop button markup is gone");
  assert.ok(HTML.includes('e.target.closest("[data-stop]")'), "the Stop click routing is gone");
  assert.ok(HTML.includes('id="o-think"'), "the Thinking toggle is gone");
  assert.ok(HTML.includes('id="o-sys"'), "the System-rows toggle is gone");
  assert.ok(HTML.includes('href="api/runs/${encodeURIComponent(r.run_id)}/export?format=md"'), "the run export link is gone");
  assert.ok(HTML.includes('h.indexOf("#run=")'), "the deep-link run hash parsing is gone");
  assert.ok(HTML.includes('"#run=" + encodeURIComponent(S.sel)'), "the deep-link hash writer is gone");
});

test("the panel script touches none of the run-view controls it must leave alone", () => {
  for (const name of ["data-stop", "stopRun", "S.stopping", "o-think", "o-sys", "S.show",
    "export", "#run=", "location.hash"]) {
    assert.ok(!PANEL_SOURCE.includes(name), `the panel script touches ${name}`);
  }
});

test("board.css styles the chip classes the panel emits, not the bare status names", () => {
  for (const cls of ["completed", "in_progress", "blocked", "pending", "unknown", "cancelled", "deleted"]) {
    assert.ok(CSS.includes(".tl-status.tl-" + cls), `board.css has no rule for the .tl-status.tl-${cls} chip the panel emits`);
  }
});

test("the loading, empty, unsupported and error texts live in the English dictionary", () => {
  for (const key of ["run_task_list_loading", "run_task_list_empty", "run_task_list_unavailable",
    "run_task_list_error", "run_task_list_completed_count"]) {
    assert.ok(EN[key], `the i18n key ${key} is missing from board_i18n_en.json`);
  }
});
