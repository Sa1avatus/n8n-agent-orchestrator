"""Fixture tests of the Claude task adapter (ahawr_runner/task_list_adapters.py).

The staged stream in tests/fixtures/claude_adapter_stream.json pins the shapes the two Claude
entrypoints read (docs/task-list-panel.md sections 1 and 3): sixteen events of four tasks, in the
stream-json tool-block shape and in the run-log entry shape events.py writes, plus the error
sequences the fold must raise on.  A TaskCreate payload that carries no task id opens its row
under the tool-call id; the prose tool_result that starts with the confirmed creation line re-keys
that row to the provider task id; a sparse TaskUpdate arrives under a different call id and carries
status and dependencies but no title; one task keeps a status word the mapping never names; one
task is answered only by an error line that confirms no id.

Both entrypoints - the run log and the session transcript - fold through the one shared
``reconcile_task_records`` keyed by ``task_list._task_row_key``, so reading them side by side adds
no row: sixteen events and their run-log mirror answer the same four merged task entities.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner import task_list
from ahawr_runner.task_list_adapters import claude_session_task_rows, claude_task_rows
from tests.test_task_entities import _tool_result_event, _tool_use_event
from tests.test_task_list_adapters import _path_entities

#: The staged stream is the only source of the sequence every test here replays.
ADAPTER_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "claude_adapter_stream.json"

#: Bound of the staged stream: four tasks, each created, confirmed and updated, mirrored in both
#: shapes the Claude adapter reads, so every fold in this file is bounded by these counts.
ADAPTER_EVENTS_COUNT = 16
ADAPTER_RUN_LOG_ENTRY_COUNT = 16

#: The inline sequences staged below share one scope, so their rows stay isolated under their own
#: run and session ids (docs/task-list-panel.md section 3).
ADAPTER_INLINE_RUN_ID = "run_t025_inline"
ADAPTER_INLINE_SESSION_ID = "sess_t025_inline"
ADAPTER_INLINE_PROVIDER = "anthropic"


def _load_fixture() -> dict[str, Any]:
    """The staged fixture: run id, session id, provider and the mirrored event sequences."""
    text = ADAPTER_FIXTURE_PATH.read_text(encoding="utf-8")
    fixture: dict[str, Any] = json.loads(text)
    return fixture


def _fold_rows(fixture: dict[str, Any], records: list[dict[str, Any]]) -> list[task_list.TaskView]:
    """The panel rows of one staged sequence, scoped to the run, session and provider the fixture
    names, so every fold here reads the stream through the same identity key."""
    return claude_task_rows(
        records,
        run_id=fixture["run_id"],
        session_id=fixture["session_id"],
        provider=fixture["provider"],
    )


def _row_key(
    run_id: str,
    session_id: str,
    task_id: str | None,
    event_id: str,
    provider: str = ADAPTER_INLINE_PROVIDER,
) -> str:
    """One call of the documented shared identity key (task_list._task_row_key) with the Claude
    engine and the provider of the stream, so the assertions below stay readable."""
    return task_list._task_row_key("claude", provider, run_id, session_id, task_id, event_id)


def test_four_task_events_fold_into_exactly_four_merged_rows() -> None:
    """The merged count the panel answers: sixteen records of four tasks fold into four rows, one
    per confirmed task id, plus the one row the error line never keys to a task id
    (docs/task-list-panel.md section 3)."""
    fixture = _load_fixture()
    events = fixture["events"]
    assert len(events) == ADAPTER_EVENTS_COUNT
    rows = _fold_rows(fixture, events)
    merged_count = len(rows)
    assert merged_count == 4  # merged count 4: sixteen records, four task entities
    assert sorted(row.task_id or "" for row in rows) == ["", "1", "2", "3"]
    assert all(row.engine == "claude" for row in rows)
    assert {row.run_id for row in rows} == {fixture["run_id"]}
    by_id = {row.task_id: row for row in rows if row.task_id}
    assert by_id["1"].title == "wire the run-log entrypoint"
    assert by_id["1"].status == "completed"
    assert by_id["2"].title == "read the transcript artifact"
    assert by_id["2"].status == "blocked"
    assert by_id["2"].dependencies == ["1"]
    assert by_id["3"].raw_status == "archived"
    assert by_id["3"].status == "unknown"  # the mapping names no archived word
    unconfirmed = next(row for row in rows if row.task_id is None)
    assert unconfirmed.title == "answer the tool error in prose"
    assert unconfirmed.status == "unknown"
    assert unconfirmed.raw_status == ""


def test_task_create_opens_its_row_on_the_call_id_until_the_line_confirms_the_id() -> None:
    """A create payload with no task id opens one row keyed on the call, and the confirmed prose
    line re-keys that same row to the provider task id without opening a second one
    (docs/task-list-panel.md section 3): the subject of the payload is the title, the prose carries
    no status, so the row stays unknown until a record supplies one."""
    fixture = _load_fixture()
    events = fixture["events"]
    opened_rows = _fold_rows(fixture, events[:1])
    assert len(opened_rows) == 1
    assert opened_rows[0].task_id is None
    assert opened_rows[0].status == "unknown"
    confirmed_rows = _fold_rows(fixture, events[:2])
    assert len(confirmed_rows) == 1  # the line re-keys the row, it never adds one
    row = confirmed_rows[0]
    assert row.task_id == "1"
    assert row.title == "wire the run-log entrypoint"
    assert row.raw_status == ""
    assert row.source_reference == "2"  # the confirming result is the newest record seen


def test_status_transitions_of_one_task_fold_in_event_order() -> None:
    """The three cuts of the same stream answer one row per task with the status of the newest
    record that carried one: the create row is unknown, the first update in progress, the sparse
    second update completed, and task 2 moves from pending to blocked (docs section 2)."""
    fixture = _load_fixture()
    events = fixture["events"]
    task_one = [
        [row.raw_status for row in _fold_rows(fixture, events[:cut])]
        for cut in (2, 4, 6)
    ]
    assert task_one == [[""], ["in_progress"], ["completed"]]
    pending_rows = [
        row for row in _fold_rows(fixture, events[:8]) if row.task_id == "2"
    ]
    assert len(pending_rows) == 1
    assert pending_rows[0].raw_status == "pending"
    blocked_rows = [
        row for row in _fold_rows(fixture, events[:10]) if row.task_id == "2"
    ]
    assert len(blocked_rows) == 1
    assert blocked_rows[0].raw_status == "blocked"
    assert blocked_rows[0].status == "blocked"
    # the merged row keeps only the newest status word, and never invents one it did not get
    merged_raw_words = {row.raw_status for row in _fold_rows(fixture, events)}
    assert merged_raw_words == {"", "completed", "blocked", "archived"}


def test_a_sparse_update_keeps_every_field_the_create_record_carried() -> None:
    """A TaskUpdate that carries status and dependencies but no title leaves the title, the
    provider word and the opaque provider keys of the create record in place
    (docs/task-list-panel.md section 3)."""
    fixture = _load_fixture()
    rows = _fold_rows(fixture, fixture["events"])
    task_one = next(row for row in rows if row.task_id == "1")
    assert task_one.title == "wire the run-log entrypoint"  # no update of task 1 carried a title
    task_two = next(row for row in rows if row.task_id == "2")
    assert task_two.title == "read the transcript artifact"
    assert task_two.dependencies == ["1"]
    assert "blockedBy" in task_two.provider_fields  # the provider's own key stays opaque data


def test_run_log_entries_fold_the_same_four_merged_rows_as_the_stream() -> None:
    """The run-log entry shape (kind tool_use / tool_result, events.py:84-105) is the same sequence
    in the other shape: sixteen entries fold into the same four rows with the same entity fields
    (docs/task-list-panel.md section 3)."""
    fixture = _load_fixture()
    stream_rows = _fold_rows(fixture, fixture["events"])
    entries = fixture["run_log_entries"]
    assert len(entries) == ADAPTER_RUN_LOG_ENTRY_COUNT
    entry_rows = _fold_rows(fixture, entries)
    assert len(entry_rows) == len(stream_rows) == 4  # merged count 4 from both shapes
    assert _path_entities(entry_rows) == _path_entities(stream_rows)
    assert {row.source_reference for row in entry_rows} == {"6", "10", "14", "15"}
    assert {row.source_kind for row in entry_rows} == {"event"}


def test_the_transcript_artifact_folds_the_same_four_merged_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The session transcript of the staged events answers the same four entities as the stream:
    only the provenance differs, the transcript row showing the artifact path and its mtime
    (docs/task-list-panel.md section 3)."""
    fixture = _load_fixture()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{fixture['session_id']}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("".join(f"{json.dumps(event)}\n" for event in fixture["events"]))
    transcript_rows = claude_session_task_rows(
        fixture["session_id"],
        provider=fixture["provider"],
        run_id=fixture["run_id"],
    )
    stream_rows = _fold_rows(fixture, fixture["events"])
    assert len(transcript_rows) == len(stream_rows) == 4  # merged count 4 from both entrypoints
    assert _path_entities(transcript_rows) == _path_entities(stream_rows)
    assert {row.source_kind for row in transcript_rows} == {"artifact"}
    assert {row.source_reference for row in transcript_rows} == {str(transcript)}


def test_both_entrypoints_read_one_stream_share_the_identity_key_and_add_no_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The run-log read and the transcript read of one stream are the same entities, and feeding
    both streams to the shared fold answers four rows, not eight: both entrypoints call the one
    ``reconcile_task_records`` keyed by ``task_list._task_row_key`` (docs section 3)."""
    fixture = _load_fixture()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{fixture['session_id']}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("".join(f"{json.dumps(event)}\n" for event in fixture["events"]))

    run_rows = _fold_rows(fixture, fixture["events"])
    entry_rows = _fold_rows(fixture, fixture["run_log_entries"])
    transcript_rows = claude_session_task_rows(
        fixture["session_id"], provider=fixture["provider"], run_id=fixture["run_id"]
    )
    assert len(run_rows) == len(entry_rows) == len(transcript_rows) == 4
    assert _path_entities(run_rows) == _path_entities(transcript_rows)
    merged = _fold_rows(fixture, fixture["run_log_entries"] + fixture["events"])
    merged_count = len(merged)
    assert merged_count == 4  # merged count 4 when both entrypoints' streams are read together
    assert _path_entities(merged) == _path_entities(run_rows)

    # the fold both entrypoints call is the shared one, and its key is the documented identity key
    shared_fold = task_list.reconcile_task_records
    assert claude_task_rows.__globals__["reconcile_task_records"] is shared_fold
    assert claude_session_task_rows.__globals__["claude_task_rows"] is claude_task_rows
    assert shared_fold.__globals__["_task_row_key"] is task_list._task_row_key

    call_key = _row_key(fixture["run_id"], fixture["session_id"], None, "call_create_1")
    task_key = _row_key(fixture["run_id"], fixture["session_id"], "1", "call_create_1")
    assert task_key == _row_key(fixture["run_id"], fixture["session_id"], "1", "call_update_1a")
    assert call_key != task_key  # before the line confirms an id the row is keyed on the call


def test_the_same_task_ids_in_another_run_or_session_stay_separate_rows() -> None:
    """The row identity carries the run id and the session id, so the four tasks of the staged
    stream never fold into the rows of another run or session, and the transcript read - whose
    session id is the provider's own - is a separate scope from a run-log read of no session
    (docs/task-list-panel.md section 3)."""
    fixture = _load_fixture()
    events = fixture["events"]
    own_rows = _fold_rows(fixture, events)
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
    own_key = _row_key(fixture["run_id"], fixture["session_id"], "1", "call_create_1")
    other_run_key = _row_key("run_other_scope", fixture["session_id"], "1", "call_create_1")
    other_session_key = _row_key(fixture["run_id"], "sess_other_scope", "1", "call_create_1")
    assert own_key != other_run_key
    assert own_key != other_session_key
    # a run-log read of no session scopes the row on the empty session, the transcript read on
    # the provider's own session id: the same task id in them is two rows
    sessionless_key = _row_key(fixture["run_id"], "", "1", "call_create_1")
    assert own_key != sessionless_key
    run_log_rows = claude_task_rows(events, run_id=fixture["run_id"], provider=fixture["provider"])
    assert len(run_log_rows) == 4


def test_the_confirmation_line_is_read_only_from_its_exact_wording() -> None:
    """The line is read from the plain string or from the text of the blocks of a list payload
    (task_list_adapters.py:185-211): a block payload confirms its id, a wording the regex never
    matches confirms none, and an id longer than six digits is out of the bounded pattern
    (docs/task-list-panel.md section 1)."""
    block_events = [
        _tool_use_event(
            1, "call_block_payload", "TaskCreate", {"subject": "read the block payload of a result"}
        ),
        {
            "seq": 2,
            "timestamp": "2026-12-02T09:00:02.000Z",
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "call_block_payload",
                        "content": [
                            {"type": "text", "text": "Task #7 created successfully: block payload"},
                            {"type": "text", "text": "and the subject after the colon stays prose"},
                        ],
                    }
                ]
            },
        },
    ]
    rows = claude_task_rows(
        block_events,
        run_id=ADAPTER_INLINE_RUN_ID,
        session_id=ADAPTER_INLINE_SESSION_ID,
        provider=ADAPTER_INLINE_PROVIDER,
    )
    assert len(rows) == 1
    assert rows[0].task_id == "7"
    assert rows[0].title == "read the block payload of a result"
    assert rows[0].status == "unknown"  # only the id is read, the words stay prose

    unconfirmed_events = [
        _tool_use_event(
            3, "call_unconfirmed", "TaskCreate", {"subject": "a line no regex matches"}
        ),
        _tool_result_event(4, "call_unconfirmed", "Created task #8 successfully, the line differs"),
        _tool_use_event(5, "call_long_id", "TaskCreate", {"subject": "an id too long to match"}),
        _tool_result_event(6, "call_long_id", "Task #1234567 created successfully: too long"),
    ]
    unconfirmed_rows = claude_task_rows(
        unconfirmed_events,
        run_id=ADAPTER_INLINE_RUN_ID,
        session_id=ADAPTER_INLINE_SESSION_ID,
        provider=ADAPTER_INLINE_PROVIDER,
    )
    assert len(unconfirmed_rows) == 2  # neither line confirms an id, so both rows stay on the call
    assert all(row.task_id is None for row in unconfirmed_rows)
    assert all(row.status == "unknown" for row in unconfirmed_rows)
    assert all(row.raw_status == "" for row in unconfirmed_rows)


def test_a_truncated_json_task_result_raises_instead_of_answering_no_rows() -> None:
    """A payload that starts like JSON but does not parse is a truncated artifact, not prose: the
    fold raises, so the panel answers the error and never a silently empty list
    (docs/task-list-panel.md sections 1 and 5)."""
    fixture = _load_fixture()
    with pytest.raises(ValueError, match="truncated task-list payload"):
        _fold_rows(fixture, fixture["error_sequences"]["truncated_result"])


def test_a_missing_transcript_raises_with_the_config_dir_in_the_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The transcript entrypoint has no artifact to read: it names the session and the config dir
    instead of answering an empty list (docs/task-list-panel.md section 5)."""
    fixture = _load_fixture()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="no transcript under"):
        claude_session_task_rows(
            fixture["session_id"], provider=fixture["provider"], run_id=fixture["run_id"]
        )
    with pytest.raises(ValueError, match="no transcript under"):
        claude_session_task_rows("not-a-uuid-session", provider=fixture["provider"])


def test_a_malformed_transcript_line_is_an_error_not_a_skipped_row(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One malformed transcript line raises for the whole session, so no task of that session is
    silently missing from the panel (docs/task-list-panel.md section 5)."""
    fixture = _load_fixture()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    transcript = tmp_path / "projects" / "-d-n8n" / f"{fixture['session_id']}.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text('{"type": "assistant", "message": {"content": [\n')
    with pytest.raises(ValueError, match="line 1 is not valid JSON"):
        claude_session_task_rows(
            fixture["session_id"], provider=fixture["provider"], run_id=fixture["run_id"]
        )
