"""The run totals of the reporting database: the rows, the loader and the dashboard's reads."""

from typing import Any

import httpx

from ahawr_runner import run_totals
from ahawr_runner.config import DEFAULT_EVENT_RETENTION_DAYS
from ahawr_runner.events import EventLog
from ahawr_runner.mission_stats import StatsSnapshot, stats_for_runs, token_totals
from ahawr_runner.remote_manager import RemoteRunManager
from ahawr_runner.run_totals import TotalsLoader, run_facts, totals_dsn
from ahawr_runner.store import Store


def _run(run_id: str, **extra: Any) -> dict[str, Any]:
    return {
        "run_id": run_id, "kind": "run", "session_id": f"s_{run_id}", "role": "worker",
        "model": "asked", "provider": "local", "status": "completed", "cost_usd": 1.5,
        "started_at": "2026-12-01T10:00:00+00:00", "finished_at": "2026-12-01T10:30:00+00:00",
        "input": "the prompt", "output": "the answer", "details": {}, **extra,
    }


STEPS = [
    {"seq": 1, "kind": "text", "text": "x"},
    {"seq": 2, "kind": "step", "input_tokens": 10, "output_tokens": 5, "generation_ms": 100,
     "ttft_ms": 7, "tokens_per_s": 50.0},
    {"seq": 3, "kind": "compact"},
    {"seq": 4, "kind": "step", "output_tokens": 15, "cache_read_tokens": 30,
     "generation_ms": 300},
]


def test_the_rows_hold_the_totals_of_the_steps_and_no_texts() -> None:
    fact, rows = run_facts(_run("run_a", details={"model": "ran"}), STEPS)
    assert [row["kind"] for row in rows] == ["step", "compact", "step"]
    assert (fact["steps"], fact["compactions"], fact["tokens_source"]) == (2, 1, "events")
    assert (fact["input_tokens"], fact["output_tokens"], fact["generation_ms"]) == (10, 20, 400)
    assert fact["model"] == fact["record"]["model"] == "ran"
    assert "input" not in fact["record"] and "output" not in fact["record"]
    assert rows[0]["ttft_ms"] == 7 and "ttft_ms" not in rows[0]["entry"]


def test_a_run_without_its_event_log_keeps_the_usage_totals() -> None:
    usage = {"input_tokens": 3, "output_tokens": 4, "cache_read_input_tokens": 9}
    fact, rows = run_facts(_run("run_old", details={"usage": usage}), [])
    assert rows == [] and fact["tokens_source"] == "usage"
    assert (fact["output_tokens"], fact["cache_read_tokens"], fact["steps"]) == (4, 9, 0)


def test_the_totals_are_off_without_the_flag_or_the_database() -> None:
    assert totals_dsn({"AHAWR_REPORTS_DSN": "postgresql://x"}) == ""
    assert totals_dsn({"CLAUDE_RUNNER_RUN_TOTALS": "1"}) == ""
    both = {"CLAUDE_RUNNER_RUN_TOTALS": "1", "AHAWR_REPORTS_DSN": "postgresql://x"}
    assert totals_dsn(both) == "postgresql://x"


def test_event_logs_are_kept_by_default(tmp_path: Any) -> None:
    old = tmp_path / "run_old.jsonl"
    old.write_text("{}\n")
    import os

    os.utime(old, (0, 0))
    EventLog(tmp_path, DEFAULT_EVENT_RETENTION_DAYS)
    assert old.exists()


class FakeTotals:
    def __init__(self) -> None:
        self.saved: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
        self.loads: list[list[str]] = []

    def migrate(self) -> None:
        pass

    def stored_ids(self) -> set[str]:
        return set(self.saved)

    def save(self, facts: list[tuple[dict[str, Any], list[dict[str, Any]]]]) -> None:
        for fact, rows in facts:
            self.saved[fact["run_id"]] = (fact["record"], [row["entry"] for row in rows])

    def load(self, run_ids: list[str]) -> dict[str, Any]:
        self.loads.append(run_ids)
        return {i: self.saved[i] for i in run_ids if i in self.saved}

    def compaction_ids(self, session_ids: list[str]) -> list[str]:
        return [
            run_id for run_id, (record, _) in self.saved.items()
            if record["kind"] == "compact" and record["session_id"] in session_ids
        ]


def test_the_loader_writes_each_finished_run_once_in_batches(
    tmp_path: Any, monkeypatch: Any
) -> None:
    monkeypatch.setattr(run_totals, "LOAD_BATCH_RUNS", 2)
    store = Store(tmp_path / "runner.sqlite")
    for number in range(3):
        store.create_run(
            run_id=f"run_{number}", session_id="s", claude_session_id="c", cwd="/w",
            status="completed", finished_at=f"2026-12-01T10:0{number}:00+00:00",
        )
    store.create_run(run_id="run_live", session_id="s", claude_session_id="c", cwd="/w")
    totals = FakeTotals()
    loader = TotalsLoader(store, EventLog(tmp_path / "events"), totals)  # type: ignore[arg-type]
    assert loader.tick() == 1
    assert loader.tick() == 0
    assert loader.tick() == 0
    assert sorted(totals.saved) == ["run_0", "run_1", "run_2"]
    store.close()


def test_the_dashboard_takes_stored_runs_from_the_database_without_asking_the_runner() -> None:
    totals = FakeTotals()
    totals.save([run_facts(_run("run_a"), STEPS)])
    totals.save([run_facts(_run("run_c", kind="compact", session_id="s_run_a"), STEPS[1:2])])
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(500)

    manager = RemoteRunManager(
        "http://runner", "k", transport=httpx.MockTransport(handler),
        totals=totals,  # type: ignore[arg-type]
    )
    snapshot = StatsSnapshot(manager, ["run_a"])  # type: ignore[arg-type]
    assert [run["run_id"] for run in snapshot.expanded_runs] == ["run_a", "run_c"]
    assert token_totals(manager, ["run_a"])["output"] == 25  # type: ignore[arg-type]
    figures = stats_for_runs(manager, ["run_a"])  # type: ignore[arg-type]
    assert (figures["compactions"], figures["worker_hours"]) == (1, 1.0)
    assert manager.store.get_figure_record("run_a")["status"] == "completed"  # type: ignore[index]
    assert calls == []
    loads = len(totals.loads)
    StatsSnapshot(manager, ["run_a"])  # type: ignore[arg-type]
    assert all(batch == [] for batch in totals.loads[loads:])  # a stored run is read once


def test_a_failing_database_leaves_the_runner_as_the_source() -> None:
    class Broken(FakeTotals):
        def load(self, run_ids: list[str]) -> dict[str, Any]:
            raise OSError("database down")

    manager = RemoteRunManager("http://runner", "k", totals=Broken())  # type: ignore[arg-type]
    assert manager.stored_stats(["run_a"]) == ({}, {})
