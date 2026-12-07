from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from ahawr_runner.engine_events import OTHER, PERMANENT, TRANSIENT
from ahawr_runner.hermes_events import (
    FALLBACK_KIND,
    classify_failure,
    continue_fields,
    live_entry,
    result_entries,
    usage_step,
)
from ahawr_runner.task_list_adapters import hermes_task_rows

TOOL_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "hermes_tool_events.json"
TASK_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "hermes_task_list.json"


def _payload(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "run_id": "run_1",
        "status": "completed",
        "output": "the answer",
        "poll_count": 3,
    }
    base.update(fields)
    return base


def test_completed_payload_maps_to_text_entry() -> None:
    assert result_entries(_payload(), "run_1", 3) == [{"kind": "text", "text": "the answer"}]


def test_transient_failure_maps_to_retry_entry() -> None:
    entries = result_entries(
        _payload(status="failed", route="transient_error", error="upstream error", retry_count=2),
        "run_1",
        3,
    )
    assert entries == [
        {
            "kind": "retry",
            "attempt": 2,
            "max_retries": None,
            "status": None,
            "error": "upstream error",
            "delay_ms": None,
        }
    ]
    assert classify_failure(_payload(status="failed", route="transient_error"), 200) == (
        TRANSIENT,
        "provider_error",
    )


def test_unmapped_payload_shape_gets_the_fallback_entry() -> None:
    entries = result_entries(_payload(status="weird", output=""), "run_1", 5)
    assert entries == [{"kind": FALLBACK_KIND, "text": "Hermes run run_1: poll 5"}]
    assert classify_failure(_payload(status="weird"), 200) == (OTHER, "unknown")


def test_auth_failure_and_timeout_and_cancelled_map_to_runner_classes() -> None:
    assert classify_failure(_payload(), 401) == (PERMANENT, "auth_error")
    assert classify_failure(_payload(), 403) == (PERMANENT, "auth_error")
    timeout = _payload(status="failed", route="timeout")
    assert classify_failure(timeout, 200) == (TRANSIENT, "timeout")
    assert classify_failure(_payload(status="cancelled", route="cancelled"), 200) == (
        OTHER,
        "cancelled",
    )
    assert classify_failure(_payload(status="completed"), 200) is None
    assert classify_failure(_payload(status="failed", route="failed"), 200) == (
        PERMANENT,
        "provider_error",
    )


def test_handoff_routes_are_not_failures_but_an_unmapped_route_is_unknown() -> None:
    assert classify_failure({"route": "restart_session"}, 200) is None
    assert classify_failure({"route": "start_new"}, 200) is None
    assert classify_failure({"route": "weird"}, 200) == (OTHER, "unknown")


def test_followup_start_sends_the_stored_session_only_on_resume() -> None:
    assert continue_fields("sess_1", "restart_session", "next prompt") == {
        "input": "next prompt",
        "session_id": "sess_1",
    }
    assert continue_fields("sess_1", "start_new", "next prompt") == {"input": "next prompt"}


def test_usage_step_carries_the_gateway_token_totals() -> None:
    step = usage_step({"input_tokens": 12, "output_tokens": 3}, "m")
    assert step is not None
    assert (step["kind"], step["model"], step["input_tokens"], step["output_tokens"]) == (
        "step", "m", 12, 3,
    )
    assert usage_step({}, "m") is None


def test_usage_step_speed_comes_from_the_time_outside_tools() -> None:
    step = usage_step({"input_tokens": 10, "output_tokens": 100}, "m", 4000)
    assert step is not None
    assert (step["generation_ms"], step["tokens_per_s"]) == (4000, 25.0)


def test_live_entry_pairs_a_tool_call_with_its_result() -> None:
    call = live_entry({"event": "tool.started", "tool": "bash", "preview": "ls"}, 2)
    done = live_entry({"event": "tool.completed", "tool": "bash", "error": True}, 2)
    assert call is not None and done is not None
    assert (call["kind"], call["name"], call["id"]) == ("tool_use", "bash", "hermes-2")
    assert (done["kind"], done["id"], done["is_error"]) == ("tool_result", "hermes-2", True)
    assert live_entry({"event": "message.delta"}, 2) is None
    assert "input" not in call  # the preview is display text, never an argument record


def _tool_entries(stream_key: str) -> list[dict[str, Any]]:
    """The entries live_entry makes of one fixture stream, counting tool calls as runs.py does."""
    payload = json.loads(TOOL_FIXTURE.read_text(encoding="utf-8"))
    entries: list[dict[str, Any]] = []
    tool_count = 0
    for event in payload[stream_key]:
        if event.get("event") == "tool.started":
            tool_count += 1
        entry = live_entry(event, tool_count)
        if entry:
            entries.append(entry)
    return entries


def test_live_entry_keeps_structured_arguments_when_the_event_carries_them() -> None:
    entries = _tool_entries("structured_events")
    assert [entry["id"] for entry in entries] == ["hermes-1", "hermes-2", "hermes-3", "hermes-3"]
    # each alias of _HERMES_TOOL_ARGS_KEYS is read: arguments, args, input
    assert [entry.get("input") for entry in entries[:3]] == [
        {"taskId": "S1", "status": "in_progress", "assignee": "worker-1"},
        {"command": "ls -1"},
        {"title": "close the panel task", "status": "pending"},
    ]
    assert entries[0]["preview"] == "TaskUpdate S1 in_progress"
    assert "preview" not in entries[2]  # the event carried no preview at all
    assert "input" not in entries[3]  # tool.completed has no arguments


def test_live_entry_of_a_preview_only_event_persists_no_input() -> None:
    entries = _tool_entries("preview_only_events")
    assert [entry["kind"] for entry in entries] == ["tool_use", "tool_use", "tool_result"]
    for entry in entries:
        assert "input" not in entry, entry
    assert entries[0]["preview"] == '{"title": "text echoed in the shell", "status": "pending"}'


def test_structured_tool_arguments_reach_the_task_panel() -> None:
    result = hermes_task_rows(
        _tool_entries("structured_events"), run_id="run_fx29", provider="hermes-gateway"
    )
    assert result.state == "supported"
    assert {row.raw_status for row in result.rows} == {"in_progress", "pending"}
    assert all(row.engine == "hermes" and row.source_kind == "event" for row in result.rows)


def test_preview_only_tool_events_yield_no_task_rows() -> None:
    result = hermes_task_rows(
        _tool_entries("preview_only_events"), run_id="run_fx30", provider="hermes-gateway"
    )
    assert result.state == "unsupported"
    assert result.rows == []


def _live_entries(stream_key: str) -> list[dict[str, Any]]:
    """The entries live_entry makes of one fixture stream, in run-log order, with the seq and t
    that ``events.add`` stamps, counting tool calls as runs.py does."""
    payload = json.loads(TASK_FIXTURE.read_text(encoding="utf-8"))
    entries: list[dict[str, Any]] = []
    tool_count = 0
    for index, event in enumerate(payload[stream_key], start=1):
        if event.get("event") == "tool.started":
            tool_count += 1
        entry = live_entry(event, tool_count)
        if entry:
            entries.append({"seq": index, "t": 1792314100.0 + index, **entry})
    return entries


def test_live_task_events_emit_entries_keyed_on_the_provider_task_id() -> None:
    """The gateway task events reach the run log as entities that each carry the provider task
    id, so the panel has something to fold (docs/task-list-panel.md section 3); the id-less
    record and the truncated payload emit no entry at all."""
    entries = _live_entries("live_task_events")
    assert [entry["kind"] for entry in entries] == [
        "tool_use", "tool_result", "notice", "notice", "notice",
    ]
    assert entries[1]["text"] == "command timed out after 30000 ms"
    assert entries[1]["is_error"] is True
    for entry in entries[2:]:
        assert entry["tasks"], entry
        assert all(record.get("task_id") for record in entry["tasks"])
        assert entry["event"] in {"task.created", "task.updated", "task.cancelled"}


def test_created_and_updated_task_fold_into_one_row_that_keeps_the_title() -> None:
    result = hermes_task_rows(
        _live_entries("live_task_events"), run_id="run_fx31", provider="hermes-gateway"
    )
    assert result.state == "supported"
    assert {row.task_id for row in result.rows} == {"L1", "L2"}
    created = next(row for row in result.rows if row.task_id == "L1")
    assert created.title == "normalize the adapter fold"
    assert (created.raw_status, created.status) == ("in_progress", "in_progress")
    assert created.owner == "worker-1"
    assert created.dependencies == ["L2"]
    assert created.source_reference == "4"  # seq of the event that last touched the task
    cancelled = next(row for row in result.rows if row.task_id == "L2")
    assert cancelled.status == "cancelled"


def test_task_event_with_no_provider_id_emits_no_entry(caplog: Any) -> None:
    with caplog.at_level(logging.DEBUG, logger="ahawr_runner.hermes_events"):
        assert live_entry({"event": "task", "task": {"title": "no provider id"}}, 1) is None
    assert any("no provider task id" in record.message for record in caplog.records)


def test_truncated_task_event_is_dropped_so_the_known_row_keeps_its_fields(caplog: Any) -> None:
    """A task list that starts like JSON but does not parse is dropped whole: the row the run
    already has keeps its title, status and owner (docs/task-list-panel.md section 5)."""
    entries = _live_entries("live_task_events")[:3]
    with caplog.at_level(logging.WARNING, logger="ahawr_runner.hermes_events"):
        truncated = live_entry(
            {"event": "task.list", "tasks": '{"task_id": "L3", "status": "complet'}, 1
        )
    assert truncated is None
    assert any("unreadable task payload" in record.message for record in caplog.records)
    result = hermes_task_rows(entries, run_id="run_fx32", provider="hermes-gateway")
    assert len(result.rows) == 1
    row = result.rows[0]
    assert (row.task_id, row.title, row.status, row.owner) == (
        "L1", "normalize the adapter fold", "pending", "worker-1",
    )
