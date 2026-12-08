/* board-scope-wrapped */
(function () {
"use strict";
/* Kanban view (T010): four state columns as in docs/board-views-mockup.html.
 *
 * The Queued column does not duplicate the queue: its cards get the drag and
 * up/down controls from BoardDnd.attachCard, the card actions from
 * BoardActions.attachCardActions, and the "new mission" button calls
 * BoardActions.toggleNewMission (the same button instance the queue view
 * toggles, supplied by BoardActions.getNewMissionButton).
 *
 * A move (drag or up/down) sends the same request as before; afterwards the
 * queued column is re-rendered from the shared queue data (the
 * "board:refresh" event BoardDnd.applyMove dispatches) instead of waiting
 * for the next summary change. A failed queue load is shown in the queued
 * column with tr("board.load_failed").
 */

const STATE_OF_GROUP = {
  running: "run",
  queued: "q",
  completed: "ok",
  not_completed: "bad",
  stopped: "stp",
  disabled: "off",
};
const COLUMNS = ["run", "q", "stp", "ok", "bad", "off"];
const DONE_STATUSES = ["accepted", "accepted_retry"];

let loadingQueue = false;
// The cards of the latest render: a render that lands while the queue loads replaces the nodes.
let pendingCards = [];
let queueFailed = false;
let refreshHandler = null;
let newButton = null;

// T006: collapsed/expanded mission cards. A card is collapsed by default and
// shows only the name, the mission code and the progress; everything else lives
// in the hidden .card-details section. The expanded state is an in-memory map
// keyed by mission id, so it survives the re-render of a column.
const expandedCards = new Map();
const toggleTimers = new Map();
// A single click waits this long before it toggles: a double click cancels the
// pending toggle, so navigation is not preceded by two visible toggles.
const TOGGLE_DELAY_MS = 250;

// The brief missions endpoint does not contain the canonical live task list. Load
// details only for running missions and keep their task_views/live_state while
// the Kanban view is visible, matching the queue card's source of truth.
const DETAIL_REFRESH_MS = 15000;
const DETAIL_PARALLEL = 1;
const detailCache = new Map();
let detailTimer = null;
let detailBusy = false;
let detailGeneration = 0;
let detailContext = null;
let visibilityHandlerInstalled = false;

// Newest first: the Completed column lists the latest finished mission on top.
function newestFirst(a, b) {
  return String(b.last_at || b.created_at || "").localeCompare(String(a.last_at || a.created_at || ""));
}

function stateOf(mission) {
  return STATE_OF_GROUP[mission.state_group] || "off";
}

function taskCounts(mission, detail = null) {
  const isRunning = stateOf(mission) === "run";

  // Never present the brief mission summary as live progress. It can be stale
  // (for example 5/15 while the canonical run has already grown to 8/21).
  // Running cards stay neutral until the current task index and canonical list
  // have both arrived from the mission detail endpoint.
  if (isRunning) {
    if (!detail || !Array.isArray(detail.task_views)) {
      return { done: null, total: null, pending: true };
    }
    const total = detail.task_views.length;
    const live = detail.live_state || null;
    const taskIndex = live && live.task_index != null ? Number(live.task_index) : NaN;
    if (!Number.isFinite(taskIndex) || taskIndex < 0) {
      return { done: null, total: null, pending: true };
    }
    const current = Math.floor(taskIndex) + 1;
    return { done: total > 0 ? Math.min(current, total) : 0, total, pending: false };
  }

  if (detail && Array.isArray(detail.task_views)) {
    const tasks = detail.task_views;
    const total = tasks.length;
    const done = tasks.filter((task) => DONE_STATUSES.includes(task.status)).length;
    return { done, total, pending: false };
  }

  // Non-running missions continue to use the summary counts. Their task list
  // does not change while a worker is active, so this preserves the existing
  // completed/stopped card behaviour without mixing it with live position.
  const tasks = Array.isArray(mission.tasks) ? mission.tasks : [];
  const done = tasks.filter((task) => DONE_STATUSES.includes(task.status)).length;
  return { done, total: tasks.length, pending: false };
}

function queueModules() {
  if (typeof module !== "undefined" && module.exports) {
    return { dnd: require("./board_dnd.js"), actions: require("./board_actions.js") };
  }
  return { dnd: globalThis.BoardDnd, actions: globalThis.BoardActions };
}

// The dependency renderers of board_mission_dependencies.js, loaded the same
// way as the queue modules: a require() in node, the global the board page sets.
function dependencyModule() {
  if (typeof module !== "undefined" && module.exports) {
    return require("./board_mission_dependencies.js");
  }
  return globalThis.BoardMissionDependencies || null;
}

// The "after: <ids>" line and the waiting / blocked chip of a mission with
// dependencies.  The renderers return "" when the answer carries no depends_on
// (the mission_dependencies flag is off), so a card without dependencies gets
// no node at all and keeps its old markup.
function dependencyNode(el, mission) {
  const md = dependencyModule();
  if (!md) return null;
  const html = md.renderDependencyLine(mission) + md.renderDependencyChip(mission);
  if (!html) return null;
  const box = el("div", { class: "kdeps" });
  box.innerHTML = html;
  return box;
}

// T006: BoardDnd.attachCard and BoardActions.attachCardActions append their
// nodes (the .qmove and .qactions groups, the Run buttons) straight to the
// card. After the attach calls those nodes move into the hidden .card-details
// section, so a collapsed card shows only its head. board_actions.js is not
// changed: it keeps appending to the card, this moves the nodes afterwards.
function moveActionsIntoDetails(card) {
  const details = card.querySelector(".card-details");
  if (!details) return;
  for (const node of [...card.children]) {
    if (node.classList.contains("kcard-head") || node.classList.contains("card-details")) continue;
    details.append(node);
  }
}

function attachQueuedCards(controls, cards) {
  for (const card of cards) {
    controls.dnd.attachCard(card, controls.dnd.DndState.data);
    controls.actions.attachCardActions(card, controls.dnd.DndState.data);
  }
  attachRunCards(controls);
  for (const card of cards) moveActionsIntoDetails(card);
}

// The Running, Stopped and Disabled cards get their buttons: Stop on a running card moves it to the
// Stopped column, Enable on a disabled card takes it out of the Disabled column.
const ACTION_COLUMNS = ["run", "bad", "stp", "off"];

function attachColumnActions(controls, body) {
  for (const key of ACTION_COLUMNS) {
    const column = body.querySelector('[data-col="' + key + '"]');
    if (!column) continue;
    for (const card of column.querySelectorAll(".kcard")) {
      controls.actions.attachCardActions(card, controls.dnd.DndState.data);
      moveActionsIntoDetails(card);
    }
  }
}

// "Run next" / "Run now" on the cards of the open columns (running, queued, not completed);
// the actions module adds nothing while the run_mission_from_card flag is off.
// BoardActions.attachRunButtons is async (it awaits the flag fetch before it appends),
// so the move into the details waits for its promise instead of running beside it.
function attachRunCards(controls) {
  if (typeof controls.actions.attachRunButtons !== "function") return;
  const body = document.getElementById("boardviewbody");
  if (!body) return;
  for (const column of body.querySelectorAll(".kcol")) {
    if (column.dataset.col === "ok") continue;
    for (const card of column.querySelectorAll(".kcard")) {
      Promise.resolve(controls.actions.attachRunButtons(card, controls.dnd.DndState.data)).then(() => moveActionsIntoDetails(card));
    }
  }
}

// A not-completed card is dragged into the Queued column to put the mission back in the queue
// (the column handles a drop beside the cards; a drop on a card is handled by the card).
const REQUEUE_GROUPS = ["not_completed", "stopped", "disabled"];
// A card is dragged into the Disabled column from these groups (a running mission is stopped
// first, with its own button and confirmation).
const DISABLE_GROUPS = ["queued", "not_completed", "stopped"];
// the columns a card leaves when its mission is put back in the queue
const LEAVING_STATES = ["bad", "stp", "off"];

function attachRequeueDrag(controls, body) {
  const dnd = controls.dnd;
  const column = body.querySelector('[data-col="q"]');
  const sources = ["bad", "stp", "off"]
    .map((key) => body.querySelector('[data-col="' + key + '"]'))
    .filter((source) => source);
  for (const card of sources.flatMap((source) => [...source.querySelectorAll(".kcard")])) {
    card.setAttribute("draggable", "true");
    card.addEventListener("dragstart", (e) => {
      dnd.DndState.dragId = card.dataset.missionId;
      e.dataTransfer.setData("text/plain", card.dataset.missionId);
    });
    card.addEventListener("dragend", () => {
      dnd.DndState.dragId = null;
      if (column) column.classList.remove("drop");
    });
  }
  if (!column) return;
  const notCompleted = (id) => {
    const data = dnd.DndState.data;
    return Boolean(id && data && data.groups
      && REQUEUE_GROUPS.some((group) => (data.groups[group] || []).includes(id)));
  };
  column.addEventListener("dragover", (e) => {
    if (!notCompleted(dnd.DndState.dragId)) return;
    e.preventDefault();
    column.classList.add("drop");
  });
  column.addEventListener("dragleave", (e) => {
    if (!column.contains(e.relatedTarget)) column.classList.remove("drop");
  });
  column.addEventListener("drop", (e) => {
    column.classList.remove("drop");
    if (e.defaultPrevented) return;
    e.preventDefault();
    const dragId = e.dataTransfer.getData("text/plain") || dnd.DndState.dragId;
    dnd.DndState.dragId = null;
    if (!notCompleted(dragId)) return;
    const disabled = ((dnd.DndState.data.groups || {}).disabled || []).includes(dragId);
    // a disabled mission is enabled first, then put in the queue like a failed one
    if (disabled) controls.actions.enableMission(dragId).then(() => dnd.requeueMission(dragId, null, null));
    else dnd.requeueMission(dragId, null, null);
  });
}

// Drop a card on the Disabled column: the mission is disabled through the same action as the
// card's Disable button (the card moves at once, the server answer only confirms it).
function attachDisableDrag(controls, body) {
  const dnd = controls.dnd;
  const column = body.querySelector('[data-col="off"]');
  if (!column || !controls.actions || typeof controls.actions.doAction !== "function") return;
  const canDisable = (id) => {
    const data = dnd.DndState.data;
    return Boolean(id && data && data.groups
      && DISABLE_GROUPS.some((group) => (data.groups[group] || []).includes(id)));
  };
  column.addEventListener("dragover", (e) => {
    if (!canDisable(dnd.DndState.dragId)) return;
    e.preventDefault();
    column.classList.add("drop");
  });
  column.addEventListener("dragleave", (e) => {
    if (!column.contains(e.relatedTarget)) column.classList.remove("drop");
  });
  column.addEventListener("drop", (e) => {
    column.classList.remove("drop");
    if (e.defaultPrevented) return;
    e.preventDefault();
    const dragId = e.dataTransfer.getData("text/plain") || dnd.DndState.dragId;
    dnd.DndState.dragId = null;
    if (canDisable(dragId)) controls.actions.doAction("disable", dragId);
  });
}

// Move a card to another column before the server has answered (a button or a drop): the card,
// both counters and the group lists of the shared board data follow. A later redraw from the
// server summary confirms it, or puts the card back when the server refused.
function moveCardAtOnce(missionId, toKey) {
  const body = typeof document !== "undefined" ? document.getElementById("boardviewbody") : null;
  if (!body) return false;
  const columns = [...body.querySelectorAll(".kcol")];
  const from = columns.find((col) => [...col.querySelectorAll(".kcard")]
    .some((c) => c.dataset.missionId === missionId));
  const to = columns.find((col) => col.dataset.col === toKey);
  if (!from || !to || from === to) return false;
  const card = [...from.querySelectorAll(".kcard")].find((c) => c.dataset.missionId === missionId);
  const fromCards = from.querySelector(".kcol-cards");
  const toCards = to.querySelector(".kcol-cards");
  if (!fromCards || !toCards) return false;
  fromCards.replaceChildren(...[...fromCards.children].filter((c) => c !== card));
  toCards.replaceChildren(card, ...[...toCards.children]);
  for (const col of [from, to]) setCount(col, col.querySelectorAll(".kcard").length);
  refilter(body);
  const { dnd } = queueModules();
  const groups = dnd && dnd.DndState.data ? dnd.DndState.data.groups : null;
  const group = Object.keys(STATE_OF_GROUP).find((key) => STATE_OF_GROUP[key] === toKey);
  if (groups && group) {
    for (const key of Object.keys(groups)) {
      groups[key] = (groups[key] || []).filter((id) => id !== missionId);
    }
    groups[group] = [missionId, ...(groups[group] || [])];
  }
  return true;
}

function newMissionButton(controls, ctx) {
  if (!controls.actions || typeof controls.actions.toggleNewMission !== "function") {
    return null;
  }
  if (!newButton) {
    newButton = controls.actions.getNewMissionButton ? controls.actions.getNewMissionButton() : null;
    if (!newButton) {
      newButton = document.createElement("button");
      newButton.type = "button";
      newButton.className = "qnew";
      newButton.dataset.formOpen = "0";
      newButton.addEventListener("click", () => {
        try {
          controls.actions.toggleNewMission();
        } catch (e) { /* the queue view owns the button state */ }
      });
    }
  }
  newButton.textContent = ctx.tr("kan.new");
  return newButton;
}

function queuedColumn(ctx, key, missions, cards, controls) {
  const { el, tr } = ctx;
  const nodes = missions.map((mission, i) => missionCard(ctx, mission, i));
  if (cards) cards.push(...nodes);
  const children = [el("h3", {}, [
    el("span", { text: tr("st." + key) }),
    el("span", { class: "mono", text: String(missions.length) }),
    newMissionButton(controls, ctx),
  ])];
  if (queueFailed) {
    children.push(el("p", { class: "bv-note", text: tr("board.load_failed") }));
  } else {
    children.push(el("div", { class: "kcol-cards" }, nodes));
  }
  return el("div", { class: "kcol", "data-col": key }, children);
}

function detailsIdOf(missionId) {
  return "card-details-" + missionId;
}

// The only place a card changes on toggle: the card class, the header aria
// state and the details visibility. Nothing else is touched, no redraw.
function setCardExpanded(card, head, details, missionId, expanded) {
  if (expanded) expandedCards.set(missionId, true);
  else expandedCards.delete(missionId);
  card.classList.toggle("open", expanded);
  head.setAttribute("aria-expanded", expanded ? "true" : "false");
  details.hidden = !expanded;
}

function toggleCard(card, head, details, missionId) {
  setCardExpanded(card, head, details, missionId, !expandedCards.has(missionId));
}

function cancelCardToggle(missionId) {
  const timer = toggleTimers.get(missionId);
  if (!timer) return;
  clearTimeout(timer);
  toggleTimers.delete(missionId);
}

// A click arms the toggle; a second click or a double click cancels it, so a
// double click navigates without toggling. The timer never holds the node
// event loop (browser timers have no unref, they simply keep running).
function scheduleCardToggle(card, head, details, missionId) {
  cancelCardToggle(missionId);
  const timer = setTimeout(() => {
    toggleTimers.delete(missionId);
    toggleCard(card, head, details, missionId);
  }, TOGGLE_DELAY_MS);
  if (typeof timer.unref === "function") timer.unref();
  toggleTimers.set(missionId, timer);
}

// Buttons, links and inputs inside the card keep their own clicks: they never
// reach the toggle.
function isInteractiveTarget(event) {
  const target = event && event.target;
  return Boolean(target && typeof target.closest === "function"
    && target.closest("button, a, input, select, textarea, label"));
}

function missionCard(ctx, mission, position) {
  const { el, tr } = ctx;
  const id = mission.mission_id;
  const name = mission.name || id;
  const project = mission.project || {};
  const projectKey = project.key || "";
  const { done, total, pending } = taskCounts(mission, detailCache.get(id));
  // The first chip is the completed/total count and stays on the collapsed
  // card; the remaining figure chips move into the details section.
  const [countChip, ...detailChips] = figureChips(ctx, mission, done, total, pending);
  const expanded = expandedCards.has(id);
  const detailsId = detailsIdOf(id);
  const details = el("div", { class: "card-details", id: detailsId }, [
    projectKey ? el("div", {}, [el("span", { class: "kchip", text: project.name || projectKey })]) : null,
    detailChips.length ? el("div", { class: "kchips" }, detailChips) : null,
    dependencyNode(el, mission),
  ]);
  const head = el("div", {
    class: "kcard-head",
    tabindex: "0",
    role: "button",
    "aria-expanded": expanded ? "true" : "false",
    "aria-controls": detailsId,
  }, [
    el("b", { text: name }),
    el("span", { class: "mono", text: id }),
    el("div", { class: "bar", "aria-label": pending ? tr("kan.progress_loading") : tr("kan.progress") }, [
      el("i", { style: "width:" + (!pending && total > 0 ? Math.round(100 * done / total) : 0) + "%" })
    ]),
    el("div", { class: "kchips" }, [countChip]),
  ]);
  const card = el("div", {
    class: "bv-card kcard" + (expanded ? " open" : ""),
    "data-id": id,
    "data-project": projectKey,
    "data-mission-id": id,
    "data-group": mission.state_group || "",
    "data-position": String(position),
    "data-search": (name + " " + id).toLowerCase(),
  }, [head, details]);
  details.hidden = !expanded;
  card.addEventListener("click", (event) => {
    if (isInteractiveTarget(event)) return;
    scheduleCardToggle(card, head, details, id);
  });
  card.addEventListener("dblclick", () => cancelCardToggle(id));
  head.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    toggleCard(card, head, details, id);
  });
  return card;
}

function figureChips(ctx, mission, done, total, pending = false) {
  const { el, tr } = ctx;
  const num = (v) => (v === null || v === undefined || v === "" || !Number.isFinite(Number(v)) ? null : Number(v));
  const attempts = num(mission.attempts);
  const hours = num(mission.hours);
  const cost = num(mission.cost);
  const tps = num(mission.tok_s);
  const tpsLocal = num(mission.tok_s_local);
  const tpsCloud = num(mission.tok_s_cloud);
  const cache = num(mission.cache_ratio);
  const think = num(mission.thinking_share);
  const chips = [pending ? "…" : tr("of", { a: done, b: total })];
  const since = mission.started_at || mission.created_at;
  if (since && Number.isFinite(Date.parse(since))) {
    const d = new Date(Date.parse(since));
    const p = (n) => String(n).padStart(2, "0");
    chips.push(tr("kan.since", { d: d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate()) }));
  }
  if (attempts) chips.push(tr("att", { n: attempts }));
  if (hours) chips.push(tr("hours", { n: hours.toFixed(1) }));
  if (cost) chips.push("$" + cost.toFixed(2));
  if (tpsLocal && tpsCloud) {
    chips.push(tr("s.tps_local", { n: Math.round(tpsLocal) }), tr("s.tps_cloud", { n: Math.round(tpsCloud) }));
  } else if (tps) chips.push(tr("s.tps", { n: Math.round(tps) }));
  if (cache) chips.push(tr("cache", { n: Math.round(cache * 100) }));
  if (think !== null) chips.push(tr("think", { n: Math.round(think * 100) }));
  return chips.map((text) => el("span", { class: "ch", text }));
}

function column(ctx, key, missions, cards, controls) {
  const { el, tr } = ctx;
  if (key === "q") return queuedColumn(ctx, key, missions, cards, controls);
  const nodes = missions.map((mission, i) => missionCard(ctx, mission, i));
  if (cards) cards.push(...nodes);
  const children = [el("h3", {}, [
    el("span", { text: tr("st." + key) }),
    el("span", { class: "mono", text: String(missions.length) }),
  ]), el("div", { class: "kcol-cards" }, nodes)];
  return el("div", { class: "kcol", "data-col": key }, children);
}

let lastCtx = null;

function kanbanIsVisible() {
  const body = document.getElementById("boardviewbody");
  if (!body || body.hidden || !body.querySelector(".kb") || document.hidden) return false;

  // The Board runs in an iframe. Its document can remain visible according to
  // document.hidden even while the parent dashboard hides the iframe (for
  // example, after switching from Missions to Runs). Check the embedding frame
  // too, so background Kanban polling never competes with the run/task-list UI.
  try {
    const frame = window.frameElement;
    if (frame) {
      const style = window.parent.getComputedStyle(frame);
      const rect = frame.getBoundingClientRect();
      if (style.display === "none" || style.visibility === "hidden" || rect.width === 0 || rect.height === 0) {
        return false;
      }
    }
  } catch (e) {
    // If the frame cannot be inspected, retain the in-frame visibility check.
  }
  return true;
}

function scheduleDetailRefresh() {
  clearTimeout(detailTimer);
  detailTimer = null;
  // Keep a lightweight visibility check while the iframe is hidden. The
  // refresh function exits before making any API request in that state.
  if (!detailContext) return;
  detailTimer = setTimeout(refreshKanbanDetails, DETAIL_REFRESH_MS);
}

// Stop the detail timer for good: used when the frame leaves the kanban view and
// by the node test so the event loop exits.
function stopDetailRefresh() {
  clearTimeout(detailTimer);
  detailTimer = null;
  detailContext = null;
  for (const timer of toggleTimers.values()) clearTimeout(timer);
  toggleTimers.clear();
}

function paintMissionProgress(ctx, mission, detail) {
  const body = document.getElementById("boardviewbody");
  if (!body) return;
  const card = [...body.querySelectorAll(".kcard[data-mission-id]")]
    .find((node) => node.dataset.missionId === mission.mission_id);
  if (!card) return;

  const { done, total, pending } = taskCounts(mission, detail);
  const pct = !pending && total > 0 ? Math.round(100 * done / total) : 0;
  const bar = card.querySelector(".bar i");
  if (bar) bar.style.width = pct + "%";
  const chip = card.querySelector(".kchips .ch");
  if (chip) chip.textContent = pending ? "…" : ctx.tr("of", { a: done, b: total });
}

async function refreshKanbanDetails() {
  detailTimer = null;
  if (!detailContext) return;
  if (!kanbanIsVisible()) {
    scheduleDetailRefresh();
    return;
  }
  if (detailBusy) {
    scheduleDetailRefresh();
    return;
  }
  const ctx = detailContext;
  const generation = detailGeneration;
  const missions = Array.isArray(ctx.missions) ? ctx.missions : [];
  const running = missions.filter((mission) => stateOf(mission) === "run" && mission.mission_id);
  const ids = [...new Set(running.map((mission) => mission.mission_id))];
  if (!ids.length) return;

  const get = globalThis.getJSON;
  if (typeof get !== "function") {
    scheduleDetailRefresh();
    return;
  }

  detailBusy = true;
  let next = 0;
  async function worker() {
    while (next < ids.length) {
      const id = ids[next++];
      try {
        const detail = await get("/api/board/missions/" + encodeURIComponent(id));
        if (generation !== detailGeneration) return;
        if (!detail || !Array.isArray(detail.task_views)) continue;
        // Only cache a usable canonical response. An empty task_views array is
        // still valid and must not fall back to the brief summary.
        detailCache.set(id, detail);
        const mission = running.find((item) => item.mission_id === id);
        if (mission) paintMissionProgress(ctx, mission, detail);
      } catch (e) {
        // Keep the last successful detail on transient errors. On a fresh render
        // there is no cache yet, so the card correctly remains in the neutral
        // loading state instead of displaying stale summary counts.
      }
    }
  }

  try {
    await Promise.all(Array.from({ length: Math.min(DETAIL_PARALLEL, ids.length) }, worker));
  } finally {
    detailBusy = false;
    if (generation === detailGeneration) scheduleDetailRefresh();
  }
}

function startKanbanDetailRefresh(ctx) {
  detailContext = ctx;
  detailGeneration += 1;
  clearTimeout(detailTimer);
  detailTimer = null;
  if (!visibilityHandlerInstalled) {
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        clearTimeout(detailTimer);
        detailTimer = null;
      } else if (detailContext && kanbanIsVisible() && !detailBusy) {
        refreshKanbanDetails();
      }
    });
    visibilityHandlerInstalled = true;
  }
  refreshKanbanDetails();
}

// Re-render the queued column from the current queue data: the card order
// comes from the queue, so the moved mission appears without waiting for the
// next summary change.
function requeue(controls, ctx) {
  const { el } = ctx;
  const body = document.getElementById("boardviewbody");
  if (!body) return;
  const col = body.querySelector('[data-col="q"]');
  if (!col) return;
  const queue = controls.dnd.DndState.data && controls.dnd.DndState.data.queue
    ? controls.dnd.DndState.data.queue : [];
  // the queue data is fresher than the summary of the last render: a failed mission put back in the
  // queue (BoardDnd.requeueMission) is queued there, and its card leaves the Not completed column
  const groups = (controls.dnd.DndState.data && controls.dnd.DndState.data.groups) || {};
  const fresh = new Set(groups.queued || []);
  const byId = {};
  for (const m of ctx.missions || []) {
    if (stateOf(m) === "q") byId[m.mission_id] = m;
    else if (LEAVING_STATES.includes(stateOf(m)) && fresh.has(m.mission_id)) {
      byId[m.mission_id] = Object.assign({}, m, { state_group: "queued" });
    }
  }
  const leavingColumns = LEAVING_STATES
    .map((key) => body.querySelector('[data-col="' + key + '"]')).filter((c) => c);
  for (const leaving of leavingColumns) {
    const leavingCards = leaving.querySelector(".kcol-cards");
    if (!leavingCards) continue;
    const kept = [...leavingCards.querySelectorAll(".kcard")].filter((card) => !fresh.has(card.dataset.missionId));
    leavingCards.replaceChildren(...kept);
  }
  const ordered = queue
    .map((entry) => byId[entry.mission_id])
    .filter((m) => m);
  // a waiting mission that is not in the queue table yet goes to the end
  for (const id of Object.keys(byId)) if (!queue.some((e) => e.mission_id === id)) ordered.push(byId[id]);
  const head = col.querySelector("h3");
  col.replaceChildren(
    head,
    el("div", { class: "kcol-cards" }, ordered.map((m, i) => missionCard(ctx, m, i))),
  );
  attachQueuedCards(controls, [...col.querySelectorAll(".kcard")]);
  setCount(col, ordered.length);
  for (const leaving of leavingColumns) setCount(leaving, leaving.querySelectorAll(".kcard").length);
  refilter(body);
}

// redrawn cards are filtered again, which also counts only the cards that stay visible
function refilter(body) {
  if (globalThis.BoardViews) globalThis.BoardViews.applyFilter(body);
}

function setCount(column, count) {
  const mark = column.querySelector("h3 .mono");
  if (mark) mark.textContent = String(count);
}

function onRefresh() {
  if (!lastCtx) return;
  const { dnd, actions } = queueModules();
  if (!dnd || !actions || !dnd.DndState.data) return;
  requeue({ dnd, actions }, lastCtx);
}

function render(body, ctx) {
  const { el, tr } = ctx;
  // A new render replaces every card node: a pending single-click toggle of
  // the old nodes must not fire against them.
  for (const timer of toggleTimers.values()) clearTimeout(timer);
  toggleTimers.clear();
  if (!ctx.data) {
    body.append(el("p", { class: "bv-note", text: tr(ctx.offlineKey || "board.offline") }));
    return;
  }
  body.append(el("p", { class: "bv-note", text: tr("kan.hint") }));
  const missions = Array.isArray(ctx.missions) ? ctx.missions : [];
  // A full Kanban render starts a fresh detail cycle. Do not briefly display
  // cached progress from a previous run/session while the current detail is
  // being fetched; running cards will show an ellipsis until refreshed.
  detailCache.clear();
  const queued = [];
  const { dnd, actions } = queueModules();
  const controls = { dnd, actions };
  lastCtx = ctx;
  const known = dnd && dnd.DndState.data && dnd.DndState.data.queue ? dnd.DndState.data.queue : [];
  const rank = (mission) => {
    const at = known.findIndex((e) => e.mission_id === mission.mission_id);
    return at < 0 ? known.length : at;
  };
  const byQueue = (list) => (known.length ? list.slice().sort((a, b) => rank(a) - rank(b)) : list);
  queueFailed = false;
  body.append(el("div", { class: "kb" }, COLUMNS.map((key) => column(
    ctx,
    key,
    key === "q" ? byQueue(missions.filter((mission) => stateOf(mission) === key))
      : key === "ok" ? missions.filter((mission) => stateOf(mission) === key).sort(newestFirst)
        : missions.filter((mission) => stateOf(mission) === key),
    key === "q" ? queued : null,
    controls,
  ))));
  startKanbanDetailRefresh(ctx);
  if (!dnd || !actions) return;
  attachRequeueDrag(controls, body);
  attachDisableDrag(controls, body);
  if (dnd.DndState.data) attachColumnActions(controls, body);
  if (dnd.DndState.data) attachQueuedCards(controls, queued);
  else loadQueueData(controls, queued, ctx);
  // Re-render the queued column when a move lands (BoardDnd.applyMove
  // dispatches "board:refresh" after a successful move).
  if (!refreshHandler) {
    refreshHandler = onRefresh;
    document.addEventListener("board:refresh", refreshHandler);
  }
}

// Put the already drawn queued cards in the queue order (the nodes are kept).
function sortCards(queue, cards) {
  const rank = (card) => {
    const at = queue.findIndex((e) => e.mission_id === card.dataset.missionId);
    return at < 0 ? queue.length : at;
  };
  const parent = cards.length ? cards[0].parentNode : null;
  if (!parent || !queue.length) return;
  for (const card of cards.slice().sort((a, b) => rank(a) - rank(b))) parent.appendChild(card);
}

function loadQueueData(controls, cards, ctx) {
  const dnd = controls.dnd;
  pendingCards = cards;
  if (loadingQueue) return;
  loadingQueue = true;
  dnd.loadBoardData()
    .then((data) => {
      dnd.DndState.data = data;
      sortCards(data.queue || [], pendingCards);
      attachQueuedCards(controls, pendingCards);
    })
    .catch(() => {
      queueFailed = true;
      const body = document.getElementById("boardviewbody");
      if (body) {
        const col = body.querySelector('[data-col="q"]');
        if (col) {
          const cardsDiv = col.querySelector(".kcol-cards");
          if (cardsDiv) cardsDiv.replaceChildren();
          const note = document.createElement("p");
          note.className = "bv-note";
          note.textContent = ctx.tr("board.load_failed");
          col.appendChild(note);
        }
      }
    })
    .finally(() => { loadingQueue = false; });
}

function select(card) {
  return card.dataset.id;
}

function open(id) {
  const back = location.hash.replace(/^#/, "") || "board";
  (typeof window !== "undefined" && window.top ? window.top : globalThis).location.href = "/#mission=" + encodeURIComponent(id) + "&from=" + encodeURIComponent(back);
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    render, select, open, stateOf, taskCounts, requeue, onRefresh, moveCardAtOnce, stopDetailRefresh,
    DISABLE_GROUPS,
  };
} else if (globalThis.BoardViews) {
  globalThis.BoardKanban = { moveCardAtOnce };
  globalThis.BoardViews.register("kan", { render, select, open });
}
})();
