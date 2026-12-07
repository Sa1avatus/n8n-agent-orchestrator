from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from ahawr_runner.board_agent import commands, ops_tools

OLD_DAYS = 90
NEW_DAYS = 1


def _file(path: Path, age_days: float, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    stamp = time.time() - age_days * 86400
    os.utime(path, (stamp, stamp))
    return path


@pytest.fixture
def ops_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "data-tables" / "ops"
    directory.mkdir(parents=True)
    return directory


def test_reset_qa_lock_removes_a_lock_when_no_qa_runs(ops_dir: Path) -> None:
    _file(ops_dir / "heartbeat" / "qa_worker.lock", 11)

    result = ops_tools.reset_qa_lock(ops_dir, lambda: False)

    assert result["removed"] is True
    assert result["age_seconds"] >= 11 * 86400 - 5
    assert not (ops_dir / "heartbeat" / "qa_worker.lock").exists()


def test_reset_qa_lock_keeps_the_lock_of_a_running_request(ops_dir: Path) -> None:
    lock = _file(ops_dir / "heartbeat" / "qa_worker.lock", 0)

    with pytest.raises(ops_tools.ToolError, match="running"):
        ops_tools.reset_qa_lock(ops_dir, lambda: True)

    assert lock.exists()


def test_reset_qa_lock_without_a_lock_changes_nothing(ops_dir: Path) -> None:
    assert ops_tools.reset_qa_lock(ops_dir, lambda: pytest.fail("not asked"))["removed"] is False


def test_one_shot_group_takes_only_unreferenced_underscore_scripts(ops_dir: Path) -> None:
    _file(ops_dir / "_apply_old.sh", OLD_DAYS)
    _file(ops_dir / "_used_by_launch.py", OLD_DAYS)
    _file(ops_dir / "launch_mission.sh", OLD_DAYS, "python _used_by_launch.py")
    _file(ops_dir / "_apply_new.sh", NEW_DAYS)
    _file(ops_dir / "plain_script.sh", OLD_DAYS)

    names = [path.name for path in ops_tools.candidates(ops_dir, "one_shot_scripts", 30)]

    assert names == ["_apply_old.sh"]


def test_logs_and_backups_groups_split_by_name(ops_dir: Path) -> None:
    _file(ops_dir / "run.log", OLD_DAYS)
    _file(ops_dir / "run.out", OLD_DAYS)
    _file(ops_dir / "fresh.log", NEW_DAYS)
    _file(ops_dir / "queue.py.bak-20261001", OLD_DAYS)

    assert [p.name for p in ops_tools.candidates(ops_dir, "old_logs", 30)] == ["run.log", "run.out"]
    assert [p.name for p in ops_tools.candidates(ops_dir, "backups", 30)] == [
        "queue.py.bak-20261001"
    ]


def test_protected_names_are_never_candidates(ops_dir: Path) -> None:
    _file(ops_dir / "n8nq.sh", OLD_DAYS)
    _file(ops_dir / "board_agent.py", OLD_DAYS)

    for group in ops_tools.GROUPS:
        assert ops_tools.candidates(ops_dir, group, 14) == []


def test_move_then_restore_round_trip_keeps_the_files(ops_dir: Path) -> None:
    _file(ops_dir / "_one.sh", OLD_DAYS, "one")
    _file(ops_dir / "_two.py", OLD_DAYS, "two")

    moved = ops_tools.move_to_archive(ops_dir, "one_shot_scripts", 30)

    assert moved["moved"] == 2
    assert not (ops_dir / "_one.sh").exists()
    assert (ops_dir / "_archive" / moved["stamp"] / "_one.sh").read_text() == "one"
    restored = ops_tools.restore_archive(ops_dir)
    assert restored["restored"] == 2 and restored["kept_in_archive"] == []
    assert (ops_dir / "_two.py").read_text() == "two"
    assert not (ops_dir / "_archive" / moved["stamp"]).exists()


def test_restore_never_overwrites_a_file_that_came_back(ops_dir: Path) -> None:
    _file(ops_dir / "_one.sh", OLD_DAYS, "archived")
    ops_tools.move_to_archive(ops_dir, "one_shot_scripts", 30)
    (ops_dir / "_one.sh").write_text("new")

    result = ops_tools.restore_archive(ops_dir)

    assert result["restored"] == 0 and result["kept_in_archive"] == ["_one.sh"]
    assert (ops_dir / "_one.sh").read_text() == "new"


def test_restore_without_a_batch_is_refused(ops_dir: Path) -> None:
    with pytest.raises(ops_tools.ToolError, match="no batch"):
        ops_tools.restore_archive(ops_dir)


def test_scan_reports_counts_and_names_and_changes_nothing(ops_dir: Path) -> None:
    _file(ops_dir / "run.log", OLD_DAYS, "x" * 10)

    report = ops_tools.scan_archive(ops_dir, 30)

    assert report["groups"]["old_logs"]["files"] == 1
    assert report["groups"]["old_logs"]["names"] == ["run.log"]
    assert (ops_dir / "run.log").exists()


def test_unknown_group_is_refused(ops_dir: Path) -> None:
    with pytest.raises(ops_tools.ToolError, match="unknown archive group"):
        ops_tools.candidates(ops_dir, "everything", 30)


def test_the_agent_validates_the_new_actions() -> None:
    args = {"group": "old_logs", "days": 30}
    row = {"action": "ops_archive_move", "confirm_token": "t", "args_json": args}
    plan = commands.validate_command(row)
    assert isinstance(plan, commands.Plan) and plan.args == {"group": "old_logs", "days": "30"}

    rejected = commands.validate_command({**row, "args_json": {"group": "old_logs", "days": 7}})
    assert isinstance(rejected, commands.Rejected)
    no_confirm = commands.validate_command({"action": "reset_qa_lock", "args_json": {}})
    assert isinstance(no_confirm, commands.Rejected) and "confirm" in no_confirm.reason


def test_ops_dir_of_a_module_in_the_release_folder_is_the_container_mount() -> None:
    """The queue container imports the package from /release, too shallow for a checkout: the
    module-level lookup raised IndexError and the container restarted in a loop."""
    shallow = Path("/release/ahawr_runner/board_agent/commands.py")
    assert commands.ops_dir_for(shallow) == commands.CONTAINER_OPS_DIR
    checkout = Path(commands.__file__)
    assert commands.ops_dir_for(checkout).name == "ops"
