"""hermes_role_profile_patch.py (data-tables/ops, not in git): the four anchors apply once, a
second run changes nothing, node --check rejects broken code, and the patched bodies stay
identical while role_profile_enabled is off."""

from __future__ import annotations

import copy
import importlib.util
import shutil
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

PATCH_PATH = (
    Path(__file__).resolve().parents[2] / "data-tables" / "ops" / "hermes_role_profile_patch.py"
)
pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or not PATCH_PATH.exists(),
    reason="node or the ops patch file is not available",
)


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hermes_role_profile_patch", PATCH_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {PATCH_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


patch = load()

START_PRELUDE = [
    "  const wd = String($json.working_directory ?? '').trim();",
    "  const sid = String($json.session_id ?? $json.requested_session_id ?? '').trim();",
]
RESUME_PRELUDE = [
    "  const resume = String($json.route ?? '') === 'restart_session';",
    "  const s = resume ? String($json.requested_session_id ?? '').trim() : '';",
    "  const wd = String($json.working_directory ?? '').trim();",
]
HANDOFF_PRELUDE = [
    "  const wd = String($json.working_directory ?? '').trim();",
]


def inner_expression(lines: list[str]) -> str:
    return "(() => {" + "\n" + "\n".join(lines) + "\n})()"


def body_expression(lines: list[str]) -> str:
    return "={{ " + inner_expression(lines) + " }}"


def wf_nodes(wf: dict[str, Any]) -> dict[str, Any]:
    return {n["name"]: n for n in wf["nodes"]}


def workflow() -> dict[str, Any]:
    normalize_code = "\n".join([
        "const i = $json ?? {};",
        "const state = {",
        "  model: String(i.model ?? '').trim(),",
        patch.NORM_OLD,
        "  status: ''",
        "};",
        "return [{ json: state }];",
    ])
    return {
        "name": "Hermes Run Manager v5",
        "nodes": [
            {
                "name": "Normalize Request",
                "parameters": {"jsCode": normalize_code},
            },
            {
                "name": "Start / Resume Run",
                "parameters": {"jsonBody": body_expression(START_PRELUDE + [patch.START_OLD])},
            },
            {
                "name": "Resume Existing Session",
                "parameters": {"jsonBody": body_expression(RESUME_PRELUDE + [patch.RESUME_OLD])},
            },
            {
                "name": "Start New Session from Handoff",
                "parameters": {"jsonBody": body_expression(HANDOFF_PRELUDE + [patch.HANDOFF_OLD])},
            },
        ],
        "connections": {
            "When Executed by Parent Workflow": {"main": [[{"node": "Normalize Request"}]]},
            "Normalize Request": {
                "main": [
                    [{"node": "Start / Resume Run"}],
                    [{"node": "Resume Existing Session"}],
                    [{"node": "Start New Session from Handoff"}],
                ]
            },
        },
    }


def snapshot(wf: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(wf)


def test_the_patch_changes_the_four_nodes_once() -> None:
    wf = workflow()
    before = snapshot(wf)
    assert patch.patch(wf) == [
        "Normalize Request",
        "Start / Resume Run",
        "Resume Existing Session",
        "Start New Session from Handoff",
    ]
    assert patch.patch(wf) == []
    patch.check_structure(before, wf)
    for name, field, marker, _pairs in patch.EDITS:
        assert marker in wf_nodes(wf)[name]["parameters"][field]


def test_a_missing_anchor_is_refused() -> None:
    wf = workflow()
    node = wf_nodes(wf)["Normalize Request"]
    node["parameters"]["jsCode"] = node["parameters"]["jsCode"].replace(patch.NORM_OLD, "")
    with pytest.raises(SystemExit) as caught:
        patch.patch(wf)
    assert "found 0 times" in str(caught.value)


def test_a_duplicated_anchor_is_refused() -> None:
    wf = workflow()
    node = wf_nodes(wf)["Normalize Request"]
    node["parameters"]["jsCode"] = node["parameters"]["jsCode"].replace(
        patch.NORM_OLD, patch.NORM_OLD + patch.NORM_OLD, 1
    )
    with pytest.raises(SystemExit) as caught:
        patch.patch(wf)
    assert "found 2 times" in str(caught.value)


def test_a_changed_connection_is_refused() -> None:
    wf = workflow()
    before = snapshot(wf)
    wf["connections"]["Normalize Request"]["main"] = [[{"node": "Start / Resume Run"}]]
    with pytest.raises(SystemExit) as caught:
        patch.check_structure(before, wf)
    assert "connections changed" in str(caught.value)


def test_flag_off_bodies_match_the_bodies_before_the_patch() -> None:
    wf = workflow()
    before = {name: patch.body_expr(wf, name) for name in patch.BODY_NODES}
    patch.patch(wf)
    for name in patch.BODY_NODES:
        patch.check_bodies(name, before[name], patch.body_expr(wf, name))


def test_a_body_that_ignores_the_flag_is_refused() -> None:
    wf = workflow()
    before = patch.body_expr(wf, "Start / Resume Run")
    always_on = inner_expression(START_PRELUDE + [
        "  const body = {",
        "    input: String($json.input || $json.resume_input || ''),",
        "    model: String($json.model ?? ''),",
        "    provider: String($json.provider ?? '')",
        "  };",
        "  if (sid) body.session_id = sid;",
        "  if (wd) body.working_directory = wd;",
        "  body.instructions = String($json.extra_instructions ?? '');",
        "  return body;",
    ])
    with pytest.raises(SystemExit) as caught:
        patch.check_bodies("Start / Resume Run", before, always_on)
    assert "instructions" in str(caught.value)


def test_broken_code_is_refused_by_node_check() -> None:
    with pytest.raises(SystemExit) as caught:
        patch.check_syntax("Normalize Request", "const state = {,\n};")
    assert "node --check failed" in str(caught.value)
