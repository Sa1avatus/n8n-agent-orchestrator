"""Tests for data-tables/ops/queue_webhook_trigger_patch.py (T017): the live workflow
gets a POST webhook beside the Manual Trigger.

The patch adds a Webhook node (Header Auth by credential name, never a token value) and
an early Respond to Webhook answering HTTP 202 with mission_id, dispatch_id and
execution_id, and connects the webhook to Get Mission, the existing mission path. The
Manual Trigger node and its connection stay byte-for-byte as in the export. Re-running
the patch changes nothing; a missing or doubled anchor exits with the anchor named.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

OPS_DIR = Path(__file__).resolve().parents[2] / "data-tables" / "ops"
PATCH_PATH = OPS_DIR / "queue_webhook_trigger_patch.py"
EXPORT_COPY = OPS_DIR / "wf_next.json"
JS_CHECK = OPS_DIR / "js_syntax_check.js"

needs_patch = pytest.mark.skipif(
    not PATCH_PATH.is_file(), reason=f"ops patch missing: {PATCH_PATH}"
)
needs_export = pytest.mark.skipif(
    not EXPORT_COPY.is_file(), reason=f"export copy missing: {EXPORT_COPY}"
)
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def load_patch() -> ModuleType:
    spec = importlib.util.spec_from_file_location("queue_webhook_trigger_patch", PATCH_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fixture_workflow() -> dict[str, Any]:
    """A stand-in of the live export: the Manual Trigger feeds Get Mission."""
    return {
        "nodes": [
            {"name": "When clicking ‘Execute workflow’", "type": "n8n-nodes-base.manualTrigger"},
            {"name": "Get Mission", "type": "n8n-nodes-base.dataTable", "parameters": {}},
        ],
        "connections": {
            "When clicking ‘Execute workflow’": {
                "main": [[{"node": "Get Mission", "type": "main", "index": 0}]]
            }
        },
    }


def node_by_name(workflow: dict[str, Any], name: str) -> dict[str, Any]:
    return next(node for node in workflow["nodes"] if node.get("name") == name)


@needs_patch
def test_patch_is_idempotent_and_keeps_the_manual_trigger() -> None:
    patch = load_patch()
    flow = fixture_workflow()
    manual_before = json.dumps(node_by_name(flow, patch.MANUAL_TRIGGER), sort_keys=True)
    links_before = json.dumps(flow["connections"][patch.MANUAL_TRIGGER], sort_keys=True)
    assert patch.patch(flow) is True
    once = json.dumps(flow, sort_keys=True)
    assert patch.patch(flow) is False
    assert json.dumps(flow, sort_keys=True) == once
    assert json.dumps(node_by_name(flow, patch.MANUAL_TRIGGER), sort_keys=True) == manual_before
    assert json.dumps(flow["connections"][patch.MANUAL_TRIGGER], sort_keys=True) == links_before


@needs_patch
def test_patch_refuses_a_missing_or_doubled_anchor() -> None:
    patch = load_patch()
    without_trigger = {"nodes": [{"name": "Get Mission"}], "connections": {}}
    with pytest.raises(SystemExit) as caught:
        patch.patch(without_trigger)
    assert patch.MANUAL_TRIGGER in str(caught.value)

    doubled = fixture_workflow()
    doubled["nodes"].append({"name": "When clicking ‘Execute workflow’"})
    with pytest.raises(SystemExit) as caught:
        patch.patch(doubled)
    assert patch.MANUAL_TRIGGER in str(caught.value)

    half = fixture_workflow()
    patch.patch(half)
    half["nodes"] = [node for node in half["nodes"] if node["name"] != patch.RESPOND_NODE]
    with pytest.raises(SystemExit) as caught:
        patch.patch(half)
    assert patch.RESPOND_NODE in str(caught.value)


@needs_patch
def test_token_is_only_a_credential_name_never_a_value() -> None:
    patch = load_patch()
    flow = fixture_workflow()
    assert patch.patch(flow) is True
    dumped = json.dumps(flow)
    assert dumped.count(patch.CREDENTIAL_NAME) == 1
    credential = node_by_name(flow, patch.WEBHOOK_NODE)["credentials"][patch.CREDENTIAL_TYPE]
    assert credential == {"name": patch.CREDENTIAL_NAME}
    assert "id" not in credential


@needs_patch
def test_webhook_merges_into_the_mission_path_and_acks_early() -> None:
    patch = load_patch()
    flow = fixture_workflow()
    assert patch.patch(flow) is True
    webhook = node_by_name(flow, patch.WEBHOOK_NODE)
    respond = node_by_name(flow, patch.RESPOND_NODE)
    assert webhook["parameters"]["httpMethod"] == "POST"
    assert webhook["parameters"]["responseMode"] == "responseNode"
    assert webhook["parameters"]["authentication"] == "headerAuth"
    assert respond["parameters"]["options"]["responseCode"] == 202
    branch = flow["connections"][patch.WEBHOOK_NODE]["main"][0]
    assert [link["node"] for link in branch] == [patch.RESPOND_NODE, patch.GET_MISSION]
    assert len(flow["connections"][patch.MANUAL_TRIGGER]["main"]) == 1


@needs_patch
@needs_node
def test_ack_body_resolves_in_node(tmp_path: Path) -> None:
    """The ack body is one `={{ ... }}` expression: the resolved ack is valid JSON with the
    three fields, and a posted body without the ids still answers with JSON null."""
    patch = load_patch()
    flow = fixture_workflow()
    assert patch.patch(flow) is True
    body = node_by_name(flow, patch.RESPOND_NODE)["parameters"]["responseBody"]
    script = (
        f"const text = {json.dumps(body)};\n"
        "const expression = text.match(/^=\\{\\{([\\s\\S]*)\\}\\}$/)[1];\n"
        "const resolve = (item) => {\n"
        "  const $json = item;\n"
        "  const $execution = {id: 'exec-42'};\n"
        "  return JSON.parse(eval(expression));\n"
        "};\n"
        "const withIds = {body: {mission_id: 'ahawr-queue', dispatch_id: 'disp-1'}};\n"
        "console.log(JSON.stringify([resolve(withIds), resolve({})]));\n"
    )
    path = tmp_path / "ack.js"
    path.write_text(script, encoding="utf-8")
    done = subprocess.run(["node", str(path)], capture_output=True, text=True, check=True)
    acks = json.loads(done.stdout)
    assert acks[0] == {
        "status": "dispatched",
        "mission_id": "ahawr-queue",
        "dispatch_id": "disp-1",
        "execution_id": "exec-42",
    }
    assert acks[1] == {
        "status": "dispatched",
        "mission_id": None,
        "dispatch_id": None,
        "execution_id": "exec-42",
    }


@needs_patch
@needs_export
def test_patch_on_an_export_copy_leaves_the_manual_trigger_and_the_ack(tmp_path: Path) -> None:
    """The CLI run twice on a copy of the live export: the first adds the webhook and the
    ack, the second writes the same bytes; the export file itself is untouched."""
    source_sha = hashlib.sha256(EXPORT_COPY.read_bytes()).hexdigest()
    copy = tmp_path / "wf_copy.json"
    shutil.copyfile(EXPORT_COPY, copy)
    first = subprocess.run(
        [sys.executable, str(PATCH_PATH), str(copy), str(copy)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "patched" in first.stdout
    after_first = copy.read_bytes()
    second = subprocess.run(
        [sys.executable, str(PATCH_PATH), str(copy), str(copy)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "already patched" in second.stdout
    assert copy.read_bytes() == after_first
    assert hashlib.sha256(EXPORT_COPY.read_bytes()).hexdigest() == source_sha

    flow = json.loads(copy.read_text(encoding="utf-8"))
    flow = flow[0] if isinstance(flow, list) else flow
    patch_module = load_patch()
    webhook = node_by_name(flow, patch_module.WEBHOOK_NODE)
    assert webhook["parameters"]["path"] == patch_module.WEBHOOK_PATH
    assert len([n for n in flow["nodes"] if n.get("name") == patch_module.MANUAL_TRIGGER]) == 1
    assert json.dumps(flow["connections"][patch_module.MANUAL_TRIGGER]) == json.dumps(
        {"main": [[{"node": "Get Mission", "type": "main", "index": 0}]]}
    )
    assert json.dumps(flow).count(patch_module.CREDENTIAL_NAME) == 1


@needs_patch
@needs_export
@needs_node
def test_patched_export_copy_passes_the_js_syntax_check(tmp_path: Path) -> None:
    copy = tmp_path / "wf_copy.json"
    shutil.copyfile(EXPORT_COPY, copy)
    subprocess.run(
        [sys.executable, str(PATCH_PATH), str(copy), str(copy)],
        capture_output=True,
        text=True,
        check=True,
    )
    done = subprocess.run(
        ["node", str(JS_CHECK), str(copy)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert "bad 0" in done.stdout, done.stdout + done.stderr
