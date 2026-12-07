// Node test for board_i18n.js (t(), languages, persistence, fallback).
// Run: node ahawr-runner/tests/board_i18n.test.js
//
// Proves:
//   1. t() fills {name} placeholders from params and keeps unknown ones;
//   2. the fallback chain: current language, then English, then the bundled
//      table, then the key itself;
//   3. the language is read from localStorage on load and written on
//      setLanguage, and setLanguage notifies onChange listeners;
//   4. load() fetches /api/board/i18n once, takes languages and strings from
//      it, and keeps the bundled English table when the request fails;
//   5. the bundled table equals board_i18n_en.json, and the file defines only
//      BoardI18n and t globally;
//   6. every run_task_list_* key used by the task-list panel exists in the EN, RU
//      and BUNDLED_EN tables, the three key sets match, and the panel JS paints no
//      visible text between tags that bypasses L() (T030).

"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const MODULE = path.join(SRC, "board_i18n.js");
const EN_JSON = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_en.json"), "utf8"));
const RU_JSON = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_ru.json"), "utf8"));
const I18N_JS = fs.readFileSync(MODULE, "utf8");
const PANEL_JS = fs.readFileSync(path.join(SRC, "board_task_list.js"), "utf8");

function check(name, cond) {
  if (!cond) throw new Error(`${name} failed: ` + JSON.stringify(cond));
}

// The BUNDLED_EN object of board_i18n.js, parsed as key -> JSON-encoded text.
function parseBundledEn(source) {
  const block = source.match(/const BUNDLED_EN = \{([\s\S]*?)\n\};/);
  if (!block) throw new Error("BUNDLED_EN not found in board_i18n.js");
  const bundled = {};
  for (const line of block[1].split("\n")) {
    const m = line.trim().match(/^"([^"]+)":\s*(.*)$/);
    if (m) bundled[m[1]] = m[2].replace(/,\s*$/, "");
  }
  return bundled;
}

// Replaces every ${...} interpolation in a template body with a space, brace-depth
// aware so nested objects inside the expression are skipped as a whole.
function stripInterpolations(text) {
  let out = "";
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] === "$" && text[i + 1] === "{") {
      let depth = 1;
      let j = i + 2;
      while (j < text.length && depth > 0) {
        if (text[j] === "{") depth += 1;
        else if (text[j] === "}") depth -= 1;
        j += 1;
      }
      out += " ";
      i = j - 1;
    } else {
      out += text[i];
    }
  }
  return out;
}

// Visible fragments a template paints: static text between HTML tags that carries
// letters. Technical symbols ('✓', '·', '%'), separators and ids (attributes,
// interpolated run or task ids) never reach the fragment list.
// shortcut: scans template literals only; upgrade if the panel ever paints text
// built outside a template string.
function visibleFragments(js) {
  const fragments = [];
  for (const template of js.match(/`[^`]*`/g) || []) {
    for (const m of stripInterpolations(template).matchAll(/>([^<>]*)</g)) {
      const text = m[1].trim();
      if (text && /[A-Za-z]/.test(text)) fragments.push(text);
    }
  }
  return fragments;
}

function memoryStorage(initial = {}) {
  const data = new Map(Object.entries(initial));
  return {
    getItem: (k) => (data.has(k) ? data.get(k) : null),
    setItem: (k, v) => data.set(k, String(v)),
    data,
  };
}

// Loads a fresh copy of the module with the given storage and API outcome.
function loadBoard({ storage = memoryStorage(), api = null } = {}) {
  const calls = [];
  globalThis.localStorage = storage;
  globalThis.getJSON = (url) => {
    calls.push(url);
    if (api instanceof Error) return Promise.reject(api);
    return Promise.resolve(api);
  };
  delete require.cache[MODULE];
  require(MODULE);
  return { I: globalThis.BoardI18n, calls, storage };
}

const SERVER = {
  languages: [
    { code: "en", name: "English", enabled: true },
    { code: "fr", name: "Francais", enabled: true },
    { code: "de", name: "Deutsch", enabled: false },
  ],
  strings: {
    en: { "only.server": "server English", "shared": "server shared" },
    fr: { "shared": "fr shared", "greet": "bonjour {name}" },
  },
};

async function main() {
  // --- 1. parameters ---
  {
    const { I } = loadBoard();
    check("param substituted", I.t("theme", { mode: "dark" }) === "Theme: dark");
    check("two params", I.t("of", { a: 1, b: 2 }) === "1 out of 2");
    check("missing param kept", I.t("of", { a: 1 }) === "1 out of {b}");
    check("zero param", I.t("hours", { n: 0 }) === "0 h");
    check("no params", I.t("app.title") === "Missions");
    check("global t", globalThis.t("app.title") === "Missions");
  }

  // --- 2. fallback chain ---
  {
    const { I } = loadBoard({ api: SERVER });
    await I.load();
    I.setLanguage("fr");
    check("current language wins", I.t("shared") === "fr shared");
    check("param in current language", I.t("greet", { name: "Ann" }) === "bonjour Ann");
    check("falls back to English", I.t("only.server") === "server English");
    check("falls back to bundled English", I.t("app.title") === "Missions");
    check("unknown key returns the key", I.t("no.such.key") === "no.such.key");
    I.setLanguage("de");
    check("language without strings uses English", I.t("shared") === "server shared");
  }

  // --- 3. persistence ---
  {
    const { I, storage } = loadBoard();
    check("default language", I.getLanguage() === "en");
    I.setLanguage("fr");
    check("written to storage", storage.data.get("board.lang") === "fr");
    const again = loadBoard({ storage });
    check("read from storage on load", again.I.getLanguage() === "fr");
    const seen = [];
    again.I.onChange((code) => seen.push(code));
    again.I.setLanguage("de");
    check("listener notified", seen.length === 1 && seen[0] === "de");
  }

  // --- 4. load: one request, and the bundled table on failure ---
  {
    const { I, calls } = loadBoard({ api: SERVER });
    const first = I.load();
    const second = I.load();
    check("same promise", first === second);
    await first;
    await I.load();
    check("single request", calls.length === 1 && calls[0] === "/api/board/i18n");
    check("enabled languages only",
      I.languages.map((l) => l.code).join(",") === "en,fr");
  }
  {
    const { I, calls } = loadBoard({ api: new Error("HTTP 503") });
    const origWarn = console.warn;
    console.warn = () => {};
    try {
      await I.load();
    } finally {
      console.warn = origWarn;
    }
    check("failed request made once", calls.length === 1);
    check("bundled English after failure", I.t("app.title") === "Missions");
    check("languages stay English-only", I.languages.map((l) => l.code).join(",") === "en");
  }

  // --- 5. bundled table and globals ---
  {
    const { I } = loadBoard({ api: new Error("offline") });
    const origWarn = console.warn;
    console.warn = () => {};
    try {
      await I.load();
    } finally {
      console.warn = origWarn;
    }
    const keys = Object.keys(EN_JSON);
    check("bundled table matches the JSON file",
      keys.length > 0 && keys.every((k) => I.t(k) === EN_JSON[k]));
  }
  {
    check("board_i18n_ru.json has the same keys as board_i18n_en.json",
      Object.keys(RU_JSON).sort().join() === Object.keys(EN_JSON).sort().join());
  }
  {
    const before = new Set(["console", "localStorage", "getJSON"]);
    const sandbox = {
      console, localStorage: memoryStorage(), getJSON: () => Promise.reject(new Error("x")),
    };
    vm.createContext(sandbox);
    vm.runInContext(fs.readFileSync(MODULE, "utf8"), sandbox, { filename: MODULE });
    const added = Object.keys(sandbox).filter((k) => !before.has(k)).sort();
    check("only BoardI18n and t are global", added.join(",") === "BoardI18n,t");
  }

  // --- 6. run_task_list parity across all three tables, and the panel texts (T030) ---
  {
    const BUNDLED_EN = parseBundledEn(I18N_JS);
    // Keys the panel actually renders: every "run_task_list_..." inside an L() call
    // (the collapse/expand ternary passes two keys in one call), the flag key stays out.
    const panelKeys = [];
    for (const call of PANEL_JS.matchAll(/L\(([^)]*)\)/g)) {
      for (const m of call[1].matchAll(/"(run_task_list_[a-z_]+)"/g)) {
        if (!panelKeys.includes(m[1])) panelKeys.push(m[1]);
      }
    }
    check("the panel renders run_task_list keys", panelKeys.length > 0);
    const prefix = (table) => Object.keys(table).filter((k) => k.startsWith("run_task_list_")).sort().join("|");
    check("EN and RU run_task_list key sets are equal", prefix(EN_JSON) === prefix(RU_JSON));
    check("EN and BUNDLED_EN run_task_list key sets are equal", prefix(EN_JSON) === prefix(BUNDLED_EN));
    for (const key of panelKeys) {
      check(`panel key ${key} missing in EN, RU or BUNDLED_EN`,
        Boolean(EN_JSON[key] && RU_JSON[key] && RU_JSON[key].trim() &&
          BUNDLED_EN[key] === JSON.stringify(EN_JSON[key])));
    }
    // The parity checks above actually fire when a key is dropped from any table:
    // the same key test against a copy with one run_task_list key removed reports
    // the gap for each of the three tables.
    const droppedKey = panelKeys[0];
    const dropFrom = (table) => Object.fromEntries(Object.entries(table).filter(([k]) => k !== droppedKey));
    check("missing EN key is caught", panelKeys.some((k) => !(k in dropFrom(EN_JSON))));
    check("missing RU key is caught", panelKeys.some((k) => !(k in dropFrom(RU_JSON))));
    check("missing BUNDLED_EN key is caught", panelKeys.some((k) => !(k in dropFrom(BUNDLED_EN))));
    const emptyRu = Object.fromEntries(
      Object.entries(RU_JSON).map(([k, v]) => [k, k === droppedKey ? "" : v]),
    );
    check("empty RU text is caught", !panelKeys.every((k) => emptyRu[k].trim()));
  }
  {
    // The scan flags raw English between tags and ignores technical symbols.
    // The samples are template literals, the shape the panel builds its markup in.
    check("raw text between tags is flagged",
      visibleFragments('`<p class="tl-state">No tasks reported by the board</p>`').length === 1);
    check("the completed mark and separators are ignored",
      visibleFragments('`<span class="tl-mark" aria-hidden="true">✓</span><p> · 100%</p>`').length === 0);
    check("the task-list panel paints no raw user-facing text", visibleFragments(PANEL_JS).length === 0);
  }

  console.log("board_i18n.test.js: all checks passed");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
