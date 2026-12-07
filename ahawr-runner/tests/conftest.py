from __future__ import annotations

import os
import stat
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

# Ensure the source tree is importable even when the venv has a stale copy of
# ahawr_runner (pip-installed non-editable).
_SRC = str(Path(__file__).resolve().parent.parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from ahawr_runner.api import create_app  # noqa: E402
from ahawr_runner.board import BoardStore  # noqa: E402
from ahawr_runner.config import Settings  # noqa: E402

FAKE = Path(__file__).with_name("fake_claude.py")

# These tests read operator scripts from data-tables/ops, a folder that is not in Git (CLAUDE.md,
# "Where things are"); on a fresh clone pytest could not even collect them.
_OPS_DIR = Path(__file__).resolve().parents[2] / "data-tables" / "ops"
_NEEDS_OPS_DIR = (
    "test_architect_dependencies.py",
    "test_features_config_patch.py",
    "test_hermes_role_profile_patch.py",
    "test_host_actions_worker.py",
    "test_overrides_config_patch.py",
    "test_queue_board.py",
    "test_queue_board_contract.py",
    "test_queue_watch_flag.py",
    "test_roles_config_patch.py",
    "test_thinking_config_patch.py",
)
collect_ignore = [] if (_OPS_DIR / "queue_board.py").is_file() else list(_NEEDS_OPS_DIR)


class RolesBoard:
    """A board whose only config is roles_json: the global text and one mission's text."""

    def __init__(self, global_roles: str, mission_roles: dict[str, str] | None = None) -> None:
        self._global_roles = global_roles
        self._mission_roles = mission_roles or {}

    def hermes_config(self) -> dict[str, Any]:
        return {"roles_json": self._global_roles}

    def mission_config(self, mission_id: str) -> dict[str, Any]:
        return (
            {"roles_json": self._mission_roles[mission_id]}
            if mission_id in self._mission_roles
            else {}
        )


@pytest.fixture
def roles_board() -> Callable[..., BoardStore]:
    """Build a board store whose only config is roles_json: the global text and one mission's.

    shortcut: the fake implements only hermes_config and mission_config, the two calls the
    roles helpers read; add methods here when a roles helper reads another store method.
    """

    def build(global_roles: str, mission_roles: dict[str, str] | None = None) -> BoardStore:
        return cast(BoardStore, RolesBoard(global_roles, mission_roles))

    return build


@pytest.fixture
def fake_bin(tmp_path: Path) -> str:
    wrapper = tmp_path / "claude"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
    return str(wrapper)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    (ws / "sub").mkdir(parents=True)
    return ws


@pytest.fixture(autouse=True)
def claude_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "claude-config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "calls.jsonl"))
    # the tests may run inside a runner-started Claude Code whose env already carries a probed
    # window; the child env inherits it and the window assertions would see it
    for name in (
        "CLAUDE_CODE_MAX_CONTEXT_TOKENS",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW",
        "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE",
        "BASH_MAX_OUTPUT_LENGTH",
        "CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS",
    ):
        monkeypatch.delenv(name, raising=False)
    return config


@pytest.fixture
def settings(tmp_path: Path, fake_bin: str, workspace: Path) -> Settings:
    env = {
        "CLAUDE_RUNNER_DATA_DIR": str(tmp_path / "data"),
        "CLAUDE_RUNNER_CLAUDE_BIN": fake_bin,
        "CLAUDE_RUNNER_WORKSPACE": str(workspace),
        "CLAUDE_RUNNER_PATH_MAP": f"D:\\n8n\\workspace={workspace}",
        "CLAUDE_RUNNER_MAX_CONCURRENT": "2",
        "CLAUDE_RUNNER_COMPACT_MIN_TOKENS": "2500",
    }
    s = Settings.from_env(env)
    object.__setattr__(s, "interrupt_grace_seconds", 2.0)
    return s


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as c:
        yield c


def calls(tmp_path: Path) -> list[dict[str, Any]]:
    import json

    path = tmp_path / "calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def wait_for(
    client: TestClient,
    run_id: str,
    done: Callable[[dict[str, Any]], bool] | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    done = done or (lambda r: r.get("status") not in ("queued", "running", "started"))
    deadline = time.monotonic() + timeout
    while True:
        body: dict[str, Any] = client.get(f"/v1/runs/{run_id}").json()
        if done(body) or time.monotonic() > deadline:
            return body
        time.sleep(0.05)


os.environ.setdefault("PYTHONUNBUFFERED", "1")
