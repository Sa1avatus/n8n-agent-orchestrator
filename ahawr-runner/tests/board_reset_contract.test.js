// Node test for the reset-state contract of the board UI (T004).
// Run: node ahawr-runner/tests/board_reset_contract.test.js
//
// Pins the frontend caller of the Reset state operation (board_actions.js
// doAction "reset_state", the same caller board_actions.test.js covers):
//   1. the request goes to /api/board/missions/{id}/reset-run-state?confirm=true,
//      as a POST with the {mission_id} body and the X-AHAWR-Dashboard header;
//   2. the reset sends no other board mutation (the UI never re-enqueues or
//      moves the queue row on a reset);
//   3. the board is refreshed from the server after the answer (the queue is
//      read again, not written).
// fetch and document are stubbed; the module is required through its CommonJS
// export, so hookUp() does not run.

"use strict";
const path = require("path");

function check(name, cond) {
  if (!cond) throw new Error(`${name} failed: ` + JSON.stringify(cond));
}

// --- fetch stub: records every call and answers minimally ---
const calls = [];
globalThis.fetch = async (url, options) => {
  calls.push({ url: String(url), options: options || {} });
  const u = String(url);
  if (u === "/api/board/missions?brief=1") {
    return { ok: true, json: async () => ({
      groups: { running: [], queued: ["m1"], completed: [],
        not_completed: [], disabled: [] },
      missions: [{ mission_id: "m1", name: "Completed" }],
    }) };
  }
  if (u === "/api/board/queue") {
    return { ok: true, json: async () => ({
      queue: [{ position: 0, mission_id: "m1", enabled: true }],
      version: "2026-01-01T00:00:00+00:00",
    }) };
  }
  // the per-mission detail and its stats (refreshBoard reads both)
  if (u.indexOf("/api/board/missions/m1") === 0) {
    return { ok: true, json: async () => ({ live_state: { status: "active" },
      task_views: [] }) };
  }
  return { ok: true, json: async () => ({}) };
};

// --- document stub: the two elements the action path reads ---
function fakeEl() {
  return { children: [], innerHTML: "", textContent: "", className: "", hidden: false,
    appendChild(c) { this.children.push(c); return this; },
    querySelectorAll() { return []; },
    addEventListener() {}, remove() {} };
}
const byId = {};
for (const id of ["board", "boardstate", "boardqueue"]) {
  byId[id] = fakeEl();
  byId[id].id = id;
}
globalThis.document = {
  hidden: false,
  getElementById(id) { return byId[id] || null; },
  createElement: fakeEl,
};
globalThis.window = { confirm: () => true, addEventListener() {} };
globalThis.BoardDnd = { DndState: { data: null, dragId: null },
  attachDnd: async () => {} };

require(path.join(__dirname, "i18n_stub.js"));
const BA = require(path.join(__dirname, "..", "src", "ahawr_runner", "board_actions.js"));

(async () => {
  // the reset_state action posts the reset URL with confirm=true
  calls.length = 0;
  await BA.doAction("reset_state", "m1");
  const resetCall = calls.find((c) => c.url.indexOf("/reset-run-state") !== -1);
  check("reset call present", !!resetCall);
  check("reset url has confirm=true",
    resetCall.url === "/api/board/missions/m1/reset-run-state?confirm=true");
  check("reset is a POST", resetCall.options.method === "POST");
  check("reset body carries the mission id",
    JSON.parse(resetCall.options.body).mission_id === "m1");
  check("reset carries the dashboard header",
    resetCall.options.headers &&
    resetCall.options.headers["X-AHAWR-Dashboard"] === "1");

  // the reset sends no other board mutation: the queue is never moved or
  // re-added from the UI on a reset
  const mutations = calls.filter(
    (c) => c.options.method === "POST" && c.url.indexOf("/reset-run-state") === -1
  );
  check("reset sends no other board mutation", mutations.length === 0);

  // the board is refreshed from the server after the answer
  check("the board is reloaded after the reset",
    calls.some((c) => c.url === "/api/board/missions?brief=1")
    && calls.some((c) => c.url === "/api/board/queue"));

  console.log("all ok");
})().catch((e) => { console.error(e.message); process.exit(1); });