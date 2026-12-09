from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from ahawr_runner import qa_stack
from ahawr_runner.qa_dashboard import start_stub_runner, stub_answer


def test_stand_in_runner_has_no_runs_and_names_the_engines() -> None:
    url = start_stub_runner()
    with urllib.request.urlopen(url + "/v1/runs?limit=5", timeout=5) as response:
        assert json.load(response) == {"runs": []}
    with urllib.request.urlopen(url + "/v1/providers", timeout=5) as response:
        assert "claude" in json.load(response)["engines"]


def test_stand_in_runner_cannot_stop_a_run() -> None:
    assert stub_answer("POST", "/v1/runs/run_1/cancel")[0] == 404
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(start_stub_runner() + "/v1/host-actions", timeout=5)


def test_the_throwaway_dashboard_inherits_no_live_address(monkeypatch: pytest.MonkeyPatch) -> None:
    spawned: list[dict[str, str]] = []
    for name in qa_stack.DASHBOARD_LIVE_ENV:
        monkeypatch.setenv(name, "live")
    monkeypatch.setattr(
        qa_stack.subprocess, "Popen", lambda argv, env, **_kwargs: spawned.append(env)
    )
    qa_stack._spawn_dashboard(45000, None)
    assert not qa_stack.DASHBOARD_LIVE_ENV & spawned[0].keys()
