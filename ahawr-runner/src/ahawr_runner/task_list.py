"""Normalize provider task records into the rows of the task-list panel.

The panel (docs/task-list-panel.md) reads its rows from the provider's own task events
or artifacts, never from the board plan. ``build_task_view`` turns one raw record into
a ``TaskView``: a canonical ``status`` out of the seven task-status values, the
provider's own word in ``raw_status``, provenance on every row, and every key with no
rule of its own collected in ``provider_fields``. ``reconcile_task_records`` is the one
dedup fold every adapter uses: the run-log path and the session-transcript path of the
same events answer the same task entities, so both paths funnel the records they read
through this fold and produce identical rows (docs/task-list-panel.md section 3).
Timestamp and clipping helpers come from
``sources`` and ``events``; this module defines none of its own.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel, Field

from .events import _clip
from .sources import _epoch, _iso

TaskStatus = Literal[
    "pending", "in_progress", "completed", "blocked", "cancelled", "deleted", "unknown"
]

#: The confirmed status mapping in one named constant (docs/task-list-panel.md section 2):
#: every raw provider word whose confirmed equivalent some engine's own fixture or tool
#: schema names, with the engines whose table names it.  An empty engine tuple means every
#: engine the panel knows; a word with no entry is ``unknown`` and the provider's own word
#: stays in ``raw_status``, so an unconfirmed value is visible in the payload instead of
#: dropped.  A synonym enters the mapping one engine at a time, never from the wording: the
#: finished-sounding words "done", "closed", "finished", "resolved", "archived", "parked"
#: and "interrupted" have no entry, and neither do the tool-call states "error" and
#: "failed" (opencode_events.py:60), so nothing reaches ``completed`` except the word
#: ``completed`` itself and the OpenCode ToolPart state ``success`` (opencode_events.py:59).
#: Where every entry was seen (fixture lines in tests/fixtures/, test lines in
#: tests/test_task_list_adapters.py):
#: claude_code_task_list.json: pending :35,:75 | in_progress :93,:110 | completed :147
#: | blocked :186 (the task tools, config.py:68-73) -> confirmed; archived :205,:223 and
#: "done" (:101-107 in the adapters test) -> unknown, no entry names them.
#: codex_task_list.json: no word reaches the table. The Codex adapter builds no rows at
#: all (codex_task_rows returns "unsupported", task_list_adapters.py:426), so the
#: plan words the fixture stages are never read; docs/codex-executor.md:128 still marks
#: the entry fields of `todo_list` a hypothesis.
#: hermes_task_list.json: pending :23 | in_progress :32,:108 | completed :43,:116,:131 |
#: blocked :56 -> confirmed; archived :70 and parked :88 -> unknown; the gateway field
#: names are a hypothesis, so only the words the fixtures stage are in the mapping.
#: opencode: completed and success are the ToolPart states (opencode_events.py:59),
#: cancelled marks a stopped run (opencode_events.py:97); the fixture traps "done"
#: (:41,:77) and "done-ish" (:97) in tests/fixtures/opencode_task_list.json -> unknown.
#: A freshly created task carries no status field at all: the confirmed creation line
#: yields the id only (task_list_adapters.py:374), and an empty word is unknown, not
#: pending (test_task_list.py:36-37).
_CONFIRMED_STATUS_BY_RAW: dict[str, tuple[TaskStatus, tuple[str, ...]]] = {
    "pending": ("pending", ()),
    "in_progress": ("in_progress", ()),
    "completed": ("completed", ()),
    "blocked": ("blocked", ()),
    "cancelled": ("cancelled", ()),
    "canceled": ("cancelled", ()),  # the US spelling providers also write
    "deleted": ("deleted", ()),
    "success": ("completed", ("cli", "opencode")),  # the OpenCode ToolPart state word
}

#: The engine spellings the mapping is keyed by: "cli" and "opencode" are the two spellings
#: the registry uses for the OpenCode engine, "claude-code" the run-view spelling of the
#: Claude engine (provider_registry.py:50, board_api.py:1585).  A row with no engine key,
#: or an engine name the panel does not know, has no engine table of its own and falls back
#: to every confirmed word of the mapping, never to a guess.
_PANEL_ENGINES: frozenset[str] = frozenset(
    {"claude", "claude-code", "codex", "hermes", "cli", "opencode"}
)

#: Field names the provider task records carry identity and state under: the snake_case
#: spellings are the tool schema, the camelCase aliases appear in some session
#: transcripts (docs/task-list-panel.md section 3).  ``reconcile_task_records`` reads
#: these to fill the canonical row fields, and the adapters read them to decide whether a
#: payload is a task record at all.
_ID_KEYS = ("task_id", "taskId", "id")
_TITLE_KEYS = ("title", "subject", "name")
_STATUS_KEYS = ("raw_status", "status", "state")
_DEPENDENCY_KEYS = ("dependencies", "blockedBy", "blocked_by", "blocks")
_OWNER_KEYS = ("owner", "assignee")
_CREATED_KEYS = ("created_at", "createdAt")
_UPDATED_KEYS = ("updated_at", "updatedAt")

# keys the view already carries; the rest of a raw record is opaque provider extra data.
# ``event_id`` is the merge key the adapter stamps on a record, ``event_time_seconds`` the
# event time the adapter stamps for the fold order: neither is provider data.
_VIEW_KEYS = frozenset(
    {
        "task_id",
        "title",
        "status",
        "raw_status",
        "provider",
        "engine",
        "run_id",
        "source_kind",
        "source_reference",
        "source_ref",
        "observed_at",
        "event_time_seconds",
        "owner",
        "dependencies",
        "created_at",
        "updated_at",
        "provider_fields",
        "event_id",
    }
)


class TaskView(BaseModel):
    """One normalized panel row (docs/task-list-panel.md sections 3-4).

    ``status`` is one of the seven canonical task-status values; ``raw_status`` keeps
    the provider's word exactly as it arrived.  Fields a record never carried stay
    ``None`` or empty, never an error."""

    task_id: str | None = None
    title: str = ""
    status: TaskStatus
    raw_status: str = ""
    provider: str = ""
    engine: str = ""
    run_id: str = ""
    source_kind: str = ""
    source_reference: str | None = None
    observed_at: float | None = None
    owner: str | None = None
    dependencies: list[str] | None = None
    created_at: str | None = None
    updated_at: str | None = None
    provider_fields: dict[str, Any] = Field(default_factory=dict)


def normalize_status(raw_status: Any, engine: str = "") -> TaskStatus:
    """The canonical task status of one provider status word.

    Exact match after lowercasing and trimming spaces, looked up in the confirmed mapping
    ``_CONFIRMED_STATUS_BY_RAW``: a word counts only for the engines whose entry names it,
    so a provider whose entry does not name the word gets ``unknown``, never ``completed``,
    and a row with no status field at all is unknown too (missing data is not the same as
    not started).  A row with no engine key, or an engine name the panel does not know,
    falls back to every confirmed word, never to a guess."""
    word = "" if raw_status is None else str(raw_status).strip().lower()
    entry = _CONFIRMED_STATUS_BY_RAW.get(word)
    if entry is None:
        return "unknown"
    status, confirmed_engines = entry
    name = engine.strip().lower()
    if confirmed_engines and name in _PANEL_ENGINES and name not in confirmed_engines:
        return "unknown"
    return status


def _text_or_none(value: Any) -> str | None:
    """A present field as a string, ``None`` when the provider gave no value."""
    if value is None or value == "":
        return None
    return str(value)


def _task_dependencies(value: Any) -> list[str] | None:
    """A raw ``dependencies`` field as a list of task ids, ``None`` when absent."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    return [str(value)]


def build_task_view(raw: Any) -> TaskView:
    """The normalized panel row for one provider task record.

    A field the record does not carry is simply left out (docs/task-list-panel.md
    section 3); keys with no rule go to ``provider_fields`` (section 4).  Only a row
    that is not an object at all raises."""
    if not isinstance(raw, dict):
        raise ValueError(f"task row: expected an object, got {type(raw).__name__}")
    provider_word = raw.get("raw_status")
    if provider_word is None:
        provider_word = raw.get("status")
    source = raw.get("source_reference")
    if source is None:
        # docs/task-list-panel.md section 3 names the provenance field ``source_ref``
        source = raw.get("source_ref")
    observed_at = raw.get("observed_at")
    engine = str(raw.get("engine") or "")
    return TaskView(
        task_id=_text_or_none(raw.get("task_id")),
        title=_clip(str(raw.get("title") or "")),
        status=normalize_status(provider_word, engine=engine),
        raw_status=str(provider_word or ""),
        provider=str(raw.get("provider") or ""),
        engine=engine,
        run_id=str(raw.get("run_id") or ""),
        source_kind=str(raw.get("source_kind") or ""),
        source_reference=_text_or_none(source),
        observed_at=_epoch(observed_at) if observed_at is not None else None,
        owner=_text_or_none(raw.get("owner")),
        dependencies=_task_dependencies(raw.get("dependencies")),
        created_at=_iso(raw.get("created_at")),
        updated_at=_iso(raw.get("updated_at")),
        provider_fields={
            key: value for key, value in raw.items() if key not in _VIEW_KEYS
        },
    )


#: The separator of the row identity key: engine, provider, run id and session id are
#: separate components, and provider ids contain no control characters.
_ROW_KEY_SEPARATOR = "\x1f"

#: The dedup path of the fold (task T030): True keys a row on the provider task id inside its
#: engine, provider, run and session (`_task_row_key`), False reaches the pre-T030 path where
#: one record is one row keyed on the record's exact contents with no scope.  The gate is an
#: explicit module constant because the panel has no task-list dedup key in
#: `features_defaults.json`; upgrade when the panel flag plumbing carries one.
_DEDUP_BY_TASK_IDENTITY: bool = True

#: The fields that never identify a record (task T030): a title, a description, a created or
#: updated stamp, the observed time, the event time and the arrival `seq` are state and
#: provenance, not identity.  Engine, provider, run and session are the scope, which the key
#: carries as separate components.
_NON_IDENTITY_KEYS = frozenset(
    _TITLE_KEYS + _CREATED_KEYS + _UPDATED_KEYS
    + ("description", "desc", "observed_at", "event_time_seconds", "seq")
)
_SCOPE_KEYS = ("engine", "provider", "run_id", "session_id")


def _pick(record: dict[str, Any], keys: tuple[str, ...]) -> Any:
    """The value of the first key the record carries, None when none of them is present."""
    for key in keys:
        if record.get(key) is not None:
            return record[key]
    return None


def _is_task_record(record: dict[str, Any]) -> bool:
    """True when the payload carries at least one of the fields a task record has."""
    return any(record.get(key) is not None for key in _ID_KEYS + _TITLE_KEYS + _STATUS_KEYS)


def _task_row_key(
    engine: str,
    provider: str,
    run_id: str,
    session_id: str,
    task_id: str | None,
    event_id: str,
) -> str:
    """The one task entity key: engine and provider, run and session, then the task id.

    A record that carries a provider task id is an entity by it inside its own run and
    session, so the same provider task id in a different run or session stays a separate
    row and never merges across runs (docs/task-list-panel.md section 3).  A record with
    no task id is an entity by the provider event or tool-call id it came from, so
    duplicate deliveries of one event fold into one row while records of different events
    stay separate.  A title or any other value is never used as an id."""
    parts = [engine, provider, run_id, session_id]
    parts.append(task_id if task_id is not None else event_id)
    return _ROW_KEY_SEPARATOR.join(parts)


def _record_identity_key(row_scope: tuple[str, ...], record: dict[str, Any]) -> str:
    """The key of a record that carries no task id and no event id: its scope, then the
    fields that identify it.

    The title, the description, every timestamp and the arrival `seq` stay out of the key, so
    reading one record again with a newer stamp is still one row, and the same record of two
    runs or sessions is two rows (task T030, acceptance criterion 1).
    shortcut: records that differ only in their title or description fold into one row;
    upgrade when every provider stamps an event id on the records it sends."""
    identity = {
        key: value
        for key, value in record.items()
        if key not in _NON_IDENTITY_KEYS and key not in _SCOPE_KEYS
    }
    return _ROW_KEY_SEPARATOR.join([*row_scope, "record", json.dumps(identity, sort_keys=True)])


def _legacy_record_key(record: dict[str, Any]) -> str:
    """The pre-T030 key: the record's exact contents, stamps and title included, no scope.

    Reachable only with `_DEDUP_BY_TASK_IDENTITY` set to False, so the old dedup path stays
    reachable when the identity fold has to be switched off."""
    return f"record:{json.dumps(record, sort_keys=True)}"


def _record_keys(
    record: dict[str, Any],
    row_scope: tuple[str, str, str, str],
    task_id: str | None,
    event_id: str,
) -> tuple[str, str]:
    """The (entity key, operation key) of one record, under the dedup path the gate selects.

    Under the identity fold a record is an entity by its provider task id inside its engine,
    provider, run and session, or by the event id the adapter stamps when it carries no task
    id; a record with neither is an entity by the identity fields it carries inside that same
    scope.  With the gate off the pre-T030 path answers one row per record."""
    if not _DEDUP_BY_TASK_IDENTITY:
        legacy_key = _legacy_record_key(record)
        return legacy_key, legacy_key
    if task_id is None and not event_id:
        identity_key = _record_identity_key(row_scope, record)
        return identity_key, identity_key
    task_key = _task_row_key(*row_scope, task_id, event_id)
    return task_key, _task_row_key(*row_scope, None, event_id)


def _record_order(record: dict[str, Any]) -> tuple[float, float, float]:
    """The source sequence of a record: its ``seq``, then the event's own time, then the
    observed stamp.

    The event time is stamped by every adapter (``_record_with_provenance``), so records of
    the same event fold in the same order from the run-log path and from the transcript
    artifact, whose row shows the file mtime instead of the event time."""
    seq = record.get("seq")
    event_time = record.get("event_time_seconds")
    observed = record.get("observed_at")
    return (
        _epoch(seq) if seq is not None else 0.0,
        _epoch(event_time) if event_time is not None else 0.0,
        _epoch(observed) if observed is not None else 0.0,
    )


def _entity_fields(
    record: dict[str, Any],
    task_id: str | None,
    engine: str,
    provider: str,
    run_id: str,
    session_id: str,
) -> dict[str, Any]:
    """The record with the canonical entity fields filled in from its alias keys.

    The provenance of the row (`source_kind`, `source_reference`, `observed_at`) and the
    merge key (`event_id`) are stamped on the record by the adapter and fold in like any
    other field."""
    fields = dict(record)
    for field, value in (
        ("task_id", task_id),
        ("raw_status", _pick(record, _STATUS_KEYS)),
        ("title", _pick(record, _TITLE_KEYS)),
        ("owner", _pick(record, _OWNER_KEYS)),
        ("dependencies", _pick(record, _DEPENDENCY_KEYS)),
        ("created_at", _pick(record, _CREATED_KEYS)),
        ("updated_at", _pick(record, _UPDATED_KEYS)),
        ("provider", provider),
        ("engine", engine),
        ("run_id", run_id),
    ):
        if value is not None:
            fields[field] = value
    return fields


def _merge_fields(
    row: dict[str, Any],
    orders: dict[str, tuple[float, ...]],
    fields: dict[str, Any],
    order: tuple[float, ...],
) -> None:
    """Fold one record's fields into the row, the newest record that carried a field winning.

    A field the record carries no value for is skipped, so the value known so far stays
    in place: a sparse update never drops a field the newer record did not send."""
    for field, value in fields.items():
        if value is None:
            continue
        if field not in orders or order >= orders[field]:
            row[field] = value
            orders[field] = order


def reconcile_task_records(
    records: Iterable[Any],
    *,
    engine: str = "",
    provider: str = "",
    run_id: str = "",
    session_id: str = "",
) -> list[TaskView]:
    """One panel row per task entity, created by the first record and mutated by later ones.

    This is the single dedup fold every adapter uses: the run-log path and the session
    transcript path of the same events answer the same entities through it.  A record is
    an entity by engine, provider, run and session, then by its task id (see
    ``_task_row_key``); a record with no task id is an entity by the ``event_id`` the
    adapter stamps on it; a record with neither is an entity by the identity fields it
    carries inside that scope (``_record_identity_key``), and a title, a description, a
    timestamp or the arrival order are never part of any key.  The identity fold is gated
    on ``_DEDUP_BY_TASK_IDENTITY``: set it False and the pre-T030 path, one record one row
    keyed on the record's exact contents, answers again (task T030).  The scope is the
    stream the adapter names, or the engine,
    provider, run and session fields a record carries of its own.  A record with a task id
    inserts a row; a second record with the same task id in the same run or session
    updates that row, fields it carries replace the stored ones, fields it leaves out keep
    the values known so far.  The same task id in a different run or session is a
    different row.  A record read twice adds no row and changes nothing.  When records
    arrive out of order the winner is the record with the highest ``seq``, then the
    highest event time, not the last one read: each field holds the value of the newest
    record that carried it, so an older record still supplies the title, owner or
    dependencies no newer record ever sent.

    A tool call whose payload carries no task id yet opens its row under the call id;
    once the matching result names a task id that row is re-keyed to the task scope,
    keeping one operation one entity.  ``opened_by_call`` maps a call id to the task key
    its row moved to, so re-processing the same call folds into that row instead of
    opening a second provisional one (task T013, acceptance criterion 3)."""
    merged_rows: dict[str, dict[str, Any]] = {}
    # per field the order of the last record that carried it: last wins per field, never
    # per record, so a sparse update cannot drop a field the newer record never carried
    field_order: dict[str, dict[str, tuple[float, ...]]] = {}
    opened_by_call: dict[str, str] = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError(f"task record: expected an object, got {type(record).__name__}")
        row_scope = (
            engine or str(record.get("engine") or ""),
            provider or str(record.get("provider") or ""),
            run_id or str(record.get("run_id") or ""),
            session_id or str(record.get("session_id") or ""),
        )
        task_id = _pick(record, _ID_KEYS)
        task_id = str(task_id) if task_id is not None else None
        event_id = str(record.get("event_id") or "")
        task_key, operation_key = _record_keys(record, row_scope, task_id, event_id)
        moved_key = opened_by_call.get(event_id)
        if task_id is None and moved_key in merged_rows:
            # the call opened this row already and the row moved to its task id:
            # re-processing the same call folds into it rather than starting a new one
            key = moved_key
        else:
            key = (
                operation_key
                if task_key not in merged_rows and operation_key in merged_rows
                else task_key
            )
        row = merged_rows.get(key)
        if row is None:
            row = {}
            merged_rows[key] = row
            field_order[key] = {}
        _merge_fields(
            row,
            field_order[key],
            _entity_fields(record, task_id, *row_scope),
            _record_order(record),
        )
        if task_id is not None and key != task_key:
            del merged_rows[key]
            merged_rows[task_key] = row
            field_order[task_key] = field_order.pop(key)
            opened_by_call[event_id] = task_key
    return [build_task_view(row) for row in merged_rows.values()]
