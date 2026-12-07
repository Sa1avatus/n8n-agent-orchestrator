"""Board agent bridge: commands that need a container go to the runner as host-action requests.

The agent never runs a container command. It sends POST /v1/host-actions {action, service, reason}
through the runner call it is given (method, path, payload -> JSON), records the request id and
returns at once; the outcome is read later with GET /v1/host-actions/<id>.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from ahawr_runner.host_actions import MAX_REASON_CHARS, WhitelistError, validate_request

RunnerCall = Callable[[str, str, dict[str, Any] | None], Any]

HOST_ACTIONS_PATH = "/v1/host-actions"
REQUESTED_STATUS = "requested via host-actions"
# board command -> (host action, host-action service); the service may come from the row's args
FIXED_TARGETS: Mapping[str, tuple[str, str]] = {"restart_queue": ("restart", "n8n")}
SERVICE_ACTIONS: Mapping[str, str] = {"rebuild_service": "recreate"}


def _unavailable(reason: str) -> dict[str, Any]:
    return {"status": "not available", "reason": reason}


def _target(command: str, args: Mapping[str, str]) -> tuple[str, str] | None:
    if command in FIXED_TARGETS:
        return FIXED_TARGETS[command]
    action = SERVICE_ACTIONS.get(command)
    service = args.get("service", "")
    return (action, service) if action and service else None


def request_host_action(
    call: RunnerCall, command: str, args: Mapping[str, str], reason: str
) -> dict[str, Any]:
    """Send the host-action request for a board command; never waits for the operator."""
    target = _target(command, args)
    if target is None:
        return _unavailable(f"{command} has no host action")
    action, service = target
    try:
        validate_request(action, service)
    except WhitelistError as exc:
        return _unavailable(str(exc))
    body = {"action": action, "service": service, "reason": reason[:MAX_REASON_CHARS]}
    try:
        created = call("POST", HOST_ACTIONS_PATH, body)
    except (OSError, ValueError, RuntimeError) as exc:
        return _unavailable(f"host-actions request failed: {exc}")
    request_id = created.get("id") if isinstance(created, dict) else None
    if not isinstance(request_id, str) or not request_id:
        return _unavailable("host-actions answer has no id")
    return {
        "status": REQUESTED_STATUS,
        "host_action_id": request_id,
        "action": action,
        "service": service,
    }


def read_host_action(call: RunnerCall, request_id: str) -> dict[str, Any]:
    """One GET of the stored request; the caller decides when to ask again."""
    answer = call("GET", f"{HOST_ACTIONS_PATH}/{request_id}", None)
    if not isinstance(answer, dict):
        raise ValueError("host-actions answer is not an object")
    return answer
