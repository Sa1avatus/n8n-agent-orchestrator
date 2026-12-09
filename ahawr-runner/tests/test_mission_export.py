"""Mission export JSON builder (ahawr_runner/mission_export.py): the export
document, null instead of invented values, deterministic ordering, the
cursor paging of each run's event stream with its counts, partial/truncated/error
flags, the redaction of secret-shaped text from payloads and traces, and the
round-trip parse of the produced JSON.

The second half reads the mission lineage of tests/fixtures/mission20_task_fixture.json
(ahawr_runner/mission_lineage.py): the same graph from every entry run of the mission,
the runs no ref joins, and the 200/403/404 behaviour of the mission export routes."""

import json
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from ahawr_runner.api import create_app
from ahawr_runner.board import InMemoryBoardStore, Mission
from ahawr_runner.dashboard import DashboardSettings, create_dashboard_app
from ahawr_runner.mission_export import (
    MAX_EVENT_PAGES,
    SCHEMA_VERSION,
    SECRET_REDACTIONS,
    build_events_manifest,
    build_mission_export,
    build_mission_markdown,
    read_event_pages,
    redact_text,
    render_mission_markdown,
    run_page,
)
from ahawr_runner.mission_lineage import LineageGraph, resolve_mission_lineage
from ahawr_runner.provider_secrets import REDACTED_TEXT
from tests.test_board_api import (
    DASH_HEADER,
    EXPORT_FLAG_OFF,
    EXPORT_FLAG_ON,
    _ExportManager,
    _run_lifespan,
)

GENERATED_AT = "2026-12-01T09:00:00+00:00"

MISSION: dict[str, Any] = {
    "mission_id": "m-42",
    "name": "Mission export",
    "objective": "Prove the builder",
    "working_directory": "scratchpad",
    "version": "1.4.600",
    "enabled": True,
}
PLAN: dict[str, Any] = {
    "summary": "two tasks",
    "tasks": [
        {"id": "T001", "title": "first", "objective": "o1"},
        {"id": "T002", "title": "second", "objective": "o2", "depends_on": ["T001"]},
    ],
}

# Fake secret fixtures for the redaction tests only: none of these is a real key.
FAKE_SECRETS: tuple[str, ...] = (
    "sk-fakeexamplekey0123456789",
    "sk-test-fakefakefake123",
    "ghp_fakefakefakefake1234",
    "fake.token-value-0123",
    "fake-cookie-value-01",
    "fake-pass-0002",
    "hunter2-fake-pass",
)
#: the two secret-shaped traces the redaction tests scrub beside the fake keys: a test
#: shaped API key and a fake env assignment of a DSN
FAKE_SK_TEST_KEY = "sk-test-fakefakefake123"
FAKE_DATABASE_URL_TRACE = (
    "DATABASE_URL=postgresql://synthetic-user:fake-pass-0002@db.internal.test/app"
)
#: the synthetic stream the pagination fixtures walk: PAGE_COUNT pages of PAGE_EVENTS
#: events each, then one empty page past the last cursor; TRUNCATION_PAGE_LIMIT stops the
#: walk before that stream ends, so the manifest must call the run partial
PAGE_COUNT = 5
PAGE_EVENTS = 4
TRUNCATION_PAGE_LIMIT = 4


def _run(run_id: str, created_at: str, task_id: str | None = None, **extra: Any) -> dict[str, Any]:
    run: dict[str, Any] = {
        "run_id": run_id,
        "kind": "run",
        "session_id": f"s-{run_id}",
        "claude_session_id": f"e-{run_id}",
        "role": "worker",
        "model": "sonnet",
        "provider": "local",
        "status": "done",
        "created_at": created_at,
        "started_at": None,
        "finished_at": None,
        "details": "{}",
    }
    if task_id:
        run["task_id"] = task_id
    run.update(extra)
    return run


def _events(seq_from: int, seq_to: int) -> list[dict[str, Any]]:
    """Synthetic event envelopes carrying the runner's ``seq`` field."""
    return [
        {"seq": seq, "type": "tool_use", "text": f"event {seq}"}
        for seq in range(seq_from, seq_to + 1)
    ]


def _two_page_fetch(run_id: str, cursor: int) -> dict[str, Any]:
    """One run's stream in two pages: seq 1-3 at cursor 0, then seq 4-6 past it."""
    if cursor == 0:
        return {"run": {"run_id": run_id}, "events": _events(1, 3), "next": 3}
    if cursor == 3:
        return {"run": {"run_id": run_id}, "events": _events(4, 6), "next": 6}
    return {"run": {"run_id": run_id}, "events": [], "next": cursor}


def _endless_fetch(run_id: str, cursor: int) -> dict[str, Any]:
    """A stream that never ends: every page at the cursor carries one new event."""
    new_event = _events(cursor + 1, cursor + 1)
    return {"run": {"run_id": run_id}, "events": new_event, "next": cursor + 1}


def _five_page_fetch(run_id: str, cursor: int) -> dict[str, Any]:
    """PAGE_COUNT * PAGE_EVENTS events in PAGE_COUNT pages of PAGE_EVENTS, the cursor being
    the count of events already read, then the empty page past the last cursor."""
    if cursor < PAGE_COUNT * PAGE_EVENTS:
        return {
            "run": {"run_id": run_id},
            "events": _events(cursor + 1, cursor + PAGE_EVENTS),
            "next": cursor + PAGE_EVENTS,
        }
    return {"run": {"run_id": run_id}, "events": [], "next": cursor}


def _fake_sk_test_fetch(run_id: str, cursor: int) -> dict[str, Any]:
    """A stream whose payload echoes the fake test key and whose page error carries it as
    an Authorization header; the page past the first carries no ``next`` and fails."""
    if cursor == 0:
        return {
            "run": {"run_id": run_id},
            "events": [
                {
                    "seq": 1,
                    "type": "tool_use",
                    "text": f"the mock runner echoed {FAKE_SK_TEST_KEY}",
                }
            ],
            "next": 1,
        }
    return {
        "run": {"run_id": run_id},
        "error": {"detail": f"request rejected Authorization: Bearer {FAKE_SK_TEST_KEY}"},
        "events": [],
    }


def test_top_level_keys_are_the_export_sections() -> None:
    export = build_mission_export(MISSION, PLAN, [], generated_at=GENERATED_AT)
    assert list(export) == [
        "schema_version",
        "mission_root",
        "plan",
        "runs",
        "unresolved_runs",
        "completeness",
    ]
    assert export["schema_version"] == SCHEMA_VERSION
    assert export["mission_root"]["mission_id"] == "m-42"
    assert export["plan"]["summary"] == "two tasks"
    assert export["completeness"]["generated_at"] == GENERATED_AT
    with_events = build_mission_export(
        MISSION, PLAN, [], generated_at=GENERATED_AT, fetch_page=_two_page_fetch
    )
    assert list(with_events) == [
        "schema_version",
        "mission_root",
        "plan",
        "runs",
        "unresolved_runs",
        "events_manifest",
        "completeness",
    ]
    assert with_events["events_manifest"]["run_count"] == 0


def test_missing_engine_and_relationships_stay_null() -> None:
    runs = [_run("run_a", "2026-12-01T10:00:00+00:00", task_id="T001")]
    export = build_mission_export(MISSION, PLAN, runs, generated_at=GENERATED_AT)
    entry = export["runs"][0]
    assert entry["engine"] is None, "the record has no engine, the export must not name one"
    assert entry["links"]["parent_run_id"] is None
    assert entry["links"]["parent_known"] is False
    assert entry["errors"] is None
    assert entry["edits"]["files_changed"] is None
    assert entry["durations"]["wall_seconds"] is None
    graph = export["plan"]["task_graph"]
    assert graph[0]["depends_on"] is None
    assert graph[1]["depends_on"] == ["T001"]
    # an engine the source does carry is kept verbatim
    with_engine = build_mission_export(
        MISSION,
        PLAN,
        [_run("run_b", "2026-12-01T10:00:00+00:00", task_id="T002", engine="codex")],
        generated_at=GENERATED_AT,
    )
    assert with_engine["runs"][0]["engine"] == "codex"


def test_original_run_fields_are_preserved_next_to_the_normalized_views() -> None:
    run = _run(
        "run_c",
        "2026-12-01T10:00:00+00:00",
        task_id="T002",
        attempt=2,
        parent_run="run_a",
        kind="compact",
        started_at="2026-12-01T10:01:00+00:00",
        finished_at="2026-12-01T10:06:30+00:00",
        error_code="timeout",
        error_message="the run stalled",
        details={"model": "sonnet-4.5", "run_duration_api_ms": 330000},
        edits=4,
        files_changed=["src/a.py", "src/b.py"],
        refs={"git_snapshot": "abc123"},
    )
    entry = build_mission_export(MISSION, PLAN, [run], generated_at=GENERATED_AT)["runs"][0]
    assert entry["kind"] == "compact"
    assert entry["attempt"] == 2
    assert entry["task_id"] == "T002"
    assert entry["created_at"] == "2026-12-01T10:00:00+00:00"
    assert entry["session_ids"] == {"runner_session_id": "s-run_c", "engine_session_id": "e-run_c"}
    assert entry["durations"]["wall_seconds"] == 330
    assert entry["durations"]["api_ms"] == 330000
    assert entry["errors"] == {"code": "timeout", "message": "the run stalled", "http_code": None}
    assert entry["edits"] == {"count": 4, "files_changed": ["src/a.py", "src/b.py"]}
    assert entry["refs"] == {"git_snapshot": "abc123"}
    assert entry["links"] == {
        "task_id": "T002",
        "task_known": True,
        "attempt": 2,
        "parent_run_id": "run_a",
        "parent_known": False,
        "mission_id": None,
    }


def test_no_source_run_field_is_dropped_from_the_entry() -> None:
    """Every key of the record survives in the entry: verbatim, or, for the two
    views that reuse a key, inside that view (``edits`` nests the count, the error
    message carries the redaction)."""
    run = _run(
        "run_k",
        "2026-12-01T10:00:00+00:00",
        task_id="T001",
        kind="compact",
        cwd="/tmp/scratch",
        cost_usd=1.25,
        num_turns=4,
        context_tokens=900,
        input="do it",
        output="done",
        edits=2,
        files_changed=["src/a.py"],
        refs={"git_snapshot": "abc123"},
        mission_id="m-42",
        attempt=1,
        parent_run="run_j",
        architect_run="run_i",
        error_code="closed",
        error_message="the run ended",
    )
    entry = build_mission_export(MISSION, PLAN, [run], generated_at=GENERATED_AT)["runs"][0]
    assert set(run) <= set(entry), "the entry keeps every key the record has"
    for key, value in run.items():
        if key == "edits":
            assert entry["edits"]["count"] == value, "the edits view nests the record's count"
        elif key == "error_message":
            assert entry["errors"]["message"] == value, "the errors view carries the message"
        else:
            assert entry[key] == value, f"{key} was changed, not kept"

def test_tokens_and_cost_come_from_the_record_not_from_thin_air() -> None:
    """The usage of ``details`` becomes the normalized token view; a record with
    no usage and no cost answers null, never a guessed zero."""
    run = _run(
        "run_t",
        "2026-12-01T10:00:00+00:00",
        task_id="T001",
        cost_usd=0.25,
        num_turns=7,
        details={"usage": {"input_tokens": 1200, "output_tokens": 340}},
    )
    entry = build_mission_export(MISSION, PLAN, [run], generated_at=GENERATED_AT)["runs"][0]
    assert entry["tokens"] == {
        "input": 1200,
        "output": 340,
        "cache_read": None,
        "cache_write": None,
    }
    assert entry["cost_usd"] == 0.25 and entry["num_turns"] == 7
    bare = build_mission_export(
        MISSION, PLAN, [_run("run_u", "2026-12-01T11:00:00+00:00", task_id="T001")],
        generated_at=GENERATED_AT,
    )["runs"][0]
    assert bare["tokens"] == {
        "input": None,
        "output": None,
        "cache_read": None,
        "cache_write": None,
    }
    assert "cost_usd" not in bare, "a record with no cost carries no cost key"


def test_the_dashboard_run_view_fills_tokens_errors_and_api_time() -> None:
    """The dashboard reads a run through the runner's public view: ``tokens`` totals, an
    ``error`` object and ``api_ms``; the entry must carry them, not null."""
    run = _run(
        "run_v",
        "2026-12-01T10:00:00+00:00",
        task_id="T001",
        tokens={"input": 10, "output": 1519, "cache_read": 163649, "cache_write": 27254},
        error={"code": "timeout", "message": "ran longer than 3600 seconds"},
        api_ms=15961,
    )
    entry = build_mission_export(MISSION, PLAN, [run], generated_at=GENERATED_AT)["runs"][0]
    assert entry["tokens"] == {
        "input": 10,
        "output": 1519,
        "cache_read": 163649,
        "cache_write": 27254,
    }
    assert entry["errors"]["code"] == "timeout"
    assert entry["errors"]["message"] == "ran longer than 3600 seconds"
    assert entry["durations"]["api_ms"] == 15961


def test_runs_without_a_plan_link_land_in_unresolved_runs() -> None:
    runs = [
        _run("run_x", "2026-12-01T10:00:00+00:00", task_id="T001"),
        _run("run_y", "2026-12-01T10:05:00+00:00", task_id="T999"),
        _run("run_z", "2026-12-01T10:10:00+00:00"),
    ]
    export = build_mission_export(MISSION, PLAN, runs, generated_at=GENERATED_AT)
    assert [entry["run_id"] for entry in export["runs"]] == ["run_x"]
    assert [entry["run_id"] for entry in export["unresolved_runs"]] == ["run_y", "run_z"]
    completeness = export["completeness"]
    assert completeness["run_count"] == 3
    assert completeness["resolved_run_count"] == 1
    assert completeness["unresolved_run_count"] == 2
    assert completeness["tasks_without_runs"] == ["T002"]
    assert completeness["runs_without_engine"] == 3
    assert completeness["orphan_parent_refs"] == []


def test_round_trip_parse_of_the_produced_json() -> None:
    export = build_mission_export(
        MISSION,
        PLAN,
        [_run("run_r1", "2026-12-01T10:00:00+00:00", task_id="T001")],
        generated_at=GENERATED_AT,
    )
    parsed = json.loads(json.dumps(export, ensure_ascii=False))
    assert parsed == export


def test_run_order_is_deterministic_and_the_same_build_is_byte_equal() -> None:
    runs = [
        _run("run_late", "2026-12-01T12:00:00+00:00", task_id="T001"),
        _run("run_early", "2026-12-01T09:00:00+00:00", task_id="T002"),
        _run("run_b", "2026-12-01T09:00:00+00:00", task_id="T001"),
        _run("run_a", "2026-12-01T09:00:00+00:00", task_id="T002"),
    ]
    first = build_mission_export(MISSION, PLAN, runs, generated_at=GENERATED_AT)
    second = build_mission_export(MISSION, PLAN, runs, generated_at=GENERATED_AT)
    order = [entry["run_id"] for entry in first["runs"]]
    assert order == ["run_a", "run_b", "run_early", "run_late"], "created_at, then run_id"
    task_runs = {task["task_id"]: task["run_ids"] for task in first["plan"]["task_graph"]}
    assert task_runs["T002"] == ["run_a", "run_early"]
    assert task_runs["T001"] == ["run_b", "run_late"]
    assert json.dumps(first, ensure_ascii=False) == json.dumps(second, ensure_ascii=False)


def test_two_event_pages_are_walked_to_the_end_and_every_event_is_counted() -> None:
    runs = [
        _run("run_p1", "2026-12-01T10:00:00+00:00", task_id="T001"),
        _run("run_p2", "2026-12-01T10:05:00+00:00", task_id="T002"),
    ]
    export = build_mission_export(
        MISSION, PLAN, runs, generated_at=GENERATED_AT, fetch_page=_two_page_fetch
    )
    manifest = export["events_manifest"]
    assert manifest["run_count"] == 2, "the manifest lists every run of the export"
    assert [entry["event_count"] for entry in manifest["runs"]] == [6, 6]
    assert manifest["total_event_count"] == 12, "the six synthetic events of each page"
    assert manifest["complete"] is True
    assert manifest["partial_run_count"] == 0
    assert manifest["complete_run_count"] == 2
    for entry in manifest["runs"]:
        assert entry["pages_read"] == 3, "two full pages plus the empty page past the cursor"
        assert entry["complete"] and not entry["partial"]
        assert entry["truncated"] is False
        assert entry["failed"] is False
        assert entry["reason"] is None
    assert export["completeness"]["events_complete"] is True
    assert export["completeness"]["partial_event_runs"] == []


def test_the_paging_waits_between_pages_and_needs_no_delay_after_the_last() -> None:
    delays: list[float] = []
    manifest = build_events_manifest(
        [_run("run_d", "2026-12-01T10:00:00+00:00", task_id="T001")],
        _two_page_fetch,
        delay_seconds=0.02,
        sleep=delays.append,
    )
    assert delays == [0.02, 0.02], "a delay between the pages, none after the empty end page"
    assert manifest["runs"][0]["complete"] is True


def test_paging_stops_at_the_page_bound_and_flags_the_run_partial_as_truncated() -> None:
    entry = read_event_pages("run_cut", _endless_fetch, max_pages=3, delay_seconds=0.0)
    assert entry["pages_read"] == 3
    assert entry["event_count"] == 3
    assert entry["complete"] is False
    assert entry["partial"] is True
    assert entry["truncated"] is True
    assert "bound of 3 pages" in entry["reason"]
    assert "cursor 3 unread" in entry["reason"]
    manifest = build_events_manifest(
        [_run("run_cut", "2026-12-01T10:00:00+00:00", task_id="T001")],
        _endless_fetch,
        max_pages=3,
        delay_seconds=0.0,
    )
    assert manifest["complete"] is False, "a truncated stream is never labelled complete"
    assert manifest["partial_run_count"] == 1
    export = build_mission_export(
        MISSION,
        PLAN,
        [_run("run_cut", "2026-12-01T10:00:00+00:00", task_id="T001")],
        generated_at=GENERATED_AT,
        fetch_page=_endless_fetch,
        max_event_pages=MAX_EVENT_PAGES,
        event_delay_seconds=0.0,
    )
    assert export["completeness"]["events_complete"] is False
    assert export["completeness"]["partial_event_runs"] == ["run_cut"]
    assert export["events_manifest"]["runs"][0]["pages_read"] == MAX_EVENT_PAGES


def test_a_failed_page_flags_the_run_partial_and_keeps_the_pages_already_read() -> None:
    def failing_fetch(run_id: str, cursor: int) -> dict[str, Any]:
        if cursor == 0:
            return {"run": {"run_id": run_id}, "events": _events(1, 2), "next": 2}
        raise RuntimeError("the runner answered 500")

    entry = read_event_pages("run_err", failing_fetch, max_pages=5, delay_seconds=0.0)
    assert entry["event_count"] == 2, "the page read before the failure is counted"
    assert entry["failed"] is True
    assert entry["complete"] is False
    assert entry["partial"] is True
    assert entry["truncated"] is False
    assert "the runner answered 500" in entry["reason"]


def test_a_page_without_next_is_the_end_of_the_stream() -> None:
    def ending_fetch(run_id: str, cursor: int) -> dict[str, Any]:
        return {"run": {"run_id": run_id}, "events": _events(1, 4), "next": None}

    entry = read_event_pages("run_no_next", ending_fetch, max_pages=5, delay_seconds=0.0)
    assert entry["event_count"] == 4
    assert entry["complete"] is True
    assert entry["reason"] is None


def test_without_a_fetch_page_no_event_manifest_is_claimed() -> None:
    export = build_mission_export(
        MISSION, PLAN, [_run("run_n", "2026-12-01T10:00:00+00:00", task_id="T001")],
        generated_at=GENERATED_AT,
    )
    assert "events_manifest" not in export
    assert export["completeness"]["events_complete"] is None
    assert export["completeness"]["partial_event_runs"] == []


def _leaking_fetch(run_id: str, cursor: int) -> dict[str, Any]:
    """A stream whose event payload and page error carry fake secrets."""
    if cursor == 0:
        return {
            "run": {"run_id": run_id},
            "events": [
                {
                    "seq": 1,
                    "type": "tool_use",
                    "text": "env ANTHROPIC_API_KEY=sk-fakeexamplekey0123456789 used",
                }
            ],
            "next": 1,
        }
    return {
        "run": {"run_id": run_id},
        "error": {"detail": "rejected Authorization: Bearer fake.token-value-0123"},
        "events": [],
    }


def test_fake_secret_fixtures_become_the_placeholder_in_redacted_text() -> None:
    traces = [
        "env ANTHROPIC_API_KEY=sk-fakeexamplekey0123456789 printed on stderr",
        "connect failed with postgresql://appuser:fake-pass-0002@db.example.test/app",
        "request rejected Authorization: Bearer fake.token-value-0123",
        "response sent Set-Cookie: session=fake-cookie-value-01; Path=/",
        "worker stored password=hunter2-fake-pass and token ghp_fakefakefakefake1234",
        "DATABASE_URL=postgresql://appuser:fake-pass-0002@db.internal.test/app",
    ]
    for trace in traces:
        redacted = redact_text(trace)
        for secret in FAKE_SECRETS:
            assert secret not in redacted, f"{secret!r} survived redaction in {trace!r}"
        assert REDACTED_TEXT in redacted, f"{trace!r} has no placeholder"
    assert redact_text("DATABASE_URL=postgresql://appuser:fake-pass-0002@db.internal.test/app") == (
        f"DATABASE_URL={REDACTED_TEXT}"
    ), "the whole env-style DSN assignment is scrubbed in one match"


def test_redaction_counts_are_reported_in_the_events_manifest() -> None:
    manifest = build_events_manifest(
        [_run("run_leak", "2026-12-01T10:00:00+00:00", task_id="T001")],
        _leaking_fetch,
        delay_seconds=0.0,
    )
    entry = manifest["runs"][0]
    assert entry["redacted_occurrences"] == 2, "the env key and the bearer token are counted"
    assert manifest["total_redacted_occurrences"] == 2
    clean = build_events_manifest(
        [_run("run_clean", "2026-12-01T10:00:00+00:00", task_id="T002")],
        _two_page_fetch,
        delay_seconds=0.0,
    )
    assert clean["total_redacted_occurrences"] == 0, "benign event text redacts nothing"
    for clean_entry in clean["runs"]:
        assert clean_entry["redacted_occurrences"] == 0


def test_a_normal_prompt_sentence_survives_redaction_unchanged() -> None:
    sentence = (
        "The worker reads the task file, runs the targeted pytest check, and writes "
        "the report to the scratchpad without touching the queue."
    )
    assert redact_text(sentence) == sentence


def test_secret_patterns_are_named_constant_rules() -> None:
    assert SECRET_REDACTIONS, "the rules live in module constants, not inline literals"
    for pattern, replacement in SECRET_REDACTIONS:
        assert isinstance(pattern, re.Pattern)
        assert REDACTED_TEXT in replacement


def test_the_page_payload_is_scrubbed_before_the_reason_is_written() -> None:
    entry = read_event_pages("run_leak", _leaking_fetch, max_pages=5, delay_seconds=0.0)
    assert entry["event_count"] == 1, "the page read before the error page is counted"
    assert entry["failed"] is True
    assert "fake.token-value-0123" not in entry["reason"]
    assert f"Authorization: Bearer {REDACTED_TEXT}" in entry["reason"]
    assert "sk-fakeexamplekey0123456789" not in json.dumps(entry)


def test_no_fake_secret_reaches_the_export_document() -> None:
    leaking_run = _run(
        "run_dsn",
        "2026-12-01T10:00:00+00:00",
        task_id="T001",
        error_code="auth",
        error_message="connect failed with postgresql://appuser:fake-pass-0002@db.example.test/app",
    )
    plain_run = _run(
        "run_plain",
        "2026-12-01T10:05:00+00:00",
        task_id="T002",
        error_message="the run stalled",
    )
    export = build_mission_export(
        MISSION,
        PLAN,
        [leaking_run, plain_run],
        generated_at=GENERATED_AT,
        fetch_page=_leaking_fetch,
        event_delay_seconds=0.0,
    )
    text = json.dumps(export)
    for secret in FAKE_SECRETS:
        assert secret not in text, f"{secret!r} reached the export document"
    assert REDACTED_TEXT in text
    entry = export["runs"][0]
    assert entry["errors"]["message"] == (
        f"connect failed with postgresql://appuser:{REDACTED_TEXT}@db.example.test/app"
    )
    assert entry["error_message"] == entry["errors"]["message"], "the raw copy is scrubbed too"
    assert export["runs"][1]["errors"]["message"] == "the run stalled", "a plain trace stays"


def test_markdown_lists_tasks_with_dependencies_and_per_run_run_ids() -> None:
    runs = [
        _run("run_arch", "2026-12-01T09:00:00+00:00", task_id="T001", role="architect", attempt=1),
        _run(
            "run_work",
            "2026-12-01T10:00:00+00:00",
            task_id="T002",
            role="worker",
            attempt=2,
            status="completed",
            output="rendered the plan",
            files_changed=["mission_export.py"],
            test_notes="pytest test_mission_export passed",
        ),
        _run(
            "run_rev",
            "2026-12-01T11:00:00+00:00",
            task_id="T002",
            role="reviewer",
            attempt=3,
            error_code="gap",
            error_message="no numbers quoted",
        ),
    ]
    markdown = build_mission_markdown(MISSION, PLAN, runs, generated_at=GENERATED_AT)
    assert "# Mission export: m-42" in markdown
    assert "## Plan tasks" in markdown
    assert "### T001 — first" in markdown
    assert "### T002 — second" in markdown
    assert "- depends on: none" in markdown
    assert "- depends on: T001" in markdown
    assert "`run_arch` (architect, attempt 1, status done, engine none)" in markdown
    assert "- result: rendered the plan" in markdown
    assert "- error: gap: no numbers quoted" in markdown
    assert "- files changed: `mission_export.py`" in markdown
    assert "- test notes: pytest test_mission_export passed" in markdown
    assert "## Gaps" in markdown
    assert "- tasks without runs: none" in markdown


def test_markdown_separates_unresolved_runs_with_their_reasons() -> None:
    runs = [
        _run("run_known", "2026-12-01T10:00:00+00:00", task_id="T001"),
        _run("run_no_task", "2026-12-01T09:00:00+00:00"),
        _run("run_stray", "2026-12-01T11:00:00+00:00", task_id="T999"),
    ]
    markdown = build_mission_markdown(MISSION, PLAN, runs, generated_at=GENERATED_AT)
    unresolved = markdown.split("## Unresolved runs", 1)[1].split("## Gaps", 1)[0]
    assert "no task id in the record" in unresolved
    assert "task id T999 is not in the plan" in unresolved
    assert "run_known" not in unresolved, "a plan-linked run belongs to its task, not here"
    assert "run_no_task" in unresolved and "run_stray" in unresolved


def test_markdown_order_is_stable_across_repeated_calls() -> None:
    runs = [
        _run("run_late", "2026-12-01T12:00:00+00:00", task_id="T002", attempt=2),
        _run("run_early", "2026-12-01T08:00:00+00:00", task_id="T002", attempt=1),
        _run("run_arch", "2026-12-01T10:00:00+00:00", task_id="T001", attempt=1),
    ]
    first = build_mission_markdown(MISSION, PLAN, runs, generated_at=GENERATED_AT)
    second = build_mission_markdown(MISSION, PLAN, list(reversed(runs)), generated_at=GENERATED_AT)
    assert first == second, "the same runs must render the same Markdown"
    assert first.index("### T001") < first.index("### T002"), "tasks ordered by task id"
    assert first.index("`run_early`") < first.index("`run_late`"), "attempts by timestamp"


def test_a_five_page_stream_over_every_fixture_run_is_walked_to_the_end() -> None:
    """Every one of the 32 fixture runs reads its whole five-page stream: nothing short,
    nothing guessed, the end page counted as a page read."""
    export = build_mission_export(
        FIXTURE["mission"],
        FIXTURE_PLAN,
        FIXTURE_RUNS,
        generated_at=GENERATED_AT,
        fetch_page=_five_page_fetch,
        event_delay_seconds=0.0,
    )
    manifest = export["events_manifest"]
    assert manifest["run_count"] == FIXTURE_TOTAL_RUNS
    assert manifest["total_event_count"] == FIXTURE_TOTAL_RUNS * PAGE_COUNT * PAGE_EVENTS
    for entry in manifest["runs"]:
        assert entry["event_count"] == PAGE_COUNT * PAGE_EVENTS
        assert entry["pages_read"] == PAGE_COUNT + 1, "the empty page past the last cursor"
        assert entry["complete"] is True
        assert entry["partial"] is False
        assert entry["truncated"] is False
        assert entry["failed"] is False
        assert entry["reason"] is None
    assert manifest["complete"] is True
    assert manifest["partial_run_count"] == 0
    assert manifest["complete_run_count"] == FIXTURE_TOTAL_RUNS
    assert export["completeness"]["events_complete"] is True
    assert export["completeness"]["partial_event_runs"] == []


def test_a_fixture_export_cut_at_a_page_bound_reports_partial_and_its_reason() -> None:
    """A stream longer than the page bound: the walk stops at the bound, every run reads
    only the pages it was allowed to ask for, and the reason names the unread cursor."""
    export = build_mission_export(
        FIXTURE["mission"],
        FIXTURE_PLAN,
        FIXTURE_RUNS,
        generated_at=GENERATED_AT,
        fetch_page=_five_page_fetch,
        max_event_pages=TRUNCATION_PAGE_LIMIT,
        event_delay_seconds=0.0,
    )
    manifest = export["events_manifest"]
    assert manifest["complete"] is False, "a cut stream is never called complete"
    assert manifest["partial_run_count"] == FIXTURE_TOTAL_RUNS
    assert manifest["complete_run_count"] == 0
    assert (
        manifest["total_event_count"]
        == FIXTURE_TOTAL_RUNS * TRUNCATION_PAGE_LIMIT * PAGE_EVENTS
    )
    for entry in manifest["runs"]:
        assert entry["partial"] is True, "the bound stops the walk before the stream ends"
        assert entry["truncated"] is True
        assert entry["failed"] is False
        assert entry["pages_read"] == TRUNCATION_PAGE_LIMIT
        assert entry["event_count"] == TRUNCATION_PAGE_LIMIT * PAGE_EVENTS
        reason = entry["reason"] or ""
        assert f"bound of {TRUNCATION_PAGE_LIMIT} pages" in reason
        assert f"cursor {TRUNCATION_PAGE_LIMIT * PAGE_EVENTS} unread" in reason
    completeness = export["completeness"]
    assert completeness["events_complete"] is False
    assert len(completeness["partial_event_runs"]) == FIXTURE_TOTAL_RUNS
    markdown = render_mission_markdown(export)
    assert "- event streams: partial for" in markdown


def test_run_page_continuation_reads_the_graph_without_losing_or_repeating_a_run() -> None:
    """The 32-run graph asked 10 runs at a time: the cursor of each page continues it, the
    bounded walk sees every run exactly once, and the same call answers the same page."""
    first = run_page(FIXTURE_RUNS, PAGED_RUN_LIMIT)
    newest_order = [
        str(run["run_id"])
        for run in sorted(
            FIXTURE_RUNS,
            key=lambda run: (str(run["created_at"]), str(run["run_id"])),
        )
    ]
    assert first["total_runs"] == FIXTURE_TOTAL_RUNS
    assert first["page_runs"] == PAGED_RUN_LIMIT
    assert first["omitted_runs"] == FIXTURE_TOTAL_RUNS - PAGED_RUN_LIMIT
    assert [run["run_id"] for run in first["runs"]] == newest_order[::-1][:PAGED_RUN_LIMIT]
    seen: list[str] = []
    cursor: str | None = None
    for _page in range(PAGED_PAGE_WALK_MAX):
        page = run_page(FIXTURE_RUNS, PAGED_RUN_LIMIT, cursor)
        assert json.dumps(page) == json.dumps(run_page(FIXTURE_RUNS, PAGED_RUN_LIMIT, cursor))
        seen.extend(str(run["run_id"]) for run in page["runs"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == FIXTURE_TOTAL_RUNS, "every run of the graph is read, none dropped"
    assert len(set(seen)) == len(seen), "no run is answered on two pages"
    assert set(seen) == {str(run["run_id"]) for run in FIXTURE_RUNS}


def test_run_page_refuses_a_zero_limit_and_a_cursor_that_names_no_run() -> None:
    """The two inputs a page cannot answer with: a limit that asks for nothing, and a
    cursor with nothing after the bar that separates created_at from run_id."""
    with pytest.raises(ValueError, match=r"limit must be at least 1"):
        run_page(FIXTURE_RUNS, 0)
    with pytest.raises(ValueError, match=r"must be created_at\|run_id"):
        run_page(FIXTURE_RUNS, PAGED_RUN_LIMIT, "2026-11-20T10:35:00+00:00")
    newest = max(FIXTURE_RUNS, key=lambda run: (str(run["created_at"]), str(run["run_id"])))
    newest_cursor = f"{newest['created_at']}|{newest['run_id']}"
    after_newest = run_page(FIXTURE_RUNS, FIXTURE_TOTAL_RUNS, newest_cursor)
    assert after_newest["page_runs"] == FIXTURE_TOTAL_RUNS - 1
    assert after_newest["omitted_runs"] == 0
    assert after_newest["next_cursor"] is None, "the last page of the graph has no continuation"


def test_the_fake_test_key_bearer_header_and_env_assignment_are_scrubbed() -> None:
    """The three shapes the task names, made of fake values only: a test-shaped key, an
    Authorization header, an env assignment of a DSN; an ordinary prompt survives."""
    traces = [
        f"the mock runner echoed {FAKE_SK_TEST_KEY}",
        f"request rejected Authorization: Bearer {FAKE_SK_TEST_KEY}",
        FAKE_DATABASE_URL_TRACE,
    ]
    for trace in traces:
        redacted = redact_text(trace)
        for secret in FAKE_SECRETS:
            assert secret not in redacted, f"{secret!r} survived redaction in {trace!r}"
        assert REDACTED_TEXT in redacted, f"{trace!r} has no placeholder"
    assert redact_text(FAKE_DATABASE_URL_TRACE) == f"DATABASE_URL={REDACTED_TEXT}"
    prompt = (
        "The worker reads the task file, runs the targeted pytest check, quotes the diff "
        "lines it changed and writes the report to the scratchpad without touching the queue."
    )
    assert redact_text(prompt) == prompt, "benign prompt text is not a secret shape"


def test_a_fake_sk_test_stream_reports_its_redactions_in_the_manifest() -> None:
    entry = read_event_pages("run_fake", _fake_sk_test_fetch, max_pages=5, delay_seconds=0.0)
    assert entry["event_count"] == 1, "the page read before the failing page is counted"
    assert entry["failed"] is True
    assert entry["redacted_occurrences"] == 2, "the echoed key and the bearer header"
    assert FAKE_SK_TEST_KEY not in json.dumps(entry), "the reason carries no fake key"
    assert f"Authorization: Bearer {REDACTED_TEXT}" in (entry["reason"] or "")
    manifest = build_events_manifest(
        [_run("run_fake", "2026-12-01T10:00:00+00:00", task_id="T001")],
        _fake_sk_test_fetch,
        delay_seconds=0.0,
    )
    assert manifest["total_redacted_occurrences"] == 2
    assert FAKE_SK_TEST_KEY not in json.dumps(manifest)


def test_the_schema_version_survives_the_json_round_trip_in_section_order() -> None:
    """The document parses back to itself with the version it carries, and the sections
    keep their order through the round trip."""
    export = build_mission_export(
        FIXTURE["mission"], FIXTURE_PLAN, FIXTURE_RUNS, generated_at=GENERATED_AT
    )
    parsed = json.loads(json.dumps(export, ensure_ascii=False))
    assert parsed == export, "the export parses back to the document it was built from"
    assert parsed["schema_version"] == SCHEMA_VERSION == 1
    assert list(parsed) == [
        "schema_version",
        "mission_root",
        "plan",
        "runs",
        "unresolved_runs",
        "completeness",
    ]
    assert list(parsed["plan"]) == ["summary", "task_graph"]
    assert parsed["completeness"]["run_count"] == FIXTURE_TOTAL_RUNS
    assert parsed["completeness"]["task_count"] == FIXTURE_TASK_TOTAL


def test_markdown_of_the_fixture_graph_lists_every_plan_task_and_run_id() -> None:
    """Completeness of the report: every task id of the plan, every run id of the graph,
    the four sections, and no fake secret anywhere in it."""
    export = build_mission_export(
        FIXTURE["mission"], FIXTURE_PLAN, FIXTURE_RUNS, generated_at=GENERATED_AT
    )
    markdown = render_mission_markdown(export)
    for task in FIXTURE["tasks"]:
        task_id = str(task["id"])
        assert f"### {task_id} — {task['title']}" in markdown, f"{task_id} is not listed"
    assert markdown.count("### ") == FIXTURE_TASK_TOTAL
    for run in FIXTURE_RUNS:
        run_id = str(run["run_id"])
        assert f"`{run_id}`" in markdown, f"{run_id} is named nowhere"
    assert f"# Mission export: {MISSION_ID}" in markdown
    assert f"schema version {SCHEMA_VERSION}" in markdown
    for section in ("## Mission summary", "## Plan tasks", "## Unresolved runs", "## Gaps"):
        assert section in markdown
    assert "- event streams: not read" in markdown, "no fetcher means no stream is claimed"
    for secret in FAKE_SECRETS:
        assert secret not in markdown, f"{secret!r} reached the Markdown report"
    unresolved_section = markdown.split("## Unresolved runs", 1)[1].split("## Gaps", 1)[0]
    assert "no task id in the record" in unresolved_section


def test_the_fixture_build_is_byte_equal_and_ordered_by_created_at_then_run_id() -> None:
    """Two identical calls answer byte for byte, in JSON and in Markdown, and the run
    order is the sort key the paging uses: created_at, run_id breaking ties."""
    ordered = sorted(FIXTURE_RUNS, key=lambda run: (str(run["created_at"]), str(run["run_id"])))
    expected = [str(run["run_id"]) for run in ordered]
    plan_task_ids = {str(task["id"]) for task in FIXTURE["tasks"]}
    resolved_expected = [
        str(run["run_id"]) for run in ordered if run.get("task_id") in plan_task_ids
    ]
    unresolved_expected = [
        str(run["run_id"]) for run in ordered if run.get("task_id") not in plan_task_ids
    ]
    first = build_mission_export(
        FIXTURE["mission"], FIXTURE_PLAN, FIXTURE_RUNS, generated_at=GENERATED_AT
    )
    second = build_mission_export(
        FIXTURE["mission"], FIXTURE_PLAN, FIXTURE_RUNS, generated_at=GENERATED_AT
    )
    assert json.dumps(first, ensure_ascii=False) == json.dumps(second, ensure_ascii=False)
    assert render_mission_markdown(first) == render_mission_markdown(second)
    assert [entry["run_id"] for entry in first["runs"]] == resolved_expected
    assert [entry["run_id"] for entry in first["unresolved_runs"]] == unresolved_expected
    page = run_page(FIXTURE_RUNS, PAGED_RUN_LIMIT)
    assert [run["run_id"] for run in page["runs"]] == expected[::-1][:PAGED_RUN_LIMIT]


def test_a_fake_secret_in_a_fixture_row_is_scrubbed_before_the_report_prints_it() -> None:
    """The fixture rows carry no secret-shaped text (the builder asserts that), so the
    redaction only reaches a copy of a row: the run keeps its task link, its prompt text
    and its own id, and the error line prints the placeholder instead of the fake value."""
    rows = [dict(run) for run in FIXTURE_RUNS]
    victim_id = _worker_run("T07", 1)
    victim = next(row for row in rows if row["run_id"] == victim_id)
    victim["error_code"] = "env"
    victim["error_message"] = FAKE_DATABASE_URL_TRACE
    export = build_mission_export(
        FIXTURE["mission"], FIXTURE_PLAN, rows, generated_at=GENERATED_AT
    )
    markdown = render_mission_markdown(export)
    text = json.dumps(export, ensure_ascii=False)
    for secret in FAKE_SECRETS:
        assert secret not in text, f"{secret!r} reached the fixture export"
        assert secret not in markdown, f"{secret!r} reached the fixture Markdown"
    entry = next(item for item in export["runs"] if item["run_id"] == victim_id)
    assert entry["errors"] == {
        "code": "env",
        "message": f"DATABASE_URL={REDACTED_TEXT}",
        "http_code": None,
    }
    assert entry["error_message"] == entry["errors"]["message"], "the raw copy is scrubbed too"
    assert entry["input"] == victim["input"], "the benign prompt of the row survives"
    assert entry["links"]["task_id"] == "T07", "redaction does not break the task link"
    assert f"- error: env: DATABASE_URL={REDACTED_TEXT}" in markdown


# ---------------------------------------------------------------- mission lineage entry points
#: The synthetic 20-task mission graph of tests/fixtures/mission20_task_fixture.json:
#: 32 run rows, 30 of them carrying lineage refs (1 Architect run, 22 Worker attempts
#: and 7 Reviewer verdicts), 2 carrying none (the unrelated run and the legacy row), a
#: plan of 20 tasks and two retried tasks.  Every entry-point test below resolves this
#: one graph, so the ids the assertions name are the ids the fixture writes.
FIXTURE_PATH = Path(__file__).with_name("fixtures") / "mission20_task_fixture.json"
#: read once at import: a fixture rebuilt with another shape trips the pinned counts
#: here rather than quietly resolving a different graph
FIXTURE: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
FIXTURE_RUNS: list[dict[str, Any]] = FIXTURE["runs"]
FIXTURE_PLAN: dict[str, Any] = {"tasks": FIXTURE["tasks"]}
MISSION_ID: str = str(FIXTURE["mission"]["mission_id"])
#: the Architect run that wrote the 20-task plan, the run that shares the mission workdir
#: and provider but carries no refs, and the row written before the lineage columns existed
ARCHITECT_RUN_ID: str = next(
    str(run["run_id"]) for run in FIXTURE_RUNS if run["role"] == "architect"
)
UNRELATED_RUN_ID: str = str(FIXTURE["unrelated_run_id"])
LEGACY_RUN_ID: str = str(FIXTURE["legacy_run_id"])
FIRST_TASK_ID: str = str(FIXTURE["tasks"][0]["id"])
LAST_TASK_ID: str = str(FIXTURE["tasks"][-1]["id"])
REVIEWER_RUN_IDS: frozenset[str] = frozenset(
    str(run["run_id"]) for run in FIXTURE_RUNS if run["role"] == "reviewer"
)
#: the Reviewer verdict whose parent is another Reviewer verdict: the re-ask of a review
REVIEWER_REASK_RUN_ID: str = next(
    str(run["run_id"])
    for run in FIXTURE_RUNS
    if run["role"] == "reviewer"
    and run["parent_run"] in REVIEWER_RUN_IDS
)
#: the totals the fixture builder asserts, pinned here so a fixture that no longer has
#: this shape fails these tests instead of grouping a different graph
FIXTURE_TOTAL_RUNS = 32
FIXTURE_MISSION_RUNS = 30
FIXTURE_TASK_TOTAL = 20
#: the rows no explicit ref places: the unrelated run and the legacy row
FIXTURE_UNRESOLVED_RUNS = 2
#: the run ids the fixture gives a mission_id to: the graph the resolver must place
MISSION_RUN_IDS: frozenset[str] = frozenset(
    str(run["run_id"]) for run in FIXTURE_RUNS if run.get("mission_id")
)
#: the graph the Architect entry resolves: every other entry point compares against it
ARCHITECT_GRAPH: LineageGraph = resolve_mission_lineage(
    FIXTURE_RUNS, FIXTURE_PLAN, entry_run_id=ARCHITECT_RUN_ID
)
#: the state namespace the fixture mission carries on the board in the route tests
FIXTURE_NAMESPACE = "syn20"
#: a run row of a second mission, and a mission id with no board row
FOREIGN_MISSION_ID = "mission-syn-other"
FOREIGN_RUN_ID = "run_9001"
ORPHAN_MISSION_ID = "mission-not-on-board"
ORPHAN_RUN_ID = "run_9002"
#: the runs per page the continuation tests ask for, and the bounded walk that reads the
#: whole graph at that page size
PAGED_RUN_LIMIT = 10
PAGED_PAGE_WALK_MAX = -(-FIXTURE_TOTAL_RUNS // PAGED_RUN_LIMIT)
#: asking for no event page at all: the route must read no event stream then
NO_EVENT_PAGES = 0
#: the run the single-run compatibility test exports through the dashboard
COMPAT_RUN: dict[str, Any] = {
    "run_id": "run_solo",
    "role": "worker",
    "session_id": "s-solo",
    "status": "completed",
}
COMPAT_EVENTS: list[dict[str, Any]] = [
    {"kind": "prompt", "text": "single run prompt"},
    {"kind": "text", "text": "the run answered"},
]


def _worker_run(task_id: str, attempt: int) -> str:
    """The Worker run id of one attempt of one plan task, as the fixture wrote it."""
    return next(
        str(run["run_id"])
        for run in FIXTURE_RUNS
        if run["role"] == "worker"
        and run["task_id"] == task_id
        and run["attempt"] == attempt
    )


def _graph_run_ids(graph: LineageGraph) -> set[str]:
    """Every run id the resolver placed into a mission: the Architect runs plus the run
    ids of every attempt, which already carry that attempt's Reviewer chain."""
    return {
        run_id
        for mission_graph in graph["missions"].values()
        for run_id in mission_graph["architect_run_ids"]
    } | {
        run_id
        for mission_graph in graph["missions"].values()
        for task in mission_graph["tasks"].values()
        for attempt in task["attempts"]
        for run_id in attempt["run_ids"]
    }


def _graph_signature(graph: LineageGraph) -> tuple[tuple[Any, ...], ...]:
    """A comparable fingerprint of a resolved graph: its missions, their Architect runs
    and every task's attempts, in the order the resolver put them."""
    return tuple(
        (
            mission_id,
            tuple(sorted(mission_graph["architect_run_ids"])),
            tuple(
                (
                    task_id,
                    attempt["attempt"],
                    tuple(attempt["run_ids"]),
                    tuple(attempt["reviewer_chain"]),
                )
                for task_id, task in sorted(mission_graph["tasks"].items())
                for attempt in task["attempts"]
            ),
        )
        for mission_id, mission_graph in sorted(graph["missions"].items())
    )


def _fixture_run_rows(*, with_foreign: bool = False) -> dict[str, dict[str, Any]]:
    """The fixture rows keyed by run id, plus the row of the second mission when asked."""
    rows = {str(run["run_id"]): dict(run) for run in FIXTURE_RUNS}
    if with_foreign:
        rows[FOREIGN_RUN_ID] = {
            "run_id": FOREIGN_RUN_ID,
            "mission_id": FOREIGN_MISSION_ID,
            "task_id": FIRST_TASK_ID,
            "attempt": 1,
            "role": "worker",
            "created_at": "2026-11-21T08:00:00+00:00",
        }
    return rows


def _fixture_board_store(
    *,
    enabled: bool = True,
    with_foreign: bool = False,
    features_json: str = EXPORT_FLAG_ON,
) -> InMemoryBoardStore:
    """A board with the fixture mission, its plan and one event naming every fixture run
    id: the route reads the graph's run ids from the live state and the event log."""
    store = InMemoryBoardStore()
    store._missions[MISSION_ID] = Mission(
        mission_id=MISSION_ID,
        state_namespace=FIXTURE_NAMESPACE,
        name=str(FIXTURE["mission"]["name"]),
        working_directory=str(FIXTURE["mission"]["working_directory"]),
        enabled=enabled,
    )
    store.update_hermes_config(None, features_json=features_json)
    store.upsert_live_state(
        FIXTURE_NAMESPACE,
        None,
        plan={"summary": "the fixture plan", "tasks": FIXTURE["tasks"]},
        status="done",
        worker_run_id=_worker_run(LAST_TASK_ID, 1),
        reviewer_run_id=REVIEWER_REASK_RUN_ID,
    )
    for run in FIXTURE_RUNS:
        store.append_event(
            FIXTURE_NAMESPACE,
            {"worker_run_id": str(run["run_id"]), "note": "a run of the fixture"},
        )
    if with_foreign:
        store.append_event(
            FIXTURE_NAMESPACE,
            {"worker_run_id": FOREIGN_RUN_ID, "note": "a run of another mission"},
        )
    return store


@asynccontextmanager
async def _fixture_export_client(
    settings: Any,
    *,
    enabled: bool = True,
    with_foreign: bool = False,
    features_json: str = EXPORT_FLAG_ON,
    extra_rows: dict[str, dict[str, Any]] | None = None,
) -> AsyncIterator[tuple[AsyncClient, _ExportManager]]:
    """The app with the fixture mission on the board and the fixture rows in a stub
    manager: the manager's event log answers no reads unless a route asks for pages."""
    rows = _fixture_run_rows(with_foreign=with_foreign)
    rows.update(extra_rows or {})
    manager = _ExportManager(rows, {})
    app = create_app(settings)
    app.state.board_store = _fixture_board_store(
        enabled=enabled,
        with_foreign=with_foreign,
        features_json=features_json,
    )
    await _run_lifespan(app)
    app.state.manager = manager
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        yield client, manager


def test_lineage_from_the_architect_run_groups_the_whole_mission() -> None:
    """The Architect that wrote the plan is an entry of the graph: one mission, its
    Architect run, all 20 plan tasks and every run that carries a mission ref."""
    graph = ARCHITECT_GRAPH
    assert list(graph["missions"]) == [MISSION_ID], "the fixture graph is one mission"
    mission_graph = graph["missions"][MISSION_ID]
    assert mission_graph["architect_run_ids"] == [ARCHITECT_RUN_ID]
    assert len(mission_graph["tasks"]) == FIXTURE_TASK_TOTAL
    assert len(_graph_run_ids(graph)) == FIXTURE_MISSION_RUNS
    assert _graph_run_ids(graph) == MISSION_RUN_IDS
    assert len(graph["unresolved_runs"]) == FIXTURE_UNRESOLVED_RUNS


def test_lineage_from_the_first_task_worker_run_answers_the_architect_graph() -> None:
    """An export started from the Worker run of the plan's first task: the same graph the
    Architect entry answers, run for run, because a Worker hangs under its Architect run."""
    entry = _worker_run(FIRST_TASK_ID, 1)
    graph = resolve_mission_lineage(FIXTURE_RUNS, FIXTURE_PLAN, entry_run_id=entry)
    assert _graph_signature(graph) == _graph_signature(ARCHITECT_GRAPH), f"entry {entry}"
    assert _graph_run_ids(graph) == MISSION_RUN_IDS, "the same 30 runs, no more and no less"
    assert {run["run_id"] for run in graph["unresolved_runs"]} == {
        UNRELATED_RUN_ID,
        LEGACY_RUN_ID,
    }


def test_lineage_from_the_last_task_worker_run_answers_the_architect_graph() -> None:
    """An export started from the Worker run of the plan's last task, a retried task: the
    same graph, since the retry hangs under the verdict of the first attempt."""
    entry = _worker_run(LAST_TASK_ID, 1)
    graph = resolve_mission_lineage(FIXTURE_RUNS, FIXTURE_PLAN, entry_run_id=entry)
    assert _graph_signature(graph) == _graph_signature(ARCHITECT_GRAPH), f"entry {entry}"
    assert _graph_run_ids(graph) == MISSION_RUN_IDS


def test_lineage_from_the_reviewer_run_answers_the_architect_graph() -> None:
    """A Reviewer verdict is an entry too, here the re-ask chained under another verdict:
    its graph is the mission the Architect wrote, with the same runs and tasks."""
    graph = resolve_mission_lineage(
        FIXTURE_RUNS,
        FIXTURE_PLAN,
        entry_run_id=REVIEWER_REASK_RUN_ID,
    )
    assert _graph_signature(graph) == _graph_signature(ARCHITECT_GRAPH)
    assert _graph_run_ids(graph) == MISSION_RUN_IDS
    assert len(graph["unresolved_runs"]) == FIXTURE_UNRESOLVED_RUNS


def test_lineage_grouping_survives_shared_and_missing_session_ids() -> None:
    """Runs of the graph made to share one session_id, or to carry no engine session id
    at all: the graph is unchanged, because only mission_id, task_id, attempt and
    parent_run join runs, never the session a run ran in."""
    shared_rows = [dict(run) for run in FIXTURE_RUNS]
    for run in shared_rows:
        run["session_id"] = "one-session-for-the-whole-graph"
    shared_graph = resolve_mission_lineage(
        shared_rows,
        FIXTURE_PLAN,
        entry_run_id=ARCHITECT_RUN_ID,
    )
    assert _graph_signature(shared_graph) == _graph_signature(ARCHITECT_GRAPH)
    assert _graph_run_ids(shared_graph) == MISSION_RUN_IDS

    # the unrelated run moved into the Architect's sessions: still not grouped
    joined_rows = [dict(run) for run in FIXTURE_RUNS]
    architect = next(run for run in joined_rows if run["run_id"] == ARCHITECT_RUN_ID)
    for run in joined_rows:
        if run["run_id"] == UNRELATED_RUN_ID:
            run["session_id"] = architect["session_id"]
            run["claude_session_id"] = architect["claude_session_id"]
    joined_graph = resolve_mission_lineage(
        joined_rows,
        FIXTURE_PLAN,
        entry_run_id=ARCHITECT_RUN_ID,
    )
    assert UNRELATED_RUN_ID not in _graph_run_ids(joined_graph)

    # every run keeps its own session id and no engine session id: the same graph again
    distinct_rows = [dict(run) for run in FIXTURE_RUNS]
    for run in distinct_rows:
        run["claude_session_id"] = None
    distinct_graph = resolve_mission_lineage(
        distinct_rows,
        FIXTURE_PLAN,
        entry_run_id=ARCHITECT_RUN_ID,
    )
    assert _graph_signature(distinct_graph) == _graph_signature(ARCHITECT_GRAPH)
    assert len(distinct_graph["unresolved_runs"]) == FIXTURE_UNRESOLVED_RUNS


def test_the_unrelated_run_is_absent_from_the_graph_and_stays_unresolved() -> None:
    """The run sharing the mission's workdir and provider but no refs is not grouped into
    any mission or task: it is absent from the graph and named in unresolved_runs, with
    a reason saying which refs it lacks."""
    graph = ARCHITECT_GRAPH
    assert UNRELATED_RUN_ID not in _graph_run_ids(graph), "cwd and provider join nothing"
    reasons = {run["run_id"]: run["reason"] for run in graph["unresolved_runs"]}
    assert UNRELATED_RUN_ID in reasons, "the unrelated run is not dropped"
    assert "no mission_id" in reasons[UNRELATED_RUN_ID]
    assert "no task_id" in reasons[UNRELATED_RUN_ID]
    task_run_ids = {
        run_id
        for task in graph["missions"][MISSION_ID]["tasks"].values()
        for attempt in task["attempts"]
        for run_id in attempt["run_ids"]
    }
    assert UNRELATED_RUN_ID not in task_run_ids, "the unrelated run joins no task"


def test_the_legacy_run_without_refs_is_unresolved_with_a_reason() -> None:
    """A row written before the lineage columns existed lands in unresolved_runs with a
    reason, not in a task: the resolver says plainly that it has nothing to join by."""
    graph = ARCHITECT_GRAPH
    assert LEGACY_RUN_ID not in _graph_run_ids(graph)
    reason = next(
        run["reason"]
        for run in graph["unresolved_runs"]
        if run["run_id"] == LEGACY_RUN_ID
    )
    assert "no mission_id" in reason and "no task_id" in reason, reason
    assert "legacy" in reason, "the reason names the shape of the row"
    assert LEGACY_RUN_ID not in graph["missions"], "no mission of its own"


def test_lineage_counts_match_the_fixture() -> None:
    """The counts the export tests pin, read off the fixture file itself: its rows, its
    plan tasks, the retried tasks, the Reviewer verdicts and the plan dependency lines."""
    assert len(FIXTURE_RUNS) == FIXTURE_TOTAL_RUNS
    assert len(FIXTURE_PLAN["tasks"]) == FIXTURE_TASK_TOTAL
    assert len(MISSION_RUN_IDS) == FIXTURE_MISSION_RUNS
    mission_graph = ARCHITECT_GRAPH["missions"][MISSION_ID]
    assert len(mission_graph["tasks"]) == FIXTURE_TASK_TOTAL
    assert len(mission_graph["architect_run_ids"]) == 1
    retried = {
        task_id
        for task_id, task in mission_graph["tasks"].items()
        if len(task["attempts"]) > 1
    }
    assert retried == set(FIXTURE["retry_task_ids"]), "the fixture's retried tasks are placed"
    chains = {
        (task_id, attempt["attempt"]): tuple(attempt["reviewer_chain"])
        for task_id, task in mission_graph["tasks"].items()
        for attempt in task["attempts"]
        if attempt["reviewer_chain"]
    }
    assert len(REVIEWER_RUN_IDS) == 7, "the fixture carries 7 Reviewer verdicts"
    assert sum(len(chain) for chain in chains.values()) == len(REVIEWER_RUN_IDS)
    reask_parent = next(
        run["parent_run"]
        for run in FIXTURE_RUNS
        if run["run_id"] == REVIEWER_REASK_RUN_ID
    )
    two_verdict_chains = {chain for chain in chains.values() if len(chain) == 2}
    assert two_verdict_chains == {(reask_parent, REVIEWER_REASK_RUN_ID)}, "the re-ask follows it"
    assert len(ARCHITECT_GRAPH["unresolved_runs"]) == FIXTURE_UNRESOLVED_RUNS
    plan_dependencies = {
        str(task["id"]): list(task["dependencies"]) for task in FIXTURE["tasks"]
    }
    assert all(
        mission_graph["tasks"][task_id]["dependencies"] == dependencies
        for task_id, dependencies in plan_dependencies.items()
    ), "the plan's dependency lines reach the graph"


def test_a_run_of_another_mission_is_not_reached_and_is_named_unresolved() -> None:
    """Rows of a second mission in the same list do not join the graph the entry walks:
    the entry filter drops that mission and names each of its runs in unresolved_runs."""
    rows = [
        *FIXTURE_RUNS,
        {
            "run_id": FOREIGN_RUN_ID,
            "role": "worker",
            "mission_id": FOREIGN_MISSION_ID,
            "task_id": FIRST_TASK_ID,
            "attempt": 1,
        },
    ]
    graph = resolve_mission_lineage(rows, FIXTURE_PLAN, entry_run_id=ARCHITECT_RUN_ID)
    assert list(graph["missions"]) == [MISSION_ID], "only the entry's mission survives"
    reason = next(
        run["reason"]
        for run in graph["unresolved_runs"]
        if run["run_id"] == FOREIGN_RUN_ID
    )
    assert FOREIGN_MISSION_ID in reason
    assert "not reached from the entry run" in reason, reason


def test_an_entry_run_with_no_row_answers_unresolved_and_no_graph() -> None:
    """A run id the rows do not carry is reported unresolved and nothing is grouped: the
    resolver invents no graph for an id it has no row for, and it still names the entry id
    it was asked about alongside the 32 rows it could not place."""
    graph = resolve_mission_lineage(FIXTURE_RUNS, FIXTURE_PLAN, entry_run_id="run_absent")
    assert graph["missions"] == {}, "no row, no graph"
    assert len(graph["unresolved_runs"]) == FIXTURE_TOTAL_RUNS + 1, "every row is left unplaced"
    reasons = {run["run_id"]: run["reason"] for run in graph["unresolved_runs"]}
    assert "run_absent" in reasons
    assert "is not among the run rows given" in reasons["run_absent"], reasons["run_absent"]
    assert len(reasons) == FIXTURE_TOTAL_RUNS + 1, "the entry id is kept beside the 32 rows"


def test_an_entry_run_with_no_lineage_reaches_no_mission() -> None:
    """The unrelated run is a valid entry of itself: with no refs nothing is reached, so
    every row lands in unresolved_runs, the entry itself with the no-refs reason."""
    graph = resolve_mission_lineage(
        FIXTURE_RUNS,
        FIXTURE_PLAN,
        entry_run_id=UNRELATED_RUN_ID,
    )
    assert graph["missions"] == {}, "an entry with no refs groups nothing"
    assert len(graph["unresolved_runs"]) == FIXTURE_TOTAL_RUNS
    entry_reason = next(
        run["reason"]
        for run in graph["unresolved_runs"]
        if run["run_id"] == UNRELATED_RUN_ID
    )
    assert "no mission_id" in entry_reason
    reasons = {run["run_id"]: run["reason"] for run in graph["unresolved_runs"]}
    assert "no task_id" in reasons[LEGACY_RUN_ID], reasons[LEGACY_RUN_ID]
    assert all(
        f"not reached from the entry run {UNRELATED_RUN_ID}" in reasons[run_id]
        for run_id in MISSION_RUN_IDS
    ), "the 30 runs of the mission are named as unreachable, not dropped"
    assert set(reasons) == set(MISSION_RUN_IDS) | {UNRELATED_RUN_ID, LEGACY_RUN_ID}


async def test_route_from_each_entry_run_answers_the_same_runs(settings: Any) -> None:
    """The export route asked from the Architect run, from the Worker run of the plan's
    first and last task and from a Reviewer verdict: the same run page, the same
    unresolved rows and the same total: which run the export starts from changes nothing."""
    entries = (
        ARCHITECT_RUN_ID,
        _worker_run(FIRST_TASK_ID, 1),
        _worker_run(LAST_TASK_ID, 1),
        REVIEWER_REASK_RUN_ID,
    )
    answers: list[dict[str, Any]] = []
    async with _fixture_export_client(settings) as (client, _manager):
        for entry in entries:
            response = await client.get(f"/api/export/mission/{entry}", headers=DASH_HEADER)
            assert response.status_code == 200, f"entry {entry} answered {response.status_code}"
            answers.append(response.json())
    page = [run["run_id"] for run in answers[0]["runs"]]
    left_over = [run["run_id"] for run in answers[0]["unresolved_runs"]]
    for entry, body in zip(entries, answers, strict=True):
        assert [run["run_id"] for run in body["runs"]] == page, f"entry {entry} grouped others"
        assert [run["run_id"] for run in body["unresolved_runs"]] == left_over
        assert body["completeness"]["run_count"] == FIXTURE_TOTAL_RUNS
    assert len(page) + len(left_over) == FIXTURE_TOTAL_RUNS, "no run of the graph is dropped"
    # the export lists a run under a task only when the plan links it to one, so the
    # Architect run that wrote the plan sits in unresolved_runs beside the two no-ref rows
    assert set(page) == MISSION_RUN_IDS - {ARCHITECT_RUN_ID}
    assert set(left_over) == {ARCHITECT_RUN_ID, UNRELATED_RUN_ID, LEGACY_RUN_ID}
    task_run_ids = {
        run_id
        for task in answers[0]["plan"]["task_graph"]
        for run_id in task["run_ids"]
    }
    assert UNRELATED_RUN_ID not in task_run_ids and LEGACY_RUN_ID not in task_run_ids


async def test_route_pages_the_graph_and_the_cursor_leaves_no_run_unread(settings: Any) -> None:
    """A 32-run graph asked 10 runs at a time: each page names what it left out and the
    cursor that reads it, and the bounded walk reads every run exactly once."""
    body: dict[str, Any] = {}
    cursor = ""
    seen: list[str] = []
    remaining = FIXTURE_TOTAL_RUNS
    async with _fixture_export_client(settings) as (client, manager):
        for _page in range(PAGED_PAGE_WALK_MAX):
            response = await client.get(
                f"/api/export/mission/{ARCHITECT_RUN_ID}",
                params={
                    "cursor": cursor,
                    "max_runs": PAGED_RUN_LIMIT,
                    "max_event_pages": NO_EVENT_PAGES,
                },
                headers=DASH_HEADER,
            )
            assert response.status_code == 200
            body = response.json()
            continuation = body["continuation"]
            #: a page answers its plan-linked runs and the rows the graph cannot place,
            #: beside each other: both are runs the cursor has advanced past
            page_runs = [
                run["run_id"] for run in body["runs"] + body["unresolved_runs"]
            ]
            assert continuation["runs_total"] == remaining, "the cursor names what is unread"
            assert continuation["runs_in_page"] == len(page_runs)
            assert continuation["runs_omitted"] == remaining - len(page_runs)
            seen.extend(page_runs)
            remaining -= len(page_runs)
            cursor = continuation["next_cursor"] or ""
            if not continuation["next_cursor"]:
                break
    assert len(seen) == FIXTURE_TOTAL_RUNS, "every run of the graph is read, none dropped"
    assert len(set(seen)) == len(seen), "no run is answered on two pages"
    assert set(seen) == MISSION_RUN_IDS | {UNRELATED_RUN_ID, LEGACY_RUN_ID}
    assert "events_manifest" not in body, "no manifest when no event page is asked"
    assert manager.events.reads == [], "max_event_pages 0 read no event stream"


async def test_route_of_a_run_no_row_carries_is_404(settings: Any) -> None:
    """An entry run with no run row is a 404 before any run is read: the runner has no
    graph for an id it does not have."""
    async with _fixture_export_client(settings) as (client, manager):
        response = await client.get("/api/export/mission/run_absent", headers=DASH_HEADER)
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    assert "run_absent" in response.json()["error"]["message"]
    assert manager.events.reads == []


async def test_route_of_a_run_with_no_lineage_is_404(settings: Any) -> None:
    """The unrelated run has a row but no mission ref: there is no graph to export, so
    the route answers 404 with the reason instead of an empty document."""
    async with _fixture_export_client(settings) as (client, manager):
        response = await client.get(
            f"/api/export/mission/{UNRELATED_RUN_ID}",
            headers=DASH_HEADER,
        )
    assert response.status_code == 404
    assert "no mission lineage" in response.json()["error"]["message"]
    assert manager.events.reads == []


async def test_route_of_a_mission_with_no_board_row_is_404(settings: Any) -> None:
    """A run whose mission_id names nothing on the board is a 404: the lineage has no
    board row to export from."""
    async with _fixture_export_client(
        settings,
        extra_rows={
            ORPHAN_RUN_ID: {
                "run_id": ORPHAN_RUN_ID,
                "mission_id": ORPHAN_MISSION_ID,
                "task_id": FIRST_TASK_ID,
                "attempt": 1,
                "role": "worker",
                "created_at": "2026-11-21T08:00:00+00:00",
            },
        },
    ) as (client, _manager):
        response = await client.get(f"/api/export/mission/{ORPHAN_RUN_ID}", headers=DASH_HEADER)
    assert response.status_code == 404
    assert ORPHAN_MISSION_ID in response.json()["error"]["message"]


async def test_a_disabled_mission_answers_403(settings: Any) -> None:
    """A board row with enabled false is not readable: the route answers 403 naming the
    mission, and it reads no run rows to decide that."""
    async with _fixture_export_client(settings, enabled=False) as (client, manager):
        response = await client.get(
            f"/api/export/mission/{ARCHITECT_RUN_ID}",
            headers=DASH_HEADER,
        )
    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"
    assert MISSION_ID in response.json()["error"]["message"]
    assert manager.events.reads == []


async def test_a_graph_reaching_another_mission_answers_403(settings: Any) -> None:
    """The fixture graph holding a run row of a second mission: the actor may not read
    every run of that graph, so the route refuses it and names the foreign mission."""
    async with _fixture_export_client(settings, with_foreign=True) as (client, _manager):
        response = await client.get(
            f"/api/export/mission/{ARCHITECT_RUN_ID}",
            headers=DASH_HEADER,
        )
    assert response.status_code == 403
    body = response.json()
    assert body["code"] == "forbidden"
    assert FOREIGN_MISSION_ID in body["error"]["message"]


async def test_route_without_the_dashboard_header_is_403(settings: Any) -> None:
    """The same guard every dashboard-sent board route uses: no header, no graph, before
    any run row or event stream is read."""
    async with _fixture_export_client(settings) as (client, manager):
        response = await client.get(f"/api/export/mission/{ARCHITECT_RUN_ID}")
    assert response.status_code == 403
    assert response.json()["code"] == "guard"
    assert manager.events.reads == []


async def test_flag_off_answers_404_exactly_like_an_unmounted_path(settings: Any) -> None:
    """With mission_export off the mission export answers like a path nothing mounted:
    the same status and the same body as a route the app never mounted, and no run read."""
    async with _fixture_export_client(
        settings,
        features_json=EXPORT_FLAG_OFF,
    ) as (client, manager):
        as_json = await client.get(
            f"/api/export/mission/{ARCHITECT_RUN_ID}",
            headers=DASH_HEADER,
        )
        as_markdown = await client.get(
            f"/api/export/mission/{ARCHITECT_RUN_ID}/markdown",
            headers=DASH_HEADER,
        )
        never_mounted = await client.get("/api/export/mission/not-a-route/never-mounted")
    assert as_json.status_code == as_markdown.status_code == 404
    assert as_json.json() == as_markdown.json() == never_mounted.json()
    assert as_json.json() == {"detail": "Not Found"}
    assert manager.events.reads == []


async def test_mission_markdown_route_names_the_unresolved_runs(settings: Any) -> None:
    """The Markdown of the whole fixture graph carries the plan, names the two runs with
    no plan link as unresolved and says nothing about a continuation because nothing was
    left out; a cut page says which runs are missing and how to ask for them."""
    async with _fixture_export_client(settings) as (client, _manager):
        whole = await client.get(
            f"/api/export/mission/{ARCHITECT_RUN_ID}/markdown",
            headers=DASH_HEADER,
        )
        page = await client.get(
            f"/api/export/mission/{ARCHITECT_RUN_ID}/markdown",
            params={"max_runs": PAGED_RUN_LIMIT},
            headers=DASH_HEADER,
        )
    assert whole.status_code == 200
    assert whole.headers["content-type"].startswith("text/markdown")
    assert "attachment; filename=" in whole.headers["content-disposition"]
    assert "## Unresolved runs" in whole.text
    for run_id in (UNRELATED_RUN_ID, LEGACY_RUN_ID):
        assert f"`{run_id}`" in whole.text, f"{run_id} is named, not dropped"
    assert "## Continuation" not in whole.text, "the whole graph fits one page"
    assert page.status_code == 200
    assert "## Continuation" in page.text
    omitted = FIXTURE_TOTAL_RUNS - PAGED_RUN_LIMIT
    assert f"{omitted} older runs are not on this page" in page.text
    assert "ask for the next page with cursor=" in page.text


def test_single_run_export_route_keeps_its_run_and_events_shape() -> None:
    """The single-run export of the dashboard keeps its URL, its {run, events} payload
    and its attachment name after the mission export routes were mounted beside it."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/events"):
            return httpx.Response(200, json={"run": COMPAT_RUN, "events": COMPAT_EVENTS})
        return httpx.Response(404, json={"detail": "not found"})

    app = create_dashboard_app(
        DashboardSettings(runner_url="http://runner.test"),
        transport=httpx.MockTransport(handler),
    )
    #: the dashboard guards its host header, so the client must ask from an allowed host
    with TestClient(app, base_url="http://localhost") as dashboard_app:
        json_response = dashboard_app.get(
            f"/api/runs/{COMPAT_RUN['run_id']}/export",
            params={"format": "json"},
        )
        markdown_response = dashboard_app.get(f"/api/runs/{COMPAT_RUN['run_id']}/export")
    assert json_response.status_code == 200
    assert set(json_response.json()) == {"run", "events"}, "not the mission document"
    assert json_response.json()["run"]["run_id"] == COMPAT_RUN["run_id"]
    assert [event["kind"] for event in json_response.json()["events"]] == ["prompt", "text"]
    assert "attachment; filename=" in json_response.headers["content-disposition"]
    assert markdown_response.status_code == 200
    assert markdown_response.headers["content-type"].startswith("text/markdown")
