"""Characterization tests of the Codex engine through the run manager (T020).

Each test pins one operation of the engine contract (docs/engine-contract.md:25-32) as it behaves
today through the API entry points a later migration must keep: the bind result of `POST /v1/runs`,
the execute result of a finished run, the entries `CodexEventMapper.feed` writes to the event log,
the `POST /v1/runs/{run_id}/cancel` route (the manager terminates the process, no engine module
cancels it), the failure class `classify_failure` stores on the run row, and the absence of an
`enabled()` gate for codex. The source is unchanged: no behaviour is added here, only the current
one is recorded. The fake Codex CLI, its fixtures and the helpers are reused from
test_codex_run.py.
"""

from __future__ import annotations

import stat
import sys
import time
from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from ahawr_runner import codex_run
from ahawr_runner.api import create_app
from ahawr_runner.codex_events import CONTEXT_OVERFLOW, OTHER, PERMANENT, TRANSIENT
from ahawr_runner.config import Settings, _providers
from ahawr_runner.engine_builtins import register_builtin_engines
from ahawr_runner.engine_contract import engine_for, registered_engine_names
from ahawr_runner.store import Store

from . import test_codex_run
from .conftest import calls, wait_for
from .test_codex_run import ARGV_END, FAKE_CODEX, FINAL_MESSAGE, THREAD_ID, codex_argvs, kinds_of
from .test_hermes_engine import _stored_run
from .test_runs import start

#: The fake Codex CLI and its settings fixtures are reused from test_codex_run.py, aliased to the
#: test parameter names instead of redefined here (as in test_hermes_engine.py).
codex_log = test_codex_run.codex_log
codex_settings = test_codex_run.codex_settings

#: the fake Codex CLI sleeps this long before it prints its fixture, so a cancel reaches a process
#: that is still alive; the sleep is longer than the poll that waits for the process to appear
SLOW_FAKE_CODEX_SECONDS = 3.0
#: bound of the poll that waits for the run's CLI process to be registered (spawn takes ms)
PROCESS_WAIT_SECONDS = 5.0

#: a fixture the fake CLI has no name for: exit code 1 and no turn.failed event, which is the
#: shape classify_failure maps to (other, cli_error) (codex_events.py:144-145)
CLI_ERROR_FIXTURE: str = (
    "# exit_code: 1\n"
    '{"type":"thread.started","thread_id":"0195a1c2-7d3e-7c10-9a4b-2f6e1d8c0a11"}\n'
    '{"type":"turn.started"}\n'
)


@pytest.fixture
def codex_slow_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The fake Codex wrapper of test_codex_run.py, with a sleep so cancel lands mid-run."""
    log = tmp_path / "codex-argv.txt"
    wrapper = tmp_path / "codex-slow"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'printf \'%s\\n\' "$@" "{ARGV_END}" >> "{log}"\n'
        f"sleep {SLOW_FAKE_CODEX_SECONDS}\n"
        f'exec "{sys.executable}" "{FAKE_CODEX}" "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(codex_run, "CODEX_BIN", str(wrapper))
    return log


@pytest.fixture
def codex_cli_error_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake Codex wrapper whose fixture is a file this test writes, selected by path."""
    fixture = tmp_path / "cli-error.jsonl"
    fixture.write_text(CLI_ERROR_FIXTURE, encoding="utf-8")
    wrapper = tmp_path / "codex-cli-error"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'export FAKE_CODEX_FIXTURE="{fixture}"\n'
        f'exec "{sys.executable}" "{FAKE_CODEX}" "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(codex_run, "CODEX_BIN", str(wrapper))
    return fixture


def test_engine_contract_codex_bind_of_a_new_session_creates_a_generated_id(
    codex_settings: Settings, codex_log: Path
) -> None:
    with TestClient(create_app(codex_settings)) as client:
        run = start(client, provider="codexlocal", role="worker", input="add sub()")
        claude_id = str(run["claude_session_id"])
        assert UUID(claude_id), claude_id
        assert run["session_created"] is True, run
        assert claude_id == str(run["session_id"])
        wait_for(client, str(run["run_id"]))
    # codex_run.bind (codex_run.py:48-51) generates the id when the request carries none, and
    # binds the session row to it, so nothing is resumed on the first run
    assert kinds_of(codex_settings, str(run["run_id"]))[0]["resume"] is False
    (first_argv,) = codex_argvs(codex_log)
    assert "resume" not in first_argv and THREAD_ID not in first_argv, first_argv
    # codex_app_server defaults to False (config.py:790), so the app-server branch of execute
    # (codex_run.py:127-129) is not reached: the run goes through `codex exec --json`
    assert codex_settings.codex_app_server is False, codex_settings.codex_app_server
    assert first_argv[0] == "exec" and "--json" in first_argv, first_argv


def test_engine_contract_codex_bind_of_a_known_session_resumes_the_captured_thread(
    codex_settings: Settings, codex_log: Path
) -> None:
    with TestClient(create_app(codex_settings)) as client:
        first = start(client, provider="codexlocal", role="worker", input="add sub()")
        wait_for(client, str(first["run_id"]))
        second = start(
            client,
            provider="codexlocal",
            role="worker",
            session_id=str(first["session_id"]),
            input="continue",
        )
        assert second["claude_session_id"] == THREAD_ID, second
        assert second["session_created"] is False, second
        assert second["session_id"] == str(first["session_id"])
        wait_for(client, str(second["run_id"]))
    # the thread id written back at codex_run.py:230-231 is what the next bind resumes
    session = Store(codex_settings.data_dir / "runner.sqlite").get_session(str(first["session_id"]))
    assert session and session["claude_session_id"] == THREAD_ID, session
    (second_argv,) = codex_argvs(codex_log)[1:2]
    assert "resume" in second_argv and THREAD_ID in second_argv, second_argv
    assert kinds_of(codex_settings, str(second["run_id"]))[0]["resume"] is True


def test_engine_contract_codex_bind_of_a_fresh_retry_never_resumes_the_thread(
    codex_settings: Settings, codex_log: Path
) -> None:
    profile = replace(codex_settings.providers["CODEXLOCAL"], retry_fresh_session=True)
    object.__setattr__(
        codex_settings,
        "providers",
        {"CODEXLOCAL": profile, "PLAIN": codex_settings.providers["PLAIN"]},
    )
    with TestClient(create_app(codex_settings)) as client:
        first = start(client, provider="codexlocal", role="worker", input="add sub()")
        wait_for(client, str(first["run_id"]))
        retry = start(
            client,
            provider="codexlocal",
            role="worker",
            session_id=str(first["session_id"]),
            input="continue",
        )
        # the fresh branch of bind (codex_run.py:53-56) rebinds the row to the runner session id
        assert retry["claude_session_id"] == str(first["session_id"]), retry
        assert retry["session_created"] is False, retry
        wait_for(client, str(retry["run_id"]))
    argvs = codex_argvs(codex_log)
    assert len(argvs) == 2, argvs
    assert "resume" not in argvs[1] and THREAD_ID not in argvs[1], argvs[1]
    assert kinds_of(codex_settings, str(retry["run_id"]))[0]["resume"] is False


def test_engine_contract_codex_execute_of_a_completed_run_stores_cost_turns_and_exit_code(
    codex_settings: Settings, codex_log: Path
) -> None:
    del codex_log  # the result is read from the run row, not from the CLI argv
    with TestClient(create_app(codex_settings)) as client:
        run = start(client, provider="codexlocal", role="worker", input="add sub()")
        done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "completed", done
    assert done["output"] == FINAL_MESSAGE, done
    assert done["error"] == "" and done["http_code"] is None, done
    # success.jsonl usage at the profile's (1.0, 2.0, 0.5, 0.0) per-million rates:
    # 400 input, 800 cache read, 0 cache write, 90 output, 30 reasoning (codex_cost.py:25-32)
    assert done["cost_usd"] == pytest.approx(0.00098), done
    assert done["num_turns"] == 1, done
    assert done["context_tokens"] is None, done  # _finish gets no StreamState for a codex run
    stored = _stored_run(codex_settings, str(run["run_id"]))
    assert stored["details"]["exit_code"] == 0, stored["details"]
    assert stored["details"]["num_turns"] == 1, stored["details"]
    assert "failure_class" not in stored["details"], stored["details"]
    assert "stderr_tail" not in stored["details"], stored["details"]


def test_engine_contract_codex_map_event_of_a_turn_writes_the_ordered_entries(
    codex_settings: Settings, codex_log: Path
) -> None:
    del codex_log
    with TestClient(create_app(codex_settings)) as client:
        run = start(client, provider="codexlocal", role="worker", input="add sub()")
        wait_for(client, str(run["run_id"]))
    events = kinds_of(codex_settings, str(run["run_id"]))
    probe = next(e for e in events if e["kind"] == "context_window")
    assert probe["source"] in ("probe", "static") and "window" in probe, probe
    mapped = [e for e in events if e["kind"] != "context_window"]
    assert [e["kind"] for e in mapped] == [
        "prompt",
        "thinking",
        "tool_use",
        "tool_result",
        "tool_use",
        "tool_result",
        "tool_use",
        "tool_result",
        "text",
        "step",
        "end",
    ], mapped
    assert mapped[0]["text"] == "add sub()" and mapped[0]["resume"] is False, mapped[0]
    assert mapped[1]["text"] == "Read calc.py before editing it.", mapped[1]
    tool_uses = [e for e in mapped if e["kind"] == "tool_use"]
    assert [t["name"] for t in tool_uses] == ["Bash", "file_change", "mcp__docs__lookup"], tool_uses
    assert [t["step"] for t in tool_uses] == [1, 1, 1], tool_uses
    results = [e for e in mapped if e["kind"] == "tool_result"]
    assert [r["text"] for r in results] == ["def sub(a, b):\n    return a + b\n", "", "no match"], (
        results
    )
    assert all(r["is_error"] is False for r in results), results
    assert mapped[8]["kind"] == "text" and mapped[8]["text"] == FINAL_MESSAGE, mapped[8]
    step = next(e for e in mapped if e["kind"] == "step")
    assert step["step"] == 1 and step["model"] == "", step
    assert step["input_tokens"] == 400 and step["cache_read_tokens"] == 800, step
    assert step["cache_write_tokens"] == 0 and step["output_tokens"] == 90, step
    assert step["reasoning_output_tokens"] == 30, step
    assert mapped[-1]["kind"] == "end" and mapped[-1]["status"] == "completed", mapped[-1]
    assert mapped[-1]["error_code"] == "" and mapped[-1]["error"] == "", mapped[-1]


def test_engine_contract_codex_cancel_terminates_the_process_and_stores_cancelled(
    codex_settings: Settings, codex_slow_log: Path
) -> None:
    app = create_app(codex_settings)
    with TestClient(app) as client:
        manager = app.state.manager  # the RunManager the lifespan installs (api.py:300-301)
        run = start(client, provider="codexlocal", role="worker", input="add sub()")
        run_id = str(run["run_id"])
        # bound: the process is registered within PROCESS_WAIT_SECONDS (the probe and spawn take ms)
        deadline = time.monotonic() + PROCESS_WAIT_SECONDS
        while run_id not in manager._procs and time.monotonic() < deadline:
            time.sleep(0.05)
        assert run_id in manager._procs, "the fake CLI was still running when the stop call arrived"
        stop = client.post(f"/v1/runs/{run_id}/cancel")
        assert stop.status_code == 200, stop.text
        done = wait_for(client, run_id)
    assert done["status"] == "cancelled", done
    assert done["error"] == {"code": "cancelled", "message": "Run was cancelled."}, done
    assert done["output"] == "" and done["num_turns"] == 0, done
    assert done["cost_usd"] == 0.0, done
    stored = _stored_run(codex_settings, run_id)
    assert stored["error_code"] == "cancelled", stored
    # the cancelled branch of _outcome (codex_run.py:365-366) wins before classify_failure, and
    # the manager's _terminate_proc (runs.py:1010-1028) killed the process before it printed
    assert "failure_class" not in stored["details"], stored["details"]
    assert stored["details"]["exit_code"] != 0, stored["details"]
    assert codex_argvs(codex_slow_log), "the CLI argv was logged before the sleep it was killed in"
    events = kinds_of(codex_settings, run_id)
    assert not any(e["kind"] in ("text", "step") for e in events), events
    assert events[-1]["kind"] == "end" and events[-1]["status"] == "cancelled", events[-1]
    assert (
        events[-1]["error_code"] == "cancelled"
        and events[-1]["error"] == "Run was cancelled."
    ), events[-1]


@pytest.mark.parametrize(
    "fixture_directive, failure_class, error_code, error_message",
    [
        (
            "[[fixture:transient_rate_limit]]",
            TRANSIENT,
            "rate_limit",
            "Rate limit reached for this model. Please try again later.",
        ),
        (
            "[[fixture:permanent_auth]]",
            PERMANENT,
            "auth_error",
            "unexpected status 401 Unauthorized: invalid API key",
        ),
        (
            "[[fixture:context_overflow]]",
            CONTEXT_OVERFLOW,
            "context_overflow",
            "Your input exceeds the context window of this model. Please adjust your input and "
            "try again.",
        ),
    ],
)
def test_engine_contract_codex_classify_failure_of_a_turn_failed_event(
    codex_settings: Settings,
    codex_log: Path,
    fixture_directive: str,
    failure_class: str,
    error_code: str,
    error_message: str,
) -> None:
    del codex_log
    with TestClient(create_app(codex_settings)) as client:
        run = start(client, provider="codexlocal", role="worker", input=fixture_directive)
        done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "failed", done
    assert done["error"] == {"code": error_code, "message": error_message}, done
    assert done["http_code"] is None, done  # _result passes no http code to Outcome
    stored = _stored_run(codex_settings, str(run["run_id"]))
    assert stored["details"]["failure_class"] == failure_class, stored["details"]
    assert stored["details"]["exit_code"] == 1, stored["details"]
    if failure_class == TRANSIENT:
        # the error line of the fixture maps to a retry entry with no attempt or status yet
        events = kinds_of(codex_settings, str(run["run_id"]))
        retry = next(e for e in events if e["kind"] == "retry")
        assert retry["attempt"] is None and retry["max_retries"] is None, retry
        assert retry["status"] is None and retry["delay_ms"] is None, retry
        assert "429 Too Many Requests" in str(retry["error"]), retry


def test_engine_contract_codex_classify_failure_of_a_cli_exit_without_a_failed_turn_is_other(
    codex_settings: Settings, codex_cli_error_bin: Path
) -> None:
    del codex_cli_error_bin  # the fixture file and the wrapper are set up by the fixture
    with TestClient(create_app(codex_settings)) as client:
        run = start(client, provider="codexlocal", role="worker", input="add sub()")
        done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "failed", done
    # no turn.failed event, so _result (codex_run.py:393-394) builds the exit-code message
    assert done["error"] == {
        "code": "cli_error",
        "message": "Codex CLI stopped with exit code 1.",
    }, done
    stored = _stored_run(codex_settings, str(run["run_id"]))
    assert stored["details"]["failure_class"] == OTHER, stored["details"]
    assert stored["details"]["exit_code"] == 1, stored["details"]
    assert stored["output"] == "", stored


def test_engine_contract_codex_enabled_has_no_gate_and_the_registry_resolves_codex(
    codex_settings: Settings, codex_log: Path, tmp_path: Path
) -> None:
    # config._engine (config.py:375-382): codex is in ENGINES (config.py:201) with no flag to gate
    _providers({"CLAUDE_RUNNER_PROVIDER_CODEXLOCAL__ENGINE": "codex"})
    with pytest.raises(ValueError) as exc:
        _providers({"CLAUDE_RUNNER_PROVIDER_CODEXLOCAL__ENGINE": "ghost"})
    # config._engine (config.py:429-431) lists ENGINES = ("claude", "codex") and the engines of the
    # gates that are on; no gate is on here, so the refusal names exactly those two.
    assert str(exc.value) == (
        "provider CODEXLOCAL: ENGINE must be one of claude, codex, got 'ghost'"
    )
    register_builtin_engines()
    assert "codex" in registered_engine_names(), registered_engine_names()
    # the adapter built by the factory has no gate: no setting restricts ENGINE=codex
    assert engine_for("codex", codex_settings).enabled() is True, "codex has no enabled() gate"
    app = create_app(codex_settings)
    with TestClient(app) as client:
        manager = app.state.manager  # the RunManager the lifespan installs (api.py:300-301)
        # RunManager._engine no longer exists: RunManager._run_engine (runs.py:422-460) returns the
        # engine NAME the run binds on, and a profile with ENGINE=codex keeps that name. The "no
        # gate" half of the check stays as engine_for("codex", ...).enabled() is True above, so the
        # assertion is repaired to the name the registry really resolves rather than dropped.
        engine = manager._run_engine(codex_settings.providers["CODEXLOCAL"])
        assert engine == "codex", engine
        run = start(client, provider="codexlocal", role="worker", input="add sub()")
        done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "completed", done
    assert codex_argvs(codex_log), "the codex branch reached the fake Codex CLI"
    assert not calls(tmp_path), "the Claude Code fake CLI was not called for a codex provider"
