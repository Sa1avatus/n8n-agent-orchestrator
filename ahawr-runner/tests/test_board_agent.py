from __future__ import annotations

import importlib.util
import json
import logging
import os
import signal
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

OPS_DIR = Path(__file__).resolve().parents[1].parent / "data-tables" / "ops"
AGENT_PATH = OPS_DIR / "board_agent.py"
PACKAGE_MODULE = "ahawr_runner.board_agent"
MODULES_UNDER_TEST = ("host_file", PACKAGE_MODULE)
_target: list[str] = [MODULES_UNDER_TEST[0]]


def _load_agent() -> ModuleType:
    if _target[0] == PACKAGE_MODULE:
        return importlib.import_module(PACKAGE_MODULE)
    spec = importlib.util.spec_from_file_location("board_agent_under_test", AGENT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["board_agent_under_test"] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop("board_agent_under_test", None)
        raise
    return module


@pytest.fixture(autouse=True, params=MODULES_UNDER_TEST)
def module_under_test(request: pytest.FixtureRequest) -> Iterator[None]:
    if request.param == PACKAGE_MODULE:
        if importlib.util.find_spec("ahawr_runner") is None or (
            importlib.util.find_spec(PACKAGE_MODULE) is None
        ):
            pytest.skip(f"{PACKAGE_MODULE} does not exist yet")
    elif not AGENT_PATH.exists():
        pytest.skip(f"{AGENT_PATH} is absent (data-tables/ is not in git)")
    _target[0] = request.param
    yield
    _target[0] = MODULES_UNDER_TEST[0]


@pytest.fixture
def host_file_only() -> None:
    if _target[0] == PACKAGE_MODULE:
        pytest.skip("host mechanism: the package runs queue_ctl, see the package tests below")


host_only = pytest.mark.usefixtures("host_file_only")


# the two n8n data tables the running mission is read from
N8N_TABLES = [
    {"id": "TaskState1", "name": "Autonomous Agent Task State"},
    {"id": "Missions1", "name": "missions"},
]


class FakeDb:
    def __init__(
        self,
        x_result: int | None = None,
        q_result: list[Any] | None = None,
        raise_error: Exception | None = None,
    ) -> None:
        self.x_result = x_result
        self.q_result = q_result
        self.raise_error = raise_error
        self.x_calls: list[str] = []
        self.x_params: list[Sequence[object] | None] = []
        self.q_calls: list[str] = []

    def x(self, sql: str, params: Sequence[object] | None = None) -> int:
        self.x_calls.append(sql)
        self.x_params.append(params)
        if self.raise_error is not None:
            raise self.raise_error
        assert self.x_result is not None
        return self.x_result

    def q(self, sql: str, params: Sequence[object] | None = None) -> list[Any]:
        self.q_calls.append(sql)
        if self.raise_error is not None:
            raise self.raise_error
        if "public.data_table" in sql:
            return list(N8N_TABLES)
        assert self.q_result is not None
        return self.q_result


class SpawnGuard:
    """Stands in for subprocess.run: records every call and fails it unless a reply is set."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.reply: subprocess.CompletedProcess[str] | None = None
        self.error: Exception | None = None
        self.replies: list[subprocess.CompletedProcess[str]] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(argv), kwargs))
        if self.error is not None:
            raise self.error
        if self.replies:
            return self.replies.pop(0)
        if self.reply is None:
            raise AssertionError(f"unexpected subprocess: {argv}")
        return self.reply


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> SpawnGuard:
    guard = SpawnGuard()
    monkeypatch.setattr(subprocess, "run", guard)
    monkeypatch.delenv("BOARD_AGENT_DRY", raising=False)
    return guard


def _result_written(db: FakeDb) -> dict[str, Any]:
    params = db.x_params[-1]
    assert params is not None
    result: dict[str, Any] = json.loads(str(params[0]))
    return result


def test_claim_with_no_changed_rows_returns_none_without_readback() -> None:
    agent = _load_agent()
    db = FakeDb(x_result=0)
    client = agent.BoardClient(db)
    assert client.claim_next() is None
    assert db.q_calls == []


def test_claim_returns_exactly_one_row() -> None:
    agent = _load_agent()
    row = {"id": 7, "action": "resume", "args_json": {}, "confirm_token": None}
    db = FakeDb(x_result=1, q_result=[row])
    client = agent.BoardClient(db)
    claimed = client.claim_next()
    assert claimed is row
    assert len(db.q_result or []) == 1
    assert db.q_calls == [agent.CLAIMED_SQL]


def test_snapshot_strips_secret_keys() -> None:
    agent = _load_agent()
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    snapshot = {
        "queue": {"alive": True, "mission": "m1"},
        "tg_relay": {"alive": True, "last_update_id": 9},
        "docker_vm": {"avail_mb": 100},
        "token": "hunter2",
        "chat_id": 123,
        "environ": {"HOME": "/home/u"},
        "unknown_section": {"api_key": "abc"},
    }
    assert client.publish_snapshot(snapshot) is True
    params = db.x_params[0]
    assert params is not None
    kept = json.loads(str(params[0]))
    assert kept == {
        "queue": {"alive": True, "mission": "m1"},
        "tg_relay": {"alive": True, "last_update_id": 9},
        "docker_vm": {"avail_mb": 100},
    }


def test_write_result_rejects_running_status() -> None:
    agent = _load_agent()
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    with pytest.raises(ValueError):
        client.write_result({"id": 7}, "running", {"ok": True})
    assert db.x_calls == []


def test_db_timeout_is_logged_and_claim_returns_none(
    caplog: pytest.LogCaptureFixture,
) -> None:
    agent = _load_agent()
    db = FakeDb(
        raise_error=subprocess.TimeoutExpired("docker exec ahawr-postgres psql", 30)
    )
    client = agent.BoardClient(db)
    with caplog.at_level(logging.ERROR, logger="board_agent"):
        assert client.claim_next() is None
    assert db.q_calls == []
    assert "timed out" in caplog.text


def test_reject_command_writes_reason_and_reports_one_row() -> None:
    agent = _load_agent()
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    assert client.reject_command({"id": 7}, "not implemented") is True
    params = db.x_params[0]
    assert params is not None
    assert json.loads(str(params[0])) == {"reason": "not implemented"}


def test_reject_command_reports_false_when_no_row_changed() -> None:
    agent = _load_agent()
    db = FakeDb(x_result=0)
    client = agent.BoardClient(db)
    assert client.reject_command({"id": 7}, "not implemented") is False


def test_unknown_action_is_rejected_with_reason_in_result_json(spawned: SpawnGuard) -> None:
    agent = _load_agent()
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    row = {"id": 8, "action": "drop_tables", "args_json": {}, "confirm_token": "tok"}
    assert agent._handle_command(client, row, 0.0) is False
    assert "'rejected'" in db.x_calls[0]
    assert _result_written(db) == {"reason": "unknown action"}
    assert spawned.calls == []


@pytest.mark.parametrize(
    ("action", "args"),
    [
        ("rebuild_service", {"service": "ahawr-postgres"}),
        ("rebuild_service", {"service": "ahawr-runner; docker rm -f ahawr-postgres"}),
        ("rebuild_service", {"service": ["ahawr-runner"]}),
        ("docker_update_memory", {"service": "ahawr-runner", "gb": "9"}),
        ("set_llama_preset", {"preset": "enable_thinking && rm"}),
    ],
)
def test_argument_outside_allowed_values_never_reaches_argv(
    spawned: SpawnGuard, monkeypatch: pytest.MonkeyPatch, action: str, args: dict[str, Any]
) -> None:
    agent = _load_agent()
    # no action with argument whitelists is implemented yet, so the value guard is
    # reached only when the action is treated as implemented
    monkeypatch.setattr(agent, "IMPLEMENTED_ACTIONS", agent.IMPLEMENTED_ACTIONS | {action})
    row = {"id": 9, "action": action, "args_json": args, "confirm_token": "tok"}
    plan = agent.validate_command(row)
    assert isinstance(plan, agent.Rejected)
    assert "outside the allowed values" in plan.reason
    assert spawned.calls == []


@pytest.mark.parametrize("action", ["stop_mission", "pause_at_boundary", "restart_queue"])
def test_dangerous_action_without_confirm_is_not_executed(
    spawned: SpawnGuard, action: str
) -> None:
    agent = _load_agent()
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    row = {"id": 10, "action": action, "args_json": {}, "confirm_token": None}
    assert agent._handle_command(client, row, 0.0) is False
    assert _result_written(db) == {"reason": f"{action} has no server confirm"}
    assert spawned.calls == []


@host_only
def test_dangerous_action_with_confirm_reaches_the_runner(spawned: SpawnGuard) -> None:
    agent = _load_agent()
    spawned.reply = subprocess.CompletedProcess(["x"], 0, "", "")
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    row = {"id": 11, "action": "restart_queue", "args_json": {}, "confirm_token": "tok"}
    assert agent._handle_command(client, row, 0.0) is False
    assert spawned.calls and spawned.calls[0][0][0] == "powershell.exe"
    params = db.x_params[-1]
    assert params is not None
    assert params[0] == "done"
    assert json.loads(str(params[1])) == {"queue_chain": "restarted"}


def test_dry_run_prints_argv_and_spawns_nothing(
    spawned: SpawnGuard, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BOARD_AGENT_DRY", "1")
    agent = _load_agent()
    done = agent.run_argv(["docker", "stop", "x"])
    assert done.returncode == 0
    assert "DRY RUN, not executed: ['docker', 'stop', 'x']" in capsys.readouterr().out
    assert spawned.calls == []


def test_dry_run_resume_writes_done_without_spawning(
    spawned: SpawnGuard, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("BOARD_AGENT_DRY", "1")
    agent = _load_agent()
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    row = {"id": 12, "action": "resume", "args_json": {}, "confirm_token": None}
    assert agent._handle_command(client, row, 0.0) is False
    assert "DRY RUN" in capsys.readouterr().out
    assert spawned.calls == []
    assert db.x_params[-1] is not None and db.x_params[-1][0] == "done"


def test_run_argv_cuts_output_to_max_output_chars_and_passes_timeout(
    spawned: SpawnGuard,
) -> None:
    agent = _load_agent()
    spawned.reply = subprocess.CompletedProcess(
        ["x"], 3, "o" * (agent.MAX_OUTPUT_CHARS + 50), "e" * (agent.MAX_OUTPUT_CHARS + 1)
    )
    done = agent.run_argv(["x"])
    assert done.returncode == 3
    assert len(done.stdout) == agent.MAX_OUTPUT_CHARS
    assert len(done.stderr) == agent.MAX_OUTPUT_CHARS
    kwargs = spawned.calls[0][1]
    assert kwargs["timeout"] == agent.SUBPROCESS_TIMEOUT_SECONDS
    assert kwargs["shell"] is False


def test_run_argv_timeout_returns_no_returncode(spawned: SpawnGuard) -> None:
    agent = _load_agent()
    spawned.error = subprocess.TimeoutExpired(["x"], agent.SUBPROCESS_TIMEOUT_SECONDS)
    done = agent.run_argv(["x"])
    assert done.returncode is None
    assert "timeout" in done.stderr


def _log_file(tmp_path: Path, lines: Sequence[str] = ()) -> Path:
    path = tmp_path / "real_queue.log"
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    return path


@host_only
def test_resume_starts_nothing_when_all_run(spawned: SpawnGuard) -> None:
    agent = _load_agent()
    spawned.reply = subprocess.CompletedProcess(["x"], 0, "1\n", "")
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    row = {"id": 20, "action": "resume", "args_json": {}, "confirm_token": None}
    assert agent._handle_command(client, row, 0.0) is False
    argvs = [argv for argv, _ in spawned.calls]
    lists = agent.PROCESS_LIST_ARGV
    assert argvs == [lists["queue_alive"], lists["queue_watch_running"]]
    last_params = db.x_params[-1]
    assert last_params is not None
    assert json.loads(str(last_params[1])) == {
        "started": False,
        "reason": "the queue and queue_watch are already running",
    }


@host_only
def test_resume_starts_the_chain_when_only_queue_watch_runs(spawned: SpawnGuard) -> None:
    agent = _load_agent()
    texts = ("0\n", "", "1\n")
    spawned.replies = [subprocess.CompletedProcess(["x"], 0, text, "") for text in texts]
    outcome = agent.resume()
    assert outcome == agent.Outcome(agent.DONE, {"started": True, "queue": True})
    assert len(spawned.calls) == 3
    assert spawned.calls[0][0] == agent.PROCESS_LIST_ARGV["queue_alive"]
    assert agent.QUEUE_CHAIN_COMMAND_LINE in spawned.calls[1][0][-1]
    assert spawned.calls[2][0] == agent.PROCESS_LIST_ARGV["queue_watch_running"]


@host_only
def test_resume_starts_both_when_both_are_gone(spawned: SpawnGuard) -> None:
    agent = _load_agent()
    spawned.reply = subprocess.CompletedProcess(["x"], 0, "0\n", "")
    outcome = agent.resume()
    expected = {"started": True, "queue": True, "queue_watch": True}
    assert outcome == agent.Outcome(agent.DONE, expected)
    assert len(spawned.calls) == 4
    assert agent.QUEUE_CHAIN_COMMAND_LINE in spawned.calls[1][0][-1]
    assert agent.QUEUE_WATCH_COMMAND_LINE in spawned.calls[3][0][-1]


@host_only
def test_the_agent_names_the_board_queue_script_not_the_old_fixed_list() -> None:
    agent = _load_agent()
    assert "real_queue_board.sh" in agent.QUEUE_CHAIN_COMMAND_LINE
    for pattern in (agent.KILL_PATTERNS["queue_chain"], agent.PROCESS_LIST_ARGV["queue_alive"][-1]):
        assert "_board" in pattern


@host_only
def test_pause_at_boundary_waits_while_a_task_runs(
    spawned: SpawnGuard, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent = _load_agent()
    queue_log = _log_file(tmp_path, ["ended t0: ok", "started t1 (run 1)"])
    monkeypatch.setattr(agent, "REAL_QUEUE_LOG", queue_log)
    spawned.reply = subprocess.CompletedProcess(["x"], 0, "1\n", "")
    outcome = agent.pause_at_boundary(0.0, 60.0)
    assert outcome.status == agent.WAITING
    assert [argv for argv, _ in spawned.calls] == [agent.PROCESS_LIST_ARGV["queue_alive"]]


@host_only
def test_pause_command_stays_pending_while_a_task_runs(
    spawned: SpawnGuard, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "REAL_QUEUE_LOG", _log_file(tmp_path, ["started t1 (run 1)"]))
    spawned.reply = subprocess.CompletedProcess(["x"], 0, "1\n", "")
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    row = {"id": 22, "action": "pause_at_boundary", "args_json": {}, "confirm_token": "tok"}
    assert agent._handle_command(client, row, agent.time.monotonic()) is True
    assert db.x_calls == []
    assert len(spawned.calls) == 1


@host_only
def test_pause_at_boundary_stops_chain_once_task_ends(
    spawned: SpawnGuard, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent = _load_agent()
    queue_log = _log_file(tmp_path, ["started t1 (run 1)", "ended t1: ok"])
    monkeypatch.setattr(agent, "REAL_QUEUE_LOG", queue_log)
    spawned.reply = subprocess.CompletedProcess(["x"], 0, "1\n", "")
    outcome = agent.pause_at_boundary(0.0, 60.0)
    assert outcome.status == agent.DONE
    assert outcome.result["queue_chain"] == "stopped"
    assert len(spawned.calls) == 2
    assert agent.KILL_PATTERNS["queue_chain"] in spawned.calls[1][0][-1]


@host_only
def test_pause_at_boundary_expires_at_deadline_without_stopping(
    spawned: SpawnGuard, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "REAL_QUEUE_LOG", _log_file(tmp_path, ["started t1 (run 1)"]))
    spawned.reply = subprocess.CompletedProcess(["x"], 0, "1\n", "")
    before = agent.pause_at_boundary(0.0, agent.PAUSE_DEADLINE_SECONDS - 1)
    assert before.status == agent.WAITING
    expired = agent.pause_at_boundary(0.0, agent.PAUSE_DEADLINE_SECONDS)
    assert expired.status == agent.FAILED
    assert "nothing stopped" in expired.result["reason"]
    assert len(spawned.calls) == 1


@host_only
def test_stop_mission_cancels_running_worker_then_kills_chain(spawned: SpawnGuard) -> None:
    agent = _load_agent()
    run = {"run_id": "run-1", "role": "worker", "status": "running"}
    spawned.reply = subprocess.CompletedProcess(["x"], 0, json.dumps({"runs": [run]}), "")
    outcome = agent.stop_mission()
    assert outcome == agent.Outcome(
        agent.DONE, {"cancelled_run_id": "run-1", "queue_chain": "stopped"}
    )
    argvs = [argv for argv, _ in spawned.calls]
    assert argvs[0] == agent._runner_argv(f"/api/runs?limit={agent.RUNS_SCAN_LIMIT}")
    assert argvs[1] == agent._runner_argv("/api/runs/run-1/cancel", post=True)
    assert argvs[2][:3] == ["powershell.exe", "-NoProfile", "-Command"]
    assert agent.KILL_PATTERNS["queue_chain"] in argvs[2][-1]


@host_only
def test_restart_queue_kills_chain_then_starts_it_with_fixed_argv(spawned: SpawnGuard) -> None:
    agent = _load_agent()
    spawned.reply = subprocess.CompletedProcess(["x"], 0, "", "")
    assert agent.restart_queue() == agent.Outcome(agent.DONE, {"queue_chain": "restarted"})
    assert len(spawned.calls) == 2
    assert agent.KILL_PATTERNS["queue_chain"] in spawned.calls[0][0][-1]
    assert agent.QUEUE_CHAIN_COMMAND_LINE in spawned.calls[1][0][-1]


def test_claim_lost_to_another_claim_executes_nothing(spawned: SpawnGuard, tmp_path: Path) -> None:
    agent = _load_agent()
    db = FakeDb(x_result=0)
    client = agent.BoardClient(db, log_path=_log_file(tmp_path))
    state = agent.LoopState()
    agent.run_tick(client, state, 0.0)
    assert state.pending is None
    assert db.q_calls == []
    assert spawned.calls == []
    assert not any("finished_at" in sql for sql in db.x_calls)


def test_run_tick_executes_at_most_max_commands(spawned: SpawnGuard, tmp_path: Path) -> None:
    agent = _load_agent()
    row = {"id": 30, "action": "drop_tables", "args_json": {}, "confirm_token": None}
    db = FakeDb(x_result=1, q_result=[row])
    client = agent.BoardClient(db, log_path=_log_file(tmp_path))
    agent.run_tick(client, agent.LoopState(), 0.0)
    assert len(db.q_calls) == agent.MAX_COMMANDS_PER_TICK == 1
    agent.run_tick(client, agent.LoopState(), 0.0, max_commands=3)
    assert len(db.q_calls) == 1 + 3
    assert spawned.calls == []


def test_run_tick_writes_heartbeat_each_tick_and_publishes_on_interval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent = _load_agent()
    db = FakeDb(x_result=0)
    client = agent.BoardClient(db, log_path=_log_file(tmp_path))
    queue_publishes: list[int] = []
    snapshot_publishes: list[int] = []

    def publish_queue_log() -> bool:
        queue_publishes.append(1)
        return True

    def publish_snapshot(snapshot: Any) -> bool:
        snapshot_publishes.append(1)
        return True

    monkeypatch.setattr(client, "publish_queue_log", publish_queue_log)
    monkeypatch.setattr(client, "publish_snapshot", publish_snapshot)
    state = agent.LoopState()
    queue_counts: list[int] = []
    snapshot_counts: list[int] = []
    for now in (0.0, 5.0, 10.0, 15.0, 20.0):
        agent.run_tick(client, state, now, collect_snapshot=lambda: {})
        queue_counts.append(len(queue_publishes))
        snapshot_counts.append(len(snapshot_publishes))
    assert queue_counts == [1, 1, 2, 2, 3]
    assert snapshot_counts == [1, 1, 2, 2, 3]
    assert sum("board.agent" in sql for sql in db.x_calls) == 5


@pytest.mark.parametrize("action", ["restart_tg_relay", "send_test_notification"])
def test_action_not_implemented_in_agent_is_rejected(spawned: SpawnGuard, action: str) -> None:
    agent = _load_agent()
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    row = {"id": 40, "action": action, "args_json": {}, "confirm_token": "tok"}
    assert agent._handle_command(client, row, 0.0) is False
    assert "'rejected'" in db.x_calls[0]
    assert _result_written(db) == {"reason": f"{action} is not implemented in the agent"}
    assert spawned.calls == []


def test_main_exits_after_max_ticks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    agent = _load_agent()
    db = FakeDb(x_result=0)
    real_client = agent.BoardClient
    log_path = _log_file(tmp_path)
    monkeypatch.setattr(agent, "PgdbDb", lambda: db)
    monkeypatch.setattr(agent, "BoardClient", lambda database: real_client(database, log_path))
    monkeypatch.setattr(agent, "STOP_FILE", tmp_path / "board_agent.stop")
    assert agent.main(max_ticks=3, poll_seconds=0) == 0
    assert sum("board.agent" in sql for sql in db.x_calls) == 3


class ClaimDb:
    """In-memory board.commands: CLAIM_SQL claims the oldest new row unless one is running."""

    def __init__(self, claim_sql: str, claimed_sql: str, statuses: list[str]) -> None:
        self.claim_sql = claim_sql
        self.claimed_sql = claimed_sql
        self.statuses = statuses

    def x(self, sql: str, params: Sequence[object] | None = None) -> int:
        assert sql == self.claim_sql
        if "running" in self.statuses or "new" not in self.statuses:
            return 0
        self.statuses[self.statuses.index("new")] = "running"
        return 1

    def q(self, sql: str, params: Sequence[object] | None = None) -> list[Any]:
        assert sql == self.claimed_sql
        running = [i for i, status in enumerate(self.statuses) if status == "running"]
        return [{"id": i, "action": "resume"} for i in running]


def test_claim_sql_allows_one_running_command_only() -> None:
    agent = _load_agent()
    assert "NOT EXISTS (SELECT 1 FROM board.commands WHERE status = 'running')" in agent.CLAIM_SQL
    assert "status = 'new'" in agent.CLAIM_SQL


def test_second_claim_while_one_runs_is_refused() -> None:
    agent = _load_agent()
    statuses = ["new", "new"]
    client = agent.BoardClient(ClaimDb(agent.CLAIM_SQL, agent.CLAIMED_SQL, statuses))
    first = client.claim_next()
    assert first is not None and first["id"] == 0
    assert client.claim_next() is None
    assert statuses == ["running", "new"]


@pytest.mark.parametrize("action", ["stop_mission", "pause_at_boundary", "resume", "restart_queue"])
def test_whitelisted_action_is_accepted(action: str) -> None:
    agent = _load_agent()
    row = {"id": 1, "action": action, "args_json": {}, "confirm_token": "tok"}
    assert agent.validate_command(row) == agent.Plan(action=action, args={})


@pytest.mark.parametrize(
    "action", ["", "rm", "RESUME", "resume ", "resume;ls", "../resume", None, 5, ["resume"]]
)
def test_name_outside_whitelist_is_rejected(spawned: SpawnGuard, action: Any) -> None:
    agent = _load_agent()
    row = {"id": 1, "action": action, "args_json": {}, "confirm_token": "tok"}
    assert agent.validate_command(row) == agent.Rejected("unknown action")
    assert spawned.calls == []


def test_extra_argument_is_rejected_for_an_action_without_arguments() -> None:
    agent = _load_agent()
    row = {"id": 1, "action": "resume", "args_json": {"x": "1"}, "confirm_token": None}
    plan = agent.validate_command(row)
    assert isinstance(plan, agent.Rejected)
    assert "arguments must be" in plan.reason


# pause_at_boundary spawns nothing while a task runs, so it is not listed
@pytest.mark.parametrize("action", ["stop_mission", "resume", "restart_queue"])
@host_only
def test_every_spawned_argv_is_a_list_run_without_shell(
    spawned: SpawnGuard, action: str
) -> None:
    agent = _load_agent()
    spawned.reply = subprocess.CompletedProcess(["x"], 0, json.dumps({"runs": []}), "")
    db = FakeDb(x_result=1)
    row = {"id": 2, "action": action, "args_json": {}, "confirm_token": "tok"}
    agent._handle_command(agent.BoardClient(db), row, 0.0)
    assert spawned.calls
    for argv, kwargs in spawned.calls:
        assert isinstance(argv, list) and all(isinstance(part, str) for part in argv)
        assert kwargs["shell"] is False


class FakeQueueProcess:
    """Stands in for the queue_ctl Popen: SIGTERM to the group ends it unless it ignores it."""

    def __init__(self, argv: list[str], **kwargs: Any) -> None:
        self.argv = argv
        self.kwargs = kwargs
        self.pid = 4242
        self.exited = False
        self.ignores_term = False
        self.signals: list[int] = []
        self.group_signals: list[tuple[int, int]] = []

    def poll(self) -> int | None:
        return 0 if self.exited else None

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)

    def wait(self, timeout: float | None = None) -> int:
        if not self.exited:
            raise subprocess.TimeoutExpired(self.argv, timeout or 0)
        return 0

    def killpg(self, pgid: int, sig: int) -> None:
        self.group_signals.append((pgid, sig))
        if sig == signal.SIGKILL or not self.ignores_term:
            self.exited = True


@pytest.fixture
def queue_child(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[FakeQueueProcess]]:
    """Package only: Popen and killpg are fakes; the list holds every started child."""
    if _target[0] != PACKAGE_MODULE:
        pytest.skip("the package runs queue_ctl")
    agent = _load_agent()
    started: list[FakeQueueProcess] = []

    def fake_popen(argv: list[str], **kwargs: Any) -> FakeQueueProcess:
        started.append(FakeQueueProcess(argv, **kwargs))
        return started[-1]

    def fake_killpg(pgid: int, sig: int) -> None:
        started[-1].killpg(pgid, sig)

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(os, "killpg", fake_killpg)
    monkeypatch.setattr(agent, "QUEUE", agent.QueueChild())
    monkeypatch.delenv("BOARD_AGENT_DRY", raising=False)
    yield started


def test_resume_starts_queue_ctl_in_its_own_session(queue_child: list[FakeQueueProcess]) -> None:
    agent = _load_agent()
    outcome = agent.resume()
    assert outcome == agent.Outcome(agent.DONE, {"started": True, "queue": True})
    assert queue_child[0].argv == [sys.executable, "-m", "ahawr_runner.queue_ctl"]
    assert queue_child[0].kwargs["start_new_session"] is True
    assert queue_child[0].kwargs["shell"] is False
    assert agent.QUEUE.pgid == 4242
    again = agent.resume()
    assert again.result["started"] is False
    assert len(queue_child) == 1


def test_stop_mission_kills_the_stored_group_with_sigterm(
    spawned: SpawnGuard, queue_child: list[FakeQueueProcess]
) -> None:
    agent = _load_agent()
    spawned.reply = subprocess.CompletedProcess(["x"], 0, json.dumps({"runs": []}), "")
    agent.resume()
    outcome = agent.stop_mission()
    assert outcome.result == {"cancelled_run_id": None, "queue_chain": "stopped"}
    assert queue_child[0].group_signals == [(4242, signal.SIGTERM)]
    assert agent.QUEUE.pgid is None


def test_group_is_killed_after_the_grace_when_sigterm_is_ignored(
    queue_child: list[FakeQueueProcess],
) -> None:
    agent = _load_agent()
    agent.QUEUE.start()
    queue_child[0].ignores_term = True
    assert agent.QUEUE.stop() is True
    assert queue_child[0].group_signals == [(4242, signal.SIGTERM), (4242, signal.SIGKILL)]
    assert agent.KILL_GRACE_SECONDS > 0


def test_restart_queue_stops_then_starts_a_new_child(queue_child: list[FakeQueueProcess]) -> None:
    agent = _load_agent()
    agent.resume()
    assert agent.restart_queue() == agent.Outcome(agent.DONE, {"queue_chain": "restarted"})
    assert len(queue_child) == 2
    assert queue_child[0].group_signals == [(4242, signal.SIGTERM)]


def test_pause_asks_queue_ctl_to_stop_at_the_boundary(queue_child: list[FakeQueueProcess]) -> None:
    agent = _load_agent()
    agent.resume()
    waiting = agent.pause_at_boundary(0.0, 60.0)
    assert waiting.status == agent.WAITING
    assert queue_child[0].signals == [signal.SIGTERM]
    assert queue_child[0].group_signals == []
    assert agent.pause_at_boundary(0.0, 61.0).status == agent.WAITING
    assert queue_child[0].signals == [signal.SIGTERM]
    queue_child[0].exited = True
    assert agent.pause_at_boundary(0.0, 62.0).status == agent.DONE
    expired = agent.pause_at_boundary(0.0, agent.PAUSE_DEADLINE_SECONDS)
    assert expired.status == agent.FAILED


@pytest.mark.parametrize("action", ["docker_update_memory", "start_mission_done_watch"])
def test_host_only_actions_point_to_host_actions(spawned: SpawnGuard, action: str) -> None:
    agent = _load_agent()
    if _target[0] != PACKAGE_MODULE:
        pytest.skip("package only")
    row = {"id": 3, "action": action, "args_json": {}, "confirm_token": "tok"}
    plan = agent.validate_command(row)
    assert isinstance(plan, agent.Rejected)
    assert "POST /v1/host-actions" in plan.reason
    assert spawned.calls == []


def test_package_whitelist_equals_the_retired_host_whitelist() -> None:
    if _target[0] != PACKAGE_MODULE:
        pytest.skip("package only")
    if not AGENT_PATH.exists():
        pytest.skip(f"{AGENT_PATH} is absent (data-tables/ is not in git)")
    package = _load_agent()
    _target[0] = MODULES_UNDER_TEST[0]
    try:
        host = _load_agent()
    finally:
        _target[0] = PACKAGE_MODULE
    assert package.KNOWN_ACTIONS == host.KNOWN_ACTIONS, "KNOWN_ACTIONS differ"
    assert package.DANGEROUS_ACTIONS == host.DANGEROUS_ACTIONS, "DANGEROUS_ACTIONS differ"


def test_package_has_no_docker_or_powershell_argv() -> None:
    if _target[0] != PACKAGE_MODULE:
        pytest.skip("package only")
    agent = _load_agent()
    for name, value in vars(agent).items():
        if isinstance(value, list) and all(isinstance(part, str) for part in value):
            assert not {"docker", "powershell.exe"} & set(value), name
        if isinstance(value, dict):
            for item in value.values():
                if isinstance(item, list) and all(isinstance(part, str) for part in item):
                    assert not {"docker", "powershell.exe"} & set(item), name


class FakeCursor:
    """Three results like CLAIM_SQL: BEGIN, UPDATE 1, COMMIT."""

    def __init__(self) -> None:
        self.results = [("BEGIN", -1), ("UPDATE 1", 1), ("COMMIT", -1)]

    @property
    def statusmessage(self) -> str:
        return self.results[0][0]

    @property
    def rowcount(self) -> int:
        return self.results[0][1]

    def nextset(self) -> bool:
        self.results.pop(0)
        return bool(self.results)


def test_pgdb_x_returns_the_row_count_of_the_write_in_a_multi_statement_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if _target[0] != PACKAGE_MODULE:
        pytest.skip("package only")
    agent = _load_agent()
    db = agent.PgdbDb()
    monkeypatch.setattr(db, "_execute", lambda sql, params: FakeCursor())
    assert db.x(agent.CLAIM_SQL) == 1


def test_pgdb_without_a_dsn_fails_without_printing_one(monkeypatch: pytest.MonkeyPatch) -> None:
    if _target[0] != PACKAGE_MODULE:
        pytest.skip("package only")
    agent = _load_agent()
    fake = ModuleType("psycopg")
    fake.Error = Exception  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "psycopg", fake)
    rows = ModuleType("psycopg.rows")
    rows.dict_row = object()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "psycopg.rows", rows)
    monkeypatch.delenv(agent.DSN_ENV, raising=False)
    with pytest.raises(RuntimeError, match=agent.DSN_ENV):
        agent.PgdbDb().q("select 1")


# T009: the additive heartbeat fields of the T005 contract (docs/board-ops.md
# "Additive heartbeat fields"); the package publishes them, the retired host file does not.


def test_heartbeat_carries_the_additive_t005_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    if _target[0] != PACKAGE_MODULE:
        pytest.skip("package only")
    agent = _load_agent()
    monkeypatch.setattr(
        agent,
        "QUEUE_STATUS",
        agent.QueueStatus(
            queue_state=agent.QUEUE_STATE_RUNNING, mission_id="m1", task_id="T003"
        ),
    )
    db = FakeDb(x_result=1)
    client = agent.BoardClient(db)
    assert client.write_heartbeat() is True
    assert "INSERT INTO board.agent (heartbeat_at, version, host_info_json)" in db.x_calls[0]
    params = db.x_params[-1]
    assert params is not None
    assert params[0] == agent.AGENT_VERSION
    info = json.loads(str(params[1]))
    assert info["pid"] == os.getpid()
    assert info["queue_state"] == "RUNNING"
    assert info["mission_id"] == "m1"
    assert info["task_id"] == "T003"


def test_refresh_publishes_the_running_mission_and_task(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess]
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "QUEUE_STATUS", agent.QueueStatus())
    monkeypatch.setattr(
        agent,
        "_fetch_worker_run",
        lambda: {
            "run_id": "r1",
            "role": "worker",
            "status": "running",
            "title": "TASK T003 — worker run",
        },
    )
    db = FakeDb(q_result=[{"mission_id": "m1", "status": "active"}])
    client = agent.BoardClient(db)
    agent.resume()
    agent._refresh_queue_status(client)
    assert agent.QUEUE_STATUS.queue_state == agent.QUEUE_STATE_RUNNING
    assert agent.QUEUE_STATUS.mission_id == "m1"
    assert agent.QUEUE_STATUS.task_id == "T003"
    # the state written last names the mission, not the head of board.queue
    assert 'FROM "data_table_user_TaskState1" s' in db.q_calls[-1]
    assert "board.queue" not in db.q_calls[-1]


def test_the_task_id_of_a_run_title_has_no_colon() -> None:
    agent = _load_agent()
    assert agent._task_id_in_title("TASK T016: Store protocol") == "T016"


def test_a_finished_last_state_names_no_mission() -> None:
    agent = _load_agent()
    db = FakeDb(q_result=[{"mission_id": "m1", "status": "completed"}])
    assert agent.BoardClient(db).running_mission() is None


def test_refresh_without_a_worker_run_reads_idle(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess]
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "QUEUE_STATUS", agent.QueueStatus())
    monkeypatch.setattr(agent, "_fetch_worker_run", lambda: None)
    db = FakeDb(q_result=[])
    client = agent.BoardClient(db)
    agent.resume()
    agent._refresh_queue_status(client)
    assert agent.QUEUE_STATUS.queue_state == agent.QUEUE_STATE_IDLE
    assert agent.QUEUE_STATUS.mission_id is None
    assert agent.QUEUE_STATUS.task_id is None


def test_refresh_failure_keeps_the_last_published_values(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess]
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(
        agent,
        "QUEUE_STATUS",
        agent.QueueStatus(
            queue_state=agent.QUEUE_STATE_RUNNING, mission_id="m1", task_id="T003"
        ),
    )

    def fail() -> None:
        raise agent.AgentError("runs answer is not JSON")

    monkeypatch.setattr(agent, "_fetch_worker_run", fail)
    db = FakeDb(q_result=[])
    client = agent.BoardClient(db)
    agent.resume()
    agent._refresh_queue_status(client)
    assert agent.QUEUE_STATUS.queue_state == agent.QUEUE_STATE_RUNNING
    assert agent.QUEUE_STATUS.mission_id == "m1"
    assert agent.QUEUE_STATUS.task_id == "T003"
    assert db.q_calls == []


def test_stop_mission_records_stopped_and_clears_mission_and_task(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess], spawned: SpawnGuard
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(
        agent,
        "QUEUE_STATUS",
        agent.QueueStatus(
            queue_state=agent.QUEUE_STATE_RUNNING, mission_id="m1", task_id="T003"
        ),
    )
    spawned.reply = subprocess.CompletedProcess(["x"], 0, json.dumps({"runs": []}), "")
    agent.resume()
    outcome = agent.stop_mission()
    assert outcome.status == agent.DONE
    assert agent.QUEUE_STATUS.queue_state == agent.QUEUE_STATE_STOPPED
    assert agent.QUEUE_STATUS.mission_id is None
    assert agent.QUEUE_STATUS.task_id is None


def test_pause_at_boundary_done_records_paused_and_clears_the_task(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess]
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(
        agent,
        "QUEUE_STATUS",
        agent.QueueStatus(
            queue_state=agent.QUEUE_STATE_RUNNING, mission_id="m1", task_id="T003"
        ),
    )
    agent.resume()
    waiting = agent.pause_at_boundary(0.0, 60.0)
    assert waiting.status == agent.WAITING
    assert agent.QUEUE_STATUS.queue_state == agent.QUEUE_STATE_RUNNING
    queue_child[0].exited = True
    done = agent.pause_at_boundary(0.0, 61.0)
    assert done.status == agent.DONE
    assert agent.QUEUE_STATUS.queue_state == agent.QUEUE_STATE_PAUSED
    assert agent.QUEUE_STATUS.mission_id == "m1"
    assert agent.QUEUE_STATUS.task_id is None


def test_failed_command_records_error(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess]
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "QUEUE_STATUS", agent.QueueStatus())

    def refuse_start() -> None:
        raise agent.AgentError("queue_ctl not started")

    monkeypatch.setattr(agent.QUEUE, "start", refuse_start)
    outcome = agent.execute(agent.Plan(action="resume", args={}), 0.0)
    assert outcome.status == agent.FAILED
    assert agent.QUEUE_STATUS.queue_state == agent.QUEUE_STATE_ERROR


def test_fetch_worker_run_picks_the_first_queued_or_running_worker(
    spawned: SpawnGuard,
) -> None:
    if _target[0] != PACKAGE_MODULE:
        pytest.skip("package only")
    agent = _load_agent()
    runs = [
        {"run_id": "r1", "role": "reviewer", "status": "running"},
        {"run_id": "r2", "role": "worker", "status": "done"},
        {
            "run_id": "r3",
            "role": "worker",
            "status": "running",
            "title": "TASK T003 — worker run",
        },
    ]
    spawned.reply = subprocess.CompletedProcess(["x"], 0, json.dumps({"runs": runs}), "")
    run = agent._fetch_worker_run()
    assert run is not None
    assert run["run_id"] == "r3"


def test_run_tick_publishes_the_refreshed_fields_on_the_next_heartbeat(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess], tmp_path: Path
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "QUEUE_STATUS", agent.QueueStatus())
    agent.resume()
    monkeypatch.setattr(
        agent,
        "_fetch_worker_run",
        lambda: {
            "run_id": "r1",
            "role": "worker",
            "status": "running",
            "title": "TASK T003 — worker run",
        },
    )
    db = FakeDb(x_result=0, q_result=[{"mission_id": "m1", "status": "active"}])
    client = agent.BoardClient(db, log_path=_log_file(tmp_path))
    agent.run_tick(client, agent.LoopState(), 0.0)
    agent.run_tick(client, agent.LoopState(), 10.0)
    heartbeats = [
        params
        for sql, params in zip(db.x_calls, db.x_params, strict=True)
        if "board.agent" in sql and params is not None
    ]
    assert len(heartbeats) == 2
    first = json.loads(str(heartbeats[0][1]))
    second = json.loads(str(heartbeats[1][1]))
    assert first["queue_state"] is None
    assert (second["queue_state"], second["mission_id"], second["task_id"]) == (
        "RUNNING",
        "m1",
        "T003",
    )


def test_refresh_reports_a_queue_ctl_that_died_on_its_own(
    monkeypatch: pytest.MonkeyPatch,
    queue_child: list[FakeQueueProcess],
    caplog: pytest.LogCaptureFixture,
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(
        agent,
        "QUEUE_STATUS",
        agent.QueueStatus(
            queue_state=agent.QUEUE_STATE_RUNNING, mission_id="m1", task_id="T003"
        ),
    )
    monkeypatch.setattr(
        agent,
        "_fetch_worker_run",
        lambda: {"run_id": "r1", "role": "worker", "status": "running"},
    )
    db = FakeDb(q_result=[{"mission_id": "m1", "status": "active"}])
    client = agent.BoardClient(db)

    class DeadQueueCtl:
        def poll(self) -> int | None:
            return 1

    monkeypatch.setattr(agent.QUEUE, "process", DeadQueueCtl())
    with caplog.at_level(logging.WARNING, logger="board_agent"):
        agent._refresh_queue_status(client)
    assert agent.QUEUE_STATUS.queue_state == agent.QUEUE_STATE_ERROR
    assert agent.QUEUE_STATUS.task_id is None
    assert db.q_calls == []
    assert "exit code 1" in caplog.text


def test_a_runs_read_over_the_bound_keeps_the_heartbeat_on_cadence(
    monkeypatch: pytest.MonkeyPatch,
    queue_child: list[FakeQueueProcess],
    spawned: SpawnGuard,
    tmp_path: Path,
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "QUEUE_STATUS", agent.QueueStatus())
    agent.resume()
    # the fake runner never answers: the read is cut with the timeout the real
    # subprocess.run raises once REFRESH_TIMEOUT_SECONDS elapsed
    spawned.error = subprocess.TimeoutExpired("curl", agent.REFRESH_TIMEOUT_SECONDS)
    db = FakeDb(x_result=0, q_result=[])
    client = agent.BoardClient(db, log_path=_log_file(tmp_path))
    # the fake clock: the two ticks are exactly HEARTBEAT_SECONDS apart
    agent.run_tick(client, agent.LoopState(), 0.0)
    agent.run_tick(client, agent.LoopState(), agent.HEARTBEAT_SECONDS)
    heartbeats = [
        params
        for sql, params in zip(db.x_calls, db.x_params, strict=True)
        if "board.agent" in sql and params is not None
    ]
    assert len(heartbeats) == 2
    assert spawned.calls
    assert {kwargs["timeout"] for _, kwargs in spawned.calls} == {agent.REFRESH_TIMEOUT_SECONDS}
    assert agent.REFRESH_TIMEOUT_SECONDS < agent.HEARTBEAT_SECONDS


def test_stop_mission_reads_the_runs_list_with_the_runner_bound(
    queue_child: list[FakeQueueProcess],
    spawned: SpawnGuard,
) -> None:
    agent = _load_agent()
    spawned.reply = subprocess.CompletedProcess(["x"], 0, json.dumps({"runs": []}), "")
    agent.stop_mission()
    # the stop path keeps the 20 s runner bound; only the heartbeat refresh uses 5 s
    assert spawned.calls
    assert {kwargs["timeout"] for _, kwargs in spawned.calls} == {agent.RUNNER_TIMEOUT_SECONDS}


# T010: the additive heartbeat fields across transitions, captured from the written
# board.agent rows (docs/board-ops.md "Additive heartbeat fields" and "Mission and Task
# output per queue state").  The payload carries the ids; the reader derives the name,
# title and role of the mission and task from the control records (board_queue_status.py).


def _heartbeat_payloads(db: FakeDb) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for sql, params in zip(db.x_calls, db.x_params, strict=True):
        if "board.agent" in sql and params is not None:
            payloads.append(json.loads(str(params[1])))
    return payloads


def _worker_run(task_id: str) -> dict[str, Any]:
    return {
        "run_id": f"run-{task_id}",
        "role": "worker",
        "status": "running",
        "title": f"TASK {task_id} — worker run",
    }


def test_heartbeat_publishes_the_mission_and_task_when_a_task_starts(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess], tmp_path: Path
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "QUEUE_STATUS", agent.QueueStatus())
    monkeypatch.setattr(agent, "_fetch_worker_run", lambda: _worker_run("T003"))
    db = FakeDb(x_result=0, q_result=[{"mission_id": "m1", "status": "active"}])
    client = agent.BoardClient(db, log_path=_log_file(tmp_path))
    agent.resume()
    agent.run_tick(client, agent.LoopState(), 0.0)
    agent.run_tick(client, agent.LoopState(), 10.0)
    payloads = _heartbeat_payloads(db)
    assert len(payloads) == 2
    # the first row of the day is written before any refresh: still empty
    assert payloads[0]["queue_state"] is None
    assert payloads[0]["mission_id"] is None
    assert payloads[0]["task_id"] is None
    # the second row publishes what the first tick refreshed
    assert (
        payloads[1]["queue_state"],
        payloads[1]["mission_id"],
        payloads[1]["task_id"],
    ) == (agent.QUEUE_STATE_RUNNING, "m1", "T003")


def test_heartbeat_task_fields_change_when_the_queue_advances_to_the_next_task(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess], tmp_path: Path
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "QUEUE_STATUS", agent.QueueStatus())
    runs = [_worker_run("T003")]
    monkeypatch.setattr(agent, "_fetch_worker_run", lambda: runs[0] if runs else None)
    db = FakeDb(x_result=0, q_result=[{"mission_id": "m1", "status": "active"}])
    client = agent.BoardClient(db, log_path=_log_file(tmp_path))
    agent.resume()
    agent.run_tick(client, agent.LoopState(), 0.0)
    agent.run_tick(client, agent.LoopState(), 10.0)
    first = _heartbeat_payloads(db)[-1]
    assert (first["mission_id"], first["task_id"]) == ("m1", "T003")
    # T003 ended and the queue moved on to the next task of the same mission; the
    # row written after the refresh that sees T004 carries the new task
    runs[0] = _worker_run("T004")
    agent.run_tick(client, agent.LoopState(), 20.0)
    agent.run_tick(client, agent.LoopState(), 30.0)
    second = _heartbeat_payloads(db)[-1]
    assert (
        second["queue_state"],
        second["mission_id"],
        second["task_id"],
    ) == (agent.QUEUE_STATE_RUNNING, "m1", "T004")


def test_heartbeat_clears_the_task_and_mission_when_the_mission_completes(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess], tmp_path: Path
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "QUEUE_STATUS", agent.QueueStatus())
    runs = [_worker_run("T003")]
    monkeypatch.setattr(agent, "_fetch_worker_run", lambda: runs[0] if runs else None)
    db = FakeDb(x_result=0, q_result=[{"mission_id": "m1", "status": "active"}])
    client = agent.BoardClient(db, log_path=_log_file(tmp_path))
    agent.resume()
    agent.run_tick(client, agent.LoopState(), 0.0)
    agent.run_tick(client, agent.LoopState(), 10.0)
    published = _heartbeat_payloads(db)[-1]
    assert (published["mission_id"], published["task_id"]) == ("m1", "T003")
    # the last task of m1 ended and no other mission is queued
    runs.clear()
    db.q_result = []
    agent.run_tick(client, agent.LoopState(), 20.0)
    agent.run_tick(client, agent.LoopState(), 30.0)
    final = _heartbeat_payloads(db)[-1]
    assert final["queue_state"] == agent.QUEUE_STATE_IDLE
    assert final["mission_id"] is None
    assert final["task_id"] is None


def test_heartbeat_publishes_idle_without_mission_or_task_when_none_is_active(
    monkeypatch: pytest.MonkeyPatch, queue_child: list[FakeQueueProcess], tmp_path: Path
) -> None:
    agent = _load_agent()
    monkeypatch.setattr(agent, "QUEUE_STATUS", agent.QueueStatus())
    monkeypatch.setattr(agent, "_fetch_worker_run", lambda: None)
    db = FakeDb(x_result=0, q_result=[])
    client = agent.BoardClient(db, log_path=_log_file(tmp_path))
    agent.resume()
    agent.run_tick(client, agent.LoopState(), 0.0)
    agent.run_tick(client, agent.LoopState(), 10.0)
    payload = _heartbeat_payloads(db)[-1]
    assert payload["queue_state"] == agent.QUEUE_STATE_IDLE
    assert payload["mission_id"] is None
    assert payload["task_id"] is None
