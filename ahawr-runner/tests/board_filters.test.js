// Node test for board_filters.js (the filter sidebar panel, T019).
// Run: node ahawr-runner/tests/board_filters.test.js
//
// Proves:
//   1. values in one field match with OR, different fields with AND;
//   2. unknown values from the API render whole, never truncated;
//   3. every chip shows "Field: value" and removing one chip changes only that
//      field's values;
//   4. zero options show the empty state, a failed load the error state, and a
//      search that matches nothing the no-match state;
//   5. the filter hash round-trips (T021) as named tests (T024): encode -> decode
//      reproduces the exact state, the legacy alias "session" folds into
//      "session_id", a deep-linked run survives, malformed percent escapes are
//      tolerated, and the change guard skips re-serializing an identical hash;
//   6. the filter section of glass.css (T020) styles every class this panel
//      paints, blurs only the plate (never option or chip text), uses tokens only
//      and carries the drawer rule at the recorded 760px breakpoint.

"use strict";
const fs = require("fs");
const path = require("path");
require(path.join(__dirname, "i18n_stub.js"));
const BF = require(path.join(__dirname, "..", "src", "ahawr_runner", "board_filters.js"));
const { test } = require("node:test");
const assert = require("node:assert/strict");

function check(name, cond) {
  if (!cond) throw new Error(`${name} failed: ` + JSON.stringify(cond));
}

// --- DOM stub: appendChild/removeChild plus a click that runs the listeners ---
function node(tag) {
  return {
    tag,
    className: "",
    textContent: "",
    type: "",
    value: "",
    placeholder: "",
    title: "",
    dataset: {},
    children: [],
    handlers: {},
    appendChild(child) { this.children.push(child); return child; },
    removeChild(child) {
      const i = this.children.indexOf(child);
      if (i >= 0) this.children.splice(i, 1);
      return child;
    },
    get firstChild() { return this.children[0] || null; },
    addEventListener(event, fn) {
      if (!this.handlers[event]) this.handlers[event] = [];
      this.handlers[event].push(fn);
    },
    fire(event, payload) {
      for (const fn of this.handlers[event] || []) fn(payload || { target: this });
    },
  };
}
globalThis.document = { createElement: node };

function walk(root, out = []) {
  out.push(root);
  for (const child of root.children) walk(child, out);
  return out;
}
function byClass(root, cls) { return walk(root).filter((n) => n.className === cls); }
function optionTexts(root) { return byClass(root, "filter-option").map((n) => n.textContent); }
function fakeFetch(payload, ok, status) {
  return async () => ({ ok: ok, status: status, json: async () => payload });
}

// --- 5. hash round-trip cases as named tests (T021, named per case for T024) ---
const oddValue = "mystery-engine <weird> & 'quoted'";

test("round trip: encode, decode, reload reproduces the exact filter state", () => {
  const deepState = { status: ["done", "failed a"], provider: [oddValue], session: ["run 1"] };
  const hash = BF.filterToHash(deepState, "R #7");
  check("fields and values are percent-safe", !hash.includes(" ") && !hash.includes("<")
    && hash.includes("status=failed%20a") && hash.includes("run=R%20%237"));
  const decoded = BF.parseFilterHash(hash);
  check("filter -> hash -> reload reproduces the exact state",
    JSON.stringify(decoded.filter) === JSON.stringify({ status: ["done", "failed a"], provider: [oddValue], session_id: ["run 1"] })
    && decoded.run === "R #7");
  check("re-encoding the decoded state is byte identical", BF.filterToHash(decoded.filter, decoded.run) === hash);
});

test("legacy alias session folds into the canonical session_id only", () => {
  const hash = BF.filterToHash({ session: ["run 1"] }, "");
  check("the alias writes the canonical field only", hash.includes("session_id=run%201")
    && !hash.includes("session=run"));
  check("parallel alias and canonical params merge into one field",
    JSON.stringify(BF.parseFilterHash("#session=a&session_id=b&session=a").filter) === '{"session_id":["a","b"]}');
  check("a board-owned hash carries no filter", Object.keys(BF.parseFilterHash("#board/view/kan").filter).length === 0);
});

test("malformed percent encoding is tolerated: the bad part contributes nothing", () => {
  const bad = BF.parseFilterHash("#status=%2&run=R%ZZ");
  check("no param and no run survive a broken escape", Object.keys(bad.filter).length === 0 && bad.run === "");
});

test("deep link to a run survives the hash round trip", () => {
  const link = BF.filterToHash({ status: ["done"] }, "R #7");
  const decoded = BF.parseFilterHash(link);
  check("the run id decodes back whole", decoded.run === "R #7"
    && JSON.stringify(decoded.filter) === '{"status":["done"]}');
  check("re-encoding the run reproduces the link", BF.filterToHash(decoded.filter, decoded.run) === "#status=done#run=R%20%237");
});

test("loop guard: an unchanged state serializes the hash only once", () => {
  const stubWrites = [];
  globalThis.history = { replaceState: (title, unused, url) => stubWrites.push(url) };
  globalThis.location = { pathname: "/runs" };
  try {
    const hashState = { filter: { status: ["done"] }, lastHash: "" };
    check("the first write serializes the hash into the URL", BF.writeFilterHash(hashState, "") === true
      && stubWrites.length === 1 && stubWrites[0] === "/runs#status=done");
    check("the change guard skips an identical hash: no replaceState, no second serialization",
      BF.writeFilterHash(hashState, "") === false && stubWrites.length === 1);
    BF.toggleValue(hashState.filter, "status", "failed");
    check("a changed state writes a new hash", BF.writeFilterHash(hashState, "") === true
      && stubWrites.length === 2 && stubWrites[1] === "/runs#status=done&status=failed");
  } finally {
    delete globalThis.history;
    delete globalThis.location;
  }
});

async function main() {
  // 1. OR inside one field, AND across fields
  const orAnd = { status: ["failed", "done"], role: ["qa"] };
  check("OR within one field", BF.runMatches(orAnd, { status: "done", role: "qa" })
    && BF.runMatches(orAnd, { status: "failed", role: "qa" }));
  check("AND across fields", !BF.runMatches(orAnd, { status: "done", role: "worker" }));
  check("an empty field matches everything", BF.runMatches({ status: [] }, { status: "whatever" }));
  const toggled = {};
  BF.toggleValue(toggled, "status", "done");
  BF.toggleValue(toggled, "status", "failed");
  check("two toggles make an OR list", JSON.stringify(toggled) === '{"status":["done","failed"]}');
  BF.toggleValue(toggled, "status", "done");
  check("toggling again removes the value", JSON.stringify(toggled) === '{"status":["failed"]}');
  check("a non-string value is rejected", (() => {
    try { BF.normalizeFilterValue([3], "status"); return false; } catch (err) { return err instanceof TypeError; }
  })());

  // 2. unknown values render whole
  const weird = "mystery-engine <weird> & 'quoted'";
  const long = "x".repeat(70);
  const payload = {
    sources: ["claude-code", "hermes"],
    providers: [weird, "openai"],
    roles: ["qa"],
    statuses: ["done", "failed", long],
  };
  const container = node("div");
  const filter = {};
  const notified = [];
  const state = await BF.mount(container, filter, fakeFetch(payload, true, 200), (f) => notified.push(JSON.stringify(f)));
  check("panel title is visible", byClass(container, "filter-title")[0].textContent === "Filters");
  check("one field group per API group", byClass(container, "filter-field").length === 4);
  const offered = optionTexts(container);
  check("unknown value renders whole", offered.includes(weird));
  check("long value is not truncated", offered.includes(long));
  check("labels come from the field", byClass(container, "filter-field-label").map((n) => n.textContent).join(",")
    === "Source,Provider,Role,Status");

  // search keeps whole values and shows the no-match state
  const searchNode = byClass(container, "filter-search")[0];
  searchNode.fire("input", { target: { value: "claud" } });
  check("search narrows the options", optionTexts(container).join(",") === "claude-code");
  searchNode.fire("input", { target: { value: "zzzz" } });
  check("no-match state visible", byClass(container, "filter-empty").some((n) => n.textContent === "No options match the search."));
  searchNode.fire("input", { target: { value: "" } });
  check("clearing the search restores all options", optionTexts(container).length === 8);

  // 3. chips: selecting through the panel, chip label, removal of one field only
  const statusButtons = walk(container).filter((n) => n.className === "filter-option" && n.dataset.field === "status");
  statusButtons[0].fire("click");
  statusButtons[1].fire("click");
  walk(container).find((n) => n.className === "filter-option" && n.textContent === "openai").fire("click");
  check("selected values land in the filter state", JSON.stringify(filter) === '{"status":["done","failed"],"provider":["openai"]}');
  check("badge counts the selected values", byClass(container, "filter-count")[0].textContent === "3 selected");
  const chips = byClass(container, "filter-chip");
  check("one chip per selected value", chips.length === 3);
  check("chip names field and value", chips[0].children[0].textContent === "Status: done"
    && chips[2].children[0].textContent === "Provider: openai");
  check("onChange sees every mutation", notified.length === 3);
  byClass(container, "filter-chip-remove")[0].fire("click");
  check("a removed chip mutates only its field", JSON.stringify(filter) === '{"status":["failed"],"provider":["openai"]}');
  check("selected values stay highlighted", byClass(container, "filter-option sel").length === 2);

  // clear all
  byClass(container, "filter-clear")[0].fire("click");
  check("clear all empties the state", Object.keys(filter).length === 0);
  check("no chips left after clear all", byClass(container, "filter-chip").length === 0);
  check("clear-all disappears when nothing is selected", byClass(container, "filter-clear").length === 0);
  check("no inline handlers or styles", walk(container).every((n) => !("onclick" in n) && !("style" in n)));

  // 4. empty and error states
  const emptyContainer = node("div");
  await BF.mount(emptyContainer, {}, fakeFetch({ sources: [], providers: [], roles: [], statuses: [] }, true, 200));
  check("zero options show the empty state", byClass(emptyContainer, "filter-empty").some((n) =>
    n.textContent === "No filter options: no runs recorded yet."));
  check("empty panel renders no field groups", byClass(emptyContainer, "filter-field").length === 0);

  const failedContainer = node("div");
  await BF.mount(failedContainer, {}, fakeFetch({ status: "failed", error: { message: "store unavailable" } }, false, 503));
  check("failed load shows the error state", byClass(failedContainer, "filter-error").some((n) =>
    n.textContent === "Could not load filter options: store unavailable"));
  const statusOnly = await BF.loadFilterOptions(fakeFetch({}, false, 500))
    .then(() => "no error") .catch((err) => err.message);
  check("a bodyless failure falls back to the HTTP status", statusOnly === "HTTP 500");

  // an unknown group is kept under its own name
  check("unknown API group renders too", JSON.stringify(BF.optionsFromPayload({ models: ["gpt-4o"] })) === '{"models":["gpt-4o"]}');
  check("query repeats one param per value", BF.filterToQuery({ status: ["done", "failed a"], role: ["qa"] })
    === "status=done&status=failed%20a&role=qa");
  check("mount hands back the panel state", state.options && Object.keys(state.options).length === 4
    && state.filter === filter);

  // 5. the hash cases (T021) live as the named tests at the top of this file:
  //    round-trip, alias, malformed escape, deep-linked run, change guard.

  // 6. the filter section of glass.css (T020) matches what this panel paints.
  const glassCss = fs.readFileSync(path.join(__dirname, "..", "src", "ahawr_runner", "glass.css"), "utf8");
  const filtersSrc = fs.readFileSync(path.join(__dirname, "..", "src", "ahawr_runner", "board_filters.js"), "utf8");
  const sectionMark = "/* 8. Filter panel components";
  const panelCss = glassCss.slice(glassCss.indexOf(sectionMark));
  check("glass.css carries the filter section", panelCss.length > 0 && panelCss !== glassCss);
  const painted = new Set((filtersSrc.match(/className: "([^"]+)"/g) || []).map((m) => m.slice(12, -1)));
  check("every painted class has a rule", [...painted].every(
    (cls) => panelCss.includes("." + cls.split(" ")[0])));
  check("the panel container is styled", panelCss.includes(".filter-panel"));
  check("no colour literal in the filter section", !(/#[0-9a-fA-F]{3,8}\b|rgba?\(/).test(panelCss));
  const sizeFree = panelCss.replace(/\/\*[\s\S]*?\*\//g, "").replace(/@media \(max-width: \d+px\)/g, "");
  check("no size literal, every value is a token", !/\d+px/.test(sizeFree));
  // blur: only the plate carries a blur, every child that carries text sets blur none
  const blurRules = panelCss.match(/[^{}]*\{[^{}]*backdrop-filter:[^{}]*\}/g) || [];
  check("blur rules are the plate and its blur-none children", blurRules.length === 3
    && blurRules.every((rule) => /\.filter-panel/.test(rule) || /blur-none/.test(rule)));
  check("chips and options never blur", !/\.filter-(chip|option|search|count)[^{}]*\{[^{}]*blur-(sm|md|lg)/.test(panelCss));
  check("hover, focus and disabled states exist", panelCss.includes(":hover")
    && panelCss.includes(":focus-visible") && panelCss.includes(":disabled"));
  check("tints use the glass state tokens", ["--glass-success-bg", "--glass-selected-bg",
    "--glass-error-bg", "--glass-disabled-bg"].every((token) => panelCss.includes(token)));
  check("the panel blurs at the recorded breakpoints", panelCss.includes("@media (max-width: 1100px)")
    && panelCss.includes("@media (max-width: 760px)"));
  const drawer = panelCss.slice(panelCss.indexOf("@media (max-width: 760px)"));
  check("the drawer is a fixed overlay sheet", drawer.includes("position: fixed")
    && drawer.includes("var(--glass-z-overlay)") && drawer.includes("var(--glass-surface-overlay)"));
  check("the drawer keeps touch sizes", drawer.includes("var(--glass-touch-min)")
    && drawer.includes("var(--glass-touch-gap)"));

  // 7. the dashboard sidebar plate mounted in dashboard.html (T022): the container the
  // panel paints into sits in the sidebar region, carries the ids and classes paint()
  // emits, labels its parts through filter.* i18n keys, and has no inline handler or style.
  const dashHtml = fs.readFileSync(
    path.join(__dirname, "..", "src", "ahawr_runner", "dashboard.html"), "utf8");
  const plateStart = dashHtml.indexOf('<aside id="filterpanel"');
  const plateEnd = dashHtml.indexOf("</aside>", plateStart);
  const plate = plateStart >= 0 ? dashHtml.slice(plateStart, plateEnd) : "";
  check("the plate is mounted inside the sidebar, before the run list",
    plateStart >= 0 && dashHtml.indexOf('<aside id="side">') < plateStart
    && plateEnd < dashHtml.indexOf('<nav id="list">'));
  const plateClasses = ["filter-panel", "filter-head", "filter-title", "filter-search",
    "filter-hint", "filter-chips", "filter-fields", "filter-clear"];
  check("the plate carries every class paint emits",
    plateClasses.every((cls) => plate.includes(`class="${cls}"`)));
  check("the plate carries stable ids for the head, search, chips, fields and clear",
    ["filtertitle", "filtersearch", "filterchips", "filterfields", "filterclear"]
      .every((id) => plate.includes(`id="${id}"`)));
  check("the plate labels are i18n keys, not literal text",
    /\bdata-i18n="filter\.title"/.test(plate)
    && /\bdata-i18n-placeholder="filter\.search"/.test(plate)
    && !/<h2[^>]*>[^<]+<\/h2>/.test(plate)
    && !/<p class="filter-hint"[^>]*>[^<]+<\/p>/.test(plate));
  check("the plate has no inline handler, style or script",
    !/onclick|style=|<script|<style/.test(plate));
}

main().then(() => {
  console.log("board_filters: all checks passed");
}).catch((err) => {
  console.error(err.message);
  process.exitCode = 1;
});

test("the element helper copies dataset entries, a real element has no dataset setter", () => {
  const source = fs.readFileSync(
    path.join(__dirname, "..", "src", "ahawr_runner", "board_filters.js"), "utf8");
  assert.match(source, /key === "dataset" && node\.dataset\) Object\.assign\(node\.dataset, value\)/);
  assert.doesNotMatch(source, /Object\.assign\(node, props\)/);
});
