"""The runner engine contract: the ``Engine`` Protocol and the name-to-engine registry.

Six operations, each already performed by at least one of the engines that run today
(docs/engine-contract.md): ``bind``, ``execute``, ``cancel``, ``map_event``,
``classify_failure``, ``enabled``. The failure classes come from ``engine_events.py`` and are
not re-declared here: the four strings exist twice in the code today (``engine_events.py:10-13``
and ``codex_events.py:29-32``), and this module names ``engine_events.py`` as their one source.

No engine is registered yet and nothing imports this module, so the run path is unchanged until
``create_app`` registers the engines (docs/engine-contract.md, "Registered at runner start").
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from .config import Settings
from .engine_events import CONTEXT_OVERFLOW, OTHER, PERMANENT, TRANSIENT

FAILURE_CLASSES = (TRANSIENT, PERMANENT, CONTEXT_OVERFLOW, OTHER)


class Engine(Protocol):
    """What every runner engine must provide; engine modules satisfy it duck-typed."""

    def bind(self, session_id: str, cwd: str, role: str, fresh: bool) -> tuple[str, bool, bool]:
        """Return (claude_session_id, resume, created) for a runner session id."""
        ...

    async def execute(self, manager: Any, run_id: str, request: dict[str, Any]) -> None:
        """Run the engine's own part of a run and finish the run record.

        shortcut: the run manager is typed ``Any`` until ``runs.py`` dispatches through the
        registry, then it becomes ``RunManager``."""
        ...

    def cancel(self, run_id: str) -> dict[str, Any] | None:
        """Stop a run the engine owns (the hermes gateway has no process); None otherwise."""
        ...

    def map_event(self, raw: Any) -> dict[str, Any] | list[dict[str, Any]] | None:
        """Turn one raw line or payload into the event dicts of ``events.py``; None skips it."""
        ...

    def classify_failure(self, result: Any) -> str | None:
        """Return one of ``FAILURE_CLASSES`` for a failed result, or None when it is not one."""
        ...

    def enabled(self) -> bool:
        """Whether this engine may run now; engines with no gate return True."""
        ...


class UnknownEngineError(ValueError):
    """A provider ``ENGINE`` value names an engine the registry does not have.

    It subclasses ``ValueError`` so the provider save path, which catches ``ValueError`` from
    ``config._engine`` today, keeps catching it."""


_engine_factories: dict[str, Callable[[Settings], Engine]] = {}
#: one instance per (engine name, settings): an engine built for one app's settings cannot run
#: under another app's flags.
#: shortcut: the key is id(settings) because Settings holds a dict and is unhashable; upgrade when
#: Settings becomes hashable or the registry keeps one Settings instance per app.
_engine_instances: dict[tuple[str, int], Engine] = {}


def register_engine(name: str, factory: Callable[[Settings], Engine]) -> None:
    """Add one engine under its name; the factory builds the engine with the app's settings.

    Registering the same name twice is an error: a second registration would silently replace
    the engine the provider blocks already point at."""
    if not name:
        raise ValueError("register_engine: the engine name is empty")
    if name in _engine_factories:
        raise ValueError(f"engine {name!r} is already registered")
    _engine_factories[name] = factory


def require_registered_engine(engine_name: str) -> None:
    """Refuse an engine name the registry does not have, naming the registered ones.

    The message is the one the provider form shows when a save is refused for an engine
    (docs/engine-contract.md, "The unknown name")."""
    if engine_name not in _engine_factories:
        raise UnknownEngineError(
            f"engine {engine_name!r} is not registered; "
            f"registered engines: {', '.join(registered_engine_names())}"
        )


def engine_for(engine_name: str, settings: Settings) -> Engine:
    """Return the engine registered under a provider's ``provider.engine`` value, built with the
    settings of the app that asks, so ``enabled()`` reads that app's flags."""
    require_registered_engine(engine_name)
    key = (engine_name, id(settings))
    if key not in _engine_instances:
        _engine_instances[key] = _engine_factories[engine_name](settings)
    return _engine_instances[key]


def registered_engine_names() -> list[str]:
    """Names of the engines in the registry, sorted for a stable error message and form list."""
    return sorted(_engine_factories)
