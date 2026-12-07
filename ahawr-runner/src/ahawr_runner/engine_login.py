"""Sign-in of the CLI engines (Claude Code, Codex) from the dashboard instead of a key in ``.env``.

One login session per engine runs the engine's own sign-in command in the runner container and
keeps what it prints: the link to open and, for Codex, the one-time code; for Claude Code the
operator pastes back the code the browser shows. The CLI writes its login into the home volume.
A session lasts at most ``max_seconds`` and there is one per engine.

shortcut: sessions live in the memory of one runner process (a restart drops a pending login),
one operator at a time; upgrade to a stored session if two operators sign in at once.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import subprocess
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import IO, Any

from .config import DEFAULT_CODEX_LOGIN_HOME

log = logging.getLogger("ahawr_runner.engine_login")

ENGINE_LOGIN_FLAG = "CLAUDE_RUNNER_ENGINE_LOGIN"
ENGINES = ("claude", "codex")
MAX_SECONDS = 900
STATUS_TIMEOUT_SECONDS = 15
MESSAGE_MAX_CHARS = 400
CODE_MAX_CHARS = 600
# what the browser page of Claude Code shows after the sign-in: letters, digits and a few separators
CODE_PATTERN = re.compile(rf"^[A-Za-z0-9_\-#.~+/=]{{8,{CODE_MAX_CHARS}}}$")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_URL = re.compile(r"https://\S+")
_DEVICE_CODE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,6}\b")

#: the sign-in command per engine; Claude Code reads the pasted code from its standard input
LOGIN_COMMANDS: dict[str, list[str]] = {
    "claude": ["claude", "auth", "login", "--claudeai"],
    "codex": ["codex", "login", "--device-auth"],
}
STATUS_COMMANDS: dict[str, list[str]] = {
    "claude": ["claude", "auth", "status"],
    "codex": ["codex", "login", "status"],
}


class LoginError(Exception):
    """A request the sign-in cannot take; ``status`` is the HTTP code the API answers."""

    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def engine_login_enabled(env: Mapping[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return source.get(ENGINE_LOGIN_FLAG, "").strip().lower() in ("1", "true")


def clean_line(raw: str) -> str:
    return _ANSI.sub("", raw).strip()


@dataclass
class LoginSession:
    engine: str
    state: str = "waiting"  # waiting | done | failed | cancelled | expired
    url: str = ""
    device_code: str = ""
    needs_code: bool = False
    message: str = ""
    started_at: str = ""
    process: subprocess.Popen[str] | None = field(default=None, repr=False)
    tail: list[str] = field(default_factory=list, repr=False)

    def public(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "state": self.state,
            "url": self.url,
            "device_code": self.device_code,
            "needs_code": self.needs_code and self.state == "waiting",
            "message": self.message,
            "started_at": self.started_at,
        }


class EngineLogin:
    """The sign-in sessions of one runner; commands and environment are injectable for tests."""

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        login_commands: Mapping[str, Sequence[str]] | None = None,
        status_commands: Mapping[str, Sequence[str]] | None = None,
        max_seconds: int = MAX_SECONDS,
    ) -> None:
        self.env = dict(os.environ if env is None else env)
        self.login_commands = {k: list(v) for k, v in (login_commands or LOGIN_COMMANDS).items()}
        self.status_commands = {k: list(v) for k, v in (status_commands or STATUS_COMMANDS).items()}
        self.max_seconds = max_seconds
        self.codex_home = self.env.get("CODEX_LOGIN_HOME", "").strip() or DEFAULT_CODEX_LOGIN_HOME
        self._sessions: dict[str, LoginSession] = {}
        self._timers: dict[str, threading.Timer] = {}
        self._lock = threading.Lock()

    def _child_env(self, engine: str) -> dict[str, str]:
        child = dict(self.env)
        if engine == "codex":
            os.makedirs(self.codex_home, mode=0o700, exist_ok=True)
            child["CODEX_HOME"] = self.codex_home
        return child

    def _check_engine(self, engine: str) -> None:
        if engine not in self.login_commands:
            raise LoginError("unknown_engine", f"No sign-in for engine {engine!r}.", 404)

    def status(self, engine: str) -> dict[str, Any]:
        """Whether the engine is signed in now (the engine's own status command) and the session."""
        self._check_engine(engine)
        logged_in, method = self._read_login_status(engine)
        with self._lock:
            session = self._sessions.get(engine)
            return {
                "engine": engine,
                "logged_in": logged_in,
                "method": method,
                "session": session.public() if session else None,
            }

    def _read_login_status(self, engine: str) -> tuple[bool, str]:
        try:
            done = subprocess.run(
                self.status_commands[engine],
                capture_output=True,
                text=True,
                timeout=STATUS_TIMEOUT_SECONDS,
                env=self._child_env(engine),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("sign-in status of %s not readable: %s", engine, exc)
            return False, ""
        text = done.stdout if engine == "claude" else done.stdout + done.stderr
        return parse_status(engine, text)

    def start(self, engine: str) -> dict[str, Any]:
        """Begin a sign-in; one already waiting for this engine is replaced."""
        self._check_engine(engine)
        self.cancel(engine, quiet=True)
        try:
            process = subprocess.Popen(
                self.login_commands[engine],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=self._child_env(engine),
            )
        except OSError as exc:
            message = f"{engine} is not installed here: {exc}"
            raise LoginError("engine_missing", message, 503) from exc
        session = LoginSession(
            engine=engine,
            started_at=datetime.now(UTC).isoformat(timespec="seconds"),
            process=process,
            needs_code=engine == "claude",
        )
        timer = threading.Timer(self.max_seconds, self._expire, args=(engine, process))
        timer.daemon = True
        with self._lock:
            self._sessions[engine] = session
            self._timers[engine] = timer
        timer.start()
        reader = threading.Thread(target=self._read, args=(session, process), daemon=True)
        reader.start()
        return session.public()

    def _read(self, session: LoginSession, process: subprocess.Popen[str]) -> None:
        stream: IO[str] | None = process.stdout
        if stream is not None:
            for raw in stream:
                self._take_line(session, clean_line(raw))
        code = process.wait()
        with self._lock:
            if session.state == "waiting":
                session.state = "done" if code == 0 else "failed"
                session.message = "" if code == 0 else " | ".join(session.tail)[-MESSAGE_MAX_CHARS:]
        self._stop_timer(session.engine, process)

    def _take_line(self, session: LoginSession, line: str) -> None:
        if not line:
            return
        with self._lock:
            session.tail = (session.tail + [line])[-4:]
            found = _URL.search(line)
            if found and not session.url:
                session.url = found.group(0)
            elif session.engine == "codex" and not session.device_code:
                digits = _DEVICE_CODE.search(line)
                if digits:
                    session.device_code = digits.group(0)

    def submit_code(self, engine: str, code: str) -> dict[str, Any]:
        """Hand the code the browser showed to Claude Code; the code is never stored or logged."""
        self._check_engine(engine)
        if engine != "claude":
            raise LoginError("no_code_needed", "Codex signs in by the one-time code on the page.")
        code = code.strip()
        if not CODE_PATTERN.fullmatch(code):
            raise LoginError("bad_code", "The code has an unexpected shape.", 422)
        with self._lock:
            session = self._sessions.get(engine)
            process = session.process if session else None
            if session is None or process is None or session.state != "waiting":
                raise LoginError("no_session", "Start the sign-in first.")
            stdin = process.stdin
        if stdin is None:
            raise LoginError("no_session", "The sign-in process has no input.")
        try:
            stdin.write(code + "\n")
            stdin.flush()
        except (OSError, ValueError) as exc:
            raise LoginError("code_not_sent", f"The sign-in process closed: {exc}") from exc
        return session.public()

    def cancel(self, engine: str, quiet: bool = False) -> dict[str, Any]:
        self._check_engine(engine)
        with self._lock:
            session = self._sessions.get(engine)
            if session is None or session.process is None or session.state != "waiting":
                if quiet:
                    return {"engine": engine, "session": None}
                raise LoginError("no_session", "No sign-in is waiting.")
            session.state = "cancelled"
            process = session.process
        _kill(process)
        self._stop_timer(engine, process)
        return {"engine": engine, "session": session.public()}

    def _expire(self, engine: str, process: subprocess.Popen[str]) -> None:
        with self._lock:
            session = self._sessions.get(engine)
            if session is None or session.process is not process or session.state != "waiting":
                return
            session.state = "expired"
            session.message = f"No sign-in within {self.max_seconds} s."
        _kill(process)

    def _stop_timer(self, engine: str, process: subprocess.Popen[str]) -> None:
        with self._lock:
            session = self._sessions.get(engine)
            timer = self._timers.get(engine)
            if timer is not None and session is not None and session.process is process:
                timer.cancel()


def _kill(process: subprocess.Popen[str]) -> None:
    with contextlib.suppress(OSError):
        process.kill()


def parse_status(engine: str, text: str) -> tuple[bool, str]:
    """(signed in, method) from the output of the engine's status command."""
    if engine == "claude":
        try:
            data = json.loads(text)
        except ValueError:
            return False, ""
        return bool(data.get("loggedIn")), str(data.get("authMethod") or "")
    lowered = clean_line(text).lower()
    if not lowered or "not logged in" in lowered:
        return False, ""
    return True, "chatgpt" if "chatgpt" in lowered else "api_key"
