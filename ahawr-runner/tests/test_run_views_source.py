from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from ahawr_runner.run_views import source_of


def _manager(engine: str | None) -> Any:
    profile = None if engine is None else SimpleNamespace(engine=engine)
    return SimpleNamespace(provider_profile=lambda name: profile)


@pytest.mark.parametrize(
    ("engine", "expected"),
    [("cli", "opencode"), ("codex", "codex"), ("hermes", "hermes"), ("claude", "claude-code"),
     (None, "claude-code")],
)
def test_source_of_names_the_engine_of_the_provider(engine: str | None, expected: str) -> None:
    assert source_of("any", _manager(engine)) == expected
