"""The typed spec of a `cli` engine, read from the provider config JSON.

A `cli` engine runs the engine's own binary instead of an HTTP API, so its command is built from
the `argv` template of the provider row (docs/opencode-engine.md, "Provider template"). This
module is the one place where that spec is typed and validated; the `cli` adapter of
cli_engine.py reads it, and runs.py dispatchs a CLI-selected run to that adapter by name.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, cast

from .config import (
    CLI_ENGINE_FLAG,
    CLI_ENGINE_NAME,
    OPENCODE_ENGINE_FLAG,
    OPENCODE_TEMPLATE_NAMES,
    Settings,
)
from .engine_events import CONTEXT_OVERFLOW, OTHER, PERMANENT, TRANSIENT

#: every limit of a cli spec lives here, so a provider row cannot use a looser rule than the engine
MAX_ARGV_ITEMS = 32  # items of the argv list
MIN_GRACE_SECONDS = 1  # seconds a stopped process may take to exit after the stop signal
MAX_GRACE_SECONDS = 60  # seconds; longer than this the runner waits no more before it kills
MAX_RESUME_FLAG_CHARS = 60  # characters of the resume flag template
MAX_WORKTREE_FLAG_CHARS = 16  # characters of the flag that opens a git worktree
MAX_ENV_VARS = 8  # names of environment variables the child may be given
ALLOWED_SIGNALS = frozenset({"SIGINT", "SIGTERM", "SIGQUIT"})  # names without the SIG_ prefix
ALLOWED_PLACEHOLDERS = frozenset({"model", "prompt_file", "cwd", "session"})
PROMPT_MODES = frozenset({"stdin", "file", "argument"})
OUTPUT_MODES = frozenset({"text", "jsonl"})
#: the failure classes of engine_events.py; exit code 0 is success, so it is never in the map
FAILURE_CLASSES = frozenset({TRANSIENT, PERMANENT, CONTEXT_OVERFLOW, OTHER})

PLACEHOLDER_RE = re.compile(r"\{([^}]*)}")
MAPPER_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
ENV_VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")  # a name the client binary itself reads

PromptMode = Literal["stdin", "file", "argument"]
OutputMode = Literal["text", "jsonl"]


class CliEngineDisabledError(ValueError):
    """A provider row or a run names an engine whose feature gate is closed.

    `cli_engine_enabled` gates the generic cli engine, `opencode_engine` the OpenCode templates
    that run through it (features_defaults.json, docs/opencode-engine.md "Flags")."""


def engine_gate_flags(engine_name: str, provider_name: str) -> tuple[str, ...]:
    """The flags that gate this engine of this provider row, named as in features_defaults.json.

    The OpenCode rows ride the cli engine (provider_registry.py), so an OpenCode template needs
    both flags; every other engine is gated elsewhere."""
    if engine_name in OPENCODE_TEMPLATE_NAMES:
        return (CLI_ENGINE_FLAG, OPENCODE_ENGINE_FLAG)
    if engine_name == CLI_ENGINE_NAME:
        if provider_name.lower() in OPENCODE_TEMPLATE_NAMES:
            return (CLI_ENGINE_FLAG, OPENCODE_ENGINE_FLAG)
        return (CLI_ENGINE_FLAG,)
    return ()


def cli_gate_open(settings: Settings) -> bool:
    """True when the `cli_engine_enabled` gate of this runner is open."""
    return bool(settings.cli_engine_enabled)


def opencode_gate_open(settings: Settings) -> bool:
    """True when OpenCode may run: its own flag on, and the cli engine it rides on."""
    return cli_gate_open(settings) and bool(settings.opencode_engine)


def require_engine_gate(settings: Settings, engine_name: str, provider_name: str) -> None:
    """Refuse an engine whose gate is closed, naming the flag that closed it."""
    closed = [
        flag
        for flag in engine_gate_flags(engine_name, provider_name)
        if not getattr(settings, flag, False)
    ]
    if closed:
        raise CliEngineDisabledError(
            f"provider {provider_name!r}: the {engine_name} engine is disabled while "
            f"{', '.join(closed)} is off"
        )


@dataclass(frozen=True)
class CliSpec:
    """A validated cli-engine spec: one provider row read through validate_cli_spec."""

    argv: tuple[str, ...]
    prompt_mode: PromptMode
    resume_flag: str
    worktree_flag: str
    stop_signal: str
    grace_seconds: int
    exit_codes: dict[int, str]
    output_mode: OutputMode
    jsonl_mapper: str
    #: names of the environment variables the child gets from the run's provider profile:
    #: the base URL and the API key of that profile, under the names the binary reads.
    #: The model itself reaches the child through the `{model}` placeholder of argv.
    #: Empty when the row names none, so a spec without the field behaves as before the field.
    env_vars: tuple[str, ...] = ()


def validate_cli_spec(
    config: Mapping[str, Any], settings: Settings | None = None
) -> CliSpec:
    """Return the CliSpec of one provider row, or raise ValueError with the reason it is invalid.

    With `settings` the engine of the row is checked against its gate first, so a closed gate
    raises CliEngineDisabledError naming the flag before the spec is read. Without settings the
    row is validated exactly as before: the gate is the caller's decision."""
    if settings is not None:
        require_engine_gate(
            settings,
            str(config.get("engine") or CLI_ENGINE_NAME),
            str(config.get("name", "")),
        )
    output_mode, jsonl_mapper = _output_mode(config)
    return CliSpec(
        argv=_argv(_require(config, "argv")),
        prompt_mode=_prompt_mode(_require(config, "prompt_mode")),
        resume_flag=_resume_flag(_require(config, "resume_flag")),
        worktree_flag=_worktree_flag(config.get("worktree_flag", "")),
        stop_signal=_stop_signal(_require(config, "stop_signal")),
        grace_seconds=_grace_seconds(_require(config, "grace_seconds")),
        exit_codes=_exit_codes(_require(config, "exit_codes")),
        output_mode=output_mode,
        jsonl_mapper=jsonl_mapper,
        env_vars=_env_vars(config.get("env_vars", ())),
    )


def _require(config: Mapping[str, Any], key: str) -> Any:
    if key not in config:
        raise ValueError(f"cli spec is missing {key!r}")
    return config[key]


def _placeholders(template: str) -> set[str]:
    return {name for name in PLACEHOLDER_RE.findall(template)}


def _argv(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ValueError("cli spec argv must be a non-empty list of strings")
    if len(value) > MAX_ARGV_ITEMS:
        raise ValueError(f"cli spec argv has {len(value)} items, more than {MAX_ARGV_ITEMS} items")
    for item in value:
        if not isinstance(item, str) or not item:
            raise ValueError(f"cli spec argv item {item!r} is not a non-empty string")
        for name in _placeholders(item):
            if name not in ALLOWED_PLACEHOLDERS:
                raise ValueError(
                    f"cli spec argv item {item!r} uses placeholder {name!r}; allowed: "
                    f"{', '.join(sorted(ALLOWED_PLACEHOLDERS))}"
                )
    return tuple(value)


def _prompt_mode(value: Any) -> PromptMode:
    if isinstance(value, str) and value in PROMPT_MODES:
        return cast(PromptMode, value)
    raise ValueError(
        f"cli spec prompt_mode {value!r} is not one of {', '.join(sorted(PROMPT_MODES))}"
    )


def _resume_flag(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("cli spec resume_flag must be a non-empty string")
    if len(value) > MAX_RESUME_FLAG_CHARS:
        raise ValueError(f"cli spec resume_flag is longer than {MAX_RESUME_FLAG_CHARS} characters")
    for name in _placeholders(value):
        if name != "session":
            raise ValueError(
                f"cli spec resume_flag {value!r} uses placeholder {name!r}; "
                f"only 'session' is allowed"
            )
    return value


def _worktree_flag(value: Any) -> str:
    """The flag the engine puts before the name of the git worktree a run asks for (``"-w"``);
    empty when the spec opens no worktree. One argv item: a dash, no spaces."""
    if not value:
        return ""
    if not isinstance(value, str) or not value.startswith("-"):
        raise ValueError(f"cli spec worktree_flag {value!r} must be a flag such as '-w'")
    if any(ch.isspace() for ch in value):
        raise ValueError(f"cli spec worktree_flag {value!r} is one argv item, no spaces")
    if len(value) > MAX_WORKTREE_FLAG_CHARS:
        raise ValueError(
            f"cli spec worktree_flag is longer than {MAX_WORKTREE_FLAG_CHARS} characters"
        )
    return value


def _stop_signal(value: Any) -> str:
    if not isinstance(value, str) or value not in ALLOWED_SIGNALS:
        raise ValueError(
            f"cli spec stop_signal {value!r} is not one of {', '.join(sorted(ALLOWED_SIGNALS))}"
        )
    return value


def _grace_seconds(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("cli spec grace_seconds must be an integer number of seconds")
    if not MIN_GRACE_SECONDS <= value <= MAX_GRACE_SECONDS:
        raise ValueError(
            f"cli spec grace_seconds {value} is outside "
            f"{MIN_GRACE_SECONDS}..{MAX_GRACE_SECONDS} seconds"
        )
    return value


def _exit_code(key: Any) -> int:
    code = int(key) if isinstance(key, str) and key.isdigit() else key
    if isinstance(code, bool) or not isinstance(code, int) or code <= 0:
        raise ValueError(f"cli spec exit_codes key {key!r} is not a positive exit code")
    return code


def _exit_codes(value: Any) -> dict[int, str]:
    if not isinstance(value, Mapping) or not value:
        raise ValueError(
            "cli spec exit_codes must be a non-empty mapping of exit code to failure class"
        )
    codes: dict[int, str] = {}
    for key, failure in value.items():
        code = _exit_code(key)
        if not isinstance(failure, str) or failure not in FAILURE_CLASSES:
            raise ValueError(
                f"cli spec exit_codes[{code}] failure class {failure!r} is not one of "
                f"{', '.join(sorted(FAILURE_CLASSES))}"
            )
        codes[code] = failure
    return codes


def _output_mode(config: Mapping[str, Any]) -> tuple[OutputMode, str]:
    mode = _require(config, "output_mode")
    if not isinstance(mode, str) or mode not in OUTPUT_MODES:
        raise ValueError(
            f"cli spec output_mode {mode!r} is not one of {', '.join(sorted(OUTPUT_MODES))}"
        )
    mapper = config.get("jsonl_mapper", "")
    if mode == "jsonl":
        if not isinstance(mapper, str) or not MAPPER_NAME_RE.match(mapper):
            raise ValueError(
                "cli spec with output_mode jsonl needs jsonl_mapper, a mapper name like "
                "'opencode_events'"
            )
        return cast(OutputMode, mode), mapper
    if mapper:
        raise ValueError("cli spec jsonl_mapper is only used when output_mode is jsonl")
    return cast(OutputMode, mode), ""


def _env_vars(value: Any) -> tuple[str, ...]:
    """The environment variable names the child receives, in the order of the row.

    Empty when the field is absent: a row without it spawns the child exactly as before."""
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError("cli spec env_vars must be a list of environment variable names")
    if len(value) > MAX_ENV_VARS:
        raise ValueError(
            f"cli spec env_vars has {len(value)} names, more than {MAX_ENV_VARS} names"
        )
    names: list[str] = []
    for item in value:
        if not isinstance(item, str) or not ENV_VAR_NAME_RE.match(item):
            raise ValueError(
                f"cli spec env_vars name {item!r} is not an environment variable name "
                f"like 'OPENAI_API_KEY'"
            )
        if item in names:
            raise ValueError(f"cli spec env_vars names {item!r} twice")
        names.append(item)
    return tuple(names)