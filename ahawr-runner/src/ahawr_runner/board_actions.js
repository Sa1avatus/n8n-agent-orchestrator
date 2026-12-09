/* board-scope-wrapped */
(function () {
/* Board card actions (T019B): enable/disable, first/last, "повторить
 * не завершённую", queue pause after the current mission, the "Новая
 * миссия" button and the 10 s auto-refresh.
 *
 * Loaded by board.html via <script src="/static/board_actions.js"> (before
 * board.js, which only handles the hash routing).  The controls attach to
 * the cards that board_queue.js renders in #boardqueue; attachCardActions()
 * is idempotent (dataset.actionsReady) and the auto-refresh never re-renders
 * while a drag is active (BoardDnd.DndState.dragId) or while the creation
 * form is dirty (dirtyForm()).
 *
 * Confirmations: the API reads confirm=true as a query parameter for the
 * dangerous calls (disable / stop of a running mission), so those requests
 * append ?confirm=true to the URL.  Every dangerous card button first asks
 * in confirmActions() (window.confirm), and the call is only made after the
 * user confirms; a server refusal is shown in #boardstate and the board is
 * reloaded.
 *
 * Every value from data goes through esc() or textContent; data attributes
 * are read through dataset.  No DOM writes are made with unescaped HTML.
 */
"use strict";

// esc() from board_logic.js, with the same local fallback the other
// board_*.js scripts use.
function esc(v) {
  if (typeof BoardLogic !== "undefined" && typeof BoardLogic.esc === "function") {
    return BoardLogic.esc(v);
  }
  return String(v == null ? "" : v)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// The dependency helpers of board_mission_dependencies.js (the field text and
// the refusal message), looked up when the form is built or read: the module is
// loaded before this one in board.html, and the require() covers node loads of
// this file standalone.
function dependencyHelpers() {
  if (typeof module !== "undefined" && module.exports) {
    return require("./board_mission_dependencies.js");
  }
  return globalThis.BoardMissionDependencies || null;
}

// The feature flags of the board, read from the features route the UI already
// loads (the same JSON the features panel edits).  Null when the route or the
// parser is unavailable, which leaves every flag off.
async function boardFeatureFlags() {
  const features = typeof BoardFeatures !== "undefined" ? BoardFeatures : null;
  if (!features) return null;
  try {
    const answer = await fetchJson("/api/board/features");
    if (features.setFeatureDefaults(answer).length) return null;
    return features.parseFeatures(answer.features_json || "", "").features || null;
  } catch (e) {
    // the features route is unreachable: the flag stays off, the form keeps its old shape
    return null;
  }
}

// Working copy of the board data (the same shape board_queue.js loads:
// { groups, missions, queue, version }).  Filled by loadBoardData() the
// first time it is needed; kept fresh after every successful action.
let boardData = null;

// The auto-refresh timer.
let refreshTimer = null;

// One same-origin POST/GET helper (the board API only).
async function fetchJson(url, options) {
  const res = await fetch(url, Object.assign({ cache: "no-store" }, options || {}));
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(body && body.error && body.error.message
      ? body.error.message : "HTTP " + res.status);
    err.status = res.status;
    err.body = body;
    throw err;
  }
  return body;
}

// The same data board_queue.js loads: /api/board/missions + /api/board/queue.
async function loadBoardData() {
  return Object.assign(
    {},
    await fetchJson("/api/board/missions?brief=1"),
    await fetchJson("/api/board/queue"),
  );
}

// POST a JSON body to one endpoint; a 409 raises the "план изменился"
// message, like the dnd module's postMoveQueue().  Board mutation routes
// (POST/PUT/DELETE under /api/board) require the X-AHAWR-Dashboard header
// (dashboard.py's board_header_guard), so every POST carries it.
async function postJson(url, body) {
  const res = await fetch(url, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      "X-AHAWR-Dashboard": "1",
    },
    body: JSON.stringify(body),
  });
  const payload = await res.json().catch(() => ({}));
  if (res.status === 409) {
    const err = new Error((payload.error && payload.error.message) || t("conflict.plan_changed"));
    err.status = 409;
    throw err;
  }
  if (!res.ok) {
    const err = new Error((payload.error && payload.error.message) || payload.code
      || "HTTP " + res.status);
    err.status = res.status;
    err.body = payload;
    throw err;
  }
  return payload;
}

// Show a shell message in #boardstate (text only; no innerHTML).
function showState(text, cls) {
  const state = document.getElementById("boardstate");
  if (state) {
    state.textContent = text;
    state.className = cls || "bad";
  }
  // #boardstate is hidden while a view (Kanban...) is shown: say it in the visible line too
  if ((!state || state.hidden) && typeof BoardDnd !== "undefined"
      && typeof BoardDnd.showNotice === "function") {
    BoardDnd.showNotice(text);
  }
}

// Re-render the DOM from the server.  The board data is loaded once
// (loadBoardData()); the cards are assembled from it and #boardqueue is
// rendered with renderQueue() (board_queue.js), so the data is not
// fetched twice; then the dnd and action controls are re-attached.
async function refreshBoard() {
  // in a view (Kanban...) the old queue list is hidden: its per-mission requests (two for each of
  // ~300 missions) would only delay the views, which redraw from the summary
  const inView = typeof location !== "undefined" && /^#board\/view\//.test(location.hash || "");
  let data;
  try {
    data = await loadBoardData();
    data.cards = {};
    for (const m of inView ? [] : data.missions || []) {
      const path = "/api/board/missions/" + encodeURIComponent(m.mission_id);
      const detail = await fetchJson(path);
      data.cards[m.mission_id] = {
        live_state: detail.live_state,
        task_views: detail.task_views,
        stats: await fetchJson(path + "/stats"),
      };
    }
  } catch (e) {
    showState(e.message || t("board.reload_failed"));
    return;
  }
  boardData = data;
  if (inView) {
    if (typeof BoardDnd !== "undefined" && BoardDnd.DndState) BoardDnd.DndState.data = data;
  } else {
    const box = document.getElementById("boardqueue");
    if (box && typeof renderQueue === "function") {
      box.innerHTML = renderQueue(data);
    }
    if (typeof BoardDnd !== "undefined" && typeof BoardDnd.attachDnd === "function") {
      await BoardDnd.attachDnd();
    }
    attachCardActionsTo(data);
  }
  // the views redraw at once (a stop, a reset or an enable moves a card between columns)
  if (typeof document.dispatchEvent === "function" && typeof CustomEvent === "function") {
    document.dispatchEvent(new CustomEvent("board:refresh"));
  }
}

// Rebuild a card's action buttons from its dataset; a card that has
// dataset.actionsReady === "1" is skipped.
const RESET_GROUPS = ["running", "queued", "not_completed", "stopped"];

function attachCardActions(el, data) {
  if (el.dataset.actionsReady === "1") return;
  const missionId = el.dataset.missionId;
  const groupKey = el.dataset.group || "";
  el.dataset.actionsReady = "1";

  const group = (document.createElement("span"));
  group.className = "qactions";

  const enabled = data && data.queue
    ? (data.queue.find((e) => e.mission_id === missionId) || {}).enabled
    : null;
  if (groupKey === "disabled") {
    mkButton(group, t("action.enable"), "enable_mission", missionId, false);
  } else if (enabled === false) {
    const btn = mkButton(group, t("action.enable"), "enable", missionId, false);
  } else {
    const btn = mkButton(group, t("action.disable"), "disable", missionId, true);
  }

  if (groupKey === "queued") {
    mkButton(group, t("action.first"), "first", missionId, false);
    mkButton(group, t("action.last"), "last", missionId, false);
  } else if (groupKey === "running") {
    mkButton(group, t("action.pause"), "pause", missionId, true);
    mkButton(group, t("action.stop"), "stop", missionId, true);
  } else if (groupKey === "not_completed" || groupKey === "stopped" || groupKey === "queued") {
    mkButton(group, t("action.retry"), "retry", missionId, true);
  }
  // the reset to the first task is offered on every card that can hold the marks of an old run
  if (RESET_GROUPS.includes(groupKey)) {
    mkButton(group, t("action.reset"), "reset_state", missionId, true);
  }

  el.appendChild(group);
}

// The run buttons of board_run_mission.js (the module is loaded before this one in
// board.html; the require() covers node loads of this file standalone).
function runMissionModule() {
  if (typeof module !== "undefined" && module.exports) {
    return require("./board_run_mission.js");
  }
  return globalThis.BoardRunMission || null;
}

// Whether run_mission_from_card is on, read once from the features route; false while the
// route is unreachable, which keeps every card as it was.
let runFlagPromise = null;
function runFlagOn() {
  if (!runFlagPromise) {
    runFlagPromise = boardFeatureFlags().then((flags) => Boolean(
      flags && flags.run_mission_from_card && flags.run_mission_from_card.enabled,
    ));
  }
  return runFlagPromise;
}

// Reload the board data after a run request and tell the views (the kanban listens to
// "board:refresh" and redraws its queued column).
async function refreshAfterRun() {
  boardData = await loadBoardData();
  if (typeof BoardDnd !== "undefined" && BoardDnd.DndState) BoardDnd.DndState.data = boardData;
  if (typeof document.dispatchEvent === "function" && typeof CustomEvent === "function") {
    document.dispatchEvent(new CustomEvent("board:refresh"));
  }
}

// Add "Run next" / "Run now" to a kanban card of an open column (idempotent).
async function attachRunButtons(card, data) {
  const runModule = runMissionModule();
  if (!runModule || card.dataset.runReady === "1") return;
  const flagOn = await runFlagOn();
  runModule.attachRunButtons(card, {
    data,
    flagOn,
    post: postJson,
    show: showState,
    refresh: refreshAfterRun,
    confirm: (text) => window.confirm(text),
    tr: t,
  });
}

// Make one small button inside the action group; the click handler stops
// the click from navigating (the buttons live inside the card's <a>).
function mkButton(group, label, action, missionId, needsConfirm) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "qact qact-" + esc(action);
  btn.textContent = label;
  btn.title = label;
  btn.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (needsConfirm) confirmActions(missionId, action);
    else doAction(action, missionId);
  });
  group.appendChild(btn);
  return btn;
}

// The confirm dialog for a dangerous action: the call is made only when
// window.confirm returns true (the server still checks and refuses without
// confirm=true when the mission is running).
function confirmActions(missionId, action) {
  const labelKey = {
    disable: "action.disable.title",
    stop: "action.stop.title",
    retry: "action.retry.title",
    pause: "action.pause.title",
    reset_state: "action.reset.title",
  }[action];
  const label = labelKey ? t(labelKey) : action;
  if (!window.confirm(label + " (" + esc(missionId) + ")?")) return;
  doAction(action, missionId);
}

// A queue action the dependency guard refused: "Run next" of a mission that
// still waits on a dependency is asked "run anyway", a move where the missions
// that depend on it stand in the way is asked "move them too".  A refusal lands
// nothing on the server, so the refresh the caller does re-renders the card at
// its old position; a refused confirm sends no second request.  Returns true
// when the refusal was handled (message shown or resend sent), so the caller
// does not print the raw API message too.
async function handleDependencyRefusal(e, action, missionId, body, url) {
  const deps = dependencyHelpers();
  if (!deps || !deps.isDependencyRefusal(e)) return false;
  if (e.body && e.body.dependency_state) {
    if (window.confirm(deps.dependencyRunConfirm(e.body))) {
      try {
        await postJson(url, { ...body, ...deps.buildStartBody(true) });
      } catch (again) {
        showState(again.message || t("action.failed", { action }));
      }
      return true;
    }
    showState(deps.dependencyRefusalMessage(e.body, missionId));
    return true;
  }
  const askText = deps.dependencyGroupConfirm(
    boardData && boardData.queue ? boardData.queue : [], missionId, e.body,
  );
  if (askText && window.confirm(askText)) {
    try {
      await postJson(url, { ...body, move_dependents: true });
    } catch (again) {
      showState(again.message || t("action.failed", { action }));
    }
    return true;
  }
  showState(deps.dependencyRefusalMessage(e.body, missionId));
  return true;
}

// Enable a disabled mission (mission row and queue entry) and reload the board; the drag of a
// Disabled card into Queued calls this first.
async function enableMission(missionId) {
  try {
    await postJson("/api/board/missions/" + encodeURIComponent(missionId) + "/enable", {});
  } catch (e) {
    showState(e.message || t("action.failed", { action: "enable" }));
  }
}

// One action: build the request, call the API, then refresh the board from
// the server.  The server reads confirm=true as a query parameter (the
// stop/disable routes' confirm: bool = Query(False)), so ?confirm=true is
// appended to those URLs; retry-not-completed and set-enabled have no
// confirm parameter.  Pause is the board flag: POST /api/board/flags/queue_paused
// (the flags route is the only board route that stores a pause marker;
// there is no dedicated pause endpoint).
// The columns a card goes to when its button is pressed: the card moves before the server answers.
const COLUMN_AFTER_ACTION = { disable: "off", stop: "stp" };

function showActionAtOnce(action, missionId) {
  const kanban = typeof globalThis !== "undefined" ? globalThis.BoardKanban : null;
  if (kanban && COLUMN_AFTER_ACTION[action]) kanban.moveCardAtOnce(missionId, COLUMN_AFTER_ACTION[action]);
}

async function doAction(action, missionId) {
  showActionAtOnce(action, missionId);
  if ((action === "first" || action === "last") && typeof BoardDnd !== "undefined") {
    // a waiting mission without a queue row gets one before it is moved
    try {
      boardData = await BoardDnd.ensureQueued(missionId);
    } catch (e) {
      showState(e.message || t("action.failed", { action }));
      return;
    }
  }
  const version = boardData ? boardData.version : null;
  let body = { mission_id: missionId };
  let url;
  if (action === "disable") {
    url = "/api/board/missions/" + encodeURIComponent(missionId) + "/disable?confirm=true";
  } else if (action === "enable_mission") {
    url = "/api/board/missions/" + encodeURIComponent(missionId) + "/enable";
  } else if (action === "enable") {
    url = "/api/board/queue/set-enabled";
    Object.assign(body, { enabled: true, expected_version: version });
  } else if (action === "first") {
    url = "/api/board/queue/first";
    body.expected_version = version;
  } else if (action === "last") {
    url = "/api/board/queue/last";
    body.expected_version = version;
  } else if (action === "retry") {
    url = "/api/board/queue/retry-not-completed";
  } else if (action === "pause") {
    url = "/api/board/flags/queue_paused";
    body = { value: "1" };
  } else if (action === "stop") {
    url = "/api/board/missions/" + encodeURIComponent(missionId) + "/stop?confirm=true";
  } else if (action === "reset_state") {
    url = "/api/board/missions/" + encodeURIComponent(missionId) + "/reset-run-state?confirm=true";
  } else {
    return;
  }
  try {
    await postJson(url, body);
  } catch (e) {
    if (e.status === 409) {
      showState(t("conflict.plan_changed"));
    } else if (!await handleDependencyRefusal(e, action, missionId, body, url)) {
      showState(e.message || t("action.failed", { action }));
    }
    // The server state may have changed (e.g. a refusal); reload it.
    await refreshBoard();
    return;
  }
  await refreshBoard();
}

// --- the "Новая миссия" button and the minimal creation form ---

// The button lives once, at the top of the queue view.
// eslint-disable-next-line no-let, prefer-const
let newMissionButton = null;

// The current button element (null before hookUp).  The Kanban view reuses
// this so its header button is the same instance the queue view toggles.
function getNewMissionButton() {
  return newMissionButton;
}

// True while the form is open and any of its fields differ from the
// initial values; the auto-refresh must not re-render in that state.
function dirtyForm() {
  if (!newMissionButton) return false;
  const form = newMissionButton.dataset.formOpen === "1";
  if (!form) return false;
  const el = document.getElementById("missionform");
  if (!el) return false;
  for (const field of el.querySelectorAll("input, textarea")) {
    if (field.value !== field.dataset.initial) return true;
  }
  return false;
}

// Open or close the creation form; the form is built lazily with a
// dataset.initial per field so dirtyForm() can detect edits.
function toggleNewMission() {
  if (globalThis.BoardNewMission && globalThis.BoardNewMission.isOn()) {
    globalThis.BoardNewMission.open();
    return;
  }
  const open = newMissionButton.dataset.formOpen === "1";
  if (open) {
    newMissionButton.dataset.formOpen = "0";
    const el = document.getElementById("missionform");
    if (el) el.remove();
    return;
  }
  newMissionButton.dataset.formOpen = "1";
  const el = document.createElement("div");
  el.id = "missionform";
  // the form sits in #board before #boardqueue: BoardQueue() rewrites the innerHTML of #boardqueue (the progressive
  // draw of the cards, the auto-refresh), which would remove a form that lived inside it
  const box = document.getElementById("boardqueue");
  const root = document.getElementById("board");
  if (box && root && box.parentNode === root) root.insertBefore(el, box);
  else if (root) root.prepend(el);

  const mk = (name, label, tag) => {
    const input = document.createElement(tag || "input");
    input.name = name;
    if (tag !== "textarea") input.type = "text";
    input.value = "";
    input.dataset.initial = "";
    input.required = true;
    const labelEl = document.createElement("label");
    labelEl.textContent = label + ": ";
    labelEl.appendChild(input);
    el.appendChild(labelEl);
    el.appendChild(document.createElement("br"));
    return input;
  };
  const idIn = mk("mission_id", "mission_id");
  const nameIn = mk("name", t("new.name"));
  const objIn = mk("objective", t("new.objective"), "textarea");
  // template: "empty", a stored template or another mission (the server copies its settings); filled from the API
  const tplLabel = document.createElement("label");
  tplLabel.textContent = t("new.template") + " ";
  const tplSel = document.createElement("select");
  tplSel.name = "template";
  const optEmpty = document.createElement("option");
  optEmpty.value = "";
  optEmpty.textContent = t("new.empty");
  tplSel.appendChild(optEmpty);
  tplLabel.appendChild(tplSel);
  el.appendChild(tplLabel);
  el.appendChild(document.createElement("br"));
  (async () => {
    try {
      const templates = (await fetchJson("/api/board/templates")).templates || [];
      for (const tpl of templates) {
        const o = document.createElement("option");
        o.value = "template:" + tpl.name;
        o.textContent = t("new.option_template", { name: tpl.name });
        tplSel.appendChild(o);
      }
    } catch (e) { /* no stored templates: the missions below still work */ }
    try {
      const missions = (await fetchJson("/api/board/missions?brief=1")).missions || [];
      for (const m of missions) {
        const o = document.createElement("option");
        o.value = "mission:" + m.mission_id;
        o.textContent = t("new.option_copy", { id: m.mission_id });
        tplSel.appendChild(o);
      }
    } catch (e) { /* the list stays short */ }
  })();
  const posIn = mk("position", t("new.position"));
  posIn.type = "number";
  posIn.min = "0";

  const submit = document.createElement("button");
  submit.type = "button";
  submit.textContent = t("new.submit");
  submit.addEventListener("click", createMissionForm);
  el.appendChild(submit);
  // The dependency field only when the mission_dependencies flag is on; with
  // the flag off the form and the create body stay exactly as they were.
  attachDependencyField(el, tplSel, submit);
}

// The "after missions" field of the new-mission form: an input named
// depends_on holding the ids as "a, b", prefilled with the dependencies of the
// mission the new one copies from.  Nothing is added when the flag is off.
async function attachDependencyField(el, tplSel, submit) {
  const deps = dependencyHelpers();
  let flags = null;
  try {
    flags = await boardFeatureFlags();
  } catch (e) {
    // the features route failed: no field, the form keeps its old shape
    return;
  }
  if (!deps || !flags || !flags.mission_dependencies || !flags.mission_dependencies.enabled) return;

  const label = document.createElement("label");
  label.textContent = t("m.dep") + " ";
  const input = document.createElement("input");
  input.name = "depends_on";
  input.type = "text";
  input.value = "";
  input.dataset.initial = "";
  input.dataset.key = "depends_on";
  input.required = false;
  input.title = t("m.dep.hint");
  const errorEl = document.createElement("small");
  errorEl.id = "missionform-dep-error";
  errorEl.className = "dep-field-error";
  label.appendChild(input);
  label.appendChild(errorEl);
  el.insertBefore(label, submit);
  el.insertBefore(document.createElement("br"), submit);

  // The ids of the source mission, read once from the queue rows (they carry
  // depends_on only when the flag is on).
  let sourceIds = null;
  async function idsOf(sourceId) {
    if (sourceIds === null) {
      try {
        const rows = (await fetchJson("/api/board/queue")).queue || [];
        sourceIds = {};
        for (const row of rows) {
          sourceIds[row.mission_id] = deps.formatDependencyField(row.depends_on || []);
        }
      } catch (e) {
        // the queue could not be read: the field stays empty for the operator to type
        sourceIds = {};
      }
    }
    return sourceIds[sourceId] || "";
  }
  tplSel.addEventListener("change", () => {
    const picked = String(tplSel.value || "");
    if (!picked.startsWith("mission:")) {
      input.value = "";
      return;
    }
    idsOf(picked.slice("mission:".length)).then((ids) => {
      // the prefilled ids are the form's initial state, so an untouched copy
      // is not read as a dirty form by dirtyForm()
      input.value = ids;
      input.dataset.initial = ids;
    });
  });
}

// Read the form values and POST /api/board/missions/create; every value
// reaches the API through the JSON body (no HTML involved).
async function createMissionForm() {
  const el = document.getElementById("missionform");
  if (!el) return;
  const body = {
    mission_id: el.querySelector('[name="mission_id"]').value.trim(),
    name: el.querySelector('[name="name"]').value.trim(),
    objective: el.querySelector('[name="objective"]').value.trim(),
  };
  const tpl = el.querySelector('[name="template"]') ? el.querySelector('[name="template"]').value : "";
  if (tpl.startsWith("mission:")) body.source_mission_id = tpl.slice("mission:".length);
  if (tpl.startsWith("template:")) body.template_name = tpl.slice("template:".length);
  const pos = el.querySelector('[name="position"]').value.trim();
  if (pos !== "") body.position = Number(pos);
  // The dependency field exists only when the flag is on: with the flag off the
  // body has no depends_on key at all.
  const depEl = el.querySelector('[name="depends_on"]');
  if (depEl) {
    const deps = dependencyHelpers();
    body.depends_on = deps ? deps.parseDependencyField(depEl.value) : [];
  }
  body.who = "dashboard";
  try {
    await postJson("/api/board/missions/create", body);
  } catch (e) {
    const deps = dependencyHelpers();
    const message = (deps && deps.dependencyRefusalMessage(e.body, body.mission_id))
      || e.message || t("mission.create_failed");
    showState(message);
    // The reason next to the field, so the operator sees what to fix; the form
    // stays open and nothing was saved.
    const errorEl = document.getElementById("missionform-dep-error");
    if (errorEl) errorEl.textContent = message;
    return;
  }
  toggleNewMission();
  await refreshBoard();
}

// --- auto-refresh: every 10 s, skipped while dragging or editing ---

function startAutoRefresh() {
  if (refreshTimer) return;
  refreshTimer = setInterval(tick, 10000);
  wireTeardown();
}

// Stop the auto-refresh (used by the teardown listeners and by the node test
// so the event loop exits).
function stopAutoRefresh() {
  if (refreshTimer) {
    clearInterval(refreshTimer);
    refreshTimer = null;
  }
}

// T009: clear the live timer when the page goes away, and restart it when the
// hash returns to the queue screen that started it.  Wired once, so a running
// timer never gets a second teardown listener and the refreshTimer guard in
// startAutoRefresh keeps it to exactly one live timer.
let teardownWired = false;
function wireTeardown() {
  if (teardownWired || typeof window === "undefined") return;
  teardownWired = true;
  window.addEventListener("pagehide", stopAutoRefresh);
  window.addEventListener("hashchange", () => {
    // The queue screen is the view that started this timer: a bare "#board"
    // or empty hash (board.js showScreen hides #boardqueue for any deep link).
    const hash = typeof location !== "undefined" ? location.hash : "";
    if (hash === "" || hash === "#board") {
      // re-entering the queue: startAutoRefresh's guard never starts a second.
      startAutoRefresh();
    } else {
      stopAutoRefresh();
    }
  });
}

function tick() {
  // Skip while a drag is active or the creation form is dirty: a
  // re-render in that state would break the drop or lose the edits.
  if (typeof BoardDnd !== "undefined" && BoardDnd.DndState && BoardDnd.DndState.dragId) return;
  if (dirtyForm()) return;
  if (document.body && document.body.dataset.editing === "1") return;   // the launch settings window is open
  if (document.hidden) return;
  refreshBoard();
}

// Hook up: start the auto-refresh first (nothing above it can throw), then
// build the button (it is prepended before #boardqueue, which board_queue.js
// refills) and attach the card actions.
function hookUp() {
  startAutoRefresh();
  const root = document.getElementById("board");
  if (!root) return;
  if (!newMissionButton) {
    newMissionButton = document.createElement("button");
    newMissionButton.type = "button";
    newMissionButton.className = "qnew";
    newMissionButton.textContent = t("new.title");
    newMissionButton.title = t("new.title");
    newMissionButton.dataset.formOpen = "0";
    newMissionButton.addEventListener("click", toggleNewMission);
  }
  root.prepend(newMissionButton);
  attachCardActionsTo(boardData);
}

// === export (browser global + CommonJS module.exports) ===
const BoardActions = {
  fetchJson,
  attachCardActions,
  attachCardActionsTo,
  attachRunButtons,
  doAction,
  enableMission,
  confirmActions,
  refreshBoard,
  dirtyForm,
  toggleNewMission,
  createMissionForm,
  attachDependencyField,
  boardFeatureFlags,
  tick,
  startAutoRefresh,
  stopAutoRefresh,
  hookUp,
  getNewMissionButton,
  showState,
};
function attachCardActionsTo(data) {
  boardData = data;
  const box = document.getElementById("boardqueue");
  if (!box) return;
  for (const el of box.querySelectorAll("[data-mission-id]")) {
    attachCardActions(el, data);
  }
}
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardActions;
} else if (typeof document !== "undefined") {
  globalThis.BoardActions = BoardActions;
  hookUp();
}
})();
