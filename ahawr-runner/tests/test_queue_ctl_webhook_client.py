"""Webhook dispatch client with a fake transport: no network, the token never reaches a message.

The claim store of the real path is exercised through DispatchClaimStore on a tmp state directory.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from ahawr_runner.queue_ctl.state_store import DispatchClaimStore
from ahawr_runner.queue_ctl.webhook_client import (
    DispatchOutcome,
    DispatchRecord,
    DispatchStateProbe,
    DispatchValidationError,
    WebhookDispatchClient,
)

MISSION_ID = "ahawr-queue-mission"
DISPATCH_ID = "disp-0001"
BASE_URL = "http://n8n.invalid:5678"
WEBHOOK_PATH = "queue-dispatch-ahawr"
TOKEN = "token-secret-0123456789"
TOKEN_HEADER = "X-AHAWR-Dispatch-Token"
ENVIRON = {
    "N8N_BASE_URL": BASE_URL,
    "QUEUE_DISPATCH_WEBHOOK_PATH": WEBHOOK_PATH,
    "QUEUE_DISPATCH_WEBHOOK_TOKEN": TOKEN,
}
URL = f"{BASE_URL}/webhook/{WEBHOOK_PATH}"
MAX_ATTEMPTS = 3
RETRY_SECONDS = 0.0


class FakeTransport:
    """One reply per call; the last reply repeats when more calls are made than replies."""

    def __init__(self, replies: list[httpx.Response | Exception]) -> None:
        self.replies = replies
        self.calls: list[tuple[str, str, dict[str, str], dict[str, Any] | None, float]] = []

    def __call__(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any] | None,
        timeout_seconds: float,
    ) -> httpx.Response:
        self.calls.append((method, url, headers, body, timeout_seconds))
        reply = self.replies[min(len(self.calls) - 1, len(self.replies) - 1)]
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeProbe:
    """A probe whose claim answer is scripted: a list of bools, the last one repeating."""

    def __init__(self, answers: list[bool]) -> None:
        self.answers = answers
        self.checks = 0
        self.claims: list[str] = []
        self._records: dict[str, DispatchRecord] = {}

    def record(self, dispatch_id: str) -> DispatchRecord | None:
        self.checks += 1
        mine = self._records.get(dispatch_id)
        if mine is not None:
            return mine
        claimed = self.answers[min(self.checks - 1, len(self.answers) - 1)]
        if not claimed:
            return None
        return DispatchRecord(dispatch_id, MISSION_ID, "exec-claimed-elsewhere", "")

    def claim_or_reuse(self, record: DispatchRecord) -> tuple[bool, DispatchRecord]:
        existing = self._records.get(record.dispatch_id)
        if existing is not None:
            return False, existing
        self._records[record.dispatch_id] = record
        self.claims.append(record.execution_id)
        return True, record


def make_client(
    transport: FakeTransport, probe: DispatchStateProbe
) -> WebhookDispatchClient:
    return WebhookDispatchClient(
        probe,
        transport,
        max_attempts=MAX_ATTEMPTS,
        retry_seconds=RETRY_SECONDS,
        sleep=lambda seconds: None,
        environ=ENVIRON,
    )


class TestDispatchAccepted:
    def test_accepted_writes_the_claim_and_returns_the_execution_id(self, tmp_path: Path) -> None:
        transport = FakeTransport([httpx.Response(200, json={"executionId": "exec-7"})])
        store = DispatchClaimStore(tmp_path / "state")
        outcome = make_client(transport, store).dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "accepted"
        assert outcome.execution_id == "exec-7"
        assert outcome.attempts == 1
        method, url, headers, body, timeout_seconds = transport.calls[0]
        assert method == "POST"
        assert url == URL
        assert body == {"mission_id": MISSION_ID, "dispatch_id": DISPATCH_ID}
        assert timeout_seconds == 30.0
        claimed = store.record(DISPATCH_ID)
        assert claimed is not None
        assert claimed.execution_id == "exec-7"
        assert claimed.mission_id == MISSION_ID
        assert claimed.claimed_at

    def test_second_dispatch_with_the_same_id_is_a_duplicate(self, tmp_path: Path) -> None:
        transport = FakeTransport([httpx.Response(200, json={"executionId": "exec-7"})])
        client = make_client(transport, DispatchClaimStore(tmp_path / "state"))
        first = client.dispatch(MISSION_ID, DISPATCH_ID)
        second = client.dispatch(MISSION_ID, DISPATCH_ID)
        assert first.state == "accepted"
        assert second.state == "duplicate"
        assert second.attempts == 0
        assert len(transport.calls) == 1

    def test_a_repeated_dispatch_returns_the_claim_of_the_first_run(self, tmp_path: Path) -> None:
        transport = FakeTransport([httpx.Response(200, json={"executionId": "exec-7"})])
        first = make_client(transport, DispatchClaimStore(tmp_path / "state")).dispatch(
            MISSION_ID, DISPATCH_ID
        )
        # a second controller instance sees the claim the first one stored on the volume
        second = make_client(
            transport, DispatchClaimStore(tmp_path / "state")
        ).dispatch(MISSION_ID, DISPATCH_ID)
        assert first.state == "accepted"
        assert second.state == "duplicate"
        assert second.execution_id == "exec-7"

    def test_snake_case_execution_field_is_read(self) -> None:
        transport = FakeTransport([httpx.Response(200, json={"execution_id": "exec-9"})])
        outcome = make_client(transport, FakeProbe([False])).dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "accepted"
        assert outcome.execution_id == "exec-9"


class TestDistinctStates:
    def test_4xx_is_rejected_and_never_retried(self) -> None:
        transport = FakeTransport([httpx.Response(404, json={"message": "no such webhook"})])
        outcome = make_client(transport, FakeProbe([False])).dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "rejected"
        assert outcome.reason == "HTTP 404"
        assert len(transport.calls) == 1

    def test_5xx_is_server_error_and_hits_the_attempt_bound(self) -> None:
        transport = FakeTransport([httpx.Response(503)])
        sleeps: list[float] = []
        client = WebhookDispatchClient(
            FakeProbe([False]),
            transport,
            max_attempts=2,
            retry_seconds=1.5,
            sleep=sleeps.append,
            environ=ENVIRON,
        )
        outcome = client.dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "server_error"
        assert outcome.attempts == 2
        assert len(transport.calls) == 2
        assert sleeps == [1.5]

    def test_timeout_is_its_own_state(self) -> None:
        transport = FakeTransport([httpx.TimeoutException("read timeout")])
        client = WebhookDispatchClient(
            FakeProbe([False]),
            transport,
            max_attempts=1,
            sleep=lambda seconds: None,
            environ=ENVIRON,
        )
        outcome = client.dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "timed_out"
        assert outcome.reason == "no answer within 30.0 seconds"

    def test_200_without_an_execution_id_is_bad_reply(self) -> None:
        transport = FakeTransport([httpx.Response(200, json={"ok": True})])
        outcome = make_client(transport, FakeProbe([False])).dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "bad_reply"
        assert outcome.attempts == MAX_ATTEMPTS

    def test_connection_error_is_unreachable(self) -> None:
        transport = FakeTransport([httpx.ConnectError("n8n is not listening")])
        client = WebhookDispatchClient(
            FakeProbe([False]),
            transport,
            max_attempts=1,
            sleep=lambda seconds: None,
            environ=ENVIRON,
        )
        outcome = client.dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "unreachable"
        assert outcome.reason == "ConnectError"

    def test_missing_named_variable_is_config_error(self) -> None:
        transport = FakeTransport([httpx.Response(200)])
        outcome = WebhookDispatchClient(
            FakeProbe([False]),
            transport,
            sleep=lambda seconds: None,
            environ={"N8N_BASE_URL": BASE_URL},
        ).dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "config_error"
        assert "QUEUE_DISPATCH_WEBHOOK_PATH" in outcome.reason
        assert TOKEN not in outcome.reason
        assert not transport.calls


class TestRetryChecksTheState:
    def test_timeout_retries_only_when_the_state_says_not_arrived(self) -> None:
        transport = FakeTransport([httpx.TimeoutException("read timeout")])
        probe = FakeProbe([False, True])
        outcome = make_client(transport, probe).dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "duplicate"
        assert outcome.attempts == 1
        assert len(transport.calls) == 1
        assert probe.checks == 2

    def test_no_retry_after_a_state_check_of_an_already_arrived_dispatch(self) -> None:
        transport = FakeTransport([httpx.Response(500)])
        probe = FakeProbe([False, True])
        outcome = make_client(transport, probe).dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "duplicate"
        assert len(transport.calls) == 1

    def test_no_state_check_before_the_first_attempt(self) -> None:
        transport = FakeTransport([httpx.Response(200, json={"executionId": "exec-1"})])
        probe = FakeProbe([False])
        outcome = make_client(transport, probe).dispatch(MISSION_ID, DISPATCH_ID)
        assert outcome.state == "accepted"
        assert probe.checks == 1

    def test_backoff_sleeps_between_attempts(self) -> None:
        transport = FakeTransport([httpx.Response(500)])
        sleeps: list[float] = []
        client = WebhookDispatchClient(
            FakeProbe([False]),
            transport,
            max_attempts=3,
            retry_seconds=2.0,
            sleep=sleeps.append,
            environ=ENVIRON,
        )
        client.dispatch(MISSION_ID, DISPATCH_ID)
        assert sleeps == [2.0, 4.0]

    def test_claim_is_written_after_an_accepted_dispatch(self) -> None:
        transport = FakeTransport([httpx.Response(200, json={"executionId": "exec-2"})])
        probe = FakeProbe([False])
        make_client(transport, probe).dispatch(MISSION_ID, DISPATCH_ID)
        assert probe.claims == ["exec-2"]


class TestTokenNeverLeaks:
    def test_repr_and_reason_do_not_carry_the_token(self) -> None:
        transport = FakeTransport([httpx.Response(400)])
        client = make_client(transport, FakeProbe([False]))
        outcome = client.dispatch(MISSION_ID, DISPATCH_ID)
        assert TOKEN not in repr(client)
        assert TOKEN not in str(outcome)
        assert TOKEN not in outcome.reason
        assert transport.calls[0][2][TOKEN_HEADER] == TOKEN

    def test_url_is_built_from_named_variables_only(self) -> None:
        transport = FakeTransport([httpx.Response(200, json={"executionId": "exec-1"})])
        client = WebhookDispatchClient(
            FakeProbe([False]),
            transport,
            sleep=lambda seconds: None,
            environ={
                "N8N_BASE_URL": "https://n8n.internal.example",
                "QUEUE_DISPATCH_WEBHOOK_PATH": "/queue-dispatch",
                "QUEUE_DISPATCH_WEBHOOK_TOKEN": TOKEN,
            },
        )
        client.dispatch(MISSION_ID, DISPATCH_ID)
        assert transport.calls[0][1] == "https://n8n.internal.example/webhook/queue-dispatch"


class TestRequiredFields:
    def test_empty_mission_id_raises(self) -> None:
        client = make_client(FakeTransport([]), FakeProbe([False]))
        with pytest.raises(DispatchValidationError, match="mission_id is empty"):
            client.dispatch("", DISPATCH_ID)

    def test_dispatch_id_with_a_space_raises(self) -> None:
        client = make_client(FakeTransport([]), FakeProbe([False]))
        with pytest.raises(DispatchValidationError, match="dispatch_id"):
            client.dispatch(MISSION_ID, "disp 0001")

    def test_max_attempts_below_one_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="max_attempts"):
            WebhookDispatchClient(FakeProbe([False]), FakeTransport([]), max_attempts=0)


class TestOutcomeShape:
    def test_is_sent_is_true_only_for_accepted_and_duplicate(self) -> None:
        assert DispatchOutcome("accepted", DISPATCH_ID, 1).is_sent()
        assert DispatchOutcome("duplicate", DISPATCH_ID, 0).is_sent()
        assert not DispatchOutcome("timed_out", DISPATCH_ID, 1).is_sent()
