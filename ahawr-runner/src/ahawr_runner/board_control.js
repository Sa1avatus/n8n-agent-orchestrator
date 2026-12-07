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

function statusRow(label, value, cls) {
  return `<div class="ct-row"><span class="ct-label">${ctx.esc(label)}</span><span class="ct-st ${ctx.esc(cls)}">${ctx.esc(value)}</span></div>`;
}

function statusHtml() {
  const agent = model.agent;
  const current = model.current;
  const rows = [
    statusRow(ctx.t("control.row_agent", "Host agent"), agent.label, agent.status === "alive" ? "ok" : "error"),
    statusRow(ctx.t("control.row_queue", "Queue"), model.queue.label, model.queue.running ? "ok" : "off"),
    `<div class="ct-row"><span class="ct-label">${ctx.esc(ctx.t("control.row_mission", "Mission"))}</span><span>${dashEsc(current.mission)}</span></div>`,
    `<div class="ct-row"><span class="ct-label">${ctx.esc(ctx.t("control.row_task", "Task"))}</span><span>${dashEsc(current.task)}</span></div>`,
  ];
  const banner = agent.banner ? `<div class="ct-banner">${ctx.esc(agent.banner)}</div>` : "";
  // rows and banner are built from escaped parts above
  return '<div class="ct-strip">' + rows.join("") + "</div>" + banner;
}

// One list holds the queue actions and, behind the ops_tools flag, the operator tools; the key of an
// entry is "action:<name>" or "ops:<key>".
function controlEntries() {
  const queue = model.buttons.map((b) => ({ id: "action:" + b.action, group: "queue", item: b, hintKey: b.action }));
  const tools = model.ops_buttons.map((b) => ({ id: "ops:" + b.key, group: "tools", item: b, hintKey: b.key }));
  return queue.concat(tools);
}

function optionsHtml(entries, group) {
  return entries.filter((e) => e.group === group).map((e) => '<option value="' + ctx.esc(e.id) + '"'
    + (e.id === selectedOps ? " selected" : "") + ">" + ctx.esc(e.item.label) + "</option>").join("");
}

function buttonsHtml() {
  const entries = controlEntries();
  if (!entries.some((e) => e.id === selectedOps)) selectedOps = entries[0].id;
  const chosen = entries.find((e) => e.id === selectedOps);
  const hint = chosen.item.disabled_reason || ctx.t("control.hint_" + chosen.hintKey, "");
  const disabled = chosen.item.enabled ? "" : " disabled";
  const tools = model.ops_buttons.length
    ? '<optgroup label="' + ctx.esc(ctx.t("control.ops_tools", "Operator tools")) + '">' + optionsHtml(entries, "tools") + "</optgroup>" : "";
  // each part is built from escaped values above
  return '<div class="ct-ops-row"><select data-ops-select aria-label="' + ctx.esc(ctx.t("control.ops_select", "Operator action")) + '">'
    + '<optgroup label="' + ctx.esc(ctx.t("control.queue_actions", "Queue")) + '">' + optionsHtml(entries, "queue") + "</optgroup>" + tools + "</select>"
    + '<button type="button" data-ops-run' + disabled + ">" + ctx.esc(ctx.t("control.ops_run", "Run")) + "</button></div>"
    + '<div class="ct-sub ct-ops-hint">' + ctx.esc(hint) + "</div>";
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
  const rows = model.history.map((c) =>
    `<div class="ct-row"><span class="ct-label">${ctx.esc(c.requested_at)}</span>` +
    `<span>${ctx.esc(c.action)}</span><span class="ct-st ${ctx.esc(c.status)}">${ctx.esc(c.status)}</span></div>` +
    (c.result ? `<div class="ct-sub">${ctx.esc(c.result)}</div>` : ""));
  return `<h3 class="ct-sec">${ctx.esc(ctx.t("control.history", "History"))}</h3>` + rows.join("");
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
  if (e.target.closest("[data-ops-run]")) {
    const entry = controlEntries().find((x) => x.id === selectedOps);
    if (!entry || !entry.item.enabled) return;
    if (entry.group === "queue") onAction(entry.item.action);
    else onAction(entry.item.action, entry.item.args, entry.item.label);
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
