"""Tests for the provider task-record normalizer (ahawr_runner/task_list.py).

Pinned against docs/task-list-panel.md: the seven canonical statuses, the rule that an
unmapped raw word is `unknown` and never `completed`, and the provenance fields that
every row must keep.  The merge tests at the end pin the one dedup fold
task_list.reconcile_task_records and its scoped _task_row_key against the regression
fixture tests/fixtures/tasklist_dedup_regression.json, and the cross-engine tests replay
the engine fixtures codex/hermes/opencode_task_list.json through their adapters and count
completed tasks from the distinct entities of board_api._panel_task_entities."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner import task_list
from ahawr_runner.board_api import _PANEL_UNCOUNTED_STATUSES, _panel_task_entities
from ahawr_runner.task_list import (
    TaskView,
    build_task_view,
    normalize_status,
    reconcile_task_records,
)
from ahawr_runner.task_list_adapters import (
    claude_task_rows,
    codex_task_rows,
    hermes_task_rows,
    opencode_task_rows,
)


def test_normalize_status_maps_each_provider_word() -> None:
    assert normalize_status("pending") == "pending"
    assert normalize_status(" Completed ") == "completed"
    assert normalize_status("success") == "completed"  # opencode ToolPart state
    assert normalize_status("canceled") == "cancelled"
    assert normalize_status("in_progress") == "in_progress"
    assert normalize_status("deleted") == "deleted"
    assert normalize_status("blocked") == "blocked"


def test_unknown_status_is_unknown_and_never_completed() -> None:
    for word in ("done", "closed", "resolved", "finished", "meh", "DONE"):
        assert normalize_status(word) == "unknown"
    assert normalize_status(None) == "unknown"
    assert normalize_status("") == "unknown"


def test_normalize_status_maps_words_per_provider_table_not_globally() -> None:
    """A synonym enters the confirmed mapping for one engine only (docs/task-list-panel.md
    section 2): "success" is the OpenCode ToolPart state word (opencode_events.py:59),
    not a claude, codex or hermes word, so it completes only for the engines whose
    fixture or schema names it and stays unknown for the others."""
    for engine in ("cli", "opencode"):
        assert normalize_status("success", engine=engine) == "completed"
    for engine in ("claude", "claude-code", "codex", "hermes"):
        assert normalize_status("success", engine=engine) == "unknown"
    # a row with no engine key falls back to every confirmed word of the mapping
    assert normalize_status("success") == "completed"


def test_confirmed_mapping_is_one_named_constant_with_no_unconfirmed_word() -> None:
    """The confirmed equivalents live in one named constant, not scattered literals: every
    entry is a raw word -> (canonical status, the engines that confirm it), and the only
    word that can reach ``completed`` is a confirmed finished state of some engine
    (docs/task-list-panel.md section 2)."""
    mapping = task_list._CONFIRMED_STATUS_BY_RAW
    canonical = {"pending", "in_progress", "completed", "blocked", "cancelled", "deleted",
                 "unknown"}
    for word, (status, engines) in mapping.items():
        assert word == word.strip().lower(), f"matching is exact after lowercase: {word}"
        assert status in canonical, f"{word} maps to the non-canonical {status}"
        assert all(engine in task_list._PANEL_ENGINES for engine in engines)
    completing = {word for word, (status, _) in mapping.items() if status == "completed"}
    assert completing == {"completed", "success"}

    # nothing unconfirmed reaches completed for any engine, and the non-finished canonical
    # states keep their own bucket instead of folding into completed
    unconfirmed = ("done", "closed", "finished", "resolved", "archived", "parked",
                   "interrupted", "failed", "error", "skipped", "wip", "todo")
    for engine in tuple(sorted(task_list._PANEL_ENGINES)) + ("",):
        for word in unconfirmed:
            assert normalize_status(word, engine=engine) == "unknown", f"{word} on {engine}"
        assert normalize_status("cancelled", engine=engine) == "cancelled"
        assert normalize_status("blocked", engine=engine) == "blocked"
    # an engine no adapter knows has no mapping of its own and falls back to every
    # confirmed word (board_api.py:1585 resolves such a name to the default engine)
    assert normalize_status("success", engine="gateway") == "completed"


def test_unconfirmed_status_stays_visible_in_the_row_and_not_dropped() -> None:
    """A raw word the mapping does not confirm is not silently dropped: the canonical
    status is ``unknown`` and the provider's own word stays in ``raw_status``, so the
    payload the panel counts from still shows it (docs/task-list-panel.md section 2)."""
    row = build_task_view({"task_id": "T016", "raw_status": "archived", "engine": "claude"})
    dumped = row.model_dump()
    assert dumped["status"] == "unknown"
    assert dumped["raw_status"] == "archived"
    bare = build_task_view({"task_id": "T016b", "status": "closed"}).model_dump()
    assert bare["status"] == "unknown"
    assert bare["raw_status"] == "closed"


def test_build_task_view_preserves_provenance_and_extra_fields() -> None:
    raw: dict[str, Any] = {
        "task_id": "T002",
        "title": "fix the panel",
        "raw_status": "done",
        "provider": "codexlocal",
        "engine": "codex",
        "run_id": "run_ab12",
        "source_kind": "event",
        "source_reference": 7,
        "owner": "worker-1",
        "dependencies": ["T001", 3],
        "created_at": 1761508800,
        "updated_at": "2026-10-26T10:00:00+00:00",
        "observed_at": 1761508801.5,
        "plan_item_type": "step",
    }
    view = build_task_view(raw)
    assert view.status == "unknown"  # "done" sounds finished, but is not in the table
    assert view.raw_status == "done"
    assert view.provider == "codexlocal"
    assert view.engine == "codex"
    assert view.run_id == "run_ab12"
    assert view.source_kind == "event"
    assert view.source_reference == "7"
    assert view.owner == "worker-1"
    assert view.dependencies == ["T001", "3"]
    assert view.created_at == datetime.fromtimestamp(
        1761508800, UTC
    ).isoformat(timespec="seconds")
    assert view.updated_at == "2026-10-26T10:00:00+00:00"
    assert view.observed_at == 1761508801.5
    assert view.provider_fields == {"plan_item_type": "step"}


def test_build_task_view_reads_the_source_ref_alias() -> None:
    view = build_task_view({"status": "completed", "source_ref": "session.jsonl"})
    assert view.status == "completed"
    assert view.source_reference == "session.jsonl"
    assert view.task_id is None
    assert view.dependencies is None
    assert view.observed_at is None


def test_build_task_view_normalizes_status_through_the_row_engine() -> None:
    """The status of a row is normalized against the mapping table of its own engine,
    while the provider's word stays untouched in ``raw_status``
    (docs/task-list-panel.md section 2)."""
    claude_row = build_task_view({"task_id": "T1", "raw_status": "success", "engine": "claude"})
    assert claude_row.status == "unknown"
    assert claude_row.raw_status == "success"
    cli_row = build_task_view({"task_id": "T2", "raw_status": "success", "engine": "cli"})
    assert cli_row.status == "completed"
    assert cli_row.raw_status == "success"


def test_each_canonical_status_word_round_trips_through_the_row() -> None:
    """Round trip of every canonical word (docs/task-list-panel.md sections 2-3): the raw
    provider word goes into the row, normalizes to its canonical status, and the raw word
    is still readable in ``raw_status`` afterwards.  A word no engine confirms comes back
    as ``unknown`` with its own spelling kept, never as ``completed``."""
    for word, expected in (
        ("pending", "pending"),
        ("in_progress", "in_progress"),
        ("blocked", "blocked"),
        ("unmapped-word", "unknown"),
        ("completed", "completed"),
        ("cancelled", "cancelled"),
    ):
        row = build_task_view(
            {"task_id": "T9", "raw_status": word, "engine": "claude"}
        ).model_dump()
        assert row["status"] == expected, f"{word} normalized to {row['status']}"
        assert row["raw_status"] == word, f"{word} dropped from raw_status"
        assert normalize_status(word, engine="claude") == expected


def test_task_row_with_no_status_field_is_unknown_not_pending() -> None:
    view = build_task_view({"task_id": "T003"})
    assert view.status == "unknown"
    assert view.raw_status == ""


def test_build_task_view_rejects_a_row_that_is_not_an_object() -> None:
    with pytest.raises(ValueError, match="expected an object"):
        build_task_view(["T001"])


def test_reconcile_folds_create_and_sparse_update_into_one_row() -> None:
    """One task id creates one row; a later record with the same id mutates it, and a
    field it does not send keeps the value already known."""
    rows = reconcile_task_records([
        {"task_id": "T1", "title": "fix the panel", "status": "pending",
         "dependencies": ["T0"], "seq": 1},
        {"task_id": "T1", "status": "completed", "seq": 2},
    ])
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == "T1"
    assert row.title == "fix the panel"  # the update carried no title
    assert row.status == "completed"
    assert row.raw_status == "completed"
    assert row.dependencies == ["T0"]


def test_reconcile_repeated_read_never_multiplies_rows() -> None:
    record = {"task_id": "T1", "title": "one", "status": "in_progress", "seq": 2}
    rows = reconcile_task_records([record, dict(record), record])
    assert len(rows) == 1
    assert rows[0].status == "in_progress"
    assert rows[0].title == "one"


def test_reconcile_last_state_wins_by_sequence_not_read_order() -> None:
    """The newest seq wins even when it is read first: the record read last (seq 1)
    must not overwrite the record with seq 3."""
    rows = reconcile_task_records([
        {"task_id": "T1", "title": "later title", "status": "completed", "seq": 3},
        {"task_id": "T1", "title": "earlier title", "status": "pending", "seq": 1},
    ])
    assert len(rows) == 1
    assert rows[0].status == "completed"
    assert rows[0].title == "later title"


def test_reconcile_timestamp_wins_when_no_sequence_is_present() -> None:
    rows = reconcile_task_records([
        {"task_id": "T1", "status": "pending", "observed_at": 5},
        {"task_id": "T1", "status": "completed", "observed_at": 9},
    ])
    assert len(rows) == 1
    assert rows[0].status == "completed"


def test_reconcile_sparse_update_read_first_keeps_every_field_it_carried() -> None:
    """A status-only update arriving before its create record keeps title, owner and
    dependencies: last-wins is per field, so a sparse update never nulls a field the
    newer record did not send, even when the records reach the panel out of order."""
    rows = reconcile_task_records([
        {"task_id": "T1", "status": "completed", "updated_at": 1761508806, "seq": 3},
        {"task_id": "T1", "title": "fix the panel", "owner": "worker-a",
         "dependencies": ["T0"], "status": "pending", "seq": 1},
    ])
    assert len(rows) == 1
    row = rows[0]
    assert row.status == "completed"
    assert row.raw_status == "completed"
    assert row.title == "fix the panel"
    assert row.owner == "worker-a"
    assert row.dependencies == ["T0"]
    assert row.updated_at == datetime.fromtimestamp(1761508806, UTC).isoformat(
        timespec="seconds"
    )
    assert row.created_at is None


def test_reconcile_re_delivered_events_answer_exactly_the_same_rows() -> None:
    """The create record and the sparse update handed over twice, three times or in any
    repeat answer byte-identical rows, provider extra fields included: a duplicate of an
    event changes nothing on the entity."""
    create = {
        "task_id": "T1", "title": "fix the panel", "description": "read the run path",
        "owner": "worker-a", "dependencies": ["T0"], "status": "pending", "seq": 1,
    }
    update = {"task_id": "T1", "status": "completed", "observed_at": 1761508806, "seq": 2}
    once = reconcile_task_records([create, update])
    twice = reconcile_task_records([create, update, create, update])
    shuffled = reconcile_task_records([create, create, update, update, create])
    assert twice == once
    assert shuffled == once
    assert twice[0].provider_fields == once[0].provider_fields


def test_reconcile_confirmed_timestamp_wins_read_before_the_update() -> None:
    """The record with the newer observed_at carries the status even when the older one
    is read last: the row is the confirmed newer event, not the last one read."""
    rows = reconcile_task_records([
        {"task_id": "T1", "status": "completed", "observed_at": 9},
        {"task_id": "T1", "status": "pending", "observed_at": 5},
    ])
    assert len(rows) == 1
    assert rows[0].status == "completed"
    assert rows[0].raw_status == "completed"


def test_reconcile_records_without_task_id_neither_merge_nor_get_a_fabricated_id() -> None:
    """Records with no stable id stay separate rows (docs/naming.md: the merge keys on
    the task id, never on the title); no id is invented from the title."""
    rows = reconcile_task_records([
        {"title": "one", "status": "pending"},
        {"title": "one", "status": "completed"},
    ])
    assert len(rows) == 2
    assert all(row.task_id is None for row in rows)
    assert all(row.title == "one" for row in rows)


def test_reconcile_identical_id_less_records_collapse_once() -> None:
    """A re-read of the same record without a task id still yields one row."""
    record = {"title": "one", "status": "pending"}
    rows = reconcile_task_records([record, dict(record)])
    assert len(rows) == 1
    assert rows[0].status == "pending"


def test_reconcile_same_task_id_in_two_runs_is_two_entities() -> None:
    """The entity key is engine, run and task id: task id 1 in run run_a1 and in run
    run_b2 stays two rows, one per run, never folded into one."""
    rows = reconcile_task_records([
        {"engine": "claude", "run_id": "run_a1", "task_id": "1",
         "title": "run a task", "status": "pending", "seq": 1},
        {"engine": "claude", "run_id": "run_b2", "task_id": "1",
         "title": "run b task", "status": "completed", "seq": 2},
    ])
    assert len(rows) == 2
    assert all(row.task_id == "1" for row in rows)
    assert {row.run_id: row.status for row in rows} == {
        "run_a1": "pending",
        "run_b2": "completed",
    }


def test_reconcile_never_merges_records_across_session_ids() -> None:
    """The same task id under two session_ids (records with no run_id) stays two rows;
    the same run_id and session_id still folds into one."""
    rows = reconcile_task_records([
        {"provider": "claude", "session_id": "sess_a", "task_id": "1",
         "status": "pending", "seq": 1},
        {"provider": "claude", "session_id": "sess_b", "task_id": "1",
         "status": "completed", "seq": 2},
        {"provider": "claude", "session_id": "sess_a", "task_id": "1",
         "status": "blocked", "seq": 3},
    ])
    assert len(rows) == 2
    assert {row.raw_status for row in rows} == {"completed", "blocked"}


def test_reconcile_identity_key_of_an_id_less_record_is_the_scope_not_the_title() -> None:
    """Task T030 acceptance criterion 1: the key of a record with no task id and no event id
    is its scope plus the fields that identify it, never its title, description, stamps or
    the order the records arrived in (docs/task-list-panel.md section 3)."""
    key = task_list._record_identity_key
    scope = ("claude", "anthropic", "run_a1", "sess_a")
    first = key(
        scope,
        {"title": "one", "description": "read the run path", "status": "pending",
         "created_at": 1, "updated_at": 2, "observed_at": 3, "seq": 1},
    )
    again = key(scope, {"title": "two", "status": "pending", "updated_at": 9, "seq": 7})
    assert first == again
    assert "one" not in first
    assert "read the run path" not in first
    other_session = key(("claude", "anthropic", "run_a1", "sess_b"), {"status": "pending"})
    assert first != other_session


def test_reconcile_id_less_records_of_two_sessions_are_two_rows() -> None:
    """The fallback key of a record with no task id is scoped like every other key: the same
    id-less record reported in two sessions is two rows, never one (task T030)."""
    record = {"title": "one", "status": "pending", "observed_at": 1}
    rows = reconcile_task_records([
        dict(record, session_id="sess_a"),
        dict(record, session_id="sess_b"),
    ])
    assert len(rows) == 2
    assert all(row.task_id is None for row in rows)
    assert {row.provider_fields["session_id"] for row in rows} == {"sess_a", "sess_b"}


def test_reconcile_id_less_record_read_twice_with_newer_stamps_is_one_row() -> None:
    """Replay idempotency of the fallback path (task T030, acceptance criterion 2): a record
    read again with a newer observed stamp and a newer seq still answers one row."""
    rows = reconcile_task_records(
        [
            {"status": "pending", "owner": "worker-a", "observed_at": 1},
            {"status": "pending", "owner": "worker-a", "observed_at": 9, "seq": 5},
        ],
        engine="claude",
        provider="anthropic",
    )
    assert len(rows) == 1
    assert rows[0].status == "pending"
    assert rows[0].owner == "worker-a"


def test_reconcile_unknown_status_never_folds_into_completed() -> None:
    """A record with no status and a record with an unconfirmed provider word fold into one
    row whose status is unknown, the provider's own word kept in raw_status (task T030,
    acceptance criterion 3)."""
    rows = reconcile_task_records([
        {"task_id": "T1", "title": "quiet task", "status": "archived", "seq": 1},
        {"task_id": "T1", "title": "quiet task", "seq": 2},
    ])
    assert len(rows) == 1
    assert rows[0].status == "unknown"
    assert rows[0].raw_status == "archived"


def test_reconcile_old_dedup_path_stays_reachable_with_the_gate_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The identity fold is gated on `_DEDUP_BY_TASK_IDENTITY`: off, the pre-T030 path answers
    one row per record keyed on the record's exact contents, so the create and the update of
    one task id are two rows again; on, they fold into the one entity (task T030)."""
    records = [
        {"task_id": "T1", "title": "one", "status": "pending", "seq": 1},
        {"task_id": "T1", "status": "completed", "seq": 2},
    ]
    monkeypatch.setattr(task_list, "_DEDUP_BY_TASK_IDENTITY", False)
    rows = reconcile_task_records(records)
    assert len(rows) == 2
    assert [row.task_id for row in rows] == ["T1", "T1"]
    assert [row.status for row in rows] == ["pending", "completed"]
    monkeypatch.setattr(task_list, "_DEDUP_BY_TASK_IDENTITY", True)
    rows = reconcile_task_records(records)
    assert len(rows) == 1
    assert rows[0].status == "completed"


def test_reconcile_same_event_id_read_by_two_paths_is_one_row() -> None:
    """Replay through the identity key: the run-log read and the artifact read of one event
    carry different stamps but the same task id and event id, and still answer one row."""
    rows = reconcile_task_records(
        [
            {"task_id": "T1", "title": "one", "status": "pending", "event_id": "evt-1",
             "seq": 1, "observed_at": 100},
            {"task_id": "T1", "status": "completed", "event_id": "evt-1",
             "seq": 2, "observed_at": 200},
        ],
        engine="claude",
        provider="anthropic",
        run_id="run_t030",
    )
    assert len(rows) == 1
    assert rows[0].title == "one"
    assert rows[0].status == "completed"


#: A small inline event log for the characterization tests below: one task created
#: without a task id (keyed by the tool call id), then the same task reported again with
#: an id by a second call.  Today the two records do not fold into one row: the shared
#: fold merges only records that share a key, so the panel answers two rows for one
#: task.  Recorded here so a later dedup refactor can compare its result against the
#: pinned counts.
_CHARACTERIZE_EVENTS = [
    {"kind": "tool_use", "id": "c1", "name": "TaskCreate", "t": 1,
     "input": {"subject": "one", "status": "pending"}},
    {"kind": "tool_use", "id": "c2", "name": "TaskUpdate", "t": 2,
     "input": {"task_id": "T1", "title": "one", "status": "completed"}},
    {"kind": "tool_result", "id": "c9", "t": 3, "text": "Task #1 created successfully"},
]


def test_characterize_claude_rows_answer_two_duplicate_rows_for_one_task() -> None:
    """Characterization of today's row building: a create record without a task id and a
    later update record with the id stay two rows (docs/task-list-panel.md does not pin
    the merge yet, so the counts recorded here are the baseline)."""
    rows = claude_task_rows(_CHARACTERIZE_EVENTS, run_id="rX", provider="claude")
    assert len(rows) == 2  # duplicate: the call-keyed create row and the update row
    assert [row.task_id for row in rows] == [None, "T1"]
    assert [row.status for row in rows] == ["pending", "completed"]
    assert [row.source_reference for row in rows] == ["c1", "c2"]
    assert [row.raw_status for row in rows] == ["pending", "completed"]


def test_characterize_build_task_view_row_field_shape_and_status_precedence() -> None:
    """Every row carries exactly the TaskView keys; when both status spellings arrive,
    ``raw_status`` is the provider word and the canonical status comes from it."""
    view = build_task_view({
        "task_id": "T1",
        "title": "one",
        "raw_status": "success",
        "status": "pending",
        "source_reference": "c1",
        "source_ref": "alias-never-used",
    })
    assert view.raw_status == "success"
    assert view.status == "completed"  # "success" maps to completed (opencode ToolPart)
    assert view.source_reference == "c1"  # source_reference wins over the source_ref alias
    assert view.provider_fields == {}
    assert set(view.model_dump()) == {
        "task_id", "title", "status", "raw_status", "provider", "engine", "run_id",
        "source_kind", "source_reference", "observed_at", "owner", "dependencies",
        "created_at", "updated_at", "provider_fields",
    }


#: The regression fixture of docs/task-list-panel.md: four tasks arrive as eight records
#: (TaskCreate carries title and description, TaskUpdate carries only a status), so the
#: scoped task key of the shared fold must fold them into four rows, not eight.
TASKLIST_FIXTURE = Path(__file__).parent / "fixtures" / "tasklist_dedup_regression.json"

#: The engine fixtures already staged for the adapter tests (tests/fixtures/): they hold
#: each provider's own status words, and the cross-engine tests replay them as they are.
CODEX_FIXTURE = Path(__file__).parent / "fixtures" / "codex_task_list.json"
HERMES_FIXTURE = Path(__file__).parent / "fixtures" / "hermes_task_list.json"
OPENCODE_FIXTURE = Path(__file__).parent / "fixtures" / "opencode_task_list.json"


def _fixture_payload(path: Path) -> dict[str, Any]:
    """A staged fixture as the panel reads it: purpose, events and the trap streams."""
    with path.open(encoding="utf-8") as handle:
        payload: dict[str, Any] = json.load(handle)
    return payload


def _fixture_events() -> list[dict[str, Any]]:
    """The event list of the dedup regression fixture, as the panel parses it."""
    events: list[dict[str, Any]] = _fixture_payload(TASKLIST_FIXTURE)["events"]
    return events


def test_characterize_four_task_ids_ship_eight_duplicate_create_update_records() -> None:
    """Baseline pin of the regression fixture: four task ids arrive as eight records, each
    task created with a title and updated with a status only (completed without a title),
    so a per-record row builder would answer eight rows for four tasks (docs/
    task-list-panel.md section 5); the duplicate counts are recorded here as the baseline
    the shared fold must not exceed."""
    events = _fixture_events()
    assert len(events) == 8
    by_task: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        record = event["message"]["content"][0]
        by_task.setdefault(record["input"]["task_id"], []).append(record)
    assert len(by_task) == 4
    assert all(len(pair) == 2 for pair in by_task.values())
    create, update = by_task["task-01"]
    assert create["name"] == "TaskCreate" and create["input"]["title"]
    assert update["name"] == "TaskUpdate" and "title" not in update["input"]


#: Post-fix target of T029: the shared fold answers the eight baseline records as four
#: rows, four task ids, one row per task.
def test_post_fix_target_eight_records_of_four_tasks_answer_four_rows() -> None:
    """TaskCreate and TaskUpdate are one entity: the eight records of the fixture answer
    four rows, each carrying the status of the update and the provenance of the record
    that last touched the task id (docs/task-list-panel.md section 5, the counter rule)."""
    rows = claude_task_rows(_fixture_events(), run_id="run_t011", provider="anthropic")
    assert len(rows) == 4
    assert [row.task_id for row in rows] == ["task-01", "task-02", "task-03", "task-04"]
    assert [row.status for row in rows] == ["completed"] * 4
    assert [row.raw_status for row in rows] == ["completed"] * 4
    assert [row.source_reference for row in rows] == ["2", "4", "6", "8"]
    assert all(row.engine == "claude" and row.source_kind == "event" for row in rows)


def test_sparse_update_keeps_title_and_description_of_the_create_record() -> None:
    """The update record carries status and updated_at only: the row keeps the title of
    the create record and the description that no update ever sent, and takes the
    timestamp from the update (docs/task-list-panel.md sections 3-4)."""
    rows = {
        row.task_id: row
        for row in claude_task_rows(_fixture_events(), run_id="run_t011")
    }
    row = rows["task-01"]
    assert row.title == "Examine runs.py for CLI dispatch branch and engine registration"
    assert row.provider_fields["description"] == (
        "Read the run path for the dispatch branch and the registration call."
    )
    assert row.updated_at == datetime.fromtimestamp(1761508806, UTC).isoformat(timespec="seconds")
    assert row.created_at is None


def test_repeated_delivery_of_the_same_events_still_gives_one_row_per_task() -> None:
    """The fixture handed over twice folds by task id: sixteen records still answer four
    rows, and a duplicate of the status update changes nothing."""
    rows = claude_task_rows(_fixture_events() * 2, run_id="run_t011")
    assert len(rows) == 4
    assert {row.task_id for row in rows} == {"task-01", "task-02", "task-03", "task-04"}
    assert all(row.status == "completed" for row in rows)


def test_tool_call_and_result_of_one_operation_stay_one_row_with_the_task_id() -> None:
    """The TaskCreate call ships no task id and the JSON result of that same call names
    one: the call and its result are one operation, so the shared fold re-keys the call
    row to the task scope instead of adding a second row."""
    events: list[dict[str, Any]] = [
        {
            "kind": "tool_use",
            "id": "u1",
            "name": "TaskCreate",
            "t": 1761508800,
            "input": {"subject": "dub the trailer", "status": "pending"},
        },
        {
            "kind": "tool_result",
            "id": "u1",
            "t": 1761508806,
            "text": json.dumps({"task": {"id": "T9", "status": "in_progress"}}),
        },
    ]
    rows = claude_task_rows(events, run_id="run_t011")
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == "T9"
    assert row.title == "dub the trailer"
    assert row.status == "in_progress"
    assert row.raw_status == "in_progress"
    assert row.source_reference == "u1"


def test_several_status_changes_in_sequence_keep_the_last_status() -> None:
    """pending -> in_progress -> blocked -> completed on one task id gives one row whose
    status is the last reported word, and the title of the create record survives."""
    events: list[dict[str, Any]] = [
        {
            "kind": "tool_use",
            "id": "s1",
            "name": "TaskCreate",
            "input": {"task_id": "T2", "title": "ship the panel", "raw_status": "pending"},
        },
        {
            "kind": "tool_use",
            "id": "s2",
            "name": "TaskUpdate",
            "input": {"task_id": "T2", "raw_status": "in_progress"},
        },
        {
            "kind": "tool_use",
            "id": "s3",
            "name": "TaskUpdate",
            "input": {"task_id": "T2", "raw_status": "blocked"},
        },
        {
            "kind": "tool_use",
            "id": "s4",
            "name": "TaskUpdate",
            "input": {"task_id": "T2", "raw_status": "completed"},
        },
    ]
    rows = claude_task_rows(events, run_id="run_t011")
    assert len(rows) == 1
    assert rows[0].task_id == "T2"
    assert rows[0].status == "completed"
    assert rows[0].raw_status == "completed"
    assert rows[0].title == "ship the panel"


def test_missing_status_is_unknown_and_unmapped_word_never_completes() -> None:
    """A record with no status field is unknown, not pending, and a word the claude table
    does not name stays unknown after a later record of the same task id, while the title
    the update did not send is kept (docs/task-list-panel.md sections 2 and 5)."""
    events: list[dict[str, Any]] = [
        {
            "kind": "tool_use",
            "id": "k1",
            "name": "TaskCreate",
            "input": {"task_id": "T4", "title": "quiet task"},
        },
        {
            "kind": "tool_use",
            "id": "k2",
            "name": "TaskUpdate",
            "input": {"task_id": "T4", "raw_status": "archived"},
        },
    ]
    alone = claude_task_rows(events[:1], run_id="run_t011")
    assert len(alone) == 1
    assert alone[0].status == "unknown"
    assert alone[0].raw_status == ""
    rows = claude_task_rows(events, run_id="run_t011")
    assert len(rows) == 1
    assert rows[0].status == "unknown"
    assert rows[0].raw_status == "archived"
    assert rows[0].title == "quiet task"


def test_task_id_collision_across_runs_and_sessions_stays_separate_rows() -> None:
    """The merge key is scoped to engine, provider, run and session (docs/
    task-list-panel.md section 3): the same provider task id in another run or session is
    a separate row, while records of one run and session fold into one.  Both adapters
    reach this through the shared fold, so the fold is the one place the scope lives."""
    records: list[dict[str, Any]] = [
        {
            "task_id": "T1",
            "title": "same id",
            "raw_status": "pending",
            "event_id": "evt-1",
            "run_id": run_id,
            "session_id": session_id,
        }
        for run_id, session_id in (("run_a1", "sess_a"), ("run_b2", "sess_a"), ("run_a1", "sess_b"))
    ]
    rows = reconcile_task_records(records, engine="claude", provider="anthropic")
    assert len(rows) == 3
    # a second record of the same id inside one scope folds into that scope's row only
    rows = reconcile_task_records(
        records + [{"task_id": "T1", "raw_status": "completed", "event_id": "evt-2",
                    "run_id": "run_a1", "session_id": "sess_a"}],
        engine="claude",
        provider="anthropic",
    )
    assert len(rows) == 3
    by_scope = {
        (row.run_id, str(row.provider_fields["session_id"])): row.raw_status for row in rows
    }
    assert by_scope == {
        ("run_a1", "sess_a"): "completed",
        ("run_b2", "sess_a"): "pending",
        ("run_a1", "sess_b"): "pending",
    }
    key = task_list._task_row_key
    same_scope = key("claude", "anthropic", "run_a1", "sess_a", "T1", "evt-1")
    other_run = key("claude", "anthropic", "run_b2", "sess_a", "T1", "evt-1")
    other_session = key("claude", "anthropic", "run_a1", "sess_b", "T1", "evt-1")
    assert len({same_scope, other_run, other_session}) == 3


def test_codex_fixture_of_plan_items_builds_no_rows_from_unconfirmed_shapes() -> None:
    """Only the todo_list item with ``items`` is a Codex task list: the staged fixture holds plan
    items of other shapes (an entry list, a JSON-string plan, prose), which build no row, and a
    stream with no todo_list item at all answers unsupported, never empty
    (docs/task-list-panel.md sections 1, 4 and 5)."""
    payload = _fixture_payload(CODEX_FIXTURE)
    result = codex_task_rows(payload["events"], run_id="run_fx02", provider="openai")
    assert result.rows == []
    no_plan = codex_task_rows(payload["unsupported_events"], run_id="run_fx03", provider="openai")
    assert no_plan.state == "unsupported" and no_plan.rows == []


def test_hermes_fixture_still_normalizes_and_rejects_unconfirmed_words() -> None:
    """The staged Hermes fixture replays with the statuses its own words pin: the
    gateway records normalize to ``in_progress``, ``completed`` and ``blocked`` as
    before, the untabled words ``archived``, ``done`` and ``parked`` never reach
    ``completed``, the task the gateway deleted keeps its row as a ``deleted`` entity,
    and completed_count of the distinct entities is H2 alone."""
    payload = _fixture_payload(HERMES_FIXTURE)
    result = hermes_task_rows(
        payload["events"], run_id="run_fx28", provider="hermes-gateway"
    )
    assert result.state == "supported"
    assert len(result.rows) == 9  # H1..H8 plus the record that carries no id
    assert {row.task_id: row.status for row in result.rows if row.task_id} == {
        "H1": "in_progress",
        "H2": "completed",
        "H3": "blocked",
        "H4": "unknown",  # fixture word "archived": no entry names it for hermes
        "H5": "unknown",  # the task list shipped as a JSON string carries "done"
        "H6": "unknown",  # fixture word "parked"
        "H7": "in_progress",  # the task-tool call with structured arguments
        "H8": "deleted",  # the verb of task.deleted states the blank status field
    }
    unconfirmed = [
        row for row in result.rows if row.raw_status in ("archived", "done", "parked")
    ]
    assert len(unconfirmed) == 3
    assert all(row.status == "unknown" for row in unconfirmed)
    deleted = next(row for row in result.rows if row.task_id == "H8")
    assert deleted.status == "deleted" and deleted.raw_status == "deleted"
    entities = _panel_task_entities(result.rows)
    assert len(entities) == 8  # the idless unknown record is not a task entity
    completed_count = sum(1 for entity in entities if entity.status == "completed")
    assert completed_count == 1
    assert [entity.task_id for entity in entities if entity.status == "completed"] == ["H2"]
    unsupported = hermes_task_rows(payload["unsupported_events"])
    assert unsupported.state == "unsupported" and unsupported.rows == []


def test_opencode_fixture_answers_unsupported_with_no_completed_count() -> None:
    """The fixture's task-shaped events and the tool traps carrying ``completed`` and ``done``
    words hold no ``todowrite`` call, so they answer the unsupported marker with no rows: the
    entity list is empty and completed_count is 0."""
    payload = _fixture_payload(OPENCODE_FIXTURE)
    provenance = payload["engine_provenance"]
    result = opencode_task_rows(
        payload["events"],
        run_id=provenance["run_id"],
        provider=provenance["provider_template"],
        engine=provenance["engine"],
    )
    assert result.state == "unsupported"
    assert result.rows == []
    assert _panel_task_entities(result.rows) == []
    # the tool traps do carry the word "completed", as tool state, never as a row
    traps = [event for event in payload["events"] if event.get("type") == "tool"]
    assert traps and all(event["state"]["status"] == "completed" for event in traps)


#: T035 regression block: the five counter cases of the panel (docs/task-list-panel.md
#: sections 2 and 5).  Each case pins the live fold and then runs the same stream through
#: the pre-fix fold, `_DEDUP_BY_TASK_IDENTITY` off - the pre-T030 key of task T030 that
#: keyed a row on the exact contents of the record (task_list.py:289, `_legacy_record_key`).
#: The staged pre-change copy of the module lives at
#: reports/ahawr-tasklist-dedup-floating-panel-v1-prechange/ahawr-runner/src/ahawr_runner/;
#: its task_list.py has no gate at all, but the copy ships no events.py, sources.py or
#: config.py, so it cannot be imported on its own - the gate is the pre-fix path this file
#: can actually run.


def _fixture_task_ids() -> list[str]:
    """The distinct provider task ids of the dedup fixture, in the order they arrive."""
    ids: list[str] = []
    for event in _fixture_events():
        task_id = str(event["message"]["content"][0]["input"]["task_id"])
        if task_id not in ids:
            ids.append(task_id)
    return ids


def _panel_counts(rows: list[TaskView]) -> tuple[int, int, int]:
    """(entities, completed, total) exactly as the panel builds its "N of M completed"
    line: one entity per task id, everything but cancelled and deleted counted."""
    entities = _panel_task_entities(rows)
    completed_count = sum(1 for entity in entities if entity.status == "completed")
    total_count = sum(
        1 for entity in entities if entity.status not in _PANEL_UNCOUNTED_STATUSES
    )
    return len(entities), completed_count, total_count


def _rows_of_the_old_fold(
    events: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> list[TaskView]:
    """The same stream through the pre-T030 fold: the identity gate off, so every record
    keyed on its exact contents gets a row of its own.  The patch stays in force for the
    rest of the test, which is why the old-fold calls below share one helper call."""
    monkeypatch.setattr(task_list, "_DEDUP_BY_TASK_IDENTITY", False)
    return claude_task_rows(events, run_id="run_t011", provider="anthropic")


def test_four_provider_task_ids_answer_four_rows_and_four_of_four_entities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Four task ids arrive as create plus sparse update records: the rows equal the
    fixture's unique-id count and the counters read 4 of 4 completed, because the panel
    counts entities, not records (docs/task-list-panel.md section 2, acceptance criterion
    1).  The old fold answered eight records as eight rows, so the same stream read 4 of
    8 there."""
    events = _fixture_events()
    rows = claude_task_rows(events, run_id="run_t011", provider="anthropic")
    task_ids = _fixture_task_ids()
    assert len(task_ids) == 4
    assert len(rows) == len(task_ids)
    assert _panel_counts(rows) == (4, 4, 4)
    assert [entity.task_id for entity in _panel_task_entities(rows)] == task_ids

    old_rows = _rows_of_the_old_fold(events, monkeypatch)
    assert len(old_rows) == 8
    old_completed = sum(1 for row in old_rows if row.status == "completed")
    old_total = sum(1 for row in old_rows if row.status not in _PANEL_UNCOUNTED_STATUSES)
    assert (old_completed, old_total) == (4, 8)


def test_invocation_and_result_lines_add_no_task_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The call that ships no task id and the structured result of that same call naming
    one are one operation: four TaskCreate calls, four JSON results, a prose result and a
    non-task tool add no row beyond the four tasks.  The old fold kept the id-less call as
    its own row, so the four invocations counted as four extra tasks there."""
    events: list[dict[str, Any]] = []
    for index in range(1, 5):
        events.append(
            {
                "kind": "tool_use",
                "id": f"c{index}",
                "name": "TaskCreate",
                "t": 1761508800 + index,
                "input": {"subject": f"step {index}", "raw_status": "pending"},
            }
        )
        events.append(
            {
                "kind": "tool_result",
                "id": f"c{index}",
                "t": 1761508810 + index,
                "text": json.dumps({"task": {"id": f"T{index}", "raw_status": "completed"}}),
            }
        )
    events.append(
        {
            "kind": "tool_result",
            "id": "c1",
            "t": 1761508900,
            "text": "TaskCreate finished, nothing structured here",
        }
    )
    events.append(
        {
            "kind": "tool_use",
            "id": "x9",
            "name": "Read",
            "t": 1761508999,
            "input": {"file_path": "runs.py"},
        }
    )
    rows = claude_task_rows(events, run_id="run_t011", provider="anthropic")
    assert len(rows) == 4
    assert not [row for row in rows if row.task_id is None]
    assert [row.status for row in rows] == ["completed"] * 4
    assert _panel_counts(rows) == (4, 4, 4)

    old_rows = _rows_of_the_old_fold(events, monkeypatch)
    assert len(old_rows) == 8
    assert len({row.task_id for row in old_rows if row.task_id}) == 4


def test_replaying_the_stream_twice_leaves_the_state_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance criterion 2: the second pass of the same events leaves the rows, their
    dumps and the counters exactly as the first pass.  The old fold grew the eight records
    into eight rows for each pass, so its replayed state differs from the live one - the
    four-row assertion is what fails there."""
    once = claude_task_rows(_fixture_events(), run_id="run_t011", provider="anthropic")
    twice = claude_task_rows(
        _fixture_events() * 2, run_id="run_t011", provider="anthropic"
    )
    assert len(once) == len(twice) == 4
    assert [row.model_dump() for row in twice] == [row.model_dump() for row in once]
    assert json.dumps([row.model_dump() for row in twice], sort_keys=True) == json.dumps(
        [row.model_dump() for row in once], sort_keys=True
    )
    assert _panel_counts(twice) == _panel_counts(once) == (4, 4, 4)

    old_once = _rows_of_the_old_fold(_fixture_events(), monkeypatch)
    old_twice = _rows_of_the_old_fold(_fixture_events() * 2, monkeypatch)
    assert len(old_once) == len(old_twice) == 8
    assert len(twice) != len(old_twice)


def test_unknown_status_of_a_task_never_counts_as_completed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A status word the table does not name leaves the task unknown: the task is still an
    entity, so it enters total_count, but never completed_count - 2 of 3 for two completed
    and one untabled.  The live fold merges the untabled word into the row of the create
    record and keeps its title; the old fold split the update into its own unknown row
    without a title, seven rows for three tasks."""
    events: list[dict[str, Any]] = [
        {
            "kind": "tool_use",
            "id": "u1",
            "name": "TaskCreate",
            "seq": 1,
            "t": 1,
            "input": {"task_id": "T1", "title": "alpha", "raw_status": "pending"},
        },
        {
            "kind": "tool_use",
            "id": "u2",
            "name": "TaskUpdate",
            "seq": 2,
            "t": 2,
            "input": {"task_id": "T1", "raw_status": "completed"},
        },
        {
            "kind": "tool_use",
            "id": "u3",
            "name": "TaskCreate",
            "seq": 3,
            "t": 3,
            "input": {"task_id": "T2", "title": "beta", "raw_status": "pending"},
        },
        {
            "kind": "tool_use",
            "id": "u4",
            "name": "TaskUpdate",
            "seq": 4,
            "t": 4,
            "input": {"task_id": "T2", "raw_status": "completed"},
        },
        {
            "kind": "tool_use",
            "id": "u5",
            "name": "TaskCreate",
            "seq": 5,
            "t": 5,
            "input": {"task_id": "T3", "title": "gamma", "raw_status": "pending"},
        },
        {
            "kind": "tool_use",
            "id": "u6",
            "name": "TaskUpdate",
            "seq": 6,
            "t": 6,
            "input": {"task_id": "T3", "raw_status": "done"},
        },
        {
            "kind": "tool_result",
            "id": "u2",
            "seq": 7,
            "t": 7,
            "content": {"status": "archived", "note": "a status with no task id"},
        },
    ]
    rows = claude_task_rows(events, run_id="run_t011", provider="anthropic")
    assert len(rows) == 4  # three tasks plus the record that carries no id
    entities, completed_count, total_count = _panel_counts(rows)
    assert entities == 3
    assert completed_count == 2
    assert total_count == 3
    unknown = next(row for row in rows if row.task_id == "T3")
    assert unknown.status == "unknown"
    assert unknown.raw_status == "done"
    assert unknown.title == "gamma"

    old_rows = _rows_of_the_old_fold(events, monkeypatch)
    assert len(old_rows) == 7
    split = [row for row in old_rows if row.task_id == "T3"]
    assert len(split) == 2
    assert not any(row.title and row.status == "unknown" for row in split)


def test_malformed_event_keeps_the_fields_the_create_record_already_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A truncated JSON input, its prose result and an update naming only the task id add
    nothing that erases the create record: the row of task-01 keeps the title, the
    description and the completed status.  A truncated result of a known task call is
    reported as truncated rather than folded into a half row.  The old fold kept the create
    record and the update apart, so its completed row carried neither title nor
    description - nine rows for four tasks."""
    events = _fixture_events() + [
        {
            "kind": "tool_use",
            "id": "m1",
            "name": "TaskUpdate",
            "seq": 9,
            "t": 1761508900,
            "input": '{"task_id": "task-01", "raw_status": "comple',
        },
        {
            "kind": "tool_result",
            "id": "m2",
            "seq": 10,
            "t": 1761508901,
            "content": "TaskUpdate task-01 status completed",
        },
        {
            "kind": "tool_use",
            "id": "m3",
            "name": "TaskUpdate",
            "seq": 11,
            "t": 1761508902,
            "input": {"task_id": "task-01"},
        },
    ]
    rows = claude_task_rows(events, run_id="run_t011", provider="anthropic")
    assert len(rows) == 4
    row = next(row for row in rows if row.task_id == "task-01")
    assert row.status == "completed"
    assert row.title == "Examine runs.py for CLI dispatch branch and engine registration"
    assert row.provider_fields["description"] == (
        "Read the run path for the dispatch branch and the registration call."
    )

    truncated: list[dict[str, Any]] = [
        {
            "kind": "tool_use",
            "id": "q1",
            "name": "TaskCreate",
            "seq": 1,
            "t": 1,
            "input": {"task_id": "task-05", "title": "kept title", "raw_status": "pending"},
        },
        {
            "kind": "tool_result",
            "id": "q1",
            "seq": 2,
            "t": 2,
            "content": '{"task": {"id": "task-05", "status": "complet',
        },
    ]
    with pytest.raises(ValueError, match="truncated task-list payload"):
        claude_task_rows(truncated, run_id="run_t011", provider="anthropic")

    old_rows = _rows_of_the_old_fold(events, monkeypatch)
    assert len(old_rows) == 9
    assert not any(
        row.status == "completed" and row.title and row.provider_fields.get("description")
        for row in old_rows
    )
