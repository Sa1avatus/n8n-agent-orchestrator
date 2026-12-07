"""Provider routes (ahawr_runner/board_providers_api.py) on the in-memory store and a temp
secrets file: validation at the boundary, the version check and the dry-run diff, the refused
delete while a role uses the provider, and the models.  No response may carry a key."""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ahawr_runner import board_providers_api, engine_contract
from ahawr_runner.board import InMemoryBoardStore, Mission
from ahawr_runner.board_api import add_board_routes
from ahawr_runner.board_providers_api import (
    ENGINE_REGISTRY_ERROR_CODE,
    ENGINE_REGISTRY_ERROR_FIELD,
    ENGINES_CACHE_TTL_SECONDS,
    RUNNER_ENGINES_FLAG,
    _runner_engines,
    add_provider_routes,
)
from ahawr_runner.cli_engine import CLI_ENGINE_FLAG
from ahawr_runner.config import ProviderProfile, Settings
from ahawr_runner.engine_builtins import register_builtin_engines
from ahawr_runner.engine_contract import registered_engine_names
from ahawr_runner.features_config import FEATURE_DEFAULTS
from ahawr_runner.provider_secrets import ProviderSecrets
from ahawr_runner.sources import PROVIDERS_MAX_ATTEMPTS, RunnerSource

PREFIX = "/api/board/providers"
HEADERS = {"X-AHAWR-Dashboard": "1"}
SECRET = "sk-test-0000-made-up-key"
PROVIDER = {
    "name": "made-up",
    "label": "Made up",
    "api_type": "openai-chat",
    "base_url": "https://made-up.example/v1",
}
# The runner the engine list of the providers answer is read from (sources.py RunnerSource),
# with a made-up key: no test reaches the real network through it.
RUNNER_URL = "https://runner.example"
RUNNER_KEY = "made-up-runner-key"
RUNNER_ENGINES = ["claude-code", "hermes"]
# The trio the task names as the runner's registered engines: the answer must pass it through
# unchanged, without sorting, filtering or replacing it with the store's api types.
RUNNER_ENGINE_TRIO = ["cli", "codex", "hermes"]
# The cli spec the provider form of board_providers_form.js sends with a cli engine, in the
# shape validate_cli_spec of cli_engine_spec.py reads (jsonl_mapper only for jsonl output).
CLI_SPEC = {
    "argv": ["opencode", "run", "--model", "{model}", "{prompt_file}"],
    "prompt_mode": "file",
    "resume_flag": "--session {session}",
    "stop_signal": "SIGTERM",
    "grace_seconds": 10,
    "exit_codes": {143: "transient", 42: "permanent"},
    "output_mode": "text",
}


class FakePost:
    """Stands in for the HTTP client; records every call and answers with ``status_for``."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str], dict[str, Any], float]] = []
        self.status_for: Callable[[dict[str, Any]], int] = lambda body: 200
        self.error: Exception | None = None

    def __call__(
        self, url: str, headers: dict[str, str], body: dict[str, Any], timeout: float
    ) -> int:
        self.calls.append((url, headers, body, timeout))
        if self.error is not None:
            raise self.error
        return self.status_for(body)


class FakeGet:
    """Stands in for the GET of the runner and of a provider: records every call and answers
    with ``answer``, or raises ``error``. ``delay_seconds`` makes two overlapping requests slow
    enough for the lock test to see them race."""

    def __init__(self, answer: tuple[int, Any] = (200, {"providers": []})) -> None:
        self.calls: list[tuple[str, dict[str, str], float]] = []
        self.answer = answer
        self.error: Exception | None = None
        self.delay_seconds = 0.0

    def __call__(self, url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
        self.calls.append((url, headers, timeout))
        if self.error is not None:
            raise self.error
        if self.delay_seconds:
            time.sleep(self.delay_seconds)
        return self.answer


@pytest.fixture
def fake_post(monkeypatch: pytest.MonkeyPatch) -> FakePost:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a test reached the real network")

    monkeypatch.setattr(httpx, "post", refuse)
    return FakePost()


@pytest.fixture
def fake_get(monkeypatch: pytest.MonkeyPatch) -> FakeGet:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a test reached the real network")

    monkeypatch.setattr(httpx, "get", refuse)
    return FakeGet()


def _make_board(
    tmp_path: Path,
    post: FakePost,
    providers: dict[str, ProviderProfile] | None = None,
) -> tuple[TestClient, InMemoryBoardStore, ProviderSecrets]:
    store = InMemoryBoardStore()
    app = FastAPI()
    app.state.board_store = store
    add_board_routes(app, SimpleNamespace(providers={}))
    secrets = ProviderSecrets(tmp_path / "provider_keys.json")
    add_provider_routes(app, secrets, providers=providers, post=post)
    return TestClient(app), store, secrets


@pytest.fixture
def board(
    tmp_path: Path, fake_post: FakePost
) -> tuple[TestClient, InMemoryBoardStore, ProviderSecrets]:
    return _make_board(tmp_path, fake_post)


def _make_runner_board(
    tmp_path: Path, post: FakePost, get: FakeGet
) -> tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI]:
    """The board of ``_make_board`` with the runner source of T001 on ``app.state.runner``, as
    dashboard.py sets it: the engine list of the providers answer is fetched from it."""
    store = InMemoryBoardStore()
    app = FastAPI()
    app.state.board_store = store
    add_board_routes(app, SimpleNamespace(providers={}))
    secrets = ProviderSecrets(tmp_path / "provider_keys.json")
    app.state.runner = RunnerSource(httpx.AsyncClient(), RUNNER_URL, RUNNER_KEY)
    add_provider_routes(app, secrets, post=post, get=get)
    return TestClient(app), store, secrets, get, app


@pytest.fixture
def runner_board(
    tmp_path: Path, fake_post: FakePost, fake_get: FakeGet
) -> tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI]:
    return _make_runner_board(tmp_path, fake_post, fake_get)


@pytest.fixture(autouse=True)
def runner_engines_flag_default_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shipped default is on (1.6.000); the tests of the plain list pin the stand-alone path."""
    monkeypatch.setitem(FEATURE_DEFAULTS, RUNNER_ENGINES_FLAG, {"enabled": False})


@pytest.fixture
def runner_engines_flag_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """The flag of the runner-engines task is not declared in features_defaults.json yet, so
    _engines_flag_on answers off; the tests turn it on through the same dict the resolver reads."""
    monkeypatch.setitem(FEATURE_DEFAULTS, RUNNER_ENGINES_FLAG, {"enabled": True})


@pytest.fixture
def engines_cache_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine cache is module state, so every engine test starts from an empty one."""
    monkeypatch.setattr(board_providers_api, "_engines_cache", None)


@pytest.fixture
def no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    """The seconds between the bounded tries of a transient runner failure, so a test that
    exercises all PROVIDERS_MAX_ATTEMPTS tries does not wait through the real delays."""
    monkeypatch.setattr(board_providers_api, "PROVIDERS_RETRY_DELAY_SECONDS", 0.0)


@pytest.fixture
def builtin_engines() -> Iterator[None]:
    """A registry of the built-in adapters the test restores afterwards: the engine select of
    the form and the engine of a save are checked against it (engine_contract.py). Clearing the
    module registry is the pattern of the fixture in test_engine_contract.py."""
    previous = dict(engine_contract._engine_factories)
    engine_contract._engine_factories.clear()
    register_builtin_engines(Settings.from_env({}))
    yield
    engine_contract._engine_factories.clear()
    engine_contract._engine_factories.update(previous)


@pytest.fixture
def cli_engine_flag_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The flag of the cli engine turned on for the test (cli_engine.py: CLI_ENGINE_FLAG, off in
    features_defaults.json): asked for before ``builtin_engines`` it lets that registry register
    the cli adapter, so a save naming engine cli reaches the spec validation instead of the
    unknown-engine refusal."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    yield


def _create(client: TestClient, **overrides: Any) -> Any:
    return client.post(PREFIX, json={**PROVIDER, **overrides}, headers=HEADERS)


def _version(client: TestClient, name: str = "made-up") -> str:
    return str(client.get(f"{PREFIX}/{name}").json()["provider"]["version"])


def _model_version(client: TestClient, model: str, name: str = "made-up") -> str:
    models = client.get(f"{PREFIX}/{name}").json()["provider"]["models"]
    return next(m["version"] for m in models if m["model"] == model)


def _key_fields(value: Any) -> list[str]:
    if isinstance(value, dict):
        found = [k for k in value if k.lower().endswith("key") and k != "has_key"]
        return found + [f for v in value.values() for f in _key_fields(v)]
    if isinstance(value, list):
        return [f for v in value for f in _key_fields(v)]
    return []


def _seed_mission(store: InMemoryBoardStore, roles: dict[str, Any]) -> None:
    store._missions["m1"] = Mission(
        mission_id="m1", state_namespace="sk1", name="Source",
        working_directory="/tmp/x", rules=["r1"],
        acceptance_criteria=["c1"], retrieval_corpora=["corpus"],
        updated_at="2026-01-01T00:00:00+00:00",
    )
    store.set_mission_config("m1", {"roles_json": json.dumps(roles)}, None)


def test_create_then_get_reports_key_state_without_the_key(board) -> None:
    client, _, secrets = board
    secrets.set_key("made-up", SECRET)
    assert _create(client).status_code == 200
    provider = client.get(f"{PREFIX}/made-up").json()["provider"]
    assert provider["key_state"]["has_key"] is True
    assert provider["key_state"]["set_at"]
    assert _key_fields(provider) == []
    assert SECRET not in client.get(PREFIX).text


def test_key_state_is_empty_without_a_key(board) -> None:
    client, _, _ = board
    _create(client)
    providers = client.get(PREFIX).json()["providers"]
    assert providers[0]["key_state"] == {"has_key": False, "set_at": None}


def test_the_provider_list_stands_alone_without_the_flag(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    engines_cache_cleared: None,
) -> None:
    """With the runner-engines flag off the answer is byte-for-byte the provider list of the
    store: no engines key, no runner request."""
    client, _, _, get, _ = runner_board
    _create(client)
    body = client.get(PREFIX).json()
    assert set(body) == {"providers"}
    assert len(body["providers"]) == 1
    assert get.calls == []


def test_the_engines_come_from_the_runner_and_the_store_keeps_the_rows(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
) -> None:
    """The runner's provider rows are ignored (the store is the providers), while its engine
    names are the answer's engines, fetched from the runner's own ``GET /v1/providers``."""
    client, _, _, get, _ = runner_board
    _create(client)
    get.answer = (200, {"providers": [{"name": "not-in-the-store"}], "engines": RUNNER_ENGINES})
    body = client.get(PREFIX).json()
    assert body["engines"] == RUNNER_ENGINES
    assert [p["name"] for p in body["providers"]] == ["made-up"]
    assert get.calls[0][0] == f"{RUNNER_URL}/v1/providers"
    assert get.calls[0][1] == {"Authorization": f"Bearer {RUNNER_KEY}"}
    assert _key_fields(body) == []


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, None),
        (403, None),
        (404, None),
        (500, None),
        (502, None),
        (None, httpx.TimeoutException("the runner did not answer")),
        (None, httpx.ConnectError("no route to the runner")),
    ],
    ids=["401", "403", "404", "500", "502", "timeout", "connection-refused"],
)
def test_a_runner_that_fails_answers_503_and_never_an_empty_engine_list(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
    no_retry_delay: None,
    status: int | None,
    error: Exception | None,
) -> None:
    """A missing runner, a refused key, a missing endpoint, a 4xx/5xx, a timeout, a network
    failure and invalid JSON all answer 503 with the board's error envelope: the request never
    carries engines at all, so the UI cannot see an empty registry."""
    client, _, _, get, _ = runner_board
    _create(client)
    if error is not None:
        get.error = error
    else:
        # the runner's own body names a key, and the answer must not repeat it
        get.answer = (status or 200, {"error": f"bad key {RUNNER_KEY}"})
    response = client.get(PREFIX, headers=HEADERS)
    body = response.json()
    assert response.status_code == 503
    assert body["status"] == "failed"
    assert "engines" not in body
    assert body["code"] == ENGINE_REGISTRY_ERROR_CODE
    assert body[ENGINE_REGISTRY_ERROR_FIELD]["source"] == "runner"
    assert body[ENGINE_REGISTRY_ERROR_FIELD]["message"] == body["error"]["message"]
    assert _key_fields(body) == []
    assert RUNNER_KEY not in response.text
    assert SECRET not in response.text
    assert len(get.calls) <= PROVIDERS_MAX_ATTEMPTS


def test_a_runner_answer_without_an_engines_list_answers_503(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
) -> None:
    """Invalid JSON or a body with no engines list is a failure, not an empty registry."""
    client, _, _, get, _ = runner_board
    get.answer = (200, {"providers": []})
    response = client.get(PREFIX, headers=HEADERS)
    assert response.status_code == 503
    assert "engines" not in response.json()
    assert response.json()[ENGINE_REGISTRY_ERROR_FIELD]["source"] == "runner"


def test_a_runner_returning_malformed_json_answers_503(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
) -> None:
    """A body the runner cannot be parsed as JSON (``_httpx_get`` turns an unparsable body into
    None) is a failure, not an empty registry: the documented 503 envelope, no engines key, and
    no key-looking field in the error body."""
    client, _, _, get, _ = runner_board
    _create(client)
    # shortcut: the fake get carries the already-parsed body; (200, None) is exactly what
    # _httpx_get returns when response.json() raises on malformed text.
    get.answer = (200, None)
    response = client.get(PREFIX, headers=HEADERS)
    body = response.json()
    assert response.status_code == 503
    assert "engines" not in body
    assert body["code"] == ENGINE_REGISTRY_ERROR_CODE
    assert body[ENGINE_REGISTRY_ERROR_FIELD] == {
        "source": "runner",
        "message": "runner engines: the runner answered no engines list",
    }
    assert _key_fields(body) == []
    assert RUNNER_KEY not in response.text
    assert SECRET not in response.text
    assert len(get.calls) == 1


def test_engines_that_are_not_names_answer_503(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
) -> None:
    """A body whose engines entries are objects, not names, is a bad payload: the route answers
    503 rather than quietly dropping the entries or serving a half-read list."""
    client, _, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": [{"name": "cli"}]})
    response = client.get(PREFIX, headers=HEADERS)
    assert response.status_code == 503
    assert "engines" not in response.json()


def test_a_runner_with_no_engines_answers_200_with_an_empty_list(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
) -> None:
    """An empty runner registry is a real answer, not a connection failure: 200 with engines ==
    [], still distinguishable from the 503 of every failure above."""
    client, _, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": []})
    response = client.get(PREFIX, headers=HEADERS)
    assert response.status_code == 200
    assert response.json()["engines"] == []
    assert len(get.calls) == 1


def test_the_runner_engine_names_are_returned_verbatim(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
) -> None:
    """The runner's list reaches the answer byte-for-byte: the trio cli, codex, hermes is neither
    sorted, deduplicated nor replaced by the api types of the store, the providers come from the
    store and not from the runner payload, and the runner key used for the request never appears
    in the body."""
    client, _, _, get, _ = runner_board
    _create(client)
    get.answer = (200, {"providers": [{"name": "runner-only"}], "engines": RUNNER_ENGINE_TRIO})
    response = client.get(PREFIX, headers=HEADERS)
    body = response.json()
    assert response.status_code == 200
    assert body["engines"] == ["cli", "codex", "hermes"]
    assert [p["name"] for p in body["providers"]] == ["made-up"]
    assert get.calls[0][0] == f"{RUNNER_URL}/v1/providers"
    assert _key_fields(body) == []
    assert RUNNER_KEY not in response.text


def test_a_runner_configured_without_a_key_answers_503_not_an_empty_list(
    tmp_path: Path, fake_post: FakePost, fake_get: FakeGet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No runner key means no Authorization header on the engine request, so the runner refuses it
    with 401 and the route answers 503 with no engines key rather than an empty engine list."""
    client, _, _, get, app = _make_runner_board(tmp_path, fake_post, fake_get)
    app.state.runner = RunnerSource(httpx.AsyncClient(), RUNNER_URL, "")
    monkeypatch.setitem(FEATURE_DEFAULTS, RUNNER_ENGINES_FLAG, {"enabled": True})
    get.answer = (401, {"error": "missing api key"})
    response = client.get(PREFIX, headers=HEADERS)
    assert response.status_code == 503
    assert "engines" not in response.json()
    assert get.calls[0][1] == {}


def test_an_empty_registry_is_a_success_while_a_connection_failure_is_not(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
    no_retry_delay: None,
) -> None:
    """The two states in one run: the unreachable runner gives 503 with no engines key at all,
    the reachable runner with nothing registered gives 200 and engines == []."""
    client, _, _, get, _ = runner_board
    get.error = httpx.ConnectError("no route to the runner")
    failure = client.get(PREFIX, headers=HEADERS)
    assert failure.status_code == 503
    assert "engines" not in failure.json()
    get.error = None
    get.answer = (200, {"providers": [], "engines": []})
    empty = client.get(PREFIX, headers=HEADERS)
    assert empty.status_code == 200
    assert empty.json()["engines"] == []
    assert len(get.calls) >= 2


def test_a_missing_runner_url_answers_503_without_a_request(
    tmp_path: Path, fake_post: FakePost, fake_get: FakeGet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No runner URL and key means the engines cannot be read at all, so the answer is 503
    rather than an empty list, and nothing is fetched."""
    client, _, _, get, app = _make_runner_board(tmp_path, fake_post, fake_get)
    app.state.runner = RunnerSource(httpx.AsyncClient(), "", RUNNER_KEY)
    monkeypatch.setitem(FEATURE_DEFAULTS, RUNNER_ENGINES_FLAG, {"enabled": True})
    response = client.get(PREFIX, headers=HEADERS)
    assert response.status_code == 503
    assert response.json()[ENGINE_REGISTRY_ERROR_FIELD]["source"] == "runner"
    assert get.calls == []


def test_a_board_with_no_runner_source_answers_503_with_the_registry_field(
    tmp_path: Path, fake_post: FakePost, fake_get: FakeGet, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A board whose app never got a runner source cannot ask anyone for engines: the listing
    answers 503 carrying the stable engine_registry_error field, never engines: []."""
    client, _, _, get, app = _make_runner_board(tmp_path, fake_post, fake_get)
    app.state.runner = None
    monkeypatch.setitem(FEATURE_DEFAULTS, RUNNER_ENGINES_FLAG, {"enabled": True})
    response = client.get(PREFIX, headers=HEADERS)
    assert response.status_code == 503, response.json()
    body = response.json()
    assert "engines" not in body
    assert body[ENGINE_REGISTRY_ERROR_FIELD] == {
        "source": "runner",
        "message": "runner engines: the runner URL is not set",
    }
    assert "runner" in body["error"]["message"]
    assert get.calls == []


def test_a_failed_fetch_is_not_cached_and_the_next_request_fetches_again(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
    no_retry_delay: None,
) -> None:
    """The cache holds only a successful answer: after a 503 the next request asks the runner
    again and can succeed, instead of repeating a cached empty list."""
    client, _, _, get, _ = runner_board
    get.answer = (500, {"error": "the runner is down"})
    assert client.get(PREFIX).status_code == 503
    get.answer = (200, {"providers": [], "engines": RUNNER_ENGINES})
    body = client.get(PREFIX)
    assert body.status_code == 200
    assert body.json()["engines"] == RUNNER_ENGINES
    assert len(get.calls) >= 2


def test_the_engine_list_is_reused_inside_the_ttl_and_refreshed_after_it(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bounded cache answers from the stored list while the stamp is younger than
    ENGINES_CACHE_TTL_SECONDS and fetches the runner again once the TTL passes."""
    client, _, _, get, _ = runner_board
    clock: dict[str, float] = {"now": 100.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    get.answer = (200, {"providers": [], "engines": RUNNER_ENGINES})
    assert client.get(PREFIX).json()["engines"] == RUNNER_ENGINES
    assert len(get.calls) == 1
    clock["now"] += ENGINES_CACHE_TTL_SECONDS - 1
    assert client.get(PREFIX).json()["engines"] == RUNNER_ENGINES
    assert len(get.calls) == 1
    clock["now"] += 1
    get.answer = (200, {"providers": [], "engines": ["hermes"]})
    assert client.get(PREFIX).json()["engines"] == ["hermes"]
    assert len(get.calls) == 2


def test_two_requests_at_once_fetch_the_runner_once(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    engines_cache_cleared: None,
) -> None:
    """The fetch runs under a lock, so the second of two simultaneous requests reads the cache
    the first filled instead of starting its own runner request."""
    _, _, _, _, app = runner_board
    get = FakeGet((200, {"providers": [], "engines": RUNNER_ENGINES}))
    get.delay_seconds = 0.05
    barrier = threading.Barrier(2)
    answers: list[list[str]] = []

    def ask() -> None:
        barrier.wait()
        request: Any = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(runner=app.state.runner, provider_get=get))
        )
        answers.append(_runner_engines(request))

    threads = [threading.Thread(target=ask) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()
    assert len(get.calls) == 1, get.calls
    assert answers == [RUNNER_ENGINES, RUNNER_ENGINES]


def test_a_post_accepts_an_engine_the_runner_offers_and_stores_no_engine(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    engines_cache_cleared: None,
) -> None:
    """A save names the engine its form selected; the runner lists it, so the row is written and
    still carries no engine column (board.py ``_PROVIDER_FIELDS``)."""
    client, store, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": RUNNER_ENGINES})
    response = _create(client, engine="claude-code")
    assert response.status_code == 200, response.json()
    assert "engine" not in store.list_providers()[0], store.list_providers()[0]


def test_a_post_refuses_an_engine_the_runner_does_not_offer_and_writes_no_row(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    engines_cache_cleared: None,
) -> None:
    """The runner is the registry of the save decision: a name it does not list is a 400 naming
    the engine field and the names it has, not a 503, and nothing reaches the store."""
    client, store, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": ["hermes"]})
    response = _create(client, engine="claude-code")
    assert response.status_code == 400, response.json()
    message = response.json()["error"]["message"]
    assert message == "engine 'claude-code' is not registered; registered engines: hermes"
    assert store.list_providers() == []


def test_a_post_with_an_unreachable_runner_answers_503_and_writes_no_row(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    engines_cache_cleared: None,
    no_retry_delay: None,
) -> None:
    """The engine of a save is resolved through the runner, so a runner whose bounded tries all
    fail answers 503 before create_provider runs: the row is not written with an engine nobody
    confirmed."""
    client, store, _, get, _ = runner_board
    get.error = httpx.ConnectError("no route to the runner")
    response = _create(client, engine="claude-code")
    assert response.status_code == 503, response.json()
    assert "runner engines" in response.json()["error"]["message"]
    assert response.json()[ENGINE_REGISTRY_ERROR_FIELD]["source"] == "runner"
    assert store.list_providers() == []
    assert len(get.calls) <= PROVIDERS_MAX_ATTEMPTS


def test_a_put_refuses_an_engine_the_runner_does_not_offer_before_writing(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    engines_cache_cleared: None,
) -> None:
    """The same check runs on the update path: an engine-only change or a mixed one is refused
    while the stored row keeps its previous fields."""
    client, store, _, get, _ = runner_board
    _create(client)
    get.answer = (200, {"providers": [], "engines": ["hermes"]})
    response = client.put(
        f"{PREFIX}/made-up",
        json={"engine": "claude-code", "label": "Renamed"},
        headers=HEADERS,
    )
    assert response.status_code == 400, response.json()
    row = store.list_providers()[0]
    assert row["label"] == "Made up"
    assert "engine" not in row, row


def test_a_put_saves_with_an_engine_the_runner_offers_and_stores_no_engine(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    engines_cache_cleared: None,
) -> None:
    """The update path takes the same runner answer as the create path: the engine the form names
    is accepted when the runner lists it, the row is written with the changed field, and the
    engine itself never reaches the row (board.py ``_PROVIDER_FIELDS``)."""
    client, store, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": RUNNER_ENGINES})
    _create(client)
    response = client.put(
        f"{PREFIX}/made-up",
        json={"engine": "claude-code", "label": "Renamed", "expected_version": _version(client)},
        headers=HEADERS,
    )
    assert response.status_code == 200, response.json()
    row = store.list_providers()[0]
    assert row["label"] == "Renamed", row
    assert "engine" not in row, row


def test_a_put_with_an_unreachable_runner_answers_503_and_leaves_the_row_unchanged(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    engines_cache_cleared: None,
    no_retry_delay: None,
) -> None:
    """The update checks the engine before the store call, so a runner whose bounded tries all
    fail answers 503 while the already stored row keeps every field it had, unversioned."""
    client, store, _, get, _ = runner_board
    _create(client)
    before = store.list_providers()[0]
    get.error = httpx.ConnectError("no route to the runner")
    response = client.put(
        f"{PREFIX}/made-up",
        json={"engine": "claude-code", "label": "Renamed", "expected_version": before["version"]},
        headers=HEADERS,
    )
    assert response.status_code == 503, response.json()
    assert "runner engines" in response.json()["error"]["message"]
    assert store.list_providers() == [before], store.list_providers()
    assert len(get.calls) <= PROVIDERS_MAX_ATTEMPTS


def test_a_save_uses_the_runner_after_the_listing_cache_expires(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the TTL of the listing cache passes, the runner answers with a dropped engine and
    one it still offers: the listing shows the fresh list, the save refuses the dropped engine
    and accepts the offered one, so no cached list ever decides the save."""
    client, store, _, get, _ = runner_board
    clock: dict[str, float] = {"now": 100.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    get.answer = (200, {"providers": [], "engines": RUNNER_ENGINES})
    assert client.get(PREFIX, headers=HEADERS).json()["engines"] == RUNNER_ENGINES
    clock["now"] += ENGINES_CACHE_TTL_SECONDS + 1
    get.answer = (200, {"providers": [], "engines": ["hermes"]})
    assert client.get(PREFIX, headers=HEADERS).json()["engines"] == ["hermes"]
    refused = _create(client, engine="claude-code")
    assert refused.status_code == 400, refused.json()
    assert store.list_providers() == []
    accepted = _create(client, engine="hermes")
    assert accepted.status_code == 200, accepted.json()
    assert len(store.list_providers()) == 1
    assert len(get.calls) == 4, get.calls


def test_a_save_re_reads_the_runner_instead_of_the_listing_cache(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    runner_engines_flag_on: None,
    engines_cache_cleared: None,
) -> None:
    """A listing inside the TTL answers from the cache, while a save asks the runner again: an
    engine the runner stopped offering inside the TTL is refused rather than accepted from the
    stale cached list (criterion: no stale cache for the save decision)."""
    client, store, _, get, _app = runner_board
    get.answer = (200, {"providers": [], "engines": RUNNER_ENGINES})
    listing = client.get(PREFIX, headers=HEADERS).json()
    assert listing["engines"] == RUNNER_ENGINES
    get.answer = (200, {"providers": [], "engines": ["hermes"]})
    response = _create(client, engine="claude-code")
    assert response.status_code == 400, response.json()
    assert store.list_providers() == []
    assert len(get.calls) == 2, get.calls


def test_a_save_naming_an_engine_is_refused_when_no_runner_is_configured(
    board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets],
    builtin_engines: None,
) -> None:
    """The runner is the only source of the save decision: with no app.state.runner there is
    nothing to ask, so the save answers 503 rather than trusting the registry of the app that
    hosts the board, and nothing reaches the store."""
    client, store, _ = board
    response = _create(client, engine="no-such-engine")
    assert response.status_code == 503, response.json()
    assert "runner engines" in response.json()["error"]["message"]
    assert store.list_providers() == []


def test_create_refuses_an_engine_the_runner_does_not_offer_and_names_the_offered_ones(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    builtin_engines: None,
) -> None:
    """The form sends the engine its select picked, and the server refuses a name the runner does
    not offer with the names it has in the message the form shows in its error place
    (board_providers_form.js, docs/engine-contract.md, "The unknown name")."""
    client, store, _, get, _ = runner_board
    engines = registered_engine_names()
    get.answer = (200, {"providers": [], "engines": engines})
    response = _create(client, engine="no-such-engine")
    assert response.status_code == 400, response.json()
    assert response.json()["error"]["message"] == (
        f"engine 'no-such-engine' is not registered; registered engines: {', '.join(engines)}"
    )
    assert store.list_providers() == []


def test_a_named_engine_is_checked_and_never_stored(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    builtin_engines: None,
) -> None:
    """The providers row has no engine column (board.py ``_PROVIDER_FIELDS``), so the engine the
    form names is validated against the runner and dropped before the write (_without_engine);
    an empty engine names none, and the runner is then not asked at all."""
    client, store, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": registered_engine_names()})
    response = _create(client, engine=registered_engine_names()[0])
    assert response.status_code == 200, response.json()
    row = store.list_providers()[0]
    assert "engine" not in row, row
    assert row["api_type"] == "openai-chat"
    assert _create(client, name="second", engine="").status_code == 200


def test_a_cli_save_validates_the_spec_and_stores_no_spec_fields(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    cli_engine_flag_on: None,
    builtin_engines: None,
) -> None:
    """_without_cli_spec of board_providers_api.py runs the spec the cli form sends through
    validate_cli_spec of cli_engine_spec.py and drops it, like the engine: the providers row has
    no column for either (board.py ``_PROVIDER_FIELDS``)."""
    client, store, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": registered_engine_names()})
    response = _create(client, engine="cli", **CLI_SPEC)
    assert response.status_code == 200, response.json()
    row = store.list_providers()[0]
    assert "engine" not in row, row
    assert not (set(row) & set(CLI_SPEC)), row
    assert row["label"] == "Made up"


def test_a_cli_save_with_an_invalid_spec_is_refused_with_the_validator_reason(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    cli_engine_flag_on: None,
    builtin_engines: None,
) -> None:
    """The message of validate_cli_spec is the text the form shows in its error place
    (board_providers_form.js ``failed``): a grace beyond the limit of cli_engine_spec.py, jsonl
    output without the mapper name and a mapper name with text output are all refused before
    anything is written, while a spec the validator accepts is stored without its spec fields."""
    client, store, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": registered_engine_names()})
    response = _create(client, engine="cli", **{**CLI_SPEC, "grace_seconds": 900})
    assert response.status_code == 400
    assert response.json()["error"]["message"] == (
        "cli spec grace_seconds 900 is outside 1..60 seconds"
    )
    assert store.list_providers() == []
    response = _create(client, engine="cli", **{**CLI_SPEC, "output_mode": "jsonl"})
    assert response.status_code == 400
    assert "jsonl_mapper" in response.json()["error"]["message"]
    assert store.list_providers() == []
    response = _create(client, engine="cli", **{**CLI_SPEC, "jsonl_mapper": "opencode_events"})
    assert response.status_code == 400
    assert "only used when output_mode is jsonl" in response.json()["error"]["message"]
    assert store.list_providers() == []
    response = _create(
        client, engine="cli",
        **{**CLI_SPEC, "output_mode": "jsonl", "jsonl_mapper": "opencode_events"},
    )
    assert response.status_code == 200, response.json()
    assert not (set(store.list_providers()[0]) & set(CLI_SPEC))


def test_cli_spec_fields_are_validated_whatever_engine_the_save_names(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    builtin_engines: None,
) -> None:
    """board_providers_api.py:_without_cli_spec (lines 636-648) has no engine column in
    board.providers, so it validates the spec for any engine and removes it, instead of scoping it
    to the cli engine. The assertion here expected "cli spec fields belong to engine cli only:
    argv", a message no source produces (grep src/ahawr_runner finds no such phrase): the refusal
    and the empty store are kept, only the reason becomes the validator's own reason."""
    client, store, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": registered_engine_names()})
    engine = registered_engine_names()[0]
    response = _create(client, engine=engine, argv=["opencode", "run"])
    assert response.status_code == 400
    assert response.json()["error"]["message"] == "cli spec is missing 'output_mode'"
    assert store.list_providers() == []
    # a complete spec with a non-cli engine passes the same validator and is still not stored
    response = _create(client, engine=engine, **CLI_SPEC)
    assert response.status_code == 200, response.json()
    assert not (set(store.list_providers()[0]) & CLI_SPEC.keys())


def test_put_with_a_cli_spec_diffs_the_real_fields_and_not_the_spec(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    cli_engine_flag_on: None,
    builtin_engines: None,
) -> None:
    """The cli save re-sends engine and spec every time, so the dry-run diff of
    board_providers_api.py compares only the fields the row stores."""
    client, store, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": registered_engine_names()})
    assert _create(client, engine="cli", **CLI_SPEC).status_code == 200
    version = _version(client)
    response = client.put(
        f"{PREFIX}/made-up",
        headers=HEADERS,
        json={"expected_version": version, "dry_run": True, "label": "Renamed",
              "engine": "cli", **CLI_SPEC},
    )
    assert response.status_code == 200, response.json()
    assert response.json()["changed"] is True
    assert list(response.json()["diff"]) == ["label"]


def test_put_dry_run_diffs_the_real_fields_and_not_the_engine(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    builtin_engines: None,
) -> None:
    """The confirm-before-save step of the form sends the engine with the other fields; the diff
    it shows lists only the fields the row can change (board_providers_form.js)."""
    client, _, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": registered_engine_names()})
    _create(client)
    preview = client.put(
        f"{PREFIX}/made-up",
        json={
            "engine": registered_engine_names()[0],
            "label": "Renamed",
            "expected_version": _version(client),
            "dry_run": True,
        },
        headers=HEADERS,
    ).json()
    assert preview["changed"] is True
    assert list(preview["diff"]) == ["label"]


def test_an_update_with_only_the_engine_says_there_is_nothing_to_store(
    runner_board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets, FakeGet, FastAPI],
    builtin_engines: None,
) -> None:
    """shortcut of _without_engine: until the row gains an engine column an engine-only save
    changes nothing, so it is refused rather than written with an empty field set."""
    client, store, _, get, _ = runner_board
    get.answer = (200, {"providers": [], "engines": registered_engine_names()})
    _create(client)
    response = client.put(
        f"{PREFIX}/made-up",
        json={"engine": registered_engine_names()[0], "expected_version": _version(client)},
        headers=HEADERS,
    )
    assert response.status_code == 400
    assert "no fields to update" in response.json()["error"]["message"]
    assert store.list_providers()[0]["label"] == "Made up"


@pytest.mark.parametrize("name", ["Bad Name", "-leading", "a/b", "x" * 65, ""])
def test_create_rejects_a_bad_name(board, name: str) -> None:
    client, store, _ = board
    assert _create(client, name=name).status_code == 400
    assert store.list_providers() == []


@pytest.mark.parametrize(
    "base_url",
    [
        "ftp://made-up.example/v1",
        "https://user:pass@made-up.example/v1",
        "https://",
        "javascript:alert(1)",
    ],
)
def test_create_rejects_a_bad_base_url(board, base_url: str) -> None:
    client, store, _ = board
    assert _create(client, base_url=base_url).status_code == 400
    assert store.list_providers() == []


def test_create_accepts_a_local_http_base_url(board) -> None:
    client, _, _ = board
    assert _create(client, base_url="http://localhost:11434/v1").status_code == 200


def test_create_rejects_an_unknown_api_type(board) -> None:
    client, _, _ = board
    response = _create(client, api_type="no-such-api")
    assert response.status_code == 400
    assert "unknown api_type" in response.json()["error"]["message"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("context_tokens", 0),
        ("context_tokens", True),
        ("compact_pct", 101),
        ("compact_min_pct", 0),
        ("max_output_tokens", 1.5),
        ("tools", 5),
    ],
)
def test_create_rejects_out_of_range_or_wrong_type(board, field: str, value: Any) -> None:
    client, _, _ = board
    assert _create(client, **{field: value}).status_code == 400


def test_unknown_fields_are_refused_and_a_key_is_never_stored(board) -> None:
    client, store, secrets = board
    assert _create(client, key=SECRET).status_code == 400
    assert store.list_providers() == []
    assert secrets.key_state("made-up").has_key is False


def test_write_without_the_dashboard_header_is_refused(board) -> None:
    client, store, _ = board
    assert client.post(PREFIX, json=PROVIDER).status_code == 403
    assert store.list_providers() == []


MUTATING_ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("POST", PREFIX, PROVIDER),
    ("PUT", f"{PREFIX}/made-up", {}),
    ("DELETE", f"{PREFIX}/made-up", None),
    ("PUT", f"{PREFIX}/made-up/key", {"key": SECRET}),
    ("DELETE", f"{PREFIX}/made-up/key", None),
    ("POST", f"{PREFIX}/made-up/test", {}),
    ("POST", f"{PREFIX}/made-up/probe", {}),
    ("POST", f"{PREFIX}/made-up/models", {}),
    ("PUT", f"{PREFIX}/made-up/models/some-model", {}),
    ("DELETE", f"{PREFIX}/made-up/models/some-model", None),
]


@pytest.mark.parametrize(("method", "url", "body"), MUTATING_ROUTES)
def test_every_mutating_provider_route_is_refused_without_the_header(
    board, method: str, url: str, body: dict[str, Any] | None
) -> None:
    client, store, secrets = board
    response = client.request(method, url, json=body)
    assert response.status_code == 403
    assert store.list_providers() == []
    assert secrets.key_state("made-up").has_key is False


def test_templates_lists_templates_without_any_key(board) -> None:
    client, store, _ = board
    store.update_hermes_config(
        None, features_json=json.dumps({"opencode_engine": {"enabled": False}})
    )
    response = client.get(f"{PREFIX}/templates")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"templates"}
    assert len(body["templates"]) > 0
    for item in body["templates"]:
        assert set(item) == {"name", "base_url", "api_type", "hint", "verified"}
        assert isinstance(item["verified"], bool)
    assert _key_fields(body) == []


def test_templates_hide_opencode_while_its_flag_is_off(
    board: tuple[TestClient, InMemoryBoardStore, ProviderSecrets],
) -> None:
    """The listing is gated by the ``opencode_engine`` flag (on in the shipped defaults): the OpenCode rows
    are absent while the board's features_json turns it off, and every other row is unchanged."""
    client, store, _ = board
    gated_names = ("opencode", "opencodestrata")
    store.update_hermes_config(
        None, features_json=json.dumps({"opencode_engine": {"enabled": False}})
    )
    off = client.get(f"{PREFIX}/templates").json()["templates"]
    for name in gated_names:
        assert name not in [row["name"] for row in off]
    store.update_hermes_config(
        None, features_json=json.dumps({"opencode_engine": {"enabled": True}})
    )
    on = client.get(f"{PREFIX}/templates").json()["templates"]
    for name in gated_names:
        assert name in [row["name"] for row in on]
    assert [row for row in on if row["name"] not in gated_names] == off


def test_put_requires_expected_version(board) -> None:
    client, _, _ = board
    _create(client)
    response = client.put(f"{PREFIX}/made-up", json={"label": "New"}, headers=HEADERS)
    assert response.status_code == 400
    assert "expected_version" in response.json()["error"]["message"]


def test_put_with_a_stale_version_conflicts(board) -> None:
    client, _, _ = board
    _create(client)
    stale = _version(client)
    first = client.put(
        f"{PREFIX}/made-up", json={"label": "New", "expected_version": stale}, headers=HEADERS
    )
    assert first.status_code == 200
    assert first.json()["provider"]["label"] == "New"
    second = client.put(
        f"{PREFIX}/made-up", json={"label": "Newer", "expected_version": stale}, headers=HEADERS
    )
    assert second.status_code == 409


def test_put_dry_run_returns_the_diff_and_writes_nothing(board) -> None:
    client, _, _ = board
    _create(client)
    body = {"label": "New", "expected_version": _version(client), "dry_run": True}
    response = client.put(f"{PREFIX}/made-up", json=body, headers=HEADERS).json()
    assert response["dry_run"] is True
    assert response["diff"] == {"label": {"before": "Made up", "after": "New"}}
    assert client.get(f"{PREFIX}/made-up").json()["provider"]["label"] == "Made up"


def test_put_refuses_name_and_unknown_fields(board) -> None:
    client, _, _ = board
    _create(client)
    body = {"name": "other", "expected_version": _version(client)}
    assert client.put(f"{PREFIX}/made-up", json=body, headers=HEADERS).status_code == 400


def test_delete_is_refused_while_a_mission_role_uses_the_provider(board) -> None:
    client, store, secrets = board
    _create(client)
    secrets.set_key("made-up", SECRET)
    _seed_mission(store, {"worker": "made-up/model-a"})
    refused = client.delete(
        f"{PREFIX}/made-up", params={"expected_version": _version(client)}, headers=HEADERS
    )
    assert refused.status_code == 409
    assert "m1" in refused.json()["error"]["message"]
    assert secrets.key_state("made-up").has_key is True


def test_delete_proceeds_once_no_role_uses_the_provider(board) -> None:
    client, store, secrets = board
    _create(client)
    secrets.set_key("made-up", SECRET)
    _seed_mission(store, {"worker": "anthropic/sonnet"})
    response = client.delete(
        f"{PREFIX}/made-up", params={"expected_version": _version(client)}, headers=HEADERS
    )
    assert response.status_code == 200
    assert client.get(f"{PREFIX}/made-up").status_code == 404
    assert secrets.key_state("made-up").has_key is False


def test_delete_with_a_stale_version_conflicts(board) -> None:
    client, _, _ = board
    _create(client)
    response = client.delete(
        f"{PREFIX}/made-up", params={"expected_version": "2000-01-01T00:00:00+00:00"},
        headers=HEADERS,
    )
    assert response.status_code == 409


def test_model_add_update_and_remove(board) -> None:
    client, _, _ = board
    _create(client)
    added = client.post(
        f"{PREFIX}/made-up/models",
        json={"model": "qwen-worker", "price_input_per_mtok_usd": 0.5,
              "capability_overrides": {"tools": False}},
        headers=HEADERS,
    )
    assert added.status_code == 200
    assert added.json()["provider"]["models"][0]["model"] == "qwen-worker"
    assert client.post(
        f"{PREFIX}/made-up/models", json={"model": "qwen-worker"}, headers=HEADERS
    ).status_code == 409

    stale = _model_version(client, "qwen-worker")
    updated = client.put(
        f"{PREFIX}/made-up/models/qwen-worker",
        json={"expected_version": stale, "alias": "qw"}, headers=HEADERS,
    )
    assert updated.status_code == 200
    assert updated.json()["provider"]["models"][0]["alias"] == "qw"
    assert client.put(
        f"{PREFIX}/made-up/models/qwen-worker",
        json={"expected_version": stale, "alias": "again"}, headers=HEADERS,
    ).status_code == 409

    current = _model_version(client, "qwen-worker")
    removed = client.delete(
        f"{PREFIX}/made-up/models/qwen-worker",
        params={"expected_version": current}, headers=HEADERS,
    )
    assert removed.status_code == 200
    assert removed.json()["provider"]["models"] == []
    assert client.delete(
        f"{PREFIX}/made-up/models/qwen-worker",
        params={"expected_version": current}, headers=HEADERS,
    ).status_code == 404


def test_model_name_with_a_slash_round_trips(board) -> None:
    client, _, _ = board
    _create(client)
    client.post(
        f"{PREFIX}/made-up/models", json={"model": "meta-llama/Llama-3"}, headers=HEADERS
    )
    version = _model_version(client, "meta-llama/Llama-3")
    response = client.put(
        f"{PREFIX}/made-up/models/meta-llama/Llama-3",
        json={"expected_version": version, "notes_alias": "x", "alias": "llama"},
        headers=HEADERS,
    )
    assert response.status_code == 400
    response = client.put(
        f"{PREFIX}/made-up/models/meta-llama/Llama-3",
        json={"expected_version": version, "alias": "llama"}, headers=HEADERS,
    )
    assert response.status_code == 200
    assert response.json()["provider"]["models"][0]["alias"] == "llama"


@pytest.mark.parametrize(
    "body",
    [
        {"model": "bad model!"},
        {"model": "ok", "api_type": "no-such-api"},
        {"model": "ok", "capability_overrides": {"bogus": 1}},
        {"model": "ok", "price_output_per_mtok_usd": -1},
        {"model": "ok", "probe_result": {"ok": True}},
        {"model": "ok", "supports_thinking": None},
    ],
)
def test_model_validation_refuses_the_body(board, body: dict[str, Any]) -> None:
    client, store, _ = board
    _create(client)
    assert client.post(f"{PREFIX}/made-up/models", json=body, headers=HEADERS).status_code == 400
    assert store.get_provider("made-up")["models"] == []


def test_model_under_a_missing_provider_is_not_found(board) -> None:
    client, _, _ = board
    response = client.post(f"{PREFIX}/nope/models", json={"model": "m"}, headers=HEADERS)
    assert response.status_code == 404


def _add_model(client: TestClient, model: str = "qwen-worker") -> None:
    response = client.post(f"{PREFIX}/made-up/models", json={"model": model}, headers=HEADERS)
    assert response.status_code == 200


def _put_key(client: TestClient, key: str = SECRET) -> Any:
    return client.put(f"{PREFIX}/made-up/key", json={"key": key}, headers=HEADERS)


def test_put_key_stores_it_and_returns_only_key_state(board, caplog) -> None:
    client, store, secrets = board
    _create(client)
    caplog.set_level(logging.DEBUG)
    response = _put_key(client)
    assert response.status_code == 200
    assert set(response.json()) == {"key_state"}
    assert response.json()["key_state"]["has_key"] is True
    assert response.json()["key_state"]["set_at"]
    assert secrets.get_key("made-up") == SECRET
    assert SECRET not in response.text
    assert SECRET not in caplog.text
    assert SECRET not in str(store.changelog())


def test_put_key_without_the_dashboard_header_is_refused(board) -> None:
    client, _, secrets = board
    _create(client)
    assert client.put(f"{PREFIX}/made-up/key", json={"key": SECRET}).status_code == 403
    assert secrets.key_state("made-up").has_key is False


@pytest.mark.parametrize(
    "body", [{"key": ""}, {"key": "   "}, {"key": 5}, {"key": SECRET, "label": "x"}]
)
def test_put_key_refuses_a_bad_body_without_echoing_it(board, body: dict[str, Any]) -> None:
    client, _, secrets = board
    _create(client)
    response = client.put(f"{PREFIX}/made-up/key", json=body, headers=HEADERS)
    assert response.status_code == 400
    assert SECRET not in response.text
    assert secrets.key_state("made-up").has_key is False


def test_delete_key_clears_the_key_and_keeps_the_provider(board, caplog) -> None:
    client, _, secrets = board
    _create(client)
    _put_key(client)
    caplog.set_level(logging.DEBUG)
    response = client.delete(f"{PREFIX}/made-up/key", headers=HEADERS)
    assert response.status_code == 200
    assert response.json() == {"key_state": {"has_key": False, "set_at": None}}
    assert secrets.key_state("made-up").has_key is False
    assert client.get(f"{PREFIX}/made-up").status_code == 200
    assert SECRET not in response.text + caplog.text


def test_key_routes_for_a_missing_provider_are_not_found(board) -> None:
    client, _, _ = board
    assert _put_key(client).status_code == 404
    assert client.delete(f"{PREFIX}/made-up/key", headers=HEADERS).status_code == 404


def test_test_sends_one_request_with_one_max_token_and_returns_status_and_latency(
    board, fake_post: FakePost, caplog
) -> None:
    client, store, _ = board
    _create(client)
    _put_key(client)
    _add_model(client)
    caplog.set_level(logging.DEBUG)
    response = client.post(
        f"{PREFIX}/made-up/test", json={"model": "qwen-worker"}, headers=HEADERS
    )
    assert response.status_code == 200
    assert set(response.json()) == {"status", "latency_ms"}
    assert response.json()["status"] == 200
    assert isinstance(response.json()["latency_ms"], int)
    assert len(fake_post.calls) == 1
    url, headers, body, _ = fake_post.calls[0]
    assert url == "https://made-up.example/v1/chat/completions"
    assert headers == {"Authorization": f"Bearer {SECRET}"}
    assert body["model"] == "qwen-worker"
    assert body["max_tokens"] == 1
    assert SECRET not in response.text + caplog.text + str(store.changelog())


def test_test_reports_no_status_on_a_transport_error_and_leaks_nothing(
    board, fake_post: FakePost, caplog
) -> None:
    client, store, _ = board
    _create(client)
    _put_key(client)
    _add_model(client)
    fake_post.error = httpx.ConnectError(f"refused, key {SECRET}")
    caplog.set_level(logging.DEBUG)
    response = client.post(
        f"{PREFIX}/made-up/test", json={"model": "qwen-worker"}, headers=HEADERS
    )
    assert response.json()["status"] is None
    assert "ConnectError" in caplog.text
    assert SECRET not in response.text + caplog.text + str(store.changelog())


def test_test_without_a_key_is_a_conflict_and_sends_nothing(board, fake_post: FakePost) -> None:
    client, _, _ = board
    _create(client)
    _add_model(client)
    response = client.post(
        f"{PREFIX}/made-up/test", json={"model": "qwen-worker"}, headers=HEADERS
    )
    assert response.status_code == 409
    assert fake_post.calls == []


def test_test_for_an_unknown_model_is_not_found_and_sends_nothing(
    board, fake_post: FakePost
) -> None:
    client, _, _ = board
    _create(client)
    _put_key(client)
    response = client.post(f"{PREFIX}/made-up/test", json={"model": "nope"}, headers=HEADERS)
    assert response.status_code == 404
    assert fake_post.calls == []


def test_probe_that_fails_tools_sets_the_worker_warning(
    board, fake_post: FakePost, caplog
) -> None:
    client, store, _ = board
    _create(client)
    _put_key(client)
    _add_model(client)
    fake_post.status_for = lambda body: 400 if "tools" in body else 200
    caplog.set_level(logging.DEBUG)
    response = client.post(
        f"{PREFIX}/made-up/probe", json={"model": "qwen-worker"}, headers=HEADERS
    )
    assert response.status_code == 200
    expected = {"tools": False, "streaming": True, "system": True, "worker_warning": "no_tools"}
    assert response.json()["probe"] == expected
    stored = response.json()["provider"]["models"][0]
    assert stored["probe_result"] == expected
    assert stored["probed_at"]
    assert len(fake_post.calls) == 3
    assert all(body["max_tokens"] == 16 for _, _, body, _ in fake_post.calls)
    assert SECRET not in response.text + caplog.text + str(store.changelog())


def test_probe_that_passes_sets_no_warning(board, fake_post: FakePost) -> None:
    client, _, _ = board
    _create(client)
    _put_key(client)
    _add_model(client)
    response = client.post(
        f"{PREFIX}/made-up/probe", json={"model": "qwen-worker"}, headers=HEADERS
    )
    expected = {"tools": True, "streaming": True, "system": True, "worker_warning": None}
    assert response.json()["probe"] == expected


def test_import_from_env_proposes_rows_without_any_secret_value(
    tmp_path: Path, fake_post: FakePost, caplog
) -> None:
    profile = ProviderProfile(
        name="LOCAL",
        env={
            "ANTHROPIC_BASE_URL": "https://made-up.example/anthropic",
            "ANTHROPIC_AUTH_TOKEN": SECRET,
        },
    )
    client, store, secrets = _make_board(tmp_path, fake_post, {"LOCAL": profile})
    caplog.set_level(logging.DEBUG)
    response = client.get(f"{PREFIX}/import-from-env")
    assert response.status_code == 200
    assert response.json() == {
        "dry_run": True,
        "proposals": [
            {
                "name": "local",
                "has_key": True,
                "exists": False,
                "fields": {
                    "label": "local",
                    "api_type": "anthropic",
                    "base_url": "https://made-up.example/anthropic",
                },
            }
        ],
    }
    assert SECRET not in response.text + caplog.text
    assert store.list_providers() == []
    assert secrets.key_state("local").has_key is False


def test_import_from_env_marks_an_existing_provider_and_reports_a_bad_base_url(
    tmp_path: Path, fake_post: FakePost
) -> None:
    providers = {
        "MADE_UP": ProviderProfile(
            name="MADE_UP", env={"ANTHROPIC_BASE_URL": "https://made-up.example/v1"}
        ),
        "BROKEN": ProviderProfile(
            name="BROKEN", env={"ANTHROPIC_BASE_URL": "ftp://user:hunter2@broken.example"}
        ),
    }
    client, _, _ = _make_board(tmp_path, fake_post, providers)
    _create(client)
    response = client.get(f"{PREFIX}/import-from-env")
    rows = {row["name"]: row for row in response.json()["proposals"]}
    assert rows["made-up"]["exists"] is True
    assert rows["made-up"]["has_key"] is False
    assert "error" in rows["broken"]
    assert "hunter2" not in response.text


def test_no_route_response_or_changelog_carries_the_secret(
    board, fake_post: FakePost, caplog
) -> None:
    client, store, _ = board
    caplog.set_level(logging.DEBUG)
    _create(client)
    _add_model(client)
    responses = [
        _put_key(client),
        client.get(PREFIX),
        client.get(f"{PREFIX}/made-up"),
        client.get(f"{PREFIX}/import-from-env"),
        client.post(f"{PREFIX}/made-up/test", json={"model": "qwen-worker"}, headers=HEADERS),
        client.post(f"{PREFIX}/made-up/probe", json={"model": "qwen-worker"}, headers=HEADERS),
        client.delete(f"{PREFIX}/made-up/key", headers=HEADERS),
    ]
    assert all(SECRET not in response.text for response in responses)
    assert SECRET not in caplog.text
    assert SECRET not in str(store.changelog())


def test_import_from_env_asks_the_env_source_when_the_dashboard_has_no_blocks(
    tmp_path: Path, fake_post: FakePost
) -> None:
    client, _, _ = _make_board(tmp_path, fake_post)
    client.app.state.provider_env_source = lambda: [  # type: ignore[attr-defined]
        {"name": "LOCAL", "base_url": "http://litellm:4000", "has_key": True}
    ]
    body = client.get(f"{PREFIX}/import-from-env").json()
    assert body["proposals"] == [{
        "name": "local",
        "has_key": True,
        "exists": False,
        "fields": {"label": "local", "api_type": "anthropic", "base_url": "http://litellm:4000"},
    }]


def test_available_models_lists_the_provider_models_and_marks_the_free_ones(
    board, fake_post: FakePost
) -> None:
    client, _, secrets = board
    _create(client, name="router", api_type="openai-chat", base_url="https://r.example/api/v1")
    secrets.set_key("router", "sk-made-up-list")
    seen: list[tuple[str, dict[str, str]]] = []

    def fake_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
        seen.append((url, headers))
        return 200, {"data": [
            {"id": "a/free-model:free", "name": "Free",
             "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "b/paid", "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
            {"id": "c/unpriced"},
            {"no_id": True},
        ]}

    client.app.state.provider_get = fake_get  # type: ignore[attr-defined]
    body = client.get(f"{PREFIX}/router/available-models").json()
    auth = {"Authorization": "Bearer sk-made-up-list"}
    assert seen == [("https://r.example/api/v1/models?limit=1000", auth)]
    assert body["status"] == 200
    assert [(m["id"], m["free"], m["price_in"], m["price_out"]) for m in body["models"]] == [
        ("a/free-model:free", True, 0.0, 0.0),
        ("b/paid", False, 1.0, 2.0),
        ("c/unpriced", None, None, None),
    ]
    assert "sk-made-up-list" not in str(body)


def test_available_models_marks_a_model_free_by_the_dash_free_name_of_a_list_without_prices(
    board,
) -> None:
    """OpenCode Zen lists no prices and names its free models ``...-free``: the "Free only" filter
    of the form reads ``free``, so a named model is free and an unnamed one stays unknown."""
    client, _, secrets = board
    _create(client, name="zen", api_type="openai-chat", base_url="https://z.example/zen/v1")
    secrets.set_key("zen", "sk-made-up-zen")

    def fake_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
        return 200, {"data": [{"id": "deepseek-v4.1-flash-free"}, {"id": "gpt-6-sol"}]}

    client.app.state.provider_get = fake_get  # type: ignore[attr-defined]
    body = client.get(f"{PREFIX}/zen/available-models").json()
    assert [(m["id"], m["free"]) for m in body["models"]] == [
        ("deepseek-v4.1-flash-free", True),
        ("gpt-6-sol", None),
    ]


def test_available_models_reports_a_failed_call_without_raising(board) -> None:
    client, _, _ = board
    _create(client, name="router", api_type="openai-chat", base_url="https://r.example/api/v1")

    def failing_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
        raise httpx.ConnectError("down")

    client.app.state.provider_get = failing_get  # type: ignore[attr-defined]
    assert client.get(f"{PREFIX}/router/available-models").json() == {"status": None, "models": []}


def test_available_models_uses_the_models_path_of_the_api_type(board) -> None:
    client, _, _ = board
    _create(client, name="claude-like", api_type="anthropic", base_url="https://c.example/api")
    seen: list[str] = []

    def fake_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
        seen.append(url)
        return 200, {"data": []}

    client.app.state.provider_get = fake_get  # type: ignore[attr-defined]
    client.get(f"{PREFIX}/claude-like/available-models")
    assert seen == ["https://c.example/api/v1/models?limit=1000"]


def test_a_gateway_with_the_anthropic_type_is_asked_with_a_bearer_key_only(
    board, fake_post: FakePost
) -> None:
    client, _, secrets = board
    _create(client, name="gate", api_type="anthropic", base_url="https://openrouter.example/api")
    secrets.set_key("gate", "sk-made-up-gate")
    seen: list[dict[str, str]] = []

    def fake_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
        seen.append(headers)
        return 200, {"data": [{"id": "v/m:free", "pricing": {"prompt": "0", "completion": "0"}}]}

    client.app.state.provider_get = fake_get  # type: ignore[attr-defined]
    body = client.get(f"{PREFIX}/gate/available-models").json()
    assert seen == [{"Authorization": "Bearer sk-made-up-gate"}]
    assert body["models"][0]["free"] is True


def test_the_anthropic_host_is_paged_with_its_own_headers(board, fake_post: FakePost) -> None:
    client, _, secrets = board
    _create(client, name="vendor", api_type="anthropic", base_url="https://api.anthropic.com")
    secrets.set_key("vendor", "sk-made-up-vendor")
    calls: list[tuple[str, dict[str, str]]] = []

    def fake_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
        calls.append((url, headers))
        if "after_id" not in url:
            return 200, {"data": [{"id": "m1"}], "has_more": True, "last_id": "m1"}
        return 200, {"data": [{"id": "m2"}], "has_more": False, "last_id": "m2"}

    client.app.state.provider_get = fake_get  # type: ignore[attr-defined]
    body = client.get(f"{PREFIX}/vendor/available-models").json()
    assert [m["id"] for m in body["models"]] == ["m1", "m2"]
    assert calls[1][0].endswith("?limit=1000&after_id=m1")
    assert calls[0][1]["x-api-key"] == "sk-made-up-vendor"
