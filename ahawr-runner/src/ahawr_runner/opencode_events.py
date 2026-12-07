"""OpenCode run output reduced to the runner's event entries.

The mapping is the table of docs/opencode-engine.md ("Event mapping"): assistant text, reasoning,
tool calls and their results, usage records, error lines and the final answer, turned into the
kinds and fields of ``events.py``. Unparsable lines and unmapped event types are logged and
skipped, never raised (``codex_events.py:5-6``); ``engine_events.py`` has no unknown/raw
constructor, so an unmapped type is skipped rather than made generic. ``classify_failure`` below
decides the failure class of a finished run from its exit code and its error events.

shortcut: the types and the nested parts are pinned by the emitter of the pin 1.19.6 quoted in
docs/opencode-engine.md, "Event mapping"; the alias rows message, assistant, thinking, tool_call,
tool_result, tool_output, usage, tokens, token_usage and finish name no line that pin writes.
"""

from __future__ import annotations

import json
import logging
import signal
import time
from collections.abc import Iterable
from typing import Any

from .engine_events import CONTEXT_OVERFLOW, PERMANENT, TRANSIENT, _count, _text_of
from .events import _tool_input

log = logging.getLogger(__name__)

# The runner kind of each OpenCode event type (docs/opencode-engine.md "Event mapping").
RUNNER_KIND_BY_TYPE: dict[str, str] = {
    "text": "text",
    "message": "text",
    "assistant": "text",
    "reasoning": "thinking",
    "thinking": "thinking",
    "tool": "tool_use",
    "tool_use": "tool_use",
    "tool_call": "tool_use",
    "tool_result": "tool_result",
    "tool_output": "tool_result",
    "usage": "step",
    "step-finish": "step",  # the end of one model request, with its token counts
    "tokens": "step",
    "token_usage": "step",
    "error": "notice",
    "warning": "notice",
    "result": "result",
    "finish": "result",
}
# the start of a model request carries nothing to show: skipped without a warning
SILENT_TYPES = frozenset({"step-start", "step_start"})
# Timing of the requests in flight, keyed by message id: the start of the step, the start of its
# first generated part and the time its tools ran. A step is dropped when it finishes; the table is
# cleared past MAX_OPEN_STEPS so a stream that never finishes a step cannot grow it.
# shortcut: module state because the mapper contract is one line in, entries out; upgrade when the
# contract gives a mapper a per-run object.
MAX_OPEN_STEPS = 64
_open_steps: dict[str, dict[str, float]] = {}
# OpenCode nests the content of a message under one of these fields.
CONTENT_KEYS = ("part", "info", "message")
# OpenCode writes its JSON in camelCase (JavaScript), so every field is read both ways.
ID_KEYS = ("callID", "call_id", "id")
NAME_KEYS = ("tool", "name")
INPUT_KEYS = ("input", "arguments")
OUTPUT_KEYS = ("output", "result", "text")
MODEL_KEYS = ("model", "modelID", "model_id")
ERROR_KEYS = ("error", "message", "detail")
# ToolPart.state.status: a state that reached its end carries the result of the call.
TOOL_DONE_STATUSES = frozenset({"completed", "success"})
TOOL_ERROR_STATUSES = frozenset({"error", "failed"})

# The failure class of each error-text pattern, checked in this order: rate limit, network and 5xx
# are retried (transient), a context or token limit is its own class (docs/opencode-engine.md,
# "Failure classes"); an error line no row names is permanent. shortcut: no line of the staged
# fixtures tests/fixtures/opencode/run_json.jsonl or run_text.txt carries a rate limit, a 5xx or a
# context line, so every pattern is listed as not fixture-backed in the classifier test until the
# operator stages a captured run whose error line names one, and each row gets pinned against it.
FAILURE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("too many requests", TRANSIENT),
    ("rate limit", TRANSIENT),
    ("429", TRANSIENT),
    ("overloaded", TRANSIENT),
    # the 5xx codes OpenCode echoes in the error line, with the words of each status beside them
    ("internal server error", TRANSIENT),
    ("bad gateway", TRANSIENT),
    ("service unavailable", TRANSIENT),
    ("gateway timeout", TRANSIENT),
    ("500", TRANSIENT),
    ("502", TRANSIENT),
    ("503", TRANSIENT),
    ("504", TRANSIENT),
    ("connection", TRANSIENT),
    ("network", TRANSIENT),
    ("timed out", TRANSIENT),
    ("context window", CONTEXT_OVERFLOW),
    ("context length", CONTEXT_OVERFLOW),
    ("context overflow", CONTEXT_OVERFLOW),
    ("context limit", CONTEXT_OVERFLOW),
    ("token limit", CONTEXT_OVERFLOW),
    ("too many tokens", CONTEXT_OVERFLOW),
)

#: a run the manager stopped with SIGTERM, not one the provider failed on: OpenCode exits 143
# (128 + 15, docs/opencode-engine.md:22), and a process killed by the signal reports the signal
# number as its own code (cli_engine.py:507-509). None is the same stop when the exit is not read.
SIGTERM_STOP_CODES = frozenset({128 + signal.SIGTERM.value, -signal.SIGTERM.value})  # 143, -15
CANCELLED = "cancelled"  # the status cli_engine.py:480-482 gives a stopped run
SUCCESS_EXIT_CODE = 0  # the exit code of a finished run (cli_engine.py:43)


def map_event(raw: Any, step_number: int = 1) -> list[dict[str, Any]]:
    """Runner entries for one OpenCode output line or one parsed event.

    ``raw`` is the stdout line (text or jsonl mode) or an event object already parsed;
    ``step_number`` numbers the ``step`` entry the cli engine emits for one model request.
    Nothing raises: a line or type that is not mapped yields no entries and is logged.
    """
    if isinstance(raw, dict):
        return _entries_of(raw, step_number)
    if not isinstance(raw, str) or not raw.strip():
        log.debug("OpenCode event is not a line or an object (%s); skipped", type(raw).__name__)
        return []
    try:
        parsed: Any = json.loads(raw)
    except json.JSONDecodeError as exc:
        # text mode: OpenCode prints the answer as plain lines, so a line is assistant text;
        # a partial line of a jsonl stream takes the same fallback, recorded as a warning with
        # the parse reason instead of an exception
        log.warning("OpenCode line is not valid JSON (%s); kept as text", exc)
        return [{"kind": "text", "text": _text_of(raw)}]
    if not isinstance(parsed, dict):
        log.debug("OpenCode line is not a JSON object (%d characters); skipped", len(raw))
        return []
    return _entries_of(parsed, step_number)


def classify_failure(
    exit_code: int | None,
    error_events: Iterable[Any] = (),
) -> str | None:
    """The failure class of a finished OpenCode run: ``cancelled``, one of the classes of
    ``engine_events.py``, or None when the run did not fail.

    ``exit_code`` is the process exit code and ``error_events`` the error or warning events of the
    run, as ``map_event`` reads them (event objects or their text lines). A SIGTERM stop is
    cancelled, never a failure class, so it is decided before any error text is read
    (docs/opencode-engine.md, "Failure classes": 143 is not a failure class). An error line no row
    of ``FAILURE_PATTERNS`` names is permanent, and a clean exit with no error event is not a
    failure.
    """
    if exit_code is None or exit_code in SIGTERM_STOP_CODES:
        return CANCELLED
    texts = [_error_text(event) for event in error_events]
    for text in texts:
        for pattern, failure_class in FAILURE_PATTERNS:
            if pattern in text:
                return failure_class
    if texts or exit_code != SUCCESS_EXIT_CODE:
        return PERMANENT
    return None


def _error_text(event: Any) -> str:
    """The message of one error event: its error field, or the text the mapper left on the entry."""
    if isinstance(event, dict):
        return _text_of(_first_value(event, ERROR_KEYS) or event.get("text")).lower()
    return _text_of(event).lower()


def _content_of(event: dict[str, Any]) -> dict[str, Any]:
    """The object carrying the content: the event itself, or its nested part or message."""
    for key in CONTENT_KEYS:
        nested = event.get(key)
        if isinstance(nested, dict) and nested.get("type"):
            return nested
    return event


def _seconds(milliseconds: Any) -> float | None:
    return milliseconds / 1000 if isinstance(milliseconds, int | float) else None


def _note_timing(event: dict[str, Any], content: dict[str, Any]) -> None:
    """Remember what the timing of a step needs from the lines before its ``step-finish``."""
    key = str(content.get("messageID") or "")
    kind = content.get("type")
    if not key:
        return
    if kind in SILENT_TYPES:
        if len(_open_steps) >= MAX_OPEN_STEPS:
            _open_steps.clear()
        started = _seconds(event.get("timestamp"))
        if started is not None:
            _open_steps[key] = {"start": started, "tools": 0.0}
        return
    step = _open_steps.get(key)
    window = content.get("time") or (content.get("state") or {}).get("time")
    if step is None or not isinstance(window, dict):
        return
    begin, end = _seconds(window.get("start")), _seconds(window.get("end"))
    if kind == "tool" and begin is not None and end is not None:
        step["tools"] += max(0.0, end - begin)
    elif kind in ("text", "reasoning") and begin is not None:
        step.setdefault("first", begin)


def _entries_of(event: dict[str, Any], step_number: int) -> list[dict[str, Any]]:
    content = _content_of(event)
    _note_timing(event, content)
    kind = RUNNER_KIND_BY_TYPE.get(str(content.get("type") or ""))
    if kind is None and content.get("type") in SILENT_TYPES:
        return []
    if kind is None:
        log.warning("OpenCode event type %r is not mapped; skipped", content.get("type"))
        return []
    if kind in ("text", "thinking", "notice"):
        keys = ERROR_KEYS if kind == "notice" else OUTPUT_KEYS
        text = _text_of(_first_value(content, keys))
        return [{"kind": kind, "text": text}] if text else []
    if kind == "tool_use":
        return _tool_entries(content)
    if kind == "tool_result":
        state = _state_of(content)
        return [_tool_result(_first_text(content, ID_KEYS) or _first_text(state, ID_KEYS), state)]
    if kind == "step":
        return [_timed(_usage_step(content, step_number), event, content)]
    return [_result_entry(content)]


def _state_of(part: dict[str, Any]) -> dict[str, Any]:
    """The state of a tool part; a part that nests none is its own state."""
    state = part.get("state")
    return state if isinstance(state, dict) else part


def _tool_entries(part: dict[str, Any]) -> list[dict[str, Any]]:
    """A tool part becomes its call, plus its result when its state already carries one."""
    state = _state_of(part)
    call_id = _first_text(part, ID_KEYS) or _first_text(state, ID_KEYS)
    entries: list[dict[str, Any]] = [
        {
            "kind": "tool_use",
            "id": call_id,
            "name": _first_text(part, NAME_KEYS) or _first_text(state, NAME_KEYS) or "tool",
            "input": _tool_input(_first_value(state, INPUT_KEYS) or {}),
        }
    ]
    status = str(state.get("status") or "")
    if status in TOOL_DONE_STATUSES or status in TOOL_ERROR_STATUSES:
        entries.append(_tool_result(call_id, state, status))
    # OpenCode writes the line when the tool has finished: the call and its result carry the times
    # the tool really started and ended, so the timeline bar of the tool has its true length
    window = state.get("time")
    if isinstance(window, dict):
        begin, end = _seconds(window.get("start")), _seconds(window.get("end"))
        if begin is not None:
            entries[0]["t"] = round(begin, 3)
        if end is not None and len(entries) > 1:
            entries[1]["t"] = round(end, 3)
    return entries


def _tool_result(call_id: str, state: dict[str, Any], status: str = "") -> dict[str, Any]:
    """The outcome of a tool call: its id, whether it failed and the text OpenCode sent."""
    output = _first_value(state, OUTPUT_KEYS)
    error = state.get("error")
    return {
        "kind": "tool_result",
        "id": call_id,
        "is_error": status in TOOL_ERROR_STATUSES or bool(error),
        "text": _text_of(output if output is not None else error),
    }


def _usage_step(event: dict[str, Any], step_number: int) -> dict[str, Any]:
    """One ``step`` entry with the token counts OpenCode reports for the request."""
    usage: dict[str, Any] = event.get("usage") or event.get("tokens") or event
    if not isinstance(usage, dict):
        usage = event
    cache_raw = usage.get("cache")
    cache: dict[str, Any] = cache_raw if isinstance(cache_raw, dict) else {}
    created = usage.get("created_at") or usage.get("timestamp") or event.get("created_at")
    started = round(created, 3) if isinstance(created, int | float) else round(time.time(), 3)
    step: dict[str, Any] = {
        "kind": "step",
        "step": step_number,
        "model": _first_text(usage, MODEL_KEYS) or _first_text(event, MODEL_KEYS),
        "started": started,
        "input_tokens": _count(_first_value(usage, ("input_tokens", "input", "prompt_tokens"))),
        "cache_read_tokens": _count(cache.get("read")),
        "cache_write_tokens": _count(cache.get("write")),
        "output_tokens": _count(
            _first_value(usage, ("output_tokens", "output", "completion_tokens"))
        ),
    }
    # OpenCode counts reasoning tokens apart (usage.reasoning): the step schema has no field for
    # them, so they are not stored. shortcut: add one when the schema gains a reasoning field.
    return step


def _timed(step: dict[str, Any], event: dict[str, Any], content: dict[str, Any]) -> dict[str, Any]:
    """Speed of one request from the clock of OpenCode itself: the span from its step start to its
    step finish, less the time its tools ran. Approximate like the Codex one: the span includes
    prompt processing; the time to first token is the first text or reasoning part."""
    seen = _open_steps.pop(str(content.get("messageID") or ""), None)
    finished = _seconds(event.get("timestamp"))
    if seen is None or finished is None or finished <= seen["start"]:
        return step
    step["started"] = round(seen["start"], 3)
    step["duration_ms"] = round((finished - seen["start"]) * 1000)
    step["approximate"] = True
    first = seen.get("first")
    if first is not None and first >= seen["start"]:
        step["ttft_ms"] = round((first - seen["start"]) * 1000)
    # decode speed starts at the first token: the span before it is prompt processing
    decode_from = first if first is not None and first >= seen["start"] else seen["start"]
    generated = finished - decode_from - seen["tools"]
    # reasoning tokens are generated too: OpenCode counts them apart from the output
    tokens = content.get("tokens")
    reasoning = _count(tokens.get("reasoning")) if isinstance(tokens, dict) else 0
    produced = step["output_tokens"] + reasoning
    if generated > 0 and produced:
        step["generation_ms"] = round(generated * 1000)
        step["tokens_per_s"] = round(produced / generated, 1)
    return step


def _result_entry(event: dict[str, Any]) -> dict[str, Any]:
    """The final answer: its text, the error flag and the cost when the event carries them."""
    entry: dict[str, Any] = {
        "kind": "result",
        "subtype": str(event.get("subtype") or "success"),
        "is_error": bool(event.get("is_error") or event.get("error")),
        "text": _text_of(_first_value(event, OUTPUT_KEYS)),
    }
    cost_raw = event.get("cost_usd")
    cost = cost_raw if isinstance(cost_raw, int | float) else event.get("cost")
    if isinstance(cost, int | float):
        entry["cost_usd"] = float(cost)
    duration_ms = event.get("duration_ms")
    if isinstance(duration_ms, int):
        entry["duration_ms"] = duration_ms
    return entry


def _first_value(source: dict[str, Any], keys: tuple[str, ...]) -> Any:
    """The first of ``keys`` the object carries, or None when it carries none of them."""
    for key in keys:
        value = source.get(key)
        if value is not None:
            return value
    return None


def _first_text(source: dict[str, Any], keys: tuple[str, ...]) -> str:
    """The first of ``keys`` the object carries as a non-empty string, or the empty string."""
    for key in keys:
        value = source.get(key)
        if isinstance(value, str) and value:
            return value
    return ""
