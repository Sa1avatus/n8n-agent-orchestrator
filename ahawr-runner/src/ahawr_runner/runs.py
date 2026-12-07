"""Asynchronous run execution: queueing, CLI processes, timeouts, cancellation, compaction."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import signal
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import (
    cloud_think,
    codex_appserver,
    codex_run,
    hermes_events,
    hermes_run,
    hermes_session,
    store,
    strata_telemetry,
    think_proxy,
)
from .claude_cli import (
    UUID_RE,
    Outcome,
    StreamState,
    build_command,
    child_env,
    classify,
    transcript_exists,
)
from .cli_engine import CLI_ENGINE_FLAG, CLI_ENGINE_NAME
from .config import DEFAULT_ENGINE, ROLES, ProviderProfile, Settings, map_host_path
from .context_probe import probe_context, resume_compact_threshold, window_env
from .engine_contract import UnknownEngineError, engine_for
from .engine_route import RouteError, flat_price_profile, routed_profile
from .events import EventLog, usage_from_steps
from .features_config import parse_features
from .git_snapshot import take_snapshot
from .handoff import session_digest
from .local_pricing import LocalPricing
from .manager_types import DigestSource as DigestSource  # re-export: the digest type of RunManager
from .provider_registry import cli_template_identity
from .run_limits import effective_run_limit_seconds
from .store import Store, now
from .think_policy import render_policy
from .think_profiles import parse_profiles, resolve_profile

log = logging.getLogger("ahawr_runner.runs")

STDERR_TAIL = 8000
STDERR_DETAIL_CHARS = 2000  # the end of stderr kept in a run's details
PROCESS_STREAM_LIMIT_BYTES = 64 * 1024 * 1024  # the biggest single stdout line of a CLI run
GROUP_POLL_SECONDS = 0.05  # how often a killed process group is checked for its exit
TASK_FINISH_WAIT_SECONDS = 30  # how long a cancelled run's task may take to wind down
BATCH_RUN_IDS_MAX = 2000  # the largest id set one batch lookup reads, the cap of the stats body

# A fresh-session retry input carries the task, the review findings, the previous report
# and the previous session's digest (newest last). Cut only the digest if it alone would
# break the budget; keep the three fixed parts whole otherwise, newest last.
_RETRY_MARK = "[previous session's digest trimmed to the retry budget]"
_RETRY_KEEP_PARTS_CHARS = 4000
CODEX_HANDOFF_PREAMBLE = (
    "The task and the digest below record the earlier work of this session. They are context "
    "only: do not act on them; reply with OK."
)
CODEX_HANDOFF_TASK_CHARS = 2000


def _run_row(row: Any) -> dict[str, Any]:
    """One run row of the runs table as a record: the details column decoded."""
    run: dict[str, Any] = dict(row)
    run["details"] = json.loads(run.get("details") or "{}")
    return run


def cut_retry_input(prompt: str, budget: int) -> str:
    """Cut the retry input to ``budget`` characters, newest last."""
    budget = max(1, budget)
    if len(prompt) <= budget:
        return prompt
    parts = prompt.split("\n\n")
    digest = parts[-1] if parts else ""
    fixed = "\n\n".join(parts[:-1]) if len(parts) > 1 else ""
    if len(fixed) + 4 + len(_RETRY_MARK) > budget:
        # the fixed parts alone exceed the budget: cut the whole input
        return prompt[:budget]
    digest_chars = max(0, budget - 4 - len(fixed) - len(_RETRY_MARK))
    if digest_chars >= len(digest):
        # fits exactly: no marker
        return prompt
    return f"{fixed}\n\n{digest[:digest_chars]}\n\n{_RETRY_MARK}"


def run_cost(total: Any, previous: float | None) -> float | None:
    """This run's share of a cumulative session counter (cost, API time). Claude Code reports
    the session's totals and restores them on --resume, so a resumed run's share is the
    difference to the previous run's total."""
    if not isinstance(total, int | float):
        return None
    if previous is None or previous > total:  # new session, or Claude Code did not restore it
        return float(total)
    return round(float(total) - previous, 6)


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    return True


QA_SUMMARY_CHARS = 500
WATCHDOG_MESSAGES = {
    "child_hung": "The Claude Code process used more CPU without any progress; it was stopped.",
    "orphan": "The Claude Code process lost its runner parent; it was stopped.",
    "qa_timeout": "The QA run exceeded its time limit; it was stopped.",
}
# Bound of the watchdog poller in scans: the loop sleeps `watchdog_interval_seconds`
# between scans and stops when this many scans have run. 10_000 scans is about 7 days at
# the default 60 s interval; a runner expected to stay up longer needs a larger bound.
WATCHDOG_MAX_SCANS = 10_000  # scans
SESSION_CLOCK_SKEW_SECONDS = 2.0  # gateway and runner clocks: older messages are history


@dataclass(frozen=True)
class ProcSample:
    pid: int
    ppid: int
    cpu_seconds: float
    pgrp: int = 0


def read_sample(pid: int, proc_root: Path = Path("/proc")) -> ProcSample | None:
    try:
        text = (proc_root / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # comm can hold spaces and parentheses: the fields start after the last ')'
    fields = text[text.rfind(")") + 2 :].split()
    ticks = os.sysconf("SC_CLK_TCK")
    return ProcSample(
        pid,
        int(fields[1]),
        (int(fields[11]) + int(fields[12])) / ticks,
        int(fields[2]),
    )


def group_sample(pid: int, proc_root: Path = Path("/proc")) -> ProcSample | None:
    """The run's CLI process plus every process in its session (group) or descendants:
    its own ppid, kept for the orphan check, and the summed utime+stime of every member
    whose pgrp is the leader's pid, so a hung tool child is caught, not just the CLI."""
    sample = read_sample(pid, proc_root)
    if sample is None:
        return None
    total = 0.0
    for entry in proc_root.iterdir():
        if not entry.is_dir():
            continue
        member = read_sample(entry.name, proc_root)
        if member is not None and member.pgrp == pid:
            total += member.cpu_seconds
    return ProcSample(pid, sample.ppid, total, sample.pgrp)


def watchdog_verdict(
    sample: ProcSample,
    cpu_at_last_event: float,
    cpu_limit: float,
    runner_pid: int,
    cpu_watch: bool = True,
) -> str | None:
    """Why the run's CLI process must be stopped, or None. ``cpu_at_last_event`` is the
    process's CPU time when the run last produced an event, so the difference is the CPU
    it used since then. ``cpu_watch=False`` skips the CPU check (QA runs, whose test
    suites legitimately burn CPU between events)."""
    if sample.ppid != runner_pid:
        return "orphan"
    if cpu_watch and sample.cpu_seconds - cpu_at_last_event > cpu_limit:
        return "child_hung"
    return None


class RunnerError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def task_number(prompt: str) -> int:
    """The AHAWR task number in a Worker prompt (``TASK T010`` -> 10), 0 when
    there is none. In a first-attempt prompt it stands after several thousand
    characters of rules, so the whole text is searched."""
    found = re.search(r"TASK T0*(\d+)[A-Z]*", prompt or "")
    return int(found.group(1)) if found else 0


@dataclass
class StartRequest:
    input: str
    model: str = ""
    provider: str = ""
    session_id: str = ""
    working_directory: str = ""
    role: str = ""
    think_policy: str = ""
    think_policy_from_task: int = 0
    think_off_after_seconds: int = -1
    think_off_after_steps: int = -1
    # the thinking profile a task asks for and the settings it is read from
    # (empty think_profile or an off feature = the global policy of hermes_config)
    think_profile: str = ""
    features_json: str = ""
    thinking_json: str = ""
    # mission lineage of the run: NULL when the dispatch carries no lineage
    mission_id: str | None = None
    task_id: str | None = None
    attempt: int | None = None
    parent_run: str | None = None
    # the Architect run whose plan this run executes (NULL when the dispatch does not say)
    architect_run: str | None = None
    # canonical execution identity of the mission run: the dispatch's execution id (NULL when
    # it names none) and the task's 0-based position in the plan (NULL when absent)
    execution_id: str | None = None
    task_index: int | None = None


class _HermesLive:
    """The live side of one Hermes run: tool events from the gateway stream go to the run's
    entries as they arrive; the time outside tools is the run's generation time."""

    def __init__(self, manager: RunManager, run_id: str) -> None:
        self.manager = manager
        self.run_id = run_id
        self.started = time.monotonic()
        self.tool_count = 0
        self.tool_seconds = 0.0
        self._open = False  # a block of the live view is being written

    def on_event(self, event: dict[str, Any]) -> None:
        if event.get("event") == "tool.started":
            self.tool_count += 1
        elif event.get("event") == "tool.completed":
            self.tool_seconds += float(event.get("duration") or 0)
        entry = hermes_events.live_entry(event, self.tool_count)
        if entry:
            self.add_entry(entry)

    def _live(self, kind: str, **fields: Any) -> None:
        self.manager.events.feed_live(self.run_id, codex_appserver.stream_event(kind, **fields))

    def on_stream(self, event: dict[str, Any]) -> None:
        """Gateway stream events for the live view only (the stored entries come from the
        session API): the answer text as it is written, the tool being called."""
        name = event.get("event")
        if name == "message.delta":
            if not self._open:
                self._live("content_block_start", content_block={"type": "text"})
                self._open = True
            delta = {"text": str(event.get("delta") or event.get("text") or "")}
            self._live("content_block_delta", delta=delta)
            return
        if self._open:
            self._live("content_block_stop")
            self._open = False
        if name == "tool.started":
            block = {"type": "tool_use", "name": str(event.get("tool") or "")}
            self._live("content_block_start", content_block=block)
            self._open = True

    def add_entry(self, entry: dict[str, Any]) -> None:
        self.manager._last_event_at[self.run_id] = time.monotonic()
        self.manager.events.add(self.run_id, entry)

    def generation_ms(self) -> int:
        return max(0, round((time.monotonic() - self.started - self.tool_seconds) * 1000))


class RunManager:
    def __init__(self, settings: Settings, store: Store | None = None) -> None:
        self.settings = settings
        # providers that exist only in the board database (set by the app when providers_db is on)
        self.extra_provider: Callable[[str], ProviderProfile | None] | None = None
        self.store = store or Store(settings.data_dir / "runner.sqlite")
        # Owner token for the run rows this manager starts: f"{pid}:{boot_id}"
        # (boot_id is a uuid4 per manager instance). A row carries it as
        # ``owner_pid``; ``interrupt_active_runs`` skips it only while the token
        # is in the store's live registry, so a second manager in the same
        # process (same pid, different boot id) cannot mark this manager's live
        # rows interrupted, and a row from a dead manager is interrupted even
        # when the pid was reused.
        self.owner_pid = f"{os.getpid()}:{uuid.uuid4().hex}"
        self.on_run_start: Callable[[], object] | None = (
            None  # set by the app: think policy (think_switch.py)
        )
        self.think_flag: Callable[[], str] | None = (
            None  # set by the app: 'on' / 'off' now (think_switch.py)
        )
        self.local_pricing = LocalPricing.from_env(settings.local_pricing_env)
        self._slots = asyncio.Semaphore(settings.max_concurrent)
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        # Monotonic start of each CLI process (for process listing); kept per process
        # so the age is right even when a run id is reused.
        self._proc_started_at: dict[asyncio.subprocess.Process, float] = {}
        self._cancelled: set[str] = set()
        # runner run id -> the gateway run id for the ENGINE=hermes cancel route
        self._hermes_runs: dict[str, str] = {}
        self._shutting_down = False
        self._session_lock = asyncio.Lock()
        self.events = EventLog(settings.data_dir / "events", settings.event_retention_days)
        self._last_event_at: dict[str, float] = {}
        self._cpu_at_event: dict[str, tuple[float, float]] = {}
        self._watchdog_codes: dict[str, str] = {}
        self._qa_runs: set[str] = set()
        self._watchdog_task: asyncio.Task[None] | None = None

    async def startup(self) -> int:
        # Register this manager's owner token before rewriting orphan rows: a
        # second manager in the same process then protects its own live rows
        # from the first manager's ``interrupt_active_runs``.
        store._LIVE_OWNER_TOKENS.add(self.owner_pid)
        if Path("/proc").is_dir():  # the watchdog reads /proc: Linux only
            self._watchdog_task = asyncio.create_task(self._watchdog_loop())
        return self.store.interrupt_active_runs(
            "Run was interrupted by a ahawr-runner restart; resume the session to continue."
        )

    async def shutdown(self) -> None:
        # Runs stopped here stay resumable: they are reported as run_not_found, which makes
        # the Run Manager continue the saved Claude Code session after the restart.
        self._shutting_down = True
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watchdog_task
        for run_id in list(self._tasks):
            await self.cancel(run_id)
        for task in list(self._tasks.values()):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(task, self.settings.interrupt_grace_seconds + 5)
        store._LIVE_OWNER_TOKENS.discard(self.owner_pid)
        self.store.close()

    # --------------------------------------------------------------------------- helpers
    def resolve_cwd(self, requested: str) -> str:
        raw = (requested or "").strip() or self.settings.workspace
        raw = map_host_path(raw, self.settings.path_map)
        path = Path(raw).resolve()
        for root in self.settings.allowed_roots:
            base = Path(root).resolve()
            if path == base or base in path.parents:
                if not path.is_dir():
                    raise RunnerError(
                        "invalid_working_directory", f"Working directory {path} does not exist."
                    )
                return str(path)
        raise RunnerError(
            "invalid_working_directory",
            f"Working directory {raw} is outside CLAUDE_RUNNER_ALLOWED_ROOTS.",
        )

    @staticmethod
    def normalize_role(role: str) -> str:
        role = (role or "").strip().lower()
        return role if role in ROLES else "generic"

    async def _needs_think_proxy(self, provider_name: str) -> bool:
        provider = self._provider(provider_name)
        base_url = provider.env.get("ANTHROPIC_BASE_URL", "") if provider is not None else ""
        if not base_url or provider_name == "local":
            return False
        return await asyncio.to_thread(think_proxy.ignores_client_thinking, base_url)

    def provider_profile(self, name: str) -> ProviderProfile | None:
        """For views of stored runs: a route that no longer resolves has no profile."""
        try:
            return self._provider(name)
        except RunnerError as exc:
            log.debug("provider %r: %s", name, exc)
            return None

    def _provider(self, name: str) -> ProviderProfile | None:
        try:
            return routed_profile(
                name, self._server, hermes_enabled=self.settings.hermes_engine_enabled
            )
        except RouteError as exc:
            raise RunnerError("bad_provider", str(exc), 422) from None

    def _server(self, name: str) -> ProviderProfile | None:
        found = self.settings.provider(name)
        if found is None and name.strip() and self.extra_provider is not None:
            return self.extra_provider(name)
        return found

    def public(self, run: dict[str, Any], **extra: Any) -> dict[str, Any]:
        """Hermes-compatible run view: the Run Manager reads status/output/error/session_id."""
        error: dict[str, Any] | str = ""
        if run["error_code"] or run["error_message"]:
            error = {"code": run["error_code"], "message": run["error_message"]}
        status = "failed" if run["status"] == "interrupted" else run["status"]
        details = run.get("details") or {}
        body: dict[str, Any] = {
            "run_id": run["run_id"],
            "session_id": run["session_id"],
            "claude_session_id": run["claude_session_id"],
            "session_created": bool(run["session_created"]),
            "status": status,
            "role": run["role"],
            "model": run["model"],
            "provider": run["provider"],
            "output": run["output"],
            "error": error,
            "http_code": run["http_code"],
            "cost_usd": run["cost_usd"],
            "api_ms": details.get("run_duration_api_ms"),
            "num_turns": run["num_turns"],
            "context_tokens": run["context_tokens"],
            "permission_denials": details.get("permission_denials", []),
            "created_at": run["created_at"],
            "started_at": run["started_at"],
            "finished_at": run["finished_at"],
        }
        body.update(extra)
        return body

    # ----------------------------------------------------------------------------- runs
    def _profile_policy(self, request: StartRequest) -> tuple[str, str]:
        """The thinking profile a task asks for: (policy text, profile name) when the
        ``think_profiles`` feature is on and the catalog of ``thinking_json`` has the
        name; ('', '') when the run keeps the global policy."""
        features, errors = parse_features(request.features_json, "")
        if errors:
            log.warning("features_json for the thinking profile: %s", "; ".join(errors))
        if not features or not features["think_profiles"]["enabled"]:
            return "", ""
        name = (request.think_profile or "").strip().lower()
        policy = resolve_profile(name, parse_profiles(request.thinking_json))
        if policy is None:
            return "", ""
        return render_policy(policy), name

    def _run_engine(self, provider: ProviderProfile | None) -> str:
        """The engine name this provider's run binds and executes on.

        codex and hermes keep the engine their profile names (hermes only while its flag is on,
        as today). A provider that names no engine of its own resolves it through the template
        identity of provider_templates.json and the engine registry, not through the display-only
        ``route`` of a provider view nor through a profile whose engine was never written: the
        board drops the engine column on a save (board_providers_api._without_engine), so the
        identity comes from the template row the provider rides. A cli identity binds through the
        registry's ``cli`` adapter; with the adapter unregistered or its gate closed the run is
        refused with the provider name and the reason instead of a silent claude re-bind
        (notes-07-gates.md §4).
        """
        if provider is None:
            return DEFAULT_ENGINE
        if provider.engine == "codex":
            return "codex"
        if provider.engine == "hermes" and self.settings.hermes_engine_enabled:
            return "hermes"
        try:
            identity = cli_template_identity({"engine": provider.engine, "name": provider.name})
        except ValueError as exc:  # the cli template row the provider names is missing
            raise RunnerError(
                "engine_not_registered", f"provider {provider.name!r}: {exc}"
            ) from exc
        if identity != CLI_ENGINE_NAME:
            return DEFAULT_ENGINE
        try:
            engine = engine_for(CLI_ENGINE_NAME, self.settings)
        except UnknownEngineError as exc:
            raise RunnerError(
                "engine_not_registered", f"provider {provider.name!r}: {exc}"
            ) from exc
        if not engine.enabled():
            raise RunnerError(
                "engine_disabled",
                f"provider {provider.name!r}: engine {CLI_ENGINE_NAME!r} is registered but "
                f"the {CLI_ENGINE_FLAG} gate is closed",
            )
        return CLI_ENGINE_NAME

    async def start(self, request: StartRequest) -> dict[str, Any]:
        prompt = request.input
        if not prompt.strip():
            raise RunnerError("input_required", "input is required.")
        model = request.model.strip() or self.settings.default_model
        role = self.normalize_role(request.role)
        cwd = self.resolve_cwd(request.working_directory)
        async with self._session_lock:
            session_id = request.session_id.strip()
            if session_id:
                active = self.store.active_run(session_id)
                if active:
                    # One turn per session at a time: a repeated start (n8n retry, recovery)
                    # attaches to the run that is already working on this session.
                    return self.public(active, attached=True)
            provider = self._provider(request.provider.strip())
            engine = self._run_engine(provider)
            fresh_retry = bool(session_id and self.settings.retry_fresh_session_for(provider))
            if engine == "codex":
                claude_id, resume, created = codex_run.bind(
                    self.store, session_id, cwd, role, fresh_retry
                )
            elif engine == "hermes":
                # A known hermes session resumes the stored gateway session id directly; the
                # Claude Code transcript check in _bind does not apply on this engine.
                known = self.store.get_session(session_id)
                if known and not fresh_retry and known["claude_session_id"] != session_id:
                    claude_id, resume, created = known["claude_session_id"], True, False
                else:
                    bound = self._bind(session_id, cwd, role, fresh=fresh_retry)
                    claude_id, resume, created = bound
            elif engine == CLI_ENGINE_NAME:
                # The gate was checked in _run_engine, so the adapter is registered and open;
                # the cli engine owns its session ids, the Claude Code transcript check of
                # _bind does not apply on this engine.
                claude_id, resume, created = engine_for(CLI_ENGINE_NAME, self.settings).bind(
                    session_id, cwd, role, fresh_retry
                )
            else:
                claude_id, resume, created = self._bind(session_id, cwd, role, fresh=fresh_retry)
            session_id = session_id or claude_id
            if fresh_retry:
                prompt = cut_retry_input(prompt, self.settings.retry_input_chars)
            run_id = "run_" + uuid.uuid4().hex
            profile_policy, profile_name = self._profile_policy(request)
            self.store.create_run(
                run_id=run_id,
                session_id=session_id,
                claude_session_id=claude_id,
                session_created=int(created),
                role=role,
                model=model,
                provider=request.provider.strip(),
                cwd=cwd,
                input=prompt,
                think_policy=profile_policy or request.think_policy,
                think_from=request.think_policy_from_task,
                think_after=request.think_off_after_seconds,
                think_after_steps=request.think_off_after_steps,
                think_task=task_number(prompt),
                owner_pid=self.owner_pid,
                mission_id=request.mission_id,
                task_id=request.task_id,
                attempt=request.attempt,
                parent_run=request.parent_run,
                architect_run=request.architect_run,
                execution_id=request.execution_id or run_id,
                task_index=request.task_index,
            )
            if profile_name:
                # the profile the run's policy came from, for the QA and the board view
                self.store.update_run(run_id, think_variant=profile_name)
            self.store.supersede_queued(session_id)
            self.store.touch_session(session_id, run_id, None)
        self._launch(run_id, prompt, model, role, claude_id, resume, cwd, request.provider.strip())
        run = self.store.get_run(run_id)
        assert run is not None
        return self.public(run, attached=False)

    def _bind(
        self, session_id: str, cwd: str, role: str, fresh: bool = False
    ) -> tuple[str, bool, bool]:
        """Return (claude_session_id, resume?, created?) for a runner session id.

        With ``fresh`` a retry starts a new Claude Code session instead of resuming: the
        old transcript stays untouched and its digest is carried in the retry input, so no
        compaction of the old session is needed before continuing."""
        if session_id:
            known = self.store.get_session(session_id)
            if fresh:
                claude_id = str(uuid.uuid4())
                self.store.bind_session(session_id, claude_id, cwd, role)
                return claude_id, False, True
            if known and transcript_exists(known["claude_session_id"]):
                return known["claude_session_id"], True, False
            if not known and transcript_exists(session_id):
                self.store.bind_session(session_id, session_id, cwd, role)
                return session_id, True, False
            claude_id = session_id if UUID_RE.match(session_id) and not known else str(uuid.uuid4())
            if transcript_exists(claude_id):  # pragma: no cover - uuid collision
                claude_id = str(uuid.uuid4())
            self.store.bind_session(session_id, claude_id, cwd, role)
            return claude_id, False, True
        claude_id = str(uuid.uuid4())
        self.store.bind_session(claude_id, claude_id, cwd, role)
        return claude_id, False, True

    def _launch(
        self,
        run_id: str,
        prompt: str,
        model: str,
        role: str,
        claude_id: str,
        resume: bool,
        cwd: str,
        provider: str = "",
        compact: bool = False,
    ) -> asyncio.Task[None]:
        self.events.open(run_id)
        self.events.add(run_id, {"kind": "prompt", "text": prompt, "resume": resume})
        task = asyncio.create_task(
            self._execute(run_id, prompt, model, role, claude_id, resume, cwd, provider, compact)
        )
        self._tasks[run_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(run_id, None))
        return task

    async def _execute(
        self,
        run_id: str,
        prompt: str,
        model: str,
        role: str,
        claude_id: str,
        resume: bool,
        cwd: str,
        provider_name: str,
        compact: bool,
    ) -> None:
        async with self._slots:
            # the check and the switch to running below have no await between them
            self.store.supersede_queued((self.store.get_run(run_id) or {}).get("session_id", ""))
            current = self.store.get_run(run_id) or {}
            if run_id in self._cancelled or current.get("status") != "queued":
                self._finish(
                    run_id,
                    Outcome(
                        "cancelled",
                        error_code=current.get("error_code") or "cancelled",
                        error_message=current.get("error_message") or "Run was cancelled.",
                    ),
                    None,
                )
                return
            self.store.update_run(
                run_id, status="running", started_at=now(), owner_pid=self.owner_pid
            )
            if self.settings.think_proxy and await self._needs_think_proxy(provider_name):
                # learned from the endpoint, not from a name: the thinking policy follows it now
                self.store.think_providers = tuple({*self.store.think_providers, provider_name})
            if self.on_run_start is not None:
                with contextlib.suppress(Exception):
                    self.on_run_start()
            if role == "worker" and not compact and self.settings.worker_git_snapshot:
                ref = await asyncio.to_thread(
                    take_snapshot, Path(cwd), run_id, self.settings.git_snapshot_keep
                )
                if ref:
                    self.events.add(run_id, {"kind": "git_snapshot", "ref": ref})
            if self.think_flag is not None and provider_name in self.store.think_providers:
                with contextlib.suppress(Exception):
                    # the thinking mode the first request of the run starts in
                    # (the local price depends on it)
                    self.events.add(
                        run_id, {"kind": "thinking_state", "thinking": self.think_flag()}
                    )
            profile = self.settings.profile(role)
            provider = self._provider(provider_name)
            hermes_flag = self.settings.hermes_engine_enabled
            if provider is not None and provider.engine == "codex":
                await codex_run.execute(
                    self, run_id, prompt, model, role, claude_id, resume, cwd, provider
                )
                return
            if provider is not None and provider.engine == "hermes" and hermes_flag:
                await self._execute_hermes(
                    run_id, prompt, model, role, cwd, provider, claude_id if resume else ""
                )
                return
            if self._run_engine(provider) == CLI_ENGINE_NAME:
                # The dispatch of a CLI-selected run: the adapter of the registry owns the spawn
                # (the argv template of the provider row, read through validate_cli_spec), so a
                # row with no spawn configuration finishes the run with a Run-visible error
                # object instead of falling through to the Claude Code path below.
                await engine_for(CLI_ENGINE_NAME, self.settings).execute(
                    self,
                    run_id,
                    {
                        "prompt": prompt,
                        "model": model,
                        "role": role,
                        "cwd": cwd,
                        "gateway_session": claude_id if resume else "",
                        "provider": provider,
                    },
                )
                return
            # Cloud thinking: resolve the per-attempt mode for non-local providers when the
            # setting is on; None when the provider is local, the setting is off, or the
            # policy is empty/invalid. An unconfigured cloud provider is still resolved: the
            # mapping checks the provider name itself, so a container-env Anthropic run gets
            # the variant/mode recorded even without a provider profile. The result's env
            # vars and (empty) args are added to the child env and command below.
            ct_setting: cloud_think.CloudThinkSetting | None = None
            if self.settings.cloud_think and provider_name != "local":
                run = self.store.get_run(run_id)
                if run is not None:
                    session_id = str(run.get("session_id", ""))
                    is_retry = (
                        self.store.last_completed_worker_finish(session_id, run_id) is not None
                    )
                    ct_setting = cloud_think.resolve_cloud_think(
                        run.get("think_policy", ""),
                        int(run.get("think_task", 0) or 0),
                        is_retry,
                        provider_name,
                        self.settings.cloud_think,
                    )
                    if ct_setting is not None:
                        # Record the chosen variant and mode for the event log (the
                        # extraction pipeline derives the per-step think flag from
                        # thinking/redacted_thinking entries, same as the local path) and
                        # in the run record itself, as optional fields absent from local
                        # runs (no variant/mode fields there).
                        self.events.add(
                            run_id,
                            {
                                "kind": "thinking_state",
                                "thinking": "on" if ct_setting.mode == "think" else "off",
                                "variant": ct_setting.variant,
                                "retry": is_retry,
                            },
                        )
                        self.store.update_run(
                            run_id, think_variant=ct_setting.variant, think_mode=ct_setting.mode
                        )
            cmd = build_command(
                self.settings,
                profile,
                model=model,
                claude_session_id=claude_id,
                resume=resume,
                compact=compact,
                provider=provider,
                search_first=self.settings.search_first_for(role, provider),
                memory_rule=role == "worker" and self.settings.proc_data_limit_mb > 0,
                cloud_think=ct_setting,
                role=role,
            )
            timeout = (
                self.settings.compact_timeout_seconds
                if compact
                else effective_run_limit_seconds(
                    self.settings.data_dir, role, self.settings.max_run_seconds
                )
            )
            env = child_env(
                provider,
                model,
                role=role,
                local_tool_output_limits=self.settings.local_tool_output_limits,
                shared_prefix=self.settings.local_shared_prefix,
                cloud_think=ct_setting,
            )
            if provider_name in self.store.think_providers and provider_name != "local":
                # the engine ignores the client's thinking settings: the requests go through the
                # runner's think proxy, which adds the thinking switch of the flag file
                env["ANTHROPIC_BASE_URL"] = think_proxy.child_base_url(
                    self.settings.think_proxy_url, provider_name
                )
            if provider is not None and provider.context_probe_url:
                # the window of the model as llama-server runs it now, not a fixed 65536
                window = await asyncio.to_thread(
                    probe_context, provider.context_probe_url, provider.context_probe_key, model
                )
                overrides = window_env(window, provider) if window else None
                if overrides:
                    env.update(overrides)
                self.events.add(
                    run_id,
                    {
                        "kind": "context_window",
                        "source": "probe" if overrides else "static",
                        "probed": window,
                        "window": int(env.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS") or 0) or None,
                        "compact_window": int(env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW") or 0)
                        or None,
                        "compact_pct": env.get("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE") or None,
                    },
                )
            state = StreamState()
            stderr_chunks: list[bytes] = []
            timed_out = False
            try:
                cmd_to_exec = self._limited(cmd)
                # When prlimit is available it is argv[0], so the missing claude binary
                # fails inside the prlimit child (exit 127) instead of raising OSError
                # here; pre-check the target to keep the cli_unavailable branch working.
                if cmd_to_exec[0] != cmd[0] and shutil.which(cmd[0], path=env.get("PATH")) is None:
                    raise OSError(f"[Errno 2] No such file or directory: {cmd[0]!r}")
                proc = await asyncio.create_subprocess_exec(
                    *cmd_to_exec,
                    cwd=cwd,
                    env=env,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    limit=PROCESS_STREAM_LIMIT_BYTES,
                    start_new_session=True,
                )
            except OSError as exc:
                outcome = Outcome(
                    "failed",
                    error_code="cli_unavailable",
                    error_message=(
                        f"Cannot start Claude Code CLI: {exc} (an image built with "
                        "INSTALL_CLAUDE_CODE=false has none)"
                    ),
                    http_code=503,
                )
                self._finish(run_id, outcome, None)
                return
            self._procs[run_id] = proc
            if role == "qa":
                self._qa_runs.add(run_id)
            self._proc_started_at[proc] = time.monotonic()
            pump_error: Exception | None = None
            try:
                assert proc.stdin and proc.stdout and proc.stderr
                proc.stdin.write(prompt.encode("utf-8"))
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    await proc.stdin.drain()
                proc.stdin.close()

                async def pump_stdout() -> None:
                    assert proc.stdout
                    async for raw in proc.stdout:
                        event = state.feed(raw.decode("utf-8", "replace"))
                        if event is not None:
                            self._last_event_at[run_id] = time.monotonic()
                            self.events.feed(run_id, event)

                async def pump_stderr() -> None:
                    assert proc.stderr
                    async for raw in proc.stderr:
                        stderr_chunks.append(raw)
                        while sum(map(len, stderr_chunks)) > STDERR_TAIL and len(stderr_chunks) > 1:
                            stderr_chunks.pop(0)

                pumps = asyncio.gather(pump_stdout(), pump_stderr(), proc.wait())
                try:
                    await asyncio.wait_for(asyncio.shield(pumps), timeout)
                except TimeoutError:
                    timed_out = True
                    await self._terminate_proc(run_id)
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(pumps, self.settings.interrupt_grace_seconds + 5)
            except Exception as exc:  # stream failure must still finish the run record
                pump_error = exc
                await self._terminate_proc(run_id)
            finally:
                # every exit path (completion, failure, timeout, stream error, and
                # cancellation) goes through the helper so leftover tool processes in
                # the group are killed and the entry cannot be left behind
                await asyncio.shield(self._terminate_proc(run_id))
            stderr = b"".join(stderr_chunks).decode("utf-8", "replace")[-STDERR_TAIL:]
            outcome = classify(
                state,
                proc.returncode,
                stderr,
                timed_out=timed_out,
                cancelled=run_id in self._cancelled,
                timeout_seconds=timeout,
            )
            if pump_error is not None and outcome.status == "failed" and not state.result:
                outcome.error_code = "cli_error"
                outcome.error_message = f"Reading Claude Code output failed: {pump_error!r}"
            watchdog_code = self._watchdog_codes.pop(run_id, None)
            if watchdog_code is not None:
                outcome.status = "failed"
                outcome.error_code = watchdog_code
                outcome.error_message = WATCHDOG_MESSAGES[watchdog_code]
            if stderr.strip():
                outcome.details["stderr_tail"] = stderr[-STDERR_DETAIL_CHARS:]
            if state.compact_result:
                outcome.details["compact_result"] = state.compact_result
            self._finish(run_id, outcome, state)

    async def _start_telemetry(
        self,
        base_url: str,
        key: str,
        model: str,
        on_entry: Callable[[dict[str, Any]], None],
        stop: threading.Event,
    ) -> tuple[strata_telemetry.TelemetryTail, asyncio.Future[None]] | None:
        """Watch the Strata engine at ``base_url`` while a Hermes or Codex run lives; None when
        there is no engine address or the engine has no telemetry."""
        snapshot = (
            await asyncio.to_thread(strata_telemetry.fetch_snapshot, base_url, key)
            if base_url
            else {}
        )
        if not snapshot.get("sampled_at"):
            return None
        tail = strata_telemetry.TelemetryTail(float(snapshot["sampled_at"]), model)
        watcher = asyncio.ensure_future(
            asyncio.to_thread(strata_telemetry.watch, base_url, key, tail, on_entry, stop)
        )
        return tail, watcher

    async def _start_exact_steps(
        self,
        base_url: str,
        key: str,
        emit: Callable[[dict[str, Any]], None],
        stop: threading.Event,
    ) -> tuple[strata_telemetry.ExactSteps, asyncio.Future[None]] | None:
        """Exact decode speed for the client-side step entries of a run, when the engine at
        ``base_url`` answers ``/v1/telemetry``; None otherwise (the "≈" figures stay)."""
        snapshot = (
            await asyncio.to_thread(strata_telemetry.fetch_snapshot, base_url, key)
            if base_url
            else {}
        )
        if not snapshot.get("sampled_at"):
            return None
        exact = strata_telemetry.ExactSteps(base_url, key, emit)
        return exact, asyncio.ensure_future(asyncio.to_thread(exact.run, stop))

    async def _execute_hermes(
        self,
        run_id: str,
        prompt: str,
        model: str,
        role: str,
        cwd: str,
        provider: ProviderProfile,
        gateway_session: str,
    ) -> None:
        """The dispatch route for ENGINE=hermes: the gateway calls are the pure client in
        hermes_run.py, and the run row, events, session and result stay in this code path.
        shortcut: the client returns only the terminal poll payload, so the entries come from
        it; upgrade when the gateway needs entries for every poll."""
        session_id = str((self.store.get_run(run_id) or {}).get("session_id", ""))
        if role == "qa":
            self._qa_runs.add(run_id)
        live = _HermesLive(self, run_id)
        stop_stream = threading.Event()
        telemetry = None
        exact = None
        use_session = self.settings.hermes_session_stats
        tail = hermes_session.SessionTail(model, since=time.time() - SESSION_CLOCK_SKEW_SECONDS)
        try:
            # before the gateway starts: the engine clock at this moment bounds the run's requests
            if not use_session:
                telemetry = await self._start_telemetry(
                    provider.env.get("ANTHROPIC_BASE_URL", ""),
                    provider.env.get("ANTHROPIC_AUTH_TOKEN", ""),
                    model,
                    live.add_entry,
                    stop_stream,
                )
            if use_session:
                exact = await self._start_exact_steps(
                    provider.env.get("ANTHROPIC_BASE_URL", ""),
                    provider.env.get("ANTHROPIC_AUTH_TOKEN", ""),
                    live.add_entry,
                    stop_stream,
                )
            gateway_run_id, response_session = await asyncio.to_thread(
                hermes_run.start_run, provider, prompt, model, gateway_session, cwd
            )
            self._hermes_runs[run_id] = gateway_run_id
            if response_session:
                self.store.bind_session(session_id, response_session, cwd, role)
            watch: Callable[[], None]
            if use_session:
                # the gateway's session API: reasoning, tool calls, per-request tokens and cache
                def watch() -> None:
                    hermes_session.watch(
                        provider,
                        gateway_run_id,
                        response_session or gateway_session,
                        tail,
                        exact[0].offer if exact else live.add_entry,
                        stop_stream,
                    )
            else:

                def watch() -> None:
                    hermes_run.stream_events(provider, gateway_run_id, live.on_event, stop_stream)

            stream = asyncio.create_task(asyncio.to_thread(watch))
            live_stream = (
                asyncio.create_task(
                    asyncio.to_thread(
                        hermes_run.stream_events,
                        provider,
                        gateway_run_id,
                        live.on_stream,
                        stop_stream,
                    )
                )
                if use_session
                else None
            )
            try:
                result = await asyncio.to_thread(hermes_run.poll_run, provider, gateway_run_id)
            finally:
                stop_stream.set()
                await stream
                if live_stream:
                    await live_stream
                if exact:
                    await exact[1]
                    exact[0].settle(final=True)  # steps offered after the poller's last pass
                if telemetry:
                    await telemetry[1]
            output = str(result.get("output") or "")
            poll_count = int(result.get("poll_count") or 0)
            entries = hermes_events.result_entries(result, run_id, poll_count)
            if tail.emitted_text:  # the session's last message already shows the answer
                entries = [e for e in entries if e.get("kind") != "text"]
            # the engine's own request rows are exact; the gateway total is the fallback
            step = None
            if not (telemetry and telemetry[0].steps) and not tail.steps:
                step = hermes_events.usage_step(
                    result.get("usage") or {}, model, live.generation_ms()
                )
            if step:
                entries.insert(0, step)
            if entries:
                self._last_event_at[run_id] = time.monotonic()
            for entry in entries:
                self.events.add(run_id, entry)
            details: dict[str, Any] = {"poll_count": poll_count}
            if step:
                details["num_turns"] = 1
            elif tail.steps:
                details["num_turns"] = tail.steps
            elif telemetry and telemetry[0].steps:
                details["num_turns"] = telemetry[0].steps
            if run_id in self._cancelled:
                outcome = Outcome(
                    "cancelled", output, "cancelled", "Run was cancelled.", None, details
                )
            else:
                failure = hermes_events.classify_failure(result, None)
                if failure is None:
                    outcome = Outcome("completed", output, details=details)
                else:
                    failure_class, code = failure
                    details["failure_class"] = failure_class
                    message = str(result.get("error") or f"Hermes run finished on route {code}.")
                    outcome = Outcome("failed", output, code, message, None, details)
            self._finish(run_id, outcome, None)
        except hermes_run.HermesError as exc:
            self._finish(
                run_id,
                Outcome(
                    "failed",
                    error_code="provider_error",
                    error_message=f"Hermes gateway call failed: {exc}",
                    http_code=exc.http_code,
                ),
                None,
            )
        finally:
            stop_stream.set()  # also ends the telemetry watcher when the start call failed
            # unconditional: the cancel route must never look at a finished run's gateway id,
            # including the HermesError path that returned before this line used to
            self._hermes_runs.pop(run_id, None)

    def _limited(self, cmd: list[str]) -> list[str]:
        """The command under ``prlimit --data``: the claude process and everything a Worker
        starts get MemoryError (a traceback they can act on) instead of an OOM kill when they
        allocate more than the limit."""
        limit = self.settings.proc_data_limit_mb
        prlimit = shutil.which("prlimit") if limit > 0 else None
        if prlimit is None:
            return cmd
        return [prlimit, f"--data={limit * 1024 * 1024}", "--", *cmd]

    def _finish(self, run_id: str, outcome: Outcome, state: StreamState | None) -> None:
        self._cancelled.discard(run_id)
        self._qa_runs.discard(run_id)
        if self._shutting_down and outcome.status == "cancelled":
            outcome.status = "interrupted"
            outcome.error_code = "run_not_found"
            outcome.error_message = (
                "Run was interrupted by a ahawr-runner shutdown; resume the session to continue."
            )
        details = outcome.details
        # Claude Code reports its totals itself; the other engines only per step
        if not details.get("usage"):
            usage = usage_from_steps(self.events.read(run_id)[0])
            if usage:
                details["usage"] = usage
        record = self.store.get_run(run_id) or {}
        claude_session = str(record.get("claude_session_id") or "")
        previous = self.store.session_cost_before(claude_session, run_id)
        api_ms = run_cost(
            details.get("duration_api_ms"),
            self.store.session_total_before(claude_session, run_id, "duration_api_ms"),
        )
        if api_ms is not None:
            details["run_duration_api_ms"] = int(api_ms)
        cost = run_cost(details.get("total_cost_usd"), previous)
        provider_name = str(record.get("provider") or "")
        flat_profile = flat_price_profile(self.settings.flat_price_profiles, provider_name)
        if flat_profile or (provider_name == "local" and self.local_pricing.enabled):
            # what the run would have cost on a cloud model: steps made without
            # thinking at the cheaper model's rates, with thinking at the other's; an engine
            # with a flat profile is priced at that one model
            with contextlib.suppress(Exception):
                local = self.local_pricing.cost_from_events(
                    self.events.directory / f"{run_id}.jsonl", flat_profile=flat_profile
                )
                if local is not None:
                    details["local_cost"] = local
                    cost = local["cost_usd"]
        self.store.update_run(
            run_id,
            status=outcome.status,
            output=outcome.output,
            error_code=outcome.error_code,
            error_message=outcome.error_message,
            http_code=outcome.http_code,
            cost_usd=cost,
            num_turns=details.get("num_turns"),
            context_tokens=state.final_context_tokens() if state else None,
            details=details,
            finished_at=now(),
        )
        if record.get("role") == "qa":
            self.events.add(
                run_id,
                {
                    "kind": "qa_verdict",
                    "role": "qa",
                    "status": outcome.status,
                    "summary": outcome.output[:QA_SUMMARY_CHARS],
                    "cost_usd": cost,
                },
            )
        self.events.add(
            run_id,
            {
                "kind": "end",
                "status": outcome.status,
                "error_code": outcome.error_code,
                "error": outcome.error_message,
                "stderr_tail": str(details.get("stderr_tail") or "")[-STDERR_DETAIL_CHARS:],
            },
        )
        self.events.close(run_id)
        run = self.store.get_run(run_id)
        if run:
            self.store.touch_session(
                run["session_id"], run_id, state.final_context_tokens() if state else None
            )

    async def _stop(self, proc: asyncio.subprocess.Process) -> None:
        """SIGINT ends the turn cleanly (the transcript stays resumable); then SIGTERM and
        SIGKILL go to the whole process group (the CLI runs in its own session), so tool
        processes it started do not outlive it, even when the CLI exited on SIGINT."""
        grace = self.settings.interrupt_grace_seconds
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.send_signal(signal.SIGINT)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), grace)
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if not _group_alive(proc.pid):
                return
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, sig)
            deadline = time.monotonic() + grace
            while _group_alive(proc.pid) and time.monotonic() < deadline:
                await asyncio.sleep(GROUP_POLL_SECONDS)

    async def _terminate_proc(self, run_id: str) -> None:
        """Terminate the run's CLI process tree (SIGINT -> SIGTERM -> SIGKILL with grace)
        and remove it from ``_procs``. No-op when no process was started or it has
        already exited."""
        proc = self._procs.get(run_id)
        if proc is None:
            return
        try:
            await self._stop(proc)
        finally:
            self._procs.pop(run_id, None)
            self._proc_started_at.pop(proc, None)
            self._last_event_at.pop(run_id, None)
            self._cpu_at_event.pop(run_id, None)

    def _qa_overdue(self, run_id: str, proc: asyncio.subprocess.Process) -> bool:
        started = self._proc_started_at.get(proc)
        if run_id not in self._qa_runs or started is None:
            return False
        return time.monotonic() - started > self.settings.qa_max_minutes * 60

    def watchdog_scan(self) -> None:
        cpu_limit = self.settings.watchdog_cpu_seconds
        for run_id, proc in list(self._procs.items()):
            sample = group_sample(proc.pid)
            if sample is None:
                continue
            mark = self._last_event_at.get(run_id, 0.0)
            base = self._cpu_at_event.get(run_id)
            if base is None or base[0] != mark:
                base = (mark, sample.cpu_seconds)
                self._cpu_at_event[run_id] = base
            code = watchdog_verdict(
                sample, base[1], cpu_limit, os.getpid(), cpu_watch=run_id not in self._qa_runs
            )
            if code is None and self._qa_overdue(run_id, proc):
                code = "qa_timeout"
            if code is None:
                continue
            log.warning("watchdog stops run %s (pid %s): %s", run_id, proc.pid, code)
            self._watchdog_codes[run_id] = code
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)

    async def _watchdog_loop(self) -> None:
        scans = 0
        while scans < WATCHDOG_MAX_SCANS:
            scans += 1
            try:
                self.watchdog_scan()
            except Exception:
                log.exception("watchdog scan failed")
            await asyncio.sleep(self.settings.watchdog_interval_seconds)
        log.warning(
            "watchdog loop stopped: reached the bound of %d scans (WATCHDOG_MAX_SCANS)",
            WATCHDOG_MAX_SCANS,
        )

    # --------------------------------------------------------------------------- processes
    def list_processes(self) -> list[dict[str, Any]]:
        """The CLI processes this manager started, from its own ``_procs`` registry (not a
        host process list): pid, age in seconds, the run's session id, the run id and the
        run's status. No environment values and no unmasked command line."""
        procs: list[dict[str, Any]] = []
        for run_id, proc in self._procs.items():
            run = self.store.get_run(run_id) or {}
            procs.append(
                {
                    "pid": proc.pid,
                    "age_seconds": round(
                        time.monotonic() - self._proc_started_at.get(proc, 0.0), 1
                    ),
                    "session_id": str(run.get("session_id") or ""),
                    "run_id": run_id,
                    "status": str(run.get("status") or ""),
                }
            )
        return procs

    async def terminate_pid(self, pid: int) -> dict[str, Any]:
        """Terminate one of the manager's own CLI processes by pid. Refused with
        ``not_found`` (not in the registry), ``not_owned`` (a run of a session this
        manager does not own) and ``run_active`` (the run is queued or running);
        ``terminated`` when the process was stopped. Only the run's session id and
        run id are returned: never the environment or an unmasked command line."""
        entry = None
        for run_id, proc in self._procs.items():
            if proc.pid == pid:
                entry = (run_id, proc)
                break
        if entry is None:
            return {"outcome": "not_found", "pid": pid}
        run_id, proc = entry
        run = self.store.get_run(run_id) or {}
        if self.store.get_session(str(run.get("session_id") or "")) is None:
            return {"outcome": "not_owned", "pid": pid, "run_id": run_id}
        if str(run.get("status") or "") in ("queued", "running"):
            return {"outcome": "run_active", "pid": pid, "run_id": run_id, "status": run["status"]}
        await self._terminate_proc(run_id)
        return {"outcome": "terminated", "pid": pid, "run_id": run_id}

    def get(self, run_id: str) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise RunnerError("run_not_found", f"Run {run_id} not found.", 404)
        if run["status"] == "interrupted":
            # The Run Manager treats run_not_found as "resume the saved session".
            raise RunnerError("run_not_found", run["error_message"], 404)
        return self.public(run)

    def load_runs_by_ids(self, run_ids: list[str]) -> dict[str, Any]:
        """The records of ``run_ids`` and the compaction runs of their sessions, two queries.

        ``{"found": [...], "missing_ids": [...], "compactions": [...]}``: ids with no row, and
        ids of runs the same visibility rule as ``get`` hides (an interrupted run answers 404
        there), go to ``missing_ids``. Both SELECTs carry one placeholder per value, so the
        query count does not grow with the number of ids or of sessions.

        shortcut: the two SELECTs run on the store connection because ``Store`` exposes no
        query for a set of ids; move them into ``Store`` methods when the batch route lands.
        """
        unique_ids = list(dict.fromkeys(run_ids))
        if len(unique_ids) > BATCH_RUN_IDS_MAX:
            raise RunnerError(
                "too_many_ids", f"A batch lookup takes at most {BATCH_RUN_IDS_MAX} run ids.", 400
            )
        if not unique_ids:
            return {"found": [], "missing_ids": [], "compactions": []}
        with self.store._lock:
            rows = self.store._db.execute(
                f"SELECT * FROM runs WHERE run_id IN ({', '.join('?' for _ in unique_ids)}) "
                "ORDER BY created_at, rowid",
                tuple(unique_ids),
            ).fetchall()
        found: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        sessions: list[str] = []
        for row in rows:
            run = _run_row(row)
            if run["status"] == "interrupted":
                # ``get`` answers 404 for an interrupted run, so the batch reports it as missing
                continue
            seen_ids.add(run["run_id"])
            found.append(self.public(run))
            session_id = str(run.get("session_id") or "")
            if session_id and session_id not in sessions:
                sessions.append(session_id)
        missing_ids = [run_id for run_id in unique_ids if run_id not in seen_ids]
        compactions: list[dict[str, Any]] = []
        if sessions:
            with self.store._lock:
                compact_rows = self.store._db.execute(
                    f"SELECT * FROM runs WHERE session_id IN ({', '.join('?' for _ in sessions)}) "
                    "AND kind = 'compact' ORDER BY session_id, created_at, rowid",
                    tuple(sessions),
                ).fetchall()
            for row in compact_rows:
                run = _run_row(row)
                if run["status"] != "interrupted":
                    compactions.append(self.public(run))
        return {"found": found, "missing_ids": missing_ids, "compactions": compactions}

    async def cancel(self, run_id: str) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        if not run:
            raise RunnerError("run_not_found", f"Run {run_id} not found.", 404)
        if run["status"] in ("queued", "running"):
            self._cancelled.add(run_id)
            await self._terminate_proc(run_id)
            gateway_run_id = self._hermes_runs.get(run_id)
            provider = self._provider(str(run.get("provider") or ""))
            # The entry in _hermes_runs only exists when the flag was on and the run started
            # on the hermes dispatch, so this route is the ENGINE=hermes stop path.
            if gateway_run_id and provider is not None and self.settings.hermes_engine_enabled:
                try:
                    await asyncio.to_thread(hermes_run.cancel_run, provider, gateway_run_id)
                except hermes_run.HermesError as exc:
                    log.warning("Hermes cancel dispatch failed for run %s: %s", run_id, exc)
            task = self._tasks.get(run_id)
            if task is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(asyncio.shield(task), TASK_FINISH_WAIT_SECONDS)
        run = self.store.get_run(run_id)
        assert run is not None
        return self.public(run)

    # ------------------------------------------------------------------------- compaction
    async def compact(
        self, session_id: str, mode: str = "", min_tokens: int | None = None, model: str = ""
    ) -> dict[str, Any]:
        mode = mode or self.settings.compact_mode
        threshold = self.settings.compact_min_tokens if min_tokens is None else min_tokens
        body: dict[str, Any] = {
            "session_id": session_id,
            "compression_completed": False,
            "compression_failed": False,
        }

        def skipped(reason: str, **extra: Any) -> dict[str, Any]:
            return {
                **body,
                "status": "skipped",
                "compression_status": "skipped",
                "reason": reason,
                **extra,
            }

        if mode == "off":
            return skipped("compaction_disabled")
        async with self._session_lock:
            if self.store.active_run(session_id):
                return skipped("session_busy")
            session = self.store.get_session(session_id)
            if not session:
                return skipped("session_not_found")
            # Compact with the backend (and model) the session last ran on.
            last = self.store.get_run(session["last_run_id"]) if session["last_run_id"] else None
            provider_name = str((last or {}).get("provider") or "")
            model = model or str((last or {}).get("model") or "")
            provider = self._provider(provider_name)
            codex = provider is not None and provider.engine == "codex"
            if not codex and not transcript_exists(session["claude_session_id"]):
                return skipped("session_not_found")
            if self.settings.retry_fresh_session_for(provider):
                # Fresh-session retry is on: a retry will start a new session, so
                # compacting the old one would be wasted work.
                return skipped("fresh_session_retry")
            if min_tokens is None and provider and provider.compact_min_tokens is not None:
                threshold = provider.compact_min_tokens
            window = None
            if min_tokens is None and provider is not None and provider.context_probe_url:
                # the threshold follows the window llama-server runs the model with now
                window = await asyncio.to_thread(
                    probe_context, provider.context_probe_url, provider.context_probe_key, model
                )
                if window:
                    threshold = resume_compact_threshold(window, provider, threshold)
            tokens = int(session["context_tokens"] or 0)
            if mode == "auto" and tokens < threshold:
                return skipped(
                    "below_threshold", context_tokens=tokens, min_tokens=threshold, window=window
                )
            # Same summary format as auto/manual compaction: the instruction text rides on the
            # /compact command, which Claude Code treats as custom summarization instructions.
            # Only the local provider gets it: other backends keep the stock summarizer.
            if codex:
                # no headless compaction in Codex: a new thread is seeded with the task and digest
                runs = self.store.list_runs(500, session_id=session_id)
                first_input = str(runs[-1]["input"])[:CODEX_HANDOFF_TASK_CHARS] if runs else ""
                head = f"{CODEX_HANDOFF_PREAMBLE}\n\nTASK: {first_input}\n\n"
                budget = self.settings.retry_input_chars - len(head)
                compact_prompt = head + session_digest(self, session_id, budget)["digest"]
            elif (
                self.settings.local_compact_instructions
                and provider is not None
                and provider.isolates_credentials
            ):
                compact_prompt = "/compact " + self.settings.compact_instructions
            else:
                compact_prompt = "/compact"
            run_id = "cmp_" + uuid.uuid4().hex
            self.store.create_run(
                run_id=run_id,
                kind="compact",
                session_id=session_id,
                claude_session_id=session["claude_session_id"],
                role=session["role"],
                model=model,
                provider=provider_name,
                cwd=session["cwd"],
                input=compact_prompt,
                owner_pid=self.owner_pid,
            )
            task = self._launch(
                run_id,
                compact_prompt,
                model,
                session["role"],
                session["claude_session_id"],
                not codex,  # a Codex handoff starts a new thread; Claude compacts in place
                session["cwd"],
                provider_name,
                compact=True,
            )
        await asyncio.shield(task)
        run = self.store.get_run(run_id)
        assert run is not None
        details = run["details"]
        compact = details.get("compact") or {}
        ok = run["status"] == "completed" and details.get("compact_result", "success") == "success"
        return {
            **body,
            "status": "completed" if ok else "failed",
            "compression_status": "completed" if ok else "failed",
            "compression_completed": ok,
            "compression_failed": not ok,
            "run_id": run_id,
            "error": "" if ok else (run["error_message"] or "Compaction failed."),
            "pre_tokens": compact.get("pre_tokens"),
            "post_tokens": compact.get("post_tokens"),
            "context_tokens_before": tokens,
        }
