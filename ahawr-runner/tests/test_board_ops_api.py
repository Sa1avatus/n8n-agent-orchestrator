"""Board ops HTTP routes (ahawr_runner/board_ops_api.py): the dangerous
confirmation flow with the client-held token (prepare hands the real 32-hex
token, confirm consumes it and 400s on missing/expired/reused/mismatched
tokens), the stale-agent 503, the journal with sanitized results, repeat
refusals and the live-state flags with the optimistic version check."""

from __future__ import annotations

import inspect
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ahawr_runner.board import ConflictError, InMemoryBoardStore, LiveState, Mission
from ahawr_runner.board_ops_api import (
    _on_conflict,
    _on_missing,
    _on_runtime,
    _on_token,
    _on_value,
    _queue_panel,
    add_ops_routes,
)
from ahawr_runner.board_ops_guard import ConfirmTokens, TokenError
from ahawr_runner.board_ops_livestate import InMemoryLiveStateStore
from ahawr_runner.board_ops_store import InMemoryOpsStore
from ahawr_runner.board_ops_store_pg import PgOpsStore, UnavailableOpsStore

NOW = "2026-10-17T12:00:00+00:00"


def _fresh_store() -> InMemoryOpsStore:
    """A fresh in-memory store with a fresh heartbeat (agent alive)."""
    store = InMemoryOpsStore()
    store.put_heartbeat(None, None)
    return store


def _app_with(store: InMemoryOpsStore | None = None) -> FastAPI:
    """A runner-less app wired to the given (or fresh) in-memory stores;
    add_ops_routes keeps the pre-set store and installs the token registry
    and the exception handlers."""
    if store is None:
        store = _fresh_store()
    app = FastAPI()
    app.state.board_ops_store = store
    app.state.board_ops_livestate = InMemoryLiveStateStore()
    add_ops_routes(app)
    return app


def _stale_app() -> tuple[FastAPI, InMemoryOpsStore]:
    """The app with a heartbeat 40 s old (the stale-agent refusal path)."""
    store = _fresh_store()
    stamp = datetime.fromisoformat(store._heartbeats[-1].heartbeat_at)
    store._heartbeats[-1].heartbeat_at = (stamp - timedelta(seconds=40)).isoformat()
    return _app_with(store), store


# ---------------------------------------------------------------------------
# prepare: the dangerous confirmation flow
# ---------------------------------------------------------------------------

def test_prepare_dangerous_returns_token_and_writes_no_row() -> None:
    app = _app_with()
    client = TestClient(app)
    r = client.post("/api/board/ops/commands/prepare", json={"action": "restart_queue", "who": "alice"})
    assert r.status_code == 200, r.text
    body = r.json()
    token = body["confirm_token"]
    assert isinstance(token, str) and len(token) == 32 and all(c in "0123456789abcdef" for c in token)
    assert body["expires_at"] and body["consequences"] and body["command_preview"]
    # no row is written until the token is confirmed
    assert app.state.board_ops_store.list_commands(action="restart_queue") == []


def test_prepare_safe_enqueues_directly() -> None:
    app = _app_with()
    client = TestClient(app)
    r = client.post("/api/board/ops/commands/prepare", json={"action": "resume", "who": "alice"})
    assert r.status_code == 200, r.text
    command = r.json()["command"]
    assert command["action"] == "resume" and command["status"] == "new"
    # the safe path never issues a token
    assert "confirm_token" not in r.json()


# ---------------------------------------------------------------------------
# confirm: the client-held credential
# ---------------------------------------------------------------------------

def test_confirm_without_token_is_400() -> None:
    app = _app_with()
    client = TestClient(app)
    client.post("/api/board/ops/commands/prepare", json={"action": "restart_queue", "who": "alice"})
    r = client.post("/api/board/ops/commands/confirm", json={"action": "restart_queue"})
    assert r.status_code == 400 and r.json()["code"] == "token", r.text


def test_confirm_with_wrong_token_is_400() -> None:
    app = _app_with()
    client = TestClient(app)
    prep = client.post(
        "/api/board/ops/commands/prepare", json={"action": "restart_queue", "who": "alice"}
    ).json()
    # a token that was never issued
    r = client.post(
        "/api/board/ops/commands/confirm",
        json={"action": "restart_queue", "token": "f" * 32, "who": "alice"},
    )
    assert r.status_code == 400 and r.json()["code"] == "token", r.text
    # a valid token bound to a different user
    r = client.post(
        "/api/board/ops/commands/confirm",
        json={"action": "restart_queue", "token": prep["confirm_token"], "who": "bob"},
    )
    assert r.status_code == 400 and r.json()["code"] == "token", r.text


def test_confirm_with_valid_token_inserts_row() -> None:
    app = _app_with()
    client = TestClient(app)
    prep = client.post(
        "/api/board/ops/commands/prepare", json={"action": "restart_queue", "who": "alice"}
    ).json()
    r = client.post(
        "/api/board/ops/commands/confirm",
        json={"action": "restart_queue", "token": prep["confirm_token"], "who": "alice"},
    )
    assert r.status_code == 200, r.text
    row = r.json()["command"]
    assert row["action"] == "restart_queue" and row["status"] == "new"
    # the stored token is the audit trail; the wire value is masked
    assert row["confirm_token"] == "***"


def test_token_replay_is_400() -> None:
    app = _app_with()
    client = TestClient(app)
    prep = client.post(
        "/api/board/ops/commands/prepare", json={"action": "restart_queue", "who": "alice"}
    ).json()
    client.post(
        "/api/board/ops/commands/confirm",
        json={"action": "restart_queue", "token": prep["confirm_token"], "who": "alice"},
    )
    r = client.post(
        "/api/board/ops/commands/confirm",
        json={"action": "restart_queue", "token": prep["confirm_token"], "who": "alice"},
    )
    assert r.status_code == 400 and r.json()["code"] == "token", r.text


def test_expired_token_is_400() -> None:
    app = _app_with()
    clock = {"now": NOW}
    app.state.board_ops_confirm_tokens = ConfirmTokens(now_fn=lambda: clock["now"])
    client = TestClient(app)
    prep = client.post(
        "/api/board/ops/commands/prepare", json={"action": "restart_queue", "who": "alice"}
    ).json()
    # 120 s later the 60 s token is expired
    clock["now"] = (datetime.fromisoformat(NOW) + timedelta(seconds=120)).isoformat()
    r = client.post(
        "/api/board/ops/commands/confirm",
        json={"action": "restart_queue", "token": prep["confirm_token"], "who": "alice"},
    )
    assert r.status_code == 400 and r.json()["code"] == "token", r.text
    assert "expired" in r.json()["error"]["message"]


# ---------------------------------------------------------------------------
# the stale agent: 503 on prepare, confirm and repeat
# ---------------------------------------------------------------------------

def test_stale_heartbeat_is_503_on_prepare_confirm_and_repeat() -> None:
    app, store = _stale_app()
    client = TestClient(app)
    r = client.post("/api/board/ops/commands/prepare", json={"action": "resume", "who": "alice"})
    assert r.status_code == 503 and r.json()["code"] == "agent_stale", r.text
    assert "stale" in r.json()["error"]["message"]
    r = client.post("/api/board/ops/commands/confirm", json={"action": "resume", "token": "x" * 32})
    assert r.status_code == 503 and r.json()["code"] == "agent_stale", r.text
    store.insert_command("resume", None, "alice")
    row = store.list_commands(limit=1)[0]
    r = client.post(f"/api/board/ops/commands/{row.id}/repeat")
    assert r.status_code == 503 and r.json()["code"] == "agent_stale", r.text


# ---------------------------------------------------------------------------
# the journal: who, when, what, status and a sanitized result
# ---------------------------------------------------------------------------

def test_journal_shows_who_when_what_status_and_sanitized_result() -> None:
    app = _app_with()
    store = app.state.board_ops_store
    client = TestClient(app)
    client.post("/api/board/ops/commands/prepare", json={"action": "resume", "who": "alice"})
    prep = client.post(
        "/api/board/ops/commands/prepare", json={"action": "restart_queue", "who": "alice"}
    ).json()
    client.post(
        "/api/board/ops/commands/confirm",
        json={"action": "restart_queue", "token": prep["confirm_token"], "who": "alice"},
    )
    # finish the resume command with a result that carries credential-like
    # strings; the journal must answer them scrubbed.
    claimed = store.claim_next()
    store.finish_command(
        claimed.id,
        "done",
        {"note": "sk-" + "a" * 20, "hex": "b" * 32},
    )
    r = client.get("/api/board/ops/commands")
    assert r.status_code == 200, r.text
    entries = r.json()["commands"]
    resume = next(e for e in entries if e["action"] == "resume")
    restart = next(e for e in entries if e["action"] == "restart_queue")
    for entry in (resume, restart):
        for key in ("id", "action", "status", "requested_by", "requested_at", "result_json"):
            assert key in entry, key
    assert resume["requested_by"] == "alice"
    assert resume["status"] == "done"
    assert resume["result_json"] == {"note": "***", "hex": "***"}
    assert restart["status"] == "new"
    # the one-time confirmation token is never in the read route
    assert "confirm_token" not in restart


def test_a_long_journal_is_answered_as_a_list_not_collapsed_into_a_string() -> None:
    """The total size cap of sanitize_result turned a big journal into a string, which the
    response validation refused with a 500."""
    store = _fresh_store()
    client = TestClient(_app_with(store))
    for _ in range(40):
        store.insert_command("resume", {"note": "plain words " * 75}, "alice")

    r = client.get("/api/board/ops/commands")

    assert r.status_code == 200, r.text
    assert len(r.text) > 20000
    assert r.json()["count"] == 40


def test_sanitize_result_total_cap_can_be_left_off_for_a_dict_response() -> None:
    from ahawr_runner.board_ops_redact import sanitize_result

    rows = {"rows": [{"note": "plain words " * 75} for _ in range(40)]}

    assert isinstance(sanitize_result(rows), str)
    assert sanitize_result(rows, cap_total=False) == rows


def test_journal_rows_never_contain_the_confirm_token() -> None:
    app = _app_with()
    client = TestClient(app)
    prep = client.post(
        "/api/board/ops/commands/prepare", json={"action": "restart_queue", "who": "alice"}
    ).json()
    client.post(
        "/api/board/ops/commands/confirm",
        json={"action": "restart_queue", "token": prep["confirm_token"], "who": "alice"},
    )
    r = client.get("/api/board/ops/commands")
    assert r.status_code == 200, r.text
    for entry in r.json()["commands"]:
        assert "confirm_token" not in entry, entry


def test_stale_command_is_reaped_on_read() -> None:
    app = _app_with()
    store = app.state.board_ops_store
    client = TestClient(app)
    store.insert_command("resume", None, "alice")
    claimed = store.claim_next()
    stamp = datetime.fromisoformat(claimed.started_at)
    store._commands[claimed.id].started_at = (stamp - timedelta(seconds=900)).isoformat()
    r = client.get("/api/board/ops/commands")
    row = next(x for x in r.json()["commands"] if x["id"] == claimed.id)
    assert row["status"] == "failed" and row["result_json"] == {"reason": "timeout"}, row


# ---------------------------------------------------------------------------
# repeat: only repeatable safe actions
# ---------------------------------------------------------------------------

def test_repeat_dangerous_action_is_422() -> None:
    app = _app_with()
    store = app.state.board_ops_store
    client = TestClient(app)
    prep = client.post(
        "/api/board/ops/commands/prepare", json={"action": "restart_queue", "who": "alice"}
    ).json()
    client.post(
        "/api/board/ops/commands/confirm",
        json={"action": "restart_queue", "token": prep["confirm_token"], "who": "alice"},
    )
    danger_id = store.list_commands(action="restart_queue")[0].id
    r = client.post(f"/api/board/ops/commands/{danger_id}/repeat")
    assert r.status_code == 422, r.text
    assert "dangerous" in r.json()["error"]["message"]


def test_repeat_repeatable_safe_action_creates_a_new_row() -> None:
    app = _app_with()
    client = TestClient(app)
    first = client.post(
        "/api/board/ops/commands/prepare", json={"action": "send_test_notification", "who": "carol"}
    ).json()["command"]
    r = client.post(f"/api/board/ops/commands/{first['id']}/repeat")
    assert r.status_code == 200, r.text
    second = r.json()["command"]
    assert second["id"] != first["id"] and second["action"] == "send_test_notification"


def test_repeat_unknown_command_id_is_404() -> None:
    app = _app_with()
    client = TestClient(app)
    r = client.post("/api/board/ops/commands/9999/repeat")
    assert r.status_code == 404, r.text


# ---------------------------------------------------------------------------
# the rate limit
# ---------------------------------------------------------------------------

def test_rate_limit_is_429_after_the_limit_is_reached() -> None:
    app = _app_with()
    client = TestClient(app)
    r = client.put("/api/board/ops/settings", json={"ops_rate_limit_per_min": 3, "who": "admin"})
    assert r.status_code == 200, r.text
    for _ in range(3):
        r = client.post(
            "/api/board/ops/commands/prepare", json={"action": "send_test_notification", "who": "x"}
        )
        assert r.status_code == 200, r.text
    r = client.post(
        "/api/board/ops/commands/prepare", json={"action": "send_test_notification", "who": "x"}
    )
    assert r.status_code == 429 and r.json()["code"] == "rate_limit", r.text


# ---------------------------------------------------------------------------
# live-state flags
# ---------------------------------------------------------------------------

def test_livestate_get_and_put_flags() -> None:
    app = _app_with()
    client = TestClient(app)
    r = client.get("/api/board/ops/livestate/m1/flags")
    assert r.status_code == 200 and r.json() == {"flags": {}, "version": None}, r.text
    r = client.put(
        "/api/board/ops/livestate/m1/flags", json={"changes": {"paused": True}, "who": "carol"}
    )
    assert r.status_code == 200, r.text
    created = r.json()
    assert created["flags"]["paused"] is True and created["version"]
    # a change with the correct version lands
    r = client.put(
        "/api/board/ops/livestate/m1/flags",
        json={"changes": {"paused": False}, "version": created["version"], "who": "carol"},
    )
    assert r.status_code == 200 and r.json()["flags"]["paused"] is False, r.text


def test_livestate_put_with_stale_version_is_409() -> None:
    app = _app_with()
    client = TestClient(app)
    created = client.put(
        "/api/board/ops/livestate/m1/flags", json={"changes": {"paused": True}, "who": "carol"}
    ).json()
    r = client.put(
        "/api/board/ops/livestate/m1/flags",
        json={"changes": {"paused": False}, "version": "stale-version", "who": "carol"},
    )
    assert r.status_code == 409, r.text
    assert created["version"] in r.json()["error"]["message"]


def test_livestate_unknown_flag_is_400() -> None:
    app = _app_with()
    client = TestClient(app)
    r = client.put(
        "/api/board/ops/livestate/m1/flags", json={"changes": {"not_a_flag": True}}
    )
    assert r.status_code == 400, r.text


_STAND_IN_REQUEST: Any = {"type": "http", "method": "GET", "path": "/probe"}


def test_ops_conflict_handler_maps_conflict_error_to_409_conflict() -> None:
    """Pinned: board_ops_api._on_conflict answers 409 with code conflict and the
    exception message as error.message (the handler ignores the request)."""
    response = _on_conflict(_STAND_IN_REQUEST, ConflictError("command already running"))
    assert response.status_code == 409
    assert json.loads(bytes(response.body)) == {
        "status": "failed",
        "error": {"code": "conflict", "message": "command already running"},
        "code": "conflict",
        "status_code": 409,
    }


def test_ops_missing_handler_maps_key_error_to_404_not_found() -> None:
    """Pinned: board_ops_api._on_missing answers 404 with code not_found and the
    key repr as the message (str(KeyError) keeps the quotes)."""
    response = _on_missing(_STAND_IN_REQUEST, KeyError("cmd-7"))
    assert response.status_code == 404
    assert json.loads(bytes(response.body)) == {
        "status": "failed",
        "error": {"code": "not_found", "message": "'cmd-7'"},
        "code": "not_found",
        "status_code": 404,
    }


def test_ops_token_handler_maps_token_error_to_its_own_code_and_status() -> None:
    """Pinned: board_ops_api._on_token answers with TokenError's class-level
    code (token) and status_code (400), not a fixed literal."""
    response = _on_token(_STAND_IN_REQUEST, TokenError("token expired"))
    assert response.status_code == 400
    assert json.loads(bytes(response.body)) == {
        "status": "failed",
        "error": {"code": "token", "message": "token expired"},
        "code": "token",
        "status_code": 400,
    }


def test_ops_value_handler_maps_value_error_to_400_bad_request() -> None:
    """Pinned: board_ops_api._on_value answers 400 with code bad_request and the
    exception message as error.message."""
    response = _on_value(_STAND_IN_REQUEST, ValueError("unknown flag name"))
    assert response.status_code == 400
    assert json.loads(bytes(response.body)) == {
        "status": "failed",
        "error": {"code": "bad_request", "message": "unknown flag name"},
        "code": "bad_request",
        "status_code": 400,
    }


def test_ops_runtime_handler_maps_runtime_error_to_503_unavailable() -> None:
    """Pinned: board_ops_api._on_runtime answers 503 with code unavailable and
    the exception message as error.message."""
    response = _on_runtime(_STAND_IN_REQUEST, RuntimeError("ops agent heartbeat stale"))
    assert response.status_code == 503
    assert json.loads(bytes(response.body)) == {
        "status": "failed",
        "error": {"code": "unavailable", "message": "ops agent heartbeat stale"},
        "code": "unavailable",
        "status_code": 503,
    }


# ---------------------------------------------------------------------------
# S3 characterization: the hardcoded read caps of board_ops_store.py and
# board_ops_store_pg.py (audit ids a010-a025 in reports/ahawr-refactor-4).
# These tests pin the current literals before a later step moves them to
# settings; they do not change the stores.
# ---------------------------------------------------------------------------

class _FakePgCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows


class _FakePgConnection:
    """Records every (sql, params) PgOpsStore sends; reads answer with no rows."""

    def __init__(self) -> None:
        self.executed: list[tuple[str, Any]] = []

    def execute(self, sql: str, params: Any = ()) -> _FakePgCursor:
        self.executed.append((sql, params))
        return _FakePgCursor([])


def _fake_pg_store() -> tuple[PgOpsStore, _FakePgConnection]:
    """PgOpsStore built against a recording fake connection instead of a DSN.

    shortcut: the fake never returns rows, so only the recorded LIMIT param is
    checked; upgrade to respond() rows when fetch-side behaviour needs pinning."""
    conn = _FakePgConnection()
    original_connect = psycopg.connect
    psycopg.connect = lambda dsn, **kwargs: conn  # type: ignore[assignment]
    try:
        store = PgOpsStore("postgresql://fake-dsn")
    finally:
        psycopg.connect = original_connect
    return store, conn


def _limit_param(conn: _FakePgConnection, table: str) -> Any:
    """The last %s parameter of the recorded query on `table` (the LIMIT value)."""
    for sql, params in conn.executed:
        if f"FROM {table}" in sql:
            return params[-1]
    raise AssertionError(f"no query on {table!r} was recorded")


def test_ops_store_list_commands_default_page_limit_is_200_rows() -> None:
    """Pinned (a010, a014): list_commands without a limit returns at most 200
    rows, newest first; the rows beyond 200 are dropped."""
    store = InMemoryOpsStore()
    for _ in range(201):
        store.insert_command("watch_logs", None, "alice")
    rows = store.list_commands()
    assert len(rows) == 200
    assert rows[0].id == 201
    assert rows[-1].id == 2


def test_ops_store_changelog_default_rows_is_200_newest_first() -> None:
    """Pinned (a011, a015): changelog() with no limit keeps the 200 newest rows."""
    store = InMemoryOpsStore()
    for index in range(201):
        store.put_setting(f"ops_key_{index}", {"value": index}, None, "op")
    entries = store.changelog()
    assert len(entries) == 200
    assert entries[0].id == 201
    assert entries[-1].id == 2  # the oldest audit row falls off the default tail


def test_ops_store_queue_log_default_tail_is_1000_rows() -> None:
    """Pinned (a012, a016): get_queue_log() without a limit tails 1000 published
    rows, newest first.  shortcut: published rows arrive from n8n, not through
    a store method; the test seeds the internal tail for the cap check."""
    store = InMemoryOpsStore()
    store._queue_log = [{"at": NOW, "line": f"line {index}"} for index in range(1001)]
    tail = store.get_queue_log()
    assert len(tail) == 1000
    assert tail[0]["line"] == "line 1000"
    assert tail[-1]["line"] == "line 1"


def test_ops_store_snapshot_default_tail_is_100_rows() -> None:
    """Pinned (a013, a017): get_snapshot() without a limit tails 100 rows,
    newest first (a012's seeding note applies the same way)."""
    store = InMemoryOpsStore()
    store._snapshots = [{"at": NOW, "data_json": {"seq": index}} for index in range(101)]
    rows = store.get_snapshot("host_snapshot")
    assert len(rows) == 100
    assert rows[0]["data_json"] == {"seq": 100}
    assert rows[-1]["data_json"] == {"seq": 1}


def test_unavailable_ops_store_read_defaults_keep_the_shared_caps() -> None:
    """Pinned (a018, a019, a020, a021): the stub refuses reads before any query,
    so the effective caps are only the signature defaults."""
    defaults = {
        name: inspect.signature(getattr(UnavailableOpsStore, name)).parameters["limit"].default
        for name in ("list_commands", "changelog", "get_queue_log", "get_snapshot")
    }
    assert defaults == {
        "list_commands": 200,
        "changelog": 200,
        "get_queue_log": 1000,
        "get_snapshot": 100,
    }


def test_pg_ops_list_commands_default_limit_is_200_rows() -> None:
    """Pinned (a022): PgOpsStore sends the default 200 as the LIMIT parameter."""
    store, conn = _fake_pg_store()
    store.list_commands()
    assert _limit_param(conn, "commands") == 200


def test_pg_ops_changelog_default_limit_is_200_rows() -> None:
    """Pinned (a023): the changelog query LIMITs the default 200 rows."""
    store, conn = _fake_pg_store()
    store.changelog()
    assert _limit_param(conn, "changelog") == 200


def test_pg_ops_queue_log_default_limit_is_1000_rows() -> None:
    """Pinned (a024): the queue-log tail query LIMITs the default 1000 rows."""
    store, conn = _fake_pg_store()
    store.get_queue_log()
    assert _limit_param(conn, "queue_log") == 1000


def test_pg_ops_snapshot_default_limit_is_100_rows() -> None:
    """Pinned (a025): the host_snapshot query LIMITs the default 100 rows."""
    store, conn = _fake_pg_store()
    store.get_snapshot("host_snapshot")
    assert _limit_param(conn, "host_snapshot") == 100


def test_ops_store_rebuilds_after_the_database_comes_up(monkeypatch: Any) -> None:
    """The ops store that was unavailable at start is replaced by a connected one on a later request
    (the database started after the dashboard), at most once per STORE_RETRY_SECONDS."""
    calls: list[int] = []

    def connected() -> InMemoryOpsStore:
        calls.append(1)
        return _fresh_store()

    app = FastAPI()
    app.state.board_ops_store = UnavailableOpsStore("the database is starting up")
    app.state.board_ops_livestate = InMemoryLiveStateStore()
    add_ops_routes(app)
    app.state.board_ops_store = UnavailableOpsStore("the database is starting up")
    app.state.board_ops_store_tried = float("-inf")
    monkeypatch.setattr("ahawr_runner.board_ops_api.get_ops_store", connected)
    client = TestClient(app)
    assert client.get("/api/board/ops/commands").status_code == 200
    assert len(calls) == 1
    assert isinstance(app.state.board_ops_store, InMemoryOpsStore)


def _app_with_board_flag(features_json: str | None) -> FastAPI:
    from ahawr_runner.board import InMemoryBoardStore

    app = _app_with()
    board = InMemoryBoardStore()
    if features_json is not None:
        board.update_hermes_config(None, features_json=features_json)
    app.state.board_store = board
    return app


def test_ops_tools_actions_are_refused_while_the_flag_is_off() -> None:
    client = TestClient(_app_with_board_flag(None))

    for action, args in (
        ("reset_qa_lock", {}),
        ("ops_archive_scan", {"days": 30}),
        ("deploy_containers", {}),
    ):
        body = {"action": action, "args": args}
        response = client.post("/api/board/ops/commands/prepare", json=body)
        assert response.status_code == 422, action
        assert "ops_tools flag is off" in response.text


def test_ops_tools_actions_are_admitted_when_the_flag_is_on() -> None:
    client = TestClient(_app_with_board_flag('{"ops_tools": {"enabled": true}}'))

    dangerous = client.post(
        "/api/board/ops/commands/prepare", json={"action": "reset_qa_lock", "args": {}}
    )
    safe = client.post(
        "/api/board/ops/commands/prepare", json={"action": "ops_archive_scan", "args": {"days": 30}}
    )

    assert dangerous.status_code == 200 and dangerous.json()["confirm_token"]
    assert safe.status_code == 200 and safe.json()["command"]["action"] == "ops_archive_scan"


# ---------------------------------------------------------------------------
# Control status: GET /api/board/ops/status serves the Control status contract
# (docs/board-ops.md, "Control status contract"): the snapshot queue.alive
# guess is replaced by the additive heartbeat fields (derive_queue_status).
# Fakes only: the in-memory ops store plays board.agent and board.host_snapshot.
# ---------------------------------------------------------------------------


def _status_body(store: InMemoryOpsStore) -> dict[str, Any]:
    """The GET /api/board/ops/status answer over the given fake board state."""
    body: dict[str, Any] = TestClient(_app_with(store)).get("/api/board/ops/status").json()
    return body


def _empty_board_state(
    heartbeat_age_s: float = 0.0, host_info: dict[str, Any] | None = None
) -> InMemoryOpsStore:
    """A fake board state for the status route: one board.agent heartbeat
    ``heartbeat_age_s`` seconds old (``host_info_json`` carries the additive
    queue-agent fields) and one empty board.host_snapshot row — no queue_watch
    and no queue section, the post-cutover reality of board-ops.md
    'Root cause of "Queue stopped"'."""
    store = InMemoryOpsStore()
    store.put_heartbeat(None, host_info)
    if heartbeat_age_s:
        stamp = datetime.fromisoformat(store._heartbeats[-1].heartbeat_at)
        store._heartbeats[-1].heartbeat_at = (
            stamp - timedelta(seconds=heartbeat_age_s)
        ).isoformat()
    store._snapshots = [{"at": NOW, "data_json": {}}]
    return store


def test_status_pins_the_current_answer_for_a_live_agent_and_an_empty_board_state() -> None:
    """Contract T005/T011 (board-ops.md, 'Control status contract'): over a
    fresh board.agent heartbeat (no additive queue fields) and an empty board
    state (the snapshot carries no queue_watch and no queue section), the
    status route answers the agent, the additive ``queue_status`` and the
    process panel — the queue reads the derivation's empty answer
    (``STALE``, never 'stopped': the snapshot ``queue.alive`` guess of the
    retired host process probe is gone)."""
    store = _empty_board_state()
    body = _status_body(store)
    heartbeat = store.get_agent()
    assert heartbeat is not None

    assert set(body) == {"agent", "queue_status", "process_panel", "actions_enabled"}
    assert body["agent"] == {
        "status": "alive",
        "heartbeat_at": heartbeat.heartbeat_at,
        "actions_enabled": True,
    }
    assert set(body["queue_status"]) == {
        "service",
        "work",
        "paused",
        "boundary_pause",
        "mission",
        "task",
        "heartbeat_at",
        "age_seconds",
        "reason",
    }
    assert body["queue_status"]["service"] == "alive"
    assert body["queue_status"]["work"] == "stale"
    assert body["queue_status"]["heartbeat_at"] == heartbeat.heartbeat_at
    assert set(body["process_panel"]) == {
        "queue",
        "queue_watch",
        "docker_watchdog",
        "tg_relay",
        "n8n",
        "worker_run",
    }
    assert body["process_panel"]["queue"] == {
        "alive": None,
        "state": "STALE",
        "mission": None,
        "task": None,
        "last_event_age_s": None,
    }
    assert body["process_panel"]["queue_watch"] is None
    assert body["process_panel"]["docker_watchdog"] is None
    assert body["process_panel"]["n8n"] is None
    assert body["process_panel"]["worker_run"] is None
    assert body["process_panel"]["tg_relay"] == {"token": "не задан", "chat_id": "не задан"}
    assert body["actions_enabled"] is True


def test_status_pins_the_current_answer_for_a_stale_agent() -> None:
    """Pinned: a heartbeat 40 s old (STALE_AGENT_S = 30) answers agent.status
    'stale' and actions_enabled False on both levels; the queue reads the
    derivation's STALE (service 'stale', work 'stale', alive None) — the
    contract's answer to a stale heartbeat, never 'stopped'."""
    store = _empty_board_state(heartbeat_age_s=40.0)
    body = _status_body(store)

    assert body["agent"]["status"] == "stale"
    assert body["agent"]["actions_enabled"] is False
    assert body["actions_enabled"] is False
    assert body["process_panel"]["queue"]["alive"] is None
    assert body["process_panel"]["queue"]["state"] == "STALE"
    assert body["queue_status"]["service"] == "stale"
    assert body["queue_status"]["work"] == "stale"


def test_status_fresh_queue_container_heartbeat_without_mission_is_not_stopped() -> None:
    """Contract (board-ops.md, 'Queue state model' IDLE row and 'Additive
    heartbeat fields'): a fresh board.agent heartbeat publishing queue_state
    IDLE (queue_ctl alive, no mission) must not read as 'stopped' — STOPPED is
    explicit only.  The route answers the derivation (T011): the panel queue
    state is the published 'IDLE', never the 'Queue stopped' guess."""
    store = _empty_board_state(host_info={"queue_state": "IDLE", "mission_id": None})
    body = _status_body(store)

    queue = body["process_panel"]["queue"]
    assert queue.get("state") == "IDLE" or queue.get("alive") is True, queue


def test_status_stale_heartbeat_is_not_reported_as_stopped() -> None:
    """Contract (board-ops.md, 'Authoritative sources and freshness': a missing
    or stale heartbeat is STALE/UNKNOWN, never STOPPED): a stale board.agent
    heartbeat must read as STALE/UNKNOWN, never as the 'stopped' guess.  The
    route answers the derivation (T011): the panel queue state is 'STALE' and
    the queue_status service 'stale'."""
    store = _empty_board_state(heartbeat_age_s=40.0)
    body = _status_body(store)

    queue = body["process_panel"]["queue"]
    assert queue.get("state") in ("STALE", "UNKNOWN"), queue


def test_status_reads_the_heartbeat_once_for_both_statuses() -> None:
    """The agent liveness and the queue runtime status share one board.agent
    read: the route must not query the heartbeat twice (once per status)."""
    reads = 0

    class CountingStore(InMemoryOpsStore):
        def get_agent(self) -> Any:
            nonlocal reads
            reads += 1
            return super().get_agent()

    store = CountingStore()
    store.put_heartbeat(None, None)
    body = _status_body(store)

    assert reads == 1
    assert body["agent"]["heartbeat_at"] is not None
    assert body["queue_status"]["heartbeat_at"] is not None


def test_queue_status_stopped_needs_the_stop_record_from_the_journal() -> None:
    """The control records come from the command journal (one read): a STOPPED
    heartbeat with a done ``stop_mission`` row reads work 'stopped'; without
    the row the same heartbeat reads 'stale' (STOPPED is explicit only)."""
    store = _empty_board_state(host_info={"queue_state": "STOPPED"})
    without = _status_body(store)
    assert without["queue_status"]["work"] == "stale"

    command = store.insert_command("stop_mission", None, "alice")
    store.claim_next()
    store.finish_command(command.id, "done", {"queue_chain": "stopped"})
    with_record = _status_body(store)
    assert with_record["queue_status"]["work"] == "stopped"
    assert with_record["process_panel"]["queue"]["state"] == "STOPPED"


def test_queue_status_error_record_from_a_failed_queue_command() -> None:
    """A failed queue command is the failure record of the derivation: the
    work state 'error' carrying the command's reason; the published mission id
    still flows through."""
    store = _empty_board_state(host_info={"queue_state": "RUNNING", "mission_id": "M12"})
    command = store.insert_command("restart_queue", None, "alice")
    store.claim_next()
    store.finish_command(command.id, "failed", {"reason": "LAUNCH_FAILED"})
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["work"] == "error"
    assert "LAUNCH_FAILED" in queue_status["reason"]
    assert queue_status["mission"]["id"] == "M12"


def test_queue_status_boundary_pause_record_flags_the_pause() -> None:
    """A ``pause_at_boundary`` row is the boundary pause record: the running
    queue stays busy but the pause is flagged (the pause itself completes with
    the published PAUSED state)."""
    store = _empty_board_state(host_info={"queue_state": "RUNNING"})
    store.insert_command("pause_at_boundary", None, "alice")
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["work"] == "busy"
    assert queue_status["boundary_pause"] is True
    assert queue_status["paused"] is False


def test_queue_status_failed_restart_queue_is_superseded_by_a_newer_heartbeat() -> None:
    """Review T011: a failed ``restart_queue`` row is not a standing error — a
    newer fresh heartbeat publishing IDLE supersedes it, so the work state is
    the published ``idle`` and not ``error``."""
    store = _empty_board_state()
    command = store.insert_command("restart_queue", None, "alice")
    store.claim_next()
    store.finish_command(command.id, "failed", {"reason": "LAUNCH_FAILED"})
    store.put_heartbeat(None, {"queue_state": "IDLE"})
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["work"] == "idle"
    assert "LAUNCH_FAILED" not in queue_status["reason"]


def test_queue_status_done_resume_clears_an_older_failure() -> None:
    """Review T011: a done ``resume`` row after a failed command is the newest
    terminal queue row and clears the failure record: a RUNNING heartbeat
    reads ``busy``."""
    store = _empty_board_state()
    failed = store.insert_command("restart_queue", None, "alice")
    store.claim_next()
    store.finish_command(failed.id, "failed", {"reason": "LAUNCH_FAILED"})
    resumed = store.insert_command("resume", None, "alice")
    store.claim_next()
    store.finish_command(resumed.id, "done", {"queue_chain": "resumed"})
    store.put_heartbeat(None, {"queue_state": "RUNNING"})
    body = _status_body(store)

    assert body["queue_status"]["work"] == "busy"


def test_queue_status_done_resume_clears_an_older_boundary_pause() -> None:
    """Review T011: a done ``resume`` after a done ``pause_at_boundary`` is the
    newest terminal queue row and clears the pause record: an IDLE heartbeat
    reads ``idle`` without the boundary pause flag, and the panel service
    stays alive."""
    store = _empty_board_state()
    pause = store.insert_command("pause_at_boundary", None, "alice")
    store.claim_next()
    store.finish_command(pause.id, "done", {"queue_chain": "stopped"})
    resumed = store.insert_command("resume", None, "alice")
    store.claim_next()
    store.finish_command(resumed.id, "done", {"queue_chain": "resumed"})
    store.put_heartbeat(None, {"queue_state": "IDLE"})
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["work"] == "idle"
    assert queue_status["boundary_pause"] is False
    assert body["process_panel"]["queue"]["alive"] is True


def test_queue_status_done_resume_clears_an_older_stop_record() -> None:
    """Review T011: a done ``resume`` after a done ``stop_mission`` clears the
    stop record, so a later STOPPED heartbeat without a standing stop record
    reads ``stale`` (STOPPED is explicit only, board-ops.md "Queue state
    model")."""
    store = _empty_board_state()
    stopped = store.insert_command("stop_mission", None, "alice")
    store.claim_next()
    store.finish_command(stopped.id, "done", {"queue_chain": "stopped"})
    resumed = store.insert_command("resume", None, "alice")
    store.claim_next()
    store.finish_command(resumed.id, "done", {"queue_chain": "resumed"})
    store.put_heartbeat(None, {"queue_state": "STOPPED"})
    body = _status_body(store)

    assert body["queue_status"]["work"] == "stale"


def test_queue_panel_alive_is_the_service_liveness_not_the_work() -> None:
    """Pinned (review T011): the panel ``queue.alive`` is the liveness of the
    queue_ctl service, not of the work: True while the service runs (busy,
    idle) and while it is paused (only the work is paused), None while the
    state is unknowable (stale), False when it is known not running (stopped,
    error)."""

    def alive_for(work: str) -> Any:
        status = {"work": work, "mission": {"id": None}, "task": {"id": None}}
        return _queue_panel({}, status)["alive"]

    assert alive_for("busy") is True
    assert alive_for("idle") is True
    assert alive_for("paused") is True
    assert alive_for("stale") is None
    assert alive_for("stopped") is False
    assert alive_for("error") is False


# ---------------------------------------------------------------------------
# Control status shapes: the response shape of every queue state over fake
# heartbeats/board state (contract T005/T011): BUSY with mission/task, IDLE,
# PAUSED, boundary pause, STOPPED, STALE, missing heartbeat, ERROR, the host
# agent alive while the queue is stopped, the queue alive while the host
# agent's additive heartbeat fields are absent, and the missing optional
# task title/role.  The host agent and the queue values are asserted as
# independent answers of the same response.
# ---------------------------------------------------------------------------


def test_status_busy_shape_with_mission_and_task() -> None:
    """The shape over a RUNNING heartbeat publishing a mission and a task:
    every ``queue_status`` key present with its type, the published ids
    flowing into ``mission``/``task``, the host agent alive and the panel
    queue alive — the agent value and the queue value answered
    independently."""
    store = _empty_board_state(
        host_info={"queue_state": "RUNNING", "mission_id": "M1", "task_id": "T1"}
    )
    body = _status_body(store)
    heartbeat = store.get_agent()
    assert heartbeat is not None

    queue_status = body["queue_status"]
    assert set(queue_status) == {
        "service",
        "work",
        "paused",
        "boundary_pause",
        "mission",
        "task",
        "heartbeat_at",
        "age_seconds",
        "reason",
    }
    assert isinstance(queue_status["service"], str)
    assert isinstance(queue_status["work"], str)
    assert isinstance(queue_status["paused"], bool)
    assert isinstance(queue_status["boundary_pause"], bool)
    assert isinstance(queue_status["heartbeat_at"], str)
    assert isinstance(queue_status["age_seconds"], (int, float))
    assert isinstance(queue_status["reason"], str)
    assert queue_status["service"] == "alive"
    assert queue_status["work"] == "busy"
    assert queue_status["paused"] is False
    assert queue_status["boundary_pause"] is False
    assert queue_status["heartbeat_at"] == heartbeat.heartbeat_at
    assert queue_status["mission"] == {"id": "M1", "name": None}
    assert queue_status["task"] == {"id": "T1", "title": None, "role": None}
    # the host agent and the queue values are independent answers
    assert body["agent"]["status"] == "alive"
    assert body["agent"]["actions_enabled"] is True
    assert body["actions_enabled"] is True
    queue = body["process_panel"]["queue"]
    assert queue["alive"] is True
    assert queue["state"] == "BUSY"
    assert queue["mission"] == "M1"
    assert queue["task"] == "T1"


def test_status_idle_shape_without_mission_and_task() -> None:
    """The IDLE shape: the queue service alive, the work idle, no mission and
    no task (the keys carry null values), the host agent alive."""
    store = _empty_board_state(host_info={"queue_state": "IDLE"})
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["service"] == "alive"
    assert queue_status["work"] == "idle"
    assert queue_status["paused"] is False
    assert queue_status["boundary_pause"] is False
    assert queue_status["mission"] == {"id": None, "name": None}
    assert queue_status["task"] == {"id": None, "title": None, "role": None}
    assert body["agent"]["status"] == "alive"
    assert body["agent"]["actions_enabled"] is True
    queue = body["process_panel"]["queue"]
    assert queue["alive"] is True
    assert queue["state"] == "IDLE"


def test_status_paused_shape_flags_both_pause_flags() -> None:
    """The PAUSED shape: the published paused state flags ``paused`` and
    ``boundary_pause`` together; the queue service stays alive (only the work
    is paused) and the host agent is unaffected."""
    store = _empty_board_state(host_info={"queue_state": "PAUSED"})
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["service"] == "alive"
    assert queue_status["work"] == "paused"
    assert queue_status["paused"] is True
    assert queue_status["boundary_pause"] is True
    assert body["agent"]["status"] == "alive"
    assert body["agent"]["actions_enabled"] is True
    queue = body["process_panel"]["queue"]
    assert queue["alive"] is True
    assert queue["state"] == "PAUSED"


def test_status_boundary_pause_shape_while_the_queue_is_busy() -> None:
    """The boundary-pause shape: a ``pause_at_boundary`` row while the queue
    still publishes RUNNING keeps the work busy and flags the pause (the pause
    itself completes with the published PAUSED state)."""
    store = _empty_board_state(host_info={"queue_state": "RUNNING"})
    store.insert_command("pause_at_boundary", None, "alice")
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["service"] == "alive"
    assert queue_status["work"] == "busy"
    assert queue_status["boundary_pause"] is True
    assert queue_status["paused"] is False
    assert body["agent"]["status"] == "alive"
    queue = body["process_panel"]["queue"]
    assert queue["alive"] is True
    assert queue["state"] == "BUSY"


def test_status_stopped_shape_with_the_stop_record() -> None:
    """The STOPPED shape: a STOPPED heartbeat plus a done ``stop_mission`` row
    answers work 'stopped' with the stop record in the reason; the panel queue
    is known not running (``alive`` False) while the host agent stays alive."""
    store = _empty_board_state(host_info={"queue_state": "STOPPED"})
    command = store.insert_command("stop_mission", None, "alice")
    store.claim_next()
    store.finish_command(command.id, "done", {"queue_chain": "stopped"})
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["service"] == "alive"
    assert queue_status["work"] == "stopped"
    assert "stop record" in queue_status["reason"]
    assert queue_status["paused"] is False
    assert queue_status["boundary_pause"] is False
    assert queue_status["mission"] == {"id": None, "name": None}
    assert queue_status["task"] == {"id": None, "title": None, "role": None}
    queue = body["process_panel"]["queue"]
    assert queue["alive"] is False
    assert queue["state"] == "STOPPED"
    assert body["agent"]["status"] == "alive"
    assert body["agent"]["actions_enabled"] is True


def test_status_stale_shape_keeps_the_last_published_ids() -> None:
    """The STALE shape: a heartbeat 40 s old (over the 30 s threshold) answers
    service 'stale' and work 'stale' — never 'stopped' — while the last
    published mission and task ids still flow through (board-ops.md "Mission
    and Task output per queue state", stale row); the host agent is stale and
    every action is disabled."""
    store = _empty_board_state(
        heartbeat_age_s=40.0,
        host_info={"queue_state": "RUNNING", "mission_id": "M1", "task_id": "T1"},
    )
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["service"] == "stale"
    assert queue_status["work"] == "stale"
    assert queue_status["work"] != "stopped"
    assert "threshold" in queue_status["reason"]
    assert queue_status["age_seconds"] is not None
    assert queue_status["age_seconds"] >= 40.0
    assert queue_status["mission"] == {"id": "M1", "name": None}
    assert queue_status["task"] == {"id": "T1", "title": None, "role": None}
    assert body["agent"]["status"] == "stale"
    assert body["agent"]["actions_enabled"] is False
    assert body["actions_enabled"] is False
    queue = body["process_panel"]["queue"]
    assert queue["alive"] is None
    assert queue["state"] == "STALE"


def test_status_missing_heartbeat_answers_unknown_stale_not_stopped() -> None:
    """No board.agent row at all: the agent section answers stale with a null
    ``heartbeat_at`` and the queue the derivation's unknown answer (service
    'unknown', work 'stale' — never 'stopped'); HTTP 200 with every key."""
    store = InMemoryOpsStore()
    store._snapshots = [{"at": NOW, "data_json": {}}]
    response = TestClient(_app_with(store)).get("/api/board/ops/status")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["agent"] == {
        "status": "stale",
        "heartbeat_at": None,
        "actions_enabled": False,
    }
    assert body["actions_enabled"] is False
    queue_status = body["queue_status"]
    assert queue_status["service"] == "unknown"
    assert queue_status["work"] == "stale"
    assert queue_status["work"] != "stopped"
    assert queue_status["heartbeat_at"] is None
    assert queue_status["age_seconds"] is None
    assert queue_status["reason"] == "no agent heartbeat row"
    assert queue_status["mission"] == {"id": None, "name": None}
    assert queue_status["task"] == {"id": None, "title": None, "role": None}
    queue = body["process_panel"]["queue"]
    assert queue["alive"] is None
    assert queue["state"] == "STALE"


def test_status_error_shape_from_a_published_error_state() -> None:
    """The ERROR shape: a heartbeat publishing queue_state ERROR answers work
    'error' with the agent's failure reason; the panel queue is known not
    running while the host agent stays alive."""
    store = _empty_board_state(host_info={"queue_state": "ERROR"})
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["service"] == "alive"
    assert queue_status["work"] == "error"
    assert queue_status["reason"] == "the queue agent reported a failure"
    assert queue_status["paused"] is False
    assert queue_status["boundary_pause"] is False
    queue = body["process_panel"]["queue"]
    assert queue["alive"] is False
    assert queue["state"] == "ERROR"
    assert body["agent"]["status"] == "alive"
    assert body["agent"]["actions_enabled"] is True


def test_status_host_agent_alive_while_the_queue_is_stopped() -> None:
    """The two statuses are independent: the host agent section answers the
    heartbeat row (alive, actions enabled) and the queue section the published
    state (stopped) — a stopped queue does not make the agent stale."""
    store = _empty_board_state(host_info={"queue_state": "STOPPED"})
    command = store.insert_command("stop_mission", None, "alice")
    store.claim_next()
    store.finish_command(command.id, "done", {"queue_chain": "stopped"})
    body = _status_body(store)

    assert body["agent"]["status"] == "alive"
    assert body["agent"]["actions_enabled"] is True
    assert body["actions_enabled"] is True
    assert body["queue_status"]["service"] == "alive"
    assert body["queue_status"]["work"] == "stopped"
    assert body["process_panel"]["queue"]["alive"] is False


def test_status_queue_alive_while_the_old_host_agent_fields_are_absent() -> None:
    """The queue service stays alive while the host agent's additive heartbeat
    fields are absent: the retired host agent published only ``{"pid": ...}``
    (board-ops.md "Additive heartbeat fields"); a row carrying that old
    payload answers service 'alive' (the row is fresh) with the work 'stale',
    never 'stopped' — the service liveness and the published queue state are
    independent values."""
    store = _empty_board_state(host_info={"pid": 4242})
    body = _status_body(store)

    queue_status = body["queue_status"]
    assert queue_status["service"] == "alive"
    assert queue_status["work"] == "stale"
    assert queue_status["work"] != "stopped"
    assert queue_status["mission"] == {"id": None, "name": None}
    assert queue_status["task"] == {"id": None, "title": None, "role": None}
    assert body["agent"]["status"] == "alive"
    queue = body["process_panel"]["queue"]
    assert queue["alive"] is None
    assert queue["state"] == "STALE"


def test_status_missing_task_title_and_role_answer_null_not_an_error() -> None:
    """The optional mission/task details: the route publishes the ids from the
    heartbeat and resolves no name, title or role, so the response carries the
    keys with null values — HTTP 200, never an error."""
    with_ids = _empty_board_state(
        host_info={"queue_state": "RUNNING", "mission_id": "M1", "task_id": "T1"}
    )
    response = TestClient(_app_with(with_ids)).get("/api/board/ops/status")
    assert response.status_code == 200, response.text
    queue_status = response.json()["queue_status"]
    assert set(queue_status["task"]) == {"id", "title", "role"}
    assert queue_status["task"]["id"] == "T1"
    assert queue_status["task"]["title"] is None
    assert queue_status["task"]["role"] is None
    assert set(queue_status["mission"]) == {"id", "name"}
    assert queue_status["mission"]["name"] is None

    without_ids = _empty_board_state(host_info={"queue_state": "RUNNING"})
    response = TestClient(_app_with(without_ids)).get("/api/board/ops/status")
    assert response.status_code == 200, response.text
    queue_status = response.json()["queue_status"]
    assert queue_status["mission"] == {"id": None, "name": None}
    assert queue_status["task"] == {"id": None, "title": None, "role": None}


def test_status_takes_mission_and_task_from_the_live_state_for_a_silent_agent() -> None:
    """The host agent publishes no queue fields: the Control tab still names what runs."""
    board = InMemoryBoardStore()
    mission = Mission(mission_id="m1", state_namespace="ns1", name="Mission one")
    done = Mission(mission_id="m0", state_namespace="ns0")
    stamp = datetime.now(UTC).isoformat()
    plan = {"tasks": [{"id": "T001"}, {"id": "T002", "title": "Second"}]}
    rows = {
        "ns1": LiveState(state_key="ns1", status="active", plan=plan, task_index=1,
                         updated_at=stamp, worker_run_id="run_1"),
        "ns0": LiveState(state_key="ns0", status="completed", updated_at=stamp),
    }
    board.list_missions = lambda: [done, mission]  # type: ignore[method-assign]
    board.list_live_states = lambda: list(rows.values())  # type: ignore[method-assign]
    app = _app_with(_empty_board_state())
    app.state.board_store = board

    body = TestClient(app).get("/api/board/ops/status").json()

    assert body["queue_status"]["work"] == "stale"
    assert body["queue_status"]["mission"] == {"id": "m1", "name": "Mission one"}
    assert body["process_panel"]["queue"]["mission"] == "m1"
    assert body["process_panel"]["queue"]["task"] == "T002"


def test_status_names_the_task_of_a_publishing_agent_from_the_stored_plan() -> None:
    """The queue publishes ids only: the Control tab still shows the task's name."""
    board = InMemoryBoardStore()
    mission = Mission(mission_id="M1", state_namespace="ns1")
    plan = {"tasks": [{"id": "T1", "title": "First"}, {"id": "T2", "title": "Second"}]}
    live = LiveState(state_key="ns1", status="active", plan=plan, task_index=0)
    board.get_mission = lambda mission_id: mission  # type: ignore[method-assign]
    board.get_live_state = lambda state_key: live  # type: ignore[method-assign]
    app = _app_with(
        _empty_board_state(
            host_info={"queue_state": "RUNNING", "mission_id": "M1", "task_id": "T2"}
        )
    )
    app.state.board_store = board

    body = TestClient(app).get("/api/board/ops/status").json()

    assert body["queue_status"]["task"] == {"id": "T2", "title": "Second", "role": None}
    assert body["process_panel"]["queue"]["task"] == "T2"
