"""Builder of the synthetic 20-task mission fixture consumed by the export tests.

Run with ``python tests/fixtures/build_mission20_task_fixture.py``; it writes
``mission20_task_fixture.json`` next to itself. The fixture holds one mission
graph: an Architect run with a 20-task plan whose tasks declare dependencies, one
Worker run per task plus the retry attempts, Reviewer runs chained by ``parent_run``
with one re-ask, a run that shares the mission cwd and provider but carries no
lineage refs, and a legacy row written before the lineage columns existed. Every
id, session, model, cwd and timestamp here is made up: the builder reads no store,
no settings and no provider, so nothing real can leak into the JSON.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

FIXTURE_PATH = Path(__file__).with_name("mission20_task_fixture.json")

MISSION_ID = "mission-syn-20"
TASK_COUNT = 20
#: the plan tasks whose Worker ran a second time: the retry attempts of the fixture
RETRY_TASK_IDS: tuple[str, ...] = ("T07", "T12")
#: Reviewer runs as (task_id, attempt, review_number): review_number 1 is the verdict of
#: an attempt under its Worker run, a higher number the re-ask under the Reviewer before it
REVIEWS: tuple[tuple[str, int, int], ...] = (
    ("T01", 1, 1),
    ("T03", 1, 1),
    ("T03", 1, 2),  # the repeat review: the re-ask of T03's first verdict
    ("T05", 1, 1),
    ("T07", 1, 1),
    ("T12", 1, 1),
    ("T12", 2, 1),
)
#: the engine names the runner registers (engine_builtins.BUILTIN_ADAPTERS) paired with a
#: provider name that rides it (config.py provider names, provider_templates.json rows);
#: every engine and provider in the fixture comes from these pairs
ENGINE_BY_PROVIDER: dict[str, str] = {
    "anthropic": "claude",
    "openai": "codex",
    "hermes": "hermes",
    "opencode": "cli",
}
#: the provider/engine rotation the Worker runs walk through, so the fixture carries
#: several supported values rather than one
PROVIDER_ROTATION: tuple[str, ...] = ("anthropic", "openai", "hermes", "opencode")
#: a workdir that is not a mission directory: the unrelated run shares it with the mission runs
FIXTURE_CWD = "scratchpad/mission20-synthetic"
ARCHITECT_RUN_ID = "run_a000"
UNRELATED_RUN_ID = "run_ff01"
UNRELATED_PROVIDER = "anthropic"
LEGACY_RUN_ID = "run_ff02"
CREATED_AT_BASE = datetime(2026, 11, 20, 8, 0, 0, tzinfo=UTC)
#: synthetic cadence: each run row is created RUN_STEP_SECONDS after the previous one
RUN_STEP_SECONDS = 300
#: synthetic wall time from a run's start to its finish
RUN_DURATION_SECONDS = 180
WORKER_RUN_COUNT = TASK_COUNT + len(RETRY_TASK_IDS)
UNRELATED_SEQUENCE = 1 + WORKER_RUN_COUNT + len(REVIEWS)
LEGACY_SEQUENCE = UNRELATED_SEQUENCE + 1
#: shapes the secret redactor of mission_export flags; none of these appear in the fixture
SECRET_SHAPES: tuple[str, ...] = ("sk-", "ghp_", "github_pat_", "xox", "bearer ", "api_key")


def _task_ids() -> list[str]:
    """The plan task ids, ``T01`` to ``T20`` in plan order."""
    return [f"T{index:02d}" for index in range(1, TASK_COUNT + 1)]


def _task_index(task_id: str) -> int:
    """The number of a plan task id, the only part of the id the run ids encode."""
    return int(task_id[1:])


def _iso(offset_seconds: int) -> str:
    """A synthetic timestamp: offset_seconds after CREATED_AT_BASE."""
    return (CREATED_AT_BASE + timedelta(seconds=offset_seconds)).isoformat()


def _worker_run_id(task_id: str, attempt: int) -> str:
    """The synthetic id of one Worker attempt, run_ + task number + attempt number."""
    return f"run_{_task_index(task_id):02d}{attempt:02d}"


def _reviewer_run_id(task_id: str, attempt: int, review_number: int) -> str:
    """The synthetic id of one Reviewer run of an attempt, marked by the ``f`` letter."""
    return f"run_{_task_index(task_id):02d}{attempt:02d}f{review_number:02d}"


def _run_row(
    run_id: str,
    role: str,
    provider: str,
    sequence: int,
    *,
    mission_id: str | None = None,
    task_id: str | None = None,
    attempt: int | None = None,
    parent_run: str | None = None,
    architect_run: str | None = None,
    engine: str | None = None,
) -> dict[str, Any]:
    """One run row as the runs store returns it: the columns plus the lineage refs."""
    created_at = _iso(sequence * RUN_STEP_SECONDS)
    return {
        "run_id": run_id,
        "kind": "run",
        "session_id": f"synth-session-{sequence:04d}",
        "claude_session_id": f"synth-engine-session-{sequence:04d}",
        "role": role,
        "model": "synthetic-model",
        "provider": provider,
        # an unknown provider (the legacy row) gets no engine, never a guessed one
        "engine": engine if engine is not None else ENGINE_BY_PROVIDER.get(provider),
        "cwd": FIXTURE_CWD,
        "input": f"synthetic prompt {sequence:04d}",
        "output": f"synthetic result {sequence:04d}",
        "status": "completed",
        "error_code": None,
        "error_message": None,
        "cost_usd": 0.0,
        "num_turns": 1,
        "context_tokens": 1000 + sequence,
        "details": "{}",
        "created_at": created_at,
        "started_at": _iso(sequence * RUN_STEP_SECONDS + 60),
        "finished_at": _iso(sequence * RUN_STEP_SECONDS + 60 + RUN_DURATION_SECONDS),
        "mission_id": mission_id,
        "task_id": task_id,
        "attempt": attempt,
        "parent_run": parent_run,
        "architect_run": architect_run,
    }


def _architect_run() -> dict[str, Any]:
    """The Architect run that wrote the 20-task plan: a mission ref, no task and no attempt."""
    return _run_row(ARCHITECT_RUN_ID, "architect", "anthropic", 0, mission_id=MISSION_ID)


def _worker_runs() -> list[dict[str, Any]]:
    """One Worker run per plan task; a retry task's second attempt hangs under the Reviewer
    verdict of the first attempt, the shape a fresh retry is dispatched with."""
    runs: list[dict[str, Any]] = []
    for task_id in _task_ids():
        attempts = 2 if task_id in RETRY_TASK_IDS else 1
        for attempt in range(1, attempts + 1):
            parent_run = _reviewer_run_id(task_id, 1, 1) if attempt == 2 else None
            runs.append(
                _run_row(
                    run_id=_worker_run_id(task_id, attempt),
                    role="worker",
                    provider=PROVIDER_ROTATION[len(runs) % len(PROVIDER_ROTATION)],
                    sequence=len(runs) + 1,
                    mission_id=MISSION_ID,
                    task_id=task_id,
                    attempt=attempt,
                    parent_run=parent_run,
                    architect_run=ARCHITECT_RUN_ID,
                )
            )
    return runs


def _reviewer_runs() -> list[dict[str, Any]]:
    """Reviewer runs chained by parent_run: an attempt's verdict under its Worker run, each
    re-ask under the Reviewer run that asked for it."""
    runs: list[dict[str, Any]] = []
    for review_number, (task_id, attempt, number) in enumerate(REVIEWS, start=1):
        parent_run = (
            _reviewer_run_id(task_id, attempt, number - 1)
            if number > 1
            else _worker_run_id(task_id, attempt)
        )
        runs.append(
            _run_row(
                run_id=_reviewer_run_id(task_id, attempt, number),
                role="reviewer",
                provider=PROVIDER_ROTATION[review_number % len(PROVIDER_ROTATION)],
                sequence=WORKER_RUN_COUNT + review_number,
                mission_id=MISSION_ID,
                task_id=task_id,
                attempt=attempt,
                parent_run=parent_run,
                architect_run=ARCHITECT_RUN_ID,
            )
        )
    return runs


def _unrelated_run() -> dict[str, Any]:
    """A run of the fixture cwd and provider with no mission, task, attempt or parent: it
    shares the workdir and the provider but no lineage, so it joins no mission graph."""
    return _run_row(UNRELATED_RUN_ID, "worker", UNRELATED_PROVIDER, UNRELATED_SEQUENCE)


def _legacy_run() -> dict[str, Any]:
    """A row written before the lineage columns existed: no refs and no engine to join by."""
    return _run_row(LEGACY_RUN_ID, "worker", "", LEGACY_SEQUENCE, engine=None)


def _plan_tasks() -> list[dict[str, Any]]:
    """The 20 plan tasks: each depends on the task before it, every fifth also on the task
    five places back, so the dependency lines of the plan are visible to the resolver."""
    tasks: list[dict[str, Any]] = []
    for index in range(1, TASK_COUNT + 1):
        dependencies: list[str] = [] if index == 1 else [f"T{index - 1:02d}"]
        if index % 5 == 0 and index > 5:
            dependencies.append(f"T{index - 5:02d}")
        tasks.append(
            {
                "id": f"T{index:02d}",
                "title": f"synthetic task {index:02d}",
                "objective": f"fixture objective {index:02d}",
                "dependencies": dependencies,
            }
        )
    return tasks


def _check(fixture: dict[str, Any]) -> None:
    """The invariants the fixture promises, checked before it is written out."""
    runs = fixture["runs"]
    run_ids = [str(run["run_id"]) for run in runs]
    reviewer_ids = {run["run_id"] for run in runs if run["role"] == "reviewer"}
    engines = {run["engine"] for run in runs} - {None}
    providers = {run["provider"] for run in runs} - {""}
    unrelated = next(run for run in runs if run["run_id"] == UNRELATED_RUN_ID)
    legacy = next(run for run in runs if run["run_id"] == LEGACY_RUN_ID)
    serialized = json.dumps(fixture)
    assert len(fixture["tasks"]) == TASK_COUNT, "the plan must carry exactly 20 tasks"
    assert len(run_ids) == len(set(run_ids)), "run ids must be unique"
    assert all(run_id.startswith("run_") for run_id in run_ids), "ids are synthetic, run_ + hex"
    assert len({run["session_id"] for run in runs}) == len(runs), "each run has its own session_id"
    assert engines <= set(ENGINE_BY_PROVIDER.values()), f"unsupported engine: {sorted(engines)}"
    assert providers <= set(ENGINE_BY_PROVIDER), f"unsupported provider: {sorted(providers)}"
    retries = [run for run in runs if run["attempt"] == 2 and run["role"] == "worker"]
    assert len(retries) >= 2, "no retry attempts"
    assert {run["task_id"] for run in retries} == set(RETRY_TASK_IDS), "retry runs missing"
    assert any(
        run["parent_run"] in reviewer_ids
        for run in runs
        if run["role"] == "reviewer" and run["parent_run"]
    ), "no repeat review chained under a reviewer"
    assert unrelated["mission_id"] is None and unrelated["task_id"] is None
    assert unrelated["parent_run"] is None and unrelated["architect_run"] is None
    assert unrelated["cwd"] == FIXTURE_CWD and unrelated["provider"] == UNRELATED_PROVIDER
    assert all(
        legacy[key] is None
        for key in ("mission_id", "task_id", "attempt", "parent_run", "architect_run")
    ), "the legacy row must carry no lineage refs"
    assert legacy["engine"] is None, "the legacy row must carry no engine"
    assert not any(shape in serialized for shape in SECRET_SHAPES), "secret-shaped text in fixture"


def build_fixture() -> dict[str, Any]:
    """The fixture document: the mission row, the plan tasks and every run row of the graph."""
    return {
        "fixture_name": "mission20_task_fixture",
        "purpose": "synthetic mission graph for the mission lineage and export tests",
        "mission": {
            "mission_id": MISSION_ID,
            "name": "synthetic 20-task mission",
            "objective": "fixture mission with no real work",
            "working_directory": FIXTURE_CWD,
            "version": "0.0.0",
            "enabled": True,
        },
        "tasks": _plan_tasks(),
        "runs": [
            _architect_run(),
            *_worker_runs(),
            *_reviewer_runs(),
            _unrelated_run(),
            _legacy_run(),
        ],
        "retry_task_ids": list(RETRY_TASK_IDS),
        "repeat_review_task_ids": [task_id for task_id, _, number in REVIEWS if number > 1],
        "unrelated_run_id": UNRELATED_RUN_ID,
        "legacy_run_id": LEGACY_RUN_ID,
    }


def main() -> None:
    fixture = build_fixture()
    _check(fixture)
    payload = json.dumps(fixture, indent=2, ensure_ascii=False) + "\n"
    FIXTURE_PATH.write_text(payload, encoding="utf-8")
    print(
        f"wrote {FIXTURE_PATH}: {len(fixture['tasks'])} plan tasks, "
        f"{len(fixture['runs'])} runs, {len(fixture['retry_task_ids'])} retry tasks"
    )


if __name__ == "__main__":
    main()
