"""Tests for the dashboard proxy of the engine sign-in: flag off, the header on writes, the
operator key towards the runner, and the shape of the pasted code."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from ahawr_runner import dashboard as dashboard_module
from ahawr_runner.dashboard import DashboardSettings, create_dashboard_app
from ahawr_runner.engine_login import ENGINE_LOGIN_FLAG

HEADER = {"X-AHAWR-Dashboard": "1"}
OPERATOR_KEY = "operator-test-key"


def stub_runner(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str, Any]]:
    calls: list[tuple[str, str, str, Any]] = []

    async def runner(
        settings: DashboardSettings,
        method: str,
        path: str,
        key: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        calls.append((method, path, key, body))
        return 200, {"engine": "claude"}

    monkeypatch.setattr(dashboard_module, "runner_host_action", runner)
    return calls


def client() -> TestClient:
    app = create_dashboard_app(DashboardSettings(host_actions_operator_key=OPERATOR_KEY))
    return TestClient(app, base_url="http://localhost")


def test_flag_off_reports_disabled_and_calls_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENGINE_LOGIN_FLAG, raising=False)
    calls = stub_runner(monkeypatch)
    with client() as http:
        assert http.get("/api/engine-login").json()["enabled"] is False
        assert http.get("/api/engine-login/claude").status_code == 404
        assert http.post("/api/engine-login/claude/start", headers=HEADER).status_code == 404
    assert calls == []


def test_flag_on_forwards_with_the_operator_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENGINE_LOGIN_FLAG, "1")
    calls = stub_runner(monkeypatch)
    with client() as http:
        assert http.get("/api/engine-login").json() == {
            "enabled": True,
            "engines": ["claude", "codex"],
        }
        assert http.get("/api/engine-login/codex").status_code == 200
        assert http.post("/api/engine-login/claude/start", headers=HEADER).status_code == 200
        sent = http.post("/api/engine-login/claude/code", json={"code": "abc"}, headers=HEADER)
        assert sent.status_code == 200
        assert http.post("/api/engine-login/claude/cancel", headers=HEADER).status_code == 200
    assert [(m, p) for m, p, _, _ in calls] == [
        ("GET", "/v1/engine-login/codex"),
        ("POST", "/v1/engine-login/claude/start"),
        ("POST", "/v1/engine-login/claude/code"),
        ("POST", "/v1/engine-login/claude/cancel"),
    ]
    assert {key for _, _, key, _ in calls} == {OPERATOR_KEY}
    assert calls[2][3] == {"code": "abc"}


def test_writes_need_the_dashboard_header_and_a_known_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENGINE_LOGIN_FLAG, "1")
    calls = stub_runner(monkeypatch)
    with client() as http:
        assert http.post("/api/engine-login/claude/start").status_code == 403
        assert http.get("/api/engine-login/gemini").status_code == 404
        bad = http.post("/api/engine-login/claude/code", json={"code": 5}, headers=HEADER)
        assert bad.status_code == 422
    assert calls == []
