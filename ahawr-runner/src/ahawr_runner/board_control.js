// The Control tab of the dashboard: the host agent status strip, the four ops buttons with their
// prepare/confirm steps, and the command history, over /api/board/ops/status and
// /api/board/ops/commands. The shell passes its helpers in mount(): t(key, English), esc(text),
// setHTML(element, html) and fetchJson(url, options) (board_actions.js); the model comes from
// BoardControlView (board_control_view.js).
(function () {
"use strict";

const V = globalThis.BoardControlView;
const POLL_MS = 5000;
const MAX_POLLS = 120;
const HISTORY_LIMIT = 20;
const STATUS_URL = "/api/board/ops/status";
const COMMANDS_URL = "/api/board/ops/commands?limit=" + HISTORY_LIMIT;
const PREPARE_URL = "/api/board/ops/commands/prepare";
const CONFIRM_URL = "/api/board/ops/commands/confirm";
const FEATURES_URL = "/api/board/features";
const OPS_TOOLS_FLAG = "ops_tools";
// board.commands finishes a command with one of these; the feedback banner switches to it
const TERMINAL_STATUSES = ["done", "failed", "rejected"];
// the panel paints in these sections; a poll repaints the status ones in place
const SECTION_ATTR = "data-ct-section";

let ctx = null;
let root = null;
let timer = null;
let polls = 0;
let model = null;
let pending = null;
let message = null;
let watchCommandId = null;  // the command whose terminal status the feedback banner tracks
let selectedOps = "";  // the operator action chosen in the list; survives the redraw of every poll

function dashEsc(v) { return ctx.esc(v ? v : ctx.t("none", "—")); }

function tile(label, value, cls, note) {
  return `<div class="ct-tile"${note ? ` title="${ctx.esc(note)}"` : ""}><span class="ct-label">${ctx.esc(label)}</span>`
    + `<span class="ct-value ${ctx.esc(cls)}">${value}</span></div>`;
}

function statusHtml() {
  const agent = model.agent;
  const current = model.current;
  const tiles = [
    tile(ctx.t("control.row_agent", "Host agent"), ctx.esc(agent.label), agent.status === "alive" ? "ct-dot ok" : "ct-dot error", ""),
    tile(ctx.t("control.row_queue", "Queue"), ctx.esc(model.queue.label), "ct-dot " + model.queue.cls, model.queue.note),
    tile(ctx.t("control.row_mission", "Mission"), dashEsc(current.mission), "", current.mission || ""),
    tile(ctx.t("control.row_task", "Task"), dashEsc(current.task), "ct-wrap", current.task || ""),
  ];
  const banner = agent.banner ? `<div class="ct-banner">${ctx.esc(agent.banner)}</div>` : "";
  // tiles and banner are built from escaped parts above
  return '<div class="ct-strip ct-tiles">' + tiles.join("") + "</div>" + banner;
}

// Tabler outline paths (MIT), one per queue action
const ACTION_ICONS = {
  resume: '<path d="M7 4v16l13-8z"/>',
  pause_at_boundary: '<path d="M7 5v14M17 5v14"/>',
  stop_mission: '<path d="M6 6h12v12H6z"/>',
  restart_queue: '<path d="M20 11a8 8 0 1 0-.5 4M20 4v7h-7"/>',
  start_mission_done_watch: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z"/>',
};

function actionButton(button) {
  const reason = button.disabled_reason || ctx.t("control.hint_" + button.action, "");
  return `<button type="button" data-action="${ctx.esc(button.action)}" title="${ctx.esc(reason)}"${button.enabled ? "" : " disabled"}>`
    + '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    + (ACTION_ICONS[button.action] || "") + "</svg>" + ctx.esc(button.label) + "</button>";
}

// why buttons are greyed out, one line per reason (a title tooltip does not exist on a phone)
function reasonsHtml() {
  const byReason = new Map();
  for (const button of model.buttons.filter((b) => !b.enabled)) {
    byReason.set(button.disabled_reason, (byReason.get(button.disabled_reason) || []).concat(button.label));
  }
  return [...byReason].map(([reason, labels]) =>
    `<div class="ct-sub">${ctx.esc(labels.join(", "))}: ${ctx.esc(reason)}</div>`).join("");
}

// The operator tools (flag ops_tools) stay a list with Run; the key of an entry is "ops:<key>".
function toolsHtml() {
  if (!model.ops_buttons.length) return "";
  if (!model.ops_buttons.some((b) => "ops:" + b.key === selectedOps)) selectedOps = "ops:" + model.ops_buttons[0].key;
  const chosen = model.ops_buttons.find((b) => "ops:" + b.key === selectedOps);
  const options = model.ops_buttons.map((b) => '<option value="ops:' + ctx.esc(b.key) + '"'
    + ("ops:" + b.key === selectedOps ? " selected" : "") + ">" + ctx.esc(b.label) + "</option>").join("");
  const hint = chosen.disabled_reason || ctx.t("control.hint_" + chosen.key, "");
  // each part is built from escaped values above
  return '<div class="ct-ops-row"><select data-ops-select title="' + ctx.esc(hint) + '" aria-label="' + ctx.esc(ctx.t("control.ops_tools", "Operator tools")) + '">'
    + options + '</select><span class="ct-buttons"><button type="button" data-ops-run' + (chosen.enabled ? "" : " disabled") + ">"
    + ctx.esc(ctx.t("control.ops_run", "Run")) + "</button></span></div>"
    + '<div class="ct-sub ct-ops-hint">' + ctx.esc(hint) + "</div>";
}

function buttonsHtml() {
  return '<div class="ct-buttons ct-actions">' + model.buttons.map(actionButton).join("") + "</div>"
    + reasonsHtml() + toolsHtml();
}

function pendingHtml() {
  if (!pending) return "";
  const preview = pending.command_preview ? `<pre class="ct-preview">${ctx.esc(pending.command_preview)}</pre>` : "";
  const interrupted = pending.interrupted_preview
    ? `<div class="ct-sub">${ctx.esc(ctx.t("control.interrupts", "Interrupts"))}: ${ctx.esc(pending.interrupted_preview)}</div>` : "";
  return `<div class="ct-confirm"><div class="ct-name"><b>${ctx.esc(pending.label)}</b></div>` +
    `<div class="ct-sub">${ctx.esc(pending.consequences)}</div>` + interrupted + preview +
    `<div class="ct-buttons"><button type="button" data-confirm>${ctx.esc(ctx.t("control.confirm", "Confirm"))}</button>` +
    `<button type="button" data-cancel>${ctx.esc(ctx.t("control.cancel", "Cancel"))}</button></div></div>`;
}

function historyHtml() {
  if (!model.history.length) {
    return `<div class="ct-sub">${ctx.esc(ctx.t("control.no_history", "No commands yet."))}</div>`;
  }
  const rows = V.historyRows(model.history, ctx.t).map((c) =>
    `<div class="ct-hist" title="${ctx.esc(c.requested_at + (c.result ? " " + c.result : ""))}">`
    + `<span class="ct-when">${ctx.esc(c.when)}</span><span class="ct-what">${ctx.esc(c.label)}`
    + `${c.count > 1 ? ` <small>×${c.count}</small>` : ""}${c.note ? ` <small>${ctx.esc(c.note)}</small>` : ""}</span>`
    + `<span class="ct-st ${ctx.esc(c.status)}">${ctx.esc(c.status)}</span></div>`);
  return `<h3 class="ct-sec">${ctx.esc(ctx.t("control.history", "History"))}</h3><div class="ct-strip ct-log">${rows.join("")}</div>`;
}

function messageHtml() {
  return message ? `<div class="ct-banner">${ctx.esc(message)}</div>` : "";
}

function pollFootHtml() {
  return polls >= MAX_POLLS
    ? `<button type="button" data-refresh>${ctx.esc(ctx.t("control.resume_polling", "Refresh"))}</button>` : "";
}

function sectionHtml(name, html) {
  return "<div " + SECTION_ATTR + '="' + name + '">' + html + "</div>";
}

function sectionSelector(name) {
  return "[" + SECTION_ATTR + '="' + name + '"]';
}

function panelHtml() {
  return sectionHtml("status", statusHtml())
    + sectionHtml("buttons", buttonsHtml())
    + sectionHtml("message", messageHtml())
    + sectionHtml("pending", pendingHtml())
    + sectionHtml("history", historyHtml())
    + sectionHtml("refresh", pollFootHtml());
}

function renderSection(name, html) {
  const el = root.querySelector(sectionSelector(name));
  if (el) ctx.setHTML(el, html);
}

// The panel draws whole when it has no sections yet (the first paint, or a DOM
// that does not parse innerHTML into nodes); after that every draw updates the
// sections in place, and the shell's setHTML skips a section whose HTML did not
// change, so untouched sections keep their nodes, focus and state.
function render() {
  if (!root || !model) return;
  if (!root.querySelector(sectionSelector("status"))) {
    ctx.setHTML(root, panelHtml());
    return;
  }
  renderSection("status", statusHtml());
  renderSection("buttons", buttonsHtml());
  renderSection("message", messageHtml());
  renderSection("pending", pendingHtml());
  renderSection("history", historyHtml());
  renderSection("refresh", pollFootHtml());
}

// The poll repaints only the status sections: the action row and the confirm
// block keep their DOM, so the select and the buttons keep focus and state.
function renderStatus() {
  if (!root || !model) return;
  if (!root.querySelector(sectionSelector("status"))) {
    ctx.setHTML(root, panelHtml());
    return;
  }
  renderSection("status", statusHtml());
  renderSection("message", messageHtml());
  renderSection("history", historyHtml());
  renderSection("refresh", pollFootHtml());
}

function fail(e) {
  message = e.message || ctx.t("control.error", "Could not reach the host agent.");
  render();
}

// The feedback banner follows the command the last action queued (watchCommandId):
// it keeps "Command queued." while the stored row is not terminal, and shows the
// row's own status once the agent finished, failed or rejected it — a queued
// command is never shown as success.
function trackCommand(commands) {
  if (watchCommandId === null) return;
  const row = (commands || []).find((c) => c.id === watchCommandId);
  if (row && TERMINAL_STATUSES.includes(row.status)) {
    message = row.status;
    watchCommandId = null;
  }
}

// The effective state of the ops_tools flag: the live features_json overrides the default.
function opsToolsOn(features) {
  let live = {};
  try { live = JSON.parse(features.features_json || "{}"); } catch (e) { live = {}; }
  const entry = live[OPS_TOOLS_FLAG] || (features.feature_defaults || {})[OPS_TOOLS_FLAG] || {};
  return entry.enabled === true;
}

// inPlace repaints only the status sections (the poll); a plain refresh draws
// every section after an action or a manual Refresh.
async function refresh(inPlace) {
  if (!root) return;
  try {
    const [status, history, features] = await Promise.all([
      ctx.fetchJson(STATUS_URL), ctx.fetchJson(COMMANDS_URL), ctx.fetchJson(FEATURES_URL),
    ]);
    model = V.controlModel(status, history, new Date().toISOString(), ctx.t, opsToolsOn(features));
    trackCommand(history && history.commands);
    if (inPlace) {
      renderStatus();
    } else {
      render();
    }
  } catch (e) {
    fail(e);
  }
}

function post(url, body) {
  return ctx.fetchJson(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-AHAWR-Dashboard": "1" },
    body: JSON.stringify(body),
  });
}

async function onAction(action, args, label) {
  message = null;
  try {
    const res = await post(PREPARE_URL, { action, args: args || {} });
    if (res.confirm_token) {
      pending = {
        action,
        args: res.args,
        label: label || model.buttons.find((b) => b.action === action).label,
        confirm_token: res.confirm_token,
        consequences: res.consequences,
        command_preview: res.command_preview,
        interrupted_preview: res.interrupted_preview,
      };
      render();
      return;
    }
    const command = res && res.command;
    watchCommandId = command ? command.id : null;
    message = ctx.t("control.queued", "Command queued.");
    await refresh();
  } catch (e) {
    fail(e);
  }
}

async function onConfirm() {
  if (!pending) return;
  const sent = pending;
  pending = null;
  try {
    const res = await post(CONFIRM_URL, { action: sent.action, args: sent.args, token: sent.confirm_token });
    const command = res && res.command;
    watchCommandId = command ? command.id : null;
    message = ctx.t("control.queued", "Command queued.");
    await refresh();
  } catch (e) {
    fail(e);
  }
}

function startPolling() {
  stopPolling();
  polls = 0;
  timer = setInterval(onPoll, POLL_MS);
}

function stopPolling() {
  if (timer) clearInterval(timer);
  timer = null;
}

function onPoll() {
  polls += 1;
  if (polls >= MAX_POLLS) stopPolling();
  refresh(true);
}

function onClick(e) {
  const action = e.target.closest("[data-action]");
  if (action) {
    const button = model.buttons.find((b) => b.action === action.getAttribute("data-action"));
    if (button && button.enabled) onAction(button.action);
    return;
  }
  if (e.target.closest("[data-ops-run]")) {
    const tool = model.ops_buttons.find((b) => "ops:" + b.key === selectedOps);
    if (tool && tool.enabled) onAction(tool.action, tool.args, tool.label);
    return;
  }
  if (e.target.closest("[data-confirm]")) { onConfirm(); return; }
  if (e.target.closest("[data-cancel]")) { pending = null; render(); return; }
  if (e.target.closest("[data-refresh]")) { refresh(); startPolling(); }
}

function onChange(e) {
  const select = e.target.closest("[data-ops-select]");
  if (!select) return;
  selectedOps = select.value;
  render();
}

function mount(el, helpers) {
  ctx = helpers;
  root = el;
  el.addEventListener("click", onClick);
  el.addEventListener("change", onChange);
  globalThis.addEventListener("pagehide", unmount);
  refresh();
  startPolling();
}

function unmount() {
  stopPolling();
  if (root) {
    root.removeEventListener("click", onClick);
    root.removeEventListener("change", onChange);
  }
  globalThis.removeEventListener("pagehide", unmount);
  root = null;
  pending = null;
}

globalThis.BoardControl = { mount, unmount, refresh };
})();
