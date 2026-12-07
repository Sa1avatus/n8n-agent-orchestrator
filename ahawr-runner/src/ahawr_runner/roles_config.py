from __future__ import annotations

import json
import math
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from .board import BoardStore
from .engine_route import RouteError, check_engine, split_route

MODEL_SEPARATOR = "/"
OPTIONS_KEY = "options"
FIRST_ATTEMPT_KEY = "1"
MAX_ROLE_KEYS = 10
MAX_DISTINCT_MODELS = 8
KNOWN_ROLES = frozenset({"architect", "worker", "reviewer", "service", "qa", "qa_agent", "report"})
COMMON_OPTION_KEYS = frozenset(
    {"fresh", "think", "max_polls", "poll_seconds", "max_retries", "fallback"}
)
QA_OPTION_KEYS = COMMON_OPTION_KEYS | {
    "mode",
    "max_minutes",
    "max_cost_usd",
    "layers",
    "smoke",
    "project_apps",
    "qa_agent",
}
QA_MODES = ("off", "final", "ui_tasks", "nightly")
QA_DEFAULT_OPTIONS: dict[str, Any] = {"mode": "off", "max_minutes": 20, "max_cost_usd": 1}
QA_LIMIT_KEYS = ("max_minutes", "max_cost_usd")
QA_AGENT_OPTION_KEYS = COMMON_OPTION_KEYS | set(QA_LIMIT_KEYS)
QA_LAYERS = ("regression", "api", "ui")
QA_DEFAULT_LAYERS = ("ui",)
_ATTEMPT_KEY_PATTERN = re.compile(r"[1-9][0-9]*")
ESCALATE_SUFFIX = "_escalate"
ESCALATE_KEYS = frozenset({"model", "above_steps", "below_score", "from_attempt"})
MAX_SCORE = 100
MAX_POLLS_KEY = "max_polls"
POLL_SECONDS_KEY = "poll_seconds"
MAX_RETRIES_KEY = "max_retries"
FIRST_ATTEMPT = 1
MIN_MAX_POLLS = 1
MIN_MAX_RETRIES = 0
FLAT_ROLES = ("architect", "worker", "reviewer", "service")
POLLING_DEFAULTS: dict[str, dict[str, Any]] = {
    "architect": {MAX_POLLS_KEY: 30, POLL_SECONDS_KEY: 3, MAX_RETRIES_KEY: 5},
    "worker": {MAX_POLLS_KEY: 30, POLL_SECONDS_KEY: 3, MAX_RETRIES_KEY: 3},
    "reviewer": {MAX_POLLS_KEY: 20, POLL_SECONDS_KEY: 3, MAX_RETRIES_KEY: 5},
}


@dataclass(frozen=True)
class RolesReport:
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class _DuplicateKeyError(ValueError):
    pass


def split_model(model: str) -> tuple[str, str]:
    provider, _, name = model.partition(MODEL_SEPARATOR)
    return provider, name


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(key)
        result[key] = value
    return result


def validate_roles_json(text: str, providers: Collection[str]) -> RolesReport:
    try:
        parsed = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except _DuplicateKeyError as exc:
        return RolesReport(errors=(f"roles_json has a duplicate key {str(exc)!r}",))
    except ValueError as exc:
        return RolesReport(errors=(f"roles_json is not valid JSON: {exc}",))
    return validate_roles(parsed, providers)


def validate_roles(roles: Any, providers: Collection[str]) -> RolesReport:
    if not isinstance(roles, dict):
        return RolesReport(errors=("roles_json must be a JSON object",))
    errors: list[str] = []
    warnings: list[str] = []
    models: set[str] = set()
    for role, value in roles.items():
        if role.removesuffix(ESCALATE_SUFFIX) in KNOWN_ROLES and role.endswith(ESCALATE_SUFFIX):
            errors.extend(_check_escalate(role, value, providers))
            if isinstance(value, dict) and isinstance(value.get("model"), str):
                models.add(value["model"])
            continue
        if role not in KNOWN_ROLES:
            warnings.append(f"role {role!r} is not a known role")
        errors.extend(_check_role(role, value, providers))
        models.update(_role_models(value))
    if len(models) > MAX_DISTINCT_MODELS:
        warnings.append(
            f"roles_json uses {len(models)} distinct models, more than {MAX_DISTINCT_MODELS}"
        )
    return RolesReport(errors=tuple(errors), warnings=tuple(warnings))


def _check_escalate(role: str, value: Any, providers: Collection[str]) -> list[str]:
    if not isinstance(value, dict):
        return [f"role {role!r}: value must be an object with model and above_steps"]
    errors = [f"role {role!r}: unknown key {key!r}" for key in value if key not in ESCALATE_KEYS]
    errors.extend(_check_model(role, "model", value.get("model"), providers))
    steps = value.get("above_steps")
    if isinstance(steps, bool) or not isinstance(steps, int) or steps < 1:
        errors.append(f"role {role!r}: 'above_steps' must be a whole number of at least 1")
    below = value.get("below_score", 1)
    if isinstance(below, bool) or not isinstance(below, int | float) or not 0 < below <= MAX_SCORE:
        errors.append(f"role {role!r}: 'below_score' must be above 0 and up to {MAX_SCORE}")
    first = value.get("from_attempt", 2)
    if isinstance(first, bool) or not isinstance(first, int) or first < 2:
        errors.append(f"role {role!r}: 'from_attempt' must be a whole number of at least 2")
    return errors


def _check_role(role: str, value: Any, providers: Collection[str]) -> list[str]:
    if isinstance(value, str):
        return _check_model(role, "model", value, providers)
    if not isinstance(value, dict):
        return [f"role {role!r}: value must be a model string or an object of attempt keys"]
    errors: list[str] = []
    if len(value) > MAX_ROLE_KEYS:
        errors.append(f"role {role!r}: {len(value)} keys, at most {MAX_ROLE_KEYS} allowed")
    if OPTIONS_KEY in value:
        errors.extend(_check_options(role, value[OPTIONS_KEY]))
    errors.extend(_check_attempts(role, value, providers))
    return errors


def _check_attempts(role: str, attempts: dict[str, Any], providers: Collection[str]) -> list[str]:
    attempt_keys = [key for key in attempts if key != OPTIONS_KEY]
    errors: list[str] = []
    if attempt_keys and attempt_keys[0] != FIRST_ATTEMPT_KEY:
        errors.append(
            f"role {role!r}: first attempt key must be {FIRST_ATTEMPT_KEY!r}, "
            f"found {attempt_keys[0]!r}"
        )
    previous = 0
    for key in attempt_keys:
        if not _ATTEMPT_KEY_PATTERN.fullmatch(key):
            errors.append(f"role {role!r}: attempt key {key!r} must be a positive integer")
        elif int(key) <= previous:
            errors.append(f"role {role!r}: attempt key {key!r} is not greater than {previous}")
        else:
            previous = int(key)
        errors.extend(_check_model(role, f"attempt {key!r}", attempts[key], providers))
    return errors


def _check_model(role: str, element: str, model: Any, providers: Collection[str]) -> list[str]:
    if not isinstance(model, str):
        return [f"role {role!r}, {element}: model must be a string 'provider/model'"]
    provider, name = split_model(model)
    if not name:
        return [f"role {role!r}, {element}: model {model!r} has no model name after the provider"]
    server, engine = split_route(provider)
    if engine:
        try:
            check_engine(server, engine)
        except RouteError as exc:
            return [f"role {role!r}, {element}: {exc}"]
    if server not in providers and (server or not engine):
        return [f"role {role!r}, {element}: unknown provider {provider!r}"]
    return []


def _check_options(role: str, options: Any) -> list[str]:
    if not isinstance(options, dict):
        return [f"role {role!r}: {OPTIONS_KEY!r} must be an object"]
    if role == "qa":
        allowed = QA_OPTION_KEYS
    elif role == "qa_agent":
        allowed = QA_AGENT_OPTION_KEYS
    else:
        allowed = COMMON_OPTION_KEYS
    errors = [f"role {role!r}: unknown option {key!r}" for key in options if key not in allowed]
    if role == "qa":
        errors.extend(_check_qa_options(role, options))
    errors.extend(_check_polling(role, options))
    errors.extend(_check_fallback(role, options))
    return errors


def _check_fallback(role: str, options: dict[str, Any]) -> list[str]:
    """``fallback``: the model, or a list of models tried in order, a run goes to when its
    provider keeps refusing (limit, 429, 5xx)."""
    if "fallback" not in options:
        return []
    value = options["fallback"]
    models = value if isinstance(value, list) and value else [value]
    strip_chars = MODEL_SEPARATOR + " "
    if all(isinstance(m, str) and MODEL_SEPARATOR in m.strip(strip_chars) for m in models):
        return []
    return [f"role {role!r}: option 'fallback' must be a model written as provider/model"]


def _check_qa_options(role: str, options: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if "mode" in options and options["mode"] not in QA_MODES:
        errors.append(
            f"role {role!r}: option 'mode' {options['mode']!r} must be one of {', '.join(QA_MODES)}"
        )
    for key in QA_LIMIT_KEYS:
        if key in options and not _is_positive_number(options[key]):
            errors.append(f"role {role!r}: option {key!r} must be a positive number")
    if "smoke" in options and not isinstance(options["smoke"], bool):
        errors.append(f"role {role!r}: option 'smoke' must be true or false")
    for key in ("project_apps", "qa_agent"):
        if key in options and not isinstance(options[key], bool):
            errors.append(f"role {role!r}: option {key!r} must be true or false")
    if "layers" in options:
        errors.extend(_check_layers(role, options["layers"]))
    return errors


def _check_polling(role: str, options: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for key, minimum in ((MAX_POLLS_KEY, MIN_MAX_POLLS), (MAX_RETRIES_KEY, MIN_MAX_RETRIES)):
        if key in options and not _is_whole_number(options[key], minimum):
            errors.append(
                f"role {role!r}: option {key!r} must be a whole number of at least {minimum}"
            )
    if POLL_SECONDS_KEY in options and not _is_positive_number(options[POLL_SECONDS_KEY]):
        errors.append(f"role {role!r}: option {POLL_SECONDS_KEY!r} must be a positive number")
    return errors


def _is_whole_number(value: Any, minimum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def _check_layers(role: str, layers: Any) -> list[str]:
    if not isinstance(layers, list):
        return [f"role {role!r}: option 'layers' must be a list of layer names"]
    errors: list[str] = []
    seen: set[str] = set()
    for layer in layers:
        if not isinstance(layer, str) or layer not in QA_LAYERS:
            errors.append(
                f"role {role!r}: option 'layers' has unknown layer {layer!r}, "
                f"use one of {', '.join(QA_LAYERS)}"
            )
        elif layer in seen:
            errors.append(f"role {role!r}: option 'layers' repeats layer {layer!r}")
        else:
            seen.add(layer)
    return errors


def qa_layers(options: Mapping[str, Any]) -> list[str]:
    return list(options.get("layers") or QA_DEFAULT_LAYERS)


def qa_project_apps(options: Mapping[str, Any]) -> bool:
    return bool(options.get("project_apps", False))


def _is_positive_number(value: Any) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _role_models(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [
            model for key, model in value.items() if key != OPTIONS_KEY and isinstance(model, str)
        ]
    return []


FRESH_KEY = "fresh"
FRESH_AUTO = "auto"
LEGACY_OPTION_KEYS = ("think", "max_polls", "poll_seconds", "max_retries")
FALLBACK_ROLES = {"qa": ("qa", "reviewer"), "report": ("report", "worker")}
DEFAULT_MODELS = {"qa": "anthropic/sonnet"}
QA_AGENT_ROLE = "qa_agent"


@dataclass(frozen=True)
class ResolvedRole:
    provider: str
    model: str
    think: str | None
    fresh: bool
    options: dict[str, Any]


@dataclass(frozen=True)
class QaAgentConfig:
    """The ``qa_agent`` role for attempt 1: the provider, the model name, the full
    ``provider/model`` string and the role's ``fallback`` models in their given order."""

    provider: str
    model: str
    model_spec: str
    fallbacks: list[str]


def merge(
    global_roles: Mapping[str, Any] | None, mission_roles: Mapping[str, Any] | None
) -> dict[str, Any]:
    merged = dict(global_roles or {})
    merged.update(mission_roles or {})
    return merged


def parse_roles(text: Any) -> dict[str, Any]:
    """A roles_json text as a dict; an absent or empty text is no roles."""
    if not text:
        return {}
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("roles_json must be a JSON object")
    return parsed


def effective_roles(board: BoardStore, mission_id: str) -> dict[str, Any]:
    """Global roles_json overridden per role by the mission's roles_json."""
    global_roles = parse_roles(board.hermes_config().get("roles_json"))
    mission_roles = parse_roles((board.mission_config(mission_id) or {}).get("roles_json"))
    return merge(global_roles, mission_roles)


def legacy_role(columns: Mapping[str, Any], role: str) -> dict[str, Any]:
    value: dict[str, Any] = {}
    provider = columns.get(f"{role}_provider")
    model = columns.get(f"{role}_model")
    if provider and model:
        value[FIRST_ATTEMPT_KEY] = f"{provider}{MODEL_SEPARATOR}{model}"
    options = {key: columns.get(f"{role}_{key}") for key in LEGACY_OPTION_KEYS}
    value[OPTIONS_KEY] = {
        key: option for key, option in options.items() if option not in (None, "")
    }
    return value


def resolve(
    roles: Mapping[str, Any],
    role: str,
    attempt: int,
    legacy: Mapping[str, Any],
    facts: Mapping[str, Any] | None = None,
) -> ResolvedRole:
    """``facts`` (score, steps, split_steps) are read only by the ``<role>_escalate`` block."""
    model, picked = _chosen(roles, role, attempt, legacy, facts)
    defaults = QA_DEFAULT_OPTIONS if role == "qa" else {}
    options = {FRESH_KEY: FRESH_AUTO, **defaults, **picked}
    provider, name = split_model(model)
    fresh_option = options[FRESH_KEY]
    if fresh_option == FRESH_AUTO:
        # the previous attempt ran escalated only when the whole task was (a split part)
        previous = {"split_steps": (facts or {}).get("split_steps")}
        fresh = attempt > 1 and _chosen(roles, role, attempt - 1, legacy, previous)[0] != model
    elif isinstance(fresh_option, bool):
        fresh = fresh_option
    else:
        raise ValueError(f"role {role!r}: {FRESH_KEY!r} must be {FRESH_AUTO!r}, true or false")
    return ResolvedRole(
        provider=provider,
        model=name,
        think=options.get("think"),
        fresh=fresh,
        options=options,
    )


def _chosen(
    roles: Mapping[str, Any],
    role: str,
    attempt: int,
    legacy: Mapping[str, Any],
    facts: Mapping[str, Any] | None,
) -> tuple[str, dict[str, Any]]:
    model, options = _pick(roles, role, attempt, legacy)
    return _escalated(roles.get(f"{role}{ESCALATE_SUFFIX}"), facts, attempt) or model, options


def _escalated(block: Any, facts: Mapping[str, Any] | None, attempt: int) -> str | None:
    """The escalation model when the task used more than ``above_steps`` steps and either it is
    a split part (the split came from that many steps) or the last attempt scored too low; the
    score rule applies only from attempt ``from_attempt`` (default 2) on."""
    if not isinstance(block, dict) or not facts:
        return None
    limit = block["above_steps"]
    split_steps = facts.get("split_steps")
    if split_steps is not None and split_steps > limit:
        return str(block["model"])
    steps, score, below = facts.get("steps"), facts.get("score"), block.get("below_score")
    if attempt < block.get("from_attempt", 2) or steps is None or steps <= limit:
        return None
    return str(block["model"]) if below is None or (score is not None and score < below) else None


def _pick(
    roles: Mapping[str, Any],
    role: str,
    attempt: int,
    legacy: Mapping[str, Any],
) -> tuple[str, dict[str, Any]]:
    chain = FALLBACK_ROLES.get(role, (role,))
    legacy_values = {name: legacy_role(legacy, name) for name in chain}
    legacy_options: dict[str, Any] = {}
    for name in chain:
        legacy_options = {**legacy_values[name][OPTIONS_KEY], **legacy_options}
    for name in chain:
        model = _model_for_attempt(roles.get(name), attempt)
        if model is not None:
            return model, {**legacy_options, **_options_of(roles[name])}
    for name in chain:
        model = _model_for_attempt(legacy_values[name], attempt)
        if model is not None:
            return model, legacy_options
    if role in DEFAULT_MODELS:
        return DEFAULT_MODELS[role], legacy_options
    raise ValueError(f"no model configured for role {role!r} on attempt {attempt}")


def _model_for_attempt(value: Any, attempt: int) -> str | None:
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return None
    keys = [
        key
        for key in value
        if key != OPTIONS_KEY and _ATTEMPT_KEY_PATTERN.fullmatch(key) and int(key) <= attempt
    ]
    if not keys:
        return None
    model = value[max(keys, key=int)]
    return model if isinstance(model, str) else None


def _options_of(value: Any) -> dict[str, Any]:
    if isinstance(value, dict) and isinstance(value.get(OPTIONS_KEY), dict):
        return dict(value[OPTIONS_KEY])
    return {}


def flatten(roles: Mapping[str, Any] | None, legacy: Mapping[str, Any]) -> dict[str, Any]:
    given_roles = roles or {}
    flat: dict[str, Any] = {}
    for role in FLAT_ROLES:
        model = _model_for_attempt(given_roles.get(role), FIRST_ATTEMPT)
        if model is None:
            flat[f"{role}_provider"] = legacy.get(f"{role}_provider") or None
            flat[f"{role}_model"] = legacy.get(f"{role}_model") or None
        else:
            flat[f"{role}_provider"], flat[f"{role}_model"] = split_model(model)
    for role, defaults in POLLING_DEFAULTS.items():
        legacy_options = legacy_role(legacy, role)[OPTIONS_KEY]
        options = {**legacy_options, **_options_of(given_roles.get(role))}
        for key, default in defaults.items():
            flat[f"{role}_{key}"] = options.get(key, default)
    return flat


def qa_agent_config(board: BoardStore, mission_id: str | None = None) -> QaAgentConfig:
    """The ``qa_agent`` role of one mission on attempt 1: provider, model name, the full
    ``provider/model`` string and the role's ``options.fallback`` models, in written order,
    without duplicates and without the primary model itself. Raises ValueError when the role
    is not configured or its model is not written as ``provider/model``: qa_agent has no
    default model, so there is nothing to fall back to here."""
    roles = effective_roles(board, mission_id or "")
    resolved = resolve(roles, QA_AGENT_ROLE, FIRST_ATTEMPT, {})
    model_spec = f"{resolved.provider}{MODEL_SEPARATOR}{resolved.model}"
    if not resolved.provider or not resolved.model:
        raise ValueError(
            f"role {QA_AGENT_ROLE!r}: model {model_spec!r} is not written as provider/model"
        )
    fallback_option = resolved.options.get("fallback")
    candidates = fallback_option if isinstance(fallback_option, list) else [fallback_option]
    # dict.fromkeys keeps the written order while dropping repeated specs
    fallbacks = [
        item
        for item in dict.fromkeys(str(x) for x in candidates if isinstance(x, str) and x)
        if item != model_spec
    ]
    return QaAgentConfig(
        provider=resolved.provider,
        model=resolved.model,
        model_spec=model_spec,
        fallbacks=fallbacks,
    )
