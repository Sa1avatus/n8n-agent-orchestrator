"""The board queue as the full queue loop uses it: pick, remove, spend a retry.

The rules are those of the host CLI (data-tables/ops/queue_board.py): a mission that failed by
the runner's time limit is relaunched a bounded number of times, and a retry is used once.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .selection import (
    FAILED_STATE,
    QUEUE_PATH,
    BoardError,
    Opener,
    _fetch,
    _live_rows,
    _read_queue,
    _shared_dependency_rule,
    next_mission,
    read_board,
)

logger = logging.getLogger("ahawr_runner.queue_ctl.board_queue")

WRITE_HEADERS = {"X-AHAWR-Dashboard": "1", "Content-Type": "application/json"}
WRITE_TIMEOUT_SECONDS = 20
RUNS_PATH = "/v1/runs/"
RUNNER_TIMEOUT_CODE = "timeout"
MAX_TIMEOUT_RELAUNCHES = 2
DEFAULT_ATTEMPTS_PER_TASK = 3
ENTRY_KEYS = (
    "position",
    "mission_id",
    "enabled",
    "attempts_per_task",
    "retry_failed",
    "note",
    "depends_on",
)


@dataclass(frozen=True)
class Pick:
    mission_id: str
    attempts: int


class BoardQueue:
    def __init__(
        self,
        base_url: str,
        runner_url: str,
        counts_path: Path,
        opener: Opener = urllib.request.urlopen,
        runner_key: str = "",
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._runner_url = runner_url.rstrip("/")
        self._counts_path = counts_path
        self._opener = opener
        self._runner_key = runner_key

    def pick(self, skipped: frozenset[str]) -> Pick | None:
        """The mission to run next; BoardUnavailable when the board does not answer."""
        entries, states = read_board(base_url=self._base_url, opener=self._opener)
        retry_flags = {entry["mission_id"] for entry in entries if entry["retry_failed"]}
        counts = self._read_counts()
        relaunches = self._timeout_relaunches(entries, states, counts)
        flag_on = any("dependency_state" in entry for entry in entries)
        rule = _shared_dependency_rule() if flag_on else None
        picked = next_mission(entries, states, retry_flags | set(relaunches), skipped, rule)
        if picked is None:
            return None
        mission_id = str(picked["mission_id"])
        if mission_id in relaunches:
            key = relaunches[mission_id]
            counts[key] = counts.get(key, 0) + 1
            self._counts_path.write_text(json.dumps(counts), encoding="utf-8")
            logger.info("%s failed by a runner timeout: relaunch %s", mission_id, counts[key])
        attempts = picked.get("attempts_per_task")
        return Pick(mission_id, int(attempts or DEFAULT_ATTEMPTS_PER_TASK))

    def _read_counts(self) -> dict[str, int]:
        if not self._counts_path.is_file():
            return {}
        try:
            data = json.loads(self._counts_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("%s unreadable, counted as empty: %s", self._counts_path.name, exc)
            return {}
        return {str(k): int(v) for k, v in data.items()} if isinstance(data, dict) else {}

    def _run_error_code(self, run_id: str) -> str:
        url = self._runner_url + RUNS_PATH + urllib.parse.quote(run_id, safe="")
        headers = {"Authorization": f"Bearer {self._runner_key}"} if self._runner_key else {}
        run = _fetch(self._opener, urllib.request.Request(url, headers=headers))  # type: ignore[arg-type]
        error = run.get("error") if isinstance(run, dict) else None
        return str(error.get("code") or "") if isinstance(error, dict) else ""

    def _timeout_relaunches(
        self,
        entries: list[dict[str, Any]],
        states: dict[str, str],
        counts: dict[str, int],
    ) -> dict[str, str]:
        """Failed missions whose Worker run ended by the time limit: {mission_id: counts key}."""
        if FAILED_STATE not in states.values():
            return {}
        rows = {row["state_key"]: row for row in _live_rows(self._opener, self._base_url)}
        found: dict[str, str] = {}
        for entry in entries:
            mission_id = entry["mission_id"]
            row = rows.get(mission_id)
            failed = states.get(mission_id) == FAILED_STATE
            if row is None or not entry["enabled"] or entry["retry_failed"] or not failed:
                continue
            run_id = str(row.get("worker_run_id") or "")
            key = f"{row['state_key']}:{row.get('task_index')}"
            if not run_id or counts.get(key, 0) >= MAX_TIMEOUT_RELAUNCHES:
                continue
            try:
                code = self._run_error_code(run_id)
            except BoardError as exc:
                logger.warning("timeout check of %s skipped: %s", mission_id, exc)
                continue
            if code == RUNNER_TIMEOUT_CODE:
                found[mission_id] = key
        return found

    def _send(self, url: str, method: str, body: dict[str, Any] | None) -> None:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, method=method, headers=WRITE_HEADERS)
        try:
            with self._opener(request, timeout=WRITE_TIMEOUT_SECONDS) as response:
                response.read()
        except OSError as exc:  # HTTPError included: a 409 or a refusal
            raise BoardError(f"{method} {url}: {exc}") from exc

    def remove(self, mission_id: str) -> None:
        """Take a completed mission off the queue; not in the queue is not an error."""
        queue, _ = _read_queue(self._opener, self._base_url)
        if any(entry["mission_id"] == mission_id for entry in queue):
            quoted = urllib.parse.quote(mission_id, safe="")
            self._send(f"{self._base_url}{QUEUE_PATH}/{quoted}", "DELETE", None)

    def spend_retry(self, mission_id: str) -> None:
        """Clear retry_failed: a failed retry stays for the operator."""
        queue, version = _read_queue(self._opener, self._base_url)
        if not any(e["mission_id"] == mission_id and e["retry_failed"] for e in queue):
            return
        entries = [{k: row[k] for k in ENTRY_KEYS if k in row} for row in queue]
        for row in entries:
            if row["mission_id"] == mission_id:
                row["retry_failed"] = False
        body = {"entries": entries, "expected_version": version}
        self._send(self._base_url + QUEUE_PATH, "POST", body)
