from __future__ import annotations

from typing import Any

import pytest

from ahawr_runner.queue_ctl import __main__ as entry
from ahawr_runner.queue_ctl.launcher import WebhookLauncher
from ahawr_runner.queue_ctl.notices import (
    compose_notice,
    send_notice,
    tag_from_log,
    tag_from_row,
)
from ahawr_runner.queue_ctl.runner_api import wait_mission_end
from ahawr_runner.queue_ctl.webhook_client import DispatchError, DispatchOutcome

MISSION_ID = "mission-a"
MAX_POLLS = 3
POLL_SECONDS = 0.5


class FakeApi:
    def __init__(self, ended_at: int | None = None, paused_at: int | None = None) -> None:
        self.ended_at = ended_at
        self.paused_at = paused_at
        self.ended_reads = 0
        self.paused_reads = 0

    def mission_status(self, mission_id: str) -> str:
        return ""

    def mission_ended(self, mission_id: str) -> bool:
        self.ended_reads += 1
        return self.ended_at is not None and self.ended_reads >= self.ended_at

    def queue_paused(self, mission_id: str) -> bool:
        self.paused_reads += 1
        return self.paused_at is not None and self.paused_reads >= self.paused_at


class TestWaitMissionEnd:
    def test_ended(self) -> None:
        sleeps: list[float] = []
        api = FakeApi(ended_at=2)
        outcome = wait_mission_end(api, MISSION_ID, POLL_SECONDS, MAX_POLLS, sleeps.append)
        assert outcome == "ended"
        assert sleeps == [POLL_SECONDS]

    def test_stopped(self) -> None:
        api = FakeApi(paused_at=1)
        outcome = wait_mission_end(api, MISSION_ID, POLL_SECONDS, MAX_POLLS, lambda _: None)
        assert outcome == "stopped"
        assert api.ended_reads == 1

    def test_timeout_reads_max_polls_and_sleeps_between(self) -> None:
        sleeps: list[float] = []
        api = FakeApi()
        outcome = wait_mission_end(api, MISSION_ID, POLL_SECONDS, MAX_POLLS, sleeps.append)
        assert outcome == "timeout"
        assert api.ended_reads == MAX_POLLS
        assert sleeps == [POLL_SECONDS] * (MAX_POLLS - 1)


class TestNotices:
    def test_tag_from_row_with_task(self) -> None:
        assert tag_from_row({"k": "mission-a", "i": 2}) == "📌 mission-a · T003"

    def test_tag_from_row_without_task_index(self) -> None:
        assert tag_from_row({"k": "mission-a"}) == "📌 mission-a"
        assert tag_from_row({"k": "mission-a", "i": "x"}) == "📌 mission-a"

    def test_tag_from_log_takes_last_started_line(self) -> None:
        lines = ["started m1 (run 1)", "noise", "started m2 (run 7)"]
        assert tag_from_log(lines) == "📌 m2"
        assert tag_from_log(["noise"]) == ""

    def test_compose_prepends_tag_line(self) -> None:
        assert compose_notice("done", "📌 m1 · T001") == "📌 m1 · T001\ndone"

    def test_compose_skips_tag_when_mission_named(self) -> None:
        assert compose_notice("m1 done", "📌 m1 · T001") == "m1 done"

    def test_compose_escapes_markdown(self) -> None:
        assert compose_notice("a_b*c`d[e]", "") == "a-bc'd(e)"

    def test_send_notice_passes_composed_text(self) -> None:
        sent: list[str] = []

        def recorder(text: str) -> bool:
            sent.append(text)
            return True

        assert send_notice(recorder, "ok_1", "📌 m1") is True
        assert sent == ["📌 m1\nok-1"]

    def test_send_notice_never_raises(self) -> None:
        def broken(text: str) -> bool:
            raise OSError("down")

        assert send_notice(broken, "x") is False


class RecordingLauncher:
    """A launcher stand-in that records every start and the close of the loop."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.closed = False

    def start(self, mission_id: str) -> bool:
        self.started.append(mission_id)
        return True

    def close(self) -> None:
        self.closed = True


class FakeDispatchClient:
    """A webhook client returning one fixed outcome, without any transport."""

    def __init__(self, outcome: DispatchOutcome) -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, str]] = []

    def dispatch(self, mission_id: str, dispatch_id: str) -> DispatchOutcome:
        self.calls.append((mission_id, dispatch_id))
        return self.outcome


class TestWebhookLauncher:
    def test_accepted_dispatch_needs_no_command(self) -> None:
        client = FakeDispatchClient(DispatchOutcome("accepted", MISSION_ID, 1, "exec-1"))
        fallback = RecordingLauncher()
        launcher = WebhookLauncher(client, fallback)
        assert launcher.start(MISSION_ID) is True
        assert client.calls == [(MISSION_ID, MISSION_ID)]
        assert fallback.started == []

    def test_duplicate_claim_counts_as_started(self) -> None:
        launcher = WebhookLauncher(
            FakeDispatchClient(DispatchOutcome("duplicate", MISSION_ID, 0)), None
        )
        assert launcher.start(MISSION_ID) is True

    def test_rejected_dispatch_falls_back_to_the_command(self) -> None:
        fallback = RecordingLauncher()
        launcher = WebhookLauncher(
            FakeDispatchClient(
                DispatchOutcome("rejected", MISSION_ID, 1, "", "HTTP 404")
            ),
            fallback,
        )
        assert launcher.start(MISSION_ID) is True
        assert fallback.started == [MISSION_ID]

    def test_config_error_without_fallback_does_not_start(self) -> None:
        launcher = WebhookLauncher(
            FakeDispatchClient(
                DispatchOutcome("config_error", MISSION_ID, 0, "", "no base url")
            ),
            None,
        )
        assert launcher.start(MISSION_ID) is False

    def test_dispatch_error_falls_back(self) -> None:
        class BrokenClient:
            def dispatch(self, mission_id: str, dispatch_id: str) -> DispatchOutcome:
                raise DispatchError("dispatch blew up")

        fallback = RecordingLauncher()
        launcher = WebhookLauncher(BrokenClient(), fallback)
        assert launcher.start(MISSION_ID) is True
        assert fallback.started == [MISSION_ID]

    def test_close_closes_the_fallback_only(self) -> None:
        fallback = RecordingLauncher()
        WebhookLauncher(
            FakeDispatchClient(DispatchOutcome("accepted", MISSION_ID, 1)), fallback
        ).close()
        assert fallback.closed is True
        WebhookLauncher(
            FakeDispatchClient(DispatchOutcome("accepted", MISSION_ID, 1)), None
        ).close()


class TestDispatchFlag:
    """The dispatch flag chooses the launcher: webhook ON, the operator command OFF."""

    FEATURES_ON = '{"queue_container": {"enabled": true}}'

    def _env(self, **extra: str) -> dict[str, str]:
        env = {entry.FEATURES_ENV: self.FEATURES_ON}
        env.update(extra)
        return env

    @pytest.fixture(autouse=True)
    def no_io(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.captured: list[Any] = []

        def fake_run_queue(
            selection: Any, launcher: Any, api: Any, notices: Any, **kwargs: Any
        ) -> str:
            self.captured.append(launcher)
            return "stopped"

        monkeypatch.setattr(entry, "run_queue", fake_run_queue)
        monkeypatch.setattr(entry, "BoardSelection", lambda: None)
        monkeypatch.setattr(entry, "HttpRunnerApi", lambda: None)
        monkeypatch.setattr(entry, "LogNotices", lambda: None)

    def test_flag_off_uses_the_command_launcher(self) -> None:
        env = self._env(**{entry.START_COMMAND_ENV: "echo hi"})
        assert entry.main(env) == entry.EXIT_OK
        launcher = self.captured[0]
        assert isinstance(launcher, entry.CommandLauncher)
        assert launcher.command == ["echo", "hi"]

    def test_flag_off_without_command_is_still_a_config_error(self) -> None:
        assert entry.main(self._env()) == entry.EXIT_CONFIG

    def test_flag_on_uses_the_webhook_launcher(self) -> None:
        env = self._env(
            **{
                entry.WEBHOOK_FLAG_ENV: "1",
                entry.START_COMMAND_ENV: "echo hi",
            }
        )
        assert entry.main(env) == entry.EXIT_OK
        launcher = self.captured[0]
        assert isinstance(launcher, WebhookLauncher)
        assert isinstance(launcher._fallback, entry.CommandLauncher)

    def test_flag_on_works_without_the_operator_command(self) -> None:
        env = self._env(**{entry.WEBHOOK_FLAG_ENV: "1"})
        assert entry.main(env) == entry.EXIT_OK
        launcher = self.captured[0]
        assert isinstance(launcher, WebhookLauncher)
        assert launcher._fallback is None

    def test_flag_text_other_than_one_is_off(self) -> None:
        env = self._env(
            **{
                entry.WEBHOOK_FLAG_ENV: "true",
                entry.START_COMMAND_ENV: "echo hi",
            }
        )
        assert entry.main(env) == entry.EXIT_OK
        assert isinstance(self.captured[0], entry.CommandLauncher)


class TestFlagOffEntry:
    @pytest.fixture(autouse=True)
    def forbid_io(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def fail(*args: object, **kwargs: object) -> None:
            raise AssertionError("I/O builder called with the flag OFF")

        builders = ("BoardSelection", "CommandLauncher", "HttpRunnerApi", "LogNotices", "run_queue")
        for name in builders:
            monkeypatch.setattr(entry, name, fail)

    def test_flag_off_by_default(self) -> None:
        assert entry.main({}) == entry.EXIT_OK

    def test_flag_explicitly_off(self) -> None:
        features = '{"queue_container": {"enabled": false}}'
        assert entry.main({entry.FEATURES_ENV: features}) == entry.EXIT_OK

    def test_invalid_features_text_counts_as_off(self) -> None:
        assert entry.main({entry.FEATURES_ENV: "{not json"}) == entry.EXIT_OK
