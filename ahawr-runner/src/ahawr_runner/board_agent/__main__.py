"""Entry point of the board agent: python -m ahawr_runner.board_agent.

Behind the ``queue_container`` feature flag (OFF by default). With the flag off the module logs one
line and exits 0 without a database or network call. With it on, the loop polls board.commands,
claims one command per poll, publishes the heartbeat, and stops on SIGTERM or after MAX_POLLS.
"""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time
from types import FrameType
from typing import Any

from ..queue_ctl.__main__ import FEATURES_ENV, flag_enabled
from .commands import (
    MAX_COMMANDS_PER_TICK,
    PAUSE_DEADLINE_SECONDS,
    POLL_SECONDS,
    QUEUE,
    AgentError,
    BoardClient,
    LoopState,
    PgdbDb,
    queue_wanted,
    run_tick,
)

logger = logging.getLogger("ahawr_runner.board_agent")

# 8640 polls of POLL_SECONDS (10 s) are one day; then the supervisor restarts the process
MAX_POLLS = 8640
EXIT_OK = 0
EXIT_ERROR = 1
MAX_CONSECUTIVE_POLL_ERRORS = 5
MAX_BOUNDARY_WAIT_POLLS = int(PAUSE_DEADLINE_SECONDS // POLL_SECONDS)


def run_loop(
    client: BoardClient,
    stop: threading.Event,
    max_polls: int = MAX_POLLS,
    poll_seconds: float = POLL_SECONDS,
    max_boundary_wait_polls: int = MAX_BOUNDARY_WAIT_POLLS,
) -> int:
    """Poll until stop is set or max_polls is reached; one command at a time per poll.

    At max_polls a running queue_ctl is asked to stop at the mission boundary, and polling goes on
    (at most max_boundary_wait_polls) so that a mission in progress is not killed.
    """
    state = LoopState()
    errors = 0
    polls = 0
    boundary_polls = 0
    while not stop.is_set():
        if polls >= max_polls:
            if boundary_polls >= max_boundary_wait_polls or not QUEUE.alive():
                break
            boundary_polls += 1
        polls += 1
        try:
            run_tick(client, state, time.monotonic(), max_commands=MAX_COMMANDS_PER_TICK)
            if polls > max_polls and QUEUE.stop_at_boundary():
                break
        except Exception:
            errors += 1
            logger.exception("poll failed (%d in a row)", errors)
            if errors >= MAX_CONSECUTIVE_POLL_ERRORS:
                return EXIT_ERROR
        else:
            errors = 0
        stop.wait(poll_seconds)
    return EXIT_OK


def main(environ: dict[str, str] | None = None) -> int:
    env: Any = os.environ if environ is None else environ
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if not flag_enabled(env.get(FEATURES_ENV)):
        logger.info("queue_container flag is OFF: nothing started")
        return EXIT_OK
    stop = threading.Event()

    def request_stop(signum: int, frame: FrameType | None) -> None:
        logger.info("signal %s: stopping after the current poll", signum)
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    try:
        if queue_wanted():
            logger.info("the queue ran before the restart: starting it again")
            QUEUE.start()
        return run_loop(BoardClient(PgdbDb()), stop)
    finally:
        try:
            QUEUE.stop()
        except AgentError as exc:
            logger.error("queue_ctl not stopped on exit: %s", exc)


if __name__ == "__main__":
    sys.exit(main())
