"""Apply the ops *_patch.py files to a copy of a workflow export.

The patch files stay files in the read-only ops folder: each one runs as a subprocess with an argv
list on a copy in work_dir, in the order the caller passes (the order of '### Launch sequence' in
docs/queue-container.md). The input workflow and the patch files are never changed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ahawr_runner.qa_worker import _kill_tree

PATCH_TIMEOUT_SECONDS = 120
COPY_NAME = "wf_next.json"
STDERR_MAX_CHARS = 4000
ADAPTIVE_SRC_FLAG = "--src"
ADAPTIVE_OUT_NAME = "adaptive_out.json"
SYNTAX_TIMEOUT_SECONDS = 30
NODE_COMMAND = "node"
CODE_NODE_PREFIX = "(async () => {\n"
CODE_NODE_SUFFIX = "\n})();\n"


@dataclass(frozen=True)
class PatchStep:
    """One patch file and the arguments launch_mission.sh gives it around the workflow path."""

    path: Path
    args_before: tuple[str, ...] = ()
    args_after: tuple[str, ...] = ()
    out_flag: str = ""
    # a patch that writes only inside its own folder names that folder here (relative to the patch)
    out_dir: str = ""


class PatchError(Exception):
    """A patch failed, timed out, left a non-JSON file, or a Code node does not parse."""


def _out_path(step: PatchStep, work_dir: Path) -> Path:
    folder = step.path.parent / step.out_dir if step.out_dir else work_dir
    return folder / ADAPTIVE_OUT_NAME


def _build_argv(step: PatchStep, copy_path: Path, work_dir: Path) -> list[str]:
    if step.out_flag:
        out_path = _out_path(step, work_dir)
        return [
            sys.executable,
            str(step.path),
            ADAPTIVE_SRC_FLAG,
            str(copy_path),
            step.out_flag,
            str(out_path),
        ]
    return [
        sys.executable,
        str(step.path),
        *step.args_before,
        str(copy_path),
        *step.args_after,
    ]


def _run_patch(step: PatchStep, copy_path: Path, work_dir: Path) -> None:
    patch_path = step.path
    argv = _build_argv(step, copy_path, work_dir)
    with subprocess.Popen(
        argv,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=os.name != "nt",
    ) as process:
        try:
            _, stderr = process.communicate(timeout=PATCH_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            _kill_tree(process)
            process.communicate()
            raise PatchError(
                f"{patch_path.name} timed out after {PATCH_TIMEOUT_SECONDS} s"
            ) from exc
        except BaseException:
            _kill_tree(process)
            raise
    if process.returncode != 0:
        raise PatchError(
            f"{patch_path.name} failed with exit code {process.returncode}: "
            f"{stderr.strip()[-STDERR_MAX_CHARS:]}"
        )
    if step.out_flag:
        shutil.copyfile(_out_path(step, work_dir), copy_path)


def apply_patches(workflow: Any, steps: Sequence[PatchStep], work_dir: Path) -> Any:
    copy_path = work_dir / COPY_NAME
    copy_path.write_text(json.dumps(workflow, ensure_ascii=False), encoding="utf-8")
    for step in steps:
        _run_patch(step, copy_path, work_dir)
    try:
        return json.loads(copy_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise PatchError(f"patched workflow is not valid JSON: {exc}") from exc


def _code_nodes(workflow: Any) -> list[tuple[str, str]]:
    root = workflow[0] if isinstance(workflow, list) and workflow else workflow
    nodes = root.get("nodes", []) if isinstance(root, dict) else []
    found: list[tuple[str, str]] = []
    for node in nodes:
        parameters = node.get("parameters") if isinstance(node, dict) else None
        code = parameters.get("jsCode") if isinstance(parameters, dict) else None
        if isinstance(code, str):
            found.append((str(node.get("name", "")), code))
    return found


def check_syntax(workflow: Any, work_dir: Path) -> None:
    """Run `node --check` on the jsCode of every Code node, written to a copy in work_dir."""
    for index, (name, code) in enumerate(_code_nodes(workflow)):
        code_path = work_dir / f"code_node_{index}.js"
        code_path.write_text(CODE_NODE_PREFIX + code + CODE_NODE_SUFFIX, encoding="utf-8")
        try:
            result = subprocess.run(
                [NODE_COMMAND, "--check", str(code_path)],
                capture_output=True,
                text=True,
                timeout=SYNTAX_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise PatchError(f"syntax check of node {name!r} did not run: {exc}") from exc
        if result.returncode != 0:
            raise PatchError(
                f"node {name!r} has a syntax error: {result.stderr.strip()[-STDERR_MAX_CHARS:]}"
            )
