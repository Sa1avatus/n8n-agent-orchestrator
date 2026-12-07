"""Fixture coverage for the Codex task-list panel decision (docs/task-list-panel.md
sections 1 and 5): the structured todo_list/plan fields the Codex stream wraps in
item.started, item.updated and item.completed events normalize to no run-log entries in
codex_events.py, the adapter codex_task_rows answers the explicit TaskSourceResult state
unsupported rather than a row read from those fields, and the captured Codex run fixtures
hold no structured plan field at all. Keys are made up."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner.codex_events import CodexEventMapper
from ahawr_runner.task_list_adapters import TaskSourceResult, codex_task_rows

FIXTURES = Path(__file__).parent / "fixtures"
CODEX_TASK_LIST_FIXTURE = FIXTURES / "codex_task_list.json"
#: the plan item types the Codex stream uses to carry structured task fields
CODEX_PLAN_ITEM_TYPES = ("todo_list", "plan")
#: the Codex event types that wrap an item (docs/codex-executor.md:90)
CODEX_ITEM_EVENT_TYPES = ("item.started", "item.updated", "item.completed")
#: the five captured Codex run fixtures tests/fixtures/codex/ holds
CODEX_RUN_FIXTURE_NAMES = (
    "success.jsonl",
    "resume.jsonl",
    "context_overflow.jsonl",
    "permanent_auth.jsonl",
    "transient_rate_limit.jsonl",
)
#: every entry title the staged fixture puts into a plan item: none of these strings may
#: ever reach a row, because no capture confirms the plan entry shape
CODEX_PLAN_ENTRY_TITLES = (
    "create the fixture rows",
    "fold the status update in",
    "close the panel task",
    "waiting on the reviewer",
    "retired plan step",
    "plan string instead of a list",
    "ship the fixture prose only",
)


def _fixture_streams() -> dict[str, list[dict[str, Any]]]:
    """The two event streams of tests/fixtures/codex_task_list.json, keyed by stream name."""
    payload = json.loads(CODEX_TASK_LIST_FIXTURE.read_text(encoding="utf-8"))
    return {name: payload[name] for name in ("events", "unsupported_events")}


def _mapper_entries(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The run-log entries the Codex mapper normalizes one fixture stream into."""
    mapper = CodexEventMapper(clock=lambda: 0.0)
    entries: list[dict[str, Any]] = []
    for event in events:
        entries.extend(mapper.feed(json.dumps(event)))
    return entries


def test_codex_mapper_normalizes_plan_items_to_no_run_log_entries(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The staged fixture wraps structured todo_list payloads in item.started and
    item.completed events and a prose plan in item.completed: the mapper builds no entry
    from any plan item and names the plan type in the reason it logs, so the structured
    fields never reach the panel through the normalized entries (codex_events.py
    PLAN_ITEM_TYPES, docs/codex-executor.md:128)."""
    caplog.clear()
    events = _fixture_streams()["events"]
    shapes = {event["type"] for event in events if event.get("type") in CODEX_ITEM_EVENT_TYPES}
    assert shapes == set(CODEX_ITEM_EVENT_TYPES), "the fixture must cover every item shape"
    with caplog.at_level(logging.DEBUG, logger="ahawr_runner.codex_events"):
        entries = _mapper_entries(events)
    assert entries == []
    messages = [record.message for record in caplog.records]
    assert any("plan item type 'todo_list' has no run-log entry" in msg for msg in messages)
    assert any("plan item type 'plan' has no run-log entry" in msg for msg in messages)
    assert not any(title in " ".join(messages) for title in CODEX_PLAN_ENTRY_TITLES)
    # the normalized entries are what the panel adapter reads: they answer the explicit
    # unsupported result, not rows or prose (docs/task-list-panel.md section 5)
    panel_result = codex_task_rows(entries, run_id="run_fx01", provider="openai")
    assert isinstance(panel_result, TaskSourceResult)
    assert panel_result.state == "unsupported"
    assert panel_result.rows == []


def test_codex_adapter_answers_unsupported_for_plan_items_of_every_event_shape(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Every plan item of the fixture streams, at item.started, item.updated and
    item.completed, is skipped with its reason logged: the adapter answers the explicit
    TaskSourceResult state unsupported with no rows, never a row built from the structured
    entries and never a status parsed from plan prose (docs/task-list-panel.md sections 1
    and 5)."""
    caplog.clear()
    for stream_name, events in _fixture_streams().items():
        with caplog.at_level(logging.DEBUG, logger="ahawr_runner.task_list_adapters"):
            result = codex_task_rows(events, run_id=f"run_fx_{stream_name}", provider="openai")
        assert isinstance(result, TaskSourceResult), stream_name
        assert result.state == "unsupported", stream_name
        assert result.rows == [], stream_name
        for event in events:
            item = event.get("item")
            if isinstance(item, dict) and item.get("type") in CODEX_PLAN_ITEM_TYPES:
                reason = (
                    f"plan item '{item['id']}' of type '{item['type']}' "
                    "carries entries no fixture confirms"
                )
                assert any(reason in record.message for record in caplog.records), event["seq"]
        for record in caplog.records:
            assert not any(title in record.message for title in CODEX_PLAN_ENTRY_TITLES)


def test_captured_codex_run_fixtures_hold_no_structured_plan_fields() -> None:
    """None of the five captured Codex run fixtures carries a todo_list or plan item, so
    the raw streams hold no structured task fields at all and the adapter still answers
    the explicit unsupported result: the decision rests on the streams the repository
    holds, not on a guessed entry shape (task_list_adapters.py decision comment)."""
    for name in CODEX_RUN_FIXTURE_NAMES:
        lines = (FIXTURES / "codex" / name).read_text(encoding="utf-8").splitlines()
        events = [json.loads(line) for line in lines if line.strip().startswith("{")]
        plan_items = [
            event["item"]
            for event in events
            if isinstance(event.get("item"), dict)
            and event["item"].get("type") in CODEX_PLAN_ITEM_TYPES
        ]
        assert not plan_items, name
        result = codex_task_rows(events, run_id=f"run_raw_{name}", provider="openai")
        assert isinstance(result, TaskSourceResult), name
        assert result.state == "unsupported", name
        assert result.rows == [], name
