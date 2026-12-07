"""Registry rules of engine_contract: one name once, an unknown name lists the registered ones."""

from __future__ import annotations

import inspect
from collections.abc import Iterator

import pytest

from ahawr_runner import engine_contract
from ahawr_runner.claude_cli import Outcome
from ahawr_runner.claude_engine import ClaudeEngine
from ahawr_runner.cli_engine import CLI_ENGINE_FLAG, CliEngine
from ahawr_runner.codex_engine import CodexEngine
from ahawr_runner.config import OPENCODE_ENGINE_FLAG, OPENCODE_TEMPLATE_NAMES, Settings
from ahawr_runner.engine_builtins import register_builtin_engines
from ahawr_runner.engine_contract import (
    Engine,
    UnknownEngineError,
    engine_for,
    register_engine,
    registered_engine_names,
)
from ahawr_runner.engine_events import CONTEXT_OVERFLOW, PERMANENT, TRANSIENT
from ahawr_runner.features_config import FEATURE_DEFAULTS
from ahawr_runner.hermes_engine import HermesEngine

ENGINE_OPERATIONS = ("bind", "execute", "cancel", "map_event", "classify_failure", "enabled")


class StubEngine:
    """A duck-typed engine that satisfies the Engine Protocol for the registry tests."""

    def __init__(self, settings: Settings) -> None:
        """The registry builds every engine with the app's settings; the stub needs none."""
        del settings

    def bind(self, session_id: str, cwd: str, role: str, fresh: bool) -> tuple[str, bool, bool]:
        return session_id, False, True

    async def execute(self, manager: object, run_id: str, request: dict[str, object]) -> None:
        pass

    def cancel(self, run_id: str) -> dict[str, object] | None:
        return None

    def map_event(self, raw: object) -> dict[str, object] | None:
        return None

    def classify_failure(self, result: object) -> str | None:
        return None

    def enabled(self) -> bool:
        return True


@pytest.fixture()
def empty_registry() -> Iterator[None]:
    """Clear the module-level registry before and after each test so they do not leak."""
    engine_contract._engine_factories.clear()
    engine_contract._engine_instances.clear()
    yield
    engine_contract._engine_factories.clear()
    engine_contract._engine_instances.clear()


def test_engine_contract_register_then_engine_for_returns_the_factory_engine(
    empty_registry: Iterator[None],
) -> None:
    built: list[int] = []
    settings = Settings.from_env({})

    def factory(app_settings: Settings) -> StubEngine:
        built.append(1)
        return StubEngine(app_settings)

    register_engine("stub", factory)
    engine: Engine = engine_for("stub", settings)
    assert engine_for("stub", settings) is engine
    assert built == [1]
    assert registered_engine_names() == ["stub"]


def test_engine_contract_unknown_name_raises_with_registered_names(
    empty_registry: Iterator[None],
) -> None:
    register_engine("zzz", StubEngine)
    register_engine("aaa", StubEngine)
    with pytest.raises(UnknownEngineError) as exc:
        engine_for("ghost", Settings.from_env({}))
    message = str(exc.value)
    assert "ghost" in message
    assert registered_engine_names() == ["aaa", "zzz"]
    for name in registered_engine_names():
        assert name in message


def test_engine_contract_duplicate_registration_is_refused(
    empty_registry: Iterator[None],
) -> None:
    register_engine("twice", StubEngine)
    with pytest.raises(ValueError, match="already registered"):
        register_engine("twice", StubEngine)
    assert registered_engine_names() == ["twice"]


def test_engine_contract_stub_satisfies_engine_protocol(
    empty_registry: Iterator[None],
) -> None:
    register_engine("stub", StubEngine)
    engine = engine_for("stub", Settings.from_env({}))
    # shortcut: compares operation names and arity; upgrade to isinstance once Engine is
    # decorated with @runtime_checkable.
    for operation in ENGINE_OPERATIONS:
        protocol_parameters = inspect.signature(getattr(Engine, operation)).parameters
        stub_parameters = inspect.signature(getattr(StubEngine, operation)).parameters
        assert list(stub_parameters) == list(protocol_parameters)
        assert callable(getattr(engine, operation))


def test_engine_contract_builtin_hermes_resolves_to_the_adapter(
    empty_registry: Iterator[None],
) -> None:
    register_builtin_engines()
    settings = Settings.from_env({})
    engine: Engine = engine_for("hermes", settings)
    assert isinstance(engine, HermesEngine)
    assert engine_for("hermes", settings) is engine
    assert registered_engine_names() == ["codex", "hermes"]
    for operation in ENGINE_OPERATIONS:
        protocol_parameters = inspect.signature(getattr(Engine, operation)).parameters
        adapter_parameters = inspect.signature(getattr(HermesEngine, operation)).parameters
        assert list(adapter_parameters) == list(protocol_parameters)


def test_engine_contract_builtin_codex_resolves_to_the_adapter(
    empty_registry: Iterator[None],
) -> None:
    register_builtin_engines()
    settings = Settings.from_env({})
    engine: Engine = engine_for("codex", settings)
    assert isinstance(engine, CodexEngine)
    assert engine_for("codex", settings) is engine
    assert registered_engine_names() == ["codex", "hermes"]
    for operation in ENGINE_OPERATIONS:
        protocol_parameters = inspect.signature(getattr(Engine, operation)).parameters
        adapter_parameters = inspect.signature(getattr(CodexEngine, operation)).parameters
        assert list(adapter_parameters) == list(protocol_parameters)
    assert engine.enabled() is True, "no setting gates the codex engine (config.py:201)"


def test_engine_contract_builtin_claude_resolves_when_the_flag_is_on(
    empty_registry: Iterator[None],
) -> None:
    flag_settings = Settings.from_env({"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1"})
    register_builtin_engines(flag_settings)
    engine: Engine = engine_for("claude", flag_settings)
    assert isinstance(engine, ClaudeEngine)
    assert engine_for("claude", flag_settings) is engine
    assert engine.enabled() is True, "the instance is built with the settings the app started with"
    assert registered_engine_names() == ["claude", "codex", "hermes"]
    for operation in ENGINE_OPERATIONS:
        protocol_parameters = inspect.signature(getattr(Engine, operation)).parameters
        adapter_parameters = inspect.signature(getattr(ClaudeEngine, operation)).parameters
        assert list(adapter_parameters) == list(protocol_parameters)
    flag_on = ClaudeEngine(Settings.from_env({"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1"}))
    flag_off = ClaudeEngine(Settings.from_env({}))
    assert flag_on.enabled() is True
    assert flag_off.enabled() is False
    assert engine.cancel("run-1") is None, "the manager owns the Claude process (runs.py:895)"
    assert engine.classify_failure(Outcome("failed", error_code="rate_limit")) == TRANSIENT
    assert engine.classify_failure(Outcome("failed", error_code="context_window")) == (
        CONTEXT_OVERFLOW
    )
    assert engine.classify_failure(Outcome("failed", error_code="max_turns")) == PERMANENT
    assert engine.classify_failure(Outcome("completed")) is None
    assert engine.classify_failure(Outcome("cancelled", error_code="cancelled")) is None


def test_engine_contract_builtin_claude_is_absent_with_the_flag_off(
    empty_registry: Iterator[None],
) -> None:
    register_builtin_engines()
    assert "claude" not in registered_engine_names(), registered_engine_names()
    with pytest.raises(UnknownEngineError) as exc:
        engine_for("claude", Settings.from_env({}))
    assert "claude" in str(exc.value), str(exc.value)


def test_engine_contract_cli_engine_is_absent_while_its_flag_is_off(
    empty_registry: Iterator[None],
) -> None:
    """The cli adapter is written but not registered while ``cli_engine_enabled`` is off, so with
    the flag off the registered set is exactly the set it was before the adapter existed."""
    register_builtin_engines(Settings.from_env({"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1"}))
    assert FEATURE_DEFAULTS[CLI_ENGINE_FLAG]["enabled"] is False, "the cli flag ships off"
    assert registered_engine_names() == ["claude", "codex", "hermes"], registered_engine_names()
    with pytest.raises(UnknownEngineError) as exc:
        engine_for("cli", Settings.from_env({}))
    assert "cli" in str(exc.value), str(exc.value)


def test_engine_contract_cli_engine_is_registered_when_its_flag_is_on(
    empty_registry: Iterator[None], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    register_builtin_engines(Settings.from_env({"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1"}))
    names = registered_engine_names()
    assert names == ["claude", "cli", "codex", "hermes", "opencode", "opencodestrata"], names
    engine: Engine = engine_for("cli", Settings.from_env({}))
    assert isinstance(engine, CliEngine)
    assert engine.enabled() is True, "the instance reads the flag the registry gated on"
    for operation in ENGINE_OPERATIONS:
        protocol_parameters = inspect.signature(getattr(Engine, operation)).parameters
        adapter_parameters = inspect.signature(getattr(CliEngine, operation)).parameters
        assert list(adapter_parameters) == list(protocol_parameters)


def test_engine_contract_builtin_hermes_enabled_reads_the_settings_flag(
    empty_registry: Iterator[None],
) -> None:
    register_builtin_engines()
    enabled_engine = HermesEngine(Settings.from_env({"CLAUDE_RUNNER_HERMES_ENGINE_ENABLED": "1"}))
    disabled_engine = HermesEngine(Settings.from_env({}))
    assert enabled_engine.enabled() is True
    assert disabled_engine.enabled() is False
    assert engine_for("hermes", Settings.from_env({})).enabled() is False, (
        "the flag off is the default of the env"
    )


def test_engine_contract_registry_with_the_gates_off_lists_codex_and_hermes(
    empty_registry: Iterator[None],
) -> None:
    """Characterisation of the registry at runner start as it is today: both start-time gates
    ship off (claude_engine_enabled False, cli_engine_enabled False), so only the ungated
    built-ins are registered."""
    assert Settings.from_env({}).claude_engine_enabled is False, "the claude gate ships off"
    assert FEATURE_DEFAULTS[CLI_ENGINE_FLAG]["enabled"] is False, "the cli gate ships off"
    register_builtin_engines(Settings.from_env({}))
    assert registered_engine_names() == ["codex", "hermes"], registered_engine_names()


def test_engine_contract_registry_with_the_gates_on_lists_all_builtin_adapters(
    empty_registry: Iterator[None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the cli gate on the registry holds every name of BUILTIN_ADAPTERS, sorted: the
    OpenCode names are registered too, because their guard only refuses at request time."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    register_builtin_engines(Settings.from_env({"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1"}))
    names = registered_engine_names()
    assert names == ["claude", "cli", "codex", "hermes", "opencode", "opencodestrata"], names


def test_engine_contract_opencode_names_are_refused_while_their_gate_is_off(
    empty_registry: Iterator[None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """engine=opencode with its gate closed is refused with the registry's typed
    UnknownEngineError naming the flag that closed it: the guard's gate-OFF branch returns no
    adapter, so no claude, cli or hermes adapter is selected instead (docs/opencode-cli.md,
    "The two gates and their truth table", row on|off)."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    settings = Settings.from_env(
        {
            "CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1",
            "CLAUDE_RUNNER_CLI_ENGINE_ENABLED": "1",
        }
    )
    assert settings.opencode_engine is False, "the gate is off in these settings"
    register_builtin_engines(settings)
    for engine_name in OPENCODE_TEMPLATE_NAMES:
        with pytest.raises(UnknownEngineError) as exc:
            engine_for(engine_name, settings)
        reason = str(exc.value)
        assert engine_name in reason, reason
        assert OPENCODE_ENGINE_FLAG in reason, reason
        assert CLI_ENGINE_FLAG not in reason, f"the open gate named as closed: {reason}"
        assert "claude" not in reason and "hermes" not in reason, f"fallback named: {reason}"


def test_engine_contract_opencode_names_stay_unknown_while_the_cli_gate_is_closed(
    empty_registry: Iterator[None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the cli gate closed the OpenCode names are never registered, so engine_for refuses
    them with the same UnknownEngineError of the registry: the run path never re-binds them to
    claude, cli or hermes (docs/opencode-cli.md, "The two gates", row off|on and off|off)."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": False})
    settings = Settings.from_env({"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1"})
    register_builtin_engines(settings)
    assert "opencode" not in registered_engine_names(), registered_engine_names()
    for engine_name in OPENCODE_TEMPLATE_NAMES:
        with pytest.raises(UnknownEngineError) as exc:
            engine_for(engine_name, settings)
        assert engine_name in str(exc.value), str(exc.value)
        assert "is not registered" in str(exc.value), f"not the registry refusal: {exc.value}"


def test_engine_contract_opencode_names_select_the_cli_adapter_when_both_gates_are_open(
    empty_registry: Iterator[None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """OpenCode has no adapter of its own: with both gates open the registry selects the cli
    adapter for the OpenCode names, and the engines of the other names are unchanged."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    monkeypatch.setitem(FEATURE_DEFAULTS, OPENCODE_ENGINE_FLAG, {"enabled": True})
    settings = Settings.from_env(
        {
            "CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1",
            "CLAUDE_RUNNER_CLI_ENGINE_ENABLED": "1",
            "CLAUDE_RUNNER_OPENCODE_ENGINE": "1",
        }
    )
    register_builtin_engines(settings)
    for engine_name in OPENCODE_TEMPLATE_NAMES:
        engine = engine_for(engine_name, settings)
        assert isinstance(engine, CliEngine), f"{engine_name!r} rides the cli adapter"
    assert isinstance(engine_for("cli", settings), CliEngine)
    assert engine_for("claude", settings).enabled() is True, "claude is unchanged by the guard"


def test_engine_contract_opencode_is_absent_from_the_registry_while_its_gate_is_off(
    empty_registry: Iterator[None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With `opencode_engine` closed (the override key named by OPENCODE_ENGINE_FLAG,
    config.py:224) the registry holds no OpenCode name at all: the rollback of
    docs/opencode-cli.md ("Rollback A") is exactly this state, so engine_for refuses with the
    registry's typed UnknownEngineError and the pre-OpenCode engine list is the whole list."""
    monkeypatch.setitem(FEATURE_DEFAULTS, OPENCODE_ENGINE_FLAG, {"enabled": False})
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": False})
    settings = Settings.from_env({"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1"})
    assert settings.opencode_engine is False, "the OpenCode gate is off in these settings"
    register_builtin_engines(settings)
    names = registered_engine_names()
    assert "opencode" not in names, names
    for engine_name in OPENCODE_TEMPLATE_NAMES:
        assert engine_name not in names, names
        with pytest.raises(UnknownEngineError) as exc:
            engine_for(engine_name, settings)
        assert engine_name in str(exc.value), str(exc.value)
    assert names == ["claude", "codex", "hermes"], f"the engines before OpenCode: {names}"


def test_engine_contract_opencode_registers_exactly_once_when_its_gate_is_on(
    empty_registry: Iterator[None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the override key `opencode_engine` set to enabled in FEATURE_DEFAULTS (the config
    override of T015) the registry holds each OpenCode name exactly once: a second
    register_builtin_engines call does not add it, and the other engine names stay the baseline."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    monkeypatch.setitem(FEATURE_DEFAULTS, OPENCODE_ENGINE_FLAG, {"enabled": True})
    settings = Settings.from_env(
        {
            "CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1",
            "CLAUDE_RUNNER_CLI_ENGINE_ENABLED": "1",
            "CLAUDE_RUNNER_OPENCODE_ENGINE": "1",
        }
    )
    assert settings.opencode_engine is True, "the override key opens the gate"
    register_builtin_engines(settings)
    register_builtin_engines(settings)
    names = registered_engine_names()
    assert names.count("opencode") == 1, names
    assert names.count("opencodestrata") == 1, names
    assert names == ["claude", "cli", "codex", "hermes", "opencode", "opencodestrata"], names
    others = [name for name in names if name not in OPENCODE_TEMPLATE_NAMES]
    assert others == ["claude", "cli", "codex", "hermes"], f"engines changed by the gate: {others}"
    engine = engine_for("opencode", settings)
    assert isinstance(engine, CliEngine), "the OpenCode name rides the cli adapter"
    assert engine_for("opencode", settings) is engine, "one instance, registered once"


def test_engine_contract_registry_resolves_each_existing_engine_to_its_current_adapter(
    empty_registry: Iterator[None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Characterisation of the name-to-adapter mapping before the run path moves through the
    registry: every existing engine name resolves to the adapter that runs it today; the two
    gated names (claude, cli) resolve only once their gates are on."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    settings = Settings.from_env({"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1"})
    register_builtin_engines(settings)
    for name, adapter in (
        ("claude", ClaudeEngine),
        ("codex", CodexEngine),
        ("hermes", HermesEngine),
        ("cli", CliEngine),
    ):
        engine = engine_for(name, settings)
        assert isinstance(engine, adapter), f"{name!r} resolves to {type(engine).__name__}"
