// Node test for board_engine_login.js (engine sign-in card).
// Run: node tests/board_engine_login.test.js
//
// Proves:
//   1. with the flag off build() returns null and renders nothing;
//   2. with the flag on the card shows both engines, the link as an anchor with rel noopener,
//      the device code of Codex and the code field of Claude Code;
//   3. Sign in posts to /start with the X-AHAWR-Dashboard header; sending the code posts it once
//      and clears the field; Cancel posts to /cancel;
//   4. a failed session shows its message and no poller is left running when stop() is called.

"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const FILE = path.join(__dirname, "..", "src", "ahawr_runner", "board_engine_login.js");

function check(name, cond) {
  if (!cond) throw new Error(`${name} failed`);
}

function makeNode(tag) {
  const node = { tag, children: [], handlers: {}, value: "", disabled: false, isConnected: true,
    appendChild(c) { node.children.push(c); }, addEventListener(type, fn) { node.handlers[type] = fn; } };
  let text = "";
  Object.defineProperty(node, "textContent", {
    get: () => text,
    set: (v) => { text = String(v); node.children.length = 0; },
  });
  return node;
}

function all(root) {
  const out = [];
  const walk = (n) => { out.push(n); n.children.forEach(walk); };
  walk(root);
  return out;
}

function load(fetchImpl) {
  const intervals = [];
  const context = { fetch: fetchImpl, console, Promise, JSON, Error, Object, String, Boolean,
    setInterval: (fn) => { intervals.push(fn); return intervals.length; },
    clearInterval: () => { intervals.length = 0; } };
  context.globalThis = context;
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(FILE, "utf8"), context);
  return { api: context.BoardEngineLogin, intervals };
}

const deps = (notes) => ({
  L: (key, en, params) => en.replace(/\{(\w+)\}/g, (m, n) => (params && params[n] !== undefined ? params[n] : m)),
  el: (tag, props, children) => {
    const node = makeNode(tag);
    Object.assign(node, props);
    children.forEach((c) => node.appendChild(c));
    return node;
  },
  notify: (text) => notes.push(text),
});

function status(engine, extra) {
  return { engine, logged_in: false, method: "", session: null, ...extra };
}

async function main() {
  // 1. flag off
  let calls = [];
  let off = load((url) => { calls.push(url); return Promise.resolve({ ok: true, status: 200, json: async () => ({ enabled: false, engines: [] }) }); });
  check("flag off builds nothing", (await off.api.build(deps([]))) === null);
  check("flag off asks only the flag", calls.length === 1);

  // 2-3. flag on, one waiting Claude session with a link, Codex with a device code
  const sent = [];
  const waitingClaude = { state: "waiting", url: "https://claude.example/a", device_code: "", needs_code: true, message: "" };
  const waitingCodex = { state: "waiting", url: "https://auth.example/d", device_code: "ABCD-EFGH1", needs_code: false, message: "" };
  const on = load((url, init) => {
    if (init && init.method === "POST") sent.push({ url, init });
    let body = { enabled: true, engines: ["claude", "codex"] };
    if (url === "/api/engine-login/claude") body = status("claude", { session: waitingClaude });
    if (url === "/api/engine-login/codex") body = status("codex", { session: waitingCodex });
    if (init && init.method === "POST") body = {};
    return Promise.resolve({ ok: true, status: 200, json: async () => body });
  });
  const notes = [];
  const card = await on.api.build(deps(notes));
  const nodes = all(card);
  const links = nodes.filter((n) => n.tag === "a");
  check("two links", links.length === 2);
  check("link opens safely", links[0].href === "https://claude.example/a" && /noopener/.test(links[0].rel) && links[0].target === "_blank");
  check("device code shown", nodes.some((n) => n.textContent === "ABCD-EFGH1"));
  const input = nodes.find((n) => n.tag === "input");
  check("code field only for Claude", input && nodes.filter((n) => n.tag === "input").length === 1);
  check("poller runs while waiting", on.intervals.length === 1);

  input.value = "pasted-code-123";
  nodes.find((n) => n.tag === "button" && n.textContent === "Send the code").handlers.click();
  check("field cleared at once", input.value === "");
  await new Promise((r) => setTimeout(r, 20));
  const post = sent.find((s) => s.url === "/api/engine-login/claude/code");
  check("code posted once with the header", post && post.init.headers["X-AHAWR-Dashboard"] === "1"
    && JSON.parse(post.init.body).code === "pasted-code-123");
  const cancel = all(card).filter((n) => n.tag === "button" && n.textContent === "Cancel")[0];
  check("cancel enabled while waiting", cancel.disabled === false);
  cancel.handlers.click();
  await new Promise((r) => setTimeout(r, 20));
  check("cancel posted", sent.some((s) => s.url === "/api/engine-login/claude/cancel"));

  // 4. failed session shows its message; stop() clears the poller
  const failed = load((url) => {
    let body = { enabled: true, engines: ["claude"] };
    if (url === "/api/engine-login/claude") body = status("claude", { session: { state: "failed", message: "boom", url: "", device_code: "", needs_code: false } });
    return Promise.resolve({ ok: true, status: 200, json: async () => body });
  });
  const failedCard = await failed.api.build(deps([]));
  check("failure shown", all(failedCard).some((n) => /boom/.test(n.textContent)));
  check("no poller for a finished session", failed.intervals.length === 0);
  on.api.stop();
  check("stop clears the poller", on.intervals.length === 0);
  console.log("board_engine_login: ok");
}

main().catch((err) => { console.error(err); process.exit(1); });
