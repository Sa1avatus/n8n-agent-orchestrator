"""The built-in engine adapters the runner registers at start-up.

Each migration task adds one (name, factory) entry to ``BUILTIN_ADAPTERS``. This module imports
only ``engine_contract``; the registry itself imports no engine, so the import graph stays
acyclic (docs/engine-contract.md, "Registered at runner start").
"""

from __future__ import annotations

from collections.abc import Callable

from .claude_engine import ClaudeEngine
from .cli_engine import CLI_ENGINE_NAME, JSONL_MAPPERS, CliEngine
from .cli_engine_spec import engine_gate_flags
from .codex_engine import CodexEngine
from .config import OPENCODE_TEMPLATE_NAMES, Settings
from .engine_contract import (
    Engine,
    UnknownEngineError,
    register_engine,
    registered_engine_names,
)
from .hermes_engine import HermesEngine
from .opencode_events import map_event


def opencode_engine_adapter(settings: Settings) -> Engine:
    """The adapter the registry selects for the OpenCode engine names: the cli adapter.

    OpenCode has no adapter of its own: its provider rows ride the generic cli adapter
    (docs/opencode-cli.md, "The two gates and their truth table"). While its gate is closed
    the request is refused with the typed UnknownEngineError of the registry
    (engine_contract.py:55), naming the flag that closed it: the gate-OFF branch selects no
    adapter, never a claude, cli-without-its-gate or hermes fallback.
    """
    closed_flags = [
        flag
        for flag in engine_gate_flags(OPENCODE_TEMPLATE_NAMES[0], OPENCODE_TEMPLATE_NAMES[0])
        if not getattr(settings, flag, False)
    ]
    if closed_flags:
        raise UnknownEngineError(
            f"engine {OPENCODE_TEMPLATE_NAMES[0]!r} and {OPENCODE_TEMPLATE_NAMES[1]!r} run "
            f"on the {CLI_ENGINE_NAME!r} adapter, which the registry does not hold while "
            f"{', '.join(closed_flags)} is off"
        )
    return CliEngine(settings)


# one entry per built-in engine; each migration task appends its engine here. The registry calls
# the factory with the settings of the app that asks for the engine.
# opencode rides "cli": its engine names select the gate guard above, not an adapter of their
# own; its spec is the provider row and its mapper the hook below.
BUILTIN_ADAPTERS: list[tuple[str, Callable[[Settings], Engine]]] = [
    ("claude", ClaudeEngine),
    ("hermes", HermesEngine),
    ("codex", CodexEngine),
    ("cli", CliEngine),
    (OPENCODE_TEMPLATE_NAMES[0], opencode_engine_adapter),
    (OPENCODE_TEMPLATE_NAMES[1], opencode_engine_adapter),
]

#: the mapper the opencode provider row names (provider_templates.json "mapper": "opencode") and
# the alias the cli spec examples use (docs/engine-contract.md): the hook of the generic cli
# engine, filled at runner start so the engine itself names no engine-specific mapper.
OPENCODE_MAPPER_NAME = "opencode"
OPENCODE_MAPPER_ALIAS = "opencode_events"
JSONL_MAPPERS[OPENCODE_MAPPER_NAME] = map_event
JSONL_MAPPERS[OPENCODE_MAPPER_ALIAS] = map_event

def register_builtin_engines(settings: Settings | None = None) -> None:
    """Register every built-in adapter; repeated calls (tests create the app many times) no-op.

    shortcut: the guard skips names already in the registry instead of raising the duplicate
    error; upgrade if a migration ever needs to replace an adapter at start-up."""
    gate = settings or Settings.from_env()
    for name, factory in BUILTIN_ADAPTERS:
        if name in registered_engine_names():
            continue
        if name == "claude" and not gate.claude_engine_enabled:
            # the adapter is written but not registered: Claude Code runs keep the inline branch
            # of runs.py, as they do today (docs/engine-contract.md, "Flags")
            continue
        if name == CLI_ENGINE_NAME and not CliEngine(gate).enabled():
            # the adapter is written but not registered: cli-engine providers keep the inline
            # branch of runs.py, as they do today (docs/engine-contract.md, "Flags")
            continue
        if name in OPENCODE_TEMPLATE_NAMES and not CliEngine(gate).enabled():
            # the OpenCode engine names stay unknown while the cli adapter they ride on is not
            # registered: the registry's own refusal lists the registered engines, and the guard
            # above never sees a closed cli gate (docs/opencode-cli.md, "The two gates")
            continue
        register_engine(name, factory)
