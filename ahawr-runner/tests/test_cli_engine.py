"""Behaviour tests of the generic cli engine (T032).

The child of a cli run is a real ``sys.executable`` command, so no engine binary is needed: one
test pins the argv and the resume flag built from the provider spec, the three prompt-pass modes,
the line-by-line streaming of a jsonl output through the mapper, the failure class the exit table
gives, the stop of a run over its time limit, a cancelled run, and the refusal of a provider with
no cli spec. The provider row is injected, so each test names the argv, the prompt mode, the exit
table and the mapper it checks. The three contract operations the adapter adds (T033) are tested
directly: cancel against a stub child that answers or ignores the stop signal, classify_failure
against the recorded exit class and the exit table of a run the engine owns, map_event against the
mapper of a spec. The contract of a run against the fake CLI of fixtures/fake_cli_engine.py: the
output of a text run is in the run events, the lines of a jsonl run go through the mapper the row
names, and a resumed run puts the resume flag of its spec and the session id in the argv. The
engine-contract tests add the gate of the start-up registry (with the cli flag off the registry
names claude, codex and hermes only), every code of a four-entry exit table and the fallback of an
unlisted code, and cancel against a real sleeping child stopped by the signal of its spec inside
the grace of its spec. The group tests cover both shapes of a stopped run: a child that answers no
stop signal at all, and a child that answers the signal of its spec while a process of its group
keeps running. Cancel and the timeout kill the whole group of both, so the grandchild each started
in that group does not outlive the run. The lifecycle tests of T027 drive a run that is live to the
cancel the manager asks for, and check on the cancel, the timeout and the failure of a run that the
config of that run is gone and the status of the record is one the record can store.
"""

from __future__ import annotations

import asyncio
import json
import logging
import signal
import sys
import time
from asyncio.subprocess import Process
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from ahawr_runner import board_api, cli_engine
from ahawr_runner.claude_cli import Outcome
from ahawr_runner.cli_engine import (
    CANCEL_POLL_SECONDS,
    CLI_ENGINE_FLAG,
    CONFIG_MISSING_ERROR_CODE,
    JSONL_MAPPERS,
    KILL_WAIT_SECONDS,
    OPENCODE_CONFIG_ENV_VAR,
    REDACTED_VALUE,
    CliConfigError,
    CliEngine,
    _argv_of,
    _child_env,
    _child_model,
    _redacted_command,
    _run_config_dir,
    _spawn,
    _spec_for_provider,
)
from ahawr_runner.cli_engine_spec import CliSpec
from ahawr_runner.codex_config import SHELL_INCLUDE_ONLY
from ahawr_runner.config import CREDENTIAL_VARS, ProviderProfile, Settings, provider_key
from ahawr_runner.engine_builtins import register_builtin_engines
from ahawr_runner.engine_contract import UnknownEngineError, engine_for, registered_engine_names
from ahawr_runner.engine_events import CONTEXT_OVERFLOW, OTHER, PERMANENT, TRANSIENT
from ahawr_runner.events import EventLog
from ahawr_runner.features_config import FEATURE_DEFAULTS
from ahawr_runner.opencode_config import (
    CONFIG_FILE_NAME,
    cleanup_opencode_config,
    config_dir_for_run,
)
from ahawr_runner.opencode_events import map_event as opencode_map_event
from ahawr_runner.provider_api_types import load_templates
from ahawr_runner.store import Store

from .test_engine_contract import empty_registry

# pytest resolves a fixture by the parameter name, so the imported fixture gets bound under the
# name these tests take instead of shadowing the import (test_mission_dependencies.py:67-69).
engine_contract_registry = empty_registry

RUN_ID = "cli-engine-run"
#: the child code prints every argv item it was given and the content of every argv item that is a
#: readable file, so one run shows the filled placeholders, the resume flag and the passed prompt
ECHO_CODE = (
    "import pathlib, sys; args = sys.argv[1:]; "
    "print('ARGV:', ' '.join(args)); "
    "print(*[('FILE:' + pathlib.Path(p).read_text()) for p in args if pathlib.Path(p).is_file()])"
)
#: a cli spec argv cannot contain braces: validate_cli_spec treats every {...} as a placeholder,
#: so a jsonl child reads its payload from a file named in the argv instead of carrying JSON there
READ_FILE_CODE = "import sys; sys.stdout.write(open(sys.argv[1]).read())"
#: the child of the provider-env tests: every argv item it gets is the name of an environment
# variable, and it prints the value that name holds in the child environment (empty when absent)
ENV_CODE = "import os, sys; print(' '.join(os.environ.get(name, '') for name in sys.argv[1:]))"
ENV_NAMES = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "MODEL")
#: the child of the env tests that keep the mapper of the row in the path: argv is the names the row
#: declares, and the answer it writes is one jsonl result event carrying their values, so the run
#: still answers through the mapper the row names. Braces cannot stand in the code: a cli spec
#: treats every {...} of an argv item as a placeholder (cli_engine_spec.py)
ENV_EVENT_CODE = (
    "import json, os, sys; "
    "print(json.dumps(dict(type='result', text=' '.join("
    "os.environ.get(name, '') for name in sys.argv[1:]))))"
)
#: the child that writes its own argv to stderr, so a guard test reads the stderr a run captured
STDERR_ARGV_CODE = "import sys; print(*sys.argv[1:], file=sys.stderr)"
#: the child of the secret-absence guard: it names which of the variables the row declared it can
#: see, never a value of one, so the answer of that run carries no copy of the key either
ENV_PRESENT_CODE = (
    "import json, os, sys; "
    "print(json.dumps(dict(type='result', text=','.join("
    "name for name in sys.argv[1:] if name in os.environ))))"
)
#: the child of the refusal tests: it prints this marker whatever its argv is, so the absence of the
#: marker in the output of a run says the engine stopped before it spawned the child
SPAWN_MARKER = "child spawned"
SPAWN_MARKER_CODE = f"print({SPAWN_MARKER!r})"
#: the values a provider profile holds for those names, fake by construction
PROFILE_VALUES = {
    "OPENAI_API_KEY": "sk-fake-profile-key",
    "OPENAI_BASE_URL": "https://fake-profile.test/v1",
    "MODEL": "fake/model",
}
#: the fixture provider mirroring the OpenCode CLI the operator runs against their own engine: the
# shipped row of provider_templates.json with env_vars added (docs/opencode-engine.md, "Provider
# template"); the name is a fixture, not a provider the board offers
OPENCODESTRATA = "opencodestrata"
#: the child of the child-env tests: argv[1] is the comma-separated names it reports, every argv
# item after it is an item the engine built, so one run shows the environment and the filled
# {model} and {prompt_file} placeholders at once
#: one line per argv item, the shape _echoed_argv of this file compares item for item
ENV_AND_ARGV_CODE = (
    "import os, sys; "
    "names = sys.argv[1].split(','); tail = sys.argv[2:]; "
    "print('ENV:', ' '.join(os.environ.get(name, '') for name in names)); "
    "print(*tail, sep='\\n')"
)
#: the child that reports WHICH variables reach it, printing the names only: a test that checks the
# environment of a child never writes out the value of a variable
REPORT_ENV_NAMES_CODE = "import os; print('\\n'.join(sorted(os.environ)))"
#: the child of the per-run config tests: it prints the path OPENCODE_CONFIG points at, then the
#: content of that file, so one run shows where the run's own config is and what it holds
CONFIG_REPORT_CODE = (
    "import os, pathlib; path = os.environ.get('OPENCODE_CONFIG', ''); "
    "print('CONFIG_PATH:', path); "
    "print('CONFIG_TEXT:', pathlib.Path(path).read_text() if path else 'MISSING')"
)
#: seconds the children of the parallel-isolation test wait before they report: the report of each
# child happens while the other child is still sleeping, so both run directories are alive when
# both children list them
PARALLEL_REPORT_SECONDS = 1.0  # seconds before a child lists the config directories of the runs
#: seconds a child of the parallel-isolation test stays alive after it has reported, so neither run
# can remove its directory before the other one has read it
PARALLEL_ALIVE_SECONDS = 3.0  # seconds the parallel children live past their report
#: the child of the parallel-isolation test: it reports the config path its run handed it, then the
# run directories under the config root, so one run shows that two runs of one row hold two
# separate directories at the same time
PARALLEL_CONFIG_REPORT_CODE = (
    "import os, pathlib, time; "
    "config = os.environ.get('OPENCODE_CONFIG', ''); "
    "root = pathlib.Path(config).parent.parent; "
    f"time.sleep({PARALLEL_REPORT_SECONDS}); "
    "print('CONFIG_PATH:', config); "
    "print('RUN_DIRS:', ' '.join(sorted(p.name for p in root.iterdir() if p.is_dir()))); "
    f"time.sleep({PARALLEL_ALIVE_SECONDS})"
)
#: names CPython itself puts into the environment of a child it spawns with an explicit env dict;
#: shortcut: LC_CTYPE only, upgrade if the Python of the image starts copying more names
CPYTHON_ADDED_ENV_NAMES = frozenset({"LC_CTYPE"})
#: the stand-in cli binary the contract runs of this file execute: modes text, jsonl, argv
FAKE_CLI = Path(__file__).with_name("fixtures") / "fake_cli_engine.py"
#: the stand-in OpenCode CLI: it replays fixtures/opencode/run_json.jsonl and exits 143 on SIGTERM
FAKE_OPENCODE = Path(__file__).with_name("fixtures") / "opencode" / "fake_opencode.py"
#: the stream the fake replays: a synthetic stand-in of OpenCode output, staged by the operator
# when the recorded run arrives (docs/opencode-engine.md, "Evidence still needed")
OPENCODE_STREAM = Path(__file__).with_name("fixtures") / "opencode" / "run_json.jsonl"
#: the answer the fake CLI prints for the prompt every contract run passes through stdin
FAKE_ANSWER = "fake-cli: hello there"
#: a prompt carrying the characters a shell would expand if the engine ever joined its argv into
#: one command string: a single quote, a double quote, a dollar sign, a command substitution, a
#: backtick and an arithmetic expansion
SHELLISH_PROMPT = "don't \"$HOME\" $(id) `id` $((1+1))"
#: the characters that say an argv item was built by a shell rather than by the engine
SHELL_META_CHARS = ("$", "`", "'", "\"", ";", "|", "&")
#: the dummy value a guard test stages as the API key of the provider: the guard asserts this marker
#: reaches the environment of the child and nothing the run records about itself
DUMMY_KEY_VALUE = "sk-dummy-secret-marker"
#: the fake OpenCode child answers SIGTERM with the shell exit code 143; a child stopped through the
#: Windows terminate() path (cli_engine.py:201-203) never runs its signal handler, so the 143 of the
#: stopped child and the exit code of the run cannot be read there
POSIX_SIGTERM_REASON = "the fake OpenCode CLI answers SIGTERM with the POSIX shell exit code 143"
#: bound of the poll that waits for the child of a real run to be registered (spawn takes ms)
OWNED_WAIT_SECONDS = 5.0  # seconds the engine has to put the process into its owned map
#: bound of the poll that waits for the group of a stopped run to be gone: the grace these specs
# name (1 second), plus the kill wait the engine bounds, plus one second of slack
GROUP_STOP_WAIT_SECONDS = 1 + KILL_WAIT_SECONDS + 1  # grace_seconds + kill wait + slack seconds
#: the child of the group-kill tests: it answers no stop signal and starts a grandchild in its own
# process group that answers no stop signal either, so only a kill of the group ends both
GROUP_CHILD_CODE = (
    "import signal, subprocess, sys, time; "
    "signal.signal(signal.SIGTERM, lambda sign, frame: None); "
    "grand = subprocess.Popen([sys.executable, '-c', "
    "'import signal, time\\n"
    "signal.signal(signal.SIGTERM, lambda sign, frame: None)\\n"
    "while True: time.sleep(0.2)']); "
    "print(grand.pid, flush=True); time.sleep(60)"
)
#: the child of the tests where the child ANSWERS the stop signal: it exits with the POSIX code 143
# on SIGTERM inside the grace, while the grandchild it started in the same process group traps
# SIGTERM and keeps running, so only the kill of the group reaches it. signal.pause() waits for the
# signal instead of a long sleep, whose handler CPython runs only after the sleep ends, and the
# grandchild gets DEVNULL for stdout and stderr so it holds no pipe of the run: the stream pumps
# and proc.wait() end when the child exits, not when the grandchild dies.
GROUP_CHILD_ANSWERING_CODE = (
    "import signal, subprocess, sys, time; "
    "signal.signal(signal.SIGTERM, lambda sign, frame: sys.exit(143)); "
    "grand = subprocess.Popen([sys.executable, '-c', "
    "'import signal, time\\n"
    "signal.signal(signal.SIGTERM, lambda sign, frame: None)\\n"
    "while True: time.sleep(0.2)'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
    "print(grand.pid, flush=True); signal.pause()"
)
#: the exit table the contract tests walk: every code a spec lists and the class the row words it
#: with, read back from the finished run
EXIT_TABLE: list[tuple[int, str]] = [
    (1, PERMANENT),
    (2, TRANSIENT),
    (3, CONTEXT_OVERFLOW),
    (4, OTHER),
]


class StubStore:
    """The one store call ``execute`` makes: the run row carries the provider name the spec is
    read by."""

    def __init__(self, run: dict[str, Any]) -> None:
        self._run = run

    def get_run(self, run_id: str) -> dict[str, Any]:
        del run_id
        return self._run


class StubManager:
    """The manager parts ``execute`` touches: settings, the store, the event log, the process
    registry, the qa set, the cancelled set, the event stamp, the prlimit wrapper and the finish
    call. shortcut: the stub records the Outcome instead of writing a run row; upgrade when the
    dispatch of runs.py calls the cli engine through a real RunManager."""

    def __init__(self, settings: Settings, run: dict[str, Any]) -> None:
        self.settings = settings
        self.store = StubStore(run)
        self.events = EventLog(settings.data_dir / "events")
        self._procs: dict[str, Any] = {}
        self._qa_runs: set[str] = set()
        self._cancelled: set[str] = set()
        self._last_event_at: dict[str, float] = {}
        self.outcomes: list[Outcome] = []
        self.extra_provider: Any = None

    def provider_profile(self, name: str) -> ProviderProfile | None:
        found = self.settings.provider(name)
        if found is None and name.strip() and self.extra_provider is not None:
            return self.extra_provider(name)  # type: ignore[no-any-return]
        return found

    def _limited(self, cmd: list[str]) -> list[str]:
        return cmd

    def _finish(self, run_id: str, outcome: Outcome, state: Any) -> None:
        del run_id, state
        self.outcomes.append(outcome)


class StubProcess:
    """A child ``cancel`` can drive: ``send_signal`` sets the exit when the test says the child
    answers the stop signal, and leaves the child running when it says the child ignores it.
    shortcut: the stub has no real process group, so the group kill of cancel is checked against a
    real child in the tests below; upgrade when the stub stands for a real asyncio process."""

    def __init__(self, *, exits_on_signal: bool) -> None:
        self.pid = 999_999_999  # a pid no process group can have, so the group check says "gone"
        self.returncode: int | None = None
        self.signals: list[signal.Signals] = []
        self.killed = False
        self._exits_on_signal = exits_on_signal

    def send_signal(self, stop_signal: signal.Signals) -> None:
        self.signals.append(stop_signal)
        if self._exits_on_signal:
            self.returncode = -stop_signal.value

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


def _row(
    argv: list[str],
    *,
    prompt_pass: str = "stdin",
    output_mode: str = "text",
    mapper: str = "",
    exit_codes: dict[str, str] | None = None,
    grace_seconds: int = 2,
    resume_flag: str = "--session {session}",
    worktree_flag: str = "",
) -> dict[str, Any]:
    """One provider row in the shape ``provider_templates.json`` uses: the key names of the form,
    not the names ``validate_cli_spec`` reads."""
    return {
        "name": "cli-test",
        "engine": "cli",
        "argv": argv,
        "prompt_pass": prompt_pass,
        "resume_flag": resume_flag,
        "worktree_flag": worktree_flag,
        "stop_signal": "SIGTERM",
        "stop_grace_seconds": grace_seconds,
        "exit_codes": exit_codes or {"0": "success", "143": "cancelled"},
        "output_mode": output_mode,
        "mapper": mapper,
    }


def _opencode_row(
    *,
    child: Path = FAKE_CLI,
    drop_worktree_flag: bool = False,
    output_mode: str = "text",
) -> dict[str, Any]:
    """The shipped OpenCode row of provider_templates.json, with argv[0] swapped for ``child``
    so a run of that spec is driven by a fake CLI: the prompt pass, the resume flag, the exit
    table and the stop grace stay as the row ships them. ``drop_worktree_flag`` removes the
    worktree field, the shape of the row before it existed; ``output_mode`` is the stream the
    child writes (the fake OpenCode CLI replays jsonl)."""
    row = next(
        row for row in load_templates() if str(row.get("name") or "") == "opencode"
    )
    spec = dict(row)
    spec["argv"] = [sys.executable, str(child), "--mode", "argv", *row["argv"][1:]]
    spec["output_mode"] = output_mode
    if drop_worktree_flag:
        spec.pop("worktree_flag")
    return spec


def _opencodestrata_row() -> dict[str, Any]:
    """The shipped OpenCode row as the operator mirrors it for their own engine: the prompt pass,
    resume flag, exit table and stop grace of the template row, the argv of that row driven by a
    child that reports its environment and its argv, and the env names the CLI reads named. The
    template carries no address, so the base URL, the key and the model of a run come from the
    provider profile."""
    template = next(
        row for row in load_templates() if str(row.get("name") or "") == "opencode"
    )
    row = dict(template)
    row["name"] = OPENCODESTRATA
    row["argv"] = [
        sys.executable,
        "-c",
        ENV_AND_ARGV_CODE,
        ",".join(ENV_NAMES),
        *template["argv"][1:],
    ]
    row["env_vars"] = list(ENV_NAMES)
    #: shortcut: the echo child of these tests prints plain lines, so the mirrored row runs in text
    #: mode here; the jsonl path of the OpenCode stream is covered by the fake OpenCode CLI runs
    row["output_mode"] = "text"
    return row


def _echoed_argv(output: Any) -> list[str]:
    """The argv the echo child printed, with the path of the prompt file it was handed written as
    the placeholder of the row, so two runs of one row compare item for item."""
    return [
        "{prompt_file}" if Path(item).name == "prompt.txt" else item
        for item in str(output).splitlines()
    ]


def _opencode_entries() -> list[dict[str, Any]]:
    """The event entries the mapper of the row produces for every line of
    fixtures/opencode/run_json.jsonl, the stream the fake OpenCode CLI replays."""
    return [
        entry
        for line in OPENCODE_STREAM.read_text(encoding="utf-8").splitlines()
        for entry in opencode_map_event(line)
    ]


def _jsonl_argv(tmp_path: Path, lines: list[dict[str, Any]]) -> list[str]:
    """A child that writes the given jsonl lines to stdout, argv holding no braces."""
    payload = tmp_path / "cli-output.jsonl"
    payload.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return [sys.executable, "-c", READ_FILE_CODE, str(payload)]


def _spec(*, grace_seconds: int = 1, mapper: str = "", worktree_flag: str = "") -> CliSpec:
    """A cli spec with the grace and the mapper the cancel, classify and map tests ask for."""
    return CliSpec(
        argv=("cli-test",),
        prompt_mode="stdin",
        resume_flag="--session {session}",
        worktree_flag=worktree_flag,
        stop_signal="SIGTERM",
        grace_seconds=grace_seconds,
        exit_codes={1: PERMANENT, 2: TRANSIENT},
        output_mode="jsonl" if mapper else "text",
        jsonl_mapper=mapper,
    )


def _spec_with_env(*names: str) -> CliSpec:
    """The _spec() of these tests with the environment variable names a row declares."""
    return replace(_spec(), env_vars=names)


def _stage_profile(settings: Settings, provider_name: str) -> None:
    """The provider profile a test gives a row that names env_vars: the base URL, the key and the
    model under the names the row lists, every value fake (PROFILE_VALUES). A row that names
    variables the config holds nothing for is refused by cli_engine._child_env before it spawns."""
    settings.providers[provider_key(provider_name)] = ProviderProfile(
        name=provider_name, env=dict(PROFILE_VALUES)
    )


def _run_cli(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    row: dict[str, Any],
    *,
    prompt: str = "hello there",
    session: str = "",
    role: str = "worker",
    cancelled: bool = False,
    worktree: str = "",
) -> tuple[StubManager, Outcome]:
    """One cli run against the injected provider row: the stub manager and the Outcome the engine
    finished the run with."""
    monkeypatch.setattr("ahawr_runner.cli_engine.load_templates", lambda: [row], raising=False)
    manager = StubManager(settings, {"run_id": RUN_ID, "provider": row["name"], "role": role})
    manager.events.open(RUN_ID)
    if cancelled:
        manager._cancelled.add(RUN_ID)
    request: dict[str, Any] = {
        "prompt": prompt,
        "model": "cli-model",
        "role": role,
        "cwd": "",
        "gateway_session": session,
        "worktree": worktree,
    }
    asyncio.run(CliEngine(settings).execute(manager, RUN_ID, request))
    manager.events.close(RUN_ID)
    return manager, manager.outcomes[-1]


def _entries(settings: Settings) -> list[dict[str, Any]]:
    """The event entries the engine wrote, read from the run's event log file."""
    path = settings.data_dir / "events" / f"{RUN_ID}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _process_is_running(pid: int) -> bool:
    """Is the process of ``pid`` still running: no ``/proc`` entry means it is gone, and the state
    letter Z is a process the group SIGKILL ended whose parent has not reaped it yet, so it no
    longer runs. shortcut: the state is read from ``/proc`` because a zombie answers ``kill 0``;
    upgrade when a process-state helper worth sharing exists."""
    try:
        stat_line = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
    except OSError:
        return False
    return stat_line.partition(") ")[2][:1] != "Z"


def test_cli_engine_is_gated_by_the_flag_that_ships_off(monkeypatch: pytest.MonkeyPatch) -> None:
    assert FEATURE_DEFAULTS[CLI_ENGINE_FLAG]["enabled"] is False, "the flag ships off"
    assert CliEngine().enabled() is False, "the flag off leaves the run path as it is today"
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    assert CliEngine().enabled() is True


def test_engine_contract_with_the_cli_flag_off_no_cli_engine_is_registered(
    engine_contract_registry: Iterator[None],
) -> None:
    """The gate of the start-up registry: while ``cli_engine_enabled`` is off the adapter is not
    registered, so the registry holds exactly the three engines it had before the adapter existed,
    and a provider asking for ``cli`` is refused with the reason."""
    register_builtin_engines(Settings.from_env({"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1"}))
    assert FEATURE_DEFAULTS[CLI_ENGINE_FLAG]["enabled"] is False, "the cli flag ships off"
    assert registered_engine_names() == ["claude", "codex", "hermes"], registered_engine_names()
    with pytest.raises(UnknownEngineError) as exc:
        engine_for("cli", Settings.from_env({}))
    assert "cli" in str(exc.value), str(exc.value)
    assert "claude" in str(exc.value) and "codex" in str(exc.value), str(exc.value)


def test_cli_engine_bind_of_a_new_session_creates_an_engine_session_id(settings: Settings) -> None:
    engine = CliEngine(settings)
    # codex_run.py:42-56: a request with no session id gets a generated one, never resumed
    session_id, resume, created = engine.bind("", "", "worker", False)
    assert created is True and resume is False and session_id, (session_id, resume, created)
    stored = Store(settings.data_dir / "runner.sqlite").get_session(session_id)
    assert stored and stored["claude_session_id"] == session_id, stored


def test_cli_engine_bind_resumes_only_a_session_a_run_captured(settings: Settings) -> None:
    engine = CliEngine(settings)
    store = Store(settings.data_dir / "runner.sqlite")
    store.bind_session("runner-1", "cli-session-1", "", "worker")
    assert engine.bind("runner-1", "", "worker", False) == ("cli-session-1", True, False)
    # a fresh retry never resumes: the row is written back to the runner session id
    assert engine.bind("runner-1", "", "worker", True) == ("runner-1", False, False)


def test_cli_engine_spec_of_the_shipped_opencode_row_is_read_through_the_validator() -> None:
    spec = _spec_for_provider("opencode")
    assert spec.argv[-1] == "{model}" and "{model}" in spec.argv, spec.argv
    # argv is the pinned argv of fixtures/opencode/flags.txt for opencode 1.19.6
    assert spec.argv == (
        "opencode",
        "run",
        "--thinking",
        "--format",
        "json",
        "--model",
        "{model}",
    ), spec.argv
    # the jsonl mode matches the mapper the row names (engine_builtins.py registers "opencode")
    assert spec.prompt_mode == "stdin" and spec.output_mode == "jsonl", spec
    assert spec.resume_flag == "--session {session}" and spec.stop_signal == "SIGTERM", spec
    assert spec.grace_seconds == 10 and spec.jsonl_mapper == "opencode", spec
    assert spec.env_vars == ("OPENAI_BASE_URL", "OPENAI_API_KEY"), spec
    # the row words code 143 "cancelled"; the engine reads it as the class of an unmapped code
    assert spec.exit_codes == {143: OTHER}, spec
    assert spec.worktree_flag == "-w", spec


def test_cli_engine_only_the_opencode_rows_carry_a_worktree_flag() -> None:
    """The worktree flag is added to the two OpenCode rows only: every other template row keeps the
    argv it had, so the claude, codex and hermes engines are untouched."""
    rows_with_flag = [row["name"] for row in load_templates() if row.get("worktree_flag")]
    assert rows_with_flag == ["opencode", "opencodestrata"], rows_with_flag


def test_cli_engine_resolves_the_mapper_the_shipped_opencode_row_names() -> None:
    """The opencode row names mapper "opencode" (provider_templates.json); the registration module
    fills the hook of the generic engine with the OpenCode mapper under that name, so the name the
    row carries reaches opencode_events."""
    row = next(row for row in load_templates() if row["name"] == "opencode")
    mapper = JSONL_MAPPERS.get(str(row["mapper"]))
    assert mapper is opencode_map_event, mapper


def test_cli_engine_argv_of_a_file_prompt_takes_the_model_and_the_captured_session(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _row(
        [sys.executable, "-c", ECHO_CODE, "--model", "{model}", "{prompt_file}"],
        prompt_pass="file",
    )
    manager, outcome = _run_cli(settings, monkeypatch, row, session="cli-session-1")
    del manager
    assert outcome.status == "completed", outcome
    text = str(outcome.output)
    assert "--model cli-test/cli-model" in text, text
    assert "--session cli-session-1" in text, text
    assert "FILE:hello there" in text, text  # the {prompt_file} item is the file holding the prompt
    kinds = [entry["kind"] for entry in _entries(settings)]
    assert kinds == ["text", "result"], kinds


def test_cli_engine_argv_of_an_argument_prompt_appends_the_prompt(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _row([sys.executable, "-c", ECHO_CODE], prompt_pass="argument")
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "completed", outcome
    assert "hello there" in str(outcome.output).split("ARGV:")[1], outcome.output


def test_cli_engine_of_a_stdin_prompt_writes_the_prompt_to_the_child_stdin(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _row([sys.executable, "-c", "import sys; print('STDIN:', sys.stdin.read())"])
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert "STDIN: hello there" in str(outcome.output), outcome.output


def test_cli_engine_of_a_jsonl_output_streams_each_line_through_the_mapper(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    row = _row(
        _jsonl_argv(
            tmp_path,
            [{"type": "usage", "tokens": 3}, {"type": "result", "text": "the final answer"}],
        ),
        output_mode="jsonl",
        mapper="opencode",
    )
    manager, outcome = _run_cli(settings, monkeypatch, row, role="qa")
    assert RUN_ID in manager._qa_runs, manager._qa_runs
    assert RUN_ID in manager._procs, manager._procs
    entries = _entries(settings)
    assert [entry["kind"] for entry in entries] == ["step", "result"], entries
    assert outcome.output == "the final answer", outcome


def test_cli_engine_without_a_result_entry_answers_with_the_text_it_produced(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _row(
        [sys.executable, "-c", "print('only text line')"],
        output_mode="jsonl",
        mapper="opencode",
    )
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "completed" and outcome.output == "only text line", outcome


def test_cli_engine_of_a_partial_json_line_in_the_stream_warns_and_still_completes(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A real child whose jsonl stream carries a cut-off JSON object: the run does not crash on it,
    the mapper logs a warning with the parse reason and the line answers the run as text. The
    child code doubles the braces: the spec formats every argv item, so ``{{`` reaches the child as
    the single ``{`` it prints."""
    partial = '{"type": "text", "text": "half'
    row = _row(
        [sys.executable, "-c", "print('{{\"type\": \"text\", \"text\": \"half')"],
        output_mode="jsonl",
        mapper="opencode",
    )
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "completed" and outcome.output == partial, outcome
    stored = [entry for entry in _entries(settings) if entry.get("kind") == "text"]
    assert any(partial in str(entry.get("text")) for entry in stored), stored
    assert any(r.levelno == logging.WARNING for r in caplog.records), caplog.records


def test_cli_engine_failure_class_comes_from_the_exit_table_of_the_spec(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    mapped = _row(
        [sys.executable, "-c", "import sys; sys.exit(3)"],
        exit_codes={"3": "permanent"},
    )
    _, mapped_outcome = _run_cli(settings, monkeypatch, mapped)
    assert mapped_outcome.status == "failed", mapped_outcome
    assert mapped_outcome.error_code == "cli_error", mapped_outcome
    assert mapped_outcome.details["failure_class"] == PERMANENT, mapped_outcome.details
    unmapped = _row(
        [sys.executable, "-c", "import sys; sys.exit(7)"],
        exit_codes={"143": "cancelled"},
    )
    _, unmapped_outcome = _run_cli(settings, monkeypatch, unmapped)
    assert unmapped_outcome.details["failure_class"] == OTHER, unmapped_outcome.details
    assert unmapped_outcome.details["exit_code"] == 7, unmapped_outcome.details


@pytest.mark.parametrize(("exit_code", "expected_class"), EXIT_TABLE)
def test_engine_contract_each_exit_table_code_gives_the_class_the_table_names(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    exit_code: int,
    expected_class: str,
) -> None:
    """One run per code of the exit table: the finished Outcome carries the class the table words
    that code with, and the code itself."""
    row = _row(
        [sys.executable, str(FAKE_CLI), "--mode", "exit", "--exit-code", str(exit_code)],
        exit_codes={str(code): name for code, name in EXIT_TABLE},
    )
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "failed" and outcome.error_code == "cli_error", outcome
    assert outcome.details["exit_code"] == exit_code, outcome.details
    assert outcome.details["failure_class"] == expected_class, outcome.details


def test_engine_contract_a_code_the_exit_table_does_not_list_falls_back(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A code the table names no class for is the fallback class of ``engine_events.py``; the exit
    code is still recorded in the details of the failed run."""
    row = _row(
        [sys.executable, str(FAKE_CLI), "--mode", "exit", "--exit-code", "42"],
        exit_codes={str(code): name for code, name in EXIT_TABLE},
    )
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "failed" and outcome.details["exit_code"] == 42, outcome
    assert outcome.details["failure_class"] == OTHER, outcome.details


def test_cli_engine_cancel_signals_the_child_and_never_kills_one_that_exits(
    settings: Settings,
) -> None:
    """The engine owns the stop of the process it started: the signal of the spec, then the grace
    of the spec, then the kill; a child that exits on the signal is not killed."""
    engine = CliEngine(settings)
    child = StubProcess(exits_on_signal=True)
    engine._owned[RUN_ID] = (cast(Process, child), _spec(grace_seconds=1))
    stopped = engine.cancel(RUN_ID)
    assert stopped == {
        "run_id": RUN_ID,
        "signal": "SIGTERM",
        "grace_seconds": 1,
        "killed": False,
    }, stopped
    assert child.signals == [signal.SIGTERM], child.signals
    assert not child.killed, "the grace was enough, so the kill never happened"


def test_cli_engine_cancel_kills_a_child_that_ignores_the_stop_signal(settings: Settings) -> None:
    engine = CliEngine(settings)
    child = StubProcess(exits_on_signal=False)
    engine._owned[RUN_ID] = (cast(Process, child), _spec(grace_seconds=1))
    stopped = engine.cancel(RUN_ID)
    assert stopped and stopped["killed"] is True and child.killed is True, stopped
    assert child.signals == [signal.SIGTERM], child.signals


def test_cli_engine_cancel_of_a_run_it_does_not_own_returns_none(settings: Settings) -> None:
    assert CliEngine(settings).cancel(RUN_ID) is None, "no process to stop means nothing to report"


def test_engine_contract_cancel_stops_a_sleeping_cli_with_the_signal_of_its_spec(
    settings: Settings,
) -> None:
    """cancel against a real sleeping child: the signal the spec names stops it inside the grace
    the spec names, so the kill is never reached and the reported stop is that signal.
    shortcut: SIGTERM is the only stop signal send_signal accepts for a child on the Windows host
    (cli_engine.py:201-203 falls back to terminate() there); upgrade to a second signal when the
    engine is tested on a host that delivers SIGINT too."""
    grace_seconds = 3  # seconds the spec gives the sleeping child to answer the stop signal

    async def drive() -> tuple[dict[str, Any] | None, int, float]:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            str(FAKE_CLI),
            "--mode",
            "sleep",
            "--sleep-seconds",
            "30",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
        )
        engine = CliEngine(settings)
        engine._owned[RUN_ID] = (proc, _spec(grace_seconds=grace_seconds))
        # runs.py:1001-1005 awaits cancel in a thread, so the event loop stays free to record
        # the child's exit while the grace is waited
        started = time.monotonic()
        stopped = await asyncio.to_thread(engine.cancel, RUN_ID)
        elapsed_seconds = time.monotonic() - started
        return stopped, await proc.wait(), elapsed_seconds

    stopped, exit_code, elapsed_seconds = asyncio.run(drive())
    assert stopped == {
        "run_id": RUN_ID,
        "signal": "SIGTERM",
        "grace_seconds": grace_seconds,
        "killed": False,
    }, stopped
    assert elapsed_seconds < grace_seconds, f"the child answered the signal in {elapsed_seconds} s"
    assert exit_code != 0, f"the signal stopped the sleeping child, exit code {exit_code}"


def test_cli_engine_cancel_kills_the_whole_group_of_a_child_that_ignores_the_signal(
    settings: Settings,
) -> None:
    """cancel reaches the process group the run's child was spawned in: the child answers neither
    the signal of the spec nor the group SIGTERM, and the grandchild it started in the same group
    dies with it, so the cancelled run leaves no orphan process behind."""

    async def drive() -> tuple[dict[str, Any] | None, int | None, int]:
        stub_run = {"run_id": RUN_ID, "provider": "cli-test", "role": "worker"}
        proc = await _spawn(
            StubManager(settings, stub_run),
            [sys.executable, "-c", GROUP_CHILD_CODE],
            "",
            "",
            prompt_mode="argument",
        )
        grandchild_line = await proc.stdout.readline() if proc.stdout else b""
        engine = CliEngine(settings)
        engine._owned[RUN_ID] = (proc, _spec(grace_seconds=1))
        stopped = engine.cancel(RUN_ID)
        # the exit of an asyncio child is reported by its transport, so it is read while the loop
        # still runs; asyncio.run closing the loop would leave returncode None forever
        try:
            exit_code = await asyncio.wait_for(proc.wait(), GROUP_STOP_WAIT_SECONDS)
        except TimeoutError:
            exit_code = None
        return stopped, exit_code, int(grandchild_line)

    stopped, exit_code, grandchild_pid = asyncio.run(drive())
    assert stopped and stopped["killed"] is True, stopped
    assert exit_code is not None, "the group kill did not end the child of the cancelled run"
    deadline = time.monotonic() + GROUP_STOP_WAIT_SECONDS
    while _process_is_running(grandchild_pid) and time.monotonic() < deadline:
        time.sleep(CANCEL_POLL_SECONDS)
    assert not _process_is_running(grandchild_pid), "the cancelled run left a group process alive"


def test_cli_engine_cancel_stops_the_group_of_a_child_that_answered_the_stop_signal(
    settings: Settings,
) -> None:
    """cancel reaches the group even when the child answers the signal of the spec inside the grace
    of the spec: the child exits with the POSIX code 143, so no kill of the child is needed, while
    the grandchild it started in the same group traps SIGTERM and would live on without the group
    kill the engine runs on every stop path."""

    async def drive() -> tuple[dict[str, Any] | None, int | None, int]:
        stub_run = {"run_id": RUN_ID, "provider": "cli-test", "role": "worker"}
        proc = await _spawn(
            StubManager(settings, stub_run),
            [sys.executable, "-c", GROUP_CHILD_ANSWERING_CODE],
            "",
            "",
            prompt_mode="argument",
        )
        grandchild_line = await proc.stdout.readline() if proc.stdout else b""
        engine = CliEngine(settings)
        engine._owned[RUN_ID] = (proc, _spec(grace_seconds=1))
        # runs.py:1001-1005 awaits cancel in a thread, so the event loop stays free to record the
        # child's exit while the grace of the spec is waited
        stopped = await asyncio.to_thread(engine.cancel, RUN_ID)
        try:
            exit_code = await asyncio.wait_for(proc.wait(), GROUP_STOP_WAIT_SECONDS)
        except TimeoutError:
            exit_code = None
        return stopped, exit_code, int(grandchild_line)

    stopped, exit_code, grandchild_pid = asyncio.run(drive())
    assert stopped and stopped["killed"] is False, stopped
    assert exit_code == 143, f"the child did not answer the signal of the spec: {exit_code}"
    deadline = time.monotonic() + GROUP_STOP_WAIT_SECONDS
    while _process_is_running(grandchild_pid) and time.monotonic() < deadline:
        time.sleep(CANCEL_POLL_SECONDS)
    assert not _process_is_running(grandchild_pid), "the cancelled run left a group process alive"


def test_cli_engine_classify_failure_reads_the_exit_table_and_falls_back_to_other(
    settings: Settings,
) -> None:
    """The class the exit table gave is the one ``_outcome`` recorded in the result details; a code
    the table names no class for is the fallback of ``engine_events.py``, and a run that did not
    fail has no class at all."""
    engine = CliEngine(settings)
    assert engine.classify_failure(Outcome("completed")) is None
    assert engine.classify_failure(Outcome("cancelled", error_code="cancelled")) is None
    assert engine.classify_failure("not a run result") is None
    assert engine.classify_failure(Outcome("failed", error_code="cli_error")) == OTHER
    mapped = Outcome(
        "failed", error_code="cli_error", details={"exit_code": 3, "failure_class": PERMANENT}
    )
    assert engine.classify_failure(mapped) == PERMANENT, mapped.details
    # a stored run record whose details carry no class is read against the exit table of the run
    # the engine still owns
    engine._owned[RUN_ID] = (cast(Process, StubProcess(exits_on_signal=True)), _spec())
    owned = {"run_id": RUN_ID, "status": "failed", "details": {"exit_code": 2}}
    assert engine.classify_failure(owned) == TRANSIENT, owned
    gone = {"run_id": "cli-engine-run-finished", "status": "failed", "details": {"exit_code": 9}}
    assert engine.classify_failure(gone) == OTHER, gone


def test_cli_engine_map_event_maps_a_line_through_its_spec(settings: Settings) -> None:
    """A jsonl spec maps its line through the mapper the row names; a text spec names no mapper,
    so map_event has nothing to map and a line the mapper does not recognise yields no entries."""
    jsonl_engine = CliEngine(settings)
    jsonl_engine._mapper_name = "opencode"
    entries = jsonl_engine.map_event('{"type": "result", "text": "the final answer"}')
    assert isinstance(entries, list) and entries[0]["kind"] == "result", entries
    assert entries[0]["text"] == "the final answer", entries
    plain = jsonl_engine.map_event("not a json line")
    assert plain == [{"kind": "text", "text": "not a json line"}], plain
    assert CliEngine(settings).map_event("plain line") is None, "a spec with no mapper maps nothing"


def test_cli_engine_of_a_row_whose_exit_table_codes_only_success_is_refused(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _row([sys.executable, "-c", "print(1)"], exit_codes={"0": "success"})
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "failed" and outcome.error_code == "cli_spec_invalid", outcome
    assert "exit_codes" in outcome.error_message, outcome.error_message


def test_cli_engine_of_a_run_over_the_time_limit_is_stopped_and_timed_out(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # run_limits.py:18-31 shortens the limit of a role from a file read at every run start
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "run_limit_override.json").write_text(
        json.dumps({"worker": 2}), encoding="utf-8"
    )
    row = _row(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        prompt_pass="argument",
        grace_seconds=1,
    )
    #: the timed-out run also carried its own config: the finally of execute removes it even though
    #: the run never completed
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    _stage_profile(settings, "cli-test")
    manager, outcome = _run_cli(settings, monkeypatch, row)
    config_dir = config_dir_for_run(RUN_ID)
    try:
        assert outcome.status == "failed" and outcome.error_code == "timeout", outcome
        #: the status a finished run record holds (board_api.py:1595), not a string the test typed
        assert outcome.status in board_api._PANEL_FINAL_STATUSES, outcome.status
        assert outcome.details["failure_class"] == TRANSIENT, outcome.details
        assert manager._procs[RUN_ID].returncode is not None, manager._procs[RUN_ID]
        assert not config_dir.is_dir(), "the timed-out run left its config behind"
    finally:
        #: bounded to the directory of this run: keeps the check clean when an assert above fails
        cleanup_opencode_config(config_dir)


def test_cli_engine_a_timed_out_run_stops_every_process_of_its_group(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stop of the timeout reaches the whole group, not only the child: the child answers
    neither the signal of the spec nor the group SIGTERM, and the grandchild it started answers the
    same, so the run still ends terminal with the timeout code and no process of its group lives
    on past the kill wait the engine bounds."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "run_limit_override.json").write_text(
        json.dumps({"worker": 2}), encoding="utf-8"
    )
    row = _row([sys.executable, "-c", GROUP_CHILD_CODE], prompt_pass="argument", grace_seconds=1)
    #: the run carries its own config so the check below proves the finally removed it, rather than
    #: only proving that a directory the run never made is absent
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    _stage_profile(settings, "cli-test")
    manager, outcome = _run_cli(settings, monkeypatch, row)
    grandchild_pid = int(str(outcome.output).strip())
    assert outcome.status == "failed" and outcome.error_code == "timeout", outcome
    #: the status the record of a finished run holds (board_api.py:1595), not a status the
    # manager could only have guessed
    assert outcome.status in board_api._PANEL_FINAL_STATUSES, outcome.status
    proc = manager._procs[RUN_ID]
    config_dir = config_dir_for_run(RUN_ID)
    try:
        assert proc.returncode is not None, "the timed-out run did not end its own process"
        deadline = time.monotonic() + GROUP_STOP_WAIT_SECONDS
        while _process_is_running(grandchild_pid) and time.monotonic() < deadline:
            time.sleep(CANCEL_POLL_SECONDS)
        assert not _process_is_running(grandchild_pid), (
            "the timed-out run left a group process alive"
        )
        assert not config_dir.is_dir(), "the timed-out run left its config dir behind"
    finally:
        #: bounded to the directory of this run: keeps the check clean when an assert above fails
        cleanup_opencode_config(config_dir)


def test_cli_engine_a_timed_out_run_stops_the_group_of_a_child_that_answered_the_signal(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stop of the timeout reaches the group even when the child answers the signal of the spec
    inside the grace of the spec: the child exits with the POSIX code 143 and never needs the kill,
    while the grandchild it started in the same group traps SIGTERM and is reached only by the group
    kill bounded by KILL_WAIT_SECONDS; the run still ends terminal with the timeout code and leaves
    no process of its group alive and no config dir behind."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "run_limit_override.json").write_text(
        json.dumps({"worker": 2}), encoding="utf-8"
    )
    row = _row(
        [sys.executable, "-c", GROUP_CHILD_ANSWERING_CODE], prompt_pass="argument", grace_seconds=1
    )
    #: the run carries its own config so the check below proves the finally removed it, rather than
    #: only proving that a directory the run never made is absent
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    _stage_profile(settings, "cli-test")
    manager, outcome = _run_cli(settings, monkeypatch, row)
    grandchild_pid = int(str(outcome.output).strip())
    assert outcome.status == "failed" and outcome.error_code == "timeout", outcome
    #: the status the record of a finished run holds (board_api.py:1595), not a status the
    # manager could only have guessed
    assert outcome.status in board_api._PANEL_FINAL_STATUSES, outcome.status
    proc = manager._procs[RUN_ID]
    config_dir = config_dir_for_run(RUN_ID)
    try:
        assert proc.returncode == 143, (
            f"the child answered the signal, not the kill: {proc.returncode}"
        )
        deadline = time.monotonic() + GROUP_STOP_WAIT_SECONDS
        while _process_is_running(grandchild_pid) and time.monotonic() < deadline:
            time.sleep(CANCEL_POLL_SECONDS)
        assert not _process_is_running(grandchild_pid), (
            "the timed-out run left a group process alive"
        )
        assert not config_dir.is_dir(), "the timed-out run left its config dir behind"
    finally:
        #: bounded to the directory of this run: keeps the check clean when an assert above fails
        cleanup_opencode_config(config_dir)


def test_cli_engine_of_a_cancelled_run_reports_cancelled_before_the_exit_table(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _row(
        [sys.executable, "-c", "import sys; sys.exit(1)"],
        prompt_pass="argument",
        exit_codes={"1": "permanent"},
    )
    #: the cancelled run built its own config before the stop, so the finally of execute has to
    #: remove it on the cancelled path as well
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    _stage_profile(settings, "cli-test")
    manager, outcome = _run_cli(settings, monkeypatch, row, cancelled=True)
    del manager
    config_dir = config_dir_for_run(RUN_ID)
    try:
        assert outcome.status == "cancelled" and outcome.error_code == "cancelled", outcome
        assert not config_dir.is_dir(), "the cancelled run left its config behind"
    finally:
        #: bounded to the directory of this run: keeps the check clean when an assert above fails
        cleanup_opencode_config(config_dir)


def test_cli_engine_cancel_of_a_live_run_stops_its_group_and_clears_its_config_dir(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cancel of a run that is live (T027): the manager marks the run cancelled the way
    runs.py:1259 does, the engine stops the child it started for that run, the child answers no
    stop signal and its grandchild in the same process group answers none either, so only the group
    kill of cli_engine.py:654-672 ends both, and the finally of execute (cli_engine.py:268-273)
    removes the config directory that run built."""
    _stage_profile(settings, "cli-test")
    row = _row([sys.executable, "-c", GROUP_CHILD_CODE], prompt_pass="argument", grace_seconds=1)
    #: the row names env_vars, so the run writes its own config file before it spawns the child
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    monkeypatch.setattr("ahawr_runner.cli_engine.load_templates", lambda: [row], raising=False)
    manager = StubManager(settings, {"run_id": RUN_ID, "provider": "cli-test", "role": "worker"})
    manager.events.open(RUN_ID)
    engine = CliEngine(settings)
    config_dir = config_dir_for_run(RUN_ID)

    async def drive() -> dict[str, Any]:
        run_task = asyncio.create_task(
            engine.execute(
                manager,
                RUN_ID,
                {
                    "prompt": "hello there",
                    "model": "cli-model",
                    "role": "worker",
                    "cwd": "",
                    "gateway_session": "",
                    "worktree": "",
                },
            )
        )
        #: bound: OWNED_WAIT_SECONDS, the spawn of a child takes milliseconds
        deadline = time.monotonic() + OWNED_WAIT_SECONDS
        while time.monotonic() < deadline and RUN_ID not in engine._owned:
            await asyncio.sleep(0.05)
        assert RUN_ID in engine._owned, "the live run never started its child"
        #: runs.py:1259 adds the run to the cancelled set before the manager stops it through the
        # engine, so the outcome of the run is cancelled whatever the exit table says
        manager._cancelled.add(RUN_ID)
        stopped = await asyncio.to_thread(engine.cancel, RUN_ID)
        # the exit of the child is read by the pumps of the run, so the outcome is complete only
        # after the task of the run itself finishes
        await run_task
        outcome = manager.outcomes[-1]
        return {
            "stopped": stopped,
            "outcome": outcome,
            "returncode": manager._procs[RUN_ID].returncode,
            #: the pid the child printed before it was stopped: the grandchild it started in the
            # same process group, which the group kill has to reach
            "grandchild_pid": int(str(outcome.output).split()[0]),
        }

    try:
        result = asyncio.run(drive())
        stopped, outcome, returncode, grandchild_pid = (
            result["stopped"],
            result["outcome"],
            result["returncode"],
            result["grandchild_pid"],
        )
        assert stopped == {
            "run_id": RUN_ID,
            "signal": "SIGTERM",
            "grace_seconds": 1,
            "killed": True,
        }, stopped
        #: the status a run record holds when it is finished, read from the panel's own set
        # (board_api.py:1595) instead of a string typed into this test
        assert outcome.status in board_api._PANEL_FINAL_STATUSES, outcome.status
        assert outcome.status == "cancelled" and outcome.error_code == "cancelled", outcome
        assert returncode is not None, "the group kill did not end the child of the cancelled run"
        assert RUN_ID not in engine._owned, "the engine still owns a process of a finished run"
        #: bound: GROUP_STOP_WAIT_SECONDS, the grace of the row plus the bounded kill wait
        deadline = time.monotonic() + GROUP_STOP_WAIT_SECONDS
        while _process_is_running(grandchild_pid) and time.monotonic() < deadline:
            time.sleep(CANCEL_POLL_SECONDS)
        assert not _process_is_running(grandchild_pid), (
            "the cancelled run left a process of its group alive"
        )
        assert not config_dir.is_dir(), "the cancelled run left its config directory behind"
    finally:
        #: bounded to the directory of this run; the engine already removed it, this net keeps the
        # test clean even when an assertion above fails
        cleanup_opencode_config(config_dir)


def test_cli_engine_of_a_missing_binary_fails_as_unavailable(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _row(["definitely-not-a-cli-binary", "-c", "print(1)"])
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "failed" and outcome.error_code == "cli_unavailable", outcome
    assert outcome.http_code == 503, outcome


def test_cli_engine_of_a_provider_with_no_cli_spec_fails_with_the_reason(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = {"name": "no-cli-spec", "engine": "claude", "argv": []}
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "failed" and outcome.error_code == "cli_spec_invalid", outcome
    assert "cli spec" in outcome.error_message, outcome.error_message


def test_cli_engine_of_a_row_naming_a_mapper_it_does_not_have_fails_with_the_reason(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = _row(
        [sys.executable, "-c", "print(1)"],
        prompt_pass="argument",
        output_mode="jsonl",
        mapper="unknown_mapper",
    )
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "failed" and outcome.error_code == "cli_error", outcome
    assert "unknown_mapper" in outcome.error_message, outcome.error_message


def test_argv_of_a_spec_splits_a_multi_item_resume_flag() -> None:
    spec = CliSpec(
        argv=("tool", "--model", "{model}"),
        prompt_mode="argument",
        resume_flag="--session {session}",
        worktree_flag="",
        stop_signal="SIGTERM",
        grace_seconds=5,
        exit_codes={1: OTHER},
        output_mode="text",
        jsonl_mapper="",
    )
    argv = _argv_of(spec, model="m", cwd="", session="s-1", prompt_file="p.txt", prompt="go")
    assert argv == ["tool", "--model", "m", "--session", "s-1", "go"], argv
    # a run with no captured session adds no resume flag at all
    fresh = CliSpec(
        argv=("tool",),
        prompt_mode="argument",
        resume_flag="--session {session}",
        worktree_flag="",
        stop_signal="SIGTERM",
        grace_seconds=5,
        exit_codes={1: OTHER},
        output_mode="text",
        jsonl_mapper="",
    )
    assert _argv_of(fresh, model="m", cwd="", session="", prompt_file="p.txt", prompt="go") == [
        "tool",
        "go",
    ]


def test_argv_of_a_spec_with_a_worktree_flag_adds_it_only_when_not_resumed() -> None:
    spec = CliSpec(
        argv=("tool",),
        prompt_mode="argument",
        resume_flag="--session {session}",
        worktree_flag="-w",
        stop_signal="SIGTERM",
        grace_seconds=5,
        exit_codes={1: OTHER},
        output_mode="text",
        jsonl_mapper="",
    )
    # a run with no captured session gets the worktree flag and its name
    fresh = _argv_of(
        spec, model="m", cwd="", session="", prompt_file="p.txt", prompt="go", worktree="wt-1"
    )
    assert fresh == ["tool", "-w", "wt-1", "go"], fresh
    # a resumed run never gets the worktree flag: OpenCode refuses "-w" with "--continue"
    resumed = _argv_of(
        spec, model="m", cwd="", session="s-1", prompt_file="p.txt", prompt="go", worktree="wt-1"
    )
    assert resumed == ["tool", "--session", "s-1", "go"], resumed
    # no worktree name asked -> no flag at all
    assert _argv_of(spec, model="m", cwd="", session="", prompt_file="p.txt", prompt="go") == [
        "tool",
        "go",
    ]


def test_engine_contract_cli_text_run_completes_with_its_output_in_the_run_events(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fake CLI answers a text run on stdout; the engine records that answer as the run result
    and finishes the run as completed."""
    row = _row([sys.executable, str(FAKE_CLI), "--mode", "text"])
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "completed", outcome
    assert str(outcome.output).strip() == FAKE_ANSWER, outcome
    entries = _entries(settings)
    assert [entry["kind"] for entry in entries] == ["text", "result"], entries
    assert all(str(entry["text"]).strip() == FAKE_ANSWER for entry in entries), entries


def test_cli_engine_child_env_of_the_row_names_reaches_the_child_from_the_profile(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The env_vars of the row arrive in the child environment with the values of the run's
    provider profile: the base URL, the key and the model, read from the profile object."""
    settings.providers[provider_key("cli-test")] = ProviderProfile(
        name="cli-test", env=dict(PROFILE_VALUES)
    )
    row = _row([sys.executable, "-c", ENV_CODE, *ENV_NAMES])
    row["env_vars"] = list(ENV_NAMES)
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "completed", outcome
    assert str(outcome.output).split() == [
        PROFILE_VALUES["OPENAI_API_KEY"],
        PROFILE_VALUES["OPENAI_BASE_URL"],
        PROFILE_VALUES["MODEL"],
    ], outcome.output


def test_cli_engine_child_env_refuses_a_row_whose_config_holds_no_base_url_or_key(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row that names a base URL or a key the provider config holds nothing for is refused before
    the child is spawned, naming each missing setting (docs/opencode-engine.md, "Base URL, model
    and API key"); a row with no env_vars field keeps the spawn of a row without the field."""
    #: a spec whose env_vars field is absent keeps the spawn of a row without the field exactly as
    #: it was: no environment is passed to the child at all
    assert _child_env(_spec(), None, "cli-test") is None

    row = _row([sys.executable, "-c", SPAWN_MARKER_CODE])
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "failed" and outcome.error_code == CONFIG_MISSING_ERROR_CODE, outcome
    message = str(outcome.error_message)
    assert "OPENAI_BASE_URL" in message and "OPENAI_API_KEY" in message, message
    assert "cli-test" in message, message
    #: the refused run never reaches the child: the marker the spawn child prints is absent
    assert SPAWN_MARKER not in str(outcome.output), outcome.output
    assert not _entries(settings), _entries(settings)


def test_cli_engine_child_env_of_a_named_row_is_taken_from_the_profile_without_a_default(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A name the row lists that is neither a base URL nor a key (a model name, an engine switch)
    is optional: the run still spawns with the names the profile sets, so a provider row of the
    registry's two filled kinds is not refused over a name it cannot fill (provider_registry.py,
    the shortcut on _cli_env_from_vars)."""
    _stage_profile(settings, "cli-test")
    declared = ("MODEL", "OPENAI_BASE_URL", "CLI_ENGINE_MODE")
    row = _row([sys.executable, "-c", ENV_CODE, *declared])
    row["env_vars"] = list(declared)
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "completed", outcome
    #: the name the config holds nothing for prints as the empty position of the child's line: the
    # run is not refused over a name the registry cannot fill
    assert str(outcome.output).strip() == (
        f"{PROFILE_VALUES['MODEL']} {PROFILE_VALUES['OPENAI_BASE_URL']}"
    ), outcome.output


def test_cli_engine_child_model_is_the_provider_of_the_run_joined_with_the_model_name() -> None:
    """The {model} placeholder of a cli row never carries the bare name of the request: the
    provider part of the pair is the run's provider when the model names none, and the provider of
    a model that already names one is kept (docs/opencode-engine.md, "Base URL, model and API
    key"). A pair with no model name is refused, so no child is started with a bare slash."""
    assert _child_model("cli-model", "opencode") == "opencode/cli-model"
    assert _child_model("strata/deep-model", "opencode") == "strata/deep-model"
    with pytest.raises(CliConfigError) as exc:
        _child_model("cli-model", "")
    assert "provider" in str(exc.value) and "cli-model" in str(exc.value), str(exc.value)


def test_cli_engine_records_the_command_of_a_run_with_no_value_of_any_name() -> None:
    """The command line a run records and the line the engine logs show the NAMES of the variables
    the child is given, never their values: the key of the provider stays out of the record of the
    run (cli_engine.py:_redacted_command)."""
    spec = _spec_with_env("OPENAI_BASE_URL", "OPENAI_API_KEY")
    argv = _argv_of(
        spec, model="cli-test/cli-model", cwd="", session="", prompt_file="p.txt", prompt="go"
    )
    command = _redacted_command(spec, argv, {"OPENAI_API_KEY": "sk-not-in-the-log"})
    assert command.endswith(f"OPENAI_API_KEY={REDACTED_VALUE}"), command
    assert "sk-not-in-the-log" not in command, command
    # a name the run was given no value for is named nowhere, so no empty default is logged
    assert _redacted_command(spec, argv, None) == " ".join(argv), argv


def test_cli_engine_logs_the_command_of_a_run_with_no_value_of_any_name(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The line the engine logs before it spawns shows the argv and the NAMES of the variables the
    child is given, never their values: the key of the provider stays out of the log of the run
    (cli_engine.py, the logger.info before _spawn)."""
    _stage_profile(settings, OPENCODESTRATA)
    with caplog.at_level(logging.INFO, logger="ahawr_runner.cli_engine"):
        manager, outcome = _run_cli(settings, monkeypatch, _opencodestrata_row())
    del manager
    assert outcome.status == "completed", outcome
    lines = [rec.message for rec in caplog.records if f"cli run {RUN_ID}:" in rec.message]
    assert lines, caplog.records
    command = lines[0]
    assert f"{OPENCODESTRATA}/cli-model" in command, command
    for name in ENV_NAMES:
        assert f"{name}={REDACTED_VALUE}" in command, command
    assert not any(value in command for value in PROFILE_VALUES.values()), command


def test_cli_engine_reads_the_profile_of_a_provider_that_exists_only_in_the_database(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A provider saved in the dashboard has no env block: its profile comes from the registry
    (RunManager.provider_profile), so the child still gets its base URL and key."""
    profile = ProviderProfile(name=OPENCODESTRATA, env=dict(PROFILE_VALUES))
    row = _opencodestrata_row()
    monkeypatch.setattr("ahawr_runner.cli_engine.load_templates", lambda: [row], raising=False)
    run = {"run_id": RUN_ID, "provider": OPENCODESTRATA, "role": "worker"}
    manager = StubManager(settings, run)
    manager.extra_provider = lambda name: (
        profile if provider_key(name) == provider_key(OPENCODESTRATA) else None
    )
    manager.events.open(RUN_ID)
    request: dict[str, Any] = {"prompt": "hi", "model": "cli-model", "role": "worker", "cwd": ""}
    asyncio.run(CliEngine(settings).execute(manager, RUN_ID, request))
    assert manager.outcomes[-1].status == "completed", manager.outcomes[-1]


def test_cli_engine_of_a_provider_mirroring_opencodestrata_passes_profile_values_to_the_child(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The base URL, the API key and the model of the run's provider profile reach the child
    environment under the names the mirrored row lists (cli_engine.py:_child_env); the argv of that
    row still carries the run's model through its {model} placeholder (cli_engine.py:_argv_of)."""
    settings.providers[provider_key(OPENCODESTRATA)] = ProviderProfile(
        name=OPENCODESTRATA, env=dict(PROFILE_VALUES)
    )
    manager, outcome = _run_cli(settings, monkeypatch, _opencodestrata_row())
    del manager
    assert outcome.status == "completed", outcome
    #: the command line the run records names every variable the child got with a redacted value:
    # no value of the profile, the key of the provider included, reaches the stored details
    command = str(outcome.details.get("command", ""))
    assert command, command
    assert f"{OPENCODESTRATA}/cli-model" in command, command
    for name in ENV_NAMES:
        assert f"{name}={REDACTED_VALUE}" in command, command
    assert not any(value in command for value in PROFILE_VALUES.values()), command
    profile_values = " ".join(PROFILE_VALUES[name] for name in ENV_NAMES)
    assert _echoed_argv(str(outcome.output)) == [
        f"ENV: {profile_values}",
        "run",
        "--thinking",
        "--format",
        "json",
        "--model",
        f"{OPENCODESTRATA}/cli-model",
    ], outcome.output


def test_cli_engine_child_env_of_a_mirrored_row_carries_no_credential_of_the_parent(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child environment is the shell basics of the container plus the names the row lists, not
    the whole parent process: no credential variable of the runner reaches the CLI child, so the key
    of one provider never leaks into a run of another (config.CREDENTIAL_VARS). The child prints the
    names it holds, never a value."""
    settings.providers[provider_key(OPENCODESTRATA)] = ProviderProfile(
        name=OPENCODESTRATA, env=dict(PROFILE_VALUES)
    )
    row = _opencodestrata_row()
    row["argv"] = [sys.executable, "-c", REPORT_ENV_NAMES_CODE]
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "completed", outcome
    names = set(str(outcome.output).split())
    assert names & set(CREDENTIAL_VARS) == set(), sorted(names)
    #: OPENCODE_CONFIG is the one extra name the child holds: it carries the path of the run's own
    # config file, not a value of any provider (cli_engine.py:_spawn)
    assert names <= (
        set(SHELL_INCLUDE_ONLY) | set(ENV_NAMES) | {OPENCODE_CONFIG_ENV_VAR}
    ) | CPYTHON_ADDED_ENV_NAMES, sorted(names)
    assert set(ENV_NAMES) <= names, sorted(names)


def test_cli_engine_of_a_row_with_env_vars_gives_the_child_its_own_config_file(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OPENCODE_CONFIG points the child at the opencode.json of this run alone, in a directory keyed
    by the run id (cli_engine.py:_run_config_dir, opencode_config.py:build_opencode_config): the
    file names the provider of the run, the base URL the child reads, the model pair and the NAME of
    the variable holding the key, never the value of that key. A row naming no variable gets no
    config: its child keeps the environment it inherited."""
    _stage_profile(settings, "cli-test")
    row = _row([sys.executable, "-c", CONFIG_REPORT_CODE])
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "completed", outcome
    lines = str(outcome.output).splitlines()
    config_path = lines[0][len("CONFIG_PATH:"):].strip()
    assert config_path.endswith(CONFIG_FILE_NAME), lines
    assert config_path == str(config_dir_for_run(RUN_ID) / CONFIG_FILE_NAME), config_path
    config_text = "\n".join(lines[1:])
    assert "cli-test/cli-model" in config_text, config_text
    assert PROFILE_VALUES["OPENAI_BASE_URL"] in config_text, config_text
    assert "OPENAI_API_KEY" in config_text, config_text
    assert PROFILE_VALUES["OPENAI_API_KEY"] not in config_text, config_text
    #: a row naming no variable has nothing provider-specific to isolate, so no config is built
    assert _run_config_dir(None, "cli-test/cli-model", RUN_ID) is None


def test_cli_engine_a_finished_run_leaves_no_config_directory(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The finally of execute removes the config directory of the run when the run ends (T018):
    opencode_config.py:cleanup_opencode_config runs on the normal path, so nothing of the run's
    config survives on disk."""
    _stage_profile(settings, "cli-test")
    row = _row([sys.executable, "-c", CONFIG_REPORT_CODE])
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    config_dir = config_dir_for_run(RUN_ID)
    try:
        assert outcome.status == "completed", outcome
        assert not config_dir.is_dir(), "the finished run left its config behind"
    finally:
        #: bounded to the directory of this run: keeps the check clean when an assert above fails
        cleanup_opencode_config(config_dir)


def test_cli_engine_two_concurrent_runs_of_the_same_row_build_two_config_directories(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The config path is keyed by the run id in the code that builds it
    (opencode_config.py:config_dir_for_run): two runs of one provider row that overlap report two
    different OPENCODE_CONFIG paths, each under its own run id, each of the two run directories is
    visible to the other run while both are live, and neither directory outlives its own run
    (T027, parallel isolation)."""
    _stage_profile(settings, "cli-test")
    run_ids = ("run-one", "run-two")
    row = _row([sys.executable, "-c", PARALLEL_CONFIG_REPORT_CODE])
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    monkeypatch.setattr("ahawr_runner.cli_engine.load_templates", lambda: [row], raising=False)

    async def drive(run_id: str) -> Outcome:
        manager = StubManager(settings, {"run_id": run_id, "provider": row["name"]})
        manager.events.open(run_id)
        await CliEngine(settings).execute(
            manager,
            run_id,
            {
                "prompt": "hello there",
                "model": "cli-model",
                "role": "worker",
                "cwd": "",
                "gateway_session": "",
                "worktree": "",
            },
        )
        manager.events.close(run_id)
        return manager.outcomes[-1]

    async def run_both() -> list[Outcome]:
        # gather inside the loop asyncio.run starts: both children of the runs overlap
        return await asyncio.gather(*(drive(run_id) for run_id in run_ids))

    outcomes = asyncio.run(run_both())
    try:
        for index, run_id in enumerate(run_ids):
            other_run_id = run_ids[1 - index]
            own_dir = config_dir_for_run(run_id)
            other_dir = config_dir_for_run(other_run_id)
            lines = str(outcomes[index].output).splitlines()
            #: a finished run record holds one of the statuses the panel counts as final
            # (board_api.py:1595), never a status the record cannot store
            assert outcomes[index].status in board_api._PANEL_FINAL_STATUSES, outcomes[index]
            config_path = lines[0][len("CONFIG_PATH:"):].strip()
            #: the config file of a run sits under the directory of its own run id, and the two
            # runs of one provider row point at two different files
            assert config_path == str(own_dir / CONFIG_FILE_NAME), (run_id, config_path)
            assert config_path != str(other_dir / CONFIG_FILE_NAME), (run_id, config_path)
            #: both children listed the run directories while both runs were still live: the two
            # runs wrote into two directories, not into one shared directory
            seen_dirs = lines[1][len("RUN_DIRS:"):].split()
            assert run_id in seen_dirs and other_run_id in seen_dirs, (run_id, seen_dirs)
            assert not own_dir.is_dir(), f"the run {run_id} left its config directory behind"
    finally:
        #: bounded to the two run directories of this test: the engine removed them, this net keeps
        # the test clean when one of the assertions above fails
        for run_id in run_ids:
            cleanup_opencode_config(config_dir_for_run(run_id))


def test_cli_engine_of_a_spawn_failure_leaves_no_config_directory(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run whose binary cannot start builds its config first and still removes it: the except
    OSError path of execute returns inside the try, and the finally of the same try clears the
    directory of the run that never spawned a child (T018, criterion 4)."""
    _stage_profile(settings, "cli-test")
    row = _row(["definitely-not-a-cli-binary", "-c", "print(1)"])
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    config_dir = config_dir_for_run(RUN_ID)
    try:
        manager, outcome = _run_cli(settings, monkeypatch, row)
        del manager
        assert outcome.status == "failed" and outcome.error_code == "cli_unavailable", outcome
        assert not config_dir.is_dir(), "the refused run left its config directory"
    finally:
        #: bounded to the directory of this run: keeps the check clean when an assert above fails
        cleanup_opencode_config(config_dir)


def test_cli_engine_a_run_that_fails_leaves_no_config_directory(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cleanup of execute also runs on the failure path (T027): a child that exits with a code
    the row maps to a permanent failure built its own config file before it spawned, and the run
    record that holds the failure status has no config directory of its own left behind."""
    _stage_profile(settings, "cli-test")
    row = _row(
        [sys.executable, "-c", "import sys; sys.exit(3)"],
        prompt_pass="argument",
        exit_codes={"3": "permanent"},
    )
    row["env_vars"] = ["OPENAI_BASE_URL", "OPENAI_API_KEY"]
    config_dir = config_dir_for_run(RUN_ID)
    try:
        manager, outcome = _run_cli(settings, monkeypatch, row)
        del manager
        assert outcome.status == "failed" and outcome.error_code == "cli_error", outcome
        assert outcome.details["failure_class"] == PERMANENT, outcome.details
        assert outcome.status in board_api._PANEL_FINAL_STATUSES, outcome.status
        assert not config_dir.is_dir(), "the failed run left its config directory behind"
    finally:
        #: bounded to the directory of this run: the engine removed it, this net keeps the test
        # clean when an assertion above fails
        cleanup_opencode_config(config_dir)


def test_cli_engine_shipped_opencode_rows_ship_no_address_and_name_only_env_vars() -> None:
    """Both OpenCode rows of provider_templates.json ship an empty base_url, no literal address in
    any field and no key value: env_vars carries the NAMES of the base URL and the key reference
    the CLI reads, and cli_engine.py:_child_env fills them from the run's provider profile."""
    rows = [
        row
        for row in load_templates()
        if str(row.get("name") or "") in ("opencode", "opencodestrata")
    ]
    assert len(rows) == 2, rows
    for row in rows:
        assert row["base_url"] == "", row
        assert not any("://" in str(value) for value in row.values()), row
        assert row["env_vars"] == ["OPENAI_BASE_URL", "OPENAI_API_KEY"], row


def test_engine_contract_cli_jsonl_run_maps_its_lines_through_the_mapper_the_row_names(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One line per event of the fake CLI jsonl output: the usage line becomes a step entry, the
    result line the answer the run finishes with."""
    row = _row(
        [sys.executable, str(FAKE_CLI), "--mode", "jsonl"],
        output_mode="jsonl",
        mapper="opencode_events",
    )
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "completed" and outcome.output == FAKE_ANSWER, outcome
    entries = _entries(settings)
    assert [entry["kind"] for entry in entries] == ["step", "result"], entries
    assert entries[1]["text"] == FAKE_ANSWER, entries


def test_engine_contract_cli_resume_puts_the_spec_flag_and_the_session_id_in_argv(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The argv the fake CLI echoes is the argv the engine built: the resume items come from the
    resume_flag of the row, split into items, and only when the run carries a session id."""
    resumed_row = _row(
        [sys.executable, str(FAKE_CLI), "--mode", "argv"],
        resume_flag="--resume {session}",
    )
    manager, resumed = _run_cli(settings, monkeypatch, resumed_row, session="cli-session-1")
    del manager
    # the fake echoes every item it was given after the binary itself
    assert str(resumed.output).splitlines() == [
        "--mode",
        "argv",
        "--resume",
        "cli-session-1",
    ], resumed.output
    fresh_row = _row([sys.executable, str(FAKE_CLI), "--mode", "argv"])
    _, fresh = _run_cli(settings, monkeypatch, fresh_row)
    assert str(fresh.output).splitlines() == ["--mode", "argv"], fresh.output


def test_cli_engine_of_a_run_asked_for_a_worktree_passes_the_flag_of_its_row(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run whose request names a worktree gets the row's worktree flag and the name in argv; a run
    with no worktree in its request gets nothing, exactly as before the field existed."""
    row = _row([sys.executable, str(FAKE_CLI), "--mode", "argv"], worktree_flag="-w")
    manager, outcome = _run_cli(settings, monkeypatch, row, worktree="wt-1")
    del manager
    assert str(outcome.output).splitlines() == ["--mode", "argv", "-w", "wt-1"], outcome.output
    plain, plain_outcome = _run_cli(settings, monkeypatch, row)
    del plain
    assert str(plain_outcome.output).splitlines() == ["--mode", "argv"], plain_outcome.output


def test_cli_engine_of_a_resumed_run_leaves_the_worktree_flag_out_and_warns_in_the_events(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A resumed run asked for a worktree: argv has the resume flag and no worktree flag, and the
    event log holds one notice saying why the worktree was dropped."""
    row = _row([sys.executable, str(FAKE_CLI), "--mode", "argv"], worktree_flag="-w")
    manager, outcome = _run_cli(
        settings, monkeypatch, row, session="cli-session-1", worktree="wt-1"
    )
    del manager
    resumed_argv = str(outcome.output).splitlines()
    assert resumed_argv == ["--mode", "argv", "--session", "cli-session-1"], resumed_argv
    notices = [entry for entry in _entries(settings) if entry["kind"] == "notice"]
    assert len(notices) == 1, notices
    assert "-w" in notices[0]["text"] and "wt-1" in notices[0]["text"], notices[0]["text"]
    assert "resume" in notices[0]["text"].lower(), notices[0]["text"]


def test_cli_engine_opencode_spec_of_a_fresh_run_asked_for_a_worktree_puts_w_in_argv(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The OpenCode row ships worktree_flag "-w" (provider_templates.json:67): a run with no
    session that asks for a worktree gets the flag and the name appended to the argv of the row."""
    row = _opencode_row()
    _stage_profile(settings, "opencode")
    assert row["worktree_flag"] == "-w" and row["prompt_pass"] == "stdin", sorted(row)
    manager, outcome = _run_cli(settings, monkeypatch, row, worktree="wt-1")
    del manager
    #: the argv of provider_templates.json, filled by this run, the worktree items appended
    assert _echoed_argv(outcome.output) == [
        "--mode",
        "argv",
        "run",
        "--thinking",
        "--format",
        "json",
        "--model",
        "opencode/cli-model",
        "-w",
        "wt-1",
    ]


def test_cli_engine_opencode_spec_of_a_resumed_run_drops_w_and_logs_the_refusal(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OpenCode refuses "-w" with "--session" (docs/opencode-engine.md, "Worktree"): the argv of a
    resumed OpenCode run asked for a worktree ends with the resume items and holds no worktree
    item, and the event log holds one notice naming the flag, the name and the session."""
    row = _opencode_row()
    _stage_profile(settings, "opencode")
    manager, outcome = _run_cli(
        settings, monkeypatch, row, session="opencode-session-1", worktree="wt-1"
    )
    del manager
    argv = _echoed_argv(outcome.output)
    assert argv == [
        "--mode",
        "argv",
        "run",
        "--thinking",
        "--format",
        "json",
        "--model",
        "opencode/cli-model",
        "--session",
        "opencode-session-1",
    ], argv
    assert "-w" not in argv and "wt-1" not in argv, argv
    notices = [entry for entry in _entries(settings) if entry["kind"] == "notice"]
    assert len(notices) == 1, notices
    text = notices[0]["text"]
    assert "-w" in text and "wt-1" in text and "opencode-session-1" in text, text


def test_cli_engine_opencode_spec_with_no_worktree_flag_builds_the_argv_of_before_the_field(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row whose spec names no worktree_flag: the argv echoed by a run that asks for a worktree
    is the argv the same run builds with no worktree asked for, item for item."""
    row = _opencode_row(drop_worktree_flag=True)
    assert "worktree_flag" not in row, sorted(row)
    asked_manager, asked = _run_cli(settings, monkeypatch, row, worktree="wt-1")
    plain_manager, plain = _run_cli(settings, monkeypatch, row)
    del asked_manager, plain_manager
    asked_argv = _echoed_argv(asked.output)
    plain_argv = _echoed_argv(plain.output)
    assert asked_argv == plain_argv, (asked_argv, plain_argv)
    assert "-w" not in asked_argv and "wt-1" not in asked_argv, asked_argv


# the same skip as test_claude_engine.py:176: on the Windows host the stop of a child never runs
# the SIGTERM handler of the fake, so the 143 exit it answers with cannot be read
@pytest.mark.skipif(sys.platform == "win32", reason=POSIX_SIGTERM_REASON)
def test_cli_engine_opencode_cancel_sigterms_the_fake_cli_and_stops_the_run_cancelled(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fake OpenCode CLI of fixtures/opencode replays run_json.jsonl and exits 143 on SIGTERM:
    engine.cancel sends the stop signal of the row inside the grace of the row, the child answers
    with 143, and the finished run is cancelled by the cancelled set the manager keeps
    (cli_engine.py:729-731), whatever the exit table says."""
    row = _opencode_row(child=FAKE_OPENCODE, output_mode="jsonl")
    #: the shipped row names env_vars, so the run needs a profile holding the base URL and the key
    # (fake values), else the engine refuses it before it spawns
    _stage_profile(settings, "opencode")
    monkeypatch.setattr("ahawr_runner.cli_engine.load_templates", lambda: [row], raising=False)
    manager = StubManager(settings, {"run_id": RUN_ID, "provider": "opencode", "role": "worker"})
    manager.events.open(RUN_ID)
    engine = CliEngine(settings)
    expected_entries = _opencode_entries()

    async def drive() -> tuple[dict[str, Any] | None, int | None]:
        task = asyncio.create_task(
            engine.execute(
                manager,
                RUN_ID,
                {
                    "prompt": "hello opencode",
                    "model": "cli-model",
                    "role": "worker",
                    "cwd": "",
                    "gateway_session": "",
                    "worktree": "",
                },
            )
        )
        #: bound: OWNED_WAIT_SECONDS, the child spawning and replaying in milliseconds; the poll
        #: waits for the replayed stream in the event log, so the child has its stop handlers set
        deadline = time.monotonic() + OWNED_WAIT_SECONDS
        while time.monotonic() < deadline:
            if RUN_ID in engine._owned and len(_entries(settings)) >= len(expected_entries):
                break
            await asyncio.sleep(0.05)
        assert RUN_ID in engine._owned, "the fake OpenCode child was never started"
        assert len(_entries(settings)) >= len(expected_entries), (
            "the fake OpenCode child never replayed its stream",
            _entries(settings),
        )
        proc = engine._owned[RUN_ID][0]
        # runs.py:994-1005 marks the run cancelled, then stops it through the engine in a thread
        manager._cancelled.add(RUN_ID)
        stopped = await asyncio.to_thread(engine.cancel, RUN_ID)
        await task
        return stopped, proc.returncode

    config_dir = config_dir_for_run(RUN_ID)
    try:
        stopped, exit_code = asyncio.run(drive())
        manager.events.close(RUN_ID)
        assert stopped == {
            "run_id": RUN_ID,
            "signal": "SIGTERM",
            "grace_seconds": row["stop_grace_seconds"],
            "killed": False,
        }, stopped
        assert exit_code == 143, f"the fake OpenCode CLI exited {exit_code}, not 143 on SIGTERM"
        outcome = manager.outcomes[-1]
        assert outcome.status == "cancelled" and outcome.error_code == "cancelled", outcome
        assert outcome.details.get("exit_code") == 143, outcome.details
        #: the events of the run are the mapped lines of the replayed fixture, in order
        kinds = [entry["kind"] for entry in _entries(settings)]
        assert kinds == [entry["kind"] for entry in expected_entries], kinds
        #: the run built its own config for the fake CLI before it spawned, and the finally of
        # execute removes it on the cancelled path too (T027, criterion 2)
        assert not config_dir.is_dir(), "the cancelled run left its config directory"
    finally:
        #: bounded to the directory of this run: keeps the check clean when an assert above fails
        cleanup_opencode_config(config_dir)


def test_cli_engine_argv_of_a_run_of_the_shipped_opencode_row_is_literal_tokens(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The argv a run of the shipped OpenCode row builds, item by item: the argv of
    provider_templates.json with {model} filled by the provider/model pair of the run and the
    prompt passed as the path of the file the engine wrote for it (cli_engine.py:_argv_of). The
    engine hands that list to create_subprocess_exec, so no shell ever reads it: no argv item
    carries a quote, a dollar sign, a backtick, a semicolon, a pipe or an ampersand, and the prompt
    of the run is nowhere in the argv. The run answers through the mapper the row names
    (engine_builtins.py) over the stream the fixtures stage (fixtures/opencode/run_json.jsonl):
    with the mapper or the stream missing the run fails before it has an answer to check."""
    row = _opencode_row(child=FAKE_OPENCODE, output_mode="jsonl")
    _stage_profile(settings, "opencode")
    manager, outcome = _run_cli(settings, monkeypatch, row, prompt=SHELLISH_PROMPT)
    del manager
    assert outcome.status == "completed", outcome
    #: the command the run recorded is its argv, then the names the child got, redacted
    env_part = " ".join(f"{name}={REDACTED_VALUE}" for name in row["env_vars"])
    command = str(outcome.details["command"])
    assert command.endswith(env_part), command
    argv = command[: len(command) - len(env_part) - 1].split()
    #: argv[0] and argv[1] name the fake OpenCode child of these tests, argv[2] and argv[3] select
    #: its replay mode; the rest is the argv of the shipped row with its placeholders filled
    assert argv[:-1] == [
        sys.executable,
        str(FAKE_OPENCODE),
        "--mode",
        "argv",
        "run",
        "--thinking",
        "--format",
        "json",
        "--model",
        _child_model("cli-model", "opencode"),
    ], argv
    assert Path(argv[-1]).name == "prompt.txt", argv
    assert not any(any(char in item for char in SHELL_META_CHARS) for item in argv), argv
    assert SHELLISH_PROMPT not in command, command
    #: the entries of the run are the mapped lines of the replayed fixture stream, the last of them
    #: the result the run answered with
    entries = _entries(settings)
    assert [entry["kind"] for entry in entries] == [
        entry["kind"] for entry in _opencode_entries()
    ], entries
    assert entries[-1]["kind"] == "result", entries[-1]


def test_cli_engine_a_prompt_that_reads_like_a_shell_command_reaches_the_child_as_a_file(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The prompt of a run never travels as a string a shell could read: the engine writes it to the
    file the {prompt_file} item of argv names, and the child that reads that file answers with the
    prompt exactly as it was written (cli_engine.py: execute writes the prompt file, _argv_of
    formats every argv item of the spec). Had a shell expanded the prompt, $HOME would come back as
    a path, $(id) and `id` as command output, and the quote as a broken argument."""
    row = _opencode_row(child=FAKE_CLI, output_mode="jsonl")
    #: the fake CLI of these tests in jsonl mode, the argv of the row otherwise unchanged: in this
    #: mode the fake reads the prompt file the last argv item names and answers with its content
    row["argv"] = [sys.executable, str(FAKE_CLI), "--mode", "jsonl", *row["argv"][4:]]
    _stage_profile(settings, "opencode")
    manager, outcome = _run_cli(settings, monkeypatch, row, prompt=SHELLISH_PROMPT)
    del manager
    assert outcome.status == "completed", outcome
    assert outcome.output == f"fake-cli: {SHELLISH_PROMPT}", outcome.output
    results = [entry for entry in _entries(settings) if entry["kind"] == "result"]
    assert results and results[-1]["text"] == f"fake-cli: {SHELLISH_PROMPT}", results


def test_cli_engine_env_vars_of_the_shipped_row_reach_the_child_with_the_values_of_its_profile(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every name the shipped OpenCode row declares in env_vars arrives in the environment of the
    child with the value the provider profile of the run holds for it (cli_engine.py:_child_env).
    The child writes those values as one jsonl result event, so the run answers through the mapper
    the row names (engine_builtins.py): a row naming a mapper the registry does not have is refused
    before it spawns, and there is no answer to compare then."""
    row = _opencode_row(child=FAKE_CLI, output_mode="jsonl")
    #: the child code holds no braces: validate_cli_spec treats every {...} of an argv item as a
    #: placeholder, so the jsonl payload is built with dict(...) instead of a literal object
    row["argv"] = [sys.executable, "-c", ENV_EVENT_CODE, *row["env_vars"]]
    _stage_profile(settings, "opencode")
    manager, outcome = _run_cli(settings, monkeypatch, row)
    del manager
    assert outcome.status == "completed", outcome
    profile_values = " ".join(PROFILE_VALUES[name] for name in row["env_vars"])
    assert str(outcome.output) == profile_values, outcome.output
    results = [entry for entry in _entries(settings) if entry["kind"] == "result"]
    assert results and results[-1]["text"] == profile_values, results


def test_cli_engine_dummy_key_of_a_run_reaches_the_child_and_nothing_the_run_records(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The API key of the provider reaches the CLI child through one path only: the environment of
    that child. The argv the engine builds, the command line it records and logs, the stdout it
    captured, the stderr tail it stored, the entries it wrote and the stream the fixtures stage hold
    no value of it (cli_engine.py:_argv_of, _redacted_command). A dummy marker stands for the key.
    The run answers through the mapper the row names over the staged fixture stream, so the guard
    checks the state that mapper registration and that stream built."""
    row = _opencode_row(child=FAKE_OPENCODE, output_mode="jsonl")
    #: the profile holds the marker as the key and a base URL, the two names the shipped row
    #: declares: without them _child_env refuses the run before it spawns
    settings.providers[provider_key("opencode")] = ProviderProfile(
        name="opencode",
        env={
            "OPENAI_API_KEY": DUMMY_KEY_VALUE,
            "OPENAI_BASE_URL": PROFILE_VALUES["OPENAI_BASE_URL"],
        },
    )
    #: the spec of the shipped row, read before this test replaces the templates it loads
    spec = _spec_for_provider("opencode")
    argv = _argv_of(
        spec,
        model="opencode/cli-model",
        cwd="",
        session="",
        prompt_file="prompt.txt",
        prompt=SHELLISH_PROMPT,
    )
    with caplog.at_level(logging.INFO, logger="ahawr_runner.cli_engine"):
        manager, outcome = _run_cli(settings, monkeypatch, row, prompt=SHELLISH_PROMPT)
    del manager
    assert outcome.status == "completed", outcome
    #: a child that reports only the declared names it can see in its environment proves they were
    #: set for it: cli_engine._child_env adds a name only when the profile holds a value for it, and
    #: reporting the names keeps the marker out of the answer of that run as well
    present_row = dict(row)
    present_row["argv"] = [sys.executable, "-c", ENV_PRESENT_CODE, *row["env_vars"]]
    present_manager, present_outcome = _run_cli(settings, monkeypatch, present_row)
    del present_manager
    assert present_outcome.status == "completed", present_outcome
    assert str(present_outcome.output) == ",".join(row["env_vars"]), present_outcome.output
    assert DUMMY_KEY_VALUE not in str(present_outcome.output), present_outcome.output
    assert DUMMY_KEY_VALUE not in argv, argv
    command = str(outcome.details["command"])
    assert command and DUMMY_KEY_VALUE not in command, command
    assert f"OPENAI_API_KEY={REDACTED_VALUE}" in command, command
    logged = [rec.message for rec in caplog.records if f"cli run {RUN_ID}:" in rec.message]
    assert logged and DUMMY_KEY_VALUE not in logged[0], logged
    assert DUMMY_KEY_VALUE not in str(outcome.output), outcome.output
    assert DUMMY_KEY_VALUE not in json.dumps(_entries(settings)), _entries(settings)
    #: the fixture stream the run replayed carries no value of any key either
    assert DUMMY_KEY_VALUE not in OPENCODE_STREAM.read_text(encoding="utf-8"), OPENCODE_STREAM
    #: a run whose child writes its own argv to stderr: the tail the engine stored is the argv of
    #: that run, and the marker is in neither the tail nor the command of the run
    stderr_row = dict(row)
    stderr_row["output_mode"] = "text"
    stderr_row["argv"] = [sys.executable, "-c", STDERR_ARGV_CODE, *row["argv"][4:]]
    stderr_manager, stderr_outcome = _run_cli(
        settings, monkeypatch, stderr_row, prompt=SHELLISH_PROMPT
    )
    del stderr_manager
    stderr_tail = str(stderr_outcome.details.get("stderr_tail", ""))
    assert stderr_tail.strip(), stderr_outcome.details
    assert DUMMY_KEY_VALUE not in stderr_tail, stderr_tail
    assert SHELLISH_PROMPT not in stderr_tail, stderr_tail


def test_usage_of_sums_the_steps_under_the_claude_code_keys() -> None:
    steps = [
        {"kind": "step", "input_tokens": 10, "output_tokens": 5, "cache_read_tokens": 100},
        {"kind": "step", "input_tokens": 20, "output_tokens": 7, "cache_write_tokens": 3},
        {"kind": "text", "text": "x"},
    ]
    manager = SimpleNamespace(events=SimpleNamespace(read=lambda _run_id: (steps, 0)))
    assert cli_engine._usage_of(manager, "run_x") == {
        "input_tokens": 30,
        "output_tokens": 12,
        "cache_read_input_tokens": 100,
        "cache_creation_input_tokens": 3,
    }
    empty = SimpleNamespace(events=SimpleNamespace(read=lambda _run_id: ([], 0)))
    assert cli_engine._usage_of(empty, "run_x") == {}
