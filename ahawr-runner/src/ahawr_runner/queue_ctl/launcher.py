"""Mission launchers of the queue controller: the n8n patch path, and the webhook dispatch."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from ahawr_runner.n8n_client import N8nClient, N8nClientError
from ahawr_runner.queue_ctl.patching import PatchError, PatchStep, apply_patches, check_syntax
from ahawr_runner.queue_ctl.webhook_client import DispatchError, DispatchOutcome

logger = logging.getLogger(__name__)


class N8nLauncher:
    """Implements the Launcher Protocol of loop.py on top of the N8nClient Protocol."""

    def __init__(
        self,
        client: N8nClient,
        workflow_id: str,
        steps: Sequence[PatchStep],
        work_dir: Path,
    ) -> None:
        self._client = client
        self._workflow_id = workflow_id
        self._steps = steps
        self._work_dir = work_dir

    def start(self, mission_id: str) -> bool:
        try:
            workflow = self._client.export_workflow(self._workflow_id)
            patched = apply_patches(workflow, self._steps, self._work_dir)
            check_syntax(patched, self._work_dir)
            self._client.import_workflow(self._workflow_id, patched)
            self._client.activate(self._workflow_id)
            self._client.start_mission(mission_id)
        except (PatchError, N8nClientError):
            logger.exception("mission %s did not start", mission_id)
            return False
        return True


class CommandFallback(Protocol):
    """An operator command launcher used when the webhook dispatch did not go out."""

    def start(self, mission_id: str) -> bool: ...

    def close(self) -> None: ...


class DispatchClient(Protocol):
    """The dispatch side of WebhookDispatchClient: one POST, one typed outcome."""

    def dispatch(self, mission_id: str, dispatch_id: str) -> DispatchOutcome: ...


class WebhookLauncher:
    """Starts a mission with the webhook dispatch; the command launcher is the fallback only.

    shortcut: the dispatch webhook trigger is not in the live workflow yet, so the dispatch
    flag ships OFF and the operator command keeps running; upgrade when the trigger lands.
    """

    def __init__(self, client: DispatchClient, fallback: CommandFallback | None) -> None:
        self._client = client
        self._fallback = fallback

    def start(self, mission_id: str) -> bool:
        try:
            # shortcut: dispatch_id is the mission_id, upgrade when a rerun needs a fresh id
            outcome = self._client.dispatch(mission_id, mission_id)
        except DispatchError as exc:
            logger.warning("mission %s dispatch error: %s", mission_id, exc)
            return self._start_fallback(mission_id)
        if outcome.is_sent():
            logger.info("mission %s dispatched: %s", mission_id, outcome.state)
            return True
        logger.warning("mission %s not dispatched: %s", mission_id, outcome.reason)
        return self._start_fallback(mission_id)

    def _start_fallback(self, mission_id: str) -> bool:
        if self._fallback is None:
            logger.error("mission %s: no dispatch and no fallback command", mission_id)
            return False
        return self._fallback.start(mission_id)

    def close(self) -> None:
        if self._fallback is not None:
            self._fallback.close()
