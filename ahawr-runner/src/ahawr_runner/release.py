"""Promote the source of the package into the release folder the containers import from.

The containers mount ``ahawr-runner/release`` read-only and put it first on ``PYTHONPATH``, so a
change of the package goes live with a restart instead of an image build. The working tree is
not mounted: a half-written edit of a Worker never reaches a container until ``promote`` has
passed its gate.

Standard library only, so the host, the queue container and the tests can all run it:
``python -m ahawr_runner.release`` promotes the checkout the module is imported from.
"""

from __future__ import annotations

import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

PACKAGE_NAME = "ahawr_runner"
RELEASE_MARKER_NAME = "RELEASE.json"
IGNORED_DIR_NAMES = frozenset({"__pycache__"})
IGNORED_SUFFIXES = (".pyc", ".pyo")
NODE_CHECK_TIMEOUT_SECONDS = 30


class GateError(RuntimeError):
    """The source did not pass the gate; nothing was copied."""


def _source_files(package_dir: Path) -> list[Path]:
    files: list[Path] = []
    for directory, names, file_names in os.walk(package_dir):
        names[:] = [name for name in names if name not in IGNORED_DIR_NAMES]
        for file_name in file_names:
            if not file_name.endswith(IGNORED_SUFFIXES):
                files.append(Path(directory) / file_name)
    return sorted(files)


def _check_python(path: Path) -> str | None:
    with tempfile.TemporaryDirectory() as scratch:
        try:
            py_compile.compile(str(path), cfile=str(Path(scratch) / "x.pyc"), doraise=True)
        except py_compile.PyCompileError as exc:
            return f"{path.name}: {exc.msg.strip().splitlines()[-1]}"
    return None


def _check_json(path: Path) -> str | None:
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        return f"{path.name}: {exc}"
    return None


def _check_javascript(path: Path, node: str) -> str | None:
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [node, "--check", str(path)],
            capture_output=True,
            text=True,
            timeout=NODE_CHECK_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"{path.name}: node --check did not run: {exc}"
    if done.returncode != 0:
        return f"{path.name}: {done.stderr.strip().splitlines()[0] if done.stderr else 'syntax'}"
    return None


def gate(package_dir: Path) -> list[str]:
    """The reasons the source may not be promoted: a Python file that does not compile, a JSON
    file that does not parse, a JavaScript file that fails ``node --check`` (skipped, and said
    so by the caller, when node is not installed)."""
    node = shutil.which("node")
    problems: list[str] = []
    for path in _source_files(package_dir):
        problem: str | None = None
        if path.suffix == ".py":
            problem = _check_python(path)
        elif path.suffix == ".json":
            problem = _check_json(path)
        elif path.suffix == ".js" and node:
            problem = _check_javascript(path, node)
        if problem:
            problems.append(problem)
    return problems


def _copy_if_changed(source: Path, target: Path) -> bool:
    if target.is_file() and target.read_bytes() == source.read_bytes():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".new")
    shutil.copyfile(source, temporary)
    os.replace(temporary, target)
    return True


def _remove_stale(package_dir: Path, target_dir: Path) -> int:
    wanted = {path.relative_to(package_dir) for path in _source_files(package_dir)}
    removed = 0
    for path in _source_files(target_dir):
        if path.relative_to(target_dir) not in wanted:
            path.unlink()
            removed += 1
    return removed


def promote(source_dir: Path, release_dir: Path) -> dict[str, Any]:
    """Gate ``source_dir`` (the package folder) and sync it into ``release_dir/ahawr_runner``.

    The release folder is a bind mount, so it is synced in place (file by file, each file
    replaced atomically) and never renamed. The marker file is written last."""
    if not (source_dir / "__init__.py").is_file():
        raise GateError(f"{source_dir} is not the package folder (no __init__.py)")
    problems = gate(source_dir)
    if problems:
        raise GateError("gate failed: " + "; ".join(problems[:10]))
    target_dir = release_dir / PACKAGE_NAME
    changed = sum(
        _copy_if_changed(path, target_dir / path.relative_to(source_dir))
        for path in _source_files(source_dir)
    )
    removed = _remove_stale(source_dir, target_dir)
    marker = {
        "promoted_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "files_changed": changed,
        "files_removed": removed,
        "node_checked": shutil.which("node") is not None,
    }
    (release_dir / RELEASE_MARKER_NAME).write_text(json.dumps(marker, indent=2), encoding="utf-8")
    return marker


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    package_dir = Path(__file__).resolve().parent
    release_dir = (
        Path(arguments[0]) if arguments else package_dir.parent.parent / "release"
    )
    try:
        marker = promote(package_dir, release_dir)
    except GateError as exc:
        print(f"release refused: {exc}")
        return 1
    print(f"release promoted to {release_dir}: {json.dumps(marker)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
