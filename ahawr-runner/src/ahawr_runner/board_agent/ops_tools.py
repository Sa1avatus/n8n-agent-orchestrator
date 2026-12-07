"""Host-side operator tools of the board agent: the QA lock, the ops archive, the deploy.

Each function takes the ops directory as an argument and returns a plain dict for the
``result_json`` of the command; a refusal raises ``ToolError`` with the reason. Nothing here
deletes a file: the archive moves files into ``_archive/<stamp>/`` and writes a manifest that
``restore_archive`` reads back.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from ahawr_runner import release

QA_LOCK_RELATIVE = Path("heartbeat") / "qa_worker.lock"
ARCHIVE_DIR_NAME = "_archive"
MANIFEST_NAME = "manifest.json"
STAMP_FORMAT = "%Y%m%d-%H%M%S"
STAMP_PATTERN = re.compile(r"\d{8}-\d{6}")
SECONDS_PER_DAY = 24 * 60 * 60
SCRIPT_SUFFIXES = (".py", ".sh", ".ps1", ".bat")
LOG_SUFFIXES = (".log", ".out", ".err")
BACKUP_MARKERS = (".bak", "-bak", "_bak", ".old", ".orig")
SCAN_NAMES_PER_GROUP = 40
MAX_REFERENCE_FILE_BYTES = 2_000_000
#: folders outside ops whose text may name an ops script
REFERENCE_ROOTS = ("ahawr-runner/docs", "docs", "ahawr-runner/src", "ahawr-runner/qa", "scripts")
REFERENCE_FILES = ("CLAUDE.md", "docker-compose.yml", "docker-compose.override.yml")
REFERENCE_SUFFIXES = (".md", ".py", ".yml", ".yaml", ".sh", ".json")
#: the services that import the package from the release folder, recreated in this order
DEPLOY_SERVICES = ("ahawr-dashboard", "ahawr-qa", "ahawr-runner")
GROUPS = ("one_shot_scripts", "old_logs", "backups")
#: names that are never archived, whatever the group says
PROTECTED_NAMES = frozenset(
    {"board_agent.py", "board_agent.stop", "launch_mission.sh", "n8nq.sh", "pgdb.py"}
)


class ToolError(RuntimeError):
    """The tool refused or failed; the message is the reason written to the command result."""


def _age_days(path: Path, now: float) -> float:
    return (now - path.stat().st_mtime) / SECONDS_PER_DAY


def qa_lock_state(ops_dir: Path, now: float | None = None) -> dict[str, Any]:
    lock = ops_dir / QA_LOCK_RELATIVE
    if not lock.exists():
        return {"present": False}
    moment = time.time() if now is None else now
    return {"present": True, "age_seconds": int(moment - lock.stat().st_mtime)}


def reset_qa_lock(ops_dir: Path, qa_running: Callable[[], bool]) -> dict[str, Any]:
    """Remove the QA worker lock when no QA request is running; a live run keeps its lock."""
    state = qa_lock_state(ops_dir)
    if not state["present"]:
        return {"removed": False, "reason": "no lock file"}
    if qa_running():
        raise ToolError("a QA request is running: its lock is not stale")
    (ops_dir / QA_LOCK_RELATIVE).unlink(missing_ok=True)
    return {"removed": True, "age_seconds": state["age_seconds"]}


def _reference_texts(ops_dir: Path, scripts: list[Path]) -> dict[str, str]:
    texts: dict[str, str] = {}
    for script in scripts:
        texts[script.name] = script.read_text(encoding="utf-8", errors="ignore")
    repository = ops_dir.parent.parent
    for relative in REFERENCE_ROOTS:
        for directory, _, names in os.walk(repository / relative):
            if "node_modules" in directory:
                continue
            for name in names:
                path = Path(directory) / name
                small = path.stat().st_size < MAX_REFERENCE_FILE_BYTES
                if name.endswith(REFERENCE_SUFFIXES) and small:
                    texts["EXT:" + str(path)] = path.read_text(encoding="utf-8", errors="ignore")
    for name in REFERENCE_FILES:
        path = repository / name
        if path.is_file():
            texts["EXT:" + str(path)] = path.read_text(encoding="utf-8", errors="ignore")
    return texts


def _is_referenced(name: str, texts: dict[str, str]) -> bool:
    return any(owner != name and name in text for owner, text in texts.items())


def candidates(ops_dir: Path, group: str, days: int, now: float | None = None) -> list[Path]:
    """Files of one group older than ``days``; a script is a candidate only when no other
    script, doc or compose file names it and its name starts with an underscore."""
    if group not in GROUPS:
        raise ToolError(f"unknown archive group {group!r}")
    moment = time.time() if now is None else now
    files = [entry for entry in ops_dir.iterdir() if entry.is_file()]
    old = [
        path
        for path in files
        if _age_days(path, moment) > days and path.name not in PROTECTED_NAMES
    ]
    if group == "old_logs":
        return sorted(path for path in old if path.name.endswith(LOG_SUFFIXES))
    if group == "backups":
        return sorted(
            path for path in old if any(marker in path.name for marker in BACKUP_MARKERS)
        )
    scripts = [path for path in files if path.name.endswith(SCRIPT_SUFFIXES)]
    texts = _reference_texts(ops_dir, scripts)
    return sorted(
        path
        for path in old
        if path.name.startswith("_")
        and path.name.endswith(SCRIPT_SUFFIXES)
        and not _is_referenced(path.name, texts)
    )


def scan_archive(ops_dir: Path, days: int) -> dict[str, Any]:
    report: dict[str, Any] = {"days": days, "groups": {}}
    for group in GROUPS:
        found = candidates(ops_dir, group, days)
        report["groups"][group] = {
            "files": len(found),
            "megabytes": round(sum(path.stat().st_size for path in found) / 1e6, 1),
            "names": [path.name for path in found[:SCAN_NAMES_PER_GROUP]],
        }
    return report


def move_to_archive(ops_dir: Path, group: str, days: int) -> dict[str, Any]:
    found = candidates(ops_dir, group, days)
    if not found:
        return {"moved": 0, "stamp": None}
    stamp = datetime.now().strftime(STAMP_FORMAT)
    target = ops_dir / ARCHIVE_DIR_NAME / stamp
    target.mkdir(parents=True, exist_ok=False)
    moved: list[str] = []
    for path in found:
        shutil.move(str(path), str(target / path.name))
        moved.append(path.name)
    manifest = {"group": group, "days": days, "stamp": stamp, "files": moved}
    (target / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {"moved": len(moved), "stamp": stamp, "group": group}


def latest_archive(ops_dir: Path) -> Path | None:
    root = ops_dir / ARCHIVE_DIR_NAME
    if not root.is_dir():
        return None
    stamps = sorted(
        entry for entry in root.iterdir() if entry.is_dir() and STAMP_PATTERN.fullmatch(entry.name)
    )
    return stamps[-1] if stamps else None


def restore_archive(ops_dir: Path) -> dict[str, Any]:
    """Move the files of the newest archive batch back; a name that exists again stays in the
    archive and is reported, never overwritten."""
    batch = latest_archive(ops_dir)
    if batch is None:
        raise ToolError("the archive has no batch to restore")
    manifest = json.loads((batch / MANIFEST_NAME).read_text(encoding="utf-8"))
    restored = 0
    kept: list[str] = []
    for name in manifest["files"]:
        if (ops_dir / name).exists():
            kept.append(name)
            continue
        shutil.move(str(batch / name), str(ops_dir / name))
        restored += 1
    if not kept:
        (batch / MANIFEST_NAME).unlink(missing_ok=True)
        batch.rmdir()
    return {
        "restored": restored,
        "stamp": batch.name,
        "kept_in_archive": kept[:SCAN_NAMES_PER_GROUP],
    }


def deploy(
    package_dir: Path, release_dir: Path, request_recreate: Callable[[str], dict[str, Any]]
) -> dict[str, Any]:
    """Promote the package source into the release folder, then ask for a recreate of each
    service that imports from it. The recreate goes through the runner host-actions (the
    whitelist and its tier decide, a run in progress holds the runner recreate back); this
    function never runs docker and never waits for the operator."""
    try:
        marker = release.promote(package_dir, release_dir)
    except release.GateError as exc:
        raise ToolError(str(exc)) from exc
    requests = {service: request_recreate(service) for service in DEPLOY_SERVICES}
    return {"release": marker, "recreate": requests}
