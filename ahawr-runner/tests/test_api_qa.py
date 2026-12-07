"""Tests for the /v1/qa/requests routes: the bearer check on claim and result, body
validation at the boundary, 404 for an unknown id and 409 for an illegal transition, the
qa_agent role the /v1/qa/agent-fallbacks route returns for the global config, a mission
override and a mission without one, and the controlled empty answer that route gives back
for a broken qa_agent config."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from ahawr_runner.api import create_app
from ahawr_runner.config import Settings
from ahawr_runner.roles_config import DEFAULT_MODELS

TOKEN = "test-qa-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def guarded(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(replace(settings, api_key=TOKEN))) as c:
        yield c


def _create(client: TestClient, nonce: str = "n1") -> str:
    body = {"mission_id": "m1", "working_directory": "/w", "mode": "ui_tasks", "nonce": nonce}
    response = client.post("/v1/qa/requests", json=body, headers=AUTH)
    assert response.status_code == 200
    return str(response.json()["id"])


def test_create_is_idempotent_by_mission_and_nonce(guarded: TestClient) -> None:
    first = _create(guarded)
    assert _create(guarded) == first


def test_claim_and_result_refuse_a_missing_bearer(guarded: TestClient) -> None:
    request_id = _create(guarded)
    assert guarded.post(f"/v1/qa/requests/{request_id}/claim").status_code == 401
    result = guarded.post(f"/v1/qa/requests/{request_id}/result", json={"verdicts": ["pass"]})
    assert result.status_code == 401


def test_bad_mode_and_bad_verdicts_are_rejected(guarded: TestClient) -> None:
    bad_mode = {"mission_id": "m1", "mode": "bogus", "nonce": "n2"}
    assert guarded.post("/v1/qa/requests", json=bad_mode, headers=AUTH).status_code == 422
    request_id = _create(guarded)
    guarded.post(f"/v1/qa/requests/{request_id}/claim", headers=AUTH)
    for verdicts in (["maybe"], "pass"):
        response = guarded.post(
            f"/v1/qa/requests/{request_id}/result", json={"verdicts": verdicts}, headers=AUTH
        )
        assert response.status_code == 422


def test_claim_then_result_moves_the_request_to_done(guarded: TestClient) -> None:
    request_id = _create(guarded)
    claimed = guarded.post(f"/v1/qa/requests/{request_id}/claim", headers=AUTH)
    assert claimed.json()["status"] == "running"
    finished = guarded.post(
        f"/v1/qa/requests/{request_id}/result",
        json={"verdicts": ["pass", "skipped"]},
        headers=AUTH,
    )
    assert finished.json()["status"] == "done"
    assert guarded.get(f"/v1/qa/requests/{request_id}", headers=AUTH).json()["verdicts"] == [
        "pass",
        "skipped",
    ]


def test_result_before_claim_is_409_and_unknown_id_is_404(guarded: TestClient) -> None:
    request_id = _create(guarded)
    early = guarded.post(
        f"/v1/qa/requests/{request_id}/result", json={"verdicts": ["pass"]}, headers=AUTH
    )
    assert early.status_code == 409
    assert guarded.get("/v1/qa/requests/nope", headers=AUTH).status_code == 404
    assert guarded.post("/v1/qa/requests/nope/claim", headers=AUTH).status_code == 404


def test_list_filters_by_status_and_rejects_unknown_status(guarded: TestClient) -> None:
    _create(guarded, nonce="queued-one")
    running_id = _create(guarded, nonce="running-one")
    guarded.post(f"/v1/qa/requests/{running_id}/claim", headers=AUTH)
    queued = guarded.get("/v1/qa/requests", params={"status": "queued"}, headers=AUTH).json()
    assert [item["nonce"] for item in queued] == ["queued-one"]
    unknown = guarded.get("/v1/qa/requests", params={"status": "bogus"}, headers=AUTH)
    assert unknown.status_code == 422


QA_GLOBAL_ROLES = (
    '{"qa_agent": {"1": "strata/qwen3.8-flash-next-q2_0", '
    '"options": {"fallback": ["local/qwen", "openrouter/x"]}}}'
)
QA_MISSION_ROLES = (
    '{"qa_agent": {"1": "anthropic/claude-opus-5-5", "options": {"fallback": "anthropic/haiku"}}}'
)


class _RolesStore:
    """A board whose only config is roles_json: the global text and one mission's text."""

    def __init__(self, roles_json: str, mission_roles: dict[str, str] | None = None) -> None:
        self._roles_json = roles_json
        self._mission_roles = mission_roles or {}

    def hermes_config(self) -> dict[str, str]:
        return {"roles_json": self._roles_json}

    def mission_config(self, mission_id: str) -> dict[str, str]:
        return {"roles_json": self._mission_roles.get(mission_id, "")}


def test_agent_fallbacks_answer_the_global_role_without_mission_id(settings: Settings) -> None:
    app = create_app(replace(settings, api_key=TOKEN))
    app.state.board_store = _RolesStore(QA_GLOBAL_ROLES)
    with TestClient(app) as client:
        answer = client.get("/v1/qa/agent-fallbacks", headers=AUTH).json()
        assert (answer["provider"], answer["model"], answer["model_spec"]) == (
            "strata",
            "qwen3.8-flash-next-q2_0",
            "strata/qwen3.8-flash-next-q2_0",
        )
        assert answer["fallbacks"] == ["local/qwen", "openrouter/x"]


def test_mission_id_roles_json_wins_over_the_global_qa_agent_role(settings: Settings) -> None:
    app = create_app(replace(settings, api_key=TOKEN))
    app.state.board_store = _RolesStore(QA_GLOBAL_ROLES, {"m1": QA_MISSION_ROLES})
    with TestClient(app) as client:
        answer = client.get(
            "/v1/qa/agent-fallbacks", params={"mission_id": "m1"}, headers=AUTH
        ).json()
        assert (answer["provider"], answer["model"], answer["model_spec"]) == (
            "anthropic",
            "claude-opus-5-5",
            "anthropic/claude-opus-5-5",
        )
        # the merge is per role, so the mission text replaces the whole global role
        assert answer["fallbacks"] == ["anthropic/haiku"]


def test_mission_id_without_roles_json_keeps_the_global_qa_agent_role(settings: Settings) -> None:
    app = create_app(replace(settings, api_key=TOKEN))
    app.state.board_store = _RolesStore(QA_GLOBAL_ROLES, {"m2": ""})
    with TestClient(app) as client:
        answer = client.get(
            "/v1/qa/agent-fallbacks", params={"mission_id": "m2"}, headers=AUTH
        ).json()
        assert (answer["provider"], answer["model"], answer["model_spec"]) == (
            "strata",
            "qwen3.8-flash-next-q2_0",
            "strata/qwen3.8-flash-next-q2_0",
        )
        # no mission override: the same resolved role as the mission-less request
        assert answer["fallbacks"] == ["local/qwen", "openrouter/x"]


@pytest.mark.parametrize(
    ("fallback", "expected"),
    [
        ('"openrouter/x"', ["openrouter/x"]),
        ('["openrouter/x", "local/y"]', ["openrouter/x", "local/y"]),
    ],
)
def test_qa_agent_fallbacks_come_from_the_role_options(
    settings: Settings, fallback: str, expected: list[str]
) -> None:
    roles = '{"qa_agent": {"1": "strata/qwen3.8-flash-next-q2_0", "options": {"fallback": %s}}}'
    app = create_app(replace(settings, api_key=TOKEN))
    app.state.board_store = _RolesStore(roles % fallback)
    with TestClient(app) as client:
        answer = client.get("/v1/qa/agent-fallbacks", headers=AUTH).json()
        assert (answer["provider"], answer["model"]) == ("strata", "qwen3.8-flash-next-q2_0")
        assert answer["fallbacks"] == expected


def test_qa_agent_fallbacks_are_empty_without_the_option(settings: Settings) -> None:
    app = create_app(replace(settings, api_key=TOKEN))
    app.state.board_store = _RolesStore('{"qa_agent": {"1": "strata/qwen3.8-flash-next-q2_0"}}')
    with TestClient(app) as client:
        answer = client.get("/v1/qa/agent-fallbacks", headers=AUTH).json()
        assert answer["fallbacks"] == []


QA_CONFIG_ERRORS = (
    # the qa_agent role is absent: the resolver has no default model to substitute
    ('{"worker": {"1": "strata/x"}, "reviewer": {"1": "openrouter/y"}}',
     "no model configured for role 'qa_agent'"),
    # the primary model of the role is not written as provider/model
    ('{"qa_agent": {"1": "qwen3.8-flash-next-q2_0"}}', "is not written as provider/model"),
    # roles_json is not parseable JSON at all (the json module's own reason text)
    ('{"qa_agent": {"1": "strata/x",', "Expecting property name enclosed in double quotes"),
)


@pytest.mark.parametrize(("roles_json", "reason"), QA_CONFIG_ERRORS)
def test_agent_fallbacks_answer_empty_for_a_broken_qa_config(
    settings: Settings,
    roles_json: str,
    reason: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(replace(settings, api_key=TOKEN))
    app.state.board_store = _RolesStore(roles_json)
    with TestClient(app) as client:
        response = client.get("/v1/qa/agent-fallbacks", headers=AUTH)
    assert response.status_code == 200
    answer = response.json()
    # the controlled answer: every field empty, no model of any kind handed out
    assert answer == {"provider": "", "model": "", "model_spec": "", "fallbacks": []}
    assert "default_model" not in answer
    # qa_agent has no default model, so none of the resolver's defaults reaches the payload
    for default_model in DEFAULT_MODELS.values():
        assert default_model not in response.text
    # the reason for the refusal is reported, not swallowed
    assert any(reason in record.message for record in caplog.records)
    # the payload carries no bearer token or provider key material
    assert TOKEN not in response.text
    assert "sk-" not in response.text


def test_agent_fallbacks_need_the_bearer(guarded: TestClient) -> None:
    assert guarded.get("/v1/qa/agent-fallbacks").status_code == 401
    assert guarded.get("/v1/qa/agent-fallbacks", headers=AUTH).status_code == 200


def test_run_detail_of_a_qa_run_reports_its_provider_and_model(guarded: TestClient) -> None:
    request_id = _create(guarded, nonce="detail-one")
    guarded.post(f"/v1/qa/requests/{request_id}/claim", headers=AUTH)
    detail = guarded.get(f"/v1/runs/run_{request_id}", headers=AUTH).json()
    assert detail["provider"] == "qa"
    assert detail["model"] == "scripted"
