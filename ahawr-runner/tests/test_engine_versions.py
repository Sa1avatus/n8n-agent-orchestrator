from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.fixture()
def versions(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    sys.modules.pop("engine_versions", None)
    module = importlib.import_module("engine_versions")
    monkeypatch.setattr(
        module,
        "SOURCES",
        {"CODEX_CLI_VERSION": lambda: "0.174.0", "HERMES_REF": lambda: "v0.23.6"},
    )
    return module


def test_old_versions_move_to_the_latest_and_keys_stay(
    versions: ModuleType, tmp_path: Path
) -> None:
    env = tmp_path / ".env"
    env.write_bytes(b"CODEX_CLI_VERSION=0.159.0\r\nN8N_PG_PASSWORD=kept\r\n")

    report = versions.update(env)

    text = env.read_bytes().decode()
    assert "CODEX_CLI_VERSION=0.174.0\r\n" in text
    assert "HERMES_REF=v0.23.6\r\n" in text
    assert "N8N_PG_PASSWORD=kept" in text
    assert report == ["CODEX_CLI_VERSION: 0.159.0 -> 0.174.0", "HERMES_REF: default -> v0.23.6"]
    assert versions.update(env) == []


def test_an_unreachable_source_keeps_the_value(versions: ModuleType, tmp_path: Path) -> None:
    def offline() -> str:
        raise OSError("offline")

    versions.SOURCES["CODEX_CLI_VERSION"] = offline
    env = tmp_path / ".env"
    env.write_text("CODEX_CLI_VERSION=0.159.0\n", encoding="utf-8")

    report = versions.update(env)

    assert "CODEX_CLI_VERSION=0.159.0" in env.read_text(encoding="utf-8")
    assert report[0].startswith("CODEX_CLI_VERSION: not checked (offline)")
