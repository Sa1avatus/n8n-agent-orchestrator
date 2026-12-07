// Node test for the run task-list panel texts and wiring (T018, T020).
// Run: node --test ahawr-runner/tests/dashboard_task_list.test.js
//
// Proves:
//   1. every run_task_list_* key is defined in board_i18n_en.json, board_i18n_ru.json
//      and the BUNDLED_EN table of board_i18n.js;
//   2. the run view paints no standalone Tasks button, so the floating shell holds only the
//      panel container the render cycle fills;
//   3. board_task_list.js reads the flag before opening the panel, fetches the
//      run-scoped task-list endpoint with the dashboard header, renders the four
//      non-ready states as distinct texts and prints the optional row fields only
//      when the payload carries them;
//   4. the live task update rides the dashboard's run-poll cycle (render -> syncAfterRender)
//      with explicit exits, and touches only the panel itself.

"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const EN = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_en.json"), "utf8"));
const RU = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_ru.json"), "utf8"));
const I18N_JS = fs.readFileSync(path.join(SRC, "board_i18n.js"), "utf8");
const HTML = fs.readFileSync(path.join(SRC, "dashboard.html"), "utf8");
const PANEL_JS = fs.readFileSync(path.join(SRC, "board_task_list.js"), "utf8");

const KEYS = [
  "run_task_list_button_label",
  "run_task_list_panel_label",
  "run_task_list_loading",
  "run_task_list_empty",
  "run_task_list_unavailable",
  "run_task_list_error",
  "run_task_list_completed_count",
  "run_task_list_blocked_reason",
  "run_task_list_row_number",
  "run_task_list_progress_label",
  "run_task_list_close",
];

function check(name, fn) {
  fn();
  console.log("ok - " + name);
}

check("every task-list key is in the English table", () => {
  const missing = KEYS.filter((key) => !(key in EN));
  assert.deepEqual(missing, [], "keys missing in board_i18n_en.json");
});

check("every task-list key is in the Russian table", () => {
  const missing = KEYS.filter((key) => !(key in RU));
  assert.deepEqual(missing, [], "keys missing in board_i18n_ru.json");
  const empty = KEYS.filter((key) => !RU[key].trim());
  assert.deepEqual(empty, [], "Russian texts are empty");
});

check("every task-list key is bundled in BUNDLED_EN", () => {
  const block = I18N_JS.match(/const BUNDLED_EN = \{([\s\S]*?)\n\};/);
  assert.ok(block, "BUNDLED_EN not found in board_i18n.js");
  const bundled = {};
  for (const line of block[1].split("\n")) {
    const m = line.trim().match(/^"([^"]+)":\s*(.*)$/);
    if (m) bundled[m[1]] = m[2].replace(/,\s*$/, "");
  }
  const missing = KEYS.filter((key) => !(key in bundled));
  assert.deepEqual(missing, [], "keys missing in BUNDLED_EN");
  for (const key of KEYS) assert.equal(bundled[key], JSON.stringify(EN[key]), key);
});

check("the run view has no Tasks button: the panel is surfaced by the render cycle", () => {
  assert.ok(!HTML.includes('class="tasks"'), "the run view still carries a standalone Tasks button");
  assert.ok(HTML.includes('id="run-task-list" role="dialog" aria-label="${esc(L("run_task_list_panel_label", "Run task list"))}"'),
    "the panel container the render cycle fills is missing or its aria-label is not resolved through L()");
});

check("the shell floats top-right over the run and labels its panel container", () => {
  assert.ok(
    HTML.includes('.run-task-list-shell { position: fixed; top: 12px; right: 12px;'),
    "the panel shell is not fixed top-right over the current run",
  );
  assert.ok(
    HTML.includes('id="run-task-list" role="dialog" aria-label="${esc(L("run_task_list_panel_label", "Run task list"))}"'),
    "the panel container carries no L-resolved role/aria-label for the panel tests",
  );
});

check("the panel JS reads the feature flag before it opens the panel", () => {
  assert.ok(PANEL_JS.includes('const FLAG_KEY = "run_task_list_panel";'), "the flag key is missing");
  assert.ok(PANEL_JS.includes("if (!(await flagOn()) || S.sel !== runId) return;"),
    "open() does not await the flag check before it opens the panel");
  assert.ok(PANEL_JS.includes('"/api/board/features"'), "the flag is not read from the features route");
});

check("the rows are fetched from the task-list endpoint of the selected run only", () => {
  assert.ok(
    PANEL_JS.includes('"/api/board/runs/" + encodeURIComponent(runId) + "/task-list"'),
    "the task-list URL is not built from the run id",
  );
  assert.ok(PANEL_JS.includes("const runId = S.sel;"), "open() does not use the selected run");
  assert.ok(PANEL_JS.includes('"X-AHAWR-Dashboard": "1"'), "the dashboard header the endpoint requires is not sent");
});

check("loading, empty, unsupported and error each render their own visible text", () => {
  for (const key of ["run_task_list_loading", "run_task_list_empty", "run_task_list_unavailable", "run_task_list_error"]) {
    assert.ok(PANEL_JS.includes(`L("${key}"`), key + " is never rendered");
  }
  assert.ok(PANEL_JS.includes('p.state === "loading"') && PANEL_JS.includes('p.state === "empty"'),
    "the loading and empty states share one rendering path");
});

check("the totals line paints the completed/total pair and the percent from the payload counters", () => {
  assert.ok(PANEL_JS.includes('L("run_task_list_completed_count"'), "the totals line has no i18n key");
  assert.ok(PANEL_JS.includes("{ completed: p.completed_count, total: p.total_count }"),
    "the totals line is not filled from the payload counters");
  assert.ok(PANEL_JS.includes('<p class="tl-count">${esc(count)} · ${esc(percent)}%</p>'),
    "the totals line does not carry the percent next to the counts");
  assert.ok(!PANEL_JS.includes("run-task-list-count"),
    "the panel still writes the totals of the removed header counter");
});

check("optional row fields are printed only when the payload carries them", () => {
  for (const field of ["row.title", "row.raw_status", "row.dependencies", "row.owner", "row.description"]) {
    assert.ok(PANEL_JS.includes(field), field + " is printed without a presence check");
  }
});

check("the rows are the route's entities printed as they are: the panel re-dedups nothing (T023)", () => {
  assert.ok(!PANEL_JS.includes("uniqueRows"), "the renderer still folds the payload rows a second time");
  assert.ok(!PANEL_JS.includes("byTaskId"), "the renderer still keeps a task-id dedup map of its own");
  assert.ok(PANEL_JS.includes("(Array.isArray(p.tasks) ? p.tasks : []).map((row, index) => rowHTML(row, index + 1))"),
    "the panel does not paint the payload entities row by row");
  assert.ok(PANEL_JS.includes("_panel_task_entities"),
    "the panel no longer names the route that reconciles the rows it paints");
});

check("the ordinal, the identifier and the completed marker come from the row itself", () => {
  assert.ok(PANEL_JS.includes('L("run_task_list_row_number", "Task {number}")'),
    "the row ordinal is not an i18n text");
  assert.ok(PANEL_JS.includes('(row.task_id ? `<span class="tl-id">'),
    "the task identifier is printed without a presence check");
  assert.ok(PANEL_JS.includes('(completed ? `<span class="tl-mark"'),
    "the completed marker is printed for every row");
  assert.ok(PANEL_JS.includes('<li class="tl-row${completed ? " tl-completed" : ""}" data-status="${esc(status)}"><div class="tl-row-head">'),
    "the completed class is not tied to the row status");
  assert.ok(PANEL_JS.includes('const completed = status === "completed";'),
    "a status other than completed gets the completed style");
});

check("the header progress bar is filled from the payload counters and guards a zero total", () => {
  assert.ok(PANEL_JS.includes("function progressPercent(p)"), "the percent is computed inline somewhere else");
  assert.ok(PANEL_JS.includes("if (!total) return 0;"), "a zero total divides without a guard");
  assert.ok(PANEL_JS.includes('<progress class="tl-progress" value="${esc(p.completed_count)}" max="${esc(p.total_count)}"'),
    "the progress bar is not a native progress element carrying the counters as value and max");
  assert.ok(PANEL_JS.includes('L("run_task_list_progress_label", "Task progress")'),
    "the progress bar has no accessible label");
});

check("the header-only repaint rewrites the header container and never touches the rows", () => {
  assert.ok(PANEL_JS.includes("function headerHTML(p, runId)"), "the header has no builder of its own");
  assert.ok(PANEL_JS.includes("function rowsHTML(p)"), "the rows have no builder of their own");
  assert.ok(PANEL_JS.includes('return `<div class="tl-header">${headerHTML(p, runId)}</div>${rowsHTML(p)}`;'),
    "panelHTML does not compose separate header and rows containers");
  assert.ok(PANEL_JS.includes('const header = panel.querySelector(".tl-header");'),
    "paint does not look up the header container");
  assert.ok(PANEL_JS.includes("setHTML(header, headerMarkup)"), "paint never paints the header alone");
  assert.ok(PANEL_JS.includes("const signature = `${lastPayload.state}|${collapsed}|${rowsMarkup}`;"),
    "the repaint is not memoised on the rows markup on screen");
  assert.ok(PANEL_JS.includes("if (!header || signature !== paintedSignature) {"),
    "changed rows or a recreated container do not fall back to the full rebuild");
});

check("the panel auto-shows only for a flagged run whose payload carries task rows", () => {
  assert.ok(PANEL_JS.includes("async function autoShow()"), "there is no auto-show path");
  assert.ok(PANEL_JS.includes("if (openRunId === runId && !hasRecords(lastPayload)) closePanel();"),
    "a payload with no task rows keeps the panel visible");
  assert.ok(PANEL_JS.includes("} else if (S.sel) {\n        autoShow();"),
    "syncAfterRender does not surface a closed panel for the selected run");
  assert.ok(PANEL_JS.includes("function hasRecords(p)"), "the auto-show does not check for valid records");
  assert.ok(PANEL_JS.includes('return Boolean(p && p.state === "ready" && Array.isArray(p.tasks) && p.tasks.length);'),
    "a non-ready payload counts as a valid record");
});

check("the auto-show attempt is bounded per run and a dismissed panel stays shut", () => {
  assert.ok(PANEL_JS.includes("function canReopen(runId)"), "there is no single named reopen rule");
  assert.ok(PANEL_JS.includes("if (!runId || openingRunId === runId || !canReopen(runId)) return;"),
    "auto-show does not gate on the reopen rule");
  assert.ok(PANEL_JS.includes("if (!runId || runId === openRunId) return false;"),
    "the reopen rule lets a run already open resurface");
  assert.ok(PANEL_JS.includes("if (runId !== autoDismissedRunId) return runId !== autoShownRunId;"),
    "auto-show retries on every cycle without a bound for a never-dismissed run");
  assert.ok(PANEL_JS.includes("return Number(S.next) > dismissedEventCount;"),
    "a dismissed panel reopens on an ordinary cycle, not only on new event data");
  assert.ok(PANEL_JS.includes("if (openRunId && S.sel === openRunId) {"),
    "closing a panel of the selected run is not recorded as a dismissal");
});

check("the loading and error retries are bounded and cleared when the panel closes", () => {
  assert.ok(/const POLL_SECONDS = 3;/.test(PANEL_JS), "poll_seconds is not a named bound");
  assert.ok(/const MAX_POLLS = 60;/.test(PANEL_JS), "max_polls is not a named bound");
  assert.ok(PANEL_JS.includes("pollCount >= MAX_POLLS"), "the retry bound is not checked");
  assert.ok(PANEL_JS.includes("clearTimeout(pollTimer)"), "the poll timer is not cleared on close");
});

check("a finished run's payload is final: no retry and no cycle refresh re-reads it", () => {
  assert.ok(PANEL_JS.includes("&& !lastPayload.final) {"),
    "the bounded retry keeps polling a payload the server marked final");
  assert.ok(PANEL_JS.includes("if (lastPayload.final) return;"),
    "the cycle refresh re-reads a finished run instead of using its final payload");
});

check("the live task refresh rides the run-poll cycle with its own exits, not a second timer", () => {
  assert.ok(PANEL_JS.includes("function refreshOnCycle()"), "the cycle refresh function is missing");
  assert.ok(PANEL_JS.includes("paint();\n        refreshOnCycle();"), "syncAfterRender does not drive the live refresh");
  assert.ok(PANEL_JS.includes("if (!openRunId || refreshing) return;"), "two refreshes are not guarded against each other");
  assert.ok(PANEL_JS.includes('if (state !== "ready") return;'), "the cycle refresh re-reads a non-ready state outside the bounded poll");
  assert.ok(PANEL_JS.includes("if (!isActive(S.run)) return;"), "the refresh keeps firing after the run finished");
  assert.ok(PANEL_JS.includes("if (Number(S.next) === lastEventCount) return;"),
    "the refresh is not bound to the event cursor the cycle advanced");
  assert.ok(!PANEL_JS.includes("setInterval("), "the panel drives the refresh with a new interval");
  assert.ok(PANEL_JS.includes("refreshing = false;\n    lastEventCount = 0;"), "closePanel does not reset the live-refresh state");
});

check("a task update redraws only the panel, never the timeline search or scroll", () => {
  assert.ok(!PANEL_JS.includes("scrollIntoView"), "the panel touches the timeline scroll position");
  assert.ok(!PANEL_JS.includes("o-q"), "the panel touches the timeline search box");
  assert.ok(!PANEL_JS.includes("S.q"), "the panel touches the timeline search value");
  assert.ok(PANEL_JS.includes("setHTML(panel, panelHTML(lastPayload, openRunId))"), "paint does not refill the panel");
});

check("Escape and a click outside close the panel; clicks inside the panel do not", () => {
  assert.ok(PANEL_JS.includes('event.key === "Escape"'), "Escape does not close the panel");
  assert.ok(PANEL_JS.includes('else if (openRunId && !target.closest(".run-task-list-panel"))'),
    "a click outside the panel does not close it");
  assert.ok(PANEL_JS.includes('if (target.closest(".run-task-list-close"))'), "the Close button does not close it");
});

check("no close path or paint touches the removed header trigger, its counter, while the fold button carries its own aria state (T026)", () => {
  assert.ok(!PANEL_JS.includes("closePanel(true)"), "a close path still passes the removed button as its focus target");
  assert.ok(!PANEL_JS.includes("returnFocus"), "closePanel still takes the header-button focus argument");
  assert.ok(!PANEL_JS.includes('querySelector(".tasks")'), "paint() still looks up the removed Tasks button");
  assert.ok(!PANEL_JS.includes('closest(".tasks")'), "the click handler still toggles the removed Tasks button");
  assert.ok(PANEL_JS.includes('aria-expanded="${collapsed ? "false" : "true"}"'),
    "the fold button does not paint aria-expanded with its collapse state");
  assert.ok(PANEL_JS.includes('aria-controls="run-task-list-rows"'), "the fold button paints no aria-controls for its rows");
  assert.ok(PANEL_JS.includes('id="run-task-list-rows"'), "the rows container has no id the aria-controls can name");
  assert.ok(PANEL_JS.includes("previousFocus"), "no close path stores the focused control to hand focus back to");
});

check("the panel keeps the run and session ids of the payload it painted", () => {
  assert.ok(PANEL_JS.includes("let payloadRunId = \"\";"), "the payload run id is not stored as state");
  assert.ok(PANEL_JS.includes("payloadRunId = String(payload.run_id || runId);"), "the payload run id is not recorded");
  assert.ok(PANEL_JS.includes("payloadSessionId = String(payload.session_id || openSessionId);"),
    "the payload session id is not recorded");
  assert.ok(PANEL_JS.includes('const sessionQuery = sessionId ? "?session_id=" + encodeURIComponent(sessionId) : "";'),
    "the fetch does not carry the session of the open run");
});

check("a payload from another run id is ignored, never painted", () => {
  assert.ok(PANEL_JS.includes("if (openRunId !== runId || String(payload.run_id || runId) !== runId) {\n        refreshing = false;\n        return;\n      }"),
    "load does not drop an answer from a run the panel left or a foreign run_id");
  assert.ok(PANEL_JS.includes("if (!openRunId || !lastPayload || payloadRunId !== openRunId) return;"),
    "paint does not check the payload run id against the open run");
  assert.ok(PANEL_JS.includes("if (!openRunId || openRunId !== runId) return;"), "load runs for a run the panel is not open on");
  assert.ok(PANEL_JS.includes("if (openRunId !== runId) return;"), "the error fallback is not guarded against a run switch");
});

check("switching the run detail clears the rows before the new fetch and on every re-render", () => {
  assert.ok(PANEL_JS.includes("closePanel();\n      openRunId = runId;"), "open() does not clear the panel before the new fetch");
  assert.ok(PANEL_JS.includes("if (openRunId && S.sel !== openRunId) closePanel();"),
    "syncAfterRender does not close the panel when another run is selected");
  assert.ok(PANEL_JS.includes("openSessionId = \"\";"), "closePanel does not reset the stored session id");
  assert.ok(PANEL_JS.includes("payloadRunId = \"\";\n    payloadSessionId = \"\";"), "closePanel does not clear the payload ids");
});

check("dashboard.html loads the panel script inside the marker block and syncs it after render", () => {
  assert.ok(HTML.includes('<script src="/static/board_task_list.js"></script>'),
    "the panel script is not served with the panel markup");
  assert.ok(HTML.includes("window.RunTaskListPanel.syncAfterRender()"),
    "render() does not restore the panel after rebuilding #head");
});

check("the panel script sits after the panel style, where the browser runs it", () => {
  const block = HTML.match(/<!--run-task-list-panel-->([\s\S]*?)<!--\/run-task-list-panel-->/);
  assert.ok(block, "the panel marker block is missing");
  const body = block[1];
  const script = body.indexOf('<script src="/static/board_task_list.js"></script>');
  const styleEnd = body.indexOf("</style>");
  assert.ok(script >= 0 && styleEnd >= 0 && script > styleEnd,
    "the panel script is inside the <style> element, so it never executes");
});
