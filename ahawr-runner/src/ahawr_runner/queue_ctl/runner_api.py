"""Runner API client of the queue control: mission status, run state, end detection, paused flag.

The wait path also returns the execution mapping of a dispatch: the n8n execution id claimed for
the dispatch_id and the runner run/session ids of the mission, kept in separate fields so the two
kinds are never conflated (state_store.py). The end of a dispatch is read from the runner's own
run record through the run id of that mapping, not from the n8n execution id.
"""

from __future__ import annotations

import logging
import time
import urllib.request
from collections.abc import Callable
from typing import Any, Literal, Protocol

from .. import settings_defaults
from .selection import COMPLETED_STATE, DASHBOARD, FAILED_STATE, BoardError, Opener, _fetch
from .state_store import ExecutionIdentity, IdentityConflictError

logger = logging.getLogger("ahawr_runner.queue_ctl.runner_api")

LIVE_STATE_PATH = "/api/board/live-states/{mission_id}"
# served by the dashboard only when DASHBOARD_OPS_TAB is on; a 404 raises BoardError
FLAGS_PATH = "/api/board/ops/livestate/{mission_id}/flags"
# the live-state fields holding the runner's own ids (selection.py:83, board_api._RUN_MARK_FIELDS)
WORKER_RUN_FIELD = "worker_run_id"
WORKER_SESSION_FIELD = "worker_session_id"
# the runner's own run record, keyed by the run id of the dispatch mapping (api.py:710)
RUN_STATE_PATH = "/v1/runs/{run_id}"
DEFAULT_POLL_SECONDS = 30.0
DEFAULT_MAX_POLLS = 120
ENDED_STATES = frozenset({COMPLETED_STATE, FAILED_STATE})
# a run record is not active when it carries completed/failed (runs.py:1463), interrupted
# (runs.py:1082), skipped (runs.py:1372) or cancelled as superseded (store.py:242);
# queued or running (runs.py:1267) means the dispatch is still in flight
RUN_ENDED_STATES = frozenset({"completed", "failed", "interrupted", "skipped", "cancelled"})

Outcome = Literal["ended", "stopped", "timeout"]


class RunnerApi(Protocol):
    def mission_status(self, mission_id: str) -> str:
        """The live-state status of the mission ('' when it has no live state)."""
        ...

    def mission_ended(self, mission_id: str) -> bool:
        """True when the mission status is final."""
        ...

    def queue_paused(self, mission_id: str) -> bool:
        """True when the operator paused (stopped) the mission."""
        ...

    def mission_run_identity(self, mission_id: str) -> tuple[str, str]:
        """(runner run id, runner session id) of the mission; ('', '') when it has none."""
        ...

    def run_status(self, run_id: str) -> str:
        """The status of one runner run record ('' when the record was not read)."""
        ...


class DispatchIdentityStore(Protocol):
    """The claim store the wait path reads and binds the mapping on (state_store.py)."""

    def identity_by_dispatch(self, dispatch_id: str) -> ExecutionIdentity | None: ...

    def bind_run_identity(
        self, dispatch_id: str, run_id: str, session_id: str
    ) -> ExecutionIdentity | None: ...


class HttpRunnerApi:
    """RunnerApi over HTTP; the base URL comes from the settings defaults."""

    def __init__(
        self,
        base_url: str | None = None,
        opener: Opener = urllib.request.urlopen,
        board_url: str | None = None,
    ) -> None:
        self.base_url = (base_url or settings_defaults.runner_url()).rstrip("/")
        self.board_url = (board_url or DASHBOARD).rstrip("/")
        self.opener = opener

    # shortcut: mission_id is used as the live-state state_key (as selection.py), map through
    # mission rows when a state_namespace differs
    def _live_state(self, mission_id: str) -> dict[str, Any]:
        url = self.base_url + LIVE_STATE_PATH.format(mission_id=mission_id)
        payload = _fetch(self.opener, url)
        live = payload.get("live_state") if isinstance(payload, dict) else None
        if not isinstance(live, dict):
            raise BoardError(f"{url}: no valid 'live_state' object")
        return live

    def mission_status(self, mission_id: str) -> str:
        return str(self._live_state(mission_id).get("status") or "")

    def mission_ended(self, mission_id: str) -> bool:
        return self.mission_status(mission_id) in ENDED_STATES

    def queue_paused(self, mission_id: str) -> bool:
        url = self.board_url + FLAGS_PATH.format(mission_id=mission_id)
        payload = _fetch(self.opener, url)
        flags = payload.get("flags") if isinstance(payload, dict) else None
        if not isinstance(flags, dict):
            raise BoardError(f"{url}: no valid 'flags' object")
        return bool(flags.get("paused"))

    def mission_run_identity(self, mission_id: str) -> tuple[str, str]:
        """The runner run and session ids in the live state of the mission, ('', '') when absent."""
        live = self._live_state(mission_id)
        return (
            str(live.get(WORKER_RUN_FIELD) or ""),
            str(live.get(WORKER_SESSION_FIELD) or ""),
        )

    def run_status(self, run_id: str) -> str:
        """The status of one runner run record; '' when it cannot be read or has no run id."""
        if not run_id:
            return ""
        url = self.base_url + RUN_STATE_PATH.format(run_id=run_id)
        try:
            payload = _fetch(self.opener, url)
        except BoardError as exc:
            # a hidden run record is not a finished run: an interrupted run answers 404
            # (runs.py:1285), so the wait falls back to the live state
            logger.warning("run %s state not read: %s", run_id, exc)
            return ""
        return str(payload.get("status") or "") if isinstance(payload, dict) else ""


def _dispatch_is_ended(api: RunnerApi, mission_id: str, run_id: str) -> bool:
    """True when the dispatch is over: the runner run state when a run id is bound, else live state.

    The n8n execution id is never read here. Without a run id (no claim yet, the dispatch flag OFF,
    or a run record the runner does not expose) the live-state status decides, as before the
    mapping existed.
    """
    if not run_id:
        return api.mission_ended(mission_id)
    status = api.run_status(run_id)
    if not status:
        return api.mission_ended(mission_id)
    return status in RUN_ENDED_STATES


def _wait_for_end(
    api: RunnerApi,
    mission_id: str,
    run_id: str,
    poll_seconds: float,
    max_polls: int,
    sleep: Callable[[float], None],
) -> Outcome:
    """Poll one dispatch until it ended, was paused (stopped) or max_polls reads passed."""
    for poll in range(max_polls):
        if _dispatch_is_ended(api, mission_id, run_id):
            return "ended"
        if api.queue_paused(mission_id):
            return "stopped"
        if poll < max_polls - 1:
            sleep(poll_seconds)
    return "timeout"


def wait_mission_end(
    api: RunnerApi,
    mission_id: str,
    poll_seconds: float = DEFAULT_POLL_SECONDS,
    max_polls: int = DEFAULT_MAX_POLLS,
    sleep: Callable[[float], None] = time.sleep,
) -> Outcome:
    """Poll the live state of the mission: the wait used when no dispatch mapping exists."""
    return _wait_for_end(api, mission_id, "", poll_seconds, max_polls, sleep)


def _attached_run_identity(
    api: RunnerApi,
    mission_id: str,
    dispatch_id: str,
    identities: DispatchIdentityStore,
) -> ExecutionIdentity | None:
    """The mapping of the dispatch, re-attached from the claim of an already started dispatch.

    A run id bound on the claim (the dispatch was started by an earlier process of the queue, and
    the container restarted) is used as it stands, so the wait attaches to the run already in
    flight instead of starting a new one. A claim without a run id gets it from the live state and
    binds it, so the mapping of a running dispatch is written before its end is polled.
    """
    # identity_by_dispatch raises IdentityConflictError when the stored ids are conflated
    claimed = identities.identity_by_dispatch(dispatch_id)
    if claimed is not None and claimed.run_id:
        return claimed
    try:
        run_id, session_id = api.mission_run_identity(mission_id)
    except BoardError as exc:
        logger.warning(
            "dispatch %s: the run ids of mission %s were not read: %s",
            dispatch_id,
            mission_id,
            exc,
        )
        return claimed
    try:
        return identities.bind_run_identity(dispatch_id, run_id, session_id)
    except IdentityConflictError as exc:
        logger.warning("dispatch %s: %s", dispatch_id, exc)
        return identities.identity_by_dispatch(dispatch_id)


def wait_mission_identity(
    api: RunnerApi,
    mission_id: str,
    dispatch_id: str,
    identities: DispatchIdentityStore | None,
    *,
    poll_seconds: float = DEFAULT_POLL_SECONDS,
    max_polls: int = DEFAULT_MAX_POLLS,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[Outcome, ExecutionIdentity | None]:
    """Wait for the dispatch end and return the execution mapping of the dispatch that started it.

    With identities None the wait is exactly wait_mission_end and no state volume is read, so the
    queue behaves as before the mapping existed.
    """
    if identities is None:
        return wait_mission_end(api, mission_id, poll_seconds, max_polls, sleep), None
    mapping = _attached_run_identity(api, mission_id, dispatch_id, identities)
    run_id = mapping.run_id if mapping is not None else ""
    outcome = _wait_for_end(api, mission_id, run_id, poll_seconds, max_polls, sleep)
    return outcome, mapping
