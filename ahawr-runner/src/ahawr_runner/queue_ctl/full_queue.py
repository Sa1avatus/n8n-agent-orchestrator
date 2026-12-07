"""Wiring of the full queue loop, used when QUEUE_N8N_LAUNCH is "1" (OFF by default)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from pathlib import Path

import httpx

from .. import settings_defaults
from ..n8n_client import N8nClientError, RestN8nClient, Transport, _httpx_transport
from .board_queue import BoardQueue
from .dispatch_trigger import GET_MISSION_NODE, credential_id
from .mission_store import MissionStore, MissionStoreError, connect_from_env
from .n8n_launch import (
    DEFAULT_WEBHOOK_PATH,
    DEFAULT_WORKFLOW_NAME,
    STEPS_FILE_NAME,
    PreparedLauncher,
    Trigger,
    load_plan,
)
from .notices import send_notice
from .patching import PatchError
from .selection import DASHBOARD
from .state_store import DispatchClaimStore, state_dir_from_env
from .supervise import QueueSupervisor
from .webhook_client import (
    BASE_URL_ENV,
    WEBHOOK_PATH_ENV,
    WEBHOOK_ROUTE,
    WEBHOOK_TOKEN_ENV,
    WebhookDispatchClient,
)

logger = logging.getLogger("ahawr_runner.queue_ctl.full_queue")

LAUNCH_FLAG_ENV = "QUEUE_N8N_LAUNCH"
OPS_DIR_ENV = "QUEUE_OPS_DIR"
# the checkout layout: some patches read repository files relative to the ops folder
DEFAULT_OPS_DIR = "/repo/data-tables/ops"
API_KEY_ENV = "N8N_API_KEY"
WORKFLOW_NAME_ENV = "QUEUE_N8N_WORKFLOW_NAME"
RUNNER_KEY_ENV = "CLAUDE_RUNNER_API_KEY"
ALERT_PATH_ENV = "AHAWR_ALERT_WEBHOOK_PATH"
NOTICE_TIMEOUT_SECONDS = 20.0
TIMEOUT_COUNTS_NAME = "timeout_relaunch_counts.json"


def full_queue_enabled(environ: Mapping[str, str]) -> bool:
    return (environ.get(LAUNCH_FLAG_ENV) or "").strip() == "1"


class RunningExecutions:
    """The mission of the running execution: the workflow's own Get Mission filter names it."""

    def __init__(self, client: RestN8nClient, workflow_id: Callable[[], str]) -> None:
        self._client = client
        self._workflow_id = workflow_id

    def running_mission(self) -> str | None:
        workflow_id = self._workflow_id()
        if not self._client.has_running_execution(workflow_id):
            return None
        for node in self._client.export_workflow(workflow_id).get("nodes", []):
            if node.get("name") == GET_MISSION_NODE:
                return str(node["parameters"]["filters"]["conditions"][0]["keyValue"])
        raise N8nClientError(f"workflow {workflow_id} has no {GET_MISSION_NODE!r} node")


class WebhookNotices:
    """Telegram through the n8n alert webhook: the bot token stays in n8n."""

    def __init__(
        self,
        environ: Mapping[str, str],
        store: MissionStore,
        transport: Transport = _httpx_transport,
    ) -> None:
        self._base_url = (environ.get(BASE_URL_ENV) or "").rstrip("/")
        self._path = (environ.get(ALERT_PATH_ENV) or "").strip()
        self._store = store
        self._transport = transport

    def send(self, text: str, mission_id: str = "") -> bool:
        logger.info("notice %s: %s", mission_id, text)
        if not self._base_url or not self._path:
            logger.warning("%s is not set: the notice stays in the log", ALERT_PATH_ENV)
            return False
        return send_notice(self._post, text)

    def _post(self, text: str) -> bool:
        try:
            chat_id = self._store.chat_id()
            if not chat_id:
                return False
            reply = self._transport(
                "POST",
                self._base_url + WEBHOOK_ROUTE + self._path,
                {},
                {"chat_id": chat_id, "text": text},
                NOTICE_TIMEOUT_SECONDS,
            )
        except (MissionStoreError, httpx.HTTPError) as exc:
            # the path is a secret: only the error type goes to the log
            logger.warning("notice not sent: %s", type(exc).__name__)
            return False
        return reply.status_code == 200


def run_full_queue(environ: Mapping[str, str], stop: threading.Event) -> str:
    """Build the parts from the environment and run the loop; why it stopped."""
    ops_dir = Path(environ.get(OPS_DIR_ENV) or DEFAULT_OPS_DIR)
    state_dir = state_dir_from_env(environ)
    state_dir.mkdir(parents=True, exist_ok=True)
    # a broken plan file is a config error now, not at the first launch
    load_plan(ops_dir / STEPS_FILE_NAME)
    store = MissionStore(connect_from_env(environ))
    client = RestN8nClient(environ.get(BASE_URL_ENV) or "", API_KEY_ENV)
    dispatcher = WebhookDispatchClient(
        # one try per launch: the supervisor retries after it has looked for a running execution
        DispatchClaimStore(state_dir),
        max_attempts=1,
        environ=environ,
    )
    token = (environ.get(WEBHOOK_TOKEN_ENV) or "").strip()
    trigger = Trigger(
        credential_id=lambda: credential_id(client, token, state_dir),
        path=(environ.get(WEBHOOK_PATH_ENV) or "").strip() or DEFAULT_WEBHOOK_PATH,
        workflow_name=(environ.get(WORKFLOW_NAME_ENV) or "").strip() or DEFAULT_WORKFLOW_NAME,
    )
    launcher = PreparedLauncher(client, store, dispatcher, ops_dir, trigger)
    supervisor = QueueSupervisor(
        BoardQueue(
            DASHBOARD,
            settings_defaults.runner_url(),
            state_dir / TIMEOUT_COUNTS_NAME,
            runner_key=environ.get(RUNNER_KEY_ENV) or "",
        ),
        launcher,
        store,
        RunningExecutions(client, launcher.workflow_id),
        WebhookNotices(environ, store),
        stop_requested=stop.is_set,
        sleep=lambda seconds: _wait(stop, seconds),
    )
    try:
        return supervisor.run()
    except (PatchError, MissionStoreError) as exc:
        logger.error("queue stopped: %s", exc)
        return "error"


def _wait(stop: threading.Event, seconds: float) -> None:
    """Sleep the full time: a stop request waits for the mission boundary, it does not cut polls."""
    if stop.is_set():
        threading.Event().wait(seconds)
    else:
        stop.wait(seconds)
