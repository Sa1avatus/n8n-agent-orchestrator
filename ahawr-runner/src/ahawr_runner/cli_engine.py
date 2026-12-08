"""The cli engine adapter: a provider whose engine is its own CLI binary (docs/opencode-engine.md).

The spec of a run is the provider row of ``provider_templates.json``, read through
``cli_engine_spec.validate_cli_spec`` (T014): the argv template, how the prompt is passed, the
resume flag, the stop signal and its grace, the exit-code table and the output mode. The engine
builds the argv, passes the prompt the spec says, adds the resume flag when the session id is
known, streams stdout into the run event log, and finishes the run record through the manager.
The run row, the event log and the timeout stay with the manager (docs/engine-contract.md,
"cancel"); the engine owns the stop of the process it started, in the process group that child
is spawned in: the signal of the spec, the grace of the spec, then the kill of the group after a
wait bounded by KILL_WAIT_SECONDS, as the group stop of the manager does (runs.py:1136-1142).
``cli_engine_enabled`` (features_defaults.json, off by default) gates the adapter: while the flag
is off the name is never registered and every run keeps the inline branch of ``runs.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from . import opencode_config, opencode_live
from .claude_cli import Outcome
from .claude_engine import STDERR_DETAIL_CHARS, STDERR_TAIL_CHARS, STREAM_LIMIT_BYTES
from .cli_engine_spec import FAILURE_CLASSES, CliSpec, PromptMode, validate_cli_spec
from .codex_config import SHELL_INCLUDE_ONLY
from .config import DEFAULT_MAX_OUTPUT_TOKENS, ProviderProfile, Settings, provider_key
from .context_probe import MIN_TRIGGER_TOKENS, autocompact_trigger
from .engine_events import OTHER, TRANSIENT
from .events import _clip
from .features_config import FEATURE_DEFAULTS
from .opencode_config import (
    CONFIG_FILE_NAME,
    build_opencode_config,
    cleanup_opencode_config,
)
from .provider_api_types import TEMPLATES_PATH, load_templates
from .roles_config import MODEL_SEPARATOR, split_model
from .run_limits import effective_run_limit_seconds
from .run_totals import DSN_ENV as REPORTS_DSN_ENV
from .store import Store

logger = logging.getLogger(__name__)

#: the engine name the provider registry uses for the generic cli engine
# (provider_registry.py:50) and the flag of features_defaults.json that gates this adapter.
CLI_ENGINE_NAME = "cli"
CLI_ENGINE_FLAG = "cli_engine_enabled"
SUCCESS_EXIT_CODE = 0  # the exit code of a run that finished
#: the two kinds of variable a cli spec may declare that the child cannot start without: the base
# URL of the provider and the key the CLI of that provider reads
# (docs/opencode-engine.md, "Base URL, model and API key")
BASE_URL_SUFFIX = "_BASE_URL"
API_KEY_SUFFIX = "_API_KEY"
#: the variable the pinned OpenCode CLI reads the path of its config file from
# (opencode_config.py:4 says the wiring points the child at the file with OPENCODE_CONFIG): the
# flags fixture of tests/fixtures/opencode/ names no config flag of its own, so the file of one
# run reaches its child through the environment of that child
OPENCODE_CONFIG_ENV_VAR = "OPENCODE_CONFIG"
#: what the command line a run records shows in place of the value of a variable the child is
# given, so the key of a provider never lands in the log of the run
REDACTED_VALUE = "<redacted>"
#: the error code of a run whose provider row names a base URL or a key the config does not hold
CONFIG_MISSING_ERROR_CODE = "cli_config_missing"
PUMP_CLOSE_EXTRA_SECONDS = 5  # seconds the stream pumps get after the stop signal to close
CANCEL_POLL_SECONDS = 0.2  # seconds cancel sleeps between each check of the process exit
#: the kill of the child of a run: the whole process group the child was spawned in gets the
# group SIGTERM, then this bounded wait, then the group SIGKILL. shortcut: the two names are
# repeated here rather than imported, because runs.py imports this module and a shared module
# for the group stop does not exist yet; upgrade when one exists.
KILL_WAIT_SECONDS = 3  # seconds the process group has to answer the group SIGTERM
GROUP_POLL_SECONDS = 0.05  # seconds between each check of the group inside that wait

#: the provider row names the spec fields with the words of the provider form
# (docs/opencode-engine.md "Provider template"), ``validate_cli_spec`` reads the spec names.
# shortcut: the row is renamed here; upgrade when provider_templates.json uses the spec names.
TEMPLATE_KEY_ALIASES: dict[str, str] = {
    "prompt_pass": "prompt_mode",
    "stop_grace_seconds": "grace_seconds",
    "mapper": "jsonl_mapper",
}

#: the mapper a jsonl spec names by the module that turns its lines into event entries; the hook
# stays empty until the registration module (engine_builtins.py) fills it at runner start, so a
# spec whose mapper is not registered maps nothing rather than running an unmapped mapper.
Mapper = Callable[..., list[dict[str, Any]]]
JSONL_MAPPERS: dict[str, Mapper] = {}


class CliConfigError(ValueError):
    """A provider row that names the variables its cli child must read but holds no values for.

    The row names the names of the base URL and the key (env_vars of provider_templates.json), and
    the config of the run has neither: the run is refused with the reason, naming each setting that
    is missing, before any process is started."""


class CliEngine:
    """A CLI-engine run as the contract sees it: bind the session id, build the argv of the
    provider spec, run the process, stream its stdout; the manager keeps the run record and the
    timeout, the engine owns the stop of the process it started."""

    def __init__(self, settings: Settings | None = None) -> None:
        """The registry builds the adapter with the settings of the app that asks; the default is
        for the callers that construct it without settings."""
        self._settings = settings or Settings.from_env()
        # shortcut: bind has no store handle in its contract signature, so the adapter opens its
        # store lazily; upgrade when the registry dispatch passes the manager's store.
        self._store: Store | None = None
        #: the process and the spec of every run this instance started and has not finished: cancel
        # signals the process it owns, classify_failure reads the exit table of that spec.
        self._owned: dict[str, tuple[asyncio.subprocess.Process, CliSpec]] = {}
        #: the mapper named by the spec of the run this instance is streaming (map_event's contract
        # signature carries no run id; see the shortcut on map_event).
        self._mapper_name = ""

    def enabled(self) -> bool:
        """The gate of the engine: ``cli_engine_enabled`` of features_defaults.json, off by
        default, so with the flag off nothing changes in the run path."""
        return bool(FEATURE_DEFAULTS.get(CLI_ENGINE_FLAG, {}).get("enabled", False))

    def bind(self, session_id: str, cwd: str, role: str, fresh: bool) -> tuple[str, bool, bool]:
        """(id the run continues, resume?, created?) for a CLI-engine session, the same rules as
        ``codex_run.bind`` (codex_run.py:42-56): the session row holds the runner session id until
        a run captures the engine's session id; only a captured id is resumed and a fresh retry
        never resumes."""
        if self._store is None:
            self._store = Store(self._settings.data_dir / "runner.sqlite")
        store = self._store
        if not session_id:
            session_id = str(uuid.uuid4())
            store.bind_session(session_id, session_id, cwd, role)
            return session_id, False, True
        known = store.get_session(session_id)
        if known is not None and not fresh and known["claude_session_id"] != session_id:
            return str(known["claude_session_id"]), True, False
        store.bind_session(session_id, session_id, cwd, role)
        return session_id, False, known is None

    async def execute(self, manager: Any, run_id: str, request: dict[str, Any]) -> None:
        """The dispatch route of a provider whose engine is ``cli``: the spec of the provider row,
        the argv built from it, the process streamed into the event log, the run record finished
        through the manager."""
        prompt = str(request.get("prompt") or "")
        model = str(request.get("model") or self._settings.default_model)
        role = str(request.get("role") or "")
        cwd = str(request.get("cwd") or "")
        session_id = str(request.get("gateway_session") or "")
        # shortcut: the mission row carries no worktree name yet, so it arrives only in the
        # request; wire it to the board column when one exists.
        worktree = str(request.get("worktree") or "")
        run = manager.store.get_run(run_id) or {}
        provider_name = str(run.get("provider") or getattr(request.get("provider"), "name", ""))
        try:
            profile = manager.provider_profile(provider_name)
            routed = profile.cli_template if profile is not None else ""
            spec = _spec_for_provider(routed or provider_name)
        except ValueError as exc:
            manager._finish(
                run_id,
                Outcome("failed", error_code="cli_spec_invalid", error_message=str(exc)),
                None,
            )
            return
        try:
            #: the model the child reads and the environment it reads the base URL and the key
            # from, both taken from the resolved provider config, never from the request literal
            if profile is not None and routed:
                model = _routed_model(model, profile.name)
            else:
                model = _child_model(model, provider_name)
            env = _child_env(spec, profile, provider_name)
        except CliConfigError as exc:
            manager._finish(
                run_id,
                Outcome(
                    "failed",
                    error_code=CONFIG_MISSING_ERROR_CODE,
                    error_message=str(exc),
                ),
                None,
            )
            return
        self._mapper_name = spec.jsonl_mapper
        timeout_seconds = effective_run_limit_seconds(
            manager.settings.data_dir, role, manager.settings.max_run_seconds
        )
        #: the config file of this run and the variable its child reads it from: a private
        # opencode.json under the directory of the run id (opencode_config.py), never the shared
        # ~/.config/opencode of the host
        config_dir: Path | None = None
        live: opencode_live.LiveServer | None = None
        try:
            #: the build is inside the try so a directory left by a failed write is also removed
            config_dir = _run_config_dir(
                env, model, run_id, _compaction_plan(profile, manager.settings)
            )
            config_path = str(config_dir / CONFIG_FILE_NAME) if config_dir is not None else ""
            with tempfile.TemporaryDirectory(prefix="cli-prompt-") as prompt_dir:
                prompt_path = Path(prompt_dir) / "prompt.txt"
                if spec.prompt_mode == "file":
                    prompt_path.write_text(prompt, encoding="utf-8")
                argv = _argv_of(
                    spec,
                    model=model,
                    cwd=cwd,
                    session=session_id,
                    prompt_file=str(prompt_path),
                    prompt=prompt,
                    worktree=worktree,
                )
                if worktree and spec.worktree_flag and session_id:
                    # _argv_of is what drops the flag; this entry tells the operator why.
                    _store_entry(
                        manager,
                        run_id,
                        {
                            "kind": "notice",
                            "text": (
                                f"worktree {worktree!r} ignored: {argv[0]} refuses "
                                f"{spec.worktree_flag} while it resumes session {session_id}"
                            ),
                        },
                    )
                #: the command line of the run, recorded with the values of the variables the child
                # is given redacted, so the key of the provider never reaches the log
                command = _redacted_command(spec, argv, env)
                logger.info("cli run %s: %s", run_id, command)
                live = await _start_live(manager, run_id, spec, argv, cwd, env, config_path)
                if live is not None:
                    argv = opencode_live.attach_argv(argv, live.port) or argv
                try:
                    proc = await _spawn(
                        manager, argv, cwd, prompt, spec.prompt_mode, env, config_path
                    )
                except OSError as exc:
                    manager._finish(
                        run_id,
                        Outcome(
                            "failed",
                            error_code="cli_unavailable",
                            error_message=f"Cannot start {argv[0]}: {exc}",
                            http_code=503,
                        ),
                        None,
                    )
                    return
                manager._procs[run_id] = proc
                self._owned[run_id] = (proc, spec)
                if role == "qa":
                    manager._qa_runs.add(run_id)
                started_monotonic = time.monotonic()
                timed_out, answer, stderr_chunks, pump_error = await _stream(
                    manager, run_id, proc, spec, timeout_seconds, live
                )
                manager._finish(
                    run_id,
                    _outcome(
                        manager,
                        run_id,
                        spec,
                        proc,
                        answer,
                        stderr_chunks,
                        timed_out,
                        pump_error,
                        started_monotonic,
                        timeout_seconds,
                        command,
                    ),
                    None,
                )
                self._owned.pop(run_id, None)
        finally:
            if live is not None:
                await asyncio.shield(_stop_live(live, spec))
            #: the run's config directory is removed on every exit path of the run: the finished
            # stream, a spawn that failed before the child started, a timeout, a cancelled run and
            # an exception out of any of the calls above all reach this finally
            if config_dir is not None:
                cleanup_opencode_config(config_dir)

    def cancel(self, run_id: str) -> dict[str, Any] | None:
        """Stop the process this engine started for ``run_id``: the signal the spec names, then the
        grace the spec names, then the kill of the whole process group that process runs in, so no
        child of the run outlives it. None for a run this engine owns no process of (a run already
        finished, or one the manager started before this adapter existed).

        shortcut: ``runs.py:1001-1005`` calls cancel through ``asyncio.to_thread``, so the grace is
        waited with a bounded poll on the process exit rather than ``await proc.wait()``; upgrade
        when the dispatch awaits the engine's cancel directly."""
        owned = self._owned.get(run_id)
        if owned is None:
            return None
        proc, spec = owned
        signal_name = spec.stop_signal
        killed = False
        if proc.returncode is None:
            try:
                proc.send_signal(getattr(signal, signal_name))
            except ValueError:
                # send_signal accepts only SIGTERM on Windows, where terminate() is SIGTERM
                proc.terminate()
            deadline = time.monotonic() + spec.grace_seconds
            while proc.returncode is None and time.monotonic() < deadline:
                time.sleep(CANCEL_POLL_SECONDS)
            #: killed is True when the child still ran after the grace of the spec, so it needed the
            # SIGKILL of the group; the group stop runs on every cancel path, also when the child
            # answered the signal inside the grace, since a process of the group outlives the child
            killed = proc.returncode is None
            _stop_group(proc)
        return {
            "run_id": run_id,
            "signal": signal_name,
            "grace_seconds": spec.grace_seconds,
            "killed": killed,
        }

    def map_event(self, raw: Any) -> dict[str, Any] | list[dict[str, Any]] | None:
        """One output line of a CLI run as the entries its spec's mapper produces: a jsonl line
        goes through the mapper the row names, a line the mapper does not recognise yields None so
        the stream keeps reading. A text spec names no mapper, so its lines are not mapped here.

        shortcut: the contract signature of ``map_event`` carries no run id, so the mapper is the
        one of the spec this instance built most recently; upgrade when the dispatch passes the
        run id."""
        mapper = JSONL_MAPPERS.get(self._mapper_name)
        if mapper is None:
            return None
        entries = mapper(raw)
        return entries or None

    def classify_failure(self, result: Any) -> str | None:
        """One of the failure classes of ``engine_events.py`` for a CLI run result, None when the
        result is not a failed run.

        The exit table of the run's spec is the source: ``_outcome`` looked the exit code up there
        and recorded the class in the details of the result, and a run this engine still owns is
        read against its spec directly. A code the table names no class for, and a result that
        carries no exit code at all, are ``other``: the fallback class ``engine_events.py`` uses
        for an unmapped code (docs/opencode-engine.md, "Failure classes"; that module defines the
        four classes and no classifier of its own)."""
        if isinstance(result, Outcome):
            status, details, run_id = result.status, result.details, ""
        elif isinstance(result, dict):
            status = str(result.get("status") or "")
            raw_details = result.get("details")
            details = raw_details if isinstance(raw_details, dict) else {}
            run_id = str(result.get("run_id") or "")
        else:
            return None
        if status != "failed":
            return None
        recorded = details.get("failure_class")
        if isinstance(recorded, str) and recorded in FAILURE_CLASSES:
            return recorded
        owned = self._owned.get(run_id)
        exit_code = details.get("exit_code")
        if owned is not None and isinstance(exit_code, int):
            return owned[1].exit_codes.get(exit_code, OTHER)
        return OTHER


def _spec_for_provider(provider_name: str) -> CliSpec:
    """The cli spec of the run's provider: the template row of the same name whose engine is
    ``cli``. A provider with no such row has no spec, and the run fails with the reason."""
    key = provider_key(provider_name)
    for row in load_templates():
        row_name = str(row.get("name") or "")
        if str(row.get("engine") or "") == CLI_ENGINE_NAME and provider_key(row_name) == key:
            return spec_of_row(row)
    raise ValueError(
        f"provider {provider_name!r} has no {CLI_ENGINE_NAME} spec in {TEMPLATES_PATH.name}"
    )


def _child_env(
    spec: CliSpec, profile: ProviderProfile | None, provider_name: str
) -> dict[str, str] | None:
    #: the environment of the cli child: the shell basics of the container plus every variable
    # the spec names, each one read from the run's provider profile (docs/opencode-engine.md,
    # "Base URL, model and API key"). None when the spec names no variable, which keeps the
    # spawn of a row without env_vars exactly as it is today.
    #: a base URL or a key the row names but the config holds nothing for is a configuration
    # error, not an empty default: the child of such a row cannot reach the provider, so the run
    # is refused before it is started.
    if not spec.env_vars:
        return None
    env = {name: os.environ[name] for name in SHELL_INCLUDE_ONLY if name in os.environ}
    profile_env = profile.env if profile is not None else {}
    missing: list[str] = []
    for name in spec.env_vars:
        #: the base URL, the API key and the model of the profile, under the names the binary
        # reads; a name of neither kind (a model, an engine switch) stays optional, the registry
        # fills only the two kinds it can (provider_registry._cli_env_from_vars).
        value = profile_env.get(name, "")
        if value:
            env[name] = value
        elif name.endswith(BASE_URL_SUFFIX):
            missing.append(f"{name}: the provider row has no base_url")
        elif name.endswith(API_KEY_SUFFIX):
            missing.append(f"{name}: no key is stored for the provider")
    if missing:
        raise CliConfigError(
            f"provider {provider_name!r} is missing configuration for its {CLI_ENGINE_NAME} "
            f"child: " + "; ".join(missing)
        )
    return env


def _child_model(model: str, provider_name: str) -> str:
    """The model the child gets: the provider of the run and the model of the config joined by the
    separator of roles_config.py, the "provider/model" format the CLI of OpenCode reads
    (docs/opencode-engine.md, "Base URL, model and API key"). A model that already names a
    provider keeps it; a model with no model name or a run with no provider is refused, so a child
    is never started with an empty provider part of the pair."""
    provider, name = split_model(model)
    #: roles_config.split_model puts a model written without the separator in the provider part of
    # the pair: a name with no provider is the model name, and the run's provider is the only one
    # the pair can mean for the child
    if MODEL_SEPARATOR not in model:
        provider, name = "", model
    provider = provider or provider_name
    if not provider or not name:
        raise CliConfigError(
            f"provider {provider_name!r}: model {model!r} is not a "
            f"provider{MODEL_SEPARATOR}model pair, the {CLI_ENGINE_NAME} child needs one"
        )
    return f"{provider}{MODEL_SEPARATOR}{name}"


def _routed_model(model: str, server: str) -> str:
    """``server/model`` for a routed run: the model may hold the separator itself
    (``qwen/qwen3``), the provider part is always the server of the route."""
    if not model:
        raise CliConfigError(f"provider {server!r}: the run names no model")
    prefix = server + MODEL_SEPARATOR
    return model if model.startswith(prefix) else prefix + model


def _compaction_plan(
    profile: ProviderProfile | None, settings: Settings
) -> opencode_config.CompactionPlan | None:
    """OpenCode compacts by the rule of the other engines: the window the provider row stores
    (window_env puts it in CLAUDE_CODE_AUTO_COMPACT_WINDOW) and the trigger of
    context_probe.autocompact_trigger; the summary sections are the runner's compact instructions.
    None when the provider has no stored window: OpenCode then keeps its own defaults."""
    raw = profile.env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW", "") if profile is not None else ""
    if profile is None or not raw.isdigit() or int(raw) <= 0:
        return None
    window = int(raw)
    trigger = autocompact_trigger(window, profile)
    if trigger < MIN_TRIGGER_TOKENS:
        return None
    use_prompt = settings.local_compact_instructions and profile.isolates_credentials
    return opencode_config.CompactionPlan(
        window_tokens=window,
        output_tokens=profile.max_output_tokens or DEFAULT_MAX_OUTPUT_TOKENS,
        reserved_tokens=window - trigger,
        prompt=settings.compact_instructions if use_prompt else "",
    )


def _run_config_dir(
    env: dict[str, str] | None,
    model: str,
    run_id: str,
    compaction: opencode_config.CompactionPlan | None = None,
) -> Path | None:
    """The private config directory of this run's child, keyed by the run id under a temp root
    (opencode_config.py:config_dir_for_run), never the shared ``~/.config/opencode`` of the host.
    None when the row names no variables at all: a row without env_vars has no base URL or key to
    isolate, and its child keeps the environment it inherited. The provider entry of the file names
    the provider of the run, the base URL the child was given, and the variable holding the key
    (opencode_config.py:build_opencode_config writes the name, never the value)."""
    if env is None:
        return None
    base_url_env = next((name for name in env if name.endswith(BASE_URL_SUFFIX)), "")
    api_key_env = next((name for name in env if name.endswith(API_KEY_SUFFIX)), "")
    #: shortcut: a row that names neither kind of variable has nothing provider-specific to isolate;
    #: upgrade when a template row ships config fields of its own
    if not base_url_env or not api_key_env:
        return None
    provider_id, _ = split_model(model)
    return build_opencode_config(
        run_id, provider_id, env[base_url_env], model, api_key_env, compaction=compaction
    )


def _redacted_command(spec: CliSpec, argv: list[str], env: dict[str, str] | None) -> str:
    """The command line a run records: the argv of the run, then each name the child is given with
    REDACTED_VALUE in place of its value, so the key and the base URL of a provider never land in
    the log of the run or in its stored details."""
    parts = list(argv)
    for name in spec.env_vars:
        if name in (env or {}):
            parts.append(f"{name}={REDACTED_VALUE}")
    return " ".join(parts)


def spec_of_row(row: Mapping[str, Any]) -> CliSpec:
    """One provider row as the validator sees it: the field names of the form renamed to the spec
    names, and the exit table narrowed to the failure classes of ``engine_events.py``. The
    registry uses it to refuse a saved row whose spec is invalid (provider_registry.py)."""
    config: dict[str, Any] = {
        TEMPLATE_KEY_ALIASES.get(key, key): value for key, value in row.items()
    }
    config["exit_codes"] = _failure_exit_codes(row.get("exit_codes"))
    if config.get("output_mode") != "jsonl":
        # the row names the OpenCode mapper even for plain-text output (provider_templates.json);
        # validate_cli_spec accepts a mapper only when the output mode is jsonl, so a text row
        # keeps the mapper out of the spec it validates
        config.pop("jsonl_mapper", None)
    return validate_cli_spec(config)


def _failure_exit_codes(value: Any) -> dict[int, str]:
    """The exit codes of a row that name a failure class. Code 0 is the success exit and belongs to
    no failure table; a code a row words "success" or "cancelled" is not one of the failure classes
    of ``engine_events.py``, so it gets the class of every other code (docs/opencode-engine.md:
    an unmapped code is other, and a cancelled run is decided before the table is read)."""
    codes: dict[int, str] = {}
    for key, raw_class in (value or {}).items():
        code = int(key) if isinstance(key, str) and key.isdigit() else key
        if not isinstance(code, int) or isinstance(code, bool) or code == SUCCESS_EXIT_CODE:
            continue
        known = raw_class if isinstance(raw_class, str) and raw_class in FAILURE_CLASSES else OTHER
        codes[code] = known
    return codes


def _argv_of(
    spec: CliSpec,
    *,
    model: str,
    cwd: str,
    session: str,
    prompt_file: str,
    prompt: str,
    worktree: str = "",
) -> list[str]:
    """The argv template with its placeholders filled by this run, plus the resume flag of the
    spec when the run continues a session the bind captured. A resume flag of several items
    ("--session {session}") is split into its own argv items. An "argument" spec takes the prompt
    as the last argv item: the argv template cannot hold it, the only prompt placeholder is
    {prompt_file}. A worktree the run asks for is passed as the spec's worktree flag followed by
    the name; a resumed run gets no worktree item at all, because OpenCode refuses "-w" together
    with "--continue" or "--session" (docs/opencode-engine.md, "Worktree")."""
    values = {"model": model, "cwd": cwd, "session": session, "prompt_file": prompt_file}
    argv = [item.format(**values) for item in spec.argv]
    # shortcut: flags.txt names no session flag; the runner id resumes. Upgrade on a captured run.
    resumed = bool(session)
    if worktree and spec.worktree_flag and not resumed:
        argv.extend((spec.worktree_flag, worktree))
    if resumed:
        argv.extend(spec.resume_flag.format(**values).split())
    if spec.prompt_mode == "argument":
        argv.append(prompt)
    return argv


async def _spawn(
    manager: Any,
    argv: list[str],
    cwd: str,
    prompt: str,
    prompt_mode: PromptMode,
    env: dict[str, str] | None = None,
    config_path: str = "",
) -> asyncio.subprocess.Process:
    """The CLI child under the manager's ``prlimit`` wrapper, with the prompt passed the way the
    spec says. The child is started in its own session so its process group is its own pid and the
    engine's stop reaches every process the child started (_stop_group); on a host without
    ``killpg`` the stop falls back to the process itself. ``env`` None means the child keeps the
    environment it inherits. ``config_path``
    is the ``opencode.json`` of this run alone, added to env as OPENCODE_CONFIG so the child reads
    its own config instead of the shared one; the engines of other providers call this spawn
    without it."""
    if config_path and env is not None:
        env = {**env, OPENCODE_CONFIG_ENV_VAR: config_path}
    if env is None and REPORTS_DSN_ENV in os.environ:
        # the reporting database is the runner's own: an agent does not inherit it
        env = {name: value for name, value in os.environ.items() if name != REPORTS_DSN_ENV}
    stdin = asyncio.subprocess.PIPE if prompt_mode == "stdin" else asyncio.subprocess.DEVNULL
    proc = await asyncio.create_subprocess_exec(
        *manager._limited(argv),
        cwd=cwd or None,
        env=env,
        stdin=stdin,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=STREAM_LIMIT_BYTES,
        # the child gets its own process group, as the inline children of the manager do
        # (runs.py:775), so the engine's kill of the group reaches the tools it spawns
        start_new_session=True,
    )
    if prompt_mode == "stdin" and proc.stdin is not None:
        proc.stdin.write(prompt.encode("utf-8"))
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            await proc.stdin.drain()
        proc.stdin.close()
    return proc


async def _stream(
    manager: Any,
    run_id: str,
    proc: asyncio.subprocess.Process,
    spec: CliSpec,
    timeout_seconds: int,
    live: opencode_live.LiveServer | None = None,
) -> tuple[bool, str, list[bytes], Exception | None]:
    """Read the process to its end, bounded by the process exit and by the run timeout: the stdout
    of a text run is collected into one final entry, the stdout of a jsonl run goes line by line
    through the mapper. Returns (timed_out, answer text, stderr chunks, stream failure); the
    answer is the stdout of a text run and the result entry of a jsonl run."""
    stdout_parts: list[str] = []
    result_parts: list[str] = []
    text_parts: list[str] = []
    stderr_chunks: list[bytes] = []
    timed_out = False
    pump_error: Exception | None = None

    async def pump_stdout() -> None:
        if proc.stdout is None:
            return
        if spec.output_mode == "text":
            async for raw in proc.stdout:
                stdout_parts.append(raw.decode("utf-8", "replace"))
            return
        mapper = JSONL_MAPPERS.get(spec.jsonl_mapper)
        if mapper is None:
            raise ValueError(
                f"cli spec jsonl_mapper {spec.jsonl_mapper!r} is not one of "
                f"{', '.join(sorted(JSONL_MAPPERS))}"
            )
        step_number = 1

        def store_line(line: str) -> None:
            nonlocal step_number
            for entry in mapper(line, step_number):
                kind = str(entry.get("kind") or "")
                if kind == "step":
                    step_number = int(entry.get("step") or step_number) + 1
                elif kind == "result":
                    result_parts.append(str(entry.get("text") or ""))
                elif kind == "text":
                    text_parts.append(str(entry.get("text") or ""))
                _store_entry(manager, run_id, entry)

        async for raw in proc.stdout:
            # the line of a stream carries its trailing newline; the mapper reads a JSON line and
            # a plain text line the same way, so the entry text stored is the line without it
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            if live is not None:
                live.log.note_line(line)
            store_line(line)
        if live is not None:
            #: an attached run leaves at idle and drops its last parts: the stream has them
            for late in await live.late_lines():
                store_line(late)

    async def pump_stderr() -> None:
        if proc.stderr is None:
            return
        async for raw in proc.stderr:
            stderr_chunks.append(raw)
            while sum(map(len, stderr_chunks)) > STDERR_TAIL_CHARS and len(stderr_chunks) > 1:
                stderr_chunks.pop(0)

    pumps = asyncio.gather(pump_stdout(), pump_stderr(), proc.wait())
    try:
        await asyncio.wait_for(asyncio.shield(pumps), timeout_seconds)
    except TimeoutError:
        timed_out = True
        await _stop_process(proc, spec)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(pumps, spec.grace_seconds + PUMP_CLOSE_EXTRA_SECONDS)
    except Exception as exc:  # a stream failure must still finish the run record
        pump_error = exc
        await _stop_process(proc, spec)
    finally:
        # every exit path stops the process with the spec's own signal, so no CLI outlives the run
        await asyncio.shield(_stop_process(proc, spec))
    if spec.output_mode == "text":
        answer = "".join(stdout_parts)
    else:
        # a jsonl run answers with its result entry; a run whose mapper produced no result entry
        # answers with the assistant text it produced, so the run record is never empty
        answer = "".join(result_parts) or "".join(text_parts)
    if spec.output_mode == "text" and answer:
        _store_entry(manager, run_id, {"kind": "text", "text": _clip(answer)})
        _store_entry(
            manager,
            run_id,
            {
                "kind": "result",
                "subtype": "success" if proc.returncode == SUCCESS_EXIT_CODE else "error",
                "is_error": proc.returncode != SUCCESS_EXIT_CODE,
                "text": _clip(answer),
            },
        )
    return timed_out, answer, stderr_chunks, pump_error


def _group_alive(pgid: int) -> bool:
    """Is the process group ``pgid`` still there: signal 0 checks without sending anything.
    shortcut: this mirrors ``runs.py:105-110``, which this module cannot import without the
    cycle the contract forbids (runs.py imports cli_engine); upgrade when the check moves to a
    module both engines can import."""
    try:
        os.killpg(pgid, 0)
    except OSError:
        return False
    return True


def _stop_group(proc: asyncio.subprocess.Process) -> None:
    """The kill of a run's child and every process in its group (_spawn starts the child in its own
    session, so the group is the child's own pid): the group SIGTERM, then the bounded wait of
    KILL_WAIT_SECONDS polled every GROUP_POLL_SECONDS, then the group SIGKILL, then the kill of the
    process itself. A host without ``killpg``, and a group already gone, stop at the process kill.
    shortcut: on the Windows host the kill reaches the process alone; upgrade when a group stop
    exists there."""
    if os.name == "posix" and _group_alive(proc.pid):
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGTERM)
        deadline = time.monotonic() + KILL_WAIT_SECONDS
        while _group_alive(proc.pid) and time.monotonic() < deadline:
            time.sleep(GROUP_POLL_SECONDS)
        if _group_alive(proc.pid):
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError, OSError):
            proc.kill()


async def _stop_process(proc: asyncio.subprocess.Process, spec: CliSpec) -> None:
    """The engine's own stop, in place of the manager's group signal: the spec's signal, then the
    spec's grace, then the kill of the whole process group. ``validate_cli_spec`` already restricts
    the signal name."""
    if proc.returncode is None:
        try:
            proc.send_signal(getattr(signal, spec.stop_signal))
        except ValueError:
            # subprocess.send_signal accepts only SIGTERM on Windows; terminate() is SIGTERM there
            proc.terminate()
        #: the wait of the child is bounded by the grace of the spec, the group wait below by
        # KILL_WAIT_SECONDS, so a stopped run ends within grace_seconds + KILL_WAIT_SECONDS
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), spec.grace_seconds)
    #: the group stop runs on every stop path, also when the child answered the signal inside the
    # grace: a process the child started in the same group outlives the child without it. The wait
    # runs in a thread so it never blocks the event loop that still reads the pumps of the run.
    await asyncio.to_thread(_stop_group, proc)


async def _start_live(
    manager: Any,
    run_id: str,
    spec: CliSpec,
    argv: list[str],
    cwd: str,
    env: dict[str, str] | None,
    config_path: str,
) -> opencode_live.LiveServer | None:
    """The server that gives an OpenCode run its token-by-token live view (opencode_live.py), or
    None: the flag is off, the argv is not an ``opencode run``, or the server did not start (the
    run then goes on without it and the entry says so)."""
    if not opencode_live.enabled() or opencode_live.attach_argv(argv, 0) is None:
        return None
    server_env = env
    if config_path and env is not None:
        server_env = {**env, OPENCODE_CONFIG_ENV_VAR: config_path}

    async def spawn(serve: list[str]) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            *manager._limited(serve),
            cwd=cwd or None,
            env=server_env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )

    def emit(kind: str, fields: dict[str, Any]) -> None:
        event = {"type": "stream_event", "event": {"type": kind, **fields}}
        manager.events.feed_live(run_id, event)

    live = opencode_live.LiveServer(emit)
    if await live.start(spawn, argv[0]):
        return live
    await _stop_live(live, spec)
    _store_entry(
        manager,
        run_id,
        {"kind": "notice", "text": "live token stream unavailable: the OpenCode server is down"},
    )
    return None


async def _stop_live(live: opencode_live.LiveServer, spec: CliSpec) -> None:
    """Stop following the stream, then the server of the run with the stop of the engine."""
    await live.stop_following()
    if live.proc is not None:
        await _stop_process(live.proc, spec)


def _store_entry(manager: Any, run_id: str, entry: dict[str, Any]) -> None:
    """One runner entry in the run's event log, and the event stamp the watchdog reads (as
    codex_run.py:265-266 does for its entries)."""
    manager._last_event_at[run_id] = time.monotonic()
    manager.events.add(run_id, entry)


def _outcome(
    manager: Any,
    run_id: str,
    spec: CliSpec,
    proc: asyncio.subprocess.Process,
    answer: str,
    stderr_chunks: list[bytes],
    timed_out: bool,
    pump_error: Exception | None,
    started_monotonic: float,
    timeout_seconds: int,
    command: str = "",
) -> Outcome:
    """The Outcome of a finished CLI process: cancelled when the manager stopped it on request,
    timeout when the run limit was hit, success on exit 0, otherwise the failure class of the
    spec's exit table (an unmapped code is other, docs/opencode-engine.md)."""
    stderr = b"".join(stderr_chunks).decode("utf-8", "replace")[-STDERR_TAIL_CHARS:]
    details: dict[str, Any] = {
        "duration_ms": int((time.monotonic() - started_monotonic) * 1000),
        "exit_code": proc.returncode,
    }
    #: the command line the run was started with, with the values of the variables the child got
    # redacted by _redacted_command so no key of a provider lands in the stored record
    if command:
        details["command"] = command
    if stderr.strip():
        details["stderr_tail"] = stderr[-STDERR_DETAIL_CHARS:]
    if run_id in manager._cancelled:
        return Outcome(
            "cancelled", output=answer, error_code="cancelled", details=details
        )
    if pump_error is not None:
        details["failure_class"] = OTHER
        return Outcome(
            "failed",
            output=answer,
            error_code="cli_error",
            error_message=f"Reading {spec.argv[0]} output failed: {pump_error!r}",
            details=details,
        )
    if timed_out:
        details["failure_class"] = TRANSIENT
        return Outcome(
            "failed",
            output=answer,
            error_code="timeout",
            error_message=(
                f"{spec.argv[0]} ran longer than {timeout_seconds} seconds and was stopped"
            ),
            details=details,
        )
    exit_code = proc.returncode
    if exit_code == SUCCESS_EXIT_CODE:
        return Outcome("completed", output=answer, details=details)
    # a process killed by a signal has no exit code; the table has no key for it, so every such
    # run gets the failure class of an unmapped code
    details["failure_class"] = spec.exit_codes.get(exit_code if exit_code is not None else 1, OTHER)
    reason = "was stopped by a signal" if exit_code is None else f"exited with code {exit_code}"
    return Outcome(
        "failed",
        output=answer,
        error_code="cli_error",
        error_message=f"{spec.argv[0]} {reason}",
        details=details,
    )
