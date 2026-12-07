// Node test for the five srcstate icons of dashboard.html (SOURCE_CLIENTS, sourceBadge, sourceStates).
// Run: node --test ahawr-runner/tests/dashboard_srcstate_opencode.test.js
//
// Proves:
//   1. sourceStates emits exactly five srcicon spans, data-src in the order
//      ahawr-runner, hermes, codex, opencode, deepseek (the opencode entry sits after codex);
//   2. the opencode span is class "ok" when its state is "ok" and class "off" otherwise, and the
//      ok state alone carries the data-blue-ok='1' marker that T003's CSS rule keys on;
//   3. every off reason (engine_disabled, not_installed, provider_missing) reaches the title of
//      that span through its dashboard.srcstate.opencode.reason.<code> key (raw code if absent);
//   4. with the opencode_engine flag off the four existing spans are byte for byte what they
//      were before the entry (rule 5: the flag-off output is unchanged);
//   5. with the translated guardStrings loaded the ok tooltip is "OpenCode: ok" with no state
//      word repeated, and the off aria-label is "OpenCode: not connected".

"use strict";
const fs = require("fs");
const path = require("node:path");
const assert = require("node:assert");
const { test } = require("node:test");

const HTML = path.join(__dirname, "..", "src", "ahawr_runner", "dashboard.html");
const text = fs.readFileSync(HTML, "utf8");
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
    "return { SOURCE_CLIENTS, sourceBadge, sourceStates, L };"
  )();
}

// the states the probe answers for the five known sources: the runner and Hermes report ok,
// Codex follows the runner, opencode answers "ok" only with its engine on, DeepSeek has no
// source yet so the badge falls back to "not connected"
const STATES_ON = {
  "ahawr-runner": "ok",
  hermes: "ok",
  codex: "ok",
  opencode: "ok",
  deepseek: "not connected",
};
// the flag-off probe: every other source keeps its exact state, opencode answers engine_disabled
const STATES_OFF = Object.assign({}, STATES_ON, { opencode: "engine_disabled" });

function spanFor(html, key) {
  const match = html.match(new RegExp(`<span class="srcicon[^"]*" data-src="${key}"[^]*?</span>`));
  if (!match) throw new Error(`no srcicon span for "${key}": ${html}`);
  return match[0];
}

test("test_srcstate_renders_exactly_five_spans_in_order: data-src ahawr-runner, hermes, codex, opencode, deepseek", () => {
  const { sourceStates } = build(null, "en");
  const html = sourceStates(STATES_ON);
  const attrs = html.match(/data-src="[^"]+"/g) || [];
  assert.deepStrictEqual(
    attrs,
    ['data-src="ahawr-runner"', 'data-src="hermes"', 'data-src="codex"', 'data-src="opencode"', 'data-src="deepseek"'],
    `rendered: ${html}`,
  );
  assert.strictEqual((html.match(/<span class="srcicon /g) || []).length, 5, `spans: ${html}`);
});

test("test_opencode_span_present_after_codex", () => {
  const { SOURCE_CLIENTS } = build(null, "en");
  const keys = SOURCE_CLIENTS.map((c) => c.key);
  assert.deepStrictEqual(keys, ["ahawr-runner", "hermes", "codex", "opencode", "deepseek"], keys.join(","));
});

test("test_opencode_span_class_ok_when_state_ok", () => {
  const { SOURCE_CLIENTS, sourceStates } = build(null, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  assert.ok(client, "the opencode entry is missing from SOURCE_CLIENTS");
  assert.strictEqual(
    spanFor(sourceStates(STATES_ON), "opencode"),
    `<span class="srcicon ok" data-src="opencode" role="img" aria-label="OpenCode: ok" title="OpenCode: ok" data-blue-ok='1'>${client.svg}</span>`,
  );
});

test("test_blue_marker_is_on_only_the_ok_opencode_span", () => {
  const { SOURCE_CLIENTS, sourceBadge, sourceStates } = build(null, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  assert.ok(sourceBadge(client, "ok").includes(" data-blue-ok='1'"), sourceBadge(client, "ok"));
  for (const reason of ["engine_disabled", "not_installed", "provider_missing", "not connected"]) {
    assert.ok(!sourceBadge(client, reason).includes("data-blue-ok"), sourceBadge(client, reason));
  }
  // no other client gets the marker, ok state or not
  for (const key of ["ahawr-runner", "hermes", "codex", "deepseek"]) {
    const other = SOURCE_CLIENTS.find((c) => c.key === key);
    assert.ok(!sourceBadge(other, "ok").includes("data-blue-ok"), `marker on ${key}`);
  }
  assert.strictEqual((sourceStates(STATES_ON).match(/data-blue-ok/g) || []).length, 1, "more than one marker rendered");
});

test("test_opencode_span_class_off_carries_the_reason_in_the_title", () => {
  const { SOURCE_CLIENTS, sourceBadge } = build(null, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  assert.ok(client, "the opencode entry is missing from SOURCE_CLIENTS");
  for (const reason of ["engine_disabled", "not_installed", "provider_missing"]) {
    assert.strictEqual(
      sourceBadge(client, reason),
      `<span class="srcicon off" data-src="opencode" role="img" aria-label="OpenCode: not connected" title="OpenCode: not connected: ${reason}">${client.svg}</span>`,
      `off reason ${reason}`,
    );
  }
});

// the live page fills guardStrings from GET /api/board/i18n (the strings of board_i18n_en.json),
// so this pins the ok tooltip with the translated strings loaded: the state must not appear again
// after "OpenCode: ok".
test("test_translated_ok_tooltip_has_no_repeated_state_word", () => {
  const en = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "src", "ahawr_runner", "board_i18n_en.json"), "utf8"));
  const { SOURCE_CLIENTS, sourceBadge } = build({ en }, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  assert.strictEqual(
    sourceBadge(client, "ok"),
    `<span class="srcicon ok" data-src="opencode" role="img" aria-label="OpenCode: ok" title="OpenCode: ok" data-blue-ok='1'>${client.svg}</span>`,
    "the ok span repeats the state in the tooltip",
  );
  assert.ok(!sourceBadge(client, "ok").includes("ok: ok"), sourceBadge(client, "ok"));
  // the off reason is the wording of dashboard.srcstate.opencode.reason.engine_disabled, so the
  // raw probe code is not repeated after the label and "not connected" appears exactly once
  assert.ok(
    sourceBadge(client, "engine_disabled").includes('aria-label="OpenCode: not connected" title="OpenCode: not connected: engine disabled"'),
    sourceBadge(client, "engine_disabled"),
  );
  assert.ok(!sourceBadge(client, "engine_disabled").includes("engine_disabled"), sourceBadge(client, "engine_disabled"));
  const offTitle = sourceBadge(client, "engine_disabled").match(/title="([^"]*)"/)[1];
  assert.strictEqual((offTitle.match(/not connected/g) || []).length, 1, `the title repeats the state word: ${offTitle}`);
});

test("test_four_existing_spans_byte_for_byte_when_flag_off", () => {
  const { SOURCE_CLIENTS, sourceStates } = build(null, "en");
  const html = sourceStates(STATES_OFF);
  // the four spans exactly as the dashboard drew them before the opencode entry: no i18n keys
  // for these clients, "ok" class on the runner/Hermes/Codex state, "Label: state" tooltip
  const unchanged = [
    ['ahawr-runner', '<span class="srcicon ok" data-src="ahawr-runner" role="img" aria-label="Claude: ok" title="Claude: ok">'],
    ['hermes', '<span class="srcicon ok" data-src="hermes" role="img" aria-label="Hermes: ok" title="Hermes: ok">'],
    ['codex', '<span class="srcicon ok" data-src="codex" role="img" aria-label="Codex: ok" title="Codex: ok">'],
    ['deepseek', '<span class="srcicon off" data-src="deepseek" role="img" aria-label="DeepSeek: not connected" title="DeepSeek: not connected">'],
  ];
  for (const [key, prefix] of unchanged) {
    const client = SOURCE_CLIENTS.find((c) => c.key === key);
    assert.ok(client, `the ${key} entry is missing from SOURCE_CLIENTS`);
    assert.strictEqual(spanFor(html, key), prefix + client.svg + "</span>", `span ${key} changed`);
  }
  // and the fifth span is the off one: the label is the off text, the flag off reason verbatim in the title
  assert.ok(
    html.includes('<span class="srcicon off" data-src="opencode" role="img" aria-label="OpenCode: not connected" title="OpenCode: not connected: engine_disabled">'),
    `rendered: ${html}`,
  );
});
