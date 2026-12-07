"""Controller loop of the queue: select, start, wait for the end, notify, repeat.

All I/O goes through the injected objects. A stop is honoured only at a mission boundary,
never between the start of a mission and its end.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Protocol

from .runner_api import DispatchIdentityStore, RunnerApi, wait_mission_identity
from .selection import COMPLETED_STATE

logger = logging.getLogger("ahawr_runner.queue_ctl.loop")

StopReason = str
STOP_REQUESTED = "stop_requested"
MAX_MISSIONS = "max_missions"
MAX_IDLE_POLLS = "max_idle_polls"
LAUNCH_FAILED = "launch_failed"
PAUSED = "paused"
WAIT_TIMEOUT = "wait_timeout"


class Selection(Protocol):
    def next_mission_id(self) -> str | None:
        """The id of the mission to run next, None when nothing is due."""
        ...


class Launcher(Protocol):
    def start(self, mission_id: str) -> bool:
        """Start the mission (implemented by the n8n client); False when it did not start."""
        ...


class Notices(Protocol):
    def send(self, text: str, mission_id: str = "") -> bool:
        """Send a queue_watch notice about the mission."""
        ...


def _run_one(
    mission_id: str,
    launcher: Launcher,
    runner_api: RunnerApi,
    notices: Notices,
    identities: DispatchIdentityStore | None = None,
) -> StopReason | None:
    """Start one mission and wait for its end; a reason when the loop must stop afterwards."""
    if not launcher.start(mission_id):
        notices.send(f"⚠️ Миссия {mission_id} не запустилась.", mission_id)
        return LAUNCH_FAILED
    # shortcut: dispatch_id is the mission_id (launcher.py:73), pass the real dispatch_id here
    # when a rerun needs a fresh id, upgrade then
    outcome, mapping = wait_mission_identity(runner_api, mission_id, mission_id, identities)
    if mapping is not None:
        logger.info(
            "mission %s dispatch %s: execution %s, run %s, session %s",
            mission_id,
            mapping.dispatch_id,
            mapping.execution_id,
            mapping.run_id,
            mapping.session_id,
        )
    if outcome == "ended":
        status = runner_api.mission_status(mission_id)
        if status == COMPLETED_STATE:
            notices.send(f"✅ Миссия {mission_id} завершена.", mission_id)
        else:
            notices.send(f"❌ Миссия {mission_id} не завершена (состояние {status}).", mission_id)
        return None
    if outcome == "stopped":
        notices.send(f"⛔ Очередь миссий остановилась: миссия {mission_id} на паузе.", mission_id)
        return PAUSED
    notices.send(f"⚠️ Миссия {mission_id} не завершилась: ожидание истекло.", mission_id)
    return WAIT_TIMEOUT


def run_queue(
    selection: Selection,
    launcher: Launcher,
    runner_api: RunnerApi,
    notices: Notices,
    identities: DispatchIdentityStore | None = None,
    *,
    max_missions: int,
    idle_poll_seconds: float,
    max_idle_polls: int,
    stop_requested: Callable[[], bool],
    sleep: Callable[[float], None] = time.sleep,
) -> StopReason:
    """Run missions one after another; return why the loop stopped."""
    done = 0
    idle = 0
    while done < max_missions:
        if stop_requested():
            return STOP_REQUESTED
        mission_id = selection.next_mission_id()
        if mission_id is None:
            idle += 1
            if idle >= max_idle_polls:
                notices.send("🏁 Очередь миссий закончилась: все миссии пройдены или пропущены.")
                return MAX_IDLE_POLLS
            sleep(idle_poll_seconds)
            continue
        idle = 0
        done += 1
        reason = _run_one(mission_id, launcher, runner_api, notices, identities)
        if reason is not None:
            logger.info("queue loop stops after %s: %s", mission_id, reason)
            return reason
    return MAX_MISSIONS
