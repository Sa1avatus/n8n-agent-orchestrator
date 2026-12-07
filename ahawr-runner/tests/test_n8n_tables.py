from __future__ import annotations

from typing import Any

import psycopg
import pytest

from ahawr_runner import board_pg
from ahawr_runner.n8n_tables import find_tables


class Conn:
    def __init__(self, rows: list[dict[str, Any]] | Exception) -> None:
        self.rows = rows

    def execute(self, sql: str, params: Any) -> Conn:
        assert "public.data_table" in sql
        if isinstance(self.rows, Exception):
            raise self.rows
        return self

    def fetchall(self) -> Any:
        return self.rows


def test_the_tables_are_found_by_either_spelling_of_their_name() -> None:
    conn = Conn([{"id": "abc", "name": "missions"}, {"id": "def", "name": "hermes config"}])
    assert find_tables(conn) == {
        "missions": "data_table_user_abc",
        "hermes_config": "data_table_user_def",
    }


def test_a_doubled_name_and_an_unreadable_list_keep_the_defaults() -> None:
    doubled = [{"id": "a", "name": "missions"}, {"id": "b", "name": "missions"}]
    assert find_tables(Conn(doubled)) == {}
    assert find_tables(Conn(psycopg.errors.UndefinedTable("data_table"))) == {}


def test_the_board_store_reads_the_tables_it_found(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "_MISSIONS_TABLE", "_LIVE_STATE_TABLE", "_EVENT_LOG_TABLE", "_HERMES_TABLE",
        "_MISSION_SELECT",
    ):
        monkeypatch.setattr(board_pg, name, getattr(board_pg, name))
    hermes_before = board_pg._HERMES_TABLE

    board_pg._use_tables({"missions": "data_table_user_abc"})

    assert board_pg._MISSIONS_TABLE == '"data_table_user_abc"'
    assert 'to_jsonb("data_table_user_abc")' in board_pg._MISSION_SELECT
    assert hermes_before == board_pg._HERMES_TABLE
