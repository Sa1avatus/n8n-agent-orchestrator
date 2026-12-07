"""Characterization test of the Claude task-entity fold fed from a fixture
(ahawr_runner/task_list_adapters.py, docs/task-list-panel.md section 3).

The fixture in tests/fixtures/claude_task_entities_dedup.json stages the sequence the panel
duplicated: a TaskCreate whose payload carries no task id (so its row opens under the
tool-call id), the prose tool_result that confirms the provider task id, and a TaskUpdate of
the same task under a different tool-call id that carries a status and no title.  The counts
pinned here are the counts of the merged fold (task T021b): three records of one task answer
one row and twelve records of four tasks answer exactly four rows, because the row the create
call opened is re-keyed to the task id the result line confirms and the status-only update
folds into that same row.  A field the update never carries keeps the value the create record
gave it, and the raw provider word stays in ``raw_status`` untouched.

Both Claude entrypoints - the run log and the session transcript - fold their records through
the one shared identity key ``task_list._task_row_key`` inside ``reconcile_task_records``, so
the two paths of one event stream answer the same entity set (docs/task-list-panel.md
section 3).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner.task_list import TaskView
from ahawr_runner.task_list_adapters import claude_session_task_rows, claude_task_rows
from tests.test_task_list_adapters import _path_entities

#: The fixture is the only source of the sequence, so every test here reads the same data
FIXTURE_PATH = Path(__file__).parent / "fixtures" / "claude_task_entities_dedup.json"

#: The transcript entrypoint resolves a session id to a file name (claude_cli.transcript_path),
#: so the staged transcript of the shared-key test needs an id in that shape.
TRANSCRIPT_SESSION_ID = "00000000-0000-0000-0000-000000000000"


def _load_fixture() -> dict[str, Any]:
    """The staged fixture: run id, session id, provider and the event sequences."""
    text = FIXTURE_PATH.read_text(encoding="utf-8")
    fixture: dict[str, Any] = json.loads(text)
    return fixture


def _rows_for(fixture: dict[str, Any], sequence_name: str) -> list[TaskView]:
    """The panel rows of one staged sequence, scoped to the fixture's own run and session."""
    return claude_task_rows(
        fixture["sequences"][sequence_name],
        run_id=fixture["run_id"],
        session_id=fixture["session_id"],
        provider=fixture["provider"],
    )


#: The inline sequences staged by the tests below share one scope, so every fold stays
#: isolated under its own run and session ids (docs/task-list-panel.md section 3).
INLINE_RUN_ID = "run_t024_inline"
INLINE_SESSION_ID = "sess_t024_inline"
INLINE_PROVIDER = "anthropic"


def _tool_use_event(
    seq: int, call_id: str, tool_name: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """One assistant event carrying a task tool call, in the fixture's stream-json shape."""
    return {
        "seq": seq,
        "timestamp": f"2026-12-01T09:{seq:02d}:00.000Z",
        "type": "assistant",
        "message": {
            "content": [{"type": "tool_use", "id": call_id, "name": tool_name, "input": payload}]
        },
    }


def _tool_result_event(seq: int, call_id: str, content: str) -> dict[str, Any]:
    """One user event carrying the tool result of a task tool call, in the same shape."""
    return {
        "seq": seq,
        "timestamp": f"2026-12-01T09:{seq:02d}:00.000Z",
        "type": "user",
        "message": {
            "content": [{"type": "tool_result", "tool_use_id": call_id, "content": content}]
        },
    }


def _rows_from(events: list[dict[str, Any]]) -> list[TaskView]:
    """The panel rows of one inline staged stream, scoped to the inline tests' own run."""
    return claude_task_rows(
        events,
        run_id=INLINE_RUN_ID,
        session_id=INLINE_SESSION_ID,
        provider=INLINE_PROVIDER,
    )


def test_single_task_sequence_answers_one_row_for_three_records() -> None:
    """Three records of one task answer one row after the merge: the row the create call
    opened under its call id is re-keyed to the task id the result line confirms, so no row
    is left without a task id, and the title the create record gave survives the update."""
    fixture = _load_fixture()
    events = fixture["sequences"]["single_task"]
    assert len(events) == 3
    rows = _rows_for(fixture, "single_task")
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == "1"
    assert row.title == "pin the duplicated row count"
    assert row.status == "completed"
    assert row.raw_status == "completed"
    # the provenance of the row is the newest record that carried a field, its seq
    assert row.source_kind == "event"
    assert row.source_reference == "3"


def test_four_task_sequence_answers_exactly_four_entities() -> None:
    """The shape docs/task-list-panel.md section 3 describes: four tasks arrive as twelve
    records and answer four rows, one per confirmed task id, and no phantom row is left
    keyed on a create call that never got a task id."""
    fixture = _load_fixture()
    events = fixture["sequences"]["four_tasks"]
    assert len(events) == 12
    rows = _rows_for(fixture, "four_tasks")
    assert len(rows) == 4
    assert sorted(row.task_id or "" for row in rows) == ["1", "2", "3", "4"]
    assert all(row.task_id is not None for row in rows)
    assert sorted(row.title for row in rows) == [
        "add the adapter regression test",
        "examine runs.py for the dispatch branch",
        "pin the panel row count",
        "run the panel counters",
    ]
    assert [row.status for row in rows] == ["completed"] * 4
    assert [row.raw_status for row in rows] == ["completed"] * 4


def test_a_sparse_update_does_not_erase_the_fields_the_create_record_carried() -> None:
    """The update of a task carries only a status: the title, the provider word and the
    provenance the row already knew stay in place, and the newest record that carried a
    field is the one that wins (docs/task-list-panel.md section 3)."""
    fixture = _load_fixture()
    rows = _rows_for(fixture, "four_tasks")
    first = next(row for row in rows if row.task_id == "1")
    # the TaskUpdate of task 1 carried no title, and the fold did not drop the subject
    assert first.title == "examine runs.py for the dispatch branch"
    assert first.status == "completed"
    assert first.raw_status == "completed"
    assert first.source_reference == "3"  # the update, seq 3, is the newest record seen


def test_replaying_the_same_sequence_answers_the_same_entities() -> None:
    """Re-reading the same fixture adds no row and changes no field: the four entities of the
    first read are the four entities of the second, so one read of one stream is idempotent."""
    fixture = _load_fixture()
    first = _rows_for(fixture, "four_tasks")
    second = _rows_for(fixture, "four_tasks")
    assert len(first) == len(second) == 4
    assert _path_entities(first) == _path_entities(second)


def test_the_same_task_id_in_another_run_or_session_is_a_separate_entity() -> None:
    """The row identity carries the run id and the session id, so the task ids of the fixture
    never fold into the rows of another run or another session (docs section 3)."""
    fixture = _load_fixture()
    events = fixture["sequences"]["four_tasks"]
    own_rows = _rows_for(fixture, "four_tasks")
    other_run_rows = claude_task_rows(
        events,
        run_id="run_other_scope",
        session_id=fixture["session_id"],
        provider=fixture["provider"],
    )
    other_session_rows = claude_task_rows(
        events,
        run_id=fixture["run_id"],
        session_id="sess_other_scope",
        provider=fixture["provider"],
    )
    assert len(own_rows) == len(other_run_rows) == len(other_session_rows) == 4
    assert {row.run_id for row in own_rows} == {fixture["run_id"]}
    assert {row.run_id for row in other_run_rows} == {"run_other_scope"}
    assert _path_entities(own_rows) == _path_entities(other_run_rows)


def test_run_log_and_transcript_entrypoints_answer_the_same_entities(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The two Claude entrypoints of one event sequence answer the same entities: both build
    their records with the same provenance stamping and hand them to the shared
    ``reconcile_task_records`` fold, whose key is ``task_list._task_row_key``, so only the
    provenance each source stamps differs (docs/task-list-panel.md section 3)."""
    fixture = _load_fixture()
    events = fixture["sequences"]["four_tasks"]
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{TRANSCRIPT_SESSION_ID}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("".join(f"{json.dumps(event)}\n" for event in events))

    run_rows = claude_task_rows(
        events,
        run_id=fixture["run_id"],
        session_id=TRANSCRIPT_SESSION_ID,
        provider=fixture["provider"],
    )
    transcript_rows = claude_session_task_rows(
        TRANSCRIPT_SESSION_ID,
        provider=fixture["provider"],
        run_id=fixture["run_id"],
    )
    assert len(run_rows) == len(transcript_rows) == 4
    assert sorted(row.task_id or "" for row in run_rows) == ["1", "2", "3", "4"]
    assert sorted(row.task_id or "" for row in transcript_rows) == ["1", "2", "3", "4"]
    assert _path_entities(run_rows) == _path_entities(transcript_rows)
    assert {row.source_kind for row in run_rows} == {"event"}
    assert {row.source_kind for row in transcript_rows} == {"artifact"}
    assert all(row.engine == "claude" for row in run_rows + transcript_rows)


def test_several_updates_after_one_create_answer_one_row_with_the_latest_status() -> None:
    """Create followed by three TaskUpdate records of the same task id answers exactly one
    row: the newest seq wins the status, and the title the create record carried survives
    every status-only update (docs/task-list-panel.md section 3)."""
    events = [
        _tool_use_event(1, "create_07", "TaskCreate", {"subject": "pin the fold"}),
        _tool_result_event(2, "create_07", "Task #7 created successfully: pin the fold"),
        _tool_use_event(3, "update_a", "TaskUpdate", {"taskId": "7", "raw_status": "in_progress"}),
        _tool_use_event(4, "update_b", "TaskUpdate", {"taskId": "7", "raw_status": "blocked"}),
        _tool_use_event(5, "update_c", "TaskUpdate", {"taskId": "7", "status": "completed"}),
    ]
    rows = _rows_from(events)
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == "7"
    assert row.status == "completed"
    assert row.raw_status == "completed"
    assert row.title == "pin the fold"
    assert row.source_reference == "5"  # the newest update carried the winning status


def test_cancelled_and_blocked_updates_answer_the_canonical_status() -> None:
    """A task updated to blocked and a task updated to the US spelling canceled answer two
    rows with the canonical status; the provider's own word stays in raw_status
    (docs/task-list-panel.md section 2)."""
    events = [
        _tool_use_event(1, "create_08", "TaskCreate", {"subject": "hold the panel steady"}),
        _tool_result_event(2, "create_08", "Task #8 created successfully: hold the panel steady"),
        _tool_use_event(3, "update_08", "TaskUpdate", {"taskId": "8", "status": "blocked"}),
        _tool_use_event(4, "create_09", "TaskCreate", {"subject": "stop the run"}),
        _tool_result_event(5, "create_09", "Task #9 created successfully: stop the run"),
        _tool_use_event(6, "update_09", "TaskUpdate", {"taskId": "9", "raw_status": "canceled"}),
    ]
    rows = _rows_from(events)
    assert len(rows) == 2
    assert {row.status for row in rows} == {"blocked", "cancelled"}
    blocked = next(row for row in rows if row.status == "blocked")
    cancelled = next(row for row in rows if row.status == "cancelled")
    assert blocked.raw_status == "blocked"
    assert cancelled.raw_status == "canceled"  # the US spelling maps to canonical cancelled


def test_a_truncated_json_task_payload_raises_and_prose_answers_no_rows() -> None:
    """A tool result whose payload starts like JSON but does not parse is a truncated
    artifact, not prose: the fold raises so the panel answers the error and never a silently
    empty list (docs/task-list-panel.md sections 1 and 5).  A prose result confirms nothing,
    so the row the create call opened keeps the call id and an unknown status."""
    truncated = [
        _tool_use_event(1, "list_01", "TaskList", {}),
        _tool_result_event(2, "list_01", '{"tasks": [{"task_id": "10", "status": "completed'),
    ]
    with pytest.raises(ValueError, match="truncated task-list payload"):
        _rows_from(truncated)

    prose = [
        _tool_use_event(3, "create_a", "TaskCreate", {"subject": "a task answered in prose"}),
        _tool_result_event(4, "create_a", "Task completed, see the run output"),
    ]
    rows = _rows_from(prose)
    assert len(rows) == 1  # prose never becomes a record: no task id, no status
    row = rows[0]
    assert row.task_id is None
    assert row.status == "unknown"
    assert row.raw_status == ""
    assert row.title == "a task answered in prose"


def test_a_malformed_transcript_line_is_an_error_not_a_skipped_row(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The transcript entrypoint raises on a malformed line instead of skipping it, so the
    panel answers the error rather than an empty list (docs/task-list-panel.md section 5)."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{TRANSCRIPT_SESSION_ID}.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text('{"type": "assistant", "message": {"content": [\n')
    with pytest.raises(ValueError, match="not valid JSON"):
        claude_session_task_rows(
            TRANSCRIPT_SESSION_ID,
            provider=INLINE_PROVIDER,
            run_id=INLINE_RUN_ID,
        )


def test_a_record_with_no_task_id_and_no_title_stays_open_on_the_call_id() -> None:
    """A create payload that carries a status but no subject and no task id opens its row
    under the call id: one row keyed on the call, an empty title, the provider word as the
    status; an update whose payload is empty is no record at all and adds no row
    (docs/task-list-panel.md section 3)."""
    events = [
        _tool_use_event(1, "create_a", "TaskCreate", {"raw_status": "pending"}),
        _tool_result_event(2, "create_a", "created with no subject line"),
        _tool_use_event(3, "update_a", "TaskUpdate", {}),
    ]
    rows = _rows_from(events)
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id is None  # no provider id confirmed the task, so the call keys it
    assert row.title == ""
    assert row.status == "pending"
    assert row.raw_status == "pending"
    assert row.source_reference == "1"


def test_duplicate_deliveries_of_one_stream_answer_the_same_entities() -> None:
    """Every staged record keeps its event id, so reading the fixture's events twice through
    one stream answers the same four entities with the same statuses and adds no row
    (docs/task-list-panel.md section 3)."""
    fixture = _load_fixture()
    events = fixture["sequences"]["four_tasks"]
    replayed = claude_task_rows(
        events + events,
        run_id=fixture["run_id"],
        session_id=fixture["session_id"],
        provider=fixture["provider"],
    )
    first = _rows_for(fixture, "four_tasks")
    assert len(replayed) == len(first) == 4
    assert sorted(row.task_id or "" for row in replayed) == ["1", "2", "3", "4"]
    assert [row.status for row in replayed] == ["completed"] * 4
    assert _path_entities(replayed) == _path_entities(first)
