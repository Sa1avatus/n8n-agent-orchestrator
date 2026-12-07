from __future__ import annotations

import pytest

from ahawr_runner.cli_engine import _routed_model, _spec_for_provider
from ahawr_runner.config import ProviderProfile
from ahawr_runner.engine_route import (
    CODEX_KEY_VAR,
    RouteError,
    flat_price_profile,
    routed_profile,
    split_route,
)

STRATA = ProviderProfile(
    name="STRATA",
    env={"ANTHROPIC_BASE_URL": "http://host:8080/v1/", "ANTHROPIC_AUTH_TOKEN": "test-key"},
)


def route(value: str, hermes_enabled: bool = True) -> ProviderProfile | None:
    return routed_profile(
        value, {"strata": STRATA}.get, hermes_enabled=hermes_enabled
    )


def test_name_without_engine_is_the_profile_itself() -> None:
    assert route("strata") is STRATA
    assert route("missing") is None


def test_split_route() -> None:
    assert split_route(" strata@Codex ") == ("strata", "codex")
    assert split_route("strata") == ("strata", "")


def test_claude_gets_the_server_root() -> None:
    profile = route("strata@claude")
    assert profile is not None
    assert profile.engine == "claude"
    assert profile.env["ANTHROPIC_BASE_URL"] == "http://host:8080"


def test_codex_gets_v1_and_the_same_key() -> None:
    profile = route("strata@codex")
    assert profile is not None
    assert (profile.engine, profile.codex_auth) == ("codex", "api_key")
    assert profile.codex_base_url == "http://host:8080/v1"
    assert profile.env[profile.codex_api_key_var] == "test-key"
    assert profile.codex_api_key_var == CODEX_KEY_VAR


def test_hermes_reads_the_gateway_and_keeps_the_server_name() -> None:
    profile = route("strata@hermes")
    assert profile is not None
    assert (profile.name, profile.engine) == ("STRATA", "hermes")
    assert profile.hermes_base_url_var == "CLAUDE_RUNNER_HERMES_GATEWAY_URL"
    assert profile.hermes_api_key_var == "CLAUDE_RUNNER_HERMES_GATEWAY_KEY"


def test_opencode_gets_the_openai_names_and_its_template() -> None:
    profile = route("strata@opencode")
    assert profile is not None
    assert (profile.engine, profile.cli_template) == ("cli", "opencode")
    assert profile.env["OPENAI_BASE_URL"] == "http://host:8080/v1"
    assert profile.env["OPENAI_API_KEY"] == "test-key"
    assert _spec_for_provider(profile.cli_template).env_vars
    assert _routed_model("qwen/qwen3", profile.name) == "STRATA/qwen/qwen3"
    assert _routed_model("STRATA/m", profile.name) == "STRATA/m"


def test_own_account_needs_no_server() -> None:
    assert route("@claude") is None
    codex = route("@codex")
    assert codex is not None
    assert (codex.engine, codex.codex_auth) == ("codex", "chatgpt")


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("strata@vim", "unknown engine"),
        ("@hermes", "needs a provider"),
        ("nope@codex", "unknown provider"),
    ],
)
def test_routes_that_cannot_run(value: str, reason: str) -> None:
    with pytest.raises(RouteError, match=reason):
        route(value)


def test_hermes_route_is_refused_while_the_engine_is_off() -> None:
    with pytest.raises(RouteError, match="off"):
        route("strata@hermes", hermes_enabled=False)


def test_hermes_needs_a_key() -> None:
    bare = ProviderProfile(name="BARE", env={"ANTHROPIC_BASE_URL": "http://host:8080"})
    with pytest.raises(RouteError, match="no key"):
        routed_profile("bare@hermes", lambda _: bare, hermes_enabled=True)


def test_a_route_is_priced_as_its_server_unless_it_has_its_own_price() -> None:
    profiles = {"strata": "sonnet", "strata@codex": "haiku"}
    assert flat_price_profile(profiles, "Strata@opencode") == "sonnet"
    assert flat_price_profile(profiles, "strata@codex") == "haiku"
    assert flat_price_profile(profiles, "openrouter@claude") is None
    assert flat_price_profile(profiles, "@codex") is None


def test_a_stored_chatgpt_account_runs_codex_only() -> None:
    account = ProviderProfile(name="CODEX", engine="codex", codex_auth="chatgpt")
    assert routed_profile("codex@codex", lambda name: account, hermes_enabled=False) is account
    with pytest.raises(RouteError, match="ChatGPT account"):
        routed_profile("codex@claude", lambda name: account, hermes_enabled=False)
