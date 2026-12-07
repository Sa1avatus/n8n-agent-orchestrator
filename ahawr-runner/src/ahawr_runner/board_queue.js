/* board-scope-wrapped */
(function () {
/* Board top-level render (T019): the queue view with mission cards.
 *
 * Loaded by board.html via <script src="/static/board_queue.js"> and also
 * usable from node via CommonJS require (UMD-style export below).
 *
 * BoardQueue() is the render function the shell (board.js) calls for the
 * #board fragment: it loads the /api/board data and renders
 * #boardqueue.  The pure renderQueue(data) builds the view from a plain
 * object matching the /api/board responses, so it can be tested in node
 * without a DOM.
 *
 * Data shape (assembled by BoardQueue from the endpoints):
 *   groups:  { running: [id, ...], queued: [id, ...],
 *              completed: [id, ...], not_completed: [id, ...],
 *              disabled: [id, ...] }        // GET /api/board/missions
 *   missions: [ { mission_id, name, ... } ] // GET /api/board/missions
 *   queue:    [ { position, mission_id, ... } ]
 *   version:  "..."                         // GET /api/board/queue
 *   cards:    { mission_id: { live_state, task_views, stats } }
 *              // GET /api/board/missions/{id} and /api/board/missions/{id}/stats
 *
 * Every value taken from server data flows through esc() (board_logic.js's
 * esc, with a local fallback when that script failed to load).
 * No drag-and-drop and no actions here (the next tasks).
 */
"use strict";

// esc() lives in the shared board_logic.js; the require() covers node loads of
// this file standalone (board.html always loads board_logic.js first).
const esc = (typeof BoardLogic !== "undefined" ? BoardLogic : require("./board_logic.js")).esc;

// The dependency renderers of board_mission_dependencies.js.  board.html loads
// that script after this one, so the renderers are looked up when a card is
// built; the require() covers node loads of this file alone.  A card gets no
// dependency markup when the module did not load at all.
function dependencyRenderers() {
  if (typeof module !== "undefined" && module.exports) {
    return require("./board_mission_dependencies.js");
  }
  return globalThis.BoardMissionDependencies || null;
}

// The six groups in display order, keyed by the store's group names.
const GROUPS = [
  { key: "running", titleKey: "queue.group.running" },
  { key: "queued", titleKey: "queue.group.queued" },
  { key: "completed", titleKey: "queue.group.completed" },
  { key: "not_completed", titleKey: "queue.group.not_completed" },
  { key: "stopped", titleKey: "queue.group.stopped" },
  { key: "disabled", titleKey: "queue.group.disabled" },
];

// Compact token count: 1234567 -> "1.2M".
function fmtTokens(v) {
  const n = Number(v) || 0;
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + "M";
  if (n >= 1_000) return (n / 1_000).toFixed(1) + "K";
  return String(Math.round(n));
}

// Total run time (worker hours + reviewer minutes) as "1.3 h" / "25 min".
function fmtTime(workerHours, reviewerMinutes) {
  const minutes = (Number(workerHours) || 0) * 60 + (Number(reviewerMinutes) || 0);
  if (minutes >= 60) return t("hours", { n: (minutes / 60).toFixed(1) });
  return t("s.min", { n: String(Math.round(minutes)) });
}

// A ratio (0..1) as a percent; "—" when there is nothing to count.
// Speed of the Worker's steps; when both a local and a cloud provider took part, both speeds with their names.
function fmtSpeed(stats) {
  if (!stats || stats.tok_per_s == null) return "—";
  const local = Number(stats.tok_per_s_local) || 0;
  const cloud = Number(stats.tok_per_s_cloud) || 0;
  if (local > 0 && cloud > 0) {
    return t("s.tps_local", { n: Math.round(local) }) + " · " + t("s.tps_cloud", { n: Math.round(cloud) });
  }
  return t("s.tps", { n: Math.round(Number(stats.tok_per_s)) });
}

function fmtPercent(ratio, parts) {
  const total = Number(parts) || 0;
  if (total <= 0) return "—";
  const r = Number(ratio);
  if (!isFinite(r) || r < 0) return "—";
  return Math.round(r * 100) + "%";
}

// One mission card: name, mission_id, state, task n of total, progress bar,
// total attempts, time, tokens, cache share, cost, avg tok/s, thinking share.
// Returns the escaped HTML string of the card.
function cardHtml(mission, position, groupKey, card) {
  const id = mission.mission_id;
  const live = card ? card.live_state : null;
  const stats = card ? card.stats : null;
  const views = card && card.task_views ? card.task_views : [];
  const total = views.length;
  const taskN = live && live.task_index != null ? Number(live.task_index) + 1 : null;
  const pct = taskN && total > 0
    ? Math.round(Math.max(0, Math.min(100, (taskN / total) * 100)))
    : 0;

  const status = live && live.status ? live.status : groupKey;
  const attempts = stats
    ? Object.values(stats.tasks || {}).reduce((s, t) => s + (Number(t.attempts) || 0), 0)
    : 0;
  const time = stats ? fmtTime(stats.worker_hours, stats.reviewer_minutes) : "—";
  const tokens = stats ? fmtTokens((Number(stats.input_tokens) || 0) + (Number(stats.output_tokens) || 0)) : "—";
  const cache = stats ? fmtPercent(stats.cache_ratio, (Number(stats.cache_read_tokens) || 0) + (Number(stats.cache_write_tokens) || 0)) : "—";
  const cost = stats && stats.cost_usd != null ? "$" + Number(stats.cost_usd).toFixed(2) : "—";
  const speed = fmtSpeed(stats);
  const thinking = stats ? fmtPercent(
    stats.thinking_steps ? stats.thinking_runs / stats.thinking_steps : 0,
    stats.thinking_steps,
  ) : "—";

  // Both renderers return "" when the answer carries no depends_on (the
  // mission_dependencies flag is off), so such a card keeps its old markup.
  const md = dependencyRenderers();
  const dependencyHtml = md ? md.renderDependencyLine(mission) + md.renderDependencyChip(mission) : "";

  return (
    `<a class="qitem qcard qcard-${esc(groupKey)}" href="#board/${esc(id)}" ` +
    `data-mission-id="${esc(id)}" data-group="${esc(groupKey)}" data-position="${esc(position)}" draggable="false">` +
    `<span class="pos">${esc(position + 1)}</span>` +
    `<span class="name">${esc(mission.name)}</span>` +
    `<span class="id">${esc(id)}</span>` +
    `<span class="status">${esc(status)}</span>` +
    `<div class="qmeta">` +
    `<span class="qtask">${taskN != null ? esc(t("queue.task_of", { a: taskN, b: total })) : esc("—")}</span>` +
    `<span class="qbar"><span class="qbarfill" style="width:${esc(pct)}%"></span></span>` +
    `<span class="qstats" title="${esc(t("queue.stats.title"))}">` +
    esc(t("queue.stats", { attempts, time, tokens, cache, cost, speed, thinking })) + `</span>` +
    `</div>` +
    dependencyHtml +
    `</a>`
  );
}

// === the queue side of the runs filter hash ===
// The runs shell writes its filter and grouping mode into the board frame's hash
// (dashboard.html writeUrl and the forward handler): "#mission=m1&role=worker&group=mission".
// A hash that is not a board path has no rule in board.js's route(), so the queue reads
// it here: only "mission" names missions, the run fields (status, role, provider, model,
// cwd) and the runs grouping mode have no queue counterpart and are ignored.
// shortcut: this parse mirrors dashboard.html's parseFilter; upgrade when a shared parser
// module (board_logic.js) exists, so the two copies cannot drift.
const QUEUE_FILTER_FIELDS = ["mission"];   // the filter fields the queue can answer on

// loop guard of the queue redraw: the handler reads the hash and never writes it, so a
// redraw can come only from a real hash change; one identical hash redraws the queue at
// most QUEUE_REDRAW_GUARD_LIMIT times before the handler stops.
const QUEUE_REDRAW_GUARD_LIMIT = 3;

// Parse "#field=value&..." into { field: [values, ...] }, keeping only the fields the
// queue can answer on.  "#board", "#board/<id>" and garbage carry no filter.
function parseQueueHash(hash) {
  const raw = String(hash ?? "").trim().replace(/^#/, "");
  const filter = {};
  if (!raw || raw.split("/")[0] === "board") return filter;
  for (const part of raw.split("&")) {
    const eq = part.indexOf("=");
    if (eq <= 0) continue;
    let field, value;
    try {
      field = decodeURIComponent(part.slice(0, eq));
      value = decodeURIComponent(part.slice(eq + 1));
    } catch (e) {
      continue;  // shortcut: a broken percent escape names no value, the rest still parses
    }
    if (!QUEUE_FILTER_FIELDS.includes(field) || !value) continue;
    (filter[field] ||= []).push(value);
  }
  return filter;
}

// Pure render: the five groups with their mission cards, in the store's
// group order, missions inside a group in queue position.  Returns the
// escaped HTML string of the whole #boardqueue content.  filter (from
// parseQueueHash, or null) draws only the missions its "mission" values name;
// with no filter the markup is unchanged.
function renderQueue(data, filter = null) {
  const groups = data.groups || {};
  const missions = data.missions || [];
  const queue = data.queue || [];
  const cards = data.cards || {};
  const byId = {};
  for (const m of missions) byId[m.mission_id] = m;
  const positionOf = {};
  for (const e of queue) positionOf[e.mission_id] = Number(e.position) || 0;
  const wanted = filter && Array.isArray(filter.mission) && filter.mission.length
    ? new Set(filter.mission)
    : null;

  const html = [];
  for (const g of GROUPS) {
    const ids = Array.isArray(groups[g.key]) ? groups[g.key] : [];
    ids.sort((a, b) => (positionOf[a] || 0) - (positionOf[b] || 0));
    const items = ids
      .filter((id) => byId[id] && (!wanted || wanted.has(id)))
      .map((id) => cardHtml(byId[id], positionOf[id] || 0, g.key, cards[id]))
      .join("");
    html.push(
      `<section class="qgroup"><h2>${esc(t(g.titleKey))}</h2>` +
      (items || `<div class="qempty">—</div>`) +
      `</section>`
    );
  }
  return html.join("");
}

// Render into #boardqueue, creating the container inside #board when the
// page has no #boardqueue yet; a successful render clears the shell's
// #boardstate line (the shell sets it back on later errors).
function render(data, filter = null) {
  let el = document.getElementById("boardqueue");
  if (!el) {
    el = document.createElement("div");
    el.id = "boardqueue";
    const root = document.getElementById("board");
    if (root) root.appendChild(el);
  }
  el.innerHTML = renderQueue(data, filter);
  const state = document.getElementById("boardstate");
  if (state) {
    state.textContent = "";
    state.className = "";
  }
}

// BoardQueue(): load the /api/board data and render #boardqueue.
// Called by the shell's route() for the #board fragment. The board is drawn at once from the mission list and the
// queue; the figures of each card (live state, task views, statistics) are fetched afterwards, a few at a time and
// in the order running, queued, not completed, completed (disabled missions have no runs, so no statistics are
// asked for), and the board is redrawn as they arrive. A card whose figures fail to load keeps its dashes.
const CARD_ORDER = ["running", "queued", "not_completed", "stopped", "completed"];
const CARD_PARALLEL = 3;
const QUEUE_REFRESH_MS = 3000;
let queueRefreshTimer = null;
let queueRefreshBusy = false;
let queueLoadGeneration = 0;

async function loadCard(data, id) {
  const path = "/api/board/missions/" + encodeURIComponent(id);
  try {
    const detail = await getJSON(path);
    let stats = null;
    try { stats = await getJSON(path + "/stats"); } catch (e) { stats = null; }
    data.cards[id] = { live_state: detail.live_state, task_views: detail.task_views, stats };
  } catch (e) {
    data.cards[id] = null;
  }
}

// Refresh only the live fields of an already-known running card. Statistics are
// deliberately retained: they are comparatively expensive and do not need to be
// reloaded every time the current task number changes.
async function refreshLiveCard(data, id) {
  const path = "/api/board/missions/" + encodeURIComponent(id);
  try {
    const detail = await getJSON(path);
    const previous = data.cards[id] || {};
    data.cards[id] = {
      live_state: detail.live_state,
      task_views: detail.task_views,
      stats: previous.stats || null,
    };
  } catch (e) {
    // Keep the last known card if one transient request fails.
  }
}

function queueIsVisible() {
  const el = document.getElementById("boardqueue");
  const hash = location.hash || "#board";
  return Boolean(el && !el.hidden && !document.hidden && !/^#board\//.test(hash));
}

function scheduleQueueRefresh() {
  clearTimeout(queueRefreshTimer);
  queueRefreshTimer = null;
  if (!queueIsVisible()) return;
  queueRefreshTimer = setTimeout(refreshQueue, QUEUE_REFRESH_MS);
}

async function refreshQueue() {
  queueRefreshTimer = null;
  if (queueRefreshBusy || !queueIsVisible()) return;
  queueRefreshBusy = true;
  const generation = queueLoadGeneration;
  try {
    const [missions, queue] = await Promise.all([
      getJSON("/api/board/missions?brief=1"),
      getJSON("/api/board/queue"),
    ]);
    if (generation !== queueLoadGeneration || !queueIsVisible()) return;

    const previous = lastQueueData || { cards: {} };
    const data = { ...missions, ...queue, cards: { ...(previous.cards || {}) } };
    const groups = data.groups || {};
    const ids = [];
    for (const key of CARD_ORDER) {
      for (const id of Array.isArray(groups[key]) ? groups[key] : []) {
        if (!ids.includes(id)) ids.push(id);
      }
    }

    // New cards need their initial detail and statistics. Existing running cards
    // only need live_state/task_views; all other cached cards remain untouched.
    const running = new Set(Array.isArray(groups.running) ? groups.running : []);
    const previouslyRunning = new Set(
      Array.isArray(previous.groups && previous.groups.running) ? previous.groups.running : [],
    );
    const work = ids.filter((id) => !data.cards[id] || running.has(id) || previouslyRunning.has(id));
    let next = 0;
    async function worker() {
      while (next < work.length) {
        const id = work[next++];
        if (!data.cards[id]) await loadCard(data, id);
        else if (running.has(id) || previouslyRunning.has(id)) await refreshLiveCard(data, id);
      }
    }
    await Promise.all(Array.from({ length: Math.min(CARD_PARALLEL, work.length) }, worker));
    if (generation !== queueLoadGeneration || !queueIsVisible()) return;

    lastQueueData = data;
    render(data, parseQueueHash(location.hash));
  } catch (e) {
    // A transient refresh failure must not blank the board or stop future refreshes.
    console.warn("AHAWR board queue refresh failed:", e);
  } finally {
    queueRefreshBusy = false;
    scheduleQueueRefresh();
  }
}

async function BoardQueue() {
  clearTimeout(queueRefreshTimer);
  queueRefreshTimer = null;
  const generation = ++queueLoadGeneration;
  const data = {
    ...(await getJSON("/api/board/missions?brief=1")),
    ...(await getJSON("/api/board/queue")),
  };
  if (generation !== queueLoadGeneration) return;
  data.cards = {};
  lastQueueData = data;
  const filter = parseQueueHash(location.hash);
  render(data, filter);
  const groups = data.groups || {};
  const ids = [];
  for (const key of CARD_ORDER) for (const id of Array.isArray(groups[key]) ? groups[key] : []) ids.push(id);
  let next = 0;
  let sinceRender = 0;
  async function worker() {
    while (next < ids.length) {
      const id = ids[next++];
      await loadCard(data, id);
      if (generation !== queueLoadGeneration) return;
      sinceRender += 1;
      if (sinceRender >= 3 || next >= ids.length) { sinceRender = 0; render(data, filter); }
    }
  }
  await Promise.all(Array.from({ length: Math.min(CARD_PARALLEL, ids.length) }, worker));
  if (generation === queueLoadGeneration) {
    lastQueueData = data;
    render(data, filter);
    scheduleQueueRefresh();
  }
}

// The shell forwards its filter hash into this frame; board.js's route() has no rule for
// that shape ("unrecognized hash"), so the queue redraws from the forwarded filter here and
// stops the event before route() reports a bad link.  "#board..." hashes stay with route()
// (the mission and task screens draw those).  The handler only reads the hash, so a redraw
// cannot raise another hashchange; QUEUE_REDRAW_GUARD_LIMIT bounds redraws of one identical
// hash in case a forward ever repeats it.
let lastQueueData = null;
let redrawGuardHash = "";
let redrawDraws = 0;

function onQueueHashChange(ev) {
  const hash = location.hash || "";
  const filter = parseQueueHash(hash);
  if (!filter.mission || !lastQueueData) return;   // a board path: route() draws it
  if (!queueRedrawAllowed(hash)) return;           // guard: the chain is cut, not looped
  if (ev && ev.stopPropagation) ev.stopPropagation();
  render(lastQueueData, filter);
}

// the guard's counter: one identical hash redraws at most QUEUE_REDRAW_GUARD_LIMIT times,
// a different hash restarts the count
function queueRedrawAllowed(hash) {
  const h = String(hash ?? "");
  if (h !== redrawGuardHash) {
    redrawGuardHash = h;
    redrawDraws = 1;
    return true;
  }
  redrawDraws += 1;
  return redrawDraws <= QUEUE_REDRAW_GUARD_LIMIT;
}

// registered before board.js loads (board.html loads board_queue.js first), so this handler
// runs before route() and can stop the event for a filter hash
if (typeof window !== "undefined") {
  window.addEventListener("hashchange", onQueueHashChange);
  // A refresh paused while the browser tab was hidden resumes when it becomes visible.
  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        clearTimeout(queueRefreshTimer);
        queueRefreshTimer = null;
      } else {
        scheduleQueueRefresh();
      }
    });
  }
}

// === export (browser global + CommonJS module.exports) ===
const BoardQueueView = { renderQueue, cardHtml, BoardQueue, render,
  GROUPS, esc, fmtTokens, fmtTime, fmtPercent, parseQueueHash, queueRedrawAllowed,
  onQueueHashChange, QUEUE_REDRAW_GUARD_LIMIT };
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardQueueView;
} else {
  globalThis.BoardQueue = BoardQueue;
  globalThis.renderQueue = renderQueue;
}
})();
