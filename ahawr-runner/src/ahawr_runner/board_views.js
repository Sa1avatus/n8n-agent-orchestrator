/* board-scope-wrapped */
(function () {
/* Board view switcher and shared summary loader (T008).
 *
 * Loaded by board.html before board.js.  Hashes #board/view/<view>?project=<key>
 * belong to this file; the listeners it registers first stop board.js from
 * routing them, while #board and #board/<mission_id> pass through unchanged.
 */
"use strict";

const SUMMARY_URL = "/api/board/summary";
const REFRESH_MS = 5000;
const DEFAULT_VIEW = "proj";
const THEME_KEY = "ahawr-dashboard-theme";
// The last chosen view and project: a bare #board (page reload, a switch of the dashboard tab)
// opens on them instead of on the Projects view.
const VIEW_PREF_KEY = "ahawr-board-view";
const THEMES = ["auto", "light", "dark"];
const VIEW_TABS = [
  ["proj", "tab.proj"],
  ["kan", "tab.kan"],
  ["lane", "tab.lane"],
  ["spr", "tab.spr"],
  ["grid", "tab.grid"],
];

const views = new Map();
// failed: the last summary request was refused or did not arrive; until then an empty board is "loading"
const state = { view: null, project: null, query: "", data: null, json: "", stale: false, failed: false };

// The live tick timer started by init(); one per page, never a second one.
let tickTimer = null;
// Teardown listeners are registered once, like wireTeardown in board_actions.
let teardownWired = false;

function tr(key, params) {
  return typeof globalThis.t === "function" ? globalThis.t(key, params) : key;
}

function el(tag, attrs, children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children || []) if (child) node.append(child);
  return node;
}

function register(name, impl) {
  views.set(name, {
    render: impl.render,
    select: impl.select || null,
    open: impl.open || null,
  });
}

function parseViewHash(hash) {
  const raw = String(hash || "").replace(/^#/, "");
  const q = raw.indexOf("?");
  const parts = (q >= 0 ? raw.slice(0, q) : raw).split("/");
  if (parts[0] !== "board" || parts[1] !== "view" || !parts[2]) return null;
  let view;
  try {
    view = decodeURIComponent(parts[2]);
  } catch (e) {
    return null;
  }
  const query = new URLSearchParams(q >= 0 ? raw.slice(q + 1) : "");
  return { view, project: query.get("project") || null };
}

function loadViewPref() {
  try {
    const saved = JSON.parse(localStorage.getItem(VIEW_PREF_KEY) || "null");
    const known = VIEW_TABS.some(([name]) => name === (saved && saved.view));
    if (!known) return null;
    return { view: saved.view, project: typeof saved.project === "string" ? saved.project : null };
  } catch (e) {
    return null; // unreadable value or storage blocked: the default view opens
  }
}

function saveViewPref(view, project) {
  try {
    localStorage.setItem(VIEW_PREF_KEY, JSON.stringify({ view, project: project || null }));
  } catch (e) { /* private mode: the choice lasts until the page is closed */ }
}

function buildViewHash(view, project) {
  let hash = "#board/view/" + encodeURIComponent(view);
  if (project) hash += "?project=" + encodeURIComponent(project);
  return hash;
}

function currentTheme() {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    return THEMES.includes(saved) ? saved : "auto";
  } catch (e) {
    return "auto";
  }
}

function applyTheme(mode) {
  const root = document.documentElement;
  if (mode === "light" || mode === "dark") root.setAttribute("data-theme", mode);
  else root.removeAttribute("data-theme");
}

function cycleTheme() {
  const next = THEMES[(THEMES.indexOf(currentTheme()) + 1) % THEMES.length];
  try {
    localStorage.setItem(THEME_KEY, next);
  } catch (e) {
    /* theme still applies for this page */
  }
  applyTheme(next);
  return next;
}

function themeLabel() {
  return tr("theme", { mode: tr("theme." + currentTheme()) });
}

function missionsOf(data) {
  return data && Array.isArray(data.missions) ? data.missions : [];
}

// the filter value of the missions that have no working folder (their project key is empty, which
// the chip would otherwise read as "All projects")
const NO_PROJECT_KEY = "_no_folder";

function projectKeyOf(project) {
  return project && project.key ? project.key : NO_PROJECT_KEY;
}

function projectsOf(data) {
  return data && Array.isArray(data.projects) ? data.projects : [];
}

function makeCard(mission) {
  const name = mission.name || mission.mission_id;
  const project = mission.project && mission.project.key ? mission.project.key : "";
  return el("button", {
    type: "button",
    class: "bv-card",
    "data-id": mission.mission_id,
    "data-project": project,
    "data-search": (name + " " + mission.mission_id).toLowerCase(),
    text: name,
  });
}

function note() {
  return el("p", { class: "bv-note", text: tr("part2.note") });
}

// inside the dashboard the left panel header owns the language, theme and translations controls
function embedded() {
  return Boolean(globalThis.parent && globalThis.parent !== globalThis);
}

function drawHeader(host) {
  const languages = globalThis.BoardI18n && globalThis.BoardI18n.languages;
  const current = globalThis.BoardI18n ? globalThis.BoardI18n.getLanguage() : "en";
  const projects = projectsOf(state.data);
  host.replaceChildren(
    el("span", { class: "bv-title", text: tr("app.title") }),
    el("nav", { class: "bv-tabs", "aria-label": tr("switcher.label") },
      VIEW_TABS.map(([name, key]) => el("button", {
        type: "button",
        class: "bv-tab" + (name === state.view ? " on" : ""),
        "data-view": name,
        "aria-pressed": name === state.view ? "true" : "false",
        text: tr(key),
      }))),
    el("div", { class: "bv-chips" }, [
      el("button", {
        type: "button",
        class: "bv-chip" + (state.project ? "" : " on"),
        "aria-pressed": state.project ? "false" : "true",
        text: tr("filter.all"),
      }),
      ...projects.map((p) => el("button", {
        type: "button",
        class: "bv-chip" + (state.project === projectKeyOf(p) ? " on" : ""),
        "data-project": projectKeyOf(p),
        "aria-pressed": state.project === projectKeyOf(p) ? "true" : "false",
        text: p.name || p.key || tr("proj.nofolder"),
      })),
    ]),
    el("input", {
      type: "search",
      class: "bv-search",
      placeholder: tr("search"),
      "aria-label": tr("search"),
      value: state.query,
    }),
    el("button", { type: "button", class: "bv-new", text: "+ " + tr("new.title") }),
    ...(embedded() ? [] : [
      el("select", { class: "bv-lang", "aria-label": tr("tr.lang") },
        (languages || [{ code: "en", name: "English" }]).map((lang) => el("option", {
          value: lang.code,
          selected: lang.code === current,
          text: lang.name,
        }))),
      el("button", { type: "button", id: "bvtheme", class: "bv-theme", text: themeLabel() }),
      el("button", { type: "button", class: "bv-tr", text: tr("tr.open") }),
    ]),
  );
}

function syncHeader(host) {
  const inView = state.view !== null;
  host.querySelectorAll(".bv-tab").forEach((tab) => {
    const on = inView && tab.dataset.view === state.view;
    tab.classList.toggle("on", on);
    tab.setAttribute("aria-pressed", on ? "true" : "false");
  });
  host.querySelectorAll(".bv-chip").forEach((chip) => {
    const on = chip.dataset.project ? chip.dataset.project === state.project : !state.project;
    chip.classList.toggle("on", on);
    chip.setAttribute("aria-pressed", on ? "true" : "false");
  });
}

function applyFilter(body) {
  const q = state.query.trim().toLowerCase();
  body.querySelectorAll(".bv-card").forEach((card) => {
    const projectOk = !state.project || (card.dataset.project || NO_PROJECT_KEY) === state.project;
    const queryOk = !q || card.dataset.search.includes(q);
    card.hidden = !(projectOk && queryOk);
  });
  // the number in a Kanban column head is the number of cards the filter leaves
  body.querySelectorAll(".kcol").forEach((column) => {
    const mark = column.querySelector("h3 .mono");
    if (!mark || !column.querySelector(".kcol-cards")) return;
    mark.textContent = String(column.querySelectorAll(".kcard:not([hidden])").length);
  });
}

function drawBody(body) {
  body.replaceChildren();
  const impl = views.get(state.view);
  if (impl) {
    impl.render(body, {
      data: state.data,
      missions: missionsOf(state.data),
      projects: projectsOf(state.data),
      project: state.project,
      query: state.query,
      el,
      card: makeCard,
      tr,
      offlineKey: state.failed ? "board.offline" : "board.loading",
    });
  } else {
    body.append(note());
  }
  applyFilter(body);
}

function ensureBody(host) {
  let body = document.getElementById("boardviewbody");
  if (!body) {
    body = el("div", { id: "boardviewbody" });
    host.after(body);
  }
  return body;
}

function busy() {
  const dnd = globalThis.BoardDnd;
  if (dnd && dnd.DndState && dnd.DndState.dragId != null) return true;
  const save = globalThis.BoardMissionSave;
  const box = document.getElementById("boardmission");
  return !!(save && typeof save.formDirty === "function" && box && save.formDirty(box));
}

async function fetchSummary() {
  const res = await fetch(SUMMARY_URL, {
    headers: { Accept: "application/json" },
    credentials: "same-origin",
  });
  if (!res.ok) throw new Error("summary " + res.status);
  return res.json();
}

async function refreshOnce(deps) {
  const data = await deps.fetchSummary();
  const json = JSON.stringify(data);
  const changed = json !== state.json;
  state.data = data;
  state.json = json;
  if (deps.busy()) {
    state.stale = true;
    return "deferred";
  }
  if (changed || state.stale) {
    state.stale = false;
    deps.redraw();
    return "redrawn";
  }
  return "unchanged";
}

// containers the mission and task screens create inside #board
const MISSION_PANELS = ["boardmission", "boardtasks", "boardplanedit", "boardthink", "boardready",
  "boardhistory", "boardlessons", "boardqa", "boardclaudem", "boardtask", "boardtabs", "boardpager"];

function setBodyMode(inView) {
  if (inView) {
    document.body.dataset.popupOnly = "";
    const line = document.getElementById("ew-loading");
    if (line) line.remove();
  }
  const body = document.getElementById("boardviewbody");
  const shell = document.getElementById("boardstate");
  if (body) body.hidden = !inView;
  if (shell) shell.hidden = inView;
  const queue = document.getElementById("boardqueue");
  if (queue) queue.hidden = inView;
  // the mission and task screens (they are drawn into #board) give way to the views
  const root = document.getElementById("board");
  if (root) root.classList.toggle("bd-mission", false);
  for (const id of MISSION_PANELS) {
    const panel = document.getElementById(id);
    if (panel) panel.hidden = inView;
  }
}

function redraw(host) {
  drawHeader(host);
  if (state.view !== null) drawBody(ensureBody(host));
}

function navigate(view, project) {
  location.hash = buildViewHash(view, project);
}

function wireHeader(host) {
  host.addEventListener("click", (event) => {
    const tab = event.target.closest(".bv-tab");
    if (tab) return navigate(tab.dataset.view, state.project);
    const chip = event.target.closest(".bv-chip");
    if (chip) {
      const project = chip.dataset.project || null;
      if (state.view === null) return navigate(DEFAULT_VIEW, project);
      state.project = project;
      syncHeader(host);
      history.replaceState(null, "", buildViewHash(state.view, state.project));
      saveViewPref(state.view, state.project);
      applyFilter(ensureBody(host));
      return;
    }
    const themeButton = event.target.closest("#bvtheme");
    if (themeButton) {
      cycleTheme();
      themeButton.textContent = themeLabel();
      return;
    }
    if (event.target.closest(".bv-new")) {
      if (globalThis.BoardNewMission) globalThis.BoardNewMission.open({ projects: projectsOf(state.data), missions: missionsOf(state.data) });
      return;
    }
    if (event.target.closest(".bv-tr")) {
      document.dispatchEvent(new CustomEvent("boardviews:translations"));
    }
  });
  host.addEventListener("input", (event) => {
    if (!event.target.classList.contains("bv-search")) return;
    state.query = event.target.value;
    applyFilter(ensureBody(host));
  });
  host.addEventListener("change", (event) => {
    if (!event.target.classList.contains("bv-lang")) return;
    globalThis.BoardI18n.setLanguage(event.target.value);
  });
}

function wireBody(body) {
  body.addEventListener("click", (event) => {
    const card = event.target.closest(".bv-card");
    if (!card) return;
    body.querySelectorAll(".bv-card.sel").forEach((c) => c.classList.remove("sel"));
    card.classList.add("sel");
    const impl = views.get(state.view);
    if (impl && impl.select) impl.select(card);
  });
  body.addEventListener("dblclick", (event) => {
    const card = event.target.closest(".bv-card");
    if (!card) return;
    const impl = views.get(state.view);
    if (typeof BoardEditWin !== "undefined") BoardEditWin.markOpening(location.hash);
    if (impl && impl.open) impl.open(card.dataset.id, card);
    else location.hash = "#board/" + encodeURIComponent(card.dataset.id);
  });
}

function onRoute(event) {
  let parsed = parseViewHash(location.hash);
  if (!parsed && /^(#board)?$/.test(location.hash) && typeof history !== "undefined" && history.replaceState) {
    // the board opens on the last chosen view, else on the Projects view (the old flat queue list
    // stays behind the Kanban/Lanes views)
    const pref = loadViewPref() || { view: DEFAULT_VIEW, project: null };
    history.replaceState(null, "", buildViewHash(pref.view, pref.project));
    parsed = parseViewHash(location.hash);
  }
  const host = document.getElementById("boardviews");
  if (!parsed) {
    state.view = null;
    state.project = null;
    if (host) syncHeader(host);
    setBodyMode(false);
    return;
  }
  if (event && event.stopImmediatePropagation) event.stopImmediatePropagation();
  state.view = parsed.view;
  state.project = parsed.project;
  saveViewPref(parsed.view, parsed.project);
  if (!host) return;
  const body = ensureBody(host);
  setBodyMode(true);
  drawBody(body);
  syncHeader(host);
}

function init(host) {
  wireHeader(host);
  wireBody(ensureBody(host));
  // Skip the redraw while a drag is active or the form is dirty: a
  // re-render in that state would break the drop or lose the edits.
  const redrawHost = () => { if (!busy()) redraw(host); };
  if (globalThis.BoardI18n) {
    if (typeof globalThis.BoardI18n.onChange === "function") {
      globalThis.BoardI18n.onChange(redrawHost);
    }
    if (typeof globalThis.BoardI18n.load === "function") {
      globalThis.BoardI18n.load().then(redrawHost);
    }
  }
  // Render the header before the first summary arrives, so it shows even
  // when /api/board/summary is slow or fails.
  redrawHost();
  const tick = () => refreshOnce({ fetchSummary, busy, redraw: redrawHost })
    .then(() => { state.failed = false; })
    .catch(() => {
      if (state.failed) return;
      state.failed = true;
      if (state.view !== null) redrawHost(); // the body says "offline" instead of "loading"
    });
  const startTick = () => {
    // The tickTimer guard keeps exactly one live timer, also on re-entry.
    if (!tickTimer) tickTimer = setInterval(tick, REFRESH_MS);
  };
  tick();
  startTick();
  // a move, a stop or any other change of the board redraws the views at once, not at the next tick
  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("board:refresh", tick);
  }
  // T009: clear the live timer when the page goes away, restart it when the
  // hash re-enters a view, and stop it when the hash leaves the views host
  // (the hash is then no longer a #board/view/... fragment).
  if (typeof window !== "undefined" && !teardownWired) {
    teardownWired = true;
    window.addEventListener("pagehide", stopTick);
    window.addEventListener("hashchange", () => {
      const hash = typeof location !== "undefined" ? location.hash : "";
      if (parseViewHash(hash)) startTick();
      else stopTick();
    });
  }
  onRoute(null);
}

// Clear the tick timer wired above (T009); no-op when it is already stopped.
function stopTick() {
  if (!tickTimer) return;
  clearInterval(tickTimer);
  tickTimer = null;
}

const BoardViews = {
  register,
  parseViewHash,
  buildViewHash,
  loadViewPref,
  saveViewPref,
  refreshOnce,
  busy,
  fetchSummary,
  applyFilter,
  state,
  NO_PROJECT_KEY,
  init,
  DEFAULT_VIEW,
  REFRESH_MS,
  SUMMARY_URL,
};

if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardViews;
} else {
  globalThis.BoardViews = BoardViews;
  window.addEventListener("hashchange", onRoute);
  window.addEventListener("load", onRoute);
  const host = document.getElementById("boardviews");
  if (host) init(host);
}
})();
