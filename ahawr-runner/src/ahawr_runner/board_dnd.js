/* board-scope-wrapped */
(function () {
/* Board drag-and-drop and reordering controls (T019A).
 *
 * Loaded by board.html via <script src="/static/board_dnd.js">.  It turns the
 * queue cards that board_queue.js renders in #boardqueue into movable items:
 *
 *   - HTML5 drag: a queued card is dragged onto another card; the drop side
 *     ("before"/"after") is decided by the cursor's Y within the target.  The
 *     dragged id lives in DndState.dragId (set in dragstart); dragover never
 *     calls dataTransfer.getData() (that stalls the drag) — it only
 *     preventDefaults when a different card is being dragged and marks the
 *     side.  getData is read only in drop, with DndState.dragId as fallback.
 *   - Mobile buttons: "выше" (up) / "ниже" (down) on each queued card.
 *   - Keyboard: Enter opens the focused card, Esc goes back (document level,
 *     regardless of the event target), Alt+arrows move the focused card
 *     (left/right: previous/next slot; up/down: up/down).
 *
 * Every reorder goes through BoardLogic.dropPosition()/BoardLogic.reorder()
 * (board_logic.js), then one API function, postMoveQueue(): POST
 * /api/board/queue/move with the current queue version.  A 409 is shown as
 * "план изменился, обновите" and the board is reloaded from the server.
 *
 * Dragging between groups changes state only where safe: the running card
 * is not draggable at all, and a drop before the running card is refused by
 * BoardLogic, so the running mission stays first.  Other group changes are
 * left to the server's refresh; only the queue state changes here.
 *
 * Every value from data goes through esc() or textContent; data attributes
 * are read through el.dataset.  attachCard() is idempotent (dataset.dndReady),
 * and the MutationObserver skips ticks while attachDnd() is mutating the DOM
 * so it cannot loop on its own mutations.
 */
"use strict";

// esc() lives in the shared board_logic.js; the require() covers node loads of
// this file standalone (board.html always loads board_logic.js first).
const esc = (typeof BoardLogic !== "undefined" ? BoardLogic : require("./board_logic.js")).esc;

// The dependency helpers of board_mission_dependencies.js (the refusal message
// and the move body), looked up like the renderers do in board_queue.js: a
// require() in node, the global the board page sets.
function dependencyModule() {
  if (typeof module !== "undefined" && module.exports) {
    return require("./board_mission_dependencies.js");
  }
  return globalThis.BoardMissionDependencies || null;
}

// Working copy of the board data (the same shape board_queue.js loads:
// { groups, missions, queue, version, cards }) and the id of the card being
// dragged (null when not dragging).
const DndState = { data: null, dragId: null };

// Set while attachDnd() is mutating the DOM: the observer callback skips the
// tick, so the observer cannot loop on its own mutations.
let attaching = false;

// One same-origin GET helper (the board API only).
async function fetchJson(url) {
  const res = await fetch(url, { cache: "no-store" });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(body && body.error ? body.error : "HTTP " + res.status);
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

// The one queue API call.  Sends the move with the current version; a 409
// raises an error carrying the "план изменился, обновите" message.
async function postMoveQueue(mission_id, to_position) {
  const version = DndState.data ? DndState.data.version : null;
  return postQueueJson("/api/board/queue/move", { mission_id, to_position, expected_version: version });
}

// POST one queue API call with the dashboard header; errors as in postMoveQueue.
async function postQueueJson(url, payload) {
  const res = await fetch(url, {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json", "X-AHAWR-Dashboard": "1" },
    body: JSON.stringify(payload),
  });
  let body = null;
  try { body = await res.json(); } catch (e) { /* keep the status */ }
  if (res.status === 409) {
    const err = new Error(body && body.error && body.error.message
      ? body.error.message : t("conflict.plan_changed"));
    err.status = 409;
    err.body = body;
    throw err;
  }
  if (!res.ok) {
    const err = new Error((body && (body.error && body.error.message ? body.error.message
      : body.code)) || "HTTP " + res.status);
    err.status = res.status;
    err.body = body;
    throw err;
  }
  return body;
}

// The refusal of the mission-dependency guard (the _refusal envelope of
// board_api.py): only the dependency rule answers carry code "guard", so with
// the flag off a move never reaches this path.
function isDependencyGuardRefusal(e) {
  const md = dependencyModule();
  return Boolean(md && md.isDependencyRefusal(e));
}

// A move the dependency guard refused: when only the missions that depend on it
// stand in the way, ask "move them too" and resend the same position with
// move_dependents; otherwise show the refusal message naming the ids.  A
// refused move touches nothing on the server, so the caller's refresh leaves the
// card in the column and position it had.
async function handleMoveRefusal(e, missionId, toPosition) {
  const md = dependencyModule();
  if (!md) {
    showState(e.message || t("move.failed"));
    return;
  }
  const askText = md.dependencyGroupConfirm(
    (DndState.data && DndState.data.queue) || [], missionId, e.body,
  );
  if (askText && window.confirm(askText)) {
    const version = DndState.data ? DndState.data.version : null;
    try {
      await postQueueJson(
        "/api/board/queue/move",
        md.buildMoveBody(missionId, toPosition, version, true),
      );
      return;
    } catch (again) {
      showState(again.status === 409
        ? t("conflict.plan_changed")
        : (again.message || t("move.failed")));
      return;
    }
  }
  showState(md.dependencyRefusalMessage(e.body, missionId));
}

// The pure part: given the working queue data, the mission being moved and
// the target mission, return the new queue array.  Uses BoardLogic.
// dropPosition + BoardLogic.reorder, so the running card is rejected and the
// running-first order is preserved by construction.
function moveInData(queue, mission_id, target_id, side, groups) {
  if (typeof BoardLogic === "undefined") {
    throw new Error(t("move.logic_missing"));
  }
  const at = BoardLogic.dropPosition(queue, mission_id, target_id, side, groups);
  return BoardLogic.reorder(queue, mission_id, at);
}

// Attach the controls to one card: up/down buttons (mobile) and the drag
// hooks.  Idempotent: a card with dataset.dndReady === "1" is skipped.
function attachCard(el, data) {
  if (el.dataset.dndReady === "1") return;
  const missionId = el.dataset.missionId;
  const groupKey = el.dataset.group || "";

  // A running card (and any other non-queued card) is not draggable and has
  // no move buttons.
  if (groupKey !== "queued") {
    return;
  }
  el.dataset.dndReady = "1";

  const buttons = document.createElement("span");
  buttons.className = "qmove";
  const up = document.createElement("button");
  up.type = "button";
  up.className = "qmove-up";
  up.textContent = t("btn.up");
  up.title = t("queue.up.title");
  const down = document.createElement("button");
  down.type = "button";
  down.className = "qmove-down";
  down.textContent = t("btn.down");
  down.title = t("queue.down.title");
  buttons.appendChild(up);
  buttons.appendChild(down);
  el.appendChild(buttons);

  el.setAttribute("draggable", "true");

  el.addEventListener("dragstart", (e) => {
    DndState.dragId = missionId;
    e.dataTransfer.setData("text/plain", missionId);
    el.classList.add("qdragging");
  });
  el.addEventListener("dragend", () => {
    DndState.dragId = null;
    el.classList.remove("qdragging");
    clearDropMarks();
  });
  // dragover: no getData (it stalls the drag).  preventDefault whenever the
  // dragged card differs from this one, and mark the drop side.
  el.addEventListener("dragover", (e) => {
    if (!DndState.dragId || DndState.dragId === missionId) return;
    e.preventDefault();
    const rect = el.getBoundingClientRect();
    const side = e.clientY < rect.top + rect.height / 2 ? "before" : "after";
    markDrop(el, side);
  });
  el.addEventListener("dragleave", () => clearDropMarks());
  el.addEventListener("drop", (e) => {
    e.preventDefault();
    const dragId = e.dataTransfer.getData("text/plain") || DndState.dragId;
    DndState.dragId = null;
    clearDropMarks();
    if (!dragId || dragId === missionId) return;
    const rect = el.getBoundingClientRect();
    const side = e.clientY < rect.top + rect.height / 2 ? "before" : "after";
    applyMove(dragId, missionId, side);
  });

  // The buttons live inside the card's <a>: stop the click from navigating.
  up.addEventListener("click", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    moveByStep(missionId, -1);
  });
  down.addEventListener("click", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    moveByStep(missionId, +1);
  });
}

// Mark the card that is currently receiving a drag (and the side).
function markDrop(el, side) {
  clearDropMarks();
  el.classList.add(side === "before" ? "qdrop-before" : "qdrop-after");
}

// Clear any drop marks left on the cards.
function clearDropMarks() {
  const marked = document.querySelectorAll(".qdrop-before, .qdrop-after");
  for (const el of marked) {
    el.classList.remove("qdrop-before", "qdrop-after");
  }
}

// A waiting mission without a queue row (never queued, or taken out by a cleanup) gets a row at the
// end before it is moved; returns the fresh board data.
async function ensureQueued(missionId) {
  const data = await loadBoardData();
  if ((data.queue || []).some((e) => e.mission_id === missionId)) return data;
  await postQueueJson("/api/board/queue/add", {
    mission_id: missionId, enabled: true, expected_version: data.version,
  });
  return loadBoardData();
}

// Move a card by one slot within the queue.  "выше" = -1 (toward the front),
// "ниже" = +1 (toward the back).  The target is the adjacent card in the
// queue order.
function moveByStep(missionId, dir) {
  if (!DndState.data) return;
  const queue = DndState.data.queue || [];
  const idx = queue.findIndex((e) => e.mission_id === missionId);
  if (idx === -1) {
    ensureQueued(missionId).then(refreshBoard, (e) => showState(e.message || t("move.failed")));
    return;
  }
  if (idx + dir < 0 || idx + dir >= queue.length) return;
  const targetId = dir === -1 ? queue[idx - 1].mission_id : queue[idx + 1].mission_id;
  const side = dir === -1 ? "before" : "after";
  applyMove(missionId, targetId, side);
}

// Apply one reorder: compute the new queue with BoardLogic, call the queue
// API, then refresh the board from the server.  A 409 shows
// "план изменился, обновите" and the board is reloaded too; a 403 from the
// mission-dependency guard is asked about or shown, as handleMoveRefusal says.
async function applyMove(missionId, targetId, side) {
  if (!DndState.data) return;
  const groups = DndState.data.groups || {};
  if ((groups.not_completed || []).includes(missionId) || (groups.stopped || []).includes(missionId)) {
    await requeueMission(missionId, targetId, side);
    return;
  }
  if (!(DndState.data.queue || []).some((e) => e.mission_id === missionId)) {
    try {
      DndState.data = await ensureQueued(missionId);
    } catch (e) {
      showState(e.status === 409 ? t("conflict.plan_changed") : (e.message || t("move.failed")));
      return;
    }
  }
  const queue = DndState.data.queue || [];
  let newQueue;
  try {
    newQueue = moveInData(queue, missionId, targetId, side, DndState.data.groups);
  } catch (e) {
    showState(e.message || t("move.refused"));
    return;
  }
  // Skip the no-op (drop onto itself): reorder() returns a fresh array, so
  // compare the mission-id sequence, not the array reference.
  const sameOrder = queue.length === newQueue.length
    && queue.every((e, i) => e.mission_id === newQueue[i].mission_id);
  if (sameOrder) return;
  const pos = newQueue.findIndex((e) => e.mission_id === missionId);
  // the card moves at once; the server answer and the reload below only confirm it (a refusal
  // reloads the real order)
  showMoveAtOnce(newQueue);
  try {
    await postMoveQueue(missionId, pos);
  } catch (e) {
    if (e.status === 409) {
      showState(t("conflict.plan_changed"));
    } else if (isDependencyGuardRefusal(e)) {
      await handleMoveRefusal(e, missionId, pos);
    } else {
      showState(e.message || t("move.failed"));
    }
  }
  await refreshBoard();
  // Notify other views (the Kanban queued column) that the queue changed.
  if (typeof document !== "undefined" && document.dispatchEvent) {
    document.dispatchEvent(new CustomEvent("board:refresh"));
  }
}

// Put a not-completed mission back in the queue: enable it with the retry flag (add it when the
// queue table has no row), then move it to the drop slot, or behind the last waiting mission when
// the drop was on the column and not on a card.
// The card of a not-completed or stopped mission shows in the queued column at once: the queue
// row and the group are changed in the data the views draw from; the loads below only confirm it
// (a refusal reloads the real state in refreshBoard).
function showRequeueAtOnce(missionId, targetId, side) {
  const data = DndState.data;
  if (!data) return;
  const groups = data.groups || {};
  const queue = data.queue || [];
  const row = queue.find((e) => e.mission_id === missionId)
    || { mission_id: missionId, enabled: true, retry_failed: true };
  const rest = queue.filter((e) => e.mission_id !== missionId);
  const at = targetId ? rest.findIndex((e) => e.mission_id === targetId) : -1;
  const place = at < 0 ? rest.length : at + (side === "after" ? 1 : 0);
  const without = (ids) => (ids || []).filter((id) => id !== missionId);
  const moved = rest.slice(0, place).concat([Object.assign({}, row, { enabled: true })], rest.slice(place));
  showMoveAtOnce(moved, {
    not_completed: without(groups.not_completed),
    stopped: without(groups.stopped),
    queued: without(groups.queued).concat([missionId]),
  });
}

async function requeueMission(missionId, targetId, side) {
  showRequeueAtOnce(missionId, targetId, side);
  try {
    const data = await loadBoardData();
    const known = (data.queue || []).some((e) => e.mission_id === missionId);
    if (known) {
      const entries = data.queue.map((e) => (e.mission_id === missionId
        ? Object.assign({}, e, { enabled: true, retry_failed: true }) : e));
      await postQueueJson("/api/board/queue", { entries, expected_version: data.version });
    } else {
      await postQueueJson("/api/board/queue/add", {
        mission_id: missionId, enabled: true, retry_failed: true, expected_version: data.version,
      });
    }
    DndState.data = await loadBoardData();
    const { queue, groups } = DndState.data;
    const waiting = new Set([...(groups.running || []), ...(groups.queued || [])]);
    const lastWaiting = queue.filter((e) => e.mission_id !== missionId && waiting.has(e.mission_id)).pop();
    const target = targetId || (lastWaiting ? lastWaiting.mission_id : null);
    const at = BoardLogic.dropPosition(queue, missionId, target, targetId ? side : "after", groups);
    try {
      await postMoveQueue(missionId, at);
    } catch (e) {
      if (isDependencyGuardRefusal(e)) {
        // shortcut: the enable/add that came first already landed, so the card
        // stays in the queue where the add put it; upgrade when the queue routes
        // take enable and position in one guarded call
        await handleMoveRefusal(e, missionId, at);
      } else {
        throw e;
      }
    }
  } catch (e) {
    showState(e.status === 409 ? t("conflict.plan_changed") : (e.message || t("move.failed")));
  }
  await refreshBoard();
  document.dispatchEvent(new CustomEvent("board:refresh"));
}

// Re-render the DOM from the server: BoardQueue() (board_queue.js) refetches
// and writes #boardqueue; then adopt the fresh data and re-attach.
// Show a new queue order before the server has answered: the views redraw from DndState.data.
function showMoveAtOnce(newQueue, newGroups) {
  DndState.data = Object.assign({}, DndState.data, { queue: newQueue });
  if (newGroups) DndState.data.groups = Object.assign({}, DndState.data.groups, newGroups);
  if (typeof document !== "undefined" && document.dispatchEvent && typeof CustomEvent === "function") {
    document.dispatchEvent(new CustomEvent("board:refresh"));
  }
}

async function refreshBoard() {
  try {
    DndState.data = await loadBoardData();
    // the old queue list is hidden in the Kanban/Lanes/... views: redrawing it only costs requests
    const inView = typeof location !== "undefined" && /^#board\/view\//.test(location.hash || "");
    if (typeof BoardQueue === "function" && !inView) {
      await BoardQueue();
      DndState.data = await loadBoardData();
    }
  } catch (e) {
    showState(e.message || t("board.reload_failed"));
    return;
  }
  attachDnd();
}

// Show a shell message in #boardstate (text only; no innerHTML).
function showState(text) {
  const state = document.getElementById("boardstate");
  if (state) {
    state.textContent = text;
    state.className = "bad";
  }
  // #boardstate is hidden while a view (Kanban, Lanes...) is shown: say it in a visible line too
  if (!state || state.hidden) showNotice(text);
}

function showNotice(text) {
  const body = document.getElementById("boardviewbody");
  if (!body || !body.parentNode) return;
  let notice = document.getElementById("boardnotice");
  if (!notice) {
    notice = document.createElement("div");
    notice.id = "boardnotice";
    notice.setAttribute("role", "status");
    body.parentNode.insertBefore(notice, body);
  }
  notice.textContent = text;
}

// Attach the controls to every queued card in #boardqueue.  Fills
// DndState.data from the same endpoints board_queue.js loads when it is
// still null.  Re-entrant-safe: the observer skips ticks while this is
// mutating the DOM, so it cannot loop on its own mutations.
async function attachDnd() {
  if (attaching) return;
  attaching = true;
  try {
    const box = document.getElementById("boardqueue");
    if (!box) return;
    if (!DndState.data) {
      try {
        DndState.data = await loadBoardData();
      } catch (e) {
        showState(e.message || t("board.load_failed"));
        return;
      }
    }
    const cards = box.querySelectorAll('[data-mission-id][data-group="queued"]');
    for (const el of cards) {
      attachCard(el, DndState.data);
    }
  } finally {
    attaching = false;
  }
}

// Keyboard: Esc goes back at document level (any event target); Enter opens
// the focused card; Alt+arrows move the focused queued card.
function onKeydown(e) {
  if (e.key === "Escape") {
    if (location.hash.startsWith("#board/")) {
      e.preventDefault();
      location.hash = "#board";
    }
    return;
  }
  const el = e.target;
  if (!el || !el.dataset || el.dataset.missionId === undefined) return;
  if (e.key === "Enter" && el.classList.contains("qcard")) {
    e.preventDefault();
    location.hash = "#board/" + el.dataset.missionId;
    return;
  }
  if (!e.altKey || !el.classList.contains("qcard")) return;
  const missionId = el.dataset.missionId;
  if (el.dataset.group !== "queued") return;
  let dir = null;
  if (e.key === "ArrowUp" || e.key === "ArrowLeft") dir = -1;
  else if (e.key === "ArrowDown" || e.key === "ArrowRight") dir = +1;
  if (dir === null) return;
  e.preventDefault();
  moveByStep(missionId, dir);
}

// Hook up: keyboard is handled document-level; a MutationObserver on #board
// sees the moment #boardqueue appears (it does not exist when this script
// loads) and re-attaches after each render.
function hookUp() {
  window.addEventListener("keydown", onKeydown);
  const root = document.getElementById("board");
  if (root) {
    new MutationObserver(() => {
      if (attaching) return;
      attachDnd();
    }).observe(root, { childList: true, subtree: true });
  }
  attachDnd(); // first pass is a no-op until #boardqueue exists
}

// === export (browser global + CommonJS module.exports) ===
// BoardDnd exposes the pure helpers and the state for the node test of T025;
// the browser globals and the hook are set only when a DOM is present.
const BoardDnd = {
  attachCard,
  attachDnd,
  applyMove,
  requeueMission,
  showRequeueAtOnce,
  ensureQueued,
  moveByStep,
  moveInData,
  postMoveQueue,
  refreshBoard,
  loadBoardData,
  DndState,
  esc,
  showNotice,
};
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardDnd;
} else if (typeof document !== "undefined") {
  globalThis.BoardDnd = BoardDnd;
  hookUp();
}
})();
