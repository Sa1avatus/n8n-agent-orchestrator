"""Typed webhook dispatch client of the queue controller.

One dispatch is a POST of ``{"mission_id", "dispatch_id"}`` to the n8n webhook trigger. The base
URL, the webhook path and the token come from environment names only (no host or port in this
file). The reply is classified into distinct states: 4xx, 5xx, a timeout and a reply that cannot
read the dispatch record are each their own state, and a retry after an ambiguous state runs only
when the dispatch state check says the dispatch did not arrive. The token value is never logged,
never returned and never put in an error or notice text; only the name of the variable appears.

The claim record of a dispatch lives in the store of queue_ctl/state_store.py so a second dispatch
with the same dispatch_id is a no-op (docs/queue-container.md:900-906).
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import httpx

from ..n8n_client import Transport, _httpx_transport

logger = logging.getLogger("ahawr_runner.queue_ctl.webhook_client")

# N8N_BASE_URL is the name the compose patch already passes to the queue service (:44); the two
# names below are new: the dispatch webhook trigger does not exist in the workflow yet.
BASE_URL_ENV = "N8N_BASE_URL"
WEBHOOK_PATH_ENV = "QUEUE_DISPATCH_WEBHOOK_PATH"
WEBHOOK_TOKEN_ENV = "QUEUE_DISPATCH_WEBHOOK_TOKEN"

# the n8n webhook route prefix; the path segment itself comes from WEBHOOK_PATH_ENV
WEBHOOK_ROUTE = "/webhook/"
TOKEN_HEADER = "X-AHAWR-Dispatch-Token"
EXECUTION_ID_FIELDS = ("executionId", "execution_id")
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_RETRY_SECONDS = 5.0
DEFAULT_MAX_ATTEMPTS = 3
MAX_ID_CHARS = 64
# the id bound of the webhook path segment, so the regex and the length check share one number
ID_PATTERN = re.compile(rf"[A-Za-z0-9][A-Za-z0-9_-]{{0,{MAX_ID_CHARS - 1}}}")

DispatchState = Literal[
    "accepted",      # the webhook took the dispatch and returned an execution id
    "duplicate",     # dispatch_id already claimed, nothing was sent
    "rejected",      # 4xx: the payload or the route is wrong, sending it again changes nothing
    "server_error",  # 5xx: n8n answered, the state check decides whether to send again
    "timed_out",     # no answer within timeout_seconds, arrival is unknown
    "bad_reply",     # 2xx without a readable execution id, arrival is unknown
    "unreachable",   # the request never reached n8n
    "config_error",  # a named variable is missing or empty
]
# the states whose arrival is unknown, so the dispatch state check runs before a retry
AMBIGUOUS_STATES = frozenset({"timed_out", "bad_reply", "unreachable", "server_error"})

class DispatchError(RuntimeError):
    """A dispatch attempt failed; the message never holds the token."""


class DispatchConfigError(DispatchError):
    """A named setting is missing, so no request could be built."""


class DispatchValidationError(DispatchError):
    """A required dispatch field is empty or in an unexpected shape."""


@dataclass(frozen=True)
class DispatchRecord:
    """The claim record of one dispatch in the state volume."""

    dispatch_id: str
    mission_id: str
    execution_id: str
    claimed_at: str


@dataclass(frozen=True)
class DispatchOutcome:
    """The typed result of dispatch(): which state the reply left the dispatch in."""

    state: DispatchState
    dispatch_id: str
    attempts: int
    execution_id: str = ""
    reason: str = ""

    def is_sent(self) -> bool:
        return self.state in {"accepted", "duplicate"}


class DispatchStateProbe(Protocol):
    """Answers whether a dispatch_id already reached n8n before a retry is allowed.

    DispatchClaimStore (state_store.py) is the real probe; a claim won by another call is returned
    instead of sent again.
    """

    def record(self, dispatch_id: str) -> DispatchRecord | None: ...

    def claim_or_reuse(self, record: DispatchRecord) -> tuple[bool, DispatchRecord]: ...


def _env(environ: Mapping[str, str] | None, name: str) -> str:
    """The value of one named variable; the value is never logged."""
    source = os.environ if environ is None else environ
    return (source.get(name) or "").strip()


def _utc_iso() -> str:
    return datetime.now(UTC).isoformat()


def _checked_id(value: str, field: str) -> str:
    """A mission_id or dispatch_id that the webhook trigger can use."""
    text = value.strip()
    if not text:
        raise DispatchValidationError(f"{field} is empty")
    if len(text) > MAX_ID_CHARS:
        raise DispatchValidationError(f"{field} is longer than {MAX_ID_CHARS} characters")
    if not ID_PATTERN.fullmatch(text):
        raise DispatchValidationError(f"{field} has characters the webhook path cannot carry")
    return text


def _execution_id(reply: httpx.Response) -> str:
    """The execution id in a webhook reply, '' when the reply carries no dispatch record."""
    try:
        body: Any = reply.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    for field in EXECUTION_ID_FIELDS:
        value = body.get(field)
        if value:
            return str(value)
    return ""


class WebhookDispatchClient:
    """The dispatch client: POST the payload, return the typed state, retry after a state check."""

    def __init__(
        self,
        state_probe: DispatchStateProbe,
        transport: Transport = _httpx_transport,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        retry_seconds: float = DEFAULT_RETRY_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        environ: Mapping[str, str] | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._state_probe = state_probe
        self._transport = transport
        self._timeout_seconds = timeout_seconds
        self._max_attempts = max_attempts
        self._retry_seconds = retry_seconds
        self._sleep = sleep
        self._environ = environ

    def __repr__(self) -> str:
        return (
            f"WebhookDispatchClient({BASE_URL_ENV}, {WEBHOOK_PATH_ENV}, "
            f"{WEBHOOK_TOKEN_ENV}='***', attempts={self._max_attempts})"
        )

    def dispatch(self, mission_id: str, dispatch_id: str) -> DispatchOutcome:
        """Send one dispatch; the claim state gates every retry of an ambiguous state."""
        mission = _checked_id(mission_id, "mission_id")
        dispatch = _checked_id(dispatch_id, "dispatch_id")
        claimed = self._state_probe.record(dispatch)
        if claimed is not None and claimed.execution_id:
            logger.info("dispatch %s is already claimed: nothing sent", dispatch)
            return DispatchOutcome("duplicate", dispatch, 0, claimed.execution_id)
        try:
            url = self._url()
            token = self._token()
        except DispatchConfigError as exc:
            logger.error("dispatch %s: %s", dispatch, exc)
            return DispatchOutcome("config_error", dispatch, 0, "", str(exc))
        payload = {"mission_id": mission, "dispatch_id": dispatch}
        for attempt in range(1, self._max_attempts + 1):
            state, execution_id, reason = self._send_once(url, token, payload)
            if state == "accepted":
                won, record = self._state_probe.claim_or_reuse(
                    DispatchRecord(dispatch, mission, execution_id, _utc_iso())
                )
                if not won:  # another call claimed this dispatch_id first: this one is a no-op
                    logger.info("dispatch %s claimed by another call: nothing sent again", dispatch)
                    return DispatchOutcome("duplicate", dispatch, attempt, record.execution_id)
                return DispatchOutcome("accepted", dispatch, attempt, execution_id, reason)
            if state not in AMBIGUOUS_STATES:
                return DispatchOutcome(state, dispatch, attempt, "", reason)
            if attempt == self._max_attempts:
                logger.warning("dispatch %s: %s after %s attempts", dispatch, reason, attempt)
                return DispatchOutcome(state, dispatch, attempt, "", reason)
            arrived = self._state_probe.record(dispatch)
            if arrived is not None and arrived.execution_id:
                logger.info("dispatch %s arrived after %s: no retry", dispatch, reason)
                return DispatchOutcome("duplicate", dispatch, attempt, arrived.execution_id)
            self._sleep(self._retry_seconds * attempt)
        raise DispatchError(f"dispatch {dispatch}: no attempt ran (bound {self._max_attempts})")

    def _url(self) -> str:
        base = _env(self._environ, BASE_URL_ENV)
        path = _env(self._environ, WEBHOOK_PATH_ENV)
        if not base:
            raise DispatchConfigError(f"{BASE_URL_ENV} is not set")
        if not path:
            raise DispatchConfigError(f"{WEBHOOK_PATH_ENV} is not set")
        return f"{base.rstrip('/')}{WEBHOOK_ROUTE}{path.lstrip('/')}"

    def _token(self) -> str:
        token = _env(self._environ, WEBHOOK_TOKEN_ENV)
        if not token:
            raise DispatchConfigError(f"{WEBHOOK_TOKEN_ENV} is not set")
        return token

    def _send_once(
        self, url: str, token: str, payload: dict[str, str]
    ) -> tuple[DispatchState, str, str]:
        """One POST to the webhook; the reason never carries the token or the payload values."""
        try:
            reply = self._transport(
                "POST", url, {TOKEN_HEADER: token}, payload, self._timeout_seconds
            )
        except httpx.TimeoutException:
            return "timed_out", "", f"no answer within {self._timeout_seconds} seconds"
        except httpx.HTTPError as exc:
            return "unreachable", "", type(exc).__name__
        status = reply.status_code
        if 400 <= status < 500:
            return "rejected", "", f"HTTP {status}"
        if status >= 500:
            return "server_error", "", f"HTTP {status}"
        execution_id = _execution_id(reply)
        if not execution_id:
            return "bad_reply", "", f"HTTP {status} without an execution id"
        return "accepted", execution_id, f"HTTP {status}"
