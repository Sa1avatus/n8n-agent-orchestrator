"""Entry point of the queue controller: python -m ahawr_runner.queue_ctl.

Behind the ``queue_container`` feature flag (OFF by default). With the flag off the module logs one
line and exits 0 without a network or database call. SIGTERM asks the loop to stop at the next
mission boundary; child processes started for a mission end with this process.
"""

from __future__ import annotations

import logging
import os
import shlex
import signal
import subprocess
import sys
import threading
from collections.abc import Mapping
from types import FrameType
from typing import Any

from ..features_config import FEATURE_DEFAULTS, parse_features
from .full_queue import full_queue_enabled, run_full_queue
from .launcher import WebhookLauncher
from .loop import run_queue
from .mission_store import MissionStoreError
from .patching import PatchError
from .runner_api import HttpRunnerApi
from .selection import next_mission, read_board
from .state_store import DispatchClaimStore, state_dir_from_env
from .webhook_client import WebhookDispatchClient

logger = logging.getLogger("ahawr_runner.queue_ctl")

FLAG_NAME = "queue_container"
# the flag text is read from the environment: the board database is not touched with the flag off
FEATURES_ENV = "QUEUE_FEATURES_JSON"
START_COMMAND_ENV = "QUEUE_START_COMMAND"
# shortcut: the dispatch webhook trigger is not in the live workflow yet, so this flag ships
# OFF and the operator command path keeps running; turn it on when the trigger is added
WEBHOOK_FLAG_ENV = "QUEUE_WEBHOOK_DISPATCH"  # "1" turns the webhook dispatch on
# the file the board agent publishes to the Control tab (board_agent/commands.py)
LOG_PATH_ENV = "QUEUE_LOG_PATH"
MAX_MISSIONS = 1000
IDLE_POLL_SECONDS = 30.0
MAX_IDLE_POLLS = 10
CHILD_GRACE_SECONDS = 10.0
EXIT_OK = 0
EXIT_CONFIG = 2


def flag_enabled(features_json: str | None) -> bool:
    """The queue_container flag from the features text; an invalid text counts as OFF."""
    features, errors = parse_features(features_json, None)
    if features is None:
        logger.warning("invalid %s, flag is OFF: %s", FEATURES_ENV, "; ".join(errors))
        return False
    return bool(features.get(FLAG_NAME, FEATURE_DEFAULTS[FLAG_NAME])["enabled"])


class BoardSelection:
    """The next mission of the board queue, read over HTTP on every call."""

    def next_mission_id(self) -> str | None:
        entries, states = read_board()
        retry_flags = {entry["mission_id"] for entry in entries if entry["retry_failed"]}
        picked = next_mission(entries, states, retry_flags)
        return str(picked["mission_id"]) if picked else None


class CommandLauncher:
    """Starts a mission with the operator's command; the children end with this process."""

    def __init__(self, command: list[str]) -> None:
        self.command = command
        self.children: list[subprocess.Popen[bytes]] = []

    def start(self, mission_id: str) -> bool:
        try:
            self.children.append(subprocess.Popen([*self.command, mission_id]))
        except OSError:
            logger.exception("mission %s did not start", mission_id)
            return False
        return True

    def close(self) -> None:
        for child in self.children:
            if child.poll() is None:
                child.terminate()
        for child in self.children:
            try:
                child.wait(timeout=CHILD_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                logger.warning("child %s ignored terminate, killing it", child.pid)
                child.kill()
                child.wait()


class LogNotices:
    # shortcut: notices only reach the log, upgrade when the n8n webhook transport exists
    def send(self, text: str, mission_id: str = "") -> bool:
        logger.info("notice %s: %s", mission_id, text)
        return True


def webhook_dispatch_enabled(environ: Mapping[str, str]) -> bool:
    """The dispatch flag: ON only when the named variable is exactly "1", OFF by default."""
    return (environ.get(WEBHOOK_FLAG_ENV) or "").strip() == "1"


def build_launcher(
    command: list[str],
    env: Mapping[str, str],
    claims: DispatchClaimStore | None = None,
) -> CommandLauncher | WebhookLauncher | None:
    """The launcher chosen by the dispatch flag: webhook on, operator command off.

    With the flag OFF the command launcher runs exactly as before, and a missing command is still
    a config error. With the flag ON the webhook dispatch is the way to start a mission and the
    command, when configured, is only the fallback. The claims store is the one main() already
    built, so the dispatch claim and the execution mapping share one row.
    """
    if not webhook_dispatch_enabled(env):
        if not command:
            logger.error("%s is not set: no way to start a mission", START_COMMAND_ENV)
            return None
        return CommandLauncher(command)
    return WebhookLauncher(
        # the store opens the state volume lazily, so building the launcher writes nothing
        WebhookDispatchClient(claims or DispatchClaimStore(state_dir_from_env(env))),
        CommandLauncher(command) if command else None,
    )


def _run_full(env: Mapping[str, str]) -> int:
    stop = threading.Event()

    def request_stop(signum: int, frame: FrameType | None) -> None:
        logger.info("signal %s: stop at the next mission boundary", signum)
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    log_path = (env.get(LOG_PATH_ENV) or "").strip()
    if log_path:
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
        logging.getLogger("ahawr_runner.queue_ctl").addHandler(handler)
    try:
        reason = run_full_queue(env, stop)
    except (PatchError, MissionStoreError) as exc:
        logger.error("queue not started: %s", exc)
        return EXIT_CONFIG
    logger.info("queue loop stopped: %s", reason)
    return EXIT_OK


def main(environ: dict[str, str] | None = None) -> int:
    env: Any = os.environ if environ is None else environ
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if not flag_enabled(env.get(FEATURES_ENV)):
        logger.info("queue_container flag is OFF: nothing started")
        return EXIT_OK
    if full_queue_enabled(env):
        return _run_full(env)
    command = shlex.split(env.get(START_COMMAND_ENV, ""))
    # the execution mapping (dispatch_id -> n8n execution id, runner run/session ids) is bound only
    # with the dispatch flag ON: with the flag OFF the loop waits exactly as before
    claims = (
        DispatchClaimStore(state_dir_from_env(env)) if webhook_dispatch_enabled(env) else None
    )
    launcher = build_launcher(command, env, claims)
    if launcher is None:
        return EXIT_CONFIG
    stop = threading.Event()

    def request_stop(signum: int, frame: FrameType | None) -> None:
        logger.info("signal %s: stop at the next mission boundary", signum)
        stop.set()

    def wait_or_stop(seconds: float) -> None:
        stop.wait(seconds)

    signal.signal(signal.SIGTERM, request_stop)
    try:
        reason = run_queue(
            BoardSelection(),
            launcher,
            HttpRunnerApi(),
            LogNotices(),
            identities=claims,
            max_missions=MAX_MISSIONS,
            idle_poll_seconds=IDLE_POLL_SECONDS,
            max_idle_polls=MAX_IDLE_POLLS,
            stop_requested=stop.is_set,
            sleep=wait_or_stop,
        )
    finally:
        launcher.close()
    logger.info("queue loop stopped: %s", reason)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
