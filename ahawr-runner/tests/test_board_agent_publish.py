from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner.board_agent import commands, publish
from ahawr_runner.board_agent.commands import SNAPSHOT_SECTIONS, BoardClient


class FakeDb:
    def __init__(self) -> None:
        self.x_calls: list[str] = []

    def x(self, sql: str, params: Sequence[object] | None = None) -> int:
        self.x_calls.append(sql)
        return 1

    def q(self, sql: str, params: Sequence[object] | None = None) -> list[Any]:
        return []


def test_heartbeat_file_has_watcher_format(tmp_path: Path) -> None:
    target = tmp_path / "board_agent.json"
    assert publish.write_heartbeat_file("idle", target) is True
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert set(payload) == {"name", "time", "last_action"}
    assert payload["last_action"] == "idle"
    datetime.strptime(payload["time"], publish.HEARTBEAT_TIME_FORMAT)
    assert [p.name for p in tmp_path.iterdir()] == ["board_agent.json"]


def test_heartbeat_path_is_none_without_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(publish.HEARTBEAT_DIR_ENV, raising=False)
    assert publish.heartbeat_path() is None
    assert publish.write_heartbeat_file("idle") is False


def test_snapshot_marks_unavailable_and_computes_queue(tmp_path: Path) -> None:
    missing = publish.build_snapshot(tmp_path / "none.log")
    assert set(missing) == SNAPSHOT_SECTIONS
    for section in missing.values():
        assert section["available"] is False
        assert section["reason"]
    log = tmp_path / "real_queue.log"
    log.write_text("line\n", encoding="utf-8")
    assert publish.build_snapshot(log)["queue"]["available"] is True


def test_publish_heartbeat_makes_one_board_agent_write(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(publish.HEARTBEAT_DIR_ENV, str(tmp_path))
    db = FakeDb()
    client = BoardClient(db, log_path=tmp_path / "q.log")
    assert publish.publish_heartbeat(client, "tick") is True
    assert len(db.x_calls) == 1 and "board.agent" in db.x_calls[0]
    assert (tmp_path / "board_agent.json").exists()


def test_queue_log_source_prefers_the_env_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    log = tmp_path / "queue.log"
    log.write_text("started t1 (run 1)\n", encoding="utf-8")
    monkeypatch.setenv(commands.QUEUE_LOG_PATH_ENV, str(log))
    assert commands.resolve_queue_log_path() == log


def test_queue_log_source_falls_back_to_a_mount_that_has_the_log(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(commands.QUEUE_LOG_PATH_ENV, raising=False)
    mount = tmp_path / "ops"
    mount.mkdir()
    log = mount / commands.QUEUE_LOG_NAME
    log.write_text("ended t1: ok\n", encoding="utf-8")
    monkeypatch.setattr(commands, "CONTAINER_OPS_DIR", mount)
    monkeypatch.setattr(commands, "OPS_DIR", tmp_path / "absent-checkout")
    assert commands.resolve_queue_log_path() == log


def test_queue_log_source_is_none_when_no_log_is_present(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(commands.QUEUE_LOG_PATH_ENV, raising=False)
    monkeypatch.setattr(commands, "CONTAINER_OPS_DIR", tmp_path / "absent-mount")
    monkeypatch.setattr(commands, "OPS_DIR", tmp_path / "absent-checkout")
    assert commands.resolve_queue_log_path() is None
    monkeypatch.setattr(publish, "REAL_QUEUE_LOG", None)
    section = publish.queue_section()
    assert section["available"] is False
    assert "no queue log source" in section["reason"]


def test_queue_log_publishing_stops_after_bounded_unreadable_polls(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    db = FakeDb()
    client = BoardClient(db, log_path=tmp_path / "gone.log")
    for _ in range(commands.QUEUE_LOG_GIVEUP_AFTER_POLLS):
        client.publish_queue_log()
    errors_before = sum(1 for record in caplog.records if "not read" in record.message)
    for _ in range(10):
        assert client.publish_queue_log() is False
    errors_after = sum(1 for record in caplog.records if "not read" in record.message)
    # each unreadable poll logs an error until the give-up poll, which logs the stop warning
    assert errors_before == errors_after == commands.QUEUE_LOG_GIVEUP_AFTER_POLLS - 1
    assert sum(1 for record in caplog.records if "reading stops" in record.message) == 1
    assert db.x_calls == []
