from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from ahawr_runner.queue_ctl import loop
from ahawr_runner.queue_ctl.loop import run_queue
from ahawr_runner.queue_ctl.notices import TAG_PREFIX, compose_notice, send_notice
from ahawr_runner.queue_ctl.runner_api import (
    DispatchIdentityStore,
    wait_mission_end,
    wait_mission_identity,
)
from ahawr_runner.queue_ctl.selection import COMPLETED_STATE
from ahawr_runner.queue_ctl.state_store import DispatchClaimStore, ExecutionIdentity
from ahawr_runner.queue_ctl.webhook_client import DispatchRecord

POLL_SECONDS = 0
WAIT_MAX_POLLS = 3
IDLE_POLLS = 3
RUNNING_STATE = "running"


RUN_ID = "run_9f2c1d3e4f5a"
SESSION_ID = "sess-77"


class FakeRunnerApi:
    """Scripted statuses per mission; each mission_ended read consumes one status."""

    def __init__(
        self,
        scripts: dict[str, list[str]],
        paused: set[str] | None = None,
        run_ids: dict[str, tuple[str, str]] | None = None,
    ) -> None:
        self.scripts = {key: list(value) for key, value in scripts.items()}
        self.paused = paused or set()
        self.run_ids = run_ids or {}
        self.last: dict[str, str] = {}
        self.on_read: Callable[[str], None] | None = None

    def _advance(self, mission_id: str) -> str:
        script = self.scripts[mission_id]
        self.last[mission_id] = script.pop(0) if len(script) > 1 else script[0]
        return self.last[mission_id]

    def mission_status(self, mission_id: str) -> str:
        return self.last.get(mission_id, "")

    def mission_ended(self, mission_id: str) -> bool:
        if self.on_read:
            self.on_read(mission_id)
        return self._advance(mission_id) == COMPLETED_STATE

    def queue_paused(self, mission_id: str) -> bool:
        return mission_id in self.paused

    def mission_run_identity(self, mission_id: str) -> tuple[str, str]:
        return self.run_ids.get(mission_id, ("", ""))

    def run_status(self, run_id: str) -> str:
        """No run record is scripted here: an empty status falls the wait back to the live state."""
        return ""


class FakeLauncher:
    """Stands in for the n8n client: records start calls."""

    def __init__(self, result: bool = True) -> None:
        self.result = result
        self.started: list[str] = []

    def start(self, mission_id: str) -> bool:
        self.started.append(mission_id)
        return self.result


class FakeSelection:
    def __init__(self, mission_ids: list[str]) -> None:
        self.pending = list(mission_ids)

    def next_mission_id(self) -> str | None:
        return self.pending.pop(0) if self.pending else None


class RecordingNotices:
    """Notices adapter over the real compose/send path with a recording sender."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def _sender(self, text: str) -> bool:
        self.sent.append(text)
        return True

    def send(self, text: str, mission_id: str = "") -> bool:
        tag = TAG_PREFIX + mission_id if mission_id else ""
        return send_notice(self._sender, text, tag)


@pytest.fixture(autouse=True)
def fast_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wait of the loop is bounded, without a claim store: no state volume is touched."""

    def bounded_wait(
        api: FakeRunnerApi,
        mission_id: str,
        dispatch_id: str,
        identities: object | None,
    ) -> tuple[str, object | None]:
        return (
            wait_mission_end(
                api,
                mission_id,
                poll_seconds=POLL_SECONDS,
                max_polls=WAIT_MAX_POLLS,
                sleep=lambda _: None,
            ),
            None,
        )

    monkeypatch.setattr(loop, "wait_mission_identity", bounded_wait)


def _run(
    selection: FakeSelection,
    launcher: FakeLauncher,
    api: FakeRunnerApi,
    notices: RecordingNotices,
    stop_requested: Callable[[], bool] = lambda: False,
) -> str:
    return run_queue(
        selection,
        launcher,
        api,
        notices,
        max_missions=10,
        idle_poll_seconds=POLL_SECONDS,
        max_idle_polls=IDLE_POLLS,
        stop_requested=stop_requested,
        sleep=lambda _: None,
    )


def _expected(text: str, mission_id: str = "") -> str:
    return compose_notice(text, TAG_PREFIX + mission_id if mission_id else "")


def test_two_missions_run_in_order_then_queue_is_empty() -> None:
    api = FakeRunnerApi(
        {"M1": [RUNNING_STATE, COMPLETED_STATE], "M2": [COMPLETED_STATE]},
    )
    launcher = FakeLauncher()
    notices = RecordingNotices()

    reason = _run(FakeSelection(["M1", "M2"]), launcher, api, notices)

    assert reason == loop.MAX_IDLE_POLLS
    assert launcher.started == ["M1", "M2"]
    assert notices.sent == [
        _expected("✅ Миссия M1 завершена.", "M1"),
        _expected("✅ Миссия M2 завершена.", "M2"),
        _expected("🏁 Очередь миссий закончилась: все миссии пройдены или пропущены."),
    ]


def test_idle_bound_is_reached_without_starting_anything() -> None:
    launcher = FakeLauncher()
    notices = RecordingNotices()
    sleeps: list[float] = []

    reason = run_queue(
        FakeSelection([]),
        launcher,
        FakeRunnerApi({}),
        notices,
        max_missions=10,
        idle_poll_seconds=POLL_SECONDS,
        max_idle_polls=IDLE_POLLS,
        stop_requested=lambda: False,
        sleep=sleeps.append,
    )

    assert reason == loop.MAX_IDLE_POLLS
    assert launcher.started == []
    assert len(sleeps) == IDLE_POLLS - 1
    assert notices.sent == [
        _expected("🏁 Очередь миссий закончилась: все миссии пройдены или пропущены.")
    ]


def test_stop_requested_during_mission_takes_effect_after_its_end() -> None:
    api = FakeRunnerApi({"M1": [RUNNING_STATE, RUNNING_STATE, COMPLETED_STATE]})
    launcher = FakeLauncher()
    notices = RecordingNotices()
    stop = {"flag": False}
    api.on_read = lambda _mission_id: stop.update(flag=True)

    reason = _run(
        FakeSelection(["M1", "M2"]), launcher, api, notices, stop_requested=lambda: stop["flag"]
    )

    assert reason == loop.STOP_REQUESTED
    assert launcher.started == ["M1"]
    assert api.last["M1"] == COMPLETED_STATE
    assert notices.sent == [_expected("✅ Миссия M1 завершена.", "M1")]


def test_wait_timeout_sends_the_timeout_notice() -> None:
    api = FakeRunnerApi({"M1": [RUNNING_STATE]})
    launcher = FakeLauncher()
    notices = RecordingNotices()

    reason = _run(FakeSelection(["M1", "M2"]), launcher, api, notices)

    assert reason == loop.WAIT_TIMEOUT
    assert launcher.started == ["M1"]
    assert notices.sent == [_expected("⚠️ Миссия M1 не завершилась: ожидание истекло.", "M1")]


def test_start_failure_stops_the_loop_with_the_launch_notice() -> None:
    """The launcher did not start the mission: notice at the mission, no wait, the loop stops."""
    launcher = FakeLauncher(result=False)
    api = FakeRunnerApi({})
    notices = RecordingNotices()

    reason = _run(FakeSelection(["M1", "M2"]), launcher, api, notices)

    assert reason == loop.LAUNCH_FAILED
    assert launcher.started == ["M1"]
    assert notices.sent == [_expected("⚠️ Миссия M1 не запустилась.", "M1")]


def test_a_claimed_dispatch_keeps_the_mission_and_run_ids_apart(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The loop passes the claim store to the wait path, which binds the runner run ids apart."""
    store = DispatchClaimStore(tmp_path / "state")
    store.claim_or_reuse(DispatchRecord("M1", "M1", "exec-9", "2026-12-06T09:00:00+00:00"))
    api = FakeRunnerApi({"M1": [COMPLETED_STATE]}, run_ids={"M1": (RUN_ID, SESSION_ID)})
    launcher = FakeLauncher()
    notices = RecordingNotices()

    def bounded_identity(
        api: FakeRunnerApi,
        mission_id: str,
        dispatch_id: str,
        identities: DispatchIdentityStore | None,
    ) -> tuple[str, ExecutionIdentity | None]:
        return wait_mission_identity(
            api,
            mission_id,
            dispatch_id,
            identities,
            poll_seconds=POLL_SECONDS,
            max_polls=WAIT_MAX_POLLS,
            sleep=lambda _: None,
        )

    monkeypatch.setattr(loop, "wait_mission_identity", bounded_identity)

    reason = run_queue(
        FakeSelection(["M1"]),
        launcher,
        api,
        notices,
        store,
        max_missions=10,
        idle_poll_seconds=POLL_SECONDS,
        max_idle_polls=IDLE_POLLS,
        stop_requested=lambda: False,
        sleep=lambda _: None,
    )

    assert reason == loop.MAX_IDLE_POLLS
    identity = store.identity_by_dispatch("M1")
    assert identity is not None
    assert identity.execution_id == "exec-9"
    assert identity.mission_id == "M1"
    assert (identity.run_id, identity.session_id) == (RUN_ID, SESSION_ID)
