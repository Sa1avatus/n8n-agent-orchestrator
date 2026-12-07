"""Characterization of the queue selection logic of data-tables/ops/queue_board.py.

The module is loaded by file path (ops is not in git). The names under test are listed in
SELECTION_NAMES, and MODULE_LOADERS lists the modules to run against: T008B adds
ahawr_runner.queue_ctl.selection there to rerun the same cases. No database, no network:
read_board gets a fake opener that answers from in-memory dicts.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from ahawr_runner import board_dependencies

SELECTION_NAMES = ("next_mission", "read_board", "BoardUnavailable")
QUEUE_BOARD_PATH = Path(__file__).resolve().parents[2] / "data-tables" / "ops" / "queue_board.py"
RETRY_DELAY_SECONDS = 0.0


def _load_queue_board() -> ModuleType:
    if not QUEUE_BOARD_PATH.is_file():
        pytest.skip(f"{QUEUE_BOARD_PATH} is absent (data-tables/ops is not in git)")
    spec = importlib.util.spec_from_file_location("queue_board_under_test", QUEUE_BOARD_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE_LOADERS: dict[str, Callable[[], ModuleType]] = {
    "queue_board": _load_queue_board,
    "queue_ctl.selection": lambda: importlib.import_module("ahawr_runner.queue_ctl.selection"),
}


@pytest.fixture(params=list(MODULE_LOADERS))
def selection(request: pytest.FixtureRequest) -> ModuleType:
    module = MODULE_LOADERS[request.param]()
    for name in SELECTION_NAMES:
        assert hasattr(module, name), f"{request.param} lacks {name}"
    return module


def _entry(position: int, mission_id: str, **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "position": position,
        "mission_id": mission_id,
        "enabled": True,
        "retry_failed": False,
    }
    row.update(extra)
    return row


def _pick(
    selection: ModuleType,
    entries: list[dict[str, Any]],
    states: dict[str, str],
    retry_flags: set[str] | None = None,
    skipped: frozenset[str] = frozenset(),
    rule: Any | None = None,
) -> str | None:
    picked = selection.next_mission(entries, states, retry_flags or set(), skipped, rule)
    return None if picked is None else str(picked["mission_id"])


@pytest.mark.parametrize("rule", [None, board_dependencies], ids=["flag_off", "flag_on"])
class TestNextMission:
    def test_empty_queue_picks_nothing(self, selection: ModuleType, rule: Any) -> None:
        assert _pick(selection, [], {}, rule=rule) is None

    def test_first_queued_entry_by_position_not_list_order(
        self, selection: ModuleType, rule: Any
    ) -> None:
        entries = [_entry(2, "c"), _entry(0, "a"), _entry(1, "b")]
        states = {"a": "queued", "b": "queued", "c": "queued"}
        assert _pick(selection, entries, states, rule=rule) == "a"

    def test_active_mission_resumes_before_earlier_queued(
        self, selection: ModuleType, rule: Any
    ) -> None:
        entries = [_entry(0, "a"), _entry(1, "b")]
        assert _pick(selection, entries, {"a": "queued", "b": "active"}, rule=rule) == "b"

    def test_disabled_entry_is_skipped(self, selection: ModuleType, rule: Any) -> None:
        entries = [_entry(0, "a", enabled=False), _entry(1, "b")]
        assert _pick(selection, entries, {"a": "queued", "b": "queued"}, rule=rule) == "b"

    def test_disabled_active_entry_is_not_resumed(self, selection: ModuleType, rule: Any) -> None:
        entries = [_entry(0, "a", enabled=False), _entry(1, "b")]
        assert _pick(selection, entries, {"a": "active", "b": "queued"}, rule=rule) == "b"

    def test_completed_entry_is_skipped(self, selection: ModuleType, rule: Any) -> None:
        entries = [_entry(0, "a"), _entry(1, "b")]
        assert _pick(selection, entries, {"a": "completed", "b": "queued"}, rule=rule) == "b"

    def test_entry_without_live_state_is_skipped(self, selection: ModuleType, rule: Any) -> None:
        entries = [_entry(0, "ghost"), _entry(1, "b")]
        assert _pick(selection, entries, {"b": "queued"}, rule=rule) == "b"

    def test_skip_list_is_honoured(self, selection: ModuleType, rule: Any) -> None:
        entries = [_entry(0, "a"), _entry(1, "b")]
        states = {"a": "queued", "b": "queued"}
        assert _pick(selection, entries, states, skipped=frozenset({"a"}), rule=rule) == "b"

    def test_failed_entry_is_skipped_without_retry(self, selection: ModuleType, rule: Any) -> None:
        entries = [_entry(0, "a"), _entry(1, "b")]
        assert _pick(selection, entries, {"a": "failed", "b": "queued"}, rule=rule) == "b"

    def test_failed_entry_is_picked_with_retry_flag(self, selection: ModuleType, rule: Any) -> None:
        entries = [_entry(0, "a", retry_failed=True), _entry(1, "b")]
        states = {"a": "failed", "b": "queued"}
        assert _pick(selection, entries, states, retry_flags={"a"}, rule=rule) == "a"

    def test_nothing_due_picks_nothing(self, selection: ModuleType, rule: Any) -> None:
        entries = [_entry(0, "a"), _entry(1, "b", enabled=False), _entry(2, "c")]
        states = {"a": "completed", "b": "queued", "c": "failed"}
        assert _pick(selection, entries, states, rule=rule) is None


class TestDependencyRule:
    def test_blocked_and_waiting_cards_are_never_picked(self, selection: ModuleType) -> None:
        entries = [
            _entry(0, "blocked", depends_on=["broken"]),
            _entry(1, "waiting", depends_on=["pending"]),
            _entry(2, "free"),
        ]
        states = {
            "blocked": "queued",
            "waiting": "queued",
            "free": "queued",
            "broken": "failed",
            "pending": "queued",
        }
        assert _pick(selection, entries, states, rule=board_dependencies) == "free"

    def test_card_with_completed_dependency_is_due(self, selection: ModuleType) -> None:
        entries = [_entry(0, "child", depends_on=["parent"])]
        states = {"child": "queued", "parent": "completed"}
        assert _pick(selection, entries, states, rule=board_dependencies) == "child"

    def test_flag_off_ignores_depends_on(self, selection: ModuleType) -> None:
        entries = [_entry(0, "child", depends_on=["broken"])]
        states = {"child": "queued", "broken": "failed"}
        assert _pick(selection, entries, states, rule=None) == "child"


class _Response:
    def __init__(self, payload: Any) -> None:
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


def _fake_opener(routes: dict[str, Any], calls: list[str]) -> Callable[..., Any]:
    def opener(url: str, timeout: float = 0) -> _Response:
        calls.append(url)
        for suffix, payload in routes.items():
            if url.endswith(suffix):
                return _Response(payload)
        raise OSError(f"no fake route for {url}")

    return opener


class TestReadBoard:
    def test_reads_queue_and_states_from_the_fake_board(self, selection: ModuleType) -> None:
        routes = {
            "/api/board/queue": {"queue": [_entry(0, "a"), _entry(1, "b")], "version": "v1"},
            "/api/board/live-states": {
                "live_states": [{"state_key": "a", "status": "completed", "updated_at": "t"}]
            },
            "/api/board/missions": {"groups": {"queued": ["b"]}},
        }
        calls: list[str] = []
        entries, states = selection.read_board(
            base_url="http://fake",
            opener=_fake_opener(routes, calls),
            retry_delay_seconds=RETRY_DELAY_SECONDS,
        )
        assert [row["mission_id"] for row in entries] == ["a", "b"]
        assert states == {"a": "completed", "b": "queued"}
        assert all(url.startswith("http://fake") for url in calls)
        assert _pick(selection, entries, states) == "b"

    def test_active_state_that_never_ran_counts_as_queued(self, selection: ModuleType) -> None:
        routes = {
            "/api/board/queue": {"queue": [_entry(0, "a")], "version": "v1"},
            "/api/board/live-states": {"live_states": [{"state_key": "a", "status": "active"}]},
            "/api/board/missions": {"groups": {}},
        }
        _, states = selection.read_board(
            base_url="http://fake",
            opener=_fake_opener(routes, []),
            retry_delay_seconds=RETRY_DELAY_SECONDS,
        )
        assert states == {"a": "queued"}

    def test_unreachable_board_raises_unavailable_after_max_tries(
        self, selection: ModuleType
    ) -> None:
        calls: list[str] = []
        with pytest.raises(selection.BoardUnavailable):
            selection.read_board(
                base_url="http://fake",
                opener=_fake_opener({}, calls),
                max_tries=2,
                retry_delay_seconds=RETRY_DELAY_SECONDS,
            )
        assert len(calls) == 2
