"""Tests for the pure mission lineage resolver in ``mission_lineage``.

The resolver joins runs only by the explicit lineage refs the dispatcher stores
(``mission_id``, ``task_id``, ``attempt``, ``parent_run``): never by session_id,
provider, cwd, time or title.  The run rows are built by hand here, no store and
no network is touched.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ahawr_runner import mission_lineage
from ahawr_runner.mission_lineage import resolve_mission_lineage


def run_row(
    run_id: str,
    role: str = "worker",
    mission_id: str | None = "m1",
    task_id: str | None = "T001",
    attempt: int | None = 1,
    parent_run: str | None = None,
    session_id: str = "sess-1",
) -> dict[str, Any]:
    """One runs-table row as the dispatcher would have tagged it."""
    return {
        "run_id": run_id,
        "role": role,
        "mission_id": mission_id,
        "task_id": task_id,
        "attempt": attempt,
        "parent_run": parent_run,
        "session_id": session_id,
        "status": "completed",
    }


def test_runs_group_by_mission_task_and_attempt_refs() -> None:
    runs = [
        run_row("arch-1", role="architect", task_id=None, attempt=None),
        run_row("w-1", attempt=1),
        run_row("r-1", role="reviewer", attempt=1, parent_run="w-1"),
        run_row("w-2", attempt=2, parent_run="r-1"),
        run_row("r-2", role="reviewer", attempt=2, parent_run="w-2"),
        run_row("w-3", task_id="T002", attempt=1),
    ]
    plan = {
        "tasks": [
            {"id": "T001", "dependencies": []},
            {"id": "T002", "dependencies": ["T001"]},
            {"id": "T003", "dependencies": ["T002"]},
        ]
    }
    graph = resolve_mission_lineage(runs, plan)

    assert graph["unresolved_runs"] == []
    mission = graph["missions"]["m1"]
    assert mission["architect_run_ids"] == ["arch-1"]
    attempts = mission["tasks"]["T001"]["attempts"]
    assert [attempt["attempt"] for attempt in attempts] == [1, 2]
    assert attempts[0]["worker_run_id"] == "w-1"
    assert attempts[0]["reviewer_chain"] == ["r-1"]
    assert attempts[0]["run_ids"] == ["w-1", "r-1"]
    assert attempts[1]["worker_run_id"] == "w-2"
    assert attempts[1]["reviewer_chain"] == ["r-2"]
    assert mission["tasks"]["T002"]["dependencies"] == ["T001"]
    # a plan task the runs never executed still appears, with no attempts
    assert mission["tasks"]["T003"]["attempts"] == []


def test_reviewer_retry_chain_is_ordered_by_parent_run() -> None:
    # input order is shuffled; the chain follows parent_run: w-1 -> r-1 -> r-2
    runs = [
        run_row("r-2", role="reviewer", parent_run="r-1"),
        run_row("r-1", role="reviewer", parent_run="w-1"),
        run_row("w-1"),
    ]
    graph = resolve_mission_lineage(runs)
    attempt = graph["missions"]["m1"]["tasks"]["T001"]["attempts"][0]
    assert attempt["worker_run_id"] == "w-1"
    assert attempt["reviewer_chain"] == ["r-1", "r-2"]
    assert attempt["run_ids"] == ["w-1", "r-1", "r-2"]


def test_reviewer_chain_with_a_parent_cycle_stays_bounded() -> None:
    runs = [
        run_row("r-a", role="reviewer", parent_run="r-b"),
        run_row("r-b", role="reviewer", parent_run="r-a"),
    ]
    graph = resolve_mission_lineage(runs)
    attempt = graph["missions"]["m1"]["tasks"]["T001"]["attempts"][0]
    assert attempt["worker_run_id"] is None
    assert sorted(attempt["reviewer_chain"]) == ["r-a", "r-b"]
    assert len(attempt["reviewer_chain"]) == 2


def test_runs_sharing_a_session_without_lineage_are_not_joined() -> None:
    tagged = run_row("run-tagged", session_id="shared-session")
    same_session = {
        "run_id": "run-legacy",
        "role": "worker",
        "session_id": "shared-session",
        "mission_id": None,
        "task_id": None,
        "attempt": None,
        "parent_run": None,
        "cwd": "/d/n8n",
        "created_at": "2026-11-30T00:00:00+00:00",
    }
    graph = resolve_mission_lineage([tagged, same_session])
    attempt = graph["missions"]["m1"]["tasks"]["T001"]["attempts"][0]
    assert attempt["run_ids"] == ["run-tagged"], (
        "the session id is not a join key: the untagged run does not ride with the tagged one"
    )
    assert [entry["run_id"] for entry in graph["unresolved_runs"]] == ["run-legacy"]


def test_two_tasks_in_one_session_stay_separate() -> None:
    graph = resolve_mission_lineage(
        [
            run_row("w-a", session_id="sess-9"),
            run_row("w-b", task_id="T002", session_id="sess-9"),
        ]
    )
    tasks = graph["missions"]["m1"]["tasks"]
    assert tasks["T001"]["attempts"][0]["run_ids"] == ["w-a"]
    assert tasks["T002"]["attempts"][0]["run_ids"] == ["w-b"]
    assert graph["unresolved_runs"] == []


def test_legacy_run_without_refs_lands_in_unresolved_runs_with_reason() -> None:
    legacy_a = {
        "run_id": "run-old-a",
        "role": "worker",
        "session_id": "old-session-a",
        "cwd": "/d/n8n",
        "created_at": "2025-01-01T00:00:00+00:00",
        "status": "completed",
    }
    legacy_b = {
        "run_id": "run-old-b",
        "role": "reviewer",
        "session_id": "old-session-b",
        "cwd": "/d/n8n",
        "created_at": "2025-01-01T00:00:00+00:00",
        "status": "completed",
    }
    graph = resolve_mission_lineage([legacy_a, legacy_b])
    assert not graph["missions"], "runs without refs resolve to no missions at all"
    assert len(graph["unresolved_runs"]) == 2
    for entry in graph["unresolved_runs"]:
        assert "no mission_id" in entry["reason"] and "no task_id" in entry["reason"]


def test_task_ref_without_mission_and_row_without_run_id_are_unresolved() -> None:
    graph = resolve_mission_lineage(
        [{"run_id": "run-x", "role": "worker", "mission_id": None, "task_id": "T004"}]
    )
    assert graph["unresolved_runs"] == [
        {"run_id": "run-x", "reason": "task T004 referenced by a run with no mission_id"}
    ]
    graph = resolve_mission_lineage([{"run_id": "", "role": "worker", "mission_id": "m1"}])
    assert graph["unresolved_runs"] == [
        {"run_id": "", "reason": "the run row has no run_id to join by"}
    ]
    assert not graph["missions"]


def test_mission_ref_on_a_non_architect_run_is_unresolved() -> None:
    graph = resolve_mission_lineage([run_row("run-w", task_id=None, attempt=None)])
    assert graph["unresolved_runs"] == [
        {
            "run_id": "run-w",
            "reason": "mission m1 referenced by a non-architect run with no task_id",
        }
    ]


def test_architect_worker_reviewer_entry_runs_give_the_same_graph() -> None:
    runs = [
        run_row("arch-1", role="architect", task_id=None, attempt=None),
        run_row("w-1"),
        run_row("r-1", role="reviewer", parent_run="w-1"),
        run_row("w-2", attempt=2, parent_run="r-1"),
        run_row("r-2", role="reviewer", attempt=2, parent_run="w-2"),
    ]
    plan = {"tasks": [{"id": "T001", "dependencies": []}, {"id": "T002", "dependencies": ["T001"]}]}
    graphs = [
        resolve_mission_lineage(runs, plan, entry_run_id=run_id)
        for run_id in ("arch-1", "w-1", "r-1", "w-2", "r-2")
    ]
    assert graphs[0] == graphs[1] == graphs[2] == graphs[3] == graphs[4], (
        "the graph anchored on any architect, worker or reviewer run is identical"
    )
    assert graphs[0]["missions"]["m1"]["architect_run_ids"] == ["arch-1"]
    assert "T002" in graphs[0]["missions"]["m1"]["tasks"], "the plan tasks join the entry mission"


def test_the_walk_from_the_entry_run_reaches_only_its_own_mission() -> None:
    runs = [
        run_row("arch-1", role="architect", task_id=None, attempt=None),
        run_row("w-1"),
        run_row("w-other", mission_id="m2", task_id="T009"),
    ]
    graph = resolve_mission_lineage(runs, entry_run_id="w-1")
    assert list(graph["missions"]) == ["m1"]
    assert [entry["run_id"] for entry in graph["unresolved_runs"]] == ["w-other"]
    assert "not reached from the entry run w-1" in graph["unresolved_runs"][0]["reason"]


def test_unknown_entry_run_is_unresolved_with_reason() -> None:
    graph = resolve_mission_lineage([run_row("w-1")], entry_run_id="run-absent")
    assert graph["missions"] == {}
    assert graph["unresolved_runs"] == [
        {
            "run_id": "run-absent",
            "reason": "the entry run run-absent is not among the run rows given",
        },
        {
            "run_id": "w-1",
            "reason": (
                "run w-1 belongs to mission m1, "
                "not reached from the entry run run-absent"
            ),
        },
    ]


def test_the_resolver_imports_only_stdlib() -> None:
    source = Path(mission_lineage.__file__).read_text(encoding="utf-8")
    assert "import ahawr_runner" not in source
    assert "from ahawr_runner" not in source
