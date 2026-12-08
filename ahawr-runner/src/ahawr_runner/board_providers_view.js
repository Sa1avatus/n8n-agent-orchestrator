/* board-scope-wrapped */
(function () {
/* Board providers page (T022): the screen opened from the header Providers
 * tab of the shell.
 *
 * open() reads GET /api/board/providers, /import-from-env and /templates and renders
 * a master-detail page into #board (the rest of the board is hidden meanwhile): on the
 * left the providers (name, key state), New provider and the import proposals from the
 * env blocks (one Create per row); on the right the form of the selected provider, a
 * model select with Test and Probe, or, with nothing selected, the templates to start
 * from. Test and Probe send real requests, so each asks for confirmation first.
 * The page is opened by the Providers tab of the dashboard shell (dashboard.html), which calls
 * BoardProvidersView.open() and .close(). Writes go through providerWrite, which carries the dashboard header.
 * The add and edit form is board_providers_form.js; its notices go through showNotice.
 *
 * A key value is never read: only key_state.has_key and key_state.set_at are shown.
 * Every value is put into the DOM with textContent or the value property.
 */
"use strict";

const state = { providers: [], proposals: [], templates: [], engines: [], enginesError: "",
  notice: "", error: "", root: null, form: null, noticeLine: null, loginCard: null,
  cards: false, slots: {} };

function L(key, en, params) {
  const text = t(key, params);
  if (text !== key) return text;
  return en.replace(/\{(\w+)\}/g, (m, name) => (params && params[name] !== undefined ? String(params[name]) : m));
}

function el(tag, props, children) {
  const node = document.createElement(tag);
  Object.assign(node, props);
  for (const child of children) node.appendChild(child);
  return node;
}

async function unwrap(res) {
  const payload = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error((payload.error && payload.error.message) || "HTTP " + res.status);
    err.status = res.status;
    throw err;
  }
  return payload;
}

async function providerWrite(method, url, body) {
  return unwrap(await fetch(url, {
    method,
    cache: "no-store",
    headers: { "Content-Type": "application/json", "X-AHAWR-Dashboard": "1" },
    body: JSON.stringify(body),
  }));
}

async function readProviders() {
  const [list, proposals, templates] = await Promise.all([
    fetch("/api/board/providers", { cache: "no-store" }).then(unwrap),
    fetch("/api/board/providers/import-from-env", { cache: "no-store" }).then(unwrap),
    fetch("/api/board/providers/templates", { cache: "no-store" }).then(unwrap),
  ]);
  state.providers = list.providers;
  // the engine list of the provider answer drives the engine select of the form
  state.engines = list.engines || [];
  state.cards = list.cards === true;
  state.proposals = proposals.proposals;
  state.templates = templates.templates;
}

function reload() {
  return readProviders().then(
    () => {
      state.error = "";
      // the answer carries the engine list: a loaded list needs no note in the form
      state.enginesError = "";
    },
    (err) => {
      state.error = err.message;
      // the engine list rides on the providers answer: a 503 is the board's envelope for
      // "the runner did not answer", which the form shows next to the Engine select
      state.enginesError = err.status === 503 ? err.message : "";
    },
  ).then(render);
}

function act(request, noticeOf) {
  return request.then(
    (result) => {
      state.error = "";
      state.notice = noticeOf(result);
      return reload();
    },
    (err) => {
      state.notice = "";
      state.error = err.message;
      render();
    },
  );
}

function yesNo(flag) {
  return flag ? L("prov.yes", "yes") : L("prov.no", "no");
}

function keyText(keyState) {
  return keyState.has_key
    ? L("prov.key_yes", "key set, since {when}", { when: keyState.set_at || "-" })
    : L("prov.key_no", "no key");
}

function testNotice(name, model, result) {
  const status = result.status == null ? L("prov.no_answer", "no answer") : String(result.status);
  return L("prov.test_done", "Test of {name}/{model}: status {status}, {ms} ms.",
    { name, model, status, ms: result.latency_ms });
}

function probeNotice(name, model, probe) {
  return L("prov.probe_done",
    "Probe of {name}/{model}: tools {tools}, streaming {streaming}, system message {system}.",
    { name, model, tools: yesNo(probe.tools), streaming: yesNo(probe.streaming), system: yesNo(probe.system) });
}

function runCheck(name, model, kind) {
  const cost = L("prov.cost", "Test and Probe send real requests to the provider and may cost money. Continue?");
  if (!globalThis.confirm(cost)) return Promise.resolve();
  const url = "/api/board/providers/" + encodeURIComponent(name) + "/" + kind;
  return act(providerWrite("POST", url, { model }), (result) => (kind === "test"
    ? testNotice(name, model, result)
    : probeNotice(name, model, result.probe)));
}

function createFromProposal(proposal) {
  const body = { name: proposal.name, ...proposal.fields };
  return act(providerWrite("POST", "/api/board/providers", body), () =>
    L("prov.created", "Provider {name} created.", { name: proposal.name }));
}

function providerItem(provider) {
  const on = state.form && state.form.name === provider.name;
  const key = provider.key_state.has_key ? L("prov.key_short", "key set") : L("prov.key_no", "no key");
  const item = el("button", { type: "button", className: "bvprov-item glass" + (on ? " on" : "") }, [
    el("span", { className: "mono", textContent: provider.name }, []),
    el("small", { textContent: key + (provider.enabled ? "" : " · " + L("prov.off", "off")) }, []),
  ]);
  item.addEventListener("click", () => openForm(provider.name));
  return item;
}

function checksNode(provider) {
  const models = provider.models || [];
  const title = el("h4", { textContent: L("prov.col.check", "Check") }, []);
  if (!models.length) {
    return el("section", { className: "bvprov-checks bvprov-card glass" }, [title,
      el("p", { textContent: L("prov.no_models", "no models") }, [])]);
  }
  const select = el("select", {}, models.map((m) =>
    el("option", { value: m.model, textContent: m.model }, [])));
  const test = el("button", { type: "button", textContent: L("prov.test", "Test") }, []);
  const probe = el("button", { type: "button", textContent: L("prov.probe", "Probe") }, []);
  test.addEventListener("click", () => runCheck(provider.name, select.value, "test"));
  probe.addEventListener("click", () => runCheck(provider.name, select.value, "probe"));
  return el("section", { className: "bvprov-checks bvprov-card glass" }, [title, select, test, probe]);
}

function openForm(name, template) {
  state.form = { name, template };
  state.notice = "";
  render();
}

function formDeps() {
  return {
    L,
    el,
    keyText,
    write: providerWrite,
    read: (url) => fetch(url, { cache: "no-store" }).then(unwrap),
    templates: state.templates,
    engines: state.engines,
    enginesError: state.enginesError,
    template: state.form ? state.form.template : undefined,
    cards: state.cards,
    notify: (text) => {
      state.notice = text;
      globalThis.BoardDnd.showNotice(text);
      // the board's own notice sits in the part of the page that is hidden here: show the text on this page
      if (state.noticeLine) state.noticeLine.textContent = text;
      state.root.scrollTop = 0;
    },
    reload,
    edit: (name) => {
      state.form = { name };
      return reload();
    },
    close: () => {
      state.form = null;
      render();
    },
  };
}

function formNode() {
  const name = state.form.name;
  const provider = name ? state.providers.find((p) => p.name === name) : null;
  if (name && !provider) {
    state.form = null;
    return null;
  }
  return BoardProvidersForm.build(provider, formDeps());
}

function proposalRow(proposal) {
  const create = el("button", {
    type: "button",
    textContent: L("prov.create", "Create"),
    disabled: proposal.exists || Boolean(proposal.error),
  }, []);
  create.addEventListener("click", () => createFromProposal(proposal));
  const key = proposal.has_key ? L("prov.key_env", "key in the environment") : L("prov.key_no", "no key");
  const note = proposal.error || (proposal.exists ? L("prov.exists", "already in the database") : key);
  return el("div", { className: "bvprov-prop glass" }, [
    el("span", { className: "mono", textContent: proposal.name }, []),
    el("small", { textContent: proposal.fields ? proposal.fields.base_url : "" }, []),
    el("small", { textContent: note }, []),
    create,
  ]);
}

function importNode() {
  const rows = state.proposals.length
    ? state.proposals.map(proposalRow)
    : [el("p", { textContent: L("prov.import_none", "Nothing to import.") }, [])];
  return el("section", { className: "bvprov-import" }, [
    el("h3", { textContent: L("prov.import_title", "Import from the environment") }, []),
    el("p", { textContent: L("prov.import_hint", "Proposed from the provider blocks in the runner environment. Read-only: Create adds the provider to the database.") }, []),
    ...rows,
  ]);
}

function listNode() {
  const add = el("button", { type: "button", textContent: L("prov.form.new", "New provider") }, []);
  add.addEventListener("click", () => openForm(""));
  const items = state.providers.length
    ? state.providers.map(providerItem)
    : [el("p", { textContent: L("prov.empty", "No providers yet.") }, [])];
  return el("aside", { className: "bvprov-list" }, [...items, add, importNode()]);
}

function emptyDetail() {
  const chips = state.templates.map((template) => {
    const chip = el("button", { type: "button", textContent: template.name }, []);
    chip.addEventListener("click", () => openForm("", template.name));
    return chip;
  });
  const blank = el("button", { type: "button", textContent: L("prov.blank", "Blank provider") }, []);
  blank.addEventListener("click", () => openForm(""));
  return el("div", {}, [
    el("p", { textContent: L("prov.pick", "Select a provider on the left, or add one.") }, []),
    el("h3", { textContent: L("prov.templates_title", "From a template") }, []),
    el("p", { textContent: L("prov.templates_hint", "A template fills in the name, API type and base URL of a well-known provider; you only add the key.") }, []),
    el("div", { className: "bvprov-chips" }, [...chips, blank]),
  ]);
}

function detailNode() {
  const form = state.form && formNode();
  if (!form) return el("main", { className: "bvprov-detail" }, [emptyDetail()]);
  const provider = state.form.name && state.providers.find((p) => p.name === state.form.name);
  return el("main", { className: "bvprov-detail" }, provider ? [form, checksNode(provider)] : [form]);
}

function setPageOpen(open) {
  const board = document.getElementById("board");
  if (!board) return;
  const rest = String(board.className || "").split(/\s+/).filter((c) => c && c !== "provopen");
  board.className = (open ? [...rest, "provopen"] : rest).join(" ");
  if (globalThis.parent && globalThis.parent !== globalThis) {
    globalThis.parent.postMessage({ ahawr: "providers", open }, globalThis.location.origin);
  }
}

function closePage() {
  state.form = null;
  state.loginCard = null;
  if (globalThis.BoardEngineLogin) globalThis.BoardEngineLogin.stop();
  state.slots = {};
  if (state.root) state.root.textContent = "";
  setPageOpen(false);
}

function render() {
  const root = state.root;
  root.textContent = "";
  const head = el("div", { className: "bvprov-head" }, [
    el("h2", { textContent: L("prov.title", "Providers") }, [])]);
  // inside the dashboard its tabs lead back; only the board opened on its own needs the button
  if (!globalThis.parent || globalThis.parent === globalThis) {
    const back = el("button", { type: "button", textContent: L("prov.page_close", "Back to missions") }, []);
    back.addEventListener("click", closePage);
    head.appendChild(back);
  }
  root.appendChild(head);
  root.appendChild(el("p", { textContent: L("prov.hint", "Stored in the database (board.providers). Keys are never shown: only whether a key is set and when it was set.") }, []));
  root.appendChild(el("p", { className: "bad", textContent: state.error }, []));
  state.noticeLine = el("p", { className: "mono bvprov-notice", textContent: state.notice }, []);
  root.appendChild(state.noticeLine);
  if (state.cards) {
    for (const node of cardNodes()) root.appendChild(node);
    return;
  }
  if (state.loginCard) root.appendChild(state.loginCard);
  root.appendChild(el("div", { className: "bvprov-grid" }, [listNode(), detailNode()]));
}

async function setUpAccount(account) {
  try {
    await providerWrite("POST", "/api/board/providers", account);
    state.form = { name: account.name };
    await reload();
  } catch (err) {
    formDeps().notify(err.message);
  }
}

/* Tiles (flag provider_cards): the grid, or the form of one provider with a way back. */
function cardNodes() {
  if (state.form) {
    const detail = detailNode();
    const all = el("button", { type: "button", textContent: L("prov.cards.all", "All providers") }, []);
    all.addEventListener("click", () => {
      state.form = null;
      render();
    });
    return [all, detail];
  }
  const grid = globalThis.BoardProviderCards.grid({
    L,
    el,
    providers: state.providers,
    slots: state.slots,
    open: (name) => openForm(name),
    add: () => openForm(""),
    setup: setUpAccount,
  });
  return state.proposals.length ? [grid, importNode()] : [grid];
}

/* In the tile view each engine signs in inside a tile: the login module paints into the slots. */
function buildLoginSlots() {
  if (!globalThis.BoardEngineLogin) return Promise.resolve();
  globalThis.BoardEngineLogin.stop();
  state.loginCard = null;
  state.slots = {};
  const deps = {
    L,
    el,
    notify: (text) => {
      state.notice = text;
      if (state.noticeLine) state.noticeLine.textContent = text;
    },
    slot: (engine) => {
      if (!state.slots[engine]) state.slots[engine] = el("div", { className: "bvprov-signin" }, []);
      return state.slots[engine];
    },
    alive: () => state.root.children.length > 0,
  };
  return globalThis.BoardEngineLogin.build(deps).catch(() => null);
}

function buildLoginCard() {
  if (!globalThis.BoardEngineLogin) return Promise.resolve(null);
  const deps = {
    L,
    el,
    notify: (text) => {
      state.notice = text;
      if (state.noticeLine) state.noticeLine.textContent = text;
    },
  };
  return globalThis.BoardEngineLogin.build(deps).catch(() => null);
}

async function open() {
  if (!state.root) {
    state.root = el("section", { className: "bvprov" }, []);
    (document.getElementById("board") || document.body).appendChild(state.root);
  }
  state.notice = "";
  setPageOpen(true);
  // the list first: the sign-in state needs the runner and can take seconds on a fresh install
  await reload();
  if (state.cards) await buildLoginSlots();
  else state.loginCard = await buildLoginCard();
  // a form opened while the sign-in state was loading keeps what was typed into it
  if (state.form) return;
  if (!state.cards && state.providers.length) openForm(state.providers[0].name);
  else if (state.cards || state.loginCard) render();
}

const BoardProvidersView = { open, close: closePage };
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardProvidersView;
} else {
  globalThis.BoardProvidersView = BoardProvidersView;
}
})();
