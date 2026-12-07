"""Hermes poll/result payloads reduced to the runner's event entries.

The mapping is in docs/hermes-engine.md (Result shape, Error shape, Session and continue). The
entries use the kinds and fields of `events.py`, so the dashboard shows a Hermes run the way it
shows a Claude run. A payload shape that is not mapped gets the defined fallback entry and is
logged; nothing is dropped silently.

The module stays pure: it writes nothing, reads no store and touches no process registry.
"""

from __future__ import annotations

import logging
from typing import Any

from .engine_events import CONTEXT_OVERFLOW, OTHER, PERMANENT, TRANSIENT, _count, _text_of
from .task_list import _ID_KEYS, _STATUS_KEYS, _pick
from .task_list_adapters import (
    _HERMES_TASK_EVENT_NAMES,
    _HERMES_TOOL_ARGS_KEYS,
    _hermes_task_records,
)

log = logging.getLogger(__name__)

RUNNING_ROUTES = ("running", "started", "queued", "waiting_for_approval")
TRANSIENT_HTTP_CODES = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})
FALLBACK_KIND = "notice"  # the defined entry for a payload shape that is not mapped
FALLBACK_FAILURE = (OTHER, "unknown")
ENTRY_KIND_BY_ROUTE = {
    "completed": "text",
    "failed": FALLBACK_KIND,
    "cancelled": FALLBACK_KIND,
    "canceled": FALLBACK_KIND,
    "run_not_found": FALLBACK_KIND,
    "transient_error": "retry",
    "timeout": FALLBACK_KIND,
    "restart_session": "compact",
    "start_new": "compact",
}
FAILURE_BY_HERMES_STATUS = {401: (PERMANENT, "auth_error"), 403: (PERMANENT, "auth_error")}
# None marks a shape that is not a failure. The keys are the routes of docs/hermes-engine.md.
FAILURE_BY_HERMES_ROUTE = {
    "completed": None,
    "failed": (PERMANENT, "provider_error"),
    "run_not_found": (OTHER, "run_not_found"),
    "transient_error": (TRANSIENT, "provider_error"),
    "permanent_failure": (PERMANENT, "provider_error"),
    "timeout": (TRANSIENT, "timeout"),
    "cancelled": (OTHER, "cancelled"),
    "canceled": (OTHER, "cancelled"),
    "restart_session": None,  # compression handoff routes, not failures
    "start_new": None,
    **dict.fromkeys(RUNNING_ROUTES, None),
}


def route_for(payload: dict[str, Any], http_status: int) -> str:
    """Failure class per the error rules of docs/hermes-engine.md (Evaluate Status): the status
    code, or the numeric code in the body or in the envelope statusCode when the call returned
    200. shortcut: a 4xx/5xx inside the error text is not scanned; upgrade when the gateway
    returns codes only inside the text."""
    code = str(payload.get("error_code") or payload.get("code") or "")
    if http_status == 404 or code in ("run_not_found", "not_found"):
        return "run_not_found"
    codes = [http_status]
    for key in ("statusCode", "code", "http_code"):
        value = payload.get(key)
        if isinstance(value, int):
            codes.append(value)
    if any(code in TRANSIENT_HTTP_CODES for code in codes):
        return "transient_error"
    return "permanent_failure"


def _route_of(payload: dict[str, Any], http_status: int) -> str:
    """Evaluate Status: the route field when the payload carries one, else the code rules."""
    route = str(payload.get("route") or "")
    if route:
        return route
    status = str(payload.get("status") or "")
    return route_for(payload, http_status) if status == "failed" else status


def classify_failure(payload: dict[str, Any], http_status: int | None) -> tuple[str, str] | None:
    """(failure class, runner status code) of a Hermes run, or None when it did not fail.

    `http_status` is the status of the call; when the call returned 200 the code comes from the
    body. Auth (401/403) is checked before the route, compression before the route too. A route
    that is not in the mapping of docs/hermes-engine.md is the unknown failure shape.
    """
    status = http_status if isinstance(http_status, int) else _count(payload.get("http_code"))
    matched = FAILURE_BY_HERMES_STATUS.get(status)
    if matched:
        return matched
    route = _route_of(payload, status)
    if payload.get("compression_failed"):
        return (CONTEXT_OVERFLOW, "context_overflow")
    return FAILURE_BY_HERMES_ROUTE.get(route, FALLBACK_FAILURE)


def _error_text(payload: dict[str, Any]) -> str:
    """The text one payload states as its outcome, "" when it states none.

    A boolean flag says the call failed, not what failed, so it carries no text. shortcut: the
    outcome key names are the ones the fixtures carry; a fresh gateway capture decides them."""
    for key in ("error", "message", "details", "detail"):
        value = payload.get(key)
        if value and not isinstance(value, bool):
            return _text_of(value)
    return ""


def result_entries(payload: dict[str, Any], run_id: str, poll_count: int) -> list[dict[str, Any]]:
    """Runner entries for one Hermes poll/result payload (Build Result, docs/hermes-engine.md)."""
    route = str(payload.get("route") or payload.get("status") or "")
    kind = ENTRY_KIND_BY_ROUTE.get(route, FALLBACK_KIND)
    text = _text_of(payload.get("output")) if kind == "text" else _error_text(payload)
    if kind == "retry":
        return [
            {
                "kind": "retry",
                "attempt": _count(payload.get("retry_count")),
                "max_retries": None,
                "status": _count(payload.get("http_code")) or None,
                "error": text,
                "delay_ms": None,
            }
        ]
    if kind == "compact":
        return [
            {
                "kind": "compact",
                "trigger": "handoff",
                "pre_tokens": None,
                "post_tokens": None,
                "duration_ms": None,
            }
        ]
    if route in RUNNING_ROUTES:
        log.debug("Hermes route %r has no entry: the poll was still running", route)
        return []
    if not text:
        log.warning("Hermes payload with route %r has no text; fallback entry", route)
        text = f"Hermes run {run_id}: poll {poll_count}"
    return [{"kind": kind, "text": text}]


def usage_step(
    usage: dict[str, Any], model: str, generation_ms: int = 0
) -> dict[str, Any] | None:
    """One ``step`` entry with the gateway's token totals of the run (it reports no per-request
    usage), or None when the gateway sent no tokens. ``generation_ms`` is the run's time
    outside tools: the speed is end to end (prompt processing included)."""
    input_tokens = _count(usage.get("input_tokens"))
    output_tokens = _count(usage.get("output_tokens"))
    if not (input_tokens or output_tokens):
        return None
    step: dict[str, Any] = {
        "kind": "step",
        "step": 1,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
    }
    if generation_ms > 0 and output_tokens:
        step["generation_ms"] = generation_ms
        step["tokens_per_s"] = round(output_tokens / (generation_ms / 1000), 1)
    return step


def _structured_tool_args(event: dict[str, Any]) -> dict[str, Any] | None:
    """The tool call's structured arguments, or None when the gateway event carries none.

    Only a mapping under one of the gateway argument names counts; the ``preview`` command
    string is display text and is never read as arguments."""
    for key in _HERMES_TOOL_ARGS_KEYS:
        value = event.get(key)
        if isinstance(value, dict) and value:
            return value
    return None


def _task_entity_text(event: dict[str, Any], records: list[dict[str, Any]]) -> str:
    """The run-log line a gateway task event states about the tasks it names."""
    event_name = str(event.get("event") or event.get("type") or "task event")
    parts = []
    for record in records:
        task_id = str(_pick(record, _ID_KEYS) or "")
        status = str(_pick(record, _STATUS_KEYS) or "")
        parts.append(f"{event_name} {task_id}" + (f" ({status})" if status else ""))
    return ", ".join(parts)


def _task_entity_entry(event: dict[str, Any]) -> dict[str, Any] | None:
    """The notice entry of a gateway task event, or None when it names no task entity.

    The entry carries the records under ``tasks`` with the provider task id each record came
    with, so the panel merges a ``task.updated`` onto the row ``task.created`` made instead of
    adding a second one. A record with no provider id is no entity: nothing can key a later
    update to it, so it is logged and dropped. A payload that looks like JSON but does not
    parse is truncated: the event is dropped whole, so the rows the run already knows stay
    as they are (docs/task-list-panel.md sections 1 and 3, the fold keyed on the task id)."""
    event_name = str(event.get("event") or event.get("type") or "")
    try:
        confirmed, records = _hermes_task_records(event)
    except ValueError as exc:
        log.warning("Hermes task event %r carries an unreadable task payload: %s", event_name, exc)
        return None
    if not confirmed:
        log.debug("gateway event %r carries no task record; skipped", event_name)
        return None
    keyed = [record for record in records if _pick(record, _ID_KEYS) is not None]
    if not keyed:
        log.debug(
            "gateway task event %r carries records with no provider task id; skipped", event_name
        )
        return None
    return {
        "kind": FALLBACK_KIND,
        "text": _task_entity_text(event, keyed),
        "event": event_name,
        "tasks": keyed,
    }


def live_entry(event: dict[str, Any], tool_count: int) -> dict[str, Any] | None:
    """The runner entry of one gateway live event: a tool call, its result, reasoning, or a
    task entity (``task.created`` and the other names of _HERMES_TASK_EVENT_NAMES). Other
    events have no entry.

    ``tool_count`` pairs a result with its call. ``input`` holds the tool's structured
    arguments only when the gateway event carries them: the ``preview`` command string stays
    display text, so it becomes no task record."""
    name = str(event.get("event") or "")
    if name == "tool.started":
        entry: dict[str, Any] = {
            "kind": "tool_use",
            "id": f"hermes-{tool_count}",
            "name": str(event.get("tool") or ""),
        }
        args = _structured_tool_args(event)
        if args is not None:
            entry["input"] = args
        preview = _text_of(event.get("preview"))
        if preview:
            entry["preview"] = preview  # display only: no arguments come from it
        return entry
    if name == "tool.completed":
        return {
            "kind": "tool_result",
            "id": f"hermes-{tool_count}",
            "is_error": bool(event.get("error")),
            "text": _error_text(event),
        }
    if name == "reasoning.available":
        text = _text_of(event.get("text"))
        return {"kind": "thinking", "text": text} if text else None
    if name in _HERMES_TASK_EVENT_NAMES:
        return _task_entity_entry(event)
    return None


def continue_fields(session_id: str, route: str, input_text: str) -> dict[str, Any]:
    """The body fields of the follow-up start, per the continue fields of docs/hermes-engine.md.

    The stored session id is sent when the route resumes the stored session, and never when the
    route starts a new session from a compression handoff.
    """
    fields: dict[str, Any] = {"input": input_text}
    if session_id and route in ("", "restart_session"):
        fields["session_id"] = session_id
    return fields
