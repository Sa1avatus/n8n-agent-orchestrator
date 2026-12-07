"""Provider routes under /api/board/providers: list, get, create, update, delete, models, the
write-only key, the test and probe calls, and the import proposal from the env blocks.

Every response carries ``key_state`` (``has_key`` and ``set_at``) from the secrets file, never a
key. A PUT with ``dry_run=true`` returns the diff without writing, the confirm step of the settings.
The test and probe routes send requests through an injected ``post`` callable.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any, Protocol, cast
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, FastAPI, Query, Request
from fastapi.responses import JSONResponse

from ahawr_runner import settings_defaults
from ahawr_runner.board import ConflictError, Mission
from ahawr_runner.board_api import _feature_enabled, _require_dashboard_header, _store_guard
from ahawr_runner.cli_engine_spec import validate_cli_spec
from ahawr_runner.config import ProviderProfile
from ahawr_runner.engine_contract import UnknownEngineError
from ahawr_runner.engine_route import split_route
from ahawr_runner.features_config import FEATURE_DEFAULTS
from ahawr_runner.provider_api_types import (
    CAPABILITY_KEYS,
    ApiType,
    get_api_type,
    worker_warning,
)
from ahawr_runner.provider_icons import ProviderIcons
from ahawr_runner.provider_registry import (
    OPENCODE_ENGINE_FLAG,
    available_templates,
    env_provider_row,
)
from ahawr_runner.provider_secrets import ProviderSecrets
from ahawr_runner.roles_config import MODEL_SEPARATOR, split_model
from ahawr_runner.sources import (
    PROVIDERS_MAX_ATTEMPTS,
    PROVIDERS_REQUEST_TIMEOUT_SECONDS,
    PROVIDERS_RETRY_DELAY_SECONDS,
    RunnerSource,
)

logger = logging.getLogger(__name__)

_PROVIDER_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_MODEL_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}")
_CONTROL_KEYS = frozenset({"expected_version", "dry_run"})

PostFn = Callable[[str, dict[str, str], dict[str, Any], float], int]
GetFn = Callable[[str, dict[str, str], float], tuple[int, Any]]
PROVIDER_CALL_TIMEOUT_SECONDS = 30.0
ANTHROPIC_VERSION = "2023-06-01"
LIMITS = settings_defaults.section("provider_limits")
KEY_MAX_CHARS = int(LIMITS["key_max_chars"])
MODELS_PATHS = {"anthropic": "/v1/models"}  # every other API type lists at /models
ANTHROPIC_HOST = "api.anthropic.com"
MODELS_PAGE_SIZE = 1000  # the Anthropic list is paged (20 by default); 1000 is its largest page
MODELS_MAX_PAGES = 10
TEST_MAX_TOKENS = 1
PROBE_MAX_TOKENS = 16
PROBE_PROMPT = "Reply with one word."
PROBE_SYSTEM = "You are a terse assistant."
PROBE_TOOL_NAME = "probe_ping"

#: the flag of the runner-engines task (T006); off until features_defaults.json declares it
RUNNER_ENGINES_FLAG = "runner_engines"
#: tiles and custom icons on the Providers page
PROVIDER_CARDS_FLAG = "provider_cards"
#: seconds an engine list read from the runner stays valid before it is read again
ENGINES_CACHE_TTL_SECONDS = 10
#: the last successful engine list and its monotonic stamp; a failure is never cached
_engines_cache: tuple[float, list[str]] | None = None
#: one runner fetch at a time, so parallel requests do not fan out to the runner
_engines_lock = threading.Lock()
#: the stable field of the 503 body when the runner engine list cannot be read: the UI and
#: callers read the failure from this field instead of parsing the message
ENGINE_REGISTRY_ERROR_FIELD = "engine_registry_error"
#: the code of that 503, distinct from the generic "unavailable" of the RuntimeError handler
ENGINE_REGISTRY_ERROR_CODE = "engine_registry_unavailable"

Validator = Callable[[str, Any], None]


class EngineRegistryError(RuntimeError):
    """The engine list of the runner could not be read: the runner is not configured, is
    unreachable, answered non-2xx, or answered without an engines list. The message names the
    failure and never carries the runner API key."""


class ProviderStore(Protocol):
    def list_providers(self) -> list[dict[str, Any]]: ...
    def get_provider(self, name: str) -> dict[str, Any] | None: ...
    def create_provider(self, name: str, fields: dict[str, Any]) -> None: ...
    def update_provider(
        self, name: str, fields: dict[str, Any], expected_version: str | None
    ) -> None: ...
    def delete_provider(self, name: str, expected_version: str | None) -> None: ...
    def add_model(self, provider: str, model: str, fields: dict[str, Any]) -> None: ...
    def update_model(
        self, provider: str, model: str, fields: dict[str, Any], expected_version: str | None
    ) -> None: ...
    def remove_model(self, provider: str, model: str, expected_version: str | None) -> None: ...
    def set_model_probe(self, provider: str, model: str, probe_result: dict[str, Any]) -> None: ...
    def hermes_config(self) -> dict[str, Any] | None: ...
    def list_missions(self) -> list[Mission]: ...
    def mission_config(self, mission_id: str) -> dict[str, Any] | None: ...


def _flag_value(key: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be true or false")
    return value


def _text(max_chars: int) -> Validator:
    def check(key: str, value: Any) -> None:
        if not isinstance(value, str) or len(value) > max_chars:
            raise ValueError(f"{key} must be text of at most {max_chars} characters")

    return check


def _number(low: float, high: float, *, whole: bool) -> Validator:
    def check(key: str, value: Any) -> None:
        kind = "a whole number" if whole else "a number"
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"{key} must be {kind}")
        if whole and not isinstance(value, int):
            raise ValueError(f"{key} must be {kind}")
        if not low <= value <= high:
            raise ValueError(f"{key} must be between {low:g} and {high:g}")

    return check


def _flag(key: str, value: Any) -> None:
    _flag_value(key, value)


def _api_type(key: str, value: Any) -> None:
    if not isinstance(value, str):
        raise ValueError(f"{key} must be text")
    get_api_type(value)


def _base_url(key: str, value: Any) -> None:
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError(f"{key} must be text of at most 2048 characters")
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        raise ValueError(f"{key} must be an http or https URL with a host and no userinfo")


def _capabilities(key: str, value: Any) -> None:
    if not isinstance(value, dict) or not set(value) <= CAPABILITY_KEYS:
        raise ValueError(f"{key} must be an object with keys from {sorted(CAPABILITY_KEYS)}")


PROVIDER_CHECKS: dict[str, Validator] = {
    "label": _text(LIMITS["label_max_chars"]),
    "api_type": _api_type,
    "base_url": _base_url,
    "enabled": _flag,
    "context_tokens": _number(*LIMITS["context_tokens"], whole=True),
    "compact_pct": _number(*LIMITS["compact_pct"], whole=False),
    "compact_min_pct": _number(*LIMITS["compact_min_pct"], whole=False),
    "max_output_tokens": _number(*LIMITS["max_output_tokens"], whole=True),
    "tools": _text(LIMITS["tools_max_chars"]),
    "search_first": _flag,
    "retry_fresh_session": _flag,
    "notes": _text(LIMITS["notes_max_chars"]),
}
PROVIDER_NON_NULL = frozenset({"enabled", "api_type", "base_url"})
PROVIDER_REQUIRED = frozenset({"api_type", "base_url"})

# The provider form submits these fields for engine="cli". They are validated as a
# CliSpec, then removed because the current board.providers storage schema has no
# columns for the engine identity or CLI specification.
CLI_SPEC_FIELDS = frozenset(
    {
        "argv",
        "prompt_mode",
        "resume_flag",
        "stop_signal",
        "grace_seconds",
        "exit_codes",
        "output_mode",
        "jsonl_mapper",
    }
)

MODEL_CHECKS: dict[str, Validator] = {
    "alias": _text(LIMITS["alias_max_chars"]),
    "price_input_per_mtok_usd": _number(*LIMITS["price_per_mtok_usd"], whole=False),
    "price_output_per_mtok_usd": _number(*LIMITS["price_per_mtok_usd"], whole=False),
    "supports_thinking": _flag,
    "api_type": _api_type,
    "capability_overrides": _capabilities,
}
MODEL_NON_NULL = frozenset({"supports_thinking"})


def _check_fields(
    fields: dict[str, Any],
    checks: dict[str, Validator],
    non_null: frozenset[str],
    required: frozenset[str] = frozenset(),
) -> None:
    unknown = sorted(set(fields) - set(checks))
    if unknown:
        raise ValueError(f"unknown field(s): {', '.join(unknown)}")
    missing = sorted(required - set(fields))
    if missing:
        raise ValueError(f"missing field(s): {', '.join(missing)}")
    for key, value in fields.items():
        if value is None and key in non_null:
            raise ValueError(f"{key} must not be null")
        if value is not None:
            checks[key](key, value)


def _name(value: Any, pattern: re.Pattern[str], what: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(f"{what} must match {pattern.pattern}")
    return value


def _expected(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("expected_version is required")
    return value


def _roles_providers(value: Any) -> set[str]:
    if isinstance(value, str):
        if MODEL_SEPARATOR not in value:
            return set()
        return {split_route(split_model(value)[0])[0]}
    if isinstance(value, dict):
        children: list[Any] = list(value.values())
    elif isinstance(value, list):
        children = value
    else:
        return set()
    found: set[str] = set()
    for child in children:
        found |= _roles_providers(child)
    return found


def _uses_provider(config: dict[str, Any], name: str) -> bool:
    if any(value == name for key, value in config.items() if key.endswith("_provider")):
        return True
    roles = config.get("roles_json") or ""
    return bool(roles) and name in _roles_providers(json.loads(roles))


def _provider_users(store: ProviderStore, name: str) -> list[str]:
    users = ["the default config"] if _uses_provider(store.hermes_config() or {}, name) else []
    for mission in store.list_missions():
        if _uses_provider(store.mission_config(mission.mission_id) or {}, name):
            users.append(mission.mission_id)
    return users


def _require(store: ProviderStore, name: str) -> dict[str, Any]:
    view = store.get_provider(name)
    if view is None:
        raise KeyError(f"provider {name!r} not found")
    return view


def _check_expected(view: dict[str, Any], expected: str) -> None:
    if view["version"] != expected:
        raise ConflictError(
            f"provider {view['name']!r}: expected version {expected}, got {view['version']}"
        )


def _diff(current: dict[str, Any], fields: dict[str, Any]) -> dict[str, Any]:
    return {
        key: {"before": current.get(key), "after": value}
        for key, value in fields.items()
        if current.get(key) != value
    }


def _key_state(name: str, secrets: ProviderSecrets) -> dict[str, Any]:
    state = secrets.key_state(name)
    return {"has_key": state.has_key, "set_at": state.set_at}


def _with_key_state(view: dict[str, Any], secrets: ProviderSecrets) -> dict[str, Any]:
    return {**view, "key_state": _key_state(view["name"], secrets)}


def _key_value(body: dict[str, Any]) -> str:
    unknown = sorted(set(body) - {"key"})
    if unknown:
        raise ValueError(f"unknown field(s): {', '.join(unknown)}")
    key = body.get("key")
    if not isinstance(key, str) or not key.strip() or len(key) > KEY_MAX_CHARS:
        raise ValueError(f"key must be text of 1 to {KEY_MAX_CHARS} characters")
    return key


def _model_row(provider: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
    unknown = sorted(set(body) - {"model"})
    if unknown:
        raise ValueError(f"unknown field(s): {', '.join(unknown)}")
    model = _name(body.get("model"), _MODEL_NAME_RE, "model")
    rows: list[dict[str, Any]] = provider["models"]
    for row in rows:
        if row["model"] == model:
            return row
    raise KeyError(f"model {model!r} not found")


def _tested_api_type(provider: dict[str, Any], row: dict[str, Any]) -> ApiType:
    api = get_api_type(row.get("api_type") or provider["api_type"])
    if not api["verified"]:
        raise ValueError(f"api_type {api['id']!r} is not verified")
    return api


def _auth_headers(key: str, api: ApiType) -> dict[str, str]:
    headers: dict[str, str] = {}
    if api["auth_style"] == "x-api-key":
        headers["x-api-key"] = key
    elif api["auth_style"] == "bearer":
        headers["Authorization"] = f"Bearer {key}"
    if "anthropic-version" in api["extra_fields"]:
        headers["anthropic-version"] = ANTHROPIC_VERSION
    return headers


def _call_target(
    name: str, provider: dict[str, Any], api: ApiType, secrets: ProviderSecrets
) -> tuple[str, dict[str, str]]:
    key = secrets.get_key(name) or ""
    if api["auth_style"] != "none" and not key:
        raise ConflictError(f"provider {name!r} has no key; set one first")
    return provider["base_url"].rstrip("/") + api["endpoint_path"], _auth_headers(key, api)


def _httpx_get(url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any]:
    response = httpx.get(url, headers=headers, timeout=timeout)
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


def _per_mtok(price: Any) -> float | None:
    """OpenRouter-style prices are USD per token as text; the table keeps USD per 1M tokens."""
    try:
        return round(float(price) * 1_000_000, 6)
    except (TypeError, ValueError):
        return None


FREE_ID_SUFFIXES = (":free", "-free")


def _listed_model(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        return None
    pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
    price_in, price_out = _per_mtok(pricing.get("prompt")), _per_mtok(pricing.get("completion"))
    #: OpenRouter marks a free model with ":free", OpenCode Zen (no prices in its list) with "-free"
    named_free = item["id"].endswith(FREE_ID_SUFFIXES)
    free = named_free or (price_in == 0 and price_out == 0)
    known = bool(pricing) or named_free
    return {
        "id": item["id"],
        "name": str(item.get("name") or item.get("display_name") or item["id"]),
        "price_in": price_in,
        "price_out": price_out,
        "free": free if known else None,
    }


def _listing_headers(key: str, api: ApiType, base_url: str) -> dict[str, str]:
    """Anthropic headers only for Anthropic's own host: a gateway (OpenRouter, LiteLLM) answers them
    with a paged Anthropic-style list without prices, and its own list is OpenAI-shaped."""
    if api["id"] == "anthropic" and urlsplit(base_url).hostname != ANTHROPIC_HOST:
        return {"Authorization": f"Bearer {key}"} if key else {}
    return _auth_headers(key, api)


def _list_models(get: GetFn, url: str, headers: dict[str, str]) -> tuple[int, list[dict[str, Any]]]:
    """The listed models, following the pages of an Anthropic-style list (``has_more``)."""
    models: list[dict[str, Any]] = []
    after = ""
    for _ in range(MODELS_MAX_PAGES):
        query = f"?limit={MODELS_PAGE_SIZE}" + (f"&after_id={after}" if after else "")
        status, payload = get(url + query, headers, PROVIDER_CALL_TIMEOUT_SECONDS)
        if status != 200:
            return status, []
        models.extend(_listed_models(payload))
        after = str(payload.get("last_id") or "") if isinstance(payload, dict) else ""
        if not (isinstance(payload, dict) and payload.get("has_more") is True and after):
            break
    return 200, models


def _listed_models(payload: Any) -> list[dict[str, Any]]:
    items = payload.get("data") if isinstance(payload, dict) else None
    rows = [_listed_model(item) for item in items] if isinstance(items, list) else []
    return [row for row in rows if row is not None]


def _httpx_post(url: str, headers: dict[str, str], body: dict[str, Any], timeout: float) -> int:
    return httpx.post(url, headers=headers, json=body, timeout=timeout).status_code


def _send(post: PostFn, url: str, headers: dict[str, str], body: dict[str, Any]) -> int | None:
    try:
        return post(url, headers, body, PROVIDER_CALL_TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        logger.warning("provider call to %s failed: %s", url, type(exc).__name__)
        return None


def _probe_tool(api_id: str) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": {}}
    if api_id == "anthropic":
        return {"name": PROBE_TOOL_NAME, "description": "Probe.", "input_schema": schema}
    return {
        "type": "function",
        "function": {"name": PROBE_TOOL_NAME, "description": "Probe.", "parameters": schema},
    }


def _chat_body(
    api_id: str,
    model: str,
    max_tokens: int,
    *,
    system: bool = False,
    tools: bool = False,
    stream: bool = False,
) -> dict[str, Any]:
    messages: list[dict[str, Any]] = [{"role": "user", "content": PROBE_PROMPT}]
    body: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "messages": messages}
    if system:
        if api_id == "anthropic":
            body["system"] = PROBE_SYSTEM
        else:
            messages.insert(0, {"role": "system", "content": PROBE_SYSTEM})
    if tools:
        body["tools"] = [_probe_tool(api_id)]
    if stream:
        body["stream"] = True
    return body


def _probe_result(
    post: PostFn, url: str, headers: dict[str, str], api_id: str, model: str
) -> dict[str, Any]:
    def accepted(**flags: bool) -> bool:
        body = _chat_body(api_id, model, PROBE_MAX_TOKENS, **flags)
        status = _send(post, url, headers, body)
        return status is not None and 200 <= status < 300

    tools = accepted(tools=True)
    return {
        "tools": tools,
        "streaming": accepted(stream=True),
        "system": accepted(system=True),
        "worker_warning": worker_warning({"tools": tools}),
    }


DEFAULT_ANTHROPIC_URL = "https://api.anthropic.com"


def _env_proposal(row: Mapping[str, Any], existing: set[str]) -> dict[str, Any]:
    name = str(row["name"]).lower().replace("_", "-")
    # an env block without ANTHROPIC_BASE_URL talks to the vendor's own endpoint
    fields = {
        "label": name,
        "api_type": "anthropic",
        "base_url": row["base_url"] or DEFAULT_ANTHROPIC_URL,
    }
    row = {"name": name, "has_key": bool(row["has_key"]), "exists": name in existing}
    try:
        _check_fields(fields, PROVIDER_CHECKS, PROVIDER_NON_NULL, PROVIDER_REQUIRED)
        _name(name, _PROVIDER_NAME_RE, "name")
    except ValueError as exc:
        return {**row, "error": str(exc)}
    return {**row, "fields": fields}


def _deps(request: Request) -> tuple[ProviderStore, ProviderSecrets]:
    store = cast(ProviderStore, _store_guard(request))
    secrets: ProviderSecrets = request.app.state.provider_secrets
    return store, secrets


def _post(request: Request) -> PostFn:
    return cast(PostFn, request.app.state.provider_post)


def _engines_flag_on(request: Request) -> bool:
    """The runner-engines flag through the board's own feature flags.

    shortcut: the flag is not in features_defaults.json yet, so an undeclared flag stays off;
    declare it there (enabled false) when the task ships and drop this guard."""
    if RUNNER_ENGINES_FLAG not in FEATURE_DEFAULTS:
        return False
    return _feature_enabled(_store_guard(request), None, RUNNER_ENGINES_FLAG)


def _cards_icons(request: Request) -> ProviderIcons | None:
    """The icon store while the provider_cards flag is on, else None."""
    icons: ProviderIcons | None = request.app.state.provider_icons
    if icons is None or not _feature_enabled(_store_guard(request), None, PROVIDER_CARDS_FLAG):
        return None
    return icons


def _require_icons(request: Request) -> ProviderIcons:
    icons = _cards_icons(request)
    if icons is None:
        raise KeyError(f"provider icons are off (flag {PROVIDER_CARDS_FLAG})")
    return icons


def _fetch_runner_engines(get: GetFn, source: RunnerSource) -> list[str]:
    """The engine names of the runner's ``GET /v1/providers``, with the bounds of
    RunnerSource.list_providers: PROVIDERS_MAX_ATTEMPTS tries, PROVIDERS_RETRY_DELAY_SECONDS
    times the attempt between tries, PROVIDERS_REQUEST_TIMEOUT_SECONDS per request.

    Every failure raises EngineRegistryError, answered as 503 with the stable field
    engine_registry_error: the message names the status or the failure kind, never the key."""
    reason = "no attempt ran"
    for attempt in range(1, PROVIDERS_MAX_ATTEMPTS + 1):
        try:
            status, body = get(
                f"{source.url}/v1/providers",
                source.headers,
                PROVIDERS_REQUEST_TIMEOUT_SECONDS,
            )
        except httpx.TimeoutException:
            reason = f"the request timed out after {PROVIDERS_REQUEST_TIMEOUT_SECONDS} s"
        except httpx.HTTPError as exc:
            reason = f"the request failed ({type(exc).__name__})"
        else:
            if status in (401, 403):
                raise EngineRegistryError(
                    f"runner engines: the runner refused the request ({status}), check the API key"
                )
            if status == 404:
                raise EngineRegistryError("runner engines: the runner has no /v1 providers (404)")
            if status >= 500:
                reason = f"the runner answered HTTP {status}"
            elif status >= 400:
                raise EngineRegistryError(f"runner engines: the runner answered HTTP {status}")
            else:
                engines = body.get("engines") if isinstance(body, dict) else None
                if not isinstance(engines, list):
                    raise EngineRegistryError("runner engines: the runner answered no engines list")
                if not all(isinstance(name, str) for name in engines):
                    raise EngineRegistryError(
                        "runner engines: the runner answered engines entries that are not names"
                    )
                return list(engines)
        if attempt < PROVIDERS_MAX_ATTEMPTS:
            time.sleep(PROVIDERS_RETRY_DELAY_SECONDS * attempt)
    raise EngineRegistryError(f"runner engines: {reason} after {PROVIDERS_MAX_ATTEMPTS} attempts")


def _runner_engines(request: Request) -> list[str]:
    """The engine names of the runner, cached for ENGINES_CACHE_TTL_SECONDS and fetched under a
    lock, so a request inside the TTL reuses the answer instead of asking the runner again.

    A failure raises EngineRegistryError (503) and caches nothing: the next request tries again
    rather than answering with an empty engine list."""
    global _engines_cache
    source: RunnerSource | None = getattr(request.app.state, "runner", None)
    if source is None or not source.url:
        raise EngineRegistryError("runner engines: the runner URL is not set")
    get = cast(GetFn, request.app.state.provider_get)
    with _engines_lock:
        cached = _engines_cache
        if cached is not None and time.monotonic() - cached[0] < ENGINES_CACHE_TTL_SECONDS:
            return list(cached[1])
        engines = _fetch_runner_engines(get, source)
        _engines_cache = (time.monotonic(), engines)
        return list(engines)


def _save_engines(request: Request) -> list[str]:
    """The engine names a provider save may use, read fresh from the runner with no cache: the
    save decision cannot be made on a listing that answered from the TTL cache, or an engine the
    runner dropped inside the TTL would still be accepted.

    The runner is the only source: a board with no runner source has nothing to ask, so the save
    is refused with the same 503 as the listing rather than accepted from a registry the board
    built itself."""
    source: RunnerSource | None = getattr(request.app.state, "runner", None)
    if source is None or not source.url:
        raise EngineRegistryError("runner engines: the runner URL is not set")
    get = cast(GetFn, request.app.state.provider_get)
    with _engines_lock:
        return _fetch_runner_engines(get, source)


def _on_engine_registry_error(_: Request, exc: Exception) -> JSONResponse:
    """Starlette's handler type wants Callable[[Request, Exception], Response], so the parameter
    stays Exception; the registration on EngineRegistryError is what routes only those failures
    here. 503 with the stable field engine_registry_error, and the board's error envelope kept
    so every existing reader still finds error.message. The message names the runner failure,
    never the key."""
    message = str(exc)
    return JSONResponse(
        status_code=503,
        content={
            "status": "failed",
            "error": {"code": ENGINE_REGISTRY_ERROR_CODE, "message": message},
            "code": ENGINE_REGISTRY_ERROR_CODE,
            "status_code": 503,
            ENGINE_REGISTRY_ERROR_FIELD: {"source": "runner", "message": message},
        },
    )


def _without_engine(request: Request, fields: dict[str, Any]) -> dict[str, Any]:
    """Validate the engine the form names, then drop it from the fields to write.

    The providers row has no engine column (board.py ``_PROVIDER_FIELDS``), so the name is
    checked and never stored. A missing or empty engine names none. An unknown name raises
    UnknownEngineError, answered as 400 with the field named; a runner that cannot be reached,
    or a board with no runner source at all, raises EngineRegistryError, answered as 503 with
    the stable engine_registry_error field, and nothing is written because the check runs
    before the store call.

    shortcut: until the row gains an engine column an engine-only save has no fields left, so the
    handler refuses it with "no fields to update"; store the engine when the column exists."""
    engine = fields.get("engine")
    if engine is not None and engine != "":
        if not isinstance(engine, str):
            raise ValueError("engine must be text")
        engines = _save_engines(request)
        if engine not in engines:
            raise UnknownEngineError(
                f"engine {engine!r} is not registered; "
                f"registered engines: {', '.join(sorted(engines))}"
            )
    return {k: v for k, v in fields.items() if k != "engine"}


def _without_cli_spec(fields: dict[str, Any]) -> dict[str, Any]:
    """Validate the CLI specification submitted by the provider form and remove it
    before writing the provider row.

    The current board.providers schema does not persist engine or CLI-spec fields;
    this mirrors the UI contract until those fields receive durable storage.
    """
    spec = {key: value for key, value in fields.items() if key in CLI_SPEC_FIELDS}
    if spec:
        validate_cli_spec(spec)
    return {key: value for key, value in fields.items() if key not in CLI_SPEC_FIELDS}


def _build_router() -> APIRouter:
    router = APIRouter(prefix="/api/board/providers", tags=["board providers"])

    @router.get("")
    def list_providers(request: Request) -> dict[str, Any]:
        """The provider rows of the store. With the runner-engines flag on the engine names come
        from the runner itself (``GET /v1/providers``), never from the store; with the flag off
        the answer is the plain provider list as before."""
        store, secrets = _deps(request)
        providers = [_with_key_state(v, secrets) for v in store.list_providers()]
        answer: dict[str, Any] = {"providers": providers}
        icons = _cards_icons(request)
        if icons is not None:
            stored = icons.all()
            answer["providers"] = [{**v, "icon": stored.get(v["name"])} for v in providers]
            answer["cards"] = True
        if _engines_flag_on(request):
            answer["engines"] = _runner_engines(request)
        return answer

    @router.get("/import-from-env")
    def import_from_env(request: Request) -> dict[str, Any]:
        store, _ = _deps(request)
        existing = {view["name"] for view in store.list_providers()}
        profiles: dict[str, ProviderProfile] = request.app.state.provider_profiles
        rows = [env_provider_row(profile) for profile in profiles.values()]
        source = getattr(request.app.state, "provider_env_source", None)
        if not rows and source is not None:
            rows = source()
        proposals = [_env_proposal(row, existing) for row in rows]
        return {"dry_run": True, "proposals": proposals}

    @router.get("/templates")
    def list_templates(request: Request) -> dict[str, Any]:
        store = _store_guard(request)
        opencode_engine_enabled = _feature_enabled(store, None, OPENCODE_ENGINE_FLAG)
        return {"templates": available_templates(opencode_engine_enabled=opencode_engine_enabled)}

    @router.get("/{name}")
    def get_provider(request: Request, name: str) -> dict[str, Any]:
        store, secrets = _deps(request)
        return {"provider": _with_key_state(_require(store, name), secrets)}

    @router.post("")
    def create_provider(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, secrets = _deps(request)
        name = _name(body.get("name"), _PROVIDER_NAME_RE, "name")
        fields = _without_cli_spec(
            _without_engine(request, {k: v for k, v in body.items() if k != "name"})
        )
        _check_fields(fields, PROVIDER_CHECKS, PROVIDER_NON_NULL, PROVIDER_REQUIRED)
        store.create_provider(name, fields)
        return {"provider": _with_key_state(_require(store, name), secrets)}

    @router.put("/{name}")
    def update_provider(request: Request, name: str, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, secrets = _deps(request)
        current = _require(store, name)
        expected = _expected(body.get("expected_version"))
        dry_run = _flag_value("dry_run", body.get("dry_run", False))
        fields = _without_cli_spec(
            _without_engine(
                request, {k: v for k, v in body.items() if k not in _CONTROL_KEYS}
            )
        )
        if not fields:
            raise ValueError("no fields to update")
        _check_fields(fields, PROVIDER_CHECKS, PROVIDER_NON_NULL)
        _check_expected(current, expected)
        diff = _diff(current, fields)
        if dry_run:
            return {"dry_run": True, "changed": bool(diff), "diff": diff}
        store.update_provider(name, fields, expected)
        return {"provider": _with_key_state(_require(store, name), secrets), "diff": diff}

    @router.delete("/{name}")
    def delete_provider(
        request: Request, name: str, expected_version: str = Query("")
    ) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, secrets = _deps(request)
        _check_expected(_require(store, name), _expected(expected_version))
        users = _provider_users(store, name)
        if users:
            raise ConflictError(f"provider {name!r} is used by a role of: {', '.join(users)}")
        store.delete_provider(name, expected_version)
        secrets.delete_key(name)
        if request.app.state.provider_icons is not None:
            request.app.state.provider_icons.delete(name)
        return {"deleted": name}

    @router.put("/{name}/key")
    def put_key(request: Request, name: str, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, secrets = _deps(request)
        _require(store, name)
        secrets.set_key(name, _key_value(body))
        return {"key_state": _key_state(name, secrets)}

    @router.delete("/{name}/key")
    def delete_key(request: Request, name: str) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, secrets = _deps(request)
        _require(store, name)
        secrets.delete_key(name)
        return {"key_state": _key_state(name, secrets)}

    @router.put("/{name}/icon")
    def put_icon(request: Request, name: str, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, _ = _deps(request)
        icons = _require_icons(request)
        _require(store, name)
        unknown = sorted(set(body) - {"data_url"})
        if unknown:
            raise ValueError(f"unknown field(s): {', '.join(unknown)}")
        icons.set(name, body.get("data_url"))
        return {"icon": icons.all()[name]}

    @router.delete("/{name}/icon")
    def delete_icon(request: Request, name: str) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, _ = _deps(request)
        icons = _require_icons(request)
        _require(store, name)
        icons.delete(name)
        return {"icon": None}

    @router.post("/{name}/test")
    def test_provider(request: Request, name: str, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, secrets = _deps(request)
        provider = _require(store, name)
        row = _model_row(provider, body)
        api = _tested_api_type(provider, row)
        url, headers = _call_target(name, provider, api, secrets)
        body_sent = _chat_body(api["id"], row["model"], TEST_MAX_TOKENS)
        started = time.monotonic()
        status = _send(_post(request), url, headers, body_sent)
        latency_ms = round((time.monotonic() - started) * 1000)
        return {"status": status, "latency_ms": latency_ms}

    @router.post("/{name}/probe")
    def probe_provider(request: Request, name: str, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, secrets = _deps(request)
        provider = _require(store, name)
        row = _model_row(provider, body)
        api = _tested_api_type(provider, row)
        url, headers = _call_target(name, provider, api, secrets)
        result = _probe_result(_post(request), url, headers, api["id"], row["model"])
        store.set_model_probe(name, row["model"], result)
        return {"provider": _with_key_state(_require(store, name), secrets), "probe": result}

    @router.get("/{name}/available-models")
    def available_models(request: Request, name: str) -> dict[str, Any]:
        """The models the provider itself lists (GET <base_url>/models). A key is sent when one
        is stored; some providers list without one. Nothing is stored here."""
        store, secrets = _deps(request)
        provider = _require(store, name)
        api = get_api_type(provider["api_type"])
        key = secrets.get_key(name) or ""
        base = provider["base_url"].rstrip("/")
        url = base + MODELS_PATHS.get(api["id"], "/models")
        get = cast(GetFn, request.app.state.provider_get)
        try:
            status, models = _list_models(get, url, _listing_headers(key, api, base))
        except httpx.HTTPError as exc:
            logger.warning("model list of %s failed: %s", name, type(exc).__name__)
            return {"status": None, "models": []}
        return {"status": status, "models": models}

    @router.post("/{name}/models")
    def add_model(request: Request, name: str, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, secrets = _deps(request)
        model = _name(body.get("model"), _MODEL_NAME_RE, "model")
        fields = {k: v for k, v in body.items() if k != "model"}
        _check_fields(fields, MODEL_CHECKS, MODEL_NON_NULL)
        store.add_model(name, model, fields)
        return {"provider": _with_key_state(_require(store, name), secrets)}

    @router.put("/{name}/models/{model:path}")
    def update_model(
        request: Request, name: str, model: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, secrets = _deps(request)
        model_name = _name(model, _MODEL_NAME_RE, "model")
        expected = _expected(body.get("expected_version"))
        fields = {k: v for k, v in body.items() if k != "expected_version"}
        if not fields:
            raise ValueError("no fields to update")
        _check_fields(fields, MODEL_CHECKS, MODEL_NON_NULL)
        store.update_model(name, model_name, fields, expected)
        return {"provider": _with_key_state(_require(store, name), secrets)}

    @router.delete("/{name}/models/{model:path}")
    def remove_model(
        request: Request, name: str, model: str, expected_version: str = Query("")
    ) -> dict[str, Any]:
        _require_dashboard_header(request)
        store, secrets = _deps(request)
        model_name = _name(model, _MODEL_NAME_RE, "model")
        store.remove_model(name, model_name, _expected(expected_version))
        return {"provider": _with_key_state(_require(store, name), secrets)}

    return router


def add_provider_routes(
    app: FastAPI,
    secrets: ProviderSecrets,
    *,
    providers: Mapping[str, ProviderProfile] | None = None,
    post: PostFn = _httpx_post,
    get: GetFn = _httpx_get,
    env_source: Callable[[], list[dict[str, Any]]] | None = None,
    icons: ProviderIcons | None = None,
) -> None:
    """Attach the provider routes; ``add_board_routes`` must already have set the error handlers."""
    app.state.provider_secrets = secrets
    app.state.provider_icons = icons
    app.state.provider_profiles = dict(providers or {})
    app.state.provider_post = post
    app.state.provider_get = get
    app.state.provider_env_source = env_source
    # the engine-registry 503 beats the generic RuntimeError handler: EngineRegistryError is a
    # RuntimeError subclass, and the handler registry matches the most specific type first
    app.add_exception_handler(EngineRegistryError, _on_engine_registry_error)
    app.include_router(_build_router())
