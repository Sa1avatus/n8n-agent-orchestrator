// Pure core of the Control tab: turns the /api/board/ops/status and /api/board/ops/commands answers
// into one model for the status strip, the buttons and the history. queueStatusHtml renders the
// Queue row (state badge, mission, task, heartbeat) from the queue_status answer. No DOM;
// tests/control_view_cases.json is shared with tests/board_control_view.test.js.
// L(key, English) is the translation function.
(function () {
"use strict";

const THRESHOLDS = { agent_stale_seconds: 30 };
const ACTIONS = ["resume", "pause_at_boundary", "stop_mission", "restart_queue", "start_mission_done_watch"];
// The ops tools behind the ops_tools flag: one button per fixed action and argument set (the
// archive age is 30 days, the same value the ops_archive_scan button counts with).
const ARCHIVE_DAYS = 30;
const OPS_TOOLS = [
  { key: "reset_qa_lock", action: "reset_qa_lock", args: {}, label: "Reset QA lock" },
  { key: "ops_archive_scan", action: "ops_archive_scan", args: { days: ARCHIVE_DAYS }, label: "Count archive candidates" },
  { key: "archive_scripts", action: "ops_archive_move", args: { group: "one_shot_scripts", days: ARCHIVE_DAYS }, label: "Archive one-shot scripts" },
  { key: "archive_logs", action: "ops_archive_move", args: { group: "old_logs", days: ARCHIVE_DAYS }, label: "Archive old logs" },
  { key: "archive_backups", action: "ops_archive_move", args: { group: "backups", days: ARCHIVE_DAYS }, label: "Archive old backups" },
  { key: "ops_archive_restore", action: "ops_archive_restore", args: {}, label: "Restore last archive" },
  { key: "deploy_containers", action: "deploy_containers", args: {}, label: "Deploy to containers" },
];
const RESULT_MAX_CHARS = 240;

// esc() from the shared board_logic.js; the require() covers node loads of this file
// standalone. The dashboard page defines its own top-level esc() and loads no board_logic.js,
// so the page global is the last resort. The name is controlEsc because a module-level esc
// would shadow that page global inside its own initializer.
const controlEsc = (function () {
  if (typeof BoardLogic !== "undefined") return BoardLogic.esc;
  if (typeof require === "function") return require("./board_logic.js").esc;
  if (typeof esc === "function") return esc;
  throw new Error("board_control_view.js: no esc helper found");
})();

// The six work states of queue_status (board_queue_status.py "derive_queue_status"): one CSS
// class and one label each. An unknown or missing state reads as stale — the derivation answers
// "stale" whenever the queue state is unknowable.
const QUEUE_STATES = {
  busy: { key: "control.state_busy", label: "Busy", cls: "q-busy" },
  idle: { key: "control.state_idle", label: "Idle", cls: "q-idle" },
  paused: { key: "control.state_paused", label: "Paused", cls: "q-paused" },
  stopped: { key: "control.state_stopped", label: "Stopped", cls: "q-stopped" },
  stale: { key: "control.state_stale", label: "Stale", cls: "q-stale" },
  error: { key: "control.state_error", label: "Error", cls: "q-error" },
};

function heartbeatAgeS(heartbeatAt, now) {
  if (!heartbeatAt) return null;
  const age = (Date.parse(now) - Date.parse(heartbeatAt)) / 1000;
  return Number.isNaN(age) ? null : age;
}

function agentModel(heartbeatAt, now, L) {
  const ageS = heartbeatAgeS(heartbeatAt, now);
  const alive = ageS !== null && ageS <= THRESHOLDS.agent_stale_seconds;
  return {
    status: alive ? "alive" : "dead",
    heartbeat_age_s: ageS,
    label: alive ? L("control.agent_alive", "Agent alive") : L("control.agent_dead", "Agent not running"),
    banner: alive ? null : L("control.agent_down", "The host agent is not running: its heartbeat is missing or older than 30 seconds. Start it once with the detached start command in docs/board-ops-agent.md; do not start a second one."),
  };
}

function buttonLabels(L) {
  return {
    resume: L("control.button_resume", "Resume"),
    pause_at_boundary: L("control.button_pause_at_boundary", "Pause at boundary"),
    stop_mission: L("control.button_stop_mission", "Stop mission"),
    restart_queue: L("control.button_restart_queue", "Restart queue"),
    start_mission_done_watch: L("control.button_start_mission_done_watch", "Start mission watcher"),
  };
}

function buttonsModel(agentAlive, queueRunning, queueUnknown, L) {
  const labels = buttonLabels(L);
  const notRunning = queueUnknown
    ? L("control.reason_unknown", "The queue state is unknown")
    : L("control.reason_not_running", "The queue is not running");
  const reasons = {
    resume: queueRunning ? L("control.reason_already_running", "The queue is already running") : null,
    pause_at_boundary: queueRunning ? null : notRunning,
    stop_mission: queueRunning ? null : notRunning,
    restart_queue: null,
    start_mission_done_watch: null,
  };
  const agentReason = agentAlive ? null : L("control.reason_agent_not_running", "The host agent is not running");
  return ACTIONS.map((action) => {
    const reason = agentReason || reasons[action];
    return { action, label: labels[action], enabled: reason === null, disabled_reason: reason };
  });
}

function opsToolButtons(opsToolsOn, agentAlive, L) {
  if (!opsToolsOn) return [];
  const agentReason = agentAlive ? null : L("control.reason_agent_not_running", "The host agent is not running");
  return OPS_TOOLS.map((tool) => ({
    key: tool.key,
    action: tool.action,
    args: tool.args,
    label: L("control.button_" + tool.key, tool.label),
    enabled: agentReason === null,
    disabled_reason: agentReason,
  }));
}

// One short line of what a finished command reported: the reason of a refusal, or the numbers of a
// scan or a move; the full result stays in the row.
function resultText(result) {
  if (!result || typeof result !== "object") return "";
  const text = result.reason ? String(result.reason) : JSON.stringify(result);
  return text.length > RESULT_MAX_CHARS ? text.slice(0, RESULT_MAX_CHARS) + "…" : text;
}

function historyModel(history) {
  const rows = (history && history.commands) || [];
  return rows.map((c) => ({
    action: c.action, status: c.status, requested_at: c.requested_at || "", result: resultText(c.result_json),
  }));
}

// The history as the tab shows it: the button's name for the action, a short local time, a note only
// where it says something (a refusal, a reason, a number), equal neighbours counted in one line.
function whenText(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function noteText(row) {
  const informative = row.status !== "done" || /\d|"reason"/.test(row.result);
  return informative ? row.result : "";
}

function historyRows(history, L) {
  const labels = buttonLabels(L);
  for (const tool of OPS_TOOLS) {
    if (!labels[tool.action]) labels[tool.action] = L("control.button_" + tool.key, tool.label);
  }
  const rows = [];
  for (const row of history) {
    const last = rows[rows.length - 1];
    if (last && last.action === row.action && last.status === row.status && last.result === row.result) {
      last.count += 1;
      continue;
    }
    rows.push({ ...row, count: 1, label: labels[row.action] || row.action.replace(/_/g, " "),
      when: whenText(row.requested_at), note: noteText(row) });
  }
  return rows;
}

// The Queue tile: the work state of queue_status when the answer has one, so an unpublished state
// reads as unknown and not as stopped; an answer without it keeps the running/stopped pair.
function queueModel(status, running, L) {
  const queueStatus = (status && status.queue_status) || {};
  if (queueStatus.work === "stale") {
    return { running, unknown: !running, cls: "q-stale", note: queueStatus.reason || "",
      label: L("control.queue_unknown", "State unknown") };
  }
  const state = QUEUE_STATES[queueStatus.work];
  if (state) return { running, unknown: false, cls: state.cls, note: "", label: L(state.key, state.label) };
  return { running, unknown: false, cls: running ? "ok" : "off", note: "",
    label: running ? L("control.queue_running", "Queue running") : L("control.queue_stopped", "Queue stopped") };
}

function controlModel(status, history, now, L, opsToolsOn) {
  const queue = (status && status.process_panel && status.process_panel.queue) || {};
  const agent = agentModel(status && status.agent && status.agent.heartbeat_at, now, L);
  const running = !!queue.alive;
  const queueState = queueModel(status, running, L);
  const published = (status && status.queue_status) || {};
  const taskId = queue.task || (published.task && published.task.id) || null;
  const taskTitle = published.task && published.task.id === taskId ? published.task.title : null;
  return {
    agent,
    queue: queueState,
    current: {
      mission: queue.mission || (published.mission && published.mission.name) || null,
      task: taskId && joinText([taskId, taskTitle]),
    },
    buttons: buttonsModel(agent.status === "alive", running, queueState.unknown, L),
    ops_buttons: opsToolButtons(!!opsToolsOn, agent.status === "alive", L),
    history: historyModel(history),
  };
}

// The non-empty parts of a row value joined with the repository separator; "" when all are
// empty, which the caller renders as the em dash.
function joinText(parts) {
  return parts.filter((part) => part !== null && part !== undefined && part !== "").join(" · ");
}

function dashText(text, L) {
  return text === "" ? controlEsc(L("none", "—")) : controlEsc(text);
}

function ageText(ageSeconds, L) {
  if (typeof ageSeconds !== "number" || Number.isNaN(ageSeconds)) return "";
  return `${Math.max(0, Math.round(ageSeconds))} ${L("guards.unit.s", "s")}`;
}

// The Queue row of the status strip from the queue_status answer (contract T005): the state
// badge, the mission name with its id, the task id with its title and role, the last heartbeat
// with its age, and the reason of a stale or an error state. The Host agent row stays separate
// (agentModel): its badge never reads queue_status. Long mission and task values truncate with
// an ellipsis (board_control.css .ct-ellipsis); the full text stays in the title attribute.
function queueStatusHtml(queueStatus, L) {
  const qs = queueStatus || {};
  const work = Object.hasOwn(QUEUE_STATES, qs.work) ? qs.work : "stale";
  const state = QUEUE_STATES[work];
  const mission = qs.mission || {};
  const task = qs.task || {};
  const missionText = joinText([mission.name, mission.id]);
  const taskText = joinText([task.id, task.title, task.role]);
  const heartbeatText = joinText([qs.heartbeat_at, ageText(qs.age_seconds, L)]);
  const boundaryNote = work === "paused" && qs.boundary_pause
    ? `<span class="ct-sub">${controlEsc(L("control.boundary_note", "boundary"))}</span>` : "";
  const reasonLine = (work === "stale" || work === "error") && qs.reason
    ? `<div class="ct-sub">${controlEsc(qs.reason)}</div>` : "";
  return `<div class="ct-row"><span class="ct-label">${controlEsc(L("control.row_queue", "Queue"))}</span>`
    + `<span class="ct-st ${controlEsc(state.cls)}" data-testid="ctl-queue-state">${controlEsc(L(state.key, state.label))}</span>${boundaryNote}</div>`
    + `<div class="ct-row"><span class="ct-label">${controlEsc(L("control.row_mission", "Mission"))}</span>`
    + `<span class="ct-ellipsis" data-testid="ctl-mission" title="${controlEsc(missionText)}">${dashText(missionText, L)}</span></div>`
    + `<div class="ct-row"><span class="ct-label">${controlEsc(L("control.row_task", "Task"))}</span>`
    + `<span class="ct-ellipsis" data-testid="ctl-task" title="${controlEsc(taskText)}">${dashText(taskText, L)}</span></div>`
    + `<div class="ct-row"><span class="ct-label">${controlEsc(L("control.row_heartbeat", "Heartbeat"))}</span>`
    + `<span data-testid="ctl-heartbeat">${dashText(heartbeatText, L)}</span></div>`
    + reasonLine;
}

const BoardControlView = { THRESHOLDS, ACTIONS, OPS_TOOLS, controlModel, historyRows, QUEUE_STATES, queueStatusHtml };
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardControlView;
} else {
  globalThis.BoardControlView = BoardControlView;
}
})();
