(function () {
// === pure core (no DOM, no fetch) ===
// The "New mission" window (flag new_mission_wizard): four steps (Start from, Mission, Execution,
// Review). Choosing a project copies its main settings from its latest mission; a mission can be
// chosen to copy from as well, field group by field group. The body goes to the existing
// POST /api/board/missions/create: no new route, the fields are the ones the split parts already send.
const FLAG_KEY = "new_mission_wizard";
const STEPS = ["start", "mission", "execution", "review"];
const ID_PATTERN = /^[a-z0-9][a-z0-9._-]*$/;
const ID_MAX_CHARS = 60;
const MATCH_LIMIT = 8;
const COPY_PARTS = ["rules", "acceptance", "corpora", "settings", "objective"];
const COPY_DEFAULT_ON = ["rules", "acceptance", "corpora", "settings"];

function slugify(name) {
  return String(name || "")
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/^[^a-z0-9]+|[-._]+$/g, "")
    .slice(0, ID_MAX_CHARS)
    .replace(/[-._]+$/, "");
}

function itemText(item) {
  return typeof item === "string" ? item : JSON.stringify(item);
}

function listText(items) {
  return (Array.isArray(items) ? items : []).map(itemText).join("\n");
}

// one item per line; a line that is a JSON object or array goes back as that value
function parseLines(text) {
  return String(text || "").split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
    if (line[0] !== "{" && line[0] !== "[") return line;
    try {
      return JSON.parse(line);
    } catch (error) {
      return line;
    }
  });
}

function corporaText(list) {
  return Array.isArray(list) ? list.join(", ") : "";
}

function parseCorpora(text) {
  return String(text || "").split(",").map((part) => part.trim()).filter(Boolean);
}

function latestOf(missions) {
  return missions.reduce((best, mission) => (
    !best || String(mission.updated_at || "") > String(best.updated_at || "") ? mission : best
  ), null);
}

// the mission a project's settings are copied from: its most recently changed mission
function projectSource(project, missionsById) {
  const ids = (project && project.mission_ids) || [];
  return latestOf(ids.map((id) => missionsById[id]).filter(Boolean));
}

// the field values a source mission gives, for the parts that are switched on
function valuesFrom(source, copy) {
  const out = {};
  if (!source) return out;
  if (copy.rules) out.rules = listText(source.rules);
  if (copy.acceptance) out.acceptance = listText(source.acceptance_criteria);
  if (copy.corpora) out.corpora = corporaText(source.retrieval_corpora);
  if (copy.objective) out.objective = source.objective || "";
  return out;
}

function emptyState() {
  const copy = {};
  for (const part of COPY_PARTS) copy[part] = COPY_DEFAULT_ON.includes(part);
  return {
    step: 0, project: null, newFolder: "", sourceId: "", sourceFromProject: false, copy,
    name: "", id: "", objective: "", rules: "", acceptance: "", corpora: "", folder: "", note: "",
    touched: {}, position: "end", afterId: "",
  };
}

// refill the fields the operator has not edited from the chosen source
function applySource(state, source) {
  const values = valuesFrom(source, state.copy);
  for (const [key, value] of Object.entries(values)) {
    if (!state.touched[key]) state[key] = value;
  }
  if (!source) return;
  if (!state.folder) state.folder = source.working_directory || "";
}

function chooseProject(state, project, missionsById) {
  state.project = project;
  state.touched = {};
  const source = project && !project.fresh ? projectSource(project, missionsById) : null;
  state.sourceId = source ? source.mission_id : "";
  state.sourceFromProject = Boolean(source);
  for (const key of ["rules", "acceptance", "corpora", "objective"]) state[key] = "";
  state.folder = project && project.fresh ? state.newFolder : "";
  applySource(state, source);
}

function chooseSource(state, missionId, missionsById) {
  state.sourceId = missionId;
  state.sourceFromProject = false;
  applySource(state, missionsById[missionId] || null);
}

function refillFromSource(state, missionsById) {
  for (const key of ["rules", "acceptance", "corpora", "objective"]) {
    if (!state.touched[key]) state[key] = "";
  }
  applySource(state, missionsById[state.sourceId] || null);
}

function idProblem(id, takenIds) {
  if (!id) return "id_empty";
  if (!ID_PATTERN.test(id)) return "id_bad";
  if (takenIds.has(id)) return "id_taken";
  return "";
}

// the first problem and the step it is on, or null
function firstProblem(state, takenIds) {
  if (!state.project) return { step: 0, code: "no_project" };
  if (!state.name.trim()) return { step: 1, code: "name_empty" };
  const bad = idProblem(state.id.trim(), takenIds);
  if (bad) return { step: 1, code: bad };
  if (!state.folder.trim()) return { step: 2, code: "folder_empty" };
  if (state.position === "after" && !state.afterId) return { step: 3, code: "after_empty" };
  return null;
}

function buildBody(state, queue) {
  const body = {
    mission_id: state.id.trim(),
    name: state.name.trim(),
    objective: state.objective.trim(),
    rules: parseLines(state.rules),
    acceptance_criteria: parseLines(state.acceptance),
    retrieval_corpora: parseCorpora(state.corpora),
    working_directory: state.folder.trim(),
    who: "dashboard",
  };
  if (state.copy.settings && state.sourceId) body.inherit_settings_from = state.sourceId;
  if (state.note.trim()) body.queue_note = state.note.trim();
  if (state.position === "after") {
    const entry = (queue || []).find((e) => e.mission_id === state.afterId);
    if (entry) body.position = Number(entry.position) + 1;
  }
  return body;
}

function searchMissions(missions, query) {
  const q = String(query || "").trim().toLowerCase();
  const hits = q
    ? missions.filter((m) => (m.mission_id + " " + (m.name || "")).toLowerCase().includes(q))
    : missions.slice().sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || "")));
  return hits.slice(0, MATCH_LIMIT);
}

// === browser part ===
const core = {
  FLAG_KEY, STEPS, COPY_PARTS, latestOf, slugify, listText, parseLines, corporaText, parseCorpora, projectSource,
  valuesFrom, emptyState, applySource, chooseProject, chooseSource, refillFromSource, idProblem,
  firstProblem, buildBody, searchMissions,
};
if (typeof module !== "undefined" && module.exports) {
  module.exports = core;
  return;
}

const L = (key, en, params) => {
  const text = typeof t === "function" ? t(key, params) : key;
  return text === key ? en : text;
};

function mk(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function getJson(url) {
  const res = await fetch(url, { cache: "no-store" });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((body.error && body.error.message) || "HTTP " + res.status);
  return body;
}

async function postJson(url, body) {
  const res = await fetch(url, {
    method: "POST",
    cache: "no-store",
    headers: { "Content-Type": "application/json", "X-AHAWR-Dashboard": "1" },
    body: JSON.stringify(body),
  });
  const payload = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((payload.error && payload.error.message) || "HTTP " + res.status);
  return payload;
}

// the flag: fail closed when the features route is unreachable (the page keeps the old button)
let flagPromise = null;
function flagOn() {
  if (!flagPromise) {
    flagPromise = getJson("/api/board/features").then((answer) => {
      let features = {};
      try {
        features = JSON.parse(answer.features_json || "{}") || {};
      } catch (error) {
        return false;
      }
      const own = features[FLAG_KEY];
      if (own && typeof own.enabled === "boolean") return own.enabled;
      const fallback = (answer.feature_defaults || {})[FLAG_KEY];
      return Boolean(fallback && fallback.enabled);
    }).catch(() => false);
  }
  return flagPromise;
}

let wizardOn = false;
function isOn() {
  return wizardOn;
}

let ui = null; // { state, data, scrim, ... } while the window is open

const STEP_TITLES = {
  start: ["nm.step.start", "Start from"],
  mission: ["nm.step.mission", "Mission"],
  execution: ["nm.step.execution", "Execution"],
  review: ["nm.step.review", "Review"],
};
const PROBLEM_TEXT = {
  no_project: ["nm.err.no_project", "Choose a project first."],
  name_empty: ["nm.err.name_empty", "Enter a name."],
  id_empty: ["nm.err.id_empty", "The mission id must not be empty."],
  id_bad: ["nm.err.id_bad", "The id takes lower-case letters, digits, '-', '_' and '.'."],
  id_taken: ["nm.err.id_taken", "This mission id is already used."],
  folder_empty: ["nm.err.folder_empty", "Enter the working folder."],
  after_empty: ["nm.err.after_empty", "Choose the mission to place it after."],
};

function field(label, control, note) {
  const wrap = mk("div", "nm-field");
  wrap.appendChild(mk("label", "nm-lab", label));
  wrap.appendChild(control);
  if (note) wrap.appendChild(mk("small", "nm-note", note));
  return wrap;
}

function bindText(node, key) {
  node.value = ui.state[key] || "";
  node.addEventListener("input", () => {
    ui.state[key] = node.value;
    ui.state.touched[key] = true;
    if (key === "name" && !ui.state.touched.id) {
      ui.state.id = slugify(node.value);
      const idNode = ui.scrim.querySelector('[data-nm="id"]');
      if (idNode) idNode.value = ui.state.id;
    }
    if (key === "id") ui.state.touched.id = true;
    ui.scrim.querySelector("#nm-err").textContent = "";
  });
  return node;
}

function input(key) {
  const node = mk("input");
  node.type = "text";
  node.dataset.nm = key;
  return bindText(node, key);
}

function area(key) {
  const node = mk("textarea");
  node.dataset.nm = key;
  return bindText(node, key);
}

// the summary lists names and dates only; the rules, criteria and corpora of a source come from its own route
async function ensureDetail(missionId) {
  const known = ui.data.byId[missionId];
  if (!known || known.detail) return;
  const answer = await getJson("/api/board/missions/" + encodeURIComponent(missionId));
  ui.data.byId[missionId] = { ...known, ...answer.mission, updated_at: known.updated_at, detail: true };
}

async function withLoading(task) {
  const hint = ui.scrim.querySelector("#nm-hint");
  hint.textContent = L("board.loading", "Loading the board…");
  try {
    await task();
  } catch (error) {
    ui.scrim.querySelector("#nm-err").textContent = error.message || L("board.load_failed", "The board did not load.");
  }
  if (ui) paint();
}

function sourceName() {
  const mission = ui.data.byId[ui.state.sourceId];
  return mission ? mission.mission_id : "";
}

function copiedChip() {
  return ui.state.sourceId ? mk("span", "nm-chip", L("nm.copied", "copied")) : null;
}

function pageStart() {
  const s = ui.state;
  const page = mk("div", "nm-page");
  page.appendChild(mk("div", "nm-lab", L("nm.project", "Project")));
  const grid = mk("div", "nm-grid");
  for (const project of ui.data.projects) {
    const card = mk("button", "nm-card" + (s.project && !s.project.fresh && s.project.key === project.key ? " on" : ""));
    card.type = "button";
    card.append(
      mk("b", "", project.name || project.key || L("proj.nofolder", "no folder")),
      mk("span", "", L("nm.missions", "{n} missions", { n: (project.mission_ids || []).length })),
    );
    card.addEventListener("click", () => withLoading(async () => {
      const source = projectSource(project, ui.data.byId);
      if (source) await ensureDetail(source.mission_id);
      chooseProject(s, project, ui.data.byId);
    }));
    grid.appendChild(card);
  }
  const fresh = mk("button", "nm-card" + (s.project && s.project.fresh ? " on" : ""));
  fresh.type = "button";
  fresh.append(mk("b", "", L("nm.new_project", "+ New project")), mk("span", "", L("nm.new_project_hint", "choose a folder")));
  fresh.addEventListener("click", () => {
    chooseProject(s, { fresh: true, key: "", name: "", mission_ids: [] }, ui.data.byId);
    paint();
  });
  grid.appendChild(fresh);
  page.appendChild(grid);
  if (s.project && s.project.fresh) {
    const folder = mk("input");
    folder.type = "text";
    folder.value = s.newFolder;
    folder.placeholder = "D:\\path\\to\\project";
    folder.addEventListener("input", () => { s.newFolder = folder.value; s.folder = folder.value; });
    page.appendChild(field(L("nm.folder", "working folder"), folder));
  }
  page.appendChild(mk("div", "nm-lab", L("nm.copy_from", "Copy from a mission (optional)")));
  const search = mk("input");
  search.type = "search";
  search.placeholder = L("nm.search", "Search missions…");
  const hits = mk("div", "nm-hits");
  const paintHits = () => {
    hits.replaceChildren();
    for (const mission of searchMissions(ui.data.missions, search.value)) {
      const row = mk("button", "nm-hit" + (mission.mission_id === s.sourceId ? " on" : ""));
      row.type = "button";
      row.append(mk("b", "", mission.mission_id), mk("span", "", mission.name || ""));
      row.addEventListener("click", () => withLoading(async () => {
        await ensureDetail(mission.mission_id);
        chooseSource(s, mission.mission_id, ui.data.byId);
      }));
      hits.appendChild(row);
    }
  };
  search.addEventListener("input", paintHits);
  paintHits();
  page.append(search, hits);
  if (s.sourceId) page.appendChild(copyParts());
  return page;
}

function copyParts() {
  const s = ui.state;
  const box = mk("div", "nm-parts");
  const names = {
    rules: ["nm.part.rules", "Rules"],
    acceptance: ["nm.part.acceptance", "Acceptance criteria"],
    corpora: ["nm.part.corpora", "Retrieval corpora"],
    settings: ["nm.part.settings", "Roles, features, attempts"],
    objective: ["nm.part.objective", "Objective"],
  };
  box.appendChild(mk("span", "nm-note", L("nm.copy_what", "Copied from {id}:", { id: s.sourceId })
    + (s.sourceFromProject ? " " + L("nm.from_project", "(latest mission of the project)") : "")));
  for (const part of COPY_PARTS) {
    const label = mk("label", "nm-part");
    const box1 = mk("input");
    box1.type = "checkbox";
    box1.checked = Boolean(s.copy[part]);
    box1.addEventListener("change", () => {
      s.copy[part] = box1.checked;
      refillFromSource(s, ui.data.byId);
    });
    label.append(box1, document.createTextNode(" " + L(names[part][0], names[part][1])));
    box.appendChild(label);
  }
  return box;
}

function pageMission() {
  const s = ui.state;
  const page = mk("div", "nm-page");
  const row = mk("div", "nm-row2");
  row.append(
    field(L("nm.name", "name"), input("name")),
    field(L("nm.id", "mission id"), input("id"), L("nm.id_hint", "made from the name; lower-case letters, digits, '-'")),
  );
  page.appendChild(row);
  page.appendChild(field(L("nm.objective", "objective"), area("objective"), L("nm.objective_hint", "What the Architect plans from.")));
  const two = mk("div", "nm-row2");
  const rulesField = field(L("nm.rules", "rules"), area("rules"), L("nm.lines_hint", "One item per line."));
  const acceptField = field(L("nm.acceptance", "acceptance criteria"), area("acceptance"), L("nm.lines_hint", "One item per line."));
  if (s.copy.rules && s.sourceId) rulesField.querySelector(".nm-lab").appendChild(copiedChip());
  if (s.copy.acceptance && s.sourceId) acceptField.querySelector(".nm-lab").appendChild(copiedChip());
  two.append(rulesField, acceptField);
  page.appendChild(two);
  return page;
}

function pageExecution() {
  const s = ui.state;
  const page = mk("div", "nm-page");
  const folderField = field(L("nm.folder", "working folder"), input("folder"), L("nm.folder_hint", "Fixed after the first start."));
  page.appendChild(folderField);
  page.appendChild(field(L("nm.corpora", "retrieval corpora"), input("corpora"), L("nm.corpora_hint", "Comma separated; empty = none.")));
  const sets = mk("div", "nm-lock");
  sets.textContent = s.copy.settings && s.sourceId
    ? L("nm.settings_from", "Roles, features and attempts are taken from {id}.", { id: sourceName() })
    : L("nm.settings_default", "Roles, features and attempts: the defaults of the board.");
  page.appendChild(sets);
  page.appendChild(field(L("nm.note", "queue note"), input("note"), L("nm.note_hint", "Shown on the queue entry; optional.")));
  return page;
}

function summaryRow(label, value) {
  const cell = mk("div", "ew-sum");
  cell.append(mk("span", "", label), mk("b", "", value));
  return cell;
}

function pageReview() {
  const s = ui.state;
  const page = mk("div", "nm-page");
  const grid = mk("div", "ew-sumgrid");
  const rules = parseLines(s.rules).length;
  const accept = parseLines(s.acceptance).length;
  const corpora = parseCorpora(s.corpora);
  grid.append(
    summaryRow(L("nm.project", "Project"), s.project ? (s.project.name || s.project.key || s.folder) : ""),
    summaryRow(L("nm.sum.source", "Copied from"), s.sourceId || L("nm.sum.nothing", "nothing")),
    summaryRow(L("nm.name", "name"), s.name),
    summaryRow(L("nm.id", "mission id"), s.id),
    summaryRow(L("nm.sum.content", "Content"), L("nm.sum.counts", "{rules} rules, {accept} criteria", { rules, accept })),
    summaryRow(L("nm.folder", "working folder"), s.folder),
    summaryRow(L("nm.corpora", "retrieval corpora"), corpora.length ? corpora.join(", ") : L("nm.sum.none", "none")),
    summaryRow(L("nm.sum.settings", "Roles and settings"),
      s.copy.settings && s.sourceId ? L("nm.sum.copied_from", "from {id}", { id: s.sourceId }) : L("nm.sum.defaults", "defaults")),
  );
  page.appendChild(grid);
  page.appendChild(mk("div", "nm-lab", L("nm.position", "queue position")));
  const seg = mk("div", "nm-seg");
  for (const [value, key, en] of [["end", "nm.pos.end", "End of the queue"], ["after", "nm.pos.after", "After a mission…"]]) {
    const button = mk("button", "nm-segb" + (s.position === value ? " on" : ""), L(key, en));
    button.type = "button";
    button.addEventListener("click", () => { s.position = value; paint(); });
    seg.appendChild(button);
  }
  page.appendChild(seg);
  if (s.position === "after") {
    const select = mk("select");
    select.appendChild(mk("option", "", L("nm.pos.choose", "choose…")));
    select.firstChild.value = "";
    for (const entry of ui.data.queue) {
      const option = mk("option", "", entry.mission_id);
      option.value = entry.mission_id;
      select.appendChild(option);
    }
    select.value = s.afterId;
    select.addEventListener("change", () => { s.afterId = select.value; });
    page.appendChild(select);
  }
  return page;
}

const PAGES = { start: pageStart, mission: pageMission, execution: pageExecution, review: pageReview };

function paint() {
  const s = ui.state;
  const scrim = ui.scrim;
  const steps = scrim.querySelector("#nm-steps");
  steps.replaceChildren();
  STEPS.forEach((name, index) => {
    const item = mk("button", "ew-st" + (index === s.step ? " on" : "") + (index < s.step ? " done" : ""));
    item.type = "button";
    const dot = mk("i", "", index < s.step ? "✓" : String(index + 1));
    item.append(dot, document.createTextNode(L(STEP_TITLES[name][0], STEP_TITLES[name][1])));
    item.addEventListener("click", () => { if (index <= s.step) { s.step = index; paint(); } });
    steps.appendChild(item);
  });
  scrim.querySelector("#nm-bar").style.width = ((s.step + 1) * 100) / STEPS.length + "%";
  const body = scrim.querySelector("#nm-body");
  body.replaceChildren(PAGES[STEPS[s.step]]());
  body.scrollTop = 0;
  scrim.querySelector("#nm-back").disabled = s.step === 0;
  scrim.querySelector("#nm-next").textContent = s.step === STEPS.length - 1 ? L("nm.create", "Create") : L("nm.next", "Next") + " ›";
  scrim.querySelector("#nm-hint").textContent = L("nm.hint", "{step} · step {n} of {total}", {
    step: L(STEP_TITLES[STEPS[s.step]][0], STEP_TITLES[STEPS[s.step]][1]), n: s.step + 1, total: STEPS.length,
  });
  scrim.querySelector("#nm-err").textContent = "";
}

function showProblem(problem) {
  const text = PROBLEM_TEXT[problem.code];
  ui.state.step = problem.step;
  paint();
  ui.scrim.querySelector("#nm-err").textContent = text ? L(text[0], text[1]) : problem.code;
}

async function onNext() {
  const s = ui.state;
  const taken = ui.data.taken;
  if (s.step < STEPS.length - 1) {
    const problem = firstProblem(s, taken);
    if (problem && problem.step <= s.step) { showProblem(problem); return; }
    s.step += 1;
    paint();
    return;
  }
  const problem = firstProblem(s, taken);
  if (problem) { showProblem(problem); return; }
  const next = ui.scrim.querySelector("#nm-next");
  next.disabled = true;
  try {
    await postJson("/api/board/missions/create", buildBody(s, ui.data.queue));
  } catch (error) {
    ui.scrim.querySelector("#nm-err").textContent = error.message || L("mission.create_failed", "The mission was not created.");
    next.disabled = false;
    return;
  }
  close();
  const actions = globalThis.BoardActions;
  if (actions && typeof actions.tick === "function") actions.tick();
}

function onKey(event) {
  if (event.key === "Escape" && ui) close();
}

function close() {
  if (!ui) return;
  document.removeEventListener("keydown", onKey);
  document.body.dataset.editing = "";
  ui.scrim.remove();
  ui = null;
}

function build() {
  const scrim = mk("div", "ew-scrim open");
  scrim.id = "nm-scrim";
  const win = mk("div", "ew-win nm-win");
  win.setAttribute("role", "dialog");
  win.setAttribute("aria-modal", "true");
  const head = mk("div", "ew-head");
  const maxBtn = mk("button", "ew-ib", "⤢");
  maxBtn.type = "button";
  maxBtn.addEventListener("click", () => {
    const max = win.classList.toggle("max");
    maxBtn.textContent = max ? "⤡" : "⤢";
  });
  const closeBtn = mk("button", "ew-ib", "✕");
  closeBtn.type = "button";
  closeBtn.title = L("ew.close", "Close");
  closeBtn.addEventListener("click", close);
  head.append(mk("h3", "", L("new.title", "New mission")), mk("span", "ew-sp"), maxBtn, closeBtn);
  const prog = mk("div", "ew-prog");
  const bar = mk("i");
  bar.id = "nm-bar";
  prog.appendChild(bar);
  const steps = mk("div", "ew-steps");
  steps.id = "nm-steps";
  const body = mk("div", "ew-body");
  body.id = "nm-body";
  const foot = mk("div", "ew-foot");
  const back = mk("button", "", "‹ " + L("ew.back", "Back"));
  back.id = "nm-back";
  back.type = "button";
  back.addEventListener("click", () => { ui.state.step = Math.max(0, ui.state.step - 1); paint(); });
  const hint = mk("span", "ew-hintline");
  hint.id = "nm-hint";
  const err = mk("span", "ew-err");
  err.id = "nm-err";
  const cancel = mk("button", "", L("ew.cancel", "Cancel"));
  cancel.type = "button";
  cancel.addEventListener("click", close);
  const next = mk("button", "ew-pri");
  next.id = "nm-next";
  next.type = "button";
  next.addEventListener("click", onNext);
  foot.append(back, hint, err, mk("span", "ew-sp"), cancel, next);
  win.append(head, prog, steps, body, foot);
  scrim.appendChild(win);
  return scrim;
}

// open the window; the lists come from the board's summary (handed in by the toolbar, or fetched when the
// window is opened from elsewhere), the queue from its own route; a source's fields are fetched when chosen
async function open(context) {
  if (ui) return;
  const scrim = build();
  document.body.appendChild(scrim);
  document.body.dataset.editing = "1";
  document.addEventListener("keydown", onKey);
  ui = { state: emptyState(), data: null, scrim };
  scrim.querySelector("#nm-body").textContent = L("board.loading", "Loading the board…");
  scrim.querySelector("#nm-next").textContent = L("nm.next", "Next") + " ›";
  scrim.querySelector("#nm-next").disabled = true;
  try {
    let summary = context && context.projects && context.projects.length && context.missions && context.missions.length ? context : null;
    const queueAnswer = await getJson("/api/board/queue");
    if (!summary) summary = await getJson("/api/board/summary");
    if (!ui) return;
    const missions = (summary.missions || []).map((m) => ({
      mission_id: m.mission_id, name: m.name || "", updated_at: m.last_at || m.created_at || "",
    }));
    const byId = {};
    for (const mission of missions) byId[mission.mission_id] = mission;
    const projects = (summary.projects || []).slice().sort((x, y) => {
      const lastOf = (project) => (latestOf((project.mission_ids || []).map((id) => byId[id]).filter(Boolean)) || {}).updated_at || "";
      return lastOf(y).localeCompare(lastOf(x));
    });
    ui.data = { missions, byId, projects, queue: queueAnswer.queue || [], taken: new Set(Object.keys(byId)) };
    scrim.querySelector("#nm-next").disabled = false;
    paint();
  } catch (error) {
    if (ui) scrim.querySelector("#nm-body").textContent = error.message || L("board.load_failed", "The board did not load.");
  }
}

flagOn().then((on) => {
  wizardOn = on;
  if (on) document.body.dataset.newWizard = "1";
});

globalThis.BoardNewMission = { open, close, flagOn, isOn, ...core };
})();
