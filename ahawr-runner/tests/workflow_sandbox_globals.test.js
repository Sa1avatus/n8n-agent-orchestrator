// n8n runs Code nodes in a sandbox without several Node globals: structuredClone and URL are
// undefined there (checked on n8n 2.37.4), so a shipped node or a core embedded into one that calls
// them fails on the first install that needs a default value.
// Run: node tests/workflow_sandbox_globals.test.js
"use strict";
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const ROOT = path.join(__dirname, "..", "..");
const SRC = path.join(__dirname, "..", "src", "ahawr_runner");
const MISSING = /\bstructuredClone\s*\(/;

for (const file of ["AHAWR_Workflow.json", "Run_Manager_v1.json"]) {
  const parsed = JSON.parse(fs.readFileSync(path.join(ROOT, file), "utf8"));
  for (const node of (Array.isArray(parsed) ? parsed[0] : parsed).nodes) {
    assert.ok(!MISSING.test(node.parameters.jsCode || ""), `${file}: ${node.name}`);
    // an id belongs to one install: every install finds its tables by name
    const table = node.parameters.dataTableId;
    assert.ok(!table || table.mode === "name", `${file}: ${node.name} names a table by id`);
  }
}
for (const file of ["board_engine.js", "board_overrides.js", "board_retrieval.js"]) {
  assert.ok(!MISSING.test(fs.readFileSync(path.join(SRC, file), "utf8")), file);
}
console.log("workflow_sandbox_globals: ok");
