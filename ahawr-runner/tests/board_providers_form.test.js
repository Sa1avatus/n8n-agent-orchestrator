// Node test for board_providers_form.js (provider add/edit form, key field, models table).
// Run: node --test tests/board_providers_form.test.js
//
// Proves:
//   1. the pure helpers: a blank key gives no body, prices parse or stay as text,
//      capability JSON is parsed or reported, the worker and LiteLLM notes, the changed fields;
//   2. the key field is write-only: the key is sent once to PUT .../key, the input is
//      cleared after the request is sent, and a key echoed in the response is never shown;
//   3. a save with a version conflict (409) goes to notify and reloads, and nothing is written;
//   4. the engine select lists the engines of the provider answer, and with no engine list in
//      the answer it lists only the engine of the row (an older runner still works), applying a
//      template whose engine the runner lists sets the select without a TypeError and adds no
//      option twice, a template engine the runner's list does not have is not selected at all
//      (applyTemplate checks it against the options the API put into the select) and its
//      compatibility error is the visible note next to the Engine select built from the
//      prov.engine.mismatch key, a runner-unavailable engine list shows the loading reason
//      instead of an empty select, the select hands its .options as a browser-style
//      HTMLOptionsCollection (length and indexing, no Array methods) and applying a template
//      over that collection still sets the engine with no .some TypeError, and the options of
//      the select the view renders from the API answer match the engine list of that answer;
//   5. the cli spec block is rendered only for the cli engine, the mapper field only for the
//      jsonl output mode, the spec the block builds has the flat shape validate_cli_spec of
//      cli_engine_spec.py reads, and a save whose engine the registry does not have reaches
//      the server, whose message with the registered names is the notice;
//   6. the save of the form goes through providerWrite of board_providers_view.js, which
//      carries the X-AHAWR-Dashboard: 1 header;
//   7. the opencode template option shows the label of prov.opencode.label, and the hint
//      element of the applied template carries data-template for the browser scenario; the
//      row exists only when the server answer lists it (the opencode_engine flag), so a
//      list without it renders nothing opencode;
//   8. the opencodestrata hint of the applied row comes from prov.opencode.strata.hint and
//      prov.opencode.model_format, not from the raw hint of the template row.

"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const test = require("node:test");

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const I18N_JS = path.join(SRC, "board_i18n.js");
const PROVIDERS_JS = path.join(SRC, "board_providers.js");
const FORM_JS = path.join(SRC, "board_providers_form.js");
const VIEW_JS = path.join(SRC, "board_providers_view.js");
const SECRET = "sk-SECRET-1234";

function check(name, cond) {
  if (!cond) throw new Error(`${name} failed`);
}

function makeNode(tag) {
  const node = { tag, children: [], handlers: {}, attributes: {}, appendChild(c) { node.children.push(c); },
    addEventListener(type, fn) { node.handlers[type] = fn; },
    setAttribute(name, value) { node.attributes[name] = String(value); },
    getAttribute(name) { return node.attributes[name]; } };
  let text = "";
  Object.defineProperty(node, "textContent", {
    get: () => text,
    set: (v) => { text = String(v); node.children.length = 0; },
  });
  if (tag === "select") selectValue(node);
  return node;
}

function allNodes(root) {
  const out = [];
  const walk = (n) => { out.push(n); n.children.forEach(walk); };
  walk(root);
  return out;
}

function buttons(root, label) {
  return allNodes(root).filter((n) => n.tag === "button" && n.textContent === label);
}

// A browser select takes its value from the selected option; this fake does the same.
// The fake exposes .options as the HTMLOptionsCollection a browser select has: .length and
// indexing but no Array methods, so only Array.from(options) can iterate it, exactly like
// the form code reads inputs.engine.options. Returning a plain Array would hide the .some
// TypeError the Array.from guard prevents in the browser.
function selectValue(node) {
  const pick = () => node.children.find((o) => o.selected) || node.children[0] || { value: "" };
  Object.defineProperty(node, "options", {
    get: () => {
      const collection = { length: node.children.length };
      node.children.forEach((child, index) => { collection[index] = child; });
      return collection;
    },
  });
  Object.defineProperty(node, "value", {
    get: () => pick().value,
    set: (v) => node.children.forEach((o) => { o.selected = o.value === v; }),
  });
}

function reply(payload, ok = true, status = ok ? 200 : 409) {
  return Promise.resolve({ ok, status, payload, json: async () => payload });
}

// Like providerWrite in board_providers_view.js: a failed response throws with its status.
function unwrapped(response) {
  if (!response.ok) {
    const err = new Error(response.payload.error.message);
    err.status = response.status;
    throw err;
  }
  return response.payload;
}

const L = (key, en, params) => en.replace(/\{(\w+)\}/g, (m, name) =>
  (params && params[name] !== undefined ? String(params[name]) : m));

const PROVIDER = {
  name: "alpha", label: "alpha", api_type: "anthropic", base_url: "https://a.example",
  enabled: true, notes: "", version: "v1",
  key_state: { has_key: false, set_at: null },
  models: [{
    model: "m1", alias: "", version: "mv1", supports_thinking: false,
    price_input_per_mtok_usd: null, price_output_per_mtok_usd: null,
    api_type: null, capability_overrides: null, probe_result: null,
  }],
};

function load() {
  const calls = [];
  const confirms = [];
  const sandbox = {
    console,
    URL,
    confirm: (text) => { confirms.push(text); return sandbox.answer; },
    answer: true,
    calls,
    confirms,
  };
  sandbox.globalThis = sandbox;
  // the browser gets BoardDefaults from board_defaults.js; the sandbox gets the same object
  sandbox.BoardDefaults = require(path.join(SRC, "board_defaults.js"));
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(PROVIDERS_JS, "utf8"), sandbox, { filename: PROVIDERS_JS });
  vm.runInContext(fs.readFileSync(FORM_JS, "utf8"), sandbox, { filename: FORM_JS });
  return sandbox;
}

function uiFor(respond) {
  const notes = [];
  const reloads = [];
  const ui = {
    L,
    el: (tag, props, children) => {
      const node = makeNode(tag);
      Object.assign(node, props);
      for (const child of children) node.appendChild(child);
      return node;
    },
    keyText: (keyState) => (keyState.has_key ? "key set" : "no key"),
    write: (method, url, body) => {
      const snapshot = { method, url, body: JSON.parse(JSON.stringify(body)) };
      ui.calls.push(snapshot);
      return respond(method, url, body, ui).then(unwrapped);
    },
    notify: (text) => notes.push(text),
    reload: () => { reloads.push(true); },
    edit: () => {},
    close: () => {},
    calls: [],
  };
  return { ui, notes, reloads };
}

// The whole page, as the dashboard loads it: board_providers.js, then the form, then the view
// whose providerWrite sends the requests the form asks for. Every fetch is recorded, headers
// included, so the save can be checked against the dashboard header.
function loadPage(provider, engines) {
  const calls = [];
  const notices = [];
  const board = makeNode("div");
  const sandbox = {
    console,
    URL,
    module: { exports: {} },
    document: {
      createElement: makeNode,
      getElementById: (id) => (id === "board" ? board : null),
      body: makeNode("body"),
    },
    confirm: () => true,
    BoardDnd: { showNotice: (text) => notices.push(text) },
    fetch: (url, opts = {}) => {
      const method = opts.method || "GET";
      calls.push({
        method, url, headers: opts.headers || {},
        body: opts.body ? JSON.parse(opts.body) : undefined,
      });
      if (method === "GET" && url === "/api/board/providers") return reply({ providers: [provider], engines });
      if (method === "GET" && url === "/api/board/providers/import-from-env") return reply({ proposals: [] });
      if (method === "GET" && url === "/api/board/providers/templates") return reply({ templates: [] });
      if (method === "PUT" && url === "/api/board/providers/alpha") {
        return reply(JSON.parse(opts.body).dry_run ? { changed: true, diff: {} } : { provider });
      }
      return reply({ error: { message: "unexpected " + method + " " + url } }, false, 400);
    },
  };
  sandbox.globalThis = sandbox;
  sandbox.BoardDefaults = require(path.join(SRC, "board_defaults.js"));
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(I18N_JS, "utf8"), sandbox, { filename: I18N_JS });
  vm.runInContext(fs.readFileSync(PROVIDERS_JS, "utf8"), sandbox, { filename: PROVIDERS_JS });
  sandbox.BoardProviders = sandbox.module.exports;
  vm.runInContext(fs.readFileSync(FORM_JS, "utf8"), sandbox, { filename: FORM_JS });
  sandbox.BoardProvidersForm = sandbox.module.exports;
  vm.runInContext(fs.readFileSync(VIEW_JS, "utf8"), sandbox, { filename: VIEW_JS });
  return { view: sandbox.module.exports, board, calls, notices };
}

test("the pure helpers: key body, prices, capability JSON, notes, changes", () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const P = sandbox.BoardProviders;

  check("blank key gives no body", F.keyBody("   ") === null);
  check("key body is the key", JSON.stringify(F.keyBody(SECRET)) === JSON.stringify({ key: SECRET }));
  check("price parses", F.numberOrText("1.5") === 1.5);
  check("blank price is null", F.numberOrText("") === null);
  check("bad price stays text for the server", F.numberOrText("abc") === "abc");
  const bad = F.modelFieldsFrom({ alias: "", price_input: "", price_output: "", supports_thinking: false,
    api_type: "", capabilities: "{not json" });
  check("bad capability JSON is reported", typeof bad.error === "string" && !bad.fields);
  const good = F.modelFieldsFrom({ alias: "a", price_input: "2", price_output: "", supports_thinking: true,
    api_type: "", capabilities: '{"tools": false}' });
  check("capability JSON parsed", good.fields.capability_overrides.tools === false);
  check("blank API type is inherit", good.fields.api_type === null);
  const plain = F.modelNotes(PROVIDER, PROVIDER.models[0]);
  check("anthropic model: no worker warning", plain.noWorker === false);
  check("anthropic model: synced", plain.notSynced === false);
  const litellm = F.modelNotes({ ...PROVIDER, api_type: "openai-chat" }, PROVIDER.models[0]);
  check("LiteLLM route: not synced", litellm.notSynced === true);
  const noTools = F.modelNotes(PROVIDER, { ...PROVIDER.models[0], capability_overrides: { tools: false } });
  check("tools false: not usable as a Worker", noTools.noWorker === true);
  const probed = F.modelNotes(PROVIDER, { ...PROVIDER.models[0], probe_result: { worker_warning: "no_tools" } });
  check("probe warning: not usable as a Worker", probed.noWorker === true);
  const changed = F.modelChanges(PROVIDER.models[0], { alias: "b", supports_thinking: false });
  check("only the changed alias is listed", Object.keys(changed).join() === "alias");
  check("diff shows before and after", F.diffText(changed) === 'alias: "" -> "b"');
  check("types known", P.getApiType("anthropic").id === "anthropic");
  const tpl = F.templateFields({ name: "ollama", base_url: "http://localhost:11434/v1",
    api_type: "openai-chat", hint: "local server", verified: false });
  check("template fields carry the prefilled values", JSON.stringify(tpl) === JSON.stringify({
    name: "ollama", label: "ollama", base_url: "http://localhost:11434/v1", api_type: "openai-chat",
  }));
});

test("the key field is write-only: sent once, cleared after sending, never shown", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui, notes, reloads } = uiFor((method, url) => {
    if (method === "PUT" && url.endsWith("/key")) {
      return reply({ key_state: { has_key: true, set_at: "2026-10-26T00:00:00Z" }, key: SECRET });
    }
    return reply({ error: { message: "unexpected" } }, false);
  });
  const root = F.build(PROVIDER, ui);
  const input = allNodes(root).find((n) => n.tag === "input" && n.type === "password");
  check("key input is a password field", input !== undefined);
  input.value = SECRET;
  let valueWhenSent = null;
  const originalWrite = ui.write;
  ui.write = (method, url, body) => {
    valueWhenSent = input.value;
    return originalWrite(method, url, body);
  };
  await buttons(root, "Save key")[0].handlers.click();
  check("key sent once to the key route", ui.calls.length === 1 && ui.calls[0].url.endsWith("/alpha/key"));
  check("key body carries the key", ui.calls[0].body.key === SECRET);
  check("key still in the input when the request is sent", valueWhenSent === SECRET);
  check("key input cleared after send", input.value === "");
  check("reload after saving the key", reloads.length === 1);
  const shown = allNodes(root).map((n) => n.textContent).join("\n") + notes.join("\n");
  check("echoed key never shown", !shown.includes(SECRET));
});

test("a save with a version conflict notifies, reloads and writes nothing", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui, notes, reloads } = uiFor((method, url, body) => {
    if (method === "PUT" && body.dry_run) return reply({ error: { message: "conflict" } }, false, 409);
    return reply({ error: { message: "unexpected" } }, false);
  });
  const root = F.build(PROVIDER, ui);
  const selects = allNodes(root).filter((n) => n.tag === "select");
  selects[0].value = "anthropic";
  await buttons(root, "Save")[0].handlers.click();
  check("conflict reported through notify", notes.length === 1 && notes[0].includes("Version conflict"));
  check("conflict reloads the page", reloads.length === 1);
  check("nothing written after the conflict", ui.calls.every((c) => c.body.dry_run === true));
  check("no confirm asked on a conflict", sandbox.confirms.length === 0);
});

test("applying a template prefills the new-provider form", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const templates = [
    { name: "deepseek", base_url: "https://api.deepseek.com/v1", api_type: "openai-chat",
      hint: "vendor OpenAI-compatible endpoint; auth not checked", verified: false },
    { name: "anthropic-direct", base_url: "https://api.anthropic.com", api_type: "anthropic",
      hint: "verified by the runner", verified: true },
  ];
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.templates = templates;
  const root = F.build(null, ui);
  const inputOf = (labelText) => {
    const lab = allNodes(root).find((n) => n.tag === "label" &&
      n.children.some((c) => c.tag === "span" && c.textContent === labelText));
    return lab.children.find((n) => n.tag === "input");
  };
  const inputs = {
    name: inputOf("Name"),
    label: inputOf("Label"),
    api_type: allNodes(root).find((n) => n.tag === "select" && !n.children.some((o) => o.value === "")),
    base_url: inputOf("Base URL"),
  };
  const hint = allNodes(root).find((n) => n.tag === "p" && n.className === "bvprov-template-hint");
  const apply = buttons(root, "Apply")[0];
  const select = allNodes(root).find((n) => n.tag === "select" && n.children[0].value === "");
  check("the template select has one option per template", select.children.length === 3);
  select.value = "deepseek";
  await apply.handlers.click();
  check("apply prefills the name", inputs.name.value === "deepseek");
  check("apply prefills the label", inputs.label.value === "deepseek");
  check("apply prefills the base URL", inputs.base_url.value === "https://api.deepseek.com/v1");
  check("apply prefills the API type", inputs.api_type.value === "openai-chat");
  check("the LiteLLM note is shown for the type", allNodes(root).some((n) => n.textContent.includes("LiteLLM")));
  check("the hint is shown", hint.textContent.includes("vendor OpenAI-compatible endpoint"));
  check("the template is marked unverified", hint.textContent.includes("unverified"));
  select.value = "anthropic-direct";
  await apply.handlers.click();
  check("a verified template shows no unverified mark", !hint.textContent.includes("unverified"));
  check("the extra-fields note replaces the LiteLLM note",
    allNodes(root).some((n) => n.textContent.includes("anthropic-version")));
  check("no write on applying a template", ui.calls.length === 0);
});

test("the opencode template row shows its label and hint through L", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.templates = [
    { name: "deepseek", base_url: "https://api.deepseek.com/v1", api_type: "openai-chat",
      hint: "vendor OpenAI-compatible endpoint", verified: false },
    { name: "opencode", base_url: "", api_type: "openai-chat", engine: "cli",
      hint: "cli engine technical note", verified: false },
  ];
  const root = F.build(null, ui);
  const select = allNodes(root).find((n) => n.tag === "select" && n.children[0].value === "");
  check("the opencode option carries the label of the i18n key",
    select.children.some((o) => o.value === "opencode" && o.textContent === "OpenCode (experimental)"));
  check("a plain template keeps its name as option text",
    select.children.some((o) => o.value === "deepseek" && o.textContent === "deepseek"));
  const hint = allNodes(root).find((n) => n.tag === "p" && n.className === "bvprov-template-hint");
  select.value = "opencode";
  await buttons(root, "Apply")[0].handlers.click();
  check("the hint element matches the browser selector [data-template=\"opencode\"]",
    hint.getAttribute("data-template") === "opencode");
  check("the hint is the experimental text of the i18n key",
    hint.textContent.includes("Experimental: the opencode template runs the OpenCode CLI"));
  check("the raw hint of the row is replaced by the L text",
    !hint.textContent.includes("cli engine technical note"));
  check("the unverified mark is still appended", hint.textContent.includes("unverified"));
});

// The server lists the opencode row only while the opencode_engine flag is on
// (available_templates in provider_registry.py); ui.templates is that answer.
test("opencode: a server template list without the row renders nothing opencode", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.templates = [
    { name: "deepseek", base_url: "https://api.deepseek.com/v1", api_type: "openai-chat",
      hint: "vendor OpenAI-compatible endpoint", verified: false },
    { name: "anthropic-direct", base_url: "https://api.anthropic.com", api_type: "anthropic",
      hint: "verified by the runner", verified: true },
  ];
  const root = F.build(null, ui);
  const select = allNodes(root).find((n) => n.tag === "select" && n.children[0].value === "");
  check("no opencode option is built without the row",
    !select.children.some((o) => o.value === "opencode"));
  for (const template of ui.templates) {
    select.value = template.name;
    await buttons(root, "Apply")[0].handlers.click();
  }
  check("no element carries data-template=\"opencode\"",
    !allNodes(root).some((n) => n.getAttribute("data-template") === "opencode"));
  check("the hint of the last applied template carries its own name",
    allNodes(root).find((n) => n.className === "bvprov-template-hint").getAttribute("data-template")
      === "anthropic-direct");
  check("the opencode label text is never rendered",
    !allNodes(root).map((n) => n.textContent).join("\n").includes("OpenCode"));
});

test("opencode: with the row listed, the label of L is rendered", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  // ui.L records every key it is asked for: the label must come from the opencode key.
  const labelKeys = [];
  ui.L = (key, en) => { labelKeys.push(key); return en; };
  ui.templates = [
    { name: "deepseek", base_url: "https://api.deepseek.com/v1", api_type: "openai-chat",
      hint: "vendor OpenAI-compatible endpoint", verified: false },
    { name: "opencode", base_url: "", api_type: "openai-chat", engine: "cli",
      hint: "cli engine technical note", verified: true },
  ];
  const root = F.build(null, ui);
  const select = allNodes(root).find((n) => n.tag === "select" && n.children[0].value === "");
  const option = select.children.find((o) => o.value === "opencode");
  check("the listed row is offered as an option", option !== undefined);
  check("the option label is requested from L with the prov.opencode.label key",
    labelKeys.includes("prov.opencode.label"));
  check("the option text is the label of the key, not the raw row name",
    option.textContent === "OpenCode (experimental)");
  select.value = "opencode";
  buttons(root, "Apply")[0].handlers.click();
  const hint = allNodes(root).find((n) => n.className === "bvprov-template-hint");
  check("the applied hint is tagged for the browser selector",
    hint.getAttribute("data-template") === "opencode");
  check("the hint of the row goes through the prov.opencode.hint key",
    labelKeys.includes("prov.opencode.hint"));
  check("the hint text is the experimental text of the key, not the raw hint of the row",
    hint.textContent.includes("Experimental: the opencode template runs the OpenCode CLI")
      && !hint.textContent.includes("cli engine technical note"));
});

test("opencodestrata: the hint and the model-format text come from L", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  // ui.L records every key it is asked for: the strata row must ask for its own keys.
  const labelKeys = [];
  ui.L = (key, en) => { labelKeys.push(key); return en; };
  ui.templates = [
    { name: "opencodestrata", base_url: "", api_type: "openai-chat", engine: "cli",
      hint: "raw strata hint of the template row", verified: false },
  ];
  const root = F.build(null, ui);
  const select = allNodes(root).find((n) => n.tag === "select" && n.children[0].value === "");
  const option = select.children.find((o) => o.value === "opencodestrata");
  check("the strata row is offered with its plain name", option.textContent === "opencodestrata");
  select.value = "opencodestrata";
  buttons(root, "Apply")[0].handlers.click();
  const hint = allNodes(root).find((n) => n.className === "bvprov-template-hint");
  check("the strata hint is requested with the prov.opencode.strata.hint key",
    labelKeys.includes("prov.opencode.strata.hint"));
  check("the model-format text is requested with the prov.opencode.model_format key",
    labelKeys.includes("prov.opencode.model_format"));
  check("the hint is the text of the keys, not the raw hint of the row",
    hint.textContent.includes("the same OpenCode CLI spec as the opencode row above")
      && hint.textContent.includes("provider/model; the provider part comes from the operator")
      && !hint.textContent.includes("raw strata hint of the template row"));
  check("the pinned tail of the strata hint still ends with the unverified mark",
    hint.textContent.endsWith("applies here too unverified"));
});

test("the engine options follow the engine list of the provider answer", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const P = sandbox.BoardProviders;
  const engines = ["claude", "codex", "cli", "hermes"];
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.engines = engines;
  const root = F.build(PROVIDER, ui);
  const engine = allNodes(root).find((n) => n.tag === "select" && n.id === "prov-engine");
  check("one option per engine of the answer",
    engine.children.map((o) => o.value).join() === engines.join());
  const ids = allNodes(root).map((n) => n.id);
  const specKeys = P.CLI_SPEC_FIELDS.map((f) => f.key);
  check("every cli spec field has a stable id", specKeys.length === 8
    && specKeys.every((key) => ids.includes("prov-cli-" + key)));
  check("the api type stays the first select",
    allNodes(root).filter((n) => n.tag === "select")[0].id !== "prov-engine");
});

test("without the engine list the select keeps only the engine of the row", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  const root = F.build({ ...PROVIDER, engine: "codex" }, ui);
  const engine = allNodes(root).find((n) => n.tag === "select" && n.id === "prov-engine");
  check("the engine of the row is the only option",
    engine.children.map((o) => o.value).join() === "codex");
  const fresh = F.build(null, ui);
  const blank = allNodes(fresh).find((n) => n.tag === "select" && n.id === "prov-engine");
  check("a new provider with no engine list gets no hand-listed options",
    blank.options.length === 0
    && !["claude", "codex", "hermes", "cli"].some((name) =>
      Array.from(blank.options).some((option) => option.value === name)));
});

test("the engine set by a template is read back through select.options", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.engines = ["claude", "cli"]; // the list has the engine of the template, so it is applied
  ui.templates = [{ name: "opencode", base_url: "", api_type: "openai-chat", engine: "cli",
    hint: "cli engine technical note", verified: true }];
  ui.template = "opencode";
  const root = F.build(null, ui);
  const engine = allNodes(root).find((n) => n.tag === "select" && n.id === "prov-engine");
  check("the engine of the template is listed in select.options",
    Array.from(engine.options).some((o) => o.value === "cli"));
  check("the select value is the engine of the template", engine.value === "cli");
  const apply = buttons(root, "Apply")[0];
  apply.handlers.click();
  check("applying twice does not add the engine option again",
    engine.children.filter((o) => o.value === "cli").length === 1);
});

// the compatibility error of a template engine the runner's engine list does not have
test("a template engine the runner does not list shows a note, not a silent pick", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.engines = ["claude", "codex"];
  ui.templates = [{ name: "opencode", base_url: "", api_type: "openai-chat", engine: "cli",
    hint: "cli engine technical note", verified: true }];
  const root = F.build(null, ui);
  const note = allNodes(root).find((n) => String(n.className) === "bad bvprov-engine-note");
  const engine = allNodes(root).find((n) => n.tag === "select" && n.id === "prov-engine");
  const templateSelect = allNodes(root).find((n) => n.tag === "select" && n.children[0].value === "");
  check("no note before a template is applied", note !== undefined && note.textContent === "");
  templateSelect.value = "opencode";
  await buttons(root, "Apply")[0].handlers.click();
  check("the note names the requested engine and the engines the runner has",
    note.textContent.includes("cli") && note.textContent.includes("claude, codex")
      && note.textContent.includes("not in the engine list"));
  check("the select does not carry the engine the runner does not list",
    engine.value === "claude" && !Array.from(engine.options).some((option) => option.value === "cli"));
  engine.value = "claude";
  engine.handlers.change();
  check("picking a listed engine clears the note", note.textContent === "");
});

test("the runner-unavailable engine list shows the loading reason, not an empty select", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.engines = [];
  ui.enginesError = "engine 'cli' is not registered: the runner did not answer";
  const root = F.build(null, ui);
  const note = allNodes(root).find((n) => String(n.className) === "bad bvprov-engine-note");
  const engine = allNodes(root).find((n) => n.tag === "select" && n.id === "prov-engine");
  check("the reason is visible next to the Engine select",
    note.textContent.includes("The engine list did not load")
      && note.textContent.includes("the runner did not answer"));
  check("the Engine select is still rendered for the operator", Boolean(engine));
  check("no engine is hand-listed as a fallback", engine.children.length === 0);
});

test("a template engine applied while the list did not load keeps the loading reason", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.engines = [];
  ui.enginesError = "the runner did not answer";
  ui.templates = [{ name: "opencode", base_url: "", api_type: "openai-chat", engine: "cli",
    hint: "cli engine technical note", verified: true }];
  ui.template = "opencode";
  const root = F.build(null, ui);
  const note = allNodes(root).find((n) => String(n.className) === "bad bvprov-engine-note");
  check("the loading reason survives the applied template engine",
    note.textContent.includes("The engine list did not load")
      && !note.textContent.includes("not in the engine list"));
});

// the engine path of providerFields fixed by T010: the committed HEAD has no Engine select
// at all, so this test fails there: applyTemplate hits a missing inputs.engine (a TypeError),
// which is exactly the fixed line 613 path.
test("a template engine the runner lists sets the select without a TypeError", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.engines = ["claude", "codex", "cli"];
  ui.templates = [{ name: "opencode", base_url: "", api_type: "openai-chat", engine: "cli",
    hint: "cli engine technical note", verified: true }];
  const root = F.build(null, ui);
  const engine = allNodes(root).find((n) => n.tag === "select" && n.id === "prov-engine");
  const note = allNodes(root).find((n) => String(n.className) === "bad bvprov-engine-note");
  const templateSelect = allNodes(root).find((n) => n.tag === "select" && n.children[0].value === "");
  templateSelect.value = "opencode";
  // setEngine reads inputs.engine.options here: a missing select throws a TypeError
  await buttons(root, "Apply")[0].handlers.click();
  check("the select value is the engine of the applied template", engine.value === "cli");
  check("the engine the runner already lists is not added a second time",
    Array.from(engine.options).filter((option) => option.value === "cli").length === 1);
  check("no compatibility note for an engine the runner list has", note.textContent === "");
  check("the cli spec block opens for the applied cli engine",
    allNodes(root).find((n) => n.id === "prov-cli-spec").hidden === false);
});

// in the browser the options of a select are an HTMLOptionsCollection, not an Array: it has
// .length and indexing but no .some, so applyTemplate can only find the engine of a template
// through Array.from(inputs.engine.options) (line 583 of board_providers_form.js). The fake
// select above returns exactly that shape; this test feeds the collection and pins that
// applying a template whose engine it lists completes without a TypeError.
test("the select hands its options as a collection, and apply sets a present engine without a TypeError", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.engines = ["claude", "codex", "cli"];
  ui.templates = [{ name: "opencode", base_url: "", api_type: "openai-chat", engine: "cli",
    hint: "cli engine technical note", verified: true }];
  const root = F.build(null, ui);
  const engine = allNodes(root).find((n) => n.tag === "select" && n.id === "prov-engine");
  check("the Engine select hands .options as a length-indexed collection, not an Array",
    !Array.isArray(engine.options) && engine.options.length === ui.engines.length
      && engine.options[0].value === "claude" && engine.options[2].value === "cli");
  check("the collection has no .some, so the guard must read it through Array.from",
    typeof engine.options.some !== "function");
  const note = allNodes(root).find((n) => String(n.className) === "bad bvprov-engine-note");
  const templateSelect = allNodes(root).find((n) => n.tag === "select" && n.children[0].value === "");
  templateSelect.value = "opencode";
  let thrown = null;
  try {
    await buttons(root, "Apply")[0].handlers.click();
  } catch (error) {
    thrown = error;
  }
  check("applyTemplate over the collection completes without a TypeError", thrown === null);
  check("the engine the collection lists becomes the select value", engine.value === "cli");
  check("the engine from the collection is not appended to the select again",
    engine.children.filter((option) => option.value === "cli").length === 1);
  check("no compatibility note for an engine the collection already has", note.textContent === "");
});

// the exact text of the prov.engine.mismatch key added in T012 for a template engine the
// runner-provided options do not have
test("the mismatch note for an applied template engine is the text of the prov.engine.mismatch key", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  const askedKeys = [];
  const plainL = ui.L;
  ui.L = (key, en, params) => { askedKeys.push(key); return plainL(key, en, params); };
  ui.engines = ["claude", "codex"]; // "cli" is not in the runner-provided options
  ui.templates = [{ name: "opencode", base_url: "", api_type: "openai-chat", engine: "cli",
    hint: "cli engine technical note", verified: true }];
  const root = F.build(null, ui);
  const engine = allNodes(root).find((n) => n.tag === "select" && n.id === "prov-engine");
  const note = allNodes(root).find((n) => String(n.className) === "bad bvprov-engine-note");
  const templateSelect = allNodes(root).find((n) => n.tag === "select" && n.children[0].value === "");
  templateSelect.value = "opencode";
  await buttons(root, "Apply")[0].handlers.click();
  check("the note is asked from L with the prov.engine.mismatch key",
    askedKeys.includes("prov.engine.mismatch"));
  check("the note text is the key text with the engine and the known engines filled in",
    note.textContent === "Engine cli from the template is not in the engine list of the runner"
      + " (claude, codex); the save of cli is refused until the runner registers it.");
  check("the unknown engine is not added to the select options at all",
    Array.from(engine.options).filter((option) => option.value === "cli").length === 0);
  check("the select keeps the engine list of the answer instead of the template engine",
    engine.value === "claude");
});

// the Engine select the view renders from the API answer offers exactly the engines of that
// answer: no hand-listed fallback options
test("the engine options of the rendered page match the engine list of the API answer", async () => {
  const engines = ["claude", "codex", "cli"];
  const { view, board, calls } = loadPage({ ...PROVIDER, engine: "cli" }, engines);
  await view.open();
  const engine = allNodes(board).find((n) => n.tag === "select" && n.id === "prov-engine");
  check("the engine list came from the providers GET",
    calls.some((c) => c.method === "GET" && c.url === "/api/board/providers"));
  check("one option per engine of the answer, in the order of the answer",
    Array.from(engine.options).map((option) => option.value).join() === engines.join());
  check("the engine of the row is selected in the rendered select", engine.value === "cli");
});

test("the cli spec block is rendered only for the engine cli", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui } = uiFor(() => reply({ error: { message: "unexpected" } }, false));
  ui.engines = ["claude", "codex", "cli", "hermes"];
  const root = F.build(PROVIDER, ui);
  const engine = allNodes(root).find((n) => n.tag === "select" && n.id === "prov-engine");
  const panel = allNodes(root).find((n) => n.id === "prov-cli-spec");
  check("the cli spec is hidden when the engine is not cli", panel.hidden === true);
  engine.value = "claude";
  engine.handlers.change();
  check("the cli fields are hidden for the claude engine", panel.hidden === true);
  engine.value = "cli";
  engine.handlers.change();
  check("the cli fields are shown for the cli engine", panel.hidden === false);
  engine.value = "codex";
  engine.handlers.change();
  check("the cli spec is hidden again when the engine changes", panel.hidden === true);
});

test("the block the form builds is the flat spec validate_cli_spec reads", () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const text = F.readCliSpec({
    argv: { value: "opencode run\n\n--model {model}\n" },
    prompt_mode: { value: "stdin" },
    resume_flag: { value: " --session {session} " },
    stop_signal: { value: "SIGTERM" },
    grace_seconds: { value: "15" },
    exit_codes: { value: "143: transient\nbad line\n42: permanent\n" },
    output_mode: { value: "text" },
    jsonl_mapper: { value: "opencode_events" },
  });
  check("argv is the list of the non-blank lines",
    JSON.stringify(text.argv) === JSON.stringify(["opencode run", "--model {model}"]));
  check("a blank or class-less exit-code line is dropped",
    JSON.stringify(text.exit_codes) === JSON.stringify({ 143: "transient", 42: "permanent" }));
  check("grace seconds is sent as a number", text.grace_seconds === 15);
  check("the mapper name is not sent for text output", !Object.hasOwn(text, "jsonl_mapper"));
  const jsonl = F.readCliSpec({
    argv: { value: "opencode run" },
    prompt_mode: { value: "argument" },
    resume_flag: { value: "--session {session}" },
    stop_signal: { value: "SIGINT" },
    grace_seconds: { value: "10" },
    exit_codes: { value: "143: transient" },
    output_mode: { value: "jsonl" },
    jsonl_mapper: { value: "opencode_events" },
  });
  check("jsonl output sends the mapper name", jsonl.jsonl_mapper === "opencode_events");
});

test("the mapper field shows only when the output mode is jsonl", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui, notes } = uiFor(() => reply(
    { status: "failed", error: { code: "bad_request", message: "engine 'cli' is not registered; registered engines: codex, hermes" } },
    false, 400,
  ));
  ui.engines = []; // no engine list in the answer (an older runner): nothing to check against
  ui.templates = [{ name: "opencode", base_url: "https://api.opencode.example/v1",
    api_type: "openai-chat", hint: "runs through the cli engine", verified: true,
    engine: "cli", argv: ["opencode", "run"], prompt_pass: "file", mapper: "opencode_events",
    stop_grace_seconds: 15, exit_codes: { 143: "transient" } }];
  const root = F.build(null, ui);
  const engine = allNodes(root).find((n) => n.tag === "select" && n.id === "prov-engine");
  const panel = allNodes(root).find((n) => n.id === "prov-cli-spec");
  const pick = (id) => allNodes(root).find((n) => n.id === id);
  const select = allNodes(root).find((n) => n.tag === "select" && n.children[0].value === "");
  select.value = "opencode";
  await buttons(root, "Apply")[0].handlers.click();
  check("the engine of the template is carried by the select", engine.value === "cli");
  check("the cli spec opens for the template engine", panel.hidden === false);
  const heading = allNodes(root).find((n) => n.tag === "h4" && n.className === "bvprov-cli-note");
  check("the block has its heading text",
    heading !== undefined && heading.textContent.includes("argv template"));
  check("the argv template is one line per item of the row",
    pick("prov-cli-argv").value === "opencode\nrun");
  check("an alias is read as the spec field", pick("prov-cli-prompt_mode").value === "file");
  check("the grace alias is read as grace_seconds",
    pick("prov-cli-grace_seconds").value === "15");
  check("the exit-code table is one line per code of the row",
    pick("prov-cli-exit_codes").value === "143: transient");
  check("a field the row does not have is blank", pick("prov-cli-resume_flag").value === "");
  const mapperField = allNodes(root).find((n) => n.tag === "label" &&
    n.children.some((child) => child.id === "prov-cli-jsonl_mapper"));
  check("the mapper field is hidden while the output mode is text", mapperField.hidden === true);
  pick("prov-cli-output_mode").value = "jsonl";
  pick("prov-cli-output_mode").handlers.change();
  check("the mapper field shows for jsonl output", mapperField.hidden === false);
  pick("prov-cli-output_mode").value = "text";
  pick("prov-cli-output_mode").handlers.change();
  check("the mapper field is hidden again for text output", mapperField.hidden === true);
  await buttons(root, "Save")[0].handlers.click();
  check("the save sends the engine instead of refusing it in the form",
    ui.calls.length === 1 && ui.calls[0].method === "POST" && ui.calls[0].body.engine === "cli");
  check("the notice shows the server message with the registered names",
    notes.length === 1 && notes[0] === "engine 'cli' is not registered; registered engines: codex, hermes");
});

test("a cli save sends the whole spec built from the block", async () => {
  const sandbox = load();
  const F = sandbox.BoardProvidersForm;
  const { ui, notes } = uiFor((method, url) => {
    if (method === "POST" && url === "/api/board/providers") {
      return reply({ provider: { name: "opencode-cli", version: "v1" } });
    }
    return reply({ error: { message: "unexpected" } }, false);
  });
  ui.engines = ["claude", "cli"];
  const root = F.build(null, ui);
  const pick = (id) => allNodes(root).find((n) => n.id === id);
  const inputOf = (labelText) => {
    const lab = allNodes(root).find((n) => n.tag === "label" &&
      n.children.some((c) => c.tag === "span" && c.textContent === labelText));
    return lab.children.find((n) => n.tag === "input");
  };
  inputOf("Name").value = "opencode-cli";
  inputOf("Base URL").value = "https://api.opencode.example/v1";
  const engine = pick("prov-engine");
  engine.value = "cli";
  engine.handlers.change();
  check("the cli block is open before the save", pick("prov-cli-spec").hidden === false);
  pick("prov-cli-argv").value = "opencode run\n--model {model}\n{prompt_file}";
  pick("prov-cli-prompt_mode").value = "file";
  pick("prov-cli-resume_flag").value = "--session {session}";
  pick("prov-cli-stop_signal").value = "SIGTERM";
  pick("prov-cli-grace_seconds").value = "10";
  pick("prov-cli-exit_codes").value = "143: transient\n42: permanent";
  await buttons(root, "Save")[0].handlers.click();
  const sent = ui.calls[0].body;
  check("the cli save sends the spec in the config JSON",
    sent.engine === "cli" && JSON.stringify(sent.argv) ===
      JSON.stringify(["opencode run", "--model {model}", "{prompt_file}"]) &&
    sent.prompt_mode === "file" && sent.resume_flag === "--session {session}" &&
    sent.stop_signal === "SIGTERM" && sent.grace_seconds === 10 &&
    JSON.stringify(sent.exit_codes) === JSON.stringify({ 143: "transient", 42: "permanent" }) &&
    sent.output_mode === "text");
  check("the saved notice comes from the server answer",
    notes.length === 1 && notes[0] === "Provider opencode-cli saved.");
});

test("the save request of the form carries the X-AHAWR-Dashboard: 1 header", async () => {
  const cliProvider = { ...PROVIDER, engine: "cli" };
  const { view, board, calls, notices } = loadPage(cliProvider, ["claude", "cli"]);
  await view.open();
  const pick = (id) => allNodes(board).find((n) => n.id === id);
  check("the cli row opens the cli spec block", pick("prov-cli-spec").hidden === false);
  pick("prov-cli-argv").value = "opencode run\n{prompt_file}";
  pick("prov-cli-prompt_mode").value = "file";
  pick("prov-cli-resume_flag").value = "--session {session}";
  pick("prov-cli-stop_signal").value = "SIGTERM";
  pick("prov-cli-grace_seconds").value = "12";
  pick("prov-cli-exit_codes").value = "143: transient";
  pick("prov-cli-output_mode").value = "jsonl";
  pick("prov-cli-output_mode").handlers.change();
  const mapperField = allNodes(board).find((n) => n.tag === "label" &&
    n.children.some((child) => child.id === "prov-cli-jsonl_mapper"));
  check("the mapper field is visible for the jsonl output of the saved spec", mapperField.hidden === false);
  pick("prov-cli-jsonl_mapper").value = "opencode_events";
  await buttons(board, "Save")[0].handlers.click();
  const writes = calls.filter((c) => c.method !== "GET");
  check("the save writes the dry-run preview and the confirmed save",
    writes.length === 2 && writes.every((c) => c.url === "/api/board/providers/alpha")
    && writes[0].body.dry_run === true && writes[1].body.dry_run === undefined);
  check("every save request carries the dashboard header",
    writes.every((c) => c.headers["X-AHAWR-Dashboard"] === "1"));
  check("the save sends the engine and the spec of the block",
    writes[1].body.engine === "cli" && JSON.stringify(writes[1].body.argv) ===
      JSON.stringify(["opencode run", "{prompt_file}"]) &&
    writes[1].body.grace_seconds === 12 &&
    JSON.stringify(writes[1].body.exit_codes) === JSON.stringify({ 143: "transient" }) &&
    writes[1].body.output_mode === "jsonl" && writes[1].body.jsonl_mapper === "opencode_events");
  check("the saved notice reaches the board notice line",
    notices.some((text) => text.includes("Provider alpha saved.")));
});
