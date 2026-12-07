"""ProviderRegistry (ahawr_runner/provider_registry.py): the flag-off golden against the
legacy env parser, the database override, reload on a stamp change, the poll loop's
backoff and error logging, the field-level warning for a bad provider block read from
the store and no warning for a valid one, and secrets kept out of repr and logs.
The ``opencode_engine`` flag of the provider form: the OpenCode template rows it hides, the
row identity it offers, and the cli spec those rows carry. The adapter audit of
docs/dashboard-tab-registry.md: the engine names the registry holds, the task fixture each
engine has, and the event schema the existing consumers still parse unchanged. The cli identity
a provider row resolves to (cli_template_identity) is the engine its profile carries.
Engine names are the contract's business (engine_contract.py), not the registry's:
ProviderRegistry has no engine gate, so every row serves the profile and the view the store
gives it; require_registered_engine is the place that refuses a name the registry has not, and
cli_engine.spec_of_row is the place that validates the spec of a ``cli`` row.
Keys are made up."""

from __future__ import annotations

import importlib
import json
import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner import provider_registry
from ahawr_runner.cli_engine import CLI_ENGINE_FLAG, CLI_ENGINE_NAME, CliEngine, spec_of_row
from ahawr_runner.cli_engine_spec import CliSpec, validate_cli_spec
from ahawr_runner.config import DEFAULT_ENGINE, ENGINES, ProviderProfile, Settings, _providers
from ahawr_runner.contract_schema import EVENT_ENVELOPE_FIELDS, validate_run_event
from ahawr_runner.engine_builtins import (
    BUILTIN_ADAPTERS,
    opencode_engine_adapter,
    register_builtin_engines,
)
from ahawr_runner.engine_contract import (
    UnknownEngineError,
    engine_for,
    registered_engine_names,
    require_registered_engine,
)
from ahawr_runner.engine_events import OTHER
from ahawr_runner.engine_route import CHATGPT_ACCOUNT_URL
from ahawr_runner.events import EVENT_SCHEMA_VERSION
from ahawr_runner.features_config import FEATURE_DEFAULTS
from ahawr_runner.provider_api_types import TEMPLATES_PATH, load_templates
from ahawr_runner.provider_registry import (
    OPENCODE_ENGINE_FLAG,
    OPENCODE_STRATA_TEMPLATE_NAME,
    OPENCODE_TEMPLATE_NAME,
    RELOAD_MAX_BACKOFF_SECONDS,
    ProviderRegistry,
    _profile_from_row,
    available_templates,
    cli_template_identity,
    poll_delay_seconds,
)
from ahawr_runner.provider_secrets import ProviderSecrets
from ahawr_runner.task_list import TaskView
from ahawr_runner.task_list_adapters import (
    claude_task_rows,
    codex_task_rows,
    hermes_task_rows,
    opencode_task_rows,
)

from .test_cli_engine import OPENCODESTRATA
from .test_engine_contract import empty_registry

# pytest resolves a fixture by the parameter name, so the imported fixture gets bound under the
# name these tests take instead of shadowing the import (tests/test_cli_engine.py:58-59).
engine_contract_registry = empty_registry

FAKE_ENV = {
    "CLAUDE_RUNNER_PROVIDER_LOCAL__ANTHROPIC_BASE_URL": "http://litellm:4000",
    "CLAUDE_RUNNER_PROVIDER_LOCAL__ANTHROPIC_AUTH_TOKEN": "sk-made-up-env",
    "CLAUDE_RUNNER_PROVIDER_LOCAL__TOOLS": "Bash Read",
    "CLAUDE_RUNNER_PROVIDER_LOCAL__COMPACT_PCT": "70",
    "CLAUDE_RUNNER_PROVIDER_OTHER__ANTHROPIC_BASE_URL": "http://other:4000",
}
DB_KEY = "sk-made-up-db-0001"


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
        return [dict(row) for row in self.rows]


class UnusedStore:
    def providers_updated_at(self) -> str:
        raise AssertionError("the store must not be read with providers_db off")

    def list_providers(self) -> list[dict[str, Any]]:
        raise AssertionError("the store must not be read with providers_db off")


class StopAfterWaits(threading.Event):
    def __init__(self, waits: int) -> None:
        super().__init__()
        self.delays: list[float | None] = []
        self._left = waits

    def wait(self, timeout: float | None = None) -> bool:
        self.delays.append(timeout)
        self._left -= 1
        if self._left == 0:
            self.set()
        return self.is_set()


def db_row(name: str, **fields: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "name": name,
        "enabled": True,
        "base_url": "",
        "tools": "",
        "compact_pct": None,
        "compact_min_pct": None,
        "max_output_tokens": None,
        "search_first": None,
        "retry_fresh_session": None,
    }
    return {**row, **fields}


#: the cli spec of a saved provider row, in the field names of the provider form
# (provider_api_types.CLI_SPEC_FIELDS): the same spec as the OpenCode template row
VALID_CLI_SPEC: dict[str, Any] = {
    "engine": CLI_ENGINE_NAME,
    "argv": ["opencode", "run", "--model", "{model}", "{prompt_file}"],
    "prompt_pass": "file",
    "resume_flag": "--session {session}",
    "worktree_flag": "-w",
    "stop_signal": "SIGTERM",
    "stop_grace_seconds": 10,
    "exit_codes": {"0": "success", "143": "cancelled"},
    "output_mode": "text",
    "mapper": "opencode",
}


@pytest.fixture
def secrets(tmp_path: Path) -> ProviderSecrets:
    store = ProviderSecrets(tmp_path / "provider-secrets.json")
    store.set_key("local", DB_KEY)
    return store


def test_flag_off_matches_legacy_env_parser(tmp_path: Path, secrets: ProviderSecrets) -> None:
    registry = ProviderRegistry(
        _providers(FAKE_ENV), providers_db=False, store=UnusedStore(), secrets=secrets
    )
    assert registry.profiles() == _providers(FAKE_ENV)
    assert registry.refresh_if_changed() is False
    assert registry.start_polling() is None
    registry.reload()
    assert registry.profiles() == _providers(FAKE_ENV)


def test_database_row_overrides_env_block_of_same_name(secrets: ProviderSecrets) -> None:
    store = FakeStore(
        [
            db_row("local", base_url="http://db:4000", tools="Read", compact_pct=60.0),
            db_row("acme", base_url="http://acme:4000"),
        ],
        stamp="2026-10-26T10:00:00+00:00",
    )
    registry = ProviderRegistry(
        _providers(FAKE_ENV), providers_db=True, store=store, secrets=secrets
    )
    profiles = registry.profiles()
    assert profiles["LOCAL"] == ProviderProfile(
        name="LOCAL",
        env={"ANTHROPIC_BASE_URL": "http://db:4000", "ANTHROPIC_AUTH_TOKEN": DB_KEY},
        tools="Read",
        compact_pct=60.0,
    )
    assert profiles["OTHER"] == _providers(FAKE_ENV)["OTHER"]
    assert profiles["ACME"].env == {"ANTHROPIC_BASE_URL": "http://acme:4000"}


def test_disabled_database_row_is_not_built(secrets: ProviderSecrets) -> None:
    store = FakeStore([db_row("local", enabled=False, base_url="http://db:4000")], stamp="s1")
    registry = ProviderRegistry(
        _providers(FAKE_ENV), providers_db=True, store=store, secrets=secrets
    )
    assert registry.profiles()["LOCAL"] == _providers(FAKE_ENV)["LOCAL"]


def test_invalid_row_is_warned_and_still_loaded(
    secrets: ProviderSecrets, caplog: pytest.LogCaptureFixture
) -> None:
    store = FakeStore(
        [db_row("local", base_url="http://db:4000", COMPACT_MIN_PCT="60-odd")], stamp="s1"
    )
    registry = ProviderRegistry(
        _providers(FAKE_ENV), providers_db=True, store=store, secrets=secrets
    )
    profile = registry.profiles()["LOCAL"]
    assert profile.env == {
        "ANTHROPIC_BASE_URL": "http://db:4000",
        "ANTHROPIC_AUTH_TOKEN": DB_KEY,
    }
    assert profile.compact_min_pct is None
    assert "field compact_min_pct (key COMPACT_MIN_PCT)" in caplog.text
    assert "expected float, got str" in caplog.text
    assert "60-odd" not in caplog.text


def test_a_valid_row_is_read_without_a_warning(
    secrets: ProviderSecrets, caplog: pytest.LogCaptureFixture
) -> None:
    store = FakeStore(
        [db_row("local", base_url="http://db:4000", COMPACT_MIN_PCT=60.5, ENGINE="claude")],
        stamp="s1",
    )
    registry = ProviderRegistry(
        _providers(FAKE_ENV), providers_db=True, store=store, secrets=secrets
    )
    with caplog.at_level(logging.WARNING):
        profile = registry.profiles()["LOCAL"]
    assert profile.env == {
        "ANTHROPIC_BASE_URL": "http://db:4000",
        "ANTHROPIC_AUTH_TOKEN": DB_KEY,
    }
    assert "invalid provider block" not in caplog.text


def test_reload_picks_up_a_stamp_change(secrets: ProviderSecrets) -> None:
    store = FakeStore([db_row("acme", base_url="http://acme:4000")], stamp="s1")
    registry = ProviderRegistry({}, providers_db=True, store=store, secrets=secrets)
    assert registry.refresh_if_changed() is False

    store.rows.append(db_row("beta", base_url="http://beta:4000"))
    store.stamp = "s2"
    assert registry.refresh_if_changed() is True
    assert set(registry.profiles()) == {"ACME", "BETA"}
    assert registry.refresh_if_changed() is False


def test_poll_loop_backs_off_on_store_errors_and_logs_them(
    secrets: ProviderSecrets, caplog: pytest.LogCaptureFixture
) -> None:
    store = FakeStore([], stamp="s1")
    registry = ProviderRegistry({}, providers_db=True, store=store, secrets=secrets)
    store.failing_reads = 2
    stop = StopAfterWaits(waits=3)
    with caplog.at_level(logging.WARNING, logger="ahawr_runner.provider_registry"):
        registry.run_poll_loop(stop)

    assert stop.delays == [60, 120, 30]
    assert caplog.text.count("provider reload failed") == 2
    assert "store down" in caplog.text


def test_poll_delay_is_capped() -> None:
    assert poll_delay_seconds(30, 0) == 30
    assert poll_delay_seconds(30, 1) == 60
    assert poll_delay_seconds(30, 50) == RELOAD_MAX_BACKOFF_SECONDS


def test_secrets_stay_out_of_repr_and_logs(
    secrets: ProviderSecrets, caplog: pytest.LogCaptureFixture
) -> None:
    store = FakeStore([db_row("local", base_url="http://db:4000")], stamp="s1")
    with caplog.at_level(logging.DEBUG):
        registry = ProviderRegistry(
            _providers(FAKE_ENV), providers_db=True, store=store, secrets=secrets
        )
        store.stamp = "s2"
        registry.refresh_if_changed()
        registry.reload()
    assert DB_KEY not in repr(registry)
    assert DB_KEY not in caplog.text
    assert "sk-made-up-env" not in caplog.text


def test_db_profile_serves_database_only_providers_and_leaves_env_blocks_alone(
    secrets: ProviderSecrets,
) -> None:
    store = FakeStore(
        [db_row("local", base_url="http://db:4000"), db_row("acme", base_url="http://acme:4000")],
        stamp="2026-10-26T10:00:00+00:00",
    )
    registry = ProviderRegistry(
        _providers(FAKE_ENV), providers_db=True, store=store, secrets=secrets
    )
    acme = registry.db_profile("acme")
    assert acme is not None and acme.env["ANTHROPIC_BASE_URL"] == "http://acme:4000"
    assert registry.db_profile("local") is None
    assert registry.db_profile("nowhere") is None


def test_a_run_falls_back_to_a_database_provider_only_without_an_env_block() -> None:
    from types import SimpleNamespace

    from ahawr_runner.runs import RunManager

    env_profile = ProviderProfile(name="LOCAL", env={})
    db_profile = ProviderProfile(name="ACME", env={"ANTHROPIC_BASE_URL": "http://acme:4000"})
    manager = SimpleNamespace(
        settings=SimpleNamespace(
            provider=lambda name: env_profile if name == "local" else None,
            hermes_engine_enabled=False,
        ),
        extra_provider=lambda name: db_profile,
    )
    manager._server = lambda name: RunManager._server(manager, name)  # type: ignore[arg-type]
    assert RunManager._provider(manager, "local") is env_profile  # type: ignore[arg-type]
    assert RunManager._provider(manager, "acme") is db_profile  # type: ignore[arg-type]
    assert RunManager._provider(manager, "  ") is None  # type: ignore[arg-type]


def test_stored_context_window_sets_the_autocompact_env() -> None:
    profile = _profile_from_row(
        db_row("strata", base_url="http://strata:8080") | {"context_tokens": 131_072}, None
    )
    assert profile.env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "131072"
    assert profile.env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] == "131072"
    assert 0 < float(profile.env["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"]) < 100


def test_without_a_stored_window_the_env_has_no_window_keys() -> None:
    profile = _profile_from_row(db_row("strata", base_url="http://strata:8080"), None)
    assert "CLAUDE_CODE_MAX_CONTEXT_TOKENS" not in profile.env


def test_available_templates_hide_the_opencode_rows_when_the_flag_is_off() -> None:
    off = available_templates(opencode_engine_enabled=False)
    on = available_templates(opencode_engine_enabled=True)
    # the rows the form offered before this mission, in provider_templates.json order
    assert [row["name"] for row in off] == [
        "openrouter",
        "deepseek",
        "mistral",
        "together",
        "groq",
        "ollama",
        "vllm",
        "llamacpp",
        "azure-openai",
    ]
    # the name of the flag that gates the rows is the constant the registry keeps
    assert OPENCODE_ENGINE_FLAG == "opencode_engine"
    gated_names = (OPENCODE_TEMPLATE_NAME, OPENCODE_STRATA_TEMPLATE_NAME)
    for name in gated_names:
        assert name not in [row["name"] for row in off]
        assert name in [row["name"] for row in on]
    # every other row, and its whole spec, is untouched by the gate
    rest = [row for row in on if row["name"] not in gated_names]
    assert off == rest
    assert len(on) == len(off) + 2


def test_the_strata_opencode_row_mirrors_the_plain_row_except_its_name_and_hint() -> None:
    rows = {row["name"]: row for row in available_templates(opencode_engine_enabled=True)}
    plain = rows[OPENCODE_TEMPLATE_NAME]
    strata = rows[OPENCODE_STRATA_TEMPLATE_NAME]
    # the same cli spec, engine and empty base_url: only the name and its hint differ
    assert {k: v for k, v in strata.items() if k not in ("name", "hint")} == {
        k: v for k, v in plain.items() if k not in ("name", "hint")
    }
    # the row carries no address: the base URL of a run comes from the provider profile
    assert strata["base_url"] == ""
    assert "http://" not in strata["hint"]


def test_the_open_gate_offers_opencode_as_its_own_row_identity() -> None:
    """The list the gate opens: ``opencode`` is a row of its own, not a rename of another row,
    and it is not an engine identity. The engine list the runner reports (api.py:533,
    api.py:548: ``sorted(registered_engine_names())``) names no ``opencode`` engine: the row
    rides the cli engine (docs/opencode-engine.md, "Provider template")."""
    on = available_templates(opencode_engine_enabled=True)
    off = available_templates(opencode_engine_enabled=False)
    names = [row["name"] for row in on]
    assert OPENCODE_TEMPLATE_NAME in names, names
    assert names.count(OPENCODE_TEMPLATE_NAME) == 1, names
    assert OPENCODE_TEMPLATE_NAME not in [row["name"] for row in off]
    assert OPENCODE_TEMPLATE_NAME not in registered_engine_names(), registered_engine_names()


def test_flag_on_offers_opencode_as_the_cli_engine_row() -> None:
    # the rows of provider_templates.json read as plain dicts: the cli keys of the OpenCode row
    # are not in the ProviderTemplate typed dict of provider_api_types.py
    rows: dict[str, dict[str, Any]] = {
        row["name"]: dict(row) for row in available_templates(opencode_engine_enabled=True)
    }
    assert "opencode" in rows
    # the OpenCode row is the declarative cli-engine spec, not an HTTP api row
    assert rows[OPENCODE_TEMPLATE_NAME]["engine"] == CLI_ENGINE_NAME
    assert rows[OPENCODE_TEMPLATE_NAME]["argv"][:2] == ["opencode", "run"]
    assert rows[OPENCODE_TEMPLATE_NAME]["prompt_pass"] == "stdin"
    assert rows[OPENCODE_TEMPLATE_NAME]["mapper"] == OPENCODE_TEMPLATE_NAME
    # the spec the save path validates is the spec of the row (cli_engine.spec_of_row)
    assert spec_of_row(rows[OPENCODE_TEMPLATE_NAME]) == CliSpec(
        argv=("opencode", "run", "--thinking", "--format", "json", "--model", "{model}"),
        prompt_mode="stdin",
        resume_flag="--session {session}",
        worktree_flag="-w",
        stop_signal="SIGTERM",
        grace_seconds=10,
        exit_codes={143: OTHER},
        output_mode="jsonl",
        jsonl_mapper="opencode",
        env_vars=("OPENAI_BASE_URL", "OPENAI_API_KEY"),
    )


def test_the_engine_contract_refuses_an_unregistered_name_with_the_registered_names(
    engine_contract_registry: Iterator[None],
) -> None:
    """The provider save path refuses a row whose engine the registry does not have and names
    that engine with the registry's engine list (docs/engine-contract.md, "The unknown name",
    the same message as board_providers_api._without_engine): every name the registry has is
    accepted."""
    register_builtin_engines(Settings.from_env({}))  # the app start registers the built-ins
    engine_list = ", ".join(registered_engine_names())
    # claude and cli are gated off by default, so only codex and hermes are registered
    assert engine_list == "codex, hermes", engine_list
    with pytest.raises(UnknownEngineError) as raised:
        require_registered_engine("nope")
    reason = str(raised.value)
    assert reason == f"engine 'nope' is not registered; registered engines: {engine_list}"
    assert "nope" in reason
    for name in registered_engine_names():
        require_registered_engine(name)
    # the engines the run path handles inline today are the config list, not the registry
    assert ENGINES == ("claude", "codex")
    # the OpenCode row is not an engine identity either, and litellm is a base URL, not an engine
    for name in (OPENCODE_TEMPLATE_NAME, "litellm"):
        with pytest.raises(UnknownEngineError) as raised:
            require_registered_engine(name)
        assert name in str(raised.value)


def test_builtin_engines_are_registered_under_their_own_gates(
    engine_contract_registry: Iterator[None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cli gate is the flag of features_defaults.json (off by default, line 38), not an
    argument of the registry: the adapter is registered only when the flag is on."""
    register_builtin_engines(Settings.from_env({}))
    assert CLI_ENGINE_FLAG in FEATURE_DEFAULTS, sorted(FEATURE_DEFAULTS)
    assert FEATURE_DEFAULTS[CLI_ENGINE_FLAG]["enabled"] is False
    assert CLI_ENGINE_NAME not in registered_engine_names(), registered_engine_names()
    assert "claude" not in registered_engine_names(), registered_engine_names()
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    register_builtin_engines(Settings.from_env({"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1"}))
    assert registered_engine_names() == ["claude", "cli", "codex", "hermes"], (
        registered_engine_names()
    )


def test_the_registry_gates_no_engine_name_at_all(secrets: ProviderSecrets) -> None:
    """The registry itself has no engine gate: a row whose engine the contract has not still
    serves its profile and its view, the way it did before the registry became the authority.
    (The ``cli_engine_enabled``/``opencode_engine_enabled`` keyword arguments the old tests of
    this file passed are not parameters of ``ProviderRegistry``; the gate lives in the template
    list and in the save path of the form, not in the run's provider lookup.)"""
    rows = [
        db_row("acme", base_url="http://acme:4000", engine="nope"),
        db_row("openp", base_url="http://openp:4000", engine=OPENCODE_TEMPLATE_NAME),
        db_row("plain", base_url="http://plain:4000"),
    ]
    registry = ProviderRegistry({}, providers_db=True, store=FakeStore(rows, "s1"), secrets=secrets)
    assert registry.db_profile("acme") is not None
    assert registry.db_profile("openp") is not None
    assert registry.db_profile("plain") is not None
    for name in ("ACME", "OPENP", "PLAIN"):
        assert registry.views()[name]["api_type"] == "anthropic"
        assert registry.views()[name]["route"] == "direct"


def test_the_mirrored_strata_row_serves_its_profile_whatever_the_flag_is(
    secrets: ProviderSecrets,
) -> None:
    """The run boundary of the provider the operator mirrors for the OpenCode CLI (the fixture
    name OPENCODESTRATA of tests/test_cli_engine.py:85): the row names the OpenCode identity,
    the registry gates no engine, so the run finds the profile either way; the flag gates only
    the rows the provider form offers."""
    row = db_row(OPENCODESTRATA, base_url="http://strata:4000", engine=OPENCODE_TEMPLATE_NAME)
    registry = ProviderRegistry(
        {}, providers_db=True, store=FakeStore([row], "s1"), secrets=secrets
    )
    profile = registry.db_profile(OPENCODESTRATA)
    assert profile is not None, profile
    assert profile.name == OPENCODESTRATA.upper()
    assert profile.env["ANTHROPIC_BASE_URL"] == "http://strata:4000"
    assert registry.views()[OPENCODESTRATA.upper()]["api_type"] == "anthropic"


def test_the_flag_off_leaves_the_claude_codex_and_hermes_rows_exactly_as_they_are(
    secrets: ProviderSecrets,
) -> None:
    """The gate touches only the OpenCode rows of the provider form: the provider rows naming
    the engines the runner routes today keep the same profile and the same view when the store
    also holds the gated rows as when it does not."""
    core = [
        db_row(name, base_url=f"http://{name}:4000", engine=engine)
        for name, engine in (("claude-p", "claude"), ("codex-p", "codex"), ("hermes-p", "hermes"))
    ]
    with_gated_rows = core + [
        db_row("opencode-p", base_url="http://opencode-p:4000", engine=CLI_ENGINE_NAME),
        db_row("opencodestrata-p", base_url="http://strata:4000", engine=OPENCODE_TEMPLATE_NAME),
    ]
    without = ProviderRegistry(
        {}, providers_db=True, store=FakeStore(core, "s1"), secrets=secrets
    )
    with_gated = ProviderRegistry(
        {}, providers_db=True, store=FakeStore(with_gated_rows, "s1"), secrets=secrets
    )
    # the gate adds nothing to any core row: only the two OpenCode rows appear, and each core
    # profile and view is byte for byte the one the store without those rows produces
    assert set(with_gated.profiles()) - set(without.profiles()) == {
        "OPENCODE_P",
        "OPENCODESTRATA_P",
    }
    for key in ("CLAUDE_P", "CODEX_P", "HERMES_P"):
        assert with_gated.profiles()[key] == without.profiles()[key]
        assert with_gated.views()[key] == without.views()[key]
    # each provider pinned by name and its key fields: the profile is what it was before
    assert without.db_profile("claude-p") == ProviderProfile(
        name="CLAUDE_P", env={"ANTHROPIC_BASE_URL": "http://claude-p:4000"}
    )
    assert without.db_profile("codex-p") == ProviderProfile(
        name="CODEX_P", env={"ANTHROPIC_BASE_URL": "http://codex-p:4000"}
    )
    assert without.db_profile("hermes-p") == ProviderProfile(
        name="HERMES_P", env={"ANTHROPIC_BASE_URL": "http://hermes-p:4000"}
    )
    views = without.views()
    assert sorted(views) == ["CLAUDE_P", "CODEX_P", "HERMES_P"]
    for row in views.values():
        assert row["api_type"] == "anthropic" and row["route"] == "direct"


def test_a_saved_row_keeps_its_view_and_the_refusal_carries_the_engine_list(
    engine_contract_registry: Iterator[None], secrets: ProviderSecrets
) -> None:
    """The provider answer the route builds is the registry's views plus the registry's engine
    list (api.py:533, api.py:548): the row the save path refuses keeps its view fields, and the
    engine list the refusal repeats is the same list the answer reports."""
    register_builtin_engines(Settings.from_env({}))
    registry = ProviderRegistry(
        {},
        providers_db=True,
        store=FakeStore(
            [db_row("acme", base_url="http://acme:4000", engine="nope")],
            stamp="2026-11-18T10:00:00+00:00",
        ),
        secrets=secrets,
    )
    engine_list = ", ".join(registered_engine_names())
    with pytest.raises(UnknownEngineError) as raised:
        require_registered_engine("nope")
    assert engine_list in str(raised.value)
    assert registry.views()["ACME"] == {
        "name": "ACME",
        "api_type": "anthropic",
        "route": "direct",
        "models": [],
        "key_state": {"has_key": False, "set_at": None},
    }
    # the engines the run path still handles inline are not part of the engine list
    for engine in ("claude", CLI_ENGINE_NAME):
        assert engine not in registered_engine_names(), registered_engine_names()


def test_a_valid_cli_spec_row_is_taken_by_the_reload(secrets: ProviderSecrets) -> None:
    """A cli row whose spec the validator accepts is saved: the reload the dashboard calls after
    a save takes the row into the registry, profile and view alike (docs/engine-contract.md, the
    save path accepts the spec of the OpenCode template row)."""
    registry = ProviderRegistry(
        {},
        providers_db=True,
        store=FakeStore([db_row("cli-p", base_url="http://cli-p:4000") | VALID_CLI_SPEC], "s1"),
        secrets=secrets,
    )
    registry.reload()
    assert registry.db_profile("cli-p") is not None
    assert registry.views()["CLI_P"]["api_type"] == "anthropic"
    spec = spec_of_row(db_row("cli-p") | VALID_CLI_SPEC)
    assert spec.stop_signal == "SIGTERM"
    assert spec.grace_seconds == 10
    assert spec.exit_codes == {143: OTHER}  # code 0 is success, so it names no failure class
    assert spec.argv[:2] == ("opencode", "run")


def test_an_invalid_cli_spec_is_refused_with_the_validator_reason(
    secrets: ProviderSecrets, caplog: pytest.LogCaptureFixture
) -> None:
    """The save path validates the cli spec of a cli row (board_providers_api._without_cli_spec)
    with cli_engine_spec.validate_cli_spec, and the reason is the validator's own: the registry
    itself does not check the spec, so a row it already holds loads without a warning while the
    validator refuses the same spec."""
    bad_row = db_row("acme", base_url="http://acme:4000") | VALID_CLI_SPEC
    bad_row["stop_signal"] = "SIGUSR1"
    registry = ProviderRegistry(
        {}, providers_db=True, store=FakeStore([bad_row], "s1"), secrets=secrets
    )
    with caplog.at_level(logging.WARNING):
        registry.reload()
    assert registry.db_profile("acme") is not None
    assert "invalid provider block" not in caplog.text
    with pytest.raises(ValueError) as raised:
        spec_of_row(bad_row)
    reason = str(raised.value)
    assert "cli spec stop_signal 'SIGUSR1'" in reason
    assert "is not one of SIGINT, SIGQUIT, SIGTERM" in reason


def test_a_cli_row_without_a_spec_at_all_is_refused_with_the_missing_field() -> None:
    """A row that names the cli engine but carries no spec is refused the same way: the
    validator names the field it is missing."""
    with pytest.raises(ValueError) as raised:
        spec_of_row(db_row("acme", base_url="http://acme:4000", engine=CLI_ENGINE_NAME))
    assert "cli spec is missing 'output_mode'" in str(raised.value)


def test_an_opencode_row_resolves_its_cli_identity_into_the_profile(
    secrets: ProviderSecrets,
) -> None:
    """The identity the run path needs of a cli provider (cli_engine._spec_for_provider reads the
    template row of the provider name): the saved row carries no engine column, so the registry
    reads the identity from provider_templates.json by the provider's own name, and the profile it
    returns shows it. A row naming no cli template keeps the engine it had before."""
    rows = [
        db_row(
            "opencode",
            base_url="http://opencode:4000",
            tools="Bash Read",
            compact_pct=70,
            compact_min_pct=20,
            max_output_tokens=8000,
            context_tokens=200000,
            search_first=True,
            retry_fresh_session=True,
        ),
        # the shape the form writes before the save path drops the engine field
        db_row(
            "opencodestrata",
            base_url="http://strata:4000",
            engine=OPENCODE_STRATA_TEMPLATE_NAME,
        ),
        db_row("plain-p", base_url="http://plain-p:4000"),
    ]
    secrets.set_key("opencode", DB_KEY)
    secrets.set_key("opencodestrata", DB_KEY)
    registry = ProviderRegistry(
        {}, providers_db=True, store=FakeStore(rows, "s1"), secrets=secrets
    )
    base_url_by_name = {
        "opencode": "http://opencode:4000",
        "opencodestrata": "http://strata:4000",
    }
    for name in ("opencode", "opencodestrata"):
        profile = registry.db_profile(name)
        assert profile is not None, profile
        assert profile.engine == CLI_ENGINE_NAME, profile.engine
        assert profile.engine != DEFAULT_ENGINE, profile.engine
        # the OpenCode child reads the address and the key under the names its template declares
        # (env_vars of provider_templates.json), not under the Anthropic names of the HTTP path
        assert profile.env["OPENAI_BASE_URL"] == base_url_by_name[name], profile.env
        assert profile.env["OPENAI_API_KEY"] == DB_KEY, profile.env
    # the name the templates gate is also accepted as the engine a row names
    assert (
        cli_template_identity(db_row("mirror-op", engine=OPENCODE_TEMPLATE_NAME))
        == CLI_ENGINE_NAME
    )
    # the identity step drops nothing: every field the row stored is still on the profile
    opencode = registry.db_profile("opencode")
    assert opencode is not None, opencode
    assert (opencode.name, opencode.tools) == ("OPENCODE", "Bash Read")
    assert (opencode.compact_pct, opencode.compact_min_pct) == (70, 20)
    assert opencode.max_output_tokens == 8000
    assert (opencode.search_first, opencode.retry_fresh_session) == (True, True)
    assert opencode.env["ANTHROPIC_BASE_URL"] == "http://opencode:4000"
    assert cli_template_identity(rows[2]) == "", cli_template_identity(rows[2])
    plain = registry.db_profile("plain-p")
    assert plain is not None and plain.engine == DEFAULT_ENGINE, plain.engine
    # a row that rides no cli spec gets no cli env names at all
    assert plain is not None and "OPENAI_BASE_URL" not in plain.env, plain.env


def test_a_row_naming_the_cli_identity_in_any_casing_resolves_the_cli_identity(
    secrets: ProviderSecrets,
) -> None:
    """cli_template_identity (provider_registry.py:92) matches the cli template names the way the
    registry keys them (provider_registry.py:44), not only the lower-case spelling: a stored
    provider "OpenCodeStrata" and a row whose engine reads "OpenCode" both resolve to the cli
    identity, so the OpenCode profiles reach the run path with the cli engine whatever casing the
    operator stored."""
    rows = [
        db_row("OpenCodeStrata", base_url="http://strata:4000"),
        db_row("mirror-op", base_url="http://mirror-op:4000", engine="OpenCode"),
    ]
    secrets.set_key("OpenCodeStrata", DB_KEY)
    registry = ProviderRegistry(
        {}, providers_db=True, store=FakeStore(rows, "s1"), secrets=secrets
    )
    for row, name in zip(rows, ("OpenCodeStrata", "mirror-op"), strict=True):
        assert cli_template_identity(row) == CLI_ENGINE_NAME, row
        profile = registry.db_profile(name)
        assert profile is not None, profile
        assert profile.engine == CLI_ENGINE_NAME, profile.engine
    # the cli child reads the template's own env names, filled from the row's address and key
    strata = registry.db_profile("OpenCodeStrata")
    assert strata is not None, strata
    assert strata.env["OPENAI_BASE_URL"] == "http://strata:4000", strata.env
    assert strata.env["OPENAI_API_KEY"] == DB_KEY, strata.env


def test_a_legacy_row_stored_without_the_identity_field_loads_with_its_config_intact(
    secrets: ProviderSecrets,
) -> None:
    """Rows stored before the cli identity existed carry no engine column at all
    (board_providers_api._without_engine drops it): cli_template_identity returns "" for such a
    row, and _profile_from_row (provider_registry.py:154) rebuilds the profile from the stored
    fields exactly as it did before the identity step: the default engine, the Anthropic env
    block, the tools, both compact fields, the output limit and the flags all survive."""
    legacy = db_row(
        "old-p",
        base_url="http://old-p:4000",
        tools="Bash Read",
        compact_pct=65,
        compact_min_pct=15,
        max_output_tokens=9000,
        search_first=True,
        retry_fresh_session=False,
        context_tokens=180000,
    )
    secrets.set_key("old-p", DB_KEY)
    registry = ProviderRegistry(
        {}, providers_db=True, store=FakeStore([legacy], "s1"), secrets=secrets
    )
    assert cli_template_identity(legacy) == "", cli_template_identity(legacy)
    profile = registry.db_profile("old-p")
    assert profile is not None, profile
    assert profile.engine == DEFAULT_ENGINE, profile.engine
    assert profile.name == "OLD_P"
    assert (profile.tools, profile.compact_pct, profile.compact_min_pct) == ("Bash Read", 65, 15)
    assert profile.max_output_tokens == 9000
    assert (profile.search_first, profile.retry_fresh_session) == (True, False)
    assert profile.env["ANTHROPIC_BASE_URL"] == "http://old-p:4000", profile.env
    assert profile.env["ANTHROPIC_AUTH_TOKEN"] == DB_KEY, profile.env


def test_an_unresolvable_cli_identity_raises_with_the_missing_template_row(
    secrets: ProviderSecrets, monkeypatch: pytest.MonkeyPatch
) -> None:
    """cli_template_identity (provider_registry.py:116) refuses a row gated by a cli template
    name when provider_templates.json has no cli row under that name: the ValueError names the
    provider, the template and the file, and the reload carries it, so a row never quietly falls
    back to the claude default."""
    def templates_without_the_opencode_row() -> list[Any]:
        return [row for row in load_templates() if row["name"] != OPENCODE_TEMPLATE_NAME]

    monkeypatch.setattr(provider_registry, "load_templates", templates_without_the_opencode_row)
    orphan = db_row("acme-cli", base_url="http://acme-cli:4000", engine=OPENCODE_TEMPLATE_NAME)
    with pytest.raises(ValueError) as raised:
        cli_template_identity(orphan)
    reason = str(raised.value)
    assert "acme-cli" in reason, reason
    assert OPENCODE_TEMPLATE_NAME in reason, reason
    assert CLI_ENGINE_NAME in reason, reason
    assert "provider_templates.json" in reason, reason
    registry = ProviderRegistry(
        {}, providers_db=True, store=FakeStore([orphan], "s1"), secrets=secrets
    )
    # the constructor swallows the reload error, so the refused row is simply not served
    assert registry.db_profile("acme-cli") is None, registry.profiles()
    with pytest.raises(ValueError):
        registry.reload()


def test_the_cli_env_names_are_filled_from_the_spec_the_row_rides(
    secrets: ProviderSecrets,
) -> None:
    """The mapping follows the names of the cli spec, not a hard-coded pair: a cli row that
    carries its own spec and names other variables gets those names filled from the row, while a
    row with no base URL and no stored key leaves the names out of the env block instead of
    writing empty strings into it."""
    keyed_row = db_row(
        "toolcli",
        base_url="http://tool-gateway:8080",
        engine=CLI_ENGINE_NAME,
        env_vars=["GATEWAY_BASE_URL", "GATEWAY_API_KEY"],
    )
    bare_row = db_row(
        "toolcli-bare",
        engine=CLI_ENGINE_NAME,
        env_vars=["GATEWAY_BASE_URL", "GATEWAY_API_KEY"],
    )
    secrets.set_key("toolcli", DB_KEY)
    registry = ProviderRegistry(
        {}, providers_db=True, store=FakeStore([keyed_row, bare_row], "s1"), secrets=secrets
    )
    keyed = registry.db_profile("toolcli")
    assert keyed is not None, keyed
    assert keyed.env["GATEWAY_BASE_URL"] == "http://tool-gateway:8080", keyed.env
    assert keyed.env["GATEWAY_API_KEY"] == DB_KEY, keyed.env
    bare = registry.db_profile("toolcli-bare")
    assert bare is not None, bare
    assert "GATEWAY_BASE_URL" not in bare.env, bare.env
    assert "GATEWAY_API_KEY" not in bare.env, bare.env


def test_a_row_naming_a_template_with_no_cli_row_is_refused_with_the_identity(
    secrets: ProviderSecrets, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cli identity of a row comes from the template row that carries its spec: with no cli
    row under that name in provider_templates.json the reload raises with the provider name and
    the identity that is missing, and the registry never hands a cli provider the claude default."""
    def templates_without_the_strata_row() -> list[Any]:
        # the real loader, not available_templates: patching the registry name would make
        # available_templates recurse into the patched loader
        return [
            row for row in load_templates() if row["name"] != OPENCODE_STRATA_TEMPLATE_NAME
        ]

    monkeypatch.setattr(provider_registry, "load_templates", templates_without_the_strata_row)
    named_row = db_row(
        "strata-cli", base_url="http://strata:4000", engine=OPENCODE_STRATA_TEMPLATE_NAME
    )
    stored_row = db_row(OPENCODESTRATA, base_url="http://strata:4000")
    for row in (named_row, stored_row):
        with pytest.raises(ValueError) as raised:
            cli_template_identity(row)
        reason = str(raised.value)
        assert row["name"] in reason, reason
        assert OPENCODE_STRATA_TEMPLATE_NAME in reason, reason
        assert CLI_ENGINE_NAME in reason, reason
    registry = ProviderRegistry(
        {}, providers_db=True, store=FakeStore([named_row], "s1"), secrets=secrets
    )
    # the refused row is not served: the store's failure leaves only the env blocks standing
    assert registry.db_profile("strata-cli") is None, registry.profiles()
    with pytest.raises(ValueError) as raised:
        registry.reload()
    assert "strata-cli" in str(raised.value), raised.value


def test_a_cli_row_is_not_checked_by_the_registry_while_the_cli_flag_is_off(
    secrets: ProviderSecrets,
) -> None:
    """cli_engine_enabled is off by default (features_defaults.json:38): the cli row with the
    invalid spec reaches the registry exactly as it did before the spec check existed."""
    bad_row = db_row("acme", base_url="http://acme:4000") | VALID_CLI_SPEC
    bad_row["stop_signal"] = "SIGUSR1"
    registry = ProviderRegistry(
        {}, providers_db=True, store=FakeStore([bad_row], "s1"), secrets=secrets
    )
    registry.reload()
    assert registry.db_profile("acme") is not None
    assert registry.views()["ACME"]["api_type"] == "anthropic"


def test_a_non_cli_row_ignores_the_cli_spec_fields(
    secrets: ProviderSecrets, caplog: pytest.LogCaptureFixture
) -> None:
    """The refusal touches cli rows only: a row of another engine carrying cli spec fields, even
    fields the cli validator would refuse (an empty argv, an unallowed stop signal), loads and
    resolves exactly as it did before the spec check."""
    register_builtin_engines(Settings.from_env({}))
    cli_shape = (
        db_row("codex-shape", base_url="http://codex-shape:4000", engine="codex")
        | {"argv": [], "stop_signal": "SIGUSR1", "output_mode": "text", "exit_codes": {}}
    )
    registry = ProviderRegistry(
        {}, providers_db=True, store=FakeStore([cli_shape], "s1"), secrets=secrets
    )
    with caplog.at_level(logging.WARNING):
        registry.reload()
    assert registry.db_profile("codex-shape") is not None
    assert registry.views()["CODEX_SHAPE"]["api_type"] == "anthropic"
    assert "invalid provider block" not in caplog.text
    with pytest.raises(ValueError) as raised:
        validate_cli_spec({"output_mode": "text", "argv": [], "stop_signal": "SIGUSR1"})
    assert "cli spec argv must be a non-empty list of strings" in str(raised.value)


def test_the_registry_module_imports_without_the_stale_names() -> None:
    """This file imports only symbols that exist: importing the registry module raises no
    ImportError, and the names the contract used to assert here are not attributes of it
    (collection of this file failed on exactly those names before the rewrite)."""
    module = importlib.import_module("ahawr_runner.provider_registry")
    assert module.OPENCODE_ENGINE_FLAG == "opencode_engine"
    assert module.OPENCODE_TEMPLATE_NAME == "opencode"
    for stale in (
        "INLINE_ENGINES",
        "OPENCODE_ENGINE",
        "OPENCODE_ENGINE_DISABLED",
        "resolve_engine",
    ):
        assert not hasattr(module, stale), f"{stale} is a name the registry never had"


# --- the adapter registry audit (docs/dashboard-tab-registry.md, "Engine adapter audit") ---

#: every engine name the registry can select: the six entries of BUILTIN_ADAPTERS
#: (engine_builtins.py:54-61), the four adapter classes and the two OpenCode names that ride
#: the cli adapter (engine_builtins.py:27-47).
AUDITED_ENGINE_NAMES: tuple[str, ...] = (
    "claude",
    "hermes",
    "codex",
    "cli",
    "opencode",
    "opencodestrata",
)

#: the template rows that carry no `engine` key (provider_templates.json): provider_registry.py
#: has no adapter for them, so they resolve to DEFAULT_ENGINE (config.py:216).
TEMPLATES_WITHOUT_AN_ADAPTER: tuple[str, ...] = (
    "openrouter",
    "deepseek",
    "mistral",
    "together",
    "groq",
    "ollama",
    "vllm",
    "llamacpp",
    "azure-openai",
)

TASK_FIXTURES = Path(__file__).resolve().parent / "fixtures"
OPENCODE_TASK_FIXTURE = TASK_FIXTURES / "opencode_task_list.json"


def settings_with_all_engine_gates_open() -> Settings:
    """The settings of a runner whose claude, cli and OpenCode gates are all open."""
    return Settings.from_env(
        {
            "CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1",
            "CLAUDE_RUNNER_CLI_ENGINE_ENABLED": "1",
            "CLAUDE_RUNNER_OPENCODE_ENGINE": "1",
        }
    )


def test_the_registry_holds_no_engine_adapter_outside_the_six_audited_names(
    engine_contract_registry: Iterator[None],
) -> None:
    """The audit of the adapter population: the registry holds exactly the six built-in names,
    the only engine key any provider template carries is the cli one, and every HTTP template
    name is refused as an engine with the registered list in the message."""
    settings = settings_with_all_engine_gates_open()
    register_builtin_engines(settings)
    registered = registered_engine_names()
    assert sorted(registered) == sorted(AUDITED_ENGINE_NAMES), registered
    assert len(BUILTIN_ADAPTERS) == len(AUDITED_ENGINE_NAMES), [n for n, _ in BUILTIN_ADAPTERS]

    # each registered name resolves to the adapter the audit table records: the four adapter
    # classes are the factory of their own entry, and the two OpenCode names ride the cli engine
    # through the gate guard (engine_builtins.py:27-47). enabled() is not asserted here: the cli
    # gate reads FEATURE_DEFAULTS (cli_engine.py:125), not these settings.
    for name, factory in BUILTIN_ADAPTERS:
        engine = engine_for(name, settings)
        if factory is opencode_engine_adapter:
            assert isinstance(engine, CliEngine), (name, type(engine).__name__)
        else:
            assert type(engine) is factory, (name, type(engine).__name__, factory)

    template_rows: list[dict[str, Any]] = json.loads(TEMPLATES_PATH.read_text("utf-8"))
    engines_in_templates = {row["engine"] for row in template_rows if "engine" in row}
    assert engines_in_templates == {CLI_ENGINE_NAME}, engines_in_templates

    engine_list = ", ".join(registered)
    for name in TEMPLATES_WITHOUT_AN_ADAPTER:
        with pytest.raises(UnknownEngineError) as raised:
            require_registered_engine(name)
        assert str(raised.value) == (
            f"engine {name!r} is not registered; registered engines: {engine_list}"
        ), raised.value


def test_the_claude_task_fixture_parses_through_the_claude_adapter() -> None:
    """Real Claude Code task data (tests/fixtures/claude_code_task_list.json) reaches panel rows
    through the adapter the panel keys on `claude` (board_api.py:1675-1679 has no entry for
    claude, so `claude_task_rows` is the consumer of that engine)."""
    events = json.loads(
        (TASK_FIXTURES / "claude_code_task_list.json").read_text("utf-8")
    )["events"]
    rows = claude_task_rows(events, engine="claude", run_id="run_audit_claude")
    assert rows, "the claude fixture carries no task record"
    assert all(isinstance(row, TaskView) for row in rows), rows
    assert {row.engine for row in rows} == {"claude"}, rows


def test_the_hermes_task_fixture_parses_through_the_hermes_adapter() -> None:
    """Real Hermes gateway task data (tests/fixtures/hermes_task_list.json): the adapter answers
    supported with rows, and the stream with no task payload answers unsupported, never empty."""
    payload = json.loads((TASK_FIXTURES / "hermes_task_list.json").read_text("utf-8"))
    result = hermes_task_rows(payload["events"], engine="hermes", run_id="run_audit_hermes")
    assert result.state == "supported", result.state
    assert result.rows, "the hermes fixture carries no task record"
    absent = hermes_task_rows(payload["unsupported_events"], engine="hermes")
    assert absent.state == "unsupported" and not absent.rows, absent


def test_the_codex_task_fixture_answers_unsupported_through_the_codex_adapter() -> None:
    """Real Codex plan data (tests/fixtures/codex_task_list.json) exists, but the adapter declares
    the source unsupported (task_list_adapters.py:432-485), so no plan payload becomes a row."""
    payload = json.loads((TASK_FIXTURES / "codex_task_list.json").read_text("utf-8"))
    result = codex_task_rows(payload["events"], engine="codex", run_id="run_audit_codex")
    assert result.state == "unsupported", result.state
    assert not result.rows, result.rows


def test_the_opencode_task_fixture_parses_through_the_cli_adapter() -> None:
    """Real OpenCode task data (tests/fixtures/opencode_task_list.json, replaying
    fixtures/opencode/run_json.jsonl) reaches the adapter the panel keys on `cli`: the fixture
    names the engine and the run id it is replayed through, and the adapter answers the state the
    fixture declares, never an empty supported list."""
    payload = json.loads(OPENCODE_TASK_FIXTURE.read_text("utf-8"))
    provenance = payload["engine_provenance"]
    result = opencode_task_rows(
        payload["events"],
        engine=provenance["engine"],
        run_id=provenance["run_id"],
    )
    assert result.state == payload["expected_state"], result.state
    assert not result.rows, result.rows
    assert provenance["task_format_confirmed"] is False


def test_no_engine_without_an_adapter_has_task_data_in_the_fixtures() -> None:
    """The unsupported rows of the audit table have nothing to test: no fixture file or directory
    under tests/fixtures/ is named after a template row with no adapter, so the audit records
    them unsupported instead of writing a fixture for an engine that does not exist."""
    fixture_names = [name.lower() for name in sorted(p.name for p in TASK_FIXTURES.iterdir())]
    joined = " ".join(fixture_names)
    for name in TEMPLATES_WITHOUT_AN_ADAPTER:
        assert name not in joined, f"{name} has fixture data but no adapter: {fixture_names}"
    assert "openai-responses" not in joined, fixture_names


def test_the_existing_event_consumers_parse_the_event_schema_unchanged() -> None:
    """Backward compatibility of the run event format: the two recorded streams still validate
    against the envelope and kind tables, and a consumer that reads a line carrying the
    `schema_version` stamp (events.py:349) reads it exactly as the same line without the stamp."""
    claude_stream = [
        json.loads(line)
        for line in (TASK_FIXTURES / "events_claude_code.jsonl").read_text("utf-8").splitlines()
        if line
    ]
    hermes_stream = [
        json.loads(line)
        for line in (TASK_FIXTURES / "events_hermes.jsonl").read_text("utf-8").splitlines()
        if line
    ]
    assert claude_stream and hermes_stream

    for event in claude_stream + hermes_stream:
        errors = validate_run_event(event)
        assert not errors, f"line {event.get('seq')} kind {event.get('kind')}: {errors}"
        for name, required, _ in EVENT_ENVELOPE_FIELDS:
            if required:
                assert name in event, f"line {event.get('seq')} lacks the envelope field {name}"

    assert EVENT_SCHEMA_VERSION == 1
    # shortcut: the stamp is gated by the `event_schema_version` flag, so the test only checks the
    # flag is declared; upgrade when the flag is turned on by default in features_defaults.json.
    assert "event_schema_version" in FEATURE_DEFAULTS, sorted(FEATURE_DEFAULTS)

    task_events = json.loads(
        (TASK_FIXTURES / "claude_code_task_list.json").read_text("utf-8")
    )["events"]
    before = claude_task_rows(task_events, engine="claude", run_id="run_audit_before_stamp")
    after = claude_task_rows(
        [{**event, "schema_version": EVENT_SCHEMA_VERSION} for event in task_events],
        engine="claude",
        run_id="run_audit_after_stamp",
    )
    before_shape = [(row.task_id, row.status, row.raw_status) for row in before]
    after_shape = [(row.task_id, row.status, row.raw_status) for row in after]
    assert before_shape and before_shape == after_shape, f"{before_shape} != {after_shape}"


def test_a_chatgpt_account_row_is_a_codex_login_not_a_server() -> None:
    row = db_row("codex", base_url=CHATGPT_ACCOUNT_URL, api_type="openai-responses")
    profile = _profile_from_row(row, None)
    assert (profile.engine, profile.codex_auth, profile.env) == ("codex", "chatgpt", {})
