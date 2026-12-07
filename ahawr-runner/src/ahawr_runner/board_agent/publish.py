"""Board agent publishing: heartbeat file, snapshot sections, queue_log tail.

The host agent's own heartbeat is the ``board.agent`` row (``BoardClient.write_heartbeat``:
``heartbeat_at``, ``version``, ``host_info_json``). The heartbeat file is an extra in the format
of the host watchers (``docker_watchdog.json``, ``host_actions_worker.py:_write_heartbeat``):
``{"name", "time", "last_action"}``, time as UTC ``%Y-%m-%dT%H:%M:%SZ``, written through a
``.part`` file and ``os.replace``. Snapshot sections
that need the host or Docker are published as ``{"available": false, "reason": ...}``; they are
never faked. ``queue_log`` publishing is ``BoardClient.publish_queue_log`` of ``commands.py``.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ahawr_runner.board_agent.commands import (
    QUEUE_LOG_NAME,
    QUEUE_LOG_PATH_ENV,
    REAL_QUEUE_LOG,
    SNAPSHOT_SECTIONS,
    BoardClient,
)

AGENT_NAME = "board_agent"
HEARTBEAT_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# same variable as guard_heartbeat.py; the queue container mounts the folder read-write
HEARTBEAT_DIR_ENV = "DASHBOARD_GUARDS_HEARTBEAT_DIR"

# section -> why this container cannot compute it (docs/queue-container.md, "Not moved" and the
# section table)
UNAVAILABLE_REASONS: Mapping[str, str] = {
    "hardware": "reads GPU tools and gpu_power_governor.log on Windows; no container route",
    "docker_vm": "written by docker_watchdog.ps1 through PowerShell and WSL /proc; host-only",
    "docker_watchdog": "written by docker_watchdog.ps1 through PowerShell; host-only",
    "health": "needs docker inspect / docker ps; the container has no Docker socket",
    "memory_limits": "needs docker inspect; the container has no Docker socket",
    "n8n": "needs docker ps; the container has no Docker socket",
    "queue_watch": "state of a host process in the ops folder; not mounted here",
    "tg_relay": "host process started through Invoke-CimMethod; not readable here",
    "hermes_config": "Hermes model rows are a data-table read; no reader is wired in here yet",
    "models": "llama mode and presets come from runner config and DB; no reader wired in yet",
    "mem_guard_events": "the memory guard writes inside ahawr-runner, not mounted in the queue",
}


def heartbeat_path() -> Path | None:
    folder = os.environ.get(HEARTBEAT_DIR_ENV, "").strip()
    return Path(folder) / f"{AGENT_NAME}.json" if folder else None


def write_heartbeat_file(last_action: str, path: Path | None = None) -> bool:
    """Write the heartbeat file atomically; False when no folder is configured."""
    target = path or heartbeat_path()
    if target is None:
        return False
    payload = {
        "name": AGENT_NAME,
        "time": datetime.now(UTC).strftime(HEARTBEAT_TIME_FORMAT),
        "last_action": last_action,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = target.with_suffix(".json.part")
    pending.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(pending, target)
    return True


def unavailable(reason: str) -> dict[str, Any]:
    return {"available": False, "reason": reason}


def queue_section(log_path: Path | None = None, now: float | None = None) -> dict[str, Any]:
    """The part of ``queue`` the container can see: the age of the last queue log write."""
    path = log_path if log_path is not None else REAL_QUEUE_LOG
    if path is None:
        return unavailable(
            f"no queue log source: {QUEUE_LOG_PATH_ENV} unset and neither the container mount "
            f"nor the host checkout has {QUEUE_LOG_NAME}"
        )
    try:
        modified = path.stat().st_mtime
    except OSError as exc:
        return unavailable(f"queue log {path} not readable: {exc}")
    age = (time.time() if now is None else now) - modified
    return {"available": True, "last_event_age_s": max(0, int(age))}


def build_snapshot(log_path: Path | None = None, now: float | None = None) -> dict[str, Any]:
    sections: dict[str, Any] = {
        name: unavailable(reason) for name, reason in UNAVAILABLE_REASONS.items()
    }
    sections["queue"] = queue_section(log_path, now)
    return {name: value for name, value in sections.items() if name in SNAPSHOT_SECTIONS}


def publish_snapshot(client: BoardClient, log_path: Path | None = None) -> bool:
    return client.publish_snapshot(build_snapshot(log_path))


def publish_heartbeat(client: BoardClient, last_action: str) -> bool:
    """Write the board.agent row, then the heartbeat file; return the result of the DB write."""
    written = client.write_heartbeat()
    write_heartbeat_file(last_action)
    return written


def publish_queue_log(client: BoardClient) -> bool:
    return client.publish_queue_log()
