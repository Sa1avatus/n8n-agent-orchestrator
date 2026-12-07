"""The Codex engine adapter: the six operations of ``Engine`` for a provider with ENGINE=codex.

Each operation calls the code that already performs it for Codex runs: the process and stream
work of ``codex_run.py`` (bind, execute), the JSONL line mapping of ``codex_events.py``, the
app-server variant ``codex_appserver.AppServerMapper`` when ``settings.codex_app_server`` is on
(the same switch ``codex_run.execute`` uses, codex_run.py:127-129), and the failure classes of
``codex_events.classify_failure``. No setting gates codex: the value is accepted by the provider
ENGINE validation with no flag around it (config.py:201), so ``enabled`` reports True. The run
row, the event log and the process supervision stay with the run manager
(docs/engine-contract.md, "cancel").
"""

from __future__ import annotations

from typing import Any

from . import codex_events, codex_run
from .codex_appserver import AppServerMapper
from .config import ProviderProfile, Settings
from .store import Store


class CodexEngine:
    """A Codex run as the contract sees it: bind the captured thread id, run the CLI process,
    map its JSONL lines, classify its failure; stop nothing, the manager owns the process."""

    def __init__(self, settings: Settings | None = None) -> None:
        """The registry builds the adapter with the settings of the app that asks; the default is
        for the callers that construct it without settings."""
        self._settings = settings or Settings.from_env()
        # shortcut: bind and map_event carry no store handle and no run model in their contract
        # signatures, so the adapter opens its own store lazily and keeps one mapper built from
        # the settings model; upgrade when the registry dispatch passes the manager's store and
        # the run's model.
        self._store: Store | None = None
        self._mapper = (
            AppServerMapper(self._settings.default_model)
            if self._settings.codex_app_server
            else codex_events.CodexEventMapper()
        )

    def enabled(self) -> bool:
        """The gate of the engine: no setting gates codex, the ENGINE value is accepted without a
        flag (config.py:201), so an engine with no gate reports True."""
        return True

    def bind(self, session_id: str, cwd: str, role: str, fresh: bool) -> tuple[str, bool, bool]:
        """(id the run continues, resume?, created?) for a Codex run: a captured thread id
        resumes, a fresh retry rebinds the row to the runner session id (codex_run.py:42-56)."""
        if self._store is None:
            self._store = Store(self._settings.data_dir / "runner.sqlite")
        return codex_run.bind(self._store, session_id, cwd, role, fresh)

    async def execute(self, manager: Any, run_id: str, request: dict[str, Any]) -> None:
        """The dispatch route of ENGINE=codex: the CLI process of ``codex_run.execute``, its
        entries through the mapper, the run record finished through the manager. The thread id is
        the session id the bind captured, resumed only when one exists.

        shortcut: the telemetry and transcript paths of runs.py:1064-1123 are not here; upgrade
        when the registry dispatch replaces the codex branch in ``runs.py``."""
        provider = request.get("provider")
        prompt = str(request.get("prompt") or "")
        model = str(request.get("model") or self._settings.default_model)
        role = str(request.get("role") or "")
        cwd = str(request.get("cwd") or "")
        thread_id = str(request.get("gateway_session") or "")
        if not isinstance(provider, ProviderProfile):
            raise ValueError("the run has no provider profile")
        await codex_run.execute(
            manager, run_id, prompt, model, role, thread_id, bool(thread_id), cwd, provider
        )

    def cancel(self, run_id: str) -> dict[str, Any] | None:
        """A Codex run has no engine-owned stop: the manager terminates the CLI process it
        spawned (runs.py:1010-1028), so the engine has nothing to stop."""
        del run_id
        return None

    def map_event(self, raw: Any) -> dict[str, Any] | list[dict[str, Any]] | None:
        """One JSONL line of the Codex stream to its runner entries, in order; anything that is
        not a line maps to nothing."""
        if not isinstance(raw, str):
            return None
        entries = self._mapper.feed(raw)
        return entries or None

    def classify_failure(self, result: Any) -> str | None:
        """One of the failure classes for a Codex result, None when it did not fail. The result
        carries the ``turn.failed`` event and the exit code of the CLI process."""
        if not isinstance(result, dict):
            return None
        failure = codex_events.classify_failure(result.get("turn_failed"), result.get("exit_code"))
        return failure[0] if failure else None
