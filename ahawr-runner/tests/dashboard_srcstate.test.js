// Node test for the srcstate client list (dashboard.html: SOURCE_CLIENTS, L, sourceBadge, sourceStates).
// Run: node --test ahawr-runner/tests/dashboard_srcstate.test.js
//
// Proves:
//   1. "opencode" sits after "codex" and before "deepseek" and has no "follows" gating;
//   2. its mark is the official OpenCode svg (viewBox 0 0 24 24, fill currentColor);
//   3. the span is emitted even when the probe reports no state, with class "off" when the state is off;
//   4. the tooltip text comes from the i18n key dashboard.srcstate.<key>.ok / .off, with the English
//      client name as the fallback, so an untranslated client renders exactly as before.

"use strict";
const fs = require("fs");
const path = require("path");
const assert = require("assert");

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

function check(name, fn) {
  fn();
  console.log("ok - " + name);
}

check("opencode is listed between codex and deepseek", () => {
  const { SOURCE_CLIENTS } = build(null, "en");
  const keys = SOURCE_CLIENTS.map((c) => c.key);
  assert.ok(keys.indexOf("codex") < keys.indexOf("opencode"), keys.join(","));
  assert.ok(keys.indexOf("opencode") < keys.indexOf("deepseek"), keys.join(","));
});

check("the opencode mark is the official 24x24 currentColor svg", () => {
  const { SOURCE_CLIENTS } = build(null, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  assert.ok(client, "no opencode client");
  assert.ok(client.svg.startsWith('<svg viewBox="0 0 24 24" fill="currentColor">'), client.svg.slice(0, 60));
  assert.ok(client.svg.includes("<path"), client.svg.slice(0, 60));
  assert.ok(!client.follows, "opencode must not follow another source");
});

check("the span is drawn with class off for every non-ok reason", () => {
  const { SOURCE_CLIENTS, sourceBadge } = build(null, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  for (const reason of ["engine_disabled", "not_installed", "provider_missing", "not connected"]) {
    const html = sourceBadge(client, reason);
    assert.ok(html.startsWith('<span class="srcicon off" data-src="opencode" role="img"'), html);
    assert.ok(html.includes('aria-label="OpenCode: not connected"'), html);
    // the reason stays verbatim in the title; "not connected" is the off text itself, not a reason
    const suffix = reason === "not connected" ? "" : ": " + reason;
    assert.ok(html.includes('title="OpenCode: not connected' + suffix + '"'), html);
    assert.ok(!html.includes("data-blue-ok"), html);
    assert.ok(html.endsWith(client.svg + "</span>"), html.slice(-40));
  }
  const okHtml = sourceBadge(client, "ok");
  assert.ok(okHtml.startsWith('<span class="srcicon ok" data-src="opencode"'), okHtml);
  assert.ok(okHtml.includes(" data-blue-ok='1'"), okHtml);
});

check("the span survives when the probe reports nothing at all", () => {
  const { sourceStates } = build(null, "en");
  const drawn = sourceStates({});
  assert.ok(drawn.includes('data-src="opencode"'), "opencode icon missing");
  assert.ok(drawn.includes('class="srcicon off" data-src="opencode"'), drawn.slice(0, 200));
});

check("the label comes from the i18n key, English fallback otherwise", () => {
  const strings = {
    en: { "dashboard.srcstate.opencode.ok": "OpenCode ready", "dashboard.srcstate.opencode.off": "OpenCode not ready" },
    ru: { "dashboard.srcstate.opencode.ok": "OpenCode готов", "dashboard.srcstate.opencode.off": "OpenCode не готов" },
  };
  const { SOURCE_CLIENTS } = build(strings, "en");
  const client = SOURCE_CLIENTS.find((c) => c.key === "opencode");
  assert.ok(build(strings, "en").sourceBadge(client, "ok").includes('aria-label="OpenCode ready" title="OpenCode ready"'));
  assert.ok(
    build(strings, "ru").sourceBadge(client, "engine_disabled")
      .includes('title="OpenCode не готов: engine_disabled"'),
  );
  // no key yet: the fallback "Label: not connected" text plus the reason verbatim
  assert.ok(build(null, "ru").sourceBadge(client, "engine_disabled").includes('title="OpenCode: not connected: engine_disabled"'));
  const { L } = build(null, "en");
  assert.strictEqual(L("dashboard.srcstate.opencode.off", "OpenCode"), "OpenCode");
});

check("the label and title of the badge come from L, the client name only as its fallback", () => {
  const builder = text.slice(text.indexOf("function sourceBadge"), text.indexOf("function sourceStates"));
  assert.ok(builder.includes('L(`dashboard.srcstate.'), builder);
  assert.ok(builder.includes('aria-label="${esc(base)}" title="${esc(base + reason)}"'), builder);
  assert.ok(builder.includes('L(`dashboard.srcstate.${client.key}.${ok ? "ok" : "off"}`, `${client.label}:'), builder);
});

check("only the engine with a run going is marked as working", () => {
  const badges = text.slice(text.indexOf("function sourceBadge"), text.indexOf("// the engines with a run going"));
  const paint = new Function("SOURCE_CLIENTS", "L", "esc", badges + "\nreturn sourceStates;")(
    [{ key: "ahawr-runner", run: "claude-code", label: "Claude", svg: "" },
      { key: "opencode", run: "opencode", label: "OpenCode", svg: "" }], (k, f) => f, (v) => String(v));
  const painted = paint({ "ahawr-runner": "ok", opencode: "ok" }, new Set(["opencode"]));
  assert.ok(painted.includes('class="srcicon ok working" data-src="opencode"'), painted);
  assert.ok(painted.includes('class="srcicon ok" data-src="ahawr-runner"'), painted);
  assert.ok(!paint({}).includes("working"), paint({}));
});

console.log("all ok");
