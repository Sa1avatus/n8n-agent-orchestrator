from __future__ import annotations

import base64
import importlib
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.fixture()
def setup_env(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(SCRIPTS))
    sys.modules.pop("setup_env", None)
    return importlib.import_module("setup_env")


def test_new_env_gets_every_generated_key(setup_env: ModuleType, tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    example.write_bytes(b"N8N_PG_PASSWORD=\r\nANTHROPIC_API_KEY=\r\nQA_PG_PASSWORD=\r\n")
    env = tmp_path / ".env"

    generated = setup_env.setup(env, example)

    values = setup_env.read_env(env)
    assert set(generated) == {*setup_env.GENERATORS, *setup_env.NEW_INSTALL_GENERATORS}
    assert all(values[name] for name in generated)
    assert values["ANTHROPIC_API_KEY"] == ""
    assert len(base64.urlsafe_b64decode(values["CLAUDE_RUNNER_SECRETS_KEY"])) == 32
    assert env.read_bytes().count(b"\r\n") == env.read_bytes().count(b"\n")


def test_existing_values_stay_and_a_second_run_changes_nothing(
    setup_env: ModuleType, tmp_path: Path
) -> None:
    env = tmp_path / ".env"
    env.write_text("N8N_PG_PASSWORD=kept\nQA_PG_PASSWORD=\n", encoding="utf-8")

    generated = setup_env.setup(env, tmp_path / "unused")
    first = env.read_bytes()

    assert "N8N_PG_PASSWORD" not in generated
    assert "LITELLM_MASTER_KEY" not in generated
    assert setup_env.read_env(env)["N8N_PG_PASSWORD"] == "kept"
    assert setup_env.setup(env, tmp_path / "unused") == []
    assert env.read_bytes() == first
