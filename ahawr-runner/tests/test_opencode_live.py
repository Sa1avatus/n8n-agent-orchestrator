"""The token-by-token live view of an OpenCode run (opencode_live.py, flag opencode_live_stream)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from ahawr_runner import cli_engine, opencode_live
from ahawr_runner.cli_engine_spec import CliSpec


def _updated(part_id: str, part_type: str, **extra: Any) -> dict[str, Any]:
    part = {"id": part_id, "type": part_type, **extra}
    return {"type": "message.part.updated", "properties": {"part": part}}


def _delta(part_id: str, piece: str, field: str = "text") -> dict[str, Any]:
    return {
        "type": "message.part.delta",
        "properties": {"partID": part_id, "field": field, "delta": piece},
    }


def _mapper() -> tuple[opencode_live.LiveMapper, list[tuple[str, dict[str, Any]]]]:
    seen: list[tuple[str, dict[str, Any]]] = []
    return opencode_live.LiveMapper(lambda kind, fields: seen.append((kind, fields))), seen


def test_reasoning_and_text_pieces_become_live_blocks_in_order() -> None:
    mapper, seen = _mapper()
    for event in (
        _updated("p1", "reasoning"),
        _delta("p1", "let "),
        _delta("p1", "me think"),
        _updated("p2", "text"),
        _delta("p2", "Hello"),
        {"type": "session.idle", "properties": {}},
    ):
        mapper.handle(event)
    assert seen == [
        ("content_block_start", {"content_block": {"type": "thinking"}}),
        ("content_block_delta", {"delta": {"thinking": "let "}}),
        ("content_block_delta", {"delta": {"thinking": "me think"}}),
        ("content_block_stop", {}),
        ("content_block_start", {"content_block": {"type": "text"}}),
        ("content_block_delta", {"delta": {"text": "Hello"}}),
        ("content_block_stop", {}),
    ]


def test_a_piece_that_arrives_before_the_update_naming_its_part_is_kept() -> None:
    mapper, seen = _mapper()
    mapper.handle(_delta("p1", "early "))
    assert seen == []
    mapper.handle(_updated("p1", "reasoning"))
    assert seen[-1] == ("content_block_delta", {"delta": {"thinking": "early "}})


def test_other_fields_empty_pieces_and_broken_events_are_ignored() -> None:
    mapper, seen = _mapper()
    mapper.handle(_updated("p1", "text"))
    mapper.handle(_delta("p1", "x", field="input"))
    mapper.handle(_delta("p1", ""))
    mapper.handle({"type": "message.part.delta"})
    mapper.handle({"type": "message.part.updated", "properties": {"part": "nope"}})
    assert seen == []


def test_a_tool_part_closes_the_open_text_block() -> None:
    mapper, seen = _mapper()
    mapper.handle(_updated("p1", "text"))
    mapper.handle(_delta("p1", "run it"))
    mapper.handle(_updated("p2", "tool"))
    assert seen[-1] == ("content_block_stop", {})


def test_a_finished_part_closes_its_block() -> None:
    mapper, seen = _mapper()
    mapper.handle(_updated("p1", "reasoning"))
    mapper.handle(_delta("p1", "thought"))
    mapper.handle(_updated("p1", "reasoning", time={"start": 1, "end": 2}))
    assert seen[-1] == ("content_block_stop", {})


def test_attach_argv_inserts_the_server_after_the_run_word() -> None:
    argv = ["opencode", "run", "--thinking", "--format", "json"]
    assert opencode_live.attach_argv(argv, 4100) == [
        "opencode",
        "run",
        "--attach",
        "http://127.0.0.1:4100",
        "--thinking",
        "--format",
        "json",
    ]
    assert opencode_live.attach_argv(["claude", "run"], 4100) is None
    assert opencode_live.attach_argv(["opencode", "serve"], 4100) is None
    assert opencode_live.attach_argv([], 4100) is None


def test_the_flag_is_on_in_the_shipped_defaults() -> None:
    assert opencode_live.enabled() is True


def test_follow_hands_every_data_line_to_the_mapper() -> None:
    """A local SSE server (chunked, like the real one) sends two events and a heartbeat."""
    events = [_updated("p1", "text"), _delta("p1", "hi")]

    async def serve(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n"
            b"transfer-encoding: chunked\r\n\r\n"
        )
        for body in [*(f"data: {json.dumps(e)}\n\n" for e in events), ": heartbeat\n\n"]:
            raw = body.encode()
            writer.write(f"{len(raw):x}\r\n".encode() + raw + b"\r\n")
        writer.write(b"0\r\n\r\n")
        await writer.drain()
        writer.close()

    async def scenario() -> list[tuple[str, dict[str, Any]]]:
        server = await asyncio.start_server(serve, opencode_live.SERVER_HOST, 0)
        port = server.sockets[0].getsockname()[1]
        mapper, seen = _mapper()
        async with server:
            await opencode_live.follow(port, mapper.handle)
        return seen

    seen = asyncio.run(scenario())
    assert seen == [
        ("content_block_start", {"content_block": {"type": "text"}}),
        ("content_block_delta", {"delta": {"text": "hi"}}),
    ]


def test_wait_ready_gives_up_on_a_port_nobody_listens_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(opencode_live, "READY_POLLS_MAX", 2)
    monkeypatch.setattr(opencode_live, "READY_POLL_SECONDS", 0.01)
    assert asyncio.run(opencode_live.wait_ready(opencode_live.free_port())) is False


def _manager() -> SimpleNamespace:
    entries: list[dict[str, Any]] = []
    events = SimpleNamespace(
        add=lambda _run_id, entry: entries.append(entry),
        feed_live=lambda _run_id, _event: None,
    )
    return SimpleNamespace(
        events=events, _last_event_at={}, _limited=lambda argv: argv, entries=entries
    )


def _spec() -> CliSpec:
    return cli_engine._spec_for_provider("opencode")


def test_start_live_does_nothing_with_the_flag_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(opencode_live, "enabled", lambda: False)
    manager = _manager()
    argv = ["opencode", "run"]
    live = asyncio.run(cli_engine._start_live(manager, "run_x", _spec(), argv, "", None, ""))
    assert live is None and manager.entries == []


def test_start_live_leaves_other_engines_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(opencode_live, "enabled", lambda: True)
    manager = _manager()
    live = asyncio.run(
        cli_engine._start_live(manager, "run_x", _spec(), ["codex", "exec"], "", None, "")
    )
    assert live is None and manager.entries == []


def test_a_server_that_does_not_start_leaves_a_notice_and_no_live_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def never_ready(self: opencode_live.LiveServer, *_args: Any) -> bool:
        return False

    monkeypatch.setattr(opencode_live, "enabled", lambda: True)
    monkeypatch.setattr(opencode_live.LiveServer, "start", never_ready)
    manager = _manager()
    live = asyncio.run(
        cli_engine._start_live(manager, "run_x", _spec(), ["opencode", "run"], "", None, "")
    )
    assert live is None
    assert [e["kind"] for e in manager.entries] == ["notice"]
    assert "live token stream unavailable" in manager.entries[0]["text"]
