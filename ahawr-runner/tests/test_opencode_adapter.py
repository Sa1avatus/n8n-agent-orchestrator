"""OpenCode event schema pinned to the emitter of the installed pin 1.19.6
(docs/opencode-engine.md, "Event mapping").

The json format of that pin writes exactly six event types - the dispatch of the binary calls
the emitter with `tool_use`, `text`, `reasoning`, `step_start`, `step_finish` and `error` - and
none of them carries a task record, so the task panel answers the unsupported state instead of
rows. These tests replay the emitter's own line shape,
`{"type": <type>, "timestamp": <ms>, "sessionID": <id>, ...}`, rather than a made-up record:
the tool part maps to its call and its result, the two step types the emitter writes are
unmapped and skipped with a logged reason, the mapper's table names no task, todo or plan type,
and `opencode_task_rows` answers unsupported for the pinned stream, the staged stand-in fixture
and the task-shaped traps of tests/fixtures/opencode_task_list.json alike.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner import opencode_events, task_list_adapters
from ahawr_runner.opencode_events import map_event
from ahawr_runner.task_list_adapters import TaskSourceResult, opencode_task_rows
from tests.test_opencode_events import _events_of, _fixture_lines

FIXTURES = Path(__file__).parent / "fixtures"
DOCS = Path(__file__).resolve().parents[1] / "docs"
#: the stand-in stream of the fake CLI (tests/fixtures/opencode/run_json.jsonl), the path as
#: tests/test_opencode_events.py:_fixture_lines opens it (its FIXTURES is fixtures/opencode)
OPENCODE_RUN_FIXTURE = "run_json.jsonl"
OPENCODE_TASK_LIST_FIXTURE = "opencode_task_list.json"

#: the pin ahawr-runner/Dockerfile:20 builds in and the host answers with `opencode --version`
OPENCODE_PIN = "1.19.6"
#: the six types the dispatch of the pinned binary passes to the json emitter
#: (docs/opencode-engine.md, "Event mapping", quoting the emitter and each dispatch line)
PINNED_EMITTER_TYPES = (
    "tool_use",
    "text",
    "reasoning",
    "step_start",
    "step_finish",
    "error",
)
#: the two types the pinned emitter writes and the mapper's table names neither: the step parts
#: carry tokens and cost, no runner kind exists for them (opencode_events.py:30-48)
UNMAPPED_EMITTER_TYPES = ("step_start", "step_finish")
#: the nested part types the mapper reads out of a pinned line: the tool part of a tool_use event
#: carries type "tool", which the table maps to the tool call
PINNED_PART_TYPES = ("tool",)
#: the rows of RUNNER_KIND_BY_TYPE that name no line this pin writes, kept for other builds and
#: for the stand-in stream tests/fixtures/opencode/run_json.jsonl (opencode_events.py docstring)
ALIAS_ONLY_TYPES = (
    "message",
    "assistant",
    "thinking",
    "tool_call",
    "tool_result",
    "tool_output",
    "usage",
    "tokens",
    "token_usage",
    "warning",
    "result",
    "finish",
)
#: the words of a task record no OpenCode fixture confirms, so no mapper row and no gate may
#: name them (docs/task-list-panel.md section 5: an unverified source is unsupported, not parsed)
TASK_RECORD_WORDS = ("task", "todo", "plan", "subtask", "checklist")
#: the tool part of a tool_use event, as the pinned dispatch nests it under `part`
TOOL_PART = {
    "type": "tool",
    "messageID": "msg_oc_1",
    "callID": "call_oc_1",
    "tool": "read",
}
#: the todo tool call of the staged fixture: its state.status is a tool state, and its entry
#: raw_status is prose, so neither reaches a row (tests/fixtures/opencode_task_list.json)
TODO_TOOL_STATE = {
    "status": "completed",
    "input": {"todos": [{"title": "step one", "raw_status": "done"}]},
}
STEP_START_PART = {"type": "step-start"}
STEP_FINISH_PART = {"type": "step-finish", "tokens": {"input": 120, "output": 40}, "cost": 0.12}
COMPLETED_TOOL_STATE = {
    "status": "completed",
    "input": {"path": "board_queue.py"},
    "output": "queue order by board.queue",
}
ERROR_TOOL_STATE = {
    "status": "error",
    "input": {"command": "ls missing"},
    "error": "no such directory",
}


def _emitter_line(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    """One line the emitter of the pinned pin writes: type, timestamp, sessionID and payload."""
    return {"type": event_type, "timestamp": 1_766_000_000_000, "sessionID": "ses_oc_fx", **payload}


def _tool_part(
    state: dict[str, Any],
    *,
    tool: str = "read",
    call_id: str = "call_oc_1",
) -> dict[str, Any]:
    """One tool part of the pinned emitter, with its call id, tool name and state."""
    return {
        "type": "tool",
        "messageID": "msg_oc_1",
        "callID": call_id,
        "tool": tool,
        "state": state,
    }


def _pinned_stream() -> list[dict[str, Any]]:
    """A run of the pinned emitter: the answer, the reasoning, two tool calls, the two step
    events of one request, the error line and the reasoning of the todo tool call."""
    return [
        _emitter_line("text", {"part": {"type": "text", "text": "hello opencode"}}),
        _emitter_line("reasoning", {"part": {"type": "reasoning", "text": "reading the queue"}}),
        _emitter_line("tool_use", {"part": _tool_part(COMPLETED_TOOL_STATE)}),
        _emitter_line(
            "tool_use",
            {"part": _tool_part(ERROR_TOOL_STATE, tool="bash", call_id="call_oc_2")},
        ),
        _emitter_line("step_start", {"part": STEP_START_PART}),
        _emitter_line("step_finish", {"part": STEP_FINISH_PART}),
        _emitter_line("error", {"error": {"name": "UnknownError", "message": "stream ends early"}}),
    ]


def test_mapper_read_matches_the_pinned_emitter_vocabulary() -> None:
    """Every type the pinned emitter writes is read by the mapper or named as unmapped, and every
    row of the table belongs to one of those groups or to an alias row: the mapping covers the
    schema of the pin and names no type beyond it (docs/opencode-engine.md, "Event mapping")."""
    mapped_types = set(opencode_events.RUNNER_KIND_BY_TYPE)
    read_types = (set(PINNED_EMITTER_TYPES) - set(UNMAPPED_EMITTER_TYPES)) | set(PINNED_PART_TYPES)
    assert mapped_types == read_types | set(ALIAS_ONLY_TYPES)
    for event_type in UNMAPPED_EMITTER_TYPES:
        assert event_type not in mapped_types, event_type
    # the emitter nests the step part with the hyphenated type the dispatch line shows
    assert "step-start" not in mapped_types
    assert "step-finish" not in mapped_types


def test_pinned_tool_use_part_maps_its_call_and_its_result() -> None:
    """A tool_use line of the pinned emitter carries its part with callID, tool and state: the
    mapper reads the call and, when the state has reached its end, the result of that same call;
    an errored state is flagged, a running one gets no result (opencode_events.py:_tool_entries)."""
    completed = map_event(_emitter_line("tool_use", {"part": _tool_part(COMPLETED_TOOL_STATE)}))
    assert completed[0] == {
        "kind": "tool_use",
        "id": "call_oc_1",
        "name": "read",
        "input": {"path": "board_queue.py"},
    }
    assert completed[1] == {
        "kind": "tool_result",
        "id": "call_oc_1",
        "is_error": False,
        "text": "queue order by board.queue",
    }
    errored_part = _tool_part(ERROR_TOOL_STATE, tool="bash", call_id="call_oc_2")
    errored = map_event(_emitter_line("tool_use", {"part": errored_part}))
    assert errored[1]["id"] == "call_oc_2"
    assert errored[1]["is_error"] is True
    assert errored[1]["text"] == "no such directory"
    running_state = {"status": "running", "input": {"command": "ls"}}
    running_part = _tool_part(running_state, call_id="call_oc_3")
    running = map_event(_emitter_line("tool_use", {"part": running_part}))
    assert len(running) == 1


def test_pinned_answer_reasoning_and_error_lines_map_to_text_thinking_and_notice() -> None:
    """The pinned text, reasoning and error lines map to the answer text, the thinking entry and
    the notice: the payload the dispatch passes as `{"error": ...}` is read through the mapper's
    error keys, never a field the pin never writes (opencode_events.py:ERROR_KEYS)."""
    assert map_event(_emitter_line("text", {"part": {"type": "text", "text": "hello"}})) == [
        {"kind": "text", "text": "hello"}
    ]
    assert map_event(
        _emitter_line("reasoning", {"part": {"type": "reasoning", "text": "thinking"}})
    ) == [{"kind": "thinking", "text": "thinking"}]
    notice = map_event(_emitter_line("error", {"error": {"message": "stream ends early"}}))
    assert len(notice) == 1
    assert notice[0]["kind"] == "notice"
    assert "stream ends early" in notice[0]["text"]


def test_pinned_step_events_are_unmapped_and_skipped_with_a_logged_reason(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The emitter writes step_start and step_finish and the table names neither: each is skipped
    with its type logged, not raised and not turned into a generic entry, even though the
    step-finish part carries tokens and cost (docs/opencode-engine.md, "Event mapping")."""
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="ahawr_runner.opencode_events"):
        assert map_event(_emitter_line("step_start", {"part": STEP_START_PART})) == []
        assert map_event(_emitter_line("step_finish", {"part": STEP_FINISH_PART})) == []
    messages = [record.message for record in caplog.records]
    assert any("step-start" in message and "not mapped" in message for message in messages)
    assert any("step-finish" in message and "not mapped" in message for message in messages)
    assert not any("tokens" in message for message in messages)


def test_mapper_table_and_the_task_gate_name_no_unconfirmed_task_record_type() -> None:
    """No mapper row and no task gate names a task, todo, plan or subtask type: the OpenCode task
    source is not confirmed, so the gate is empty and the mapper reads no record field a fixture
    shows (docs/task-list-panel.md section 5, docs/opencode-engine.md, "Task records")."""
    assert task_list_adapters._OPENCODE_TASK_EVENT_TYPES == ()
    for event_type, runner_kind in opencode_events.RUNNER_KIND_BY_TYPE.items():
        for word in TASK_RECORD_WORDS:
            assert word not in event_type, event_type
            assert word not in runner_kind, runner_kind
    read_keys = (
        opencode_events.CONTENT_KEYS
        + opencode_events.INPUT_KEYS
        + opencode_events.OUTPUT_KEYS
    )
    for key in read_keys:
        for word in TASK_RECORD_WORDS:
            assert word not in key, key


def test_task_rows_answer_unsupported_for_the_pinned_emitter_stream(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The pinned emitter stream, including a todo tool call whose state carries a todos list with
    a raw_status, answers the unsupported state with no rows: the tool call still maps to entries
    for the run log, its tool state is never read as a task status, and every event is skipped
    with its type logged (task_list_adapters.opencode_task_rows, docs/task-list-panel.md:5)."""
    caplog.clear()
    stream = _pinned_stream()
    todo_call = _tool_part(TODO_TOOL_STATE, tool="todo", call_id="call_oc_todo")
    stream.append(_emitter_line("tool_use", {"part": todo_call}))
    with caplog.at_level(logging.DEBUG, logger="ahawr_runner.task_list_adapters"):
        result = opencode_task_rows(
            stream, run_id="run_oc_pinned", provider="opencode", engine="opencode"
        )
    assert isinstance(result, TaskSourceResult)
    assert result.state == "unsupported"
    assert result.rows == []
    messages = [record.message for record in caplog.records]
    for event in stream:
        reason = f"of type {event['type']!r} pins no task record"
        assert any(reason in message for message in messages), event["type"]
    assert not any("step one" in message or "raw_status" in message for message in messages)
    mapped_kinds = {entry["kind"] for event in stream for entry in map_event(event)}
    assert {"tool_use", "tool_result"} <= mapped_kinds


def test_staged_run_and_task_list_fixtures_pin_no_task_record() -> None:
    """The staged stand-in stream and the task-list fixture, traps included, pin no OpenCode task
    record: both answer unsupported with no rows, and the fixture records task_format_confirmed as
    false, so the restriction rests on the streams the repository holds, not on a guessed shape."""
    lines = _fixture_lines(OPENCODE_RUN_FIXTURE)
    fixture_events = [event for event in _events_of(lines) if isinstance(event, dict)]
    fixture_types = {str(event.get("type")) for event in fixture_events}
    assert fixture_types <= set(opencode_events.RUNNER_KIND_BY_TYPE)
    for event_type in fixture_types:
        for word in TASK_RECORD_WORDS:
            assert word not in event_type, event_type
    staged = opencode_task_rows(fixture_events, run_id="run_oc_staged", engine="opencode")
    assert staged.state == "unsupported"
    assert staged.rows == []

    payload = json.loads((FIXTURES / OPENCODE_TASK_LIST_FIXTURE).read_text(encoding="utf-8"))
    provenance = payload["engine_provenance"]
    assert payload["expected_state"] == "unsupported"
    assert provenance["task_format_confirmed"] is False
    assert provenance["engine"] == "opencode"
    trap_streams = (payload["events"], payload["events"] + payload["malformed_record_events"])
    for events in trap_streams:
        panel = opencode_task_rows(
            events,
            run_id=provenance["run_id"],
            provider=provenance["provider_template"],
            engine=provenance["engine"],
        )
        assert panel.state == "unsupported"
        assert panel.rows == []


def test_docs_state_the_opencode_task_limitation_the_code_pins() -> None:
    """The two docs state the restriction the code answers: the engine doc carries the pinned
    emitter vocabulary and the "no task record" line, and the panel doc names the empty gate for
    the cli engine, so the code and the docs of the limitation do not drift."""
    engine_doc = (DOCS / "opencode-engine.md").read_text(encoding="utf-8")
    panel_doc = (DOCS / "task-list-panel.md").read_text(encoding="utf-8")
    for event_type in PINNED_EMITTER_TYPES:
        assert event_type in engine_doc, event_type
    assert "Task records: this pin ships none" in engine_doc
    opencode_row = next(
        line for line in panel_doc.splitlines() if "cli (opencode)" in line
    )
    assert "_OPENCODE_TASK_EVENT_TYPES" in opencode_row
    assert "unsupported" in opencode_row


def test_opencode_pin_is_the_one_the_dockerfile_builds_in() -> None:
    """The pin the event vocabulary is read from is the pin the image builds: the docs name it and
    the Dockerfile declares it, so the mapping is pinned to the CLI on the host, not to a guess."""
    dockerfile = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text(encoding="utf-8")
    engine_doc = (DOCS / "opencode-engine.md").read_text(encoding="utf-8")
    assert f'ARG OPENCODE_VERSION="{OPENCODE_PIN}"' in dockerfile
    assert OPENCODE_PIN in engine_doc
