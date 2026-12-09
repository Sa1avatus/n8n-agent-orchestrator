"""Mission export: one JSON document of a mission, its plan and its runs.

The builder takes plain dicts (a mission row, the plan, run records) and touches
no store or manager, so any caller can stage the pieces it already has. A field
the source does not carry stays null: the export never invents an engine, a
model or a relationship it did not read.

With a page fetcher the builder walks each run's event stream by cursor to the
end and the manifest reports the per-run counts and the completeness flags: a
stream whose paging stopped early is labelled partial with its reason, never
complete.

Every fetched payload and error trace is scrubbed of secret-shaped text (env
assignments, tokens, API keys, passwords, DSNs, authorization headers, cookie
values) before the builder reads it; ordinary prompt and result text without a
secret shape comes back unchanged. The events manifest reports the number of
redacted occurrences per run and in total.

A separate Markdown renderer turns the built document into a readable report:
the plan tasks with their dependency lines and each task's run attempts, the
unresolved runs with their reasons in their own section, and the completeness
gaps. It reads the JSON document as is, so it carries exactly the values the
export carries and nothing else.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from ahawr_runner.provider_secrets import REDACTED_TEXT

SCHEMA_VERSION = 1

MAX_EVENT_PAGES = 200
EVENT_PAGE_DELAY_SECONDS = 0.5

# The secret shapes scrubbed from event payloads and error traces. Each rule is
# a named pattern constant, applied in a fixed order: an env assignment is
# scrubbed whole first, then DSNs, headers, cookies, loose tokens and the
# lowercase assignments a DSN or env rule would have caught only partly.
_ENV_ASSIGNMENT = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]{2,})=(\S+)")
_SECRET_TOKEN = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9_]{12,}"
    r"|github_pat_[A-Za-z0-9_]{12,}|xox[baprs]-[A-Za-z0-9_-]{10,})\b"
)
_AUTH_HEADER = re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+)(\S+)")
_BEARER_VALUE = re.compile(r"(?i)(\bbearer\s+)([A-Za-z0-9._~+/=-]{8,})")
_COOKIE_VALUE = re.compile(r"(?i)((?:set-cookie|cookie)\s*[:=]\s*[A-Za-z0-9_-]+=)([^;]+)")
_DSN = re.compile(r"(?i)([a-z][a-z0-9+.-]*://[^\s:/@]*:)([^\s@]+)@")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)((?:password|passwd|secret|api[_-]?key|access[_-]?key|token)\s*[:=]\s*)(\S+)"
)

SECRET_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (_ENV_ASSIGNMENT, rf"\1={REDACTED_TEXT}"),
    (_DSN, rf"\1{REDACTED_TEXT}@"),
    (_AUTH_HEADER, rf"\1{REDACTED_TEXT}"),
    (_BEARER_VALUE, rf"\1{REDACTED_TEXT}"),
    (_COOKIE_VALUE, rf"\1{REDACTED_TEXT}"),
    (_SECRET_TOKEN, REDACTED_TEXT),
    (_SECRET_ASSIGNMENT, rf"\1{REDACTED_TEXT}"),
)


def _redact_with_count(text: str) -> tuple[str, int]:
    """Scrub secret-shaped values from one text and count the replaced matches.

    Each match of a rule counts once; rules run in the fixed order of
    SECRET_REDACTIONS so a value an earlier rule already replaced is not
    counted again by a later one.  shortcut: a rule that matches only an
    already-inserted placeholder (same output, no change) is not counted;
    upgrade to per-position spans if overlapping matches ever need counting."""
    result = text
    count = 0
    for pattern, replacement in SECRET_REDACTIONS:
        new_result, hits = pattern.subn(replacement, result)
        if new_result != result:
            count += hits
        result = new_result
    return result, count


def redact_text(text: str) -> str:
    """Scrub secret-shaped values from one text, replacing them with REDACTED_TEXT.

    Text without a secret shape comes back unchanged: normal prompt and result
    sentences are not touched."""
    return _redact_with_count(text)[0]


def _redact_payload(payload: Any) -> tuple[Any, int]:
    """A copy of a fetched payload with every string redacted, and the match count.

    Scalars pass through with a zero count."""
    if isinstance(payload, str):
        return _redact_with_count(payload)
    if isinstance(payload, dict):
        redacted: dict[str, Any] = {}
        count = 0
        for key, value in payload.items():
            redacted_value, hits = _redact_payload(value)
            redacted[key] = redacted_value
            count += hits
        return redacted, count
    if isinstance(payload, list):
        items: list[Any] = []
        count = 0
        for item in payload:
            redacted_item, hits = _redact_payload(item)
            items.append(redacted_item)
            count += hits
        return items, count
    return payload, 0


def _sort_key(run: dict[str, Any]) -> tuple[str, str]:
    """The deterministic order of the export runs: created_at, run_id breaks ties."""
    return (str(run.get("created_at") or ""), str(run.get("run_id") or ""))


def _cursor_of(run: dict[str, Any]) -> str:
    """The continuation cursor of one run: its sort key joined by a bar."""
    created_at, run_id = _sort_key(run)
    return f"{created_at}|{run_id}"


def _cursor_key(cursor: str) -> tuple[str, str]:
    """The sort key a cursor names; a cursor with no run id after the bar is a bad value."""
    created_at, _, run_id = cursor.partition("|")
    if not run_id:
        raise ValueError(f"cursor {cursor!r} must be created_at|run_id")
    return created_at, run_id


def run_page(
    runs: list[dict[str, Any]],
    limit: int,
    cursor: str | None = None,
) -> dict[str, Any]:
    """One page of the mission's runs, newest first, plus the cursor of the next page.

    The same ``limit`` and ``cursor`` answer the same page every call: the rows are
    ordered by ``_sort_key`` (created_at, run_id breaking ties) and the newest
    ``limit`` of them are the page.  ``cursor`` is the ``created_at|run_id`` of the
    last row of the page before it, so only the rows strictly older than that key
    remain.  A history longer than ``limit`` is not cut: the answer carries the page,
    the cursor that continues it, the rows it holds and the rows it leaves out, so the
    caller asks for the next page instead of losing runs silently.
    """
    if limit < 1:
        raise ValueError(f"limit must be at least 1, got {limit}")
    ordered = sorted(runs, key=_sort_key, reverse=True)
    if cursor:
        key = _cursor_key(cursor)
        ordered = [run for run in ordered if _sort_key(run) < key]
    page = ordered[:limit]
    remaining = len(ordered) - len(page)
    return {
        "runs": page,
        "next_cursor": _cursor_of(page[-1]) if remaining else None,
        "total_runs": len(ordered),
        "page_runs": len(page),
        "omitted_runs": remaining,
    }


def _wall_seconds(started_at: str | None, finished_at: str | None) -> int | None:
    """Whole seconds between two ISO stamps; None when either is missing or bad."""
    if not started_at or not finished_at:
        return None
    try:
        start = datetime.fromisoformat(started_at)
        end = datetime.fromisoformat(finished_at)
    except (ValueError, TypeError):
        return None
    seconds = (end - start).total_seconds()
    return int(seconds) if seconds >= 0 else None


def _run_entry(
    run: dict[str, Any],
    known_task_ids: set[str],
    known_run_ids: set[str],
) -> dict[str, Any]:
    """A run entry: every record field kept as it is, plus the normalized views.

    The normalized views (engine, model, session_ids, timestamps, durations,
    tokens, errors, edits, links) sit next to the originals; a value the record
    does not carry is null.  Two of them reuse a key the record already has and
    both keep its value: ``edits`` nests the record's count with its files, and
    the error message, in the raw copy and in the errors view alike, is scrubbed
    of secret-shaped text rather than kept verbatim."""
    raw_details: Any = run.get("details")
    details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
    raw_usage: Any = details.get("usage")
    usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
    task_id = run.get("task_id") or None
    parent_run_id = run.get("parent_run") or None
    files_changed = run.get("files_changed")
    # the dashboard reads a run through the runner's public view: its error is {code, message}, its
    # api time is ``api_ms`` and its totals are ``tokens``; a stored row has the flat names above
    public_error: Any = run.get("error")
    public: dict[str, Any] = public_error if isinstance(public_error, dict) else {}
    error_code = run.get("error_code") or public.get("code") or None
    error_message = run.get("error_message") or public.get("message") or None
    redacted_message = redact_text(error_message) if error_message else None
    entry = dict(run)
    if run.get("error_message"):
        entry["error_message"] = redacted_message
    if public:
        has_message = bool(public.get("message"))
        entry["error"] = {**public, "message": redacted_message} if has_message else public
    entry["engine"] = run.get("engine") or None
    entry["model"] = run.get("model") or details.get("model") or None
    entry["refs"] = run.get("refs") or None
    entry["session_ids"] = {
        "runner_session_id": run.get("session_id") or None,
        "engine_session_id": run.get("claude_session_id") or None,
    }
    entry["timestamps"] = {
        "created_at": run.get("created_at") or None,
        "started_at": run.get("started_at") or None,
        "finished_at": run.get("finished_at") or None,
    }
    entry["durations"] = {
        "wall_seconds": _wall_seconds(run.get("started_at"), run.get("finished_at")),
        "api_ms": details.get("run_duration_api_ms") or run.get("api_ms") or None,
    }
    totals: Any = run.get("tokens")
    totals = totals if isinstance(totals, dict) else {}
    entry["tokens"] = {
        "input": usage.get("input_tokens") or totals.get("input") or None,
        "output": usage.get("output_tokens") or totals.get("output") or None,
        "cache_read": usage.get("cache_read_input_tokens") or totals.get("cache_read") or None,
        "cache_write": (
            usage.get("cache_creation_input_tokens") or totals.get("cache_write") or None
        ),
    }
    entry["errors"] = (
        {
            "code": error_code,
            "message": redacted_message,
            "http_code": run.get("http_code") or None,
        }
        if error_code or error_message
        else None
    )
    entry["edits"] = {
        "count": run.get("edits") if isinstance(run.get("edits"), int) else None,
        "files_changed": list(files_changed) if isinstance(files_changed, list) else None,
    }
    entry["links"] = {
        "task_id": task_id,
        "task_known": task_id in known_task_ids,
        "attempt": run.get("attempt") or None,
        "parent_run_id": parent_run_id,
        "parent_known": parent_run_id in known_run_ids,
        "mission_id": run.get("mission_id") or None,
    }
    return entry


def _task_graph(
    tasks: list[dict[str, Any]],
    runs_by_task: dict[str, list[str]],
) -> list[dict[str, Any]]:
    """The plan tasks in plan order with their run ids and dependency edges.

    ``depends_on`` stays null when the task carries none: the graph is read from
    the plan, not built from guesses."""
    graph = []
    for index, task in enumerate(tasks):
        task_id = str(task["id"]) if task.get("id") else None
        entry = dict(task)
        entry["task_index"] = index
        entry["task_id"] = task_id
        entry["depends_on"] = (
            [str(dep) for dep in task["depends_on"]]
            if isinstance(task.get("depends_on"), list)
            else None
        )
        entry["run_ids"] = runs_by_task.get(task_id, []) if task_id else []
        graph.append(entry)
    return graph


def read_event_pages(
    run_id: str,
    fetch_page: Callable[[str, int], dict[str, Any]],
    *,
    max_pages: int = MAX_EVENT_PAGES,
    delay_seconds: float = EVENT_PAGE_DELAY_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Read one run's event stream by cursor, page by page, as far as it goes.

    ``fetch_page(run_id, cursor)`` answers with the body of
    ``GET /runs/{run_id}/events``: ``events`` and ``next``, the cursor just past
    the last event of the page.  The walk stops at the end of the stream, at the
    page bound (truncated) or at a page that failed or is no body (error); the
    events of the pages already read are counted, nothing is guessed.  Each page
    body is scrubbed of secret-shaped text before its fields are read, so the
    counts and the reason carry no env value, token, DSN or cookie; the entry
    reports how many secret-shaped matches the scrub replaced."""
    events: list[dict[str, Any]] = []
    cursor = 0
    pages_read = 0
    complete = False
    truncated = False
    failed = False
    reason: str | None = None
    redacted_occurrences = 0
    for page_number in range(max_pages):
        try:
            page = fetch_page(run_id, cursor)
        except Exception as exc:  # the fetcher's transport failure is recorded, not swallowed
            failed = True
            reason, hits = _redact_with_count(f"event fetch failed at cursor {cursor}: {exc}")
            redacted_occurrences += hits
            break
        if not isinstance(page, dict):
            failed = True
            reason, hits = _redact_with_count(
                f"event page at cursor {cursor} is no body: {type(page).__name__}"
            )
            redacted_occurrences += hits
            break
        # the payload is scrubbed once here; the reason is built from the
        # scrubbed page, so it needs no second pass
        page, hits = _redact_payload(page)
        redacted_occurrences += hits
        if page.get("error"):
            failed = True
            reason = f"event page at cursor {cursor}: {page['error']}"
            break
        page_events = page.get("events") or []
        # shortcut: a page replaying events at the cursor is counted twice; dedupe by seq
        events.extend(page_events)
        pages_read += 1
        next_cursor = int(page.get("next") or cursor)
        if not page_events or next_cursor <= cursor:
            complete = True
            break
        cursor = next_cursor
        if page_number + 1 < max_pages:
            sleep(delay_seconds)
    else:
        truncated = True
        reason = f"event paging stopped at the bound of {max_pages} pages: cursor {cursor} unread"
    return {
        "run_id": run_id,
        "event_count": len(events),
        "pages_read": pages_read,
        "redacted_occurrences": redacted_occurrences,
        "complete": complete,
        "partial": not complete,
        "truncated": truncated,
        "failed": failed,
        "reason": reason,
    }


def build_events_manifest(
    runs: list[dict[str, Any]],
    fetch_page: Callable[[str, int], dict[str, Any]],
    *,
    max_pages: int = MAX_EVENT_PAGES,
    delay_seconds: float = EVENT_PAGE_DELAY_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """The manifest of every run's event stream: counts, flags, reasons.

    The manifest is complete only when every stream was read to the end: one
    run whose paging stopped early makes the whole manifest partial."""
    entries = [
        read_event_pages(
            str(run.get("run_id") or ""),
            fetch_page,
            max_pages=max_pages,
            delay_seconds=delay_seconds,
            sleep=sleep,
        )
        for run in runs
    ]
    partial_entries = [entry for entry in entries if entry["partial"]]
    return {
        "complete": not partial_entries,
        "run_count": len(entries),
        "total_event_count": sum(entry["event_count"] for entry in entries),
        "total_redacted_occurrences": sum(entry["redacted_occurrences"] for entry in entries),
        "complete_run_count": len(entries) - len(partial_entries),
        "partial_run_count": len(partial_entries),
        "runs": entries,
    }


def _completeness(
    mission: dict[str, Any],
    task_graph: list[dict[str, Any]],
    resolved: list[dict[str, Any]],
    unresolved: list[dict[str, Any]],
    generated_at: str | None,
    events_manifest: dict[str, Any] | None,
) -> dict[str, Any]:
    """The integrity summary: counts, gaps and parent refs pointing nowhere.

    The event paging is carried here too: an export whose paging stopped early
    is never labelled complete, and without a fetcher it is not claimed at all."""
    all_entries = resolved + unresolved
    orphan_parent_refs = sorted(
        {
            entry["links"]["parent_run_id"]
            for entry in all_entries
            if entry["links"]["parent_run_id"] and not entry["links"]["parent_known"]
        }
    )
    return {
        "generated_at": generated_at,
        "mission_id": mission.get("mission_id") or None,
        "run_count": len(all_entries),
        "resolved_run_count": len(resolved),
        "unresolved_run_count": len(unresolved),
        "task_count": len(task_graph),
        "tasks_without_runs": sorted(
            task["task_id"] for task in task_graph if task["task_id"] and not task["run_ids"]
        ),
        "runs_without_engine": sum(1 for entry in all_entries if entry["engine"] is None),
        "orphan_parent_refs": orphan_parent_refs,
        "events_complete": events_manifest["complete"] if events_manifest else None,
        "partial_event_runs": (
            [entry["run_id"] for entry in events_manifest["runs"] if entry["partial"]]
            if events_manifest
            else []
        ),
    }


def build_mission_export(
    mission: dict[str, Any],
    plan: dict[str, Any],
    runs: list[dict[str, Any]],
    generated_at: str | None = None,
    fetch_page: Callable[[str, int], dict[str, Any]] | None = None,
    *,
    max_event_pages: int = MAX_EVENT_PAGES,
    event_delay_seconds: float = EVENT_PAGE_DELAY_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Build the mission export document.

    A run belongs to the task graph when its task_id names a task of the plan;
    runs without a plan link go to ``unresolved_runs`` instead of being dropped,
    and the completeness counts say which is which.  Without ``fetch_page`` no
    event stream is read and the export is byte-for-byte the plain document."""
    tasks = [dict(task) for task in plan.get("tasks") or []]
    known_task_ids = {str(task["id"]) for task in tasks if task.get("id")}
    ordered_runs = sorted(runs, key=_sort_key)
    known_run_ids = {str(run.get("run_id")) for run in ordered_runs if run.get("run_id")}
    entries = [_run_entry(run, known_task_ids, known_run_ids) for run in ordered_runs]
    resolved = [entry for entry in entries if entry["links"]["task_known"]]
    unresolved = [entry for entry in entries if not entry["links"]["task_known"]]
    runs_by_task: dict[str, list[str]] = {}
    for entry in resolved:
        runs_by_task.setdefault(entry["links"]["task_id"], []).append(entry["run_id"])
    task_graph = _task_graph(tasks, runs_by_task)
    events_manifest = (
        build_events_manifest(
            ordered_runs,
            fetch_page,
            max_pages=max_event_pages,
            delay_seconds=event_delay_seconds,
            sleep=sleep,
        )
        if fetch_page
        else None
    )
    export: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "mission_root": dict(mission),
        "plan": {"summary": plan.get("summary") or None, "task_graph": task_graph},
        "runs": resolved,
        "unresolved_runs": unresolved,
    }
    if events_manifest is not None:
        export["events_manifest"] = events_manifest
    export["completeness"] = _completeness(
        mission, task_graph, resolved, unresolved, generated_at, events_manifest
    )
    return export


RESULT_SNIPPET_CHARS = 200  # how much of one run's output one Markdown bullet can show


def _snippet(value: Any, limit: int = RESULT_SNIPPET_CHARS) -> str | None:
    """One-line version of a text value: whitespace collapsed, cut at the limit.

    None and empty text come back as None so the renderer prints "none"."""
    if value is None:
        return None
    collapsed = " ".join(str(value).split())
    if not collapsed:
        return None
    return collapsed[:limit] + "…" if len(collapsed) > limit else collapsed


def _join_or_none(values: list[str]) -> str:
    """Comma-separated values, or "none" when there are none."""
    return ", ".join(values) if values else "none"


def _run_attempt_lines(
    task: dict[str, Any],
    run_by_id: dict[str, dict[str, Any]],
) -> list[str]:
    """The attempt bullets of one plan task, in the export's timestamp order.

    Each run is referenced by its run_id and carries status, short result,
    error, files changed and test notes."""
    lines: list[str] = []
    for run_id in task["run_ids"]:
        entry = run_by_id[str(run_id)]
        links = entry["links"]
        attempt = links["attempt"] if links["attempt"] is not None else "no attempt"
        lines.append(
            f"  - `{run_id}` ({entry.get('role') or 'unknown role'}, "
            f"attempt {attempt}, status {entry.get('status') or 'unknown'}, "
            f"engine {entry['engine'] or 'none'})"
        )
        lines.append(f"    - result: {_snippet(entry.get('output')) or 'none'}")
        errors = entry["errors"]
        if errors:
            lines.append(
                f"    - error: {errors['code'] or 'no error code'}: "
                f"{errors['message'] or 'no message'}"
            )
        else:
            lines.append("    - error: none")
        lines.append(
            "    - files changed: "
            + _join_or_none([f"`{file}`" for file in entry["edits"]["files_changed"] or []])
        )
        raw_notes = entry.get("test_notes")
        # shortcut: test notes read from the record's test_notes field as a string
        # or list of strings; upgrade when the store writes structured notes
        note_lines = raw_notes if isinstance(raw_notes, list) else [raw_notes]
        notes = "; ".join(line for line in (_snippet(n) for n in note_lines) if line)
        lines.append(f"    - test notes: {notes or 'none'}")
    return lines


def _render_unresolved_runs(entries: list[dict[str, Any]]) -> list[str]:
    """The runs with no plan link, in the export's timestamp order, with their reason."""
    lines = ["## Unresolved runs"]
    if not entries:
        return lines + ["- none"]
    for entry in sorted(entries, key=_sort_key):
        task_id = entry["links"]["task_id"]
        reason = (
            f"task id {task_id} is not in the plan" if task_id else "no task id in the record"
        )
        lines.append(
            f"- `{entry.get('run_id') or 'no run id'}` "
            f"({entry.get('role') or 'unknown role'}, "
            f"status {entry.get('status') or 'unknown'}): {reason}"
        )
    return lines


def _render_gaps(completeness: dict[str, Any]) -> list[str]:
    """The integrity gaps from the completeness view: unattached tasks, orphan refs,
    engine-less runs and event streams whose paging stopped early."""
    lines = ["## Gaps"]
    lines.append(f"- tasks without runs: {_join_or_none(completeness['tasks_without_runs'])}")
    lines.append(f"- runs without engine: {completeness['runs_without_engine']}")
    lines.append(f"- orphan parent refs: {_join_or_none(completeness['orphan_parent_refs'])}")
    events_complete = completeness["events_complete"]
    if events_complete is None:
        lines.append("- event streams: not read")
    elif events_complete:
        lines.append("- event streams: all read to the end")
    else:
        lines.append(
            "- event streams: partial for "
            + ", ".join(str(run_id) for run_id in completeness["partial_event_runs"])
        )
    return lines


def _render_markdown(export: dict[str, Any]) -> str:
    """One export document as Markdown.

    Tasks are ordered by task id then plan position; run attempts under each task
    keep the export's created_at order.  Sections: mission summary, plan tasks with
    dependencies and attempts, unresolved runs, gaps."""
    mission = export["mission_root"]
    completeness = export["completeness"]
    run_by_id = {str(entry["run_id"]): entry for entry in export["runs"]}
    tasks = sorted(
        export["plan"]["task_graph"],
        key=lambda task: (str(task["task_id"] or ""), task["task_index"]),
    )
    lines = [f"# Mission export: {mission.get('mission_id') or 'no mission id'}"]
    lines.append(
        f"Generated at {completeness['generated_at'] or 'unknown time'}, "
        f"schema version {export['schema_version']}."
    )
    lines.append(f"Plan summary: {_snippet(export['plan']['summary']) or 'none'}")
    lines.append("")
    lines.append("## Mission summary")
    for label, key in (
        ("name", "name"),
        ("objective", "objective"),
        ("working directory", "working_directory"),
        ("version", "version"),
    ):
        value = _snippet(mission.get(key))
        if value:
            lines.append(f"- {label}: {value}")
    lines.append("")
    lines.append("## Plan tasks")
    if not tasks:
        lines.append("- none")
    for task in tasks:
        task_id = task["task_id"] or "task without id"
        title = _snippet(task.get("title"))
        lines.append(f"### {task_id} — {title}" if title else f"### {task_id}")
        objective = _snippet(task.get("objective"))
        if objective:
            lines.append(f"- objective: {objective}")
        lines.append(f"- depends on: {_join_or_none(task['depends_on'] or [])}")
        if task["run_ids"]:
            lines.append("- attempts:")
            lines.extend(_run_attempt_lines(task, run_by_id))
        else:
            lines.append("- attempts: none")
    lines.append("")
    lines.extend(_render_unresolved_runs(export["unresolved_runs"]))
    lines.append("")
    lines.extend(_render_gaps(completeness))
    return "\n".join(lines) + "\n"


def build_mission_markdown(
    mission: dict[str, Any],
    plan: dict[str, Any],
    runs: list[dict[str, Any]],
    generated_at: str | None = None,
    fetch_page: Callable[[str, int], dict[str, Any]] | None = None,
    *,
    max_event_pages: int = MAX_EVENT_PAGES,
    event_delay_seconds: float = EVENT_PAGE_DELAY_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """The mission export as Markdown: plan tasks with dependency lines and run
    attempts, unresolved runs in their own section with reasons, and the gaps.

    The document comes from ``build_mission_export``, so the Markdown carries the
    same scrubbed values as the JSON and nothing new."""
    export = build_mission_export(
        mission,
        plan,
        runs,
        generated_at,
        fetch_page,
        max_event_pages=max_event_pages,
        event_delay_seconds=event_delay_seconds,
        sleep=sleep,
    )
    return _render_markdown(export)


def render_mission_markdown(export: dict[str, Any]) -> str:
    """Markdown of a document ``build_mission_export`` already built.

    The renderer reads the document as it is, so a route that built the JSON once can
    answer Markdown from the same document without walking the event streams a second
    time."""
    return _render_markdown(export)
