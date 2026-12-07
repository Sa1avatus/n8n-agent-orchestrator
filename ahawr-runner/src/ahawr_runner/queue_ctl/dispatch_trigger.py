"""The dispatch webhook of the main workflow: its two nodes and the n8n credential they check.

Both are made here at launch time, so an install needs no manual step in n8n: the password is
generated into .env (scripts/setup_env.py) and stored in n8n through the public API.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from pathlib import Path
from typing import Any, Protocol

from .patching import PatchError
from .webhook_client import TOKEN_HEADER

logger = logging.getLogger("ahawr_runner.queue_ctl.dispatch_trigger")

GET_MISSION_NODE = "Get Mission"
WEBHOOK_NODE = "Queue Dispatch Webhook"
RESPOND_NODE = "Dispatch Ack 202"
CREDENTIAL_NAME = "QUEUE_N8N_WEBHOOK_TOKEN"
CREDENTIAL_TYPE = "httpHeaderAuth"
CREDENTIAL_FILE_NAME = "webhook_credential.json"
WEBHOOK_TYPE_VERSION = 2
RESPOND_TYPE_VERSION = 1
ACK_RESPONSE_CODE = 202
ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, "ahawr-queue-dispatch")
# where the two nodes sit relative to Get Mission in the editor
WEBHOOK_OFFSET = (-224, -128)
RESPOND_OFFSET = (-416, -256)
# one whole-body expression so a missing id is JSON null, not the string "null"
ACK_BODY = (
    "={{ JSON.stringify({\n"
    '  status: "dispatched",\n'
    "  mission_id: $json.body?.mission_id ?? null,\n"
    "  dispatch_id: $json.body?.dispatch_id ?? null,\n"
    "  execution_id: $execution.id,\n"
    "}) }}"
)


class CredentialApi(Protocol):
    def create_credential(self, name: str, kind: str, data: dict[str, str]) -> str: ...


def _node_id(name: str) -> str:
    return str(uuid.uuid5(ID_NAMESPACE, name))


def _position(anchor: dict[str, Any], offset: tuple[int, int]) -> list[int]:
    x, y = anchor.get("position") or (0, 0)
    return [int(x) + offset[0], int(y) + offset[1]]


def add_trigger(workflow: dict[str, Any], path: str, credential_id: str) -> None:
    """Add the webhook pair beside the manual trigger when missing, and name the credential id."""
    nodes = workflow["nodes"]
    by_name = {node.get("name"): node for node in nodes}
    if GET_MISSION_NODE not in by_name:
        raise PatchError(f"the workflow has no {GET_MISSION_NODE!r} node")
    present = [name for name in (WEBHOOK_NODE, RESPOND_NODE) if name in by_name]
    if len(present) == 1:
        raise PatchError(f"half a dispatch trigger: only {present[0]!r} is there")
    if not present:
        anchor = by_name[GET_MISSION_NODE]
        webhook = {
            "parameters": {
                "path": path,
                "httpMethod": "POST",
                "responseMode": "responseNode",
                "authentication": "headerAuth",
                "options": {},
            },
            "name": WEBHOOK_NODE,
            "type": "n8n-nodes-base.webhook",
            "typeVersion": WEBHOOK_TYPE_VERSION,
            "position": _position(anchor, WEBHOOK_OFFSET),
            "id": _node_id(WEBHOOK_NODE),
            "webhookId": _node_id(WEBHOOK_NODE),
        }
        respond = {
            "parameters": {
                "respondWith": "json",
                "responseBody": ACK_BODY,
                "options": {"responseCode": ACK_RESPONSE_CODE},
            },
            "name": RESPOND_NODE,
            "type": "n8n-nodes-base.respondToWebhook",
            "typeVersion": RESPOND_TYPE_VERSION,
            "position": _position(anchor, RESPOND_OFFSET),
            "id": _node_id(RESPOND_NODE),
        }
        nodes.extend([webhook, respond])
        # the ack answers first, then the item enters the mission path of the manual trigger
        links = [{"node": name, "type": "main", "index": 0} for name in
                 (RESPOND_NODE, GET_MISSION_NODE)]
        workflow["connections"][WEBHOOK_NODE] = {"main": [links]}
        by_name[WEBHOOK_NODE] = webhook
    by_name[WEBHOOK_NODE]["credentials"] = {
        CREDENTIAL_TYPE: {"id": credential_id, "name": CREDENTIAL_NAME}
    }


def credential_id(api: CredentialApi, token: str, state_dir: Path) -> str:
    """The n8n credential that holds this token; made once, and again when the token changes."""
    if not token:
        raise PatchError(f"{CREDENTIAL_NAME} is not set: run scripts/setup_env.py")
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    record = state_dir / CREDENTIAL_FILE_NAME
    try:
        stored = json.loads(record.read_text(encoding="utf-8"))
        if stored["token_sha256"] == digest:
            return str(stored["id"])
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("%s unreadable, a new credential is made: %s", record.name, exc)
    made = api.create_credential(
        CREDENTIAL_NAME, CREDENTIAL_TYPE, {"name": TOKEN_HEADER, "value": token}
    )
    state_dir.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"id": made, "token_sha256": digest}), encoding="utf-8")
    logger.info("n8n credential %s created", CREDENTIAL_NAME)
    return made
