"""Queue runtime status derivation (contract T005, docs/board-ops.md)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from ahawr_runner.board_agent.commands import HEARTBEAT_SECONDS
from ahawr_runner.board_queue_status import (
    QUEUE_STALE_AFTER_SECONDS,
    derive_queue_status,
)

NOW = datetime(2026, 10, 17, 12, 0, 0, tzinfo=UTC)


def _heartbeat(
    state: str | None = None,
    mission_id: str | None = None,
    task_id: str | None = None,
    age_s: float = 0.0,
) -> dict[str, Any]:
    """One ``board.agent`` row ``age_s`` seconds old at ``NOW``; the additive
    fields go into ``host_info_json`` (``None`` when nothing is published)."""
    host_info: dict[str, Any] | None = None
    if state is not None or mission_id is not None or task_id is not None:
        host_info = {"queue_state": state, "mission_id": mission_id, "task_id": task_id}
    stamp = (NOW - timedelta(seconds=age_s)).isoformat()
    return {"id": 1, "heartbeat_at": stamp, "version": "0.1.0", "host_info_json": host_info}


def test_threshold_constant_is_three_times_the_cadence() -> None:
    assert QUEUE_STALE_AFTER_SECONDS == 3 * HEARTBEAT_SECONDS == 30


def test_missing_heartbeat_is_unknown_and_stale_never_stopped() -> None:
    result = derive_queue_status(None, {}, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert result["service"] == "unknown"
    assert result["work"] == "stale"
    assert result["work"] != "stopped"
    assert result["mission"] == {"id": None, "name": None}
    assert result["task"] == {"id": None, "title": None, "role": None}
    assert result["heartbeat_at"] is None
    assert result["age_seconds"] is None


def test_stale_heartbeat_is_not_reported_as_stopped() -> None:
    heartbeat = _heartbeat(state="STOPPED", age_s=40.0)
    result = derive_queue_status(heartbeat, {}, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert result["service"] == "stale"
    assert result["work"] == "stale"
    assert result["work"] != "stopped"
    assert result["age_seconds"] == 40.0
    assert "threshold" in result["reason"]


def test_fresh_running_heartbeat_is_busy_with_mission_and_task() -> None:
    heartbeat = _heartbeat(state="RUNNING", mission_id="M12", task_id="T003")
    control = {
        "mission": {"id": "M12", "name": "llamacpp-speed-tuning"},
        "task": {"id": "T003", "title": "T003 — worker run", "role": "worker"},
    }
    result = derive_queue_status(heartbeat, control, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert result["service"] == "alive"
    assert result["work"] == "busy"
    assert result["paused"] is False
    assert result["boundary_pause"] is False
    assert result["mission"] == {"id": "M12", "name": "llamacpp-speed-tuning"}
    assert result["task"] == {"id": "T003", "title": "T003 — worker run", "role": "worker"}
    assert result["heartbeat_at"] == heartbeat["heartbeat_at"]
    assert result["age_seconds"] == 0.0


def test_stopped_needs_an_explicit_stop_record() -> None:
    heartbeat = _heartbeat(state="STOPPED")
    without = derive_queue_status(heartbeat, {}, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert without["work"] != "stopped"
    assert without["work"] == "stale"
    assert "stop record" in without["reason"]

    control = {"stop": {"action": "stop_mission", "status": "done"}}
    with_record = derive_queue_status(heartbeat, control, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert with_record["work"] == "stopped"
    assert with_record["service"] == "alive"


def test_paused_idle_and_error_states() -> None:
    pause = {"pause": {"action": "pause_at_boundary", "status": "done"}}
    paused = derive_queue_status(_heartbeat(state="PAUSED"), pause, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert paused["service"] == "alive"
    assert paused["work"] == "paused"
    assert paused["paused"] is True
    assert paused["boundary_pause"] is True

    idle = derive_queue_status(_heartbeat(state="IDLE"), {}, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert idle["service"] == "alive"
    assert idle["work"] == "idle"
    assert idle["paused"] is False
    assert idle["mission"] == {"id": None, "name": None}

    error = derive_queue_status(_heartbeat(state="ERROR"), {}, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert error["service"] == "alive"
    assert error["work"] == "error"

    failed = derive_queue_status(
        _heartbeat(state="RUNNING"),
        {"error": {"reason": "LAUNCH_FAILED"}},
        NOW,
        QUEUE_STALE_AFTER_SECONDS,
    )
    assert failed["service"] == "alive"
    assert failed["work"] == "error"
    assert "LAUNCH_FAILED" in failed["reason"]


def test_fresh_heartbeat_without_queue_state_reads_stale() -> None:
    result = derive_queue_status(_heartbeat(), {}, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert result["service"] == "alive"
    assert result["work"] == "stale"
    assert result["work"] != "stopped"


def test_threshold_boundary_at_minus_one_and_plus_one_second() -> None:
    """The freshness rule is ``age > threshold`` (docs/board-ops.md "Freshness
    threshold", 3 × the 10 s cadence = 30 s): threshold-1 s and exactly the
    threshold are alive, threshold+1 s is stale."""
    cases = ((29.0, "alive", "busy"), (30.0, "alive", "busy"), (31.0, "stale", "stale"))
    for age_s, service, work in cases:
        heartbeat = _heartbeat(state="RUNNING", age_s=age_s)
        result = derive_queue_status(
            heartbeat, {}, NOW, QUEUE_STALE_AFTER_SECONDS
        )
        assert result["service"] == service, age_s
        assert result["work"] == work, age_s
        assert result["age_seconds"] == age_s


def test_boundary_pause_record_with_a_running_queue() -> None:
    """A ``pause_at_boundary`` record while the agent still publishes RUNNING:
    the queue is busy, the pause is not completed yet (``paused`` False) but
    the boundary pause is flagged."""
    control = {"pause": {"action": "pause_at_boundary", "status": "pending"}}
    result = derive_queue_status(
        _heartbeat(state="RUNNING"), control, NOW, QUEUE_STALE_AFTER_SECONDS
    )
    assert result["service"] == "alive"
    assert result["work"] == "busy"
    assert result["paused"] is False
    assert result["boundary_pause"] is True


def test_agent_alive_while_the_queue_is_explicitly_stopped() -> None:
    """The service state tracks the agent heartbeat, the work state the queue:
    a fresh heartbeat with an explicit stop record is service alive + work
    stopped (docs/board-ops.md "Queue state model", STOPPED row)."""
    heartbeat = _heartbeat(state="STOPPED", age_s=5.0)
    control = {"stop": {"action": "stop_mission", "status": "done"}}
    result = derive_queue_status(heartbeat, control, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert result["service"] == "alive"
    assert result["work"] == "stopped"
    assert result["paused"] is False
    assert result["age_seconds"] == 5.0
    assert "stop record" in result["reason"]


def test_queue_alive_while_the_old_host_scripts_are_absent() -> None:
    """The retired host ``queue_watch``/``board_agent`` write nothing: the
    derivation needs only the heartbeat row.  A fresh RUNNING row with no
    control records still reads busy; an old-shape row (``host_info_json``
    with only ``pid``, no additive fields) reads alive + stale, never stopped
    (docs/board-ops.md "Additive heartbeat fields")."""
    running = derive_queue_status(_heartbeat(state="RUNNING"), {}, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert running["service"] == "alive"
    assert running["work"] == "busy"

    old_row: dict[str, Any] = {
        "id": 1,
        "heartbeat_at": NOW.isoformat(),
        "version": "0.1.0",
        "host_info_json": {"pid": 4242},
    }
    old = derive_queue_status(old_row, {}, NOW, QUEUE_STALE_AFTER_SECONDS)
    assert old["service"] == "alive"
    assert old["work"] == "stale"
    assert old["work"] != "stopped"