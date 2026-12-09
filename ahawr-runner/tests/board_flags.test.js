const test = require("node:test");
const assert = require("node:assert/strict");
const F = require("../src/ahawr_runner/board_flags.js");

const DEFAULTS = {
  alpha: { enabled: true, max_tasks: 15 },
  beta: { enabled: false },
};
const VIEW = { selected: "", folded: new Set(), filtering: false };
const T = (key, fallback) => ({ "flags.help.alpha": "Alpha does a thing." }[key] ?? fallback);

test("flagModel lists every default flag, the saved entry wins and a difference marks it changed", () => {
  const rows = F.flagModel(DEFAULTS, { beta: { enabled: true }, alpha: { enabled: true, max_tasks: 20 } }, T);
  assert.deepEqual(rows.map((r) => r.name), ["alpha", "beta"]);
  assert.equal(rows[0].changed, true);
  assert.equal(rows[0].params[0].value, 20);
  assert.equal(rows[1].enabled, true);
  assert.equal(rows[0].help, "Alpha does a thing.");
  assert.equal(rows[1].help, "");
});

test("a flag added to the defaults appears with no other change", () => {
  const rows = F.flagModel({ ...DEFAULTS, gamma: { enabled: false } }, {}, T);
  assert.equal(rows.length, 3);
  assert.equal(rows[2].changed, false);
});

test("filterFlags searches the name and the text and can keep the changed ones", () => {
  const rows = F.flagModel(DEFAULTS, { beta: { enabled: true } }, T);
  assert.deepEqual(F.filterFlags(rows, "thing", false).map((r) => r.name), ["alpha"]);
  assert.deepEqual(F.filterFlags(rows, "", true).map((r) => r.name), ["beta"]);
});

test("changePlan builds one PUT with the saved flags kept and the version sent back", () => {
  const plan = F.changePlan(DEFAULTS, { alpha: { enabled: true, max_tasks: 20 } }, "v1", "beta", { enabled: true });
  assert.equal(plan.request.method, "PUT");
  assert.equal(plan.request.body.expected_version, "v1");
  assert.deepEqual(JSON.parse(plan.request.body.features_json), {
    alpha: { enabled: true, max_tasks: 20 }, beta: { enabled: true } });
  assert.deepEqual(plan.diff, ["beta.enabled: false -> true"]);
});

test("changePlan with null drops the saved entry and a no-op sends nothing", () => {
  const saved = { alpha: { enabled: false, max_tasks: 15 } };
  const reset = F.changePlan(DEFAULTS, saved, "v1", "alpha", null);
  assert.deepEqual(JSON.parse(reset.request.body.features_json), {});
  assert.equal(F.changePlan(DEFAULTS, {}, "v1", "alpha", { enabled: true }), null);
});

test("readParams takes whole numbers not below the minimum and names the bad one", () => {
  const row = F.flagModel(DEFAULTS, {}, T)[0];
  assert.deepEqual(F.readParams(row, { max_tasks: "30" }, { max_tasks: 1 }, T), { values: { max_tasks: 30 } });
  assert.match(F.readParams(row, { max_tasks: "0" }, { max_tasks: 1 }, T).error, /max_tasks/);
  assert.match(F.readParams(row, { max_tasks: "1.5" }, { max_tasks: 1 }, T).error, /max_tasks/);
});

test("detailHtml shows the help text, or the no-description line, and escapes names", () => {
  const rows = F.flagModel({ "<x>": { enabled: true }, alpha: { enabled: true } }, {}, T);
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
  assert.match(F.detailHtml(rows[1], {}, esc, T), /Alpha does a thing/);
  assert.match(F.detailHtml(rows[0], {}, esc, T), /No description yet/);
  assert.doesNotMatch(F.listHtml(rows, VIEW, esc, T, {}), /<x>/);
});

test("every flag of features_defaults.json has a group", () => {
  const defaults = JSON.parse(require("node:fs").readFileSync(
    require("node:path").join(__dirname, "../src/ahawr_runner/features_defaults.json"), "utf8")).features;
  const missing = Object.keys(defaults).filter((name) => !F.GROUP_ORDER.includes(F.FLAG_GROUPS[name]));
  assert.deepEqual(missing, [], "add the flag to FLAG_GROUPS of board_flags.js");
});

test("groupRows keeps the group order, counts the flags on and leaves an empty group out", () => {
  const rows = F.flagModel({ plan_no_truncate: { enabled: true }, adaptive_split: { enabled: false },
    glass_modern: { enabled: true }, zzz_new: { enabled: true } }, {}, T);
  const groups = F.groupRows(rows);
  assert.deepEqual(groups.map((g) => g.id), ["plan", "ui", "other"]);
  assert.deepEqual(groups.map((g) => [g.on, g.rows.length]), [[1, 2], [1, 1], [1, 1]]);
});

test("a folded group shows its header only, unless a filter is on, and the count text is filled", () => {
  const rows = F.flagModel({ plan_no_truncate: { enabled: true } }, {}, T);
  const esc = (s) => String(s);
  const folded = F.listHtml(rows, { selected: "", folded: new Set(["plan"]), filtering: false }, esc, T, {});
  assert.doesNotMatch(folded, /data-flag="plan_no_truncate"/);
  assert.match(folded, /aria-expanded="false"/);
  assert.match(folded, /1 of 1 on/);
  const forced = F.listHtml(rows, { selected: "", folded: new Set(["plan"]), filtering: true }, esc, T, {});
  assert.match(forced, /data-flag="plan_no_truncate"/);
});

test("the selected row carries its details right under it", () => {
  const rows = F.flagModel({ alpha: { enabled: true, max_tasks: 15 } }, {}, T);
  const html = F.listHtml(rows, { selected: "alpha", folded: new Set(), filtering: false }, String, T, {});
  assert.ok(html.indexOf('data-flag="alpha"') < html.indexOf("flags-card"));
  assert.match(html, /data-flag-step="max_tasks"/);
});
