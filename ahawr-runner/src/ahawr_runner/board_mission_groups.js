/* board-scope-wrapped */
(function () {
/* Board mission grouping for the runs list (T026): the Recent / Mission toggle, the
 * grouping of the runs by mission, the counters of each group, the progress of a
 * group, and the fold state of a group.
 *
 * Loaded by board.html via <script src="/static/board_mission_groups.js"> and usable
 * from node via CommonJS require (UMD-style export below).  Render-only: nothing here
 * touches the DOM or sends a request, so it runs under node and is testable directly.
 *
 * A group comes from canonical mission data only:
 *   - the run record's own mission_id field, when the runner record carries it;
 *   - the run ids the live state of a mission names (the map loadMissionMap builds from
 *     api/board/missions plus api/board/live-states).
 * Nothing else is consulted: neither the run text nor the run time nor any other id of
 * the run decides a group.  A run no mission names is an orphan and lands in the group labelled
 * "Unassigned", which is always rendered and has no fold control, so those runs cannot
 * be hidden by a collapsed group.
 *
 * The fold state travels in the runs hash beside the grouping mode ("group=mission"):
 * "fold=<key>,<key>" names the collapsed groups.  The helpers here rewrite only that
 * query chain; the "#run=<id>" deep link at the end is copied through untouched, so the
 * deep link of a run keeps working while groups fold and unfold.
 *
 * Every value taken from data goes through esc() (the shared board_logic.js esc); the
 * texts come from t() (board_i18n.js), no key is added here.
 */
"use strict";

// esc() lives in the shared board_logic.js; the require() covers node loads of this
// file standalone (board.html always loads board_logic.js first).
const esc = (typeof BoardLogic !== "undefined" ? BoardLogic : require("./board_logic.js")).esc;

// the two modes of the runs toolbar, the same names the runs hash already carries
const GROUP_MODES = ["recent", "mission"];
const RECENT_MODE = "recent";
// the key of the orphan group: an empty string, never a fold key
const UNASSIGNED_KEY = "";
// the fold keys of the hash: one "fold" param, comma separated
const FOLD_PARAM = "fold";
const FOLD_SEPARATOR = ",";
const FOLD_KEY_MAX_CHARS = 64;  // shortcut: a hostile hash carries very long ids; upgrade when ids ever grow past this
const DEEP_LINK_MARK = "#run=";
const FOLD_GLYPH_OPEN = "▣";
const FOLD_GLYPH_CLOSED = "⌄";
// the statuses a task counts as done, the same list board_view_kanban.js counts with.
// duplicated here on purpose: the Kanban module loads this one, so importing back would
// make the two modules depend on each other.
const DONE_STATUSES = ["accepted", "accepted_retry"];

// the grouping mode of the runs list; anything unknown is the flat recent list
function normalizeGroup(mode) {
  const m = String(mode ?? "").trim().toLowerCase();
  return GROUP_MODES.includes(m) ? m : RECENT_MODE;
}

// the canonical mission of one run: the mission_id of the run record, else the mission
// whose live state names this run id; nothing else is read.
function missionOfRun(run, missionMap) {
  if (!run) return null;
  const direct = run.mission_id;
  if (direct) {
    return { mission_id: String(direct), name: run.mission_name || String(direct) };
  }
  const mapped = missionMap ? missionMap[run.run_id] : null;
  if (!mapped || !mapped.mission_id) return null;
  return { mission_id: String(mapped.mission_id), name: mapped.name || String(mapped.mission_id) };
}

// the runs split by mission, in the order the runs arrive (newest first), the orphan
// group always last.  The shape is the one the inline grouping of dashboard.html
// already produces, so the wiring can hand these functions to it unchanged.
function groupRunsByMission(runs, missionMap, unassignedLabel) {
  const groups = new Map();
  for (const run of Array.isArray(runs) ? runs : []) {
    const mission = missionOfRun(run, missionMap);
    const key = mission ? mission.mission_id : UNASSIGNED_KEY;
    let group = groups.get(key);
    if (!group) {
      group = {
        key,
        label: mission ? (mission.name || mission.mission_id) : unassignedLabel,
        mission: mission ? { mission_id: mission.mission_id, name: mission.name || mission.mission_id } : null,
        runs: [],
      };
      groups.set(key, group);
    }
    group.runs.push(run);
  }
  const known = [...groups.values()].filter((group) => group.key !== UNASSIGNED_KEY);
  const orphan = [...groups.values()].filter((group) => group.key === UNASSIGNED_KEY);
  return known.concat(orphan);
}

// the canonical mission records the caller already has (the summary payload) attached
// to the groups, so a group can show the progress of its mission
function attachMissionRecords(groups, missionById) {
  for (const group of Array.isArray(groups) ? groups : []) {
    if (!group || group.key === UNASSIGNED_KEY) continue;
    group.mission = missionById ? missionById[group.key] || null : null;
  }
  return groups;
}

// the counters of one group: how many RUNS it holds, and how those runs split by role
// and by status.  The number is the length of the run list, never the number of groups.
function groupStats(group) {
  const runs = group && Array.isArray(group.runs) ? group.runs : [];
  const roles = {};
  const statuses = {};
  for (const run of runs) {
    const role = String(run && run.role || "unknown");
    const status = String(run && run.status || "unknown");
    roles[role] = (roles[role] || 0) + 1;
    statuses[status] = (statuses[status] || 0) + 1;
  }
  return { run_count: runs.length, roles, statuses };
}

// the number the runs list heading prints: the runs of every group, counted one by one
function totalRunCount(groups) {
  let count = 0;
  for (const group of Array.isArray(groups) ? groups : []) {
    count += group && Array.isArray(group.runs) ? group.runs.length : 0;
  }
  return count;
}

// progress of a group only when the canonical task list of its mission is present: the
// live task index when it is known, else the finished tasks.  No task data means no
// progress at all (null), never a guess from the run count.
function groupProgress(group) {
  const source = group ? group.mission : null;
  if (!source) return null;
  const tasks = Array.isArray(source.task_views)
    ? source.task_views
    : Array.isArray(source.tasks) ? source.tasks : null;
  if (!tasks || tasks.length === 0) return null;
  const live = source.live_state || null;
  const index = live && live.task_index != null ? Number(live.task_index) : NaN;
  if (Number.isFinite(index) && index >= 0) {
    return { done: Math.min(Math.floor(index) + 1, tasks.length), total: tasks.length };
  }
  const done = tasks.filter((task) => DONE_STATUSES.includes(task && task.status)).length;
  return { done, total: tasks.length };
}

// the query chain of the runs hash: everything before the "#run=<id>" deep link
function queryChain(hash) {
  const h = String(hash ?? "");
  const cut = h.indexOf(DEEP_LINK_MARK);
  const head = cut >= 0 ? h.slice(0, cut) : h;
  return head.startsWith("#") ? head.slice(1) : head;
}

// the folded group keys of a hash: parse -> serialize -> parse keeps the same keys
function normalizeFoldKeys(raw) {
  const list = Array.isArray(raw) ? raw : String(raw ?? "").split(FOLD_SEPARATOR);
  const keys = [];
  for (const value of list) {
    let key = String(value ?? "").trim();
    try {
      key = decodeURIComponent(key);
    } catch (e) {
      key = "";  // a malformed % sequence carries no group key
    }
    if (!key || key === UNASSIGNED_KEY) continue;
    if (key.length > FOLD_KEY_MAX_CHARS) key = key.slice(0, FOLD_KEY_MAX_CHARS);
    if (!keys.includes(key)) keys.push(key);
  }
  return keys;
}

function foldKeysFromHash(hash) {
  const match = /(?:^|&)fold=([^&]*)/.exec(queryChain(hash));
  return match ? normalizeFoldKeys(match[1]) : [];
}

// rewrite the fold param of the chain, leaving the other params and the deep link as they are
function hashWithFold(hash, foldKeys) {
  const h = String(hash ?? "");
  const cut = h.indexOf(DEEP_LINK_MARK);
  const head = cut >= 0 ? h.slice(0, cut) : h;
  const tail = cut >= 0 ? h.slice(cut) : "";
  const chain = head.startsWith("#") ? head.slice(1) : head;
  const bare = chain.replace(/(?:^|&)fold=[^&]*/, "").replace(/^&/, "");
  const keys = normalizeFoldKeys(foldKeys).map(encodeURIComponent).join(FOLD_SEPARATOR);
  const folded = !keys ? bare : bare ? bare + "&" + FOLD_PARAM + "=" + keys : FOLD_PARAM + "=" + keys;
  return (head.startsWith("#") ? "#" : "") + folded + tail;
}

// fold a group, unfold it if it is folded already; the orphan group folds never
function toggleFoldInHash(hash, groupKey) {
  const key = String(groupKey ?? "");
  if (!key || key === UNASSIGNED_KEY) return String(hash ?? "");
  const folded = foldKeysFromHash(hash);
  return hashWithFold(hash, folded.includes(key) ? folded.filter((k) => k !== key) : folded.concat(key));
}

function isFolded(foldKeys, groupKey) {
  const key = String(groupKey ?? "");
  return key !== UNASSIGNED_KEY && normalizeFoldKeys(foldKeys).includes(key);
}

// the label of a mode or of a group: the i18n keys dashboard.group.recent / .mission /
// .unassigned and sp.h.runs are the ones the board already has
function labelOf(key, tr) {
  if (typeof tr === "function") return tr(key);
  return typeof t === "function" ? t(key) : key;
}

function distributionText(stats, tr) {
  const parts = [String(stats.run_count) + " " + labelOf("sp.h.runs", tr)];
  for (const [role, count] of Object.entries(stats.roles)) parts.push(role + " " + count);
  for (const [status, count] of Object.entries(stats.statuses)) parts.push(status + " " + count);
  return parts.join(" · ");
}

// the Recent / Mission buttons of the runs toolbar: a mode is page state, never a run
// action, so the click of a mode button starts nothing
function renderModeRow(mode, tr = null) {
  const current = normalizeGroup(mode);
  return GROUP_MODES.map((m) =>
    `<button type="button" class="gbtn${m === current ? " on" : ""}" data-group="${esc(m)}" aria-pressed="${m === current}">` +
    `${esc(labelOf("dashboard.group." + m, tr))}</button>`
  ).join("");
}

// one group: its head with the counters, and the runs under it.  The run markup comes
// from rowOf (the caller renders a run row), so the group shell stays free of any run
// action and of any heuristic about the run.
function renderGroup(group, options = {}) {
  const stats = groupStats(group);
  const progress = groupProgress(group);
  const collapsed = isFolded(options.foldKeys, group.key);
  const meta = (group.key ? esc(group.key) + " · " : "") + esc(distributionText(stats, options.tr));
  const count = progress ? `${progress.done}/${progress.total}` : String(stats.run_count);
  const headInner =
    `<span class="mission-glyph" aria-hidden="true">${collapsed ? FOLD_GLYPH_CLOSED : FOLD_GLYPH_OPEN}</span>` +
    `<span class="mission-group-name">${esc(group.label)}<span class="mission-group-meta">${meta}</span></span>` +
    `<span class="mission-group-count">${esc(count)}</span>`;
  const body = options.rowOf && Array.isArray(group.runs) ? group.runs.map(options.rowOf).join("") : "";
  const head = group.key === UNASSIGNED_KEY
    // no fold control here: the runs without a mission stay in the list whatever the hash says
    ? `<div class="mission-group-head" aria-expanded="true">${headInner}</div>`
    : `<button class="mission-group-head" type="button" data-fold="${esc(group.key)}" aria-expanded="${collapsed ? "false" : "true"}">${headInner}</button>`;
  return `<section class="mission-group${collapsed ? " collapsed" : ""}" data-mission-group="${esc(group.key)}">${head}<div class="mission-group-body">${body}</div></section>`;
}

// every group, folded ones last after the mode and fold state of the hash
function renderGroups(groups, options = {}) {
  return (Array.isArray(groups) ? groups : []).map((group) => renderGroup(group, options)).join("");
}

// the click of the toolbar buttons and of a group head: mode buttons and fold buttons
// only.  A run row is not a group control, so choosing or folding a group never selects,
// opens or starts a run.
function handleGroupClick(event, handlers = {}) {
  if (!event || !event.target || typeof event.target.closest !== "function") return null;
  const node = event.target.closest("[data-group],[data-fold]");
  if (!node || !node.dataset) return null;
  if (node.dataset.id) return null;  // a run row carries data-id, never a group action
  if (node.dataset.fold !== undefined) {
    const key = node.dataset.fold;
    if (key === UNASSIGNED_KEY) return null;
    if (typeof handlers.onFold === "function") handlers.onFold(key);
    return { fold: key };
  }
  const mode = normalizeGroup(node.dataset.group);
  if (typeof handlers.onMode === "function") handlers.onMode(mode);
  return { mode };
}

// === export (browser global + CommonJS module.exports) ===
const BoardMissionGroups = {
  GROUP_MODES, RECENT_MODE, UNASSIGNED_KEY, DONE_STATUSES, FOLD_PARAM, FOLD_KEY_MAX_CHARS,
  normalizeGroup, missionOfRun, groupRunsByMission, attachMissionRecords,
  groupStats, totalRunCount, groupProgress, labelOf,
  foldKeysFromHash, hashWithFold, toggleFoldInHash, isFolded,
  renderModeRow, renderGroups, renderGroup, handleGroupClick,
};
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardMissionGroups;
} else {
  globalThis.BoardMissionGroups = BoardMissionGroups;
}
})();
