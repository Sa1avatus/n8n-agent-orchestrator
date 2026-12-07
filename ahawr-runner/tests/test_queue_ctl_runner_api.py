from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner.queue_ctl.runner_api import (
    HttpRunnerApi,
    wait_mission_end,
    wait_mission_identity,
)
from ahawr_runner.queue_ctl.state_store import (
    DispatchClaimStore,
    ExecutionIdentity,
    IdentityConflictError,
)
from ahawr_runner.queue_ctl.webhook_client import DispatchRecord

BASE_URL = "http://runner.test"
BOARD_URL = "http://board.test"
POLL_SECONDS = 0.5
CLAIMED_AT = "2026-12-06T09:00:00+00:00"
RUN_ID = "run_9f2c1d3e4f5a"
SESSION_ID = "sess-77"


class FakeApi:
    def __init__(
        self,
        ends_on: int = 0,
        paused: bool = False,
        run_identity: tuple[str, str] = (RUN_ID, SESSION_ID),
        run_status: str = "",
    ) -> None:
        self.ends_on = ends_on
        self.paused = paused
        self.run_identity = run_identity
        self.run_status_value = run_status
        self.polls = 0
        self.run_reads = 0

    def mission_status(self, mission_id: str) -> str:
        return ""

    def mission_ended(self, mission_id: str) -> bool:
        self.polls += 1
        return self.ends_on > 0 and self.polls >= self.ends_on

    def queue_paused(self, mission_id: str) -> bool:
        return self.paused

    def mission_run_identity(self, mission_id: str) -> tuple[str, str]:
        return self.run_identity

    def run_status(self, run_id: str) -> str:
        self.run_reads += 1
        return self.run_status_value if run_id else ""


class FakeResponse:
    def __init__(self, body: dict[str, Any]) -> None:
        self.raw = json.dumps(body).encode("utf-8")

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self.raw


def opener_for(expected_url: str, body: dict[str, Any]) -> Any:
    def opener(url: str, timeout: float) -> FakeResponse:
        assert url == expected_url, url
        return FakeResponse(body)

    return opener


def test_wait_times_out_at_the_bound() -> None:
    sleeps: list[float] = []
    outcome = wait_mission_end(FakeApi(), "m", POLL_SECONDS, 3, sleep=sleeps.append)
    assert outcome == "timeout"
    assert sleeps == [POLL_SECONDS, POLL_SECONDS]


def test_wait_ends_on_the_second_poll() -> None:
    api = FakeApi(ends_on=2)
    assert wait_mission_end(api, "m", POLL_SECONDS, 5, sleep=lambda _: None) == "ended"
    assert api.polls == 2


def test_wait_stops_when_paused() -> None:
    outcome = wait_mission_end(FakeApi(paused=True), "m", POLL_SECONDS, 5, sleep=lambda _: None)
    assert outcome == "stopped"


def test_http_api_reads_paused_flag_and_ended_status() -> None:
    flags = {"flags": {"paused": True}, "version": "x"}
    flags_url = f"{BOARD_URL}/api/board/ops/livestate/m/flags"
    paused_api = HttpRunnerApi(BASE_URL, opener_for(flags_url, flags), board_url=BOARD_URL)
    assert paused_api.queue_paused("m")
    state = {"live_state": {"status": "completed"}}
    state_url = f"{BASE_URL}/api/board/live-states/m"
    assert HttpRunnerApi(BASE_URL, opener_for(state_url, state)).mission_ended("m")


def test_http_api_reads_the_worker_run_and_session_ids() -> None:
    ran_url = f"{BASE_URL}/api/board/live-states/ran-mission"
    ran_state = {
        "live_state": {
            "status": "running",
            "worker_run_id": RUN_ID,
            "worker_session_id": SESSION_ID,
        }
    }
    api = HttpRunnerApi(BASE_URL, opener_for(ran_url, ran_state))
    assert api.mission_run_identity("ran-mission") == (RUN_ID, SESSION_ID)

    never_url = f"{BASE_URL}/api/board/live-states/never-ran"
    never_api = HttpRunnerApi(BASE_URL, opener_for(never_url, {"live_state": {"status": "queued"}}))
    assert never_api.mission_run_identity("never-ran") == ("", "")


def test_the_wait_path_returns_the_dispatch_mapping(tmp_path: Path) -> None:
    """The wait path returns the n8n execution id and the runner run/session ids of the dispatch."""
    store = DispatchClaimStore(tmp_path / "state")
    store.claim_or_reuse(DispatchRecord("disp-1", "m", "exec-9", CLAIMED_AT))
    outcome, mapping = wait_mission_identity(
        FakeApi(ends_on=1), "m", "disp-1", store, poll_seconds=0, max_polls=3, sleep=lambda _: None
    )
    assert outcome == "ended"
    assert mapping is not None
    assert mapping.dispatch_id == "disp-1"
    assert mapping.mission_id == "m"
    assert mapping.execution_id == "exec-9"
    assert mapping.run_id == RUN_ID
    assert mapping.session_id == SESSION_ID


def test_the_wait_path_without_a_store_returns_only_the_outcome() -> None:
    """No claim store: the wait is the plain poll, the mapping is None, nothing is written."""
    outcome, mapping = wait_mission_identity(
        FakeApi(), "m", "m", None, poll_seconds=0, max_polls=1, sleep=lambda _: None
    )
    assert outcome == "timeout"
    assert mapping is None


def test_a_conflated_run_id_is_not_stored_in_the_claim_row(tmp_path: Path) -> None:
    """An id that equals the execution_id is refused: the mapping keeps the validated row."""
    store = DispatchClaimStore(tmp_path / "state")
    store.claim_or_reuse(DispatchRecord("disp-2", "m", "exec-9", CLAIMED_AT))
    api = FakeApi(ends_on=1, run_identity=("exec-9", SESSION_ID))
    outcome, mapping = wait_mission_identity(
        api, "m", "disp-2", store, poll_seconds=0, max_polls=3, sleep=lambda _: None
    )
    assert outcome == "ended"
    assert mapping is not None
    assert mapping.execution_id == "exec-9"
    assert mapping.run_id == ""
    assert mapping.session_id == ""


def test_http_api_reads_the_runner_run_state_of_a_bound_run() -> None:
    """run_status asks the runner's own run record, keyed by the run id."""
    run_url = f"{BASE_URL}/v1/runs/{RUN_ID}"
    api = HttpRunnerApi(BASE_URL, opener_for(run_url, {"run_id": RUN_ID, "status": "running"}))
    assert api.run_status(RUN_ID) == "running"
    assert api.run_status("") == ""


def test_http_api_run_status_of_a_hidden_run_record_is_empty() -> None:
    """An unreadable run record yields '' so the wait falls back to the live state."""

    class Unreachable:
        def __call__(self, url: str, timeout: float) -> FakeResponse:
            raise OSError("404: the run record is not exposed")

    api = HttpRunnerApi(BASE_URL, Unreachable())
    assert api.run_status(RUN_ID) == ""


def test_a_bound_run_id_ends_from_the_runner_run_state(tmp_path: Path) -> None:
    """The end of a dispatch comes from its run record; the live state status is not read for it."""
    store = DispatchClaimStore(tmp_path / "state")
    store.claim_or_reuse(DispatchRecord("disp-1", "m", "exec-9", CLAIMED_AT))
    store.bind_run_identity("disp-1", RUN_ID, SESSION_ID)
    api = FakeApi(ends_on=1, run_status="completed")
    outcome, mapping = wait_mission_identity(
        api, "m", "disp-1", store, poll_seconds=0, max_polls=3, sleep=lambda _: None
    )
    assert outcome == "ended"
    assert api.run_reads == 1
    assert api.polls == 0
    assert mapping is not None
    assert mapping.run_id == RUN_ID
    assert mapping.execution_id == "exec-9"


def test_a_running_run_is_not_ended_by_the_live_state(tmp_path: Path) -> None:
    """The live state may already look final while the run is still in flight: the run decides."""
    store = DispatchClaimStore(tmp_path / "state")
    store.claim_or_reuse(DispatchRecord("disp-1", "m", "exec-9", CLAIMED_AT))
    store.bind_run_identity("disp-1", RUN_ID, SESSION_ID)
    api = FakeApi(ends_on=1, run_status="running")
    outcome, _ = wait_mission_identity(
        api, "m", "disp-1", store, poll_seconds=0, max_polls=2, sleep=lambda _: None
    )
    assert outcome == "timeout"
    assert api.polls == 0
    assert api.run_reads == 2


def test_a_restart_reattaches_to_the_run_claimed_before_the_restart(tmp_path: Path) -> None:
    """A claim that carries a run id is used as it stands: the dispatch is not re-started."""
    store = DispatchClaimStore(tmp_path / "state")
    store.claim_or_reuse(DispatchRecord("disp-1", "m", "exec-9", CLAIMED_AT))
    store.bind_run_identity("disp-1", RUN_ID, SESSION_ID)
    api = FakeApi(ends_on=0, run_identity=("", ""), run_status="completed")
    outcome, mapping = wait_mission_identity(
        api, "m", "disp-1", store, poll_seconds=0, max_polls=1, sleep=lambda _: None
    )
    assert outcome == "ended"
    assert api.polls == 0
    assert mapping == ExecutionIdentity("disp-1", "m", "exec-9", RUN_ID, SESSION_ID)


def test_the_run_id_of_a_live_state_is_bound_before_the_first_poll(tmp_path: Path) -> None:
    """A fresh dispatch binds its run id, then the polls read the run state of that run."""
    store = DispatchClaimStore(tmp_path / "state")
    store.claim_or_reuse(DispatchRecord("disp-1", "m", "exec-9", CLAIMED_AT))
    api = FakeApi(ends_on=99, run_status="failed")
    outcome, mapping = wait_mission_identity(
        api, "m", "disp-1", store, poll_seconds=0, max_polls=2, sleep=lambda _: None
    )
    assert outcome == "ended"
    assert api.polls == 0
    assert api.run_reads == 1
    assert mapping is not None and mapping.run_id == RUN_ID


def test_a_paused_dispatch_stops_the_wait_even_with_a_bound_run(tmp_path: Path) -> None:
    """Pause semantics: a stopped mission returns 'stopped' with the run id bound, as before."""
    store = DispatchClaimStore(tmp_path / "state")
    store.claim_or_reuse(DispatchRecord("disp-1", "m", "exec-9", CLAIMED_AT))
    store.bind_run_identity("disp-1", RUN_ID, SESSION_ID)
    api = FakeApi(paused=True, run_status="running")
    outcome, mapping = wait_mission_identity(
        api, "m", "disp-1", store, poll_seconds=0, max_polls=5, sleep=lambda _: None
    )
    assert outcome == "stopped"
    assert api.polls == 0
    assert mapping is not None and mapping.run_id == RUN_ID


def test_a_claim_with_a_run_id_in_the_execution_column_raises_on_lookup(tmp_path: Path) -> None:
    """An execution column holding a "run_" id is a conflation: the wait path raises on lookup."""
    store = DispatchClaimStore(tmp_path / "state")
    store.claim_or_reuse(DispatchRecord("disp-3", "m", RUN_ID, CLAIMED_AT))
    with pytest.raises(IdentityConflictError, match="execution_id"):
        wait_mission_identity(
            FakeApi(ends_on=1),
            "m",
            "disp-3",
            store,
            poll_seconds=0,
            max_polls=3,
            sleep=lambda _: None,
        )
