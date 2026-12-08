"""Board agent commands: whitelist, command validation, claim and finish, bounded runner.

Port of data-tables/ops/board_agent.py under the same names. A command row becomes a plan
only when its action and arguments are members of the fixed dictionaries below; no value from
the row reaches argv otherwise. Every subprocess runs with shell=False and a timeout.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ahawr_runner import settings_defaults
from ahawr_runner.board_agent import host_bridge, ops_tools
from ahawr_runner.n8n_tables import find_tables
from ahawr_runner.queue_ctl.full_queue import full_queue_enabled
from ahawr_runner.queue_ctl.selection import DASHBOARD
from ahawr_runner.queue_ctl.state_store import state_dir_from_env

POLL_SECONDS = 10
HEARTBEAT_SECONDS = 10
SNAPSHOT_SECONDS = 10
QUEUE_LOG_TAIL_PUBLISH_SECONDS = 10
QUEUE_LOG_TAIL_LINES = 200
MAX_CHARS_PER_LINE = 500
MAX_COMMANDS_PER_TICK = 1
SUBPROCESS_TIMEOUT_SECONDS = 60
DB_CALL_TIMEOUT_SECONDS = 30
# Same cap as board_ops_redact.MAX_CHARS.
MAX_OUTPUT_CHARS = 20000
AGENT_VERSION = "0.1.0"
QUEUE_WANTED_NAME = "queue_wanted"
# the ahawr-queue container mounts ./data-tables/ops read-only at /ops (docker-compose.yml:415);
# the host queue chain writes real_queue.log there, so the mount is the container's source.
CONTAINER_OPS_DIR = Path("/ops")
#: the package folder promoted by deploy_containers and the release folder the containers import
#: from: on the host both sit in the checkout, in the queue container the checkout is /repo (read
#: only) and the release folder is its own writable mount
CONTAINER_RELEASE_DIR = Path("/release")
CONTAINER_PACKAGE_DIR = Path("/repo/ahawr-runner/src/ahawr_runner")
PACKAGE_DIR = (
    CONTAINER_PACKAGE_DIR
    if CONTAINER_PACKAGE_DIR.is_dir()
    else Path(__file__).resolve().parents[1]
)
RELEASE_DIR = (
    CONTAINER_RELEASE_DIR
    if CONTAINER_RELEASE_DIR.is_dir()
    else Path(__file__).resolve().parents[3] / "release"
)
QUEUE_LOG_NAME = "real_queue.log"
QUEUE_LOG_PATH_ENV = "QUEUE_LOG_PATH"


def ops_dir_for(module_file: Path) -> Path:
    """The ops folder next to the checkout the module is imported from; a module that sits too
    shallow for a checkout (the /release folder of a container) uses the container mount."""
    parents = module_file.resolve().parents
    if len(parents) > OPS_CHECKOUT_DEPTH:
        return parents[OPS_CHECKOUT_DEPTH] / "data-tables" / "ops"
    return CONTAINER_OPS_DIR


# shortcut: the host checkout layout (host agent runs and tests): src/ahawr_runner/board_agent is
# four levels below the repository's ahawr-runner folder. Upgrade when the log is published in.
OPS_CHECKOUT_DEPTH = 4
OPS_DIR = ops_dir_for(Path(__file__))
# the publish loop stops reading after this many consecutive unreadable polls (10 s each)
QUEUE_LOG_GIVEUP_AFTER_POLLS = 6


def resolve_queue_log_path() -> Path | None:
    """Where real_queue.log lives: env override, the container mount, the host checkout, or None."""
    env_value = os.environ.get(QUEUE_LOG_PATH_ENV, "").strip()
    if env_value:
        return Path(env_value)
    for candidate in (CONTAINER_OPS_DIR / QUEUE_LOG_NAME, OPS_DIR / QUEUE_LOG_NAME):
        if candidate.is_file():
            return candidate
    return None


REAL_QUEUE_LOG: Path | None = resolve_queue_log_path()
COMMAND_RESULT_STATUSES = frozenset({"done", "failed"})
SNAPSHOT_SECTIONS = frozenset(
    {
        "docker_vm",
        "docker_watchdog",
        "hardware",
        "health",
        "hermes_config",
        "memory_limits",
        "mem_guard_events",
        "models",
        "n8n",
        "queue",
        "queue_watch",
        "tg_relay",
    }
)
SECRET_KEY_MARKERS = ("token", "secret", "password", "chat_id", "api_key", "environ")
DB_ERRORS = (RuntimeError, OSError, subprocess.TimeoutExpired)
KILL_GRACE_SECONDS = 10
# same name as board_pg.DSN_ENV; not imported, so that mypy does not follow board_pg
DSN_ENV = "DASHBOARD_BOARD_PG_DSN"

QUEUE_CTL_ARGV: list[str] = [sys.executable, "-m", "ahawr_runner.queue_ctl"]
HOST_ACTIONS_NOTE = "goes through POST /v1/host-actions; the agent never runs docker"

REBUILD_SERVICES = frozenset(
    {"ahawr-runner", "ahawr-dashboard", "ahawr-retrieval", "ahawr-litellm"}
)
MEMORY_SERVICES = frozenset({"ahawr-runner", "ahawr-retrieval"})
MEMORY_GB = frozenset({"2", "3", "4", "5", "6", "7", "8"})
PRESETS = frozenset({"enable_thinking", "ensure_prod_preset"})
ARCHIVE_DAYS = frozenset({"14", "30", "60"})

RUNNER_TIMEOUT_SECONDS = 20
RUNNER_KEY_ENV = "CLAUDE_RUNNER_API_KEY"
RUNS_SCAN_LIMIT = 8
# the runs read of the heartbeat refresh is cut below the heartbeat cadence, so one hung
# runner cannot delay the next board.agent row past HEARTBEAT_SECONDS
REFRESH_TIMEOUT_SECONDS = 5
RUN_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")
PAUSE_DEADLINE_SECONDS = 8 * 60 * 60
DETAIL_MAX_CHARS = 600
DONE = "done"
FAILED = "failed"
REJECTED = "rejected"
WAITING = "waiting"
# the five queue states of the T005 contract (docs/board-ops.md "Queue state model");
# board_queue_status.py maps them to the Control tab work states
QUEUE_STATE_RUNNING = "RUNNING"
QUEUE_STATE_IDLE = "IDLE"
QUEUE_STATE_PAUSED = "PAUSED"
QUEUE_STATE_STOPPED = "STOPPED"
QUEUE_STATE_ERROR = "ERROR"

KNOWN_ACTIONS = frozenset(
    {
        "stop_mission",
        "pause_at_boundary",
        "resume",
        "restart_queue",
        "restart_queue_watch",
        "restart_docker_watchdog",
        "restart_tg_relay",
        "rebuild_service",
        "docker_update_memory",
        "set_llama_preset",
        "switch_model_pair",
        "send_test_notification",
        "start_mission_done_watch",
        "reset_qa_lock",
        "ops_archive_scan",
        "ops_archive_move",
        "ops_archive_restore",
        "deploy_containers",
    }
)
DANGEROUS_ACTIONS = frozenset(
    {
        "stop_mission",
        "pause_at_boundary",
        "restart_queue",
        "restart_queue_watch",
        "restart_docker_watchdog",
        "restart_tg_relay",
        "rebuild_service",
        "docker_update_memory",
        "set_llama_preset",
        "switch_model_pair",
        "reset_qa_lock",
        "ops_archive_move",
        "ops_archive_restore",
        "deploy_containers",
    }
)
OPS_TOOL_ACTIONS = frozenset(
    {
        "reset_qa_lock",
        "ops_archive_scan",
        "ops_archive_move",
        "ops_archive_restore",
        "deploy_containers",
    }
)
HOST_ACTION_ACTIONS = frozenset({"docker_update_memory", "start_mission_done_watch"})
IMPLEMENTED_ACTIONS = frozenset(
    {
        "stop_mission",
        "pause_at_boundary",
        "resume",
        "restart_queue",
        "rebuild_service",
        "reset_qa_lock",
        "ops_archive_scan",
        "ops_archive_move",
        "ops_archive_restore",
        "deploy_containers",
    }
)
ACTION_ARGS: Mapping[str, Mapping[str, frozenset[str]]] = {
    "rebuild_service": {"service": REBUILD_SERVICES},
    "docker_update_memory": {"service": MEMORY_SERVICES, "gb": MEMORY_GB},
    "set_llama_preset": {"preset": PRESETS},
    "ops_archive_scan": {"days": ARCHIVE_DAYS},
    "ops_archive_move": {"group": frozenset(ops_tools.GROUPS), "days": ARCHIVE_DAYS},
}


@dataclass(frozen=True)
class Plan:
    action: str
    args: dict[str, str]


@dataclass(frozen=True)
class Rejected:
    reason: str


@dataclass(frozen=True)
class RunResult:
    returncode: int | None
    stdout: str
    stderr: str


def _as_text(value: object) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str | int):
        return str(value)
    return None


def validate_command(row: Mapping[str, Any]) -> Plan | Rejected:
    action = row.get("action")
    if not isinstance(action, str) or action not in KNOWN_ACTIONS:
        return Rejected("unknown action")
    if action not in IMPLEMENTED_ACTIONS and action in HOST_ACTION_ACTIONS:
        return Rejected(f"{action} {HOST_ACTIONS_NOTE}")
    if action not in IMPLEMENTED_ACTIONS:
        return Rejected(f"{action} is not implemented in the agent")
    if action in DANGEROUS_ACTIONS and not row.get("confirm_token"):
        return Rejected(f"{action} has no server confirm")
    args = row.get("args_json") or {}
    if not isinstance(args, Mapping):
        return Rejected("args are not an object")
    allowed = ACTION_ARGS.get(action, {})
    if set(args) != set(allowed):
        return Rejected(f"{action} arguments must be {sorted(allowed)}")
    plan_args: dict[str, str] = {}
    for name, value in args.items():
        text = _as_text(value)
        if text is None or text not in allowed[name]:
            return Rejected(f"argument {name} is outside the allowed values")
        plan_args[name] = text
    return Plan(action=action, args=plan_args)


def dry_run() -> bool:
    return os.environ.get("BOARD_AGENT_DRY") == "1"


def run_argv(argv: list[str], timeout: float = SUBPROCESS_TIMEOUT_SECONDS) -> RunResult:
    if dry_run():
        print("DRY RUN, not executed:", argv)
        return RunResult(returncode=0, stdout="", stderr="")
    try:
        done = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return RunResult(
            returncode=None,
            stdout="",
            stderr=f"timeout after {timeout} s",
        )
    return RunResult(
        returncode=done.returncode,
        stdout=done.stdout[:MAX_OUTPUT_CHARS],
        stderr=done.stderr[:MAX_OUTPUT_CHARS],
    )


log = logging.getLogger("board_agent")

CLAIM_SQL = """
BEGIN;
UPDATE board.commands SET status = 'running', started_at = now()
WHERE id = (SELECT id FROM board.commands WHERE status = 'new'
            ORDER BY requested_at LIMIT 1 FOR UPDATE SKIP LOCKED)
  AND status = 'new'
  AND NOT EXISTS (SELECT 1 FROM board.commands WHERE status = 'running');
COMMIT
"""
# The partial unique index allows one running row, so this read returns the claimed row.
CLAIMED_SQL = (
    "SELECT id, action, args_json, confirm_token FROM board.commands "
    "WHERE status = 'running' ORDER BY started_at DESC, id DESC LIMIT 1"
)
# the mission being worked on writes its task state last (docs/board-ops.md, the mission row);
# the head of board.queue may be a mission that waits for another one.  A state namespace may
# serve several missions: the one named like the key wins
LAST_STATE_SQL = (
    "SELECT s.status, coalesce(m.mission_id, s.state_key) AS mission_id FROM {task_state} s "
    "LEFT JOIN {missions} m ON coalesce(nullif(m.state_namespace, ''), m.mission_id) = s.state_key "
    "WHERE s.state_key <> '' "
    'ORDER BY s."updatedAt" DESC, (m.mission_id = s.state_key) DESC LIMIT 1'
)
ACTIVE_STATUS = "active"


class BoardDb(Protocol):
    def q(self, sql: str, params: Sequence[object] | None = None) -> list[Any]: ...

    def x(self, sql: str, params: Sequence[object] | None = None) -> int: ...


class _TableRows:
    """What n8n_tables.find_tables asks of a connection, over a BoardDb."""

    def __init__(self, db: BoardDb) -> None:
        self._db = db
        self._rows: list[Any] = []

    def execute(self, sql: str, params: Sequence[object]) -> _TableRows:
        self._rows = self._db.q(sql, params)
        return self

    def fetchall(self) -> list[Any]:
        return self._rows


class PgdbDb:
    """BoardDb over psycopg; the DSN is read from the environment and never logged."""

    def __init__(self) -> None:
        self._conn: Any = None

    def _connection(self) -> Any:
        # loaded by name, lazily: the module imports (and type-checks) without psycopg
        psycopg = importlib.import_module("psycopg")
        dict_row = importlib.import_module("psycopg.rows").dict_row
        if self._conn is not None and not self._conn.closed:
            return self._conn
        dsn = os.environ.get(DSN_ENV, "").strip()
        if not dsn:
            raise RuntimeError(f"{DSN_ENV} is not set")
        try:
            self._conn = psycopg.connect(
                dsn,
                row_factory=dict_row,
                autocommit=True,
                prepare_threshold=None,
                connect_timeout=DB_CALL_TIMEOUT_SECONDS,
                options=f"-c statement_timeout={DB_CALL_TIMEOUT_SECONDS * 1000}",
            )
        except psycopg.Error as exc:
            # the error text of a failed connect can carry the DSN: name the type only
            raise RuntimeError(f"board database not reachable: {type(exc).__name__}") from exc
        return self._conn

    def _execute(self, sql: str, params: Sequence[object] | None) -> Any:
        psycopg = importlib.import_module("psycopg")
        connection = self._connection()
        try:
            return connection.execute(sql, params)
        except psycopg.Error as exc:
            raise RuntimeError(f"board query failed: {exc}") from exc

    def q(self, sql: str, params: Sequence[object] | None = None) -> list[Any]:
        rows: list[Any] = self._execute(sql, params).fetchall()
        return rows

    def x(self, sql: str, params: Sequence[object] | None = None) -> int:
        cursor = self._execute(sql, params)
        changed = 0
        while True:  # CLAIM_SQL is several statements; keep the count of the last write
            if (cursor.statusmessage or "").split(" ")[0] in ("UPDATE", "INSERT", "DELETE"):
                changed = int(cursor.rowcount)
            if not cursor.nextset():
                return changed


def _clean_line(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace").rstrip("\r\n").replace("\x00", "")
    return text[:MAX_CHARS_PER_LINE]


def _is_secret_key(key: object) -> bool:
    return isinstance(key, str) and any(marker in key.lower() for marker in SECRET_KEY_MARKERS)


def _without_secrets(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _without_secrets(item) for key, item in value.items() if not _is_secret_key(key)
        }
    if isinstance(value, list):
        return [_without_secrets(item) for item in value]
    return value


class BoardClient:
    def __init__(self, db: BoardDb, log_path: Path | None = None) -> None:
        self._db = db
        self._log_path = log_path if log_path is not None else REAL_QUEUE_LOG
        self._queue_log_offset = 0
        self._queue_log_missing_polls = 0

    def _execute(self, sql: str, params: Sequence[object], what: str) -> int | None:
        try:
            return self._db.x(sql, params)
        except DB_ERRORS as exc:
            log.error("%s not written: %s", what, exc)
            return None

    def claim_next(self) -> dict[str, Any] | None:
        try:
            changed = self._db.x(CLAIM_SQL)
            if changed == 0:
                log.debug("no command claimed: none is new, or another claim won")
                return None
            rows = self._db.q(CLAIMED_SQL)
        except DB_ERRORS as exc:
            log.error("claim failed: %s", exc)
            return None
        if not rows:
            log.error("claim changed a row but the claimed command was not read back")
            return None
        claimed: dict[str, Any] = rows[0]
        return claimed

    def write_result(
        self, command: Mapping[str, Any], status: str, result_json: Mapping[str, Any]
    ) -> bool:
        if status not in COMMAND_RESULT_STATUSES:
            raise ValueError(f"status must be done or failed, not {status!r}")
        changed = self._execute(
            "UPDATE board.commands SET status = %s, finished_at = now(), result_json = %s "
            "WHERE id = %s AND status = 'running'",
            [status, json.dumps(result_json), command["id"]],
            f"result of command {command['id']}",
        )
        if changed == 0:
            log.error("command %s is not running; result not written", command["id"])
        return changed == 1

    def reject_command(self, command: Mapping[str, Any], reason: str) -> bool:
        changed = self._execute(
            "UPDATE board.commands SET status = 'rejected', finished_at = now(), "
            "result_json = %s WHERE id = %s AND status = 'running'",
            [json.dumps({"reason": reason}), command["id"]],
            f"rejection of command {command['id']}",
        )
        if changed == 0:
            log.error("command %s is not running; rejection not written", command["id"])
        return changed == 1

    def running_mission(self) -> str | None:
        """The mission_id of the task state written last, when it is still active.

        An older interrupted mission stays active in the table and is not named.  A
        database failure raises (DB_ERRORS): the caller keeps the last published value
        instead of reading an outage as no mission."""
        tables = find_tables(_TableRows(self._db))
        if not {"task_state", "missions"} <= tables.keys():
            return None
        # n8n table ids are letters and digits, quoted because of their case
        sql = LAST_STATE_SQL.format(
            task_state=f'"{tables["task_state"]}"', missions=f'"{tables["missions"]}"'
        )
        rows = self._db.q(sql)
        row = rows[0] if rows else None
        if not isinstance(row, dict) or row.get("status") != ACTIVE_STATUS:
            return None
        value = row.get("mission_id")
        return value if isinstance(value, str) and value else None

    def write_heartbeat(self) -> bool:
        changed = self._execute(
            "INSERT INTO board.agent (heartbeat_at, version, host_info_json) "
            "VALUES (now(), %s, %s)",
            [AGENT_VERSION, json.dumps(_heartbeat_info())],
            "heartbeat",
        )
        return changed == 1

    def publish_queue_log(self) -> bool:
        if self._log_path is None:
            log.debug("no queue log source: queue_log publish skipped")
            return False
        lines, offset = self._read_new_lines()
        if not lines:
            return True
        placeholders = ", ".join(["(now(), %s)"] * len(lines))
        changed = self._execute(
            f"INSERT INTO board.queue_log (at, line) VALUES {placeholders}",
            lines,
            "queue_log batch",
        )
        if changed != len(lines):
            return False
        self._queue_log_offset = offset
        return True

    def _read_new_lines(self) -> tuple[list[str], int]:
        start = self._queue_log_offset
        tail: deque[bytes] = deque(maxlen=QUEUE_LOG_TAIL_LINES)
        try:
            if self._log_path.stat().st_size < start:
                start = 0  # log was truncated or rotated
            with self._log_path.open("rb") as handle:
                handle.seek(start)
                offset = start
                for raw in handle:
                    if not raw.endswith(b"\n"):
                        break  # partial line, read again on the next poll
                    offset += len(raw)
                    tail.append(raw)
        except OSError as exc:
            self._queue_log_missing_polls += 1
            if self._queue_log_missing_polls >= QUEUE_LOG_GIVEUP_AFTER_POLLS:
                path = self._log_path
                self._log_path = None
                log.warning(
                    "queue log %s unread for %d polls in a row (%s); reading stops",
                    path,
                    self._queue_log_missing_polls,
                    exc,
                )
            else:
                log.error("queue log %s not read: %s", self._log_path, exc)
            return [], self._queue_log_offset
        self._queue_log_missing_polls = 0
        return [_clean_line(raw) for raw in tail], offset

    def publish_snapshot(self, snapshot: Mapping[str, Any]) -> bool:
        kept = {
            key: _without_secrets(value)
            for key, value in snapshot.items()
            if key in SNAPSHOT_SECTIONS
        }
        changed = self._execute(
            "INSERT INTO board.host_snapshot (at, data_json) VALUES (now(), %s)",
            [json.dumps(kept)],
            "host_snapshot",
        )
        return changed == 1


class AgentError(RuntimeError):
    """A handler step failed; the message is the reason written to result_json."""


@dataclass(frozen=True)
class Outcome:
    status: str
    result: dict[str, Any]


def _checked(
    argv: list[str], what: str, timeout: float = SUBPROCESS_TIMEOUT_SECONDS
) -> RunResult:
    done = run_argv(argv, timeout=timeout)
    if done.returncode != 0:
        tail = done.stderr[-DETAIL_MAX_CHARS:]
        raise AgentError(f"{what} failed (exit {done.returncode}): {tail}")
    return done


class QueueChild:
    """The queue_ctl process of this agent: its own session, stopped through its group."""

    def __init__(self) -> None:
        self.process: subprocess.Popen[bytes] | None = None
        self.pgid: int | None = None
        self.boundary_requested = False

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self) -> None:
        if dry_run():
            print("DRY RUN, not executed:", QUEUE_CTL_ARGV)
            return
        try:
            self.process = subprocess.Popen(
                QUEUE_CTL_ARGV, shell=False, stdin=subprocess.DEVNULL, start_new_session=True
            )
        except OSError as exc:
            raise AgentError(f"queue_ctl not started: {exc}") from exc
        self.pgid = self.process.pid  # a new session makes the child its own group leader
        self.boundary_requested = False

    def stop(self) -> bool:
        """SIGTERM the group, SIGKILL after KILL_GRACE_SECONDS; False when nothing was running."""
        process, pgid = self.process, self.pgid
        if process is None or pgid is None:
            return False
        try:
            self._signal_group(pgid, signal.SIGTERM)
            try:
                process.wait(timeout=KILL_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                log.warning("queue_ctl group %d ignored SIGTERM, killing it", pgid)
                self._signal_group(pgid, signal.SIGKILL)
                process.wait(timeout=KILL_GRACE_SECONDS)
        except subprocess.TimeoutExpired as exc:
            raise AgentError(f"queue_ctl group {pgid} did not end after SIGKILL") from exc
        finally:
            self.process = None
            self.pgid = None
        return True

    @staticmethod
    def _signal_group(pgid: int, sig: signal.Signals) -> None:
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            log.info("group %d is already gone", pgid)

    def stop_at_boundary(self) -> bool:
        """Ask queue_ctl to stop after the mission in progress; True once it is gone."""
        process = self.process
        if process is None:
            return True
        if not self.boundary_requested and process.poll() is None:
            process.send_signal(signal.SIGTERM)  # the process only: the mission child must go on
            self.boundary_requested = True
        if process.poll() is None:
            return False
        self.process = None
        self.pgid = None
        return True


QUEUE = QueueChild()


@dataclass
class QueueStatus:
    """The additive T005 heartbeat fields of the queue agent (docs/board-ops.md
    "Additive heartbeat fields"): the state the agent knows of its queue_ctl child
    and of its own command outcomes, and the mission and task of the current Worker
    run.  The command handlers and run_tick update it; write_heartbeat publishes it."""

    queue_state: str | None = None
    mission_id: str | None = None
    task_id: str | None = None


# the live queue status the heartbeat publishes; a module global like QUEUE, the
# agent is one process and the status belongs to it
QUEUE_STATUS = QueueStatus()


def _heartbeat_info() -> dict[str, Any]:
    """The host_info_json payload of the heartbeat: the pid plus the additive T005
    fields.  A reader of an older row keeps working when a key is absent
    (board_queue_status.py); a null value reads the same way as a missing one."""
    return {
        "pid": os.getpid(),
        "queue_state": QUEUE_STATUS.queue_state,
        "mission_id": QUEUE_STATUS.mission_id,
        "task_id": QUEUE_STATUS.task_id,
    }


def _runner_argv(path: str, post: bool = False) -> list[str]:
    method = ["-X", "POST"] if post else []
    return [
        "curl",
        "-s",
        "-f",
        "-m",
        str(RUNNER_TIMEOUT_SECONDS),
        *method,
        "-H",
        "X-AHAWR-Dashboard: 1",
        f"{DASHBOARD}{path}",
    ]


def _list_runs(timeout: float) -> list[Any]:
    """The runner's runs list, one bounded read shared by _running_worker_run_id and
    _fetch_worker_run: the dry-run answer, the curl call, the JSON parse and the list
    validation.  The caller sets the bound: the heartbeat refresh passes a timeout
    below HEARTBEAT_SECONDS so a hung runner cannot delay the next board.agent row
    past the cadence; the command path keeps the runner bound."""
    if dry_run():
        print("DRY RUN, not executed:", _runner_argv(f"/api/runs?limit={RUNS_SCAN_LIMIT}"))
        return []
    body = _checked(
        _runner_argv(f"/api/runs?limit={RUNS_SCAN_LIMIT}"),
        "list runs",
        timeout=timeout,
    ).stdout
    try:
        answer = json.loads(body)
    except json.JSONDecodeError as exc:
        raise AgentError(f"runs answer is not JSON: {exc}") from exc
    runs = answer.get("runs") if isinstance(answer, dict) else None
    if not isinstance(runs, list):
        raise AgentError("runs answer has no runs list")
    return runs


def _running_worker_run_id() -> str | None:
    for run in _list_runs(RUNNER_TIMEOUT_SECONDS):
        if isinstance(run, dict) and run.get("role") == "worker" and run.get("status") == "running":
            run_id = run.get("run_id")
            if not isinstance(run_id, str) or not RUN_ID_PATTERN.fullmatch(run_id):
                raise AgentError("running worker run has no usable run_id")
            return run_id
    return None


_TASK_TITLE_PATTERN = re.compile(r"TASK\s+([^\s:]+)")


def _task_id_in_title(title: object) -> str | None:
    """The task key of a Worker run title ("TASK T003 ..." -> "T003"; titles.py names
    a run after the TASK line of the prompt), None when the title names no task."""
    if not isinstance(title, str):
        return None
    found = _TASK_TITLE_PATTERN.match(title)
    return found.group(1) if found else None


def _fetch_worker_run() -> dict[str, Any] | None:
    """The current Worker run: the first run of role worker whose status is queued or
    running (the selection of board_ops_state._current_worker_run and the "finishing"
    row of docs/board-ops.md "Mission and Task output per queue state"), None when no
    run is active.  Raises AgentError when the runs list cannot be read, like
    _running_worker_run_id."""
    for run in _list_runs(REFRESH_TIMEOUT_SECONDS):
        if (
            isinstance(run, dict)
            and run.get("role") == "worker"
            and run.get("status") in ("queued", "running")
        ):
            return run
    return None


def stop_mission() -> Outcome:
    run_id = _running_worker_run_id()
    if run_id is not None:
        _checked(_runner_argv(f"/api/runs/{run_id}/cancel", post=True), "cancel run")
    set_queue_wanted(False)
    QUEUE.stop()
    # the explicit stop of the T005 state model: mission and task end with it
    QUEUE_STATUS.queue_state = QUEUE_STATE_STOPPED
    QUEUE_STATUS.mission_id = None
    QUEUE_STATUS.task_id = None
    return Outcome(DONE, {"cancelled_run_id": run_id, "queue_chain": "stopped"})


def set_queue_wanted(wanted: bool) -> None:
    """Remember across container restarts that the operator wants the queue running."""
    if not full_queue_enabled(os.environ):
        return
    marker = state_dir_from_env(os.environ) / QUEUE_WANTED_NAME
    try:
        if wanted:
            marker.touch()
        else:
            marker.unlink(missing_ok=True)
    except OSError as exc:
        log.error("%s not changed: %s", marker, exc)


def queue_wanted() -> bool:
    if not full_queue_enabled(os.environ):
        return False
    return (state_dir_from_env(os.environ) / QUEUE_WANTED_NAME).is_file()


def pause_at_boundary(started_at: float, now: float) -> Outcome:
    if now - started_at >= PAUSE_DEADLINE_SECONDS:
        return Outcome(FAILED, {"reason": "no task boundary before the deadline; nothing stopped"})
    if dry_run():
        print("DRY RUN, not executed: stop queue_ctl at the task boundary")
        return Outcome(DONE, {"queue_chain": "stopped"})
    set_queue_wanted(False)
    if not QUEUE.stop_at_boundary():
        return Outcome(WAITING, {"reason": "a task is in progress"})
    # the boundary pause completed: the mission stays published, the boundary task ended
    QUEUE_STATUS.queue_state = QUEUE_STATE_PAUSED
    QUEUE_STATUS.task_id = None
    return Outcome(DONE, {"queue_chain": "stopped", "n8n": HOST_ACTIONS_NOTE})


def resume() -> Outcome:
    set_queue_wanted(True)
    if QUEUE.alive():
        return Outcome(DONE, {"started": False, "reason": "the queue is already running"})
    QUEUE.start()
    return Outcome(DONE, {"started": True, "queue": True})


def restart_queue() -> Outcome:
    set_queue_wanted(True)
    QUEUE.stop()
    QUEUE.start()
    return Outcome(DONE, {"queue_chain": "restarted"})


HANDLERS: Mapping[str, Callable[[], Outcome]] = {
    "stop_mission": stop_mission,
    "resume": resume,
    "restart_queue": restart_queue,
}


def _runner_call(method: str, path: str, payload: dict[str, Any] | None) -> Any:
    """One bounded request to the runner API; raises OSError or ValueError, never retries."""
    headers = {"Content-Type": "application/json"}
    key = os.environ.get(RUNNER_KEY_ENV)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        settings_defaults.runner_url() + path, data=data, method=method, headers=headers
    )
    with urllib.request.urlopen(request, timeout=RUNNER_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def request_via_host_actions(plan: Plan, call: host_bridge.RunnerCall) -> Outcome:
    reason = f"board agent command {plan.action} {plan.args.get('service', '')}".strip()
    result = host_bridge.request_host_action(call, plan.action, plan.args, reason)
    if result["status"] == host_bridge.REQUESTED_STATUS:
        return Outcome(DONE, result)
    return Outcome(REJECTED, result)


def _request_recreate(service: str) -> dict[str, Any]:
    plan = Plan(action="rebuild_service", args={"service": service})
    return host_bridge.request_host_action(
        _runner_call, plan.action, plan.args, f"board agent command deploy_containers {service}"
    )


def _qa_request_running() -> bool:
    answer = _runner_call("GET", "/v1/qa/requests?status=running", None)
    return bool(answer)


def _ops_tool(plan: Plan) -> Outcome:
    """The host tools of ops_tools.py; a refusal is a failed command with its reason."""
    try:
        if plan.action == "reset_qa_lock":
            result = ops_tools.reset_qa_lock(OPS_DIR, _qa_request_running)
        elif plan.action == "ops_archive_scan":
            result = ops_tools.scan_archive(OPS_DIR, int(plan.args["days"]))
        elif plan.action == "ops_archive_move":
            result = ops_tools.move_to_archive(OPS_DIR, plan.args["group"], int(plan.args["days"]))
        elif plan.action == "ops_archive_restore":
            result = ops_tools.restore_archive(OPS_DIR)
        else:
            result = ops_tools.deploy(PACKAGE_DIR, RELEASE_DIR, _request_recreate)
    except ops_tools.ToolError as exc:
        return Outcome(FAILED, {"reason": str(exc)})
    except OSError as exc:
        return Outcome(FAILED, {"reason": f"{plan.action}: {exc}"})
    return Outcome(DONE, result)


def execute(plan: Plan, started_at: float) -> Outcome:
    try:
        if plan.action in OPS_TOOL_ACTIONS:
            return _ops_tool(plan)
        if plan.action == "rebuild_service":
            return request_via_host_actions(plan, _runner_call)
        if plan.action == "pause_at_boundary":
            return pause_at_boundary(started_at, time.monotonic())
        handler = HANDLERS.get(plan.action)
        if handler is None:
            return Outcome(REJECTED, {"reason": f"{plan.action} is not implemented in the agent"})
        return handler()
    except AgentError as exc:
        # the ERROR of the T005 state model: the agent or the queue reported a failure
        QUEUE_STATUS.queue_state = QUEUE_STATE_ERROR
        return Outcome(FAILED, {"reason": str(exc)})


STOP_FILE = OPS_DIR / "board_agent.stop"
MAX_CONSECUTIVE_TICK_ERRORS = 5


@dataclass
class LoopState:
    pending: dict[str, Any] | None = None
    pending_started_at: float = 0.0
    last_queue_log_at: float | None = None
    last_snapshot_at: float | None = None


def _due(last_at: float | None, now: float, interval_seconds: float) -> bool:
    return last_at is None or now - last_at >= interval_seconds


def _refresh_queue_status(client: BoardClient) -> None:
    """Refresh the additive heartbeat fields from the live state (T005 contract).

    Only while queue_ctl runs: the current Worker run and the running mission are
    read, and the state becomes RUNNING with a Worker run and IDLE without one.  A
    failed read keeps the last published values (the reader's freshness rule covers a
    stale row); the explicit outcomes STOPPED, PAUSED and ERROR belong to the command
    handlers and are not overwritten while queue_ctl is not running.  A queue_ctl that
    died on its own is reported as ERROR: no command stopped it, and the mission may
    be half done."""
    process = QUEUE.process
    exit_code = process.poll() if process is not None else None
    if exit_code is not None:
        # only an unexpected exit lands here: stop() and stop_at_boundary() clear the process
        QUEUE_STATUS.queue_state = QUEUE_STATE_ERROR
        QUEUE_STATUS.task_id = None
        log.warning("queue_ctl exited on its own (exit code %s); publishing ERROR", exit_code)
        return
    if not QUEUE.alive():
        return
    try:
        run = _fetch_worker_run()
        mission_id = client.running_mission()
    # DB_ERRORS covers AgentError: it is a RuntimeError (the runs read raises both kinds)
    except DB_ERRORS as exc:
        log.warning("queue status not refreshed: %s", exc)
        return
    QUEUE_STATUS.task_id = _task_id_in_title(run.get("title")) if run is not None else None
    QUEUE_STATUS.mission_id = mission_id
    QUEUE_STATUS.queue_state = (
        QUEUE_STATE_RUNNING if run is not None else QUEUE_STATE_IDLE
    )


def _handle_command(client: BoardClient, command: Mapping[str, Any], started_at: float) -> bool:
    plan = validate_command(command)
    if isinstance(plan, Rejected):
        client.reject_command(command, plan.reason)
        return False
    outcome = execute(plan, started_at)
    if outcome.status == WAITING:
        return True
    if outcome.status == REJECTED:
        client.reject_command(command, str(outcome.result["reason"]))
    else:
        client.write_result(command, outcome.status, outcome.result)
    return False


def run_tick(
    client: BoardClient,
    state: LoopState,
    now: float,
    collect_snapshot: Callable[[], Mapping[str, Any]] | None = None,
    max_commands: int = MAX_COMMANDS_PER_TICK,
) -> None:
    client.write_heartbeat()
    # the refreshed fields reach the next heartbeat; the heartbeat itself stays on cadence
    _refresh_queue_status(client)
    for _ in range(max_commands):
        if state.pending is None:
            claimed = client.claim_next()
            if claimed is None:
                break
            state.pending = claimed
            state.pending_started_at = now
        command = state.pending
        if _handle_command(client, command, state.pending_started_at):
            break
        state.pending = None
    if _due(state.last_queue_log_at, now, QUEUE_LOG_TAIL_PUBLISH_SECONDS):
        client.publish_queue_log()
        state.last_queue_log_at = now
    # shortcut: main passes no snapshot, no collector exists here, upgrade when one is written
    if collect_snapshot is not None and _due(state.last_snapshot_at, now, SNAPSHOT_SECONDS):
        client.publish_snapshot(collect_snapshot())
        state.last_snapshot_at = now


def main(max_ticks: int | None = None, poll_seconds: float = POLL_SECONDS) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    client = BoardClient(PgdbDb())
    state = LoopState()
    ticks = 0
    errors = 0
    try:
        while max_ticks is None or ticks < max_ticks:
            if STOP_FILE.exists():
                log.info("stop file %s found; exiting", STOP_FILE)
                return 0
            try:
                run_tick(client, state, time.monotonic())
            except Exception:
                errors += 1
                log.exception("tick failed (%d in a row)", errors)
                if errors >= MAX_CONSECUTIVE_TICK_ERRORS:
                    log.error("%d tick errors in a row; exiting", errors)
                    return 1
            else:
                errors = 0
            ticks += 1
            time.sleep(poll_seconds)
    except KeyboardInterrupt:
        log.info("interrupted; exiting")
    finally:
        try:
            QUEUE.stop()
        except AgentError as exc:
            log.error("queue_ctl not stopped on exit: %s", exc)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
