"""Tests for the engine sign-in: the session of a fake login command, the code hand-over, the
bounds, and the /v1/engine-login routes with the flag off and on."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ahawr_runner.api import create_app
from ahawr_runner.config import Settings
from ahawr_runner.engine_login import (
    ENGINE_LOGIN_FLAG,
    EngineLogin,
    LoginError,
    clean_line,
    engine_login_enabled,
    parse_status,
)

OPERATOR_KEY = "test-operator-key"
OPERATOR_AUTH = {"Authorization": f"Bearer {OPERATOR_KEY}"}
CLAUDE_FAKE = (
    "import sys\n"
    "print('Opening browser', flush=True)\n"
    "print('visit: https://claude.example/authorize?code=true', flush=True)\n"
    "line = sys.stdin.readline().strip()\n"
    "sys.exit(0 if line == 'good-code-123' else 3)\n"
)
CODEX_FAKE = (
    "import time\n"
    "print('\\x1b[94mhttps://auth.example/codex/device\\x1b[0m', flush=True)\n"
    "print('   ABCD-EFGH1', flush=True)\n"
    "time.sleep(0.4)\n"
)
HANG_FAKE = "import time\nprint('https://x.example/', flush=True)\ntime.sleep(30)\n"


def fake(script: str) -> list[str]:
    return [sys.executable, "-c", script]


def make_login(
    claude: str = CLAUDE_FAKE, codex: str = CODEX_FAKE, max_seconds: int = 60
) -> EngineLogin:
    return EngineLogin(
        env={"CODEX_LOGIN_HOME": "unused"},
        login_commands={"claude": fake(claude), "codex": fake(codex)},
        status_commands={"claude": fake("print('{}')"), "codex": fake("print('Not logged in')")},
        max_seconds=max_seconds,
    )


def wait_for(check: Callable[[], bool], seconds: float = 8.0) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError("condition not reached in time")


def session_state(login: EngineLogin, engine: str) -> str:
    return str(login.status(engine)["session"]["state"])


def test_the_flag_reads_one_or_true() -> None:
    assert engine_login_enabled({ENGINE_LOGIN_FLAG: "1"})
    assert engine_login_enabled({ENGINE_LOGIN_FLAG: "TRUE"})
    assert not engine_login_enabled({})
    assert not engine_login_enabled({ENGINE_LOGIN_FLAG: "0"})


def test_claude_login_shows_the_link_then_takes_the_code() -> None:
    login = make_login()
    started = login.start("claude")
    assert started["needs_code"] is True
    wait_for(lambda: bool(login.status("claude")["session"]["url"]))
    assert login.status("claude")["session"]["url"].startswith("https://claude.example/")
    login.submit_code("claude", "good-code-123")
    wait_for(lambda: session_state(login, "claude") == "done")


def test_claude_login_with_a_wrong_code_fails_with_the_output_tail() -> None:
    login = make_login()
    login.start("claude")
    login.submit_code("claude", "wrong-code-123")
    wait_for(lambda: session_state(login, "claude") == "failed")
    assert "claude.example" in login.status("claude")["session"]["message"]


def test_codex_login_reports_the_link_and_the_device_code() -> None:
    login = make_login()
    login.start("codex")
    wait_for(lambda: bool(login.status("codex")["session"]["device_code"]))
    session = login.status("codex")["session"]
    assert session["url"] == "https://auth.example/codex/device"
    assert session["device_code"] == "ABCD-EFGH1"
    assert session["needs_code"] is False
    wait_for(lambda: session_state(login, "codex") == "done")


def test_a_bad_code_shape_is_refused_before_it_reaches_the_process() -> None:
    login = make_login(claude=HANG_FAKE)
    login.start("claude")
    for code in ("short", "has space in it", "x" * 700, "line\nbreak-123456"):
        with pytest.raises(LoginError) as refused:
            login.submit_code("claude", code)
        assert refused.value.code == "bad_code"
    login.cancel("claude")


def test_codex_takes_no_pasted_code_and_unknown_engines_are_refused() -> None:
    login = make_login()
    with pytest.raises(LoginError) as no_code:
        login.submit_code("codex", "good-code-123")
    assert no_code.value.code == "no_code_needed"
    with pytest.raises(LoginError) as unknown:
        login.start("gemini")
    assert unknown.value.status == 404


def test_a_code_without_a_waiting_session_is_refused() -> None:
    login = make_login()
    with pytest.raises(LoginError) as refused:
        login.submit_code("claude", "good-code-123")
    assert refused.value.code == "no_session"


def test_cancel_stops_the_process_and_start_replaces_a_waiting_session() -> None:
    login = make_login(claude=HANG_FAKE)
    login.start("claude")
    first = login._sessions["claude"].process
    login.start("claude")
    assert first is not None
    wait_for(lambda: first.poll() is not None)
    assert login.cancel("claude")["session"]["state"] == "cancelled"
    with pytest.raises(LoginError):
        login.cancel("claude")


def test_a_session_expires_after_the_time_limit() -> None:
    login = make_login(claude=HANG_FAKE, max_seconds=1)
    login.start("claude")
    wait_for(lambda: session_state(login, "claude") == "expired")
    assert "1 s" in login.status("claude")["session"]["message"]


def test_a_missing_engine_binary_is_reported() -> None:
    login = EngineLogin(
        env={},
        login_commands={"claude": ["no-such-binary-xyz"]},
        status_commands={"claude": ["no-such-binary-xyz"]},
    )
    with pytest.raises(LoginError) as missing:
        login.start("claude")
    assert missing.value.status == 503
    assert login.status("claude")["logged_in"] is False


def test_parse_status_of_both_engines() -> None:
    assert parse_status("claude", '{"loggedIn": true, "authMethod": "oauth_token"}') == (
        True,
        "oauth_token",
    )
    assert parse_status("claude", "not json") == (False, "")
    assert parse_status("codex", "Logged in using ChatGPT") == (True, "chatgpt")
    assert parse_status("codex", "Not logged in") == (False, "")
    assert clean_line("\x1b[94mhello\x1b[0m ") == "hello"


@pytest.fixture
def login_client(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv(ENGINE_LOGIN_FLAG, "1")
    s = replace(settings, host_actions_operator_key=OPERATOR_KEY)
    with TestClient(create_app(s)) as client:
        client.app.state.engine_login = make_login()  # type: ignore[attr-defined]
        yield client


def test_the_routes_do_not_exist_with_the_flag_off(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ENGINE_LOGIN_FLAG, raising=False)
    s = replace(settings, host_actions_operator_key=OPERATOR_KEY)
    with TestClient(create_app(s)) as client:
        assert client.get("/v1/engine-login/claude", headers=OPERATOR_AUTH).status_code == 404


def test_the_routes_need_the_operator_key(login_client: TestClient) -> None:
    assert login_client.get("/v1/engine-login/claude").status_code == 401
    wrong = {"Authorization": "Bearer other"}
    assert login_client.post("/v1/engine-login/claude/start", headers=wrong).status_code == 401


def test_the_routes_run_a_whole_sign_in(login_client: TestClient) -> None:
    started = login_client.post("/v1/engine-login/claude/start", headers=OPERATOR_AUTH)
    assert started.json()["state"] == "waiting"
    bad = login_client.post(
        "/v1/engine-login/claude/code", json={"code": "no"}, headers=OPERATOR_AUTH
    )
    assert bad.status_code == 422
    sent = login_client.post(
        "/v1/engine-login/claude/code", json={"code": "good-code-123"}, headers=OPERATOR_AUTH
    )
    assert sent.status_code == 200

    def done() -> bool:
        body: dict[str, Any] = login_client.get(
            "/v1/engine-login/claude", headers=OPERATOR_AUTH
        ).json()
        return bool(body["session"]) and body["session"]["state"] == "done"

    wait_for(done)
    assert login_client.get("/v1/engine-login/gemini", headers=OPERATOR_AUTH).status_code == 404
