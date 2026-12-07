"""Queue runtime status derivation for the Control tab (contract T005).

Pure functions over the dicts the queue agent publishes: the ``board.agent``
heartbeat row (``heartbeat_at`` plus the additive ``queue_state``,
``mission_id`` and ``task_id`` fields of ``host_info_json``,
docs/board-ops.md "Additive heartbeat fields") and the explicit control
records the dashboard resolves from ``board.commands``.  No I/O; time stamps
stay ISO-8601 strings and the age goes through the ``_iso`` / ``_age``
helpers of ``board_common`` / ``board_ops_state``.

``derive_queue_status`` answers one status dict:

- ``service``: ``alive`` while the heartbeat is at most ``stale_after_seconds``
  old, ``stale`` when it is older or unparseable, ``unknown`` when no row
  exists;
- ``work``: ``busy`` / ``idle`` / ``paused`` / ``stopped`` / ``error`` from the
  published ``queue_state``, otherwise ``stale`` — a missing or stale heartbeat
  is never STOPPED (docs/board-ops.md "Queue state model");
- ``paused`` / ``boundary_pause``: the queue is paused, and a boundary-pause
  record is present (or the queue is paused);
- ``mission`` / ``task``: ``{"id", "name"}`` / ``{"id", "title", "role"}`` —
  the ids the heartbeat publishes (the last published values while stale) with
  the details from ``control``;
- ``heartbeat_at``, ``age_seconds`` and ``reason``.

``control`` keys (all optional, filled by the caller from ``board.commands``
and the mission/run rows):

- ``stop``: the explicit stop record — a done ``stop_mission`` /
  ``restart_queue`` row or the agent's own stop record; its presence is what
  makes STOPPED possible;
- ``pause``: the boundary pause record — a ``pause_at_boundary`` row (``done``
  means the pause completed);
- ``error``: a failure record (``{"reason": ...}``) of a failed queue command
  or ``LAUNCH_FAILED``;
- ``mission`` / ``task``: the details of the mission and the task the
  heartbeat publishes (the caller resolves them by id).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .board_agent.commands import HEARTBEAT_SECONDS
from .board_common import _iso
from .board_ops_state import _age

__all__ = [
    "QUEUE_STALE_AFTER_SECONDS",
    "derive_queue_status",
]

#: The queue state is unknowable while the agent heartbeat is older than this:
#: 3 × the heartbeat cadence (docs/board-ops.md "Freshness threshold" — the
#: same 30 s ``STALE_AGENT_S`` and the UI enforce).
QUEUE_STALE_AFTER_SECONDS = 3 * HEARTBEAT_SECONDS


def _stamp(heartbeat: dict[str, Any] | None) -> str | None:
    """The ``heartbeat_at`` ISO stamp of a ``board.agent`` row (``None`` when
    the row or the field is missing)."""
    value = heartbeat.get("heartbeat_at") if heartbeat else None
    return value if isinstance(value, str) else None


def _published(heartbeat: dict[str, Any] | None) -> dict[str, Any]:
    """The additive heartbeat fields of the row (``host_info_json``); empty
    when the row or the field is missing — an older row publishes none."""
    info = heartbeat.get("host_info_json") if heartbeat else None
    return info if isinstance(info, dict) else {}


def _detail(value: Any) -> dict[str, Any]:
    """A ``control`` detail dict (``mission`` / ``task``), empty when absent."""
    return value if isinstance(value, dict) else {}


def _service(
    heartbeat: dict[str, Any] | None, now: datetime, stale_after_seconds: int
) -> tuple[str, float | None, str]:
    """The service state, the heartbeat age in seconds and the reason.

    ``unknown`` without a row; ``stale`` when the stamp is missing,
    unparseable or older than ``stale_after_seconds``; ``alive`` otherwise."""
    if heartbeat is None:
        return "unknown", None, "no agent heartbeat row"
    age = _age(_stamp(heartbeat), _iso(now))
    if age is None:
        return "stale", None, "heartbeat_at is missing or unparseable"
    if age > stale_after_seconds:
        return (
            "stale",
            age,
            f"heartbeat age {age:.0f} s is over the {stale_after_seconds} s threshold",
        )
    return "alive", age, ""


def _work_state(
    control: dict[str, Any], published: dict[str, Any]
) -> tuple[str, bool, bool, str]:
    """The work state, the two pause flags and the reason over the published
    ``queue_state`` and the control records.

    STOPPED is explicit only (docs/board-ops.md "Queue state model"): it needs
    a stop record in ``control``, without one the state is unknowable.  An
    older row that publishes no ``queue_state`` is ``stale`` the same way."""
    state = published.get("queue_state")
    boundary_pause = bool(control.get("pause"))
    if state == "ERROR" or control.get("error"):
        error = control.get("error")
        detail = error.get("reason") if isinstance(error, dict) else None
        if detail:
            return "error", False, boundary_pause, f"queue failure reported: {detail}"
        return "error", False, boundary_pause, "the queue agent reported a failure"
    if state == "STOPPED":
        if control.get("stop"):
            return "stopped", False, boundary_pause, "an explicit stop record is present"
        return (
            "stale",
            False,
            boundary_pause,
            "STOPPED published without an explicit stop record",
        )
    if state == "PAUSED":
        return "paused", True, True, "the boundary pause completed"
    if state == "RUNNING":
        return "busy", False, boundary_pause, "the queue agent reports a running mission"
    if state == "IDLE":
        return "idle", False, boundary_pause, "the queue agent reports idle"
    return (
        "stale",
        False,
        boundary_pause,
        "no queue_state published (an older row or the agent publishes none)",
    )


def derive_queue_status(
    heartbeat: dict[str, Any] | None,
    control: dict[str, Any],
    now: datetime,
    stale_after_seconds: int,
) -> dict[str, Any]:
    """One queue runtime status over the newest heartbeat and the control
    records.

    The contract is docs/board-ops.md "Queue state model" (T005): a missing or
    stale heartbeat is STALE/UNKNOWN, never STOPPED, and STOPPED needs an
    explicit stop record in ``control``.  ``now`` must be tz-aware like the
    stored stamps (``board.now()``)."""
    service, age, reason = _service(heartbeat, now, stale_after_seconds)
    published = _published(heartbeat)
    paused = False
    boundary_pause = False
    if service == "alive":
        work, paused, boundary_pause, reason = _work_state(control, published)
    else:
        work = "stale"
    mission = _detail(control.get("mission"))
    task = _detail(control.get("task"))
    return {
        "service": service,
        "work": work,
        "paused": paused,
        "boundary_pause": boundary_pause,
        "mission": {"id": published.get("mission_id"), "name": mission.get("name")},
        "task": {
            "id": published.get("task_id"),
            "title": task.get("title"),
            "role": task.get("role"),
        },
        "heartbeat_at": _stamp(heartbeat),
        "age_seconds": age,
        "reason": reason,
    }