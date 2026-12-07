"""GET /v1/providers and POST /v1/providers/reload: the flag-off golden against the env blocks,
the flag-on merge with a database row, the reload picking up a new row, and no secret value in
any response. The engine gates of a provider row: an engine the registry has no adapter for is
refused with its name and the registered engines, and the ``opencode_engine`` and
``cli_engine_enabled`` gates refuse a closed gate with the flag that closed it. Keys are made up."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ahawr_runner.api import create_app
from ahawr_runner.cli_engine import CLI_ENGINE_NAME
from ahawr_runner.cli_engine_spec import CliEngineDisabledError, require_engine_gate
from ahawr_runner.config import DEFAULT_ENGINE, OPENCODE_TEMPLATE_NAMES, Settings, _providers
from ahawr_runner.engine_contract import (
    UnknownEngineError,
    registered_engine_names,
    require_registered_engine,
)
from ahawr_runner.provider_secrets import ProviderSecrets
from ahawr_runner.runs import RunManager

FAKE_ENV = {
    "CLAUDE_RUNNER_PROVIDER_LOCAL__ANTHROPIC_BASE_URL": "http://litellm:4000",
    "CLAUDE_RUNNER_PROVIDER_LOCAL__ANTHROPIC_AUTH_TOKEN": "sk-made-up-env",
    "CLAUDE_RUNNER_PROVIDER_LOCAL__TOOLS": "Bash Read",
    "CLAUDE_RUNNER_PROVIDER_OTHER__ANTHROPIC_BASE_URL": "http://other:4000",
}
DB_KEY = "sk-made-up-db-0001"
GOLDEN_FLAG_OFF = {
    "providers": [
        {
            "name": "LOCAL",
            "api_type": "anthropic",
            "route": "direct",
            "models": [],
            "key_state": {"has_key": True, "set_at": None},
        },
        {
            "name": "OTHER",
            "api_type": "anthropic",
            "route": "direct",
            "models": [],
            "key_state": {"has_key": False, "set_at": None},
        },
    ]
}


class FakeStore:
    def __init__(self, rows: list[dict[str, Any]], stamp: str) -> None:
        self.rows = rows
        self.stamp = stamp
        self.failing_reads = 0

    def providers_updated_at(self) -> str:
        if self.failing_reads > 0:
            self.failing_reads -= 1
            raise RuntimeError("store down")
        return self.stamp

    def list_providers(self) -> list[dict[str, Any]]:
        if self.failing_reads > 0:
            self.failing_reads -= 1
            raise RuntimeError("store down")
        return [dict(row) for row in self.rows]

    def hermes_config(self) -> dict[str, Any]:
        """The fake board has no features_json: create_app reads it at start-up for the
        event_schema_version flag (api.py:_event_schema_enabled)."""
        return {}


def db_row(
    name: str,
    base_url: str,
    api_type: str = "anthropic",
    models: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "enabled": True,
        "base_url": base_url,
        "tools": "",
        "api_type": api_type,
        "models": models or [],
    }


def names(client: TestClient) -> list[str]:
    return [view["name"] for view in client.get("/v1/providers").json()["providers"]]


@pytest.fixture
def flag_off(settings: Settings) -> Iterator[TestClient]:
    # the two engine gates of the fixture are pinned, so the engine answer is gate-stable
    s = replace(
        settings,
        providers=_providers(FAKE_ENV),
        providers_db=False,
        cli_engine_enabled=True,
        opencode_engine=False,
    )
    with TestClient(create_app(s)) as client:
        yield client


@pytest.fixture
def flag_on(settings: Settings, tmp_path: Path) -> Iterator[tuple[TestClient, FakeStore]]:
    secrets_file = tmp_path / "provider-secrets.json"
    ProviderSecrets(secrets_file).set_key("acme", DB_KEY)
    store = FakeStore([db_row("acme", "http://acme:4000")], stamp="s1")
    s = replace(
        settings,
        providers=_providers(FAKE_ENV),
        providers_db=True,
        secrets_file=secrets_file,
    )
    app = create_app(s)
    app.state.board_store = store
    with TestClient(app) as client:
        yield client, store


@pytest.fixture
def flag_on_openai(settings: Settings, tmp_path: Path) -> Iterator[tuple[TestClient, FakeStore]]:
    secrets_file = tmp_path / "provider-secrets.json"
    ProviderSecrets(secrets_file).set_key("acme", DB_KEY)
    row = db_row(
        "acme",
        "http://acme:4000",
        api_type="openai-chat",
        models=[{"model": "chat-model-1"}],
    )
    store = FakeStore([row], stamp="s1")
    s = replace(
        settings,
        providers=_providers(FAKE_ENV),
        providers_db=True,
        secrets_file=secrets_file,
    )
    app = create_app(s)
    app.state.board_store = store
    with TestClient(app) as client:
        yield client, store


@pytest.fixture
def flag_on_failing_store(
    settings: Settings, tmp_path: Path
) -> Iterator[tuple[TestClient, FakeStore]]:
    secrets_file = tmp_path / "provider-secrets.json"
    ProviderSecrets(secrets_file).set_key("acme", DB_KEY)
    store = FakeStore([db_row("acme", "http://acme:4000")], stamp="s1")
    store.failing_reads = 2  # both the stamp read and the list read raise at startup
    s = replace(
        settings,
        providers=_providers(FAKE_ENV),
        providers_db=True,
        secrets_file=secrets_file,
    )
    app = create_app(s)
    app.state.board_store = store
    with TestClient(app) as client:
        yield client, store


def test_flag_off_matches_the_golden(flag_off: TestClient) -> None:
    response = flag_off.get("/v1/providers")
    assert response.status_code == 200
    # the engine list comes from the registry, which other tests put stub engines into,
    # so the golden pins the provider fields and the engine list is read live
    body = response.json()
    assert body["providers"] == GOLDEN_FLAG_OFF["providers"]
    # the fixture pins the OpenCode gate closed, so the answer is the registry minus its names
    assert body["engines"] == [
        name for name in registered_engine_names() if name not in OPENCODE_TEMPLATE_NAMES
    ], body["engines"]


def test_the_provider_answer_lists_the_registered_engines(flag_off: TestClient) -> None:
    body = flag_off.get("/v1/providers").json()
    assert set(body) == {"providers", "engines"}
    assert body["engines"] == sorted(body["engines"])
    assert "codex" in body["engines"]


def test_a_runner_with_the_claude_gate_off_leaves_claude_out_of_the_engine_list(
    flag_off: TestClient,
) -> None:
    """create_app registers the built-in adapters (api.py, engine_builtins.py): while
    ``settings.claude_engine_enabled`` is off the claude adapter is not registered, so the runner
    cannot offer it to a provider save."""
    engines = flag_off.get("/v1/providers").json()["engines"]
    assert "claude" not in engines, engines
    assert "hermes" in engines, engines


def test_the_engine_list_holds_the_opencode_names_only_while_its_gate_is_open(
    settings: Settings,
) -> None:
    """The registry registers the OpenCode names as soon as the cli adapter they ride on is
    registered (engine_builtins.py:88), so only the ``opencode_engine`` flag can keep them out
    of the answer: with the cli gate open and the OpenCode gate closed the runner names the
    cli engine and not the OpenCode names, and with both gates open it names both
    (docs/opencode-cli.md, "The two gates and their truth table")."""
    closed = replace(settings, cli_engine_enabled=True, opencode_engine=False)
    with TestClient(create_app(closed)) as client:
        engines = client.get("/v1/providers").json()["engines"]
        assert CLI_ENGINE_NAME in engines, engines
        assert not [name for name in OPENCODE_TEMPLATE_NAMES if name in engines], engines
    with TestClient(create_app(replace(closed, opencode_engine=True))) as client:
        engines = client.get("/v1/providers").json()["engines"]
        assert sorted(engines) == engines, engines
        for name in OPENCODE_TEMPLATE_NAMES:
            assert name in engines, engines


def test_flag_off_reload_keeps_the_env_list_and_adds_the_engine_list(flag_off: TestClient) -> None:
    response = flag_off.post("/v1/providers/reload")
    assert response.status_code == 200
    assert response.json()["providers"] == GOLDEN_FLAG_OFF["providers"]
    assert response.json()["engines"] == [
        name for name in registered_engine_names() if name not in OPENCODE_TEMPLATE_NAMES
    ], response.json()["engines"]
    assert flag_off.get("/v1/providers").json()["providers"] == GOLDEN_FLAG_OFF["providers"]


def test_responses_contain_no_secret_value(flag_off: TestClient) -> None:
    assert "sk-made-up-env" not in flag_off.get("/v1/providers").text


def test_flag_on_merges_the_database_row_without_its_key(
    flag_on: tuple[TestClient, FakeStore],
) -> None:
    client, _ = flag_on
    body = client.get("/v1/providers").json()
    assert sorted(view["name"] for view in body["providers"]) == ["ACME", "LOCAL", "OTHER"]
    acme = next(view for view in body["providers"] if view["name"] == "ACME")
    assert acme["key_state"]["has_key"] is True
    assert acme["key_state"]["set_at"] is not None
    assert acme["api_type"] == "anthropic"
    assert acme["models"] == []
    assert DB_KEY not in client.get("/v1/providers").text
    assert "sk-made-up-env" not in client.get("/v1/providers").text


def test_reload_picks_up_a_new_row(flag_on: tuple[TestClient, FakeStore]) -> None:
    client, store = flag_on
    assert "BETA" not in names(client)
    store.rows.append(db_row("beta", "http://beta:4000"))
    store.stamp = "s2"
    response = client.post("/v1/providers/reload")
    assert response.status_code == 200
    assert "BETA" in names(client)
    assert "BETA" in names(client)


def test_flag_on_openai_row_reports_route_models_and_key(
    flag_on_openai: tuple[TestClient, FakeStore],
) -> None:
    client, _ = flag_on_openai
    body = client.get("/v1/providers").json()
    acme = next(view for view in body["providers"] if view["name"] == "ACME")
    assert acme["api_type"] == "openai-chat"
    assert acme["route"] == "litellm"
    assert acme["models"] == ["chat-model-1"]
    assert acme["key_state"]["has_key"] is True
    assert acme["key_state"]["set_at"] is not None
    assert DB_KEY not in client.get("/v1/providers").text


def test_flag_on_failing_store_starts_with_the_env_list(
    flag_on_failing_store: tuple[TestClient, FakeStore],
) -> None:
    client, _ = flag_on_failing_store
    response = client.get("/v1/providers")
    assert response.status_code == 200
    assert response.json()["providers"] == GOLDEN_FLAG_OFF["providers"]


def test_env_proposals_list_the_env_blocks_without_key_values(flag_off: TestClient) -> None:
    rows = flag_off.get("/v1/providers/env-proposals").json()["providers"]
    assert rows
    assert all(set(row) == {"name", "base_url", "has_key"} for row in rows)
    assert "sk-made-up-env" not in str(rows)


@pytest.fixture(params=((True, False), (False, True), (True, True)))
def engine_gate_runner(
    settings: Settings, tmp_path: Path, request: pytest.FixtureRequest
) -> Iterator[RunManager]:
    """A runner whose Settings carry the two engine gates of cli_engine_spec.py, parametrized as
    (cli_engine_enabled, opencode_engine), with one provider row naming the OpenCode engine and
    one naming an engine the registry has an adapter for today."""
    cli_engine_enabled, opencode_engine = request.param
    s = replace(
        settings,
        providers=_providers(FAKE_ENV),
        providers_db=True,
        secrets_file=tmp_path / "provider-secrets.json",
        cli_engine_enabled=cli_engine_enabled,
        opencode_engine=opencode_engine,
    )
    rows = [
        db_row("codes", "http://codes:4000") | {"engine": "opencode"},
        db_row("plain", "http://plain:4000") | {"engine": "codex"},
    ]
    app = create_app(s)
    app.state.board_store = FakeStore(rows, "s1")
    with TestClient(app) as client:
        # the app start-up proves the rows reached the registry, as the old fixture asserted
        assert "CODES" in names(client)
        yield app.state.manager


@pytest.fixture
def unregistered_engine_runner(
    settings: Settings, tmp_path: Path
) -> Iterator[RunManager]:
    """A board with the ``cli_engine_enabled`` gate on and one provider row whose engine name
    the registry does not have."""
    s = replace(
        settings,
        providers=_providers(FAKE_ENV),
        providers_db=True,
        secrets_file=tmp_path / "provider-secrets.json",
        cli_engine_enabled=True,
    )
    rows = [db_row("odd", "http://odd:4000") | {"engine": "nope"}]
    app = create_app(s)
    app.state.board_store = FakeStore(rows, "s1")
    with TestClient(app):
        yield app.state.manager


def test_a_saved_provider_naming_an_unregistered_engine_is_refused_with_the_names(
    unregistered_engine_runner: RunManager,
) -> None:
    """Why the refusal is asserted at the engine boundary and not at the store read, with the
    same assertions: the provider store gates no engine names (provider_registry.py:107-109,
    "the registry gates no engine names, it only reads the identity it can run"), so a row whose
    engine the registry has no adapter for falls back to the default engine, and the refusal of
    that engine name lives where a save or a run reads it: require_registered_engine, which names
    the engine and lists every registered engine."""
    manager = unregistered_engine_runner
    assert manager.extra_provider is not None, "create_app wires the board rows into the manager"
    profile = manager.extra_provider("odd")
    assert profile is not None, "the row is loaded as a provider even with an unknown engine"
    assert profile.engine == DEFAULT_ENGINE, (
        "an engine name the registry has no identity for is not an engine the run can bind"
    )
    with pytest.raises(UnknownEngineError) as raised:
        require_registered_engine("nope")
    assert "nope" in str(raised.value)
    assert "registered engines" in str(raised.value)
    for name in registered_engine_names():
        assert name in str(raised.value)


def test_the_opencode_engine_is_refused_while_either_of_its_two_gates_is_off(
    engine_gate_runner: RunManager,
) -> None:
    """The OpenCode row rides the cli engine (provider_registry.py), so both gates must be open
    for it: the refusal names the engine and the flag that closed it, with the gate names of
    cli_engine_spec.py; with both gates open the row resolves to the cli engine of its template
    row and the gate passes."""
    settings = engine_gate_runner.settings
    manager = engine_gate_runner
    assert manager.extra_provider is not None, "create_app wires the board rows into the manager"
    profile = manager.extra_provider("codes")
    assert profile is not None, "the OpenCode row is stored as a provider row"
    assert manager.extra_provider("plain") is not None, "the registered engine row is stored too"
    assert profile.engine == CLI_ENGINE_NAME, "the OpenCode row is the cli engine of its template"
    if settings.cli_engine_enabled and settings.opencode_engine:
        require_engine_gate(settings, "opencode", "codes")
        return
    with pytest.raises(CliEngineDisabledError) as raised:
        require_engine_gate(settings, "opencode", "codes")
    assert "opencode engine is disabled" in str(raised.value)
    for flag_name, is_open in (
        ("cli_engine_enabled", settings.cli_engine_enabled),
        ("opencode_engine", settings.opencode_engine),
    ):
        if not is_open:
            assert flag_name in str(raised.value), str(raised.value)
        else:
            assert flag_name not in str(raised.value), str(raised.value)
