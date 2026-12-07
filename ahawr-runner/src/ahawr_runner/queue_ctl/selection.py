"""Queue selection: read the board over HTTP and pick the mission to run next.

Copied from data-tables/ops/queue_board.py with the same names and behaviour. The board is
read through an injected opener (urllib.request.urlopen by default), not the database.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from collections.abc import Callable
from types import ModuleType
from typing import Any

from .. import board_dependencies

DEFAULT_DASHBOARD = "http://127.0.0.1:8701"
DASHBOARD = os.environ.get("QUEUE_BOARD_URL", DEFAULT_DASHBOARD)
QUEUE_PATH = "/api/board/queue"
LIVE_STATES_PATH = "/api/board/live-states"
MISSIONS_PATH = "/api/board/missions"
QUEUE_FIELDS: dict[str, type] = {
    "position": int,
    "mission_id": str,
    "enabled": bool,
    "retry_failed": bool,
}
HTTP_TIMEOUT_SECONDS = 20
MAX_TRIES = 3
RETRY_DELAY_SECONDS = 2.0
ACTIVE_STATE = "active"
COMPLETED_STATE = "completed"
FAILED_STATE = "failed"

Opener = Callable[..., Any]


class BoardError(Exception):
    """One read of the board failed or gave an invalid answer; the read is retried."""


class BoardUnavailable(Exception):
    """No valid answer after max_tries reads."""


def _rows(payload: Any, field: str, url: str, fields: dict[str, type]) -> list[dict[str, Any]]:
    rows = payload.get(field) if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and all(isinstance(row.get(k), t) for k, t in fields.items())
        for row in rows
    ):
        raise BoardError(f"{url}: no valid {field!r} list")
    return rows


def _fetch(opener: Opener, url: str) -> Any:
    try:
        with opener(url, timeout=HTTP_TIMEOUT_SECONDS) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError) as error:
        raise BoardError(f"{url}: {error}") from error


def _read_queue(opener: Opener, base_url: str) -> tuple[list[dict[str, Any]], str | None]:
    url = base_url + QUEUE_PATH
    payload = _fetch(opener, url)
    queue = _rows(payload, "queue", url, QUEUE_FIELDS)
    version = payload.get("version")
    return queue, version if isinstance(version, str) else None


def _read_once(opener: Opener, base_url: str) -> tuple[list[dict[str, Any]], dict[str, str]]:
    queue, _ = _read_queue(opener, base_url)
    states_url = base_url + LIVE_STATES_PATH
    live = _rows(_fetch(opener, states_url), "live_states", states_url, {"state_key": str})
    # shortcut: assumes state_key equals mission_id (as sync_board_queue.py does), when a
    # mission's state_namespace differs, map through the mission rows, upgrade here
    states = {row["state_key"]: str(row.get("status") or "") for row in live}
    # a split part is created with the status active but never ran (no update, no run,
    # no session id): it is queued, not a mission to resume first (the board's never_ran rule)
    run_keys = ("worker_run_id", "worker_session_id", "reviewer_run_id", "architect_run_id")
    for row in live:
        never_ran = not row.get("updated_at") and not any(row.get(key) for key in run_keys)
        if states[row["state_key"]] == ACTIVE_STATE and never_ran:
            states[row["state_key"]] = "queued"
    # a mission that never ran has no Live State row yet (the first launch makes it):
    # the board lists it as queued
    missions_url = base_url + MISSIONS_PATH
    groups = _fetch(opener, missions_url).get("groups", {})
    for mission_id in groups.get("queued", []):
        states.setdefault(mission_id, "queued")
    return queue, states


def _live_rows(opener: Opener, base_url: str) -> list[dict[str, Any]]:
    url = base_url + LIVE_STATES_PATH
    return _rows(_fetch(opener, url), "live_states", url, {"state_key": str})


def read_board(
    base_url: str = DASHBOARD,
    opener: Opener = urllib.request.urlopen,
    max_tries: int = MAX_TRIES,
    retry_delay_seconds: float = RETRY_DELAY_SECONDS,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    last_error = "no try made"
    for attempt in range(1, max_tries + 1):
        try:
            return _read_once(opener, base_url)
        except BoardError as error:
            last_error = str(error)
        if attempt < max_tries:
            time.sleep(retry_delay_seconds)
    raise BoardUnavailable(f"board unavailable after {max_tries} tries: {last_error}")


def _shared_dependency_rule() -> ModuleType:
    """The runner's board_dependencies module: one rule for due, waiting and blocked."""
    return board_dependencies


def _blocked_lines(
    entries: list[dict[str, Any]],
    states: dict[str, str],
    skipped: frozenset[str],
    rule: Any,
) -> list[str]:
    """Queue entries the shared rule marks blocked, in position order, as note lines.

    The enabled/known/not-skipped filter is queue_board's own candidate filter; only the
    blocked verdict comes from the rule module.
    """
    candidates = [
        entry
        for entry in sorted(entries, key=lambda row: row["position"])
        if entry["enabled"]
        and entry["mission_id"] in states
        and entry["mission_id"] not in skipped
    ]
    verdicts = rule.classify_queue(candidates, states)
    return [
        f"{entry['mission_id']}: {verdicts[entry['mission_id']]['reason']}"
        for entry in candidates
        if verdicts[entry["mission_id"]]["state"] == rule.BLOCKED_STATE
    ]


def next_mission(
    entries: list[dict[str, Any]],
    states: dict[str, str],
    retry_flags: set[str],
    skipped: frozenset[str] = frozenset(),
    dependency_rule: Any | None = None,
) -> dict[str, Any] | None:
    """The mission to run next; with no rule the flag-off order is kept as before."""
    ordered = sorted(entries, key=lambda entry: entry["position"])
    known = [
        entry
        for entry in ordered
        if entry["enabled"] and entry["mission_id"] in states and entry["mission_id"] not in skipped
    ]
    if dependency_rule is None:
        for entry in known:
            if states[entry["mission_id"]] == ACTIVE_STATE:
                return entry
        for entry in known:
            state = states[entry["mission_id"]]
            if state == COMPLETED_STATE:
                continue
            if state == FAILED_STATE and entry["mission_id"] not in retry_flags:
                continue
            return entry
        return None
    # flag on: the retry filter stays queue_board's (find_first_due has no retry_flags),
    # the due/waiting/blocked pick itself is board_dependencies.find_first_due alone
    eligible = [
        entry
        for entry in known
        if states[entry["mission_id"]] != FAILED_STATE or entry["mission_id"] in retry_flags
    ]
    picked: dict[str, Any] | None = dependency_rule.find_first_due(eligible, states)
    return picked
