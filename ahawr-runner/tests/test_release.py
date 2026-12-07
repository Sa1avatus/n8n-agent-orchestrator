from __future__ import annotations

import json
from pathlib import Path

import pytest

from ahawr_runner import release
from ahawr_runner.board_agent import ops_tools


def _package(root: Path) -> Path:
    package = root / "src" / "ahawr_runner"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("VALUE = 1\n")
    (package / "settings.json").write_text('{"a": 1}')
    return package


def test_promote_copies_the_package_and_writes_the_marker(tmp_path: Path) -> None:
    package = _package(tmp_path)
    release_dir = tmp_path / "release"

    marker = release.promote(package, release_dir)

    assert (release_dir / "ahawr_runner" / "__init__.py").read_text() == "VALUE = 1\n"
    assert marker["files_changed"] == 2
    assert json.loads((release_dir / "RELEASE.json").read_text())["files_changed"] == 2


def test_promote_twice_changes_nothing_the_second_time(tmp_path: Path) -> None:
    package = _package(tmp_path)
    release_dir = tmp_path / "release"
    release.promote(package, release_dir)

    assert release.promote(package, release_dir)["files_changed"] == 0


def test_promote_removes_a_file_the_source_dropped_and_keeps_pycache_out(tmp_path: Path) -> None:
    package = _package(tmp_path)
    (package / "gone.py").write_text("X = 1\n")
    (package / "__pycache__").mkdir()
    (package / "__pycache__" / "a.pyc").write_bytes(b"x")
    release_dir = tmp_path / "release"
    release.promote(package, release_dir)
    assert not (release_dir / "ahawr_runner" / "__pycache__").exists()
    (package / "gone.py").unlink()

    marker = release.promote(package, release_dir)

    assert marker["files_removed"] == 1
    assert not (release_dir / "ahawr_runner" / "gone.py").exists()


def test_a_syntax_error_stops_the_promotion_and_copies_nothing(tmp_path: Path) -> None:
    package = _package(tmp_path)
    release_dir = tmp_path / "release"
    release.promote(package, release_dir)
    (package / "__init__.py").write_text("def broken(:\n")

    with pytest.raises(release.GateError, match="__init__.py"):
        release.promote(package, release_dir)

    assert (release_dir / "ahawr_runner" / "__init__.py").read_text() == "VALUE = 1\n"


def test_invalid_json_stops_the_promotion(tmp_path: Path) -> None:
    package = _package(tmp_path)
    (package / "settings.json").write_text("{not json")

    with pytest.raises(release.GateError, match="settings.json"):
        release.promote(package, tmp_path / "release")


def test_a_folder_that_is_not_the_package_is_refused(tmp_path: Path) -> None:
    with pytest.raises(release.GateError, match="not the package folder"):
        release.promote(tmp_path, tmp_path / "release")


def test_deploy_promotes_then_requests_one_recreate_per_service(tmp_path: Path) -> None:
    package = _package(tmp_path)
    asked: list[str] = []

    def request(service: str) -> dict[str, str]:
        asked.append(service)
        return {"status": "requested via host-actions"}

    result = ops_tools.deploy(package, tmp_path / "release", request)

    assert asked == list(ops_tools.DEPLOY_SERVICES)
    assert result["release"]["files_changed"] == 2


def test_deploy_with_a_broken_source_requests_no_recreate(tmp_path: Path) -> None:
    package = _package(tmp_path)
    (package / "__init__.py").write_text("def broken(:\n")

    with pytest.raises(ops_tools.ToolError, match="gate failed"):
        ops_tools.deploy(package, tmp_path / "release", lambda service: pytest.fail(service))
