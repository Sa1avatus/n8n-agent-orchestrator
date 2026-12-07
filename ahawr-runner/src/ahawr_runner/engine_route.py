"""One provider is one server; the engine that drives it is named in the run: ``strata@codex``.

A ``provider`` value without ``@`` keeps its profile as it is. With ``@<engine>`` the profile of
the server (base URL, key, window) is turned into what that engine reads, so a server is entered
once, with one key. An empty server (``@claude``, ``@codex``) means the engine's own account, the
sign-in of the dashboard.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace

from .config import CLI_ENGINE_NAME, ProviderProfile
from .hermes_gateway import GATEWAY_KEY_VAR, GATEWAY_URL_VAR, KEY_VARS

ROUTE_SEPARATOR = "@"
ENGINES = ("claude", "codex", "hermes", "opencode")
#: the engines that have an account of their own and so run without a server
OWN_ACCOUNT_ENGINES = ("claude", "codex")
#: the row of provider_templates.json that says how the OpenCode binary is started
OPENCODE_TEMPLATE = "opencode"
#: the variable the Codex config of a routed run reads the server's key from
CODEX_KEY_VAR = "AHAWR_SERVER_API_KEY"
OWN_CODEX_NAME = "CHATGPT"
#: a stored provider with this address is the ChatGPT account of the Codex sign-in, not a server
#: (board_provider_cards.js holds the same value)
CHATGPT_ACCOUNT_URL = "https://chatgpt.com/backend-api/codex"


class RouteError(ValueError):
    """A ``server@engine`` value that cannot run."""


def split_route(value: str) -> tuple[str, str]:
    """(server, engine); the engine is "" for a value without ``@``."""
    server, found, engine = value.strip().partition(ROUTE_SEPARATOR)
    return server, engine.lower() if found else ""


def check_engine(server: str, engine: str) -> None:
    if engine not in ENGINES:
        raise RouteError(f"unknown engine {engine!r}; engines are {', '.join(ENGINES)}")
    if not server and engine not in OWN_ACCOUNT_ENGINES:
        raise RouteError(f"engine {engine!r} needs a provider: <provider>@{engine}")


def flat_price_profile(profiles: Mapping[str, str], value: str) -> str | None:
    """The price set for this route, else the one of its server: the same hardware, any engine."""
    name = value.lower()
    return profiles.get(name) or profiles.get(split_route(name)[0])


def api_root(base_url: str) -> str:
    """The server address without the ``/v1`` that the OpenAI-shaped APIs hang under it."""
    return base_url.rstrip("/").removesuffix("/v1")


def routed_profile(
    value: str, find: Callable[[str], ProviderProfile | None], *, hermes_enabled: bool
) -> ProviderProfile | None:
    """The profile of a ``provider`` value; ``find`` looks a server up by name."""
    server, engine = split_route(value)
    if not engine:
        return find(server)
    check_engine(server, engine)
    if not server:
        if engine == "claude":
            return None
        return ProviderProfile(name=OWN_CODEX_NAME, engine="codex", codex_auth="chatgpt")
    found = find(server)
    if found is None:
        raise RouteError(f"unknown provider {server!r}")
    if engine == "hermes" and not hermes_enabled:
        raise RouteError("the Hermes engine is off in this runner")
    return _for_engine(found, engine)


def _for_engine(server: ProviderProfile, engine: str) -> ProviderProfile:
    if server.codex_auth == "chatgpt":
        if engine != "codex":
            raise RouteError(f"provider {server.name!r} is a ChatGPT account: engine codex only")
        return server
    env = dict(server.env)
    root = api_root(env.get("ANTHROPIC_BASE_URL", ""))
    key = next((env[name] for name in KEY_VARS if env.get(name)), "")
    if root:
        env["ANTHROPIC_BASE_URL"] = root
    if engine == "claude":
        return replace(server, engine="claude", env=env)
    if not root:
        raise RouteError(f"provider {server.name!r} has no base URL for engine {engine!r}")
    if engine == "codex":
        if key:
            env[CODEX_KEY_VAR] = key
        return replace(
            server,
            engine="codex",
            env=env,
            codex_auth="api_key",
            codex_base_url=f"{root}/v1",
            codex_api_key_var=CODEX_KEY_VAR if key else "",
        )
    if not key:
        raise RouteError(f"provider {server.name!r} has no key, engine {engine!r} needs one")
    if engine == "hermes":
        return replace(
            server,
            engine="hermes",
            env=env,
            hermes_base_url_var=GATEWAY_URL_VAR,
            hermes_api_key_var=GATEWAY_KEY_VAR,
        )
    env.update(OPENAI_BASE_URL=f"{root}/v1", OPENAI_API_KEY=key)
    return replace(server, engine=CLI_ENGINE_NAME, env=env, cli_template=OPENCODE_TEMPLATE)
