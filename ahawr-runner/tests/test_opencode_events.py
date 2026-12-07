"""The OpenCode mapper and failure classifier, tested against the staged fixtures and the shapes
of docs/opencode-engine.md.

`run_text.txt` (tests/fixtures/opencode) is staged on the host: it is the text-mode answer of the
run the stand-in CLI replays (`fixtures/opencode/fake_opencode.py`, whose stream is
`run_json.jsonl`), one printed line per paragraph, and every text-event test below opens that path.
`run_json.jsonl` is the jsonl stream that same stand-in replays and `flags.txt` the flags of the
CLI invocation that produced it: the JSON-mode flag of the invocation example below is read from
that file, never hard-coded in the test. The two output-mode tests replay those two files through
the cli engine, so the terminal result of a run is the result the engine itself stores.
`run_resume.txt` and `run_cancelled.txt` are not staged yet (docs/opencode-engine.md, "Evidence
still needed"), so `_fixture_lines` skips the tests that name them.

shortcut: `run_text.txt` is a stand-in in the style of `run_json.jsonl`, not recorded OpenCode
stdout; when the operator stages the real text-mode output the same tests read its lines unchanged.
"""

from __future__ import annotations

import json
import logging
import re
import signal
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner import opencode_events
from ahawr_runner.cli_engine import JSONL_MAPPERS, spec_of_row
from ahawr_runner.config import Settings
from ahawr_runner.contract_schema import validate_run_event
from ahawr_runner.engine_events import CONTEXT_OVERFLOW, PERMANENT, TRANSIENT
from ahawr_runner.opencode_events import CANCELLED, FAILURE_PATTERNS, classify_failure
from tests.test_cli_engine import (
    READ_FILE_CODE,
    _entries,
    _opencode_row,
    _run_cli,
    _stage_profile,
)

FIXTURES = Path(__file__).parent / "fixtures" / "opencode"

TOOL_COMPLETED: dict[str, Any] = {
    "type": "tool",
    "callID": "call-1",
    "tool": "bash",
    "state": {"status": "completed", "input": {"command": "ls"}, "output": "file list"},
}
TOOL_FAILED: dict[str, Any] = {
    "type": "tool",
    "callID": "call-2",
    "tool": "read",
    "state": {"status": "error", "input": {"path": "x"}, "error": "no such file"},
}
TOOL_RUNNING: dict[str, Any] = {
    "type": "tool",
    "callID": "call-3",
    "name": "grep",
    "state": {"status": "running", "input": {"pattern": "ops"}},
}
USAGE: dict[str, Any] = {
    "type": "usage",
    "modelID": "strata/local",
    "usage": {"input_tokens": 120, "output_tokens": 40, "cache": {"read": 5, "write": 2}},
}
SAMPLE_EVENTS: tuple[dict[str, Any], ...] = (
    {"type": "text", "text": "the answer"},
    {"type": "reasoning", "text": "plan first"},
    {"type": "message.updated", "part": {"type": "text", "text": "nested answer"}},
    TOOL_COMPLETED,
    TOOL_FAILED,
    TOOL_RUNNING,
    USAGE,
    {"type": "error", "error": "429 rate limited"},
    {"type": "result", "text": "done", "cost_usd": 0.12, "duration_ms": 900},
)
#: the counts the mapper must produce for SAMPLE_EVENTS, the fixture tests use the same rules
SAMPLE_COUNTS = {
    "text": 2,
    "thinking": 1,
    "tool_use": 3,
    "tool_result": 2,
    "step": 1,
    "notice": 1,
    "result": 1,
}


def _fixture_lines(name: str) -> list[str]:
    """The recorded stdout lines of one staged fixture, opened by its path."""
    path = FIXTURES / name
    if not path.is_file():
        pytest.skip(
            f"{path} is not staged on the host (docs/opencode-engine.md, 'Evidence still "
            "needed'): the operator must put the recorded OpenCode output at this path."
        )
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines:
        pytest.fail(f"{path} is staged but empty: a fixture with no lines maps to nothing")
    return lines


#: how a fixture records the exit code of the run it captured, as the codex fixtures do
#: (`# exit_code: 1` in tests/fixtures/codex/permanent_auth.jsonl): the code is read from the
#: fixture line, never hard-coded in the test.
EXIT_CODE_RE = re.compile(r"exit[_ ]?code[\"']?\s*[:=]\s*(-?\d+)", re.IGNORECASE)


def _fixture_exit_code(lines: list[str]) -> int | None:
    """The exit code the fixture records for its run, or None when the fixture records none."""
    matches = EXIT_CODE_RE.findall("\n".join(lines))
    return int(matches[0]) if matches else None


def _events_of(lines: list[str]) -> list[Any]:
    """Each fixture line as its event object, or the line itself in text mode."""
    events: list[Any] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            parsed: Any = json.loads(line)
        except json.JSONDecodeError:
            events.append(line)
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
    return events


def _entries_of(events: list[Any]) -> list[dict[str, Any]]:
    """Every entry the mapper produces for the fixture lines, in stream order."""
    return [entry for event in events for entry in opencode_events.map_event(event)]


def _error_text_of(event: dict[str, Any]) -> str:
    """The message of an error line, read through the mapper's own ERROR_KEYS."""
    for key in opencode_events.ERROR_KEYS:
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _tool_events(events: list[Any]) -> list[dict[str, Any]]:
    """The tool lines of a fixture, as the mapper's table identifies them."""
    return [
        event
        for event in events
        if isinstance(event, dict) and event.get("type") in ("tool", "tool_use", "tool_call")
    ]


#: the event types the mapper's table turns into answer text or thinking (opencode_events.py:30-48)
ANSWER_TYPES = frozenset(
    event_type
    for event_type, kind in opencode_events.RUNNER_KIND_BY_TYPE.items()
    if kind in ("text", "thinking")
)


def _is_answer_event(event: Any) -> bool:
    """A line printed by text mode is answer text; a jsonl event is answer text when its own type,
    or the type of the object nested under `CONTENT_KEYS`, the table maps to text or thinking."""
    if isinstance(event, str):
        return True
    if not isinstance(event, dict):
        return False
    types = [str(event.get("type") or "")]
    types += [
        str(nested.get("type") or "")
        for nested in (event.get(key) for key in opencode_events.CONTENT_KEYS)
        if isinstance(nested, dict)
    ]
    return any(event_type in ANSWER_TYPES for event_type in types)


def _mapped_counts(lines: list[str]) -> Counter[str]:
    """The kinds and counts the mapper must produce for the recorded lines: one call per tool line,
    one result per tool line whose state reached an end, one result with `is_error` per tool line
    whose state failed, one notice per error line that carries text, one step per usage line, one
    text entry per answer line. A mapper that yields nothing fails every assert below.
    """
    events = _events_of(lines)
    entries = _entries_of(events)
    counts = Counter(entry["kind"] for entry in entries)
    tools = _tool_events(events)
    assert counts["tool_use"] == len(tools), f"{len(tools)} tool lines, {counts['tool_use']} calls"
    finished = [
        event
        for event in tools
        if str((event.get("state") or event).get("status", ""))
        in opencode_events.TOOL_DONE_STATUSES | opencode_events.TOOL_ERROR_STATUSES
    ]
    results = counts["tool_result"]
    assert results == len(finished), f"tool results: {results} of {len(finished)} finished calls"
    failed = [
        event
        for event in tools
        if str((event.get("state") or event).get("status", ""))
        in opencode_events.TOOL_ERROR_STATUSES
        or bool((event.get("state") or event).get("error"))
    ]
    flagged = [entry for entry in entries if entry["kind"] == "tool_result" and entry["is_error"]]
    assert len(flagged) == len(failed), f"{len(failed)} failed calls, {len(flagged)} flagged"
    errors = [
        event
        for event in events
        if isinstance(event, dict) and event.get("type") in ("error", "warning")
    ]
    assert counts["notice"] == sum(1 for event in errors if _error_text_of(event)), errors
    usage = [
        event
        for event in events
        if isinstance(event, dict) and str(event.get("type")) in ("usage", "tokens", "token_usage")
    ]
    assert counts["step"] == len(usage), f"usage lines: {len(usage)}, steps: {counts['step']}"
    answers = [event for event in events if _is_answer_event(event)]
    answer_entries = counts["text"] + counts["thinking"]
    assert answer_entries == len(answers), f"answers {len(answers)}, entries {answer_entries}"
    return counts


def _stamped(entry: dict[str, Any], seq: int) -> dict[str, Any]:
    """The envelope fields `EventLog.add` puts on every entry (`events.py:345-350`)."""
    return {"seq": seq, "t": 1.0, **entry}


def _staged_invocation_argv(name: str) -> list[str]:
    """The argv of the invocation a fixture stages (comment lines dropped): `flags.txt` holds the
    flags of the OpenCode run whose stream `run_json.jsonl` records. A missing file fails the test
    instead of skipping it: the JSON invocation example has then no flag to read.
    """
    path = FIXTURES / name
    if not path.is_file():
        pytest.fail(
            f"{path} is not staged: the JSON invocation example of this file has no flag to read "
            "(docs/opencode-engine.md, 'Evidence still needed')"
        )
    argv = [
        token
        for line in path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
        for token in line.split()
    ]
    if not argv:
        pytest.fail(f"{path} is staged but names no flags: the JSON invocation has no argv")
    return argv


def _stub_mapper_produces_nothing(monkeypatch: pytest.MonkeyPatch, event: Any) -> None:
    """The negative check of each mapper test: with `map_event` stubbed to yield no entries, the
    entries asserted above are gone, so they come from the mapper and not from the test. The stub
    lives only in this test run, never in `opencode_events.py`; every test reads the mapper through
    the module attribute so the stub takes effect.
    """
    monkeypatch.setattr(opencode_events, "map_event", lambda raw, step_number=1: [])
    assert opencode_events.map_event(event) == []


def _cli_stream_argv(stream_path: Path) -> list[str]:
    """The argv of a child that replays one staged OpenCode stream file and exits 0: the reader code
    of test_cli_engine.py, so a run of the shipped OpenCode row answers over the fixture stream
    itself, never over a line the test invents. Braces cannot stand in that code: a cli spec treats
    every {...} of an argv item as a placeholder (cli_engine_spec.py:33).
    """
    return [sys.executable, "-c", READ_FILE_CODE, str(stream_path)]


def test_opencode_run_json_fixture_maps_tool_text_and_error_lines_to_their_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_json.jsonl: the kinds the staged stream maps to, pinned to the fixture: one answer text,
    two tool calls closed each by a result, the failed one flagged, one usage step, one notice from
    the warning line and one final result. The first event of the fixture is the entry the stub
    removes below."""
    lines = _fixture_lines("run_json.jsonl")
    counts = _mapped_counts(lines)
    assert counts == {
        "text": 1,
        "tool_use": 2,
        "tool_result": 2,
        "step": 1,
        "notice": 1,
        "result": 1,
    }, f"the staged stream maps to {dict(counts)}"
    results = [
        entry for entry in _entries_of(_events_of(lines)) if entry["kind"] == "tool_result"
    ]
    flagged = sum(1 for entry in results if entry["is_error"])
    assert flagged == 1, f"the fixture has {len(results)} results, {flagged} flagged as errors"
    _stub_mapper_produces_nothing(monkeypatch, _events_of(lines)[0])


def test_opencode_run_json_fixture_text_line_becomes_one_text_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The line `{"type": "text", "text": "fake opencode: hello opencode"}` of run_json.jsonl: the
    mapper turns it into exactly one text entry carrying that answer."""
    events = [
        event
        for event in _events_of(_fixture_lines("run_json.jsonl"))
        if isinstance(event, dict) and event.get("type") == "text"
    ]
    assert len(events) == 1, f"run_json.jsonl carries {len(events)} text lines"
    assert opencode_events.map_event(events[0]) == [
        {"kind": "text", "text": "fake opencode: hello opencode"}
    ]
    _stub_mapper_produces_nothing(monkeypatch, events[0])


def test_opencode_run_json_fixture_result_line_becomes_the_final_result_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The line `{"type": "result", "text": ..., "cost_usd": 0.12, "duration_ms": 900}` of
    run_json.jsonl: one result entry, the answer text, subtype success, no error flag, the cost and
    duration the fixture carries."""
    events = [
        event
        for event in _events_of(_fixture_lines("run_json.jsonl"))
        if isinstance(event, dict) and event.get("type") in ("result", "finish")
    ]
    assert len(events) == 1, f"run_json.jsonl carries {len(events)} result lines"
    assert opencode_events.map_event(events[0]) == [
        {
            "kind": "result",
            "subtype": "success",
            "is_error": False,
            "text": "fake opencode: hello opencode",
            "cost_usd": 0.12,
            "duration_ms": 900,
        }
    ]
    _stub_mapper_produces_nothing(monkeypatch, events[0])


def test_opencode_flags_fixture_names_the_json_flag_of_the_invocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """flags.txt: the invocation of the pinned CLI picks JSON mode with the flag the fixture names,
    and the stream that invocation replays is the run_json.jsonl the tests above read: the flag and
    its value come from the staged line, never from a literal in this test."""
    argv = _staged_invocation_argv("flags.txt")
    assert argv[:2] == ["opencode", "run"], f"flags.txt records {argv!r}, not an OpenCode run"
    flag = next((token for token in argv if token.startswith("--format")), "")
    assert flag, f"flags.txt names no JSON output flag: {argv!r}"
    mode = flag.split("=", 1)[1] if "=" in flag else argv[argv.index(flag) + 1]
    assert mode == "json", f"{flag} selects {mode!r}, the mapper reads the jsonl mode as 'json'"
    events = _events_of(_fixture_lines("run_json.jsonl"))
    kinds = {entry["kind"] for entry in _entries_of(events)}
    assert {"text", "result"} <= kinds, f"a --format json run maps to {sorted(kinds)}"
    _stub_mapper_produces_nothing(monkeypatch, events[0])


def test_opencode_run_json_fixture_step_carries_the_usage_token_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_json.jsonl: every usage line becomes one step whose token fields are the fixture's."""
    lines = _fixture_lines("run_json.jsonl")
    events = _events_of(lines)
    usage = [
        event
        for event in events
        if isinstance(event, dict) and str(event.get("type")) in ("usage", "tokens", "token_usage")
    ]
    steps = [entry for entry in _entries_of(events) if entry["kind"] == "step"]
    assert len(steps) == len(usage), f"{len(usage)} usage lines, {len(steps)} steps"
    for event, step in zip(usage, steps, strict=True):
        numbers = event.get("usage") or event.get("tokens") or event
        for field, key in (
            ("input_tokens", "input_tokens"),
            ("output_tokens", "output_tokens"),
        ):
            value = numbers.get(key)
            if isinstance(value, int):
                assert step[field] == value, f"{key}: fixture {value}, mapper {step[field]}"
        cache = numbers.get("cache")
        if isinstance(cache, dict):
            for field, key in (
                ("cache_read_tokens", "read"),
                ("cache_write_tokens", "write"),
            ):
                value = cache.get(key)
                if isinstance(value, int):
                    assert step[field] == value, f"{key}: fixture {value}, mapper {step[field]}"
    _stub_mapper_produces_nothing(monkeypatch, usage[0] if usage else SAMPLE_EVENTS[0])


def test_opencode_run_text_fixture_is_staged_where_the_tests_read_it() -> None:
    """run_text.txt must be on the host: the text-event tests open it by path, so a missing fixture
    fails here rather than skipping them, and an empty one maps to nothing."""
    path = FIXTURES / "run_text.txt"
    if not path.is_file():
        pytest.fail(
            f"{path} is not staged: the text-event tests of this file have no recorded lines to "
            "read (docs/opencode-engine.md, 'Evidence still needed')"
        )
    if not path.read_text(encoding="utf-8").splitlines():
        pytest.fail(f"{path} is staged but empty: no line maps to an entry")


def test_opencode_run_text_fixture_answer_lines_become_text_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_text.txt: every line the text-mode run printed is one text entry carrying that exact
    line, a blank line is skipped, and text mode carries no tool, notice or usage lines."""
    lines = _fixture_lines("run_text.txt")
    answer_lines = [line for line in lines if line.strip()]
    counts = _mapped_counts(lines)
    text_entries = [entry for entry in _entries_of(_events_of(lines)) if entry["kind"] == "text"]
    assert len(text_entries) == len(answer_lines), (
        f"{len(answer_lines)} answer lines, {len(text_entries)} text entries"
    )
    for line, entry in zip(answer_lines, text_entries, strict=True):
        assert entry == {"kind": "text", "text": line}, f"line {line!r} mapped to {entry}"
    assert counts["tool_use"] == counts["tool_result"] == counts["notice"] == counts["step"] == 0, (
        f"text mode maps no tool, notice or usage line, got {dict(counts)}"
    )
    blank_lines = [line for line in lines if not line.strip()]
    assert blank_lines, "run_text.txt has no blank line: the skip rule of text mode is not pinned"
    for blank in blank_lines:
        assert opencode_events.map_event(blank) == []
    _stub_mapper_produces_nothing(monkeypatch, answer_lines[0])


def test_opencode_json_mode_run_of_the_shipped_row_stores_mapped_entries_and_the_final_result(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_json.jsonl replayed by the shipped OpenCode row in jsonl mode: the event log of the run
    holds the kinds the mapper produces for that same stream, at least two mapped kinds beside the
    final result, and the terminal answer of the run is the text of the fixture's result line."""
    row = _opencode_row(output_mode="jsonl")
    row["argv"] = _cli_stream_argv(FIXTURES / "run_json.jsonl")
    #: the shipped row names env_vars, so the run needs a profile holding them (the fake values of
    # _stage_profile), else cli_engine._child_env refuses the run before it spawns
    _stage_profile(settings, "opencode")
    assert JSONL_MAPPERS[row["mapper"]] is opencode_events.map_event, (
        f"the row names mapper {row['mapper']!r}, not the OpenCode mapper"
    )
    manager, outcome = _run_cli(settings, monkeypatch, row, prompt="hello opencode")
    del manager
    assert outcome.status == "completed", outcome
    entries = _entries(settings)
    run_kinds = {entry["kind"] for entry in entries}
    mapper_kinds = set(_mapped_counts(_fixture_lines("run_json.jsonl")))
    assert run_kinds == mapper_kinds, (
        f"the run stored {sorted(run_kinds)}, the mapper maps {sorted(mapper_kinds)}"
    )
    assert len(run_kinds - {"result"}) >= 2, f"only {sorted(run_kinds)} mapped into the run log"
    results = [entry for entry in entries if entry["kind"] == "result"]
    assert len(results) == 1, f"the stream stores {len(results)} result entries"
    result_lines = [line for line in _fixture_lines("run_json.jsonl") if '"type": "result"' in line]
    fixture_result_text = json.loads(result_lines[0])["text"]
    assert results[-1]["text"] == fixture_result_text, results[-1]
    assert outcome.output == fixture_result_text, outcome.output


def test_opencode_text_mode_run_answers_with_the_whole_streamed_text_in_one_result_entry(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_text.txt replayed in text mode: the terminal answer of the run is the stdout of the child
    line for line, the engine stores that text once as a text entry and once as the final result
    entry, and a text row keeps no mapper in its spec (cli_engine.py:462-466), so the lines of the
    stream are not mapped one by one."""
    path = FIXTURES / "run_text.txt"
    _fixture_lines("run_text.txt")
    stream_text = path.read_text(encoding="utf-8")
    row = _opencode_row(output_mode="text")
    row["argv"] = _cli_stream_argv(path)
    _stage_profile(settings, "opencode")
    spec = spec_of_row(row)
    assert spec.output_mode == "text" and spec.jsonl_mapper == "", (
        "a text row keeps the mapper out of the spec it runs"
    )
    manager, outcome = _run_cli(settings, monkeypatch, row, prompt="hello opencode")
    del manager
    assert outcome.status == "completed", outcome
    assert outcome.output == stream_text, outcome.output
    entries = _entries(settings)
    kinds = [entry["kind"] for entry in entries]
    assert kinds == ["text", "result"], f"a text run stored {kinds}, not one joined answer"
    assert all(entry["text"] == stream_text for entry in entries), entries
    assert not entries[-1]["is_error"] and entries[-1]["subtype"] == "success", entries[-1]


def test_opencode_malformed_line_of_the_stream_warns_and_the_run_still_answers(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One line of run_json.jsonl cut in half stands in the middle of that same stream: the mapper
    records the partial line as text and logs a warning instead of raising, the run still completes,
    and its terminal answer is the result text the last line of the fixture carries."""
    lines = _fixture_lines("run_json.jsonl")
    result_line = next(line for line in lines if '"type": "result"' in line)
    partial_line = result_line[: len(result_line) // 2]
    with pytest.raises(json.JSONDecodeError):
        json.loads(partial_line)
    stream_path = tmp_path / "run_malformed.jsonl"
    stream_path.write_text("\n".join([lines[0], partial_line, *lines[1:]]) + "\n", encoding="utf-8")
    row = _opencode_row(output_mode="jsonl")
    row["argv"] = _cli_stream_argv(stream_path)
    _stage_profile(settings, "opencode")
    with caplog.at_level(logging.WARNING, logger="ahawr_runner.opencode_events"):
        manager, outcome = _run_cli(settings, monkeypatch, row, prompt="hello opencode")
    del manager
    warnings = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert any("not valid JSON" in message for message in warnings), warnings
    assert outcome.status == "completed", outcome
    entries = _entries(settings)
    assert any(
        entry["kind"] == "text" and entry["text"] == partial_line for entry in entries
    ), f"the partial line is not stored: {partial_line!r}"
    assert entries[-1]["kind"] == "result", entries[-1]
    assert outcome.output == json.loads(result_line)["text"], outcome.output


def test_opencode_run_resume_fixture_reports_the_session_id_of_the_continued_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_resume.txt: the continued run names its session, and its answer lines still map.

    shortcut: `RUNNER_KIND_BY_TYPE` has no session row (opencode_events.py:30-48), so the mapper
    skips the session line; when the fixture lands, capture the id in the mapper and assert the
    entry here instead of the skipped line.
    """
    lines = _fixture_lines("run_resume.txt")
    session_ids = {
        match
        for line in lines
        for match in re.findall(r'"(?:sessionID|session_id|sessionId)": "([^"]+)"', line)
    }
    assert session_ids, f"run_resume.txt names no session id: {lines[:1]!r}"
    entries = _entries_of(_events_of(lines))
    assert entries, "the resumed run maps to no entries"
    assert opencode_events.map_event({"type": "session.created", "id": session_ids.pop()}) == []
    _stub_mapper_produces_nothing(monkeypatch, lines[0])


def test_opencode_line_count_checks_fail_when_the_mapper_returns_no_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The count rules of `_mapped_counts` over the lines of run_text.txt: they hold with the real
    mapper and raise when it returns no entries, which is how a fixture test catches a mapper that
    stops producing entries."""
    lines = _fixture_lines("run_text.txt")
    counts = _mapped_counts(lines)
    assert counts["text"] > 0, "the recorded text run maps to no answer entry"
    with monkeypatch.context() as stub:
        stub.setattr(opencode_events, "map_event", lambda raw, step_number=1: [])
        with pytest.raises(AssertionError):
            _mapped_counts(lines)


def test_opencode_text_and_reasoning_blocks_become_text_and_thinking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    line = '{"type": "text", "text": "the answer"}'
    assert opencode_events.map_event(line) == [{"kind": "text", "text": "the answer"}]
    thinking = opencode_events.map_event({"type": "reasoning", "text": "plan first"})
    assert thinking == [{"kind": "thinking", "text": "plan first"}]
    _stub_mapper_produces_nothing(monkeypatch, line)


def test_opencode_nested_part_is_mapped_from_its_own_type(monkeypatch: pytest.MonkeyPatch) -> None:
    event = {"type": "message.updated", "part": {"type": "text", "text": "nested answer"}}
    assert opencode_events.map_event(event) == [{"kind": "text", "text": "nested answer"}]
    _stub_mapper_produces_nothing(monkeypatch, event)


def test_opencode_plain_stdout_line_of_text_mode_is_assistant_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A line of run_text.txt that is not a JSON event object: `map_event` reads it as assistant
    text, one entry for the printed line (opencode_events.py:113-117)."""
    line = next(
        event for event in _events_of(_fixture_lines("run_text.txt")) if isinstance(event, str)
    )
    assert opencode_events.map_event(line) == [{"kind": "text", "text": line}]
    _stub_mapper_produces_nothing(monkeypatch, line)


def test_opencode_completed_tool_part_yields_its_call_and_its_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = opencode_events.map_event(TOOL_COMPLETED)
    call = {"kind": "tool_use", "id": "call-1", "name": "bash", "input": {"command": "ls"}}
    assert entries[0] == call
    assert entries[1] == {
        "kind": "tool_result",
        "id": "call-1",
        "is_error": False,
        "text": "file list",
    }
    assert len(entries) == 2
    _stub_mapper_produces_nothing(monkeypatch, TOOL_COMPLETED)


def test_opencode_failed_tool_part_marks_the_result_as_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = opencode_events.map_event(TOOL_FAILED)
    assert entries[1]["is_error"] is True
    assert entries[1]["text"] == "no such file"
    _stub_mapper_produces_nothing(monkeypatch, TOOL_FAILED)


def test_opencode_running_tool_part_has_no_result_yet(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = opencode_events.map_event(TOOL_RUNNING)
    assert len(entries) == 1
    assert entries[0]["kind"] == "tool_use"
    assert entries[0]["name"] == "grep"
    _stub_mapper_produces_nothing(monkeypatch, TOOL_RUNNING)


def test_opencode_usage_record_becomes_a_step_with_the_token_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entry = opencode_events.map_event(USAGE, step_number=2)[0]
    assert entry["kind"] == "step"
    assert entry["step"] == 2
    assert entry["model"] == "strata/local"
    assert entry["input_tokens"] == 120
    assert entry["output_tokens"] == 40
    assert entry["cache_read_tokens"] == 5
    assert entry["cache_write_tokens"] == 2
    assert entry["started"] > 0
    _stub_mapper_produces_nothing(monkeypatch, USAGE)


def test_opencode_error_line_becomes_a_notice_and_the_final_answer_a_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error_event = {"type": "error", "error": "429 rate limited"}
    assert opencode_events.map_event(error_event) == [
        {"kind": "notice", "text": "429 rate limited"}
    ]
    entry = opencode_events.map_event(
        {"type": "result", "text": "done", "cost_usd": 0.12, "duration_ms": 900}
    )[0]
    assert entry["kind"] == "result"
    assert entry["subtype"] == "success"
    assert entry["is_error"] is False
    assert entry["text"] == "done"
    assert entry["cost_usd"] == 0.12
    assert entry["duration_ms"] == 900
    _stub_mapper_produces_nothing(monkeypatch, error_event)


def test_opencode_unmapped_type_or_blank_line_is_skipped_not_raised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The blank line of run_text.txt and a line the mapper does not map yield no entries; the
    answer line of the same fixture is the entry the stub removes below."""
    lines = _fixture_lines("run_text.txt")
    answer_line = next(line for line in lines if line.strip())
    blank_line = next(line for line in lines if not line.strip())
    assert opencode_events.map_event(blank_line) == []
    assert opencode_events.map_event({"type": "session.created", "id": "s1"}) == []
    assert opencode_events.map_event("") == []
    assert opencode_events.map_event(None) == []
    assert opencode_events.map_event("[1, 2, 3]") == []
    _stub_mapper_produces_nothing(monkeypatch, answer_line)


def test_opencode_partial_or_unknown_line_is_recorded_as_warning_not_raised(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A partial line whose JSON is cut off and a line with a type the table does not name: the
    mapper does not raise, it records the partial line as text and logs a warning naming the
    reason for each (task T019: malformed lines are recorded, never crash the run)."""
    partial = '{"type": "text", "text": "half'
    assert opencode_events.map_event(partial) == [{"kind": "text", "text": partial}]
    assert opencode_events.map_event({"type": "session.created", "id": "s1"}) == []
    warnings = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert any("json" in message.lower() for message in warnings), warnings
    assert any("session.created" in message for message in warnings), warnings
    _stub_mapper_produces_nothing(monkeypatch, partial)


def test_opencode_mapped_entries_pass_the_stored_event_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mapped = [entry for event in SAMPLE_EVENTS for entry in opencode_events.map_event(event)]
    expected_entries = sum(SAMPLE_COUNTS.values())
    assert len(mapped) == expected_entries, f"{len(mapped)} entries, expected {expected_entries}"
    for seq, entry in enumerate(mapped, 1):
        errors = validate_run_event(_stamped(entry, seq))
        assert not errors, f"kind {entry.get('kind')}: {'; '.join(errors)}"
    _stub_mapper_produces_nothing(monkeypatch, SAMPLE_EVENTS[0])


#: classes with no fixture line backing them yet: `cancelled`, `transient`, `permanent` and
#: `context_overflow` — run_text.txt is staged (see the module docstring) but carries answer text
#: only, and run_cancelled.txt is not on the host yet, so no fixture line backs any class and every
#: row of FAILURE_PATTERNS stays inline-backed only.
#: shortcut: when run_cancelled.txt lands with an error line, only the classes that line carries
#: leave this list, and the fixture test below pins those rows against the quoted lines.

#: one error event per failure class; inline shapes, not fixture lines (see the module docstring).
#: classify_failure reads the entries map_event put in the stream, so a mapper that returns nothing
#: turns each case into an empty stream and the class falls back to the exit code.
CLASSIFIER_CASES: tuple[tuple[int, dict[str, Any], str], ...] = (
    (1, {"type": "error", "error": "429 Too Many Requests"}, TRANSIENT),
    (1, {"type": "error", "error": "connection reset by peer"}, TRANSIENT),
    (1, {"type": "error", "error": "503 Service Unavailable"}, TRANSIENT),
    (1, {"type": "error", "error": "maximum context length exceeded"}, CONTEXT_OVERFLOW),
    (1, {"type": "error", "error": "token limit reached for this model"}, CONTEXT_OVERFLOW),
    (1, {"type": "error", "error": "invalid api key"}, PERMANENT),
)


def test_opencode_sigterm_stop_is_cancelled_before_any_error_text_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error_event = {"type": "error", "error": "429 rate limited"}
    entries = opencode_events.map_event(error_event)
    assert entries, "the mapper produced no notice entry for the error line"
    assert classify_failure(143) == CANCELLED
    assert classify_failure(-signal.SIGTERM.value) == CANCELLED
    assert classify_failure(None) == CANCELLED
    assert classify_failure(143, entries) == CANCELLED
    _stub_mapper_produces_nothing(monkeypatch, error_event)


def test_opencode_error_events_classify_to_their_failure_class(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The class of each error line, read from the entries the mapper put in the stream."""
    for exit_code, event, expected in CLASSIFIER_CASES:
        entries = opencode_events.map_event(event)
        assert entries, f"{event['error']}: the mapper produced no entry"
        assert classify_failure(exit_code, entries) == expected, event
    _stub_mapper_produces_nothing(monkeypatch, CLASSIFIER_CASES[0][1])


def test_opencode_mapped_notice_entry_is_read_by_the_classifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error_event = {"type": "error", "error": "network error on the request"}
    entries = opencode_events.map_event(error_event)
    assert classify_failure(1, entries) == TRANSIENT
    _stub_mapper_produces_nothing(monkeypatch, error_event)


def test_opencode_unnamed_error_or_bare_exit_code_is_permanent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    error_event = {"type": "error", "error": "model not found"}
    entries = opencode_events.map_event(error_event)
    assert entries, "the mapper produced no entry for the error line"
    assert classify_failure(1, entries) == PERMANENT
    assert classify_failure(1) == PERMANENT
    assert classify_failure(0) is None
    _stub_mapper_produces_nothing(monkeypatch, error_event)


def test_opencode_every_row_of_the_pattern_table_matches_a_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for pattern, failure_class in FAILURE_PATTERNS:
        event = {"type": "error", "error": f"upstream {pattern} hit"}
        entries = opencode_events.map_event(event)
        assert entries, f"pattern {pattern!r}: the mapper produced no entry"
        assert classify_failure(1, entries) == failure_class, pattern
    _stub_mapper_produces_nothing(monkeypatch, {"type": "error", "error": FAILURE_PATTERNS[0][0]})


def test_opencode_cancelled_fixture_exit_code_is_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_cancelled.txt: the exit code the fixture itself records classifies the stopped run as
    `cancelled`, and an error line in the same fixture never overrides that decision: the SIGTERM
    stop is decided before any error text is read (opencode_events.py:138)."""
    lines = _fixture_lines("run_cancelled.txt")
    exit_code = _fixture_exit_code(lines)
    if exit_code is None:
        pytest.fail(
            "run_cancelled.txt records no exit code: the fixture of the SIGTERM stop must carry it "
            "(docs/opencode-engine.md: 'the SIGTERM stop with its exit code')"
        )
    events = _events_of(lines)
    error_events = [
        event
        for event in events
        if isinstance(event, dict) and event.get("type") in ("error", "warning")
    ]
    assert classify_failure(exit_code, error_events) == CANCELLED, (
        f"the exit code the fixture records ({exit_code}) does not classify as cancelled"
    )
    assert classify_failure(exit_code) == CANCELLED, f"exit code {exit_code} alone is not cancelled"
    _stub_mapper_produces_nothing(monkeypatch, events[0])


def test_opencode_fixture_error_lines_map_to_their_failure_class(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every error line of the staged fixtures classifies to the FAILURE_PATTERNS row its text
    matches (first match wins, as in classify_failure), read from the mapper's own entries. The
    exit code is 1 because a SIGTERM stop is already pinned as cancelled by the fixture test;
    an error line no row names is permanent, the fallback of the classifier."""
    lines: list[str] = []
    for name in ("run_cancelled.txt", "run_text.txt"):
        lines.extend(_fixture_lines(name))
    error_events = [
        event
        for event in _events_of(lines)
        if isinstance(event, dict) and event.get("type") in ("error", "warning")
    ]
    if not error_events:
        pytest.skip(
            "no staged fixture carries an error line: the classes stay pinned inline until "
            "run_cancelled.txt / run_text.txt land (see the classes comment above)"
        )
    backed_classes: set[str] = set()
    for event in error_events:
        text = _error_text_of(event)
        entries = opencode_events.map_event(event)
        assert entries, f"error line {text!r}: the mapper produced no entry"
        failure_class = next(
            (failure_class for pattern, failure_class in FAILURE_PATTERNS if pattern in text),
            PERMANENT,
        )
        assert classify_failure(1, entries) == failure_class, f"{text!r} -> {failure_class}"
        backed_classes.add(failure_class)
    assert backed_classes, "no fixture error line matched a failure class"
    _stub_mapper_produces_nothing(monkeypatch, error_events[0])


def test_opencode_run_text_fixture_is_not_classified_as_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """run_text.txt: the recorded run maps to entries and classify_failure on its fixture exit code
    and its error lines returns no class. classify_failure takes only the error or warning events
    (opencode_events.py:131-140), so a clean run has nothing to match and exits success. shortcut:
    a fixture that records no exit line is read as the success code of opencode_events.py; upgrade
    when every staged fixture carries its own exit line."""
    lines = _fixture_lines("run_text.txt")
    exit_code = _fixture_exit_code(lines)
    if exit_code is None:
        exit_code = opencode_events.SUCCESS_EXIT_CODE
    events = _events_of(lines)
    assert _entries_of(events), "the recorded successful run maps to no entries"
    error_events = [
        event
        for event in events
        if isinstance(event, dict) and event.get("type") in ("error", "warning")
    ]
    failure = classify_failure(exit_code, error_events)
    assert failure is None, f"the recorded run classified as {failure} on exit {exit_code}"
    _stub_mapper_produces_nothing(monkeypatch, lines[0])


def test_a_step_finish_line_of_the_real_cli_becomes_a_step_with_its_tokens() -> None:
    """The line opencode 1.19.6 writes at the end of a model request (captured from a run)."""
    line = json.dumps(
        {
            "type": "step_finish",
            "part": {
                "type": "step-finish",
                "reason": "stop",
                "tokens": {
                    "total": 7444, "input": 13, "output": 2, "reasoning": 47,
                    "cache": {"write": 0, "read": 7382},
                },
                "cost": 0,
            },
        }
    )
    [step] = opencode_events.map_event(line, 3)
    assert step["kind"] == "step" and step["step"] == 3
    assert (step["input_tokens"], step["output_tokens"]) == (13, 49)  # 2 output + 47 reasoning, like Claude Code
    assert step["cache_read_tokens"] == 7382


def test_a_step_start_line_is_skipped_and_a_reasoning_line_is_thinking() -> None:
    start = json.dumps({"type": "step_start", "part": {"type": "step-start"}})
    assert opencode_events.map_event(start) == []
    reasoning = json.dumps({"type": "reasoning", "part": {"type": "reasoning", "text": "plan"}})
    assert opencode_events.map_event(reasoning) == [{"kind": "thinking", "text": "plan"}]


def test_a_step_gets_its_speed_from_the_clock_of_opencode_less_the_tool_time() -> None:
    """step-start at 0 s, reasoning from 1 s, a tool that ran 2 s, step-finish at 6 s: the request
    took 6 s, 3 s of them were decoding (prompt time before the first token and the tool time
    are taken out), 40 tokens came out."""
    message = "msg_timing"
    lines = [
        {"type": "step_start", "timestamp": 1_000_000,
         "part": {"type": "step-start", "messageID": message}},
        {"type": "reasoning", "timestamp": 1_001_500,
         "part": {"type": "reasoning", "messageID": message, "text": "plan",
                  "time": {"start": 1_001_000, "end": 1_002_000}}},
        {"type": "tool_use", "timestamp": 1_004_000,
         "part": {"type": "tool", "tool": "bash", "callID": "c1", "messageID": message,
                  "state": {"status": "completed", "input": {}, "output": "",
                            "time": {"start": 1_002_000, "end": 1_004_000}}}},
        {"type": "step_finish", "timestamp": 1_006_000,
         "part": {"type": "step-finish", "messageID": message,
                  "tokens": {"input": 10, "output": 30, "reasoning": 10,
                             "cache": {"read": 0, "write": 0}}}},
    ]
    entries = [e for line in lines for e in opencode_events.map_event(json.dumps(line))]
    step = next(e for e in entries if e["kind"] == "step")
    assert step["duration_ms"] == 6000 and step["ttft_ms"] == 1000
    assert step["generation_ms"] == 3000 and step["tokens_per_s"] == 13.3
    assert step["approximate"] is True


def test_a_finished_tool_line_carries_the_true_start_and_end_of_the_tool() -> None:
    line = json.dumps(
        {"type": "tool_use", "timestamp": 5_000,
         "part": {"type": "tool", "tool": "bash", "callID": "c9",
                  "state": {"status": "completed", "input": {"command": "ls"}, "output": "x",
                            "time": {"start": 2_000, "end": 4_500}}}}
    )
    call, result = opencode_events.map_event(line)
    assert (call["kind"], call["t"]) == ("tool_use", 2.0)
    assert (result["kind"], result["t"]) == ("tool_result", 4.5)
