/* board-scope-wrapped */
(function () {
"use strict";

const STATE_OF_GROUP = {
  running: "run",
  queued: "q",
  completed: "ok",
  not_completed: "bad",
  stopped: "bad",
  disabled: "off",
};
const STATES = ["run", "q", "ok", "bad", "off"];
const DONE_STATUSES = ["accepted", "accepted_retry"];

const openKeys = new Set();
let selectedMission = null;

// T006: collapsed/expanded mission rows. A row is collapsed by default and
// shows only the name, the mission code and the progress; the state pill and
// the time move into the hidden .card-details section. The expanded state is
// an in-memory map keyed by mission id, so it survives a re-render.
const expandedRows = new Map();
const rowToggleTimers = new Map();
// A single click waits this long before it toggles: a double click cancels the
// pending toggle, so navigation is not preceded by two visible toggles.
const TOGGLE_DELAY_MS = 250;

function detailsIdOf(missionId) {
  return "card-details-" + missionId;
}

// The only place a row changes on toggle: the row class, the aria state and
// the details visibility. Nothing else is touched, no redraw.
function setRowExpanded(row, details, missionId, expanded) {
  if (expanded) expandedRows.set(missionId, true);
  else expandedRows.delete(missionId);
  row.classList.toggle("open", expanded);
  row.setAttribute("aria-expanded", expanded ? "true" : "false");
  details.hidden = !expanded;
}

function cancelRowToggle(missionId) {
  const timer = rowToggleTimers.get(missionId);
  if (!timer) return;
  clearTimeout(timer);
  rowToggleTimers.delete(missionId);
}

// A click arms the toggle; a second click or a double click cancels it, so a
// double click navigates without toggling. The timer never holds the node
// event loop (browser timers have no unref, they simply keep running).
function scheduleRowToggle(row, details, missionId) {
  cancelRowToggle(missionId);
  const timer = setTimeout(() => {
    rowToggleTimers.delete(missionId);
    setRowExpanded(row, details, missionId, !expandedRows.has(missionId));
  }, TOGGLE_DELAY_MS);
  if (typeof timer.unref === "function") timer.unref();
  rowToggleTimers.set(missionId, timer);
}

// Buttons, links and inputs inside the card keep their own clicks: they never
// reach the toggle.
function isInteractiveTarget(event) {
  const target = event && event.target;
  return Boolean(target && typeof target.closest === "function"
    && target.closest("button, a, input, select, textarea, label"));
}

function stateOf(mission) {
  return STATE_OF_GROUP[mission.state_group] || "off";
}

function sumOf(missions, pick) {
  return missions.reduce((total, m) => total + (Number(pick(m)) || 0), 0);
}

function formatHours(value) {
  return (Number(value) || 0).toFixed(1);
}

function formatCost(value) {
  return (Number(value) || 0).toFixed(2);
}

function formatTokens(value) {
  const n = Number(value) || 0;
  if (n >= 1e6) return (n / 1e6).toFixed(1) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
  return String(n);
}

function taskCounts(mission) {
  const tasks = Array.isArray(mission.tasks) ? mission.tasks : [];
  const done = tasks.filter((task) => DONE_STATUSES.includes(task.status)).length;
  return { done, total: tasks.length };
}

function percentDone(mission) {
  const { done, total } = taskCounts(mission);
  return total ? Math.round(100 * done / total) : 0;
}

function groupByProject(missions) {
  const groups = new Map();
  for (const mission of missions) {
    const key = (mission.project && mission.project.key) || "";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(mission);
  }
  return groups;
}

function stackBar(ctx, missions) {
  const { el, tr } = ctx;
  const counts = Object.fromEntries(STATES.map((s) => [s, 0]));
  for (const mission of missions) counts[stateOf(mission)] += 1;
  const total = missions.length;
  return el("div", { class: "stack" }, STATES.filter((s) => counts[s] > 0).map((s) => el("i", {
    class: "s-" + s,
    style: "width:" + (100 * counts[s] / total) + "%",
    title: tr("st." + s) + ": " + counts[s],
  })));
}

function missionRow(ctx, mission) {
  const { el, tr } = ctx;
  const state = stateOf(mission);
  const { done, total } = taskCounts(mission);
  const id = mission.mission_id;
  const expanded = expandedRows.has(id);
  const detailsId = detailsIdOf(id);
  const details = el("div", { class: "card-details", id: detailsId }, [
    el("span", { class: "pill p-" + state, text: tr("st." + state) }),
    el("span", { class: "mono", text: tr("hours", { n: formatHours(mission.hours) }) }),
  ]);
  const row = el("div", {
    class: "kc" + (expanded ? " open" : ""),
    "data-m": id,
    tabindex: "0",
    "aria-expanded": expanded ? "true" : "false",
    "aria-controls": detailsId,
  }, [
    el("b", { text: mission.name || id }),
    el("span", { class: "mono", text: id }),
    el("div", { class: "bar" }, [
      el("i", { style: "width:" + (total > 0 ? Math.round(100 * done / total) : 0) + "%" })
    ]),
    el("span", { class: "mono", text: tr("of", { a: done, b: total }) }),
    details,
  ]);
  details.hidden = !expanded;
  row.addEventListener("click", (event) => {
    if (isInteractiveTarget(event)) return;
    scheduleRowToggle(row, details, id);
  });
  row.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    setRowExpanded(row, details, id, !expandedRows.has(id));
  });
  return row;
}

function wireMissionRows(rows) {
  for (const row of rows) {
    row.addEventListener("click", (event) => {
      event.stopPropagation();
      selectedMission = row.dataset.m;
      for (const other of rows) other.classList.toggle("sel", other === row);
    });
    row.addEventListener("dblclick", (event) => {
      event.stopPropagation();
      // The double click navigates: the toggle a first click armed must not
      // fire against the row on the way out.
      cancelRowToggle(row.dataset.m);
      if (typeof BoardEditWin !== "undefined") BoardEditWin.markOpening(location.hash);
      location.hash = "#board/" + encodeURIComponent(row.dataset.m);
    });
  }
}

function projectCard(ctx, project, missions) {
  const { el, tr } = ctx;
  const key = project.key;
  const name = project.name || key || tr("proj.nofolder");
  const isOpen = openKeys.has(key);
  const running = missions.find((m) => stateOf(m) === "run");
  const now = running ? tr("proj.now", { name: running.name || running.mission_id, pct: percentDone(running) }) : tr("proj.none");

  const rows = missions.map((m) => missionRow(ctx, m));
  wireMissionRows(rows);

  const arrow = el("button", {
    type: "button",
    class: "arr",
    "aria-label": tr("proj.expand"),
    "aria-expanded": isOpen ? "true" : "false",
    text: "▸",
  });

  const card = el("div", {
    class: "bv-card pr" + (isOpen ? " open" : ""),
    "data-id": key,
    "data-project": key,
    "data-search": (name + " " + key).toLowerCase(),
  }, [
    el("div", { class: "prh" }, [
      el("div", {}, [
        el("b", { text: name }),
        el("span", { class: "mono", text: project.rule || "" }),
      ]),
      el("div", {}, [stackBar(ctx, missions), el("span", { class: "mono", text: now })]),
      el("div", { class: "kpi" }, [el("span", { text: tr("kpi.m") }), el("b", { text: String(missions.length) })]),
      el("div", { class: "kpi" }, [el("span", { text: tr("kpi.t") }), el("b", { text: tr("hours", { n: formatHours(sumOf(missions, (m) => m.hours)) }) })]),
      el("div", { class: "kpi" }, [el("span", { text: tr("kpi.k") }), el("b", { text: formatTokens(sumOf(missions, (m) => m.tokens)) })]),
      el("div", { class: "kpi" }, [el("span", { text: tr("kpi.c") }), el("b", { text: formatCost(sumOf(missions, (m) => m.cost)) })]),
      arrow,
    ]),
    el("div", { class: "prb" }, rows),
  ]);

  arrow.addEventListener("click", () => {
    const nowOpen = !card.classList.contains("open");
    card.classList.toggle("open", nowOpen);
    arrow.setAttribute("aria-expanded", nowOpen ? "true" : "false");
    if (nowOpen) openKeys.add(key);
    else openKeys.delete(key);
  });

  return card;
}

function render(body, ctx) {
  const { el, tr } = ctx;
  // A new render replaces every row node: a pending single-click toggle of
  // the old nodes must not fire against them.
  for (const timer of rowToggleTimers.values()) clearTimeout(timer);
  rowToggleTimers.clear();
  if (!ctx.data) {
    body.append(el("p", { class: "bv-note", text: tr(ctx.offlineKey || "board.offline") }));
    return;
  }
  const projects = Array.isArray(ctx.projects) ? ctx.projects : [];
  if (projects.length === 0) {
    body.append(el("p", { class: "bv-note", text: tr("proj.hint") }));
    return;
  }
  const groups = groupByProject(ctx.missions);
  const cards = [];
  for (const project of projects) {
    const missions = groups.get(project.key) || [];
    const card = projectCard(ctx, project, missions);
    body.append(card);
    cards.push(card);
  }
  if (typeof BoardStatsPopup === "undefined") return;
  return Promise.all(cards.map((card) =>
    BoardStatsPopup.attach(card, { kind: "project", project: card.dataset.project })
  ));
}

function open(id) {
  location.hash = "#board/view/kan?project=" + encodeURIComponent(id);
}

const impl = { render, open };

if (typeof module !== "undefined" && module.exports) {
  module.exports = { render, open, stateOf, taskCounts, formatTokens };
} else {
  if (globalThis.BoardViews) globalThis.BoardViews.register("proj", impl);
}
})();
