"""Tests for queue_ctl/patching.py and the launcher: scripts, recorded fixture, fake client.

Run: python -m pytest tests/test_queue_ctl_patching.py -q --no-cov
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner.n8n_client import N8nClientError
from ahawr_runner.queue_ctl import launcher as launcher_module
from ahawr_runner.queue_ctl.launcher import N8nLauncher
from ahawr_runner.queue_ctl.patching import PatchError, PatchStep, apply_patches, check_syntax

PLAIN = (
    "import json, sys\n"
    "d = json.load(open(sys.argv[1]))\n"
    "d['n'] = d.get('n', 0) + 1\n"
    "json.dump(d, open(sys.argv[1], 'w'))\n"
)
WITH_ARG = "import sys\nassert sys.argv[2] == 'm1', sys.argv\n" + PLAIN
WITH_ARG_BEFORE = "import sys\nassert sys.argv[1] == 'off', sys.argv\nsys.argv.pop(1)\n" + PLAIN
SRC_OUT = (
    "import json, sys\n"
    "assert sys.argv[1] == '--src' and sys.argv[3] == '--out', sys.argv\n"
    "d = json.load(open(sys.argv[2]))\n"
    "d['adaptive'] = True\n"
    "json.dump(d, open(sys.argv[4], 'w'))\n"
)
FIXTURE = Path(__file__).parent / "fixtures" / "n8n_workflow_export.json"
OPS_DIR = Path(__file__).resolve().parents[2] / "data-tables" / "ops"
OPS_PATCH_NAMES = (
    "notice_split_patch.py",
    "telegram_model_patch.py",
    "retry_patch.py",
    "blind_guard_patch.py",
    "roles_config_patch.py",
    "engine_config_patch.py",
)
ANCHOR_NODE = "Retry Current Task"
BLIND_GUARD = "blind_guard_patch.py"
WORKFLOW_ID = "wf1"
MISSION_ID = "m1"

needs_ops = pytest.mark.skipif(
    not OPS_DIR.is_dir(), reason="data-tables/ops is not in this checkout"
)
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
FAILING = "import sys\nsys.stderr.write('anchor X found 0 times')\nsys.exit(1)\n"


def _script(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def test_plain_patch_runs_in_order_on_a_copy(tmp_path: Path) -> None:
    patch = _script(tmp_path, "a_patch.py", PLAIN)
    source: dict[str, Any] = {"nodes": []}
    result = apply_patches(source, [PatchStep(patch), PatchStep(patch)], tmp_path)
    assert result == {"nodes": [], "n": 2}
    assert source == {"nodes": []}


def test_args_after_and_before_reach_the_patch(tmp_path: Path) -> None:
    after = _script(tmp_path, "after_patch.py", WITH_ARG)
    before = _script(tmp_path, "before_patch.py", WITH_ARG_BEFORE)
    steps = [PatchStep(after, args_after=("m1",)), PatchStep(before, args_before=("off",))]
    assert apply_patches({}, steps, tmp_path) == {"n": 2}


def test_src_out_patch_is_copied_back(tmp_path: Path) -> None:
    patch = _script(tmp_path, "adaptive_split_patch.py", SRC_OUT)
    assert apply_patches({"a": 1}, [PatchStep(patch, out_flag="--out")], tmp_path) == {
        "a": 1,
        "adaptive": True,
    }


def test_failing_patch_error_has_name_and_stderr(tmp_path: Path) -> None:
    patch = _script(tmp_path, "bad_patch.py", FAILING)
    with pytest.raises(PatchError) as raised:
        apply_patches({}, [PatchStep(patch)], tmp_path)
    assert "bad_patch.py" in str(raised.value)
    assert "anchor X found 0 times" in str(raised.value)


def _ops_steps() -> list[PatchStep]:
    return [PatchStep(OPS_DIR / name) for name in OPS_PATCH_NAMES]


def _fixture_workflow() -> Any:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@needs_ops
def test_ops_patches_apply_and_a_second_apply_is_idempotent(tmp_path: Path) -> None:
    first_dir, second_dir = tmp_path / "first", tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    once = apply_patches(_fixture_workflow(), _ops_steps(), first_dir)
    twice = apply_patches(once, _ops_steps(), second_dir)
    assert once
    assert twice == once


@needs_ops
def test_removed_anchor_fails_with_the_patch_name(tmp_path: Path) -> None:
    workflow = _fixture_workflow()
    root = workflow[0]
    names = [node["name"] for node in root["nodes"]]
    assert ANCHOR_NODE in names
    root["nodes"] = [node for node in root["nodes"] if node["name"] != ANCHOR_NODE]
    with pytest.raises(PatchError) as raised:
        apply_patches(workflow, [PatchStep(OPS_DIR / BLIND_GUARD)], tmp_path)
    assert BLIND_GUARD in str(raised.value)


@needs_ops
@needs_node
def test_check_syntax_passes_on_the_patched_fixture(tmp_path: Path) -> None:
    patched = apply_patches(_fixture_workflow(), _ops_steps(), tmp_path)
    check_syntax(patched, tmp_path)


class FakeClient:
    def __init__(self, fail_on: str = "") -> None:
        self.calls: list[str] = []
        self._fail_on = fail_on

    def _record(self, name: str) -> None:
        self.calls.append(name)
        if name == self._fail_on:
            raise N8nClientError(f"{name} refused")

    def export_workflow(self, workflow_id: str) -> dict[str, Any]:
        self._record("export")
        return {"nodes": []}

    def import_workflow(self, workflow_id: str, workflow: dict[str, Any]) -> None:
        self._record("import")

    def activate(self, workflow_id: str) -> None:
        self._record("activate")

    def start_mission(self, mission_id: str) -> None:
        self._record("start")


def _launcher(client: FakeClient, steps: Sequence[PatchStep], work_dir: Path) -> N8nLauncher:
    return N8nLauncher(client, WORKFLOW_ID, steps, work_dir)


def test_launcher_calls_export_patch_import_activate_start_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient()
    patch = _script(tmp_path, "a_patch.py", PLAIN)
    monkeypatch.setattr(
        launcher_module, "check_syntax", lambda workflow, work_dir: client.calls.append("syntax")
    )
    assert _launcher(client, [PatchStep(patch)], tmp_path).start(MISSION_ID) is True
    assert client.calls == ["export", "syntax", "import", "activate", "start"]


def test_launcher_does_not_import_when_a_patch_fails(tmp_path: Path) -> None:
    client = FakeClient()
    patch = _script(tmp_path, "bad_patch.py", FAILING)
    assert _launcher(client, [PatchStep(patch)], tmp_path).start(MISSION_ID) is False
    assert client.calls == ["export"]


def _code_workflow(js_code: str) -> list[dict[str, Any]]:
    return [{"nodes": [{"name": "N", "parameters": {"jsCode": js_code}}]}]


@needs_node
def test_check_syntax_accepts_top_level_await_and_return(tmp_path: Path) -> None:
    code = "const x = await Promise.resolve(1);\nreturn [{json:{x}}];"
    check_syntax(_code_workflow(code), tmp_path)


@needs_node
def test_check_syntax_names_the_node_with_a_syntax_error(tmp_path: Path) -> None:
    with pytest.raises(PatchError, match="'N'"):
        check_syntax(_code_workflow("const = ;"), tmp_path)
