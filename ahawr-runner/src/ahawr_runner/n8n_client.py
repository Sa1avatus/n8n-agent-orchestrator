"""n8n client: the public REST API behind a Protocol, so the queue needs no docker for it."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any, Protocol
from urllib.parse import quote

import httpx

REQUEST_TIMEOUT_SECONDS = 30.0
API_KEY_HEADER = "X-N8N-API-KEY"
# Top-level fields of an export that the public API rejects on PUT.
READ_ONLY_WORKFLOW_FIELDS = ("id", "versionId", "active", "createdAt", "updatedAt")

# Transport: (method, url, headers, json body, timeout seconds) -> response.
Transport = Callable[[str, str, dict[str, str], dict[str, Any] | None, float], httpx.Response]


class N8nClientError(RuntimeError):
    """An n8n call failed; the message never holds the API key."""


class N8nClient(Protocol):
    def export_workflow(self, workflow_id: str) -> dict[str, Any]: ...

    def import_workflow(self, workflow_id: str, workflow: dict[str, Any]) -> None: ...

    def activate(self, workflow_id: str) -> None: ...

    def start_mission(self, mission_id: str) -> None: ...


def _httpx_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict[str, Any] | None,
    timeout_seconds: float,
) -> httpx.Response:
    return httpx.request(method, url, headers=headers, json=body, timeout=timeout_seconds)


class RestN8nClient:
    def __init__(
        self,
        base_url: str,
        api_key_env: str,
        transport: Transport = _httpx_transport,
        timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key_env = api_key_env
        self._transport = transport
        self._timeout_seconds = timeout_seconds

    def __repr__(self) -> str:
        return f"RestN8nClient(base_url={self._base_url!r}, {API_KEY_HEADER}='***')"

    def export_workflow(self, workflow_id: str) -> dict[str, Any]:
        reply = self._call("GET", f"/api/v1/workflows/{workflow_id}")
        try:
            workflow = reply.json()
        except ValueError as exc:
            raise N8nClientError(f"n8n GET workflow {workflow_id}: reply is not JSON") from exc
        if not isinstance(workflow, dict):
            raise N8nClientError(f"n8n GET workflow {workflow_id}: reply is not an object")
        return workflow

    def import_workflow(self, workflow_id: str, workflow: dict[str, Any]) -> None:
        body = {k: v for k, v in workflow.items() if k not in READ_ONLY_WORKFLOW_FIELDS}
        self._call("PUT", f"/api/v1/workflows/{workflow_id}", body)

    def activate(self, workflow_id: str) -> None:
        self._call("POST", f"/api/v1/workflows/{workflow_id}/activate")

    def find_workflow(self, name: str) -> str:
        """The id of the one workflow with exactly this name."""
        path = f"/api/v1/workflows?name={quote(name)}&limit=50"
        try:
            rows = self._call("GET", path).json()["data"]
            ids = [str(row["id"]) for row in rows if row["name"] == name]
        except (ValueError, KeyError, TypeError) as exc:
            raise N8nClientError(f"n8n GET workflows: reply has no data list: {exc}") from exc
        if len(ids) != 1:
            raise N8nClientError(f"n8n has {len(ids)} workflows named {name!r}, one is needed")
        return ids[0]

    def create_credential(self, name: str, kind: str, data: dict[str, str]) -> str:
        body = {"name": name, "type": kind, "data": data}
        reply = self._call("POST", "/api/v1/credentials", body)
        try:
            return str(reply.json()["id"])
        except (ValueError, KeyError, TypeError) as exc:
            raise N8nClientError("n8n POST credentials: reply has no id") from exc

    def has_running_execution(self, workflow_id: str) -> bool:
        """True while an execution of the workflow runs or waits."""
        for status in ("running", "waiting"):
            path = f"/api/v1/executions?workflowId={workflow_id}&status={status}&limit=1"
            try:
                rows = self._call("GET", path).json()["data"]
            except (ValueError, KeyError, TypeError) as exc:
                raise N8nClientError(f"n8n GET executions: reply has no data list: {exc}") from exc
            if rows:
                return True
        return False

    def start_mission(self, mission_id: str) -> None:
        # shortcut: launch_mission.sh starts the run with `docker exec n8n-exec-dt.js`; the public
        # API has no execute route, so it stays an operator step until a flagged trigger exists.
        raise N8nClientError(f"start_mission {mission_id}: no n8n REST route, operator step")

    def _call(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        key = os.environ.get(self._api_key_env, "")
        if not key:
            raise N8nClientError(f"n8n API key variable {self._api_key_env} is not set")
        url = self._base_url + path
        try:
            reply = self._transport(
                method, url, {API_KEY_HEADER: key}, body, self._timeout_seconds
            )
        except httpx.HTTPError as exc:
            raise N8nClientError(
                f"n8n {method} {path}: {type(exc).__name__}"
            ) from None
        if reply.status_code >= 400:
            raise N8nClientError(f"n8n {method} {path}: HTTP {reply.status_code}")
        return reply
