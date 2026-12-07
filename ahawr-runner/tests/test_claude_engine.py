"""Characterization tests of the Claude Code path through the run manager (T024).

Each test pins one operation of the engine contract (docs/engine-contract.md:25-32) as it behaves
today through the API entry points a later migration must keep: the bind result of `POST /v1/runs`,
the execute result of a finished run, the entries `claude_cli.StreamState.feed` writes to the event
log, the `POST /v1/runs/{run_id}/cancel` route (the manager terminates the process, no engine module
cancels it), the error code and http status `claude_cli.classify` maps a failed process to, and the
absence of a registry entry and an `enabled()` gate for claude. The source is unchanged: no
behaviour is added here, only the current one is recorded. The fake CLI, the run helper and the
event reader are reused from the existing claude and engine-contract tests.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from ahawr_runner.api import create_app
from ahawr_runner.claude_cli import transcript_exists
from ahawr_runner.config import ProviderProfile, Settings, _providers
from ahawr_runner.engine_builtins import register_builtin_engines
from ahawr_runner.engine_contract import UnknownEngineError, engine_for, registered_engine_names
from ahawr_runner.runs import _group_alive

from .conftest import calls, wait_for
from .test_codex_run import kinds_of
from .test_hermes_engine import _stored_run
from .test_runs import start

#: the fake CLI sleeps this long after its init event (fake_claude.py), so the cancel request
#: reaches a process that is still running and the group kill is measurable
SLOW_FAKE_SECONDS = 30.0
#: bound of the poll that waits for the run's CLI process to be registered (spawn takes ms)
PROCESS_WAIT_SECONDS = 5.0

#: cancel signals the CLI's process group with os.killpg (runs.py:100-104, :886-893), which is
#: POSIX-only: the kill assertions of the cancel test cannot run on Windows
POSIX_KILL_REASON = "the cancel path signals the process group with os.killpg, which is POSIX-only"


def test_engine_contract_claude_bind_of_a_new_session_creates_a_generated_id(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    run = start(client, role="worker")
    claude_id = str(run["claude_session_id"])
    assert UUID(claude_id), claude_id
    assert run["session_created"] is True, run
    assert claude_id == str(run["session_id"]), run
    wait_for(client, str(run["run_id"]))
    # RunManager._bind (runs.py:424-451) generates a uuid when the request carries no session id,
    # so nothing is resumed on the first run of a session
    events = kinds_of(settings, str(run["run_id"]))
    assert events[0]["kind"] == "prompt" and events[0]["resume"] is False, events[0]
    (first_call,) = calls(tmp_path)
    first_args = first_call["args"]
    assert "--session-id" in first_args and "--resume" not in first_args, first_args
    assert claude_id in first_args, first_args


def test_engine_contract_claude_bind_of_a_session_with_a_transcript_resumes_it(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    first = start(client, role="worker")
    claude_id = str(first["claude_session_id"])
    wait_for(client, str(first["run_id"]))
    # claude_cli.transcript_exists (claude_cli.py:35-40) is what makes _bind resume: the fake CLI
    # wrote <id>.jsonl under CLAUDE_CONFIG_DIR/projects/<project>/ during the first run
    assert transcript_exists(claude_id), claude_id
    second = start(client, role="worker", session_id=str(first["session_id"]), input="continue")
    assert second["claude_session_id"] == claude_id, second
    assert second["session_created"] is False, second
    assert second["session_id"] == str(first["session_id"]), second
    wait_for(client, str(second["run_id"]))
    assert kinds_of(settings, str(second["run_id"]))[0]["resume"] is True
    second_args = calls(tmp_path)[1]["args"]
    assert "--resume" in second_args and claude_id in second_args, second_args


def test_engine_contract_claude_bind_of_a_fresh_retry_starts_a_new_claude_session(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    # settings.retry_fresh_session_for (config.py:993-999) drives the fresh branch of _bind,
    # which runs.py:380 passes to _bind as fresh=True
    object.__setattr__(settings, "retry_fresh_session", True)
    first = start(client, role="worker")
    claude_id = str(first["claude_session_id"])
    wait_for(client, str(first["run_id"]))
    second = start(client, role="worker", session_id=str(first["session_id"]), input="continue")
    fresh_id = str(second["claude_session_id"])
    assert fresh_id != claude_id and UUID(fresh_id), second
    assert second["session_created"] is True, second
    assert transcript_exists(claude_id), "the retry leaves the old transcript for a later resume"
    wait_for(client, str(second["run_id"]))
    assert kinds_of(settings, str(second["run_id"]))[0]["resume"] is False
    second_args = calls(tmp_path)[1]["args"]
    assert "--resume" not in second_args and fresh_id in second_args, second_args


def test_engine_contract_claude_execute_of_a_completed_run_stores_cost_turns_and_exit_code(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    del tmp_path  # the result is read from the run view and the run row, not from the CLI argv
    run = start(client, role="worker")
    done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "completed", done
    assert done["output"] == "echo[1]: hello", done
    assert done["error"] == "" and done["http_code"] is None, done
    # fake_claude.py emits num_turns 1, total_cost_usd 0.001 and duration_api_ms 1000 for one turn
    assert done["cost_usd"] == 0.001 and done["api_ms"] == 1000, done
    assert done["num_turns"] == 1 and done["context_tokens"] == 1015, done
    assert done["permission_denials"] == [], done
    stored = _stored_run(settings, str(run["run_id"]))
    assert stored["details"]["exit_code"] == 0, stored["details"]
    assert stored["details"]["subtype"] == "success", stored["details"]
    assert stored["details"]["num_turns"] == 1, stored["details"]
    assert stored["details"]["run_duration_api_ms"] == 1000, stored["details"]
    # claude_cli.classify (claude_cli.py:420) returns an Outcome with no failure class: only
    # the codex and hermes mappers store one (docs/engine-contract.md:103-114)
    assert "failure_class" not in stored["details"], stored["details"]
    assert "stderr_tail" not in stored["details"], stored["details"]


def test_engine_contract_claude_map_event_of_a_tool_turn_writes_the_ordered_entries(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    del tmp_path  # the fake CLI logs its argv, but this test reads the stored events
    run = start(client, role="worker", input="[[tools]]")
    run_id = str(run["run_id"])
    wait_for(client, run_id)
    events = kinds_of(settings, run_id)
    # settings.live_tokens is True (config.py:764, :934) so build_command adds
    # --include-partial-messages (claude_cli.py:153) and StepTracker streams
    assert [e["kind"] for e in events] == [
        "prompt",
        "init",
        "step",
        "thinking",
        "tool_use",
        "tool_result",
        "text",
        "step",
        "result",
        "end",
    ], events
    assert events[0]["text"] == "[[tools]]" and events[0]["resume"] is False, events[0]
    assert events[1]["kind"] == "init" and events[1]["model"] == "sonnet", events[1]
    # the first assistant message of the turn opens its step (deduped by message id,
    # events.py:275-281), and EventLog writes the closed step entries before the block entries
    # of the next request (events.py:368-370), so the step entry lands with the usage of that
    # message, before the thinking and tool_use entries it tags
    assert events[2]["step"] == 1 and events[2]["model"] == "sonnet", events[2]
    assert events[2]["input_tokens"] == 50 and events[2]["output_tokens"] == 7, events[2]
    assert events[3]["text"] == "I should read calc.py." and events[3]["step"] == 1, events[3]
    assert events[4]["name"] == "Read" and events[4]["step"] == 1, events[4]
    assert events[4]["input"] == {"file_path": "calc.py"}, events[4]
    assert events[5]["is_error"] is False and "def sub(a, b):" in str(events[5]["text"]), events[5]
    assert "step" not in events[5], events[5]  # EventLog tags only thinking/text/tool_use
    assert events[6]["kind"] == "text" and events[6]["text"] == "echo[1]: [[tools]]", events[6]
    assert events[6]["step"] == 2, events[6]
    assert events[7]["step"] == 2 and events[7]["input_tokens"] == 10, events[7]
    assert events[7]["cache_read_tokens"] == 1000 and events[7]["output_tokens"] == 5, events[7]
    # the step closes on the message_stop stream event, which the buffered partial messages
    # produce; the wall-clock duration of a fake CLI turn is not pinned here
    assert events[7]["cache_write_tokens"] == 0 and events[7]["stream_buffered"] is True, events[7]
    assert events[8]["subtype"] == "success" and events[8]["is_error"] is False, events[8]
    assert events[8]["num_turns"] == 1 and events[8]["cost_usd"] == 0.001, events[8]
    assert events[-1]["kind"] == "end" and events[-1]["status"] == "completed", events[-1]
    assert events[-1]["error_code"] == "" and events[-1]["error"] == "", events[-1]


@pytest.mark.skipif(sys.platform == "win32", reason=POSIX_KILL_REASON)
def test_engine_contract_claude_cancel_terminates_the_process_and_stores_cancelled(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    del tmp_path  # the fake CLI writes its pid file in the test workspace, not in tmp_path
    app = create_app(settings)
    with TestClient(app) as cancel_client:
        manager = app.state.manager  # the RunManager the lifespan installs (api.py:300-301)
        run = start(cancel_client, role="worker", input=f"[[sleep:{SLOW_FAKE_SECONDS}]]")
        run_id = str(run["run_id"])
        # bound: the process is registered within PROCESS_WAIT_SECONDS (spawn takes ms)
        deadline = time.monotonic() + PROCESS_WAIT_SECONDS
        while run_id not in manager._procs and time.monotonic() < deadline:
            time.sleep(0.05)
        assert run_id in manager._procs, "the fake CLI was still running when the cancel arrived"
        pid = manager._procs[run_id].pid
        stop = cancel_client.post(f"/v1/runs/{run_id}/cancel")
        assert stop.status_code == 200, stop.text
        done = wait_for(cancel_client, run_id)
    assert done["status"] == "cancelled", done
    # the cancelled branch of claude_cli.classify (claude_cli.py:447-448) wins before the error
    # rules, so the process exit code never reaches the run row as a failure
    assert done["error"] == {"code": "cancelled", "message": "Run was cancelled."}, done
    assert done["output"] == "" and done["num_turns"] is None, done
    stored = _stored_run(settings, run_id)
    assert stored["error_code"] == "cancelled", stored
    assert stored["details"]["exit_code"] != 0, stored["details"]
    assert "failure_class" not in stored["details"], stored["details"]
    # RunManager._terminate_proc (runs.py:895-901) calls _stop (runs.py:876-893), which SIGINTs,
    # then SIGTERM/SIGKILLs the group, and drops the entry from _procs
    assert run_id not in manager._procs, manager._procs
    assert not _group_alive(pid), f"the process group {pid} of the cancelled run is still alive"
    events = kinds_of(settings, run_id)
    assert not any(e["kind"] in ("text", "result") for e in events), events
    assert events[-1]["kind"] == "end" and events[-1]["status"] == "cancelled", events[-1]
    assert (
        events[-1]["error_code"] == "cancelled" and events[-1]["error"] == "Run was cancelled."
    ), events[-1]


@pytest.mark.parametrize(
    "directive, error_code, error_message, http_code, stored_subtype",
    [
        (
            "[[fail:overloaded]]",
            "overloaded",
            "API Error: Repeated 529 Overloaded errors",
            529,
            "success",
        ),
        (
            "[[fail:rate_limit]]",
            "rate_limit",
            "Claude AI usage limit reached|1790000000 (rate limit)",
            429,
            "success",
        ),
        (
            "[[fail:model]]",
            "api_error",
            "There's an issue with the selected model.",
            None,
            "success",
        ),
        (
            "[[max_turns]]",
            "max_turns",
            "Claude Code stopped at the max-turns limit.",
            None,
            "error_max_turns",
        ),
        # the crash scenario prints no result line, so the subtype stays None
        ("[[crash]]", "cli_error", "fatal: something broke", None, None),
    ],
)
def test_engine_contract_claude_classify_failure_of_a_failed_process(
    client: TestClient,
    settings: Settings,
    tmp_path: Path,
    directive: str,
    error_code: str,
    error_message: str,
    http_code: int | None,
    stored_subtype: str | None,
) -> None:
    del tmp_path  # the scenarios are driven by the directive, not by the logged argv
    run = start(client, role="worker", input=directive)
    run_id = str(run["run_id"])
    done = wait_for(client, run_id)
    assert done["status"] == "failed", done
    assert done["error"] == {"code": error_code, "message": error_message}, done
    # only a transient upstream status is passed through as http_code (claude_cli.py:476, :490,
    # :492, TRANSIENT_HTTP at claude_cli.py:27): a 404 for an unknown model stays in the details
    assert done["http_code"] == http_code, done
    stored = _stored_run(settings, run_id)
    assert stored["details"]["exit_code"] != 0, stored["details"]
    assert stored["details"]["subtype"] == stored_subtype, stored["details"]
    assert "failure_class" not in stored["details"], stored["details"]
    events = kinds_of(settings, run_id)
    assert events[-1]["kind"] == "end" and events[-1]["error_code"] == error_code, events[-1]
    assert events[-1]["error"] == error_message, events[-1]
    if directive == "[[fail:overloaded]]":
        # the api_retry event of fake_claude.py is mapped to a retry entry before the result
        retry = next(e for e in events if e["kind"] == "retry")
        assert retry["attempt"] == 10 and retry["status"] == 529, retry
    if directive == "[[crash]]":
        # _execute (runs.py:744-745) stores the raw stderr tail, trailing newline included
        assert stored["details"]["stderr_tail"] == "fatal: something broke\n", stored["details"]


def test_engine_contract_claude_has_no_engine_registered_and_no_enabled_gate(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    # config._engine (config.py:375-382): an empty ENGINE falls back to DEFAULT_ENGINE = "claude"
    # (config.py:202), which is the value a provider row without an ENGINE column gets
    profiles = _providers(
        {
            "CLAUDE_RUNNER_PROVIDER_CLAUDEEMPTY__ENGINE": "",
            "CLAUDE_RUNNER_PROVIDER_CLAUDEEXPLICIT__ENGINE": "claude",
        }
    )
    assert profiles["CLAUDEEMPTY"].engine == "claude", profiles["CLAUDEEMPTY"]
    assert profiles["CLAUDEEXPLICIT"].engine == "claude", profiles["CLAUDEEXPLICIT"]
    with pytest.raises(ValueError) as exc:
        _providers({"CLAUDE_RUNNER_PROVIDER_CLAUDEGHOST__ENGINE": "ghost"})
    # config._engine (config.py:429-431) lists ENGINES = ("claude", "codex") plus the engines of
    # the gates that are on; no gate is on in this call, so the refusal names exactly those two.
    assert str(exc.value) == (
        "provider CLAUDEGHOST: ENGINE must be one of claude, codex, got 'ghost'"
    )
    register_builtin_engines()
    # engine_builtins.BUILTIN_ADAPTERS registers hermes and codex only: claude is still the inline
    # else-branch of runs.py, so there is no adapter to ask and no gate to consult
    assert "claude" not in registered_engine_names(), registered_engine_names()
    with pytest.raises(UnknownEngineError) as exc:
        engine_for("claude", settings)
    assert "claude" in str(exc.value), str(exc.value)
    object.__setattr__(settings, "providers", profiles)
    app = create_app(settings)
    with TestClient(app) as claude_client:
        manager = app.state.manager
        # RunManager._engine no longer exists: RunManager._run_engine (runs.py:422-460) returns the
        # engine *name* the run binds on, and for claude that name is DEFAULT_ENGINE, the inline
        # Claude Code branch of runs.py. The "no adapter" half of the check stays as the
        # UnknownEngineError of engine_for("claude", ...) above, so the assertion is repaired to the
        # name the registry really resolves rather than dropped.
        for name in ("CLAUDEEMPTY", "CLAUDEEXPLICIT"):
            engine = manager._run_engine(settings.providers[name])
            assert engine == "claude", f"claude binds inline, no adapter: {engine!r}"
        for engine_name in ("", "claude"):
            profile = ProviderProfile(name="claudeinline", engine=engine_name)
            assert manager._run_engine(profile) == "claude", engine_name
        run = start(claude_client, role="worker", provider="claudeexplicit", input="hello claude")
        done = wait_for(claude_client, str(run["run_id"]))
    assert done["status"] == "completed", done
    assert done["output"] == "echo[1]: hello claude", done
    cli_calls = calls(tmp_path)
    assert cli_calls and "--session-id" in cli_calls[0]["args"], "the Claude Code CLI ran"
