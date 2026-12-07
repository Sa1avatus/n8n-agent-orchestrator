"""The srcstate label of the OpenCode mark and the reason codes behind it.

The label builder (L and sourceBadge) is JavaScript inside dashboard.html, so it is run in
node as tests/test_dashboard_js.py does, with the strings of board_i18n_en.json loaded as
the guardStrings the page fills from GET /api/board/i18n. The probe is called with a store
whose flag is set by hand and with shutil.which patched: the ``opencode`` command is never
created, found or exec'd in this file."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner.board import InMemoryBoardStore
from ahawr_runner.dashboard import (
    REASON_BINARY_NOT_INSTALLED,
    REASON_ENGINE_DISABLED,
    REASON_PROVIDER_MISSING,
    opencode_source_status,
)

DASHBOARD = Path(__file__).resolve().parents[1] / "src" / "ahawr_runner" / "dashboard.html"
I18N_EN = Path(__file__).resolve().parents[1] / "src" / "ahawr_runner" / "board_i18n_en.json"

# every off answer of the probe, and the tooltip the L() key of its reason code must produce
EXPECTED_OFF_TITLE = {
    REASON_ENGINE_DISABLED: 'title="OpenCode: not connected: engine disabled"',
    REASON_BINARY_NOT_INSTALLED: 'title="OpenCode: not connected: not installed"',
    REASON_PROVIDER_MISSING: 'title="OpenCode: not connected: provider missing"',
}


def en_strings() -> dict[str, str]:
    """The i18n values the dashboard loads into guardStrings."""
    strings: dict[str, str] = json.loads(I18N_EN.read_text(encoding="utf-8"))
    return strings


def builder_script(state: str, strings: dict[str, str] | None) -> str:
    """esc, SOURCE_CLIENTS, L and sourceBadge of dashboard.html, plus one probe state."""
    html = DASHBOARD.read_text(encoding="utf-8")
    esc_start = html.index("const esc = ")
    esc_line = html[esc_start : html.index("\n", esc_start)]
    clients = html[html.index("const SOURCE_CLIENTS = [") : html.index("function runSourceMark")]
    labels = html[html.index("function L(key, fallback)") : html.index("function sourceStates(")]
    return (
        "const guardStrings = "
        + json.dumps({"en": strings} if strings else None)
        + ";\nconst shellLang = () => 'en';\n"
        + esc_line + "\n" + clients + labels
        + "console.log(sourceBadge(SOURCE_CLIENTS.find((c) => c.key === 'opencode'), "
        + json.dumps(state)
        + "));"
    )


def run_node(script: str) -> str:
    """Run the extracted JS in node, skipping without node as tests/test_dashboard_js.py does."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed: the srcstate label builder is JavaScript")
    result: subprocess.CompletedProcess[str] = subprocess.run(
        [node, "-e", script],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, f"the label builder did not run in node: {result.stderr}"
    return result.stdout.strip()


def render_span(state: str, strings: dict[str, str] | None) -> str:
    """The span the label builder renders for one probe answer of the opencode source."""
    return run_node(builder_script(state, strings))


def test_opencode_status_label_is_ok_for_a_probe_ok_answer() -> None:
    """The label of an ok answer comes from the L() key dashboard.srcstate.opencode.ok:
    the tooltip is "OpenCode: ok" and the state word is not repeated after it."""
    strings = en_strings()
    assert strings["dashboard.srcstate.opencode.ok"] == "OpenCode: ok"
    span = render_span("ok", strings)
    assert 'class="srcicon ok"' in span, span
    assert 'aria-label="OpenCode: ok"' in span, span
    assert 'title="OpenCode: ok"' in span, span
    assert "not connected" not in span, span


def test_opencode_status_label_is_not_connected_for_every_off_answer() -> None:
    """An off answer renders the label of dashboard.srcstate.opencode.off, "OpenCode: not
    connected": the reason itself belongs to the title, not to the aria label."""
    strings = en_strings()
    assert strings["dashboard.srcstate.opencode.off"] == "OpenCode: not connected"
    for state in (REASON_ENGINE_DISABLED, REASON_BINARY_NOT_INSTALLED, REASON_PROVIDER_MISSING):
        span = render_span(state, strings)
        assert 'class="srcicon off"' in span, span
        assert 'aria-label="OpenCode: not connected"' in span, span


def test_opencode_status_off_title_carries_each_probe_reason_code() -> None:
    """Each reason code the probe answers selects a dashboard.srcstate.opencode.reason.<code>
    key whose wording lands in the title after the label (dashboard.html:654): the raw code of
    the key is gone from the tooltip once the strings are loaded."""
    for code, title in EXPECTED_OFF_TITLE.items():
        span = render_span(code, en_strings())
        assert title in span, f"{code}: {span}"


def test_opencode_status_probe_answers_the_reason_codes_without_the_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The probe reads the flag, then PATH, then the registry, and answers the code the title
    shows. PATH is a patched lookup and the template a literal dict: nothing is exec'd."""
    store = InMemoryBoardStore()

    def refuse_path(name: str) -> str:
        raise AssertionError("the probe read PATH while the flag was off")

    store.update_hermes_config(None, features_json='{"opencode_engine": {"enabled": false}}')
    monkeypatch.setattr("shutil.which", refuse_path)
    assert opencode_source_status(store) == REASON_ENGINE_DISABLED

    store.update_hermes_config(None, features_json='{"opencode_engine": {"enabled": true}}')
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert opencode_source_status(store) == REASON_BINARY_NOT_INSTALLED

    monkeypatch.setattr("shutil.which", lambda name: f"/usr/local/bin/{name}")
    monkeypatch.setattr("ahawr_runner.dashboard.available_templates", lambda **_kwargs: [])
    assert opencode_source_status(store) == REASON_PROVIDER_MISSING

    # shortcut: a literal template instead of the registry, upgrade if the probe reads a store
    monkeypatch.setattr(
        "ahawr_runner.dashboard.available_templates",
        lambda **_kwargs: [
            {
                "name": "opencode",
                "engine": "cli",
                "model": "{model}",
                "base_url_from": "provider.base_url",
            }
        ],
    )
    assert opencode_source_status(store) == "ok"


def test_opencode_status_probe_never_execs_the_binary_on_a_fake_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The probe only looks PATH up and reads the registry: the ``opencode`` entry is a fake path
    that does not exist, every subprocess call is refused, and the answer is still ``ok``."""
    store = InMemoryBoardStore()
    store.update_hermes_config(None, features_json='{"opencode_engine": {"enabled": true}}')
    # shortcut: a fake path, upgrade if the probe ever execs the binary
    fake_binary = Path("/tmp/ahawr-fake-bin/opencode")

    def refuse_exec(*args: Any, **kwargs: Any) -> None:
        raise AssertionError(f"the probe executed a command: {args!r}")

    monkeypatch.setattr("shutil.which", lambda name: str(fake_binary))
    monkeypatch.setattr("subprocess.run", refuse_exec)
    monkeypatch.setattr("subprocess.Popen", refuse_exec)
    monkeypatch.setattr(
        "ahawr_runner.dashboard.available_templates",
        lambda **_kwargs: [
            {
                "name": "opencode",
                "engine": "cli",
                "model": "{model}",
                "base_url_from": "provider.base_url",
            }
        ],
    )
    assert opencode_source_status(store) == "ok"
    assert not fake_binary.exists(), fake_binary


def test_opencode_status_off_label_falls_back_when_the_i18n_keys_are_missing() -> None:
    """Without the guardStrings of the page the builder keeps the client name and the state
    words: "OpenCode: ok" and "OpenCode: not connected", so an untranslated client still reads."""
    ok_span = render_span("ok", None)
    assert 'aria-label="OpenCode: ok"' in ok_span, ok_span
    off_span = render_span(REASON_PROVIDER_MISSING, None)
    assert 'title="OpenCode: not connected: provider_missing"' in off_span, off_span
