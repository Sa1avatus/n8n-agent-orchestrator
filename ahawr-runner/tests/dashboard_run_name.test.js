// Node test for the run names of the runs page (dashboard.html: runName).
// Run: node --test ahawr-runner/tests/dashboard_run_name.test.js
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const html = fs.readFileSync(path.join(__dirname, "..", "src", "ahawr_runner", "dashboard.html"), "utf8")
  .replace(/\r\n/g, "\n");
const start = html.indexOf("const TASK_TITLE_RE");
const end = html.indexOf("\n}\n", html.indexOf("function runName(")) + 3;
const { runName, taskSegments } = new Function(html.slice(start, end) + "; return { runName, taskSegments };")();

const RUNS = [
  { run_id: "w2", title: "TASK T002: Add the form" },
  { run_id: "w1", title: "TASK T018: Add the form" },
  { run_id: "r1", title: "Review: Add the form" },
  { run_id: "a1", title: "Plan: Leftovers" },
];
const MISSIONS = { w1: { mission_id: "m1" }, r1: { mission_id: "m1" }, w2: { mission_id: "m2" } };

test("a worker run is named by its task number and description", () => {
  assert.equal(runName(RUNS[1], MISSIONS, RUNS), "T018 · Add the form");
});

test("a review takes the number of the worker task of its own mission", () => {
  assert.equal(runName(RUNS[2], MISSIONS, RUNS), "T018 · Review: Add the form");
});

test("a review with no worker run, a plan and a compaction keep their own name", () => {
  assert.equal(runName(RUNS[2], MISSIONS, [RUNS[2]]), "Review: Add the form");
  assert.equal(runName(RUNS[3], MISSIONS, RUNS), "Plan: Leftovers");
  assert.equal(runName({ run_id: "c", kind: "compact" }, MISSIONS, RUNS), "/compact");
});

test("the selected run's task is one block, the other runs stand alone", () => {
  const list = [RUNS[3], RUNS[2], { run_id: "r9", title: "Review: Add the form" }, RUNS[1], RUNS[0]];
  const ids = (picked) => taskSegments(list, picked, MISSIONS).map((s) => s.map((r) => r.run_id).join("+"));
  assert.deepEqual(ids(RUNS[1]), ["a1", "r1+r9+w1", "w2"]);
  assert.deepEqual(ids(RUNS[3]), ["a1", "r1", "r9", "w1", "w2"]);
  assert.deepEqual(ids(undefined), ["a1", "r1", "r9", "w1", "w2"]);
});

test("a /compact joins the task of the next run of its session", () => {
  const rev = (id, at, title) => ({ run_id: id, session_id: "s", created_at: at, title });
  const list = [
    rev("r2", "2026-12-09T04:52", "Review: Other task"),
    rev("r1", "2026-12-09T04:47", "Review: Add the form"),
    { run_id: "c", kind: "compact", session_id: "s", created_at: "2026-12-09T04:46", title: "" },
    { run_id: "w", session_id: "w", created_at: "2026-12-09T04:35", title: "TASK T018: Add the form" },
  ];
  const ids = (picked) => taskSegments(list, picked, {}).map((x) => x.map((r) => r.run_id).join("+"));
  assert.deepEqual(ids(list[3]), ["r2", "r1+c+w"]);
  assert.deepEqual(ids(list[2]), ["r2", "r1+c+w"]);
});
