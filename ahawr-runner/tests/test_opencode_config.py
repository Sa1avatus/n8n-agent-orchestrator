from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from ahawr_runner.opencode_config import (
    CONFIG_FILE_MODE,
    CONFIG_FILE_NAME,
    build_opencode_config,
    cleanup_opencode_config,
)

ARGS = ("openai", "http://gateway:4000/v1", "openai/gpt-test", "OPENAI_API_KEY")


def test_two_run_ids_build_two_isolated_dirs(tmp_path: Path) -> None:
    first = build_opencode_config("run-1", *ARGS, root=str(tmp_path))
    second = build_opencode_config("run-2", *ARGS, root=str(tmp_path))
    assert first != second
    assert (first / CONFIG_FILE_NAME).is_file()
    assert (second / CONFIG_FILE_NAME).is_file()


def test_the_config_file_mode_is_0600(tmp_path: Path) -> None:
    directory = build_opencode_config("run-mode", *ARGS, root=str(tmp_path))
    mode = stat.S_IMODE(os.stat(directory / CONFIG_FILE_NAME).st_mode)
    assert mode == CONFIG_FILE_MODE == 0o600


def test_cleanup_is_idempotent(tmp_path: Path) -> None:
    directory = build_opencode_config("run-clean", *ARGS, root=str(tmp_path))
    cleanup_opencode_config(directory)
    cleanup_opencode_config(directory)
    assert not directory.exists()


def test_the_key_is_referenced_not_inlined(tmp_path: Path) -> None:
    directory = build_opencode_config("run-key", *ARGS, root=str(tmp_path))
    config = json.loads((directory / CONFIG_FILE_NAME).read_text(encoding="utf-8"))
    assert config["model"] == "openai/gpt-test"
    assert config["provider"]["openai"]["options"]["baseURL"] == "http://gateway:4000/v1"
    assert config["provider"]["openai"]["env"] == ["OPENAI_API_KEY"]
    assert config["provider"]["openai"]["options"]["apiKey"] == "{env:OPENAI_API_KEY}"
    assert config["provider"]["openai"]["npm"] == "@ai-sdk/openai-compatible"
    assert config["provider"]["openai"]["models"] == {"gpt-test": {"name": "gpt-test"}}
    assert "sk-" not in (directory / CONFIG_FILE_NAME).read_text(encoding="utf-8")


def test_a_base_url_without_the_api_version_gets_one(tmp_path: Path) -> None:
    args = ("strata", "http://host:8080", "strata/m", "OPENAI_API_KEY")
    directory = build_opencode_config("run-v", *args, root=str(tmp_path))
    config = json.loads((directory / CONFIG_FILE_NAME).read_text(encoding="utf-8"))
    assert config["provider"]["strata"]["options"]["baseURL"] == "http://host:8080/v1"


def test_an_inlined_secret_is_rejected_as_an_env_name() -> None:
    with pytest.raises(ValueError):
        build_opencode_config("run-x", "openai", "http://gw:4000", "openai/gpt", "sk-secret")


def test_an_unsafe_run_id_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        build_opencode_config("../escape", *ARGS, root=str(tmp_path))
