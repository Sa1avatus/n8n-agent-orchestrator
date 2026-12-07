from __future__ import annotations

from typing import Any

from ahawr_runner.board_agent import commands, host_bridge

REQUEST_ID = "a" * 32


class FakeCall:
    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def __call__(self, method: str, path: str, payload: dict[str, Any] | None) -> Any:
        self.calls.append((method, path, payload))
        return self.answer


def test_restart_queue_is_requested_for_n8n() -> None:
    call = FakeCall({"id": REQUEST_ID})
    result = host_bridge.request_host_action(call, "restart_queue", {}, "why")
    assert result["status"] == "requested via host-actions"
    assert result["host_action_id"] == REQUEST_ID
    assert call.calls == [
        ("POST", "/v1/host-actions", {"action": "restart", "service": "n8n", "reason": "why"})
    ]


def test_service_outside_the_whitelist_is_not_available() -> None:
    call = FakeCall({"id": REQUEST_ID})
    result = host_bridge.request_host_action(
        call, "rebuild_service", {"service": "ahawr-postgres"}, "why"
    )
    assert result["status"] == "not available"
    assert result["reason"] == "service 'ahawr-postgres' is not whitelisted"
    assert call.calls == []


def test_answer_without_id_is_not_available_and_asked_once() -> None:
    call = FakeCall({"state": "pending"})
    result = host_bridge.request_host_action(call, "restart_queue", {}, "why")
    assert result["status"] == "not available"
    assert len(call.calls) == 1


def test_rebuild_service_plan_goes_through_host_actions() -> None:
    call = FakeCall({"id": REQUEST_ID})
    plan = commands.Plan("rebuild_service", {"service": "ahawr-dashboard"})
    outcome = commands.request_via_host_actions(plan, call)
    assert outcome.status == commands.DONE
    assert outcome.result["host_action_id"] == REQUEST_ID
    assert len(call.calls) == 1
