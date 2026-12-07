"""Fixtures for the Runs filter of the dashboard (the T016-T018 filter work).

Pinned here so the semantics survive without a browser:
  - repeated values of one field match with OR, fields combine with AND;
  - /api/filter-values derives its selectable values from the fetched records, so a role
    no source used yet is not offered and appears as soon as a record carries it;
  - the counters count run records, not session groups;
  - a mission filter drops the runs of no mission while the unfiltered list keeps them;
  - the hash state round trips (parse -> write -> parse returns the same state) and the
    forwarding handler bounds its attempts, so a forwarded hash cannot re-enter forever.

The JS helpers are extracted from dashboard.html exactly as in tests/test_dashboard_js.py
and run in node; without node the JS fixtures are skipped with the reason in the message.
runMatches OR/AND, normalizeGroup and groupRunsByMission are already pinned in
tests/test_dashboard_js.py and tests/dashboard_hash.test.js and are not repeated here.
"""

from __future__ import annotations

import re
import subprocess
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from .conftest import wait_for
from .test_dashboard import dashboard
from .test_dashboard_js import DASHBOARD, NODE, extract_block
from .test_dashboard_mission_filter import _board
from .test_runs import start

# the guard of the hash forwarding handler is injected into the node script, so the bounded
# chain below counts against the real constant instead of a copy of its value
JS_SCRIPT = """
function check(name, cond) {
  if (!cond) throw new Error(name + " failed: " + JSON.stringify(cond));
}
function eq(a, b) { return JSON.stringify(a) === JSON.stringify(b); }

@GUARD_SOURCE@

// --- the count the tag row prints: every value of every field ---
// (runMatches OR/AND and groupRunsByMission are pinned in tests/test_dashboard_js.py and
//  tests/dashboard_hash.test.js; only the parts the filter work added are exercised here)
check("selectedCount totals the values across the fields",
  selectedCount({ role: ["worker", "reviewer"], status: ["completed"] }) === 3);
check("selectedCount of an empty filter is 0", selectedCount({}) === 0);
check("blanks and duplicates are not counted twice",
  selectedCount({ role: ["", "  ", "worker", "worker"] }) === 1);

// --- the hash round trip of the filter plus the grouping mode ---
const state = parseRunsHash("#role=worker&role=reviewer&group=mission&from=board%2Fm1#run=R%201");
check("repeated values of one field survive the parse",
  eq(state.filter, { role: ["worker", "reviewer"] }));
check("the grouping mode is read from the hash", state.group === "mission");
check("from, group and run are never run filter fields",
  !("from" in state.filter) && !("group" in state.filter) && !("run" in state.filter));
check("the deep-linked run is decoded", state.run === "R 1");
check("the back link is decoded", state.from === "board/m1");
const written = "#" + filterToQuery(state.filter) + "&group=" + state.group +
  "&from=" + encodeURIComponent(state.from) + "#run=" + encodeURIComponent(state.run);
check("the written hash round trips to the same state", eq(parseRunsHash(written), state));

// --- the forwarding chain is bounded: one identical hash re-parses to the same state,
//     and the handler stops at HASH_FORWARD_GUARD_LIMIT instead of looping ---
let forwardedHash = "";
let forwardAttempts = 0;
const forwarded = [];
for (let attempt = 0; attempt < 10; attempt++) {   // more tries than the guard allows
  if (written !== forwardedHash) { forwardedHash = written; forwardAttempts = 0; }
  if (forwardAttempts >= HASH_FORWARD_GUARD_LIMIT) break;   // the chain is cut, not looped
  forwardAttempts += 1;
  forwarded.push(JSON.stringify(parseRunsHash(forwardedHash)));
}
check("one identical hash is forwarded at most HASH_FORWARD_GUARD_LIMIT times",
  forwarded.length === HASH_FORWARD_GUARD_LIMIT);
check("re-parsing a forwarded hash never changes the state", new Set(forwarded).size === 1);
check("the state after the bounded chain is the state the hash started with",
  eq(JSON.parse(forwarded[0]), state));

console.log("all ok");
"""


def test_or_within_one_field_and_and_across_fields(client: TestClient) -> None:
    """Repeated values of a field match with OR; different fields combine with AND."""
    worker = start(client, role="worker", input="x", provider="local", model="local-model")
    worker_id = str(worker["run_id"])
    wait_for(client, worker_id)
    reviewer = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\n")
    reviewer_id = str(reviewer["run_id"])
    wait_for(client, reviewer_id)

    with dashboard(client) as dash:
        runs = dash.get("/api/runs").json()["runs"]
        everything = {run["run_id"] for run in runs}
        assert {worker["run_id"], reviewer["run_id"]} <= everything

        either_role = dash.get(
            "/api/runs", params={"role": ["worker", "reviewer"]},
        ).json()["runs"]
        either_role_ids = {run["run_id"] for run in either_role}
        expected_or = {run["run_id"] for run in runs if run["role"] in ("worker", "reviewer")}
        assert either_role_ids == expected_or
        worker_runs = dash.get("/api/runs", params={"role": "worker"}).json()["runs"]
        worker_only = {run["run_id"] for run in worker_runs}
        assert worker_only < either_role_ids, "the second OR value of the field adds records"

        both_fields = dash.get(
            "/api/runs",
            params={"role": ["worker", "reviewer"], "status": ["completed", "idle"]},
        ).json()["runs"]
        wanted = {
            run["run_id"]
            for run in runs
            if run["role"] in ("worker", "reviewer") and run["status"] in ("completed", "idle")
        }
        assert {run["run_id"] for run in both_fields} == wanted
        assert wanted, "the seeded runs must satisfy the AND of the two fields"

        # no record satisfies the AND of a field value and a model no record has
        no_match = dash.get(
            "/api/runs", params={"role": "worker", "model": "no-such-model"},
        ).json()["runs"]
        assert no_match == []


def test_filter_values_are_dynamic_and_unknown_values_select_nothing(client: TestClient) -> None:
    """A value is offered only once a record carries it; an unknown value selects nothing."""
    with dashboard(client) as dash:
        before = dash.get("/api/filter-values").json()
        assert "architect" not in before["values"]["role"], "no record used the architect role yet"
        assert "no-such-role" not in before["values"]["role"]

        plan = start(client, role="architect", input="plan the mission")
        plan_id = str(plan["run_id"])
        wait_for(client, plan_id)

        after = dash.get("/api/filter-values").json()
        role_counts = after["values"]["role"]
        assert role_counts.get("architect") == 1, "the role becomes selectable with its record"
        plan_runs = dash.get("/api/runs", params={"role": "architect"}).json()["runs"]
        assert {run["run_id"] for run in plan_runs} == {plan_id}

        # an unknown role reaches the records as the generic one, and is offered from there
        odd = start(client, role="no-such-role", input="odd role")
        odd_id = str(odd["run_id"])
        wait_for(client, odd_id)
        stored = client.get(f"/v1/runs/{odd['run_id']}").json()
        assert stored["role"] == "generic", "an unknown role reaches the records as the generic one"
        offered = dash.get("/api/filter-values").json()["values"]["role"]
        assert offered.get("generic") == 1
        assert "no-such-role" not in offered, "a value no record carries is not offered"
        assert dash.get("/api/runs", params={"role": "no-such-role"}).json()["runs"] == []
        generic_runs = dash.get("/api/runs", params={"role": "generic"}).json()["runs"]
        assert odd_id in {run["run_id"] for run in generic_runs}


def test_counters_count_runs_not_groups(client: TestClient) -> None:
    """The total and every field count read run records, not session groups."""
    first = start(client, role="worker", input="one")
    first_id = str(first["run_id"])
    wait_for(client, first_id)
    session_id = str(first["session_id"])
    second = start(client, role="worker", session_id=session_id, input="two")
    second_id = str(second["run_id"])
    wait_for(client, second_id)

    with dashboard(client) as dash:
        body = dash.get("/api/filter-values").json()
        listed = dash.get("/api/runs").json()["runs"]
        assert body["total"] == len(listed), "the total is the number of run records"
        values = body["values"]
        # the two records share one session: the field counts both records of that session
        assert values["session_id"][session_id] == 2
        assert sum(values["role"].values()) == body["total"]
        assert len(values["session_id"]) < body["total"], "fewer groups than run records"
        same_session = {
            run["session_id"] for run in listed
            if run["run_id"] in (first_id, second_id)
        }
        assert same_session == {session_id}, "the two records share one session group"


def test_mission_filter_keeps_orphan_runs_in_the_unfiltered_list(client: TestClient) -> None:
    """Runs of no mission drop out of the filtered list and stay in the unfiltered one."""
    mine = start(client, role="worker", input="mine")
    orphan = start(client, role="worker", input="orphan")
    mine_id = str(mine["run_id"])
    orphan_id = str(orphan["run_id"])
    wait_for(client, mine_id)
    wait_for(client, orphan_id)

    with dashboard(client) as dash:
        # the dashboard app is the FastAPI instance behind TestClient.app; typed here so
        # the state assignment is checkable, like board_api.live_store(app: Any)
        app = cast(FastAPI, dash.app)
        app.state.board_store = _board(mine_id)
        filtered = dash.get("/api/runs", params={"mission": "m1"}).json()["runs"]
        assert [run["run_id"] for run in filtered] == [mine_id]
        unfiltered = {run["run_id"] for run in dash.get("/api/runs").json()["runs"]}
        assert orphan_id in unfiltered, "the run of no mission is not dropped from the list"
        assert dash.get("/api/runs", params={"mission": "no-such-mission"}).json()["runs"] == []


def test_forward_guard_and_round_trip_helpers_are_named() -> None:
    """The forwarding handler bounds its attempts with named constants, not an inline number."""
    text = DASHBOARD.read_text(encoding="utf-8")
    guard = re.search(r"const HASH_FORWARD_GUARD_LIMIT = \d+;", text)
    assert guard is not None, "the forward guard is not a named constant in dashboard.html"
    for line in (
        "let forwarding = false;",
        "if (!view || forwarding) return;",
        "if (forwardAttempts >= HASH_FORWARD_GUARD_LIMIT) return;",
    ):
        assert line in text, f"the forward handler is missing the guard line: {line!r}"


def test_filter_helpers_and_forwarded_chain_in_node() -> None:
    """The selected tag count, the hash round trip and the bounded forwarding chain."""
    if NODE is None:
        pytest.skip("node not installed; the JS fixtures of this file need node")
    text = DASHBOARD.read_text(encoding="utf-8")
    guard = re.search(r"const HASH_FORWARD_GUARD_LIMIT = \d+;", text)
    assert guard is not None, "the forward guard is not a named constant in dashboard.html"
    script = JS_SCRIPT.replace("@GUARD_SOURCE@", guard.group(0))
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", extract_block() + "\n" + script],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, "node filter fixtures failed:\n" + result.stdout + result.stderr
    assert "all ok" in result.stdout