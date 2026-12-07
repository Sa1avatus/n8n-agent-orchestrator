"""The rules of validate_cli_spec: a valid spec is accepted, every refusal case is refused."""

from __future__ import annotations

import pytest

from ahawr_runner.cli_engine_spec import (
    MAX_ARGV_ITEMS,
    MAX_ENV_VARS,
    MAX_GRACE_SECONDS,
    MAX_RESUME_FLAG_CHARS,
    MAX_WORKTREE_FLAG_CHARS,
    CliEngineDisabledError,
    CliSpec,
    cli_gate_open,
    opencode_gate_open,
    require_engine_gate,
    validate_cli_spec,
)
from ahawr_runner.config import Settings

VALID_SPEC = {
    "argv": ["opencode", "run", "--model", "{model}", "{prompt_file}", "--dir", "{cwd}"],
    "prompt_mode": "file",
    "resume_flag": "--session {session}",
    "stop_signal": "SIGTERM",
    "grace_seconds": 10,
    "exit_codes": {"1": "transient", "137": "permanent", "143": "other"},
    "output_mode": "jsonl",
    "jsonl_mapper": "opencode_events",
}


def _with(**overrides: object) -> dict[str, object]:
    """The valid spec with one field replaced."""
    return {**VALID_SPEC, **overrides}


def _without(key: str) -> dict[str, object]:
    """The valid spec with one field removed."""
    return {name: value for name, value in VALID_SPEC.items() if name != key}


def test_engine_contract_cli_spec_valid_spec_is_accepted() -> None:
    assert isinstance(validate_cli_spec(VALID_SPEC), CliSpec)


def test_engine_contract_cli_spec_text_mode_without_mapper_is_accepted() -> None:
    spec = validate_cli_spec(_with(output_mode="text", jsonl_mapper=""))
    assert (spec.output_mode, spec.jsonl_mapper) == ("text", "")


def test_engine_contract_cli_spec_exit_code_keys_are_normalized_to_ints() -> None:
    codes = validate_cli_spec(VALID_SPEC).exit_codes
    assert codes == {1: "transient", 137: "permanent", 143: "other"}


def test_engine_contract_cli_spec_max_grace_seconds_is_accepted() -> None:
    assert validate_cli_spec(_with(grace_seconds=MAX_GRACE_SECONDS)).grace_seconds == (
        MAX_GRACE_SECONDS
    )


def test_engine_contract_cli_spec_missing_argv_is_refused() -> None:
    with pytest.raises(ValueError, match="missing 'argv'"):
        validate_cli_spec(_without("argv"))


def test_engine_contract_cli_spec_missing_prompt_mode_is_refused() -> None:
    with pytest.raises(ValueError, match="missing 'prompt_mode'"):
        validate_cli_spec(_without("prompt_mode"))


def test_engine_contract_cli_spec_missing_resume_flag_is_refused() -> None:
    with pytest.raises(ValueError, match="missing 'resume_flag'"):
        validate_cli_spec(_without("resume_flag"))


def test_engine_contract_cli_spec_missing_stop_signal_is_refused() -> None:
    with pytest.raises(ValueError, match="missing 'stop_signal'"):
        validate_cli_spec(_without("stop_signal"))


def test_engine_contract_cli_spec_missing_grace_seconds_is_refused() -> None:
    with pytest.raises(ValueError, match="missing 'grace_seconds'"):
        validate_cli_spec(_without("grace_seconds"))


def test_engine_contract_cli_spec_missing_exit_codes_is_refused() -> None:
    with pytest.raises(ValueError, match="missing 'exit_codes'"):
        validate_cli_spec(_without("exit_codes"))


def test_engine_contract_cli_spec_missing_output_mode_is_refused() -> None:
    with pytest.raises(ValueError, match="missing 'output_mode'"):
        validate_cli_spec(_without("output_mode"))


def test_engine_contract_cli_spec_empty_argv_is_refused() -> None:
    with pytest.raises(ValueError, match="argv must be a non-empty list"):
        validate_cli_spec(_with(argv=[]))


def test_engine_contract_cli_spec_argv_with_too_many_items_is_refused() -> None:
    with pytest.raises(ValueError, match=f"more than {MAX_ARGV_ITEMS} items"):
        validate_cli_spec(_with(argv=["run"] * (MAX_ARGV_ITEMS + 1)))


def test_engine_contract_cli_spec_argv_item_that_is_not_a_string_is_refused() -> None:
    with pytest.raises(ValueError, match="argv item 3 is not a non-empty string"):
        validate_cli_spec(_with(argv=["opencode", 3]))


def test_engine_contract_cli_spec_argv_item_that_is_empty_is_refused() -> None:
    with pytest.raises(ValueError, match="argv item '' is not a non-empty string"):
        validate_cli_spec(_with(argv=["opencode", ""]))


def test_engine_contract_cli_spec_unknown_argv_placeholder_is_refused() -> None:
    with pytest.raises(ValueError, match="placeholder 'role'"):
        validate_cli_spec(_with(argv=["opencode", "run", "{role}"]))


def test_engine_contract_cli_spec_unknown_prompt_mode_is_refused() -> None:
    with pytest.raises(ValueError, match="prompt_mode 'arg' is not one of"):
        validate_cli_spec(_with(prompt_mode="arg"))


def test_engine_contract_cli_spec_empty_resume_flag_is_refused() -> None:
    with pytest.raises(ValueError, match="resume_flag must be a non-empty string"):
        validate_cli_spec(_with(resume_flag=""))


def test_engine_contract_cli_spec_resume_flag_too_long_is_refused() -> None:
    with pytest.raises(ValueError, match=f"longer than {MAX_RESUME_FLAG_CHARS} characters"):
        validate_cli_spec(_with(resume_flag="--session" + " -x" * MAX_RESUME_FLAG_CHARS))


def test_engine_contract_cli_spec_resume_flag_with_unknown_placeholder_is_refused() -> None:
    with pytest.raises(ValueError, match="only 'session' is allowed"):
        validate_cli_spec(_with(resume_flag="--session {model}"))


def test_engine_contract_cli_spec_worktree_flag_is_optional_and_empty_when_absent() -> None:
    assert validate_cli_spec(VALID_SPEC).worktree_flag == "", "no field means no worktree support"
    assert validate_cli_spec(_with(worktree_flag="-w")).worktree_flag == "-w"


def test_engine_contract_cli_spec_worktree_flag_that_is_not_a_flag_is_refused() -> None:
    with pytest.raises(ValueError, match="worktree_flag 'w' must be a flag"):
        validate_cli_spec(_with(worktree_flag="w"))
    with pytest.raises(ValueError, match="worktree_flag '-- work' is one argv item"):
        validate_cli_spec(_with(worktree_flag="-- work"))
    with pytest.raises(ValueError, match="worktree_flag is longer than"):
        validate_cli_spec(_with(worktree_flag="-" + "w" * MAX_WORKTREE_FLAG_CHARS))
    with pytest.raises(ValueError, match="worktree_flag 5 must be a flag"):
        validate_cli_spec(_with(worktree_flag=5))


def test_engine_contract_cli_spec_stop_signal_not_allowed_is_refused() -> None:
    with pytest.raises(ValueError, match="stop_signal 'SIGKILL' is not one of"):
        validate_cli_spec(_with(stop_signal="SIGKILL"))


def test_engine_contract_cli_spec_grace_seconds_that_is_not_an_int_is_refused() -> None:
    with pytest.raises(ValueError, match="grace_seconds must be an integer number of seconds"):
        validate_cli_spec(_with(grace_seconds=1.5))


def test_engine_contract_cli_spec_grace_seconds_below_the_minimum_is_refused() -> None:
    with pytest.raises(ValueError, match="grace_seconds 0 is outside 1.."):
        validate_cli_spec(_with(grace_seconds=0))


def test_engine_contract_cli_spec_grace_seconds_above_the_maximum_is_refused() -> None:
    with pytest.raises(ValueError, match=f"grace_seconds {MAX_GRACE_SECONDS + 1} is outside"):
        validate_cli_spec(_with(grace_seconds=MAX_GRACE_SECONDS + 1))


def test_engine_contract_cli_spec_empty_exit_codes_is_refused() -> None:
    with pytest.raises(ValueError, match="exit_codes must be a non-empty mapping"):
        validate_cli_spec(_with(exit_codes={}))


def test_engine_contract_cli_spec_exit_code_that_is_not_positive_is_refused() -> None:
    with pytest.raises(ValueError, match="exit_codes key '0' is not a positive exit code"):
        validate_cli_spec(_with(exit_codes={"0": "other"}))


def test_engine_contract_cli_spec_unknown_failure_class_is_refused() -> None:
    with pytest.raises(ValueError, match="failure class 'cancelled' is not one of"):
        validate_cli_spec(_with(exit_codes={"1": "cancelled"}))


def test_engine_contract_cli_spec_unknown_output_mode_is_refused() -> None:
    with pytest.raises(ValueError, match="output_mode 'json' is not one of"):
        validate_cli_spec(_with(output_mode="json"))


def test_engine_contract_cli_spec_jsonl_mode_without_mapper_is_refused() -> None:
    with pytest.raises(ValueError, match="output_mode jsonl needs jsonl_mapper"):
        validate_cli_spec(_with(jsonl_mapper=""))


def test_engine_contract_cli_spec_jsonl_mapper_that_is_not_a_name_is_refused() -> None:
    with pytest.raises(ValueError, match="needs jsonl_mapper"):
        validate_cli_spec(_with(jsonl_mapper="Open Code"))


def test_engine_contract_cli_spec_mapper_in_text_mode_is_refused() -> None:
    with pytest.raises(ValueError, match="jsonl_mapper is only used when output_mode is jsonl"):
        validate_cli_spec(_with(output_mode="text", jsonl_mapper="opencode_events"))


def test_engine_contract_cli_spec_env_vars_default_is_empty() -> None:
    assert validate_cli_spec(VALID_SPEC).env_vars == (), "no field means no env for the child"
    assert validate_cli_spec(_with(env_vars=())).env_vars == ()
    assert validate_cli_spec(_with(env_vars=None)).env_vars == ()


def test_engine_contract_cli_spec_env_vars_are_kept_in_the_row_order() -> None:
    spec = validate_cli_spec(_with(env_vars=["OPENAI_API_KEY", "OPENAI_BASE_URL"]))
    assert spec.env_vars == ("OPENAI_API_KEY", "OPENAI_BASE_URL")
    at_limit = ["OPENAI_API_KEY"] + [f"EXTRA{i}" for i in range(MAX_ENV_VARS - 1)]
    assert validate_cli_spec(_with(env_vars=at_limit)).env_vars == tuple(at_limit)


def test_engine_contract_cli_spec_env_vars_above_the_maximum_is_refused() -> None:
    with pytest.raises(ValueError, match=f"env_vars has {MAX_ENV_VARS + 1} names, more than"):
        validate_cli_spec(_with(env_vars=["PATH"] * (MAX_ENV_VARS + 1)))


def test_engine_contract_cli_spec_env_var_that_is_not_a_name_is_refused() -> None:
    with pytest.raises(ValueError, match="env_vars name 'openai_api_key' is not an environment"):
        validate_cli_spec(_with(env_vars=["openai_api_key"]))
    with pytest.raises(ValueError, match="env_vars name '' is not an environment"):
        validate_cli_spec(_with(env_vars=[""]))
    with pytest.raises(ValueError, match="env_vars name 5 is not an environment"):
        validate_cli_spec(_with(env_vars=[5]))
    with pytest.raises(ValueError, match="env_vars must be a list"):
        validate_cli_spec(_with(env_vars="OPENAI_API_KEY"))


def test_engine_contract_cli_spec_env_var_named_twice_is_refused() -> None:
    with pytest.raises(ValueError, match="env_vars names 'PATH' twice"):
        validate_cli_spec(_with(env_vars=["PATH", "PATH"]))


def test_engine_contract_cli_spec_gate_of_the_cli_engine_ships_off() -> None:
    """The flags of features_defaults.json, read through Settings: both gates are closed."""
    settings = Settings.from_env({})
    assert cli_gate_open(settings) is False
    assert opencode_gate_open(settings) is False


def test_engine_contract_cli_spec_cli_gate_off_refuses_the_row_naming_the_flag() -> None:
    with pytest.raises(
        CliEngineDisabledError,
        match="cli engine is disabled while cli_engine_enabled is off",
    ):
        validate_cli_spec(VALID_SPEC, Settings.from_env({}))


def test_engine_contract_cli_spec_cli_gate_on_leaves_the_spec_as_before() -> None:
    settings = Settings.from_env({"CLAUDE_RUNNER_CLI_ENGINE_ENABLED": "1"})
    assert validate_cli_spec(VALID_SPEC, settings) == validate_cli_spec(VALID_SPEC)
    assert cli_gate_open(settings) is True


def test_engine_contract_cli_spec_opencode_row_needs_both_gates() -> None:
    """An OpenCode row rides the cli engine (provider_registry.py): one closed flag refuses it."""
    row = _with(name="opencode")
    cli_only = Settings.from_env({"CLAUDE_RUNNER_CLI_ENGINE_ENABLED": "1"})
    with pytest.raises(CliEngineDisabledError, match="opencode_engine is off"):
        validate_cli_spec(row, cli_only)
    opencode_only = Settings.from_env({"CLAUDE_RUNNER_OPENCODE_ENGINE": "1"})
    with pytest.raises(CliEngineDisabledError, match="cli_engine_enabled is off"):
        validate_cli_spec(row, opencode_only)
    both = Settings.from_env(
        {
            "CLAUDE_RUNNER_CLI_ENGINE_ENABLED": "1",
            "CLAUDE_RUNNER_OPENCODE_ENGINE": "1",
        }
    )
    assert opencode_gate_open(both) is True
    assert validate_cli_spec(row, both) == validate_cli_spec(VALID_SPEC)


def test_engine_contract_cli_spec_an_ungated_engine_is_not_refused_by_the_gates() -> None:
    """claude, codex and hermes keep their behaviour whatever the two cli gates say."""
    settings = Settings.from_env({})
    for engine_name in ("claude", "codex", "hermes"):
        require_engine_gate(settings, engine_name, "anyprovider")
