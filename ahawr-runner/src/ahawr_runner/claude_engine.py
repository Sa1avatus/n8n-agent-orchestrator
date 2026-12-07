"""The Claude engine adapter: the six operations of ``Engine`` for a provider with ENGINE=claude.

Each operation calls the code that already performs it for Claude runs: the command and child env
of ``claude_cli.py``, the stream lines fed through ``claude_cli.StreamState``, the outcome of
``claude_cli.classify``, and the failure classes of ``engine_events.py``. The run slot, the
process registry, the run timeout and the watchdog stay with the run manager, as they are today
(docs/engine-contract.md, "cancel"). ``claude_engine_enabled`` gates the adapter: while the flag
is off (its default) the name is not registered at all, ``RunManager._engine`` (runs.py:452-470)
returns None, and every Claude run still runs through the inline branch of ``runs.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
import time
import uuid
from typing import Any

from . import cloud_think, think_proxy
from .claude_cli import (
    TRANSIENT_HTTP,
    UUID_RE,
    Outcome,
    StreamState,
    build_command,
    child_env,
    classify,
    transcript_exists,
)
from .config import ProviderProfile, Settings
from .context_probe import probe_context, window_env
from .engine_events import CONTEXT_OVERFLOW, OTHER, PERMANENT, TRANSIENT
from .run_limits import effective_run_limit_seconds
from .store import Store

#: the process limits of a Claude run, named here because ``engine_builtins`` is imported by
#: ``runs.py``, which this adapter cannot import back without a cycle (codex_run.py:34-37 does
#: the same); upgrade when the inline Claude branch of runs.py is replaced by this adapter.
STDERR_TAIL_CHARS = 8000
STDERR_DETAIL_CHARS = 2000
STREAM_LIMIT_BYTES = 64 * 1024 * 1024

#: the watchdog codes the manager leaves in ``_watchdog_codes`` for a Claude process
#: (runs.py:110-113), mirrored for the same import reason as the constants above.
WATCHDOG_MESSAGES = {
    "child_hung": "The Claude Code process used more CPU without any progress; it was stopped.",
    "orphan": "The Claude Code process lost its runner parent; it was stopped.",
    "qa_timeout": "The QA run exceeded its time limit; it was stopped.",
}

#: the error codes of ``claude_cli.classify`` (claude_cli.py:446-503) mapped to the failure
#: classes of ``engine_events.py``. "cancelled" is not a failure: the run was stopped on request.
#: ``context_window`` is the code the retry rules of board_engine.py:36 already use for a window
#: overflow, and ``api_error`` is the code a terminal reason without a transient status gets.
FAILURE_CLASS_BY_CODE = {
    "rate_limit": TRANSIENT,
    "overloaded": TRANSIENT,
    "server_error": TRANSIENT,
    "timeout": TRANSIENT,
    "context_window": CONTEXT_OVERFLOW,
    "session_not_found": PERMANENT,
    "max_turns": PERMANENT,
    "max_budget": PERMANENT,
    "api_error": PERMANENT,
    "cli_error": OTHER,
    "cli_unavailable": OTHER,
    "execution_error": OTHER,
}


class ClaudeEngine:
    """A Claude Code run as the contract sees it: bind the session id, run the CLI process, map
    its stream lines, classify its failure; stop nothing, the manager owns the process."""

    def __init__(self, settings: Settings | None = None) -> None:
        """The registry builds the adapter with the settings of the app that asks; the default is
        for the callers that construct it without settings."""
        self._settings = settings or Settings.from_env()
        # shortcut: bind and map_event carry no store handle and no run id in their contract
        # signatures, so bind opens the store lazily and map_event feeds the adapter's own stream
        # state while ``execute`` keeps the state of the run it is running; upgrade when the
        # registry dispatch passes the manager's store and the run id.
        self._store: Store | None = None
        self._state = StreamState()

    def enabled(self) -> bool:
        """The gate of the engine: the flag that decides whether the name is registered at all,
        read by every Claude dispatch as hermes reads ``hermes_engine_enabled``."""
        return self._settings.claude_engine_enabled

    def bind(self, session_id: str, cwd: str, role: str, fresh: bool) -> tuple[str, bool, bool]:
        """(id the run continues, resume?, created?) for a Claude Code session, the same rules as
        ``RunManager._bind`` (runs.py:424-451): a session with an existing transcript resumes, a
        fresh retry starts a new Claude session and leaves the old transcript for a later resume."""
        if self._store is None:
            self._store = Store(self._settings.data_dir / "runner.sqlite")
        store = self._store
        if not session_id:
            claude_id = str(uuid.uuid4())
            store.bind_session(claude_id, claude_id, cwd, role)
            return claude_id, False, True
        known = store.get_session(session_id)
        if fresh:
            claude_id = str(uuid.uuid4())
            store.bind_session(session_id, claude_id, cwd, role)
            return claude_id, False, True
        if known and transcript_exists(known["claude_session_id"]):
            return str(known["claude_session_id"]), True, False
        if not known and transcript_exists(session_id):
            store.bind_session(session_id, session_id, cwd, role)
            return session_id, True, False
        claude_id = (
            session_id if UUID_RE.match(session_id) and not known else str(uuid.uuid4())
        )
        if transcript_exists(claude_id):  # pragma: no cover - uuid collision
            claude_id = str(uuid.uuid4())
        store.bind_session(session_id, claude_id, cwd, role)
        return claude_id, False, True

    async def execute(self, manager: Any, run_id: str, request: dict[str, Any]) -> None:
        """The dispatch route of ENGINE=claude: the command and env of ``claude_cli.py``, the CLI
        process through the manager's ``_limited``, its stream fed through ``StreamState``, the
        outcome of ``classify`` finished through the manager.

        shortcut: the run slot, the git snapshot and the think-proxy learning of runs.py:508-543
        are the manager's and already done before the dispatch; upgrade when the dispatch
        replaces the inline Claude branch of ``runs.py``."""
        provider = request.get("provider")
        prompt = str(request.get("prompt") or "")
        model = str(request.get("model") or self._settings.default_model)
        role = str(request.get("role") or "")
        cwd = str(request.get("cwd") or "")
        claude_id = str(request.get("gateway_session") or "")
        resume = bool(claude_id)
        run = manager.store.get_run(run_id) or {}
        # shortcut: the dispatch request of the contract carries no compact key, so the run row
        # says whether this is a compaction run; upgrade when the dispatch hands compact to here.
        compact = str(run.get("kind") or "") == "compact"
        provider_name = str(run.get("provider") or "")
        think_setting = _resolve_cloud_think(manager, run_id, run, provider_name)
        cmd = build_command(
            manager.settings,
            manager.settings.profile(role),
            model=model,
            claude_session_id=claude_id,
            resume=resume,
            compact=compact,
            provider=provider,
            search_first=manager.settings.search_first_for(role, provider),
            memory_rule=role == "worker" and manager.settings.proc_data_limit_mb > 0,
            cloud_think=think_setting,
            role=role,
        )
        timeout_seconds = (
            manager.settings.compact_timeout_seconds
            if compact
            else effective_run_limit_seconds(
                manager.settings.data_dir, role, manager.settings.max_run_seconds
            )
        )
        env = _child_env(manager, provider, model, role, provider_name, think_setting)
        await _probe_context_window(manager, run_id, provider, model, env)
        state = StreamState()
        stderr_chunks: list[bytes] = []
        try:
            proc = await _spawn(manager, cmd, cwd, env)
        except OSError as exc:
            manager._finish(
                run_id,
                Outcome(
                    "failed",
                    error_code="cli_unavailable",
                    error_message=(
                        f"Cannot start Claude Code CLI: {exc} (an image built with "
                        "INSTALL_CLAUDE_CODE=false has none)"
                    ),
                    http_code=503,
                ),
                None,
            )
            return
        manager._procs[run_id] = proc
        if role == "qa":
            manager._qa_runs.add(run_id)
        manager._proc_started_at[proc] = time.monotonic()
        timed_out, pump_error = await _pump_streams(
            manager, run_id, proc, state, prompt, stderr_chunks, timeout_seconds
        )
        manager._finish(
            run_id,
            _outcome(
                manager, run_id, state, proc, stderr_chunks, timed_out, pump_error, timeout_seconds
            ),
            state,
        )

    def cancel(self, run_id: str) -> dict[str, Any] | None:
        """A Claude run has no engine-owned stop: the manager terminates the CLI process it
        spawned (runs.py:895-907), so the engine has nothing to stop."""
        del run_id
        return None

    def map_event(self, raw: Any) -> dict[str, Any] | list[dict[str, Any]] | None:
        """One stream line of the Claude CLI to its runner entry; a line that is not JSON or not
        an event maps to nothing, the same as ``StreamState.feed`` does in the run path."""
        if not isinstance(raw, str):
            return None
        return self._state.feed(raw)

    def classify_failure(self, result: Any) -> str | None:
        """One of the failure classes for a Claude outcome, None when it did not fail. The result
        is the ``Outcome`` of ``claude_cli.classify`` or the stored run record of a finished run."""
        return failure_class_of(result)


def failure_class_of(result: Any) -> str | None:
    """The failure class of a Claude outcome: the code of ``claude_cli.classify`` mapped to the
    classes of ``engine_events.py``, then the transient upstream status, then other. A run that
    completed or was cancelled has no failure class."""
    if isinstance(result, Outcome):
        status, code, http_code = result.status, result.error_code, result.http_code
    elif isinstance(result, dict):
        status = str(result.get("status") or "")
        code = str(result.get("error_code") or "")
        http_code = result.get("http_code")
    else:
        return None
    if status != "failed" or not code or code == "cancelled":
        return None
    if code in FAILURE_CLASS_BY_CODE:
        return FAILURE_CLASS_BY_CODE[code]
    return TRANSIENT if http_code in TRANSIENT_HTTP else OTHER


def _resolve_cloud_think(
    manager: Any, run_id: str, run: dict[str, Any], provider_name: str
) -> cloud_think.CloudThinkSetting | None:
    """The per-attempt thinking mode of a cloud provider (runs.py:560-591), recorded in the event
    log and in the run row; None for a local provider, a setting that is off or a missing row."""
    if not manager.settings.cloud_think or provider_name == "local" or not run:
        return None
    session_id = str(run.get("session_id", ""))
    is_retry = manager.store.last_completed_worker_finish(session_id, run_id) is not None
    setting = cloud_think.resolve_cloud_think(
        run.get("think_policy", ""),
        int(run.get("think_task", 0) or 0),
        is_retry,
        provider_name,
        manager.settings.cloud_think,
    )
    if setting is None:
        return None
    manager.events.add(
        run_id,
        {
            "kind": "thinking_state",
            "thinking": "on" if setting.mode == "think" else "off",
            "variant": setting.variant,
            "retry": is_retry,
        },
    )
    manager.store.update_run(run_id, think_variant=setting.variant, think_mode=setting.mode)
    return setting


def _child_env(
    manager: Any,
    provider: ProviderProfile | None,
    model: str,
    role: str,
    provider_name: str,
    think_setting: cloud_think.CloudThinkSetting | None,
) -> dict[str, str]:
    """The env of the CLI child (runs.py:616-626): the provider block of ``claude_cli.child_env``
    plus the runner think proxy for the providers the manager learned about."""
    env = child_env(
        provider,
        model,
        role=role,
        local_tool_output_limits=manager.settings.local_tool_output_limits,
        shared_prefix=manager.settings.local_shared_prefix,
        cloud_think=think_setting,
    )
    if provider_name in manager.store.think_providers and provider_name != "local":
        # the engine ignores the client's thinking settings: the requests go through the
        # runner's think proxy, which adds the thinking switch of the flag file
        env["ANTHROPIC_BASE_URL"] = think_proxy.child_base_url(
            manager.settings.think_proxy_url, provider_name
        )
    return env


async def _probe_context_window(
    manager: Any, run_id: str, provider: ProviderProfile | None, model: str, env: dict[str, str]
) -> None:
    """The window of the model as the endpoint runs it now: the probe and the event of the
    Claude path (runs.py:627-650); nothing happens for a provider with no probe url."""
    if provider is None or not provider.context_probe_url:
        return
    window = await asyncio.to_thread(
        probe_context, provider.context_probe_url, provider.context_probe_key, model
    )
    overrides = window_env(window, provider) if window else None
    if overrides:
        env.update(overrides)
    manager.events.add(
        run_id,
        {
            "kind": "context_window",
            "source": "probe" if overrides else "static",
            "probed": window,
            "window": int(env.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS") or 0) or None,
            "compact_window": int(env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW") or 0) or None,
            "compact_pct": env.get("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE") or None,
        },
    )


async def _spawn(
    manager: Any, cmd: list[str], cwd: str, env: dict[str, str]
) -> asyncio.subprocess.Process:
    """The Claude CLI process under ``prlimit``, with the binary pre-check of the Claude path
    (runs.py:651-660) so a missing CLI reaches the ``cli_unavailable`` branch instead of raising
    inside prlimit."""
    cmd_to_exec = manager._limited(cmd)
    # with prlimit in front the missing claude binary would fail inside the prlimit child
    # (exit 127), so the target is checked here
    if cmd_to_exec[0] != cmd[0] and shutil.which(cmd[0], path=env.get("PATH")) is None:
        raise OSError(f"[Errno 2] No such file or directory: {cmd[0]!r}")
    return await asyncio.create_subprocess_exec(
        *cmd_to_exec,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=STREAM_LIMIT_BYTES,
        start_new_session=True,
    )


async def _pump_streams(
    manager: Any,
    run_id: str,
    proc: asyncio.subprocess.Process,
    state: StreamState,
    prompt: str,
    stderr_chunks: list[bytes],
    timeout_seconds: int,
) -> tuple[bool, Exception | None]:
    """Read the process to its end: the prompt on stdin, the stream through ``state``, the stderr
    tail kept in ``stderr_chunks``. Returns (timed_out, stream failure), the pair the Claude path
    of runs.py:677-721 collects."""

    async def pump_stdout() -> None:
        assert proc.stdout
        async for raw in proc.stdout:
            event = state.feed(raw.decode("utf-8", "replace"))
            if event is not None:
                manager._last_event_at[run_id] = time.monotonic()
                manager.events.feed(run_id, event)

    async def pump_stderr() -> None:
        assert proc.stderr
        async for raw in proc.stderr:
            stderr_chunks.append(raw)
            while sum(map(len, stderr_chunks)) > STDERR_TAIL_CHARS and len(stderr_chunks) > 1:
                stderr_chunks.pop(0)

    timed_out = False
    pump_error: Exception | None = None
    try:
        assert proc.stdin and proc.stdout and proc.stderr
        proc.stdin.write(prompt.encode("utf-8"))
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            await proc.stdin.drain()
        proc.stdin.close()
        pumps = asyncio.gather(pump_stdout(), pump_stderr(), proc.wait())
        try:
            await asyncio.wait_for(asyncio.shield(pumps), timeout_seconds)
        except TimeoutError:
            timed_out = True
            await manager._terminate_proc(run_id)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(pumps, manager.settings.interrupt_grace_seconds + 5)
    except Exception as exc:  # stream failure must still finish the run record
        pump_error = exc
        await manager._terminate_proc(run_id)
    finally:
        # every exit path goes through the helper so leftover tool processes in the group are
        # killed and the registry entry cannot be left behind
        await asyncio.shield(manager._terminate_proc(run_id))
    return timed_out, pump_error


def _outcome(
    manager: Any,
    run_id: str,
    state: StreamState,
    proc: asyncio.subprocess.Process,
    stderr_chunks: list[bytes],
    timed_out: bool,
    pump_error: Exception | None,
    timeout_seconds: int,
) -> Outcome:
    """The Outcome of a finished Claude process, mapped by ``claude_cli.classify`` with the
    watchdog and stream-failure overrides of runs.py:723-741, plus the failure class the
    contract asks for."""
    stderr = b"".join(stderr_chunks).decode("utf-8", "replace")[-STDERR_TAIL_CHARS:]
    outcome = classify(
        state,
        proc.returncode,
        stderr,
        timed_out=timed_out,
        cancelled=run_id in manager._cancelled,
        timeout_seconds=timeout_seconds,
    )
    if pump_error is not None and outcome.status == "failed" and not state.result:
        outcome.error_code = "cli_error"
        outcome.error_message = f"Reading Claude Code output failed: {pump_error!r}"
    watchdog_code = manager._watchdog_codes.pop(run_id, None)
    if watchdog_code is not None:
        outcome.status = "failed"
        outcome.error_code = watchdog_code
        outcome.error_message = WATCHDOG_MESSAGES[watchdog_code]
    if stderr.strip():
        outcome.details["stderr_tail"] = stderr[-STDERR_DETAIL_CHARS:]
    if state.compact_result:
        outcome.details["compact_result"] = state.compact_result
    failure_class = failure_class_of(outcome)
    if failure_class is not None:
        outcome.details["failure_class"] = failure_class
    return outcome
