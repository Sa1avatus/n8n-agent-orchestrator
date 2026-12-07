"""RestN8nClient with a fake transport: no network, the API key never leaks.

The launch flow of the client interface (export, patch, syntax check, import, activate, start) runs
against the recorded fresh export in tests/fixtures, never against AHAWR_Workflow.json.
"""

from __future__ import annotations

import importlib.util
import json
import logging
import shutil
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest

from ahawr_runner.n8n_client import (
    API_KEY_HEADER,
    READ_ONLY_WORKFLOW_FIELDS,
    N8nClientError,
    RestN8nClient,
)
from ahawr_runner.queue_ctl.launcher import N8nLauncher
from ahawr_runner.queue_ctl.patching import (
    COPY_NAME,
    PatchError,
    PatchStep,
    apply_patches,
    check_syntax,
)

KEY_ENV = "TEST_N8N_API_KEY_NAME"
DUMMY_KEY = "dummy-key-0123456789"
BASE_URL = "http://n8n.invalid:5678"
TIMEOUT_SECONDS = 7.5

WORKFLOW: dict[str, Any] = {
    "id": "wf1",
    "versionId": "v1",
    "active": True,
    "createdAt": "2026-01-01T00:00:00Z",
    "updatedAt": "2026-01-02T00:00:00Z",
    "name": "AHAWR",
    "nodes": [{"name": "Start"}],
    "connections": {},
    "settings": {"executionOrder": "v1"},
}


class FakeTransport:
    """One reply per call; the last reply repeats when the flow makes more calls than replies."""

    def __init__(
        self,
        response: httpx.Response | Exception | Sequence[httpx.Response | Exception],
    ) -> None:
        replies: list[httpx.Response | Exception] = (
            list(response) if isinstance(response, Sequence) else [response]
        )
        self.responses = replies
        self.calls: list[tuple[str, str, dict[str, str], dict[str, Any] | None, float]] = []

    def __call__(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: dict[str, Any] | None,
        timeout_seconds: float,
    ) -> httpx.Response:
        self.calls.append((method, url, headers, body, timeout_seconds))
        reply = self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV, DUMMY_KEY)


def _client(transport: FakeTransport) -> RestN8nClient:
    return RestN8nClient(BASE_URL + "/", KEY_ENV, transport, TIMEOUT_SECONDS)


def test_export_uses_get_and_returns_workflow() -> None:
    transport = FakeTransport(httpx.Response(200, json=WORKFLOW))

    assert _client(transport).export_workflow("wf1") == WORKFLOW

    method, url, headers, body, timeout = transport.calls[0]
    assert (method, url) == ("GET", f"{BASE_URL}/api/v1/workflows/wf1")
    assert body is None
    assert headers == {API_KEY_HEADER: DUMMY_KEY}
    assert timeout == TIMEOUT_SECONDS


def test_export_rejects_non_object_and_non_json() -> None:
    with pytest.raises(N8nClientError, match="not an object"):
        _client(FakeTransport(httpx.Response(200, json=[1]))).export_workflow("wf1")
    with pytest.raises(N8nClientError, match="not JSON"):
        _client(FakeTransport(httpx.Response(200, content=b"<html>"))).export_workflow("wf1")


def test_import_uses_put_without_read_only_fields() -> None:
    transport = FakeTransport(httpx.Response(200, json={}))

    _client(transport).import_workflow("wf1", WORKFLOW)

    method, url, _headers, body, timeout = transport.calls[0]
    assert (method, url) == ("PUT", f"{BASE_URL}/api/v1/workflows/wf1")
    assert body is not None
    assert not set(READ_ONLY_WORKFLOW_FIELDS) & set(body)
    assert body == {k: v for k, v in WORKFLOW.items() if k not in READ_ONLY_WORKFLOW_FIELDS}
    assert timeout == TIMEOUT_SECONDS


def test_activate_uses_post() -> None:
    transport = FakeTransport(httpx.Response(200, json={}))

    _client(transport).activate("wf1")

    method, url, headers, body, timeout = transport.calls[0]
    assert (method, url) == ("POST", f"{BASE_URL}/api/v1/workflows/wf1/activate")
    assert body is None
    assert headers[API_KEY_HEADER] == DUMMY_KEY
    assert timeout == TIMEOUT_SECONDS


def test_default_timeout_is_passed() -> None:
    transport = FakeTransport(httpx.Response(200, json={}))

    RestN8nClient(BASE_URL, KEY_ENV, transport).activate("wf1")

    assert transport.calls[0][4] == 30.0


def test_missing_key_variable_fails_without_a_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(KEY_ENV)
    transport = FakeTransport(httpx.Response(200, json={}))

    with pytest.raises(N8nClientError, match=KEY_ENV):
        _client(transport).activate("wf1")

    assert transport.calls == []


def test_http_error_status_raises_without_key() -> None:
    transport = FakeTransport(httpx.Response(401, text=f"bad key {DUMMY_KEY}"))

    with pytest.raises(N8nClientError) as raised:
        _client(transport).activate("wf1")

    assert "HTTP 401" in str(raised.value)
    assert DUMMY_KEY not in str(raised.value)


def test_api_key_is_masked_in_errors_logs_and_repr(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    failing = FakeTransport(httpx.ConnectError(f"connect failed, header {DUMMY_KEY}"))
    client = _client(failing)

    with pytest.raises(N8nClientError) as raised:
        client.export_workflow("wf1")
    with pytest.raises(N8nClientError):
        client.import_workflow("wf1", WORKFLOW)
    _client(FakeTransport(httpx.Response(200, json=WORKFLOW))).export_workflow("wf1")

    assert failing.calls[0][2][API_KEY_HEADER] == DUMMY_KEY
    assert raised.value.__cause__ is None
    assert DUMMY_KEY not in str(raised.value)
    assert DUMMY_KEY not in repr(raised.value)
    assert DUMMY_KEY not in repr(client)
    assert DUMMY_KEY not in caplog.text
    assert all(DUMMY_KEY not in str(r.__dict__) for r in caplog.records)


# --- the launch flow over the recorded fresh export: export, patch, syntax check, import, start ---

FIXTURE = Path(__file__).parent / "fixtures" / "n8n_workflow_export.json"
OPS_DIR = Path(__file__).resolve().parents[2] / "data-tables" / "ops"
QA_LABEL_RULE = OPS_DIR / "qa_return_label_patch.py"
RECORDED_ID = "7oMrsFqTiYMy0JJN"  # the workflow id of the recorded export
MISSION_ID = "m1"

needs_ops = pytest.mark.skipif(
    not QA_LABEL_RULE.is_file(), reason="data-tables/ops is not in this checkout"
)
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _recorded_export() -> dict[str, Any]:
    """`n8n export:workflow` writes a one-item array; the flow unwraps it like the patches do."""
    raw: Any = json.loads(FIXTURE.read_text(encoding="utf-8"))
    root: dict[str, Any] = raw[0] if isinstance(raw, list) else raw
    return root


def _load_rule(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _node_code(workflow: dict[str, Any], name: str) -> str:
    nodes = [node for node in workflow["nodes"] if node.get("name") == name]
    assert len(nodes) == 1, f"anchor node {name!r} occurs {len(nodes)} times"
    return str(nodes[0]["parameters"]["jsCode"])


def test_recorded_export_is_exported_by_get_through_the_client() -> None:
    export = _recorded_export()
    transport = FakeTransport(httpx.Response(200, json=export))

    workflow = _client(transport).export_workflow(RECORDED_ID)

    method, url, headers, body, timeout = transport.calls[0]
    assert (method, url) == ("GET", f"{BASE_URL}/api/v1/workflows/{RECORDED_ID}")
    assert body is None
    assert headers == {API_KEY_HEADER: DUMMY_KEY}
    assert timeout == TIMEOUT_SECONDS
    assert workflow["id"] == RECORDED_ID
    assert len(workflow["nodes"]) > 100


@needs_ops
def test_the_ops_rule_asserts_its_anchor_exactly_once_on_the_recorded_export(
    tmp_path: Path,
) -> None:
    rule = _load_rule(QA_LABEL_RULE)
    code = _node_code(_recorded_export(), rule.NODE)
    assert code.count(rule.OLD) == 1, "the recorded export must hold the anchor exactly once"
    assert rule.MARK not in code

    patched = apply_patches(_recorded_export(), [PatchStep(QA_LABEL_RULE)], tmp_path)
    assert _node_code(patched, rule.NODE).count(rule.MARK) == 1

    second_dir = tmp_path / "second"
    second_dir.mkdir()
    assert apply_patches(patched, [PatchStep(QA_LABEL_RULE)], second_dir) == patched


@needs_ops
def test_the_ops_rule_rejects_a_duplicated_anchor(tmp_path: Path) -> None:
    rule = _load_rule(QA_LABEL_RULE)
    workflow = _recorded_export()
    node = next(n for n in workflow["nodes"] if n.get("name") == rule.NODE)
    node["parameters"]["jsCode"] = _node_code(workflow, rule.NODE) + rule.OLD  # anchor twice

    with pytest.raises(PatchError) as raised:
        apply_patches(workflow, [PatchStep(QA_LABEL_RULE)], tmp_path)

    assert QA_LABEL_RULE.name in str(raised.value)
    assert "anchor occurs 2 times, expected 1" in str(raised.value)


@needs_ops
@needs_node
def test_the_patched_copy_of_the_recorded_export_passes_the_syntax_check(tmp_path: Path) -> None:
    rule = _load_rule(QA_LABEL_RULE)
    patched = apply_patches(_recorded_export(), [PatchStep(QA_LABEL_RULE)], tmp_path)
    check_syntax(patched, tmp_path)

    copy_text = (tmp_path / COPY_NAME).read_text(encoding="utf-8")
    assert copy_text.count(rule.MARK) == 1, "the syntax check reads the patched copy"
    assert list(tmp_path.glob("code_node_*.js")), "check_syntax writes one file per Code node"


def test_start_mission_is_an_operator_step_without_a_call() -> None:
    transport = FakeTransport(httpx.Response(200, json={}))

    with pytest.raises(N8nClientError, match="no n8n REST route, operator step"):
        _client(transport).start_mission(MISSION_ID)

    assert transport.calls == []


@needs_ops
@needs_node
def test_launch_flow_of_the_recorded_export(tmp_path: Path) -> None:
    rule = _load_rule(QA_LABEL_RULE)
    export = _recorded_export()
    transport = FakeTransport([httpx.Response(200, json=export), httpx.Response(200, json={})])
    launcher = N8nLauncher(_client(transport), RECORDED_ID, [PatchStep(QA_LABEL_RULE)], tmp_path)

    started = launcher.start(MISSION_ID)

    assert [(method, url) for method, url, *_ in transport.calls] == [
        ("GET", f"{BASE_URL}/api/v1/workflows/{RECORDED_ID}"),
        ("PUT", f"{BASE_URL}/api/v1/workflows/{RECORDED_ID}"),
        ("POST", f"{BASE_URL}/api/v1/workflows/{RECORDED_ID}/activate"),
    ]
    read_only = set(READ_ONLY_WORKFLOW_FIELDS) & set(export)
    assert read_only, "the recorded export carries read-only fields"
    body = transport.calls[1][3]
    assert body is not None
    assert not read_only & set(body)
    assert rule.MARK in _node_code(body, rule.NODE)
    assert (tmp_path / COPY_NAME).is_file(), "the patch works on the copy of the export"
    assert rule.MARK not in _node_code(export, rule.NODE)
    assert started is False  # start_mission is the operator step, so the flow stops after activate
