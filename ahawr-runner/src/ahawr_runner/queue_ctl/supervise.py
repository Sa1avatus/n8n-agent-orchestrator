"""The full queue loop of the container: what real_queue_board.sh does on the host.

One mission is one or more runs: an execution that ends with the state still ``active`` (a Docker
or network blip, an n8n restart) is started again and resumes at its task. A completed mission
leaves the queue, a failed retry is spent, two failures in a row stop the queue. A stop request
is honoured between missions only.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Protocol

from ..n8n_client import N8nClientError
from .board_queue import Pick
from .mission_store import MissionStoreError
from .patching import PatchError
from .selection import ACTIVE_STATE, COMPLETED_STATE, FAILED_STATE, BoardError, BoardUnavailable

logger = logging.getLogger("ahawr_runner.queue_ctl.supervise")

START_GRACE_SECONDS = 90.0
EXECUTION_POLL_SECONDS = 60.0
MAX_EXECUTION_POLLS = 72 * 60  # three days of one execution
MAX_POLL_ERRORS = 60
LAUNCH_TRIES = 6
LAUNCH_RETRY_SECONDS = 120.0
MAX_RUNS = 15
MAX_RUNS_WITHOUT_PROGRESS = 3
MAX_FAILURES_IN_A_ROW = 2
IDLE_POLL_SECONDS = 60.0
MAX_IDLE_POLLS = 7 * 24 * 60  # a week with nothing to run
MAX_PICKS = 200

STOP_REQUESTED = "stop_requested"
TWO_FAILURES = "two_failures"
IDLE_TIMEOUT = "max_idle_polls"
PICK_LIMIT = "max_picks"
EXECUTION_STUCK = "execution_stuck"
READ_ERRORS = (N8nClientError, MissionStoreError, PatchError, BoardError, BoardUnavailable)


class Queue(Protocol):
    def pick(self, skipped: frozenset[str]) -> Pick | None: ...

    def remove(self, mission_id: str) -> None: ...

    def spend_retry(self, mission_id: str) -> None: ...


class Launcher(Protocol):
    def start(self, mission_id: str, attempts: int | None = None) -> bool: ...


class State(Protocol):
    def status(self, mission_id: str) -> str: ...

    def event_count(self, mission_id: str) -> int: ...


class Executions(Protocol):
    def running_mission(self) -> str | None:
        """The mission of the running main-workflow execution, None when nothing runs."""
        ...


class Notices(Protocol):
    def send(self, text: str, mission_id: str = "") -> bool: ...


class ExecutionStuck(Exception):
    """The execution did not end within the poll bound."""


class QueueSupervisor:
    def __init__(
        self,
        queue: Queue,
        launcher: Launcher,
        state: State,
        executions: Executions,
        notices: Notices,
        stop_requested: Callable[[], bool],
        sleep: Callable[[float], None] = time.sleep,
        max_idle_polls: int = MAX_IDLE_POLLS,
    ) -> None:
        self._queue = queue
        self._launcher = launcher
        self._state = state
        self._executions = executions
        self._notices = notices
        self._stop_requested = stop_requested
        self._sleep = sleep
        self._max_idle_polls = max_idle_polls
        self._skipped: set[str] = set()
        self._failures = 0

    def run(self) -> str:
        logger.info("queue started")
        try:
            return self._run()
        except ExecutionStuck as exc:
            self._notices.send(f"⚠️ Очередь остановлена: {exc}")
            return EXECUTION_STUCK

    def _run(self) -> str:
        idle = 0
        picks = 0
        while picks < MAX_PICKS:
            if self._stop_requested():
                return STOP_REQUESTED
            try:
                pick, adopted = self._next()
            except READ_ERRORS as exc:
                logger.warning("next mission not read: %s", exc)
                pick, adopted = None, False
            if pick is None:
                idle += 1
                if idle == 1:
                    logger.info("nothing to run: waiting for a mission in the queue")
                if idle >= self._max_idle_polls:
                    return IDLE_TIMEOUT
                self._sleep(IDLE_POLL_SECONDS)
                continue
            idle = 0
            picks += 1
            self._finish(pick.mission_id, self._run_mission(pick, adopted))
            if self._failures >= MAX_FAILURES_IN_A_ROW:
                self._notices.send("⛔ Очередь остановлена: две неудачи подряд.")
                return TWO_FAILURES
        return PICK_LIMIT

    def _next(self) -> tuple[Pick | None, bool]:
        """(mission, adopted): an execution already running is waited for, never started twice."""
        running = self._executions.running_mission()
        if running is not None:
            logger.info("an execution of %s is running: waiting for it", running)
            return Pick(running, 0), True
        pick = self._queue.pick(frozenset(self._skipped))
        if pick is not None and self._state.status(pick.mission_id) == COMPLETED_STATE:
            logger.info("skip %s: already completed", pick.mission_id)
            self._skipped.add(pick.mission_id)
            self._queue.remove(pick.mission_id)
            return self._next()
        return pick, False

    def _run_mission(self, pick: Pick, adopted: bool) -> str:
        """Run until the state leaves ``active`` or the runs are used up; the last state."""
        mission_id = pick.mission_id
        attempts = pick.attempts or None
        events = -1
        without_progress = 0
        for run in range(1, MAX_RUNS + 1):
            if not (adopted and run == 1):
                if not self._launch(mission_id, attempts):
                    self._notices.send(f"⚠️ Миссия {mission_id} не запустилась.", mission_id)
                    return ""
                logger.info("started %s (run %s)", mission_id, run)
                if run == 1:
                    self._notices.send(f"▶️ Миссия {mission_id} запущена.", mission_id)
                self._sleep(START_GRACE_SECONDS)
            self._wait_end()
            status = self._state.status(mission_id)
            if status != ACTIVE_STATE:
                return status
            count = self._state.event_count(mission_id)
            without_progress = without_progress + 1 if count == events else 0
            events = count
            if without_progress >= MAX_RUNS_WITHOUT_PROGRESS:
                logger.warning("%s: no progress in %s runs", mission_id, without_progress + 1)
                break
            logger.info("%s was interrupted (%s events): relaunching", mission_id, count)
            self._sleep(EXECUTION_POLL_SECONDS)
        return ACTIVE_STATE

    def _launch(self, mission_id: str, attempts: int | None) -> bool:
        for attempt in range(1, LAUNCH_TRIES + 1):
            if self._launcher.start(mission_id, attempts):
                return True
            logger.warning("launch %s failed (try %s)", mission_id, attempt)
            if attempt < LAUNCH_TRIES:
                self._sleep(LAUNCH_RETRY_SECONDS)
        return False

    def _wait_end(self) -> None:
        errors = 0
        for _ in range(MAX_EXECUTION_POLLS):
            try:
                if self._executions.running_mission() is None:
                    return
                errors = 0
            except READ_ERRORS as exc:
                errors += 1
                logger.warning("executions not read (%s in a row): %s", errors, exc)
                if errors >= MAX_POLL_ERRORS:
                    raise ExecutionStuck(f"n8n не отвечает: {exc}") from exc
            self._sleep(EXECUTION_POLL_SECONDS)
        raise ExecutionStuck("выполнение n8n не закончилось за трое суток")

    def _finish(self, mission_id: str, status: str) -> None:
        logger.info("ended %s: %s", mission_id, status or "not started")
        try:
            if status == COMPLETED_STATE:
                self._failures = 0
                self._notices.send(f"✅ Миссия {mission_id} завершена.", mission_id)
                self._queue.remove(mission_id)
                return
            self._failures += 1
            self._skipped.add(mission_id)
            self._notices.send(
                f"❌ Миссия {mission_id} не завершена (состояние {status or '?'}).", mission_id
            )
            if status == FAILED_STATE:
                self._queue.spend_retry(mission_id)
        except BoardError as exc:
            logger.warning("queue not updated after %s: %s", mission_id, exc)
