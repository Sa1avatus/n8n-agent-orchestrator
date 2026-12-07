/* board-scope-wrapped */
(function () {
/* Engine sign-in card of the Providers page: Claude Code and Codex sign in with the
 * subscription from the dashboard instead of a key in .env.
 *
 * build(deps) reads GET /api/engine-login; with the flag off (CLAUDE_RUNNER_ENGINE_LOGIN)
 * it returns null and the page shows nothing. Per engine it shows the sign-in state, the Sign in
 * button, the link to open, the one-time code (Codex) or the field for the code the browser shows
 * (Claude Code), and Cancel. While a sign-in waits the state is polled every pollSeconds,
 * at most maxPolls times; the poller is stopped by stop() when the page goes away.
 * The code the operator pastes is sent once and never kept. Every value goes into the DOM
 * with textContent or the value property.
 */
"use strict";

const pollSeconds = 2;
const maxPolls = 450;
let timer = null;
let polls = 0;

function stop() {
  if (timer) globalThis.clearInterval(timer);
  timer = null;
  polls = 0;
}

async function call(method, url, body) {
  const res = await fetch(url, {
    method,
    cache: "no-store",
    headers: { "Content-Type": "application/json", "X-AHAWR-Dashboard": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = payload.error && payload.error.message ? payload.error.message : payload.error;
    throw new Error(typeof detail === "string" ? detail : "HTTP " + res.status);
  }
  return payload;
}

function stateText(L, status) {
  if (status.session && status.session.state === "waiting") return L("login.waiting", "waiting for the sign-in");
  if (status.logged_in) return L("login.in", "signed in ({method})", { method: status.method || "-" });
  return L("login.out", "not signed in");
}

function sessionText(L, session) {
  if (!session) return "";
  if (session.state === "failed") return L("login.failed", "The sign-in failed: {message}", { message: session.message });
  if (session.state === "expired") return L("login.expired", "The sign-in timed out.");
  if (session.state === "cancelled") return L("login.cancelled", "The sign-in was cancelled.");
  return "";
}

function waitingParts(L, deps, engine, session) {
  const parts = [];
  if (session.url) {
    const link = deps.el("a", { href: session.url, target: "_blank", rel: "noopener noreferrer",
      textContent: L("login.open", "Open the sign-in page") }, []);
    parts.push(deps.el("p", {}, [link]));
  }
  if (session.device_code) {
    parts.push(deps.el("p", { textContent: L("login.device_code", "Enter this code on the page:") }, []));
    parts.push(deps.el("p", { className: "mono bvlogin-code", textContent: session.device_code }, []));
  }
  if (session.needs_code) parts.push(codeForm(L, deps, engine));
  return parts;
}

function codeForm(L, deps, engine) {
  const input = deps.el("input", { type: "text", autocomplete: "off", spellcheck: false,
    placeholder: L("login.code_placeholder", "Paste the code from the page") }, []);
  const send = deps.el("button", { type: "button", textContent: L("login.send", "Send the code") }, []);
  send.addEventListener("click", () => {
    const code = input.value;
    input.value = "";
    deps.act(call("POST", "/api/engine-login/" + engine + "/code", { code }));
  });
  return deps.el("p", { className: "bvlogin-form" }, [input, send]);
}

function row(L, deps, engine, status) {
  const waiting = Boolean(status.session && status.session.state === "waiting");
  const start = deps.el("button", { type: "button",
    textContent: status.logged_in ? L("login.again", "Sign in again") : L("login.start", "Sign in") }, []);
  start.addEventListener("click", () => deps.act(call("POST", "/api/engine-login/" + engine + "/start", {})));
  const cancel = deps.el("button", { type: "button", textContent: L("login.cancel", "Cancel") }, []);
  cancel.addEventListener("click", () => deps.act(call("POST", "/api/engine-login/" + engine + "/cancel", {})));
  start.disabled = waiting;
  cancel.disabled = !waiting;
  // in a provider tile the tile already names the provider, and Cancel shows only while waiting
  const head = deps.el("p", {}, deps.slot ? [deps.el("small", { textContent: stateText(L, status) }, [])] : [
    deps.el("strong", { className: "mono", textContent: engine }, []),
    deps.el("span", { textContent: " " + stateText(L, status) }, []),
  ]);
  const extra = waiting ? waitingParts(L, deps, engine, status.session) : [];
  const note = deps.el("p", { className: "bad", textContent: sessionText(L, status.session) }, []);
  const buttons = deps.slot && !waiting ? [start] : [start, cancel];
  return deps.el("div", { className: "bvlogin-row" }, [head, ...buttons, ...extra, note]);
}

async function readAll(engines) {
  return Promise.all(engines.map((engine) =>
    call("GET", "/api/engine-login/" + encodeURIComponent(engine)).then((status) => ({ engine, status }))));
}

async function build(deps) {
  const L = deps.L;
  const flag = await call("GET", "/api/engine-login").catch(() => ({ enabled: false, engines: [] }));
  if (!flag.enabled) return null;
  const card = deps.el("section", { className: "bvprov-card bvlogin glass" }, []);
  let busy = false;

  async function paint() {
    const rows = await readAll(flag.engines);
    card.textContent = "";
    card.appendChild(deps.el("h4", { textContent: L("login.title", "Engine sign-in") }, []));
    card.appendChild(deps.el("p", { textContent: L("login.hint", "Sign in with the subscription instead of a key in .env: open the link, sign in, then paste the code (Claude Code) or enter the shown code (Codex). The login is kept in the runner volume.") }, []));
    for (const item of rows) {
      const node = row(L, { ...deps, act }, item.engine, item.status);
      if (!deps.slot) {
        card.appendChild(node);
        continue;
      }
      const slot = deps.slot(item.engine);
      slot.textContent = "";
      slot.appendChild(node);
    }
    const waiting = rows.some((item) => item.status.session && item.status.session.state === "waiting");
    if (waiting && !timer) poll();
    if (!waiting) stop();
  }

  function poll() {
    timer = globalThis.setInterval(() => {
      polls += 1;
      if (polls > maxPolls || !(deps.alive ? deps.alive() : card.isConnected)) {
        stop();
        return;
      }
      if (!busy) paint().catch(() => stop());
    }, pollSeconds * 1000);
  }

  async function act(request) {
    busy = true;
    try {
      await request;
    } catch (err) {
      deps.notify(err.message);
    }
    busy = false;
    await paint().catch((err) => deps.notify(err.message));
  }

  await paint();
  return card;
}

const BoardEngineLogin = { build, stop };
if (typeof module !== "undefined" && module.exports) {
  module.exports = BoardEngineLogin;
} else {
  globalThis.BoardEngineLogin = BoardEngineLogin;
}
})();
