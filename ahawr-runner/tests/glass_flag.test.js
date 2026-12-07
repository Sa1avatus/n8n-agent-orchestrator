// Node test for glass_flag.js and glass_modern.css (Glass Modern switch).
// Run: node --test ahawr-runner/tests/glass_flag.test.js
"use strict";
const { test } = require("node:test");
const fs = require("fs");
const path = require("path");
const assert = require("node:assert/strict");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const Flag = require(path.join(SRC, "glass_flag.js"));
const CSS = fs.readFileSync(path.join(SRC, "glass_modern.css"), "utf8");

test("the live override wins over the default", () => {
  const answer = { features_json: '{"glass_modern":{"enabled":true}}', feature_defaults: { glass_modern: { enabled: false } } };
  assert.equal(Flag.readFlag(answer), true);
  const off = { features_json: '{"glass_modern":{"enabled":false}}', feature_defaults: { glass_modern: { enabled: true } } };
  assert.equal(Flag.readFlag(off), false);
});

test("without an override the default decides, and a missing flag is off", () => {
  assert.equal(Flag.readFlag({ features_json: "{}", feature_defaults: { glass_modern: { enabled: true } } }), true);
  assert.equal(Flag.readFlag({ features_json: "{}", feature_defaults: {} }), false);
  assert.equal(Flag.readFlag({}), false);
});

test("apply sets and removes the data-glass attribute", () => {
  const attributes = new Map();
  globalThis.document = {
    documentElement: {
      setAttribute: (key, value) => attributes.set(key, value),
      removeAttribute: (key) => attributes.delete(key),
    },
  };
  try {
    Flag.apply(true);
    assert.equal(attributes.get("data-glass"), "modern");
    Flag.apply(false);
    assert.equal(attributes.has("data-glass"), false);
  } finally {
    delete globalThis.document;
  }
});

function selectorsOf(css) {
  const stripped = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const found = [];
  const pattern = /([^{}@]+)\{/g;
  let match;
  while ((match = pattern.exec(stripped)) !== null) found.push(match[1].trim());
  // the "media (...)" headers are the at-rule preludes the pattern also catches
  return found.filter((text) => text && !text.startsWith("media "));
}

test("every rule of glass_modern.css sits under :root[data-glass=\"modern\"]", () => {
  const loose = [];
  for (const group of selectorsOf(CSS)) {
    for (const selector of group.split(",")) {
      if (!selector.trim().startsWith(':root[data-glass="modern"]')) loose.push(selector.trim());
    }
  }
  assert.deepEqual(loose, []);
});

test("blur is switched off for reduced transparency and forced colors", () => {
  assert.match(CSS, /prefers-reduced-transparency: reduce/);
  assert.match(CSS, /forced-colors: active/);
});
