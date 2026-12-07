"""Tests for the qa_agent run client: the first body carries role ``qa_agent`` and
the provider and model of the mission's resolved role, an unresolved role returns
failed with no POST at all, polling is bounded, and a timeout or failed status turns
into a FAIL for every item through ``parse_agent_verdicts``."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from email import message
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from ahawr_runner import qa_agent_run
from ahawr_runner.api import create_app
from ahawr_runner.board import BoardStore
from ahawr_runner.config import Settings
from ahawr_runner.qa_agent_verdicts import parse_agent_verdicts

from .conftest import wait_for

ITEM_IDS = ("C1", "C2")
START = {"run_id": "run-agent-1", "status": "queued"}
QA_ROLE_ANSWER = {
    "provider": "strata",
    "model": "qwen3.8-flash-next-q2_0",
    "model_spec": "strata/qwen3.8-flash-next-q2_0",
    "fallbacks": [],
}
# the same primary of QA_ROLE_ANSWER, with the role's declared fallbacks added
QA_ROLE_ANSWER_WITH_FALLBACKS = {**QA_ROLE_ANSWER, "fallbacks": ["strata/qwen-q2"]}
UNRESOLVED_ROLE_ANSWER = {"provider": "", "model": "", "model_spec": "", "fallbacks": []}


class _FakeResponse:
    def __init__(self, payload: dict[str, Any] | str) -> None:
        self._payload = payload

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self) -> bytes:
        if isinstance(self._payload, str):
            return self._payload.encode("utf-8")
        return json.dumps(self._payload).encode("utf-8")


def _fake_runner(
    monkeypatch: pytest.MonkeyPatch,
    payloads: list[dict[str, Any] | str],
    error: Exception | None = None,
) -> list[urllib.request.Request]:
    sent: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> _FakeResponse:
        sent.append(request)
        if error is not None:
            raise error
        index = min(len(sent) - 1, len(payloads) - 1)
        return _FakeResponse(payloads[index])

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return sent


def _no_sleep(_seconds: float) -> None:
    pass


def _start_request(sent: list[urllib.request.Request]) -> tuple[str, dict[str, Any]]:
    """The POST /v1/runs request among the recorded requests, its url and body."""
    request = next(item for item in sent if item.method == "POST")
    return request.full_url, json.loads(cast(bytes, request.data or b""))


CLAUDE_OR_DEFAULT_MODEL_NAMES = ("claude", "opus", "sonnet", "haiku", "default_model")


def _http_error(status: int, reason: str) -> urllib.error.HTTPError:
    """The HTTPError urllib raises for a non-2xx answer of the runner, so the fake can raise it."""
    return urllib.error.HTTPError(
        qa_agent_run.QA_AGENT_CONFIG_PATH, status, reason, message.Message(), None
    )


def _no_run_was_requested(sent: list[urllib.request.Request]) -> None:
    """No POST /v1/runs at all, and no body naming the runner's default model or a Claude model:
    an unusable ``qa_agent`` role stops the run before it starts, so no request reaches a model."""
    bodies = [json.loads(cast(bytes, item.data or b"{}")) for item in sent if item.method == "POST"]
    assert not bodies, "an unusable qa_agent role must start no run at all"
    assert not any(name in json.dumps(bodies).lower() for name in CLAUDE_OR_DEFAULT_MODEL_NAMES)


MODEL_RESOLUTION_FLAG = qa_agent_run.QA_AGENT_MODEL_RESOLUTION_FLAG


def _turn(monkeypatch: pytest.MonkeyPatch, enabled: bool) -> None:
    """``qa_agent_model_resolution`` of FEATURE_DEFAULTS, set for one test."""
    monkeypatch.setitem(qa_agent_run.FEATURE_DEFAULTS, MODEL_RESOLUTION_FLAG, {"enabled": enabled})


@pytest.fixture(autouse=True)
def _resolved_body_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test in this file but the flag-off ones pins the resolved body, so the flag is on
    for them; the shipped default is off, which the flag-off tests pin by themselves."""
    enabled = qa_agent_run.FEATURE_DEFAULTS[MODEL_RESOLUTION_FLAG]["enabled"]
    assert enabled is False, "the flag ships off in features_defaults.json"
    _turn(monkeypatch, True)


def test_with_the_flag_off_the_first_body_is_the_pre_resolver_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Flag off (the shipped default): the run body is byte-for-byte the one before the
    resolver — role, prompt and working directory only — and no config request is made."""
    _turn(monkeypatch, False)
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    sent = _fake_runner(
        monkeypatch,
        [START, {"status": "completed", "output": "done"}],
    )

    outcome = qa_agent_run.run_agent("the agent prompt", "/w", "m1")

    assert len(sent) == 2
    assert not any("/v1/qa/agent-fallbacks" in item.full_url for item in sent)
    _, body = _start_request(sent)
    assert body == {
        "input": "the agent prompt",
        "role": "qa_agent",
        "working_directory": "/w",
    }
    assert (outcome.status, outcome.final_text) == ("completed", "done")


def test_with_the_flag_off_a_failed_run_retries_on_the_leny_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Flag off: the fallbacks of the role are read without a mission_id, and the retry body is
    the plain body plus the provider and model of the fallback, exactly as before the resolver."""
    _turn(monkeypatch, False)
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    failed = {"status": "failed", "error": {"message": "limit"}}
    sent = _fake_runner(
        monkeypatch,
        [
            START,
            failed,
            {"fallbacks": ["strata/qwen-q2"]},
            {"run_id": "run-agent-2"},
            {"status": "completed", "output": "ok on the fallback"},
        ],
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    starts = [json.loads(cast(bytes, item.data or b"")) for item in sent if item.method == "POST"]
    assert len(starts) == 2
    assert starts[0] == {"input": "p", "role": "qa_agent", "working_directory": "/w"}
    assert starts[1] == {
        "input": "p",
        "role": "qa_agent",
        "working_directory": "/w",
        "provider": "strata",
        "model": "qwen-q2",
    }
    fallback_request = next(item for item in sent if "/v1/qa/agent-fallbacks" in item.full_url)
    assert fallback_request.full_url.endswith("/v1/qa/agent-fallbacks")
    assert (outcome.status, outcome.final_text) == ("completed", "ok on the fallback")


def test_with_the_flag_off_an_unreachable_fallback_route_starts_no_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Flag off: the fallback read is lenient, so a runner that cannot answer starts no retry
    instead of failing the run before it started, as it did before the resolver."""
    _turn(monkeypatch, False)
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    sent: list[urllib.request.Request] = []
    payloads = [START, {"status": "failed", "error": {"message": "limit"}}]

    def urlopen(request: urllib.request.Request, timeout: float) -> _FakeResponse:
        sent.append(request)
        if "/v1/qa/agent-fallbacks" in request.full_url:
            raise urllib.error.URLError("the runner is down")
        index = min(len(sent) - 1, len(payloads) - 1)
        return _FakeResponse(payloads[index])

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert sum(1 for item in sent if item.method == "POST") == 1
    assert (outcome.status, outcome.final_text, outcome.reason) == ("failed", "", "limit")


def test_the_first_run_body_names_the_mission_provider_and_model(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    sent = _fake_runner(
        monkeypatch,
        [QA_ROLE_ANSWER, START, {"status": "completed", "output": "done"}],
    )

    outcome = qa_agent_run.run_agent("the agent prompt", "/w", "m1")

    assert sent[0].full_url.endswith("/v1/qa/agent-fallbacks?mission_id=m1")
    assert len(sent) == 3
    start_url, body = _start_request(sent)
    assert start_url.endswith("/v1/runs")
    assert body == {
        "input": "the agent prompt",
        "role": "qa_agent",
        "working_directory": "/w",
        "provider": "strata",
        "model": "qwen3.8-flash-next-q2_0",
    }
    assert sent[2].full_url.endswith("/v1/runs/run-agent-1")
    assert (outcome.status, outcome.final_text) == ("completed", "done")


def test_the_started_run_state_keeps_the_role_provider_and_model(
    client: TestClient,
    settings: Settings,
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The provider and model the body names are the ones stored on the run: the runner does
    not replace them with ``settings.default_model``."""
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    sent = _fake_runner(
        monkeypatch,
        [QA_ROLE_ANSWER, START, {"status": "completed", "output": "done"}],
    )
    qa_agent_run.run_agent("the agent prompt", str(workspace), "m1")
    _, body = _start_request(sent)
    object.__setattr__(settings, "default_model", "decoy-default-model")

    response = client.post("/v1/runs", json=body)
    assert response.status_code == 200, response.text
    state = response.json()
    assert (state["provider"], state["model"]) == ("strata", "qwen3.8-flash-next-q2_0")
    assert state["role"] == "qa_agent"

    done = wait_for(client, state["run_id"])
    assert done["status"] == "completed"
    assert (done["provider"], done["model"]) == ("strata", "qwen3.8-flash-next-q2_0")


def test_an_unresolved_role_is_failed_with_no_run_started(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    sent = _fake_runner(
        monkeypatch,
        [UNRESOLVED_ROLE_ANSWER, START, {"status": "completed", "output": "done"}],
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert len(sent) == 1
    _no_run_was_requested(sent)
    assert outcome.status == "failed"
    assert "qa_agent" in outcome.reason
    assert outcome.final_text == ""


def test_a_missing_qa_agent_role_answer_from_the_route_stops_the_run(
    settings: Settings,
    roles_board: Callable[..., BoardStore],
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A mission whose roles_json configures no ``qa_agent`` role: the real route answers with
    empty fields (never the runner's default model or a Claude model), and the run client stops
    on that answer without ever posting a run."""
    app = create_app(settings)
    app.state.board_store = roles_board('{"worker": {"1": "openrouter/y"}}')
    with TestClient(app) as qa_client:
        answer = qa_client.get("/v1/qa/agent-fallbacks", params={"mission_id": "m1"}).json()
    assert answer == {"provider": "", "model": "", "model_spec": "", "fallbacks": []}

    # no sleep is patched: the run stops before any poll, so the delay is never reached
    sent = _fake_runner(monkeypatch, [answer, START, {"status": "completed", "output": "done"}])

    outcome = qa_agent_run.run_agent("p", str(workspace), "m1")

    assert len(sent) == 1
    assert sent[0].full_url.endswith("/v1/qa/agent-fallbacks?mission_id=m1")
    _no_run_was_requested(sent)
    assert outcome.status == "failed" and outcome.final_text == ""
    assert "qa_agent role has no primary model" in outcome.reason


def test_a_config_api_error_answer_is_failed_with_no_run_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner answers the role-config request with an error status: the reason names the
    failed request and the status, and no run is started on any model."""
    sent = _fake_runner(monkeypatch, [], error=_http_error(502, "qa config unavailable"))

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert len(sent) == 1
    assert sent[0].full_url.endswith("/v1/qa/agent-fallbacks?mission_id=m1")
    _no_run_was_requested(sent)
    assert outcome.status == "failed" and outcome.final_text == ""
    assert "config request failed" in outcome.reason and "HTTP Error 502" in outcome.reason


def test_a_config_answer_with_an_empty_model_is_failed_with_no_run_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The role's answer names a provider and a declared fallback but no model: an absent
    primary model is a controlled stop, not a run on the fallback and not one on the default."""
    sent = _fake_runner(
        monkeypatch,
        [
            {"provider": "strata", "model": "", "model_spec": "", "fallbacks": ["strata/qwen-q2"]},
            START,
            {"status": "completed", "output": "done"},
        ],
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert len(sent) == 1
    _no_run_was_requested(sent)
    assert outcome.status == "failed" and outcome.final_text == ""
    assert "qa_agent role has no primary model" in outcome.reason


def test_a_config_answer_that_is_not_json_is_failed_with_no_run_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A body the runner answers with that is not JSON at all: ``qa_worker._call`` turns it into
    a RunnerError, so the run stops with a controlled reason and no run is started."""
    sent = _fake_runner(monkeypatch, ["the runner answered plain text"])

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert len(sent) == 1
    _no_run_was_requested(sent)
    assert outcome.status == "failed" and outcome.final_text == ""
    assert "config request failed" in outcome.reason and "Expecting value" in outcome.reason


def test_a_config_fetch_error_is_failed_with_no_run_started(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    """The network error path: the runner is unreachable, so the config read raises and the run
    is never started on the default model or a Claude model."""
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    sent = _fake_runner(monkeypatch, [], error=urllib.error.URLError("runner down"))

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert len(sent) == 1
    assert sent[0].full_url.endswith("/v1/qa/agent-fallbacks?mission_id=m1")
    _no_run_was_requested(sent)
    assert outcome.status == "failed"
    assert "qa_agent" in outcome.reason
    assert outcome.final_text == ""


def test_a_malformed_config_answer_is_failed_with_no_run_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    sent = _fake_runner(monkeypatch, [["not", "an", "object"]])

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert len(sent) == 1
    _no_run_was_requested(sent)
    assert outcome.status == "failed" and outcome.final_text == ""
    assert "config answer is not an object" in outcome.reason


def test_a_model_spec_without_a_provider_is_failed_with_no_run_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    sent = _fake_runner(
        monkeypatch,
        [{"provider": "strata", "model": "opus", "model_spec": "opus", "fallbacks": []}],
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert len(sent) == 1
    _no_run_was_requested(sent)
    assert outcome.status == "failed" and "not written as provider/model" in outcome.reason


def test_the_unusable_config_raises_the_qa_agent_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_runner(monkeypatch, [], error=urllib.error.URLError("connection reset"))

    with pytest.raises(qa_agent_run.QaAgentConfigError) as exc:
        qa_agent_run._agent_config("m1")

    assert "config request failed" in str(exc.value)
    assert "connection reset" in str(exc.value)


def test_the_fallback_list_keeps_the_order_and_drops_the_primary_and_repeats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The resolved role's answer lists the primary model twice inside its own fallbacks: the
    list the run retries on is the declared order, without the primary and without repeats."""
    _fake_runner(
        monkeypatch,
        [
            {
                **QA_ROLE_ANSWER,
                "fallbacks": [
                    "strata/qwen3.8-flash-next-q2_0",
                    "local/qwen",
                    "strata/qwen3.8-flash-next-q2_0",
                    "openrouter/x",
                    "local/qwen",
                ],
            }
        ],
    )

    config = qa_agent_run._agent_config("m1")

    assert config.fallbacks == ["local/qwen", "openrouter/x"]


def test_a_fallback_spec_without_a_provider_is_skipped_and_never_sent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A fallback written as a bare model name would be retried with an empty provider
    field: it is dropped from the chain, so every body the run sends names a provider."""
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    role = {**QA_ROLE_ANSWER, "fallbacks": ["gpt-5", "strata/qwen-q2"]}
    failed = {"status": "failed", "error": {"message": "limit"}}
    completed = {"status": "completed", "output": "ok"}
    calls = _scripted_runner(
        monkeypatch,
        {
            "/v1/runs": [START],
            "poll": [failed, completed],
            "/v1/qa/agent-fallbacks": [role],
        },
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    starts = [body for path, body in calls if path == "/v1/runs"]
    assert len(starts) == 2, "the bare model name starts no run"
    assert all(body["provider"] and body["model"] for body in starts)
    assert (starts[1]["provider"], starts[1]["model"]) == ("strata", "qwen-q2")
    assert (outcome.status, outcome.final_text) == ("completed", "ok")


def test_polling_is_bounded_and_a_still_running_run_times_out(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    sent = _fake_runner(
        monkeypatch,
        [QA_ROLE_ANSWER, START] + [{"status": "running"}] * 3,
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1", max_polls=2, poll_seconds=1)

    assert outcome.status == "timeout" and outcome.final_text == ""
    assert "still running after 2 polls" in outcome.reason
    assert len(sent) == 4
    assert all(request.full_url.endswith("/v1/runs/run-agent-1") for request in sent[2:])


def test_a_failed_run_gives_a_fail_for_every_item(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    failed = {
        "status": "failed",
        "output": "",
        "error": {"code": "api_error", "message": "the model refused"},
    }
    _fake_runner(monkeypatch, [QA_ROLE_ANSWER, START, failed])

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert outcome.status == "failed"
    assert outcome.final_text == ""
    assert outcome.reason == "the model refused"
    parsed = parse_agent_verdicts(outcome.final_text, ITEM_IDS)
    assert parsed["gate"] == "fail" and parsed["verdicts"] == []


def test_a_timeout_gives_a_fail_for_every_item(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    _fake_runner(
        monkeypatch,
        [QA_ROLE_ANSWER, START, {"status": "running"}, {"status": "running"}],
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1", max_polls=1, poll_seconds=1)

    assert outcome.status == "timeout"
    parsed = parse_agent_verdicts(outcome.final_text, ITEM_IDS)
    assert parsed["gate"] == "fail" and parsed["verdicts"] == []


def test_a_start_error_is_a_failed_status(monkeypatch: pytest.MonkeyPatch) -> None:
    """The runner answers the role config, then refuses every POST /v1/runs."""
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)

    def urlopen(request: urllib.request.Request, timeout: float) -> _FakeResponse:
        if request.method == "POST":
            raise urllib.error.URLError("connection refused")
        return _FakeResponse(QA_ROLE_ANSWER)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    outcome = qa_agent_run.run_agent("p", "/w")

    assert outcome.status == "failed" and outcome.final_text == ""
    assert "could not be started" in outcome.reason


def _scripted_runner(
    monkeypatch: pytest.MonkeyPatch, answers: dict[str, list[dict[str, Any]]]
) -> list[tuple[str, dict[str, Any]]]:
    """Answer by path in order; record (path, body) of every call."""
    calls: list[tuple[str, dict[str, Any]]] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> _FakeResponse:
        path = request.full_url.split("://", 1)[1].split("/", 1)[1].split("?")[0]
        body = json.loads(cast(bytes, request.data)) if request.data else {}
        calls.append(("/" + path, body))
        key = "poll" if path.startswith("v1/runs/") else "/" + path
        queue = answers[key]
        return _FakeResponse(queue.pop(0) if len(queue) > 1 else queue[0])

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return calls


def test_a_failed_run_is_started_again_on_the_fallback_model(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    failed = {"status": "failed", "error": {"message": "limit"}}
    calls = _scripted_runner(
        monkeypatch,
        {
            "/v1/runs": [START],
            "poll": [failed, {"status": "completed", "output": "ok"}],
            "/v1/qa/agent-fallbacks": [QA_ROLE_ANSWER_WITH_FALLBACKS],
        },
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    starts = [body for path, body in calls if path == "/v1/runs"]
    assert (starts[0]["provider"], starts[0]["model"]) == ("strata", "qwen3.8-flash-next-q2_0")
    assert (starts[1]["provider"], starts[1]["model"]) == ("strata", "qwen-q2")
    assert [path for path, _ in calls].count("/v1/qa/agent-fallbacks") == 1
    assert (outcome.status, outcome.final_text) == ("completed", "ok")


def test_a_fallback_chain_polls_each_attempt_with_its_own_max_polls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Characterization of the retry timing: only a ``failed`` status moves on to the
    next model, every started run gets its own ``max_polls`` budget, and a retry keeps
    the input, role and working directory of the first body."""
    monkeypatch.setattr(time, "sleep", _no_sleep)
    role = {**QA_ROLE_ANSWER, "fallbacks": ["openrouter/opus", "local/qwen"]}
    calls = _scripted_runner(
        monkeypatch,
        {
            "/v1/runs": [START],
            "poll": [
                {"status": "running"},
                {"status": "failed", "error": {"message": "primary refused"}},
                {"status": "failed", "error": {"message": "opus refused"}},
                {"status": "failed", "error": {"message": "local refused"}},
            ],
            "/v1/qa/agent-fallbacks": [role],
        },
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1", max_polls=2, poll_seconds=1)

    starts = [body for path, body in calls if path == "/v1/runs"]
    assert [(start["provider"], start["model"]) for start in starts] == [
        ("strata", "qwen3.8-flash-next-q2_0"),
        ("openrouter", "opus"),
        ("local", "qwen"),
    ]
    assert all(
        (start["input"], start["role"], start["working_directory"]) == ("p", "qa_agent", "/w")
        for start in starts
    )
    polls = [path for path, _ in calls if path != "/v1/runs" and path.startswith("/v1/runs/")]
    assert len(polls) == 4  # 2 polls for the primary, 1 failed poll for each fallback
    assert (outcome.status, outcome.final_text) == ("failed", "")
    assert outcome.reason == "local refused"


def test_a_timeout_does_not_use_the_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    calls = _scripted_runner(
        monkeypatch,
        {
            "/v1/runs": [START],
            "poll": [{"status": "running"}],
            "/v1/qa/agent-fallbacks": [QA_ROLE_ANSWER_WITH_FALLBACKS],
        },
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1", max_polls=1, poll_seconds=1)

    assert outcome.status == "timeout"
    assert len([path for path, _ in calls if path == "/v1/runs"]) == 1
    assert [body for path, body in calls if path == "/v1/runs"] == [
        {
            "input": "p",
            "role": "qa_agent",
            "working_directory": "/w",
            "provider": "strata",
            "model": "qwen3.8-flash-next-q2_0",
        }
    ]


def test_a_cancelled_run_is_not_started_again_on_the_fallback_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner answers the config with a declared fallback, but a run cancelled by the
    stop route ends as ``cancelled``, not ``failed``: only the primary run is started."""
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    cancelled = {
        "status": "cancelled",
        "error": {"code": "cancelled", "message": "Run was cancelled."},
    }
    calls = _scripted_runner(
        monkeypatch,
        {
            "/v1/runs": [START],
            "poll": [cancelled],
            "/v1/qa/agent-fallbacks": [QA_ROLE_ANSWER_WITH_FALLBACKS],
        },
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert outcome.status == "cancelled"
    assert outcome.final_text == ""
    assert outcome.reason == "Run was cancelled."
    starts = [body for path, body in calls if path == "/v1/runs"]
    assert len(starts) == 1
    assert (starts[0]["provider"], starts[0]["model"]) == ("strata", "qwen3.8-flash-next-q2_0")
    assert not any(
        body["model"] == "qwen-q2" for path, body in calls if path == "/v1/runs"
    )


def test_a_run_still_queued_after_all_polls_is_a_timeout_with_no_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unfinished run (never leaves ``queued``) is a timeout, not a failure: the
    declared fallback is not started."""
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    calls = _scripted_runner(
        monkeypatch,
        {
            "/v1/runs": [START],
            "poll": [{"status": "queued"}],
            "/v1/qa/agent-fallbacks": [QA_ROLE_ANSWER_WITH_FALLBACKS],
        },
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1", max_polls=2, poll_seconds=1)

    assert outcome.status == "timeout" and outcome.final_text == ""
    assert "still queued after 2 polls" in outcome.reason
    assert len([path for path, _ in calls if path == "/v1/runs"]) == 1


def test_a_run_still_running_after_all_polls_starts_no_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every poll of the budget answers ``running``, so the run times out: the one declared
    fallback is never POSTed, because only a ``failed`` run is started again."""
    calls = _scripted_runner(
        monkeypatch,
        {
            "/v1/runs": [START],
            "poll": [{"status": "running"}],
            "/v1/qa/agent-fallbacks": [QA_ROLE_ANSWER_WITH_FALLBACKS],
        },
    )

    # poll_seconds=0.0: the three polls of the budget are taken without any real delay
    outcome = qa_agent_run.run_agent("p", "/w", "m1", max_polls=3, poll_seconds=0.0)

    assert outcome.status == "timeout" and outcome.final_text == ""
    assert "still running after 3 polls" in outcome.reason
    starts = [body for path, body in calls if path == "/v1/runs"]
    assert len(starts) == 1, "the exhausted poll budget is a timeout, not a model failure"
    assert not any(body["model"] == "qwen-q2" for body in starts)


def test_a_completed_first_run_starts_no_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qa_agent_run.time, "sleep", _no_sleep)
    calls = _scripted_runner(
        monkeypatch,
        {
            "/v1/runs": [START],
            "poll": [{"status": "completed", "output": "ok"}],
            "/v1/qa/agent-fallbacks": [QA_ROLE_ANSWER_WITH_FALLBACKS],
        },
    )

    outcome = qa_agent_run.run_agent("p", "/w", "m1")

    assert (outcome.status, outcome.final_text) == ("completed", "ok")
    assert len([path for path, _ in calls if path == "/v1/runs"]) == 1


QA_GLOBAL_ROLES = json.dumps(
    {"qa_agent": {"1": "anthropic/haiku", "options": {"fallback": ["openai/gpt"]}}}
)
QA_MISSION_ROLES = json.dumps(
    {
        "qa_agent": {
            "1": "strata/qwen3.8-flash-next-q2_0",
            "options": {
                "fallback": [
                    "strata/qwen-q2",
                    "openai/gpt",
                    "strata/qwen-q2",
                    "strata/qwen3.8-flash-next-q2_0",
                ]
            },
        }
    }
)


def test_resolve_qa_agent_config_reads_the_mission_role_and_keeps_fallback_order(
    roles_board: Callable[..., BoardStore],
) -> None:
    board = roles_board(QA_GLOBAL_ROLES, {"m1": QA_MISSION_ROLES})

    config = qa_agent_run.resolve_qa_agent_config(board, "m1")

    assert config["provider"] == "strata"
    assert config["model"] == "qwen3.8-flash-next-q2_0"
    # the declared order is kept; the repeat and the primary model itself are dropped
    assert config["fallback"] == ["strata/qwen-q2", "openai/gpt"]


def test_the_route_answer_starts_the_fallback_chain_in_the_declared_order(
    settings: Settings,
    roles_board: Callable[..., BoardStore],
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The allowed ``qa_agent`` role writes its fallbacks with a repeat and the primary model
    inside the list: the route answers with the written order minus the repeat and the primary,
    and after a failed run the retries are POSTed in exactly that order, one run per spec."""
    app = create_app(settings)
    app.state.board_store = roles_board(QA_GLOBAL_ROLES, {"m1": QA_MISSION_ROLES})
    with TestClient(app) as qa_client:
        answer = qa_client.get("/v1/qa/agent-fallbacks", params={"mission_id": "m1"}).json()
    assert answer["fallbacks"] == ["strata/qwen-q2", "openai/gpt"]

    # every scripted poll is terminal, so no poll delay is taken: no sleep patch is needed
    failed = {"status": "failed", "error": {"message": "the model refused"}}
    calls = _scripted_runner(
        monkeypatch,
        {
            "/v1/runs": [START],
            "poll": [failed, failed, {"status": "completed", "output": "ok on the last model"}],
            "/v1/qa/agent-fallbacks": [answer],
        },
    )

    outcome = qa_agent_run.run_agent("p", str(workspace), "m1")

    starts = [body for path, body in calls if path == "/v1/runs"]
    assert [(body["provider"], body["model"]) for body in starts] == [
        ("strata", "qwen3.8-flash-next-q2_0"),
        ("strata", "qwen-q2"),
        ("openai", "gpt"),
    ]
    # the repeated spec and the primary model itself start no second run
    assert len(starts) == 3
    assert (outcome.status, outcome.final_text) == ("completed", "ok on the last model")


def test_resolve_qa_agent_config_without_a_mission_reads_the_global_role(
    roles_board: Callable[..., BoardStore],
) -> None:
    board = roles_board(QA_GLOBAL_ROLES, {"m1": QA_MISSION_ROLES})

    assert qa_agent_run.resolve_qa_agent_config(board) == {
        "provider": "anthropic",
        "model": "haiku",
        "fallback": ["openai/gpt"],
    }


@pytest.mark.parametrize("roles_json", ("{}", "{qa_agent", '{"qa_agent": "strata"}'))
def test_resolve_qa_agent_config_unusable_config_raises_instead_of_a_default(
    roles_json: str,
    roles_board: Callable[..., BoardStore],
) -> None:
    with pytest.raises(qa_agent_run.QaAgentConfigError):
        qa_agent_run.resolve_qa_agent_config(roles_board(roles_json), "m1")
