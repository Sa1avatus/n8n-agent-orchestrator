// Node test for the srcstate strip of dashboard.html around the OpenCode entry (T003/T004).
// Run: node --test ahawr-runner/tests/board_srcstate_opencode.test.js
//
// Proves:
//   1. #srcstate draws exactly five srcicon spans, data-src in the order ahawr-runner (the Claude
//      runner mark), hermes, codex, opencode, deepseek;
//   2. the ok opencode span carries class "ok" plus the data-blue-ok='1' marker that the blue rule
//      of board.css:657 keys on, and no other span carries that marker;
//   3. the labels are the fixed strings "OpenCode: ok" / "OpenCode: not connected", and the off
//      reason in the title is the wording of its dashboard.srcstate.opencode.reason.<code> key;
//   4. with the opencode_engine flag off (the probe answers engine_disabled) the opencode span is
//      class off and the four existing spans are byte for byte what they were before the entry.
// Every state is a fake literal taken from the probe contract of T003; the test never runs the
// opencode binary, it only renders sourceBadge/sourceStates from the page source.

"use strict";
const fs = require("fs");
const path = require("node:path");
const assert = require("node:assert");
const { test } = require("node:test");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const text = fs.readFileSync(path.join(SRC, "dashboard.html"), "utf8");
const escLine = text.match(/^const esc = .*$/m)[0];
const block = text.slice(
  text.indexOf("const SOURCE_CLIENTS = ["),
  text.indexOf("async function loadRuns()"),
);

// the builder needs esc, shellLang and guardStrings, all in the same script scope in the page
function build(strings, lang) {
  return new Function(
    "const guardStrings = " + JSON.stringify(strings) + ";\n" +
    "const shellLang = () => " + JSON.stringify(lang) + ";\n" +
    escLine + "\n" + block + "\n" +
    "return { SOURCE_CLIENTS, sourceBadge, sourceStates };"
  )();
}

// fake probe answers: the runner and Hermes report ok, Codex follows the runner, OpenCode answers
// "ok" only with its engine on, DeepSeek has no source yet so the badge falls back to off
const STATES_ON = {
  "ahawr-runner": "ok",
  hermes: "ok",
  codex: "ok",
  opencode: "ok",
  deepseek: "not connected",
};
// the flag-off probe: every other source keeps its exact state, OpenCode answers engine_disabled
const STATES_OFF = Object.assign({}, STATES_ON, { opencode: "engine_disabled" });

function spanFor(html, key) {
  const match = html.match(new RegExp(`<span class="srcicon[^"]*" data-src="${key}"[^]*?</span>`));
  if (!match) throw new Error(`no srcicon span for "${key}": ${html}`);
  return match[0];
}

// the four spans exactly as the dashboard drew them before the opencode entry: the pinned literals
// are the ones of the current source (no i18n key for these clients, the "Label: state" fallback)
const UNCHANGED_SPANS = [
  ['ahawr-runner', '<span class="srcicon ok" data-src="ahawr-runner" role="img" aria-label="Claude: ok" title="Claude: ok">'],
  ['hermes', '<span class="srcicon ok" data-src="hermes" role="img" aria-label="Hermes: ok" title="Hermes: ok">'],
  ['codex', '<span class="srcicon ok" data-src="codex" role="img" aria-label="Codex: ok" title="Codex: ok">'],
  ['deepseek', '<span class="srcicon off" data-src="deepseek" role="img" aria-label="DeepSeek: not connected" title="DeepSeek: not connected">'],
];

test("test_srcstate_strip_has_the_five_marks_in_order: claude, hermes, codex, opencode, deepseek", () => {
  const { SOURCE_CLIENTS, sourceStates } = build(null, "en");
  const html = sourceStates(STATES_ON);
  const attrs = html.match(/data-src="[^"]+"/g) || [];
  assert.deepStrictEqual(
    attrs,
    ['data-src="ahawr-runner"', 'data-src="hermes"', 'data-src="codex"', 'data-src="opencode"', 'data-src="deepseek"'],
    `rendered: ${html}`,
  );
  assert.strictEqual((html.match(/<span class="srcicon /g) || []).length, 5, `spans: ${html}`);
  // the runner mark is labelled Claude; OpenCode sits right after Codex in the list
  assert.ok(spanFor(html, "ahawr-runner").includes('aria-label="Claude: ok"'), spanFor(html, "ahawr-runner").slice(0, 80));
  assert.deepStrictEqual(SOURCE_CLIENTS.map((c) => c.key), ["ahawr-runner", "hermes", "codex", "opencode", "deepseek"]);
});

test("test_opencode_ok_span_is_class_ok_with_the_blue_marker_and_the_fixed_label", () => {
  const { SOURCE_CLIENTS, sourceStates } = build(null, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  assert.ok(client, "the opencode entry is missing from SOURCE_CLIENTS");
  assert.strictEqual(
    spanFor(sourceStates(STATES_ON), "opencode"),
    `<span class="srcicon ok" data-src="opencode" role="img" aria-label="OpenCode: ok" title="OpenCode: ok" data-blue-ok='1'>${client.svg}</span>`,
  );
});

test("test_the_blue_marker_is_on_only_the_ok_opencode_span", () => {
  const { SOURCE_CLIENTS, sourceBadge, sourceStates } = build(null, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  assert.ok(sourceBadge(client, "ok").includes(" data-blue-ok='1'"), sourceBadge(client, "ok"));
  for (const reason of ["engine_disabled", "not_installed", "provider_missing", "not connected"]) {
    assert.ok(!sourceBadge(client, reason).includes("data-blue-ok"), sourceBadge(client, reason));
  }
  // none of the four unchanged clients gets the marker, ok state or not
  for (const [key] of UNCHANGED_SPANS) {
    const other = SOURCE_CLIENTS.find((c) => c.key === key);
    assert.ok(!sourceBadge(other, "ok").includes("data-blue-ok"), `marker on ${key}`);
  }
  assert.strictEqual((sourceStates(STATES_ON).match(/data-blue-ok/g) || []).length, 1, "more than one marker rendered");
  assert.strictEqual((sourceStates(STATES_OFF).match(/data-blue-ok/g) || []).length, 0, "marker with the flag off");
});

// the marker attribute is the hook of the board.css rule that colours the icon blue: no marker, no blue
test("test_the_blue_marker_is_the_hook_of_the_board_css_blue_rule", () => {
  const css = fs.readFileSync(path.join(SRC, "board.css"), "utf8");
  const rule = css.match(/\.srcicon\[data-src="opencode"\]\.ok\[data-blue-ok="1"\][^\n]*/);
  assert.ok(rule, "no rule in board.css keys on the blue marker");
  assert.ok(rule[0].includes("var(--opencode-blue, #4A9EFF)"), rule[0]);
  assert.ok(css.includes("--opencode-blue: #4A9EFF;"), "the blue variable is gone");
  // the dashboard page does not link board.css, so the same rule must sit in its inline styles,
  // declared in every theme block (light, dark auto, dark explicit)
  const dashRule = text.match(/#srcstate \.srcicon\.ok\[data-src="opencode"\]\[data-blue-ok="1"\][^\n]*/);
  assert.ok(dashRule, "no mirror of the blue rule in the inline styles of dashboard.html");
  assert.ok(dashRule[0].includes("var(--opencode-blue, #4A9EFF)"), dashRule[0]);
  assert.strictEqual((text.match(/--opencode-blue: #4A9EFF;/g) || []).length, 3, "the variable is missing from a theme block");
});

test("test_flag_off_opencode_span_is_off_with_the_fixed_label_and_engine_disabled_in_the_title", () => {
  const { SOURCE_CLIENTS, sourceBadge, sourceStates } = build(null, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  assert.ok(client, "the opencode entry is missing from SOURCE_CLIENTS");
  assert.strictEqual(
    spanFor(sourceStates(STATES_OFF), "opencode"),
    `<span class="srcicon off" data-src="opencode" role="img" aria-label="OpenCode: not connected" title="OpenCode: not connected: engine_disabled">${client.svg}</span>`,
  );
  for (const reason of ["engine_disabled", "not_installed", "provider_missing"]) {
    const html = sourceBadge(client, reason);
    assert.ok(html.startsWith('<span class="srcicon off" data-src="opencode"'), html);
    assert.ok(html.includes('aria-label="OpenCode: not connected"'), html);
    assert.ok(html.includes(`title="OpenCode: not connected: ${reason}"`), html);
  }
});

// the labels are fixed: the live page loads board_i18n_en.json into guardStrings, so the rendered
// aria-label is the value of dashboard.srcstate.opencode.ok / .off, not a built string
test("test_the_fixed_labels_come_from_the_loaded_i18n_strings", () => {
  const en = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_en.json"), "utf8"));
  const { SOURCE_CLIENTS, sourceBadge } = build({ en }, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  assert.strictEqual(en["dashboard.srcstate.opencode.ok"], "OpenCode: ok");
  assert.strictEqual(en["dashboard.srcstate.opencode.off"], "OpenCode: not connected");
  assert.strictEqual(
    sourceBadge(client, "ok"),
    `<span class="srcicon ok" data-src="opencode" role="img" aria-label="OpenCode: ok" title="OpenCode: ok" data-blue-ok='1'>${client.svg}</span>`,
    "the ok tooltip repeats the state word",
  );
  assert.ok(!sourceBadge(client, "ok").includes("ok: ok"), sourceBadge(client, "ok"));
  // the off reason reaches the title through the reason key, whose value names the reason alone:
  // neither the raw code nor the client name is repeated after "OpenCode: not connected"
  assert.strictEqual(en["dashboard.srcstate.opencode.reason.engine_disabled"], "engine disabled");
  assert.strictEqual(
    sourceBadge(client, "engine_disabled"),
    `<span class="srcicon off" data-src="opencode" role="img" aria-label="OpenCode: not connected" title="OpenCode: not connected: engine disabled">${client.svg}</span>`,
    "the off reason is not the wording of its i18n key",
  );
  assert.ok(!sourceBadge(client, "engine_disabled").includes("engine_disabled"), sourceBadge(client, "engine_disabled"));
  const offTitle = sourceBadge(client, "engine_disabled").match(/title="([^"]*)"/)[1];
  assert.strictEqual((offTitle.match(/not connected/g) || []).length, 1, `the title repeats the state word: ${offTitle}`);
});

test("test_the_four_other_spans_stay_byte_for_byte_with_the_flag_off", () => {
  const { SOURCE_CLIENTS, sourceStates } = build(null, "en");
  const html = sourceStates(STATES_OFF);
  for (const [key, prefix] of UNCHANGED_SPANS) {
    const client = SOURCE_CLIENTS.find((c) => c.key === key);
    assert.ok(client, `the ${key} entry is missing from SOURCE_CLIENTS`);
    assert.strictEqual(spanFor(html, key), prefix + client.svg + "</span>", `span ${key} changed`);
  }
  // and the fifth span is the off opencode one: no blue marker on it
  assert.ok(
    html.includes('<span class="srcicon off" data-src="opencode" role="img" aria-label="OpenCode: not connected" title="OpenCode: not connected: engine_disabled">'),
    `rendered: ${html}`,
  );
});
