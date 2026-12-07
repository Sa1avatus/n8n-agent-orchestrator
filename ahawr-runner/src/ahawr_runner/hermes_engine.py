"""The Hermes engine adapter: the six operations of ``Engine`` for a provider with ENGINE=hermes.

Each operation calls the code that already performs it for hermes runs: the gateway client
``hermes_run.py`` (start, stream, poll, stop), the payload mapping ``hermes_events.py`` (entries
and failure classes) and the ``hermes_engine_enabled`` setting, the same field ``runs.py`` reads
at every hermes dispatch (runs.py:434, runs.py:589). The run row, the event log and the session
row stay with the run manager, and the gateway supervision of ``hermes_gateway.py`` is outside the
six operations (docs/engine-contract.md, "execute").
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from typing import Any

from . import hermes_events, hermes_run
from .claude_cli import Outcome
from .config import ProviderProfile, Settings

log = logging.getLogger(__name__)


class HermesEngine:
    """A Hermes run as the contract sees it: start the gateway run, stream its live events, poll
    it to a terminal status, stop it on request."""

    def __init__(self, settings: Settings | None = None) -> None:
        """The registry builds the adapter with the settings of the app that asks; the default is
        for the callers that construct it without settings."""
        self._settings = settings or Settings.from_env()
        # run_id -> (profile, gateway run id), set when the gateway run starts
        self._gateway_runs: dict[str, tuple[ProviderProfile, str]] = {}
        # shortcut: the tool counter is per engine instance, not per run; upgrade when map_event
        # carries the run id (the contract signature does not).
        self._tool_count = 0

    def enabled(self) -> bool:
        """The gate of the engine: the same flag every hermes dispatch in ``runs.py`` checks."""
        return self._settings.hermes_engine_enabled

    def bind(self, session_id: str, cwd: str, role: str, fresh: bool) -> tuple[str, bool, bool]:
        """(id the run continues, resume?, created?) for a Hermes run: a known session resumes
        its stored gateway id, a fresh retry or a new run starts a new gateway session
        (runs.py:440-448).

        shortcut: the adapter has no store handle, so it sees only the session id the run carries,
        not the gateway id the session row stores; upgrade when the registry dispatch passes the
        store to bind."""
        if session_id and not fresh:
            return session_id, True, False
        return session_id or str(uuid.uuid4()), False, True

    async def execute(self, manager: Any, run_id: str, request: dict[str, Any]) -> None:
        """The dispatch route of ENGINE=hermes: the gateway calls of ``hermes_run.py``, the entries
        of ``hermes_events.py``, the run record finished through the manager.

        shortcut: the telemetry and session-tail watchers of runs.py:850-866 are not here; upgrade
        when the registry dispatch replaces the hermes branch in ``runs.py``."""
        provider = request.get("provider")
        prompt = str(request.get("prompt") or "")
        model = str(request.get("model") or self._settings.default_model)
        role = str(request.get("role") or "")
        cwd = str(request.get("cwd") or "")
        gateway_session = str(request.get("gateway_session") or "")
        session_id = str((manager.store.get_run(run_id) or {}).get("session_id", ""))
        stop_stream = threading.Event()
        try:
            if not isinstance(provider, ProviderProfile):
                raise hermes_run.HermesError("the run has no provider profile")
            gateway_run_id, response_session = await asyncio.to_thread(
                hermes_run.start_run, provider, prompt, model, gateway_session, cwd
            )
            self._gateway_runs[run_id] = (provider, gateway_run_id)
            if response_session:
                manager.store.bind_session(session_id, response_session, cwd, role)
            stream = asyncio.create_task(
                asyncio.to_thread(
                    hermes_run.stream_events,
                    provider,
                    gateway_run_id,
                    lambda event: self._add_live(manager, run_id, event),
                    stop_stream,
                )
            )
            try:
                result = await asyncio.to_thread(hermes_run.poll_run, provider, gateway_run_id)
            finally:
                stop_stream.set()
                await stream
            poll_count = int(result.get("poll_count") or 0)
            step = hermes_events.usage_step(result.get("usage") or {}, model)
            entries = hermes_events.result_entries(result, run_id, poll_count)
            if step:
                entries.insert(0, step)
            for entry in entries:
                manager.events.add(run_id, entry)
            details: dict[str, Any] = {"poll_count": poll_count}
            if step:
                details["num_turns"] = 1
            outcome = self._outcome(result, details, run_id in manager._cancelled)
            manager._finish(run_id, outcome, None)
        except hermes_run.HermesError as exc:
            manager._finish(
                run_id,
                Outcome(
                    "failed",
                    error_code="provider_error",
                    error_message=f"Hermes gateway call failed: {exc}",
                    http_code=exc.http_code,
                ),
                None,
            )
        finally:
            stop_stream.set()
            self._gateway_runs.pop(run_id, None)

    def cancel(self, run_id: str) -> dict[str, Any] | None:
        """Stop the gateway run this engine started; a run with no gateway run yet (queued, or
        started on another engine) has nothing to stop, and the gateway has no process to signal."""
        entry = self._gateway_runs.pop(run_id, None)
        if entry is None:
            return None
        provider, gateway_run_id = entry
        try:
            return hermes_run.cancel_run(provider, gateway_run_id)
        except hermes_run.HermesError as exc:
            log.warning("Hermes cancel dispatch failed for run %s: %s", run_id, exc)
            return None

    def map_event(self, raw: Any) -> dict[str, Any] | list[dict[str, Any]] | None:
        """One gateway event to its runner entry through ``hermes_events.live_entry``: a live tool,
        reasoning or task event gets one, any other event gets none.

        shortcut: the poll payloads are mapped in ``execute``, where the run id and the poll number
        ``result_entries`` needs are known; upgrade when map_event carries them."""
        if not isinstance(raw, dict):
            return None
        if raw.get("event") == "tool.started":
            self._tool_count += 1
        return hermes_events.live_entry(raw, self._tool_count)

    def classify_failure(self, result: Any) -> str | None:
        """One of the failure classes for a Hermes payload, None when the payload did not fail."""
        if not isinstance(result, dict):
            return None
        failure = hermes_events.classify_failure(result, None)
        return failure[0] if failure else None

    def _add_live(self, manager: Any, run_id: str, event: dict[str, Any]) -> None:
        """One stream event of a running run to the event log, through the same entry map as
        ``map_event``."""
        entry = self.map_event(event)
        if isinstance(entry, dict):
            manager.events.add(run_id, entry)

    def _outcome(self, result: dict[str, Any], details: dict[str, Any], cancelled: bool) -> Outcome:
        """The run outcome of the terminal payload: cancelled when the manager asked for it, the
        failure class of ``hermes_events.classify_failure`` in the details when it failed."""
        output = str(result.get("output") or "")
        if cancelled:
            return Outcome("cancelled", output, "cancelled", "Run was cancelled.", None, details)
        failure = hermes_events.classify_failure(result, None)
        if failure is None:
            return Outcome("completed", output, details=details)
        failure_class, code = failure
        details["failure_class"] = failure_class
        message = str(result.get("error") or f"Hermes run finished on route {code}.")
        return Outcome("failed", output, code, message, None, details)
