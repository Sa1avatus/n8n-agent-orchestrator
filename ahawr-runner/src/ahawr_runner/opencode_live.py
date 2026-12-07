"""Token-by-token live view of an OpenCode run (feature ``opencode_live_stream``).

``opencode run --format json`` prints a part (reasoning, text, tool) only when it is complete, so
the live view shows a block all at once. The server of OpenCode (``opencode serve``) publishes the
pieces while they are generated: ``message.part.updated`` names a part and its type, and
``message.part.delta`` carries the next piece of its text. With the flag on, the engine starts a
server of its own for the run, attaches ``opencode run`` to it (``--attach``) and follows the event
stream here, feeding the same Claude-style stream events the live view of Hermes and Codex reads
(``events.feed_live``). Nothing is stored from this stream: the stored entries and the step figures
still come from the stdout of the run, with one repair: an attached ``opencode run`` leaves as soon
as the session is idle and drops the last events, published in the same instant (the final text and
the closing step), so ``PartLog`` keeps the finished parts of the stream and hands back the ones
the stdout never printed. A server that does not start leaves the run exactly as it is without the
flag.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from pathlib import PurePath
from typing import Any

import httpx

from .features_config import FEATURE_DEFAULTS

log = logging.getLogger(__name__)

LIVE_FLAG = "opencode_live_stream"
OPENCODE_BINARY = "opencode"
SERVER_HOST = "127.0.0.1"
EVENT_PATH = "/event"
READY_PATH = "/session"
SERVER_ERROR_STATUS = 500
READY_POLLS_MAX = 50
READY_POLL_SECONDS = 0.2
CONNECT_TIMEOUT_SECONDS = 2.0
MAX_TRACKED_PARTS = 400
MAX_PENDING_PIECES = 200
MAX_LOGGED_PARTS = 2000
LATE_EVENTS_SECONDS = 2.0
MS_PER_SECOND = 1000
LIVE_KINDS = {"reasoning": "thinking", "text": "text"}
#: the ``type`` of an ``opencode run --format json`` line for each part type of the stream
LINE_TYPE_BY_PART = {
    "step-start": "step_start",
    "step-finish": "step_finish",
    "text": "text",
    "reasoning": "reasoning",
    "tool": "tool_use",
}
TOOL_DONE_STATUSES = ("completed", "error")

EmitFn = Callable[[str, dict[str, Any]], None]


def enabled() -> bool:
    """The gate: ``opencode_live_stream`` of features_defaults.json, off by default."""
    return bool(FEATURE_DEFAULTS.get(LIVE_FLAG, {}).get("enabled", False))


def free_port() -> int:
    """A port the kernel has just handed out on the loopback; the server takes it a moment later.
    shortcut: another process could take it in between, then the server does not start and the run
    goes on without the live view."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((SERVER_HOST, 0))
        return int(probe.getsockname()[1])


def server_url(port: int) -> str:
    return f"http://{SERVER_HOST}:{port}"


def serve_argv(binary: str, port: int) -> list[str]:
    return [binary, "serve", "--hostname", SERVER_HOST, "--port", str(port)]


def attach_argv(argv: list[str], port: int) -> list[str] | None:
    """``argv`` of ``opencode run`` with ``--attach <url>`` after the ``run`` word; None when the
    argv is not an ``opencode run`` command (a spec this module does not know)."""
    if not argv or PurePath(argv[0]).name != OPENCODE_BINARY or "run" not in argv:
        return None
    at = argv.index("run") + 1
    return [*argv[:at], "--attach", server_url(port), *argv[at:]]


class LiveMapper:
    """Server events to Claude-style stream events for the block being generated: a block opens at
    the first piece of a part, closes when another part starts or the part is finished."""

    def __init__(self, emit: EmitFn) -> None:
        self._emit = emit
        self._kinds: dict[str, str] = {}
        self._pending: dict[str, list[str]] = {}
        self._open: str | None = None

    def handle(self, event: dict[str, Any]) -> None:
        props = event.get("properties")
        if not isinstance(props, dict):
            return
        kind = event.get("type")
        if kind == "message.part.updated":
            self._updated(props.get("part"))
        elif kind == "message.part.delta":
            self._delta(props)
        elif kind in ("session.idle", "session.status"):
            self._close()

    def _updated(self, part: Any) -> None:
        if not isinstance(part, dict):
            return
        part_id, part_type = str(part.get("id") or ""), str(part.get("type") or "")
        if not part_id:
            return
        if part_type in LIVE_KINDS:
            if len(self._kinds) >= MAX_TRACKED_PARTS:
                self._kinds.clear()
            self._kinds[part_id] = LIVE_KINDS[part_type]
            for piece in self._pending.pop(part_id, []):
                self._push(part_id, piece)
            finished = isinstance(part.get("time"), dict) and part["time"].get("end")
            if finished and self._open == part_id:
                self._close()
        elif self._open is not None:
            self._close()  # a tool or a step marker: the text block before it is over

    def _delta(self, props: dict[str, Any]) -> None:
        if props.get("field") != "text":
            return
        part_id, piece = str(props.get("partID") or ""), props.get("delta")
        if not part_id or not isinstance(piece, str) or not piece:
            return
        if part_id not in self._kinds:
            #: the delta came before the update that names the part's type: keep it until then
            held = self._pending.setdefault(part_id, [])
            if len(held) < MAX_PENDING_PIECES:
                held.append(piece)
            return
        self._push(part_id, piece)

    def _push(self, part_id: str, piece: str) -> None:
        kind = self._kinds[part_id]
        if self._open != part_id:
            self._close()
            self._emit("content_block_start", {"content_block": {"type": kind}})
            self._open = part_id
        self._emit("content_block_delta", {"delta": {kind: piece}})

    def _close(self) -> None:
        if self._open is not None:
            self._emit("content_block_stop", {})
            self._open = None


async def wait_ready(port: int) -> bool:
    """True when the server answers a request for its sessions within READY_POLLS_MAX polls. The
    answer also means the project of the server is loaded: a stream opened before that is bound to
    a bus that is replaced when the project loads and then stays silent."""
    async with httpx.AsyncClient(timeout=CONNECT_TIMEOUT_SECONDS) as client:
        for _ in range(READY_POLLS_MAX):
            try:
                response = await client.get(server_url(port) + READY_PATH)
            except httpx.HTTPError:
                await asyncio.sleep(READY_POLL_SECONDS)
                continue
            if response.status_code < SERVER_ERROR_STATUS:
                return True
            await asyncio.sleep(READY_POLL_SECONDS)
    return False


class PartLog:
    """The finished parts of the assistant seen on the event stream, and what the stdout of the
    run printed of them: ``missing_lines`` gives the parts it did not print, as the lines it would
    have printed."""

    def __init__(self) -> None:
        self.idle = asyncio.Event()
        self._roles: OrderedDict[str, str] = OrderedDict()
        self._parts: OrderedDict[str, tuple[dict[str, Any], int]] = OrderedDict()
        self._printed: OrderedDict[str, None] = OrderedDict()
        self._error: tuple[dict[str, Any], int] | None = None
        self._error_printed = False

    def handle(self, event: dict[str, Any]) -> None:
        props = event.get("properties")
        if not isinstance(props, dict):
            return
        kind = event.get("type")
        stamp = props.get("time")
        at_ms = stamp if isinstance(stamp, int) else int(time.time() * MS_PER_SECOND)
        if kind == "message.updated":
            info = props.get("info")
            if isinstance(info, dict) and info.get("id") and info.get("role"):
                self._remember(self._roles, str(info["id"]), str(info["role"]))
        elif kind == "message.part.updated":
            part = props.get("part")
            if isinstance(part, dict) and part.get("id"):
                self._remember(self._parts, str(part["id"]), (part, at_ms))
        elif kind == "session.error" and isinstance(props.get("error"), dict):
            self._error = (props["error"], at_ms)
        elif kind == "session.idle":
            self.idle.set()

    @staticmethod
    def _remember(store: OrderedDict[str, Any], key: str, value: Any) -> None:
        store[key] = value
        store.move_to_end(key)
        while len(store) > MAX_LOGGED_PARTS:
            store.popitem(last=False)

    def note_line(self, line: str) -> None:
        """A line the stdout of the run printed: its part, or its error, is not missing."""
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(event, dict):
            return
        part = event.get("part")
        if isinstance(part, dict) and part.get("id"):
            self._remember(self._printed, str(part["id"]), None)
        if event.get("type") == "error":
            self._error_printed = True

    def missing_lines(self) -> list[str]:
        """The lines of the finished assistant parts the stdout never printed, oldest first, and
        the error of the session when the stdout printed none."""
        rows: list[tuple[int, dict[str, Any]]] = []
        for part_id, (part, at_ms) in self._parts.items():
            if part_id in self._printed or not self._assistant_part_done(part):
                continue
            line_type = LINE_TYPE_BY_PART[str(part["type"])]
            rows.append((at_ms, {"type": line_type, "part": part}))
        if self._error is not None and not self._error_printed:
            rows.append((self._error[1], {"type": "error", "error": self._error[0]}))
        rows.sort(key=lambda row: row[0])
        return [json.dumps({**line, "timestamp": at_ms}) for at_ms, line in rows]

    def _assistant_part_done(self, part: dict[str, Any]) -> bool:
        part_type = part.get("type")
        if part_type not in LINE_TYPE_BY_PART:
            return False
        if self._roles.get(str(part.get("messageID") or "")) != "assistant":
            return False
        if part_type in ("text", "reasoning"):
            window = part.get("time")
            return isinstance(window, dict) and bool(window.get("end"))
        if part_type == "tool":
            state = part.get("state")
            return isinstance(state, dict) and state.get("status") in TOOL_DONE_STATUSES
        return True


async def follow(port: int, on_event: Callable[[dict[str, Any]], None]) -> None:
    """Read the SSE stream of the server and hand each ``data:`` object to ``on_event``, until the
    stream ends or the task is cancelled. A failure ends the view quietly: the run does not
    depend on it."""
    timeout = httpx.Timeout(CONNECT_TIMEOUT_SECONDS, read=None)
    try:
        async with (
            httpx.AsyncClient(timeout=timeout) as client,
            client.stream("GET", server_url(port) + EVENT_PATH) as response,
        ):
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:])
                except json.JSONDecodeError:
                    continue
                if isinstance(event, dict):
                    on_event(event)
    except httpx.HTTPError as exc:
        log.debug("OpenCode event stream on port %s ended: %r", port, exc)


class LiveServer:
    """The server of one run and the task that follows its event stream."""

    def __init__(self, emit: EmitFn) -> None:
        self.port = free_port()
        self.proc: asyncio.subprocess.Process | None = None
        self._mapper = LiveMapper(emit)
        self.log = PartLog()
        self._task: asyncio.Task[None] | None = None

    async def start(
        self, spawn: Callable[[list[str]], Awaitable[asyncio.subprocess.Process]], binary: str
    ) -> bool:
        """Start the server through ``spawn`` (the engine's own process start) and wait until it
        listens; False, with the process already stopped by the caller, when it does not."""
        try:
            self.proc = await spawn(serve_argv(binary, self.port))
        except OSError as exc:
            log.warning("OpenCode live server did not start: %s", exc)
            return False
        if not await wait_ready(self.port):
            return False
        self._task = asyncio.create_task(follow(self.port, self._on_event))
        return True

    def _on_event(self, event: dict[str, Any]) -> None:
        self._mapper.handle(event)
        self.log.handle(event)

    async def late_lines(self) -> list[str]:
        """The lines the stdout of the finished run missed: the stream is given up to
        LATE_EVENTS_SECONDS to deliver the idle event that follows the last parts."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.log.idle.wait(), LATE_EVENTS_SECONDS)
        return self.log.missing_lines()

    async def stop_following(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None
