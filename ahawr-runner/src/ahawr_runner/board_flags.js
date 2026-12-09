// Features tab of the dashboard page (flag flags_tab): every feature flag of the features route
// (GET /api/board/features: feature_defaults, the saved features_json and its version) as groups
// that fold, each flag a row with a switch, and under the selected row the details of the flag: what it does (the i18n text
// flags.help.<name>), the default, the value now, the parameters and "Reset to default". The list
// comes from feature_defaults, so a flag added to features_defaults.json shows up here with no
// change of this file; tests/test_flags_help.py makes the description text of every flag a
// requirement. A change shows the diff and asks through window.confirm, then sends one
// PUT /api/board/features with the version the client last read (expected_version); a 409 shows
// the conflict message and reloads. The pure functions are exported for the node tests; the page
// gets globalThis.BoardFlags. esc, L, getJSON and setHTML are the helpers of dashboard.html.
(function () {
"use strict";

const FEATURES_URL = "/api/board/features";
const STYLE_ID = "flags-style";
const FOLD_KEY = "flags.folded";  // localStorage: the groups the operator folded

// The group of every flag. A flag missing here lands in "other"; tests/board_flags.test.js fails
// when a flag of features_defaults.json has no entry, so a new flag is placed on purpose.
const GROUP_ORDER = ["plan", "engines", "ui", "stats", "ops", "other"];
const FLAG_GROUPS = {
  plan_no_truncate: "plan", adaptive_split: "plan", run_hygiene: "plan",
  mission_dependencies: "plan", run_mission_from_card: "plan", queue_container: "plan",
  cli_engine_enabled: "engines", opencode_engine: "engines", opencode_blue_icon: "engines",
  runner_engines: "engines", opencode_live_stream: "engines", provider_cards: "engines",
  glass_modern: "ui", new_mission_wizard: "ui", run_task_list_panel: "ui",
  mission_export: "ui", flags_tab: "ui",
  stats_popup: "stats", stats_engine_sampler: "stats", event_schema_version: "stats",
  think_profiles: "stats",
  qa_agent_model_resolution: "ops", ops_tools: "ops", settings_store: "ops",
};

let root = null;      // the flags pane
let state = null;     // { defaults, minimums, saved, version }
let selected = "";    // the flag shown in the details
let folded = new Set(); // the groups the operator folded (kept in localStorage)
let query = "";       // the search box text
let onlyChanged = false;
let notice = null;    // the visible message above the list (the 409 text), null when none

// === pure functions (exported; the node tests reach them through module.exports) ===

function isPlain(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

// parseSaved: the saved features_json as an object; broken or empty text is an empty object.
function parseSaved(text) {
  try {
    const parsed = JSON.parse(String(text || "{}"));
    return isPlain(parsed) ? parsed : {};
  } catch (e) {
    return {};
  }
}

// flagModel: one row per flag of the defaults, in the order of the defaults. "value" is the
// effective entry (the saved one over the default), "changed" is true when any key differs.
function flagModel(defaults, saved, t) {
  const base = isPlain(defaults) ? defaults : {};
  const live = isPlain(saved) ? saved : {};
  return Object.keys(base).map((name) => {
    const def = isPlain(base[name]) ? base[name] : {};
    const value = { ...def, ...(isPlain(live[name]) ? live[name] : {}) };
    const params = Object.keys(def).filter((key) => key !== "enabled");
    return {
      name,
      help: String(t("flags.help." + name, "")),
      group: GROUP_ORDER.includes(FLAG_GROUPS[name]) ? FLAG_GROUPS[name] : "other",
      enabled: Boolean(value.enabled),
      defaultEnabled: Boolean(def.enabled),
      changed: Object.keys(def).some((key) => value[key] !== def[key]),
      params: params.map((key) => ({ key, value: value[key], default: def[key] })),
    };
  });
}

function filterFlags(rows, text, changedOnly) {
  const needle = String(text || "").trim().toLowerCase();
  return rows.filter((row) => {
    if (changedOnly && !row.changed) return false;
    if (!needle) return true;
    return row.name.toLowerCase().includes(needle) || row.help.toLowerCase().includes(needle);
  });
}

// changePlan: the one request that applies a patch ({enabled: bool} or parameter values) to a
// flag, or that resets it (patch null: the saved entry is dropped, the default applies again).
// It also returns the diff lines the confirmation shows. A patch that changes nothing returns
// null, so nothing is sent.
function changePlan(defaults, saved, version, name, patch) {
  const def = isPlain(defaults[name]) ? defaults[name] : {};
  const before = { ...def, ...(isPlain(saved[name]) ? saved[name] : {}) };
  const next = { ...saved };
  let after;
  if (patch === null) {
    delete next[name];
    after = { ...def };
  } else {
    after = { ...before, ...patch };
    next[name] = after;
  }
  const diff = Object.keys(def)
    .filter((key) => before[key] !== after[key])
    .map((key) => `${name}.${key}: ${before[key]} -> ${after[key]}`);
  if (!diff.length) return null;
  return {
    diff,
    request: { url: FEATURES_URL, method: "PUT",
      body: { features_json: JSON.stringify(next), expected_version: version } },
  };
}

// readParams: the integer parameters typed in the details; an error text for the first value
// that is not a whole number or is below its minimum.
function readParams(row, texts, minimums, t) {
  const values = {};
  for (const param of row.params) {
    const text = String(texts[param.key] ?? "").trim();
    const number = Number(text);
    const floor = isPlain(minimums) && Number.isInteger(minimums[param.key]) ? minimums[param.key] : 0;
    if (!/^-?\d+$/.test(text) || number < floor) {
      return { error: t("flags.number.invalid", "Enter a whole number not below the minimum.") + " " + param.key };
    }
    values[param.key] = number;
  }
  return { values };
}

// groupRows: the rows split into groups in GROUP_ORDER; an empty group is left out.
function groupRows(rows) {
  return GROUP_ORDER.map((id) => {
    const members = rows.filter((row) => row.group === id);
    return { id, rows: members, on: members.filter((row) => row.enabled).length };
  }).filter((group) => group.rows.length);
}

function stateText(enabled, t) {
  return enabled ? t("flags.on", "on") : t("flags.off", "off");
}

function fillText(text, values) {
  return String(text).replace(/\{(\w+)\}/g, (match, key) => (key in values ? values[key] : match));
}

function detailHtml(row, minimums, esc, t) {
  if (!row) return "";
  const help = row.help || t("flags.nodesc", "No description yet.");
  const fact = (label, enabled) => (
    `<div class="flags-fact"><span class="k">${esc(label)}</span>` +
    `<span class="flags-pill ${enabled ? "on" : "off"}">${esc(stateText(enabled, t))}</span></div>`);
  const floor = (key) => (isPlain(minimums) && minimums[key] !== undefined ? minimums[key] : 0);
  const field = (param) => (
    `<div class="flags-field"><span class="k">${esc(param.key)}</span><div class="flags-num">` +
    `<button type="button" data-flag-step="${esc(param.key)}" data-dir="-1" aria-label="-">−</button>` +
    `<input type="number" step="1" min="${esc(floor(param.key))}" data-flag-param="${esc(param.key)}" value="${esc(param.value)}">` +
    `<button type="button" data-flag-step="${esc(param.key)}" data-dir="1" aria-label="+">+</button></div></div>`);
  const params = row.params.length
    ? `<div class="flags-section"><div class="k">${esc(t("flags.params", "Parameters"))}</div>` +
      `<div class="flags-grid">${row.params.map(field).join("")}</div></div>`
    : "";
  const apply = row.params.length
    ? `<button type="button" class="flags-btn main" data-flag-apply="${esc(row.name)}">${esc(t("flags.apply", "Apply"))}</button>`
    : "";
  return `<div class="flags-card"><div class="flags-head"><span class="flags-title">${esc(row.name)}</span>` +
    `<span class="flags-pill ${row.enabled ? "on" : "off"}">${esc(stateText(row.enabled, t))}</span>` +
    `${row.changed ? `<span class="flags-badge">${esc(t("flags.changed", "changed"))}</span>` : ""}</div>` +
    `<p class="flags-help">${esc(help)}</p>` +
    `<div class="flags-facts">${fact(t("flags.default", "Default"), row.defaultEnabled)}${fact(t("flags.now", "Now"), row.enabled)}</div>` +
    params +
    `<div class="flags-actions"><button type="button" class="flags-btn" data-flag-reset="${esc(row.name)}"${row.changed ? "" : " disabled"}>` +
    `${esc(t("flags.reset", "Reset to default"))}</button>${apply}</div></div>`;
}

// listHtml: the groups with their rows. A folded group shows its header only, except while
// the search or the Changed filter is on (a hit is never hidden); the selected row carries its
// details under it.
function listHtml(rows, state, esc, t, minimums) {
  if (!rows.length) return `<div class="t-mut">${esc(t("flags.empty", "No features match"))}</div>`;
  const forced = Boolean(state.filtering);
  return groupRows(rows).map((group) => {
    const open = forced || !state.folded.has(group.id);
    const title = t("flags.group." + group.id, group.id);
    const count = fillText(t("flags.group.count", "{on} of {total} on"), { on: group.on, total: group.rows.length });
    const items = open ? group.rows.map((row) => (
      `<div class="flags-item${row.name === state.selected ? " on" : ""}" data-flag="${esc(row.name)}">` +
      `<span class="flags-name">${esc(row.name)}${row.changed ? ` <span class="flags-badge">${esc(t("flags.changed", "changed"))}</span>` : ""}</span>` +
      `<button type="button" class="flags-switch${row.enabled ? " on" : ""}" role="switch" aria-checked="${row.enabled}" ` +
      `aria-label="${esc(row.name)}" data-flag-toggle="${esc(row.name)}"></button></div>` +
      (row.name === state.selected ? detailHtml(row, minimums, esc, t) : "")
    )).join("") : "";
    return `<div class="flags-group"><button type="button" class="flags-gh${open ? " open" : ""}" data-flag-group="${esc(group.id)}" aria-expanded="${open}">` +
      `<i class="flags-chev"></i><b>${esc(title)}</b><span class="flags-count">${esc(count)}</span></button>${items}</div>`;
  }).join("");
}

// === the browser part ===

const STYLE = `
.flags-search-row{display:flex;gap:8px;margin:0 0 10px}
.flags-search{flex:1;min-width:0;height:32px;border:1px solid var(--line);border-radius:10px;background:var(--code);color:var(--ink);padding:0 11px;font:inherit}
.flags-btn{height:32px;border:1px solid var(--line);border-radius:10px;background:transparent;color:var(--muted);padding:0 13px;font:inherit;cursor:pointer}
.flags-btn:hover:not(:disabled){color:var(--ink);border-color:var(--accent)}
.flags-btn:disabled{opacity:.45;cursor:default}
.flags-btn.main,.flags-btn.on{background:color-mix(in srgb,var(--accent) 16%,transparent);border-color:color-mix(in srgb,var(--accent) 40%,transparent);color:var(--ink)}
.flags-wrap{max-width:760px}
.flags-gh{display:flex;align-items:center;gap:8px;width:100%;padding:9px 4px;border:0;background:none;color:var(--muted);font:inherit;font-size:11.5px;text-transform:uppercase;letter-spacing:.05em;cursor:pointer;text-align:left}
.flags-gh b{font-weight:600;color:var(--ink)}
.flags-count{margin-left:auto;text-transform:none;letter-spacing:0;background:var(--code);padding:1px 9px;border-radius:999px}
.flags-chev{width:7px;height:7px;border-right:2px solid var(--muted);border-bottom:2px solid var(--muted);transform:rotate(-45deg);margin:0 6px 0 2px;transition:transform .12s}
.flags-gh.open .flags-chev{transform:rotate(45deg);margin-bottom:3px}
.flags-item{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:9px 10px;border-radius:10px;cursor:pointer}
.flags-item:hover{background:var(--hover)}
.flags-item.on{background:color-mix(in srgb,var(--accent) 14%,transparent)}
.flags-name{font-family:var(--font-mono,monospace);font-size:12.5px;overflow-wrap:anywhere}
.flags-badge{font-family:system-ui,sans-serif;font-size:11px;padding:1px 8px;border-radius:999px;background:var(--code);color:var(--retry)}
.flags-switch{width:32px;height:18px;border-radius:9px;border:0;padding:0;position:relative;flex:none;background:var(--faint);cursor:pointer}
.flags-switch::after{content:"";position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:#fff}
.flags-switch.on{background:var(--ok)}.flags-switch.on::after{left:16px}
.flags-card{margin:2px 0 8px;padding:12px 14px;border:1px solid var(--line);border-radius:12px;background:var(--panel)}
.flags-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.flags-title{font-family:var(--font-mono,monospace);font-size:14px;font-weight:600;overflow-wrap:anywhere}
.flags-help{margin:8px 0 12px;line-height:1.55;color:var(--muted)}
.flags-facts{display:flex;gap:8px;margin:0 0 12px}
.flags-fact{flex:1;display:flex;flex-direction:column;gap:5px;padding:8px 11px;border-radius:10px;background:var(--code)}
.flags-pill{align-self:flex-start;font-size:11px;font-weight:600;padding:1px 9px;border-radius:999px;background:var(--faint);color:#fff}
.flags-pill.on{background:var(--ok)}
.flags-card .k{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.04em}
.flags-section{margin:0 0 12px}
.flags-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-top:6px}
.flags-field{display:flex;flex-direction:column;gap:4px}
.flags-num{display:flex;height:32px;border:1px solid var(--line);border-radius:10px;overflow:hidden;background:var(--code)}
.flags-num button{width:30px;border:0;background:transparent;color:var(--muted);font:inherit;cursor:pointer}
.flags-num button:hover{color:var(--ink);background:var(--hover)}
.flags-num input{flex:1;min-width:0;border:0;border-inline:1px solid var(--line);background:transparent;color:var(--ink);text-align:center;font:inherit;-moz-appearance:textfield}
.flags-num input::-webkit-outer-spin-button,.flags-num input::-webkit-inner-spin-button{-webkit-appearance:none;margin:0}
.flags-actions{display:flex;gap:8px;justify-content:flex-end}
`;

function ensureStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement("style");
  style.id = STYLE_ID;
  style.textContent = STYLE;
  document.head.appendChild(style);
}

function rows() {
  return state ? flagModel(state.defaults, state.saved, L) : [];
}

function loadFolded() {
  try {
    const list = JSON.parse(localStorage.getItem(FOLD_KEY) || "[]");
    return new Set(Array.isArray(list) ? list.map(String) : []);
  } catch (e) {
    return new Set();
  }
}

function saveFolded() {
  try { localStorage.setItem(FOLD_KEY, JSON.stringify([...folded])); } catch (e) { /* storage blocked: the folding lasts until the page closes */ }
}

function render() {
  if (!root || !state) return;
  const all = rows();
  const shown = filterFlags(all, query, onlyChanged);
  const noticeHtml = notice ? `<div class="errline">${esc(notice)}</div>` : "";
  const view = { selected, folded, filtering: Boolean(query.trim()) || onlyChanged };
  setHTML(root.querySelector(".flags-list"), noticeHtml + listHtml(shown, view, esc, L, state.minimums));
  root.querySelector("[data-flags-changed]").classList.toggle("on", onlyChanged);
}

async function refresh() {
  try {
    const answer = await getJSON(FEATURES_URL);
    state = {
      defaults: isPlain(answer.feature_defaults) ? answer.feature_defaults : {},
      minimums: isPlain(answer.param_minimums) ? answer.param_minimums : {},
      saved: parseSaved(answer.features_json),
      version: answer.version ?? null,
    };
    render();
  } catch (e) {
    setHTML(root.querySelector(".flags-list"),
      `<div class="errline">${esc(e && e.message ? e.message : String(e))}</div>`);
  }
}

async function send(plan) {
  if (!window.confirm(L("flags.confirm", "Save the change?") + "\n" + plan.diff.join("\n"))) return;
  try {
    const res = await fetch(plan.request.url, {
      method: plan.request.method,
      cache: "no-store",
      headers: { "Content-Type": "application/json", "X-AHAWR-Dashboard": "1" },
      body: JSON.stringify(plan.request.body),
    });
    const payload = await res.json().catch(() => ({}));
    if (!res.ok) {
      const error = new Error((payload.error && payload.error.message) || "HTTP " + res.status);
      error.status = res.status;
      throw error;
    }
    notice = null;
  } catch (e) {
    notice = e.status === 409
      ? L("flags.conflict", "The flags changed on the server; the current values were reloaded.")
      : L("flags.save.failed", "The change was not saved.") + " " + (e && e.message ? e.message : "");
  }
  await refresh();
}

function apply(name, patch) {
  const plan = changePlan(state.defaults, state.saved, state.version, name, patch);
  if (plan) send(plan);
}

function onApplyParams(name) {
  const row = rows().find((item) => item.name === name);
  const texts = {};
  root.querySelectorAll("[data-flag-param]").forEach((input) => { texts[input.dataset.flagParam] = input.value; });
  const read = readParams(row, texts, state.minimums, L);
  if (read.error) { notice = read.error; render(); return; }
  notice = null;
  apply(name, read.values);
}

function step(key, direction) {
  const input = root.querySelector(`[data-flag-param="${key}"]`);
  if (!input) return;
  const floor = Number(input.min || 0);
  input.value = String(Math.max(floor, (Number(input.value) || 0) + direction));
}

function onClick(e) {
  const toggle = e.target.closest("[data-flag-toggle]");
  if (toggle) {
    const row = rows().find((item) => item.name === toggle.dataset.flagToggle);
    selected = row.name;
    apply(row.name, { enabled: !row.enabled });
    return;
  }
  const group = e.target.closest("[data-flag-group]");
  if (group) {
    const id = group.dataset.flagGroup;
    if (!folded.delete(id)) folded.add(id);
    saveFolded();
    render();
    return;
  }
  if (e.target.closest("[data-flags-changed]")) { onlyChanged = !onlyChanged; render(); return; }
  const reset = e.target.closest("[data-flag-reset]");
  if (reset) { apply(reset.dataset.flagReset, null); return; }
  const applyBtn = e.target.closest("[data-flag-apply]");
  if (applyBtn) { onApplyParams(applyBtn.dataset.flagApply); return; }
  const stepper = e.target.closest("[data-flag-step]");
  if (stepper) { step(stepper.dataset.flagStep, Number(stepper.dataset.dir)); return; }
  if (e.target.closest(".flags-card")) return;
  const item = e.target.closest("[data-flag]");
  if (item) { selected = selected === item.dataset.flag ? "" : item.dataset.flag; render(); }
}

function mount(el) {
  ensureStyle();
  root = el;
  state = null;
  selected = "";
  query = "";
  onlyChanged = false;
  notice = null;
  folded = loadFolded();
  setHTML(root,
    `<div class="flags-wrap"><div class="flags-search-row"><input type="search" class="flags-search" placeholder="${esc(L("flags.search", "Search features"))}" ` +
    `aria-label="${esc(L("flags.search", "Search features"))}"><button type="button" class="flags-btn" data-flags-changed>${esc(L("flags.filter.changed", "Changed"))}</button></div>` +
    `<div class="flags-list"><div class="t-mut">${esc(L("flags.loading", "Loading…"))}</div></div></div>`);
  root.querySelector(".flags-search").addEventListener("input", (e) => { query = e.target.value; render(); });
  root.addEventListener("click", onClick);
  refresh();
}

function rerender() {
  render();
}

function unmount() {
  if (root) root.removeEventListener("click", onClick);
  root = null;
  state = null;
  notice = null;
}

// === export (browser global + CommonJS module.exports) ===
const BoardFlags = {
  mount, unmount, rerender, FEATURES_URL,
  parseSaved, flagModel, filterFlags, groupRows, changePlan, readParams, listHtml, detailHtml,
  FLAG_GROUPS, GROUP_ORDER,
};
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardFlags;
} else {
  globalThis.BoardFlags = BoardFlags;
}
})();
