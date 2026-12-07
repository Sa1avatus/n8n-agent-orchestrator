"""Strict parsing of the optional per-project `ui` block in qa/projects.yaml.

Every case here goes through load_profiles with real YAML text written to a temp file,
so the parser itself is the thing under test, not a hand-built dict.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ahawr_runner import qa_runner
from ahawr_runner.qa_regression import Profile, ProfileError, RegressionCommand, load_profiles

PROJECT_HEAD = """\
projects:
  - name: mi-find-tracker
    working_directory: /d/claudeprojects/mi-find-tracker
    regression:
      - name: pytest
        command: python -m pytest -q --no-cov
    baseline: qa/baselines/mi-find-tracker.json
"""

GOOD_UI = """\
    ui:
      start_command: ["python", "-m", "uvicorn", "app:app", "--port", "{port}"]
      env:
        MIFIND_DATA_DIR: "{data_dir}"
        MIFIND_PORT: "{port}"
        MIFIND_LOG_LEVEL: "info"
      port_env: MIFIND_PORT
      health_path: /healthz
      ready_timeout_seconds: 20
      scenarios_dir: mi-find-tracker
"""


def _profiles(tmp_path: Path, ui_block: str) -> list[Profile]:
    path = tmp_path / "projects.yaml"
    path.write_text(PROJECT_HEAD + ui_block, encoding="utf-8")
    return load_profiles(path)


def test_good_ui_block_is_parsed(tmp_path: Path) -> None:
    ui = _profiles(tmp_path, GOOD_UI)[0].ui
    assert ui is not None
    assert ui.start_command == ("python", "-m", "uvicorn", "app:app", "--port", "{port}")
    assert ui.env == {
        "MIFIND_DATA_DIR": "{data_dir}",
        "MIFIND_PORT": "{port}",
        "MIFIND_LOG_LEVEL": "info",
    }
    assert ui.port_env == "MIFIND_PORT"
    assert ui.health_path == "/healthz"
    assert ui.ready_timeout_seconds == 20
    assert ui.scenarios_dir == "mi-find-tracker"


def test_unknown_ui_key_is_rejected(tmp_path: Path) -> None:
    block = GOOD_UI.replace("      port_env: MIFIND_PORT\n", "      browser: chromium\n")
    with pytest.raises(ProfileError, match="unknown keys") as caught:
        _profiles(tmp_path, block)
    assert "browser" in str(caught.value)


def test_shell_string_start_command_is_rejected(tmp_path: Path) -> None:
    block = GOOD_UI.replace(
        '      start_command: ["python", "-m", "uvicorn", "app:app", "--port", "{port}"]',
        '      start_command: "python -m uvicorn app:app --port {port}"',
    )
    with pytest.raises(ProfileError, match="start_command must be a non-empty list") as caught:
        _profiles(tmp_path, block)
    assert "shell string" in str(caught.value)


@pytest.mark.parametrize("seconds", [0, 0.5, 6000], ids=["zero", "below-min", "above-max"])
def test_ready_timeout_out_of_bounds_is_rejected(tmp_path: Path, seconds: float) -> None:
    block = GOOD_UI.replace("ready_timeout_seconds: 20", f"ready_timeout_seconds: {seconds}")
    with pytest.raises(ProfileError, match="ready_timeout_seconds must be between") as caught:
        _profiles(tmp_path, block)
    assert str(seconds) in str(caught.value)


def test_ready_timeout_must_be_a_number(tmp_path: Path) -> None:
    block = GOOD_UI.replace("ready_timeout_seconds: 20", 'ready_timeout_seconds: "20"')
    with pytest.raises(ProfileError, match="ready_timeout_seconds must be a number"):
        _profiles(tmp_path, block)


def test_env_placeholder_outside_port_and_data_dir_is_rejected(tmp_path: Path) -> None:
    block = GOOD_UI.replace('MIFIND_DATA_DIR: "{data_dir}"', 'MIFIND_DATA_DIR: "{home}"')
    with pytest.raises(ProfileError, match="unknown placeholder") as caught:
        _profiles(tmp_path, block)
    assert "home" in str(caught.value)


@pytest.mark.parametrize(
    "scenarios_dir",
    ["../evil", "mi-find-tracker/../other", "/etc/scenarios", "D:/scenarios"],
    ids=["parent", "middle", "absolute", "drive"],
)
def test_scenarios_dir_must_be_relative_without_dotdot(tmp_path: Path, scenarios_dir: str) -> None:
    block = GOOD_UI.replace("scenarios_dir: mi-find-tracker", f"scenarios_dir: {scenarios_dir}")
    with pytest.raises(ProfileError, match="scenarios_dir must be relative"):
        _profiles(tmp_path, block)


def test_health_path_must_start_with_slash(tmp_path: Path) -> None:
    block = GOOD_UI.replace("health_path: /healthz", "health_path: healthz")
    with pytest.raises(ProfileError, match="health_path must start with"):
        _profiles(tmp_path, block)


def test_port_env_must_be_a_variable_name(tmp_path: Path) -> None:
    block = GOOD_UI.replace("port_env: MIFIND_PORT", "port_env: MIFIND-PORT")
    with pytest.raises(ProfileError, match="port_env must be a variable name"):
        _profiles(tmp_path, block)


def test_profile_without_ui_is_unchanged(tmp_path: Path) -> None:
    profile = _profiles(tmp_path, "")[0]
    assert profile.ui is None
    assert profile == Profile(
        name="mi-find-tracker",
        working_directory="/d/claudeprojects/mi-find-tracker",
        regression=(RegressionCommand(name="pytest", command="python -m pytest -q --no-cov"),),
        baseline="qa/baselines/mi-find-tracker.json",
    )


PROJECTS_FILE = Path(__file__).resolve().parents[1] / "qa" / "projects.yaml"
MI_FIND_TRACKER = "mi-find-tracker"
AUDIO_TRANSLATION = "audio-translation"
RUNNER_API = "ahawr-runner-api"
# Every page text the mi-find-tracker scenarios assert, quoted from the project source:
# index.html:14 the h1, index.html:36 the "Точки" heading, index.html:39-41 the Google Maps link,
# app.js:197 the empty-state status line written when the point list is empty. The Google note is
# quoted from the project's own tests (test_page.py:30, test_tiles.py:57), which assert it is
# absent when no key is set: the app has no such note, so it can only be asserted as absent.
SOURCE_PAGE_TEXTS = frozenset(
    {
        "Последние координаты устройства",
        "Точки",
        "Открыть в Google Картах",
        "Точек за выбранный период нет.",
        "Google Карты не подключены",
    }
)
# The variables the dashboard never needs: a profile that sets one of them would carry a secret.
SECRET_ENV_NAMES = frozenset(
    {"GOOGLE_MAPS_API_KEY", "ACCESS_TOKEN", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"}
)


def _profile(name: str) -> Profile:
    """One profile of the shipped qa/projects.yaml, by name."""
    for profile in load_profiles(PROJECTS_FILE):
        if profile.name == name:
            return profile
    raise AssertionError(f"{name} is not in {PROJECTS_FILE}")


def test_mi_find_tracker_profile_is_parsed_next_to_the_runner_profile() -> None:
    names = [profile.name for profile in load_profiles(PROJECTS_FILE)]
    assert names == ["ahawr-runner", MI_FIND_TRACKER, AUDIO_TRANSLATION, RUNNER_API]


def test_mi_find_tracker_ui_block_validates_against_the_documented_start() -> None:
    ui = _profile(MI_FIND_TRACKER).ui
    assert ui is not None
    # README.md:28 "Without Docker (development): ... PYTHONPATH=src python -m mifind"
    assert ui.start_command == ("python", "-m", "mifind")
    assert ui.port_env == "HOST_PORT"
    assert ui.health_path == "/health"
    assert 1 <= ui.ready_timeout_seconds <= 300
    assert ui.scenarios_dir == MI_FIND_TRACKER


def test_mi_find_tracker_ui_env_is_offline_and_free_of_secrets() -> None:
    ui = _profile(MI_FIND_TRACKER).ui
    assert ui is not None
    assert not SECRET_ENV_NAMES & set(ui.env)
    assert "GOOGLE_MAPS_API_KEY" not in PROJECTS_FILE.read_text(encoding="utf-8")
    # .env.example:30-31: LOCATE_ENABLED=false and POLL_SECONDS clamped to its 30 s floor.
    assert ui.env["LOCATE_ENABLED"] == "false"
    assert ui.env["POLL_SECONDS"] == "30"
    assert ui.env["BIND_ADDRESS"] == "127.0.0.1"
    # The poll cycle reads the curl dumps before any request (client.py:109-121), so a path
    # that does not exist inside the throwaway data dir is what keeps Xiaomi out of the loop.
    assert ui.env["CURL_STATUS_FILE"].startswith("{data_dir}")
    assert ui.env["CURL_LOCATE_FILE"].startswith("{data_dir}")
    assert ui.env["DB_PATH"].startswith("{data_dir}")


def test_mi_find_tracker_scenarios_target_the_app_and_parse() -> None:
    scenarios = qa_runner.load_project_scenarios(MI_FIND_TRACKER)
    assert len(scenarios) == 4, [scenario.name for scenario in scenarios]
    for scenario in scenarios:
        assert scenario.target == "app", scenario.name
        assert scenario.steps, scenario.name
        for step in scenario.steps:
            texts = step.expect.text_visible + step.expect.text_absent
            for text in texts:
                reason = f"{scenario.name}: {text!r} is not in the app source"
                assert text in SOURCE_PAGE_TEXTS, reason


def test_mi_find_tracker_scenarios_cover_health_status_and_the_narrow_dark_page() -> None:
    scenario_dir = qa_runner.SCENARIO_DIR / MI_FIND_TRACKER
    paths = sorted(scenario_dir.glob("*.yaml"))
    assert len(paths) == 4
    for path in paths:
        scenario = qa_runner.load_scenario(path)
        actions = {step.action for step in scenario.steps}
        if "health" in path.name:
            assert "api_get" in actions and "open" in actions, path.name
        if "375" in path.name:
            assert "viewport" in actions, path.name
            assert "color_scheme" in actions, path.name


def test_audio_translation_profile_is_parsed_with_the_demo_dashboard_start() -> None:
    ui = _profile(AUDIO_TRANSLATION).ui
    assert ui is not None
    # audio-translation/qa/profile.yaml: scripts/run_dashboard_demo.py starts the demo
    # dashboard on 127.0.0.1 and answers /healthz.
    assert ui.start_command == ("python", "scripts/run_dashboard_demo.py")
    assert ui.port_env == "DUB_DASHBOARD_PORT"
    assert ui.health_path == "/healthz"
    assert 1 <= ui.ready_timeout_seconds <= 300
    assert ui.scenarios_dir == AUDIO_TRANSLATION


def test_audio_translation_ui_env_runs_the_demo_and_carries_no_secret() -> None:
    ui = _profile(AUDIO_TRANSLATION).ui
    assert ui is not None
    assert not SECRET_ENV_NAMES & set(ui.env)
    assert ui.env["DASHBOARD_DEMO"] == "1"
    # the demo SQLite file lives in the runner's throwaway data dir, not in the project registry
    assert ui.env["DASHBOARD_DEMO_DB_PATH"].startswith("{data_dir}")
    assert ui.env["DUB_DASHBOARD_PORT"] == "{port}"


def test_runner_api_ui_block_matches_the_runner_process_and_its_health_route() -> None:
    ui = _profile(RUNNER_API).ui
    assert ui is not None
    # __main__.py:18 "uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")",
    # the only start of the runner API; {port} is substituted by qa_app.py:73.
    assert ui.start_command == (
        "python",
        "-m",
        "ahawr_runner",
        "--host",
        "127.0.0.1",
        "--port",
        "{port}",
    )
    assert ui.port_env == "RUNNER_PORT"
    # api.py:610 "@app.get("/health")" answers {"status": "ok", ...} with no auth dependency.
    assert ui.health_path == "/health"
    assert 1 <= ui.ready_timeout_seconds <= 300
    # qa_runner.py:89 SCENARIO_DIR is the base of a relative scenarios_dir, so "." names the
    # shared qa/scenarios folder the runner scenarios already live in.
    assert (qa_runner.SCENARIO_DIR / ui.scenarios_dir) == qa_runner.SCENARIO_DIR


def test_runner_api_ui_env_needs_no_secret_and_no_external_service() -> None:
    ui = _profile(RUNNER_API).ui
    assert ui is not None
    assert not SECRET_ENV_NAMES & set(ui.env)
    assert "CLAUDE_RUNNER_BOARD_DSN" not in PROJECTS_FILE.read_text(encoding="utf-8")
    # the run stores of api.py:522-526 land in the throwaway dir qa_app.py:71-72 makes, not in
    # the live container's /data (config.py:966 default of CLAUDE_RUNNER_DATA_DIR).
    assert ui.env["CLAUDE_RUNNER_DATA_DIR"].startswith("{data_dir}")
    assert ui.env["PYTHONPATH"] == "src"
    for value in ui.env.values():
        assert not any(word in value.lower() for word in ("docker", "gpu", "http://", "https://"))


def test_runner_api_regression_commands_are_the_claude_md_check_commands() -> None:
    commands = {command.name: command.command for command in _profile(RUNNER_API).regression}
    assert commands == {
        "pytest": "python -m pytest -q --no-cov",
        "node": "node --test tests/*.test.js",
        "ruff": "python -m ruff check src tests",
        "mypy": "python -m mypy src",
    }


def test_audio_translation_regression_commands_are_the_project_offline_checks() -> None:
    commands = {command.name: command.command for command in _profile(AUDIO_TRANSLATION).regression}
    assert sorted(commands) == ["dashboard-tests", "lint", "type-check", "ui-tests"]
    assert commands["dashboard-tests"].startswith("python -m pytest tests/test_dashboard")
    assert commands["ui-tests"] == "node --test tests/ui/*.test.js"
    assert commands["type-check"] == "mypy --strict services/dub-dashboard/app"
