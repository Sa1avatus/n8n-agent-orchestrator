"""Export of runs and sessions: the dashboard's activity entries as Markdown or JSON.

Markdown reads like the dashboard's ledger: turns, steps with timings and tokens, thinking,
answers, tool calls with their results, the retrieval (RAG) context the prompt carried, retries
and the outcome. JSON keeps every entry as the dashboard received it; the Markdown
report scrubs secret shapes (env assignments, keys, tokens, passwords, DSNs, auth
headers, cookie values) from event, error and command texts before rendering.

The mission lineage serializer at the end of the module builds one JSON document of a
mission: the plan graph, the index of every run, the attempt and review chains of the
lineage, the event stream of each run and the completeness manifest. A manifest names
the included, excluded and unresolved run ids, the pagination flags tied to the
included count and the summary of the redaction: a key guard masks every value under a
secret-named key while leaving the safe metadata of those records intact. It composes
the document ``mission_export`` already builds and adds the lineage keys, so it never
re-implement the run entry, the event paging or the secret scrubbing. The Markdown
renderer turns that lineage document into a readable report: every run row names its
run_id, the plan tasks keep their dependency lines, the attempt chains show the
worker and its reviewers, and the unresolved runs and the partial event flags are
their own sections.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from ahawr_runner import mission_export, mission_lineage
from ahawr_runner.provider_secrets import REDACTED_TEXT

_RAG_START = re.compile(
    r"^=== RETRIEVED CONTEXT profile=(?P<profile>\S+) request=(?P<request>\S+) "
    r"chunks=(?P<chunks>\d+) ===$",
    re.MULTILINE,
)
_RAG_END = "=== END RETRIEVED CONTEXT ==="
FILENAME_SLUG_CHARS = 48
FILENAME_RUN_ID_CHARS = 12


def redact_export_text(text: str) -> str:
    """Scrub secret-shaped values from one exported event, error or command text.

    Reuses the rules ``mission_export`` already applies to the mission document
    (env assignments, API keys, tokens, passwords, DSNs, auth headers, cookie
    values); this is the run and session entry point, not a second ruleset.
    Text without a secret shape comes back unchanged."""
    return mission_export.redact_text(text)


def rag_blocks(text: str) -> list[dict[str, Any]]:
    """Retrieval context blocks (ahawr-retrieval ``render_context``) found in a prompt."""
    blocks = []
    for match in _RAG_START.finditer(text or ""):
        end = text.find(_RAG_END, match.end())
        body = text[match.end() : end if end >= 0 else len(text)]
        chunks = []
        for line in body.splitlines():
            if not line.startswith("--- ["):
                continue
            parts = [part.strip() for part in line[4:].split(" | ")]
            chunk: dict[str, Any] = {"authority": parts[0].split("] ", 1)[-1]}
            for part in parts[1:]:
                key, _, value = part.partition("=")
                if key in ("path", "lines", "symbol", "section", "freshness", "score", "chunk"):
                    chunk[key] = value
            chunks.append(chunk)
        blocks.append(
            {
                "profile": match.group("profile"),
                "request_id": match.group("request"),
                "chunks": chunks,
                "chars": len(body),
            }
        )
    return blocks


def _fence(text: str, lang: str = "") -> str:
    longest = max((len(m) for m in re.findall(r"`{3,}", text)), default=2)
    ticks = "`" * (longest + 1)
    return f"{ticks}{lang}\n{text}\n{ticks}"


def _ms(value: Any) -> str:
    if not isinstance(value, int | float):
        return ""
    if value < 1000:
        return f"{round(value)} ms"
    seconds = value / 1000
    return (
        f"{seconds:.2f} s" if seconds < 60 else f"{int(seconds // 60)}m{round(seconds % 60):02d}s"
    )


def _tokens(value: Any) -> str:
    if not isinstance(value, int | float):
        return "–"
    return f"{value / 1000:.1f}K" if value >= 10_000 else str(round(value))


def _clock(stamp: Any) -> str:
    if not isinstance(stamp, int | float):
        return ""
    return datetime.fromtimestamp(stamp, UTC).strftime("%H:%M:%S")


def _details(summary: str, body: str) -> str:
    return f"<details><summary>{summary}</summary>\n\n{body}\n\n</details>"


def _step_line(step: dict[str, Any]) -> str:
    bits = [f"Step {step.get('step')}"]
    if step.get("model"):
        bits.append(str(step["model"]))
    if step.get("duration_ms") is not None:
        bits.append(("≈" if step.get("approximate") else "") + _ms(step["duration_ms"]))
    if step.get("ttft_ms") is not None:
        bits.append(f"TTFT {_ms(step['ttft_ms'])}")
    if step.get("generation_ms") is not None:
        bits.append(f"gen {_ms(step['generation_ms'])}")
    total_in = sum(
        int(step.get(k) or 0) for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens")
    )
    if total_in:
        cached = int(step.get("cache_read_tokens") or 0)
        bits.append(f"in {_tokens(total_in)}" + (f" (cache {_tokens(cached)})" if cached else ""))
    if step.get("output_tokens"):
        bits.append(f"out {_tokens(step['output_tokens'])}")
    if step.get("tokens_per_s"):
        bits.append(f"{step['tokens_per_s']} tok/s")
    if step.get("finish_reason"):
        bits.append(str(step["finish_reason"]))
    return "#### " + " · ".join(bits)


#: the client name of a run's source in the Markdown header; an unknown source reads as Claude Code
SOURCE_LABELS = {"hermes": "Hermes", "codex": "Codex", "opencode": "OpenCode"}

def run_markdown(run: dict[str, Any], entries: list[dict[str, Any]], level: int = 1) -> str:
    """One run (or Hermes session) as Markdown.

    Event, error, command and result texts are scrubbed of secret shapes by
    ``redact_export_text``; ordinary prompt and answer sentences come through
    unchanged."""
    h = "#" * level
    source = SOURCE_LABELS.get(str(run.get("source") or ""), "Claude Code")
    out = [f"{h} {run.get('title') or run.get('run_id')}", ""]
    meta = [
        ("Source", source),
        ("Role", run.get("role")),
        ("Status", run.get("status")),
        ("Model", run.get("model")),
        ("Provider", run.get("provider")),
        ("Session", run.get("session_id")),
        ("Run", run.get("run_id")),
        ("Working directory", run.get("cwd")),
        ("Started", run.get("started_at") or run.get("created_at")),
        ("Finished", run.get("finished_at")),
        ("Turns", run.get("num_turns")),
        (
            "Cost (USD)",
            f"{run['cost_usd']:.4f}" if isinstance(run.get("cost_usd"), float) else None,
        ),
    ]
    out += [f"- **{k}:** {v}" for k, v in meta if v not in (None, "")]
    if run.get("error"):
        message = redact_export_text(str(run["error"].get("message") or ""))
        out.append(f"- **Error:** {run['error'].get('code')}: {message}")
    out.append("")

    steps = {e["step"]: e for e in entries if e.get("kind") == "step"}
    results = {e.get("id"): e for e in entries if e.get("kind") == "tool_result"}
    uses = {e.get("id") for e in entries if e.get("kind") == "tool_use"}
    turn, last_step = 0, None
    for entry in entries:
        kind = entry.get("kind")
        if kind == "prompt":
            turn += 1
            text = str(entry.get("text") or "")
            out += [f"{h}## Turn {turn}", ""]
            out.append(
                _details(f"Prompt ({len(text)} chars)", _fence(redact_export_text(text), "text"))
            )
            for block in rag_blocks(text):
                listing = "\n".join(
                    f"- `{c.get('path', '?')}:{c.get('lines', '')}` {c.get('authority', '')}"
                    + (f" · {c['symbol']}" if c.get("symbol") else "")
                    + (f" · score {c['score']}" if c.get("score") else "")
                    for c in block["chunks"]
                )
                header = (
                    f"**RAG context:** {len(block['chunks'])} chunks "
                    f"(profile {block['profile']}, request `{block['request_id']}`)"
                )
                out += ["", header, listing]
            out.append("")
            continue
        step_no = entry.get("step")
        if step_no is not None and not entry.get("agent") and step_no != last_step:
            out += [_step_line(steps.get(step_no, {"step": step_no})), ""]
            last_step = step_no
        prefix = "> ↳ subagent\n" if entry.get("agent") else ""
        if kind == "thinking":
            thought = redact_export_text(str(entry.get("text") or ""))
            quoted = "\n".join("> " + line for line in thought.splitlines())
            out += [prefix + "> 💭 *thinking*\n" + quoted, ""]
        elif kind == "text":
            out += [prefix + redact_export_text(str(entry.get("text") or "")), ""]
        elif kind == "tool_use":
            result = results.get(entry.get("id"))
            took = ""
            if (
                result
                and isinstance(result.get("t"), int | float)
                and isinstance(entry.get("t"), int | float)
            ):
                took = f" — {_ms((result['t'] - entry['t']) * 1000)}"
            status = " ✕ error" if result and result.get("is_error") else ""
            out.append(f"{prefix}**Tool `{entry.get('name')}`**{took}{status}")
            redacted_input, _ = mission_export._redact_payload(entry.get("input"))
            out.append(
                _fence(json.dumps(redacted_input, ensure_ascii=False, indent=2), "json")
            )
            if result:
                text = redact_export_text(str(result.get("text") or ""))
                out.append(_details(f"Result ({len(text.splitlines())} lines)", _fence(text)))
            else:
                out.append("*(no result recorded)*")
            out.append("")
        elif kind == "tool_result" and entry.get("id") not in uses:
            out += [
                _details("Tool result", _fence(redact_export_text(str(entry.get("text") or "")))),
                "",
            ]
        elif kind == "init":
            out += [
                f"*Claude Code {entry.get('version')} · {entry.get('model')} · "
                f"{len(entry.get('tools') or [])} tools · {entry.get('permission_mode')} · "
                f"{entry.get('cwd')}*",
                "",
            ]
        elif kind == "retry":
            out += [
                f"⚠️ API retry {entry.get('attempt')}/{entry.get('max_retries')}: "
                f"{entry.get('status') or ''} "
                f"{redact_export_text(str(entry.get('error') or ''))}",
                "",
            ]
        elif kind == "compact":
            out += [
                f"🗜 Context compacted ({entry.get('trigger')}): "
                f"{_tokens(entry.get('pre_tokens'))} → {_tokens(entry.get('post_tokens'))} tokens"
                + (f" in {entry['duration_ms'] / 1000:.0f} s" if entry.get("duration_ms") else ""),
                "",
            ]
        elif kind == "result":
            bits = [str(entry.get("subtype") or "")]
            if entry.get("num_turns") is not None:
                bits.append(f"{entry['num_turns']} turns")
            if entry.get("duration_ms"):
                bits.append(_ms(entry["duration_ms"]))
            if entry.get("cost_usd") is not None:
                bits.append(f"${entry['cost_usd']:.4f}")
            usage = entry.get("usage") or {}
            if usage:
                bits.append(
                    f"tokens in {_tokens(usage.get('input_tokens'))} / cache read "
                    f"{_tokens(usage.get('cache_read_input_tokens'))} / out "
                    f"{_tokens(usage.get('output_tokens'))}"
                )
            out += [f"**Result:** {' · '.join(b for b in bits if b)}", ""]
            if entry.get("is_error") and entry.get("text"):
                out += [_fence(redact_export_text(str(entry["text"]))), ""]
        elif kind == "end":
            line = f"**Run {entry.get('status')}**"
            if entry.get("error"):
                error_text = redact_export_text(str(entry.get("error") or ""))
                line += f": {entry.get('error_code')}: {error_text}"
            out += [line, ""]
            if entry.get("stderr_tail") and entry.get("status") != "completed":
                tail = redact_export_text(str(entry["stderr_tail"]))
                out += [_details("stderr", _fence(tail)), ""]
    return "\n".join(out).rstrip() + "\n"


def session_markdown(session_id: str, runs: list[dict[str, Any]]) -> str:
    """Several runs of one session, oldest first."""
    if len(runs) == 1:
        return run_markdown(runs[0]["run"], runs[0]["events"])
    head = [f"# Session {session_id}", "", f"{len(runs)} runs, oldest first.", ""]
    parts = [run_markdown(item["run"], item["events"], level=2) for item in runs]
    return "\n".join(head) + "\n\n---\n\n".join(parts)


def filename(run: dict[str, Any], suffix: str, prefix: str = "") -> str:
    title = re.sub(r"[^A-Za-z0-9]+", "-", str(run.get("title") or ""))
    slug = title.strip("-")[:FILENAME_SLUG_CHARS]
    raw_id = str(run.get("run_id") or run.get("session_id") or "run")
    rid = raw_id.replace(":", "-")[-FILENAME_RUN_ID_CHARS:]
    return f"ahawr-{prefix}{run.get('role') or 'run'}-{slug or 'untitled'}-{rid}.{suffix}"


def _lineage_reason(
    entry: dict[str, Any],
    lineage_reasons: dict[str, str],
    architect_run_ids: set[str],
) -> str:
    """Why one run of the document is not placed under a plan task.

    The resolver's own reason when it has one: refs that name no mission, a
    non-architect run with no task id, or a mission the entry run never reached.
    An Architect run has no task by design: it wrote the plan.  Otherwise the plan
    link the record is missing."""
    run_id = str(entry.get("run_id") or "")
    if run_id in lineage_reasons:
        return lineage_reasons[run_id]
    if run_id in architect_run_ids:
        return (
            f"architect run {run_id} wrote the plan of mission "
            f"{entry['links']['mission_id']}: it has no task of its own"
        )
    task_id = entry["links"]["task_id"]
    return f"task id {task_id} is not in the plan" if task_id else "no task id in the record"


def _attempt_chains(lineage: mission_lineage.LineageGraph) -> list[dict[str, Any]]:
    """Every task attempt as one chain: the Worker run, then the Reviewer re-asks of
    that attempt, in the order the lineage walk found them."""
    chains: list[dict[str, Any]] = []
    for mission_graph in lineage["missions"].values():
        for task in mission_graph["tasks"].values():
            for attempt in task["attempts"]:
                chains.append(
                    {
                        "mission_id": mission_graph["mission_id"],
                        "task_id": task["task_id"],
                        "attempt": attempt["attempt"],
                        "worker_run_id": attempt["worker_run_id"],
                        "reviewer_chain": list(attempt["reviewer_chain"]),
                        "run_ids": list(attempt["run_ids"]),
                    }
                )
    return chains


def _run_index(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """run_id to its position in the document order, with role, task and attempt."""
    index: dict[str, dict[str, Any]] = {}
    for position, entry in enumerate(entries):
        run_id = str(entry.get("run_id") or "")
        if run_id:
            index[run_id] = {
                "position": position,
                "role": entry.get("role") or None,
                "task_id": entry["links"]["task_id"],
                "attempt": entry["links"]["attempt"],
                "has_plan_link": entry["links"]["task_known"],
            }
    return index


def _architect_run_ids(lineage: mission_lineage.LineageGraph) -> set[str]:
    """The ids of the Architect runs the lineage graph holds: the plan writers."""
    return {
        run_id
        for mission_graph in lineage["missions"].values()
        for run_id in mission_graph["architect_run_ids"]
    }


def _execution_root(
    mission: dict[str, Any],
    architect_run_ids: set[str],
    entry_run_id: str | None,
) -> dict[str, Any]:
    """The mission the document covers, its working directory and the runs that anchor it."""
    return {
        "mission_id": mission.get("mission_id") or None,
        "working_directory": mission.get("working_directory") or None,
        "entry_run_id": entry_run_id or None,
        "architect_run_ids": sorted(architect_run_ids),
    }


def _export_metadata(
    mission: dict[str, Any],
    lineage: mission_lineage.LineageGraph,
    generated_at: str | None,
    entry_run_id: str | None,
    max_event_pages: int,
) -> dict[str, Any]:
    """The header of the document: its schema, its generation time, the mission it
    covers and the run its lineage was resolved from."""
    return {
        "schema_version": mission_export.SCHEMA_VERSION,
        "generated_at": generated_at,
        "mission_id": mission.get("mission_id") or None,
        "entry_run_id": entry_run_id or None,
        "lineage_mission_ids": sorted(lineage["missions"]),
        "event_pages_allowed": max_event_pages,
    }


def _event_flags(events_manifest: dict[str, Any] | None) -> dict[str, Any]:
    """The event-stream flags of the completeness manifest: how many streams stopped
    short, were cut at the page bound or failed, the boolean flag of each, the
    reasons those states carry, and the completion flag: a manifest with missing
    pages is never labelled complete, one whose streams were never read is not
    claimed complete either."""
    entries = events_manifest["runs"] if events_manifest else []
    partial_count = sum(1 for entry in entries if entry["partial"])
    truncated_count = sum(1 for entry in entries if entry["truncated"])
    failed_count = sum(1 for entry in entries if entry["failed"])
    # shortcut: the same cause across streams collapses into one manifest entry;
    # upgrade to per-run causes if causes inside one export ever differ
    reasons = sorted({str(entry["reason"]) for entry in entries if entry["reason"]})
    return {
        "not_read": events_manifest is None,
        "complete": events_manifest["complete"] if events_manifest else None,
        "partial": partial_count > 0,
        "truncated": truncated_count > 0,
        "failed": failed_count > 0,
        "partial_event_run_count": partial_count,
        "truncated_event_run_count": truncated_count,
        "failed_event_run_count": failed_count,
        "event_reasons": reasons,
        "event_pages_read": sum(int(entry["pages_read"]) for entry in entries),
        "total_event_count": sum(int(entry["event_count"]) for entry in entries),
    }


def _attach_events(
    entries: list[dict[str, Any]],
    events_manifest: dict[str, Any] | None,
) -> None:
    """Give every run entry its own event-stream manifest entry, or None when no
    stream was read at all."""
    events_by_run: dict[str, dict[str, Any]] = {}
    if events_manifest:
        events_by_run = {str(entry["run_id"]): entry for entry in events_manifest["runs"]}
    for entry in entries:
        entry["events"] = events_by_run.get(str(entry.get("run_id") or ""))


def _lineage_counts(
    entries: list[dict[str, Any]],
    unresolved: list[dict[str, Any]],
    task_graph: list[dict[str, Any]],
    attempt_chains: list[dict[str, Any]],
) -> dict[str, Any]:
    """The counts the completeness manifest adds over the plain document: runs the
    lineage placed and did not, attempts, review runs and tasks left without a run."""
    unresolved_run_ids = {str(entry.get("run_id") or "") for entry in unresolved}
    return {
        "resolved_run_count": sum(
            1 for entry in entries if str(entry.get("run_id") or "") not in unresolved_run_ids
        ),
        "unresolved_run_count": len(unresolved),
        "attempt_count": len(attempt_chains),
        "review_run_count": sum(len(chain["reviewer_chain"]) for chain in attempt_chains),
        "tasks_without_runs": sorted(
            task["task_id"] for task in task_graph if task["task_id"] and not task["run_ids"]
        ),
    }


def _unresolved_entries(
    entries: list[dict[str, Any]],
    lineage_reasons: dict[str, str],
) -> list[dict[str, Any]]:
    """The run entries the lineage walk did not place under a plan task: no plan link,
    or a reason the resolver recorded for it."""
    return [
        entry
        for entry in entries
        if not entry["links"]["task_known"]
        or str(entry.get("run_id") or "") in lineage_reasons
    ]


def _task_graph_without_unresolved(
    task_graph: list[dict[str, Any]],
    unresolved_run_ids: set[str],
) -> list[dict[str, Any]]:
    """The plan graph with the runs the lineage did not place cut out of each task."""
    return [
        {
            **task,
            "run_ids": [run_id for run_id in task["run_ids"] if run_id not in unresolved_run_ids],
        }
        for task in task_graph
    ]


#: the key names whose values the manifest guard masks: the configured names
#: matched whole, plus the secret words a key may carry as a word segment
#: ("access_token", "db_password").  A key that only shares a stem, like
#: "context_tokens", stays safe.
SENSITIVE_VALUE_KEYS: frozenset[str] = frozenset({
    "api_key",
    "apikey",
    "access_token",
    "auth_token",
    "api_token",
    "secret_key",
    "passphrase",
    "connection_string",
    "dsn",
})
_SENSITIVE_KEY_SEGMENTS: frozenset[str] = frozenset({
    "token",
    "secret",
    "password",
    "passwd",
    "authorization",
    "bearer",
    "cookie",
    "credential",
})
_KEY_WORD_SPLIT = re.compile(r"[^a-z0-9]+")


def _is_sensitive_key(key: Any) -> bool:
    """True when a key names a secret: a configured name whole, or one of its
    word segments named in the configured secret words."""
    normalized = _KEY_WORD_SPLIT.sub("_", str(key).lower()).strip("_")
    if normalized in SENSITIVE_VALUE_KEYS:
        return True
    return any(segment in _SENSITIVE_KEY_SEGMENTS for segment in normalized.split("_"))


def _redact_sensitive_keys(document: dict[str, Any]) -> tuple[dict[str, Any], int, set[str]]:
    """A copy of the document with every non-empty value under a secret-named key
    replaced by the placeholder: the copy, the count of replacements and the
    lowercased names of the keys hit.  Keys that do not name a secret are kept and
    their values walked the same way, so safe metadata (role, status, token counts)
    comes back untouched."""
    redacted: dict[str, Any] = {}
    count = 0
    keys_hit: set[str] = set()
    for key, value in document.items():
        if _is_sensitive_key(key) and value:
            redacted[key] = REDACTED_TEXT
            count += 1
            keys_hit.add(str(key).lower())
        else:
            value_redacted, value_count, value_keys = _redact_value(value)
            redacted[key] = value_redacted
            count += value_count
            keys_hit.update(value_keys)
    return redacted, count, keys_hit


def _redact_value(value: Any) -> tuple[Any, int, set[str]]:
    """Walk one document value: a dict goes through the key guard, a list item by
    item, a scalar or an empty value comes back as it is."""
    if isinstance(value, dict):
        return _redact_sensitive_keys(value)
    if isinstance(value, list):
        items: list[Any] = []
        count = 0
        hit: set[str] = set()
        for item in value:
            item_redacted, item_count, item_keys = _redact_value(item)
            items.append(item_redacted)
            count += item_count
            hit.update(item_keys)
        return items, count, hit
    return value, 0, set()


def _document_manifest(
    document: dict[str, Any],
    runs: list[dict[str, Any]],
    base_task_graph: list[dict[str, Any]],
    key_guard_redactions: int,
    sensitive_keys_hit: set[str],
) -> dict[str, Any]:
    """What the document holds, spelled out: the run ids placed under plan tasks,
    the ids the export carries but does not place, every unresolved link with the
    reason the resolver recorded for it, the pagination flags tied to the included
    count, the generation timestamp and the summary of the redaction."""
    included_run_ids = sorted(
        str(run_id)
        for task in document["plan"]["task_graph"]
        for run_id in task["run_ids"]
        if run_id
    )
    held_run_ids = {
        str(entry["run_id"])
        for entry in document["runs"] + document["unresolved_runs"]
        if entry.get("run_id")
    }
    excluded_run_ids = sorted(held_run_ids - set(included_run_ids))
    unresolved_links = [
        {
            "run_id": str(entry["run_id"]),
            "task_id": entry["links"]["task_id"] or None,
            "reason": entry["reason"],
        }
        for entry in document["unresolved_runs"]
        if entry.get("run_id")
    ]
    cut_run_ids = {
        str(run_id)
        for task in base_task_graph
        for run_id in task["run_ids"]
        if run_id
    } - set(included_run_ids)
    events_manifest = document.get("events_manifest")
    completeness = document["completeness"]
    payload_redactions = (
        int(events_manifest["total_redacted_occurrences"]) if events_manifest else 0
    )
    return {
        "generated_at": document["export"]["generated_at"],
        "mission_id": document["export"]["mission_id"],
        "run_ids": {
            "included": included_run_ids,
            "excluded": excluded_run_ids,
            "unresolved": unresolved_links,
        },
        "pagination": {
            "run_rows_received": len(runs),
            "run_rows_included": len(included_run_ids),
            "run_rows_excluded": len(excluded_run_ids),
            "run_rows_without_run_id": len(runs) - len(held_run_ids),
            "run_rows_all_included": len(runs) == len(included_run_ids) + len(excluded_run_ids),
            "plan_graph_run_ids_cut": sorted(cut_run_ids),
            "event_pages_allowed": document["export"]["event_pages_allowed"],
            "event_pages_read": completeness["event_pages_read"],
            "event_streams_expected": len(runs),
            "event_streams_read": int(events_manifest["run_count"]) if events_manifest else 0,
            "event_streams_not_read": events_manifest is None,
            "event_streams_complete": completeness["complete"],
            "event_streams_partial": completeness["partial"],
            "event_streams_truncated": completeness["truncated"],
            "event_streams_failed": completeness["failed"],
        },
        "redaction": {
            "configured_sensitive_keys": sorted(SENSITIVE_VALUE_KEYS),
            "sensitive_keys_hit": sorted(sensitive_keys_hit),
            "key_guard_redactions": key_guard_redactions,
            "event_payload_redactions": payload_redactions,
            "total_redactions": key_guard_redactions + payload_redactions,
        },
    }


def build_lineage_mission_export(
    mission: dict[str, Any],
    plan: dict[str, Any],
    runs: list[dict[str, Any]],
    entry_run_id: str | None = None,
    generated_at: str | None = None,
    fetch_page: Callable[[str, int], dict[str, Any]] | None = None,
    *,
    max_event_pages: int = mission_export.MAX_EVENT_PAGES,
    event_delay_seconds: float = mission_export.EVENT_PAGE_DELAY_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """The full mission document: plan graph, run index, attempt chains, every run's
    metadata with its event stream, the unresolved runs with their reasons and the
    completeness manifest.

    The manifest spells the document out: the run ids placed under plan tasks, the
    ids the export carries but does not place, every unresolved link with its
    reason, pagination flags tied to the included count and a redaction summary.
    Before the lineage keys are added the whole base document is walked once by the
    key guard: every value under a key named in ``SENSITIVE_VALUE_KEYS`` or carrying
    a configured secret word becomes the placeholder, and safe metadata of the same
    records stays as it is.

    The base document is ``mission_export.build_mission_export``, so the run values,
    the secret scrubbing and the event paging flags stay the ones that route already
    builds; only the lineage keys are added on top. Every event stream is walked by
    cursor up to the page bound ``max_event_pages``, whose default is the named
    constant ``mission_export.MAX_EVENT_PAGES``: the manifest counts the pages read
    and flags a stream the bound cut short. ``entry_run_id`` anchors the
    lineage on any Architect, Worker or Reviewer run of the mission: a run the walk
    from it does not reach joins ``unresolved_runs`` with that walk as its reason."""
    lineage = mission_lineage.resolve_mission_lineage(runs, plan, entry_run_id=entry_run_id)
    document = mission_export.build_mission_export(
        mission,
        plan,
        runs,
        generated_at,
        fetch_page,
        max_event_pages=max_event_pages,
        event_delay_seconds=event_delay_seconds,
        sleep=sleep,
    )
    document, key_guard_redactions, sensitive_keys_hit = _redact_sensitive_keys(document)
    base_task_graph = document["plan"]["task_graph"]
    lineage_reasons = {
        str(item["run_id"]): str(item["reason"]) for item in lineage["unresolved_runs"]
    }
    architect_run_ids = _architect_run_ids(lineage)
    entries = document["runs"] + document["unresolved_runs"]
    unresolved = _unresolved_entries(entries, lineage_reasons)
    unresolved_run_ids = {str(entry.get("run_id") or "") for entry in unresolved}
    task_graph = _task_graph_without_unresolved(document["plan"]["task_graph"], unresolved_run_ids)
    events_manifest = document.get("events_manifest")
    _attach_events(entries, events_manifest)
    attempt_chains = _attempt_chains(lineage)
    document["completeness"].update(_event_flags(events_manifest))
    document["completeness"].update(
        _lineage_counts(entries, unresolved, task_graph, attempt_chains)
    )
    document["export"] = _export_metadata(
        mission, lineage, generated_at, entry_run_id, max_event_pages
    )
    document["execution_root"] = _execution_root(mission, architect_run_ids, entry_run_id)
    document["plan"]["task_graph"] = task_graph
    document["run_index"] = _run_index(entries)
    document["attempt_chains"] = attempt_chains
    document["unresolved_runs"] = [
        {
            **entry,
            "reason": _lineage_reason(entry, lineage_reasons, architect_run_ids),
        }
        for entry in unresolved
    ]
    document["manifest"] = _document_manifest(
        document,
        runs,
        base_task_graph,
        key_guard_redactions,
        sensitive_keys_hit,
    )
    return document


def _markdown_snippet(value: Any) -> str | None:
    """A one-line snippet of a document value for Markdown, scrubbed of secret
    shapes: the run entry scrubs only the error message, so every value a row
    prints goes through ``redact_text`` before it lands in the report."""
    if value is None:
        return None
    return mission_export._snippet(mission_export.redact_text(str(value)))


def _lineage_run_row(run: dict[str, Any]) -> list[str]:
    """One Markdown run row: the run_id with role, attempt, status and engine, then
    outcome, error, changed files and test notes."""
    attempt = run["links"]["attempt"]
    attempt_text = f"attempt {attempt}" if attempt is not None else "no attempt"
    lines = [
        f"  - `{run.get('run_id') or 'no run id'}` "
        f"({run.get('role') or 'unknown role'}, {attempt_text}, "
        f"status {run.get('status') or 'unknown'}, engine {run['engine'] or 'none'})"
    ]
    lines.append(f"    - outcome: {_markdown_snippet(run.get('output')) or 'none'}")
    errors = run["errors"]
    if errors:
        lines.append(
            f"    - error: {errors['code'] or 'no error code'}: "
            f"{errors['message'] or 'no message'}"
        )
    else:
        lines.append("    - error: none")
    scrubbed_files = [
        f"`{mission_export.redact_text(str(name))}`"
        for name in (run["edits"]["files_changed"] or [])
    ]
    lines.append(
        f"    - changed files: {mission_export._join_or_none(scrubbed_files)}"
    )
    raw_notes = run.get("test_notes")
    note_values = raw_notes if isinstance(raw_notes, list) else [raw_notes]
    # shortcut: test notes read from the record's test_notes field as a string or
    # list of strings; upgrade when the store writes structured notes
    notes = "; ".join(
        note for note in (_markdown_snippet(value) for value in note_values) if note
    )
    lines.append(f"    - tests: {notes or 'none'}")
    return lines


def _render_lineage_summary(document: dict[str, Any]) -> list[str]:
    """The header and mission summary: the mission fields, the Architect runs that
    wrote the plan and the run the lineage was resolved from."""
    mission = document["mission_root"]
    metadata = document["export"]
    lines = [
        f"# Lineage mission export: {metadata['mission_id'] or 'no mission id'}",
        f"Generated at {metadata['generated_at'] or 'unknown time'}, "
        f"schema version {document['schema_version']}, lineage entry run "
        f"`{metadata['entry_run_id'] or 'none'}`.",
        "",
        "## Mission summary",
    ]
    for label, key in (
        ("name", "name"),
        ("objective", "objective"),
        ("working directory", "working_directory"),
        ("version", "version"),
    ):
        value = _markdown_snippet(mission.get(key))
        if value:
            lines.append(f"- {label}: {value}")
    architects = document["execution_root"]["architect_run_ids"]
    plan_writers = mission_export._join_or_none(
        [f"`{run_id}`" for run_id in architects]
    )
    lines.append(f"- plan written by: {plan_writers}")
    return lines


def _render_lineage_tasks(document: dict[str, Any]) -> list[str]:
    """The plan tasks in plan order with their dependency lines and the runs the
    lineage placed under each of them, one row per run_id."""
    run_by_id = {
        str(entry["run_id"]): entry
        for entry in document["runs"] + document["unresolved_runs"]
    }
    lines = ["## Plan tasks"]
    tasks = document["plan"]["task_graph"]
    if not tasks:
        return lines + ["- none"]
    for task in tasks:
        task_id = task["task_id"] or "task without id"
        title = _markdown_snippet(task.get("title"))
        lines.append(f"### {task_id} — {title}" if title else f"### {task_id}")
        objective = _markdown_snippet(task.get("objective"))
        if objective:
            lines.append(f"- objective: {objective}")
        # the plan carries its dependencies in "dependencies"; "depends_on" is the
        # normalized view that stays null when the plan names none
        dependencies = task["depends_on"] or task.get("dependencies") or []
        lines.append(
            f"- depends on: {mission_export._join_or_none([str(dep) for dep in dependencies])}"
        )
        if task["run_ids"]:
            lines.append("- runs:")
            for run_id in task["run_ids"]:
                lines.extend(_lineage_run_row(run_by_id[str(run_id)]))
        else:
            lines.append("- runs: none")
    return lines


def _render_lineage_attempt_chains(document: dict[str, Any]) -> list[str]:
    """The attempt chains: every worker run with the reviewer re-asks of its attempt."""
    chains = document["attempt_chains"]
    if not chains:
        return ["## Attempt chains", "- none"]
    lines = ["## Attempt chains"]
    for chain in chains:
        reviewers = mission_export._join_or_none(
            [f"`{run_id}`" for run_id in chain["reviewer_chain"]]
        )
        lines.append(
            f"- `{chain['task_id']}` attempt {chain['attempt']}: "
            f"worker `{chain['worker_run_id']}`, reviewers: {reviewers}"
        )
    return lines


def _render_lineage_unresolved(document: dict[str, Any]) -> list[str]:
    """The runs the lineage did not place under a plan task, each row carrying its
    run_id and the reason the resolver recorded for it."""
    unresolved = document["unresolved_runs"]
    if not unresolved:
        return ["## Unresolved runs", "- none"]
    lines = ["## Unresolved runs"]
    for entry in unresolved:
        lines.append(
            f"- `{entry.get('run_id') or 'no run id'}` "
            f"({entry.get('role') or 'unknown role'}, "
            f"status {entry.get('status') or 'unknown'}): "
            f"{_markdown_snippet(entry['reason']) or 'no reason'}"
        )
    return lines


def _render_lineage_completeness(document: dict[str, Any]) -> list[str]:
    """The integrity manifest: placed and unresolved counts, attempts, tasks without
    runs, orphan refs, the completion flag, the event streams' partial, truncated and
    failed flags with the reason each state carries, the manifest's run-id split and
    the redaction summary."""
    completeness = document["completeness"]
    manifest = document["manifest"]
    run_ids = manifest["run_ids"]
    redaction = manifest["redaction"]
    lines = ["## Completeness"]
    lines.append(
        f"- manifest run ids: {len(run_ids['included'])} included, "
        f"{len(run_ids['excluded'])} unplaced, "
        f"{len(run_ids['unresolved'])} unresolved with a reason"
    )
    lines.append(
        f"- redaction: {redaction['total_redactions']} secret-shaped values masked "
        f"({redaction['key_guard_redactions']} by key guard, "
        f"{redaction['event_payload_redactions']} in event payloads)"
    )
    lines.append(
        f"- runs: {completeness['run_count']} rows, "
        f"{completeness['resolved_run_count']} placed under plan tasks, "
        f"{completeness['unresolved_run_count']} unresolved"
    )
    lines.append(
        f"- attempts: {completeness['attempt_count']}, "
        f"review runs: {completeness['review_run_count']}"
    )
    lines.append(
        f"- tasks without runs: "
        f"{mission_export._join_or_none(completeness['tasks_without_runs'])}"
    )
    lines.append(f"- runs without engine: {completeness['runs_without_engine']}")
    lines.append(
        f"- orphan parent refs: {mission_export._join_or_none(completeness['orphan_parent_refs'])}"
    )
    if completeness["not_read"]:
        lines.append("- event streams: not read")
        lines.append("- manifest: incomplete, the event pages were never read")
    else:
        lines.append(
            f"- event streams: {completeness['total_event_count']} events in "
            f"{completeness['event_pages_read']} pages read; "
            f"partial: {completeness['partial_event_run_count']}, "
            f"truncated: {completeness['truncated_event_run_count']}, "
            f"failed: {completeness['failed_event_run_count']}"
        )
        lines.append(
            "- manifest: complete" if completeness["complete"] else "- manifest: incomplete"
        )
        for reason in completeness["event_reasons"]:
            lines.append(f"  - reason: {reason}")
    return lines


def _render_lineage_markdown(document: dict[str, Any]) -> str:
    """The lineage mission document as Markdown: mission summary, plan tasks in plan
    order with dependency lines and one row per run_id, the attempt chains, the
    unresolved runs with their reasons and the completeness gaps."""
    sections = [
        _render_lineage_summary(document),
        _render_lineage_tasks(document),
        _render_lineage_attempt_chains(document),
        _render_lineage_unresolved(document),
        _render_lineage_completeness(document),
    ]
    return "\n\n".join("\n".join(section) for section in sections) + "\n"


def build_lineage_mission_markdown(
    mission: dict[str, Any],
    plan: dict[str, Any],
    runs: list[dict[str, Any]],
    entry_run_id: str | None = None,
    generated_at: str | None = None,
    fetch_page: Callable[[str, int], dict[str, Any]] | None = None,
    *,
    max_event_pages: int = mission_export.MAX_EVENT_PAGES,
    event_delay_seconds: float = mission_export.EVENT_PAGE_DELAY_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """The lineage mission export as Markdown: mission summary, plan tasks with their
    dependency lines and a row for every run_id, the attempt chains with their
    reviewer verdicts, the unresolved runs in their own section with reasons, and the
    completeness gaps with the partial event flags.

    The document comes from ``build_lineage_mission_export``, so the Markdown carries
    the same scrubbed values as the JSON and nothing new."""
    document = build_lineage_mission_export(
        mission,
        plan,
        runs,
        entry_run_id,
        generated_at,
        fetch_page,
        max_event_pages=max_event_pages,
        event_delay_seconds=event_delay_seconds,
        sleep=sleep,
    )
    return _render_lineage_markdown(document)
