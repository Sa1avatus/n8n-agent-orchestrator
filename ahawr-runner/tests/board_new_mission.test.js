const test = require("node:test");
const assert = require("node:assert/strict");
const core = require("../src/ahawr_runner/board_new_mission.js");

const missions = {
  a: {
    mission_id: "a", name: "A", updated_at: "2026-12-02", working_directory: "D:/p",
    rules: ["r1", { x: 1 }], acceptance_criteria: ["c1"], retrieval_corpora: ["d-n8n"], objective: "obj A",
  },
  b: { mission_id: "b", name: "B", updated_at: "2026-12-01", working_directory: "D:/p", rules: ["old"], acceptance_criteria: [] },
  z: { mission_id: "z", name: "Z", updated_at: "2026-12-03", working_directory: "D:/other", rules: ["zr"], acceptance_criteria: ["zc"] },
};
const project = { key: "p", name: "P", mission_ids: ["a", "b"] };

test("slugify makes a valid mission id", () => {
  assert.equal(core.slugify("Clean-install check: any project!"), "clean-install-check-any-project");
  assert.equal(core.slugify("  --Hi__ "), "hi");
  assert.equal(core.slugify("x".repeat(80)).length, 60);
  assert.equal(core.slugify("!!!"), "");
});

test("choosing a project copies the main settings of its latest mission", () => {
  const state = core.emptyState();
  core.chooseProject(state, project, missions);
  assert.equal(state.sourceId, "a");
  assert.equal(state.folder, "D:/p");
  assert.equal(state.rules, 'r1\n{"x":1}');
  assert.equal(state.acceptance, "c1");
  assert.equal(state.corpora, "d-n8n");
  assert.equal(state.objective, "", "the objective is not copied by default");
});

test("a field the operator edited is kept when the source changes", () => {
  const state = core.emptyState();
  core.chooseProject(state, project, missions);
  state.rules = "mine";
  state.touched.rules = true;
  core.chooseSource(state, "z", missions);
  assert.equal(state.rules, "mine");
  assert.equal(state.acceptance, "zc");
  assert.equal(state.folder, "D:/p", "the project's folder stays");
});

test("switching a part off empties the untouched field", () => {
  const state = core.emptyState();
  core.chooseProject(state, project, missions);
  state.copy.rules = false;
  core.refillFromSource(state, missions);
  assert.equal(state.rules, "");
  assert.equal(state.acceptance, "c1");
});

test("a new project starts empty and takes its folder from the field", () => {
  const state = core.emptyState();
  state.newFolder = "D:/new";
  core.chooseProject(state, { fresh: true, key: "", name: "", mission_ids: [] }, missions);
  assert.equal(state.sourceId, "");
  assert.equal(state.folder, "D:/new");
  assert.equal(state.rules, "");
});

test("firstProblem names the step of the first problem", () => {
  const state = core.emptyState();
  const taken = new Set(["a"]);
  assert.deepEqual(core.firstProblem(state, taken), { step: 0, code: "no_project" });
  core.chooseProject(state, project, missions);
  assert.deepEqual(core.firstProblem(state, taken), { step: 1, code: "name_empty" });
  state.name = "N";
  state.id = "Bad Id";
  assert.deepEqual(core.firstProblem(state, taken), { step: 1, code: "id_bad" });
  state.id = "a";
  assert.deepEqual(core.firstProblem(state, taken), { step: 1, code: "id_taken" });
  state.id = "n";
  state.folder = "";
  assert.deepEqual(core.firstProblem(state, taken), { step: 2, code: "folder_empty" });
  state.folder = "D:/p";
  assert.equal(core.firstProblem(state, taken), null);
  state.position = "after";
  assert.deepEqual(core.firstProblem(state, taken), { step: 3, code: "after_empty" });
});

test("the body carries the fields of the create route and inherits the settings", () => {
  const state = core.emptyState();
  core.chooseProject(state, project, missions);
  state.name = " New ";
  state.id = "new";
  state.note = "why";
  const body = core.buildBody(state, []);
  assert.deepEqual(body, {
    mission_id: "new", name: "New", objective: "", rules: ["r1", { x: 1 }], acceptance_criteria: ["c1"],
    retrieval_corpora: ["d-n8n"], working_directory: "D:/p", who: "dashboard",
    inherit_settings_from: "a", queue_note: "why",
  });
  state.copy.settings = false;
  assert.equal("inherit_settings_from" in core.buildBody(state, []), false);
});

test("after a mission sets the position behind its queue entry", () => {
  const state = core.emptyState();
  core.chooseProject(state, project, missions);
  state.name = "N";
  state.id = "n";
  state.position = "after";
  state.afterId = "q2";
  const body = core.buildBody(state, [{ mission_id: "q1", position: 3 }, { mission_id: "q2", position: 7 }]);
  assert.equal(body.position, 8);
  state.position = "end";
  assert.equal("position" in core.buildBody(state, []), false);
});

test("searchMissions matches id and name and caps the list", () => {
  const many = Array.from({ length: 20 }, (_, i) => ({ mission_id: "m" + i, name: "n", updated_at: String(i).padStart(2, "0") }));
  assert.equal(core.searchMissions(many, "").length, 8);
  assert.equal(core.searchMissions(many, "").at(0).mission_id, "m19");
  assert.deepEqual(core.searchMissions(Object.values(missions), "zr").length, 0);
  assert.deepEqual(core.searchMissions(Object.values(missions), "Z").map((m) => m.mission_id), ["z"]);
});

test("parseLines turns JSON lines back into values and drops blanks", () => {
  assert.deepEqual(core.parseLines('a\n\n  b  \n{"k":1}\n[bad'), ["a", "b", { k: 1 }, "[bad"]);
  assert.deepEqual(core.parseCorpora(" a, ,b "), ["a", "b"]);
});
