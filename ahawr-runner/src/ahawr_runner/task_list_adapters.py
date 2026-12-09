"""Read-only provider task adapters for the task-list panel (docs/task-list-panel.md).

A row exists only when the provider's own machine-readable record says the task exists.
For Claude Code that means the task-tool ``tool_use`` events (`TaskCreate`, `TaskGet`,
`TaskList`, `TaskUpdate`, config.py:68-72) and their `tool_result` payloads that parse
as JSON, or the session transcript artifact at
``<config>/projects/<project>/<session_id>.jsonl``. Model prose is never a record: a
result string like "Task completed" produces no row and no status (docs/task-list-panel.md
section 1), and a raw provider status word the confirmed mapping
`_CONFIRMED_STATUS_BY_RAW` in task_list.py does not confirm for the row's engine stays
`unknown`, never `completed`.  The one prose the adapter
reads is Claude Code's own confirmed creation line, whose task id folds the tool-call row
into the row of that id (`_confirmed_task_records`): the id only, never the subject or a
word on the line.  Codex has no confirmed task source: its item events name a plan item
(`todo_list` in exec JSONL, `plan` in the app-server shape, docs/codex-executor.md:128),
but no Codex stream the repository holds carries one, so `codex_task_rows` skips every plan
item with its reason logged and the stream answers unsupported; plan text or a plan payload
is never read into a row. `codex_events.py:PLAN_ITEM_TYPES` maps no plan item to a run-log
entry, so the
Codex adapter reads the raw JSONL events, not the run log.

The Hermes gateway reports a terminal status for the run, not per-task rows
(docs/task-list-panel.md:87), so `hermes_task_rows` reads a row only when a payload
carries a task list or a task-named event or role message parses to a task record: a
stream with no such payload answers unsupported.

OpenCode is the cli engine mapped by `opencode_events.py`, which names no task event, and
its staged stream tests/fixtures/opencode/run_json.jsonl carries no task record: so
`opencode_task_rows` reads a row only from an event type pinned by a fixture as a task
record, and a stream with none answers unsupported rather than empty. The fixture
tests/fixtures/opencode_task_list.json pins that unsupported path and its malformed
records that never become completed.

`claude_task_rows` works on any iterable of parsed Claude events: raw stream-json dicts
or the run-log entries written by events.py. `claude_session_task_rows` reads the session
transcript artifact for one Claude session id. `codex_task_rows` takes raw Codex JSONL
event dicts, `hermes_task_rows` takes Hermes gateway events or role messages and
`opencode_task_rows` takes the parsed OpenCode stream lines; all three return the panel
state together with its rows."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .claude_cli import config_dir, transcript_path
from .config import _TASK_TRACKING_TOOLS
from .sources import _epoch
from .task_list import (
    _STATUS_KEYS,
    TaskView,
    _is_task_record,
    _pick,
    reconcile_task_records,
)

log = logging.getLogger(__name__)

#: Claude Code's confirmed task-creation line, pinned by the staged fixture
#: tests/fixtures/claude_session/projects/-d-n8n/00000000-0000-0000-0000-000000000000.jsonl:16.
#: Only the id is read from it; the subject and any status word on the line stay prose
#: (docs/task-list-panel.md section 1).  The match is bounded: the line must start with
#: this exact wording and the id carries at most six digits.
#: shortcut: this one wording only, read from the plain-string payload or from the text of
#: the blocks of a list payload; upgrade when a fresh Claude Code export confirms another
#: wording or a confirmation the line does not start with.
_TASK_ID_CONFIRMATION_RE = re.compile(r"Task #(\d{1,6}) created successfully: ")
#: characters of a result string the confirmation check ever looks at: the line is short,
#: so scanning further is pointless and only wastes work
_PROSE_SCAN_MAX_CHARS = 200

#: A payload that starts with a brace or a bracket is meant to be a task record: when such
#: a payload does not parse it is truncated or damaged, not prose, so the read raises and
#: the panel answers error instead of an empty list (docs/task-list-panel.md sections 1, 5).
_JSON_SHAPED_PREFIX = ("{", "[")

#: The Claude event shapes the adapters read: the stream-json tool blocks and the run-log
#: entries events.py writes (kind tool_use, kind tool_result).  Every other event kind
#: carries no task record and is skipped with a logged reason.
_CLAUDE_TASK_EVENT_SHAPES = frozenset({"tool_use", "tool_result", "assistant", "user"})

#: The Codex event types that wrap an item (docs/codex-executor.md:90).
_CODEX_ITEM_EVENT_TYPES = ("item.started", "item.updated", "item.completed")
#: The Codex task source: the `todo_list` item of exec JSONL, ``items`` being [{text, completed}];
#: the item is rewritten as a whole on every update, so the last one is the state.
#: shortcut: the item fields come from the Codex exec format, no captured stream of this
#: repository carries one (docs/codex-executor.md:128); upgrade when the operator stages a capture.
_CODEX_TODO_ITEM_TYPE = "todo_list"

#: The Hermes gateway field names are a HYPOTHESIS: docs/hermes-engine.md:133 says the exact
#: gateway field names are UNKNOWN, and hermes_run.py:139 reads only output/response/content.
#: shortcut: every alias below is tried in order and an unknown name yields no row; upgrade
#: when a fresh gateway export confirms the real task-list field names.
_HERMES_TASK_EVENT_NAMES = frozenset(
    {
        "task",
        "task.created",
        "task.updated",
        "task.deleted",
        "task.cancelled",
        "task.list",
        "tasks.updated",
        "plan.updated",
    }
)
#: A task-named gateway event states the task by its verb when the payload carries no status
#: field of its own: the verbs below name the canonical status of that row, and the words
#: deleted and cancelled are confirmed for every engine by _CONFIRMED_STATUS_BY_RAW
#: (task_list.py:55-64).  shortcut: only the verbs the staged fixtures name (deleted,
#: cancelled, canceled); upgrade when a fresh gateway export names other task verbs.
_HERMES_VERB_STATUS_WORDS = {
    "deleted": "deleted",
    "cancelled": "cancelled",
    "canceled": "cancelled",
}
_HERMES_TASK_LIST_KEYS = ("tasks", "task", "todo_list", "plan", "subtasks")
_HERMES_TOOL_NAME_KEYS = ("tool", "tool_name", "name")
#: A gateway tool event carries structured arguments only under one of these keys
#: (hermes_events.py:_structured_tool_args); its `preview` command string is display text and
#: is never read as arguments. shortcut: the gateway field names are a hypothesis
#: (docs/hermes-engine.md:133), so every alias is tried; upgrade when a fresh gateway export
#: confirms the real names.
_HERMES_TOOL_ARGS_KEYS = ("args", "arguments", "input")

@dataclass
class _Provenance:
    """Where a row came from: the source kind, its reference, and the observation time.

    ``observed_at`` is what the row shows as its observation: the event time for event
    rows, the artifact mtime for artifact rows (docs/task-list-panel.md section 3).
    ``event_time_seconds`` is the time of the event the record came from, even when the
    row shows an artifact mtime, so the fold orders records by the events themselves and
    the run-log and transcript paths of the same events fold in the same order."""

    kind: str
    reference: str
    observed_at: float | None
    event_time_seconds: float | None = None


def _task_records(content: Any) -> list[dict[str, Any]]:
    """The task records inside a tool-result payload, empty when the payload is not readable.

    Readable means JSON: an object with a ``task`` or ``tasks`` field, a list of task
    objects, or an object that itself carries task fields. Plain text ("Task #1 created
    successfully") is not a record, so no status can come from it (docs/task-list-panel.md
    section 1); only the task id of the confirmed creation line is read from it, by
    ``_confirmed_task_records``.  A payload that starts like JSON but does not parse is a
    truncated artifact, not prose: it raises so the panel answers error and never a silent
    empty list (docs/task-list-panel.md sections 1 and 5)."""
    payload = content
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            if payload.strip().startswith(_JSON_SHAPED_PREFIX):
                log.debug("task payload is JSON-shaped but does not parse: %r", payload)
                raise ValueError(f"truncated task-list payload: {exc}") from exc
            return []
    if isinstance(payload, dict):
        nested = payload.get("task") if payload.get("task") is not None else payload.get("tasks")
        if nested is not None:
            return _task_records(nested)
        return [payload] if _is_task_record(payload) else []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict) and _is_task_record(item)]
    return []


def _confirmed_task_records(content: Any) -> list[dict[str, Any]]:
    """One record with the task id of the confirmed creation line, empty for any other text.

    Only the id is taken: the subject after the colon and every status-like word on the
    line are ignored, so prose never supplies a status (docs/task-list-panel.md section
    1).  The payload is the plain string the run log and the session transcript carry, or
    the list of content blocks a stream-json tool result writes: only a block of type
    "text" holds prose, every other block carries no line to read.  The scan is bounded to
    the leading _PROSE_SCAN_MAX_CHARS characters of each payload and the id is a run of at
    most six digits.  shortcut: a task id the line does not confirm yields no record,
    leaving the row keyed by the tool call with task_id None and status unknown; upgrade
    when a Claude Code export confirms another wording."""
    if isinstance(content, str):
        payloads = [content]
    elif isinstance(content, list):
        payloads = [
            str(block["text"])
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        ]
    else:
        payloads = []
    for payload in payloads:
        match = _TASK_ID_CONFIRMATION_RE.match(payload[:_PROSE_SCAN_MAX_CHARS])
        if match:
            return [{"task_id": match.group(1)}]
    return []


def _record_with_provenance(
    record: dict[str, Any], provenance: _Provenance, event_id: str
) -> dict[str, Any]:
    """The raw record stamped with its merge key and the provenance of the row it opens.

    `event_id` keys the merge when the record carries no task id of its own, so one event
    read twice folds into one row (docs/task-list-panel.md section 3).  An event with no
    seq or id is keyed by its position, so exact duplicate deliveries of such an event are
    not folded; upgrade when every provider stamps an event id on its events."""
    keyed = dict(record)
    keyed["event_id"] = event_id or provenance.reference
    keyed["source_kind"] = provenance.kind
    keyed["source_reference"] = provenance.reference
    keyed["observed_at"] = provenance.observed_at
    keyed["event_time_seconds"] = provenance.event_time_seconds
    return keyed


def _task_tool_uses(event: dict[str, Any]) -> list[dict[str, Any]]:
    """The task-tool calls in one event, in stream-json shape or run-log shape."""
    if event.get("kind") == "tool_use":
        return [
            {
                "id": str(event.get("id", "")),
                "name": str(event.get("name", "")),
                "input": event.get("input"),
            }
        ]
    if event.get("type") == "assistant":
        blocks = (event.get("message") or {}).get("content") or []
        return [
            {
                "id": str(block.get("id", "")),
                "name": str(block.get("name", "")),
                "input": block.get("input"),
            }
            for block in blocks
            if isinstance(block, dict) and block.get("type") in ("tool_use", "server_tool_use")
        ]
    return []


def _task_result_contents(event: dict[str, Any], call_ids: set[str]) -> list[tuple[str, Any]]:
    """``(tool call id, result payload)`` for the tool calls whose ids are in ``call_ids``."""
    if event.get("kind") == "tool_result":
        call_id = str(event.get("id", ""))
        if call_id not in call_ids:
            return []
        payload = event.get("text") if event.get("text") is not None else event.get("content")
        return [(call_id, payload)]
    if event.get("type") == "user":
        content = (event.get("message") or {}).get("content")
        blocks = content if isinstance(content, list) else [content]
        return [
            (str(block.get("tool_use_id", "")), block.get("content"))
            for block in blocks
            if isinstance(block, dict)
            and block.get("type") == "tool_result"
            and str(block.get("tool_use_id", "")) in call_ids
        ]
    return []


def _event_provenance(
    event: dict[str, Any], index: int, artifact: _Provenance | None
) -> _Provenance:
    """Row provenance: the event ``seq`` and ``t`` for events, the artifact path and its mtime."""
    stamp = event.get("t") if event.get("t") is not None else event.get("timestamp")
    observed = _epoch(stamp) if stamp is not None else None
    if artifact is not None:
        # docs/task-list-panel.md section 3: an artifact row is observed at the file's mtime
        event_time = observed if observed is not None else artifact.event_time_seconds
        if event_time is None:
            event_time = artifact.observed_at
        return _Provenance(
            artifact.kind,
            artifact.reference,
            artifact.observed_at or observed,
            event_time,
        )
    seq = event.get("seq")
    if seq is None:
        seq = event.get("tool_use_id") or event.get("id") or index
    return _Provenance("event", str(seq), observed, observed)


def claude_task_rows(
    events: Iterable[dict[str, Any]],
    *,
    run_id: str = "",
    session_id: str = "",
    provider: str = "",
    engine: str = "claude",
    artifact: _Provenance | None = None,
) -> list[TaskView]:
    """The panel rows for the task records in a Claude event stream or run log.

    Only task-tool calls and JSON task payloads become rows; a task tool that answered
    in prose yields nothing unless the line is the confirmed creation line, whose task id
    re-keys the row the tool call opened.  The records the stream yields fold through the
    shared ``reconcile_task_records``, in the order the provider reported them; a call
    read a second time folds into the row it already opened, so re-processing one stream
    answers the same rows.  An event of a kind the adapter does not read, and a call of a
    tool that is not a task tool, are skipped with a logged reason."""
    task_records: list[dict[str, Any]] = []
    call_ids: set[str] = set()
    for index, event in enumerate(events, start=1):
        if not isinstance(event, dict):
            log.debug("run %r: event %d is not an object, skipped", run_id, index)
            continue
        event_kind = str(event.get("kind") or event.get("type") or "")
        if event_kind not in _CLAUDE_TASK_EVENT_SHAPES:
            log.debug(
                "run %r: event %d of kind %r carries no task record, skipped",
                run_id,
                index,
                event_kind,
            )
            continue
        provenance = _event_provenance(event, index, artifact)
        for call in _task_tool_uses(event):
            if call["name"] not in _TASK_TRACKING_TOOLS:
                log.debug(
                    "run %r: tool call %r of tool %r is not a task tool, skipped",
                    run_id,
                    call["id"],
                    call["name"],
                )
                continue
            call_ids.add(call["id"])
            if isinstance(call["input"], dict) and _is_task_record(call["input"]):
                task_records.append(
                    _record_with_provenance(call["input"], provenance, call["id"])
                )
        for call_id, content in _task_result_contents(event, call_ids):
            # a prose answer carries no status: the confirmed creation line gives the task
            # id, so the row opened by the tool call is re-keyed to it and a later update
            # with its own call id folds into the same row; a line that confirms no id
            # leaves the row on the call key, task_id None and status unknown
            for record in _task_records(content) or _confirmed_task_records(content):
                task_records.append(_record_with_provenance(record, provenance, call_id))
    return reconcile_task_records(
        task_records,
        engine=engine,
        provider=provider,
        run_id=run_id,
        session_id=session_id,
    )


def _transcript_lines(path: Path) -> Iterable[dict[str, Any]]:
    """One parsed event per transcript line; a malformed line is an error, not a skipped row
    (docs/task-list-panel.md section 1)."""
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                message = f"Claude transcript {path}: line {number} is not valid JSON"
                raise ValueError(message) from exc
            if isinstance(event, dict):
                yield event


def claude_session_task_rows(
    claude_session_id: str,
    *,
    provider: str = "",
    run_id: str = "",
    engine: str = "claude",
) -> list[TaskView]:
    """Rows from the session transcript artifact of one Claude Code session.

    Raises ValueError when the transcript is missing or a line is malformed: the panel
    answers with the error, never with an empty list (docs/task-list-panel.md section 5)."""
    path = transcript_path(claude_session_id)
    if path is None:
        raise ValueError(f"Claude session {claude_session_id}: no transcript under {config_dir()}")
    provenance = _Provenance("artifact", str(path), path.stat().st_mtime)
    return claude_task_rows(
        _transcript_lines(path),
        run_id=run_id,
        session_id=claude_session_id,
        provider=provider,
        engine=engine,
        artifact=provenance,
    )


TaskSourceState = Literal["supported", "unsupported"]


@dataclass(frozen=True)
class TaskSourceResult:
    """The panel answer for one engine event stream: the source state and its rows.

    ``state`` is ``supported`` when the stream carries a confirmed task-list source
    (the rows can then be empty, which is the empty state of docs/task-list-panel.md
    section 5), and ``unsupported`` when it carries no task record at all: unsupported
    is never shown as an empty list."""

    state: TaskSourceState
    rows: list[TaskView]


def codex_task_rows(
    events: Iterable[dict[str, Any]],
    *,
    run_id: str = "",
    session_id: str = "",
    provider: str = "",
    engine: str = "codex",
) -> TaskSourceResult:
    """The panel state and rows for one Codex stream: raw JSONL events or run-log entries.

    The Codex task list is the `todo_list` item (``items``: text and completed), rewritten as a
    whole on every update, so the last one is the state; a stream with no such item is
    unsupported, never empty, and no row is read from plan prose (docs/task-list-panel.md
    sections 1 and 5)."""
    found: tuple[int, dict[str, Any], list[dict[str, Any]]] | None = None
    for index, event in enumerate(events, start=1):
        if not isinstance(event, dict):
            log.debug("run %r: event %d wraps no item, skipped", run_id, index)
            continue
        if event.get("kind") == "tool_use" and event.get("name") == _CODEX_TODO_ITEM_TYPE:
            items = _tool_arguments(event.get("input")).get("items")
            found = (index, event, _todo_records(items))
            continue
        if event.get("type") not in _CODEX_ITEM_EVENT_TYPES:
            log.debug("run %r: event %d wraps no item, skipped", run_id, index)
            continue
        item = event.get("item")
        if not isinstance(item, dict) or item.get("type") != _CODEX_TODO_ITEM_TYPE:
            log.debug("run %r: event %d carries no todo_list item, skipped", run_id, index)
            continue
        found = (index, event, _todo_records(item.get("items")))
    return _latest_todo_rows(
        found, engine=engine, provider=provider, run_id=run_id, session_id=session_id
    )


#: The todo tools of the engines whose task list is a todo list: OpenCode `todowrite`, Hermes `todo`
#: (arguments {"todos": [{id, content, status, priority}]}) and the Codex `todo_list` item
#: ({"items": [{text, completed}]}). Their words pending, in_progress, completed and cancelled are
#: confirmed words of the mapping in task_list.py.
_OPENCODE_TODO_TOOL = "todowrite"
_HERMES_TODO_TOOL = "todo"
_TODO_TITLE_KEYS = ("content", "text", "step", "title")
_OPENCODE_TOOL_EVENT_TYPES = ("tool", "tool_use", "tool_call")


def _todo_records(items: Any) -> list[dict[str, Any]]:
    """The task records of one todo list; an item with no text is skipped and an item without an
    id is numbered by its place in the list."""
    if not isinstance(items, list):
        return []
    records: list[dict[str, Any]] = []
    for position, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        title = _pick(item, _TODO_TITLE_KEYS)
        if not title:
            continue
        status = item.get("status")
        if status is None and isinstance(item.get("completed"), bool):
            status = "completed" if item["completed"] else "pending"
        record: dict[str, Any] = {"task_id": str(item.get("id") or position), "title": str(title)}
        if status is not None:
            record["status"] = str(status)
        if item.get("priority") is not None:
            record["priority"] = item["priority"]
        records.append(record)
    return records


def _tool_arguments(value: Any) -> dict[str, Any]:
    """The arguments of a tool call as an object; a JSON text is parsed, anything else gives {}."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {}
    return value if isinstance(value, dict) else {}


def _latest_todo_rows(
    found: tuple[int, dict[str, Any], list[dict[str, Any]]] | None,
    *,
    engine: str,
    provider: str,
    run_id: str,
    session_id: str,
) -> TaskSourceResult:
    """The panel answer of a stream whose todo list is rewritten as a whole on every call: the
    last list is the state (``found`` is its event index, the event and its records); no list at
    all is unsupported, never empty."""
    if found is None:
        return TaskSourceResult(state="unsupported", rows=[])
    index, event, records = found
    provenance = _event_provenance(event, index, None)
    stamped = [
        _record_with_provenance(record, provenance, f"{provenance.reference}:{position}")
        for position, record in enumerate(records)
    ]
    rows = reconcile_task_records(
        stamped, engine=engine, provider=provider, run_id=run_id, session_id=session_id
    )
    return TaskSourceResult(state="supported", rows=rows)


def _hermes_tool_calls(event: dict[str, Any]) -> list[dict[str, Any]]:
    """The tool calls one Hermes event reports: a role event's list, or one gateway tool event.

    A gateway tool event names the tool and carries arguments only when it names them under
    one of _HERMES_TOOL_ARGS_KEYS; a `preview` command string is display text, so a tool event
    with only a preview yields no row (docs/task-list-panel.md section 1)."""
    calls = event.get("tool_calls")
    if isinstance(calls, list):
        return [call for call in calls if isinstance(call, dict)]
    tool_name = str(_pick(event, _HERMES_TOOL_NAME_KEYS) or "")
    if tool_name:
        return [{"name": tool_name, "args": _pick(event, _HERMES_TOOL_ARGS_KEYS)}]
    return []


def _hermes_event_status_word(event: dict[str, Any]) -> str:
    """The status word the verb of a task-named gateway event states, "" for any other event.

    The gateway names the action, not the state: ``task.deleted`` and ``task.cancelled``
    state the row's status when the payload carries no status field of its own
    (docs/task-list-panel.md section 2)."""
    event_name = str(event.get("event") or event.get("type") or "").lower()
    verb = event_name.rpartition(".")[2]
    return _HERMES_VERB_STATUS_WORDS.get(verb, "")


def _hermes_task_records(event: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    """The ``(confirmed source, task records)`` of one Hermes gateway event or role message.

    A source is confirmed when the payload carries a task list (an empty list is a
    confirmed source with no rows), when a task-named event is itself a task record, or
    when a task-tool call carries structured arguments. ``text``, ``notice``, ``output``
    and ``preview`` are prose and are never read, so nothing becomes a row from them.  A
    task record that carries no status field of its own gets its status from the verb of
    the event that named it (see _hermes_event_status_word)."""
    confirmed = False
    records: list[dict[str, Any]] = []
    for key in _HERMES_TASK_LIST_KEYS:
        payload = event.get(key)
        if payload is None:
            continue
        found = _task_records(payload)
        # an empty list is the panel's empty state, not the unsupported one
        if found or payload == []:
            confirmed = True
            records.extend(found)
    event_name = str(event.get("event") or event.get("type") or "")
    if not records and event_name in _HERMES_TASK_EVENT_NAMES:
        found = _task_records(event)
        if found:
            confirmed = True
            records.extend(found)
    for call in _hermes_tool_calls(event):
        tool_name = str(_pick(call, _HERMES_TOOL_NAME_KEYS) or "")
        if tool_name == _HERMES_TODO_TOOL:
            found = _todo_records(_tool_arguments(_pick(call, _HERMES_TOOL_ARGS_KEYS)).get("todos"))
            if found:
                confirmed = True
                records.extend(found)
            continue
        if tool_name not in _TASK_TRACKING_TOOLS:
            log.debug("gateway tool call %r is not a task tool, skipped", tool_name)
            continue
        found = _task_records(_pick(call, _HERMES_TOOL_ARGS_KEYS))
        if found:
            confirmed = True
            records.extend(found)
    status_word = _hermes_event_status_word(event)
    if status_word:
        records = [
            record if _pick(record, _STATUS_KEYS) is not None else {**record, "status": status_word}
            for record in records
        ]
    return confirmed, records


def hermes_task_rows(
    events: Iterable[dict[str, Any]],
    *,
    run_id: str = "",
    session_id: str = "",
    provider: str = "",
    engine: str = "hermes",
) -> TaskSourceResult:
    """The panel state and rows for one Hermes gateway event stream or role-message stream.

    Only a payload that carries a task list, a task-named record, or a task-tool call with
    structured arguments gives rows; the gateway's terminal run status, notice text, role
    prose and a tool ``preview`` command string give none. With no such payload the state
    is unsupported, never empty, and a status word the confirmed mapping in task_list.py
    does not confirm for the hermes engine stays ``unknown`` (docs/task-list-panel.md
    sections 1-2, 5)."""
    task_records: list[dict[str, Any]] = []
    confirmed_source = False
    for index, event in enumerate(events, start=1):
        if not isinstance(event, dict):
            log.debug("run %r: event %d is not an object, skipped", run_id, index)
            continue
        confirmed, records = _hermes_task_records(event)
        if not confirmed:
            log.debug(
                "run %r: event %r carries no task record, skipped",
                run_id,
                str(event.get("event") or event.get("type") or "no event name"),
            )
            continue
        confirmed_source = True
        provenance = _event_provenance(event, index, None)
        for entry_index, record in enumerate(records):
            task_records.append(
                _record_with_provenance(record, provenance, f"{provenance.reference}:{entry_index}")
            )
    state: TaskSourceState = "supported" if confirmed_source else "unsupported"
    return TaskSourceResult(
        state=state,
        rows=reconcile_task_records(
            task_records,
            engine=engine,
            provider=provider,
            run_id=run_id,
            session_id=session_id,
        ),
    )


def opencode_task_rows(
    events: Iterable[dict[str, Any]],
    *,
    run_id: str = "",
    session_id: str = "",
    provider: str = "",
    engine: str = "opencode",
) -> TaskSourceResult:
    """The panel state and rows for one parsed OpenCode event stream.

    The task list of OpenCode is its `todowrite` tool: every call carries the whole list in
    ``input.todos`` (content, status, priority), so the last call is the state. A stream with no
    `todowrite` call is unsupported, never empty, and nothing from a tool's prose or the run's
    result text becomes a row (docs/task-list-panel.md:90, section 5)."""
    found: tuple[int, dict[str, Any], list[dict[str, Any]]] | None = None
    for index, event in enumerate(events, start=1):
        if not isinstance(event, dict):
            log.debug("run %r: event %d is not an object, skipped", run_id, index)
            continue
        part: dict[str, Any] = event["part"] if isinstance(event.get("part"), dict) else event
        event_type = str(event.get("type") or event.get("kind") or "")
        tool = str(part.get("tool") or part.get("name") or "").lower()
        if event_type not in _OPENCODE_TOOL_EVENT_TYPES or tool != _OPENCODE_TODO_TOOL:
            log.debug("run %r: event %d is no todowrite call, skipped", run_id, index)
            continue
        state: dict[str, Any] = part["state"] if isinstance(part.get("state"), dict) else {}
        arguments = _tool_arguments(part.get("input") or state.get("input"))
        if isinstance(arguments.get("todos"), list):
            found = (index, event, _todo_records(arguments["todos"]))
    return _latest_todo_rows(
        found, engine=engine, provider=provider, run_id=run_id, session_id=session_id
    )
