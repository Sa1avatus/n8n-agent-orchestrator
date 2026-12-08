"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");

function fakeButton() {
  const attrs = {};
  return { attrs, innerHTML: "", setAttribute: (k, v) => { attrs[k] = v; } };
}

const nodes = { langbtn: fakeButton(), themebtn: fakeButton(), viewbtn: fakeButton(), trbtn: fakeButton(), langmenu: fakeButton() };
let language = "en";
const events = [];
globalThis.document = { getElementById: (id) => nodes[id] };
globalThis.localStorage = { getItem: () => language, setItem: (k, v) => { language = v; } };
globalThis.window = { dispatchEvent: (e) => events.push(e) };
globalThis.StorageEvent = class { constructor(type, init) { Object.assign(this, { type }, init); } };
const header = require(path.join(SRC, "board_header.js"));

test("a switch shows the icon and the translated name of its mode", () => {
  header.paint("theme", "dark");
  assert.strictEqual(nodes.themebtn.attrs["aria-label"], "Theme: Dark");
  assert.strictEqual(nodes.themebtn.attrs["data-tip"], "Theme: Dark");
  assert.strictEqual(nodes.themebtn.attrs["data-theme"], "dark");
  assert.match(nodes.themebtn.innerHTML, /<svg.*Theme: Dark/);
});

test("the language button shows the flag, a language without one its code", () => {
  language = "ru";
  header.setStrings({
    languages: [{ code: "en", name: "English" }, { code: "ru", name: "Русский" }, { code: "de", name: "Deutsch" }, { code: "fr", enabled: false }],
    strings: { ru: { "header.language": "Язык: {name}" } },
  });
  assert.strictEqual(nodes.langbtn.attrs["aria-label"], "Язык: Русский");
  assert.match(nodes.langbtn.innerHTML, /hb-flag/);
  assert.match(nodes.langmenu.innerHTML, /data-lang="de".*hb-code">de/);
  assert.doesNotMatch(nodes.langmenu.innerHTML, /data-lang="fr"/);
  assert.match(header.flagOf("de"), /hb-code/);
});

test("choosing a language stores it and tells the page and the board frame", () => {
  const told = [];
  header.chooseLanguage("en", { contentWindow: { BoardI18n: { setLanguage: (code) => told.push(code) } } });
  assert.strictEqual(language, "en");
  assert.strictEqual(events.at(-1).key, "board.lang");
  assert.deepStrictEqual(told, ["en"]);
});

test("the translations button opens the editor of the board frame", () => {
  let opened = 0;
  header.openTranslations({ frame: () => ({ contentWindow: { BoardI18nUI: { open: () => { opened += 1; } } } }) }, 0);
  assert.strictEqual(opened, 1);
});

test("a second press of the translations button closes the window", () => {
  const calls = [];
  let open = false;
  const editor = {
    isOpen: () => open,
    open: () => { open = true; calls.push("open"); },
    close: () => { open = false; calls.push("close"); },
  };
  const app = {
    frame: () => ({ contentWindow: { BoardI18nUI: editor } }),
    showBoard: () => calls.push("board"),
    boardShown: () => true,
  };
  header.toggleTranslations(app);
  header.toggleTranslations(app);
  assert.deepStrictEqual(calls, ["board", "open", "close"]);
});

test("the English texts match the board's English table", () => {
  const en = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_en.json"), "utf8"));
  const source = fs.readFileSync(path.join(SRC, "board_header.js"), "utf8");
  for (const [, key, value] of source.matchAll(/"(header\.[a-z_]+)": "([^"]*)"/g)) assert.strictEqual(en[key], value, key);
});
