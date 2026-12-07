"""The n8n data table reads and writes a mission launch needs, over the board's Postgres DSN.

The tables are found by name (n8n_tables), so no install-specific table id is kept here.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from ..n8n_tables import find_tables

DSN_ENV = "DASHBOARD_BOARD_PG_DSN"
CONFIG_PROFILE = "claude-code"
CONNECT_TIMEOUT_SECONDS = 10
ROLES = ("missions", "task_state", "task_attempts", "hermes_config", "live_state")

Connect = Callable[[], Any]


class MissionStoreError(RuntimeError):
    """A table was not found or a statement failed; the message never holds the DSN."""


def connect_from_env(environ: Mapping[str, str]) -> Connect:
    dsn = environ.get(DSN_ENV, "").strip()
    if not dsn:
        raise MissionStoreError(f"{DSN_ENV} is not set")

    def connect() -> Any:
        return psycopg.connect(
            dsn, autocommit=True, row_factory=dict_row, connect_timeout=CONNECT_TIMEOUT_SECONDS
        )

    return connect


def _json_object(text: object) -> dict[str, Any]:
    try:
        value = json.loads(str(text or "{}"))
    except ValueError as exc:
        raise MissionStoreError(f"a config column is not JSON: {exc}") from exc
    return value if isinstance(value, dict) else {}


class MissionStore:
    """One short connection per call: the queue waits for hours between two calls."""

    def __init__(self, connect: Connect) -> None:
        self._connect = connect
        self._tables: dict[str, str] = {}

    def _run(self, statement: str, role: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
        try:
            with self._connect() as conn:
                if not self._tables:
                    self._tables = find_tables(conn)
                if role not in self._tables:
                    raise MissionStoreError(f"n8n data table {role!r} was not found")
                query = sql.SQL(statement).format(table=sql.Identifier(self._tables[role]))
                cursor = conn.execute(query, params)
                return list(cursor.fetchall()) if cursor.description else []
        except psycopg.Error as exc:
            raise MissionStoreError(f"{role}: {type(exc).__name__}: {exc}") from exc

    def state_key(self, mission_id: str) -> str:
        """The live-state key: the mission's state_namespace, which may differ from its id."""
        rows = self._run(
            "SELECT state_namespace FROM {table} WHERE mission_id = %s", "missions", (mission_id,)
        )
        return str((rows[0]["state_namespace"] if rows else "") or mission_id)

    def status(self, mission_id: str) -> str:
        rows = self._run(
            "SELECT status FROM {table} WHERE state_key = %s",
            "task_state",
            (self.state_key(mission_id),),
        )
        return str((rows[0]["status"] if rows else "") or "")

    def event_count(self, mission_id: str) -> int:
        """Events logged so far: it grows while the mission works."""
        rows = self._run(
            "SELECT count(*) AS n FROM {table} WHERE state_key = %s",
            "task_attempts",
            (self.state_key(mission_id),),
        )
        return int(rows[0]["n"])

    def prepare(self, mission_id: str, attempts: int | None) -> None:
        """Enable the mission, set its attempts, make sure its live-state row exists."""
        key = self.state_key(mission_id)
        self._run(
            "UPDATE {table} SET enabled = true WHERE mission_id = %s", "missions", (mission_id,)
        )
        if attempts is not None:
            self._run(
                "UPDATE {table} SET max_attempts_per_task = %s WHERE profile_id = %s",
                "hermes_config",
                (attempts, CONFIG_PROFILE),
            )
        self._run(
            "INSERT INTO {table} (state_key) SELECT %s::text WHERE NOT EXISTS "
            "(SELECT 1 FROM {table} WHERE state_key = %s)",
            "live_state",
            (key, key),
        )

    def _config(self) -> dict[str, Any]:
        rows = self._run(
            "SELECT * FROM {table} WHERE profile_id = %s ORDER BY id LIMIT 1",
            "hermes_config",
            (CONFIG_PROFILE,),
        )
        if not rows:
            raise MissionStoreError(f"hermes_config has no {CONFIG_PROFILE!r} row")
        return rows[0]

    def qa_options(self) -> tuple[str, bool]:
        """(QA mode, QA agent on) of the global roles_json."""
        role = _json_object(self._config().get("roles_json")).get("qa")
        options = role.get("options", {}) if isinstance(role, dict) else {}
        return str(options.get("mode", "off")), options.get("qa_agent") is True

    def run_manager_id(self) -> str:
        config = self._config()
        engine = _json_object(config.get("engine_json"))
        value = engine.get("run_manager_workflow_id") or config.get("run_manager_workflow_id")
        return str(value or "").strip()

    def chat_id(self) -> str:
        config = self._config()
        engine = _json_object(config.get("engine_json"))
        value = engine.get("telegram_chat_id") or config.get("telegram_chat_id")
        return str(value or "").strip()
