// Node test for board_control_view.js (the pure core of the Control tab).
// Run: node --test tests/board_control_view.test.js   (from ahawr-runner/)
const test = require("node:test");
const assert = require("node:assert");
const V = require("../src/ahawr_runner/board_control_view.js");
const cases = require("./control_view_cases.json");

const L = (key, english) => english;

function enabledMap(buttons) {
  return Object.fromEntries(buttons.map((b) => [b.action, b.enabled]));
}

for (const c of cases.control) {
  test(`control view: ${c.name}`, () => {
    const model = V.controlModel(c.status, c.history, cases.now, L);
    const e = c.expect;
    assert.strictEqual(model.agent.status, e.agent_status);
    assert.strictEqual(model.agent.heartbeat_age_s, e.heartbeat_age_s);
    assert.strictEqual(model.agent.banner !== null, e.banner);
    assert.strictEqual(model.queue.running, e.queue_running);
    assert.strictEqual(model.current.mission, e.mission);
    assert.strictEqual(model.current.task, e.task);
    assert.deepStrictEqual(enabledMap(model.buttons), e.enabled);
    assert.deepStrictEqual(
      model.history.map(({ action, status }) => ({ action, status })),
      e.history,
    );
  });
}

test("a stale heartbeat shows the agent-not-running message", () => {
  const status = { agent: { heartbeat_at: "2026-10-25T11:59:00Z" }, process_panel: { queue: { alive: true } } };
  const model = V.controlModel(status, { commands: [] }, cases.now, L);
  assert.strictEqual(model.agent.status, "dead");
  assert.strictEqual(model.agent.label, "Agent not running");
  assert.match(model.agent.banner, /The host agent is not running/);
  assert.ok(model.buttons.every((b) => b.enabled === false));
  assert.ok(model.buttons.every((b) => b.disabled_reason === "The host agent is not running"));
});

const ALIVE = { agent: { heartbeat_at: "2026-10-25T12:00:20Z" }, process_panel: { queue: { alive: true } } };
const DEAD = { agent: { heartbeat_at: null }, process_panel: { queue: { alive: false } } };

test("with the ops_tools flag off the model has no ops buttons", () => {
  assert.deepStrictEqual(V.controlModel(ALIVE, { commands: [] }, cases.now, L, false).ops_buttons, []);
  assert.deepStrictEqual(V.controlModel(ALIVE, { commands: [] }, cases.now, L).ops_buttons, []);
});

test("with the flag on every ops tool is a button with its fixed action and arguments", () => {
  const buttons = V.controlModel(ALIVE, { commands: [] }, cases.now, L, true).ops_buttons;
  assert.deepStrictEqual(buttons.map((b) => b.key), V.OPS_TOOLS.map((t) => t.key));
  const logs = buttons.find((b) => b.key === "archive_logs");
  assert.strictEqual(logs.action, "ops_archive_move");
  assert.deepStrictEqual(logs.args, { group: "old_logs", days: 30 });
  assert.ok(buttons.every((b) => b.enabled));
});

test("ops buttons are disabled with the reason while the agent is not running", () => {
  const buttons = V.controlModel(DEAD, { commands: [] }, cases.now, L, true).ops_buttons;
  assert.ok(buttons.every((b) => !b.enabled && b.disabled_reason === "The host agent is not running"));
});

test("history shows the reason of a refusal and a short line of a result", () => {
  const history = { commands: [
    { action: "reset_qa_lock", status: "failed", requested_at: "t1", result_json: { reason: "a QA request is running" } },
    { action: "ops_archive_scan", status: "done", requested_at: "t2", result_json: { days: 30 } },
    { action: "resume", status: "done", requested_at: "t3", result_json: null },
  ] };
  const rows = V.controlModel(ALIVE, history, cases.now, L, true).history;
  assert.deepStrictEqual(rows.map((r) => r.result), ["a QA request is running", '{"days":30}', ""]);
});

test("a queued command keeps its own status and is never rendered as a finished one", () => {
  const history = { commands: [
    { action: "pause_at_boundary", status: "queued", requested_at: "t4", result_json: null },
  ] };
  const row = V.controlModel(ALIVE, history, cases.now, L).history[0];
  assert.strictEqual(row.status, "queued");
  assert.ok(!["done", "failed", "rejected"].includes(row.status));
  assert.strictEqual(row.result, "");
});

// A queue_status answer over a RUNNING heartbeat publishing a mission and a task (the shape of
// test_board_ops_api.py "test_status_busy_shape_with_mission_and_task").
const QS_BUSY = {
  service: "alive",
  work: "busy",
  paused: false,
  boundary_pause: false,
  mission: { id: "M1", name: "Demo mission" },
  task: { id: "T1", title: "A long task title", role: "worker" },
  heartbeat_at: "2026-10-25T12:00:20Z",
  age_seconds: 10,
  reason: "",
};

test("the queue state badge maps each of the six work states to its own class and label", () => {
  const expected = {
    busy: ["q-busy", "Busy"], idle: ["q-idle", "Idle"], paused: ["q-paused", "Paused"],
    stopped: ["q-stopped", "Stopped"], stale: ["q-stale", "Stale"], error: ["q-error", "Error"],
  };
  for (const [work, [cls, label]] of Object.entries(expected)) {
    const html = V.queueStatusHtml({ ...QS_BUSY, work }, L);
    assert.ok(html.includes('data-testid="ctl-queue-state"'), `${work}: the state testid`);
    assert.ok(html.includes(`ct-st ${cls}`), `${work}: the ${cls} class`);
    assert.ok(html.includes(`>${label}</span>`), `${work}: the ${label} label`);
  }
});

test("mission, task and heartbeat render from queue_status; empty fields read as an em dash", () => {
  const html = V.queueStatusHtml(QS_BUSY, L);
  assert.ok(html.includes('data-testid="ctl-mission"'));
  assert.ok(html.includes("Demo mission · M1"));
  assert.ok(html.includes('data-testid="ctl-task"'));
  assert.ok(html.includes("T1 · A long task title · worker"));
  assert.ok(html.includes('data-testid="ctl-heartbeat"'));
  assert.ok(html.includes("2026-10-25T12:00:20Z · 10 s"));
  const empty = V.queueStatusHtml(
    { work: "idle", mission: { id: null, name: null }, task: { id: null, title: null, role: null },
      heartbeat_at: null, age_seconds: null }, L);
  assert.strictEqual((empty.match(/—/g) || []).length, 3);
});

test("a long task title keeps its full text in the title attribute and truncates through the CSS class", () => {
  const longTitle = "x".repeat(200);
  const html = V.queueStatusHtml({ ...QS_BUSY, task: { id: "T1", title: longTitle, role: "worker" } }, L);
  assert.ok(html.includes(`title="T1 · ${longTitle} · worker"`));
  assert.ok(html.includes('class="ct-ellipsis" data-testid="ctl-task"'));
});

test("the paused state shows the boundary note only with a boundary pause record", () => {
  const paused = { ...QS_BUSY, work: "paused", boundary_pause: true };
  assert.ok(V.queueStatusHtml(paused, L).includes(">boundary</span>"));
  assert.ok(!V.queueStatusHtml({ ...QS_BUSY, work: "paused", boundary_pause: false }, L).includes("boundary"));
  assert.ok(!V.queueStatusHtml({ ...QS_BUSY, work: "busy", boundary_pause: true }, L).includes("boundary"));
});

test("the reason renders for the stale and the error states only", () => {
  const staleReason = "heartbeat age 40 s is over the 30 s threshold";
  assert.ok(V.queueStatusHtml({ ...QS_BUSY, work: "stale", reason: staleReason }, L).includes(staleReason));
  assert.ok(V.queueStatusHtml({ ...QS_BUSY, work: "error", reason: "queue failure reported: x" }, L)
    .includes("queue failure reported: x"));
  assert.ok(!V.queueStatusHtml({ ...QS_BUSY, work: "busy", reason: "the queue agent reports a running mission" }, L)
    .includes("the queue agent reports"));
});

test("an unknown or missing work state reads as stale", () => {
  assert.ok(V.queueStatusHtml({ ...QS_BUSY, work: "nonsense" }, L).includes("q-stale"));
  assert.ok(V.queueStatusHtml({}, L).includes("q-stale"));
  assert.ok(V.queueStatusHtml({ work: "nonsense" }, L).includes(">Stale</span>"));
});

test("server values are escaped", () => {
  const html = V.queueStatusHtml(
    { ...QS_BUSY, mission: { id: 'M"1', name: "<b>x</b>" } }, L);
  assert.ok(html.includes("&lt;b&gt;x&lt;/b&gt;"));
  assert.ok(html.includes("M&quot;1"));
  assert.ok(!html.includes("<b>x</b>"));
});

test("the host agent badge does not read queue_status", () => {
  const status = {
    agent: { heartbeat_at: "2026-10-25T12:00:20Z" },
    process_panel: { queue: { alive: true } },
    queue_status: { service: "stale", work: "error", reason: "queue failure reported: x" },
  };
  const model = V.controlModel(status, { commands: [] }, cases.now, L);
  assert.strictEqual(model.agent.status, "alive");
  assert.strictEqual(model.agent.banner, null);
});

test("an unpublished queue state reads as unknown, not as stopped", () => {
  const status = { agent: { heartbeat_at: cases.now }, queue_status: { work: "stale", reason: "no queue_state published" },
    process_panel: { queue: { alive: null } } };
  const model = V.controlModel(status, { commands: [] }, cases.now, L);
  assert.strictEqual(model.queue.label, "State unknown");
  const pause = model.buttons.find((b) => b.action === "pause_at_boundary");
  assert.strictEqual(pause.disabled_reason, "The queue state is unknown");
});

test("the history names the action, counts equal neighbours and drops empty notes", () => {
  const restart = { action: "restart_queue", status: "done", requested_at: "2026-10-25T12:00:00Z", result_json: { queue_chain: "restarted" } };
  const history = { commands: [restart, restart,
    { action: "ops_archive_scan", status: "rejected", requested_at: "bad", result_json: { reason: "unknown action" } }] };
  const rows = V.historyRows(V.controlModel({}, history, cases.now, L).history, L);
  assert.deepStrictEqual(rows.map((r) => [r.label, r.count, r.note]),
    [["Restart queue", 2, ""], ["Count archive candidates", 1, "unknown action"]]);
  assert.strictEqual(rows[1].when, "bad");
});

test("the current task carries its name when the status answer has one", () => {
  const status = {
    process_panel: { queue: { alive: true, mission: "m1", task: "T024" } },
    queue_status: { work: "busy", task: { id: "T024", title: "Move the guards reads" } },
  };
  const model = V.controlModel(status, [], Date.now(), L, false);
  assert.strictEqual(model.current.task, "T024 · Move the guards reads");
});
