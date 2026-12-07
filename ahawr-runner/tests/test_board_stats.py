"""Tests for board_stats.py (the mission card and the per-task / per-attempt
figures): the aggregates over synthetic runs (time, tokens, cache, thinking
on/off, cost, speed) and the run-to-task linkage through the event log.  The
fixtures mirror ``test_mission_stats.py`` (a fresh ``InMemoryBoardStore``, a
``RunManager`` built with explicit local pricing)."""

from __future__ import annotations

import inspect
import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from ahawr_runner import board_stats, mission_stats
from ahawr_runner.board import InMemoryBoardStore, Mission
from ahawr_runner.board_stats import _max_attempts, mission_card_stats, task_stats
from ahawr_runner.config import Settings
from ahawr_runner.events import EventLog
from ahawr_runner.mission_stats import StatsSnapshot, stats_for_runs, token_totals
from ahawr_runner.runs import RunManager
from ahawr_runner.store import Store
from tests.test_mission_stats import count_batch_calls, enable_batch_flag

PRICING_ENV = {
    "CLAUDE_RUNNER_LOCAL_PRICE_SONNET": "2,10,0.2,4",
    "CLAUDE_RUNNER_LOCAL_PRICE_HAIKU": "1,5,0.1,1.25",
    "CLAUDE_RUNNER_LOCAL_PRICE_THINKING_OFF": "haiku",
    "CLAUDE_RUNNER_LOCAL_PRICE_THINKING_ON": "sonnet",
}

#: the response shape of the mission card and of the task figures: the keys and
#: their order as the routes serialize them (the byte fixtures of
#: ``tests/test_board_stats_detail.py`` recorded the same keys before the
#: snapshot refactor, and the tests below compare against those bytes)
RUN_HEAD_KEYS = (
    "runs", "worker_hours", "reviewer_minutes", "architect_minutes",
    "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
    "cost_estimate_usd", "cost_real_usd", "cost_usd",
)
THINKING_KEYS = (
    "tok_per_s", "tok_per_s_local", "tok_per_s_cloud", "cache_ratio",
    "compactions", "thinking_runs", "thinking_off_runs", "thinking_tokens",
    "thinking_off_tokens", "thinking_steps", "max_attempts_per_task",
)
MISSION_CARD_KEYS = (
    "state_key", "mission_id", "status", *RUN_HEAD_KEYS, "local_cost_usd",
    *THINKING_KEYS, "roles", "tasks",
)
TASK_STATS_KEYS = (
    "state_key", "mission_id", "task_id", "status", *RUN_HEAD_KEYS,
    *THINKING_KEYS, "attempts", "attempt_seconds", "attempts_detail",
    "last_review_score", "last_review_reason",
)
#: the figures payload a summary card row reads, then the two extra speed keys
#: the figures carry for the card
SUMMARY_FIGURE_KEYS = (
    "attempts", "hours", "tokens", "cache_ratio", "cost", "tok_s", "thinking_share",
)
MISSION_FIGURE_KEYS = (
    "attempts", "hours", "tokens", "cache_ratio", "cost", "tok_s", "tok_s_local",
    "tok_s_cloud", "thinking_share",
)
#: the figures a summary card row reads for the mission the detail fixtures seed,
#: byte for byte as the routes answered before the snapshot refactor (the same
#: values ``MISSION_STATS_BYTES`` implies through the card's own keys)
SUMMARY_FIGURES_BYTES = (
    '{"attempts":2,"hours":0.25,"tokens":220000,"cache_ratio":0.091,"cost":1.1,'
    '"tok_s":10000.0,"tok_s_local":10000.0,"tok_s_cloud":0.0,"thinking_share":1.0}'
)


@pytest.fixture
def board() -> InMemoryBoardStore:
    """A fresh in-memory store (no seed: put rows in per test)."""
    return InMemoryBoardStore()


@pytest.fixture
def runs_store(settings) -> Store:
    return Store(settings.data_dir / "board_stats.sqlite")


@pytest.fixture
def run_manager(settings, runs_store) -> RunManager:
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
    return RunManager(Settings.from_env(env), runs_store)


def _seed_board(board: InMemoryBoardStore) -> None:
    """The mission row and the plan; the store updates rows but has no create,
    so the rows are put in directly."""
    board._missions["m1"] = Mission(mission_id="m1", state_namespace="sk1",
                                    name="Mission")
    board.upsert_live_state(
        "sk1", None,
        plan={"tasks": [{"id": "T001"}, {"id": "T002"}]}, status="queued",
    )


def _event(state_key: str, **fields: Any) -> dict:
    row = {"state_key": state_key, "created_at": "2026-01-01T00:00:00+00:00"}
    row.update(fields)
    return row


def _add_run(
    store: Store, run_id: str, session_id: str, role: str,
    started: datetime, finished: datetime | None,
    cost_usd: float, provider: str = "", details: dict | None = None,
    kind: str = "run",
) -> None:
    store.create_run(
        run_id=run_id, session_id=session_id, claude_session_id=run_id,
        role=role, model="m", provider=provider, cwd="/tmp", input="x",
        kind=kind, status="queued", cost_usd=cost_usd,
        details=json.dumps(details or {}),
        started_at=started.isoformat(),
        finished_at=finished.isoformat() if finished else None,
    )
    if finished:
        store.update_run(run_id, status="completed")


def _write_run_events(log: EventLog, run_id: str, entries: list[dict]) -> None:
    """Write a run's event log (the entries the stats read)."""
    log.open(run_id)
    for entry in entries:
        log.add(run_id, entry)
    log.close(run_id)


@contextmanager
def _counted_fetches(
    manager: RunManager,
) -> Iterator[tuple[list[str], list[str]]]:
    """Count the run-record and event-log reads made inside the block: yields the
    two lists of ids fetched (``get_run`` calls and ``events.read`` calls)."""
    get_calls: list[str] = []
    read_calls: list[str] = []
    original_get_run = manager.store.get_run
    original_read = manager.events.read

    def counted_get_run(run_id: str) -> dict[str, Any] | None:
        get_calls.append(run_id)
        return original_get_run(run_id)

    def counted_read(
        run_id: str, after: int = 0
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        read_calls.append(run_id)
        return original_read(run_id, after)

    with (
        patch.object(manager.store, "get_run", counted_get_run),
        patch.object(manager.events, "read", counted_read),
    ):
        yield get_calls, read_calls


class TestBoardStats:
    """The mission card's aggregates over synthetic runs: time, tokens,
    cache, thinking on/off, cost (local and provider), speed."""

    def _link(self, board: InMemoryBoardStore, store: Store, manager: RunManager) -> None:
        """Two worker runs, one reviewer run, one compaction of the same
        session, and the event rows that link them to task T001."""
        base = datetime(2026, 1, 1, 10, 0)
        _add_run(store, "run_w1", "s1", "worker", base,
                 base + timedelta(minutes=10), 2.0, provider="local")
        _add_run(store, "run_w2", "s1", "worker",
                 base + timedelta(minutes=20), base + timedelta(minutes=25),
                 1.0, provider="local")
        _add_run(store, "run_r1", "s2", "reviewer",
                 base + timedelta(minutes=30), base + timedelta(minutes=35), 0.5)
        _add_run(store, "run_c1", "s1", "compact", base,
                 base + timedelta(minutes=1), 0.0, kind="compact")
        _write_run_events(manager.events, "run_c1", [
            {"kind": "compact", "session_id": "s1"},
        ])
        _write_run_events(manager.events, "run_w1", [
            {"kind": "thinking_state", "t": 100, "thinking": "on"},
            {"kind": "step", "step": 1, "started": 110, "input_tokens": 100_000,
             "output_tokens": 10_000, "cache_read_tokens": 0,
             "cache_write_tokens": 0, "generation_ms": 1000},
            {"kind": "thinking_switch", "t": 200, "thinking": "off"},
            {"kind": "step", "step": 2, "started": 210, "input_tokens": 100_000,
             "output_tokens": 10_000, "cache_read_tokens": 0,
             "cache_write_tokens": 0, "generation_ms": 1000},
        ])
        _write_run_events(manager.events, "run_w2", [
            {"kind": "step", "step": 1, "started": 100, "input_tokens": 100_000,
             "output_tokens": 10_000, "cache_read_tokens": 20_000,
             "cache_write_tokens": 0, "generation_ms": 1000},
            {"kind": "step", "step": 2, "started": 200, "input_tokens": 100_000,
             "output_tokens": 10_000, "cache_read_tokens": 30_000,
             "cache_write_tokens": 0, "generation_ms": 1000},
        ])
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="worker_completed", worker_run_id="run_w1",
            worker_status="completed",
        ))
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="review_parsed", worker_run_id="run_w1",
            review_status="needs_changes", review_score=55.0,
            review_reason="not enough", reviewer_run_id="run_r1",
            reviewer_status="completed",
        ))
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=1,
            event_type="worker_completed", worker_run_id="run_w2",
            worker_status="completed",
        ))
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=1,
            event_type="review_parsed", worker_run_id="run_w2",
            review_status="pass", review_score=90.0, review_reason="ok",
            reviewer_run_id="run_r1", reviewer_status="completed",
        ))

    def test_aggregates_of_synthetic_runs(self, board, run_manager):
        """Time, tokens, cache, cost, speed and thinking of the linked runs."""
        _seed_board(board)
        store = run_manager.store
        self._link(board, store, run_manager)
        stats = mission_card_stats(run_manager, board, "sk1")

        # time: worker 10 + 5 min = 0.25 h; reviewer 5 min
        assert stats["runs"] == 4  # the linked runs plus the session's compaction
        assert stats["worker_hours"] == pytest.approx(0.25, abs=0.01)
        assert stats["reviewer_minutes"] == 5
        assert stats["compactions"] == 1
        # the compaction of the worker session is counted too (time and money)
        store.update_run("run_c1", cost_usd=0.05)
        stats = mission_card_stats(run_manager, board, "sk1")
        assert stats["runs"] == 4
        assert stats["cost_estimate_usd"] == pytest.approx(3.55)

        # tokens and cache
        assert stats["input_tokens"] == 400_000
        assert stats["output_tokens"] == 40_000
        assert stats["cache_read_tokens"] == 50_000
        assert stats["cache_ratio"] == pytest.approx(50_000 / 450_000, abs=0.001)

        # speed: 40k output tokens in 4 s
        assert stats["tok_per_s"] == pytest.approx(10_000)

        # thinking: run_w1's first step started while on was in force, the
        # second after the switch; run_w2 has no mode entries and defaults to on
        # (the sums count input + output + cache_read + cache_write per step)
        assert stats["thinking_runs"] == 3
        assert stats["thinking_off_runs"] == 1
        assert stats["thinking_steps"] == 4
        # on: 3 steps x (100k + 10k + 20k + 30k); off: 1 step x (100k + 10k)
        assert stats["thinking_tokens"] == 380_000
        assert stats["thinking_off_tokens"] == 110_000

        # cost: for a local run the runner's own price stands in for the stored
        # one (the local model costs nothing per token; the run is priced as
        # its cloud equivalent), the non-local runs keep the provider-reported
        # cost.  run_w1: off step 0.1M in @1 + 0.01M out @5 = 0.15,
        # on step 0.1M in @2 + 0.01M out @10 = 0.30;  run_w2 has no mode
        # entries, both steps default to on:
        # 0.1M in @2 + 0.01M out @10 + 0.02M cache_read @0.2 = 0.304,
        # 0.1M in @2 + 0.01M out @10 + 0.03M cache_read @0.2 = 0.306;
        # run_r1 (non-local): 0.5; run_c1 (no provider set): 0.05
        assert stats["cost_usd"] == pytest.approx(0.45 + 0.61 + 0.5 + 0.05, abs=0.01)
        # cost_real: only the non-local runs' provider-reported cost
        assert stats["cost_real_usd"] == pytest.approx(0.55)
        # local_cost_usd: the runner's own price of the whole mission (local
        # runs priced as their cloud equivalent, non-local at the reported cost)
        assert stats["local_cost_usd"] == pytest.approx(1.61, abs=0.01)

        # task T001: the last review is the pass of the second attempt
        assert stats["tasks"]["T001"] == {
            "attempts": 2, "last_review_score": 90.0,
            "last_review_reason": "ok",
        }
        assert stats["max_attempts_per_task"] is None
        # a task without any event row still appears in the card (the plan has
        # it) and carries zero attempts
        assert stats["tasks"]["T002"] == {
            "attempts": 0, "last_review_score": None, "last_review_reason": None,
        }

    def test_thinking_split_consumes_the_entries_it_is_handed(self, run_manager):
        """The entries path does not read history: the manager's event log would
        raise if the split fetched it, and the run-id fallback still works."""
        entries = [
            {"kind": "thinking_state", "t": 100, "thinking": "on"},
            {"kind": "step", "step": 1, "started": 110, "input_tokens": 100_000,
             "output_tokens": 10_000, "cache_read_tokens": 0, "cache_write_tokens": 0},
            {"kind": "thinking_switch", "t": 200, "thinking": "off"},
            {"kind": "step", "step": 2, "started": 210, "input_tokens": 100_000,
             "output_tokens": 10_000, "cache_read_tokens": 0, "cache_write_tokens": 0},
        ]
        expected = (1, 1, 110_000, 110_000)

        class _NoHistory:
            def read(self, run_id: str, limit: int) -> list[Any]:
                raise AssertionError(
                    "_thinking_split must not read history when entries are given"
                )

        split_from_entries = board_stats._thinking_split(
            SimpleNamespace(events=_NoHistory(), store=None), "run_w1", entries
        )
        assert split_from_entries == expected

        _add_run(
            run_manager.store, "run_w1", "s1", "worker",
            datetime(2026, 1, 1, 10, 0), datetime(2026, 1, 1, 10, 10), 0.0,
        )
        _write_run_events(run_manager.events, "run_w1", entries)
        assert board_stats._thinking_split(run_manager, "run_w1") == expected

    def test_a_run_in_neither_the_live_row_nor_the_events_is_not_counted(
        self, board, run_manager
    ):
        _seed_board(board)
        store = run_manager.store
        self._link(board, store, run_manager)
        base = datetime(2026, 1, 1, 10, 0)
        _add_run(store, "run_x", "s9", "worker", base,
                 base + timedelta(minutes=1), 1.0)
        stats = mission_card_stats(run_manager, board, "sk1")
        assert stats["runs"] == 4
        assert stats["cost_estimate_usd"] == pytest.approx(3.5)

    def test_the_card_reads_each_run_and_event_log_once(
        self, board: InMemoryBoardStore, run_manager: RunManager
    ) -> None:
        """Duplicate-call prevention: one snapshot feeds the aggregates, the token
        sums, the thinking split and the cost of the card, so every run record and
        every event log is fetched exactly once."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        with _counted_fetches(run_manager) as (get_calls, read_calls):
            card = mission_card_stats(run_manager, board, "sk1")

        # the linked runs plus the session's compaction: figures, tokens, thinking
        # and cost all come from the same loaded set
        assert card["runs"] == 4
        assert card["input_tokens"] == 400_000
        assert card["thinking_steps"] == 4
        assert card["compactions"] == 1
        # shortcut: the store's ``list_runs`` walks the session rows through
        # ``get_run``, so each linked id is read twice (once directly, once as a
        # session row); upgrade to a count when the store reads rows without get_run
        assert Counter(get_calls) == {
            "run_r1": 2, "run_w1": 2, "run_w2": 2, "run_c1": 1,
        }, get_calls
        assert len(get_calls) == 7
        assert Counter(read_calls) == {
            "run_r1": 1, "run_w1": 1, "run_w2": 1, "run_c1": 1,
        }, read_calls

    def test_the_shared_snapshot_stops_the_figures_from_refetching(
        self, board: InMemoryBoardStore, run_manager: RunManager
    ) -> None:
        """The helpers take the snapshot the caller already built: handed one they
        fetch nothing, without one each of them re-reads the runs and the events."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        run_ids = board_stats._mission_run_ids(board, "sk1")
        snapshot = StatsSnapshot(run_manager, run_ids)

        with _counted_fetches(run_manager) as (get_calls, read_calls):
            shared_stats = stats_for_runs(run_manager, run_ids, snapshot=snapshot)
            shared_tokens = token_totals(run_manager, run_ids, snapshot=snapshot)
        assert get_calls == []
        assert read_calls == []

        with _counted_fetches(run_manager) as (get_calls, read_calls):
            own_stats = stats_for_runs(run_manager, run_ids)
            own_tokens = token_totals(run_manager, run_ids)

        assert shared_stats == own_stats
        assert shared_tokens == own_tokens
        # without the snapshot each helper builds its own, so every run record and
        # event log is read twice: the same 7/4 fetches as the card, doubled
        assert len(get_calls) == 14 and Counter(get_calls) == {
            "run_r1": 4, "run_w1": 4, "run_w2": 4, "run_c1": 2,
        }, get_calls
        assert len(read_calls) == 8 and Counter(read_calls) == {
            "run_r1": 2, "run_w1": 2, "run_w2": 2, "run_c1": 2,
        }, read_calls

    def test_the_card_response_shape_is_unchanged(
        self, board: InMemoryBoardStore, run_manager: RunManager
    ) -> None:
        """The card answers with the keys, in the order and with the value types the
        stats route recorded before the snapshot refactor (the byte fixtures of
        ``tests/test_board_stats_detail.py``). The import is inside the test: that
        module imports its fixtures from this one, so a module-level import cycles."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        from tests.test_board_stats_detail import MISSION_STATS_BYTES

        card = mission_card_stats(run_manager, board, "sk1")
        recorded = json.loads(MISSION_STATS_BYTES)
        assert tuple(card) == MISSION_CARD_KEYS
        assert tuple(card) == tuple(recorded)
        for key, previous_value in recorded.items():
            assert type(card[key]) is type(previous_value), key
        assert tuple(card["roles"]["worker"]) == ("label", "runs", "minutes", "cost_usd", "model")
        assert tuple(card["tasks"]["T001"]) == (
            "attempts", "last_review_score", "last_review_reason",
        )

    def test_the_figures_of_a_mission_are_not_recomputed(
        self, board: InMemoryBoardStore, run_manager: RunManager
    ) -> None:
        """The second figures call for the same mission within the live TTL answers
        from the cache and fetches nothing; the figures carry the keys the summary
        card row reads plus the two speed keys."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        board_stats._SUMMARY_CACHE.clear()
        # the first call builds the card once (3 linked ids plus the 4 session rows
        # ``list_runs`` walks through ``get_run``)
        with _counted_fetches(run_manager) as (get_calls, read_calls):
            figures = board_stats.mission_figures(run_manager, board, "sk1", mission_id="m1")
        assert len(get_calls) == 7, get_calls
        assert len(read_calls) == 4, read_calls

        # the second call for the same mission within the live TTL answers from the
        # cache: no run record and no event log is read again
        with _counted_fetches(run_manager) as (again_gets, again_reads):
            again = board_stats.mission_figures(run_manager, board, "sk1", mission_id="m1")
        assert again == figures
        assert again_gets == [] and again_reads == []
        assert tuple(figures) == MISSION_FIGURE_KEYS
        assert figures["hours"] == pytest.approx(0.25)
        assert figures["tokens"] == 440_000
        assert figures["thinking_share"] == pytest.approx(0.75)

    def test_a_cold_cache_answers_with_the_card_keys_all_null(
        self, board: InMemoryBoardStore, run_manager: RunManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A cold summary cache answers at once with null figures (the keys the card
        row reads), and a card read that fails keeps the same keys all null: the
        row never gets a missing key, and the refresh runs in the background."""
        board_stats._SUMMARY_CACHE.clear()
        submitted: list[Any] = []
        monkeypatch.setattr(
            board_stats._REFRESH_POOL, "submit", lambda *args: submitted.append(args)
        )
        cold = board_stats.cached_mission_figures(run_manager, board, "sk1", "m1")
        assert cold == dict(board_stats._NULL_FIGURES)
        assert tuple(cold) == SUMMARY_FIGURE_KEYS
        assert len(submitted) == 1
        board_stats._REFRESHING.discard("sk1")

        def failing_card(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("the runner is unreachable")

        monkeypatch.setattr(board_stats, "mission_card_stats", failing_card)
        board_stats._SUMMARY_CACHE.clear()
        failed = board_stats.mission_figures(
            run_manager, board, "sk1", force=True, mission_id="m1"
        )
        assert tuple(failed) == MISSION_FIGURE_KEYS
        assert all(value is None for value in failed.values())

    def test_the_recorded_bytes_of_the_card_and_the_task_are_answered_again(
        self, settings: Settings
    ) -> None:
        """Response-shape preservation: the card and the task figures serialize to
        exactly the bytes the stats routes recorded before the snapshot refactor, in
        the key order of the tuples above.  Starlette writes JSON with the compact
        separators, so the comparison uses them; the seed of the fixtures is reused
        from ``test_board_stats_detail`` (the import is inside the test: that module
        imports its fixtures from this one, so a module-level import cycles)."""
        from tests.test_board_stats_detail import MISSION_STATS_BYTES, TASK_STATS_BYTES, _seed

        board, manager = _seed(settings)
        card = mission_card_stats(manager, board, "sk1")
        task = task_stats(manager, board, "sk1", "T001")

        assert json.dumps(card, separators=(",", ":")) == MISSION_STATS_BYTES
        assert json.dumps(task, separators=(",", ":")) == TASK_STATS_BYTES
        assert tuple(card) == MISSION_CARD_KEYS
        assert tuple(task) == TASK_STATS_KEYS

    def test_the_summary_figures_answer_with_the_recorded_bytes(
        self, settings: Settings
    ) -> None:
        """The figures the summary cards read keep the byte-for-byte values the
        pre-refactor card fixture implies: the six keys the row displays plus the
        two speed keys, and a warm cache answers a repeated call without fetching."""
        from tests.test_board_stats_detail import MISSION_STATS_BYTES, _seed

        board_stats._SUMMARY_CACHE.clear()
        board, manager = _seed(settings)
        with _counted_fetches(manager) as (get_calls, read_calls):
            figures = board_stats.mission_figures(manager, board, "sk1", mission_id="m1")
        assert len(get_calls) == 6 and len(read_calls) == 3, (get_calls, read_calls)

        figures_bytes = json.dumps(figures, separators=(",", ":"))
        assert figures_bytes == SUMMARY_FIGURES_BYTES
        assert tuple(figures) == MISSION_FIGURE_KEYS
        assert all(key in figures for key in SUMMARY_FIGURE_KEYS)

        recorded_card = json.loads(MISSION_STATS_BYTES)
        implied = {
            "attempts": sum(t["attempts"] for t in recorded_card["tasks"].values()),
            "hours": recorded_card["worker_hours"],
            "tokens": recorded_card["input_tokens"] + recorded_card["output_tokens"],
            "cache_ratio": recorded_card["cache_ratio"],
            "cost": recorded_card["cost_usd"],
            "tok_s": recorded_card["tok_per_s"],
            "tok_s_local": recorded_card["tok_per_s_local"],
            "tok_s_cloud": recorded_card["tok_per_s_cloud"],
            "thinking_share": (
                recorded_card["thinking_runs"] / recorded_card["thinking_steps"]
                if recorded_card["thinking_steps"] else None
            ),
        }
        assert json.dumps(implied, separators=(",", ":")) == figures_bytes

        with _counted_fetches(manager) as (again_gets, again_reads):
            cached = board_stats.cached_mission_figures(manager, board, "sk1", "m1")
        assert cached == figures
        assert again_gets == [] and again_reads == []

    def test_repeated_figure_calls_on_one_snapshot_fetch_nothing(
        self, board: InMemoryBoardStore, run_manager: RunManager
    ) -> None:
        """Duplicate-call prevention for the figures of one mission and one task:
        the snapshot built once feeds every helper, so calling the helpers several
        times for the same mission or task reads nothing again, while the helpers
        handed no snapshot each build their own."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        run_ids = board_stats._mission_run_ids(board, "sk1")
        task_events = board_stats._task_events(board, "sk1", "T001")
        task_ids = board_stats._task_run_ids(board, "sk1", "T001", task_events)

        with _counted_fetches(run_manager) as (get_calls, read_calls):
            snapshot = StatsSnapshot(run_manager, run_ids)
        # four run records, plus the session rows ``list_runs`` walks through get_run
        assert len(get_calls) == 7 and len(read_calls) == 4, (get_calls, read_calls)
        runs_by_id = {run["run_id"]: run for run in snapshot.expanded_runs}

        with _counted_fetches(run_manager) as (get_calls, read_calls):
            for _ in range(3):
                shared_stats = stats_for_runs(run_manager, run_ids, snapshot=snapshot)
                shared_tokens = token_totals(run_manager, run_ids, snapshot=snapshot)
                for run in snapshot.expanded_runs:
                    board_stats._thinking_split(
                        run_manager, run["run_id"], snapshot.events[run["run_id"]]
                    )
                shared_seconds = board_stats._run_seconds(
                    run_manager, task_ids, runs_by_id=runs_by_id
                )
                board_stats._task_run_ids(board, "sk1", "T001", task_events)
                board_stats._attempt_reference_runs(board, "sk1", "T001", 1, task_events)
        assert get_calls == [] and read_calls == []
        assert shared_stats["runs"] == 4
        assert shared_seconds == pytest.approx(1200.0)

        with _counted_fetches(run_manager) as (own_gets, own_reads):
            own_stats = stats_for_runs(run_manager, run_ids)
            own_tokens = token_totals(run_manager, run_ids)
            own_seconds = board_stats._run_seconds(run_manager, task_ids)
        assert own_stats == shared_stats and own_tokens == shared_tokens
        assert own_seconds == pytest.approx(shared_seconds)
        assert len(own_gets) == 17 and len(own_reads) == 8, (own_gets, own_reads)

    def test_the_card_figures_are_identical_with_the_batch_and_with_the_reads(
        self, board: InMemoryBoardStore, run_manager: RunManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The regression for the batch wiring: the card built from one batch answer
        carries the same tokens, cost, minutes, compactions and thinking split as the
        card built from the per-run reads of the same records."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        plain_card = mission_card_stats(run_manager, board, "sk1")

        enable_batch_flag(run_manager)
        batch_calls = count_batch_calls(run_manager, monkeypatch)
        card = mission_card_stats(run_manager, board, "sk1")

        assert batch_calls == [board_stats._mission_run_ids(board, "sk1")]
        assert card == plain_card
        for key in (
            "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens",
            "cost_usd", "cost_estimate_usd", "cost_real_usd", "local_cost_usd",
            "worker_hours", "reviewer_minutes", "architect_minutes", "compactions",
            "cache_ratio", "tok_per_s", "tok_per_s_local", "tok_per_s_cloud",
            "thinking_runs", "thinking_off_runs", "thinking_steps",
            "thinking_tokens", "thinking_off_tokens", "runs",
        ):
            assert card[key] == plain_card[key], key
        # the fixture's own figures, not just the equality of the two paths
        assert card["runs"] == 4
        assert card["compactions"] == 1
        assert card["input_tokens"] == 400_000
        assert card["output_tokens"] == 40_000
        assert card["cache_read_tokens"] == 50_000
        assert card["thinking_runs"] == 3
        assert card["thinking_off_runs"] == 1
        assert card["thinking_tokens"] == 380_000
        assert card["thinking_off_tokens"] == 110_000

    def test_the_task_figures_are_identical_with_the_batch_and_with_the_reads(
        self, board: InMemoryBoardStore, run_manager: RunManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The per-task figures through the batch path, including the per-attempt
        seconds built from the snapshot's records and the thinking split."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        plain_task = task_stats(run_manager, board, "sk1", "T001")

        enable_batch_flag(run_manager)
        batch_calls = count_batch_calls(run_manager, monkeypatch)
        task = task_stats(run_manager, board, "sk1", "T001")

        assert batch_calls == [board_stats._task_run_ids(board, "sk1", "T001")]
        assert task == plain_task
        for key in ("input_tokens", "output_tokens", "cost_usd", "compactions",
                    "thinking_runs", "thinking_off_runs", "thinking_tokens",
                    "thinking_off_tokens", "cache_ratio", "runs"):
            assert task[key] == plain_task[key], key
        # attempt 0 counts run_w1 (10 min) plus run_r1 (5 min), attempt 1 only run_w2
        # (5 min): the shared reviewer run is counted on the first attempt only
        assert task["attempt_seconds"] == plain_task["attempt_seconds"]
        assert task["attempt_seconds"] == [pytest.approx(900.0), pytest.approx(300.0)]
        assert task["runs"] == 4  # the two worker runs, the reviewer, the compaction
        assert task["compactions"] == 1

    def test_ids_of_several_chunks_answer_the_same_card_figures(
        self, board: InMemoryBoardStore, run_manager: RunManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Chunked batches in the card: one id per slice, the compaction of the shared
        session reported by two of the slices and counted once."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        plain_card = mission_card_stats(run_manager, board, "sk1")

        enable_batch_flag(run_manager)
        batch_calls = count_batch_calls(run_manager, monkeypatch)
        monkeypatch.setattr(mission_stats, "BATCH_RUN_IDS_MAX", 1)
        card = mission_card_stats(run_manager, board, "sk1")

        run_ids = board_stats._mission_run_ids(board, "sk1")
        assert batch_calls == [[run_id] for run_id in run_ids]
        assert card == plain_card
        assert card["runs"] == 4
        assert card["compactions"] == 1

    def test_the_ids_asked_of_the_batch_are_the_ids_the_board_collects(
        self, board: InMemoryBoardStore, run_manager: RunManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The collection side of the wiring: the ids handed to the batch are the ids
        the board collects (the Live State row plus the event rows, only ``run_``
        values), the task asks its own subset, and a run the Live State names only is
        in the card figures and not in the task figures."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        base = datetime(2026, 1, 1, 12, 0)
        # a run no event row links: only the Live State names it
        _add_run(run_manager.store, "run_live", "s3", "worker", base,
                 base + timedelta(minutes=2), 0.3)
        board.upsert_live_state(
            "sk1", None, plan={"tasks": [{"id": "T001"}, {"id": "T002"}]},
            task_index=0, task_attempt=1, status="active",
            worker_run_id="run_live", worker_status="completed",
        )
        # an id that is not a runner id: the collector keeps real run ids only
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=1,
            event_type="worker_completed", worker_run_id="no_runner_id",
            worker_status="completed",
        ))

        enable_batch_flag(run_manager)
        batch_calls = count_batch_calls(run_manager, monkeypatch)
        mission_ids = board_stats._mission_run_ids(board, "sk1")
        task_ids = board_stats._task_run_ids(board, "sk1", "T001")
        card = mission_card_stats(run_manager, board, "sk1")
        task = task_stats(run_manager, board, "sk1", "T001")

        assert batch_calls == [mission_ids, task_ids]  # one call each, with the collected ids
        assert "run_live" in mission_ids
        assert "no_runner_id" not in mission_ids  # not a run id, never asked
        assert set(task_ids) <= set(mission_ids)
        assert "run_live" not in task_ids  # the task asks only the ids its rows link
        assert "no_runner_id" not in task_ids
        assert card["runs"] == 5  # the four linked runs plus the Live State-only run
        assert task["runs"] == 4


class TestTaskStats:
    """The per-task figures: the task's runs and its per-attempt time."""

    def _link(self, board: InMemoryBoardStore, store: Store, manager: RunManager) -> None:
        """One worker run and one reviewer run, linked to task T001."""
        base = datetime(2026, 1, 1, 10, 0)
        _add_run(store, "run_w1", "s1", "worker", base,
                 base + timedelta(minutes=5), 2.0)
        _add_run(store, "run_r1", "s2", "reviewer",
                 base + timedelta(minutes=5), base + timedelta(minutes=6), 0.5)
        _write_run_events(manager.events, "run_w1", [
            {"kind": "thinking_state", "t": 100, "thinking": "on"},
            {"kind": "step", "step": 1, "started": 110, "input_tokens": 1_000_000,
             "output_tokens": 100_000, "cache_read_tokens": 0,
             "cache_write_tokens": 0, "generation_ms": 2000},
            {"kind": "thinking_switch", "t": 200, "thinking": "off"},
            {"kind": "step", "step": 2, "started": 210, "input_tokens": 500_000,
             "output_tokens": 50_000, "cache_read_tokens": 100_000,
             "cache_write_tokens": 0, "generation_ms": 1000},
        ])
        _write_run_events(manager.events, "run_r1", [
            {"kind": "step", "step": 1, "started": 100, "input_tokens": 10_000,
             "output_tokens": 1_000, "cache_read_tokens": 0,
             "cache_write_tokens": 0, "generation_ms": 500},
        ])
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="worker_completed", worker_run_id="run_w1",
            worker_status="completed",
        ))
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="review_parsed", worker_run_id="run_w1",
            review_status="needs_changes", review_score=55.0,
            review_reason="not enough", reviewer_run_id="run_r1",
            reviewer_status="completed",
        ))

    def test_task_stats_of_the_linked_runs(self, board, run_manager):
        """The task's aggregates: time, tokens, cache, speed, thinking, cost."""
        _seed_board(board)
        store = run_manager.store
        self._link(board, store, run_manager)
        stats = task_stats(run_manager, board, "sk1", "T001")

        assert stats["mission_id"] == "m1"
        assert stats["task_id"] == "T001"
        # the task's runs are run_w1 and run_r1 (linked through the event rows)
        assert stats["runs"] == 2
        # time: worker 5 min; reviewer 1 min
        assert stats["worker_hours"] == pytest.approx(5 / 60, abs=0.01)
        assert stats["reviewer_minutes"] == 1
        # tokens and cache
        assert stats["input_tokens"] == 1_510_000
        assert stats["output_tokens"] == 151_000
        assert stats["cache_read_tokens"] == 100_000
        assert stats["cache_write_tokens"] == 0
        assert stats["cache_ratio"] == pytest.approx(100_000 / 1_610_000, abs=0.001)
        # speed: the worker steps of these non-local runs count as cloud speed
        assert stats["tok_per_s_local"] == 0.0
        assert stats["tok_per_s_cloud"] == stats["tok_per_s"] == 50000.0
        # thinking: run_w1's first step started while on was in force, the
        # second after the switch; run_r1 has no mode entries and defaults to on
        assert stats["thinking_runs"] == 2
        assert stats["thinking_off_runs"] == 1
        assert stats["thinking_steps"] == 3
        # on: (1_000k + 100k) + (10k + 1k); off: (500k + 50k + 100k)
        assert stats["thinking_tokens"] == 1_111_000
        assert stats["thinking_off_tokens"] == 650_000
        # cost: run_w1 (non-local, provider-reported 2.0) + run_r1 (0.5)
        assert stats["cost_usd"] == pytest.approx(2.5)
        assert stats["cost_real_usd"] == pytest.approx(2.5)
        assert stats["cost_estimate_usd"] == pytest.approx(2.5)
        # the last review is the needs_changes of the first attempt
        assert stats["attempts"] == 1
        assert stats["last_review_score"] == 55.0
        assert stats["last_review_reason"] == "not enough"

        # a task without any event row has empty figures and no attempts
        empty = task_stats(run_manager, board, "sk1", "T002")
        assert empty["runs"] == 0
        assert empty["attempts"] == 0
        assert empty["attempt_seconds"] == []
        assert empty["cost_estimate_usd"] == 0.0
        assert empty["last_review_score"] is None

    def test_task_stats_with_per_attempt_time(self, board, run_manager):
        """Two attempts with a shared reviewer run (counted once, on the
        first attempt)."""
        _seed_board(board)
        store = run_manager.store
        base = datetime(2026, 1, 1, 10, 0)
        _add_run(store, "run_w1", "s1", "worker", base,
                 base + timedelta(minutes=5), 2.0)
        _add_run(store, "run_r1", "s2", "reviewer",
                 base + timedelta(minutes=5), base + timedelta(minutes=6), 0.5)
        _add_run(store, "run_w2", "s1", "worker", base + timedelta(minutes=7),
                 base + timedelta(minutes=12), 3.0)
        _write_run_events(run_manager.events, "run_w1", [
            {"kind": "step", "step": 1, "started": 100, "input_tokens": 1_000_000,
             "output_tokens": 100_000, "cache_read_tokens": 0,
             "cache_write_tokens": 0, "generation_ms": 1000},
        ])
        _write_run_events(run_manager.events, "run_w2", [
            {"kind": "step", "step": 1, "started": 100, "input_tokens": 1_000_000,
             "output_tokens": 100_000, "cache_read_tokens": 0,
             "cache_write_tokens": 0, "generation_ms": 1000},
        ])
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="worker_completed", worker_run_id="run_w1",
            worker_status="completed",
        ))
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="review_parsed", worker_run_id="run_w1",
            review_status="needs_changes", review_score=55.0,
            review_reason="not enough", reviewer_run_id="run_r1",
            reviewer_status="completed",
        ))
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=1,
            event_type="worker_completed", worker_run_id="run_w2",
            worker_status="completed",
        ))
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=1,
            event_type="review_parsed", worker_run_id="run_w2",
            review_status="pass", review_score=90.0, review_reason="ok",
            reviewer_run_id="run_r1", reviewer_status="completed",
        ))
        stats = task_stats(run_manager, board, "sk1", "T001")

        # the task's runs: run_w1, run_w2 and the shared reviewer run
        assert stats["runs"] == 3
        # worker work: 5 + 5 min = 0.167 h; reviewer 1 min
        assert stats["worker_hours"] == pytest.approx(0.167, abs=0.01)
        assert stats["reviewer_minutes"] == 1
        assert stats["cost_estimate_usd"] == pytest.approx(5.5)
        # per attempt: the attempt's worker run plus its reviewer run (the
        # shared reviewer run is counted once, on the first attempt)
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
        assert stats["max_attempts_per_task"] is None
        assert stats["last_review_score"] == 90.0
        assert stats["last_review_reason"] == "ok"

        # a task without any event row has empty figures and no attempts
        empty = task_stats(run_manager, board, "sk1", "T002")
        assert empty["runs"] == 0
        assert empty["attempts"] == 0
        assert empty["attempt_seconds"] == []
        assert empty["cost_estimate_usd"] == 0.0
        assert empty["last_review_score"] is None

    def test_task_stats_fetches_the_runs_through_the_snapshot(
        self, board: InMemoryBoardStore, run_manager: RunManager
    ) -> None:
        """Every run record and event log is read by the snapshot build: the
        per-attempt time and the thinking split reuse them instead of fetching."""
        _seed_board(board)
        store = run_manager.store
        self._link(board, store, run_manager)
        sites: list[str] = []
        original_get_run = store.get_run
        original_read = run_manager.events.read

        def chain() -> str:
            """The stats module on the call stack that asked for the fetch."""
            for frame in inspect.stack()[2:]:
                name = frame.filename.rsplit("/", 1)[-1]
                if "board_stats" in name or "mission_stats" in name:
                    return f"{name}:{frame.function}"
            return "unknown"

        def counted_run(run_id: str) -> dict[str, Any] | None:
            sites.append(f"run {run_id} via {chain()}")
            return original_get_run(run_id)

        def counted_read(
            run_id: str, after: int = 0
        ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
            sites.append(f"events {run_id} via {chain()}")
            return original_read(run_id, after)

        with (
            patch.object(store, "get_run", counted_run),
            patch.object(run_manager.events, "read", counted_read),
        ):
            stats = task_stats(run_manager, board, "sk1", "T001")

        assert stats["runs"] == 2
        # no run record or event log is read from board_stats itself
        assert not any("board_stats.py" in site for site in sites), sites

    def test_the_task_figures_fetch_each_run_and_event_log_once(
        self, board: InMemoryBoardStore, run_manager: RunManager
    ) -> None:
        """Duplicate-call prevention for the task figures: the aggregates, the token
        sums, the thinking split, the cost and the per-attempt time all read the one
        snapshot, so each run record and event log is fetched exactly once."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        with _counted_fetches(run_manager) as (get_calls, read_calls):
            stats = task_stats(run_manager, board, "sk1", "T001")

        assert stats["runs"] == 2
        assert stats["attempt_seconds"] == [pytest.approx(360.0)]
        # the two linked runs read once each, plus the 2 rows ``list_runs`` walks
        # through ``get_run`` when the snapshot expands the session
        assert Counter(get_calls) == {"run_r1": 2, "run_w1": 2}, get_calls
        assert len(get_calls) == 4
        assert Counter(read_calls) == {"run_r1": 1, "run_w1": 1}, read_calls

    def test_the_task_response_shape_is_unchanged(
        self, board: InMemoryBoardStore, run_manager: RunManager
    ) -> None:
        """The task figures answer with the keys, order and value types the per-task
        route recorded before the snapshot refactor."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        from tests.test_board_stats_detail import TASK_STATS_BYTES

        stats = task_stats(run_manager, board, "sk1", "T001")
        recorded = json.loads(TASK_STATS_BYTES)
        assert tuple(stats) == TASK_STATS_KEYS
        assert tuple(stats) == tuple(recorded)
        for key, previous_value in recorded.items():
            assert type(stats[key]) is type(previous_value), key
        assert tuple(stats["attempts_detail"][0]) == ("attempt", "seconds", "runs")

    def test_the_task_figures_answer_identically_when_the_ids_are_chunked(
        self, board: InMemoryBoardStore, run_manager: RunManager,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Chunked batches in the task path: two runs of the same session asked in
        separate slices both report that session's compaction, and it is counted once."""
        _seed_board(board)
        self._link(board, run_manager.store, run_manager)
        base = datetime(2026, 1, 1, 9, 0)
        # a second worker run of run_w1's session, and that session's compaction run
        _add_run(run_manager.store, "run_w2", "s1", "worker", base + timedelta(minutes=10),
                 base + timedelta(minutes=14), 1.0)
        _add_run(run_manager.store, "run_c1", "s1", "compact", base,
                 base + timedelta(minutes=1), 0.1, kind="compact")
        _write_run_events(run_manager.events, "run_c1", [{"kind": "compact", "t": 1}])
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=1,
            event_type="worker_completed", worker_run_id="run_w2",
            worker_status="completed",
        ))
        plain_task = task_stats(run_manager, board, "sk1", "T001")

        enable_batch_flag(run_manager)
        batch_calls = count_batch_calls(run_manager, monkeypatch)
        monkeypatch.setattr(mission_stats, "BATCH_RUN_IDS_MAX", 1)
        task = task_stats(run_manager, board, "sk1", "T001")

        run_ids = board_stats._task_run_ids(board, "sk1", "T001")
        assert batch_calls == [[run_id] for run_id in run_ids]  # one slice per id
        assert task == plain_task
        assert task["runs"] == 4  # two worker runs, the reviewer, the compaction once
        assert task["compactions"] == 1
        assert task["attempt_seconds"] == plain_task["attempt_seconds"]
        assert task["attempts_detail"] == plain_task["attempts_detail"]


class TestRunLinkage:
    """The mission's runs are found through the event log's ``worker_run_id``
    / ``reviewer_run_id`` rows (ids that are not ``run_``-shaped are kept out)."""

    def _board_with_runs(self, board: InMemoryBoardStore, manager: RunManager) -> None:
        board._missions["m1"] = Mission(mission_id="m1", state_namespace="sk1",
                                        name="Mission")
        board.upsert_live_state(
            "sk1", None,
            plan={"tasks": [{"id": "T001"}]}, status="queued",
        )
        store = manager.store
        base = datetime(2026, 1, 1, 10, 0)
        _add_run(store, "run_w1", "s1", "worker", base,
                 base + timedelta(minutes=1), 1.0)
        _add_run(store, "run_bad", "s1", "worker", base,
                 base + timedelta(minutes=1), 1.0)
        # a compaction of the session: the aggregated figures count it (as the
        # mission card does), while the per-attempt run lists stay explicit
        _add_run(store, "run_c1", "s1", "compact", base,
                 base + timedelta(minutes=1), 0.0, kind="compact")

    def test_links_runs_to_the_task_through_the_events(self, board, run_manager):
        self._board_with_runs(board, run_manager)
        # run_w1 and run_bad both start with ``run_`` and are in the event rows
        # (so they both count); the session's compaction is counted in the
        # aggregates too (like in the mission card), while ``not_a_run_id`` is
        # kept out of both the run list and the attempt's run list
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="worker_completed", worker_run_id="run_w1",
            worker_status="completed",
        ))
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="review_parsed", worker_run_id="run_bad",
            review_status="pass", review_score=90.0, review_reason="ok",
            reviewer_run_id="not_a_run_id", reviewer_status="completed",
        ))
        stats = task_stats(run_manager, board, "sk1", "T001")
        assert stats["runs"] == 3
        assert stats["attempts_detail"][0]["runs"] == ["run_bad", "run_w1"]
        # the non-run id is neither counted as a run nor as an attempt
        assert stats["attempts"] == 1

    def test_live_state_row_also_carries_the_run_ids(self, board, run_manager):
        self._board_with_runs(board, run_manager)
        # the run id is on the Live State row only: it counts as the mission's
        # run even without event rows
        board.upsert_live_state("sk1", None, plan={"tasks": [{"id": "T001"}]},
                               status="active", worker_run_id="run_w1",
                               worker_status="completed")
        stats = mission_card_stats(run_manager, board, "sk1")
        # the session's compaction counts in the aggregates too (as the
        # mission card does), so the mission has two runs, not one
        assert stats["runs"] == 2

    def test_queue_override_of_max_attempts_per_task(self, board, run_manager):
        """The queue entry's ``attempts_per_task`` overrides the config's value."""
        _seed_board(board)
        store = run_manager.store
        base = datetime(2026, 1, 1, 10, 0)
        _add_run(store, "run_w1", "s1", "worker", base,
                 base + timedelta(minutes=5), 2.0)
        board.add_queue("m1", None, attempts_per_task=4)
        board.update_hermes_config(None, profile_id="claude-code",
                                  max_attempts_per_task=2)
        board.append_event("sk1", _event(
            "sk1", task_id="T001", task_index=0, task_attempt=0,
            event_type="worker_completed", worker_run_id="run_w1",
            worker_status="completed",
        ))
        stats = mission_card_stats(run_manager, board, "sk1")
        # the queue override wins over the hermes config's 2
        assert stats["max_attempts_per_task"] == 4
        stats = task_stats(run_manager, board, "sk1", "T001")
        assert stats["max_attempts_per_task"] == 4


class TestRoleRows:
    """The per-role rows of the mission card: the QA run is linked through a
    ``qa_run_id`` event row, and the rows exist whether roles_json is set, absent or invalid."""

    def _qa_run(self, board: InMemoryBoardStore, store: Store) -> None:
        base = datetime(2026, 1, 1, 10, 0)
        _add_run(store, "run_q1", "s3", "qa", base,
                 base + timedelta(minutes=6), 0.4)
        board.append_event("sk1", _event("sk1", qa_run_id="run_q1"))

    def test_qa_row_with_roles_json_shows_the_configured_model(self, board, run_manager):
        _seed_board(board)
        board.set_mission_config("m1", {"roles_json": json.dumps(
            {"qa": {"1": "anthropic/haiku", "options": {"mode": "final"}}})}, None)
        self._qa_run(board, run_manager.store)
        rows = mission_card_stats(run_manager, board, "sk1")["roles"]
        assert rows["qa"] == {
            "label": "QA", "runs": 1, "minutes": 6.0, "cost_usd": 0.4,
            "model": "anthropic/haiku",
        }
        assert rows["worker"]["runs"] == 0
        assert rows["worker"]["model"] is None

    def test_qa_row_without_roles_json_uses_the_default_model(self, board, run_manager):
        _seed_board(board)
        self._qa_run(board, run_manager.store)
        rows = mission_card_stats(run_manager, board, "sk1")["roles"]
        assert rows["qa"]["label"] == "QA"
        assert rows["qa"]["runs"] == 1
        assert rows["qa"]["model"] == "anthropic/sonnet"

    def test_invalid_roles_json_counts_as_no_roles(self, board, run_manager):
        _seed_board(board)
        board.set_mission_config("m1", {"roles_json": "{not json"}, None)
        self._qa_run(board, run_manager.store)
        rows = mission_card_stats(run_manager, board, "sk1")["roles"]
        assert rows["qa"]["runs"] == 1
        assert rows["qa"]["model"] == "anthropic/sonnet"


class _ConfigBoard:
    def __init__(self, row: dict[str, Any]) -> None:
        self.row = row

    def queue(self) -> list[Any]:
        return []

    def hermes_config(self) -> dict[str, Any]:
        return self.row


def test_max_attempts_legacy_column_and_engine_json_wins():
    assert _max_attempts(_ConfigBoard({"max_attempts_per_task": 2}), "m1") == 2.0
    row = {"max_attempts_per_task": 2, "engine_json": '{"max_attempts_per_task": 7}'}
    assert _max_attempts(_ConfigBoard(row), "m1") == 7.0
    assert _max_attempts(_ConfigBoard({}), "m1") is None


def test_max_attempts_invalid_engine_json_or_legacy_value_gives_none():
    assert _max_attempts(_ConfigBoard({"engine_json": '{"bogus": 1}'}), "m1") is None
    assert _max_attempts(_ConfigBoard({"max_attempts_per_task": "abc"}), "m1") is None


def _good_figures() -> dict[str, Any]:
    return {"attempts": 3, "hours": 1.5, "tokens": 10, "cache_ratio": 1.0, "cost": 2.0,
            "tok_s": 50.0, "thinking_share": 0.5}


def test_failed_figures_read_keeps_the_last_good_figures(
    run_manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ahawr_runner import board_stats

    board_stats._SUMMARY_CACHE.clear()
    board = InMemoryBoardStore()
    reads = iter([_good_figures(), dict(board_stats._NULL_FIGURES)])
    monkeypatch.setattr(board_stats, "_mission_figures", lambda *_: next(reads))
    first = board_stats.mission_figures(run_manager, board, "m1", force=True)
    second = board_stats.mission_figures(run_manager, board, "m1", force=True)
    assert first["hours"] == 1.5
    assert second["hours"] == 1.5


def test_failed_figures_read_is_retried_soon_not_after_the_ttl(
    run_manager: RunManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    from ahawr_runner import board_stats

    board_stats._SUMMARY_CACHE.clear()
    board = InMemoryBoardStore()
    calls = []

    def read(*_: Any) -> dict[str, Any]:
        calls.append(1)
        return dict(board_stats._NULL_FIGURES)

    monkeypatch.setattr(board_stats, "_mission_figures", read)
    board_stats.mission_figures(run_manager, board, "m2")
    stored_at, _ = board_stats._SUMMARY_CACHE["m2"]
    age_when_expired = board_stats.SUMMARY_TTL_LIVE - board_stats.RETRY_FAILED_SECONDS
    assert board_stats.RETRY_FAILED_SECONDS < board_stats.SUMMARY_TTL_FINISHED
    assert stored_at < time.monotonic() - age_when_expired + 1
    assert len(calls) == 1


def test_expired_task_list_is_answered_from_the_cache_and_recomputed_in_background(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from ahawr_runner import board_api

    store = InMemoryBoardStore()
    board_api._TASKLIST_CACHE.clear()
    stale = [{"id": "T001", "title": "old", "status": "accepted", "attempts": 1, "deps": []}]
    board_api._TASKLIST_CACHE["m3"] = (0.0, stale, store)  # monotonic time 0: long expired
    submitted = []
    monkeypatch.setattr(board_api._TASKLIST_POOL, "submit", lambda *a: submitted.append(a))
    monkeypatch.setattr(
        board_api, "_mission_task_list", lambda *_: pytest.fail("computed in the request")
    )
    assert board_api._cached_task_list(store, "m3") == stale
    assert len(submitted) == 1
    board_api._TASKLIST_REFRESHING.discard("m3")


def test_a_mission_that_never_started_is_idle_and_cached_long() -> None:
    from types import SimpleNamespace

    from ahawr_runner import board_stats

    def live(worker: str | None, index: float | None) -> SimpleNamespace:
        return SimpleNamespace(
            worker_run_id=worker, reviewer_run_id=None, architect_run_id=None, task_index=index
        )

    fresh, running, planned = live(None, None), live("run_1", 2), live(None, 0)
    assert board_stats.is_idle(fresh) is True
    assert board_stats.is_idle(running) is False
    assert board_stats.is_idle(planned) is False  # it has a task position: a run began
    assert board_stats.is_idle(None) is False  # no Live State row: the pending rule applies
    assert board_stats._summary_ttl("active", fresh) == board_stats.SUMMARY_TTL_IDLE
    assert board_stats._summary_ttl("active", running) == board_stats.SUMMARY_TTL_LIVE
    assert board_stats._summary_ttl("completed", running) == board_stats.SUMMARY_TTL_FINISHED
    idle, finished = board_stats.SUMMARY_TTL_IDLE, board_stats.SUMMARY_TTL_FINISHED
    assert board_stats.SUMMARY_TTL_LIVE < idle < finished


def test_a_mission_with_a_single_run_id_is_running_and_cached_short() -> None:
    from types import SimpleNamespace

    from ahawr_runner import board_stats

    def live(worker: str | None, reviewer: str | None, architect: str | None) -> SimpleNamespace:
        return SimpleNamespace(
            worker_run_id=worker,
            reviewer_run_id=reviewer,
            architect_run_id=architect,
            task_index=None,
        )

    worker_only, reviewer_only, architect_only = (
        live("run_1", None, None),
        live(None, "rev_2", None),
        live(None, None, "arch_3"),
    )
    for row in (worker_only, reviewer_only, architect_only):
        assert board_stats.is_idle(row) is False  # one stored run id: a run is in flight
        assert board_stats._summary_ttl("active", row) == board_stats.SUMMARY_TTL_LIVE
    assert board_stats.is_idle(None) is False  # no Live State row: the pending rule applies
    assert board_stats._summary_ttl("active", None) == board_stats.SUMMARY_TTL_LIVE


def test_a_mission_finished_quietly_keeps_the_finished_ttl_not_the_idle_one() -> None:
    """The status rule runs before the idle rule: a completed mission whose Live
    State row holds no run ids still gets the 6 h window, not the 5 min idle one."""
    from types import SimpleNamespace

    from ahawr_runner import board_stats

    quiet_row = SimpleNamespace(
        worker_run_id=None, reviewer_run_id=None, architect_run_id=None, task_index=None
    )
    ran_row = SimpleNamespace(
        worker_run_id="run_1", reviewer_run_id="rev_1", architect_run_id=None, task_index=4
    )
    assert board_stats.is_idle(quiet_row) is True
    assert board_stats.is_idle(ran_row) is False
    for status in ("completed", "failed"):
        assert board_stats._summary_ttl(status, quiet_row) == board_stats.SUMMARY_TTL_FINISHED
        assert board_stats._summary_ttl(status, ran_row) == board_stats.SUMMARY_TTL_FINISHED
    assert board_stats._summary_ttl("completed", quiet_row) > board_stats.SUMMARY_TTL_IDLE


def test_a_mission_stopped_before_starting_is_idle_and_cached_idle_long() -> None:
    """Statuses outside the finished set fall through to the idle rule: an idle row
    caches 5 min, a row that still carries a run id caches 15 s."""
    from types import SimpleNamespace

    from ahawr_runner import board_stats

    idle_row = SimpleNamespace(
        worker_run_id=None, reviewer_run_id=None, architect_run_id=None, task_index=None
    )
    started_row = SimpleNamespace(
        worker_run_id="run_9", reviewer_run_id=None, architect_run_id=None, task_index=None
    )
    assert board_stats.is_idle(idle_row) is True
    for status in ("queued", "stopped", None):
        assert board_stats._summary_ttl(status, idle_row) == board_stats.SUMMARY_TTL_IDLE
    assert board_stats.is_idle(started_row) is False
    assert board_stats._summary_ttl("stopped", started_row) == board_stats.SUMMARY_TTL_LIVE


def test_refreshing_figures_does_not_list_all_missions_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The figures take the mission id from the caller: a summary of N missions must not read
    the whole mission list N more times (0.1 s each on the live database)."""

    class Board:
        def list_missions(self) -> list[Any]:
            raise AssertionError("list_missions called")

        def get_live_state(self, state_key: str) -> None:
            return None

    seen: list[str | None] = []

    def fake_card(_m: Any, _b: Any, _k: str, mission_id: str | None = None) -> dict[str, Any]:
        seen.append(mission_id)
        raise RuntimeError("stop here")

    monkeypatch.setattr(board_stats, "mission_card_stats", fake_card)
    board_stats._SUMMARY_CACHE.pop("m-x", None)
    board_stats.mission_figures(object(), Board(), "ns-x", force=True, mission_id="m-x")  # type: ignore[arg-type]
    assert seen == ["m-x"]
    board_stats._SUMMARY_CACHE.pop("m-x", None)
