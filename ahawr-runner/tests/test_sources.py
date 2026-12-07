"""RunnerSource.list_providers: the runner's provider rows, typed errors, bounded retries."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from ahawr_runner.sources import (
    PROVIDERS_MAX_ATTEMPTS,
    PROVIDERS_REQUEST_TIMEOUT_SECONDS,
    PROVIDERS_RETRY_DELAY_SECONDS,
    RunnerAuthError,
    RunnerNetworkError,
    RunnerNotFoundError,
    RunnerResponseError,
    RunnerServerError,
    RunnerSource,
    RunnerTimeoutError,
)

RUNNER_URL = "http://runner:8000"
API_KEY = "dash-key"
PROVIDER_ROWS = [{"id": "claude", "model": "opus"}, {"id": "hermes", "model": "glm"}]


def make_source(handler: Callable[[httpx.Request], httpx.Response]) -> RunnerSource:
    """A RunnerSource whose client answers through the given MockTransport handler."""
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return RunnerSource(client, RUNNER_URL, api_key=API_KEY)


def counting(handler: Callable[[httpx.Request], httpx.Response]) -> tuple[list[str], Any]:
    """The handler plus the request paths it was called with, so retries can be counted."""
    seen: list[str] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return handler(request)

    return seen, wrapped


def status_answer(status: int, text: str = "") -> Callable[[httpx.Request], httpx.Response]:
    """A handler that always answers with this status and body."""

    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text=text)

    return handle


async def test_list_providers_reads_the_runner_rows_with_the_key_header() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/v1/providers"
        assert request.headers["Authorization"] == f"Bearer {API_KEY}"
        return httpx.Response(200, json={"providers": PROVIDER_ROWS})

    seen, wrapped = counting(handler)
    rows = await make_source(wrapped).list_providers()
    assert rows == PROVIDER_ROWS
    assert len(seen) == 1, "a successful providers call is not retried"


async def test_list_providers_keeps_only_object_rows() -> None:
    body = {"providers": [PROVIDER_ROWS[0], "gone", None, 7]}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    rows = await make_source(handler).list_providers()
    assert rows == [PROVIDER_ROWS[0]]


async def test_list_providers_auth_error_is_raised_once_without_retry() -> None:
    for status in (401, 403):
        seen, handler = counting(status_answer(status, "no key"))
        with pytest.raises(RunnerAuthError, match="check the API key"):
            await make_source(handler).list_providers()
        assert len(seen) == 1, f"status {status} is not transient, so it is not retried"


async def test_list_providers_not_found_raises_its_own_error() -> None:
    seen, handler = counting(status_answer(404, "no route"))
    with pytest.raises(RunnerNotFoundError, match="404"):
        await make_source(handler).list_providers()
    assert len(seen) == 1, "an older runner without the endpoint is not worth retrying"


async def test_list_providers_bad_request_raises_without_retry() -> None:
    seen, handler = counting(status_answer(400, "bad limit"))
    with pytest.raises(RunnerServerError, match="HTTP 400"):
        await make_source(handler).list_providers()
    assert len(seen) == 1


async def test_list_providers_retries_a_server_error_to_the_bound() -> None:
    seen, handler = counting(status_answer(503, "runner is busy"))
    with pytest.raises(RunnerServerError, match="HTTP 503"):
        await make_source(handler).list_providers()
    assert len(seen) == PROVIDERS_MAX_ATTEMPTS, "the retry loop is bounded by the constant"


async def test_list_providers_timeout_is_a_typed_error_and_is_retried() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("provider list timed out", request=request)

    seen, wrapped = counting(handler)
    with pytest.raises(RunnerTimeoutError, match="timed out after") as raised:
        await make_source(wrapped).list_providers()
    assert f"{PROVIDERS_REQUEST_TIMEOUT_SECONDS} s" in str(raised.value), "the name of the timeout"
    assert len(seen) == PROVIDERS_MAX_ATTEMPTS


async def test_list_providers_network_failure_is_a_typed_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("runner is down", request=request)

    with pytest.raises(RunnerNetworkError, match="runner is down"):
        await make_source(handler).list_providers()


async def test_list_providers_non_json_body_raises_a_response_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>nope</html>")

    with pytest.raises(RunnerResponseError, match="invalid JSON"):
        await make_source(handler).list_providers()


async def test_list_providers_body_without_a_providers_list_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"engines": []})

    with pytest.raises(RunnerResponseError, match="no providers list"):
        await make_source(handler).list_providers()


def test_provider_request_constants_are_bounded() -> None:
    assert 0.0 < PROVIDERS_REQUEST_TIMEOUT_SECONDS <= 30.0, "a request waits, but not forever"
    assert 1 <= PROVIDERS_MAX_ATTEMPTS <= 5, "the retry count is bounded"
    assert 0.0 < PROVIDERS_RETRY_DELAY_SECONDS <= 5.0, "a retry waits, but not for long"
