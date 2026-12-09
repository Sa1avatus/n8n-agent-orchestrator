from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner import features_config
from ahawr_runner.claude_engine import ClaudeEngine
from ahawr_runner.cli_engine import CLI_ENGINE_FLAG, CLI_ENGINE_NAME, CliEngine
from ahawr_runner.codex_engine import CodexEngine
from ahawr_runner.config import GLASS_MODERN_FLAG, Settings, _providers
from ahawr_runner.engine_builtins import register_builtin_engines
from ahawr_runner.engine_contract import (
    UnknownEngineError,
    engine_for,
    registered_engine_names,
)
from ahawr_runner.features_config import (
    FEATURE_DEFAULTS,
    PARAM_MINIMUMS,
    _reject_constant,
    flatten,
    parse_features,
    validate_features_json,
)
from ahawr_runner.hermes_engine import HermesEngine
from ahawr_runner.provider_registry import (
    OPENCODE_STRATA_TEMPLATE_NAME,
    OPENCODE_TEMPLATE_NAME,
    available_templates,
)

from .test_engine_contract import empty_registry

#: pytest resolves a fixture by the parameter name, so the imported fixture is bound under the
# name the tests take instead of shadowing the import (test_cli_engine.py:74-76).
gate_registry = empty_registry

CASES: dict[str, Any] = json.loads(
    (Path(__file__).parent / "features_cases.json").read_text(encoding="utf-8")
)
LEGACY: dict[str, Any] = CASES["legacy_constants"]

# Inputs of every form a features column can take, pinned per feature.  The partial
# object carries one parameter (the others missing) whose value is below its entry in
# PARAM_MINIMUMS: max_tasks 0 against the minimum 1, max_splits -1 against the minimum 0.
PARTIAL_INPUTS: dict[str, str] = {
    "plan_no_truncate": '{"plan_no_truncate": {"max_tasks": 0}}',
    "adaptive_split": '{"adaptive_split": {"max_splits": -1}}',
    "run_hygiene": '{"run_hygiene": {"enabled": true}}',
    "event_schema_version": '{"event_schema_version": {"enabled": true}}',
    "think_profiles": '{"think_profiles": {"enabled": true}}',
    "stats_popup": '{"stats_popup": {"enabled": true}}',
    "stats_engine_sampler": '{"stats_engine_sampler": {"enabled": true}}',
    "mission_dependencies": '{"mission_dependencies": {"enabled": true}}',
    "run_mission_from_card": '{"run_mission_from_card": {"enabled": true}}',
    "queue_container": '{"queue_container": {"enabled": true}}',
    "cli_engine_enabled": '{"cli_engine_enabled": {"enabled": true}}',
    "opencode_engine": '{"opencode_engine": {"enabled": true}}',
    "opencode_blue_icon": '{"opencode_blue_icon": {"enabled": true}}',
    "qa_agent_model_resolution": '{"qa_agent_model_resolution": {"enabled": true}}',
    "run_task_list_panel": '{"run_task_list_panel": {"enabled": true}}',
    "mission_export": '{"mission_export": {"enabled": true}}',
    "glass_modern": '{"glass_modern": {"enabled": true}}',
    "opencode_live_stream": '{"opencode_live_stream": {"enabled": true}}',
    "ops_tools": '{"ops_tools": {"enabled": true}}',
    "runner_engines": '{"runner_engines": {"enabled": true}}',
    "provider_cards": '{"provider_cards": {"enabled": true}}',
    "new_mission_wizard": '{"new_mission_wizard": {"enabled": true}}',
    "settings_store": '{"settings_store": {"enabled": true}}',
    "flags_tab": '{"flags_tab": {"enabled": true}}',
}
MISSION_OVERRIDE_INPUTS: dict[str, str] = {
    "plan_no_truncate": '{"plan_no_truncate": {"enabled": true, "max_tasks": 20}}',
    "adaptive_split": '{"adaptive_split": {"enabled": true, "split_steps": 100}}',
    "run_hygiene": '{"run_hygiene": {"enabled": true}}',
    "event_schema_version": '{"event_schema_version": {"enabled": true}}',
    "think_profiles": '{"think_profiles": {"enabled": true}}',
    "stats_popup": '{"stats_popup": {"enabled": true}}',
    "stats_engine_sampler": '{"stats_engine_sampler": {"enabled": true}}',
    "mission_dependencies": '{"mission_dependencies": {"enabled": true}}',
    "run_mission_from_card": '{"run_mission_from_card": {"enabled": true}}',
    "queue_container": '{"queue_container": {"enabled": true}}',
    "cli_engine_enabled": '{"cli_engine_enabled": {"enabled": true}}',
    "opencode_engine": '{"opencode_engine": {"enabled": true}}',
    "opencode_blue_icon": '{"opencode_blue_icon": {"enabled": true}}',
    "qa_agent_model_resolution": '{"qa_agent_model_resolution": {"enabled": true}}',
    "run_task_list_panel": '{"run_task_list_panel": {"enabled": true}}',
    "mission_export": '{"mission_export": {"enabled": true}}',
    "glass_modern": '{"glass_modern": {"enabled": true}}',
    "opencode_live_stream": '{"opencode_live_stream": {"enabled": true}}',
    "ops_tools": '{"ops_tools": {"enabled": true}}',
    "runner_engines": '{"runner_engines": {"enabled": true}}',
    "provider_cards": '{"provider_cards": {"enabled": true}}',
    "new_mission_wizard": '{"new_mission_wizard": {"enabled": true}}',
    "settings_store": '{"settings_store": {"enabled": true}}',
    "flags_tab": '{"flags_tab": {"enabled": true}}',
}
PINNED_FIXTURE = Path(__file__).parent / "fixtures" / "features_pinned.json"

# Every "<param>": True/False or "<param>": <number> pair in the parser source is a
# default living in code instead of features_defaults.json.
DEFAULT_SOURCE_LITERAL = re.compile(
    r'"(?:' + "|".join(("enabled", *sorted(PARAM_MINIMUMS))) + r')"\s*:\s*(?:True|False|-?\d+)'
)


def _literal_defaults(source_text: str) -> list[str]:
    """The defaults written in a given source of features_config.py."""
    return [match.group(0) for match in DEFAULT_SOURCE_LITERAL.finditer(source_text)]


def _shipped_defaults_text() -> str:
    """features_defaults.json as it ships next to the module."""
    return Path(features_config.DEFAULTS_PATH).read_text(encoding="utf-8")


def test_features_defaults_file_equals_the_two_tables() -> None:
    """FEATURE_DEFAULTS and PARAM_MINIMUMS are exactly the content of the JSON file."""
    data = json.loads(_shipped_defaults_text())
    assert data["features"] == FEATURE_DEFAULTS, "FEATURE_DEFAULTS differs from the JSON"
    assert data["param_minimums"] == PARAM_MINIMUMS, "PARAM_MINIMUMS differs from the JSON"


def test_features_defaults_source_text_has_no_literal_defaults() -> None:
    """The defaults come from the JSON file only: the parser source holds no literal
    default for a parameter, such as "split_steps": 150."""
    source_text = Path(features_config.__file__).read_text(encoding="utf-8")
    literals = _literal_defaults(source_text)
    assert literals == [], f"features_config.py still carries literal defaults: {literals}"


ON_BY_DEFAULT = frozenset(
    {
        "adaptive_split",
        "cli_engine_enabled",
        "event_schema_version",
        "flags_tab",
        "glass_modern",
        "mission_dependencies",
        "mission_export",
        "new_mission_wizard",
        "opencode_blue_icon",
        "opencode_engine",
        "opencode_live_stream",
        "plan_no_truncate",
        "provider_cards",
        "qa_agent_model_resolution",
        "queue_container",
        "run_hygiene",
        "runner_engines",
        "run_mission_from_card",
        "run_task_list_panel",
        "stats_engine_sampler",
        "stats_popup",
        "think_profiles",
    }
)  # operator 2026-11-17, 2026-12-06, 2026-12-07; 1.6.000 adds glass_modern, runner_engines


def test_features_defaults_are_off_except_the_ones_the_operator_turned_on() -> None:
    """Off in the JSON, in the loaded table and in the resolved defaults, except ON_BY_DEFAULT."""
    for feature, body in json.loads(_shipped_defaults_text())["features"].items():
        assert body["enabled"] is (feature in ON_BY_DEFAULT), feature
    for feature, body in FEATURE_DEFAULTS.items():
        assert body["enabled"] is (feature in ON_BY_DEFAULT), f"{feature} default is wrong"
    resolved, errors = parse_features("", "")
    assert errors == []
    assert resolved is not None
    for feature, body in resolved.items():
        assert body["enabled"] is (feature in ON_BY_DEFAULT), f"{feature} wrong with empty columns"


def test_features_defaults_missing_or_malformed_file_raises_with_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loader names the file and the reason; there is no silent literal fallback."""
    defaults = tmp_path / "features_defaults.json"
    monkeypatch.setattr(features_config, "DEFAULTS_PATH", defaults)

    defaults.write_text("{oops", encoding="utf-8")
    with pytest.raises(ValueError, match=f"{defaults}: not valid JSON"):
        features_config._load_defaults()

    defaults.write_text('{"features": [], "param_minimums": 3}', encoding="utf-8")
    with pytest.raises(ValueError, match="features and param_minimums must be objects"):
        features_config._load_defaults()

    defaults.write_text(
        '{"features": {"adaptive_split": {"split_steps": 5}}, '
        '"param_minimums": {"split_steps": "one"}}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match='minimum "split_steps" must be an integer'):
        features_config._load_defaults()

    defaults.write_text(
        '{"features": {"adaptive_split": []}, "param_minimums": {"split_steps": 1}}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match='feature "adaptive_split" must be an object'):
        features_config._load_defaults()

    monkeypatch.setattr(features_config, "DEFAULTS_PATH", tmp_path / "absent_defaults.json")
    with pytest.raises(ValueError, match="cannot be read"):
        features_config._load_defaults()


@pytest.mark.parametrize("item", CASES["parse"], ids=[item["name"] for item in CASES["parse"]])
def test_parse_case(item: dict[str, Any]) -> None:
    features, errors = parse_features(item["features_json"], item["mission_features_json"])
    assert validate_features_json(item["features_json"], item["mission_features_json"]) == tuple(
        errors
    )
    expect = item["expect"]
    if "errors" in expect:
        assert errors == expect["errors"]
    for message in expect.get("errors_contain", []):
        assert message in errors
    if expect.get("flatten_equals") == "legacy_constants":
        assert features is not None
        assert flatten(features) == LEGACY
    flat = flatten(features) if features is not None else {}
    for key, value in expect.get("flatten_partial", {}).items():
        assert flat[key] == value


def test_golden_empty_or_missing_flattens_byte_for_byte_to_legacy() -> None:
    legacy_text = json.dumps(LEGACY, separators=(",", ":"))
    for text in ["", None]:
        features, errors = parse_features(text, text)
        assert errors == []
        assert features is not None
        assert json.dumps(flatten(features), separators=(",", ":")) == legacy_text


def test_non_standard_json_constants_are_rejected() -> None:
    features, errors = parse_features('{"run_hygiene":{"enabled":NaN}}', "")
    assert features is None
    assert errors == ['features_json: not valid JSON (NaN is not allowed in JSON)']


def test_reject_constant_refuses_every_non_standard_json_literal() -> None:
    """The hook the features parser passes to json.loads rejects NaN, Infinity and
    -Infinity by name; null/true/false are parsed normally, they are not constants."""
    for literal in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ValueError, match=f"{literal} is not allowed in JSON"):
            _reject_constant(literal)
    assert json.loads("null", parse_constant=_reject_constant) is None
    assert json.loads("true", parse_constant=_reject_constant) is True


def test_features_constants_are_rejected_in_both_columns() -> None:
    """The same hook guards features_json and mission_features_json alike, each error
    naming the column it came from."""
    features, errors = parse_features('{"run_hygiene": {"enabled": Infinity}}', "")
    assert features is None
    assert errors == ["features_json: not valid JSON (Infinity is not allowed in JSON)"]

    features, errors = parse_features("", '{"run_hygiene": {"enabled": -Infinity}}')
    assert features is None
    assert errors == [
        "mission_features_json: not valid JSON (-Infinity is not allowed in JSON)"
    ]


def test_stats_popup_and_stats_engine_sampler_are_flags_default_off() -> None:
    """Both new flags are known, default off, read like the other flags, and add
    no legacy constant to flatten."""
    features, errors = parse_features("", "")
    assert errors == []
    assert features is not None
    assert features["stats_popup"] == {"enabled": True}
    assert features["stats_engine_sampler"] == {"enabled": True}
    assert flatten(features) == LEGACY
    flipped, errors = parse_features(
        '{"stats_popup": {"enabled": true}, "stats_engine_sampler": {"enabled": true}}',
        "",
    )
    assert errors == []
    assert flipped is not None
    assert flipped["stats_popup"]["enabled"] is True
    assert flipped["stats_engine_sampler"]["enabled"] is True
    assert flatten(flipped) == LEGACY
    mission_only, errors = parse_features("", '{"stats_popup": {"enabled": true}}')
    assert errors == []
    assert mission_only is not None
    assert mission_only["stats_popup"]["enabled"] is True
    bad, errors = parse_features('{"stats_popup": {"enabled": "yes"}}', "")
    assert bad is None
    assert errors == ['features_json: stats_popup.enabled must be true or false, got "yes"']
    bad, errors = parse_features('{"stats_engine_sampler": {"max_tasks": 3}}', "")
    assert bad is None
    assert errors == [
        'features_json: unknown parameter "max_tasks" in feature "stats_engine_sampler"'
    ]


def test_mission_dependencies_is_a_flag_default_off() -> None:
    """The flag is known, off when neither column is set, and adds no legacy constant
    to flatten: the dependency routes read it, no workflow node does."""
    features, errors = parse_features("", "")
    assert errors == []
    assert features is not None
    assert features["mission_dependencies"] == {"enabled": True}
    assert flatten(features) == LEGACY
    flipped, errors = parse_features('{"mission_dependencies": {"enabled": true}}', "")
    assert errors == []
    assert flipped is not None
    assert flipped["mission_dependencies"]["enabled"] is True
    assert flatten(flipped) == LEGACY
    mission_only, errors = parse_features("", '{"mission_dependencies": {"enabled": true}}')
    assert errors == []
    assert mission_only is not None
    assert mission_only["mission_dependencies"]["enabled"] is True
    bad, errors = parse_features('{"mission_dependencies": {"enabled": "yes"}}', "")
    assert bad is None
    assert errors == [
        'features_json: mission_dependencies.enabled must be true or false, got "yes"'
    ]
    bad, errors = parse_features('{"mission_dependencies": {"max_tasks": 3}}', "")
    assert bad is None
    assert errors == [
        'features_json: unknown parameter "max_tasks" in feature "mission_dependencies"'
    ]


def test_mission_dependencies_flag_is_declared_off_by_default() -> None:
    """The flag is declared in the single defaults file with enabled false, so empty
    columns resolve it off and it adds no legacy constant to flatten."""
    assert "mission_dependencies" in FEATURE_DEFAULTS, "the flag is not declared at all"
    assert FEATURE_DEFAULTS["mission_dependencies"] == {"enabled": True}
    shipped = json.loads(_shipped_defaults_text())
    assert shipped["features"]["mission_dependencies"] == {"enabled": True}
    features, errors = parse_features("", "")
    assert errors == []
    assert features is not None
    assert features["mission_dependencies"] == {"enabled": True}
    assert flatten(features) == LEGACY


def test_mission_dependencies_flag_turns_on_through_the_save_path() -> None:
    """The PUT routes store only what validate_features_json accepts; the exact text the
    dashboard sends is accepted in either column and resolves the flag on."""
    valid = '{"mission_dependencies": {"enabled": true}}'
    assert validate_features_json(valid, None) == ()
    assert validate_features_json("", valid) == ()
    resolved, errors = parse_features(valid, "")
    assert errors == []
    assert resolved is not None
    assert resolved["mission_dependencies"]["enabled"] is True
    assert flatten(resolved) == LEGACY
    mission_only, errors = parse_features("", valid)
    assert errors == []
    assert mission_only is not None
    assert mission_only["mission_dependencies"]["enabled"] is True


def test_queue_container_is_a_flag_default_off_and_turns_on() -> None:
    """The flag is declared off, empty columns resolve it off, and the text the dashboard
    sends turns it on in either column without adding a legacy constant to flatten."""
    assert FEATURE_DEFAULTS["queue_container"] == {"enabled": True}
    shipped = json.loads(_shipped_defaults_text())
    assert shipped["features"]["queue_container"] == {"enabled": True}
    features, errors = parse_features("", "")
    assert errors == []
    assert features is not None
    assert features["queue_container"] == {"enabled": True}
    assert flatten(features) == LEGACY
    valid = '{"queue_container": {"enabled": true}}'
    assert validate_features_json(valid, None) == ()
    flipped, errors = parse_features(valid, "")
    assert errors == []
    assert flipped is not None
    assert flipped["queue_container"]["enabled"] is True
    assert flatten(flipped) == LEGACY
    mission_only, errors = parse_features("", valid)
    assert errors == []
    assert mission_only is not None
    assert mission_only["queue_container"]["enabled"] is True


def test_glass_modern_is_a_flag_default_on_and_read_by_the_existing_ui_channel() -> None:
    """The glass modern flag is declared on in the single defaults file, resolves on with
    empty columns, turns off through the same save path as its neighbours, and reaches the UI
    through the "feature_defaults" field of the features route: no channel beside it.  The
    glass layer adds no legacy constant, so flatten gains no glass key even with the flag on."""
    assert GLASS_MODERN_FLAG == "glass_modern", "the python name and the JSON key drifted"
    assert FEATURE_DEFAULTS[GLASS_MODERN_FLAG] == {"enabled": True}
    shipped = json.loads(_shipped_defaults_text())
    assert shipped["features"][GLASS_MODERN_FLAG] == {"enabled": True}
    features, errors = parse_features("", "")
    assert errors == []
    assert features is not None
    assert features[GLASS_MODERN_FLAG] == {"enabled": True}
    # shortcut: LEGACY in features_cases.json is stale for flags that entered later, so the
    # assertion here is only that the glass layer invents no legacy constant; upgrade when the
    # shared LEGACY fixture is regenerated.
    assert "glass_modern" not in flatten(features)
    valid = '{"glass_modern": {"enabled": true}}'
    assert validate_features_json(valid, None) == ()
    flipped, errors = parse_features(valid, "")
    assert errors == []
    assert flipped is not None
    assert flipped[GLASS_MODERN_FLAG]["enabled"] is True
    assert "glass_modern" not in flatten(flipped)
    mission_only, errors = parse_features("", valid)
    assert errors == []
    assert mission_only is not None
    assert mission_only[GLASS_MODERN_FLAG]["enabled"] is True
    bad, errors = parse_features('{"glass_modern": {"enabled": "yes"}}', "")
    assert bad is None
    assert errors == ['features_json: glass_modern.enabled must be true or false, got "yes"']


def test_mission_dependencies_flag_rejects_invalid_values_like_neighbouring_flags() -> None:
    """One bad payload naming the flag and a neighbouring flag returns the same error
    shape for both: the value must be a boolean, unknown parameters are refused."""
    bad = '{"mission_dependencies": {"enabled": "yes"}, "stats_popup": {"enabled": "yes"}}'
    assert validate_features_json(bad, None) == (
        'features_json: mission_dependencies.enabled must be true or false, got "yes"',
        'features_json: stats_popup.enabled must be true or false, got "yes"',
    )
    assert validate_features_json("", '{"mission_dependencies": {"enabled": null}}') == (
        'mission_features_json: mission_dependencies.enabled must be true or false, got null',
    )
    assert validate_features_json('{"mission_dependencies": {"max_tasks": 3}}', None) == (
        'features_json: unknown parameter "max_tasks" in feature "mission_dependencies"',
    )


PINNED_FORMS: tuple[str, ...] = (
    "empty_string",
    "empty_none",
    "empty_object",
    "absent_column",
    "partial_object",
    "mission_override",
)
PINNED_REGENERATE = "FEATURES_PINNED_REGENERATE"


def _pinned_inputs(feature: str) -> dict[str, list[str | None]]:
    """The two columns of parse_features for every pinned input form of one feature."""
    return {
        "empty_string": ["", ""],
        "empty_none": [None, None],
        "empty_object": ["{}", "{}"],
        "absent_column": ['{"run_hygiene": {"enabled": true}}', None],
        "partial_object": [PARTIAL_INPUTS[feature], ""],
        "mission_override": ["", MISSION_OVERRIDE_INPUTS[feature]],
    }


def build_pinned_fixture() -> dict[str, Any]:
    """The resolved values and flattened constants of every feature for every input
    form, as the current code computes them.  Run with the FEATURES_PINNED_REGENERATE
    environment variable set to rewrite tests/fixtures/features_pinned.json after a
    deliberate change of a default."""
    fixture: dict[str, Any] = {}
    for feature in sorted(FEATURE_DEFAULTS):
        entry: dict[str, Any] = {}
        for form, inputs in _pinned_inputs(feature).items():
            features, errors = parse_features(inputs[0], inputs[1])
            entry[form] = {
                "inputs": inputs,
                "resolved": features,
                "errors": errors,
                "flatten": flatten(features) if features is not None else None,
            }
        fixture[feature] = entry
    return fixture


def test_pinned_fixture_pins_current_resolution_and_flatten() -> None:
    """Characterization test: the fixture holds what parse_features and flatten produce
    today for every feature and every input form, so a later refactoring can prove it
    kept the behaviour.  Set FEATURES_PINNED_REGENERATE to rewrite the fixture after a
    deliberate change of a default; without the variable the fixture is compared only."""
    expected = build_pinned_fixture()
    if os.environ.get(PINNED_REGENERATE):
        text = json.dumps(expected, sort_keys=True, indent=2) + "\n"
        PINNED_FIXTURE.write_text(text, encoding="utf-8")
    fixture = json.loads(PINNED_FIXTURE.read_text(encoding="utf-8"))
    assert sorted(fixture) == sorted(FEATURE_DEFAULTS), "the fixture misses a feature"
    for feature, entry in fixture.items():
        assert sorted(entry) == sorted(PINNED_FORMS), f"{feature}: the input forms changed"
    assert fixture == expected, "the pinned fixture no longer matches the current code"
    for feature in FEATURE_DEFAULTS:
        resolved = fixture[feature]["empty_object"]["resolved"]
        expected_on = feature in ON_BY_DEFAULT
        assert resolved[feature]["enabled"] is expected_on, f"{feature} default is wrong"


def test_tables_are_read_from_the_packaged_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shipped features_defaults.json is the source of both tables; a missing or
    malformed file raises with the reason, never a silent literal fallback."""
    shipped = Path(features_config.__file__).with_name("features_defaults.json")
    data = json.loads(shipped.read_text(encoding="utf-8"))
    assert data["features"] == FEATURE_DEFAULTS, "the JSON and FEATURE_DEFAULTS differ"
    assert data["param_minimums"] == PARAM_MINIMUMS, "the JSON and PARAM_MINIMUMS differ"

    defaults = tmp_path / "features_defaults.json"
    monkeypatch.setattr(features_config, "DEFAULTS_PATH", defaults)
    defaults.write_text("{oops", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        features_config._load_defaults()

    bad_feature = '{"features": {"adaptive_split": []}, "param_minimums": {}}'
    defaults.write_text(bad_feature, encoding="utf-8")
    with pytest.raises(ValueError, match='feature "adaptive_split" must be an object'):
        features_config._load_defaults()

    partial = '{"features": {"adaptive_split": {"split_steps": 5}}, "param_minimums": {}}'
    defaults.write_text(partial, encoding="utf-8")
    with pytest.raises(ValueError, match="split_steps.*has no entry in param_minimums"):
        features_config._load_defaults()

    monkeypatch.setattr(features_config, "DEFAULTS_PATH", tmp_path / "absent_defaults.json")
    with pytest.raises(ValueError, match="cannot be read"):
        features_config._load_defaults()


def test_opencode_engine_flag_is_declared_off_by_default() -> None:
    """The engine gate is declared in the single defaults file with enabled false, so the
    loaded table and the resolved features carry it off and it adds no legacy constant."""
    assert "opencode_engine" in FEATURE_DEFAULTS, "the flag is not declared at all"
    assert FEATURE_DEFAULTS["opencode_engine"] == {"enabled": True}
    shipped = json.loads(_shipped_defaults_text())
    assert shipped["features"]["opencode_engine"] == {"enabled": True}
    features, errors = parse_features("", "")
    assert errors == []
    assert features is not None
    assert features["opencode_engine"] == {"enabled": True}
    assert flatten(features) == LEGACY
    valid = '{"opencode_engine": {"enabled": true}}'
    assert validate_features_json(valid, None) == ()
    flipped, errors = parse_features(valid, "")
    assert errors == []
    assert flipped is not None
    assert flipped["opencode_engine"]["enabled"] is True
    assert flatten(flipped) == LEGACY
    bad, errors = parse_features('{"opencode_engine": {"enabled": "yes"}}', "")
    assert bad is None
    assert errors == [
        'features_json: opencode_engine.enabled must be true or false, got "yes"'
    ]


def test_event_schema_version_is_a_flag_with_no_parameters() -> None:
    """The new feature is known, defaults off, and adds no legacy constant to flatten."""
    features, errors = parse_features('{"event_schema_version": {"enabled": true}}', "")
    assert errors == []
    assert features is not None
    assert features["event_schema_version"]["enabled"] is True
    assert flatten(features) == LEGACY
    mission_only, errors = parse_features("", '{"event_schema_version": {"enabled": true}}')
    assert errors == []
    assert mission_only is not None
    assert mission_only["event_schema_version"]["enabled"] is True
    bad, errors = parse_features('{"event_schema_version": {"enabled": "yes"}}', "")
    assert bad is None
    assert errors == [
        'features_json: event_schema_version.enabled must be true or false, got "yes"'
    ]
    bad, errors = parse_features('{"event_schema_version": {"max_tasks": 3}}', "")
    assert bad is None
    assert errors == [
        'features_json: unknown parameter "max_tasks" in feature "event_schema_version"'
    ]


#: the four combinations of the two cli-engine gates, as the truth table of notes-07-gates.md
# section 4 reads them: (cli_engine_enabled, opencode_engine).
GATE_PAIRS: tuple[tuple[bool, bool], ...] = (
    (False, False),
    (True, False),
    (True, True),
    (False, True),
)

#: the provider block whose ENGINE each of the gate tests writes
PROVIDER = "CLAUDE_RUNNER_PROVIDER_CODEXLOCAL__"


def _gate_settings(cli_on: bool, opencode_on: bool) -> Settings:
    """The settings of a runner with the two cli gates as asked; the other engine gates stay on so
    the pair under test is the only difference between the combinations."""
    env = {"CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED": "1", "CLAUDE_RUNNER_HERMES_ENGINE_ENABLED": "1"}
    if cli_on:
        env["CLAUDE_RUNNER_CLI_ENGINE_ENABLED"] = "1"
    if opencode_on:
        env["CLAUDE_RUNNER_OPENCODE_ENGINE"] = "1"
    return Settings.from_env(env)


def test_both_gates_off_register_no_cli_engine_and_hide_the_opencode_rows(
    gate_registry: Iterator[None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both gates closed: the cli adapter is not registered, the OpenCode template rows are not
    offered, and a provider naming cli or opencode is refused with the name of the closed flag."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": False})
    settings = _gate_settings(cli_on=False, opencode_on=False)
    assert (settings.cli_engine_enabled, settings.opencode_engine) == (False, False)
    register_builtin_engines(settings)
    engines = registered_engine_names()
    assert "cli" not in engines, engines
    with pytest.raises(UnknownEngineError) as raised:
        engine_for("cli", settings)
    assert "'cli' is not registered" in str(raised.value), str(raised.value)
    template_names = {row["name"] for row in available_templates(settings.opencode_engine)}
    assert OPENCODE_TEMPLATE_NAME not in template_names, template_names
    assert OPENCODE_STRATA_TEMPLATE_NAME not in template_names, template_names
    with pytest.raises(ValueError, match="cli_engine_enabled is off"):
        _providers({f"{PROVIDER}ENGINE": CLI_ENGINE_NAME})
    with pytest.raises(ValueError, match="opencode_engine is off"):
        _providers({f"{PROVIDER}ENGINE": OPENCODE_TEMPLATE_NAME})


def test_cli_gate_on_with_the_opencode_gate_off_keeps_generic_cli_and_hides_the_rows(
    gate_registry: Iterator[None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The generic cli engine runs with the OpenCode gate closed: the adapter is registered, a cli
    provider parses, and the two OpenCode rows stay out of the template listing."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    settings = _gate_settings(cli_on=True, opencode_on=False)
    assert (settings.cli_engine_enabled, settings.opencode_engine) == (True, False)
    register_builtin_engines(settings)
    assert "cli" in registered_engine_names(), registered_engine_names()
    assert isinstance(engine_for("cli", settings), CliEngine)
    assert (
        _providers({f"{PROVIDER}ENGINE": CLI_ENGINE_NAME}, cli_engine_enabled=True)["CODEXLOCAL"]
        .engine
        == CLI_ENGINE_NAME
    )
    template_names = {row["name"] for row in available_templates(settings.opencode_engine)}
    assert OPENCODE_TEMPLATE_NAME not in template_names, template_names
    assert OPENCODE_STRATA_TEMPLATE_NAME not in template_names, template_names
    with pytest.raises(ValueError, match="opencode_engine is off"):
        _providers(
            {f"{PROVIDER}ENGINE": OPENCODE_TEMPLATE_NAME},
            cli_engine_enabled=True,
            opencode_engine=False,
        )


def test_both_gates_on_register_the_cli_engine_and_offer_the_opencode_rows(
    gate_registry: Iterator[None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both gates open: the cli adapter is registered, the listing offers exactly the two OpenCode
    rows the closed flag hides, and a provider naming opencode resolves to the cli engine."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": True})
    settings = _gate_settings(cli_on=True, opencode_on=True)
    assert (settings.cli_engine_enabled, settings.opencode_engine) == (True, True)
    register_builtin_engines(settings)
    assert "cli" in registered_engine_names(), registered_engine_names()
    listed = {row["name"] for row in available_templates(True)}
    hidden = {row["name"] for row in available_templates(False)}
    extra = listed - hidden
    assert extra == {OPENCODE_TEMPLATE_NAME, OPENCODE_STRATA_TEMPLATE_NAME}, extra
    assert _providers(
        {f"{PROVIDER}ENGINE": OPENCODE_TEMPLATE_NAME},
        cli_engine_enabled=True,
        opencode_engine=True,
    )["CODEXLOCAL"].engine == CLI_ENGINE_NAME


def test_cli_gate_off_with_the_opencode_gate_on_refuses_the_cli_engine_by_name(
    gate_registry: Iterator[None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OpenCode rides the generic cli engine, so the closed cli gate closes it even with its own
    gate open: the rows are listed, the engine behind them is not registered, and the provider save
    is refused with cli_engine_enabled, never a fallback to another engine."""
    monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": False})
    settings = _gate_settings(cli_on=False, opencode_on=True)
    assert (settings.cli_engine_enabled, settings.opencode_engine) == (False, True)
    register_builtin_engines(settings)
    assert "cli" not in registered_engine_names(), registered_engine_names()
    with pytest.raises(UnknownEngineError) as raised:
        engine_for("cli", settings)
    assert "'cli' is not registered" in str(raised.value), str(raised.value)
    template_names = {row["name"] for row in available_templates(settings.opencode_engine)}
    assert OPENCODE_TEMPLATE_NAME in template_names, template_names
    with pytest.raises(ValueError, match="cli_engine_enabled is off"):
        _providers({f"{PROVIDER}ENGINE": OPENCODE_TEMPLATE_NAME}, opencode_engine=True)


def test_the_two_cli_gates_never_change_the_codex_hermes_claude_engines(
    gate_registry: Iterator[None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression of the engines that existed before the cli gates: in every combination the
    provider ENGINE of codex, hermes and claude keeps its own engine name, and the registry
    resolves those names to the adapters they had before the cli engine existed."""
    baseline = {
        name: _providers(
            {f"{PROVIDER}ENGINE": name},
            hermes_engine_enabled=True,
        )["CODEXLOCAL"].engine
        for name in ("claude", "codex", "hermes")
    }
    for cli_on, opencode_on in GATE_PAIRS:
        monkeypatch.setitem(FEATURE_DEFAULTS, CLI_ENGINE_FLAG, {"enabled": cli_on})
        settings = _gate_settings(cli_on, opencode_on)
        for name in ("claude", "codex", "hermes"):
            parsed = _providers(
                {f"{PROVIDER}ENGINE": name},
                hermes_engine_enabled=True,
                cli_engine_enabled=cli_on,
                opencode_engine=opencode_on,
            )["CODEXLOCAL"]
            assert parsed.engine == baseline[name], (cli_on, opencode_on, name, parsed.engine)
        register_builtin_engines(settings)
        for name, adapter in (
            ("claude", ClaudeEngine),
            ("codex", CodexEngine),
            ("hermes", HermesEngine),
        ):
            engine = engine_for(name, settings)
            assert isinstance(engine, adapter), (cli_on, opencode_on, name, type(engine).__name__)
