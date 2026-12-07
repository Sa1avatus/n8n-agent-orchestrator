"""Mission and task statistics with run linkage (ahawr_runner/board_stats.py):
the mission card and the per-task / per-attempt figures, built on
``mission_stats.stats_for_runs``."""

import json
from datetime import datetime, timedelta
from typing import Any

import pytest

from ahawr_runner import mission_stats
from ahawr_runner.board import InMemoryBoardStore, Mission
from ahawr_runner.board_stats import mission_card_stats, task_stats
from ahawr_runner.config import Settings
from ahawr_runner.events import EventLog
from ahawr_runner.mission_stats import (
    StatsSnapshot,
    stats_diagnostics,
    stats_for_runs,
    token_totals,
)
from ahawr_runner.runs import BATCH_RUN_IDS_MAX, RunManager
from ahawr_runner.store import Store

PRICING_ENV = {
    "CLAUDE_RUNNER_LOCAL_PRICE_SONNET": "2,10,0.2,4",
    "CLAUDE_RUNNER_LOCAL_PRICE_HAIKU": "1,5,0.1,1.25",
    "CLAUDE_RUNNER_LOCAL_PRICE_THINKING_OFF": "haiku",
    "CLAUDE_RUNNER_LOCAL_PRICE_THINKING_ON": "sonnet",
}


def seed_mission(board: InMemoryBoardStore) -> None:
    """The store updates rows but has no create: put the mission row in directly."""
    board._missions["m1"] = Mission(mission_id="m1", state_namespace="sk1", name="Mission one")


@pytest.fixture
def runs(settings: Settings) -> Store:
    return Store(settings.data_dir / "test.sqlite")


@pytest.fixture
def manager(settings: Settings, runs: Store) -> RunManager:
    env = {
        "CLAUDE_RUNNER_DATA_DIR": str(settings.data_dir),
        "CLAUDE_RUNNER_CLAUDE_BIN": settings.claude_bin,
        "CLAUDE_RUNNER_WORKSPACE": str(settings.workspace),
        "CLAUDE_RUNNER_PATH_MAP": ";".join(
            f"{src_path}={dst_path}" for src_path, dst_path in settings.path_map
        ),
        "CLAUDE_RUNNER_MAX_CONCURRENT": "2",
        "CLAUDE_RUNNER_COMPACT_MIN_TOKENS": "2500",
        **PRICING_ENV,
    }
    s = Settings.from_env(env)
    object.__setattr__(s, "interrupt_grace_seconds", 2.0)
    return RunManager(s, runs)


def add_run(
    store: Store,
    run_id: str,
    session_id: str,
    role: str,
    started: datetime,
    finished: datetime | None,
    cost_usd: float,
    provider: str = "",
    kind: str = "run",
    details: dict[str, Any] | None = None,
) -> None:
    store.create_run(
        run_id=run_id,
        session_id=session_id,
        claude_session_id=run_id,
        role=role,
        model="m",
        provider=provider,
        cwd="/tmp",
        input="x",
        status="queued",
        cost_usd=cost_usd,
        kind=kind,
        details=json.dumps(details or {}),
        started_at=started.isoformat(),
        finished_at=finished.isoformat() if finished else None,
    )
    if finished:
        store.update_run(run_id, status="completed")


def write_events(log: EventLog, run_id: str, entries: list[dict[str, Any]]) -> None:
    log.open(run_id)
    for entry in entries:
        log.add(run_id, entry)
    log.close(run_id)


def mission_board(manager: RunManager, settings: Settings) -> InMemoryBoardStore:
    board = InMemoryBoardStore()
    seed_mission(board)
    board.update_hermes_config(None, profile_id="claude-code", max_attempts_per_task=2)
    board.add_queue("m1", None, attempts_per_task=4)
    return board


def event(state_key: str, **fields: Any) -> dict[str, Any]:
    row = {"state_key": state_key, "created_at": "2026-01-01T00:00:00+00:00"}
    row.update(fields)
    return row


class CountingStore:
    """Store facade counting the get_run / list_runs calls the stats chain makes."""

    def __init__(self, store: Store) -> None:
        self._store = store
        self.get_run_calls = 0
        self.list_runs_calls = 0

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        self.get_run_calls += 1
        return self._store.get_run(run_id)

    def list_runs(
        self, limit: int = 50, session_id: str = "", role: str = "", status: str = ""
    ) -> list[dict[str, Any]]:
        self.list_runs_calls += 1
        return self._store.list_runs(limit, session_id, role, status)


class SessionCountingStore(CountingStore):
    """CountingStore that also records how many times each session id was listed."""

    def __init__(self, store: Store) -> None:
        super().__init__(store)
        self.session_queries: dict[str, int] = {}

    def list_runs(
        self, limit: int = 50, session_id: str = "", role: str = "", status: str = ""
    ) -> list[dict[str, Any]]:
        self.session_queries[session_id] = self.session_queries.get(session_id, 0) + 1
        return super().list_runs(limit, session_id, role, status)


class CountingEvents:
    """Event log facade counting the events.read calls the stats chain makes."""

    def __init__(self, log: EventLog) -> None:
        self._log = log
        self.read_calls = 0

    def read(
        self, run_id: str, after: int = 0
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        self.read_calls += 1
        return self._log.read(run_id, after)


def attach_counting_transport(manager: RunManager) -> tuple[CountingStore, CountingEvents]:
    """Swap manager.store / manager.events for counting facades and return them.
    shortcut: counts only what the stats chain reads through these two facades;
    upgrade to a full transport wrapper if more call kinds need pinning."""
    store = CountingStore(manager.store)
    events = CountingEvents(manager.events)
    object.__setattr__(manager, "store", store)
    object.__setattr__(manager, "events", events)
    return store, events


# -------------------------------------------------------------------------- mission


def test_mission_card_stats_links_runs_through_the_event_log(
    manager: RunManager, settings: Settings
):
    board = mission_board(manager, settings)
    store = manager.store
    base = datetime(2026, 1, 1, 10, 0)
    add_run(store, "run_w1", "s1", "worker", base, base + timedelta(minutes=10), 2.0,
            provider="local")
    add_run(store, "run_w2", "s1", "worker", base + timedelta(minutes=20),
            base + timedelta(minutes=25), 1.0, provider="local")
    add_run(store, "run_r1", "s2", "reviewer", base + timedelta(minutes=30),
            base + timedelta(minutes=35), 0.5)
    add_run(store, "run_a1", "s3", "architect", base, base + timedelta(minutes=3),
            0.25)

    write_events(
        manager.events, "run_w1",
        [
            {"kind": "thinking_state", "t": 100, "thinking": "on"},
            {"kind": "step", "step": 1, "started": 110, "input_tokens": 1_000_000,
             "output_tokens": 100_000, "cache_read_tokens": 0, "cache_write_tokens": 0},
            {"kind": "thinking_switch", "t": 200, "thinking": "off"},
            {"kind": "step", "step": 2, "started": 210, "input_tokens": 1_000_000,
             "output_tokens": 100_000, "cache_read_tokens": 0, "cache_write_tokens": 0},
        ],
    )
    write_events(
        manager.events, "run_w2",
        [
            {"kind": "step", "step": 1, "started": 100, "input_tokens": 1_000_000,
             "output_tokens": 50_000, "cache_read_tokens": 200_000,
             "cache_write_tokens": 0},
            {"kind": "step", "step": 2, "started": 200, "input_tokens": 1_000_000,
             "output_tokens": 50_000, "cache_read_tokens": 300_000,
             "cache_write_tokens": 0},
        ],
    )

    board.append_event(
        "sk1",
        event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="worker_completed", worker_run_id="run_w1",
            worker_status="completed",
        ),
    )
    board.append_event(
        "sk1",
        event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="review_parsed", worker_run_id="run_w1",
            review_status="needs_changes", review_score=55.0,
            review_reason="not enough", reviewer_run_id="run_r1",
            reviewer_status="completed",
        ),
    )
    board.append_event(
        "sk1",
        event(
            "sk1", task_id="T001", task_index=0, task_attempt=1,
            event_type="worker_completed", worker_run_id="run_w2",
            worker_status="completed",
        ),
    )
    board.append_event(
        "sk1",
        event(
            "sk1", task_id="T001", task_index=0, task_attempt=1,
            event_type="review_parsed", worker_run_id="run_w2",
            review_status="pass", review_score=90.0,
            review_reason="ok", reviewer_run_id="run_r1",
            reviewer_status="completed", review_next_task="T002",
        ),
    )
    board.append_event(
        "sk1",
        event(
            "sk1", task_id="T002", task_index=1, task_attempt=0,
            event_type="worker_completed", worker_run_id="run_w1",
            worker_status="completed",
        ),
    )
    board.append_event(
        "sk1",
        event(
            "sk1", task_id="T002", task_index=1, task_attempt=0,
            event_type="reviewer_completed", reviewer_run_id="run_r1",
            reviewer_status="completed",
        ),
    )
    board.upsert_live_state(
        "sk1", None, plan={"tasks": [{"id": "T001"}, {"id": "T002"}]},
        task_index=1, task_attempt=0, status="active",
        worker_run_id="run_w2", worker_status="completed",
        reviewer_run_id="run_r1", reviewer_status="completed",
        architect_run_id="run_a1", architect_status="completed",
        last_review_score=90.0, last_review_reason="ok",
    )

    stats = mission_card_stats(manager, board, "sk1")
    assert stats["mission_id"] == "m1"
    assert stats["status"] == "active"
    # the mission's runs are the run ids of the Live State row and of the event rows
    assert stats["runs"] == 4
    # worker work: 10 min of run_w1 + 5 min of run_w2 = 0.25 h
    assert stats["worker_hours"] == pytest.approx(0.25, abs=0.01)
    assert stats["reviewer_minutes"] == 5
    assert stats["architect_minutes"] == 3
    assert stats["cost_estimate_usd"] == pytest.approx(3.75)
    # cost_real is the stored cost of the non-local runs (reviewer + architect)
    assert stats["cost_real_usd"] == pytest.approx(0.75)
    # the local price replaces the runner cost of the local runs:
    # run_w1: 1.0M in @1 + 0.1M out @5 = 1.5 (off) + 1.0M in @2 + 0.1M out @10 = 3 (on)
    # run_w2 has no mode entries, so both steps default to on (sonnet):
    #   1.0M in @2 + 0.05M out @10 + 0.2M cache_read @0.2 = 2.54,
    #   1.0M in @2 + 0.05M out @10 + 0.3M cache_read @0.2 = 2.56
    assert stats["cost_usd"] == pytest.approx(1.5 + 3 + 2.54 + 2.56 + 0.5 + 0.25, abs=0.01)
    assert stats["local_cost_usd"] is not None
    # thinking: run_w1's first step started while "on" was in force, the second after
    # the switch; run_w2 has no mode entries and defaults to on
    assert stats["thinking_runs"] == 3
    assert stats["thinking_off_runs"] == 1
    assert stats["thinking_steps"] == 4
    # on tokens: 1.1M (w1 s1) + 1.25M (w2 s1) + 1.35M (w2 s2); off: 1.1M (w1 s2)
    assert stats["thinking_tokens"] == 3_700_000
    assert stats["thinking_off_tokens"] == 1_100_000
    # attempts per task: distinct review rows of the task
    assert stats["tasks"]["T001"] == {
        "attempts": 2, "last_review_score": 90.0, "last_review_reason": "ok"
    }
    assert stats["tasks"]["T002"]["attempts"] == 1
    # the queue override wins over the hermes config's 2
    assert stats["max_attempts_per_task"] == 4
    # the run ids come from both the Live State row and the event rows;
    # a run that is in neither is not counted
    add_run(store, "run_x", "s9", "worker", base, base + timedelta(minutes=1), 1.0)
    stats = mission_card_stats(manager, board, "sk1")
    assert stats["runs"] == 4
    assert stats["cost_estimate_usd"] == pytest.approx(3.75)


def test_mission_card_stats_of_a_not_started_mission(manager: RunManager, settings: Settings):
    board = mission_board(manager, settings)
    stats = mission_card_stats(manager, board, "sk1")
    assert stats["status"] is None
    assert stats["runs"] == 0
    assert stats["worker_hours"] == 0.0
    assert stats["cost_estimate_usd"] == 0.0
    assert stats["cost_usd"] == 0.0
    assert stats["max_attempts_per_task"] == 4
    assert stats["tasks"] == {}


# --------------------------------------------------------------------------- tasks


def test_task_stats_with_per_attempt_time(manager: RunManager, settings: Settings):
    board = mission_board(manager, settings)
    store = manager.store
    base = datetime(2026, 1, 1, 10, 0)
    add_run(store, "run_w1", "s1", "worker", base, base + timedelta(minutes=5), 2.0)
    add_run(store, "run_r1", "s2", "reviewer", base + timedelta(minutes=5),
            base + timedelta(minutes=6), 0.5)
    add_run(store, "run_w2", "s1", "worker", base + timedelta(minutes=7),
            base + timedelta(minutes=12), 3.0)

    write_events(
        manager.events, "run_w1",
        [{"kind": "step", "step": 1, "started": 100, "input_tokens": 1_000_000,
          "output_tokens": 100_000, "cache_read_tokens": 0, "cache_write_tokens": 0}],
    )
    write_events(
        manager.events, "run_w2",
        [{"kind": "step", "step": 1, "started": 100, "input_tokens": 1_000_000,
          "output_tokens": 100_000, "cache_read_tokens": 0, "cache_write_tokens": 0}],
    )

    board.append_event(
        "sk1",
        event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="worker_completed", worker_run_id="run_w1",
            worker_status="completed",
        ),
    )
    board.append_event(
        "sk1",
        event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="review_parsed", worker_run_id="run_w1",
            review_status="needs_changes", review_score=55.0,
            review_reason="not enough", reviewer_run_id="run_r1",
            reviewer_status="completed",
        ),
    )
    board.append_event(
        "sk1",
        event(
            "sk1", task_id="T001", task_index=0, task_attempt=1,
            event_type="worker_completed", worker_run_id="run_w2",
            worker_status="completed",
        ),
    )
    board.append_event(
        "sk1",
        event(
            "sk1", task_id="T001", task_index=0, task_attempt=1,
            event_type="review_parsed", worker_run_id="run_w2",
            review_status="pass", review_score=90.0, review_reason="ok",
            reviewer_run_id="run_r1", reviewer_status="completed",
        ),
    )
    board.upsert_live_state(
        "sk1", None, plan={"tasks": [{"id": "T001"}, {"id": "T002"}]},
        task_index=0, task_attempt=1, status="active",
        worker_run_id="run_w2", worker_status="completed",
        reviewer_run_id="run_r1", reviewer_status="completed",
        last_review_score=90.0, last_review_reason="ok",
    )

    stats = task_stats(manager, board, "sk1", "T001")
    assert stats["mission_id"] == "m1"
    assert stats["task_id"] == "T001"
    assert stats["runs"] == 3
    assert stats["worker_hours"] == pytest.approx(0.167, abs=0.01)  # 5 + 5 min of the two attempts
    assert stats["reviewer_minutes"] == 1
    assert stats["cost_estimate_usd"] == pytest.approx(5.5)
    # per attempt: the attempt's worker run plus its reviewer run
    assert stats["attempts"] == 2
    assert stats["attempt_seconds"] == [pytest.approx(360.0), pytest.approx(300.0)]
    assert stats["attempts_detail"][0] == {
        "attempt": 0, "seconds": pytest.approx(360.0), "runs": ["run_r1", "run_w1"]
    }
    assert stats["attempts_detail"][1] == {
        "attempt": 1, "seconds": pytest.approx(300.0), "runs": ["run_r1", "run_w2"]
    }
    # no thinking entries: every step is counted as thinking on
    assert stats["thinking_runs"] == 2
    assert stats["thinking_off_runs"] == 0
    assert stats["thinking_tokens"] == 2_200_000
    assert stats["max_attempts_per_task"] == 4
    assert stats["last_review_score"] == 90.0
    assert stats["last_review_reason"] == "ok"

    # a task without any event row has empty figures and no attempts
    empty = task_stats(manager, board, "sk1", "T002")
    assert empty["runs"] == 0
    assert empty["attempts"] == 0
    assert empty["attempt_seconds"] == []
    assert empty["cost_estimate_usd"] == 0.0
    assert empty["last_review_score"] is None


def test_speed_is_split_between_the_local_and_the_cloud_provider(manager: RunManager) -> None:
    base = datetime(2026, 1, 1, 10, 0)
    add_run(manager.store, "run_loc", "s1", "worker", base, base + timedelta(minutes=5), 0.0,
            provider="local")
    add_run(manager.store, "run_cld", "s2", "worker", base, base + timedelta(minutes=5), 0.0,
            provider="openrouter")
    write_events(manager.events, "run_loc", [
        {"kind": "step", "step": 1, "output_tokens": 200, "generation_ms": 10_000},
    ])
    write_events(manager.events, "run_cld", [
        {"kind": "step", "step": 1, "output_tokens": 800, "generation_ms": 10_000},
    ])
    both = stats_for_runs(manager, ["run_loc", "run_cld"])
    speeds = (both["tok_per_s_local"], both["tok_per_s_cloud"], both["tok_per_s"])
    assert speeds == (20.0, 80.0, 50.0)
    cloud_only = stats_for_runs(manager, ["run_cld"])
    speeds = (cloud_only["tok_per_s_local"], cloud_only["tok_per_s_cloud"], cloud_only["tok_per_s"])
    assert speeds == (0.0, 80.0, 80.0)


# ------------------------------------------------------------------- call-count baseline

# Baseline pinned on the deduplicated chain: the mission card builds one
# StatsSnapshot (one _run_ids_with_compactions pass), so every linked run id is
# fetched once via store.get_run and every session queried once via
# store.list_runs; each expanded run is read through events.read once and the
# snapshot's entries feed stats_for_runs, token_totals, the compaction counts and
# the _thinking_split. Any further re-fetch in the chain must raise these numbers.


def test_stats_chain_fetches_each_linked_run_and_session_once(
    manager: RunManager, settings: Settings
) -> None:
    """Three sessions hold the linked runs: one snapshot fetches 4 ids and 3 sessions."""
    board = mission_board(manager, settings)
    store_raw = manager.store
    base = datetime(2026, 1, 1, 10, 0)
    add_run(store_raw, "run_s1a", "sess_1", "worker", base, base + timedelta(minutes=10), 1.0)
    add_run(store_raw, "run_s1b", "sess_1", "worker", base + timedelta(minutes=12),
            base + timedelta(minutes=15), 1.0)  # second run of the same session
    add_run(store_raw, "run_s2a", "sess_2", "reviewer", base, base + timedelta(minutes=5), 0.5)
    add_run(store_raw, "run_s3a", "sess_3", "architect", base, base + timedelta(minutes=2), 0.2)
    write_events(manager.events, "run_s1a", [
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 100, "output_tokens": 10},
    ])
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=0,
              event_type="worker_completed", worker_run_id="run_s1a",
              worker_status="completed"),
    )
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=0,
              event_type="worker_completed", worker_run_id="run_s1b",
              worker_status="completed"),
    )
    board.append_event(
        "sk1",
        event("sk1", task_id="T002", task_index=1, task_attempt=0,
              event_type="reviewer_completed", reviewer_run_id="run_s2a",
              reviewer_status="completed"),
    )
    board.append_event(
        "sk1",
        event("sk1", task_id="T003", task_index=2, task_attempt=0,
              event_type="architect_completed", architect_run_id="run_s3a",
              architect_status="completed"),
    )

    counting_store, counting_events = attach_counting_transport(manager)
    stats = mission_card_stats(manager, board, "sk1")

    assert stats["runs"] == 4
    # 4 linked run ids fetched once by the single StatsSnapshot of the chain
    assert counting_store.get_run_calls == 4
    # 3 sessions queried once by that snapshot
    assert counting_store.list_runs_calls == 3
    # each of the 4 expanded runs read once, consumed by every helper
    assert counting_events.read_calls == 4


def test_stats_chain_expands_compaction_runs_of_one_session_once(
    manager: RunManager, settings: Settings
) -> None:
    """One linked run in one session, two compaction runs attached to that session."""
    board = mission_board(manager, settings)
    store_raw = manager.store
    base = datetime(2026, 1, 1, 10, 0)
    add_run(store_raw, "run_main", "sess_c", "worker", base, base + timedelta(minutes=10), 1.0)
    add_run(store_raw, "run_comp1", "sess_c", "worker", base + timedelta(minutes=1),
            base + timedelta(minutes=2), 0.1, kind="compact")
    add_run(store_raw, "run_comp2", "sess_c", "worker", base + timedelta(minutes=3),
            base + timedelta(minutes=4), 0.1, kind="compact")
    write_events(manager.events, "run_main", [
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 200, "output_tokens": 20},
    ])
    write_events(manager.events, "run_comp1", [{"kind": "compact", "t": 1}])
    write_events(manager.events, "run_comp2", [{"kind": "compact", "t": 2}])
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=0,
              event_type="worker_completed", worker_run_id="run_main",
              worker_status="completed"),
    )

    counting_store, counting_events = attach_counting_transport(manager)
    stats = mission_card_stats(manager, board, "sk1")

    assert stats["runs"] == 3  # the linked run plus the 2 compactions it expands to
    assert stats["compactions"] == 2  # one compact event in each compaction run
    # 1 linked run id fetched once by the single StatsSnapshot
    assert counting_store.get_run_calls == 1
    # 1 session, queried once by that snapshot
    assert counting_store.list_runs_calls == 1
    # 3 expanded runs (main + 2 compactions) each read once
    assert counting_events.read_calls == 3


# -------------------------------------------------------------------------- snapshot

def seed_compaction_session(manager: RunManager) -> None:
    """One linked worker run and two compaction runs in its session, with events."""
    store = manager.store
    base = datetime(2026, 1, 1, 10, 0)
    add_run(store, "run_main", "sess_c", "worker", base, base + timedelta(minutes=10), 1.0)
    add_run(store, "run_comp1", "sess_c", "worker", base + timedelta(minutes=1),
            base + timedelta(minutes=2), 0.1, kind="compact")
    add_run(store, "run_comp2", "sess_c", "worker", base + timedelta(minutes=3),
            base + timedelta(minutes=4), 0.1, kind="compact")
    write_events(manager.events, "run_main", [
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 200, "output_tokens": 20},
    ])
    write_events(manager.events, "run_comp1", [{"kind": "compact", "t": 1}])
    write_events(manager.events, "run_comp2", [{"kind": "compact", "t": 2}])


def test_snapshot_expands_and_reads_each_run_once(
    manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_compaction_session(manager)
    counting_store, counting_events = attach_counting_transport(manager)
    expansion_calls = 0
    original = mission_stats._run_ids_with_compactions

    def counted(run_manager: RunManager, run_ids: list[str]) -> list[dict[str, Any]]:
        nonlocal expansion_calls
        expansion_calls += 1
        return original(run_manager, run_ids)

    monkeypatch.setattr(mission_stats, "_run_ids_with_compactions", counted)

    snapshot = StatsSnapshot(manager, ["run_main"])
    assert expansion_calls == 1  # exactly one expansion pass per snapshot
    assert counting_store.get_run_calls == 1  # only the linked id fetched
    assert counting_store.list_runs_calls == 1  # one session, queried once
    assert counting_events.read_calls == 3  # main and both compaction runs read once
    assert [run["run_id"] for run in snapshot.runs] == ["run_main"]
    assert sorted(run["run_id"] for run in snapshot.expanded_runs) == [
        "run_comp1", "run_comp2", "run_main",
    ]
    assert sorted(snapshot.events) == ["run_comp1", "run_comp2", "run_main"]

    stats = stats_for_runs(manager, ["run_main"], snapshot=snapshot)
    tokens = token_totals(manager, ["run_main"], snapshot=snapshot)
    # the helpers consume the snapshot instead of refetching
    assert expansion_calls == 1
    assert counting_store.get_run_calls == 1
    assert counting_events.read_calls == 3
    assert stats["runs"] == 3
    assert stats["compactions"] == 2
    assert tokens == {"input": 200, "output": 20, "cache_read": 0, "cache_write": 0}


def test_snapshot_matches_the_no_snapshot_call(manager: RunManager) -> None:
    seed_compaction_session(manager)
    plain_stats = stats_for_runs(manager, ["run_main"])
    plain_tokens = token_totals(manager, ["run_main"])
    snapshot = StatsSnapshot(manager, ["run_main"])
    assert stats_for_runs(manager, ["run_main"], snapshot=snapshot) == plain_stats
    assert token_totals(manager, ["run_main"], snapshot=snapshot) == plain_tokens
    assert plain_stats["runs"] == 3 and plain_stats["compactions"] == 2


# ---------------------------------------------------- one calculation, one traversal per run

def test_each_session_is_listed_once_per_mission_calculation(
    manager: RunManager, settings: Settings
) -> None:
    """Four linked runs in three distinct sessions: one list_runs call per session."""
    board = mission_board(manager, settings)
    store_raw = manager.store
    base = datetime(2026, 1, 1, 10, 0)
    add_run(store_raw, "run_a1", "sess_a", "worker", base, base + timedelta(minutes=10), 1.0)
    add_run(store_raw, "run_a2", "sess_a", "worker", base + timedelta(minutes=12),
            base + timedelta(minutes=14), 1.0)  # second linked run of the same session
    add_run(store_raw, "run_b1", "sess_b", "reviewer", base, base + timedelta(minutes=6), 0.5)
    add_run(store_raw, "run_c1", "sess_c", "architect", base, base + timedelta(minutes=4), 0.2)
    # the compaction of sess_a belongs to sess_a only: sess_b and sess_c stay separate
    add_run(store_raw, "compact_a", "sess_a", "worker", base + timedelta(minutes=1),
            base + timedelta(minutes=2), 0.1, kind="compact")
    add_run(store_raw, "compact_b", "sess_b", "worker", base + timedelta(minutes=1),
            base + timedelta(minutes=2), 0.1, kind="compact")
    write_events(manager.events, "run_a1", [
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 1_000, "output_tokens": 200},
    ])
    write_events(manager.events, "compact_a", [{"kind": "compact", "t": 1}])
    write_events(manager.events, "compact_b", [{"kind": "compact", "t": 1}])
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=0,
              event_type="worker_completed", worker_run_id="run_a1",
              worker_status="completed"),
    )
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=1,
              event_type="worker_completed", worker_run_id="run_a2",
              worker_status="completed"),
    )
    board.append_event(
        "sk1",
        event("sk1", task_id="T002", task_index=1, task_attempt=0,
              event_type="reviewer_completed", reviewer_run_id="run_b1",
              reviewer_status="completed"),
    )
    board.append_event(
        "sk1",
        event("sk1", task_id="T003", task_index=2, task_attempt=0,
              event_type="architect_completed", architect_run_id="run_c1",
              architect_status="completed"),
    )

    counting_store, counting_events = attach_counting_transport(manager)
    stats = mission_card_stats(manager, board, "sk1")

    # 4 linked run ids fetched once, 3 distinct sessions listed once (not once per run)
    assert counting_store.get_run_calls == 4
    assert counting_store.list_runs_calls == 3
    # the 6 expanded runs (4 linked + the 2 session compactions) each read exactly once
    assert counting_events.read_calls == 6
    assert stats["runs"] == 6
    assert stats["compactions"] == 2
    # the step of run_a1 is summed once, not once per figure of the card
    assert stats["input_tokens"] == 1_000
    assert stats["output_tokens"] == 200


def test_two_missions_across_shared_sessions_list_each_session_once_per_calculation(
    manager: RunManager, settings: Settings
) -> None:
    """T023: two missions (sk1, sk2) link runs of the same two sessions: every
    card calculation lists each session exactly once, not once per linked run."""
    board = mission_board(manager, settings)
    board._missions["m2"] = Mission(mission_id="m2", state_namespace="sk2", name="Mission two")
    board.add_queue("m2", None, attempts_per_task=4)
    store_raw = manager.store
    base = datetime(2026, 1, 1, 10, 0)
    add_run(store_raw, "run_m1_w", "sess_a", "worker", base, base + timedelta(minutes=10), 1.0)
    add_run(store_raw, "run_m1_r", "sess_b", "reviewer", base, base + timedelta(minutes=6), 0.5)
    add_run(store_raw, "run_m2_a", "sess_a", "architect", base, base + timedelta(minutes=4), 0.2)
    add_run(store_raw, "run_m2_b", "sess_b", "worker", base, base + timedelta(minutes=8), 1.5)
    add_run(store_raw, "compact_a", "sess_a", "worker", base + timedelta(minutes=1),
            base + timedelta(minutes=2), 0.1, kind="compact")
    add_run(store_raw, "compact_b", "sess_b", "worker", base + timedelta(minutes=1),
            base + timedelta(minutes=2), 0.1, kind="compact")
    write_events(manager.events, "compact_a", [{"kind": "compact", "t": 1}])
    write_events(manager.events, "compact_b", [{"kind": "compact", "t": 1}])
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=0,
              event_type="worker_completed", worker_run_id="run_m1_w",
              worker_status="completed"),
    )
    board.append_event(
        "sk1",
        event("sk1", task_id="T002", task_index=1, task_attempt=0,
              event_type="reviewer_completed", reviewer_run_id="run_m1_r",
              reviewer_status="completed"),
    )
    board.append_event(
        "sk2",
        event("sk2", task_id="T001", task_index=0, task_attempt=0,
              event_type="architect_completed", architect_run_id="run_m2_a",
              architect_status="completed"),
    )
    board.append_event(
        "sk2",
        event("sk2", task_id="T002", task_index=1, task_attempt=0,
              event_type="worker_completed", worker_run_id="run_m2_b",
              worker_status="completed"),
    )

    counting = SessionCountingStore(store_raw)
    object.__setattr__(manager, "store", counting)

    first = mission_card_stats(manager, board, "sk1")
    # two linked runs fetched once each, the two distinct sessions listed once each
    assert counting.get_run_calls == 2
    assert counting.list_runs_calls == 2
    assert counting.session_queries == {"sess_a": 1, "sess_b": 1}
    assert first["runs"] == 4  # 2 linked + the compactions of both sessions
    assert first["compactions"] == 2

    second = mission_card_stats(manager, board, "sk2")
    # the second calculation queries the same sessions once again: 2 missions x 2 sessions
    assert counting.get_run_calls == 4
    assert counting.list_runs_calls == 4
    assert counting.session_queries == {"sess_a": 2, "sess_b": 2}
    assert second["runs"] == 4
    assert second["compactions"] == 2


def test_run_with_several_compactions_is_included_exactly_once(
    manager: RunManager, settings: Settings
) -> None:
    """One linked worker run whose session holds three compaction runs."""
    board = mission_board(manager, settings)
    store_raw = manager.store
    base = datetime(2026, 1, 1, 10, 0)
    add_run(store_raw, "run_many", "sess_m", "worker", base, base + timedelta(minutes=10), 1.0)
    for index in range(1, 4):
        add_run(store_raw, f"compact_{index}", "sess_m", "worker",
                base + timedelta(minutes=index), base + timedelta(minutes=index + 1),
                0.1, kind="compact")
    write_events(manager.events, "run_many", [
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 200, "output_tokens": 20},
    ])
    for index in range(1, 4):
        write_events(manager.events, f"compact_{index}", [{"kind": "compact", "t": index}])
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=0,
              event_type="worker_completed", worker_run_id="run_many",
              worker_status="completed"),
    )

    counting_store, counting_events = attach_counting_transport(manager)
    stats = mission_card_stats(manager, board, "sk1")

    # one session, listed once: the run and its three compactions, each included once
    assert counting_store.get_run_calls == 1
    assert counting_store.list_runs_calls == 1
    assert counting_events.read_calls == 4
    assert stats["runs"] == 4  # run_many once, plus the three compactions
    assert stats["compactions"] == 3
    # the single step of run_many summed once, not once per compaction of its session
    assert stats["input_tokens"] == 200
    assert stats["output_tokens"] == 20


def test_cost_tokens_speed_and_thinking_read_each_run_events_once(
    manager: RunManager, settings: Settings
) -> None:
    """Cost, token totals, speed and thinking figures all come from one read per run."""
    board = mission_board(manager, settings)
    store_raw = manager.store
    base = datetime(2026, 1, 1, 10, 0)
    add_run(store_raw, "run_th", "sess_th", "worker", base, base + timedelta(minutes=10), 1.0)
    add_run(store_raw, "compact_th1", "sess_th", "worker", base + timedelta(minutes=1),
            base + timedelta(minutes=2), 0.1, kind="compact")
    add_run(store_raw, "compact_th2", "sess_th", "worker", base + timedelta(minutes=3),
            base + timedelta(minutes=4), 0.1, kind="compact")
    write_events(manager.events, "run_th", [
        {"kind": "thinking_state", "t": 50, "thinking": "on"},
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 1_000, "output_tokens": 200,
         "cache_read_tokens": 100, "cache_write_tokens": 0, "generation_ms": 10_000},
        {"kind": "thinking_switch", "t": 200, "thinking": "off"},
        {"kind": "step", "step": 2, "started": 300, "input_tokens": 500, "output_tokens": 100,
         "cache_read_tokens": 0, "cache_write_tokens": 0, "generation_ms": 5_000},
    ])
    write_events(manager.events, "compact_th1", [{"kind": "compact", "t": 1}])
    write_events(manager.events, "compact_th2", [{"kind": "compact", "t": 2}])
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=0,
              event_type="worker_completed", worker_run_id="run_th",
              worker_status="completed"),
    )

    counting_store, counting_events = attach_counting_transport(manager)
    stats = mission_card_stats(manager, board, "sk1")

    # the linked run and its two compactions: three runs, three reads for all the figures
    assert counting_store.get_run_calls == 1
    assert counting_store.list_runs_calls == 1
    assert counting_events.read_calls == 3
    # tokens summed once: 1500 in, 300 out, 100 cache_read
    assert (stats["input_tokens"], stats["output_tokens"], stats["cache_read_tokens"]) == (
        1_500, 300, 100
    )
    # speed: 300 output tokens in 15 s of generation = 20.0 tok/s
    assert stats["tok_per_s_cloud"] == 20.0
    # stats_for_runs rounds the ratio to three decimals: 100 / 1600 -> 0.062
    assert stats["cache_ratio"] == pytest.approx(0.062)
    # thinking: step 1 on (1300 tokens), step 2 off (600 tokens)
    assert stats["thinking_runs"] == 1
    assert stats["thinking_off_runs"] == 1
    assert stats["thinking_tokens"] == 1_300
    assert stats["thinking_off_tokens"] == 600
    # cost: the stored costs of the three runs, each added once
    assert stats["cost_usd"] == pytest.approx(1.2)


# ------------------------------------------------------- the batch run lookup (run_stats_batch)

def enable_batch_flag(manager: RunManager) -> None:
    """Turn ``Settings.run_stats_batch`` on for the manager the snapshot answers through."""
    object.__setattr__(manager.settings, "run_stats_batch", True)


def count_batch_calls(manager: RunManager, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Wrap the manager's batch lookup so a test can pin that it ran and with which ids.

    shortcut: only the ids of each call are recorded, the answer comes from the real store, so
    the figures stay comparable with the per-run path."""
    original = manager.load_runs_by_ids
    calls: list[list[str]] = []

    def counted(run_ids: list[str]) -> dict[str, Any]:
        calls.append(list(run_ids))
        return original(run_ids)

    monkeypatch.setattr(manager, "load_runs_by_ids", counted)
    return calls


class StubEvents:
    """Event log of the stand-in manager: the compaction runs hold one compact entry."""

    def __init__(self, compact_ids: set[str]) -> None:
        self._compact_ids = compact_ids

    def read(
        self, run_id: str, after: int = 0
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        if run_id in self._compact_ids:
            return [{"kind": "compact", "t": 1}], None
        return [], None


def run_record(run_id: str, session_id: str, cost_usd: float) -> dict[str, Any]:
    """A run record shaped like the batch answer of the runner (no ``kind`` field in it)."""
    return {
        "run_id": run_id,
        "session_id": session_id,
        "role": "worker",
        "provider": "",
        "cost_usd": cost_usd,
        "started_at": "2026-01-01T10:00:00+00:00",
        "finished_at": "2026-01-01T10:05:00+00:00",
    }


class DashboardManagerStub:
    """The dashboard's ``RemoteRunManager`` as the stats path sees it: no Settings, one POST
    per chunk of ids, the same answer shape as the runner's batch route."""

    def __init__(self, records: dict[str, dict[str, Any]], compact_ids: list[str]) -> None:
        self.records = records
        self.compact_ids = compact_ids
        self.chunks: list[int] = []
        self.events = StubEvents(set(compact_ids))

    def fetch_runs_batch(self, run_ids: list[str]) -> dict[str, Any]:
        self.chunks.append(len(run_ids))
        found = [self.records[run_id] for run_id in run_ids if run_id in self.records]
        # shortcut: every chunk reports the compactions of the sessions it saw, so a session
        # split between two chunks answers its compaction ids twice
        compactions = [run_record(compact_id, "sess_x", 0.1) for compact_id in self.compact_ids]
        missing_ids = [run_id for run_id in run_ids if run_id not in self.records]
        return {"found": found, "missing_ids": missing_ids, "compactions": compactions}


def test_the_flag_off_keeps_the_per_run_and_per_session_reads(
    manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Pinned before the batch path: one get_run per id, one list_runs per session."""
    seed_compaction_session(manager)
    store, events = attach_counting_transport(manager)
    batch_calls = count_batch_calls(manager, monkeypatch)
    # the environment key is set, but the manager's own Settings say the flag is off
    monkeypatch.setenv("CLAUDE_RUNNER_RUN_STATS_BATCH", "1")

    snapshot = StatsSnapshot(manager, ["run_main"])

    assert batch_calls == []  # the batch lookup is never touched
    assert store.get_run_calls == 1
    assert store.list_runs_calls == 1
    assert events.read_calls == 3
    assert sorted(run["run_id"] for run in snapshot.expanded_runs) == [
        "run_comp1", "run_comp2", "run_main",
    ]


def test_the_flag_on_fetches_ids_and_compactions_in_one_batch_call(
    manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_compaction_session(manager)
    enable_batch_flag(manager)
    batch_calls = count_batch_calls(manager, monkeypatch)
    events = CountingEvents(manager.events)
    object.__setattr__(manager, "events", events)

    snapshot = StatsSnapshot(manager, ["run_main"])

    assert batch_calls == [["run_main"]]  # one call for the ids and their sessions' compactions
    expanded = {run["run_id"]: run for run in snapshot.expanded_runs}
    assert sorted(expanded) == ["run_comp1", "run_comp2", "run_main"]
    assert events.read_calls == 3  # one read per expanded run, as before
    # the batch view has no kind column: the compaction records get it so the task views
    # (stats_figures._snapshot_view) still recognize them
    assert expanded["run_comp1"]["kind"] == "compact"
    assert expanded["run_comp2"]["kind"] == "compact"

    stats = stats_for_runs(manager, ["run_main"], snapshot=snapshot)
    assert stats["runs"] == 3
    assert stats["compactions"] == 2
    assert stats["cost_estimate_usd"] == pytest.approx(1.2)


def test_the_batch_snapshot_answers_the_same_figures_as_the_per_run_reads(
    manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_compaction_session(manager)
    plain_stats = stats_for_runs(manager, ["run_main"])
    plain_tokens = token_totals(manager, ["run_main"])

    enable_batch_flag(manager)
    batch_calls = count_batch_calls(manager, monkeypatch)
    snapshot = StatsSnapshot(manager, ["run_main"])

    assert batch_calls == [["run_main"]]  # the parity was reached through the batch path
    assert stats_for_runs(manager, ["run_main"], snapshot=snapshot) == plain_stats
    assert token_totals(manager, ["run_main"], snapshot=snapshot) == plain_tokens


def test_a_compaction_that_is_also_a_requested_id_expands_once(
    manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """run_comp1 is both a linked id and a compaction of the session of run_main."""
    seed_compaction_session(manager)
    enable_batch_flag(manager)
    count_batch_calls(manager, monkeypatch)
    events = StubEvents({"run_comp1", "run_comp2"})
    object.__setattr__(manager, "events", events)

    snapshot = StatsSnapshot(manager, ["run_main", "run_comp1", "run_main"])
    assert sorted(run["run_id"] for run in snapshot.expanded_runs) == [
        "run_comp1", "run_comp2", "run_main",
    ]
    stats = stats_for_runs(manager, ["run_main", "run_comp1"], snapshot=snapshot)
    assert stats["runs"] == 3
    assert stats["compactions"] == 2


def test_an_id_with_no_record_is_out_of_the_figures_and_keeps_its_lines(
    manager: RunManager, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """run_ghost has no run record: no aggregate counts it, its board lines stay as they are."""
    seed_compaction_session(manager)
    enable_batch_flag(manager)
    batch_calls = count_batch_calls(manager, monkeypatch)
    board = mission_board(manager, settings)
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=0,
              event_type="worker_completed", worker_run_id="run_main",
              worker_status="completed"),
    )
    # the second attempt links a run id that no longer has a record (the ghost): its
    # event-log line and the Live State row still name it
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=1,
              event_type="worker_completed", worker_run_id="run_ghost",
              worker_status="completed"),
    )
    board.upsert_live_state(
        "sk1", None, plan={"tasks": [{"id": "T001"}]},
        task_index=0, task_attempt=1, status="active",
        worker_run_id="run_ghost", worker_status="completed",
        last_review_score=90.0, last_review_reason="ok",
    )

    stats = mission_card_stats(manager, board, "sk1")

    assert set(batch_calls[0]) == {"run_main", "run_ghost"}  # the ghost id was asked, not found
    assert stats["runs"] == 3  # main + its two compactions, the ghost is not a run
    assert stats["cost_estimate_usd"] == pytest.approx(1.2)
    # the Live State and the event-log lines of the ghost run are untouched
    assert stats["status"] == "active"
    assert stats["tasks"]["T001"]["attempts"] == 2
    # the ghost run id still shows up in the lines the card is built from
    assert task_stats(manager, board, "sk1", "T001")["attempts_detail"][1]["runs"] == [
        "run_ghost"
    ]


def test_ids_of_two_chunks_and_a_shared_compaction_are_counted_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BATCH_RUN_IDS_MAX + 1 ids of one session, asked in slices, one shared compaction."""
    monkeypatch.setenv("CLAUDE_RUNNER_RUN_STATS_BATCH", "1")
    run_ids = [f"r{index}" for index in range(BATCH_RUN_IDS_MAX + 1)]
    run_ids.append(run_ids[0])  # the same id asked twice
    records = {run_id: run_record(run_id, "sess_x", 1.0) for run_id in run_ids}
    manager = DashboardManagerStub(records, ["compact_x"])

    snapshot = StatsSnapshot(manager, run_ids)

    assert manager.chunks == [BATCH_RUN_IDS_MAX, 1]  # the bound of the id slice loop
    expanded = {run["run_id"] for run in snapshot.expanded_runs}
    assert expanded == set(run_ids) | {"compact_x"}
    stats = stats_for_runs(manager, run_ids, snapshot=snapshot)
    assert stats["runs"] == len(expanded)  # the duplicated id and the duplicated compaction once
    assert stats["compactions"] == 1  # compact_x answered by both chunks, counted once


def test_stats_diagnostics_are_fixed_keys_and_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The counters of the stats path: only STATS_DIAGNOSTIC_KEYS exist, the slice size is the
    largest one, and an id the batch answered with nothing is counted, never logged per id."""
    monkeypatch.setenv("CLAUDE_RUNNER_RUN_STATS_BATCH", "1")
    run_ids = [f"r{index}" for index in range(BATCH_RUN_IDS_MAX + 1)]
    records = {run_id: run_record(run_id, "sess_x", 1.0) for run_id in run_ids}
    manager = DashboardManagerStub(records, [])

    before = stats_diagnostics()
    StatsSnapshot(manager, run_ids + ["run_ghost"])
    after = stats_diagnostics()

    assert set(after) == set(mission_stats.STATS_DIAGNOSTIC_KEYS)  # the fixed keys, nothing else
    assert after["stats_slices"] - before["stats_slices"] == 2  # 200 ids, then the 2 left over
    assert after["stats_max_slice_ids"] >= BATCH_RUN_IDS_MAX
    assert after["stats_ids_requested"] - before["stats_ids_requested"] == len(run_ids) + 1
    # the ghost id has no record, so it reaches no event read: the found runs are len(run_ids)
    assert after["stats_event_reads"] - before["stats_event_reads"] == len(run_ids)
    assert after["stats_missing_ids"] - before["stats_missing_ids"] == 1
    assert all(isinstance(value, int) for value in after.values())
    assert not any("r0" in key or "sess" in key for key in after)  # keys are fixed, never run ids


# ---------------------------------- the same records through both paths (regression)

def seed_multi_run_session(manager: RunManager) -> list[str]:
    """Three worker runs of one session, one reviewer run of another session and the
    compaction run of the worker session, with step events carrying the cache tokens.

    Returns the linked ids; the compaction is reached only through its session.
    """
    store = manager.store
    base = datetime(2026, 1, 1, 10, 0)
    linked: list[str] = []
    for index in range(3):
        run_id = f"run_w{index}"
        add_run(
            store, run_id, "sess_m", "worker",
            base + timedelta(minutes=6 * index),
            base + timedelta(minutes=6 * index + 4),
            1.0 + index, provider="local",
        )
        write_events(manager.events, run_id, [
            {"kind": "thinking_state", "t": 100, "thinking": "on"},
            {"kind": "step", "step": 1, "started": 100, "input_tokens": 1_000,
             "output_tokens": 100, "cache_read_tokens": 200,
             "cache_write_tokens": 50, "generation_ms": 1000},
            {"kind": "thinking_switch", "t": 200, "thinking": "off"},
            {"kind": "step", "step": 2, "started": 210, "input_tokens": 2_000,
             "output_tokens": 200, "cache_read_tokens": 400,
             "cache_write_tokens": 0, "generation_ms": 2000},
        ])
        linked.append(run_id)
    add_run(store, "run_rev", "sess_r", "reviewer", base + timedelta(minutes=20),
            base + timedelta(minutes=23), 0.5)
    write_events(manager.events, "run_rev", [
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 500,
         "output_tokens": 50, "cache_read_tokens": 0,
         "cache_write_tokens": 25, "generation_ms": 500},
    ])
    linked.append("run_rev")
    add_run(store, "run_cmp", "sess_m", "compact", base,
            base + timedelta(minutes=1), 0.2, kind="compact")
    write_events(manager.events, "run_cmp", [{"kind": "compact", "t": 1}])
    return linked


def test_several_runs_answer_the_same_figures_through_the_batch_as_through_the_reads(
    manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The totals of the same records, once through the per-run reads and once through
    one batch answer: tokens, cost, minutes, compactions and speed agree key by key."""
    run_ids = seed_multi_run_session(manager)
    plain_stats = stats_for_runs(manager, run_ids)
    plain_tokens = token_totals(manager, run_ids)

    enable_batch_flag(manager)
    batch_calls = count_batch_calls(manager, monkeypatch)
    snapshot = StatsSnapshot(manager, run_ids)
    batch_stats = stats_for_runs(manager, run_ids, snapshot=snapshot)
    batch_tokens = token_totals(manager, run_ids, snapshot=snapshot)

    assert batch_calls == [run_ids]  # the parity was reached through the batch path
    assert batch_tokens == plain_tokens
    for key in ("input", "output", "cache_read", "cache_write"):
        assert batch_tokens[key] == plain_tokens[key], key
    assert batch_stats == plain_stats
    for key in (
        "runs", "worker_hours", "reviewer_minutes", "architect_minutes",
        "cost_estimate_usd", "cost_real_usd", "compactions", "cache_ratio",
        "tok_per_s", "tok_per_s_local", "tok_per_s_cloud",
    ):
        assert batch_stats[key] == plain_stats[key], key
    # the fixture's own figures: 4 linked runs plus the session's compaction
    assert batch_stats["runs"] == 5
    assert batch_stats["worker_hours"] == pytest.approx(0.2)  # three runs of 4 minutes
    assert batch_stats["reviewer_minutes"] == pytest.approx(3.0)
    assert batch_stats["compactions"] == 1
    assert batch_tokens["input"] == 3 * (1_000 + 2_000) + 500
    assert batch_tokens["output"] == 3 * (100 + 200) + 50
    assert batch_tokens["cache_read"] == 3 * (200 + 400) + 0
    assert batch_tokens["cache_write"] == 3 * (50 + 0) + 25
    assert batch_stats["cost_estimate_usd"] == pytest.approx(1.0 + 2.0 + 3.0 + 0.5 + 0.2)
    assert batch_stats["cost_real_usd"] == pytest.approx(0.5 + 0.2)  # the local runs are not real


def test_several_run_ids_of_one_session_are_asked_once_and_expand_the_compaction_once(
    manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No double counting: three linked ids share one session and one id is asked twice;
    the compaction of that session reaches the figures once, so the totals do not grow."""
    run_ids = seed_multi_run_session(manager)
    plain_stats = stats_for_runs(manager, run_ids)
    plain_tokens = token_totals(manager, run_ids)
    asked_ids = run_ids + [run_ids[0]]  # the duplicated id of one session

    enable_batch_flag(manager)
    batch_calls = count_batch_calls(manager, monkeypatch)
    snapshot = StatsSnapshot(manager, asked_ids)
    stats = stats_for_runs(manager, asked_ids, snapshot=snapshot)
    tokens = token_totals(manager, asked_ids, snapshot=snapshot)

    assert batch_calls == [run_ids]  # the repeated id is deduped before the slice
    assert sorted(run["run_id"] for run in snapshot.expanded_runs) == [
        "run_cmp", "run_rev", "run_w0", "run_w1", "run_w2",
    ]
    assert stats == plain_stats
    assert tokens == plain_tokens
    assert stats["runs"] == 5
    assert stats["compactions"] == 1
    assert stats["cost_estimate_usd"] == pytest.approx(6.7)


def test_ids_split_into_chunks_answer_the_same_figures_and_count_the_compaction_once(
    manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chunked batches: with the slice bound at two ids the compaction of the shared session is
    answered by two chunks and is also asked as an id, yet reaches the figures once."""
    run_ids = seed_multi_run_session(manager)
    plain_stats = stats_for_runs(manager, run_ids)
    plain_tokens = token_totals(manager, run_ids)

    enable_batch_flag(manager)
    batch_calls = count_batch_calls(manager, monkeypatch)
    monkeypatch.setattr(mission_stats, "BATCH_RUN_IDS_MAX", 2)
    asked_ids = run_ids + ["run_cmp"]  # the compaction is asked, found and answered twice
    snapshot = StatsSnapshot(manager, asked_ids)
    chunk_stats = stats_for_runs(manager, asked_ids, snapshot=snapshot)
    chunk_tokens = token_totals(manager, asked_ids, snapshot=snapshot)

    assert batch_calls == [asked_ids[:2], asked_ids[2:4], asked_ids[4:]]  # the slice bound
    assert sorted(run["run_id"] for run in snapshot.expanded_runs) == [
        "run_cmp", "run_rev", "run_w0", "run_w1", "run_w2",
    ]
    assert chunk_stats == plain_stats
    assert chunk_tokens == plain_tokens
    assert chunk_stats["runs"] == 5
    assert chunk_stats["compactions"] == 1
    assert chunk_stats["worker_hours"] == pytest.approx(0.2)
    assert chunk_tokens["input"] == 3 * (1_000 + 2_000) + 500


# ---------------- one fixture, both paths: the reads vs the chunked batch answer

def seed_both_paths_board(
    manager: RunManager, settings: Settings
) -> InMemoryBoardStore:
    """One mission (sk1) and task T001 with two attempts, for the old-vs-batch comparisons.

    Attempt 0 counts run_w0 (a local worker run, thinking switched off mid-run) and
    run_rev; attempt 1 counts run_w1 and run_w2. Those three worker runs share session
    sess_p, whose compaction run_cmp holds one compact entry and one step entry. The
    figures the tests compare: five runs with one compaction, twelve worker minutes,
    three reviewer minutes, 6.7 USD of stored cost, 3 500 input tokens.
    """
    store = manager.store
    board = mission_board(manager, settings)
    base = datetime(2026, 1, 1, 10, 0)
    add_run(store, "run_w0", "sess_p", "worker", base, base + timedelta(minutes=4), 1.0,
           provider="local")
    write_events(manager.events, "run_w0", [
        {"kind": "thinking_state", "t": 100, "thinking": "on"},
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 1_000,
         "output_tokens": 100, "cache_read_tokens": 200,
         "cache_write_tokens": 50, "generation_ms": 1_000},
        {"kind": "thinking_switch", "t": 200, "thinking": "off"},
        {"kind": "step", "step": 2, "started": 210, "input_tokens": 500,
         "output_tokens": 100, "cache_read_tokens": 0,
         "cache_write_tokens": 0, "generation_ms": 2_000},
    ])
    add_run(store, "run_w1", "sess_p", "worker", base + timedelta(minutes=6),
           base + timedelta(minutes=10), 2.0)
    write_events(manager.events, "run_w1", [
        {"kind": "thinking_switch", "t": 100, "thinking": "off"},
        {"kind": "step", "step": 1, "started": 120, "input_tokens": 400,
         "output_tokens": 40, "cache_read_tokens": 100,
         "cache_write_tokens": 10, "generation_ms": 800},
    ])
    add_run(store, "run_w2", "sess_p", "worker", base + timedelta(minutes=12),
           base + timedelta(minutes=16), 3.0)
    write_events(manager.events, "run_w2", [
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 800,
         "output_tokens": 80, "cache_read_tokens": 300,
         "cache_write_tokens": 0, "generation_ms": 1_600},
    ])
    add_run(store, "run_rev", "sess_r", "reviewer", base + timedelta(minutes=20),
           base + timedelta(minutes=23), 0.5)
    write_events(manager.events, "run_rev", [
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 500,
         "output_tokens": 50, "cache_read_tokens": 0,
         "cache_write_tokens": 25, "generation_ms": 500},
    ])
    add_run(store, "run_cmp", "sess_p", "compact", base, base + timedelta(minutes=1), 0.2,
           kind="compact")
    # a compaction run logs its boundary and its summary step, like any other run
    write_events(manager.events, "run_cmp", [
        {"kind": "compact", "t": 1, "trigger": "auto", "pre_tokens": 9_000,
         "post_tokens": 1_200},
        {"kind": "step", "step": 1, "started": 100, "input_tokens": 300,
         "output_tokens": 30, "cache_read_tokens": 100,
         "cache_write_tokens": 0, "generation_ms": 1_000},
    ])
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=0,
              event_type="worker_completed", worker_run_id="run_w0",
              worker_status="completed"),
    )
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=0,
              event_type="reviewed", reviewer_run_id="run_rev", review_score=85.0),
    )
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=1,
              event_type="worker_completed", worker_run_id="run_w1",
              worker_status="completed"),
    )
    board.append_event(
        "sk1",
        event("sk1", task_id="T001", task_index=0, task_attempt=1,
              event_type="worker_completed", worker_run_id="run_w2",
              worker_status="completed"),
    )
    return board


def enable_chunked_batch(
    manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> list[list[str]]:
    """The batch path on, with the id slice cut to two: the runs of one session then land
    in two slices, so each slice answers the compaction of that session on its own.

    shortcut: the slice bound is a literal two ids to reach the overlap of two sessions in
    one answer; upgrade to the real BATCH_RUN_IDS_MAX if the slice sizes themselves change."""
    enable_batch_flag(manager)
    calls = count_batch_calls(manager, monkeypatch)
    monkeypatch.setattr(mission_stats, "BATCH_RUN_IDS_MAX", 2)
    return calls


def test_tokens_of_the_fixture_answer_the_same_through_the_reads_and_the_chunked_batch(
    manager: RunManager, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Token group: the sums of the compaction-expanded runs, and the ratio they derive."""
    board = seed_both_paths_board(manager, settings)
    plain = mission_card_stats(manager, board, "sk1")
    batch_calls = enable_chunked_batch(manager, monkeypatch)
    batch = mission_card_stats(manager, board, "sk1")

    assert batch_calls == [["run_rev", "run_w0"], ["run_w1", "run_w2"]]  # the slice bound
    for key in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
        assert batch[key] == plain[key], key
    assert batch["cache_ratio"] == plain["cache_ratio"]
    assert batch["runs"] == plain["runs"] == 5  # a repeated run_cmp record would grow this
    assert batch["compactions"] == plain["compactions"] == 1
    # run_cmp is answered by both slices: a second record would add its 300 input tokens
    assert batch["input_tokens"] == 1_000 + 500 + 400 + 800 + 500 + 300
    assert batch["output_tokens"] == 100 + 100 + 40 + 80 + 50 + 30
    assert batch["cache_read_tokens"] == 200 + 0 + 100 + 300 + 0 + 100
    assert batch["cache_write_tokens"] == 50 + 0 + 10 + 0 + 25 + 0
    assert batch["cache_ratio"] == pytest.approx(700 / (700 + 3_500), abs=0.001)


def test_cost_of_the_fixture_answers_the_same_through_the_reads_and_the_chunked_batch(
    manager: RunManager, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cost group: the stored and the priced cost of the same five runs, both paths."""
    board = seed_both_paths_board(manager, settings)
    plain = mission_card_stats(manager, board, "sk1")
    batch_calls = enable_chunked_batch(manager, monkeypatch)
    batch = mission_card_stats(manager, board, "sk1")

    assert batch_calls == [["run_rev", "run_w0"], ["run_w1", "run_w2"]]
    for key in ("cost_estimate_usd", "cost_real_usd", "cost_usd", "local_cost_usd"):
        assert batch[key] == plain[key], key
    assert batch["runs"] == 5
    assert batch["compactions"] == 1  # run_cmp answered by both slices, counted once
    assert batch["cost_estimate_usd"] == pytest.approx(1.0 + 2.0 + 3.0 + 0.5 + 0.2)
    assert batch["cost_real_usd"] == pytest.approx(2.0 + 3.0 + 0.5 + 0.2)
    # run_w0 is priced from its own steps (local run, no stored local_cost): 5.70 USD
    assert batch["cost_usd"] == pytest.approx(5.7, abs=0.01)


def test_minutes_of_the_fixture_answer_the_same_through_the_reads_and_the_chunked_batch(
    manager: RunManager, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Minutes group: worker, reviewer and architect time of the same five runs."""
    board = seed_both_paths_board(manager, settings)
    plain = mission_card_stats(manager, board, "sk1")
    batch_calls = enable_chunked_batch(manager, monkeypatch)
    batch = mission_card_stats(manager, board, "sk1")

    assert batch_calls == [["run_rev", "run_w0"], ["run_w1", "run_w2"]]
    assert batch["runs"] == plain["runs"] == 5
    assert batch["compactions"] == plain["compactions"] == 1
    assert batch["worker_hours"] == plain["worker_hours"] == pytest.approx(0.2)
    assert batch["reviewer_minutes"] == plain["reviewer_minutes"] == pytest.approx(3.0)
    assert batch["architect_minutes"] == plain["architect_minutes"] == 0.0
    # a duplicated run_cmp record would add its minute to no role, but would show in runs
    assert batch["runs"] == 5


def test_run_and_compaction_counts_answer_the_same_through_the_reads_and_the_chunked_batch(
    manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Count group: an id asked twice, the compaction asked as an id and answered by three
    slices, still five runs and one compaction on both paths."""
    run_ids = ["run_rev", "run_w0", "run_w1", "run_w2"]
    seed_both_paths_board(manager, manager.settings)
    plain = stats_for_runs(manager, run_ids)

    enable_batch_flag(manager)
    batch_calls = count_batch_calls(manager, monkeypatch)
    monkeypatch.setattr(mission_stats, "BATCH_RUN_IDS_MAX", 2)
    asked_ids = run_ids + [run_ids[0], "run_cmp"]  # run_rev twice, run_cmp asked directly
    snapshot = StatsSnapshot(manager, asked_ids)
    batch = stats_for_runs(manager, asked_ids, snapshot=snapshot)

    assert batch_calls == [asked_ids[:2], asked_ids[2:4], ["run_cmp"]]  # the slice bound
    assert sorted(run["run_id"] for run in snapshot.expanded_runs) == [
        "run_cmp", "run_rev", "run_w0", "run_w1", "run_w2",
    ]
    assert batch == plain
    assert batch["runs"] == plain["runs"] == 5
    assert batch["compactions"] == plain["compactions"] == 1
    assert batch["cost_estimate_usd"] == pytest.approx(6.7)  # run_cmp once, not twice


def test_thinking_split_of_the_fixture_answers_the_same_through_reads_and_chunked_batch(
    manager: RunManager, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Thinking group: steps and tokens of the thinking on / off mode of each run."""
    board = seed_both_paths_board(manager, settings)
    plain = mission_card_stats(manager, board, "sk1")
    batch_calls = enable_chunked_batch(manager, monkeypatch)
    batch = mission_card_stats(manager, board, "sk1")

    assert batch_calls == [["run_rev", "run_w0"], ["run_w1", "run_w2"]]
    for key in (
        "thinking_runs", "thinking_off_runs", "thinking_tokens",
        "thinking_off_tokens", "thinking_steps",
    ):
        assert batch[key] == plain[key], key
    assert batch["runs"] == 5
    assert batch["compactions"] == 1  # the duplicated record would add a step
    # run_w0 on then off, run_w1 off, run_w2, run_rev and run_cmp with no switch (on)
    assert batch["thinking_runs"] == 4
    assert batch["thinking_off_runs"] == 2
    assert batch["thinking_tokens"] == 1_350 + 1_180 + 575 + 430
    assert batch["thinking_off_tokens"] == 600 + 550
    assert batch["thinking_steps"] == 6


def test_attempt_durations_answer_the_same_through_the_reads_and_the_chunked_batch(
    manager: RunManager, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Duration group: the seconds of each attempt of T001, from the runs it counts."""
    board = seed_both_paths_board(manager, settings)
    plain = task_stats(manager, board, "sk1", "T001")
    batch_calls = enable_chunked_batch(manager, monkeypatch)
    batch = task_stats(manager, board, "sk1", "T001")

    assert batch_calls == [["run_rev", "run_w0"], ["run_w1", "run_w2"]]
    assert batch["attempt_seconds"] == plain["attempt_seconds"]
    assert batch["attempts_detail"] == plain["attempts_detail"]
    assert batch["runs"] == 5
    assert batch["compactions"] == 1  # the compaction of sess_p, answered twice, counted once
    # attempt 0 counts run_w0 (4 min) and run_rev (3 min), attempt 1 run_w1 and run_w2
    assert batch["attempt_seconds"] == [420.0, 480.0]
    assert batch["attempts_detail"][0]["runs"] == ["run_rev", "run_w0"]
    assert batch["attempts_detail"][1]["runs"] == ["run_w1", "run_w2"]
