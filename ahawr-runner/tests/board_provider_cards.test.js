// Node test for board_provider_cards.js (provider tiles and icons).
// Run: node tests/board_provider_cards.test.js
"use strict";
const assert = require("assert");
const cards = require("../src/ahawr_runner/board_provider_cards.js");

const el = (tag, props, children) => ({ tag, ...props, children: [...children], handlers: {},
  appendChild(c) { this.children.push(c); }, addEventListener(type, fn) { this.handlers[type] = fn; } });
const L = (key, en) => en;
const walk = (n) => [n, ...n.children.flatMap(walk)];
const text = (n) => walk(n).map((x) => x.textContent || "").join("\n");
const provider = (name, base_url, extra) => ({ name, base_url, api_type: "anthropic", enabled: true,
  key_state: { has_key: false }, ...extra });

assert.strictEqual(cards.markOf(provider("anthropic", "https://api.anthropic.com")), "claude");
assert.strictEqual(cards.markOf(provider("openrouter", "https://openrouter.ai/api")), "openrouter");
assert.strictEqual(cards.markOf(provider("mine", "http://localhost:1")), "");
// a provider that speaks the Anthropic API elsewhere does not take the Claude sign-in
assert.strictEqual(cards.engineOf(provider("openrouter", "https://openrouter.ai/api")), "");

const own = "data:image/png;base64,AAAA";
const img = walk(cards.iconNode(provider("strata", "http://s:1", { icon: own }), el)).find((n) => n.tag === "img");
assert.strictEqual(img.src, own);

const opened = [];
const slots = { claude: el("div", { textContent: "claude-slot" }, []), codex: el("div", { textContent: "codex-slot" }, []) };
const grid = cards.grid({ L, el, slots, add: () => opened.push(""), open: (name) => opened.push(name),
  providers: [provider("anthropic", "https://api.anthropic.com"), provider("mine", "http://localhost:1")] });
// the two sign-ins come first, side by side, before the key providers
const [first, codex, second, add] = grid.children;
assert.ok(text(first).includes("claude-slot") && !text(first).includes("no key"));
assert.ok(text(second).includes("no key") && !text(second).includes("slot"));
assert.ok(text(codex).includes("codex") && text(codex).includes("codex-slot"));
assert.ok(text(first).includes("claudecode") && !text(first).includes("anthropic"));
walk(first).find((n) => n.textContent === "Settings").handlers.click();
add.handlers.click();
assert.deepStrictEqual(opened, ["anthropic", ""]);

// a sign-in without a record offers Settings, which makes the account record
const made = [];
const bare = cards.grid({ L, el, slots: { codex: slots.codex }, providers: [], add: () => {}, open: () => {},
  setup: (account) => made.push(account) });
walk(bare.children[0]).find((n) => n.textContent === "Settings").handlers.click();
assert.strictEqual(made[0].name, "codex");
assert.ok(cards.isAccount(made[0]) && !cards.isAccount(provider("mine", "http://localhost:1")));
// the runner knows the account by the same address
const route = require("fs").readFileSync(require("path").join(__dirname, "..", "src", "ahawr_runner", "engine_route.py"), "utf8");
assert.ok(route.includes(made[0].base_url));

const ui = { L };
assert.strictEqual(cards.iconProblem({ type: "image/svg+xml", size: 10 }, ui), "");
assert.notStrictEqual(cards.iconProblem({ type: "image/gif", size: 10 }, ui), "");
assert.notStrictEqual(cards.iconProblem({ type: "image/png", size: 129 * 1024 }, ui), "");
// the brand marks are the ones the dashboard header draws
const dashboard = require("fs").readFileSync(require("path").join(__dirname, "..", "src", "ahawr_runner", "dashboard.html"), "utf8");
for (const [name, d] of Object.entries(cards.BRAND_PATHS)) {
  assert.ok(dashboard.includes('<path d="' + d + '"/>'), name + " differs from dashboard.html");
}
console.log("board_provider_cards: ok");

// a form opened while the sign-in state loads is not redrawn over what was typed
const view = require("fs").readFileSync(require("path").join(__dirname, "..", "src", "ahawr_runner", "board_providers_view.js"), "utf8");
assert.ok(/await buildLoginSlots\(\);[\s\S]{0,300}?if \(state\.form\) return;/.test(view));
