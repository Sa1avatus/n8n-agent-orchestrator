"""A QA scenario that switches a feature flag must name a flag the board knows.

The final QA of ahawr-settings-screen-v1-p2 failed five scenarios at step 0: they set
``settings_store`` through ``PUT /api/board/features`` while the flag was missing from
features_defaults.json, so the route answered 400 ``unknown feature``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from ahawr_runner import features_config

SCENARIOS = Path(__file__).parent.parent / "qa" / "scenarios"
FEATURES_PATH = "/api/board/features"


def _flag_names(scenario: Path) -> list[str]:
    document: Any = yaml.safe_load(scenario.read_text(encoding="utf-8"))
    names: list[str] = []
    for step in (document or {}).get("steps") or []:
        put = step.get("api_put") if isinstance(step, dict) else None
        if not isinstance(put, dict) or put.get("path") != FEATURES_PATH:
            continue
        raw = (put.get("body") or {}).get("features_json")
        if isinstance(raw, str):
            names.extend(json.loads(raw))
    return names


def test_scenarios_exist_to_check() -> None:
    assert any(_flag_names(path) for path in SCENARIOS.glob("*.yaml"))


@pytest.mark.parametrize(
    "scenario", sorted(SCENARIOS.glob("*.yaml")), ids=lambda path: path.name
)
def test_scenario_flags_are_registered_in_features_defaults(scenario: Path) -> None:
    known = set(features_config.FEATURE_DEFAULTS)
    unknown = sorted(set(_flag_names(scenario)) - known)
    assert not unknown, (
        f"{scenario.name} sets {unknown} but features_defaults.json does not list "
        "them: add the flag there (OFF) in the change that introduces it"
    )
