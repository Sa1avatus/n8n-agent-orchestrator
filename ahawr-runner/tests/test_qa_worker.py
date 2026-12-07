from __future__ import annotations

import importlib.util
import json
import logging
import os
import shlex
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest

from ahawr_runner import qa_agent_run, qa_app, qa_regression, qa_runner, qa_smoke, qa_worker
from ahawr_runner.guard_heartbeat import TIME_FORMAT
from ahawr_runner.qa_requests import QA_UI_FILE_PATTERN
from ahawr_runner.qa_stack import QaStack, QaStackError

OPS_DIR = Path(__file__).resolve().parents[1].parent / "data-tables" / "ops"
PATCH_FILE = OPS_DIR / "qa_workflow_patch.py"
SCENARIO = "qa"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _git(folder: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.com",
         "-c", "commit.gpgsign=false", *args],
        cwd=folder,
        check=True,
        capture_output=True,
    )


def _repo_with_commit(folder: Path, files: dict[str, str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    _git(folder, "init", "-q")
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "-m", "init")


def _patch_heartbeat(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.setattr(qa_worker, "_heartbeat_path", lambda: path)


def test_stack_id_is_parsed_from_the_last_stderr_line() -> None:
    stderr = "\n".join(
        ["", "stack id: 1a2b3c4d", "stack id: 5e6f7a8b", "traceback omitted"]
    )
    assert qa_worker._stack_id_from_stderr(stderr) == "5e6f7a8b"


def test_stack_id_is_absent_when_nothing_was_printed() -> None:
    assert qa_worker._stack_id_from_stderr("no id here\n") is None


def test_changed_tracked_ui_file_runs_the_qa(tmp_path: Path) -> None:
    _repo_with_commit(tmp_path, {"board.js": "a", "README.md": "a"})
    (tmp_path / "board.js").write_text("b", encoding="utf-8")
    assert qa_worker.early_verdict(SCENARIO, str(tmp_path)) is None


def test_no_ui_file_changed_skips_the_qa(tmp_path: Path) -> None:
    _repo_with_commit(tmp_path, {"app.py": "a", "README.md": "a"})
    (tmp_path / "README.md").write_text("b", encoding="utf-8")
    verdict: dict[str, Any] | None = qa_worker.early_verdict(SCENARIO, str(tmp_path))
    assert verdict is not None and verdict["verdict"] == "skipped"


def test_untracked_ui_file_runs_the_qa(tmp_path: Path) -> None:
    _repo_with_commit(tmp_path, {"README.md": "a"})
    (tmp_path / "dashboard.html").write_text("<p>new</p>", encoding="utf-8")
    assert qa_worker.early_verdict(SCENARIO, str(tmp_path)) is None


def test_non_git_folder_is_blocked(tmp_path: Path) -> None:
    (tmp_path / "board.js").write_text("a", encoding="utf-8")
    verdict: dict[str, Any] | None = qa_worker.early_verdict(SCENARIO, str(tmp_path))
    assert verdict is not None and verdict["verdict"] == "blocked"


def test_missing_folder_is_blocked(tmp_path: Path) -> None:
    verdict: dict[str, Any] | None = qa_worker.early_verdict(SCENARIO, str(tmp_path / "absent"))
    assert verdict is not None and verdict["verdict"] == "blocked"


def _recording_runners(
    calls: list[str], verdict: str = "pass"
) -> dict[str, qa_worker.LayerRunner]:
    def runner(layer: str) -> qa_worker.LayerRunner:
        def run(_timeout_seconds: float) -> list[dict[str, Any]]:
            calls.append(layer)
            return [{"scenario": layer, "verdict": verdict}]

        return run

    return {layer: runner(layer) for layer in qa_worker.LAYER_TIMEOUT_SECONDS}


def test_layers_run_in_regression_api_ui_order() -> None:
    calls: list[str] = []

    verdicts = qa_worker.run_layers(["ui", "regression", "api"], _recording_runners(calls))

    assert calls == ["regression", "api", "ui"]
    assert [verdict["layer"] for verdict in verdicts] == ["regression", "api", "ui"]


def test_failed_first_layer_does_not_skip_the_others() -> None:
    calls: list[str] = []
    runners = _recording_runners(calls)
    runners["regression"] = lambda _timeout: [{"scenario": "regression", "verdict": "fail"}]

    verdicts = qa_worker.run_layers(["regression", "api", "ui"], runners)

    assert calls == ["api", "ui"]
    assert verdicts[0] == {"scenario": "regression", "verdict": "fail", "layer": "regression"}


def test_layer_over_its_timeout_gets_a_timeout_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(qa_worker.LAYER_TIMEOUT_SECONDS, "api", 0.2)
    release = threading.Event()
    calls: list[str] = []
    runners = _recording_runners(calls)

    def stuck(_timeout_seconds: float) -> list[dict[str, Any]]:
        release.wait(timeout=10)
        return []

    runners["api"] = stuck
    try:
        verdicts = qa_worker.run_layers(["api", "ui"], runners)
    finally:
        release.set()

    assert verdicts[0]["layer"] == "api" and verdicts[0]["verdict"] == "timeout"
    assert verdicts[1] == {"scenario": "ui", "verdict": "pass", "layer": "ui"}
    assert calls == ["ui"]


def test_layer_that_raises_gets_an_error_verdict_with_the_reason() -> None:
    calls: list[str] = []
    runners = _recording_runners(calls)

    def broken(_timeout_seconds: float) -> list[dict[str, Any]]:
        raise RuntimeError("regression tool crashed")

    runners["regression"] = broken

    verdicts = qa_worker.run_layers(["regression", "api"], runners)

    assert verdicts[0]["layer"] == "regression" and verdicts[0]["verdict"] == "error"
    assert verdicts[0]["failed_reason"] == "RuntimeError: regression tool crashed"
    assert calls == ["api"]


def test_outer_bound_gives_timeout_to_layers_not_started(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qa_worker, "RUN_TIMEOUT_SECONDS", 0.2)
    calls: list[str] = []
    runners = _recording_runners(calls)

    def slow(_timeout_seconds: float) -> list[dict[str, Any]]:
        time.sleep(0.3)
        return [{"scenario": "regression", "verdict": "pass"}]

    runners["regression"] = slow

    verdicts = qa_worker.run_layers(["regression", "api"], runners)

    assert [verdict["verdict"] for verdict in verdicts] == ["timeout", "timeout"]
    assert verdicts[1]["failed_reason"] == "request outer bound reached"
    assert calls == []


def test_unknown_layer_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown QA layer"):
        qa_worker.run_layers(["perf"], {})


def test_smoke_is_skipped_when_the_module_is_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)
    assert qa_worker.smoke_enabled({"smoke": True}) is False


def test_smoke_needs_the_option_and_the_module(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: object())
    assert qa_worker.smoke_enabled({"smoke": True}) is True
    assert qa_worker.smoke_enabled({"smoke": False}) is False
    assert qa_worker.smoke_enabled({}) is False


def test_host_path_is_mapped_through_config_path_map(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_RUNNER_PATH_MAP", r"D:\n8n=/mapped")
    mapped = qa_worker.container_path(r"D:\n8n\workspace\board.js")
    assert Path(mapped) == Path("/mapped/workspace/board.js")


def test_worker_uses_the_shared_ui_pattern_and_the_patch_has_none() -> None:
    # the UI file decision moved to the host worker; the workflow patch only asks and waits
    patch = _load("qa_workflow_patch", PATCH_FILE)
    assert qa_worker.UI_FILE_RE.pattern == QA_UI_FILE_PATTERN
    assert not hasattr(patch, "UI_PATTERN_SRC")


POSIX_ONLY = pytest.mark.skipif(
    os.name == "nt" or not Path("/proc").is_dir(),
    reason="needs POSIX process groups (killpg) and /proc to see a process tree",
)

STUCK_QA_BODY = """\
import os
import subprocess
import sys
import time

child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"],
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
with open("qa_child.pid", "w", encoding="utf-8") as f:
    f.write(str(child.pid))
with open("qa_parent.pid", "w", encoding="utf-8") as f:
    f.write(str(os.getpid()))
print("stack id: 0a1b2c3d", file=sys.stderr, flush=True)
time.sleep(60)
"""

FAILING_QA_BODY = """\
import sys

print("stack id: 1b2c3d4e", file=sys.stderr, flush=True)
sys.exit(3)
"""


def _fake_qa_run(monkeypatch: pytest.MonkeyPatch, folder: Path, body: str) -> None:
    # only the qa child is replaced: git calls in the same test still run for real
    script = folder / "fake_qa.py"
    script.write_text(body, encoding="utf-8")
    real_popen = subprocess.Popen

    def popen(args: Any, **kwargs: Any) -> subprocess.Popen[str]:
        command = " ".join(str(arg) for arg in args)
        if "ahawr_runner.qa" in command:
            return real_popen([sys.executable, str(script)], cwd=folder, **kwargs)
        return real_popen(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)


def _alive(pid: int) -> bool:
    # a zombie counts as gone: it has been killed and only waits to be reaped
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


def _wait_gone(pid: int, timeout: float = 5) -> bool:
    deadline = time.monotonic() + timeout
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    return not _alive(pid)


@POSIX_ONLY
def test_timed_out_qa_run_kills_the_process_and_its_child(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(qa_worker, "RUN_TIMEOUT_SECONDS", 2)
    monkeypatch.setattr(qa_worker, "stack_from_id", lambda stack_id: stack_id)
    monkeypatch.setattr(qa_worker, "stack_down", lambda _stack: None)
    _fake_qa_run(monkeypatch, tmp_path, STUCK_QA_BODY)

    verdicts, error = qa_worker._execute({"working_directory": ""})

    assert verdicts == [] and error == "run printed no JSON verdicts"
    parent = int((tmp_path / "qa_parent.pid").read_text(encoding="utf-8"))
    child = int((tmp_path / "qa_child.pid").read_text(encoding="utf-8"))
    assert _wait_gone(parent), "qa process survived the timeout"
    assert _wait_gone(child), "child of the qa process survived the timeout"


def test_failed_qa_run_still_tears_the_stack_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    torn_down: list[str] = []
    monkeypatch.setattr(qa_worker, "stack_from_id", lambda stack_id: stack_id)
    monkeypatch.setattr(qa_worker, "stack_down", torn_down.append)
    _fake_qa_run(monkeypatch, tmp_path, FAILING_QA_BODY)

    verdicts, error = qa_worker._execute({"working_directory": ""})

    assert verdicts == [] and error == "run printed no JSON verdicts"
    assert torn_down == ["1b2c3d4e"]


def test_ui_layer_tears_down_the_stack_from_stderr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    torn_down: list[str] = []
    monkeypatch.setattr(qa_worker, "stack_from_id", lambda stack_id: stack_id)
    monkeypatch.setattr(qa_worker, "stack_down", torn_down.append)
    _fake_qa_run(monkeypatch, tmp_path, FAILING_QA_BODY)

    runner = qa_worker._layer_runners({"working_directory": ""})["ui"]
    runner(30)

    assert torn_down == ["1b2c3d4e"]


def test_ui_layer_skips_and_tears_down_no_stack_when_no_ui_file_changed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    torn_down: list[str] = []
    monkeypatch.setattr(qa_worker, "stack_from_id", lambda stack_id: stack_id)
    monkeypatch.setattr(qa_worker, "stack_down", torn_down.append)
    _repo_with_commit(tmp_path, {"app.py": "a", "README.md": "a"})
    (tmp_path / "README.md").write_text("b", encoding="utf-8")

    runner = qa_worker._layer_runners({"working_directory": str(tmp_path)})["ui"]
    verdicts = runner(30)

    assert len(verdicts) == 1 and verdicts[0]["verdict"] == "skipped"
    assert torn_down == []


# --- the ui layer driven by the project app (options.project_apps) ---

APP_PORT_ENV = "QA_APP_PORT"
APP_HEALTH_PATH = "/healthz"
APP_READY_SECONDS = 15
APP_NEVER_READY_SECONDS = 2
UI_PROJECT = "fake-project"
MISSING_APP_BINARY = "no-such-project-app-xyz"

APP_SERVER_BODY = """\
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

port = int(os.environ[sys.argv[1]])
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
with open("app_child.pid", "w", encoding="utf-8") as handle:
    handle.write(str(child.pid))

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"app ok")

    def log_message(self, format, *args):
        pass

HTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""

NEVER_READY_BODY = (
    "import os, time; open('app_pid.txt', 'w').write(str(os.getpid())); time.sleep(600)"
)

UI_CHILD_BODY = """\
import json
import sys

print("stack id: 1b2c3d4e", file=sys.stderr, flush=True)
print(json.dumps([
    {"scenario": "board-qa", "verdict": "pass", "screenshots": ["qa-run/Screen.png"]},
    {"scenario": "board-ru", "verdict": "skipped", "reason": "ru language not seeded"},
]))
"""

# the ui verdicts of the qa child path, recorded from the fake child before the project-app
# wiring existed; the flag-off path must post exactly these bytes
UI_CHILD_BYTES = (
    b'[{"scenario": "board-qa", "verdict": "pass", "screenshots": ["qa-run/Screen.png"]}, '
    b'{"scenario": "board-ru", "verdict": "skipped", "reason": "ru language not seeded"}]'
)


def _ui_repo(tmp_path: Path) -> str:
    """A git repo in tmp_path with a changed html file, as the request working directory."""
    _repo_with_commit(tmp_path, {"index.html": "a"})
    (tmp_path / "index.html").write_text("b", encoding="utf-8")
    return str(tmp_path)


def _patch_projects(
    monkeypatch: pytest.MonkeyPatch,
    working_directory: str,
    start_command: list[str] | None,
    *,
    ready_seconds: int = APP_READY_SECONDS,
) -> None:
    """The project profile matched for working_directory, with or without its ui block."""
    ui = (
        qa_regression.UiConfig(
            start_command=tuple(start_command),
            env={},
            port_env=APP_PORT_ENV,
            health_path=APP_HEALTH_PATH,
            ready_timeout_seconds=ready_seconds,
            scenarios_dir=UI_PROJECT,
        )
        if start_command is not None
        else None
    )
    profile = qa_regression.Profile(
        name=UI_PROJECT,
        working_directory=working_directory,
        regression=(),
        baseline="qa/baselines/fake-project.json",
        ui=ui,
    )
    # shortcut: qa/projects.yaml is read with PyYAML, which is not installed on this host,
    # so the loader is stubbed with the Profile object the YAML of the same block would build.
    monkeypatch.setattr(qa_regression, "load_profiles", lambda _path: [profile])


def _patch_scenarios(monkeypatch: pytest.MonkeyPatch, names: list[str]) -> None:
    """The scenarios of qa/scenarios/<project>/, targeted at the app handle."""
    scenarios = [
        qa_runner.Scenario(
            name=name, tags=("ui",), fixture="default", steps=(), target=qa_runner.APP_TARGET
        )
        for name in names
    ]

    def loader(scenarios_dir: str) -> list[qa_runner.Scenario]:
        if scenarios_dir != UI_PROJECT:
            raise ValueError(f"scenarios dir {scenarios_dir!r} is not {UI_PROJECT!r}")
        if not scenarios:
            raise ValueError("no scenario files (*.yaml) in qa/scenarios/")
        return scenarios

    # shortcut: the Scenario objects stand in for the YAML files, unparseable without PyYAML
    monkeypatch.setattr(qa_runner, "load_project_scenarios", loader)


def _record_app_down(monkeypatch: pytest.MonkeyPatch) -> list[qa_app.AppHandle]:
    downs: list[qa_app.AppHandle] = []
    real_down = qa_app.app_down

    def down(handle: qa_app.AppHandle) -> None:
        downs.append(handle)
        real_down(handle)

    monkeypatch.setattr(qa_app, "app_down", down)
    return downs


def _record_scenario_runs(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_run(scenario: qa_runner.Scenario, **kwargs: Any) -> dict[str, Any]:
        calls.append(
            {"name": scenario.name, "max_minutes": kwargs["max_minutes"], "app": kwargs["app"]}
        )
        return qa_runner.build_verdict(scenario=scenario.name)

    monkeypatch.setattr(qa_runner, "run_browser_scenario", fake_run)
    return calls


def _record_smoke_crawl(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    base_urls: list[str] = []

    def fake_smoke(seeds: Any, *, base_url: str, max_minutes: float) -> dict[str, Any]:
        base_urls.append(base_url)
        return {"scenario": "smoke", "verdict": "pass"}

    monkeypatch.setattr(qa_smoke, "run_smoke", fake_smoke)
    # shortcut: the crawl itself is stubbed here, so the seed file (PyYAML, not installed
    # on this host) is never parsed; the recorded call is only the base_url.
    monkeypatch.setattr(qa_smoke, "load_seeds", lambda: ())
    return base_urls


def _ui_layer_runner(working_directory: str, **options: Any) -> qa_worker.LayerRunner:
    """The ui layer runner of a request with the given options."""
    return qa_worker._layer_runners(
        {"working_directory": working_directory, "options": options}
    )["ui"]


def test_ui_layer_flag_off_posts_the_verdict_bytes_recorded_before_the_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    torn_down: list[str] = []
    monkeypatch.setattr(qa_worker, "stack_from_id", lambda stack_id: stack_id)
    monkeypatch.setattr(qa_worker, "stack_down", torn_down.append)
    working_directory = _ui_repo(tmp_path)
    _patch_projects(
        monkeypatch,
        working_directory,
        [sys.executable, str(tmp_path / "fake_app.py"), APP_PORT_ENV],
    )
    _fake_qa_run(monkeypatch, tmp_path, UI_CHILD_BODY)
    app_downs = _record_app_down(monkeypatch)

    verdicts = _ui_layer_runner(working_directory, project_apps=False, smoke=True)(30)

    assert json.dumps(verdicts).encode("utf-8") == UI_CHILD_BYTES
    assert torn_down == ["1b2c3d4e"]
    assert app_downs == []


def test_ui_layer_app_path_runs_the_project_scenarios_and_stops_the_app(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    torn_down: list[str] = []
    monkeypatch.setattr(qa_worker, "stack_from_id", lambda stack_id: stack_id)
    monkeypatch.setattr(qa_worker, "stack_down", torn_down.append)
    working_directory = _ui_repo(tmp_path)
    server = tmp_path / "fake_app.py"
    server.write_text(APP_SERVER_BODY, encoding="utf-8")
    _patch_projects(
        monkeypatch,
        working_directory,
        [sys.executable, str(server), APP_PORT_ENV],
    )
    _patch_scenarios(monkeypatch, ["app-page"])
    _fake_qa_run(monkeypatch, tmp_path, UI_CHILD_BODY)
    app_downs = _record_app_down(monkeypatch)
    runs = _record_scenario_runs(monkeypatch)

    verdicts = _ui_layer_runner(working_directory, project_apps=True)(30)

    assert [run["name"] for run in runs] == ["app-page"]
    assert len(app_downs) == 1
    assert runs[0]["app"] is app_downs[0]
    assert 0.0 < runs[0]["max_minutes"] <= qa_worker.UI_TIMEOUT_MINUTES
    assert all(verdict["verdict"] == "pass" for verdict in verdicts)
    assert app_downs[0].process.returncode is not None
    assert not app_downs[0].data_dir.exists()
    assert torn_down == []
    if os.name != "nt":
        # the app child the fake server spawned dies with the app process tree
        child_pid = int((tmp_path / "app_child.pid").read_text(encoding="utf-8"))
        assert _wait_gone(child_pid), "the app child survived app_down"


def test_ui_layer_smoke_crawls_the_app_base_url_only_when_smoke_is_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    working_directory = _ui_repo(tmp_path)
    server = tmp_path / "fake_app.py"
    server.write_text(APP_SERVER_BODY, encoding="utf-8")
    _patch_projects(
        monkeypatch,
        working_directory,
        [sys.executable, str(server), APP_PORT_ENV],
    )
    _patch_scenarios(monkeypatch, ["app-page"])
    _fake_qa_run(monkeypatch, tmp_path, UI_CHILD_BODY)
    app_downs = _record_app_down(monkeypatch)
    _record_scenario_runs(monkeypatch)
    crawled = _record_smoke_crawl(monkeypatch)

    without_smoke = _ui_layer_runner(working_directory, project_apps=True)(30)
    with_smoke = _ui_layer_runner(working_directory, project_apps=True, smoke=True)(30)

    assert crawled == [app_downs[-1].base_url]
    assert [verdict["scenario"] for verdict in without_smoke] == ["app-page"]
    assert [verdict["scenario"] for verdict in with_smoke] == [
        "app-page",
        "smoke",
    ]


def test_ui_layer_profile_without_ui_block_keeps_the_qa_child_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    torn_down: list[str] = []
    monkeypatch.setattr(qa_worker, "stack_from_id", lambda stack_id: stack_id)
    monkeypatch.setattr(qa_worker, "stack_down", torn_down.append)
    working_directory = _ui_repo(tmp_path)
    _patch_projects(monkeypatch, working_directory, None)
    _fake_qa_run(monkeypatch, tmp_path, UI_CHILD_BODY)
    app_downs = _record_app_down(monkeypatch)

    verdicts = _ui_layer_runner(working_directory, project_apps=True, smoke=True)(30)

    assert json.dumps(verdicts).encode("utf-8") == UI_CHILD_BYTES
    assert torn_down == ["1b2c3d4e"]
    assert app_downs == []


def test_ui_layer_missing_app_binary_is_blocked_and_runs_no_scenarios(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    working_directory = _ui_repo(tmp_path)
    _patch_projects(monkeypatch, working_directory, [MISSING_APP_BINARY])
    _patch_scenarios(monkeypatch, ["app-page"])
    _fake_qa_run(monkeypatch, tmp_path, UI_CHILD_BODY)
    app_downs = _record_app_down(monkeypatch)
    runs = _record_scenario_runs(monkeypatch)

    verdicts = _ui_layer_runner(working_directory, project_apps=True)(30)

    assert len(verdicts) == 1 and verdicts[0]["verdict"] == "blocked"
    assert MISSING_APP_BINARY in verdicts[0]["blocked_reason"]
    assert runs == []
    assert app_downs == []


def test_ui_layer_app_never_healthy_is_blocked_and_leaves_no_app_up(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    working_directory = _ui_repo(tmp_path)
    _patch_projects(
        monkeypatch,
        working_directory,
        [sys.executable, "-c", NEVER_READY_BODY],
        ready_seconds=APP_NEVER_READY_SECONDS,
    )
    _patch_scenarios(monkeypatch, ["app-page"])
    _fake_qa_run(monkeypatch, tmp_path, UI_CHILD_BODY)
    app_downs = _record_app_down(monkeypatch)
    runs = _record_scenario_runs(monkeypatch)

    verdicts = _ui_layer_runner(working_directory, project_apps=True)(30)

    assert len(verdicts) == 1 and verdicts[0]["verdict"] == "blocked"
    assert "not healthy after" in verdicts[0]["blocked_reason"]
    assert runs == []
    # app_up cleaned up the process it started before raising
    assert len(app_downs) == 1
    assert not app_downs[0].data_dir.exists()


def test_ui_layer_scenario_without_playwright_is_blocked_with_the_hint(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    working_directory = _ui_repo(tmp_path)
    server = tmp_path / "fake_app.py"
    server.write_text(APP_SERVER_BODY, encoding="utf-8")
    _patch_projects(
        monkeypatch,
        working_directory,
        [sys.executable, str(server), APP_PORT_ENV],
    )
    _patch_scenarios(monkeypatch, ["app-page"])
    _fake_qa_run(monkeypatch, tmp_path, UI_CHILD_BODY)
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    app_downs = _record_app_down(monkeypatch)

    verdicts = _ui_layer_runner(working_directory, project_apps=True)(30)

    assert len(verdicts) == 1 and verdicts[0]["verdict"] == "blocked"
    assert verdicts[0]["blocked_reason"] == qa_runner.PLAYWRIGHT_HINT
    assert len(app_downs) == 1


def test_ui_layer_without_project_scenario_files_is_blocked_and_stops_the_app(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    working_directory = _ui_repo(tmp_path)
    server = tmp_path / "fake_app.py"
    server.write_text(APP_SERVER_BODY, encoding="utf-8")
    _patch_projects(
        monkeypatch,
        working_directory,
        [sys.executable, str(server), APP_PORT_ENV],
    )
    _patch_scenarios(monkeypatch, [])
    _fake_qa_run(monkeypatch, tmp_path, UI_CHILD_BODY)
    app_downs = _record_app_down(monkeypatch)

    verdicts = _ui_layer_runner(working_directory, project_apps=True)(30)

    assert len(verdicts) == 1 and verdicts[0]["verdict"] == "blocked"
    assert "no scenario files" in verdicts[0]["blocked_reason"]
    assert len(app_downs) == 1
    assert app_downs[0].process.returncode is not None


def test_ui_layer_stops_the_app_when_a_scenario_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    working_directory = _ui_repo(tmp_path)
    server = tmp_path / "fake_app.py"
    server.write_text(APP_SERVER_BODY, encoding="utf-8")
    _patch_projects(
        monkeypatch,
        working_directory,
        [sys.executable, str(server), APP_PORT_ENV],
    )
    _patch_scenarios(monkeypatch, ["app-page"])
    _fake_qa_run(monkeypatch, tmp_path, UI_CHILD_BODY)
    app_downs = _record_app_down(monkeypatch)

    def crash(scenario: qa_runner.Scenario, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("the app scenario crashed")

    monkeypatch.setattr(qa_runner, "run_browser_scenario", crash)

    with pytest.raises(RuntimeError, match="the app scenario crashed"):
        _ui_layer_runner(working_directory, project_apps=True)(30)

    assert len(app_downs) == 1
    assert app_downs[0].process.returncode is not None


def test_two_concurrent_claims_run_one_at_a_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    started = threading.Event()
    release = threading.Event()
    served: list[str] = []

    def fake_serve(request_row: dict[str, Any]) -> None:
        served.append(str(request_row["id"]))
        started.set()
        assert release.wait(timeout=10)

    monkeypatch.setattr(qa_worker, "_serve", fake_serve)
    results: list[bool] = []
    first = threading.Thread(
        target=lambda: results.append(qa_worker._serve_locked({"id": "first"}))
    )
    first.start()
    try:
        assert started.wait(timeout=10)
        assert qa_worker._serve_locked({"id": "second"}) is False
    finally:
        release.set()
        first.join(timeout=10)

    assert results == [True]
    assert served == ["first"]
    assert not qa_worker._lock_path().exists()


def _make_lock(age_seconds: float) -> Path:
    lock_path = qa_worker._lock_path()
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text("")
    stamp = time.time() - age_seconds
    os.utime(lock_path, (stamp, stamp))
    return lock_path


def test_stale_lock_of_a_killed_worker_is_removed_and_the_run_proceeds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    _make_lock(qa_worker.LOCK_STALE_SECONDS + 60)
    served: list[str] = []
    monkeypatch.setattr(qa_worker, "_serve", lambda row: served.append(str(row["id"])))

    assert qa_worker._serve_locked({"id": "after-kill"}) is True

    assert served == ["after-kill"]
    assert not qa_worker._lock_path().exists()


def test_fresh_lock_of_a_live_run_is_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    lock_path = _make_lock(60)
    monkeypatch.setattr(qa_worker, "_serve", lambda row: pytest.fail("must not run"))

    assert qa_worker._serve_locked({"id": "second"}) is False

    assert lock_path.exists()


def test_heartbeat_file_holds_name_time_and_last_action(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "heartbeat" / "qa_worker.json"
    _patch_heartbeat(monkeypatch, path)

    qa_worker._write_heartbeat("idle")

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert set(payload) == {"name", "time", "last_action"}
    assert payload["name"] == "qa_worker"
    assert payload["last_action"] == "idle"
    datetime.strptime(payload["time"], TIME_FORMAT)
    assert not path.with_suffix(".json.part").exists()


def test_regression_command_success_returns_output_and_logs_under_runs_dir(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "work"
    folder.mkdir()
    runs_dir = tmp_path / "qa-runs"
    command = shlex.join([sys.executable, "-c", "print('all good')"])

    outcome = qa_worker.run_command(command, str(folder), timeout_seconds=30, runs_dir=runs_dir)

    assert outcome.output == "all good\n"
    assert outcome.exit_code == 0
    assert not outcome.timed_out and not outcome.missing_command
    assert outcome.log_path is not None and outcome.log_path.parent == runs_dir
    assert outcome.log_path.read_text(encoding="utf-8") == "all good\n"
    assert list(folder.iterdir()) == []


def test_regression_command_failure_returns_exit_code_and_output(tmp_path: Path) -> None:
    code = "import sys; print('1 failed'); sys.exit(3)"
    command = shlex.join([sys.executable, "-c", code])

    outcome = qa_worker.run_command(
        command, str(tmp_path), timeout_seconds=30, runs_dir=tmp_path / "qa-runs"
    )

    assert outcome.exit_code == 3
    assert outcome.output == "1 failed\n"
    assert not outcome.timed_out and not outcome.missing_command


@POSIX_ONLY
def test_regression_command_timeout_kills_the_process_and_its_child(tmp_path: Path) -> None:
    command = shlex.join([sys.executable, "-c", STUCK_QA_BODY])

    outcome = qa_worker.run_command(
        command, str(tmp_path), timeout_seconds=2, runs_dir=tmp_path / "qa-runs"
    )

    assert outcome.timed_out and not outcome.missing_command
    assert outcome.log_path is not None and outcome.log_path.is_file()
    parent = int((tmp_path / "qa_parent.pid").read_text(encoding="utf-8"))
    child = int((tmp_path / "qa_child.pid").read_text(encoding="utf-8"))
    assert _wait_gone(parent), "regression command survived the timeout"
    assert _wait_gone(child), "child of the regression command survived the timeout"


def test_missing_regression_executable_is_reported_not_raised(tmp_path: Path) -> None:
    runs_dir = tmp_path / "qa-runs"

    outcome = qa_worker.run_command(
        "no-such-regression-tool --check", str(tmp_path), timeout_seconds=30, runs_dir=runs_dir
    )

    assert outcome.missing_command and outcome.exit_code is None
    assert outcome.log_path is None and not runs_dir.exists()


class _FakeResponse:
    def __init__(self, payload: dict[str, Any] | bytes = b"{}") -> None:
        if isinstance(payload, bytes):
            self._data = payload
        else:
            self._data = json.dumps(payload).encode("utf-8")

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self._data


def _fake_runner(
    monkeypatch: pytest.MonkeyPatch, error: Exception | None = None
) -> list[urllib.request.Request]:
    sent: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> _FakeResponse:
        sent.append(request)
        if error is not None:
            raise error
        return _FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return sent


def test_empty_api_key_sends_no_authorization_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(qa_worker.BEARER_ENV, "")
    sent = _fake_runner(monkeypatch)

    qa_worker.claim("req-1")

    assert len(sent) == 1 and sent[0].get_header("Authorization") is None


def test_bearer_appears_in_no_log_line_and_no_posted_verdict(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    bearer = "made-up-bearer-5d9e1c"
    heartbeat = tmp_path / "heartbeat" / "qa_worker.json"
    monkeypatch.setenv(qa_worker.BEARER_ENV, bearer)
    _patch_heartbeat(monkeypatch, heartbeat)
    monkeypatch.setattr(qa_worker, "_execute", lambda _row: (["pass"], ""))
    caplog.set_level(logging.DEBUG)

    sent = _fake_runner(monkeypatch)
    qa_worker._serve_locked({"id": "req-1"})
    claim, result = sent
    assert claim.get_header("Authorization") == f"Bearer {bearer}"
    assert json.loads(cast(bytes, result.data or b"")) == {"verdicts": ["pass"], "error": ""}

    failing = _fake_runner(monkeypatch, error=urllib.error.URLError("connection refused"))
    qa_worker._serve_locked_safely({"id": "req-2"})
    assert failing and "not reported" in caplog.text

    assert bearer not in caplog.text
    assert bearer not in heartbeat.read_text(encoding="utf-8")
    bodies = [cast(bytes, request.data or b"").decode() for request in sent + failing]
    assert all(bearer not in body for body in bodies)


def test_request_without_layers_posts_the_same_verdict_bytes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # records the verdict body the worker posted before the layers wiring; a request
    # without layers must post exactly those bytes
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    monkeypatch.setattr(qa_worker, "_run_child", lambda: (["pass", "skipped"], None, ""))
    sent = _fake_runner(monkeypatch)

    qa_worker._serve_locked({"id": "req-golden"})

    assert sent[1].data == b'{"verdicts": ["pass", "skipped"], "error": ""}'


def test_layers_regression_ui_post_one_combined_list(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    calls: list[str] = []
    monkeypatch.setattr(qa_worker, "_layer_runners", lambda _row: _recording_runners(calls))
    sent = _fake_runner(monkeypatch)

    qa_worker._serve_locked({"id": "req-layers", "layers": ["regression", "ui"]})

    body = json.loads(cast(bytes, sent[1].data or b""))
    assert body == {
        "verdicts": [
            {"scenario": "regression", "verdict": "pass", "layer": "regression"},
            {"scenario": "ui", "verdict": "pass", "layer": "ui"},
        ],
        "error": "",
    }
    assert calls == ["regression", "ui"]


# --- T013: agent layer integration tests ---

_NO_SLEEP = lambda _seconds: None  # noqa: E731


def _fake_contracts_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    root = tmp_path / "contracts"
    root.mkdir()
    monkeypatch.setattr(qa_worker, "CONTRACTS_ROOT", root)
    return root


def _write_contract(
    root: Path,
    mission_id: str,
    items: list[str],
    project: str | None = None,
) -> Path:
    contract_dir = root / mission_id
    contract_dir.mkdir(parents=True)
    lines = [f"# Board: {mission_id}", ""]
    if project is not None:
        lines.append(f"Project: {project}")
    lines.append("## Screen 1")
    lines.append("- Open: route /home")
    lines.append("- Viewport: 1280x800")
    lines.append("- Layout: cards")
    lines.append("- Reference image: ref.png")
    for i, text in enumerate(items, start=1):
        lines.append(f"- C{i}: {text}")
    lines.append("")
    (contract_dir / "contract.md").write_text("\n".join(lines), encoding="utf-8")
    (contract_dir / "ref.png").write_text("fake-png", encoding="utf-8")
    return contract_dir


def _fake_capture(monkeypatch: pytest.MonkeyPatch, manifest: list[dict[str, str]]) -> None:
    def fake_capture(
        contract: Any, _profile: qa_regression.Profile | None = None
    ) -> tuple[list[dict[str, str]], str, str]:
        return manifest, "", DASHBOARD_BASE_URL

    monkeypatch.setattr(qa_worker, "_capture_agent_screens", fake_capture)


DASHBOARD_BASE_URL = "http://127.0.0.1:1234"


class _FakeStack:
    dashboard_url = DASHBOARD_BASE_URL


def mock_stack() -> _FakeStack:
    return _FakeStack()


def _combined_urlopen(
    monkeypatch: pytest.MonkeyPatch,
    agent_payloads: list[dict[str, Any]] | None,
) -> list[urllib.request.Request]:
    """A urlopen fake that handles both QA worker API calls and agent run calls.

    Non-run requests (claim, result) get ``{}``; run-related requests consume the
    agent payloads in order.
    """
    sent: list[urllib.request.Request] = []
    run_index = [0]

    def urlopen(request: urllib.request.Request, timeout: float) -> _FakeResponse:
        sent.append(request)
        url = request.full_url
        if "/v1/runs" in url:
            if agent_payloads is None:
                raise urllib.error.URLError("unexpected agent run call")
            index = min(run_index[0], len(agent_payloads) - 1)
            run_index[0] += 1
            return _FakeResponse(json.dumps(agent_payloads[index]).encode("utf-8"))
        return _FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return sent


AGENT_ALL_PASS_TEXT = json.dumps([
    {"item": "C1", "verdict": "pass", "evidence": "run/Screen.png", "reason": ""},
    {"item": "C2", "verdict": "pass", "evidence": "run/Screen 1.png", "reason": ""},
])


def _agent_all_pass_payloads() -> list[dict[str, Any]]:
    return [
        {"run_id": "run-agent-1"},
        {"status": "completed", "output": AGENT_ALL_PASS_TEXT},
    ]


def _agent_payloads_with(final_text: str, run_id: str) -> list[dict[str, Any]]:
    return [{"run_id": run_id}, {"status": "completed", "output": final_text}]


def test_flag_off_without_layers_posts_t012_bytes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    monkeypatch.setattr(qa_worker, "_run_child", lambda: (["pass", "skipped"], None, ""))
    sent = _fake_runner(monkeypatch)

    qa_worker._serve_locked({"id": "req-golden"})

    assert sent[1].data == b'{"verdicts": ["pass", "skipped"], "error": ""}'


def test_flag_off_with_scripted_layers_has_no_agent_verdict(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    calls: list[str] = []
    monkeypatch.setattr(qa_worker, "_layer_runners", lambda _row: _recording_runners(calls))
    sent = _fake_runner(monkeypatch)

    qa_worker._serve_locked({"id": "req-layers", "layers": ["regression", "ui"]})

    body = json.loads(cast(bytes, sent[1].data or b""))
    assert all("agent" not in str(v.get("layer", "")) for v in body["verdicts"])
    assert body["error"] == ""


def test_flag_off_with_agent_layer_runs_no_capture_no_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """With the flag off, layer 'agent' is ignored: no capture, no agent run."""
    calls: list[str] = []

    def _record_capture(
        _contract: Any, _profile: qa_regression.Profile | None = None
    ) -> tuple[list[dict[str, str]], str, str]:
        calls.append("capture")
        return [], "", ""

    def _record_run(_prompt: str, _wd: str, **_: Any) -> qa_agent_run.AgentOutcome:
        calls.append("run_agent")
        return qa_agent_run.AgentOutcome("completed", final_text="[]")

    monkeypatch.setattr(qa_worker, "_capture_agent_screens", _record_capture)
    monkeypatch.setattr(qa_agent_run, "run_agent", _record_run)
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    _fake_runner(monkeypatch)

    qa_worker._serve_locked({
        "id": "req-flagoff-agent",
        "layers": ["agent"],
        "mission_id": "mission-x",
        "working_directory": str(tmp_path),
        "options": {},
    })

    assert calls == []


def test_flag_on_all_pass_gateway_passes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-1", ["check C1", "check C2"])
    _fake_capture(monkeypatch, [
        {"screen": "Screen 1", "png": "run/Screen 1.png", "dom": "run/Screen 1.dom.txt", "error": ""},  # noqa: E501  # noqa: E501
    ])
    monkeypatch.setattr(qa_agent_run.time, "sleep", _NO_SLEEP)
    monkeypatch.setattr(qa_worker, "stack_up", lambda mode="docker": mock_stack())
    monkeypatch.setattr(qa_worker, "stack_down", lambda _stack: None)
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    sent = _combined_urlopen(monkeypatch, _agent_all_pass_payloads())

    qa_worker._serve_locked({
        "id": "req-agent",
        "layers": ["agent"],
        "mission_id": "mission-1",
        "working_directory": "/w",
        "options": {"qa_agent": True},
    })

    result_request = [r for r in sent if r.full_url.endswith("/result")][0]
    body = json.loads(cast(bytes, result_request.data or b""))
    agent_verdicts = [v for v in body["verdicts"] if v.get("layer") == "agent"]
    assert len(agent_verdicts) == 2
    assert all(v["verdict"] == "pass" for v in agent_verdicts)
    assert body["error"] == ""


def test_flag_on_one_fail_fails_the_gate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-2", ["check C1"])
    _fake_capture(monkeypatch, [
        {"screen": "Screen 1", "png": "run/Screen 1.png", "dom": "run/Screen 1.dom.txt", "error": ""},  # noqa: E501
    ])
    final_text = json.dumps([
        {"item": "C1", "verdict": "fail", "evidence": "run/Screen 1.png", "reason": "button missing"},  # noqa: E501
    ])
    monkeypatch.setattr(qa_agent_run.time, "sleep", _NO_SLEEP)
    monkeypatch.setattr(qa_worker, "stack_up", lambda mode="docker": mock_stack())
    monkeypatch.setattr(qa_worker, "stack_down", lambda _stack: None)
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    sent = _combined_urlopen(monkeypatch, _agent_payloads_with(final_text, "run-agent-2"))

    qa_worker._serve_locked({
        "id": "req-fail",
        "layers": ["agent"],
        "mission_id": "mission-2",
        "working_directory": "/w",
        "options": {"qa_agent": True},
    })

    result_request = [r for r in sent if r.full_url.endswith("/result")][0]
    body = json.loads(cast(bytes, result_request.data or b""))
    agent_verdicts = [v for v in body["verdicts"] if v.get("layer") == "agent"]
    assert agent_verdicts[0]["verdict"] == "fail"
    assert "C1" in body["error"]
    assert "button missing" in body["error"]


def test_flag_on_one_blocked_fails_the_gate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-3", ["check C1"])
    _fake_capture(monkeypatch, [
        {"screen": "Screen 1", "png": "run/Screen 1.png", "dom": "run/Screen 1.dom.txt", "error": ""},  # noqa: E501
    ])
    final_text = json.dumps([
        {"item": "C1", "verdict": "blocked", "evidence": "", "reason": "route not found"},
    ])
    monkeypatch.setattr(qa_agent_run.time, "sleep", _NO_SLEEP)
    monkeypatch.setattr(qa_worker, "stack_up", lambda mode="docker": mock_stack())
    monkeypatch.setattr(qa_worker, "stack_down", lambda _stack: None)
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    sent = _combined_urlopen(monkeypatch, _agent_payloads_with(final_text, "run-agent-3"))

    qa_worker._serve_locked({
        "id": "req-blocked",
        "layers": ["agent"],
        "mission_id": "mission-3",
        "working_directory": "/w",
        "options": {"qa_agent": True},
    })

    result_request = [r for r in sent if r.full_url.endswith("/result")][0]
    body = json.loads(cast(bytes, result_request.data or b""))
    agent_verdicts = [v for v in body["verdicts"] if v.get("layer") == "agent"]
    assert agent_verdicts[0]["verdict"] == "blocked"
    assert "C1" in body["error"]
    assert "route not found" in body["error"]


def _record_agent_path(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[str],
    final_text: str = "[]",
) -> list[str]:
    """Records the stack, the capture and the agent run; the blocked path records none.

    Returns the mission ids the agent was run with, in call order.
    """
    missions: list[str] = []

    def fake_capture(
        _contract: Any, _profile: qa_regression.Profile | None = None
    ) -> tuple[list[dict[str, str]], str, str]:
        calls.append("capture")
        return [], "", ""

    def fake_up(mode: str = "docker") -> _FakeStack:
        calls.append("stack_up")
        return mock_stack()

    def fake_run(
        _prompt: str, _wd: str, mission_id: str = "", **_: Any
    ) -> qa_agent_run.AgentOutcome:
        calls.append("run_agent")
        missions.append(mission_id)
        return qa_agent_run.AgentOutcome("completed", final_text=final_text)

    monkeypatch.setattr(qa_worker, "_capture_agent_screens", fake_capture)
    monkeypatch.setattr(qa_worker, "stack_up", fake_up)
    monkeypatch.setattr(qa_worker, "stack_down", lambda _stack: None)
    monkeypatch.setattr(qa_agent_run, "run_agent", fake_run)
    return missions


PROJECT_UNDER_TEST = "fake-project"
UNKNOWN_PROJECT = "ghost-project"
AGENT_PROJECT_OPTIONS = {"qa_agent": True, "project_apps": True}


def _post_agent_verdicts(sent: list[urllib.request.Request]) -> dict[str, Any]:
    result_request = [request for request in sent if request.full_url.endswith("/result")][0]
    body: dict[str, Any] = json.loads(cast(bytes, result_request.data or b""))
    return body


def test_project_header_with_unknown_project_blocks_before_the_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-unknown", [f"check C{i}" for i in range(1, 21)],
                    project=UNKNOWN_PROJECT)
    calls: list[str] = []
    _record_agent_path(monkeypatch, calls, AGENT_ALL_PASS_TEXT)
    _patch_projects(monkeypatch, "/w", [sys.executable, "-c", "pass"])
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    sent = _combined_urlopen(monkeypatch, None)

    qa_worker._serve_locked({
        "id": "req-unknown-project",
        "layers": ["agent"],
        "mission_id": "mission-unknown",
        "working_directory": "/w",
        "options": AGENT_PROJECT_OPTIONS,
    })

    body = _post_agent_verdicts(sent)
    assert len(body["verdicts"]) == 1
    verdict = body["verdicts"][0]
    assert verdict["layer"] == "agent"
    assert verdict["verdict"] == "blocked"
    assert "blocked: no ui profile for ghost-project" in verdict["blocked_reason"]
    assert body["error"] == "blocked: no ui profile for ghost-project"
    assert calls == []


def test_project_header_of_a_profile_without_ui_block_blocks_before_the_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-no-ui", ["check C1", "check C2"], project=PROJECT_UNDER_TEST)
    calls: list[str] = []
    _record_agent_path(monkeypatch, calls, AGENT_ALL_PASS_TEXT)
    _patch_projects(monkeypatch, "/w", None)
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    sent = _combined_urlopen(monkeypatch, None)

    qa_worker._serve_locked({
        "id": "req-no-ui-block",
        "layers": ["agent"],
        "mission_id": "mission-no-ui",
        "working_directory": "/w",
        "options": AGENT_PROJECT_OPTIONS,
    })

    body = _post_agent_verdicts(sent)
    assert len(body["verdicts"]) == 1
    assert "blocked: no ui profile for fake-project" in body["verdicts"][0]["blocked_reason"]
    assert calls == []


def test_project_header_with_ui_block_still_runs_the_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-ui", ["check C1", "check C2"], project=PROJECT_UNDER_TEST)
    calls: list[str] = []
    missions = _record_agent_path(monkeypatch, calls, AGENT_ALL_PASS_TEXT)
    _patch_projects(monkeypatch, "/w", [sys.executable, "-c", "pass"])
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    sent = _combined_urlopen(monkeypatch, _agent_all_pass_payloads())

    qa_worker._serve_locked({
        "id": "req-ui-project",
        "layers": ["agent"],
        "mission_id": "mission-ui",
        "working_directory": "/w",
        "options": AGENT_PROJECT_OPTIONS,
    })

    body = _post_agent_verdicts(sent)
    assert calls == ["capture", "run_agent"]
    assert missions == ["mission-ui"]
    agent_verdicts = [v for v in body["verdicts"] if v.get("layer") == "agent"]
    assert len(agent_verdicts) == 2
    assert all(v["verdict"] == "pass" for v in agent_verdicts)


def test_contract_without_project_header_runs_the_agent_unchanged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-no-project", ["check C1", "check C2"])
    calls: list[str] = []
    _record_agent_path(monkeypatch, calls, AGENT_ALL_PASS_TEXT)
    _patch_projects(monkeypatch, "/w", [sys.executable, "-c", "pass"])
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    sent = _combined_urlopen(monkeypatch, _agent_all_pass_payloads())

    qa_worker._serve_locked({
        "id": "req-no-project",
        "layers": ["agent"],
        "mission_id": "mission-no-project",
        "working_directory": "/w",
        "options": {"qa_agent": True},
    })

    body = _post_agent_verdicts(sent)
    assert calls == ["capture", "run_agent"]
    agent_verdicts = [v for v in body["verdicts"] if v.get("layer") == "agent"]
    assert len(agent_verdicts) == 2
    assert all(v["verdict"] == "pass" for v in agent_verdicts)
    assert body["error"] == ""


AGENT_QA_OPTIONS = {
    "qa_agent": True,
    "think": "think",
    "max_polls": 9,
    "poll_seconds": 1.5,
    "max_minutes": 12,
    "max_cost_usd": 2,
}


def test_agent_layer_sends_the_request_mission_id_to_the_agent_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The mission id of the QA request reaches run_agent unchanged, positionally."""
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-identity", ["check C1", "check C2"])
    calls: list[str] = []
    missions = _record_agent_path(monkeypatch, calls, AGENT_ALL_PASS_TEXT)

    def capture(_contract: Any) -> tuple[list[dict[str, str]], str]:
        """Adapt the fixture's fake capture to the (manifest, error) pair of qa_worker."""
        calls.append("capture")
        return [], ""

    monkeypatch.setattr(qa_worker, "_capture_agent_screens", capture)
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    sent = _combined_urlopen(monkeypatch, None)

    qa_worker._serve_locked({
        "id": "req-mission-identity",
        "layers": ["agent"],
        "mission_id": "mission-identity",
        "working_directory": "/w",
        "options": {"qa_agent": True},
    })

    assert missions == ["mission-identity"]
    assert calls == ["capture", "run_agent"]
    body = _post_agent_verdicts(sent)
    agent_verdicts = [v for v in body["verdicts"] if v.get("layer") == "agent"]
    assert len(agent_verdicts) == 2
    assert all(v["verdict"] == "pass" for v in agent_verdicts)
    assert body["error"] == ""


def test_qa_options_of_the_request_reach_the_agent_run_unchanged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The QA options configured on the request drive the agent run unchanged.

    run_agent takes only max_polls and poll_seconds (qa_agent_run.py:54): the configured
    values arrive unchanged and no other option key (think, the QA limits) is folded into
    the polling arguments; without the polling keys the QA limit bounds the polls.
    """
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-qa-options", ["check C1", "check C2"])
    runs: list[dict[str, Any]] = []

    def fake_run(
        _prompt: str, _wd: str, _mission_id: str = "", **options: Any
    ) -> qa_agent_run.AgentOutcome:
        runs.append(options)
        return qa_agent_run.AgentOutcome("completed", final_text=AGENT_ALL_PASS_TEXT)

    monkeypatch.setattr(qa_worker, "_capture_agent_screens", lambda _contract: ([], ""))
    monkeypatch.setattr(qa_worker, "stack_up", lambda mode="docker": mock_stack())
    monkeypatch.setattr(qa_worker, "stack_down", lambda _stack: None)
    monkeypatch.setattr(qa_agent_run, "run_agent", fake_run)
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    sent = _combined_urlopen(monkeypatch, None)

    qa_worker._serve_locked({
        "id": "req-qa-options",
        "layers": ["agent"],
        "mission_id": "mission-qa-options",
        "working_directory": "/w",
        "options": AGENT_QA_OPTIONS,
    })

    assert len(runs) == 1
    assert runs[0] == {
        "max_polls": AGENT_QA_OPTIONS["max_polls"],
        "poll_seconds": AGENT_QA_OPTIONS["poll_seconds"],
    }

    # with only the QA limit option the run keeps the limit's default polling values
    qa_worker._serve_locked({
        "id": "req-qa-limit",
        "layers": ["agent"],
        "mission_id": "mission-qa-options",
        "working_directory": "/w",
        "options": {"qa_agent": True, "max_minutes": 12},
    })

    assert runs[1] == {
        "max_polls": qa_agent_run.DEFAULT_MAX_POLLS,
        "poll_seconds": qa_agent_run.DEFAULT_POLL_SECONDS,
    }
    body = _post_agent_verdicts(sent)
    assert all(v["verdict"] == "pass" for v in body["verdicts"] if v.get("layer") == "agent")


def test_agent_layer_run_payload_is_the_mission_id_and_the_supported_options(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The run payload is the mission id of the request positionally and its supported
    polling options, unchanged.

    The run call of qa_worker._run_agent_layer (qa_worker.py:630-636) passes mission_id as
    the third positional argument: a payload built from the call before that propagation
    keeps the empty default, so these assertions fail without it. The run supports max_polls
    and poll_seconds; think and the QA limits (max_minutes, max_cost_usd) of the request are
    not run arguments and never reach the payload, and a request with only the QA limit keeps
    the role's default polls (qa_agent_run.py:46-47).
    """
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-payload", ["check C1", "check C2"])
    payloads: list[dict[str, Any]] = []
    unsupported_keys: list[list[str]] = []

    def fake_capture(_contract: Any) -> tuple[list[dict[str, str]], str]:
        return [], ""

    def fake_run(
        _prompt: str,
        working_directory: str,
        mission_id: str = "",
        max_polls: int = qa_agent_run.DEFAULT_MAX_POLLS,
        poll_seconds: float = qa_agent_run.DEFAULT_POLL_SECONDS,
        **extra_options: Any,
    ) -> qa_agent_run.AgentOutcome:
        payloads.append(
            {
                "working_directory": working_directory,
                "mission_id": mission_id,
                "max_polls": max_polls,
                "poll_seconds": poll_seconds,
            }
        )
        unsupported_keys.append(sorted(extra_options))
        return qa_agent_run.AgentOutcome("completed", final_text=AGENT_ALL_PASS_TEXT)

    monkeypatch.setattr(qa_worker, "_capture_agent_screens", fake_capture)
    monkeypatch.setattr(qa_agent_run, "run_agent", fake_run)

    verdicts, gate_error = qa_worker._run_agent_layer({
        "mission_id": "mission-payload",
        "working_directory": "/w",
        "options": AGENT_QA_OPTIONS,
    })
    qa_worker._run_agent_layer({
        "mission_id": "mission-payload",
        "working_directory": "/w",
        "options": {"qa_agent": True, "max_minutes": 12},
    })

    assert payloads[0] == {
        "working_directory": "/w",
        "mission_id": "mission-payload",
        "max_polls": AGENT_QA_OPTIONS["max_polls"],
        "poll_seconds": AGENT_QA_OPTIONS["poll_seconds"],
    }
    assert payloads[1] == {
        "working_directory": "/w",
        "mission_id": "mission-payload",
        "max_polls": qa_agent_run.DEFAULT_MAX_POLLS,
        "poll_seconds": qa_agent_run.DEFAULT_POLL_SECONDS,
    }
    assert unsupported_keys == [[], []]
    assert len(verdicts) == 2
    assert gate_error == ""


APP_BASE_URL = "http://127.0.0.1:8123"
# the failure text a never-healthy app raises: qa_app._wait_until names the health path,
# then the app's own log lines follow (qa_app.py:100, qa_stack.py:510)
APP_HEALTH_LOG = "\n".join([
    "app fake-project at http://127.0.0.1:8123/healthz is not healthy after 4 polls",
    "app log line 1",
    "app log line 2",
    "app log line 3",
    "app log line 4",
    "app log line 5",
    "app log line 6",
])


def _record_project_app_path(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[str],
    prompts: list[str],
    final_text: str,
    *,
    app_start_error: Exception | None = None,
    capture_error: Exception | None = None,
) -> list[str]:
    """Record the app start, the captured base URL, the app stop and the agent run.

    The stack is recorded as well, so a test can see which path the capture used.
    Returns the mission ids the agent was run with, in call order.
    """
    missions: list[str] = []
    handle = qa_app.AppHandle(
        base_url=APP_BASE_URL,
        port=8123,
        data_dir=Path("/tmp/fake-qa-app-data"),
        process=cast(Any, None),
    )

    def fake_app_up(profile: qa_regression.Profile) -> qa_app.AppHandle:
        calls.append("app_up")
        if app_start_error is not None:
            raise app_start_error
        return handle

    def fake_capture_with_playwright(
        _contract: Any, base_url: str
    ) -> list[dict[str, str]]:
        calls.append(f"capture:{base_url}")
        if capture_error is not None:
            raise capture_error
        return [{"screen": "Screen 1", "png": "run/Screen 1.png", "dom": "", "error": ""}]

    def fake_stack_up(mode: str = "docker") -> _FakeStack:
        calls.append("stack_up")
        return mock_stack()

    def fake_run(
        prompt: str,
        working_directory: str,
        mission_id: str = "",
        **_options: Any,
    ) -> qa_agent_run.AgentOutcome:
        prompts.append(prompt)
        missions.append(mission_id)
        calls.append("run_agent")
        return qa_agent_run.AgentOutcome("completed", final_text=final_text)

    monkeypatch.setattr(qa_app, "app_up", fake_app_up)
    monkeypatch.setattr(qa_app, "app_down", lambda _handle: calls.append("app_down"))
    monkeypatch.setattr(qa_worker, "_capture_with_playwright", fake_capture_with_playwright)
    monkeypatch.setattr(qa_worker, "stack_up", fake_stack_up)
    monkeypatch.setattr(qa_worker, "stack_down", lambda _stack: calls.append("stack_down"))
    monkeypatch.setattr(qa_agent_run, "run_agent", fake_run)
    return missions


def test_agent_layer_captures_against_the_project_app_and_stops_the_handle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-app", ["check C1", "check C2"], project=PROJECT_UNDER_TEST)
    calls: list[str] = []
    prompts: list[str] = []
    missions = _record_project_app_path(monkeypatch, calls, prompts, AGENT_ALL_PASS_TEXT)
    _patch_projects(monkeypatch, "/w", [sys.executable, "-c", "pass"])

    verdicts, gate_error = qa_worker._run_agent_layer({
        "mission_id": "mission-app",
        "working_directory": "/w",
        "options": AGENT_PROJECT_OPTIONS,
    })

    assert calls == ["app_up", f"capture:{APP_BASE_URL}", "app_down", "run_agent"]
    assert gate_error == ""
    assert len(verdicts) == 2
    assert all(verdict["verdict"] == "pass" for verdict in verdicts)
    assert f"Project: {PROJECT_UNDER_TEST}" in prompts[0]
    assert f"Screens captured from: {APP_BASE_URL}" in prompts[0]
    assert missions == ["mission-app"]


def test_project_app_handle_is_stopped_when_the_capture_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-app-raise", ["check C1"], project=PROJECT_UNDER_TEST)
    calls: list[str] = []
    prompts: list[str] = []
    _record_project_app_path(
        monkeypatch,
        calls,
        prompts,
        AGENT_ALL_PASS_TEXT,
        capture_error=RuntimeError("the browser died"),
    )
    _patch_projects(monkeypatch, "/w", [sys.executable, "-c", "pass"])

    with pytest.raises(RuntimeError, match="the browser died"):
        qa_worker._run_agent_layer({
            "mission_id": "mission-app-raise",
            "working_directory": "/w",
            "options": AGENT_PROJECT_OPTIONS,
        })

    assert calls == ["app_up", f"capture:{APP_BASE_URL}", "app_down"]
    assert prompts == []


def test_project_app_that_is_not_healthy_blocks_without_the_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-app-down", ["check C1", "check C2"], project=PROJECT_UNDER_TEST)
    calls: list[str] = []
    prompts: list[str] = []
    _record_project_app_path(
        monkeypatch,
        calls,
        prompts,
        AGENT_ALL_PASS_TEXT,
        app_start_error=QaStackError(APP_HEALTH_LOG),
    )
    _patch_projects(monkeypatch, "/w", [sys.executable, "-c", "pass"])

    verdicts, gate_error = qa_worker._run_agent_layer({
        "mission_id": "mission-app-down",
        "working_directory": "/w",
        "options": AGENT_PROJECT_OPTIONS,
    })

    assert calls == ["app_up"]
    assert len(verdicts) == 1
    assert verdicts[0]["verdict"] == "blocked"
    reason = verdicts[0]["blocked_reason"]
    assert reason.startswith("blocked: app did not start")
    assert "app log line 6" in reason and "app log line 2" in reason
    assert "app log line 1" not in reason
    assert gate_error == reason


def test_capture_without_a_project_target_keeps_the_dashboard_url(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-dash", ["check C1", "check C2"])
    calls: list[str] = []
    prompts: list[str] = []
    _record_project_app_path(monkeypatch, calls, prompts, AGENT_ALL_PASS_TEXT)
    _patch_projects(monkeypatch, "/w", [sys.executable, "-c", "pass"])

    verdicts, gate_error = qa_worker._run_agent_layer({
        "mission_id": "mission-dash",
        "working_directory": "/w",
        "options": {"qa_agent": True},
    })

    assert calls == ["stack_up", f"capture:{DASHBOARD_BASE_URL}", "stack_down", "run_agent"]
    assert "## Target" not in prompts[0]
    assert gate_error == ""
    assert len(verdicts) == 2


def test_the_agent_layer_sends_the_mission_id_positionally(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The mission of the request is the third positional argument of the agent run."""
    root = _fake_contracts_root(monkeypatch, tmp_path)
    _write_contract(root, "mission-run", ["check C1"])
    missions: list[str] = []

    def fake_capture(_contract: Any) -> tuple[list[dict[str, str]], str]:
        return [], ""

    def fake_run(
        _prompt: str, _wd: str, mission_id: str = "", **_options: Any
    ) -> qa_agent_run.AgentOutcome:
        missions.append(mission_id)
        return qa_agent_run.AgentOutcome("completed", final_text="[]")

    monkeypatch.setattr(qa_worker, "_capture_agent_screens", fake_capture)
    monkeypatch.setattr(qa_agent_run, "run_agent", fake_run)

    qa_worker._run_agent_layer({
        "mission_id": "mission-run",
        "working_directory": "/w",
        "options": {"qa_agent": True},
    })

    assert missions == ["mission-run"]


def test_no_contract_keeps_scripted_verdicts_and_adds_note(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _fake_contracts_root(monkeypatch, tmp_path)
    _fake_capture(monkeypatch, [])
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    calls: list[str] = []
    monkeypatch.setattr(qa_worker, "_layer_runners", lambda _row: _recording_runners(calls))
    sent = _fake_runner(monkeypatch)

    qa_worker._serve_locked({
        "id": "req-nocontract",
        "layers": ["regression", "ui", "agent"],
        "mission_id": "mission-missing",
        "working_directory": str(tmp_path),
        "options": {"qa_agent": True},
    })

    result_request = [r for r in sent if r.full_url.endswith("/result")][0]
    body = json.loads(cast(bytes, result_request.data or b""))
    scripted = [v for v in body["verdicts"] if v.get("layer") in ("regression", "ui")]
    assert len(scripted) == 2
    assert all(v["verdict"] == "pass" for v in scripted)
    agent = [v for v in body["verdicts"] if v.get("layer") == "agent"]
    assert len(agent) == 1
    assert agent[0]["verdict"] == "skipped"
    assert body["error"] == ""
    assert "no contract" in str(agent[0].get("failed_reason", ""))


def test_agent_capture_uses_the_stack_mode_of_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    modes: list[str] = []

    def fake_up(mode: str = "docker") -> QaStack:
        modes.append(mode)
        raise QaStackError("stop here")

    monkeypatch.setenv("QA_STACK_MODE", "postgres")
    monkeypatch.setattr(qa_worker, "stack_up", fake_up)
    contract = cast(Any, object())
    with pytest.raises(QaStackError):
        qa_worker._capture_agent_screens(contract)
    assert modes == ["postgres"]


def test_flag_on_without_layers_runs_the_default_run_and_the_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The workflow sends only the flag: the default run stays and the agent runs beside it."""
    _patch_heartbeat(monkeypatch, tmp_path / "heartbeat" / "qa_worker.json")
    calls: list[str] = []

    def _execute(_row: dict[str, Any]) -> tuple[list[Any], str]:
        calls.append("default")
        return ["pass"], ""

    def _agent(_row: dict[str, Any]) -> tuple[list[Any], str]:
        calls.append("agent")
        return ["agent-pass"], ""

    monkeypatch.setattr(qa_worker, "_execute", _execute)
    monkeypatch.setattr(qa_worker, "_run_agent_layer", _agent)
    sent = _fake_runner(monkeypatch)

    qa_worker._serve_locked({"id": "req-flag-only", "options": {"qa_agent": True}})

    assert calls == ["default", "agent"]
    assert json.loads(cast(bytes, sent[1].data or b""))["verdicts"] == ["pass", "agent-pass"]


def test_run_verdicts_keep_the_scenario_name_and_the_reason() -> None:
    output = json.dumps(
        [
            {"scenario": "open the board", "verdict": "pass"},
            {"scenario": "edit a task", "verdict": "fail", "failed_step": 2},
        ]
    )

    verdicts, error = qa_worker._verdicts_from_output(output)

    assert error == ""
    assert [v["scenario"] for v in verdicts] == ["open the board", "edit a task"]
    assert verdicts[1]["failed_step"] == 2
