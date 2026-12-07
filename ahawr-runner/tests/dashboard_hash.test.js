// Node test for the runs page hash parser (dashboard.html: parseRunsHash).
// Run: node --test ahawr-runner/tests/dashboard_hash.test.js
// Against the pre-change copy of the filter regression staged by T006:
//   AHAWR_TEST_HTML=/d/n8n/reports/ahawr-dashboard-filter-regression-v1-prechange/ahawr-runner/src/ahawr_runner/dashboard.html \
//   node --test ahawr-runner/tests/dashboard_hash.test.js
//
// Proves:
//   1. "#mission=<id>" is a run filter (sent as ?mission=<id>) and removing
//      its tag drops it from the hash;
//   2. "from=board/..." is the back target, never a run filter, and is
//      accepted only for board paths;
//   3. a "#board..." hash and garbage yield no filter and no back target;
//   4. without the mission parameter the parsed filter is unchanged;
//   5. normalizeFilterValue is the single coercion of a filter value: legacy string,
//      multi-value array and empty state all normalize to the array of non-empty
//      strings, and an unexpected type raises instead of turning into "[object Object]";
//      toggleValue normalizes the field it merges into and never repeats a value;
//      6. renderTags, onValueClick, the tag row and the clear-all path mutate the filter
//      only through the normalizer helpers (no raw split on a possibly non-string state);
//      7. FILTER_FIELD_ALIASES is the one documented mapping: the legacy "session" name
//      lands in the canonical "session_id" field at parse time, never as a second field;
//      8. parse -> serialize -> parse round-trips a filter whose values carry "/", "+",
//      space, ":" and unicode without loss, and the "#run=<id>" deep link survives it;
//      9. the hashchange handlers compare before writing the hash, and fromHash is an
//      idempotent parse, so a re-render cannot rewrite the hash in a loop;
//      10. every filter shape (empty state, one string, a multi-value array, null, undefined,
//      an unexpected object) reaches renderTags through normalizeFilterValue: no chip for an
//      empty state, one chip per value, an explicit TypeError with the reason for a type that
//      is not a string. The same checks run against the pre-change copy (see the run line
//      above) and fail there with the "sf.split is not a function" crash.
//   11. click-path checks, run through the real handlers with stub boxes: two clicks of one
//      value keep exactly one entry for the clicked field and one param in the URL, one tag
//      "✕" removes only that value and leaves the other values and fields in place, and
//      "clear all" empties every field (the session field included) and writes no params;
//   12. runMatches over fixture Run records: values of one field (the session) match with OR,
//      fields match with AND (role+provider, session+source+role+provider+cwd), and the legacy
//      "session=" hash matches through the canonical "session_id" field in the same run;
//   13. the per-character byte-equality round trip: each special character (space, "/", "+",
//      ":", unicode) parses back from the written hash byte for byte, compared field by field;
//   14. the legacy string field and the multi-value array field move in both directions (a
//      string into the array state, an array into the URL and back) without any helper throwing;
//   15. the reported scenario (source=claude-code, role=worker, provider=strata, cwd=/d/n8n,
//      "#run=" with a literal fake run id) paints the tags through the initial render and
//      through onValueClick without a TypeError: against the pre-change copy this check fails
//      with the quoted "sf.split is not a function" crash of renderTags;
//   16. the hash the shell writes reloads to the same filter, grouping mode and chips
//      (writeUrl -> parseRunsHash -> renderTagRow, and the same hash written again);
//   17. the load path rehydrates the filter, the grouping and the back target from the hash,
//      and the forward handler names its loop guard (HASH_FORWARD_GUARD_LIMIT) with a
//      re-entry flag and a bounded attempt counter.

"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { test } = require("node:test");

// the dashboard copy under test: the live dashboard, or the pre-change copy of the filter
// regression when AHAWR_TEST_HTML names it (the run line in the header).
const HTML = process.env.AHAWR_TEST_HTML || path.join(__dirname, "..", "src", "ahawr_runner", "dashboard.html");
const text = fs.readFileSync(HTML, "utf8");
const START = "// === pure filter functions (no DOM) ===";
const END = "// === end pure filter functions ===";
const TAG_ROW_START = "function renderTags()";
const TAG_ROW_END = '$("#tags").addEventListener';
const VALUE_CLICK_START = "function onValueClick";
const VALUE_CLICK_END = "// the URL holds the filter";
const WRITE_URL_START = "function writeUrl";
const WRITE_URL_END = "// the source state as the client's own mark";
const TAG_HANDLER_END = "// ---------------------------------------------------------------- selection + polling";
if (text.indexOf(START) < 0 || text.indexOf(END) < 0
  || text.indexOf(TAG_ROW_START) < 0 || text.indexOf(TAG_ROW_END) < 0
  || text.indexOf(VALUE_CLICK_START) < 0 || text.indexOf(VALUE_CLICK_END) < 0
  || text.indexOf(WRITE_URL_START) < 0 || text.indexOf(WRITE_URL_END) < 0
  || text.indexOf(TAG_HANDLER_END) < 0) {
  throw new Error("the tested dashboard copy has no pure filter block, tag row or click path");
}
const block = text.slice(text.indexOf(START), text.indexOf(END));
if (block.includes("String(sf")) {
  throw new Error("String(sf) is back: the filter values must go through normalizeFilterValue");
}
// the pre-change copy has no normalizeFilterValue: null keeps the file loadable there so the
// shape tests below fail on that copy with its own crash.
const { parseRunsHash, filterToQuery, removeValue, normalizeFilterValue, toggleValue, runMatches,
  normalizeGroup, groupRunsByMission } =
  new Function(
    block + "\nreturn { parseRunsHash, filterToQuery, removeValue, toggleValue, runMatches," +
    " normalizeFilterValue: typeof normalizeFilterValue === \"function\" ? normalizeFilterValue : null," +
    " normalizeGroup: typeof normalizeGroup === \"function\" ? normalizeGroup : null," +
    " groupRunsByMission: typeof groupRunsByMission === \"function\" ? groupRunsByMission : null };"
  )();

// renderTags is browser code: the harness hands it the pure helpers plus stubs of the boxes it
// paints and of L/esc/setHTML/BACK (dashboard.html:759, 637, 674, 710), so every filter shape
// reaches the real tag row in node, without a DOM, a database or a request.
function renderTagRow(filter) {
  const tagsBox = { innerHTML: "", hidden: false };
  const hintBox = { hidden: false };
  const renderTags = new Function("L", "esc", "setHTML", "BACK", "S", "$", "fieldLabel",
    block + "\n" + text.slice(text.indexOf(TAG_ROW_START), text.indexOf(TAG_ROW_END)) + "\nreturn renderTags;"
  )(
    (key, fallback) => fallback,
    (value) => String(value ?? "")
      .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
      .replaceAll("\"", "&quot;").replaceAll("'", "&#39;"),
    (element, markup) => { element.innerHTML = markup; },
    "",
    { filter },
    (selector) => (selector === "#tags" ? tagsBox : selector === "#taghint" ? hintBox : null),
    (field) => field,
  );
  renderTags();
  return { markup: tagsBox.innerHTML, hidden: tagsBox.hidden, hintHidden: hintBox.hidden };
}

// the (field, value) pairs the tag markup carries: one chip per pair
const chipPairs = (markup) => [...markup.matchAll(/data-field="([^"]*)" data-value="([^"]*)"/g)]
  .map((match) => [match[1], match[2]]);

// the number the active-count chip prints, null when no such chip is painted
const countChip = (markup) => {
  const match = markup.match(/class="tag selcount"[^>]*>([^<]*)</);
  const digits = match ? match[1].match(/\d+/) : null;
  return digits ? Number(digits[0]) : null;
};

// the click path, taken verbatim from the tested copy: renderTags, onValueClick, the "#tags"
// handler and writeUrl, with stub boxes and stub reloads (dashboard.html:906, 697, 925, 711),
// so a click is exercised as the browser runs it, in node, without a DOM or a request
function clickHarness(filter, group = "recent") {
  const tagsBox = { innerHTML: "", hidden: false, listeners: [] };
  tagsBox.addEventListener = (_name, listener) => tagsBox.listeners.push(listener);
  const hintBox = { hidden: false };
  const locationStub = { hash: "" };
  const written = { hash: "" };
  const api = new Function(
    "L", "esc", "setHTML", "BACK", "S", "$", "fieldLabel", "location", "history", "loadRuns", "doSearch",
    block + "\n"
    + text.slice(text.indexOf(TAG_ROW_START), text.indexOf(TAG_ROW_END)) + "\n"
    + text.slice(text.indexOf(VALUE_CLICK_START), text.indexOf(VALUE_CLICK_END)) + "\n"
    + text.slice(text.indexOf(WRITE_URL_START), text.indexOf(WRITE_URL_END)) + "\n"
    + text.slice(text.indexOf(TAG_ROW_END), text.indexOf(TAG_HANDLER_END)) + "\n"
    + "return { paint: renderTags, clickValue: onValueClick, write: writeUrl };"
  )(
    (key, fallback) => fallback,
    (value) => String(value ?? "")
      .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
      .replaceAll("\"", "&quot;").replaceAll("'", "&#39;"),
    (element, markup) => { element.innerHTML = markup; },
    "",
    { filter, group },
    (selector) => (selector === "#tags" ? tagsBox : selector === "#taghint" ? hintBox : null),
    (field) => field,
    locationStub,
    { replaceState: (_title, _url, hash) => { locationStub.hash = hash; written.hash = hash; } },
    () => {},
    () => {},
  );
  // the listener the extracted `$("#tags").addEventListener("click", ...)` registered on the stub
  api.clickTag = tagsBox.listeners[0];
  return { api, tags: tagsBox, written };
}

// the events the delegated handlers receive: a clicked value, the "✕" of one chip, "clear all"
const valueEvent = (field, value) => ({
  target: { closest: (selector) => (selector === "[data-field]" ? { dataset: { field, value } } : null) },
  stopPropagation: () => {},
});
const chipEvent = (field, value) => ({
  target: { closest: (selector) => (selector === ".tag .x" ? { dataset: { field, value } } : null) },
  stopPropagation: () => {},
});
const clearAllEvent = () => ({
  target: { closest: (selector) => (selector === ".tag.all" ? {} : null) },
  stopPropagation: () => {},
});

function check(name, fn) {
  test(name, fn);
}

check("mission parameter becomes a run filter", () => {
  const r = parseRunsHash("#mission=m1");
  assert.deepStrictEqual(r.filter, { mission: ["m1"] });
  assert.strictEqual(filterToQuery(r.filter), "mission=m1");
});

check("removing the mission tag drops it from the hash query", () => {
  const r = parseRunsHash("#mission=m1&status=completed");
  removeValue(r.filter, "mission", "m1");
  assert.strictEqual(filterToQuery(r.filter), "status=completed");
  removeValue(r.filter, "status", "completed");
  assert.strictEqual(filterToQuery(r.filter), "");
});

check("from=board is the back target and not a filter", () => {
  const r = parseRunsHash("#mission=m1&from=board%2Fm1");
  assert.deepStrictEqual(r.filter, { mission: ["m1"] });
  assert.strictEqual(r.from, "board/m1");
});

check("a board view back target keeps its query", () => {
  const r = parseRunsHash("#mission=m1&from=" + encodeURIComponent("board/view/kan?project=x"));
  assert.strictEqual(r.from, "board/view/kan?project=x");
  assert.deepStrictEqual(r.filter, { mission: ["m1"] });
});

check("a back target that is not a board path is ignored", () => {
  assert.strictEqual(parseRunsHash("#mission=m1&from=http%3A%2F%2Fevil").from, "");
  assert.strictEqual(parseRunsHash("#from=boardx").from, "");
});

check("the run part of the hash is not part of the filter", () => {
  const r = parseRunsHash("#mission=m1&from=board%2Fm1#run=R1");
  assert.deepStrictEqual(r.filter, { mission: ["m1"] });
  assert.strictEqual(r.from, "board/m1");
  assert.strictEqual(r.run, "R1");
});

check("a board hash and garbage give no filter", () => {
  assert.deepStrictEqual(parseRunsHash("#board/m1"), { filter: {}, from: "", run: "", group: "recent" });
  assert.deepStrictEqual(parseRunsHash(""), { filter: {}, from: "", run: "", group: "recent" });
  assert.deepStrictEqual(parseRunsHash(undefined), { filter: {}, from: "", run: "", group: "recent" });
  assert.deepStrictEqual(parseRunsHash("#garbage&=&x"), { filter: {}, from: "", run: "", group: "recent" });
});

check("the one alias mapping: legacy session lands in the canonical session_id field", () => {
  const r = parseRunsHash("#session=hermes:w1");
  assert.deepStrictEqual(r.filter, { session_id: ["hermes:w1"] });
  assert.strictEqual(filterToQuery(r.filter), "session_id=hermes%3Aw1");
  // both spellings merge into the same field; no second parallel "session" key is ever built
  assert.deepStrictEqual(parseRunsHash("#session=w1&session_id=w2").filter, { session_id: ["w1", "w2"] });
  assert.ok(!("session" in parseRunsHash("#session=w1").filter));
});

check("removing one session tag keeps the other session values and the other fields", () => {
  const kept = removeValue({ session_id: ["hermes:w1", "hermes:w2"], role: ["worker"] }, "session_id", "hermes:w1");
  assert.deepStrictEqual(kept, { session_id: ["hermes:w2"], role: ["worker"] });
  assert.deepStrictEqual(removeValue(kept, "session_id", "hermes:w2"), { role: ["worker"] });
});

check("without mission the filter is unchanged", () => {
  const r = parseRunsHash("#role=worker&role=reviewer&status=completed");
  assert.deepStrictEqual(r.filter, { role: ["worker", "reviewer"], status: ["completed"] });
  assert.strictEqual(r.from, "");
});

check("normalizeFilterValue takes the legacy string and the multi-value array", () => {
  assert.deepStrictEqual(normalizeFilterValue("worker", "role"), ["worker"]);
  assert.deepStrictEqual(normalizeFilterValue(["worker", "", " reviewer "], "role"), ["worker", "reviewer"]);
  assert.deepStrictEqual(normalizeFilterValue(["hermes:w1", "hermes:w2"], "session_id"), ["hermes:w1", "hermes:w2"]);
});

check("normalizeFilterValue normalizes the empty state to no values", () => {
  for (const empty of ["", "   ", null, undefined, [], ["", " "]]) {
    assert.deepStrictEqual(normalizeFilterValue(empty, "role"), []);
  }
});

check("normalizeFilterValue rejects an unexpected type with a reason", () => {
  for (const bad of [{ role: "worker" }, 42, true, { toString: () => "x" }]) {
    assert.throws(() => normalizeFilterValue(bad, "role"), /unexpected value type/);
  }
  assert.throws(() => normalizeFilterValue([{ a: 1 }], "role"), /unexpected value type object/);
  // no "[object Object]" ever reaches the URL or the tag markup
  assert.ok(!filterToQuery({ role: ["worker"] }).includes("[object"));
});

check("the empty filter state paints no chip and normalizes to no values", () => {
  for (const filter of [{}, { session: "", role: "" }, { session: [], role: [] }, { session: ["", " "] }]) {
    const row = renderTagRow(filter);
    assert.strictEqual(chipPairs(row.markup).length, 0, "an empty filter paints a chip: " + row.markup);
    assert.ok(row.hidden && row.hintHidden, "the empty tag row is not hidden: " + row.markup);
  }
  for (const value of ["", "   ", null, undefined, [], ["", " "]]) {
    assert.deepStrictEqual(normalizeFilterValue(value, "role"), [], "empty shape " + JSON.stringify(value));
  }
});

check("one string value paints one chip per field, not one chip per character", () => {
  const row = renderTagRow({ session: "hermes:w1", role: "worker" });
  assert.deepStrictEqual(chipPairs(row.markup), [["session", "hermes:w1"], ["role", "worker"]]);
  assert.ok(!row.markup.includes("[object"), "a non-string value reaches the tag markup: " + row.markup);
  assert.deepStrictEqual(normalizeFilterValue("worker", "role"), ["worker"]);
});

check("a multi-value array paints one chip per value in the stored order", () => {
  const row = renderTagRow({ session: ["hermes:w1", "hermes:w2"], role: ["worker", "reviewer"] });
  assert.deepStrictEqual(chipPairs(row.markup), [
    ["session", "hermes:w1"], ["session", "hermes:w2"], ["role", "worker"], ["role", "reviewer"],
  ]);
  assert.ok(row.markup.includes("clear all"), "the clear-all control is missing while chips exist");
  assert.ok(!row.hidden && !row.hintHidden, "a tag row with chips is hidden: " + row.markup);
  assert.deepStrictEqual(normalizeFilterValue(["hermes:w1", "hermes:w2"], "session_id"), ["hermes:w1", "hermes:w2"]);
});

check("null filter values paint no chip and normalize to no values", () => {
  const row = renderTagRow({ session: null, role: null });
  assert.strictEqual(chipPairs(row.markup).length, 0, "null paints a chip: " + row.markup);
  assert.ok(row.hidden && row.hintHidden, "the null tag row is not hidden");
  assert.deepStrictEqual(normalizeFilterValue(null, "role"), []);
});

check("undefined filter values paint no chip and normalize to no values", () => {
  const row = renderTagRow({ session: undefined, role: undefined });
  assert.strictEqual(chipPairs(row.markup).length, 0, "undefined paints a chip: " + row.markup);
  assert.ok(row.hidden && row.hintHidden, "the undefined tag row is not hidden");
  assert.deepStrictEqual(normalizeFilterValue(undefined, "role"), []);
});

check("an unexpected object raises with the field and the type, never [object Object]", () => {
  for (const field of ["session", "role"]) {
    assert.throws(() => renderTagRow({ [field]: { nested: "value" } }),
      new RegExp(`filter ${field}: unexpected value type object, expected string or array of strings`),
      "an object value is painted as a chip instead of raising");
  }
  assert.ok(!renderTagRow({ session: ["hermes:w1"], role: ["worker"] }).markup.includes("[object"),
    "[object Object] reaches the tag markup");
  assert.throws(() => normalizeFilterValue({ nested: "value" }, "role"),
    /filter role: unexpected value type object/);
});

check("the helpers use the normalized shape, so a legacy string field works", () => {
  assert.strictEqual(filterToQuery({ role: "worker" }), "role=worker");
  assert.deepStrictEqual(removeValue({ role: ["worker", "qa"] }, "role", ["qa"]), { role: ["worker"] });
  assert.deepStrictEqual(removeValue({ role: ["worker"] }, "role", "worker"), {});
  assert.deepStrictEqual(toggleValue({}, "role", "worker"), { role: ["worker"] });
  assert.deepStrictEqual(toggleValue({ role: ["worker"] }, "role", "worker"), {});
  assert.ok(runMatches({ session_id: "hermes:w1" }, { session_id: "hermes:w1" }));
  assert.ok(!runMatches({ session_id: ["hermes:w1", "hermes:w2"] }, { session_id: "other" }));
  assert.ok(runMatches({ session_id: ["hermes:w1", "hermes:w2"] }, { session_id: "hermes:w2" }));
});

check("toggleValue merges into a legacy string field without repeating a value", () => {
  assert.deepStrictEqual(toggleValue({ role: "worker" }, "role", "reviewer"), { role: ["worker", "reviewer"] });
  assert.deepStrictEqual(toggleValue({ role: ["worker"] }, "role", ["worker", "worker"]), {});
  // removing one value of a field keeps the other values and the other fields
  assert.deepStrictEqual(toggleValue({ role: ["worker", "qa"], status: ["done"] }, "role", "worker"),
    { role: ["qa"], status: ["done"] });
});

check("the filter round-trips through the hash with / + space : and unicode", () => {
  const filter = { source: ["claude-code"], role: ["worker"], provider: ["strata"], cwd: ["/d/n8n"], session_id: ["hermes:agent x/y+z ☃"] };
  const q = filterToQuery(filter);
  // every value in the query is percent-encoded, so nothing raw reaches the "&" and "=" splitting
  for (const part of q.split("&")) {
    const value = part.slice(part.indexOf("=") + 1);
    assert.ok(!/[ /:+]/.test(value), "raw special character reaches the split: " + part);
  }
  const again = parseRunsHash("#" + q + "#run=" + encodeURIComponent("run 1/x+y ☃"));
  assert.deepStrictEqual(again.filter, filter);
  assert.strictEqual(again.run, "run 1/x+y ☃");
});

check("the deep link source/role/provider/cwd/run keeps its tags and its run id", () => {
  const h = "#source=claude-code&role=worker&provider=strata&cwd=" + encodeURIComponent("/d/n8n") + "#run=" + encodeURIComponent("run-abc");
  const r = parseRunsHash(h);
  assert.deepStrictEqual(r.filter, { source: ["claude-code"], role: ["worker"], provider: ["strata"], cwd: ["/d/n8n"] });
  assert.strictEqual(r.run, "run-abc");
  assert.strictEqual(filterToQuery(r.filter), "source=claude-code&role=worker&provider=strata&cwd=%2Fd%2Fn8n");
  // the same hash written again parses to the same state
  assert.deepStrictEqual(parseRunsHash("#" + filterToQuery(r.filter) + "#run=run-abc").filter, r.filter);
});

check("the older run=<id> spelling in the query chain is the deep link, not a filter field", () => {
  const r = parseRunsHash("#role=worker&run=R2");
  assert.deepStrictEqual(r.filter, { role: ["worker"] });
  assert.strictEqual(r.run, "R2");
});

check("hand-typed values normalize at parse time, so the round-trip is stable", () => {
  const r = parseRunsHash("#role= worker &role=worker&session= hermes:w1 ");
  assert.deepStrictEqual(r.filter, { role: ["worker"], session_id: ["hermes:w1"] });
  const q = filterToQuery(r.filter);
  assert.strictEqual(q, "role=worker&session_id=hermes%3Aw1");
  assert.deepStrictEqual(parseRunsHash("#" + q).filter, r.filter);
});

// fake Run records in the shape the dashboard hands to runMatches: only the fields the
// filter reads. No database, no request, no real Worker or Reviewer run.
const FAKE_RUNS = [
  { run_id: "run-w1", session_id: "sess-a", source: "claude-code", role: "worker", provider: "strata", cwd: "/d/n8n" },
  { run_id: "run-r1", session_id: "sess-b", source: "claude-code", role: "reviewer", provider: "strata", cwd: "/d/n8n" },
  { run_id: "run-w2", session_id: "sess-a", source: "claude-code", role: "worker", provider: "other", cwd: "/d/n8n" },
  { run_id: "run-h1", session_id: "hermes:w1", source: "hermes", role: "worker", provider: "hermes", cwd: "" },
  { run_id: "run-q1", session_id: "sess-c", source: "claude-code", role: "qa_agent", provider: "strata", cwd: "/d/n8n" },
];
const applyFilter = (filter) => FAKE_RUNS.filter((run) => runMatches(filter, run)).map((run) => run.run_id);

check("OR within one field: one session, then two sessions matching either", () => {
  assert.deepStrictEqual(applyFilter({ session_id: ["sess-a"] }), ["run-w1", "run-w2"]);
  const either = applyFilter({ session_id: ["sess-a", "sess-b"] });
  assert.deepStrictEqual(either, ["run-w1", "run-r1", "run-w2"]);
  // the runs whose session matches neither of the two values are gone
  assert.ok(!either.includes("run-h1") && !either.includes("run-q1"), "a run matching neither session survives");
});

check("AND across fields: role=worker and provider=strata keeps only runs matching both", () => {
  assert.deepStrictEqual(applyFilter({ role: ["worker"], provider: ["strata"] }), ["run-w1"]);
  // each field alone is wider: OR inside the field, AND only when both fields carry values
  assert.deepStrictEqual(applyFilter({ role: ["worker"] }), ["run-w1", "run-w2", "run-h1"]);
  assert.deepStrictEqual(applyFilter({ provider: ["strata"] }), ["run-w1", "run-r1", "run-q1"]);
});

check("session with source, role, provider and cwd combines with AND", () => {
  assert.deepStrictEqual(
    applyFilter({
      session_id: ["sess-a", "sess-b"],
      source: ["claude-code"],
      role: ["worker", "reviewer"],
      provider: ["strata"],
      cwd: ["/d/n8n"],
    }),
    ["run-w1", "run-r1"], // run-w2 fails on provider, run-q1 on session, run-h1 on source
  );
  assert.deepStrictEqual(
    applyFilter({ session_id: ["hermes:w1"], source: ["hermes"], provider: ["hermes"], cwd: [""] }),
    ["run-h1"],
  );
});

check("the legacy session= name resolves to the canonical session_id before matching", () => {
  const parsed = parseRunsHash("#session=sess-a&session=sess-b&role=worker");
  assert.ok(!Object.hasOwn(parsed.filter, "session"), "the legacy field name survives as a second filter field");
  assert.deepStrictEqual(parsed.filter.session_id, ["sess-a", "sess-b"]);
  assert.deepStrictEqual(applyFilter(parsed.filter), ["run-w1", "run-w2"]);
  assert.ok(!filterToQuery(parsed.filter).includes("session="), "the query still sends the legacy name");
});

check("the hashchange handlers compare before writing the hash", () => {
  const writeBody = text.slice(text.indexOf("function writeUrl"), text.indexOf("// the source state as the client's own mark"));
  assert.ok(writeBody.includes("if (newHash === location.hash) return;"), "writeUrl compares before writing");
  const forward = text.slice(text.indexOf('window.addEventListener("hashchange", () => {'), text.indexOf("function fromHash"));
  assert.ok(forward.includes("view.location.hash !== location.hash"), "the frame forward compares before writing");
  const fromBody = text.slice(text.indexOf("function fromHash"), text.indexOf('window.addEventListener("hashchange", fromHash)'));
  assert.ok(fromBody.includes("if (!r.run || r.run === S.sel) return;"), "fromHash skips the run it already holds");
});

check("the tag call sites render and mutate through the normalizer, not a raw split", () => {
  const tagBody = text.slice(text.indexOf("function renderTags()"), text.indexOf('$("#tags").addEventListener'));
  assert.ok(!/sf\.split/.test(tagBody), "renderTags must not read the session state with a raw split");
  assert.ok(tagBody.includes("normalizeFilterValue(values, field)"), "renderTags chips come from one loop over the fields");
  assert.ok(!tagBody.includes('if (field === "session")'), "no special-case session chip: session_id is an ordinary field");
  assert.ok(tagBody.includes("fieldLabel(field)"), "the tag label of every field goes through L()");
  assert.ok(tagBody.includes("esc(shown)") && tagBody.includes('href="#${esc(BACK)}"'), "no raw value reaches the tag markup: esc() is the only interpolation");
  assert.ok(tagBody.includes('field === "session_id"'), "the session tag keeps its short display form");
  const handler = text.slice(text.indexOf('$("#tags").addEventListener'), text.indexOf("// ---------------------------------------------------------------- selection + polling"));
  assert.ok(handler.includes("removeValue(S.filter, x.dataset.field, x.dataset.value"), "tag removal goes through removeValue");
  assert.ok(handler.includes("clearFilter(S.filter"), "clear all goes through clearFilter");
  const clickHandler = text.slice(text.indexOf("function onValueClick"), text.indexOf("function writeUrl"));
  assert.ok(clickHandler.includes("toggleValue(S.filter, el.dataset.field, el.dataset.value"), "onValueClick toggles on S.filter");
});

check("two clicks of one value keep one entry in the field and one param in the URL", () => {
  // the two clicks start from the state the earlier clicks wrote: the value twice in the hash
  const filter = parseRunsHash("#role=worker&role=worker").filter;
  const row = clickHarness(filter);
  row.api.paint();
  row.api.clickValue(valueEvent("role", "worker"));
  row.api.clickValue(valueEvent("role", "worker"));
  assert.strictEqual((filter.role || []).length, 1,
    "two clicks of role=worker left " + JSON.stringify(filter.role) + " in the clicked field");
  const clickedChips = chipPairs(row.tags.innerHTML)
    .filter(([field, value]) => field === "role" && value === "worker");
  assert.strictEqual(clickedChips.length, 1,
    "the tag row paints " + clickedChips.length + " chips for the clicked value: " + row.tags.innerHTML);
  const urlParams = (row.written.hash.match(/role=worker/g) || []).length;
  assert.strictEqual(urlParams, 1, "the URL holds " + JSON.stringify(row.written.hash) + " after two clicks");
  assert.deepStrictEqual(parseRunsHash(row.written.hash).filter, { role: ["worker"] },
    "the written hash does not parse back to the one-entry state");
});

check("one tag removal keeps the other values of the field and the other fields", () => {
  const filter = parseRunsHash(
    "#session=hermes:w1&session=hermes:w2&provider=strata&provider=local&role=worker&status=completed"
  ).filter;
  const row = clickHarness(filter);
  row.api.paint();
  assert.ok(chipPairs(row.tags.innerHTML).length >= 6,
    "the chips to click are not painted: " + row.tags.innerHTML);
  row.api.clickTag(chipEvent("session_id", "hermes:w1"));
  assert.deepStrictEqual(filter, {
    session_id: ["hermes:w2"], provider: ["strata", "local"], role: ["worker"], status: ["completed"],
  }, "removing one session tag dropped more than that one value");
  row.api.clickTag(chipEvent("provider", "local"));
  assert.deepStrictEqual(filter, {
    session_id: ["hermes:w2"], provider: ["strata"], role: ["worker"], status: ["completed"],
  }, "removing one provider tag dropped the session values or another field");
  assert.ok(filterToQuery(filter).includes("session_id=hermes%3Aw2"),
    "the surviving session value is missing from the URL: " + filterToQuery(filter));
});

check("clear all empties every field including the session field and writes no URL params", () => {
  const filter = parseRunsHash(
    "#session=hermes:w1&session=hermes:w2&provider=strata&role=worker&cwd=" + encodeURIComponent("/d/n8n")
  ).filter;
  const row = clickHarness(filter);
  row.api.paint();
  assert.ok(row.tags.innerHTML.includes("clear all"), "no clear-all control while chips exist: " + row.tags.innerHTML);
  row.api.clickTag(clearAllEvent());
  assert.deepStrictEqual(filter, {}, "clear all left fields behind: " + JSON.stringify(filter));
  assert.ok(!("session_id" in filter) && !("session" in filter),
    "the session field survived clear all: " + JSON.stringify(filter));
  assert.strictEqual(filterToQuery(filter), "", "the emptied filter still serializes: " + filterToQuery(filter));
  assert.strictEqual(row.written.hash, "", "clear all wrote URL params: " + JSON.stringify(row.written.hash));
  assert.strictEqual(chipPairs(row.tags.innerHTML).length, 0,
    "the tag row still paints chips after clear all: " + row.tags.innerHTML);
  assert.ok(row.tags.hidden, "the empty tag row is not hidden after clear all");
});

check("the tag row counts the selected values, and the count follows one removed chip", () => {
  const filter = parseRunsHash("#role=worker&role=reviewer&status=completed").filter;
  const row = renderTagRow(filter);
  assert.strictEqual(countChip(row.markup), 3, "the active count does not match the painted chips: " + row.markup);
  assert.strictEqual(chipPairs(row.markup).length, 3, "the count chip is counted as a removable chip: " + row.markup);
  assert.ok(row.markup.includes("selected"), "the count chip carries no label: " + row.markup);
  const dropped = renderTagRow(removeValue(filter, "status", "completed"));
  assert.strictEqual(countChip(dropped.markup), 2, "removing one chip left the count alone: " + dropped.markup);
  assert.strictEqual(chipPairs(dropped.markup).length, 2, "the chips after removal do not match the count: " + dropped.markup);
  assert.strictEqual(countChip(renderTagRow({}).markup), null, "the count chip is painted for an empty filter");
});

check("the grouping mode travels in the hash, never as a run filter", () => {
  const r = parseRunsHash("#role=worker&group=mission&from=board%2Fm1#run=R1");
  assert.deepStrictEqual(r.filter, { role: ["worker"] }, "group reached the run filter: " + JSON.stringify(r.filter));
  assert.strictEqual(r.group, "mission", "the mission mode is not read back: " + JSON.stringify(r));
  assert.strictEqual(r.from, "board/m1");
  assert.strictEqual(r.run, "R1");
  assert.strictEqual(parseRunsHash("#role=worker").group, "recent", "a hash with no mode is not recent");
  assert.strictEqual(normalizeGroup("  Mission "), "mission", "the mode is not matched case and space insensitively");
  for (const bad of ["", "garbage", "missions", "mission2", null, undefined]) {
    assert.strictEqual(normalizeGroup(bad), "recent", "an unknown mode " + JSON.stringify(bad) + " is kept");
  }
  assert.ok(!filterToQuery(parseRunsHash("#group=mission").filter).includes("group="),
    "the mode is serialized as a run filter: " + filterToQuery(parseRunsHash("#group=mission").filter));
});

check("the mission mode is written to the hash and read back, the recent mode is not written", () => {
  const missionRow = clickHarness(parseRunsHash("#role=worker").filter, "mission");
  missionRow.api.paint();
  missionRow.api.clickValue(valueEvent("role", "worker"));
  assert.ok(missionRow.written.hash.includes("group=mission"),
    "the mission mode is missing from the written hash: " + JSON.stringify(missionRow.written.hash));
  assert.strictEqual(parseRunsHash(missionRow.written.hash).group, "mission",
    "the written hash does not read back as the mission mode: " + JSON.stringify(missionRow.written.hash));
  assert.ok(!Object.hasOwn(parseRunsHash(missionRow.written.hash).filter, "group"),
    "the written hash carries group as a run filter: " + JSON.stringify(missionRow.written.hash));
  const recentRow = clickHarness(parseRunsHash("#role=worker").filter, "recent");
  recentRow.api.paint();
  recentRow.api.clickValue(valueEvent("role", "worker"));
  assert.ok(!recentRow.written.hash.includes("group="),
    "the default mode is written to the hash: " + JSON.stringify(recentRow.written.hash));
});

check("the hash the shell writes reloads to the same filter, grouping and run", () => {
  const state = {
    filter: { mission: ["m1"], status: ["completed"], role: ["worker", "reviewer"] },
    group: "mission",
  };
  const row = clickHarness(state.filter, state.group);
  row.api.paint();
  row.api.write(state.filter);
  const written = row.written.hash;
  assert.ok(written.includes("group=mission"), "the grouping mode is missing from the written hash: " + written);
  const reload = parseRunsHash(written);
  assert.deepStrictEqual(reload.filter, state.filter, "the reload filter differs: " + JSON.stringify(reload.filter));
  assert.strictEqual(reload.group, "mission", "the reload grouping differs: " + JSON.stringify(reload));
  const chips = renderTagRow(reload.filter);
  assert.strictEqual(chipPairs(chips.markup).length, 4, "the reload paints a different chip set: " + chips.markup);
  assert.strictEqual(countChip(chips.markup), 4, "the reload paints a different count: " + chips.markup);
  assert.deepStrictEqual(chipPairs(chips.markup), chipPairs(row.tags.innerHTML),
    "the reload chips differ from the state chips: " + chips.markup);
  const again = clickHarness(reload.filter, reload.group);
  again.api.write(reload.filter);
  assert.strictEqual(again.written.hash, written, "reloading the hash writes a different hash: " + again.written.hash);
});

check("the load path rehydrates the filter, the grouping and the back target from the hash", () => {
  const boot = text.slice(text.indexOf("(async () => {"), text.indexOf("setInterval(loadRuns, 3000)"));
  assert.ok(boot.includes("const r = parseRunsHash(location.hash);"),
    "the load path does not parse the hash: " + boot.slice(0, 120));
  // the filter object is changed in place: the mounted filter panel holds a reference to it
  assert.ok(boot.includes("Object.assign(S.filter, r.filter)"), "the filter is not rehydrated at load");
  assert.ok(boot.includes("S.group = normalizeGroup(r.group)"), "the grouping mode is not rehydrated at load");
  assert.ok(boot.includes("renderGroupRow();") && boot.includes("renderTags();"),
    "the rehydrated state is not painted at load: " + boot.slice(0, 200));
  assert.ok(boot.indexOf("S.filter = r.filter") < boot.indexOf("renderTags();"),
    "the chips are painted before the rehydrated filter is set");
  assert.ok(boot.includes("BACK = r.from;"), "the back target is not rehydrated at load");
});

check("the deep link and the back target survive a reload of the written hash", () => {
  const written = "#mission=m1&group=mission&from=" + encodeURIComponent("board/m1") + "#run=R1";
  const reload = parseRunsHash(written);
  assert.strictEqual(reload.run, "R1", "the run deep link is lost: " + written);
  assert.strictEqual(reload.from, "board/m1", "the back target is lost: " + written);
  assert.strictEqual(reload.group, "mission", "the grouping mode is lost: " + written);
  assert.deepStrictEqual(reload.filter, { mission: ["m1"] },
    "the deep link or the back target adds a filter field: " + JSON.stringify(reload.filter));
});

check("the forward handler names its loop guard and bounds its writes", () => {
  const forward = text.slice(
    text.indexOf("// loop guard of the forward"),
    text.indexOf("function fromHash"),
  );
  assert.ok(/const HASH_FORWARD_GUARD_LIMIT = 3;/.test(forward),
    "the forward handler has no named loop guard constant: " + forward.slice(0, 200));
  assert.ok(forward.includes("if (!view || forwarding) return;"), "the forward handler has no re-entry flag");
  assert.ok(forward.includes("forwardAttempts >= HASH_FORWARD_GUARD_LIMIT"),
    "the guard constant is not used to bound the writes: " + forward.slice(0, 300));
  assert.ok(forward.includes("forwarding = false;"), "the re-entry flag is never cleared");
  assert.ok(forward.includes("view.location.hash !== location.hash"), "the frame forward compares before writing");
});

check("mission grouping keys the groups by mission_id and puts the runs with no mission last", () => {
  if (!groupRunsByMission) return;  // the pre-change regression copy has no grouping yet
  const runs = [{ run_id: "run_a" }, { run_id: "run_b" }, { run_id: "run_c" }];
  const missionOf = { run_a: { mission_id: "m1", name: "Alpha" }, run_b: { mission_id: "m2", name: "" } };
  const groups = groupRunsByMission(runs, missionOf, "Unassigned");
  assert.deepStrictEqual(groups.map((g) => g.key), ["m1", "m2", ""],
    "the groups are not keyed by mission_id with the orphan group last: " + JSON.stringify(groups.map((g) => g.key)));
  assert.deepStrictEqual(groups.map((g) => g.label), ["Alpha", "m2", "Unassigned"],
    "a group label is not the mission name or its id: " + JSON.stringify(groups.map((g) => g.label)));
  assert.deepStrictEqual(groups.map((g) => g.runs.map((r) => r.run_id)), [["run_a"], ["run_b"], ["run_c"]],
    "the runs are not under the mission each of them belongs to");
  assert.deepStrictEqual(groupRunsByMission(runs, {}, "Unassigned").map((g) => g.key), [""],
    "runs with no mission painted more than one group");
  assert.strictEqual(groupRunsByMission([], missionOf, "Unassigned").length, 0, "no runs painted a group");
});

check("the grouping row paints one button per mode and marks the active one", () => {
  const start = text.indexOf("const groupLabel =");
  const end = text.indexOf('$("#grouprow").addEventListener');
  if (start < 0 || end < 0) return;  // the pre-change regression copy has no grouping row
  const body = text.slice(start, end);
  assert.ok(body.includes("GROUP_MODES.map"), "the mode buttons are not painted from GROUP_MODES");
  assert.ok(body.includes('data-group="${m}"') && body.includes('aria-pressed="${m === mode}"'),
    "the mode buttons carry no data-group or aria-pressed: " + body);
  assert.ok(body.includes("esc(groupLabel(m))"), "a mode label reaches the markup unescaped: " + body);
  assert.ok(body.includes('L("dashboard.group." + mode'), "the mode labels do not go through L(): " + body);
});

check("special characters survive parse -> serialize -> parse byte-equal, field by field", () => {
  const filter = {
    source: ["claude-code"], role: ["worker", "reviewer"], provider: ["strata"],
    cwd: ["/d/n8n"], session_id: ["agent id 7/plus+colon: ☃"],
  };
  const q = filterToQuery(filter);
  const again = parseRunsHash("#" + q);
  for (const [field, values] of Object.entries(filter)) {
    assert.deepStrictEqual(again.filter[field], values, `field ${field} differs after the round trip: ${q}`);
  }
  // one round trip per named special character: space, "/", "+", ":", unicode
  for (const value of ["agent id 7", "src/parser.py", "a+b", "hermes:w1", "café ☃", "/d/n8n"]) {
    const back = parseRunsHash("#" + filterToQuery({ role: [value] })).filter.role;
    assert.strictEqual(back.length, 1, `${JSON.stringify(value)} split into pieces: ${JSON.stringify(back)}`);
    assert.ok(Buffer.compare(Buffer.from(back[0], "utf8"), Buffer.from(value, "utf8")) === 0,
      `the bytes of ${JSON.stringify(value)} changed after the round trip: ${JSON.stringify(back[0])}`);
  }
});

check("the legacy string field and the multi-value array field move in both directions without throwing", () => {
  // legacy string in the state: every helper takes it to the array shape, none throws on it
  assert.deepStrictEqual(normalizeFilterValue("worker", "role"), ["worker"], "a legacy string is not a one-value array");
  assert.doesNotThrow(() => filterToQuery({ role: "worker" }));
  assert.doesNotThrow(() => toggleValue({ role: "worker" }, "role", "reviewer"));
  assert.doesNotThrow(() => removeValue({ role: "worker" }, "role", "worker"));
  assert.doesNotThrow(() => renderTagRow({ role: "worker" }));
  // multi-value array in the state: it serializes to the repeated params and parses back the same
  const q = filterToQuery({ role: ["worker", "reviewer"] });
  assert.strictEqual(q, "role=worker&role=reviewer", "the array does not serialize to repeated params: " + q);
  assert.doesNotThrow(() => parseRunsHash("#" + q));
  assert.deepStrictEqual(parseRunsHash("#" + q).filter.role, ["worker", "reviewer"]);
});

// the reported regression scenario, verbatim: a claude-code worker run on strata in /d/n8n
// opened by deep link with "#run=<id>". The run id here is a literal fake: no live run is read.
// The pre-change copy fails this check with the quoted crash: renderTags, reached from the
// initial paint and from onValueClick, reads the session field with sf.split(":") while that
// field is an array (TypeError: sf.split is not a function).
check("the reported claude-code strata scenario paints tags on the initial render and via onValueClick without a TypeError", () => {
  const fake_run_id = "fake-run-not-a-live-one-0001"; // literal fake, never a live run
  const hash = "#source=claude-code&role=worker&provider=strata&cwd=" +
    encodeURIComponent("/d/n8n") + "#run=" + encodeURIComponent(fake_run_id);
  const parsed = parseRunsHash(hash);
  assert.deepStrictEqual(parsed.filter,
    { source: ["claude-code"], role: ["worker"], provider: ["strata"], cwd: ["/d/n8n"] },
    "the scenario filter lost a field before the render");
  const row = clickHarness(parsed.filter);
  try {
    row.api.paint(); // the initial render of the parsed filter
    // clicking the session chip turns the field into the multi-value state: renderTags must
    // normalize it instead of splitting a raw field value
    row.api.clickValue(valueEvent("session", "sess-reported-fake"));
    row.api.clickValue(valueEvent("provider", "local"));
    row.api.clickTag(chipEvent("role", "worker"));
  } catch (error) {
    assert.fail(`renderTags raised ${error.name}: ${error.message} on the scenario filter ${JSON.stringify(parsed.filter)}`);
  }
  // the pre-change copy never gets here: the try above quotes its crash
  assert.strictEqual(parsed.run, fake_run_id, "the fake run id did not survive the parse");
  assert.deepStrictEqual(parsed.filter,
    { source: ["claude-code"], provider: ["strata", "local"], cwd: ["/d/n8n"], session: ["sess-reported-fake"] },
    "the clicks left the filter in a broken state");
  const chips = chipPairs(row.tags.innerHTML);
  assert.ok(chips.some(([field, value]) => field === "session" && value === "sess-reported-fake"),
    "the clicked session value has no chip: " + row.tags.innerHTML);
  assert.ok(chips.some(([field, value]) => field === "provider" && value === "local"),
    "the second provider value has no chip: " + row.tags.innerHTML);
  assert.ok(!chips.some(([field]) => field === "role"),
    "the removed role value still paints a chip: " + row.tags.innerHTML);
});
