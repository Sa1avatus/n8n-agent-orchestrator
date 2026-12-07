/* board-scope-wrapped */
(function () {
"use strict";
/* The filter sidebar panel (T019).

Reads the offered values from GET /api/board/filter-options (sources,
providers, roles, statuses - values the stored runs carry, including ones no
config vocabulary knew) and mutates the shared filter state object
{ field: [values] } used by the Runs filter: values in one field match with
OR, fields combine with AND. Removing a chip touches only that field's values.

No inline handlers or styles: every text goes through textContent and every
control gets its own addEventListener.

Data shapes (plain objects, matching the API responses):
  filter:  { field: [value, ...] }   // an absent or empty field matches nothing
  options: { field: [value, ...] }   // the values the panel offers
*/

// The API groups the values by plural names, while the filter state and the run
// records use the singular field names: each group writes into its own field.
const OPTION_GROUPS = { source: "sources", provider: "providers", role: "roles", status: "statuses" };
const OPTIONS_URL = "/api/board/filter-options";

function L(key, en, params) {
  const text = typeof globalThis.t === "function" ? t(key, params) : key;
  if (text !== key) return text;
  return en.replace(/\{(\w+)\}/g, (m, name) =>
    (params && params[name] !== undefined ? String(params[name]) : m));
}

function el(tag, props, children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    // dataset is a read-only property of a real element: its entries are copied one by one
    if (key === "dataset" && node.dataset) Object.assign(node.dataset, value);
    else node[key] = value;
  }
  for (const child of children) node.appendChild(child);
  return node;
}

// === pure filter-state operations (same semantics as the Runs filter of the
// dashboard: dashboard.html normalizeFilterValue/toggleValue/removeValue) ===

function normalizeFilterValue(value, field = "filter") {
  if (value === null || value === undefined) return [];
  if (Array.isArray(value)) {
    const out = [];
    for (const v of value) {
      if (v === null || v === undefined) continue;
      if (typeof v !== "string") {
        throw new TypeError(`filter ${field}: unexpected value type ${typeof v}, expected string or array of strings`);
      }
      const s = v.trim();
      if (s && !out.includes(s)) out.push(s);
    }
    return out;
  }
  if (typeof value === "string") {
    const s = value.trim();
    return s ? [s] : [];
  }
  throw new TypeError(`filter ${field}: unexpected value type ${typeof value}, expected string or array of strings`);
}

// Add or remove one value of one field; other fields stay untouched.
function toggleValue(filter, field, value) {
  const incoming = normalizeFilterValue(value, field);
  if (!incoming.length) return filter;
  const list = normalizeFilterValue(filter[field], field);
  for (const v of incoming) {
    const i = list.indexOf(v);
    if (i < 0) list.push(v);
    else list.splice(i, 1);
  }
  if (list.length) filter[field] = list;
  else delete filter[field];
  return filter;
}

// Remove one value of one field: only that field's values change.
function removeValue(filter, field, value) {
  const gone = normalizeFilterValue(value, field);
  if (gone.length) {
    const kept = normalizeFilterValue(filter[field], field).filter((v) => !gone.includes(v));
    if (kept.length) filter[field] = kept;
    else delete filter[field];
  }
  return filter;
}

function clearFilter(filter) {
  for (const k of Object.keys(filter)) delete filter[k];
  return filter;
}

// AND across fields, OR within one field; an absent field matches everything.
function runMatches(filter, run) {
  for (const [field, values] of Object.entries(filter)) {
    const wanted = normalizeFilterValue(values, field);
    if (!wanted.length) continue;
    if (!wanted.includes(String(run[field] ?? ""))) return false;
  }
  return true;
}

// how many (field, value) pairs the filter carries: the badge number
function selectedCount(filter) {
  let n = 0;
  for (const [field, values] of Object.entries(filter)) n += normalizeFilterValue(values, field).length;
  return n;
}

// repeated params, as the multi-value run filters send them
function filterToQuery(filter) {
  const q = [];
  for (const [field, values] of Object.entries(filter))
    for (const v of normalizeFilterValue(values, field))
      q.push(field + "=" + encodeURIComponent(v));
  return q.join("&");
}

// === URL hash encode/decode (T021) ===
// The canonical field names are the ones the server accepts on /api/runs and
// /api/search. There is exactly one documented legacy alias: "session", the old
// spelling of "session_id". Decode folds the alias into the canonical field even
// when both spellings appear in one hash; encode writes only the canonical name,
// so the filter never carries two parallel session params.
const FILTER_FIELD_ALIASES = { session: "session_id" };

function canonicalField(field) {
  return Object.hasOwn(FILTER_FIELD_ALIASES, field) ? FILTER_FIELD_ALIASES[field] : String(field);
}

// percent-safe serialization: "#field=value&..." (one repeated field per value)
// with "#run=<id>" at the end when a deep-linked run is present; the shape matches
// the runs hash of dashboard.html. shortcut: the panel owns filter+run only, no
// from/group part; upgrade when a shared board_logic.js parser exists.
function filterToHash(filter, run) {
  const parts = [];
  for (const [rawField, values] of Object.entries(filter || {})) {
    const field = canonicalField(rawField);
    for (const value of normalizeFilterValue(values, field))
      parts.push(encodeURIComponent(field) + "=" + encodeURIComponent(value));
  }
  const hash = parts.length ? "#" + parts.join("&") : "";
  const deepRun = String(run ?? "").trim();
  return deepRun ? hash + "#run=" + encodeURIComponent(deepRun) : hash;
}

// decode "#field=value&...#run=<id>" into { filter, run }; a "#board..." hash is
// owned by the board tab and carries no filter; a malformed percent escape
// contributes no param and no run.
function parseFilterHash(hash) {
  const h = String(hash ?? "").trim();
  if (!h || h.startsWith("#board")) return { filter: {}, run: "" };
  const runMark = h.indexOf("#run=");
  let body = runMark >= 0 ? h.slice(0, runMark) : h;
  if (body.startsWith("#")) body = body.slice(1);
  const filter = {};
  for (const part of body.split("&")) {
    const eq = part.indexOf("=");
    if (eq <= 0) continue;
    let field, value;
    try {
      field = decodeURIComponent(part.slice(0, eq));
      value = decodeURIComponent(part.slice(eq + 1));
    } catch (err) { continue; }  // malformed percent escape: no param for this part
    if (!field || !value) continue;
    field = canonicalField(field);
    (filter[field] ||= []).push(value);
  }
  for (const field of Object.keys(filter))
    filter[field] = normalizeFilterValue(filter[field], field);
  let run = "";
  if (runMark >= 0) {
    try { run = decodeURIComponent(h.slice(runMark + 5)); } catch (err) { run = ""; }
  }
  return { filter, run };
}

// change guard against the hashchange/render loop: a hash identical to the last one
// written is never re-serialized, replaceState never fires, no hashchange is
// emitted, and the panel is not repainted. Returns true only when the hash changed.
function writeFilterHash(state, run) {
  const hash = filterToHash(state.filter, run);
  if (hash === state.lastHash) return false;
  state.lastHash = hash;
  const historyImpl = globalThis.history;
  if (historyImpl && typeof historyImpl.replaceState === "function") {
    const pathname = globalThis.location && globalThis.location.pathname
      ? globalThis.location.pathname : "";
    historyImpl.replaceState(null, "", pathname + hash);
  }
  return true;
}

function fieldLabel(field) {
  return L("filter.label." + field, String(field).charAt(0).toUpperCase() + String(field).slice(1));
}

// Every array the payload offers is kept: a group the map does not know renders
// under its own name; the values stay exactly as the API sent them (no
// whitelist, no truncation).
function optionsFromPayload(payload) {
  const options = {};
  if (!payload || typeof payload !== "object") return options;
  for (const [field, group] of Object.entries(OPTION_GROUPS))
    if (Array.isArray(payload[group])) options[field] = payload[group].map((v) => String(v));
  for (const group of Object.keys(payload).sort())
    if (!Object.values(OPTION_GROUPS).includes(group) && Array.isArray(payload[group]))
      options[group] = payload[group].map((v) => String(v));
  return options;
}

async function loadFilterOptions(fetchImpl) {
  const request = fetchImpl || globalThis.fetch;
  if (!request) throw new Error("filter options: fetch is not available");
  const res = await request(OPTIONS_URL, { credentials: "same-origin" });
  if (!res.ok) {
    const payload = await res.json().catch(() => ({}));
    const reason = payload && payload.error && payload.error.message
      ? String(payload.error.message) : "HTTP " + res.status;
    throw new Error(reason);
  }
  return optionsFromPayload(await res.json());
}

function totalOptionCount(options) {
  let n = 0;
  for (const values of Object.values(options)) n += values.length;
  return n;
}

// The search keeps whole values: a value either matches the query as a whole
// substring or is not offered; nothing is cut off.
function optionsMatching(options, query) {
  const out = {};
  const q = String(query || "").trim().toLowerCase();
  for (const [field, values] of Object.entries(options)) {
    const kept = values.filter((v) => !q || v.toLowerCase().includes(q));
    if (kept.length) out[field] = kept;
  }
  return out;
}

function chipRow(state) {
  const row = el("div", { className: "filter-chips" }, []);
  for (const [field, rawValues] of Object.entries(state.filter)) {
    for (const value of normalizeFilterValue(rawValues, field)) {
      const chip = el("span", { className: "filter-chip" }, [
        el("span", { className: "filter-chip-label", textContent: fieldLabel(field) + ": " + value }, []),
        el("button", {
          className: "filter-chip-remove",
          type: "button",
          dataset: { field, value },
          title: L("filter.chip.remove", "Remove this filter"),
          textContent: "✕",
        }, []),
      ]);
      chip.children[1].addEventListener("click", () => {
        removeValue(state.filter, field, value);
        notify(state);
        paint(state);
      });
      row.appendChild(chip);
    }
  }
  return row;
}

function optionButton(state, field, value, selected) {
  const button = el("button", {
    className: "filter-option" + (selected ? " sel" : ""),
    type: "button",
    dataset: { field, value },
    textContent: value,
  }, []);
  button.addEventListener("click", () => {
    toggleValue(state.filter, field, value);
    notify(state);
    paint(state);
  });
  return button;
}

function notify(state) {
  if (state && state.onChange) state.onChange(state.filter);
}

function paint(state) {
  const root = state.root;
  while (root.firstChild) root.removeChild(root.firstChild);
  if (state.error) {
    root.appendChild(el("p", {
      className: "filter-error",
      textContent: L("filter.load_failed", "Could not load filter options: {error}", { error: state.error }),
    }, []));
    return;
  }
  if (!state.options) {
    root.appendChild(el("p", { className: "filter-loading", textContent: L("tk.loading", "Loading...") }, []));
    return;
  }
  const header = el("div", { className: "filter-head" }, [
    el("span", { className: "filter-title", textContent: L("filter.title", "Filters") }, []),
  ]);
  const count = selectedCount(state.filter);
  if (count > 0)
    header.appendChild(el("span", { className: "filter-count", textContent: L("filter.selected", "{n} selected", { n: count }) }, []));
  root.appendChild(header);
  root.appendChild(state.searchNode);
  root.appendChild(el("p", {
    className: "filter-hint",
    textContent: L("filter.hint", "Values in one field match with OR, different fields with AND."),
  }, []));
  if (totalOptionCount(state.options) === 0) {
    root.appendChild(el("p", { className: "filter-empty", textContent: L("filter.empty", "No filter options: no runs recorded yet.") }, []));
    return;
  }
  const chips = chipRow(state);
  if (chips.children.length) root.appendChild(chips);
  const shown = optionsMatching(state.options, state.search);
  if (Object.keys(shown).length === 0) {
    root.appendChild(el("p", { className: "filter-empty", textContent: L("filter.nomatch", "No options match the search.") }, []));
  } else {
    const fields = el("div", { className: "filter-fields" }, []);
    for (const [field, values] of Object.entries(shown)) {
      const group = el("div", { className: "filter-field" }, [
        el("span", { className: "filter-field-label", textContent: fieldLabel(field) }, []),
      ]);
      const selected = new Set(normalizeFilterValue(state.filter[field], field));
      for (const value of values) group.appendChild(optionButton(state, field, value, selected.has(value)));
      fields.appendChild(group);
    }
    root.appendChild(fields);
  }
  if (selectedCount(state.filter) > 0) {
    const clear = el("button", {
      className: "filter-clear", type: "button",
      title: L("filter.clear.title", "Clear all filters"),
      textContent: L("filter.clear", "Clear all"),
    }, []);
    clear.addEventListener("click", () => {
      clearFilter(state.filter);
      notify(state);
      paint(state);
    });
    root.appendChild(clear);
  }
}

function mountFilterPanel(container, filterState, fetchImpl, onChange) {
  const state = {
    root: container,
    filter: filterState || {},
    lastHash: "",
    options: null,
    error: "",
    search: "",
    onChange: onChange || null,
    searchNode: el("input", {
      className: "filter-search", type: "search",
      placeholder: L("filter.search", "Search options"), value: "",
    }, []),
  };
  state.searchNode.addEventListener("input", (event) => {
    state.search = String((event && event.target ? event.target.value : state.searchNode.value) || "");
    paint(state);
  });
  paint(state);
  return loadFilterOptions(fetchImpl).then((options) => {
    state.options = options;
    paint(state);
    return state;
  }).catch((err) => {
    state.error = err instanceof Error ? err.message : String(err);
    paint(state);
    return state;
  });
}

const BoardFilters = {
  mount: mountFilterPanel, normalizeFilterValue, toggleValue, removeValue, clearFilter,
  selectedCount, runMatches, filterToQuery, filterToHash, parseFilterHash, writeFilterHash,
  canonicalField, FILTER_FIELD_ALIASES, loadFilterOptions, optionsFromPayload, repaint: paint,
};
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardFilters;
} else {
  globalThis.BoardFilters = BoardFilters;
}
})();
