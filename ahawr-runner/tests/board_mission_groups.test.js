// Node test for board_mission_groups.js (T026, the mission grouping of the runs list).
// Run: node --test ahawr-runner/tests/board_mission_groups.test.js
//
// Proves:
//   1. a group comes from mission_id only: runs of one mission stay in one group
//      whatever their text, time or session differ, and runs of two missions never
//      merge even when their text is identical;
//   2. the source holds no grouping heuristic (no title, no time, no session token);
//   3. runs no mission names land in the "Unassigned" group, last, and that group
//      has no fold control, so it can never be collapsed and its runs stay visible;
//   4. the counters count runs, not groups (5 runs in 2 groups print 5);
//   5. the fold state round-trips through the runs hash and the "#run=<id>" deep
//      link survives folding and unfolding untouched;
//   6. the click handler answers only mode and fold buttons: a run row click reaches
//      it and returns null, so no run is selected or started by a group click;
//   7. progress shows only when the canonical task list is present, and is null
//      when it is not;
//   8. every t() key the module uses exists in board_i18n_en.json and board_i18n_ru.json;
//   9. the mission section of glass.css (T027) styles every class renderGroup emits,
//      with tokens only: collapsed hides the body, the head keeps the visible expand
//      control, an empty body renders nothing;
//  10. the counters printed in a group head are the number of run rows rendered under
//      it, never the number of groups;
//  11. a filtered run list groups the same way as the unfiltered one, and the two modes
//      (recent, mission) render exactly the same run ids for the same filter.

"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const path = require("path");
require(path.join(__dirname, "i18n_stub.js"));

const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const MG = require(path.join(SRC, "board_mission_groups.js"));
const MG_SRC = fs.readFileSync(path.join(SRC, "board_mission_groups.js"), "utf8");
const BF = require(path.join(SRC, "board_filters.js"));
const EN = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_en.json"), "utf8"));
const RU = JSON.parse(fs.readFileSync(path.join(SRC, "board_i18n_ru.json"), "utf8"));

// one mission (m1) named by two runs, one run of another mission, one run no mission
// names: m1 mixes roles, statuses, providers and sources inside the same group
const RUNS = [
  { run_id: "run_1", role: "worker", status: "running", source: "claude-code", provider: "anthropic", title: "TASK T026 grouping", created_at: "2026-12-01T09:00:00Z", session_id: "s-1", mission_id: "m1" },
  { run_id: "run_2", role: "reviewer", status: "completed", source: "codex", provider: "openai", title: "Review: grouping module", created_at: "2026-11-30T18:00:00Z", session_id: "s-2" },
  { run_id: "run_3", role: "worker", status: "completed", source: "claude-code", provider: "hermes", title: "TASK T026 grouping", created_at: "2026-11-29T12:00:00Z", session_id: "s-3", mission_id: "m2" },
  { run_id: "run_4", role: "qa", status: "failed", source: "claude-code", provider: "anthropic", title: "Review: grouping module", created_at: "2026-11-28T12:00:00Z", session_id: "s-4" },
];
// run_2 belongs to m1 through its live state; run_4 to nothing
const LIVE_MAP = { run_2: { mission_id: "m1", name: "Mission grouping" } };
const rowOf = (run) => `<div class="item" data-id="${run.run_id}">${run.run_id}</div>`;
// the run ids a rendered block actually shows, in the order they appear
const renderedIds = (html) => [...html.matchAll(/data-id="([^"]+)"/g)].map((m) => m[1]);

test("1. the group of a run is its mission_id, not the text, the time or the session", () => {
  const groups = MG.groupRunsByMission(RUNS, LIVE_MAP, "Unassigned");
  assert.equal(groups.length, 3, "m1 (run_1 + run_2), m2 (run_3) and the orphan group");
  assert.equal(groups[0].key, "m1");
  assert.deepEqual(groups[0].runs.map((r) => r.run_id), ["run_1", "run_2"], "the runs keep the newest-first order");
  assert.equal(groups[1].key, "m2", "two runs with the same title stay in separate groups");
  assert.equal(groups[2].key, MG.UNASSIGNED_KEY, "the orphan group is last");
});

test("2. the module reads no title, no time and no session field", () => {
  for (const token of ["title", "created_at", "updated_at", "session_id", "session", "Date", "ago("]) {
    assert.equal(MG_SRC.indexOf(token), -1, `the grouping source mentions "${token}" as a data field`);
  }
});

test("3. the runs no mission names show under the Unassigned label and stay last", () => {
  const groups = MG.groupRunsByMission(RUNS, LIVE_MAP, MG.labelOf("dashboard.group.unassigned", null));
  const orphan = groups[groups.length - 1];
  assert.equal(orphan.label, "Unassigned", "the label comes from the existing i18n key");
  assert.deepEqual(orphan.runs.map((r) => r.run_id), ["run_4"]);
  assert.equal(MG.groupProgress(orphan), null, "the orphan group has no mission, hence no progress");
});

test("4. the counters count runs, not groups", () => {
  const groups = MG.groupRunsByMission(RUNS, LIVE_MAP, "Unassigned");
  assert.equal(groups.length, 3);
  assert.equal(MG.totalRunCount(groups), RUNS.length, "the heading counts every run of every group");
  const stats = MG.groupStats(groups[0]);
  assert.equal(stats.run_count, groups[0].runs.length);
  const roles = Object.values(stats.roles).reduce((sum, n) => sum + n, 0);
  const statuses = Object.values(stats.statuses).reduce((sum, n) => sum + n, 0);
  assert.equal(roles, stats.run_count, "the role distribution adds up to the runs of the group");
  assert.equal(statuses, stats.run_count, "the status distribution adds up to the runs of the group");
  assert.deepEqual(stats.roles, { worker: 1, reviewer: 1 });
  assert.deepEqual(stats.statuses, { running: 1, completed: 1 });
  // one mission mixes providers, sources and roles in the same group
  assert.deepEqual(groups[0].runs.map((r) => r.provider), ["anthropic", "openai"]);
  assert.deepEqual(groups[0].runs.map((r) => r.source), ["claude-code", "codex"]);
});

test("5. the mode row renders the two modes with the mode marked, unknown mode is recent", () => {
  const row = MG.renderModeRow("mission");
  assert.ok(row.includes('data-group="recent"'));
  assert.ok(row.includes('data-group="mission" aria-pressed="true"'));
  assert.ok(row.includes('data-group="recent" aria-pressed="false"'));
  assert.equal(MG.normalizeGroup("bogus"), "recent");
  assert.equal(MG.normalizeGroup("MISSION"), "mission");
  assert.equal(MG.normalizeGroup(null), "recent");
});

test("6. a folded group renders collapsed, an unfolded one does not", () => {
  const groups = MG.groupRunsByMission(RUNS, LIVE_MAP, "Unassigned");
  const html = MG.renderGroups(groups, { foldKeys: ["m1"], tr: null, rowOf });
  assert.ok(html.includes('class="mission-group collapsed" data-mission-group="m1"'));
  assert.ok(html.includes('data-fold="m1" aria-expanded="false"'));
  assert.ok(html.includes('class="mission-group" data-mission-group="m2"'), "m2 is not folded");
  assert.ok(html.includes('aria-expanded="true"'));
});

test("7. the Unassigned group has no fold control and renders its runs whatever the fold keys", () => {
  const groups = MG.groupRunsByMission(RUNS, LIVE_MAP, "Unassigned");
  const html = MG.renderGroups(groups, { foldKeys: ["m1", "m2", ""], tr: null, rowOf });
  const orphan = html.slice(html.lastIndexOf('data-mission-group=""'));
  assert.ok(!orphan.includes("collapsed"), "the orphan group is never collapsed");
  assert.ok(!orphan.includes("data-fold"), "no fold button on the orphan group");
  assert.ok(orphan.includes('class="mission-group-body"'), "its runs stay in the body");
  assert.ok(orphan.includes("run_4"), "the orphan run is in the list");
  assert.deepEqual(renderedIds(orphan), ["run_4"], "the orphan runs are rendered, not hidden");
  assert.equal(MG.isFolded(["m1", ""], MG.UNASSIGNED_KEY), false);
  const hash = "#group=mission&fold=m1,m2#run=run_4";
  assert.equal(MG.toggleFoldInHash(hash, MG.UNASSIGNED_KEY), hash, "folding the orphan group changes nothing");
});

test("8. the fold state round-trips through the hash and keeps the run deep link", () => {
  const hash = "#source=claude-code&group=mission&from=board/view/kan#run=run_99";
  const folded = MG.toggleFoldInHash(hash, "m1");
  assert.deepEqual(MG.foldKeysFromHash(folded), ["m1"], "the fold key is readable back");
  assert.ok(folded.endsWith("#run=run_99"), "the deep link is copied through: " + folded);
  assert.ok(folded.startsWith("#source=claude-code&group=mission&from=board/view/kan"), "the other params stay: " + folded);
  const unfolded = MG.toggleFoldInHash(folded, "m1");
  assert.equal(unfolded, hash, "unfolding returns to the hash that came in");
  assert.deepEqual(MG.foldKeysFromHash("#group=mission&fold=m1,m2#run=run_1"), ["m1", "m2"]);
  assert.equal(MG.hashWithFold("#group=mission&fold=m1,m2", ["m1", "m2"]), "#group=mission&fold=m1,m2", "parse -> serialize -> parse is stable");
  assert.deepEqual(MG.foldKeysFromHash("#group=mission#run=run_1"), [], "no fold param means nothing is folded");
  assert.deepEqual(MG.foldKeysFromHash("#group=mission&fold=m1,m1#run=run_1"), ["m1"], "a repeated key counts once");
  assert.deepEqual(MG.foldKeysFromHash("#group=mission&fold=,,#run=run_1"), [], "empty keys carry no group");
});

test("9. a fold key longer than the bound is truncated, not taken whole", () => {
  const long = "x".repeat(MG.FOLD_KEY_MAX_CHARS + 20);
  const keys = MG.foldKeysFromHash("#group=mission&fold=" + encodeURIComponent(long) + "#run=run_1");
  assert.equal(keys.length, 1);
  assert.equal(keys[0].length, MG.FOLD_KEY_MAX_CHARS);
});

test("10. progress comes from the canonical task list and is null without it", () => {
  const groups = MG.groupRunsByMission(RUNS, LIVE_MAP, "Unassigned");
  MG.attachMissionRecords(groups, {
    m1: { mission_id: "m1", tasks: [{ status: "accepted" }, { status: "running" }, { status: "planned" }] },
    m2: { mission_id: "m2", task_views: [{ status: "failed" }, { status: "planned" }, { status: "planned" }], live_state: { task_index: 1 } },
  });
  assert.deepEqual(MG.groupProgress(groups[0]), { done: 1, total: 3 }, "the accepted statuses of the task list");
  assert.deepEqual(MG.groupProgress(groups[1]), { done: 2, total: 3 }, "shortcut: the live task index wins when it is known");
  assert.equal(MG.groupProgress(groups[2]), null, "no task data, no progress");
  const html = MG.renderGroups(groups, { foldKeys: [], tr: null, rowOf });
  assert.ok(html.includes('class="mission-group-count">1/3<'), "the head prints the progress of the mission");
  assert.ok(html.includes('class="mission-group-count">1<'), "a group without task data prints its run count");
});

test("11. the click handler answers mode and fold buttons only, never a run", () => {
  const called = [];
  const handlers = {
    onMode: (mode) => called.push("mode:" + mode),
    onFold: (key) => called.push("fold:" + key),
    onRun: (id) => called.push("run:" + id),
  };
  const click = (dataset) => ({ target: { closest: (sel) => (sel.includes("data-group") || sel.includes("data-fold")) ? { dataset } : null } });
  assert.deepEqual(MG.handleGroupClick(click({ group: "mission" }), handlers), { mode: "mission" });
  assert.deepEqual(MG.handleGroupClick(click({ fold: "m1" }), handlers), { fold: "m1" });
  assert.equal(MG.handleGroupClick(click({ fold: MG.UNASSIGNED_KEY }), handlers), null, "the orphan group cannot be folded");
  assert.equal(MG.handleGroupClick(click({ id: "run_1" }), handlers), null, "a run row is not a group control");
  assert.deepEqual(called, ["mode:mission", "fold:m1"], "no run was selected or started: " + called.join(","));
  assert.equal(MG.handleGroupClick(null, handlers), null);
  assert.equal(MG.handleGroupClick({ target: {} }, handlers), null);
});

test("12. every i18n key the module uses exists in English and in Russian", () => {
  for (const key of ["dashboard.group.recent", "dashboard.group.mission", "dashboard.group.unassigned", "sp.h.runs"]) {
    assert.ok(Object.prototype.hasOwnProperty.call(EN, key), `the English table lacks ${key}`);
    assert.ok(Object.prototype.hasOwnProperty.call(RU, key), `the Russian table lacks ${key}`);
  }
});

test("13. the data in the head is escaped", () => {
  const hostile = '<img src=x onerror="run()">';
  const groups = MG.groupRunsByMission([{ run_id: "run_1", role: "worker", status: "running", mission_id: hostile }], {}, "Unassigned");
  const html = MG.renderGroups(groups, { foldKeys: [], tr: null, rowOf });
  assert.ok(!html.includes("<img"), "the hostile mission id is escaped: " + html.slice(0, 80));
  assert.ok(html.includes("&lt;img"), html.slice(0, 120));
});

test("14. the mission section of glass.css styles every class renderGroup emits", () => {
  const glassCss = fs.readFileSync(path.join(SRC, "glass.css"), "utf8");
  const boardCss = fs.readFileSync(path.join(SRC, "board.css"), "utf8");
  const sectionMark = "/* 9. Mission group components";
  const sectionEnd = glassCss.indexOf("/* 10. ", glassCss.indexOf(sectionMark));
  const section = glassCss.slice(glassCss.indexOf(sectionMark), sectionEnd > 0 ? sectionEnd : undefined);
  assert.ok(section.length > 0 && section !== glassCss, "glass.css carries the mission section");
  for (const cls of ["mission-group", "mission-group-head", "mission-glyph", "mission-group-name",
    "mission-group-meta", "mission-group-count", "mission-group-body"]) {
    assert.ok(section.includes("." + cls), `no rule for .${cls} in the mission section`);
  }
  // collapsed: the body folds away and the head is styled as the expand control
  assert.ok(/\.mission-group\.collapsed \.mission-group-body \{ display: none; \}/.test(section),
    "collapsed hides the body only, never the head");
  assert.ok(section.includes(".mission-group-head:focus-visible"), "the fold control carries the focus ring");
  assert.ok(section.includes(".mission-glyph"), "the expand glyph of a collapsed group is styled");
  // empty: a group with an empty body renders nothing
  assert.ok(section.includes(".mission-group:has(.mission-group-body:empty) { display: none; }"),
    "an empty group is not rendered");
  // every value is a token: no colour or size literal in the section
  const codeFree = section.replace(/\/\*[\s\S]*?\*\//g, "");
  assert.ok(!(/#[0-9a-fA-F]{3,8}\b|rgba?\(|\d+px/).test(codeFree), "the mission section carries a literal");
  // the tokens used are all defined in glass.css or board.css
  const used = new Set((section.match(/var\(--glass-[a-z0-9-]+/g) || []).map((m) => m.slice(4)));
  for (const token of used) {
    assert.ok(glassCss.includes(token + ":") || boardCss.includes(token + ":"), `undefined token ${token}`);
  }
  // the shell takes the run-card token set of board.css
  assert.ok(section.includes("var(--glass-surface)") && section.includes("var(--glass-border)") && section.includes("var(--glass-radius)"),
    "the group plate does not reuse the run-card surface tokens");
});

test("15. the counter printed in a head is the number of run rows rendered under it", () => {
  const groups = MG.groupRunsByMission(RUNS, LIVE_MAP, "Unassigned");
  const html = MG.renderGroups(groups, { foldKeys: [], tr: null, rowOf });
  const printed = [...html.matchAll(/class="mission-group-count">(\d+)</g)].map((m) => Number(m[1]));
  assert.equal(printed.length, groups.length, "one counter per group head");
  assert.deepEqual(printed, groups.map((group) => group.runs.length), "each head prints the rows of its own body");
  assert.equal(printed.reduce((sum, n) => sum + n, 0), renderedIds(html).length, "the counters add up to the rendered rows");
  assert.equal(renderedIds(html).length, RUNS.length, "3 groups hold 4 runs: the counters count runs, not groups");
  assert.equal(MG.totalRunCount(groups), RUNS.length, "the heading counter is the runs, never the number of groups");
  assert.notEqual(MG.totalRunCount(groups), groups.length);
  // the fold is a CSS hide, not a drop: the rows of a folded group stay in the DOM
  const folded = MG.renderGroups(groups, { foldKeys: ["m1"], tr: null, rowOf });
  assert.ok(folded.includes('class="mission-group collapsed" data-mission-group="m1"'), "m1 renders folded");
  assert.equal(renderedIds(folded).length, RUNS.length, "the folded rows are still in the markup");
});

test("16. a filtered run list groups the same way in both modes, with the same runs", () => {
  const FILTER = { status: ["running", "failed"] };
  const filtered = RUNS.filter((run) => BF.runMatches(FILTER, run));
  assert.deepEqual(filtered.map((run) => run.run_id), ["run_1", "run_4"], "the fixture filter drops the two completed runs");
  const groups = MG.groupRunsByMission(filtered, LIVE_MAP, "Unassigned");
  assert.equal(groups.length, 2, "m1 and the orphan group survive, m2 has no run left");
  const missionHtml = MG.renderGroups(groups, { foldKeys: [], tr: null, rowOf });
  const recentHtml = filtered.map(rowOf).join("");
  assert.deepEqual(renderedIds(missionHtml), renderedIds(recentHtml), "mission mode renders exactly the runs recent mode renders");
  assert.equal(renderedIds(missionHtml).length, filtered.length, "no run is added or lost by the grouping");
  // the same parity holds when a group of the filtered view is folded
  const folded = MG.renderGroups(groups, { foldKeys: ["m1"], tr: null, rowOf });
  assert.deepEqual(renderedIds(folded), renderedIds(recentHtml), "both modes render the same runs whatever the fold state");
  assert.equal(MG.totalRunCount(groups), filtered.length, "the heading counter of the filtered view is the filtered run count");
});
