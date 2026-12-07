// The Control tab translates through the board keys (control.*), not through the guards prefix.
// Run: node tests/dashboard_control_i18n.test.js
"use strict";
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const html = fs.readFileSync(path.join(SRC, "dashboard.html"), "utf8");
assert.ok(/BoardControl\.mount\(pane, \{ t: controlT,/.test(html), "Control gets its translator");
assert.ok(/await guardStringsReady;\s+relabelControl\(\);\s+showControl/.test(html),
  "the first draw waits for the strings");

const source = html.match(/function controlT\(key, fallback\) \{[\s\S]*?\|\| fallback;\s*\}/)[0];
const ru = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_ru.json"), "utf8"));
const controlT = new Function("shellLang", "guardStrings", source + "; return controlT;")(
  () => "ru", { ru });
for (const key of ["control.hint_reset_qa_lock", "control.hint_resume", "control.button_resume"]) {
  assert.ok(ru[key], key);
  assert.strictEqual(controlT(key, ""), ru[key]);
}
console.log("dashboard_control_i18n: ok");
