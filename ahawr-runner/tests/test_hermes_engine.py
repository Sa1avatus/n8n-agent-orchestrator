"""Characterization tests of the Hermes engine through the run manager (T016).

Each test pins one operation of the engine contract (docs/engine-contract.md) as it behaves today
through the API entry points a later migration must keep: the bind result of `POST /v1/runs`, the
execute result of a finished run, the entries `map_event` writes to the event log, the
`POST /v1/runs/{run_id}/cancel` route, the failure class `classify_failure` stores on the run row,
and the `hermes_engine_enabled` gate of `enabled()`. The source is unchanged: no behaviour is added
here, only the current one is recorded. The fake gateway, its fixtures, helpers and scripts are
reused from test_hermes_run.py.
"""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from ahawr_runner.api import create_app
from ahawr_runner.claude_cli import transcript_exists
from ahawr_runner.config import ProviderProfile, Settings, _providers
from ahawr_runner.engine_events import PERMANENT, TRANSIENT
from ahawr_runner.hermes_events import FALLBACK_KIND
from ahawr_runner.store import Store

from . import test_hermes_run
from .conftest import calls, wait_for
from .fake_hermes import DEFAULT_SCRIPT, FakeHermesServer
from .test_hermes_run import CANCEL_SCRIPT, UNKNOWN_EVENT_SCRIPT, kinds_of, poll_paths
from .test_runs import start

#: The fake gateway and its settings fixtures are reused from test_hermes_run.py, aliased to the
#: test parameter names instead of redefined here.
hermes_server = test_hermes_run.hermes_server
hermes_settings = test_hermes_run.hermes_settings

#: The success run of fake_hermes, with the gateway's token totals in the result body.
HERMES_USAGE_SCRIPT: list[dict[str, Any]] = DEFAULT_SCRIPT[:2] + [
    {
        "method": "GET",
        "path": "/v1/runs/RUN_1",
        "status": 200,
        "body": {
            "status": "completed",
            "output": "hermes answer with usage",
            "finished_at": "2026-11-03T12:00:00+00:00",
            "usage": {"input_tokens": 120, "output_tokens": 40},
        },
    },
]
#: A gateway run that fails with a retryable code inside the body: the client derives the
#: transient route from that code, the mapping writes a retry entry, the run fails.
HERMES_TRANSIENT_SCRIPT: list[dict[str, Any]] = [
    {
        "method": "POST",
        "path": "/v1/runs",
        "status": 200,
        "body": {"run_id": "RUN_1", "session_id": "SESSION_1"},
    },
    {
        "method": "GET",
        "path": "/v1/runs/RUN_1",
        "status": 200,
        "body": {"status": "failed", "http_code": 429, "error": "gateway is busy"},
    },
]


def _stored_run(settings: Settings, run_id: str) -> dict[str, Any]:
    """The run row of the finished run, read from the data dir after the app closed its store."""
    return Store(settings.data_dir / "runner.sqlite").get_run(run_id) or {}


def test_engine_contract_hermes_bind_of_a_new_session_creates_a_generated_id(
    hermes_server: FakeHermesServer, hermes_settings: Settings
) -> None:
    del hermes_server  # the bind result is read from the run view, not from the gateway calls
    with TestClient(create_app(hermes_settings)) as client:
        run = start(client, provider="hermeslocal", role="worker", input="add sub()")
        claude_id = str(run["claude_session_id"])
        assert UUID(claude_id), claude_id
        assert run["session_created"] is True, run
        assert claude_id == str(run["session_id"])
        wait_for(client, str(run["run_id"]))
    events = kinds_of(hermes_settings, str(run["run_id"]))
    assert events[0]["kind"] == "prompt" and events[0]["resume"] is False, events[0]


def test_engine_contract_hermes_bind_of_a_known_session_resumes_the_gateway_id(
    hermes_server: FakeHermesServer, hermes_settings: Settings
) -> None:
    del hermes_server  # the fake replays its last start body, so the second run needs no script
    with TestClient(create_app(hermes_settings)) as client:
        first = start(client, provider="hermeslocal", role="worker", input="add sub()")
        wait_for(client, str(first["run_id"]))
        second = start(
            client,
            provider="hermeslocal",
            role="worker",
            session_id=str(first["session_id"]),
            input="continue",
        )
        assert second["claude_session_id"] == "SESSION_1", second
        assert second["session_created"] is False, second
        assert second["session_id"] == str(first["session_id"])
        wait_for(client, str(second["run_id"]))
    # the gateway session is not a Claude Code transcript, so the Claude branch of _bind
    # (runs.py:497) would not resume it: the hermes bind skips the transcript check
    assert not transcript_exists("SESSION_1")
    events = kinds_of(hermes_settings, str(second["run_id"]))
    assert events[0]["kind"] == "prompt" and events[0]["resume"] is True, events[0]


def test_engine_contract_hermes_execute_of_a_completed_run_stores_no_cost_or_turns(
    hermes_server: FakeHermesServer, hermes_settings: Settings
) -> None:
    with TestClient(create_app(hermes_settings)) as client:
        run = start(client, provider="hermeslocal", role="worker", input="add sub()")
        done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "completed", done
    assert done["output"] == "fake hermes answer"
    assert done["error"] == ""
    assert done["http_code"] is None
    # the gateway reports no cost and no session totals, so the view stays empty on those fields
    assert done["cost_usd"] is None and done["api_ms"] is None
    assert done["num_turns"] is None and done["context_tokens"] is None
    stored = _stored_run(hermes_settings, str(run["run_id"]))
    assert stored["status"] == "completed", stored
    assert stored["details"] == {"poll_count": len(poll_paths(hermes_server))}
    assert "failure_class" not in stored["details"], stored["details"]


@pytest.mark.parametrize("hermes_server", [HERMES_USAGE_SCRIPT], indirect=True)
def test_engine_contract_hermes_execute_of_a_run_with_gateway_usage_stores_one_turn(
    hermes_server: FakeHermesServer, hermes_settings: Settings
) -> None:
    with TestClient(create_app(hermes_settings)) as client:
        run = start(client, provider="hermeslocal", role="worker", input="add sub()")
        done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "completed", done
    assert done["num_turns"] == 1, done  # one gateway total, one step entry
    stored = _stored_run(hermes_settings, str(run["run_id"]))
    assert stored["details"]["num_turns"] == 1, stored["details"]
    assert stored["details"]["poll_count"] == len(poll_paths(hermes_server))
    step = next(e for e in kinds_of(hermes_settings, str(run["run_id"])) if e["kind"] == "step")
    assert step["step"] == 1 and step["model"] == "sonnet", step
    assert step["input_tokens"] == 120 and step["output_tokens"] == 40, step
    assert step["cache_read_tokens"] == 0 and step["cache_write_tokens"] == 0, step


def test_engine_contract_hermes_map_event_of_a_result_writes_prompt_text_and_end(
    hermes_server: FakeHermesServer, hermes_settings: Settings
) -> None:
    del hermes_server  # the DEFAULT_SCRIPT result sends no usage: no step entry is written
    with TestClient(create_app(hermes_settings)) as client:
        run = start(client, provider="hermeslocal", role="worker", input="add sub()")
        wait_for(client, str(run["run_id"]))
    events = kinds_of(hermes_settings, str(run["run_id"]))
    assert events[0]["kind"] == "prompt" and events[0]["text"] == "add sub()", events[0]
    assert any(e["kind"] == "text" and e["text"] == "fake hermes answer" for e in events), events
    assert events[-1]["kind"] == "end" and events[-1]["status"] == "completed", events[-1]
    assert events[-1]["error_code"] == "" and events[-1]["error"] == "", events[-1]
    assert not any(e["kind"] == "step" for e in events), events


@pytest.mark.parametrize("hermes_server", [CANCEL_SCRIPT], indirect=True)
def test_engine_contract_hermes_cancel_stops_the_gateway_and_stores_cancelled(
    hermes_server: FakeHermesServer, hermes_settings: Settings
) -> None:
    profile = replace(
        hermes_settings.providers["HERMESLOCAL"],
        hermes_poll_interval_ms=100,
        hermes_max_polls=10,
    )
    object.__setattr__(hermes_settings, "providers", {"HERMESLOCAL": profile})
    with TestClient(create_app(hermes_settings)) as client:
        run = start(client, provider="hermeslocal", role="worker", input="add sub()")
        # bound: wait at most 2 s for the start POST and its first poll (they arrive in ms)
        deadline = time.monotonic() + 2.0
        while not poll_paths(hermes_server):
            if time.monotonic() >= deadline:
                break
            time.sleep(0.02)
        assert poll_paths(hermes_server), "the run was polling when the stop call arrived"
        stop = client.post(f"/v1/runs/{run['run_id']}/cancel")
        assert stop.status_code == 200, stop.text
        done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "cancelled", done
    assert done["error"] == {"code": "cancelled", "message": "Run was cancelled."}
    stops = [r for r in hermes_server.requests if r["path"] == "/v1/runs/RUN_1/stop"]
    assert len(stops) == 1 and stops[0]["method"] == "POST", stops
    assert len(poll_paths(hermes_server)) <= profile.hermes_max_polls
    stored = _stored_run(hermes_settings, str(run["run_id"]))
    assert stored["error_code"] == "cancelled", stored
    # the cancel branch of _execute_hermes wins before classify_failure: no failure class
    assert "failure_class" not in stored["details"], stored["details"]
    events = kinds_of(hermes_settings, str(run["run_id"]))
    assert events[-1]["kind"] == "end" and events[-1]["status"] == "cancelled", events[-1]


@pytest.mark.parametrize("hermes_server", [UNKNOWN_EVENT_SCRIPT], indirect=True)
def test_engine_contract_hermes_classify_failure_of_a_routeless_failure_is_permanent(
    hermes_server: FakeHermesServer, hermes_settings: Settings
) -> None:
    del hermes_server  # the scripted payload names the failure, the recorded calls do not
    with TestClient(create_app(hermes_settings)) as client:
        run = start(client, provider="hermeslocal", role="worker", input="add sub()")
        done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "failed", done
    assert done["error"] == {
        "code": "provider_error",
        "message": "event type the gateway does not name",
    }
    stored = _stored_run(hermes_settings, str(run["run_id"]))
    assert stored["details"]["failure_class"] == PERMANENT, stored["details"]
    # an unmapped route falls back to the notice entry of hermes_events, never a dropped payload
    events = kinds_of(hermes_settings, str(run["run_id"]))
    assert any(
        e["kind"] == FALLBACK_KIND
        and e["text"] == "event type the gateway does not name"
        for e in events
    ), events


@pytest.mark.parametrize("hermes_server", [HERMES_TRANSIENT_SCRIPT], indirect=True)
def test_engine_contract_hermes_classify_failure_of_a_retryable_code_is_transient(
    hermes_server: FakeHermesServer, hermes_settings: Settings
) -> None:
    del hermes_server
    with TestClient(create_app(hermes_settings)) as client:
        run = start(client, provider="hermeslocal", role="worker", input="add sub()")
        done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "failed", done
    assert done["error"] == {"code": "provider_error", "message": "gateway is busy"}
    stored = _stored_run(hermes_settings, str(run["run_id"]))
    assert stored["details"]["failure_class"] == TRANSIENT, stored["details"]
    events = kinds_of(hermes_settings, str(run["run_id"]))
    retry = next(e for e in events if e["kind"] == "retry")
    # shortcut: hermes_run.py:_result_fields (src/ahawr_runner/hermes_run.py:138-150) copies no
    # http_code, so the entry carries no status even though route_for read the 429 from the body;
    # upgrade when the result fields carry the code
    assert retry["status"] is None and retry["attempt"] == 0, retry
    assert retry["error"] == "gateway is busy" and retry["delay_ms"] is None, retry


def test_engine_contract_hermes_enabled_off_refuses_a_provider_with_engine_hermes() -> None:
    # config._engine (src/ahawr_runner/config.py:375-382): the accepted list is ENGINES
    # (config.py:201) while the gate is off, "hermes" added only when it is on
    with pytest.raises(ValueError) as exc:
        _providers({"CLAUDE_RUNNER_PROVIDER_HERMESLOCAL__ENGINE": "hermes"})
    assert str(exc.value) == (
        "provider HERMESLOCAL: ENGINE must be one of claude, codex, dsh, got 'hermes'"
    )


def test_engine_contract_hermes_enabled_off_skips_the_gateway_and_runs_claude(
    hermes_server: FakeHermesServer, settings: Settings, tmp_path: Path
) -> None:
    assert settings.hermes_engine_enabled is False, "the enabled gate defaults to off"
    object.__setattr__(
        settings,
        "providers",
        {
            "HERMESLOCAL": ProviderProfile(
                name="hermeslocal",
                engine="hermes",
                hermes_poll_interval_ms=10,
                hermes_run_timeout_ms=10_000,
            )
        },
    )
    with TestClient(create_app(settings)) as client:
        run = start(client, provider="hermeslocal", role="worker", input="add sub()")
        done = wait_for(client, str(run["run_id"]))
    assert done["status"] == "completed", done
    # the fake CLI of conftest.py echoes its arguments: the Claude Code path ran, not the gateway
    assert done["output"] == "echo[1]: add sub()", done
    assert not hermes_server.requests, "the gateway was not called with the gate off"
    cli_calls = calls(tmp_path)
    assert cli_calls and "--session-id" in cli_calls[0]["args"], "the Claude Code CLI ran"


def test_engine_contract_hermes_enabled_off_does_not_resume_a_stored_gateway_session(
    hermes_server: FakeHermesServer, hermes_settings: Settings
) -> None:
    with TestClient(create_app(hermes_settings)) as client:
        first = start(client, provider="hermeslocal", role="worker", input="add sub()")
        wait_for(client, str(first["run_id"]))
    session = Store(hermes_settings.data_dir / "runner.sqlite").get_session(
        str(first["session_id"])
    )
    assert session and session["claude_session_id"] == "SESSION_1", session
    object.__setattr__(hermes_settings, "hermes_engine_enabled", False)
    with TestClient(create_app(hermes_settings)) as client:
        second = start(
            client,
            provider="hermeslocal",
            role="worker",
            session_id=str(first["session_id"]),
            input="continue",
        )
        done = wait_for(client, str(second["run_id"]))
    assert done["status"] == "completed", done
    second_id = str(second["claude_session_id"])
    assert UUID(second_id), second_id
    assert second_id != "SESSION_1", second
    assert second["session_created"] is True, second
    starts = [r for r in hermes_server.requests if r["path"] == "/v1/runs"]
    assert len(starts) == 1, "the gate off started no gateway run for the second run"
