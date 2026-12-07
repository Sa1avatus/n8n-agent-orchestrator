from __future__ import annotations

import importlib
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import pytest

import ahawr_runner.board_agent.__main__ as agent_main
from ahawr_runner.board_agent import commands, host_bridge, publish

# shortcut: the package name is the commands module (see board_agent/__init__.py), so patch the
# package: run_loop's functions read the same module globals. The swap is invisible to mypy, so the
# handle is typed as Any rather than as the package.
board_agent: Any = importlib.import_module("ahawr_runner.board_agent")

REQUEST_ID = "b" * 32


class FakeRunnerCall:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def __call__(self, method: str, path: str, payload: dict[str, Any] | None) -> Any:
        self.calls.append((method, path, payload))
        return self.answer


class FakeClient:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.claims = 0
        self.results: list[tuple[str, Any]] = []
        self.rejections: list[str] = []

    def write_heartbeat(self) -> bool:
        return True

    def claim_next(self) -> dict[str, Any] | None:
        self.claims += 1
        return self.rows.pop(0) if self.rows else None

    def write_result(self, command: Mapping[str, Any], status: str, result: Any) -> bool:
        self.results.append((status, result))
        return True

    def reject_command(self, command: Mapping[str, Any], reason: str) -> bool:
        self.rejections.append(reason)
        return True

    def publish_queue_log(self) -> bool:
        return True


def _rebuild_row(number: int) -> dict[str, Any]:
    return {
        "id": number,
        "action": "rebuild_service",
        "args_json": {"service": "ahawr-dashboard"},
        "confirm_token": "tok",
    }


def test_docker_command_becomes_a_host_actions_post(monkeypatch: pytest.MonkeyPatch) -> None:
    call = FakeRunnerCall({"id": REQUEST_ID})
    monkeypatch.setattr(board_agent, "_runner_call", call)
    client = FakeClient([_rebuild_row(1)])
    board_agent.run_tick(cast(Any, client), board_agent.LoopState(), 0.0)
    assert len(call.calls) == 1
    method, path, body = call.calls[0]
    assert (method, path) == ("POST", "/v1/host-actions")
    assert body is not None
    assert set(body) == {"action", "service", "reason"}
    assert (body["action"], body["service"]) == ("recreate", "ahawr-dashboard")
    assert client.rejections == []
    status, result = client.results[0]
    assert status == board_agent.DONE
    assert "host-actions" in result["status"]
    assert result["host_action_id"] == REQUEST_ID


@pytest.mark.parametrize(
    ("command", "args"),
    [
        ("rebuild_service", {"service": "ahawr-postgres"}),
        ("stop_mission", {}),
    ],
)
def test_non_whitelisted_action_is_reported_unavailable(
    command: str, args: dict[str, str]
) -> None:
    call = FakeRunnerCall({"id": REQUEST_ID})
    result = host_bridge.request_host_action(call, command, args, "why")
    assert result["status"] == "not available"
    assert result["reason"]
    assert call.calls == []


def test_poll_loop_runs_one_command_per_poll_and_stops_at_max_polls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call = FakeRunnerCall({"id": REQUEST_ID})
    monkeypatch.setattr(board_agent, "_runner_call", call)
    monkeypatch.setattr(board_agent.QUEUE, "alive", lambda: False)
    client = FakeClient([_rebuild_row(n) for n in range(5)])
    code = agent_main.run_loop(
        cast(Any, client), threading.Event(), max_polls=3, poll_seconds=0.0
    )
    assert code == agent_main.EXIT_OK
    assert client.claims == 3
    assert len(call.calls) == 3
    assert len(client.rows) == 2
    assert client.rejections == []


def test_host_only_snapshot_sections_are_marked_unavailable(tmp_path: Path) -> None:
    snapshot = publish.build_snapshot(tmp_path / "missing_queue.log")
    for name in ("hardware", "docker_vm", "docker_watchdog", "health", "n8n", "tg_relay"):
        assert snapshot[name]["available"] is False
        assert snapshot[name]["reason"]
    assert snapshot["queue"]["available"] is False


def test_the_wanted_queue_is_remembered_only_with_the_full_queue_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("QUEUE_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("QUEUE_N8N_LAUNCH", raising=False)
    commands.set_queue_wanted(True)
    assert list(tmp_path.iterdir()) == [] and not commands.queue_wanted()
    monkeypatch.setenv("QUEUE_N8N_LAUNCH", "1")
    commands.set_queue_wanted(True)
    assert commands.queue_wanted()
    commands.set_queue_wanted(False)
    assert not commands.queue_wanted()


def test_flag_off_exits_without_db_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("database touched with the flag off")

    monkeypatch.setattr(agent_main, "PgdbDb", forbidden)
    monkeypatch.setattr(agent_main, "BoardClient", forbidden)
    assert agent_main.main({}) == agent_main.EXIT_OK


def test_the_runs_list_is_asked_from_the_dashboard() -> None:
    url = commands._runner_argv("/api/runs?limit=1")[-1]
    assert url == f"{commands.DASHBOARD}/api/runs?limit=1"
