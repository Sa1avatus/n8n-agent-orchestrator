"""The runner's provider list: the env blocks, plus the database behind ``providers_db``.

A database provider overrides an env block of the same name. The list reloads when the
store's ``providers_updated_at`` stamp moves (docs/providers.md, sections 11 and 12).
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any, Protocol

from ahawr_runner.cli_engine import CLI_ENGINE_NAME
from ahawr_runner.config import (
    CREDENTIAL_VARS,
    DEFAULT_ENGINE,
    PROVIDERS_RELOAD_POLL_SECONDS,
    ProviderProfile,
    provider_key,
)
from ahawr_runner.context_probe import window_env
from ahawr_runner.contract_schema import validate_provider_block
from ahawr_runner.engine_route import CHATGPT_ACCOUNT_URL
from ahawr_runner.provider_api_types import (
    TEMPLATES_PATH,
    ProviderTemplate,
    load_templates,
    route_for,
)
from ahawr_runner.provider_secrets import ProviderSecrets

logger = logging.getLogger(__name__)

RELOAD_MAX_BACKOFF_SECONDS = 300
#: the feature flag that gates the OpenCode template rows (docs/features-config.md)
OPENCODE_ENGINE_FLAG = "opencode_engine"
OPENCODE_TEMPLATE_NAME = "opencode"
OPENCODE_STRATA_TEMPLATE_NAME = "opencodestrata"
#: the template rows the flag gates, and the cli templates a provider row may name as its
# identity: the OpenCode rows are templates of the cli engine, not engine names of their own
# (docs/opencode-engine.md, "Provider template")
_CLI_TEMPLATE_NAMES = frozenset({OPENCODE_TEMPLATE_NAME, OPENCODE_STRATA_TEMPLATE_NAME})
#: the same names as the registry keys them, so a row of either casing is recognised
_CLI_TEMPLATE_KEYS = frozenset(provider_key(name) for name in _CLI_TEMPLATE_NAMES)
# Credential env vars that mark a provider as keyed (mirrors api.PROVIDER_KEY_VARS).
_KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")


class ProviderStore(Protocol):
    def providers_updated_at(self) -> str: ...

    def list_providers(self) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class ProviderEntry:
    """One provider as the registry keeps it: the profile plus the view data the API
    reports (api_type and models). ``key_state`` is read live from the secrets store
    by ``views()`` so it never goes stale. ``raw_name`` is the store's own provider name
    (the secrets store is keyed by it); env providers keep their own name."""

    profile: ProviderProfile
    api_type: str
    models: tuple[str, ...]
    raw_name: str


def poll_delay_seconds(poll_seconds: int, failures: int) -> int:
    if failures == 0:
        return poll_seconds
    return min(poll_seconds << failures, RELOAD_MAX_BACKOFF_SECONDS)


def available_templates(opencode_engine_enabled: bool = False) -> list[ProviderTemplate]:
    """The template rows the provider form offers: every row of provider_templates.json,
    with the OpenCode rows dropped while the ``opencode_engine`` flag is off."""
    rows = load_templates()
    if opencode_engine_enabled:
        return rows
    return [row for row in rows if row["name"] not in _CLI_TEMPLATE_NAMES]


def _cli_template_row(name: str) -> ProviderTemplate | None:
    """The template row of provider_templates.json that carries a cli spec under this name."""
    key = provider_key(name)
    for template in load_templates():
        if provider_key(str(template.get("name") or "")) == key:
            return template
    return None


def cli_template_identity(row: dict[str, Any]) -> str:
    """The engine identity a provider row rides, "" for a row with no cli template.

    A row is a cli provider when its engine names the generic cli engine, when it names one of
    the OpenCode template rows, or when the provider's own name is that template: the saved row
    has no engine column (board_providers_api._without_engine drops it), so the identity comes
    from provider_templates.json the same way the run reads its spec
    (cli_engine._spec_for_provider, docs/opencode-engine.md "Provider template"). A provider
    named by a cli template that provider_templates.json has no cli row for is refused: the error
    names the provider and the identity that is missing, never the claude default.
    """
    engine = str(row.get("engine") or "")
    name = str(row.get("name") or "")
    if engine == CLI_ENGINE_NAME:
        return CLI_ENGINE_NAME
    # an engine the templates do not gate (codex, hermes, an unregistered name) and a provider
    # named after no cli template name name no cli identity: the registry gates no engine names,
    # it only reads the identity it can run
    template_name = engine or name
    if provider_key(template_name) not in _CLI_TEMPLATE_KEYS:
        return ""
    template = _cli_template_row(template_name)
    if template is not None and template.get("engine") == CLI_ENGINE_NAME:
        return CLI_ENGINE_NAME
    raise ValueError(
        f"provider {name!r} resolves to the cli template {template_name!r}, which "
        f"{TEMPLATES_PATH.name} has no {CLI_ENGINE_NAME} row for"
    )


def _cli_env_vars(row: dict[str, Any]) -> tuple[str, ...]:
    """The variable names the cli spec of this row declares.

    The names live in provider_templates.json, where the cli spec is (the saved row has no engine
    column at all, board_providers_api._without_engine); a row that names the generic cli engine
    itself carries its own spec, so its own field is the source then."""
    template = _cli_template_row(str(row.get("engine") or row.get("name") or ""))
    declared = template.get("env_vars") if template is not None else row.get("env_vars")
    if not isinstance(declared, list):
        return ()
    return tuple(str(name) for name in declared)


def _cli_env_from_vars(
    row: dict[str, Any], api_key: str | None, env_vars: tuple[str, ...]
) -> dict[str, str]:
    """The env block the cli child of this provider needs: every name the spec declares is filled
    from the provider row it stands for, the ``*_BASE_URL`` name with the row's base URL and the
    ``*_API_KEY`` name with the key of the secrets store (cli_engine._child_env reads exactly the
    names the spec lists, docs/opencode-engine.md "Base URL, model and API key")."""
    env: dict[str, str] = {}
    base_url = str(row.get("base_url") or "")
    for name in env_vars:
        # shortcut: only the *_BASE_URL / *_API_KEY names are filled; upgrade when a template
        # declares a variable of another kind
        if name.endswith("_BASE_URL") and base_url:
            env[name] = base_url
        elif name.endswith("_API_KEY") and api_key:
            env[name] = api_key
    return env


def _profile_from_row(row: dict[str, Any], api_key: str | None) -> ProviderProfile:
    if row.get("base_url") == CHATGPT_ACCOUNT_URL:  # signed in, so no server and no key
        return ProviderProfile(name=provider_key(row["name"]), engine="codex", codex_auth="chatgpt")
    # shortcut: api_type is not mapped, every row becomes Anthropic env; upgrade with routes
    env: dict[str, str] = {}
    if row.get("base_url"):
        env["ANTHROPIC_BASE_URL"] = str(row["base_url"])
    if api_key:
        env["ANTHROPIC_AUTH_TOKEN"] = api_key
    # a cli row keeps its cli identity; a row naming no cli template stays on the default engine
    identity = cli_template_identity(row)
    if identity == CLI_ENGINE_NAME:
        # the cli child reads the base URL and the key under the names of the template's env_vars,
        # not under the Anthropic names the HTTP path uses
        env.update(_cli_env_from_vars(row, api_key, _cli_env_vars(row)))
    profile = ProviderProfile(
        name=provider_key(row["name"]),
        engine=identity or DEFAULT_ENGINE,
        env=env,
        tools=row.get("tools") or "",
        compact_pct=row.get("compact_pct"),
        compact_min_pct=row.get("compact_min_pct"),
        max_output_tokens=row.get("max_output_tokens"),
        search_first=row.get("search_first"),
        retry_fresh_session=row.get("retry_fresh_session"),
    )
    window = row.get("context_tokens")
    overrides = window_env(int(window), profile) if window else None
    if overrides:  # the stored window sets Claude Code's window and autocompact trigger
        env.update(overrides)
    return profile


def _entry_from_row(row: dict[str, Any], api_key: str | None) -> ProviderEntry:
    api_type = str(row.get("api_type") or "anthropic")
    models = tuple(model.get("model", "") for model in row.get("models", []))
    return ProviderEntry(
        profile=_profile_from_row(row, api_key),
        api_type=api_type,
        models=models,
        raw_name=str(row.get("name", "")),
    )


ENV_KEY_VARS = tuple(var for var in CREDENTIAL_VARS if var != "ANTHROPIC_BASE_URL")


def env_provider_row(profile: ProviderProfile) -> dict[str, Any]:
    """What an import proposal needs of an env block: name, base URL and whether a key is set."""
    return {
        "name": profile.name,
        "base_url": profile.env.get("ANTHROPIC_BASE_URL", ""),
        "has_key": any(profile.env.get(var, "").strip() for var in ENV_KEY_VARS),
    }


class ProviderRegistry:
    def __init__(
        self,
        env_profiles: dict[str, ProviderProfile],
        *,
        providers_db: bool,
        store: ProviderStore,
        secrets: ProviderSecrets,
    ) -> None:
        self._env_profiles = dict(env_profiles)
        self._providers_db = providers_db
        self._store = store
        self._secrets = secrets
        self._lock = threading.Lock()
        self._stamp = ""
        self._entries: dict[str, ProviderEntry] = {
            name: ProviderEntry(profile, "anthropic", (), name)
            for name, profile in self._env_profiles.items()
        }
        # a failing store must not stop the app: the entries stay the env blocks
        # and the stamp stays empty, so the first good reload picks everything up
        if providers_db:
            try:
                self.reload()
            except Exception:
                with self._lock:
                    self._entries = {
                        name: ProviderEntry(profile, "anthropic", (), name)
                        for name, profile in self._env_profiles.items()
                    }
                    self._stamp = ""

    def env_profiles(self) -> dict[str, ProviderProfile]:
        return dict(self._env_profiles)

    def db_profile(self, name: str) -> ProviderProfile | None:
        """The profile of a provider that exists only in the database. An env block of the same
        name always wins (its extra settings are not in the database row)."""
        key = provider_key(name)
        if key in self._env_profiles:
            return None
        with self._lock:
            entry = self._entries.get(key)
        return None if entry is None else entry.profile

    def __repr__(self) -> str:
        with self._lock:
            names = sorted(self._entries)
        return f"ProviderRegistry(providers={names}, providers_db={self._providers_db})"

    def profiles(self) -> dict[str, ProviderProfile]:
        with self._lock:
            return {name: entry.profile for name, entry in self._entries.items()}

    def views(self) -> dict[str, dict[str, Any]]:
        """The view each provider's API row reports: name, api_type, route, models and
        the key state (has_key and set_at). The key value itself is never returned.
        has_key comes from the profile's env block (env blocks hold the key vars; a
        database provider's env block holds the key from the secrets store). set_at
        comes from the secrets store (None for env providers, which have no set_at)."""
        with self._lock:
            result = {}
            for name, entry in self._entries.items():
                has_key = any(entry.profile.env.get(k) for k in _KEY_VARS)
                set_at = self._secrets.key_state(entry.raw_name).set_at
                result[name] = {
                    "name": name,
                    "api_type": entry.api_type,
                    "route": route_for(entry.api_type),
                    "models": list(entry.models),
                    "key_state": {"has_key": has_key, "set_at": set_at},
                }
            return result

    def reload(self) -> None:
        stamp = self._store.providers_updated_at() if self._providers_db else ""
        self._apply(stamp)

    def refresh_if_changed(self) -> bool:
        if not self._providers_db:
            return False
        stamp = self._store.providers_updated_at()
        with self._lock:
            if stamp == self._stamp:
                return False
        self._apply(stamp)
        return True

    def start_polling(self) -> threading.Event | None:
        if not self._providers_db:
            return None
        stop = threading.Event()
        threading.Thread(
            target=self.run_poll_loop,
            args=(stop,),
            name="provider-registry-poll",
            daemon=True,
        ).start()
        return stop

    def run_poll_loop(self, stop: threading.Event) -> None:
        failures = 0
        while not stop.is_set():
            try:
                self.refresh_if_changed()
                failures = 0
            except Exception as exc:
                failures += 1
                logger.warning("provider reload failed (%d in a row): %s", failures, exc)
            stop.wait(poll_delay_seconds(PROVIDERS_RELOAD_POLL_SECONDS, failures))

    def _apply(self, stamp: str) -> None:
        entries = self._merged()
        with self._lock:
            self._entries = entries
            self._stamp = stamp
        logger.info("providers loaded: %d (database: %s)", len(entries), self._providers_db)

    def _merged(self) -> dict[str, ProviderEntry]:
        merged = {
            name: ProviderEntry(profile, "anthropic", (), name)
            for name, profile in self._env_profiles.items()
        }
        if not self._providers_db:
            return merged
        for row in self._store.list_providers():
            if not row["enabled"]:
                continue
            errors = validate_provider_block(row)
            if errors:
                logger.warning("invalid provider block %s: %s", row["name"], "; ".join(errors))
            api_key = self._secrets.get_key(row["name"])
            merged[provider_key(row["name"])] = _entry_from_row(row, api_key)
        return merged
