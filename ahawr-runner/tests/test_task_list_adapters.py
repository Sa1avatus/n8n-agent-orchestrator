"""Tests for the Claude Code, Codex, Hermes and OpenCode task adapters
(ahawr_runner/task_list_adapters.py).

Pinned against docs/task-list-panel.md: rows come only from machine-readable task-tool
records, the provider's status word stays in ``raw_status``, every row keeps provenance,
prose from the model never becomes a row or a status, and an engine with no confirmed
task source answers unsupported rather than empty."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner import board_api, task_list, task_list_adapters
from ahawr_runner.claude_cli import UUID_RE
from ahawr_runner.hermes_events import live_entry
from ahawr_runner.task_list_adapters import (
    claude_session_task_rows,
    claude_task_rows,
    codex_task_rows,
    hermes_task_rows,
    opencode_task_rows,
)

SESSION_ID = "00000000-0000-0000-0000-000000000000"


def _assistant_call(call_id: str, name: str, input: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "assistant",
        "timestamp": "2026-11-26T09:00:00.000Z",
        "message": {"content": [{"type": "tool_use", "id": call_id, "name": name, "input": input}]},
    }


def _user_result(call_id: str, content: Any) -> dict[str, Any]:
    return {
        "type": "user",
        "timestamp": "2026-11-26T09:00:01.000Z",
        "message": {
            "content": [{"type": "tool_result", "tool_use_id": call_id, "content": content}],
        },
    }


def _path_entities(rows: list[task_list.TaskView]) -> list[tuple[Any, ...]]:
    """The entity fields both paths must answer identically, provenance aside.

    The run-log path stamps its provenance from the event seq and time, the transcript
    path from the artifact path and its mtime (docs/task-list-panel.md section 3), so
    only the identity and state fields are compared."""
    return sorted(
        (
            row.task_id or "",  # a row the provider never keyed keys on its tool call, not an id
            row.title,
            row.status,
            row.raw_status,
            row.owner,
            tuple(row.dependencies or ()),
            row.created_at,
            row.updated_at,
            json.dumps(row.provider_fields, sort_keys=True),
        )
        for row in rows
    )


def test_rows_come_only_from_task_records_not_prose() -> None:
    events: list[dict[str, Any]] = [
        _assistant_call("tu1", "TaskCreate", {"subject": "implement the adapter"}),
        _user_result("tu1", "Task #1 created successfully: implement the adapter"),
        # model text that merely sounds finished: never a row, never a status
        {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": "Task completed."}]},
        },
    ]
    rows = claude_task_rows(events, run_id="run_ab12", provider="anthropic")
    assert len(rows) == 1
    row = rows[0]
    assert row.title == "implement the adapter"
    assert row.task_id == "1"  # only the id of the confirmed line is read from prose
    assert row.status == "unknown"  # no machine-readable status in the record
    assert row.raw_status == ""
    assert row.provider == "anthropic"
    assert row.engine == "claude"
    assert row.run_id == "run_ab12"
    assert row.source_kind == "event"
    assert row.observed_at is not None


def test_confirmed_prose_line_is_matched_only_in_its_confirmed_shape() -> None:
    """The prose parser reads the confirmed wording and nothing else: every other spelling
    of the answer gives no task id, and the scan stops at the bound."""
    read = task_list_adapters._confirmed_task_records
    assert read("Task #3 created successfully: bounded parser") == [{"task_id": "3"}]
    for wording in (
        "Task created successfully: 3",
        "task #3 created successfully: bounded parser",
        "Task #3 created successfully",
        "Task #1234567 created successfully: bounded parser",
        "Task #abc created successfully: bounded parser",
        "  Task #3 created successfully: bounded parser",
        "",
    ):
        assert read(wording) == []
    # the length of the subject says nothing about whether the line is the confirmed one
    assert read("Task #3 created successfully: " + "x" * 400) == [{"task_id": "3"}]
    # an id named past the scanned prefix is never read
    scan_limit = task_list_adapters._PROSE_SCAN_MAX_CHARS
    assert read("x" * scan_limit + "Task #4 created successfully: ok") == []
    # a payload that is not a string at all is not prose to parse
    assert read({"task_id": "5"}) == []
    assert read(None) == []


def test_json_result_keeps_raw_status_and_unknown_stays_unknown() -> None:
    events: list[dict[str, Any]] = [
        _assistant_call("tu2", "TaskUpdate", {"taskId": "T1", "status": "done"}),
        _user_result("tu2", json.dumps({"success": True, "task_id": "T1", "status": "done"})),
    ]
    rows = claude_task_rows(events)
    assert len(rows) == 1
    assert rows[0].task_id == "T1"
    assert rows[0].raw_status == "done"
    assert rows[0].status == "unknown"  # "done" is not in the mapping table, never completed


def test_prose_creation_line_folds_call_result_and_later_update_into_one_row() -> None:
    """One logical task after create, its prose answer and an update that arrives with a
    different tool call id: the confirmed line re-keys the row the call opened, so the
    three events share one row instead of two (docs/task-list-panel.md section 3)."""
    events: list[dict[str, Any]] = [
        _assistant_call("tu20", "TaskCreate", {"subject": "correlate the rows"}),
        _user_result("tu20", "Task #12 created successfully: correlate the rows"),
        _assistant_call("tu21", "TaskUpdate", {"taskId": "12", "status": "in_progress"}),
        _user_result("tu21", json.dumps({"task": {"id": "12", "status": "in_progress"}})),
    ]
    rows = claude_task_rows(events, run_id="run_t013", provider="anthropic")
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == "12"
    assert row.title == "correlate the rows"
    assert row.status == "in_progress"
    assert row.raw_status == "in_progress"
    # the row lives on the task id: both tool calls key to the same identity
    key = task_list._task_row_key
    assert key("claude", "anthropic", "run_t013", "", "12", "tu20") == key(
        "claude", "anthropic", "run_t013", "", "12", "tu21"
    )


def test_prose_creation_line_supplies_no_status() -> None:
    events: list[dict[str, Any]] = [
        _assistant_call("tu22", "TaskCreate", {"subject": "prose words stay unknown"}),
        _user_result("tu22", "Task #13 created successfully: done, closed and finished"),
    ]
    rows = claude_task_rows(events, run_id="run_t013")
    assert len(rows) == 1
    assert rows[0].task_id == "13"
    assert rows[0].status == "unknown"
    assert rows[0].raw_status == ""
    assert rows[0].title == "prose words stay unknown"


def test_prose_that_confirms_no_id_leaves_the_row_unknown() -> None:
    """An id the line does not confirm leaves the row keyed by the tool call with task_id
    None and status unknown: nothing is invented from the wording."""
    events: list[dict[str, Any]] = [
        _assistant_call("tu23", "TaskCreate", {"subject": "id never confirmed"}),
        _user_result("tu23", "task #14 created successfully: id never confirmed"),
    ]
    rows = claude_task_rows(events, run_id="run_t013")
    assert len(rows) == 1
    assert rows[0].task_id is None
    assert rows[0].status == "unknown"
    assert rows[0].raw_status == ""


def test_reprocessing_the_same_events_yields_the_same_rows() -> None:
    """The run-log entries the panel reads, delivered once and delivered twice: one task
    entity each, with the same fields, provenance and order every time."""
    entries: list[dict[str, Any]] = [
        {"seq": 3, "t": 1761508800.0, "kind": "tool_use", "id": "tu24", "name": "TaskCreate",
         "input": {"subject": "idempotent rows"}},
        {"seq": 4, "t": 1761508801.0, "kind": "tool_result", "id": "tu24",
         "text": "Task #15 created successfully: idempotent rows"},
        {"seq": 5, "t": 1761508802.0, "kind": "tool_use", "id": "tu25", "name": "TaskUpdate",
         "input": {"taskId": "15", "status": "completed"}},
    ]
    once = claude_task_rows(entries, run_id="run_t013")
    assert len(once) == 1
    assert once[0].task_id == "15"
    assert once[0].source_reference == "5"  # provenance is the last record that touched the row
    assert claude_task_rows(list(entries), run_id="run_t013") == once
    # the same entries delivered twice in one stream still answer the same rows
    assert claude_task_rows(entries + entries, run_id="run_t013") == once


def test_results_merge_by_task_id_with_provenance_from_last_record() -> None:
    events: list[dict[str, Any]] = [
        _assistant_call("tu3", "TaskCreate", {"subject": "first step", "description": "details"}),
        _user_result(
            "tu3",
            json.dumps(
                {
                    "task": {
                        "id": "T7",
                        "subject": "first step",
                        "status": "pending",
                        "blockedBy": ["T6"],
                        "owner": "worker-1",
                        "created_at": 1761508800,
                    }
                }
            ),
        ),
        _assistant_call("tu4", "TaskUpdate", {"taskId": "T7", "status": "in_progress"}),
        _user_result("tu4", json.dumps({"task": {"id": "T7", "status": "in_progress"}})),
    ]
    rows = claude_task_rows(events)
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == "T7"
    assert row.status == "in_progress"
    assert row.raw_status == "in_progress"
    assert row.dependencies == ["T6"]
    assert row.owner == "worker-1"
    assert row.created_at == datetime.fromtimestamp(1761508800, UTC).isoformat(timespec="seconds")
    assert row.title == "first step"
    assert "description" in row.provider_fields


def test_row_key_scopes_by_engine_provider_run_and_session() -> None:
    key = task_list._task_row_key
    same_task = key("claude", "anthropic", "run_a1", "sess_1", "T1", "evt1")
    # the same provider task id in a different run or session stays a separate row
    assert same_task != key("claude", "anthropic", "run_b2", "sess_1", "T1", "evt1")
    assert same_task != key("claude", "anthropic", "run_a1", "sess_2", "T1", "evt1")
    # a record without a provider task id is keyed by its event id: duplicate deliveries
    # of one event fold, while events with different ids never merge
    unknown = key("claude", "anthropic", "run_a1", "sess_1", None, "evt1")
    assert unknown == key("claude", "anthropic", "run_a1", "sess_1", None, "evt1")
    assert unknown != key("claude", "anthropic", "run_a1", "sess_1", None, "evt2")
    # the key is never built from a title or any other invented value
    assert "implement the adapter" not in same_task


def test_unknown_id_events_merge_only_duplicate_deliveries() -> None:
    step = {"title": "no id step", "status": "pending"}
    other = {"title": "other step", "status": "in_progress"}
    events: list[dict[str, Any]] = [
        {"seq": 5, "event": "task.created", "tasks": [step]},
        # the gateway delivers the same event (same seq) twice: one row
        {"seq": 5, "event": "task.created", "tasks": [step]},
        {"seq": 9, "event": "task.updated", "tasks": [other]},
    ]
    result = hermes_task_rows(events, run_id="run_ef56")
    assert result.state == "supported"
    assert len(result.rows) == 2
    titles = sorted(row.title for row in result.rows)
    assert titles == ["no id step", "other step"]


def test_tool_call_and_result_without_task_id_stay_one_row() -> None:
    events: list[dict[str, Any]] = [
        _assistant_call("tu7", "TaskCreate", {"subject": "scoped step"}),
        _user_result("tu7", json.dumps({"title": "scoped step", "status": "pending"})),
        # a second call with the same title but its own call id: a separate row
        _assistant_call("tu8", "TaskCreate", {"subject": "scoped step"}),
        _user_result("tu8", json.dumps({"title": "scoped step", "status": "completed"})),
    ]
    rows = claude_task_rows(events, run_id="run_ab12")
    assert len(rows) == 2
    assert {row.status for row in rows} == {"pending", "completed"}


def test_prose_id_folds_create_and_update_of_other_call_into_one_row() -> None:
    """The correlation path of the panel: the create call, its prose answer and an update
    that arrives under a different tool call id answer exactly one row, keyed on the
    confirmed task id, never on the title."""
    events: list[dict[str, Any]] = [
        _assistant_call("tu40", "TaskCreate", {"subject": "pin the correlation"}),
        _user_result("tu40", "Task #41 created successfully: pin the correlation"),
        _assistant_call("tu41", "TaskUpdate", {"taskId": "41", "status": "completed"}),
        _user_result("tu41", json.dumps({"task": {"id": "41", "status": "completed"}})),
    ]
    rows = claude_task_rows(events, run_id="run_t014", provider="anthropic")
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == "41"
    assert row.title == "pin the correlation"
    assert row.status == "completed"
    assert row.raw_status == "completed"
    # a merge keyed on the title alone would open a second row for the update call, whose
    # input carries no title at all: the row count above is the guard against that
    assert len({(row.task_id, row.title) for row in rows}) == 1


def test_task_create_prose_result_update_duplicate() -> None:
    """The 4-task to 8-row fold, pinned after the block-payload fix: the confirmed creation
    line delivered as a list of text blocks is read from the text of those blocks, so the
    create call, its prose answer and the update under its own call id fold into the one
    row of the confirmed task id, never into a row keyed on the call with no task id."""
    events: list[dict[str, Any]] = [
        _assistant_call("tu72", "TaskCreate", {"subject": "fold the block payload"}),
        _user_result(
            "tu72",
            [{"type": "text", "text": "Task #7 created successfully: fold the block payload"}],
        ),
        _assistant_call("tu73", "TaskUpdate", {"taskId": "7", "status": "completed"}),
    ]
    rows = claude_task_rows(events, run_id="run_t008", provider="anthropic")
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == "7"
    assert row.title == "fold the block payload"
    assert row.status == "completed"
    assert row.raw_status == "completed"


#: The 4-task regression fixture of docs/task-list-panel.md in the payload shape Claude
#: Code writes: every TaskCreate answers the confirmed creation line as a text block, every
#: TaskUpdate of the same task carries a status and no title.  ``last_raw_status`` pins the
#: status word of the last update so the unknown-status variant reuses the same fixture.
def _four_task_prose_events(last_raw_status: str = "completed") -> list[dict[str, Any]]:
    titles = (
        "examine runs.py for the dispatch branch",
        "add the adapter regression test",
        "run the panel counters",
        "pin the panel row count",
    )
    events: list[dict[str, Any]] = []
    for index, title in enumerate(titles, start=1):
        raw_status = last_raw_status if index == len(titles) else "completed"
        events.append(_assistant_call(f"c{index}", "TaskCreate", {"subject": title}))
        events.append(
            _user_result(
                f"c{index}",
                [{"type": "text", "text": f"Task #{index} created successfully: {title}"}],
            )
        )
        events.append(
            _assistant_call(
                f"u{index}", "TaskUpdate", {"taskId": str(index), "raw_status": raw_status}
            )
        )
    return events


def test_four_task_prose_fixture_folds_to_four_rows_and_counts_four_completed() -> None:
    """The 4-task regression reaches the counters: eight records of four tasks answer four
    rows, the panel entities count 4 of 4 completed, and no row is left an empty duplicate
    keyed on a tool call with no task id (docs/task-list-panel.md sections 2 and 5).

    This test is red without the block-payload fix in task_list_adapters._confirmed_task_records:
    the creation line delivered as a list of text blocks is not read, so each create row
    stays keyed on its call with task_id None and status unknown and the update opens a
    second row: eight rows, four of them empty."""
    rows = claude_task_rows(
        _four_task_prose_events(), run_id="run_t045", provider="anthropic"
    )
    assert len(rows) == 4
    assert [row.task_id for row in rows] == ["1", "2", "3", "4"]
    assert [row.status for row in rows] == ["completed"] * 4
    assert [row.raw_status for row in rows] == ["completed"] * 4
    assert [row.title for row in rows] == [
        "examine runs.py for the dispatch branch",
        "add the adapter regression test",
        "run the panel counters",
        "pin the panel row count",
    ]
    # no duplicate empty row: the panel never shows a row without a task id
    assert not [row for row in rows if row.task_id is None]
    entities = board_api._panel_task_entities(rows)
    completed_count = sum(1 for entity in entities if entity.status == "completed")
    total_count = sum(
        1 for entity in entities if entity.status not in board_api._PANEL_UNCOUNTED_STATUSES
    )
    assert (len(entities), completed_count, total_count) == (4, 4, 4)


def test_four_task_prose_fixture_with_an_unconfirmed_status_is_unknown_not_completed() -> None:
    """The same fixture where the last update says "done", a word the mapping table names
    for no engine: the row keeps the provider word in ``raw_status``, stays ``unknown``,
    enters the total and never the progress (docs/task-list-panel.md section 2)."""
    rows = claude_task_rows(
        _four_task_prose_events(last_raw_status="done"), run_id="run_t045", provider="anthropic"
    )
    assert len(rows) == 4
    last_row = rows[3]
    assert last_row.task_id == "4"
    assert last_row.raw_status == "done"
    assert last_row.status == "unknown"
    entities = board_api._panel_task_entities(rows)
    completed_count = sum(1 for entity in entities if entity.status == "completed")
    total_count = sum(
        1 for entity in entities if entity.status not in board_api._PANEL_UNCOUNTED_STATUSES
    )
    assert (completed_count, total_count) == (3, 4)


def test_replayed_run_log_answers_the_same_rows_and_adds_none() -> None:
    """Re-reading one stream and delivering the same entries twice in one stream both add
    no row and change no field: the fold is on the scoped task id and the call id. The
    stream carries two separate tasks that share one subject, so a merge keyed on the
    title would answer one row instead of two."""
    entries: list[dict[str, Any]] = [
        {"seq": 1, "t": 1761508800.0, "kind": "tool_use", "id": "tu50", "name": "TaskCreate",
         "input": {"subject": "replayed rows"}},
        {"seq": 2, "t": 1761508801.0, "kind": "tool_result", "id": "tu50",
         "text": "Task #50 created successfully: replayed rows"},
        {"seq": 3, "t": 1761508802.0, "kind": "tool_use", "id": "tu51", "name": "TaskCreate",
         "input": {"subject": "replayed rows"}},
        {"seq": 4, "t": 1761508803.0, "kind": "tool_result", "id": "tu51",
         "text": "Task #51 created successfully: replayed rows"},
        {"seq": 5, "t": 1761508804.0, "kind": "tool_use", "id": "tu52", "name": "TaskUpdate",
         "input": {"taskId": "51", "status": "completed"}},
    ]
    once = claude_task_rows(entries, run_id="run_t014")
    assert len(once) == 2
    again = claude_task_rows(list(entries), run_id="run_t014")
    assert len(again) == 2
    assert again == once
    replayed = claude_task_rows(entries + entries, run_id="run_t014")
    assert len(replayed) == 2
    assert replayed == once
    assert {row.task_id for row in replayed} == {"50", "51"}


def test_two_tasks_of_one_title_with_different_ids_stay_two_rows() -> None:
    """A merge keyed on the title would fold two separate tasks that share a subject into
    one row; the row identity is the scoped task id, so the count stays two."""
    events: list[dict[str, Any]] = [
        _assistant_call("tu60", "TaskCreate", {"subject": "fix the flaky test"}),
        _user_result("tu60", "Task #60 created successfully: fix the flaky test"),
        _assistant_call("tu61", "TaskCreate", {"subject": "fix the flaky test"}),
        _user_result("tu61", "Task #61 created successfully: fix the flaky test"),
        _assistant_call("tu62", "TaskUpdate", {"taskId": "60", "status": "completed"}),
        _user_result("tu62", json.dumps({"task": {"id": "60", "status": "completed"}})),
    ]
    rows = claude_task_rows(events, run_id="run_t014")
    assert len(rows) == 2
    by_id = {row.task_id: row for row in rows}
    assert by_id["60"].status == "completed"
    assert by_id["61"].status == "unknown"
    assert {row.title for row in rows} == {"fix the flaky test"}
    # both rows carry the same title: only the scoped task id keeps them apart
    assert {row.task_id for row in rows} == {"60", "61"}


def test_record_without_a_task_id_keeps_its_own_call_row_separate() -> None:
    """The partial/unknown id path: an update result that ships a status but no task id
    cannot fold into the row keyed on the task id, so it stays a row of its own call."""
    events: list[dict[str, Any]] = [
        _assistant_call("tu70", "TaskCreate", {"subject": "half known id"}),
        _user_result("tu70", "Task #70 created successfully: half known id"),
        _assistant_call("tu71", "TaskUpdate", {"taskId": "70", "status": "in_progress"}),
        _user_result("tu71", json.dumps({"status": "in_progress"})),
    ]
    rows = claude_task_rows(events, run_id="run_t014")
    assert len(rows) == 2
    task_row = next(row for row in rows if row.task_id == "70")
    orphan = next(row for row in rows if row.task_id is None)
    assert task_row.status == "in_progress"
    assert orphan.raw_status == "in_progress"
    assert orphan.status == "in_progress"
    assert task_row.title == "half known id"


def test_run_log_entries_are_read_with_the_event_seq() -> None:
    entries = [
        {
            "seq": 12,
            "t": 1761508800.5,
            "kind": "tool_use",
            "id": "tu5",
            "name": "TaskList",
            "input": {},
        },
        {
            "seq": 13,
            "t": 1761508801.25,
            "kind": "tool_result",
            "id": "tu5",
            "text": json.dumps(
                {"tasks": [{"id": "T9", "title": "second step", "status": "completed"}]}
            ),
        },
    ]
    rows = claude_task_rows(entries, run_id="run_cd34")
    assert len(rows) == 1
    assert rows[0].task_id == "T9"
    assert rows[0].status == "completed"
    assert rows[0].raw_status == "completed"
    assert rows[0].source_kind == "event"
    assert rows[0].source_reference == "13"
    assert rows[0].observed_at == 1761508801.25


def test_other_tools_with_status_like_json_are_not_task_rows() -> None:
    events: list[dict[str, Any]] = [
        _assistant_call("tu6", "Bash", {"command": "echo done"}),
        _user_result("tu6", json.dumps({"status": "completed", "output": "done"})),
    ]
    assert claude_task_rows(events) == []


def test_claude_rows_do_not_borrow_a_status_word_of_another_provider() -> None:
    """The claude table has no OpenCode ToolPart word "success" (docs/task-list-panel.md
    section 2, a synonym is entered per provider): the provider word stays in
    ``raw_status`` and the canonical status stays ``unknown``, never ``completed``."""
    events: list[dict[str, Any]] = [
        _assistant_call("tu11", "TaskUpdate", {"taskId": "T11", "status": "success"}),
        _user_result("tu11", json.dumps({"task_id": "T11", "status": "success"})),
    ]
    rows = claude_task_rows(events, run_id="run_ef56")
    assert rows[0].raw_status == "success"
    assert rows[0].status == "unknown"


def test_session_artifact_rows_keep_the_path_as_source_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{SESSION_ID}.jsonl"
    transcript.parent.mkdir(parents=True)
    blocked_record = json.dumps(
        {"task": {"id": "T2", "subject": "artifact task", "status": "blocked"}}
    )
    transcript.write_text(
        json.dumps(
            {
                "type": "assistant",
                "timestamp": "2026-11-26T09:00:00.000Z",
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tu7",
                            "name": "TaskUpdate",
                            "input": {"taskId": "T2"},
                        }
                    ]
                },
            }
        )
        + "\n"
        + json.dumps(
            {
                "type": "user",
                "timestamp": "2026-11-26T09:00:02.000Z",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "tu7",
                            "content": blocked_record,
                        }
                    ]
                },
            }
        )
        + "\n"
    )
    rows = claude_session_task_rows(SESSION_ID, provider="claude-code")
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == "T2"
    assert row.status == "blocked"
    assert row.source_kind == "artifact"
    assert row.source_reference == str(transcript)
    assert row.observed_at == transcript.stat().st_mtime


def test_run_log_path_and_transcript_path_answer_the_same_entities_for_the_same_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two Claude paths of one event stream answer the same task entities: both fold
    their records through task_list.reconcile_task_records, so the rows of the run-log
    path and of the session transcript differ only in the provenance each source stamps
    (docs/task-list-panel.md section 3, task T015)."""
    events: list[dict[str, Any]] = [
        _assistant_call(
            "tu30",
            "TaskCreate",
            {"subject": "align the paths", "status": "pending", "description": "one fold"},
        ),
        _user_result("tu30", json.dumps({"task": {"id": "T30", "status": "in_progress"}})),
        _assistant_call(
            "tu31",
            "TaskUpdate",
            {"taskId": "T30", "status": "completed", "blockedBy": ["T29"], "owner": "worker-a"},
        ),
        _user_result("tu31", json.dumps({"task": {"id": "T30", "status": "completed"}})),
        _assistant_call(
            "tu32",
            "TaskCreate",
            {"task_id": "T31", "title": "the second task", "status": "pending"},
        ),
        _user_result("tu32", json.dumps({"task": {"id": "T31", "status": "completed"}})),
    ]
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{SESSION_ID}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("".join(f"{json.dumps(event)}\n" for event in events))

    run_rows = claude_task_rows(
        events, run_id="run_t015", session_id=SESSION_ID, provider="claude-code"
    )
    transcript_rows = claude_session_task_rows(
        SESSION_ID, provider="claude-code", run_id="run_t015"
    )
    # two task entities, each opened by a call and folded by its own records
    assert len(run_rows) == len(transcript_rows) == 2
    assert _path_entities(run_rows) == _path_entities(transcript_rows)
    assert {row.task_id for row in run_rows} == {row.task_id for row in transcript_rows}
    # the only fields that legitimately differ are the provenance of the source
    assert {row.source_kind for row in run_rows} == {"event"}
    assert {row.source_kind for row in transcript_rows} == {"artifact"}
    assert all(row.engine == "claude" for row in run_rows + transcript_rows)
    # the entity key carries the run id the adapter names, so the rows of one run never
    # fold into the rows of another run (docs/task-list-panel.md section 3)
    other_run_rows = claude_task_rows(
        events, run_id="run_other", session_id=SESSION_ID, provider="claude-code"
    )
    assert len(other_run_rows) == 2
    assert {row.run_id for row in other_run_rows} == {"run_other"}


def test_both_paths_answer_the_same_row_when_the_newest_event_is_read_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fold orders records by the event time the adapter stamps, not by read order
    (docs/task-list-panel.md section 3): every transcript record shares the artifact mtime,
    so read order alone would let the last line of the file win.  Both paths of the same
    events, read with the newest event first, answer one row with the same field winners
    (task T015)."""
    events: list[dict[str, Any]] = [
        {
            "type": "assistant",
            "timestamp": "2026-11-26T09:00:05.000Z",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tu51",
                        "name": "TaskUpdate",
                        "input": {
                            "task_id": "T51",
                            "status": "completed",
                            "title": "the newest title",
                        },
                    }
                ]
            },
        },
        {
            "type": "assistant",
            "timestamp": "2026-11-26T09:00:01.000Z",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tu50",
                        "name": "TaskCreate",
                        "input": {
                            "task_id": "T51",
                            "title": "the first title",
                            "status": "pending",
                            "owner": "worker-a",
                        },
                    }
                ]
            },
        },
    ]
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{SESSION_ID}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("".join(f"{json.dumps(event)}\n" for event in events))

    run_rows = claude_task_rows(
        events, run_id="run_t015", session_id=SESSION_ID, provider="claude-code"
    )
    transcript_rows = claude_session_task_rows(
        SESSION_ID, provider="claude-code", run_id="run_t015"
    )
    assert len(run_rows) == len(transcript_rows) == 1
    assert _path_entities(run_rows) == _path_entities(transcript_rows)
    row = transcript_rows[0]
    assert row.status == "completed"  # the newest event wins, not the last line read
    assert row.title == "the newest title"
    assert row.owner == "worker-a"  # the older record supplies what the newer one never sent
    assert row.observed_at == transcript.stat().st_mtime


def test_session_artifact_with_malformed_json_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{SESSION_ID}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text('{"type": "assistant", oops}\n')
    with pytest.raises(ValueError, match="not valid JSON"):
        claude_session_task_rows(SESSION_ID)


def test_session_artifact_cut_off_mid_record_raises_not_no_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A transcript line truncated mid-record is a damaged artifact: the adapter raises,
    not an empty task list (docs/task-list-panel.md sections 1 and 5)."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{SESSION_ID}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text('{"type": "assistant", "message": {"content": [{"type": "tool_use"\n')
    with pytest.raises(ValueError, match="not valid JSON"):
        claude_session_task_rows(SESSION_ID)


def test_missing_session_raises_not_an_empty_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    assert UUID_RE.match(SESSION_ID)
    with pytest.raises(ValueError, match="no transcript"):
        claude_session_task_rows(SESSION_ID)


def test_claude_session_task_rows_fixture_covers_every_status_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The staged transcript stands in for the session artifact of a real Claude Code run:
    the adapter reads CLAUDE_CONFIG_DIR, so the fixture dir is the config dir and the
    transcript path is resolved from the session id. The fixture's status words are
    ``pending``, ``in_progress``, ``completed`` with a dependency, ``blocked`` with a
    blocker, the untabled word ``archived``, an update whose answer carries no status and a
    create whose answer is the confirmed prose line."""
    fixture_dir = Path(__file__).parent / "fixtures" / "claude_session"
    transcript = fixture_dir / "projects" / "-d-n8n" / f"{SESSION_ID}.jsonl"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(fixture_dir))
    rows = claude_session_task_rows(SESSION_ID, provider="claude-code", run_id="run_fx07")
    assert len(rows) == 7  # T1..T6 plus the task the prose creation line confirmed
    by_id = {row.task_id: row for row in rows if row.task_id}
    created = by_id["T1"]
    assert created.raw_status == "pending"  # fixture raw_status "pending" on the create
    assert created.status == "pending"
    assert created.source_kind == "artifact"
    assert created.source_reference == str(transcript)
    assert created.observed_at == transcript.stat().st_mtime
    assert created.provider == "claude-code"
    assert created.engine == "claude"
    assert created.run_id == "run_fx07"
    updated = by_id["T2"]
    assert updated.raw_status == "in_progress"  # fixture raw_status "in_progress" after update
    assert updated.status == "in_progress"
    completed = by_id["T3"]
    assert completed.raw_status == "completed"  # fixture raw_status "completed"
    assert completed.status == "completed"
    assert completed.dependencies == ["T2"]  # fixture dependencies ["T2"]
    blocked = by_id["T4"]
    assert blocked.raw_status == "blocked"  # fixture raw_status "blocked"
    assert blocked.status == "blocked"
    assert blocked.dependencies == ["T3"]  # fixture blockedBy ["T3"]
    unknown = by_id["T5"]
    assert unknown.raw_status == "archived"  # fixture raw_status "archived", no table entry
    assert unknown.status == "unknown"
    # the tool_result of tu7 names the task but ships no status field, so the row the
    # tool_use call opened stays status-less: an update without a status is never a
    # completed task
    statusless = by_id["T6"]
    assert statusless.raw_status == ""
    assert statusless.status == "unknown"
    # tu8 answered in prose: the id of the confirmed line re-keys the row the tool call
    # opened, while the words on the line give no title and no status of their own
    prose_row = by_id["8"]
    assert prose_row.title == "artifact record without id or status"  # from the tool_use input
    assert prose_row.raw_status == ""
    assert prose_row.status == "unknown"
    # the subject on the tu8 line and the assistant text of the last line never become rows
    assert not any("prose" in (row.title or "") for row in rows)


def test_claude_task_rows_fixture_covers_every_status_path() -> None:
    """The staged fixture pins every status path of the Claude event stream, quoting the
    fixture's own status words: ``pending``, ``in_progress``, ``completed`` with a
    dependency, ``blocked``, the untabled word ``archived``, a record missing fields, a
    cancelled record kept in the list and an event kind no adapter reads."""
    fixture = Path(__file__).parent / "fixtures" / "claude_code_task_list.json"
    events = json.loads(fixture.read_text(encoding="utf-8"))["events"]
    rows = claude_task_rows(events, run_id="run_fx01", provider="claude-code")
    by_id = {row.task_id: row for row in rows if row.task_id}
    assert len(rows) == 8  # T1..T7 plus the record with no task id
    created = by_id["T1"]
    assert created.status == "pending"
    assert created.raw_status == "pending"  # fixture raw_status "pending" on the create
    assert created.source_kind == "event"
    assert created.source_reference == "2"
    assert created.observed_at is not None
    updated = by_id["T2"]
    assert updated.raw_status == "in_progress"
    assert updated.status == "in_progress"
    completed = by_id["T3"]
    assert completed.status == "completed"
    assert completed.dependencies == ["T2"]
    blocked = by_id["T4"]
    assert blocked.status == "blocked"
    assert blocked.dependencies == ["T3"]
    unknown = by_id["T5"]
    assert unknown.raw_status == "archived"
    assert unknown.status == "unknown"
    # the update of T6 answered with a record that carries no status field, so the row the
    # tool call opened stays status-less: an update without a status is not a completed task
    statusless = by_id["T6"]
    assert statusless.raw_status == ""
    assert statusless.status == "unknown"
    # the cancelled task the provider dropped from its progress count keeps its row, its
    # blocker and its owner: it is a cancelled entity, not a missing row
    cancelled = by_id["T7"]
    assert cancelled.status == "cancelled"
    assert cancelled.raw_status == "cancelled"  # fixture status "cancelled" on the update
    assert cancelled.title == "cancelled by the operator"
    assert cancelled.dependencies == ["T1"]
    assert cancelled.owner == "reviewer-2"
    missing = next(row for row in rows if row.task_id is None)
    assert missing.title == "record missing its id and status"
    assert missing.raw_status == ""
    assert missing.status == "unknown"


def test_truncated_tool_answer_raises_an_error_marker_not_no_rows() -> None:
    """The fixture's truncated_record_events stage a tool answer cut off mid-JSON: the read
    raises so the panel answers error, never a silent empty list (docs/task-list-panel.md
    sections 1 and 5).  Without the raise the answer would be the rows of the tool calls
    alone, an empty-looking success."""
    fixture = Path(__file__).parent / "fixtures" / "claude_code_task_list.json"
    events = json.loads(fixture.read_text(encoding="utf-8"))["truncated_record_events"]
    with pytest.raises(ValueError, match="truncated task-list payload"):
        claude_task_rows(events, run_id="run_fx02", provider="claude-code")


def test_transcript_with_a_tool_answer_cut_off_mid_json_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every transcript line parses, but the task-tool answer is a JSON string that stops
    mid-record: a truncated artifact raises, it does not read as no rows."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{SESSION_ID}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        '{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "tu1", '
        '"name": "TaskUpdate", "input": {"taskId": "T1"}}]}}\n'
        '{"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": '
        '"tu1", "content": "{\\"task\\": {\\"id\\": \\"T1\\""}]}}\n'
    )
    with pytest.raises(ValueError, match="truncated task-list payload"):
        claude_session_task_rows(SESSION_ID)


def test_cancelled_task_keeps_its_row_and_its_dependency() -> None:
    """The provider drops a task from its progress count but keeps the record: both spelling
    of the cancelled status reach a cancelled row with its blocker, never a missing row
    (docs/task-list-panel.md sections 1-2)."""
    events: list[dict[str, Any]] = [
        _assistant_call("tu1", "TaskUpdate", {"taskId": "T9", "status": "cancelled"}),
        _user_result(
            "tu1",
            {
                "task": {
                    "id": "T9",
                    "subject": "cancelled by the operator",
                    "status": "cancelled",
                    "blockedBy": ["T8"],
                    "owner": "reviewer-2",
                }
            },
        ),
        _assistant_call("tu2", "TaskUpdate", {"taskId": "T10", "status": "canceled"}),
        _user_result(
            "tu2",
            {"task": {"id": "T10", "subject": "canceled upstream", "status": "canceled"}},
        ),
    ]
    rows = claude_task_rows(events, run_id="run_cl55", provider="claude-code")
    assert len(rows) == 2
    by_id = {row.task_id: row for row in rows}
    cancelled = by_id["T9"]
    assert cancelled.status == "cancelled"
    assert cancelled.raw_status == "cancelled"
    assert cancelled.title == "cancelled by the operator"
    assert cancelled.dependencies == ["T8"]
    assert cancelled.owner == "reviewer-2"
    canceled = by_id["T10"]
    assert canceled.status == "cancelled"
    assert canceled.raw_status == "canceled"


def test_claude_event_kinds_the_adapter_does_not_read_are_skipped_with_a_logged_reason(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An event of a kind the adapter reads no records from, and a call of a tool that is
    not a task tool, are skipped with the reason logged, never turned into a row
    (docs/task-list-panel.md sections 1, 4)."""
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="ahawr_runner.task_list_adapters"):
        rows = claude_task_rows(
            [
                {"seq": 1, "kind": "model", "text": "the run started"},
                _assistant_call("tu1", "Bash", {"command": "echo done"}),
                _assistant_call("tu2", "TaskCreate", {"subject": "the real task"}),
            ],
            run_id="run_lg01",
        )
    assert len(rows) == 1
    assert rows[0].title == "the real task"
    reasons = [record.message for record in caplog.records]
    assert any("of kind 'model' carries no task record" in message for message in reasons)
    assert any("of tool 'Bash' is not a task tool" in message for message in reasons)


def _codex_item_event(item_type: str, item_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """One Codex item event, in the shape docs/codex-executor.md:111 shows."""
    return {
        "type": "item.completed",
        "timestamp": "2026-11-26T09:00:05.000Z",
        "item": {"id": item_id, "type": item_type, **payload},
    }




def test_codex_stream_without_a_plan_item_is_unsupported_not_empty() -> None:
    events: list[dict[str, Any]] = [
        {"type": "thread.started", "thread_id": "th2"},
        {"type": "turn.completed", "usage": {"output_tokens": 3}},
        _codex_item_event(
            "command_execution",
            "item_0",
            {"command": "ls", "aggregated_output": "ok", "exit_code": 0},
        ),
    ]
    result = codex_task_rows(events)
    assert result.state == "unsupported"
    assert result.rows == []


def test_codex_plan_written_as_prose_is_unsupported_not_a_row() -> None:
    prose_plan = _codex_item_event("plan", "item_0", {"text": "1. write the adapter"})
    result = codex_task_rows([prose_plan])
    assert result.state == "unsupported"
    assert result.rows == []


def test_codex_run_fixtures_answer_unsupported() -> None:
    """The five Codex run fixtures the event tests read (tests/fixtures/codex/) name no plan
    item, so each stream answers unsupported with no rows: the decision that the Codex task
    source is unsupported rests on the streams the repository holds, not on a guessed entry
    shape."""
    fixture_dir = Path(__file__).parent / "fixtures" / "codex"
    for name in (
        "success.jsonl",
        "resume.jsonl",
        "context_overflow.jsonl",
        "permanent_auth.jsonl",
        "transient_rate_limit.jsonl",
    ):
        lines = (fixture_dir / name).read_text(encoding="utf-8").splitlines()
        events = [json.loads(line) for line in lines if line.strip().startswith("{")]
        result = codex_task_rows(events, run_id=f"run_{name}", provider="openai")
        assert result.state == "unsupported", name
        assert result.rows == [], name






def _hermes_event(event_name: str, **fields: Any) -> dict[str, Any]:
    """One gateway event, in the shape hermes_events.py:165 reads (``event`` plus fields)."""
    return {"event": event_name, **fields}


def test_hermes_rows_only_from_task_records_with_owner_and_dependencies() -> None:
    events: list[dict[str, Any]] = [
        _hermes_event("run.started", run_id="run_h1"),
        _hermes_event("tool.started", tool="Bash", preview="echo done"),
        {
            "event": "task.updated",
            "task_id": "T1",
            "title": "implement the adapter",
            "status": "completed",
            "owner": "worker-1",
            "dependencies": ["T0"],
            "timestamp": "2026-11-26T09:00:00.000Z",
        },
        {"role": "assistant", "text": "Task completed, every step finished."},
        _hermes_event("run.completed", status="completed", output="Task completed."),
    ]
    result = hermes_task_rows(events, run_id="run_h1", provider="hermes-gateway")
    assert result.state == "supported"
    assert len(result.rows) == 1
    row = result.rows[0]
    assert row.task_id == "T1"
    assert row.title == "implement the adapter"
    assert row.status == "completed"
    assert row.raw_status == "completed"
    assert row.owner == "worker-1"
    assert row.dependencies == ["T0"]
    assert row.provider == "hermes-gateway"
    assert row.engine == "hermes"
    assert row.run_id == "run_h1"
    assert row.source_kind == "event"
    assert row.source_reference == "3"
    assert row.provider_fields == {"event": "task.updated", "timestamp": "2026-11-26T09:00:00.000Z"}
    assert row.observed_at is not None


def test_hermes_task_tool_call_arguments_become_rows() -> None:
    events: list[dict[str, Any]] = [
        {
            "role": "assistant",
            "tool_calls": [
                {
                    "name": "TaskUpdate",
                    "arguments": {"taskId": "T2", "status": "in_progress", "assignee": "worker-2"},
                }
            ],
        }
    ]
    result = hermes_task_rows(events)
    assert result.state == "supported"
    row = result.rows[0]
    assert row.task_id == "T2"
    assert row.raw_status == "in_progress"
    assert row.status == "in_progress"
    assert row.owner == "worker-2"
    assert row.source_kind == "event"
    assert row.source_reference == "1"


def test_hermes_stream_with_no_task_source_is_unsupported_not_empty() -> None:
    fixture = Path(__file__).parent / "fixtures" / "events_hermes.jsonl"
    entries = [json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines()]
    # the run log of a Hermes run: live_entry persists no structured input for a gateway
    # event that carries only the preview command string, so a task tool whose arguments are
    # prose has no record
    call = live_entry(
        {"event": "tool.started", "tool": "TaskCreate", "preview": "create the task"}, 1
    )
    assert call is not None
    entries.append(dict(call, seq=8))
    entries.append({"seq": 9, "kind": "tool_result", "id": "hermes-1", "text": "Task created"})
    result = hermes_task_rows(entries, run_id="run_h2")
    assert result.state == "unsupported"
    assert result.rows == []


def test_hermes_command_strings_and_role_text_never_become_rows() -> None:
    events: list[dict[str, Any]] = [
        _hermes_event(
            "tool.started",
            tool="TaskUpdate",
            preview='{"taskId": "T9", "status": "completed"}',
        ),
        {"role": "assistant", "text": "Task T9 completed"},
        _hermes_event("reasoning.available", text="1. write the adapter 2. test it"),
        _hermes_event("run.completed", status="completed", output="Task completed"),
    ]
    result = hermes_task_rows(events)
    assert result.state == "unsupported"
    assert result.rows == []


def test_hermes_confirmed_empty_task_list_is_empty_not_unsupported() -> None:
    result = hermes_task_rows([_hermes_event("task.list", tasks=[])])
    assert result.state == "supported"
    assert result.rows == []


def test_hermes_raw_status_words_outside_the_table_stay_unknown() -> None:
    events: list[dict[str, Any]] = [
        _hermes_event(
            "task.list",
            tasks=[
                {"id": "T3", "title": "first", "status": "done"},
                {"id": "T4", "title": "second", "status": "interrupted"},
                {"id": "T5", "title": "third", "status": "success"},  # not a hermes word
            ],
        )
    ]
    rows = hermes_task_rows(events).rows
    assert [row.status for row in rows] == ["unknown", "unknown", "unknown"]
    assert [row.raw_status for row in rows] == ["done", "interrupted", "success"]


def test_hermes_records_of_one_task_merge_across_events() -> None:
    events: list[dict[str, Any]] = [
        _hermes_event("task.created", task_id="T5", title="artifact task", status="pending"),
        _hermes_event("task.updated", task_id="T5", status="blocked", owner="worker-3"),
    ]
    result = hermes_task_rows(events, provider="hermes-gateway")
    assert result.state == "supported"
    assert len(result.rows) == 1
    row = result.rows[0]
    assert row.task_id == "T5"
    assert row.status == "blocked"
    assert row.raw_status == "blocked"
    assert row.title == "artifact task"
    assert row.owner == "worker-3"
    assert row.source_reference == "2"


def test_hermes_event_verb_states_the_status_of_a_task_the_payload_leaves_blank(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A gateway event names the action, not the state: ``task.cancelled`` states the row's
    status when the record ships no status field of its own, and the cancelled task keeps
    its row rather than dropping out of the list (docs/task-list-panel.md section 2)."""
    caplog.clear()
    events: list[Any] = [
        _hermes_event("task.cancelled", task_id="H9", title="cancelled at the gateway"),
        "not an object",
        _hermes_event("notice", text="the run kept going"),
    ]
    with caplog.at_level(logging.DEBUG, logger="ahawr_runner.task_list_adapters"):
        result = hermes_task_rows(events, run_id="run_h10")
    assert result.state == "supported"
    assert len(result.rows) == 1
    row = result.rows[0]
    assert row.task_id == "H9"
    assert row.status == "cancelled"
    assert row.raw_status == "cancelled"
    assert row.title == "cancelled at the gateway"
    reasons = [record.message for record in caplog.records]
    assert any("event 'notice' carries no task record" in msg for msg in reasons)
    assert any("event 2 is not an object" in msg for msg in reasons)


def test_blocked_reason_of_a_record_survives_as_provider_data() -> None:
    """The reason a task is blocked is no status and no dependency: it reaches the row as
    provider data, so nothing in the record is silently dropped
    (docs/task-list-panel.md sections 3-4)."""
    result = hermes_task_rows(
        [
            _hermes_event(
                "task.updated",
                task_id="H10",
                title="waiting on the reviewer",
                status="blocked",
                blocked_reason="the reviewer has not answered",
                dependencies=["H9"],
                owner="worker-4",
            )
        ]
    )
    row = result.rows[0]
    assert row.status == "blocked"
    assert row.dependencies == ["H9"]
    assert row.owner == "worker-4"
    assert row.provider_fields == {
        "event": "task.updated",
        "blocked_reason": "the reviewer has not answered",
    }
    assert row.raw_status == "blocked"


def test_hermes_task_rows_fixture_covers_every_status_path() -> None:
    """The staged Hermes fixture pins every path, quoting the fixture's own status words:
    ``in_progress``, ``completed`` with a dependency, ``blocked``, the untabled words
    ``archived``, ``done`` and ``parked``, a task list shipped as a JSON string, a task list
    with a malformed entry, a record with no id or status, a task-tool call with structured
    arguments, and a task the gateway removed by the verb of its event. No malformed record
    becomes completed, and the unsupported_events stream has no task payload at all."""
    fixture = Path(__file__).parent / "fixtures" / "hermes_task_list.json"
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    result = hermes_task_rows(
        payload["events"], run_id="run_fx28", provider="hermes-gateway"
    )
    assert result.state == "supported"
    assert len(result.rows) == 9  # H1..H8 plus the record that carries no id
    # the create at seq 3 and the update at seq 4 of H1 fold into exactly one row
    assert sum(1 for row in result.rows if row.task_id == "H1") == 1
    by_id = {row.task_id: row for row in result.rows if row.task_id}
    created = by_id["H1"]
    assert created.raw_status == "in_progress"
    assert created.status == "in_progress"
    assert created.owner == "worker-1"
    assert created.created_at == "2026-11-26T09:00:02.000Z"
    assert created.source_kind == "event"
    # the provenance is the observation of the last event that touched the task (seq 4)
    assert created.source_reference == "4"
    assert created.observed_at is not None
    assert created.provider == "hermes-gateway"
    assert created.engine == "hermes"
    assert created.run_id == "run_fx28"
    completed = by_id["H2"]
    assert completed.raw_status == "completed"
    assert completed.status == "completed"
    assert completed.dependencies == ["H1"]
    blocked = by_id["H3"]
    assert blocked.status == "blocked"
    assert blocked.dependencies == ["H2"]
    unknown = by_id["H4"]
    assert unknown.raw_status == "archived"
    assert unknown.status == "unknown"
    # the task list shipped as a JSON string parses to a record and "done" is not in the
    # status table: no malformed record becomes a completed task
    malformed = by_id["H5"]
    assert malformed.raw_status == "done"
    assert malformed.status == "unknown"
    parked = by_id["H6"]
    assert parked.raw_status == "parked"
    assert parked.status == "unknown"
    tool_call = by_id["H7"]
    assert tool_call.status == "in_progress"
    assert tool_call.owner == "worker-3"
    # the gateway names the action, not the state: task.deleted states the row's status,
    # and the task keeps its row and its blocker instead of vanishing from the list
    deleted = by_id["H8"]
    assert deleted.status == "deleted"
    assert deleted.raw_status == "deleted"
    assert deleted.title == "gateway task removed before the run ended"
    assert deleted.dependencies == ["H1"]
    assert deleted.source_reference == "12"
    missing = next(row for row in result.rows if row.task_id is None)
    assert missing.title == "record without id or status"
    assert missing.raw_status == ""
    assert missing.status == "unknown"
    unsupported = hermes_task_rows(payload["unsupported_events"])
    assert unsupported.state == "unsupported"
    assert unsupported.rows == []


def _opencode_stream() -> list[dict[str, Any]]:
    """The staged OpenCode run stream, replayed line by line as the mapper sees it."""
    fixture = Path(__file__).parent / "fixtures" / "opencode" / "run_json.jsonl"
    return [json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines()]








def test_the_panel_knows_a_cli_provider_by_its_name_when_no_registry_is_readable() -> None:
    """The dashboard container has no provider registry: a provider named after the OpenCode
    template still gets the cli adapter."""
    from ahawr_runner.board_api import _panel_engine

    assert _panel_engine(object(), "opencodestrata") == "cli"
    assert _panel_engine(object(), "opencode") == "cli"
    assert _panel_engine(object(), "strata") == "claude"


def test_the_panel_reads_the_engine_of_a_server_at_engine_provider() -> None:
    from ahawr_runner.board_api import _panel_engine

    assert _panel_engine(object(), "strata@opencode") == "cli"
    assert _panel_engine(object(), "strata@hermes") == "hermes"
    assert _panel_engine(object(), "@codex") == "codex"
    assert _panel_engine(object(), "strata@claude") == "claude"


def test_codex_todo_list_item_becomes_rows_and_the_last_one_wins() -> None:
    """The Codex task list is the todo_list item, rewritten whole on every update."""
    first = _codex_item_event(
        "todo_list", "item_0", {"items": [{"text": "write it", "completed": False}]}
    )
    last = _codex_item_event(
        "todo_list",
        "item_0",
        {
            "items": [
                {"text": "write it", "completed": True},
                {"text": "test it", "completed": False},
            ]
        },
    )
    events: list[dict[str, Any]] = [
        {"type": "thread.started", "thread_id": "th1"},
        first,
        _codex_item_event("agent_message", "item_2", {"text": "Task completed."}),
        last,
    ]
    result = codex_task_rows(events, run_id="run_cx1", provider="codexsub")
    assert result.state == "supported"
    assert [(row.title, row.status) for row in result.rows] == [
        ("write it", "completed"),
        ("test it", "pending"),
    ]
    assert all(row.engine == "codex" and row.source_kind == "event" for row in result.rows)


def test_codex_prose_and_non_todo_items_build_no_row(caplog: pytest.LogCaptureFixture) -> None:
    events: list[Any] = [
        {"type": "thread.started", "thread_id": "th9"},
        "not an object",
        _codex_item_event("agent_message", "item_1", {"text": "prose"}),
        _codex_item_event("plan", "item_2", {"text": "1. write the adapter"}),
    ]
    with caplog.at_level(logging.DEBUG, logger="ahawr_runner.task_list_adapters"):
        result = codex_task_rows(events, run_id="run_lg02")
    assert result.state == "unsupported" and result.rows == []
    reasons = [record.message for record in caplog.records]
    assert any("event 2 wraps no item" in msg for msg in reasons)
    assert any("carries no todo_list item" in msg for msg in reasons)


def _opencode_todowrite(todos: list[dict[str, Any]]) -> dict[str, Any]:
    """One todowrite line as opencode 1.19.6 writes it (captured from a run)."""
    return {
        "type": "tool_use",
        "part": {
            "type": "tool",
            "tool": "todowrite",
            "callID": "call_1",
            "state": {"status": "completed", "input": {"todos": todos}, "output": ""},
        },
    }


def test_opencode_todowrite_becomes_rows_and_the_last_call_wins() -> None:
    early = _opencode_todowrite([{"content": "read code", "status": "pending", "priority": "high"}])
    late = _opencode_todowrite(
        [
            {"content": "read code", "status": "completed", "priority": "high"},
            {"content": "edit code", "status": "in_progress", "priority": "high"},
        ]
    )
    prose = {"type": "text", "part": {"type": "text", "text": "done"}}
    events: list[Any] = [early, prose, "junk", late]
    result = opencode_task_rows(events, run_id="run_oc3", provider="opencodestrata", engine="cli")
    assert result.state == "supported"
    assert [(row.title, row.status) for row in result.rows] == [
        ("read code", "completed"),
        ("edit code", "in_progress"),
    ]
    assert all(row.engine == "cli" and row.provider == "opencodestrata" for row in result.rows)
    assert all(row.source_kind == "event" and row.source_reference == "4" for row in result.rows)


def test_opencode_stream_without_a_todowrite_call_is_unsupported_not_empty(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG, logger="ahawr_runner.task_list_adapters"):
        for events in (_opencode_stream(), [{"type": "text", "text": "prose"}, "not an object"]):
            result = opencode_task_rows(events, run_id="run_lg03")
            assert result.state == "unsupported" and result.rows == []
    reasons = [record.message for record in caplog.records]
    assert any("is no todowrite call, skipped" in msg for msg in reasons)
    assert any("event 2 is not an object" in msg for msg in reasons)
