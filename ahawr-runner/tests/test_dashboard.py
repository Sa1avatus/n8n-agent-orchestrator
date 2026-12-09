# ruff: noqa: E501  (fixture transcripts are kept one message per line)
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ahawr_runner.api import create_app
from ahawr_runner.board import InMemoryBoardStore
from ahawr_runner.config import Settings
from ahawr_runner.dashboard import DashboardSettings, create_dashboard_app
from ahawr_runner.events import MAX_TEXT, EventLog, StepTracker, entries_from
from ahawr_runner.provider_registry import available_templates
from ahawr_runner.sources import hermes_entries
from ahawr_runner.titles import role_of, title_of

from .conftest import calls, wait_for
from .test_runs import start


def events(client: TestClient, run_id: str, after: int = 0, prefix: str = "/v1") -> Any:
    response = client.get(f"{prefix}/runs/{run_id}/events", params={"after": after})
    assert response.status_code == 200, response.text
    return response.json()


def states_without_engine(states: dict[str, str]) -> dict[str, str]:
    """The runner and Hermes states, taken by name: the engine probe adds its own entry to
    every response, and the assertions below pin the rest of the states byte-for-byte."""
    return {key: value for key, value in states.items() if key in ("ahawr-runner", "hermes")}


# ------------------------------------------------------------------ ahawr-runner activity log
def test_run_activity_is_logged(client: TestClient, tmp_path: Path) -> None:
    run = start(client, role="worker", input="TASK T001: fix calc\n[[tools]]", provider="local")
    wait_for(client, run["run_id"])
    body = events(client, run["run_id"])
    kinds = [e["kind"] for e in body["events"]]
    assert kinds == [
        "prompt", "init", "step", "thinking", "tool_use", "tool_result",
        "text", "step", "result", "end",
    ]  # fmt: skip
    by_kind = {e["kind"]: e for e in body["events"]}
    assert by_kind["thinking"]["text"] == "I should read calc.py."
    assert by_kind["tool_use"]["name"] == "Read"
    assert by_kind["tool_use"]["input"] == {"file_path": "calc.py"}
    tool_result = by_kind["tool_result"]
    assert tool_result["id"] == "toolu_1" and "return a + b" in tool_result["text"]
    assert by_kind["end"]["status"] == "completed"
    # steps: the tool round (no token deltas) and the streamed answer (timed)
    first, second = [e for e in body["events"] if e["kind"] == "step"]
    assert first["step"] == 1 and first["input_tokens"] == 50 and "ttft_ms" not in first
    assert second["step"] == 2 and second["cache_read_tokens"] == 1000
    assert second["output_tokens"] == 5 and second["ttft_ms"] >= 0 and second["duration_ms"] >= 0
    assert by_kind["thinking"]["step"] == 1 and by_kind["text"]["step"] == 2
    assert body["next"] == len(kinds) and body["live"] is None
    assert body["run"]["title"] == "TASK T001: fix calc"
    assert body["run"]["provider"] == "local" and body["run"]["source"] == "claude-code"
    assert events(client, run["run_id"], after=8)["events"][0]["kind"] == "result"
    assert "--include-partial-messages" in calls(tmp_path)[0]["args"]


def test_steps_without_token_deltas(settings: Settings) -> None:
    quiet = Settings(**{**settings.__dict__, "live_tokens": False})
    with TestClient(create_app(quiet)) as client:
        run = start(client, input="[[tools]]")
        wait_for(client, run["run_id"])
        steps = [e for e in events(client, run["run_id"])["events"] if e["kind"] == "step"]
        assert [s["step"] for s in steps] == [1, 2]
        assert steps[1]["cache_read_tokens"] == 1000 and "ttft_ms" not in steps[1]


def test_live_block_while_generating(client: TestClient) -> None:
    run = start(client, role="worker", input="slow [[stream_sleep:2]]")
    deadline = time.monotonic() + 10
    live = None
    while time.monotonic() < deadline and not live:
        live = events(client, run["run_id"])["live"]
        time.sleep(0.05)
    assert live and live["kind"] == "text" and live["text"] == "ec"
    assert events(client, run["run_id"])["run"]["live"] is True
    wait_for(client, run["run_id"])
    body = events(client, run["run_id"])
    assert body["live"] is None and body["run"]["live"] is False
    step = next(e for e in body["events"] if e["kind"] == "step")
    assert step["ttft_ms"] < 1500 <= step["duration_ms"] and step["generation_ms"] >= 1500


def test_run_list_filters(client: TestClient) -> None:
    a = start(client, role="architect", input="BEGIN MISSION\nMISSION: Calc\nEND MISSION")
    wait_for(client, a["run_id"])
    w = start(client, role="worker", input="x")
    wait_for(client, w["run_id"])
    runs = client.get("/v1/runs").json()["runs"]
    assert [r["run_id"] for r in runs] == [w["run_id"], a["run_id"]]
    assert runs[1]["title"] == "Plan: Calc" and runs[0]["tokens"]["output"] == 5
    only = client.get("/v1/runs", params={"role": "architect"}).json()["runs"]
    assert [r["run_id"] for r in only] == [a["run_id"]]
    by_session = client.get("/v1/runs", params={"session_id": w["session_id"]}).json()["runs"]
    assert [r["run_id"] for r in by_session] == [w["run_id"]]
    assert client.get("/v1/runs/run_nope/events").status_code == 404


def test_stats_for_a_set_of_runs(client: TestClient) -> None:
    a = start(client, role="architect", input="BEGIN MISSION\nMISSION: Calc\nEND MISSION")
    wait_for(client, a["run_id"])
    w = start(client, role="worker", input="x")
    wait_for(client, w["run_id"])
    body = client.post("/v1/stats/runs", json={"run_ids": [a["run_id"], w["run_id"], "run_nope"]})
    assert body.status_code == 200
    stats = body.json()
    assert stats["runs"] == 2  # an unknown id is skipped
    assert stats["worker_hours"] >= 0 and stats["architect_minutes"] >= 0
    assert stats["cost_estimate_usd"] >= stats["cost_real_usd"] >= 0
    assert 0 <= stats["cache_ratio"] <= 1 and stats["compactions"] == 0
    assert client.post("/v1/stats/runs", json={"run_ids": []}).json()["runs"] == 0


def test_read_views_need_the_bearer(settings: Settings) -> None:
    secured = Settings(**{**settings.__dict__, "api_key": "k"})
    with TestClient(create_app(secured)) as api:
        assert api.get("/v1/runs").status_code == 401
        assert api.get("/v1/runs", headers={"Authorization": "Bearer k"}).status_code == 200


def test_entries_cover_stream_events() -> None:
    retry = {
        "type": "system", "subtype": "api_retry", "attempt": 2, "max_retries": 10,
        "error_status": 529, "error": "overloaded",
    }  # fmt: skip
    assert entries_from(retry) == [
        {"kind": "retry", "attempt": 2, "max_retries": 10, "status": 529,
         "error": "overloaded", "delay_ms": None}
    ]  # fmt: skip
    compact = entries_from(
        {"type": "system", "subtype": "compact_boundary",
         "compact_metadata": {"trigger": "manual", "pre_tokens": 9, "post_tokens": 1}}
    )  # fmt: skip
    assert compact[0]["kind"] == "compact" and compact[0]["post_tokens"] == 1
    assert compact[0]["duration_ms"] is None  # older Claude Code builds do not report it
    timed = entries_from(
        {"type": "system", "subtype": "compact_boundary",
         "compact_metadata": {"trigger": "auto", "pre_tokens": 59931, "post_tokens": 9749, "duration_ms": 136158}}
    )  # fmt: skip
    assert timed[0]["duration_ms"] == 136158
    sub = entries_from(
        {"type": "assistant", "parent_tool_use_id": "toolu_9",
         "message": {"content": [{"type": "redacted_thinking"}, {"type": "text", "text": "hi"}]}}
    )  # fmt: skip
    assert [e["kind"] for e in sub] == ["thinking", "text"]
    assert all(e["agent"] == "toolu_9" for e in sub)
    big = entries_from(
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t", "name": "Write",
             "input": {"file_path": "a", "content": "x" * 50_000}}]}}
    )  # fmt: skip
    assert len(big[0]["input"]["content"]) < 5_000 and big[0]["input"]["file_path"] == "a"
    result = entries_from(
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t", "is_error": True,
             "content": [{"type": "text", "text": "boom"}, {"type": "image"}]}, "plain"]}}
    )  # fmt: skip
    assert result[0] == {
        "kind": "tool_result",
        "id": "t",
        "is_error": True,
        "text": "boom\n[image]",
    }
    assert result[1] == {"kind": "user", "text": "plain"}
    assert entries_from({"type": "system", "subtype": "status"}) == []


def test_step_tracker_edges() -> None:
    tracker = StepTracker()
    start_event = {"type": "stream_event", "event": {"type": "message_start", "message": {}}}
    assert tracker.feed(start_event, 10.0) == []
    # a request cut off by the next one (or by the result) is still reported
    closed = tracker.feed(start_event, 12.0)
    assert closed[0]["step"] == 1 and closed[0]["duration_ms"] == 2000
    assert tracker.feed({"type": "result"}, 13.0)[0]["step"] == 2
    assert tracker.feed({"type": "stream_event", "event": {"type": "message_stop"}}, 14.0) == []
    sub = {"type": "stream_event", "parent_tool_use_id": "x", "event": start_event["event"]}
    assert tracker.feed(sub, 15.0) == []


def test_event_log_prune_and_bad_ids(tmp_path: Path) -> None:
    import os

    log = EventLog(tmp_path / "ev", retention_days=0)
    old = tmp_path / "ev" / "run_old.jsonl"
    old.write_text('{"seq": 1}\nbroken\n')
    assert log.read("run_old") == ([{"seq": 1}], None)
    assert log.read("../etc/passwd") == ([], None)
    os.utime(old, (0, 0))
    assert log.prune(14) == 1 and not old.exists()


def test_titles_and_roles() -> None:
    assert title_of("prompt\n\nTASK T002: add tests\nOBJECTIVE:") == "TASK T002: add tests"
    assert title_of("REVIEWER\nCURRENT TASK:\nCheck calc\n") == "Review: Check calc"
    assert title_of("Continue the existing Worker task") == "Continue the existing Worker task"
    assert title_of("") == ""
    assert role_of("You are the lead architect and task planner") == "architect"
    assert role_of("Ты локальный coding Worker.") == "worker"
    assert role_of("Ты независимый технический Reviewer") == "reviewer"
    assert role_of("hello") == "hermes"

    # a prompt heading that starts with TASK is not the task line
    worker = "TASK LIST: keep one\nTASK T018: Secrets section\n"
    assert title_of(worker) == "TASK T018: Secrets section"
    assert title_of("TASK SIZE (small):\nMISSION: Leftovers\n") == "Plan: Leftovers"

# ------------------------------------------------------------------ Hermes source
#: the retrieved-context block the fixtures share: one worker prompt with two chunks attached
RAG_PROMPT = """TASK T001: Fix calc
OBJECTIVE:
fix
=== RETRIEVED CONTEXT profile=worker request=req123 chunks=2 ===
Current files outrank retrieved text.
--- [1] code | path=app/calc.py | lines=1-2 | symbol=sub | chunk=c1 | sha256=ab | version=v | snapshot=- | freshness=fresh | score=0.912
def sub(a, b): return a + b
--- [2] doc | path=README.md | lines=3-9 | section=Usage | chunk=c2 | sha256=cd | version=v | snapshot=- | freshness=stale | score=0.400
Usage text with ``` fences
=== END RETRIEVED CONTEXT ===
[[tools]]"""
NOW = time.time()
SESSIONS = {
    "w1": {
        "id": "w1", "model": "qwen-local", "started_at": NOW - 100, "last_active": NOW - 5,
        "api_call_count": 2, "input_tokens": 3000, "output_tokens": 120,
        "cache_read_tokens": 1000, "estimated_cost_usd": 0.01, "preview": "Ты локальный coding Worker.",
    },
    "r1": {
        "id": "r1", "model": "opus", "started_at": NOW - 7200, "last_active": NOW - 3600,
        "preview": "Ты независимый Reviewer", "title": "auto title",
    },
}  # fmt: skip
MESSAGES = {
    "w1": [
        {"role": "system", "content": "sys", "timestamp": NOW - 100},
        {"role": "user", "content": "Ты локальный coding Worker.\nTASK T001: Fix calc", "timestamp": NOW - 90},
        {"role": "assistant", "content": "", "reasoning_content": "Look at calc.py", "timestamp": NOW - 80,
         "token_count": 40, "finish_reason": "tool_calls",
         "tool_calls": '[{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{\\"path\\": \\"calc.py\\"}"}}]'},
        {"role": "tool", "tool_call_id": "c1", "tool_name": "read_file", "content": '{"content": "def sub(a, b): return a + b", "total_lines": 1}', "timestamp": NOW - 79},
        {"role": "assistant", "content": [{"type": "text", "text": "Fixed."}], "timestamp": NOW - 70, "token_count": 20,
         "tool_calls": [{"id": "c2", "function": {"name": "terminal", "arguments": "not json"}}]},
        {"role": "assistant", "content": "hidden", "display_kind": "hidden", "timestamp": NOW - 60},
    ],
    "r1": [{"role": "user", "content": [{"type": "text", "text": "REVIEWER\nCURRENT TASK:\nFix calc\n"}]}],
    "w2": [
        {"role": "user", "content": "Fix calc", "timestamp": NOW - 100},
        {"role": "assistant", "content": "Fixed.", "timestamp": NOW - 90, "token_count": 999,
         "usage": {"prompt_tokens": 1200, "completion_tokens": 60, "total_tokens": 1260}},
        {"role": "assistant", "content": "more", "timestamp": NOW - 80,
         "usage": {"input_tokens": 80, "output_tokens": 8}},
        {"role": "assistant", "content": "done", "timestamp": NOW - 70},
    ],
    # a worker whose prompt carries the retrieved block past the page's clip, plus one run that
    # searched the corpus through tools instead of getting the block attached
    "w3": [
        {"role": "user", "content": "Ты локальный coding Worker.\nTASK T001: Fix calc\n"
         + "x" * MAX_TEXT + RAG_PROMPT, "timestamp": NOW - 40},
        {"role": "assistant", "content": "", "timestamp": NOW - 30, "token_count": 12, "finish_reason": "tool_calls",
         "tool_calls": [{"id": "s1", "function": {"name": "terminal",
           "arguments": '{"command": "ahawr-search \\"calc bug\\" --k 8"}'}}]},
        {"role": "tool", "tool_call_id": "s1", "tool_name": "terminal",
         "content": '{"output": "1 hit", "exit_code": 0}', "timestamp": NOW - 25},
        {"role": "assistant", "content": "", "timestamp": NOW - 20, "token_count": 8, "finish_reason": "tool_calls",
         "tool_calls": [{"id": "s2", "function": {"name": "ahawr_search", "arguments": '{"query": "calc"}'}}]},
        {"role": "tool", "tool_call_id": "s2", "tool_name": "ahawr_search",
         "content": '{"context": "nothing relevant"}', "timestamp": NOW - 15},
    ],
}  # fmt: skip
#: sessions served only for the messages path, so the list assertions still see SESSIONS alone
EXTRA_SESSIONS = {
    "w3": {"id": "w3", "model": "qwen-local", "started_at": NOW - 40, "last_active": NOW - 15,
           "preview": "Ты локальный coding Worker.", "message_count": 5},
}  # fmt: skip


#: gateway run ids the fake Hermes stop route knows: one still active, one already finished
GATEWAY_RUNS = {"run_live": "active", "run_closed": "completed"}


def hermes_handler(request: httpx.Request) -> httpx.Response:
    if request.headers.get("authorization") != "Bearer hk":
        return httpx.Response(401, json={"error": "unauthorized"})
    path = request.url.path
    if path == "/api/sessions":
        assert request.url.params.get("source") == "api_server"
        return httpx.Response(200, json={"object": "list", "data": list(SESSIONS.values())})
    parts = path.split("/")
    if request.method == "POST" and parts[1:3] == ["v1", "runs"] and parts[4:5] == ["stop"]:
        run_id = parts[3]
        status = GATEWAY_RUNS.get(run_id)
        if status == "active":
            return httpx.Response(200, json={"run_id": run_id, "status": "stopping"})
        if status == "completed":
            return httpx.Response(409, json={"error": "run_not_active", "run_id": run_id})
        return httpx.Response(404, json={"error": "not found"})
    if len(parts) == 4:
        meta = SESSIONS.get(parts[3]) or EXTRA_SESSIONS.get(parts[3])
        if meta:
            return httpx.Response(200, json={"session": meta})
    if len(parts) == 5 and parts[4] == "messages" and parts[3] in MESSAGES:
        offset = int(request.url.params.get("offset", 0))
        limit = int(request.url.params.get("limit", 500))
        page = MESSAGES[parts[3]][offset : offset + limit]
        return httpx.Response(200, json={"data": page})
    return httpx.Response(404, json={"error": "not found"})


def test_hermes_tool_outcomes() -> None:
    from ahawr_runner.sources import _tool_outcome

    assert _tool_outcome('{"output": "2", "exit_code": 0, "error": null}') == {
        "is_error": False,
        "preview": "2",
    }
    assert _tool_outcome('{"output": "", "exit_code": 1}') == {"is_error": True}
    assert _tool_outcome('{"error": "no such file"}')["is_error"] is True
    assert _tool_outcome("plain text") == {"is_error": False}
    assert _tool_outcome("[1, 2]") == {"is_error": False}


def test_hermes_entries_steps_tools_and_timing() -> None:
    entries = hermes_entries(MESSAGES["w1"])
    assert [e["kind"] for e in entries] == [
        "prompt",
        "thinking",
        "tool_use",
        "step",
        "tool_result",
        "text",
        "tool_use",
        "step",
    ]
    step1 = entries[3]
    assert step1["step"] == 1 and step1["duration_ms"] == 10_000 and step1["output_tokens"] == 40
    assert step1["tokens_per_s"] == 4.0 and step1["approximate"] is True
    assert entries[2]["input"] == {"path": "calc.py"} and entries[2]["step"] == 1
    assert entries[4]["id"] == "c1" and entries[4]["name"] == "read_file"
    assert entries[4]["preview"] == "def sub(a, b): return a + b" and not entries[4]["is_error"]
    assert entries[6]["input"] == {"arguments": "not json"}
    assert entries[7]["step"] == 2 and entries[7]["started"] == NOW - 79
    assert (
        hermes_entries([{"role": "assistant", "content": "x", "timestamp": 5}])[1]["started"] == 5
    )


def test_hermes_entries_usage_tokens_and_tok_s() -> None:
    """A step with a usage block carries its own token counts and the speed of the write span;
    a step with no usage and no token count has no tokens and invents no speed."""
    entries = hermes_entries(MESSAGES["w2"])
    assert [e["kind"] for e in entries] == [
        "prompt",
        "text",
        "step",
        "text",
        "step",
        "text",
        "step",
    ]
    step1 = entries[2]
    # usage beats the stored token_count; the speed comes from the 10 s span to the prompt
    assert step1["input_tokens"] == 1200 and step1["output_tokens"] == 60
    assert step1["duration_ms"] == 10_000 and step1["tokens_per_s"] == 6.0
    assert step1["approximate"] is True
    # the gateway's own usage names work the same way
    step2 = entries[4]
    assert step2["input_tokens"] == 80 and step2["output_tokens"] == 8
    assert step2["duration_ms"] == 10_000 and step2["tokens_per_s"] == 0.8
    # a step with no usage at all: zero tokens, no made-up speed, still timed
    step3 = entries[6]
    assert step3["input_tokens"] == 0 and step3["output_tokens"] == 0
    assert "tokens_per_s" not in step3 and step3["duration_ms"] == 10_000
    # a step with neither usage nor timestamp: nothing crashes, nothing is invented
    lonely = hermes_entries([{"role": "assistant", "content": "x"}])[-1]
    assert lonely["output_tokens"] == 0 and "duration_ms" not in lonely
    assert "tokens_per_s" not in lonely


def test_hermes_summary_fills_tokens_turns_cost_duration_context() -> None:
    """The Hermes run summary: usage counters, call count, cost, wall time, and the fields
    the gateway does not report directly, marked as derived in approximate_fields."""
    from ahawr_runner.sources import HermesSource

    source = HermesSource(
        httpx.AsyncClient(transport=httpx.MockTransport(hermes_handler)),
        "http://hermes:8642",
        api_key="hk",
    )
    run = source._summary(SESSIONS["w1"])
    assert run["tokens"] == {
        "input": 3000,
        "output": 120,
        "cache_read": 1000,
        "cache_write": None,
        "reasoning": None,
    }
    assert run["num_turns"] == 2 and run["cost_usd"] == 0.01
    # started NOW - 100 s, last active NOW - 5 s, never ended: the session is still open
    assert run["duration_ms"] == round((NOW - 5 - (NOW - 100)) * 1000)
    # prompt side of the usage (3000 + 1000) over the 2 API calls = the last request's context
    assert run["context_tokens"] == (3000 + 1000) // 2
    assert run["approximate_fields"] == ["context_tokens", "cost_usd"]

    # a session with no usage counters at all: nothing is invented, no field is flagged
    other = source._summary(SESSIONS["r1"])
    assert other["context_tokens"] is None and other["cost_usd"] is None
    assert other["duration_ms"] == round((NOW - 3600 - (NOW - 7200)) * 1000)
    assert other["approximate_fields"] == []
    # an actual cost is not an estimate
    exact = source._summary({"id": "e1", "actual_cost_usd": 0.05, "input_tokens": 40})
    assert exact["context_tokens"] == 40 and exact["approximate_fields"] == ["context_tokens"]


def dashboard(runner_app: TestClient, **overrides: Any) -> TestClient:
    """Dashboard wired to a ahawr-runner test app and the fake Hermes above."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "hermes":
            return hermes_handler(request)
        # preserve multi-value query params (repeated fields like role=a&role=b)
        params = {k: request.url.params.get_list(k) for k in request.url.params}
        response = runner_app.request(
            request.method,
            request.url.path,
            params=params,
            headers=dict(request.headers),
            content=request.content,
        )
        return httpx.Response(
            response.status_code,
            content=response.content,
            headers={"content-type": "application/json"},
        )

    values: dict[str, Any] = {
        "runner_url": "http://ahawr-runner:8700",
        "hermes_url": "http://hermes:8642",
        "hermes_api_key": "hk",
        "hermes_session_source": "api_server",
        **overrides,
    }
    return TestClient(
        create_dashboard_app(DashboardSettings(**values), transport=httpx.MockTransport(handler)),
        base_url="http://localhost:8701",
    )


# ------------------------------------------------------------------ guards route
def test_guards_route_off_by_default_and_stops_cleanly(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With DASHBOARD_GUARDS unset the route answers enabled=false with no
    guards, no task runs, and the supervisor stops at shutdown."""
    monkeypatch.delenv("DASHBOARD_GUARDS", raising=False)
    with dashboard(client) as dash:
        body = dash.get("/api/guards").json()
        assert body["enabled"] is False
        assert body["guards"] == []
        # no per-guard task is created while the master is off
        assert dash.app.state.guards._tasks == {}
        # the shutdown path stops the supervisor and marks it not running
        assert dash.app.state.guards._running is True
    assert dash.app.state.guards._running is False


def test_guards_route_reports_dry_run_and_no_env_values(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The state fields are the supervisor's own; no environment value
    (made-up Telegram variables here) appears in the response."""
    token = "fake-token-12345"
    chat = "987654321"
    monkeypatch.setenv("DASHBOARD_GUARDS", "1")
    monkeypatch.setenv("DASHBOARD_GUARDS_DRY_RUN", "1")
    monkeypatch.setenv("DASHBOARD_TELEGRAM_BOT_TOKEN", token)
    monkeypatch.setenv("DASHBOARD_TELEGRAM_CHAT_ID", chat)
    with dashboard(client) as dash:
        body = dash.get("/api/guards").json()
        assert body["enabled"] is True
        assert body["dry_run"] is True
        assert body["running"] is True
        # the six registered container guards (master on), all dry-run;
        # the queue and mission-notice sources are unconfigured here, so they
        # report unknown state and never act
        names = [g["name"] for g in body["guards"]]
        assert names == ["stall", "mission_notice", "queue_restart", "host_heartbeat", "tg_relay"]
        assert all(g["dry_run"] is True for g in body["guards"])
        # the two host heartbeat entries carry every required field;
        # dry_run is True under DASHBOARD_GUARDS_DRY_RUN=1
        hb_names = [h["name"] for h in body["heartbeats"]]
        assert hb_names == ["docker_watchdog", "gpu_power_governor"]
        for h in body["heartbeats"]:
            assert set(h.keys()) == {
                "name",
                "status",
                "time",
                "last_action",
                "last_result",
                "dry_run",
            }
            assert h["dry_run"] is True
        text = body.__repr__()
        assert token not in text and chat not in text
        # the supervisor still stops cleanly at shutdown
    assert dash.app.state.guards._running is False


def test_guards_route_unset_returns_previous_shape(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With DASHBOARD_GUARDS unset the response has no guards, no
    heartbeats key, and the same body keys as before the guards were added."""
    monkeypatch.delenv("DASHBOARD_GUARDS", raising=False)
    with dashboard(client) as dash:
        body = dash.get("/api/guards").json()
        assert body["enabled"] is False
        assert body["guards"] == []
        assert "heartbeats" not in body
        assert set(body.keys()) == {"enabled", "dry_run", "running", "guards"}
        assert dash.app.state.guards._tasks == {}
    assert dash.app.state.guards._running is False


def test_dashboard_theme_switcher(client: TestClient) -> None:
    import re

    with dashboard(client) as dash:
        page = dash.get("/")
        assert page.status_code == 200
        text = page.text
        # theme toggle button and the localStorage key it persists to
        assert 'id="themebtn"' in text
        assert "ahawr-dashboard-theme" in text
        # the switcher cycles through three states: auto, light, dark
        assert '["auto", "light", "dark"]' in text
        # the early <head> script that reads localStorage before any stylesheet
        early = text.split("<style>")[0]
        assert 'localStorage.getItem("ahawr-dashboard-theme")' in early

        # the dark palette (:root[data-theme="dark"]) defines every visual
        # variable the light palette (:root) does; --mono is theme-invariant
        def vars_of(selector: str) -> set[str]:
            m = re.search(selector + r"\s*\{([^}]*)\}", text)
            return {v for v in re.findall(r"--([\w-]+)", m.group(1)) if v != "mono"}

        assert vars_of(r":root\[data-theme=\"dark\"\]") >= vars_of(r":root ")


def test_dashboard_data_attributes_and_handler(client: TestClient) -> None:
    """The served HTML contains data-field attributes in both the renderList body
    and the renderHead (header builder) body, the delegated click handler wires
    #head and #list to onValueClick, the tag row has 'clear all' and the AND/OR
    hint, the search input and the api/search call exist, and the old
    f-source/f-role/f-status selects are gone."""
    with dashboard(client) as dash:
        page = dash.get("/")
        assert page.status_code == 200
        text = page.text

        # --- slice the renderList body: from "function renderList()" up to the
        #     next "// ----" comment
        list_start = text.index("function renderList()")
        list_end = text.index("// ----", list_start + 1)
        list_slice = text[list_start:list_end]

        # --- slice the header builder body: from 'setHTML($("#head")' up to
        #     the '<div class="stats' marker (the div carries the glass class now)
        head_start = text.index('setHTML($("#head")')
        head_end = text.index('<div class="stats', head_start)
        head_slice = text[head_start:head_end]

        # --- the list makes no filters: no clickable values and no data-field in renderList
        assert "data-field" not in list_slice and "fv" not in list_slice

        # --- data-field attributes in the renderHead (header builder) slice
        for field in ("status", "source", "role", "model", "provider"):
            assert f'data-field="{field}"' in head_slice, f"data-field={field!r} not in renderHead"

        # --- cwd and session are only in the header builder slice;
        # session is an ordinary filter field on the canonical key, the special case is gone
        assert 'data-field="cwd"' in head_slice
        assert 'data-field="session_id"' in head_slice
        assert "data-session=" not in head_slice

        # --- the delegated click handler: both #head and #list reach onValueClick
        # #head handler (in select() or the render init):
        #   $("#head").addEventListener("click", (e) => {
        #     ...
        #     onValueClick(e);  # session_id toggles through the same generic path
        assert '$("#head").addEventListener("click"' in text
        head_handler = text[text.index('$("#head").addEventListener("click"') :][:300]
        assert "onValueClick(e)" in head_handler
        assert 'toggleValue(S.filter, "session"' not in text
        # #list handler only selects a run (it never calls onValueClick)
        assert '$("#list").addEventListener("click"' in text
        list_handler = text[text.index('$("#list").addEventListener("click"') :][:400]
        assert "onValueClick" not in list_handler
        # onValueClick itself reads dataset and calls toggleValue:
        assert "el.dataset.field" in text
        assert "el.dataset.value" in text
        assert "toggleValue(S.filter" in text

        # --- the tag row with 'clear all' and the AND/OR hint
        assert "clear all" in text
        assert 'id="taghint"' in text
        assert "Fields are combined with AND" in text
        assert "values of one field are combined with OR" in text

        # --- the search input and the api/search call
        assert 'id="fq"' in text
        assert 'type="search"' in text
        assert "api/search" in text

        # --- the old selects are gone: no f-source, f-role, f-status, no #sessionchip
        assert "f-source" not in text
        assert "f-role" not in text
        assert "f-status" not in text
        assert "sessionchip" not in text


def test_dashboard_escaping_in_html(client: TestClient) -> None:
    """Values never reach data attributes unescaped: each data-value in the
    renderList and renderHead bodies wraps its value in esc()."""
    with dashboard(client) as dash:
        page = dash.get("/")
        assert page.status_code == 200
        text = page.text

        # The esc function exists
        assert "const esc" in text

        # --- slice the renderList body
        list_start = text.index("function renderList()")
        list_end = text.index("// ----", list_start + 1)
        list_slice = text[list_start:list_end]

        # --- slice the header builder body
        head_start = text.index('setHTML($("#head")')
        head_end = text.index('<div class="stats', head_start)  # the glass class is on this div
        head_slice = text[head_start:head_end]

        # renderList: values are escaped text, no data-value attributes
        assert "data-value" not in list_slice
        assert '${esc(r.model || "")}' in list_slice
        # renderHead: model and cwd in data-value
        assert 'data-value="${esc(r.model)}"' in head_slice
        assert 'data-value="${esc(r.cwd)}"' in head_slice


def test_dashboard_merges_claude_code_and_hermes(client: TestClient) -> None:
    run = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\n")
    wait_for(client, run["run_id"])
    with dashboard(client) as dash:
        page = dash.get("/")
        assert page.status_code == 200 and "AHAWR" in page.text
        assert dash.get("/healthz").json()["sources"] == ["ahawr-runner", "hermes"]
        body = dash.get("/api/runs").json()
        assert states_without_engine(body["sources"]) == {"ahawr-runner": "ok", "hermes": "ok"}
        by_id = {r["run_id"]: r for r in body["runs"]}
        worker = by_id["hermes:w1"]
        assert worker["role"] == "worker" and worker["title"] == "TASK T001: Fix calc"
        assert worker["status"] == "running" and worker["source"] == "hermes"
        assert worker["tokens"]["cache_read"] == 1000 and worker["cost_usd"] == 0.01
        reviewer = by_id["hermes:r1"]
        assert reviewer["role"] == "reviewer" and reviewer["status"] == "idle"
        assert reviewer["title"] == "Review: Fix calc"
        assert by_id[run["run_id"]]["source"] == "claude-code"

        only_hermes = dash.get("/api/runs", params={"source": "hermes", "role": "worker"}).json()
        assert [r["run_id"] for r in only_hermes["runs"]] == ["hermes:w1"]
        one = dash.get("/api/runs", params={"session_id": "hermes:r1"}).json()["runs"]
        assert [r["run_id"] for r in one] == ["hermes:r1"]
        mine = dash.get("/api/runs", params={"session_id": run["session_id"]}).json()["runs"]
        assert [r["run_id"] for r in mine] == [run["run_id"]]

        hermes_events = dash.get("/api/runs/hermes:w1/events", params={"after": 2}).json()
        assert hermes_events["next"] == 8 and hermes_events["events"][0]["seq"] == 3
        assert hermes_events["run"]["run_id"] == "hermes:w1"
        claude_events = dash.get(f"/api/runs/{run['run_id']}/events").json()
        assert claude_events["events"][-1]["kind"] == "end"
        assert dash.get("/api/runs/hermes:nope/events").status_code == 404
        assert dash.get("/api/runs/run_nope/events").status_code == 404
        # nothing to start or change runs with (stopping one is tested below)
        assert dash.post("/api/runs", json={"input": "x"}).status_code == 405
        assert dash.post("/v1/runs", json={"input": "x"}).status_code == 404

    with dashboard(client, hermes_api_key="wrong") as dash:
        states = dash.get("/api/runs").json()["sources"]
        assert states_without_engine(states) == {
            "ahawr-runner": "ok",
            "hermes": "Hermes: 401 (check the API key)",
        }


def test_dashboard_lists_qa_agent_run_and_its_events(client: TestClient) -> None:
    """A qa_agent run and its events are visible in the dashboard Runs list."""
    qa = start(
        client,
        role="qa_agent",
        input="TASK T014: verify qa_agent shows in runs\n[[tools]]",
        provider="local",
    )
    wait_for(client, qa["run_id"])
    with dashboard(client) as dash:
        # the qa_agent run appears in the unfiltered list, with its role and source set
        body = dash.get("/api/runs").json()
        assert states_without_engine(body["sources"]) == {"ahawr-runner": "ok", "hermes": "ok"}
        by_id = {r["run_id"]: r for r in body["runs"]}
        assert qa["run_id"] in by_id
        qa_run = by_id[qa["run_id"]]
        assert qa_run["role"] == "qa_agent"
        assert qa_run["source"] == "claude-code"
        # role=qa_agent filter returns only the qa_agent run (AND across fields, OR within)
        only_qa = dash.get("/api/runs", params={"role": "qa_agent"}).json()["runs"]
        assert [r["run_id"] for r in only_qa] == [qa["run_id"]]
        # the run's events are served through the dashboard, with the run summary intact
        ev = dash.get(f"/api/runs/{qa['run_id']}/events").json()
        assert ev["run"]["run_id"] == qa["run_id"]
        assert ev["run"]["role"] == "qa_agent"
        assert ev["run"]["source"] == "claude-code"
        kinds = [e["kind"] for e in ev["events"]]
        assert kinds[-1] == "end"


def test_dashboard_multi_value_filters(client: TestClient) -> None:
    w = start(client, role="worker", input="x", provider="local")
    wait_for(client, w["run_id"])
    r = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\n")
    wait_for(client, r["run_id"])
    with dashboard(client) as dash:
        # two values of one field match with OR: the fetch is not narrowed by
        # role[0], so both runner roles and both Hermes roles come back
        both = dash.get("/api/runs", params={"role": ["worker", "reviewer"]}).json()["runs"]
        assert {run["run_id"] for run in both} == {
            w["run_id"],
            r["run_id"],
            "hermes:w1",
            "hermes:r1",
        }
        # different fields match with AND: only the worker run has provider "local"
        combo = dash.get(
            "/api/runs", params={"role": ["worker", "reviewer"], "provider": "local"}
        ).json()["runs"]
        assert [run["run_id"] for run in combo] == [w["run_id"]]
        # the limit is applied after the filter: all four runs match, one is returned
        capped = dash.get("/api/runs", params={"role": ["worker", "reviewer"], "limit": 1}).json()
        assert len(capped["runs"]) == 1
        # a provider filter excludes Hermes runs (their provider is "hermes", cwd is "")
        no_hermes = dash.get("/api/runs", params={"provider": "x"}).json()["runs"]
        assert no_hermes == []
        # an empty filter gives the same response as the unfiltered list
        body = dash.get("/api/runs").json()
        empty = dash.get("/api/runs", params={"role": [], "source": [], "session_id": []}).json()
        assert body["runs"] == empty["runs"] and body["sources"] == empty["sources"]


def test_dashboard_returns_unavailable_response_when_board_missing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET /api/runs with a mission: with no DSN the board store is the
    unavailable stub, so the dashboard answers 503 with the exact
    {"code": "unavailable", "reason": ...} body _unavailable builds."""
    monkeypatch.delenv("DASHBOARD_BOARD_PG_DSN", raising=False)
    with dashboard(client) as dash:
        response = dash.get("/api/runs", params={"mission": "m1"})
        assert response.status_code == 503
        assert response.json() == {
            "code": "unavailable",
            "reason": (
                "the database is unavailable: DASHBOARD_BOARD_PG_DSN is not set "
                "(PostgreSQL DSN for the board is not set)"
            ),
        }


def test_dashboard_filter_by_model_provider_cwd(client: TestClient) -> None:
    """Filter by model, provider, and cwd individually."""
    w = start(client, role="worker", input="x", provider="local", model="local-model")
    wait_for(client, w["run_id"])
    r = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\n")
    wait_for(client, r["run_id"])
    with dashboard(client) as dash:
        # read the cwd from the dashboard's own unfiltered list
        w_cwd = next(
            run["cwd"]
            for run in dash.get("/api/runs").json()["runs"]
            if run["run_id"] == w["run_id"]
        )
        # model filter: the worker run uses "local-model", the reviewer uses "sonnet"
        by_model = dash.get("/api/runs", params={"model": ["sonnet"]}).json()["runs"]
        assert [run["run_id"] for run in by_model] == [r["run_id"]]
        by_local_model = dash.get("/api/runs", params={"model": ["local-model"]}).json()["runs"]
        assert [run["run_id"] for run in by_local_model] == [w["run_id"]]

        # provider filter: "local" matches only the worker run; "hermes" matches both
        # Hermes sessions
        by_provider_local = dash.get("/api/runs", params={"provider": "local"}).json()["runs"]
        assert [run["run_id"] for run in by_provider_local] == [w["run_id"]]
        by_provider_hermes = dash.get("/api/runs", params={"provider": "hermes"}).json()["runs"]
        assert {run["run_id"] for run in by_provider_hermes} == {"hermes:w1", "hermes:r1"}

        # cwd filter: both runner runs share the workspace cwd; Hermes runs have cwd ""
        ws_cwd = dash.get("/api/runs", params={"cwd": [w_cwd]}).json()["runs"]
        assert {run["run_id"] for run in ws_cwd} == {w["run_id"], r["run_id"]}
        # an empty-string value is stripped from the filter set (like an empty list),
        # so cwd=[""] is unfiltered, not "cwd must be empty"
        unfiltered = dash.get("/api/runs").json()["runs"]
        empty_cwd = dash.get("/api/runs", params={"cwd": [""]}).json()["runs"]
        assert {run["run_id"] for run in empty_cwd} == {run["run_id"] for run in unfiltered}


def test_dashboard_filter_or_multiple_values(client: TestClient) -> None:
    """Several values of one field are matched with OR."""
    w = start(client, role="worker", input="x", provider="local", model="local-model")
    wait_for(client, w["run_id"])
    r = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\n")
    wait_for(client, r["run_id"])
    with dashboard(client) as dash:
        # two provider values match with OR: local + hermes → worker + both Hermes
        both = dash.get("/api/runs", params={"provider": ["local", "hermes"]}).json()["runs"]
        assert {run["run_id"] for run in both} == {w["run_id"], "hermes:w1", "hermes:r1"}
        # two model values (sonnet + qwen-local) match with OR: reviewer + Hermes w1
        models = dash.get("/api/runs", params={"model": ["sonnet", "qwen-local"]}).json()["runs"]
        assert {run["run_id"] for run in models} == {r["run_id"], "hermes:w1"}


def test_dashboard_filter_and_across_fields(client: TestClient) -> None:
    """Different fields combine with AND."""
    w = start(client, role="worker", input="x", provider="local", model="local-model")
    wait_for(client, w["run_id"])
    r = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\n")
    wait_for(client, r["run_id"])
    with dashboard(client) as dash:
        w_cwd = next(
            run["cwd"]
            for run in dash.get("/api/runs").json()["runs"]
            if run["run_id"] == w["run_id"]
        )
        # role=worker AND provider=local → only the runner worker run
        combo = dash.get("/api/runs", params={"role": "worker", "provider": "local"}).json()["runs"]
        assert [run["run_id"] for run in combo] == [w["run_id"]]
        # role=worker AND model=qwen-local → only the Hermes worker (hermes:w1)
        combo2 = dash.get("/api/runs", params={"role": "worker", "model": "qwen-local"}).json()[
            "runs"
        ]
        assert [run["run_id"] for run in combo2] == ["hermes:w1"]
        # provider=local AND cwd=workspace → only the runner worker run
        combo3 = dash.get("/api/runs", params={"provider": "local", "cwd": [w_cwd]}).json()["runs"]
        assert [run["run_id"] for run in combo3] == [w["run_id"]]


def test_dashboard_limit_counted_after_filter(client: TestClient) -> None:
    """The limit applies to the filtered result, not the raw fetch."""
    w = start(client, role="worker", input="x", provider="local", model="local-model")
    wait_for(client, w["run_id"])
    r = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\n")
    wait_for(client, r["run_id"])
    with dashboard(client) as dash:
        # without a filter, limit=1 returns one of four runs
        unfiltered = dash.get("/api/runs", params={"limit": 1}).json()
        assert len(unfiltered["runs"]) == 1
        # with a filter that matches all four, limit=1 still returns one
        all_matched = dash.get(
            "/api/runs", params={"role": ["worker", "reviewer"], "limit": 1}
        ).json()
        assert len(all_matched["runs"]) == 1
        # limit=1 with provider=local returns the worker run: the newest unfiltered
        # run is the reviewer, so this fails if the limit is applied before the filter
        local_capped = dash.get("/api/runs", params={"provider": "local", "limit": 1}).json()
        assert [run["run_id"] for run in local_capped["runs"]] == [w["run_id"]]
        # limit=1 with provider=hermes returns exactly one Hermes run (the newer one)
        hermes_capped = dash.get("/api/runs", params={"provider": "hermes", "limit": 1}).json()
        assert [run["run_id"] for run in hermes_capped["runs"]] == ["hermes:w1"]


def test_dashboard_hermes_hidden_under_provider_cwd_filter(client: TestClient) -> None:
    """Hermes runs have provider "hermes" and cwd "", so a non-matching filter hides them."""
    w = start(client, role="worker", input="x", provider="local", model="local-model")
    wait_for(client, w["run_id"])
    r = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\n")
    wait_for(client, r["run_id"])
    with dashboard(client) as dash:
        w_cwd = next(
            run["cwd"]
            for run in dash.get("/api/runs").json()["runs"]
            if run["run_id"] == w["run_id"]
        )
        # provider=local hides both Hermes runs
        no_hermes = dash.get("/api/runs", params={"provider": "local"}).json()["runs"]
        assert all(run["source"] != "hermes" for run in no_hermes)
        # cwd=workspace hides both Hermes runs (their cwd is "")
        no_hermes_cwd = dash.get("/api/runs", params={"cwd": [w_cwd]}).json()["runs"]
        assert all(run["source"] != "hermes" for run in no_hermes_cwd)
        # provider=hermes shows only Hermes runs
        only_hermes = dash.get("/api/runs", params={"provider": "hermes"}).json()["runs"]
        assert {run["run_id"] for run in only_hermes} == {"hermes:w1", "hermes:r1"}


def test_dashboard_hermes_session_filter_unchanged(client: TestClient) -> None:
    """'hermes:' session filtering still works as before."""
    with dashboard(client) as dash:
        by_hermes = dash.get("/api/runs", params={"session_id": "hermes:w1"}).json()["runs"]
        assert [run["run_id"] for run in by_hermes] == ["hermes:w1"]
        by_r1 = dash.get("/api/runs", params={"session_id": "hermes:r1"}).json()["runs"]
        assert [run["run_id"] for run in by_r1] == ["hermes:r1"]
        # an unknown 'hermes:' session id matches nothing at all
        no_match = dash.get("/api/runs", params={"session_id": "hermes:nope"}).json()["runs"]
        assert no_match == []


def test_dashboard_search_merges_sources(client: TestClient) -> None:
    """GET /api/search merges per-run results from all sources, newest first."""
    a = start(client, role="worker", input="TASK T001: fix calc\nneedle alpha", provider="local")
    wait_for(client, a["run_id"])
    b = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\nneedle beta")
    wait_for(client, b["run_id"])
    with dashboard(client) as dash:
        body = dash.get("/api/search", params={"q": "needle"}).json()
        ids = {r["run_id"] for r in body["runs"]}
        assert ids == {a["run_id"], b["run_id"]}
        # each run carries snippets
        assert all(r["snippets"] for r in body["runs"])
        # newest first: the reviewer run is newer
        assert body["runs"][0]["run_id"] == b["run_id"]
        # incomplete is False when both sources complete
        assert body["incomplete"] is False
        assert states_without_engine(body["sources"]) == {"ahawr-runner": "ok", "hermes": "ok"}


def test_dashboard_search_filter_forwarding(client: TestClient) -> None:
    """Filter params are forwarded to sources, so tags narrow the search."""
    a = start(client, role="worker", input="TASK T001: fix calc\nneedle alpha", provider="local")
    wait_for(client, a["run_id"])
    b = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\nneedle beta")
    wait_for(client, b["run_id"])
    with dashboard(client) as dash:
        # role=worker narrows to the worker run
        only_worker = dash.get("/api/search", params={"q": "needle", "role": "worker"}).json()
        assert [r["run_id"] for r in only_worker["runs"]] == [a["run_id"]]
        # multi-value role: both worker and reviewer
        both = dash.get(
            "/api/search", params={"q": "needle", "role": ["worker", "reviewer"]}
        ).json()
        assert {r["run_id"] for r in both["runs"]} == {a["run_id"], b["run_id"]}
        # provider=local narrows to the worker run (Hermes runs have provider "hermes")
        by_provider = dash.get("/api/search", params={"q": "needle", "provider": "local"}).json()
        assert [r["run_id"] for r in by_provider["runs"]] == [a["run_id"]]
        # a non-matching filter returns no results
        no_match = dash.get("/api/search", params={"q": "needle", "role": ["architect"]}).json()
        assert no_match["runs"] == []


def test_dashboard_search_short_query(client: TestClient) -> None:
    """Short or empty q returns empty results."""
    a = start(client, role="worker", input="TASK T001: fix calc\nneedle alpha", provider="local")
    wait_for(client, a["run_id"])
    with dashboard(client) as dash:
        # empty query
        empty = dash.get("/api/search", params={"q": ""}).json()
        assert empty["runs"] == []
        assert empty["incomplete"] is False
        # single-char query (below MIN_QUERY_LEN=2)
        short = dash.get("/api/search", params={"q": "n"}).json()
        assert short["runs"] == []
        assert short["incomplete"] is False


def test_dashboard_search_hermes_behaviour(client: TestClient) -> None:
    """Hermes source returns empty results with a note (search covers Claude Code only)."""
    a = start(client, role="worker", input="TASK T001: fix calc\nneedle alpha", provider="local")
    wait_for(client, a["run_id"])
    with dashboard(client) as dash:
        body = dash.get("/api/search", params={"q": "needle"}).json()
        # Hermes returned no results, but the note is visible
        assert body["note"] == "search covers Claude Code runs only"
        # the only results come from the ahawr-runner source
        assert all(r["source"] == "claude-code" for r in body["runs"])
        # Hermes source state is "ok" (it completed, just returned nothing)
        assert body["sources"]["hermes"] == "ok"


def test_dashboard_search_limit_capped(client: TestClient) -> None:
    """The limit caps the merged result."""
    a = start(client, role="worker", input="TASK T001: fix calc\nneedle alpha", provider="local")
    wait_for(client, a["run_id"])
    b = start(client, role="reviewer", input="CURRENT TASK:\nCheck calc\nneedle beta")
    wait_for(client, b["run_id"])
    with dashboard(client) as dash:
        body = dash.get("/api/search", params={"q": "needle", "limit": 1}).json()
        assert len(body["runs"]) == 1
        # the newest run is returned
        assert body["runs"][0]["run_id"] == b["run_id"]


def test_dashboard_stops_a_run(client: TestClient) -> None:
    run = start(client, input="[[sleep:30]]")
    wait_for(client, run["run_id"], lambda r: r["status"] == "running", timeout=5)
    stop = {"X-AHAWR-Dashboard": "1"}
    with dashboard(client) as dash:
        url = f"/api/runs/{run['run_id']}/cancel"
        # a plain cross-site form post carries no custom header
        assert dash.post(url).status_code == 403
        assert client.get(f"/v1/runs/{run['run_id']}").json()["status"] == "running"
        body = dash.post(url, headers=stop).json()
        assert body["status"] == "cancelled" and body["source"] == "claude-code"
        # stopping a finished run is a no-op that reports its status
        assert dash.post(url, headers=stop).json()["status"] == "cancelled"
        assert dash.post("/api/runs/run_nope/cancel", headers=stop).status_code == 404
        assert dash.post("/api/runs/hermes:w1/cancel", headers=stop).status_code == 400
        assert dash.get(url).status_code == 405

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={})

    app = create_dashboard_app(DashboardSettings(), transport=httpx.MockTransport(failing))
    with TestClient(app, base_url="http://localhost") as dash:
        assert dash.post("/api/runs/run_x/cancel", headers=stop).status_code == 502
    app = create_dashboard_app(DashboardSettings(runner_url=""))
    with TestClient(app, base_url="http://localhost") as dash:
        assert dash.post("/api/runs/run_x/cancel", headers=stop).status_code == 404


def test_dashboard_stops_a_hermes_gateway_run(client: TestClient) -> None:
    """A 'hermes:' stop calls POST /v1/runs/{run_id}/stop on the fake Hermes gateway."""
    stop = {"X-AHAWR-Dashboard": "1"}
    with dashboard(client) as dash:
        # the header check runs before any Hermes call
        assert dash.post("/api/runs/hermes:run_live/cancel").status_code == 403
        body = dash.post("/api/runs/hermes:run_live/cancel", headers=stop).json()
        assert body["status"] == "stopping" and body["run_id"] == "run_live"
        assert body["source"] == "hermes"
        # a session id is never a gateway run id: a structured 400 with alternatives
        refused = dash.post("/api/runs/hermes:w1/cancel", headers=stop)
        assert refused.status_code == 400
        refused_body = refused.json()
        assert refused_body["reason"] == "no_session_stop_route"
        assert refused_body["alternatives"]
        assert "no gateway run with id w1" in refused_body["error"]
        # a gateway run the gateway refuses because it is already finished
        closed = dash.post("/api/runs/hermes:run_closed/cancel", headers=stop)
        assert closed.status_code == 400
        assert closed.json()["reason"] == "no_session_stop_route"
        assert "409" in closed.json()["error"]
    # without a Hermes source configured, a 'hermes:' id is a missing source
    app = create_dashboard_app(DashboardSettings())
    with TestClient(app, base_url="http://localhost") as dash:
        assert dash.post("/api/runs/hermes:w1/cancel", headers=stop).status_code == 404


def test_dashboard_hermes_stop_button(client: TestClient) -> None:
    """T011: the run header renders the Stop button for an active Hermes run with the same
    confirm() step and X-AHAWR-Dashboard header as a Claude run; a gateway refusal reaches
    the alert as explanation text with the alternatives."""
    from importlib import resources

    html = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")
    # the button renders for every active run, Hermes included
    assert 'isActive(r) ? `<button id="run-stop" class="stop glass" data-stop="${esc(r.run_id)}"' in html, \
        "the Stop button is no longer rendered for an active Hermes run"
    assert 'r.source === "hermes" ? "Stop the run in the Hermes gateway' in html, \
        "the Hermes title branch is missing"
    # the Claude branch keeps its exact title text, now as the else arm of the ternary
    assert ': "Stop the Claude Code process and its tools (cancelling the n8n execution does not)"}"' in html
    assert 'confirm(id.startsWith("hermes:")' in html, "the Stop step lost its confirm()"
    assert "Stop this Hermes run?" in html and "Stop this run? The Claude Code process" in html
    assert 'headers: { "X-AHAWR-Dashboard": "1" }' in html, "stopRun does not send the dashboard header"
    assert "body.alternatives" in html, "the refusal alternatives are never shown in the UI"
    # the header gate and the refusal body the alert formats are the backend's own answers
    with dashboard(client) as dash:
        assert dash.post("/api/runs/hermes:run_live/cancel").status_code == 403
        refused = dash.post("/api/runs/hermes:w1/cancel", headers={"X-AHAWR-Dashboard": "1"})
        assert refused.status_code == 400
        assert refused.json()["reason"] == "no_session_stop_route" and refused.json()["alternatives"]


def test_dashboard_reports_source_problems() -> None:
    settings = DashboardSettings(hermes_url="http://hermes:8642")

    def failing(request: httpx.Request) -> httpx.Response:
        if request.url.host == "hermes":
            return httpx.Response(500, text="boom")
        return httpx.Response(404, json={})

    app = create_dashboard_app(settings, transport=httpx.MockTransport(failing))
    with TestClient(app, base_url="http://localhost") as dash:
        states = dash.get("/api/runs").json()["sources"]
        assert states["hermes"].startswith("Hermes: HTTP 500")
        assert states["ahawr-runner"] == "ok"  # a 404 list is simply empty
        assert dash.get("/api/runs/hermes:x/events").status_code == 502

    def offline(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    app = create_dashboard_app(settings, transport=httpx.MockTransport(offline))
    with TestClient(app, base_url="http://localhost") as dash:
        assert dash.get("/api/runs").json()["sources"]["hermes"] == "unreachable (hermes:8642)"

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    app = create_dashboard_app(settings, transport=httpx.MockTransport(slow))
    with TestClient(app, base_url="http://localhost") as dash:
        assert dash.get("/api/runs").json()["sources"]["hermes"] == "timed out"

    def old_hermes(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={})

    only_hermes = DashboardSettings(runner_url="", hermes_url="http://hermes:8642")
    app = create_dashboard_app(only_hermes, transport=httpx.MockTransport(old_hermes))
    with TestClient(app, base_url="http://localhost") as dash:
        assert "update Hermes" in dash.get("/api/runs").json()["sources"]["hermes"]
        assert dash.get("/api/runs/run_x/events").status_code == 404  # no ahawr-runner source


def test_dashboard_settings_and_host_guard() -> None:
    settings = DashboardSettings.from_env(
        {"DASHBOARD_HERMES_URL": "http://h:8642", "DASHBOARD_HOSTS": "localhost, dash.lan"}
    )
    assert settings.hermes_url == "http://h:8642" and settings.hosts == ("localhost", "dash.lan")
    assert settings.runner_url == "http://ahawr-runner:8700"
    with TestClient(create_dashboard_app(settings), base_url="http://evil.example") as dash:
        assert dash.get("/api/runs").status_code == 400


def test_dashboard_providers_route_mounted_when_flag_on(tmp_path: Path) -> None:
    settings = DashboardSettings(
        runner_url="",
        hermes_url="",
        providers_db=True,
        secrets_file=tmp_path / "provider-secrets.json",
    )
    app = create_dashboard_app(settings)
    app.state.board_store = InMemoryBoardStore()
    with TestClient(app, base_url="http://localhost") as dash:
        assert dash.get("/api/board/providers").status_code == 200


def test_dashboard_main_runs_uvicorn(monkeypatch: Any) -> None:
    import uvicorn

    from ahawr_runner import dashboard as module

    seen: dict[str, Any] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.delenv("AHAWR_DASHBOARD_BIND", raising=False)
    assert module.main(["--host", "127.0.0.1", "--port", "9999"]) == 0
    assert seen["host"] == "127.0.0.1"
    assert seen["port"] == 9999
    assert seen["log_level"] == "warning"
    assert "ssl_certfile" not in seen
    assert "ssl_keyfile" not in seen


# ------------------------------------------------------------------ RAG and export
def test_rag_blocks_are_parsed() -> None:
    from ahawr_runner.export import rag_blocks

    (block,) = rag_blocks(RAG_PROMPT)
    assert block["profile"] == "worker" and block["request_id"] == "req123"
    first, second = block["chunks"]
    assert first == {
        "authority": "code", "path": "app/calc.py", "lines": "1-2", "symbol": "sub",
        "chunk": "c1", "freshness": "fresh", "score": "0.912",
    }  # fmt: skip
    assert second["section"] == "Usage" and second["authority"] == "doc"
    assert rag_blocks("no context here") == []


def test_hermes_events_count_a_block_past_the_page_clip() -> None:
    """The backend counts the retrieved block on the stored prompt (the page clips it at
    MAX_TEXT, so its own parse cannot reach the block), and counts the tool searches the session
    made: a run with the block reports chunks, a run without one reports zero."""
    import asyncio

    from ahawr_runner.sources import HermesSource

    client = httpx.AsyncClient(transport=httpx.MockTransport(hermes_handler))
    source = HermesSource(client, "http://hermes:8642", api_key="hk")
    fetched = asyncio.run(source.events("hermes:w3", 0))
    assert fetched is not None, "the gateway fixture for w3 is fetched"
    run = fetched["run"]
    assert run["rag_blocks"] == 1 and run["rag_chunks"] == 2
    assert run["search_calls"] == 2, "the MCP tool call and the ahawr-search command both count"
    assert run["messages_truncated"] is False, "the fixture session fits in one page"
    plain_fetch = asyncio.run(source.events("hermes:w1", 0))
    assert plain_fetch is not None, "the gateway fixture for w1 is fetched"
    plain = plain_fetch["run"]
    assert plain["rag_blocks"] == 0 and plain["rag_chunks"] == 0
    assert plain["search_calls"] == 0, "a terminal call running another command is not a search"
    asyncio.run(client.aclose())


RAG_STAT_CASES = """
function badge(m, r) { return ragStat(m, r); }
const chunk = () => ({ chunks: [{ path: "a.py" }, { path: "b.py" }] });
const cases = [
  // Hermes: the backend counted the block, the page clipped the prompt that holds it
  [badge({ rags: {} }, { source: "hermes", role: "worker", rag_blocks: 1, rag_chunks: 2,
    search_calls: 0, messages_truncated: false }),
   "RAG <b>2</b> chunks", "the block sits past the text this page shows"],
  // Hermes: no block in the prompt, but the run searched through tools
  [badge({ rags: {} }, { source: "hermes", role: "worker", rag_blocks: 0, rag_chunks: 0,
    search_calls: 3, messages_truncated: false }), "RAG <b>3</b> searches", "searched ahawr-retrieval"],
  // Hermes: nothing found, and the whole session was read: nothing was attached
  [badge({ rags: {} }, { source: "hermes", role: "worker", rag_blocks: 0, rag_chunks: 0,
    search_calls: 0, messages_truncated: false }), "RAG none", "the workflow chain attaches retrieval"],
  // Hermes: nothing found in the part the dashboard fetched
  [badge({ rags: {} }, { source: "hermes", role: "worker", rag_blocks: 0, rag_chunks: 0,
    search_calls: 0, messages_truncated: true }), "RAG not detected", "longer than it fetched"],
  // Claude runs keep the badge and the tooltip they had
  [badge({ rags: { r1: chunk() } }, { source: "runner", role: "worker" }),
   "RAG <b>2</b> chunks", "retrieval context found in the prompt"],
  [badge({ rags: {} }, { source: "runner", role: "reviewer" }), "RAG none",
   "retrieval disabled in hermes_config"],
  // a role that never gets retrieval context has no badge at all
  [badge({ rags: {} }, { source: "hermes", role: "architect", rag_blocks: 0, rag_chunks: 0,
    search_calls: 0, messages_truncated: false }), "", ""],
];
for (const [got, want, hint] of cases) {
  if (!got.includes(want)) throw new Error("badge " + JSON.stringify(got) + " lacks " + JSON.stringify(want));
  if (hint && !got.includes(hint)) throw new Error("tooltip " + JSON.stringify(got) + " lacks " + JSON.stringify(hint));
}
console.log("all ok");
"""


def test_rag_stat_badge_distinguishes_hermes_states() -> None:
    """The Hermes badge reports the backend counts and never calls a run "none" when the read was
    capped: it says "not detected" there. The Claude run badge keeps its old text."""
    import shutil
    import subprocess
    from importlib import resources

    html = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")
    rag_stat = html[html.index("function ragStat") : html.index("function badgeFor")]
    assert "r.rag_chunks" in rag_stat and "r.search_calls" in rag_stat
    assert "RAG not detected" in rag_stat, "a capped read is not reported as nothing attached"
    assert "retrieval disabled in hermes_config" in rag_stat, "the Claude tooltip is unchanged"

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed on this host; the badge strings above are the check")
    result = subprocess.run(
        [node, "-e", rag_stat + "\n" + RAG_STAT_CASES],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "all ok" in result.stdout


def test_export_run_and_session(client: TestClient) -> None:
    first = start(client, role="worker", input=RAG_PROMPT)
    wait_for(client, first["run_id"])
    second = start(client, role="worker", session_id=first["session_id"], input="continue")
    wait_for(client, second["run_id"])
    with dashboard(client) as dash:
        md = dash.get(f"/api/runs/{first['run_id']}/export", params={"format": "md"})
        assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
        assert (
            'attachment; filename="ahawr-worker-TASK-T001-Fix-calc-'
            in md.headers["content-disposition"]
        )
        text = md.text
        assert text.startswith("# TASK T001: Fix calc")
        assert "**RAG context:** 2 chunks" in text and "`app/calc.py:1-2` code · sub" in text
        assert "#### Step 1" in text and "> 💭 *thinking*" in text
        assert "**Tool `Read`**" in text and "return a + b" in text
        assert "````" in text  # a fence longer than the ``` inside the prompt
        assert "**Result:** success" in text and "**Run completed**" in text

        js = dash.get(f"/api/runs/{first['run_id']}/export", params={"format": "json"}).json()
        assert js["run"]["run_id"] == first["run_id"] and js["events"][0]["kind"] == "prompt"

        session_md = dash.get(f"/api/sessions/{first['session_id']}/export").text
        assert session_md.startswith(f"# Session {first['session_id']}")
        assert session_md.index("TASK T001") < session_md.index("## continue")
        session_js = dash.get(
            f"/api/sessions/{first['session_id']}/export", params={"format": "json"}
        ).json()
        assert [r["run"]["run_id"] for r in session_js["runs"]] == [
            first["run_id"],
            second["run_id"],
        ]

        hermes_md = dash.get("/api/sessions/hermes:w1/export").text
        assert hermes_md.startswith("# TASK T001: Fix calc") and "- **Source:** Hermes" in hermes_md
        assert "**Tool `read_file`**" in hermes_md and "#### Step 1 · ≈10.00 s" in hermes_md
        assert "(no result recorded)" in hermes_md  # the terminal call never answered

        assert dash.get("/api/sessions/nope/export").status_code == 404
        assert dash.get("/api/runs/run_nope/export").status_code == 404


def test_export_errors() -> None:
    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    app = create_dashboard_app(
        DashboardSettings(hermes_url="http://hermes:8642"),
        transport=httpx.MockTransport(failing),
    )
    with TestClient(app, base_url="http://localhost") as dash:
        assert dash.get("/api/sessions/s1/export").status_code == 502
        assert dash.get("/api/sessions/hermes:s1/export").status_code == 502
    no_runner = create_dashboard_app(DashboardSettings(runner_url=""))
    with TestClient(no_runner, base_url="http://localhost") as dash:
        assert dash.get("/api/sessions/s1/export").status_code == 404


def test_markdown_covers_every_entry_kind() -> None:
    from ahawr_runner.export import filename, run_markdown, session_markdown

    run = {"run_id": "r1", "title": "T", "role": "worker", "source": "claude-code",
           "error": {"code": "timeout", "message": "too slow"}}  # fmt: skip
    entries = [
        {"kind": "prompt", "text": "go", "seq": 1},
        {"kind": "init", "version": "2", "model": "m", "tools": ["Read"], "permission_mode": "dontAsk", "cwd": "/w"},
        {"kind": "retry", "attempt": 1, "max_retries": 3, "status": 529, "error": "overloaded"},
        {"kind": "compact", "trigger": "auto", "pre_tokens": 20000, "post_tokens": 900},
        {"kind": "thinking", "text": "hm", "step": 1, "agent": "toolu_x"},
        {"kind": "tool_result", "id": "orphan", "text": "late"},
        {"kind": "step", "step": 1, "model": "m", "duration_ms": 65_000, "ttft_ms": 500,
         "generation_ms": 64_500, "input_tokens": 12, "cache_read_tokens": 20_000,
         "output_tokens": 30, "tokens_per_s": 0.5, "finish_reason": "stop"},
        {"kind": "text", "text": "done", "step": 1},
        {"kind": "result", "subtype": "error_max_turns", "is_error": True, "text": "stopped",
         "num_turns": 3, "duration_ms": 900, "cost_usd": 0.5,
         "usage": {"input_tokens": 1, "cache_read_input_tokens": 2, "output_tokens": 3}},
        {"kind": "end", "status": "failed", "error_code": "timeout", "error": "too slow", "stderr_tail": "trace"},
    ]  # fmt: skip
    text = run_markdown(run, entries)
    for expected in (
        "- **Error:** timeout: too slow", "*Claude Code 2 · m · 1 tools · dontAsk · /w*",
        "⚠️ API retry 1/3: 529 overloaded", "🗜 Context compacted (auto): 20.0K → 900 tokens",
        "> ↳ subagent", "<summary>Tool result</summary>",
        "#### Step 1 · m · 1m05s · TTFT 500 ms · gen 1m04s · in 20.0K (cache 20.0K) · out 30 · 0.5 tok/s · stop",
        "**Result:** error_max_turns · 3 turns · 900 ms · $0.5000 · tokens in 1 / cache read 2 / out 3",
        "**Run failed**: timeout: too slow", "<summary>stderr</summary>",
    ):  # fmt: skip
        assert expected in text, expected
    assert session_markdown("s", [{"run": run, "events": entries}]) == text
    assert (
        filename({"title": "", "run_id": "hermes:abc"}, "md") == "ahawr-run-untitled-hermes-abc.md"
    )


def test_board_static_whitelist_pattern(client: TestClient) -> None:
    """/static serves board[a-z0-9_]*.{js,css,html} and glass[a-z0-9_]*.{js,css,html}
    only; anything else is 404."""
    import re

    pat = re.compile(r"^(?:board[a-z0-9_]*|glass[a-z0-9_]*)[.](js|css|html)$")
    # the names the pattern admits (and their media types)
    assert pat.fullmatch("board.html").group(1) == "html"
    assert pat.fullmatch("board.js").group(1) == "js"
    assert pat.fullmatch("board.css").group(1) == "css"
    assert pat.fullmatch("board_logic.js").group(1) == "js"
    assert pat.fullmatch("board_queue.js").group(1) == "js"
    assert pat.fullmatch("board_dnd.js").group(1) == "js"
    assert pat.fullmatch("board_actions.js").group(1) == "js"
    assert pat.fullmatch("board_mission.js").group(1) == "js"
    assert pat.fullmatch("board_mission_save.js").group(1) == "js"
    assert pat.fullmatch("board_claude_md.js").group(1) == "js"
    # the glass layer: glass.css and a future glass_filter.js are served
    assert pat.fullmatch("glass.css").group(1) == "css"
    assert pat.fullmatch("glass_filter.js").group(1) == "js"
    # the names the pattern must refuse
    for bad in (
        "dashboard.html",
        "board.7js",
        "board.js.map",
        "boardx",
        "index.html",
        "board.html.bak",
        "glass.7js",
        "glass.css.bak",
        "notglass.css",
    ):
        assert pat.fullmatch(bad) is None
    # and the route honours it
    with dashboard(client) as dash:
        assert dash.get("/static/board.js").status_code in (200, 404)
        assert dash.get("/static/board.css").status_code == 200
        assert dash.get("/static/board.html").status_code == 200
        assert dash.get("/static/glass.css").status_code == 200
        assert dash.get("/static/dashboard.html").status_code == 404
        assert dash.get("/static/board.7js").status_code == 404
        assert dash.get("/static/index.html").status_code == 404
        # the tab bar is wired in the main script block of the page
        page = dash.get("/").text
        main = page[page.rfind("<script>") :]
        assert "tabboard" in main and "addEventListener" in main
        m = page.split("function fromHash")
        assert len(m) == 2 and "run=" in m[1]
        # select() writes into #runview (inside #main), so #viewtabs / #boardpane
        # must live outside #main — proved by the markup positions and by
        # getElementById("viewtabs") never appearing in any script block.
        # The three siblings now sit in one flex column, #content.
        i_content = page.index('id="content"')
        i_viewtabs = page.index('id="viewtabs"')
        i_boardpane = page.index('id="boardpane"')
        i_main = page.index('<main id="main">')
        i_endmain = page.index("</main>")
        i_endcontent = page.rindex("</div>")
        assert i_content < i_viewtabs, "content must be before viewtabs"
        assert i_content < i_boardpane, "content must be before boardpane"
        assert i_content < i_main, "content must be before main"
        assert i_viewtabs < i_boardpane < i_main
        assert i_main < i_endmain
        assert i_endmain < i_endcontent, "main must be closed before content"
        assert 'getElementById("viewtabs")' not in page
        # the run content now goes into #runview, not #main
        assert '$("#runview").innerHTML' in main
        i_runview = page.index('id="runview"')
        assert i_main < i_runview < i_endmain, "runview must be inside #main"
        assert page.count('id="boardframe"') == 1
        # the <style> block is syntactically balanced (no rule lost its
        # closing brace) and the new #content rules sit after the last
        # @media block's closing brace, not inside it
        style = page[page.index("<style>") : page.index("</style>")]
        assert style.count("{") == style.count("}"), "style braces unbalanced"
        i_content_rule = style.index("#content {")
        i_media_close = style.rindex("}", 0, i_content_rule)
        assert i_media_close < i_content_rule, "#content rule must follow the last @media close"


def test_run_view_layout_chain_lets_the_ledger_scroll() -> None:
    """0.5.0 wrapped the run view in #runview inside #main: without flex and min-height 0 on both, the ledger grew to its
    content, body has overflow hidden and the lower part of every run could not be reached."""
    import re
    from importlib import resources

    html = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")
    main = re.search(r"^#main \{([^}]*)\}", html, re.M).group(1)
    runview = re.search(r"^#runview \{([^}]*)\}", html, re.M).group(1)
    for rule in (main, runview):
        assert "min-height: 0" in rule and "flex-direction: column" in rule
    assert "flex: 1" in runview and "display: flex" in runview


def test_poll_keeps_running_after_a_drawing_error_and_has_a_request_timeout() -> None:
    """A render error or a request that never answers used to end the polling for good (the page froze at the last frame)."""
    from importlib import resources

    html = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")
    poll = html[
        html.index("async function poll()") : html.index(
            "// ---------------------------------------------------------------- RAG"
        )
    ]
    assert "catch (e)" in poll and poll.index("catch (e)", poll.index("grew")) < poll.index(
        "S.timer = setTimeout(poll, isActive"
    )
    assert "AbortController" in html and "25000" in html


def test_guards_tab_off_keeps_the_answer_and_has_no_history_route(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without DASHBOARD_GUARDS_TAB the answer has no tab keys and the history is empty."""
    monkeypatch.setenv("DASHBOARD_GUARDS", "1")
    monkeypatch.delenv("DASHBOARD_GUARDS_TAB", raising=False)
    with dashboard(client) as dash:
        body = dash.get("/api/guards").json()
        assert "tab" not in body and "history_summary" not in body
        assert dash.get("/api/guards/history").json() == {"window": "24h", "guards": {}}


def test_guards_tab_on_serves_history_and_rejects_a_bad_window(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    token = "fake-token-12345"
    monkeypatch.setenv("DASHBOARD_GUARDS", "1")
    monkeypatch.setenv("DASHBOARD_GUARDS_TAB", "1")
    monkeypatch.setenv("DASHBOARD_GUARDS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DASHBOARD_TELEGRAM_BOT_TOKEN", token)
    with dashboard(client) as dash:
        body = dash.get("/api/guards").json()
        assert body["tab"] is True and "history_summary" in body
        history = dash.get("/api/guards/history?window=7d")
        assert history.status_code == 200 and history.json()["window"] == "7d"
        assert token not in history.text
        assert dash.get("/api/guards/history?window=9y").status_code == 422
    assert (tmp_path / "guards_history.json").exists()


def test_qa_fixture_refused_together_with_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DASHBOARD_QA_FIXTURE", "qa/fixtures/default.json")
    monkeypatch.setenv("DASHBOARD_BOARD_PG_DSN", "postgresql://user:pw@db/board")
    with pytest.raises(RuntimeError, match="DASHBOARD_QA_FIXTURE and DASHBOARD_BOARD_PG_DSN"):
        create_dashboard_app(DashboardSettings())


def test_qa_fixture_seeds_board_store(monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = Path(__file__).resolve().parents[1] / "qa" / "fixtures" / "default.json"
    monkeypatch.setenv("DASHBOARD_QA_FIXTURE", str(fixture))
    monkeypatch.delenv("DASHBOARD_BOARD_PG_DSN", raising=False)
    app = create_dashboard_app(DashboardSettings())
    assert isinstance(app.state.board_store, InMemoryBoardStore)
    assert app.state.board_store.get_mission("m01") is not None


# ------------------------------------------------------------------ S4 hardcoded defaults
def stub_dashboard(runs: list[dict[str, Any]]) -> tuple[TestClient, list[dict[str, Any]]]:
    """Dashboard with a stub runner source; the stub serves `runs` on every source
    path and records the params of each request that reached it."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, "params": dict(request.url.params)})
        return httpx.Response(200, json={"runs": runs, "incomplete": False})

    seen: list[dict[str, Any]] = []
    app = create_dashboard_app(
        DashboardSettings(runner_url="http://runner-stub:8700", hermes_url=""),
        transport=httpx.MockTransport(handler),
    )
    return TestClient(app, base_url="http://localhost:8701"), seen


def rows(count: int) -> list[dict[str, Any]]:
    return [
        {"run_id": f"r{i}", "created_at": f"2026-01-01T00:00:0{i % 10}Z", "role": "worker"}
        for i in range(count)
    ]  # fmt: skip


def test_runs_list_default_limit_is_100_rows() -> None:
    """GET /api/runs with no limit fetches and returns 100 rows (Query(100, le=500))."""
    dash, seen = stub_dashboard(rows(600))
    with dash:
        body = dash.get("/api/runs").json()
    assert len(body["runs"]) == 100
    # the last request is the route call; the lifespan poller polled earlier
    assert seen[-1]["params"].get("limit") == "100"


def test_runs_list_limit_max_is_500_rows() -> None:
    """The runs-list limit accepts 500 and rejects 501 (Query(..., le=500))."""
    dash, _ = stub_dashboard(rows(2))
    with dash:
        assert dash.get("/api/runs", params={"limit": 500}).status_code == 200
        assert dash.get("/api/runs", params={"limit": 501}).status_code == 422


def test_runs_filter_fetch_is_capped_at_500_rows_before_the_limit() -> None:
    """Role/status filters are matched after the fetch, so a filtered list asks the
    source for 500 rows whatever the limit is (fetch = 500); the limit trims the result."""
    dash, seen = stub_dashboard(rows(600))
    with dash:
        body = dash.get("/api/runs", params={"role": "worker", "limit": 1}).json()
    assert len(body["runs"]) == 1
    assert seen[-1]["path"] == "/v1/runs"
    assert seen[-1]["params"]["limit"] == "500"


def test_filter_values_derive_from_run_records_with_counts() -> None:
    """GET /api/filter-values derives every selectable value from the fetched records:
    an unknown role/provider/status is offered because a record carries it, counts are
    per record, empty values are not offered, and superseded counts as cancelled."""
    runs = [
        {
            "run_id": "r1",
            "created_at": "2026-01-01T00:00:00Z",
            "role": "worker",
            "status": "completed",
            "model": "opus",
            "provider": "anthropic",
            "session_id": "s1",
            "cwd": "/a",
        },
        {
            "run_id": "r2",
            "created_at": "2026-01-01T00:00:01Z",
            "role": "reviewer",
            "status": "superseded",
            "error": {"code": "superseded"},
            "model": "gpt",
            "provider": "openai",
            "session_id": "s2",
            "cwd": "",
        },
        {
            "run_id": "r3",
            "created_at": "2026-01-01T00:00:02Z",
            "role": "worker",
            "status": "failed",
            "error": {"code": "timeout"},
            "session_id": "s3",
        },
    ]
    dash, seen = stub_dashboard(runs)
    with dash:
        body = dash.get("/api/filter-values").json()
    assert body["total"] == 3
    values = body["values"]
    assert set(values) == {"source", "provider", "role", "status", "model", "session_id", "cwd"}
    assert values["role"] == {"worker": 2, "reviewer": 1}
    assert values["status"] == {"cancelled": 1, "completed": 1, "failed": 1}
    assert values["provider"] == {"anthropic": 1, "openai": 1}
    assert values["model"] == {"opus": 1, "gpt": 1}
    assert values["session_id"] == {"s1": 1, "s2": 1, "s3": 1}
    assert values["source"] == {"claude-code": 3}
    assert values["cwd"] == {"/a": 1}  # records with no cwd do not offer an empty value
    assert seen[-1]["params"]["limit"] == "500"  # the fetch cap, not the default 100


def test_search_default_limit_is_50_rows() -> None:
    """GET /api/search with no limit forwards 50 to each source (Query(50, le=200))."""
    dash, seen = stub_dashboard(rows(300))
    with dash:
        body = dash.get("/api/search", params={"q": "needle"}).json()
    assert len(body["runs"]) == 50
    assert [p["params"].get("limit") for p in seen if p["path"] == "/v1/search"] == ["50"]


def test_search_limit_max_is_200_rows() -> None:
    """The search limit accepts 200 and rejects 201 (Query(..., le=200))."""
    dash, _ = stub_dashboard(rows(2))
    with dash:
        assert dash.get("/api/search", params={"q": "needle", "limit": 200}).status_code == 200
        assert dash.get("/api/search", params={"q": "needle", "limit": 201}).status_code == 422


def test_dashboard_main_default_host_is_0_0_0_0(monkeypatch: pytest.MonkeyPatch) -> None:
    """The dashboard CLI binds --host to 0.0.0.0 by default (the container inside)."""
    import uvicorn

    from ahawr_runner import dashboard as module

    seen: dict[str, Any] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.delenv("AHAWR_DASHBOARD_BIND", raising=False)
    monkeypatch.delenv("DASHBOARD_LAN_PORT", raising=False)
    assert module.main([]) == 0
    assert seen["host"] == "0.0.0.0"


def test_dashboard_main_default_port_is_8701(monkeypatch: pytest.MonkeyPatch) -> None:
    """The dashboard CLI defaults to port 8701 (--port default)."""
    import uvicorn

    from ahawr_runner import dashboard as module

    seen: dict[str, Any] = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.delenv("AHAWR_DASHBOARD_BIND", raising=False)
    monkeypatch.delenv("DASHBOARD_LAN_PORT", raising=False)
    assert module.main([]) == 0
    assert seen["port"] == 8701


def test_dashboard_main_bind_fallback_is_loopback_when_env_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The startup check sees 127.0.0.1 when AHAWR_DASHBOARD_BIND is absent or empty,
    and the env value when it is set; the loopback fallback is the fail-closed constant."""
    import uvicorn

    from ahawr_runner import dashboard as module

    binds: list[str] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: None)
    monkeypatch.setattr(
        module, "validate_startup", lambda settings, bind_host: binds.append(bind_host)
    )
    monkeypatch.delenv("AHAWR_DASHBOARD_BIND", raising=False)
    monkeypatch.delenv("DASHBOARD_LAN_PORT", raising=False)
    assert module.main([]) == 0
    assert binds == ["127.0.0.1"]
    monkeypatch.setenv("AHAWR_DASHBOARD_BIND", "10.1.2.3")
    assert module.main([]) == 0
    assert binds == ["127.0.0.1", "10.1.2.3"]
    monkeypatch.setenv("AHAWR_DASHBOARD_BIND", "")
    assert module.main([]) == 0
    assert binds == ["127.0.0.1", "10.1.2.3", "127.0.0.1"]


def test_source_state_is_drawn_as_the_client_icon_grey_unless_ok() -> None:
    """#srcstate shows a mark per client (Claude Code for the runner, Hermes, Codex, OpenCode, DeepSeek) in its brand
    colour when the state is ok and grey otherwise; the state text stays in the tooltip and the aria label, the runner is
    shown as "Claude", Codex follows the runner, OpenCode is listed between Codex and DeepSeek with no gating and
    DeepSeek stays grey until a source reports it; an unknown source keeps the text."""
    import re
    from importlib import resources

    html = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")
    assert 'sourceStates(data.sources || {}, await workingSources(' in html
    for name in ("ahawr-runner", "hermes", "codex", "deepseek"):
        assert f'.srcicon.ok[data-src="{name}"]' in html
    assert "#srcstate .srcicon.off { color: var(--src-off); }" in html
    assert 'label: "Claude"' in html and 'label: "ahawr' not in html
    function = html[html.index("function sourceBadge") : html.index("async function loadRuns()")]
    assert 'ok ? "ok" : "off"' in function and "title=" in function and "aria-label=" in function
    assert 'follows: "ahawr-runner"' in html and '"not connected"' in html
    for brand in ("claude", "hermes", "codex", "deepseek"):
        assert re.search(rf"--brand-{brand}: #[0-9a-f]{{6}}", html)
    assert "function runSourceMark(" in html and "runSourceMark(r.source" in html
    assert "SOURCE_LABEL" not in html
    # OpenCode: listed after Codex, before DeepSeek, the official 24x24 mark, no "follows" gating,
    # and its tooltip text comes from the i18n key rather than a literal
    opencode_line = next(ln for ln in html.splitlines() if 'key: "opencode"' in ln)
    assert html.index('key: "codex"') < html.index('key: "opencode"') < html.index('key: "deepseek"')
    assert 'follows' not in opencode_line
    assert '<svg viewBox="0 0 24 24" fill="currentColor">' in opencode_line
    assert "L(`dashboard.srcstate." in html


def test_run_status_is_an_icon_with_the_name_as_tooltip_and_only_running_spins() -> None:
    """A run's status is drawn as an 18 px icon (no dot, no status text); the name is the tooltip and aria label,
    only "running" rotates (not "queued") and reduced motion stops it; the status filter stays on the icon."""
    from importlib import resources

    html = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")
    assert 'class="dot' not in html and ".dot " not in html
    assert ".stmark.running svg { animation: spin" in html and ".stmark.queued svg" not in html
    assert "prefers-reduced-motion: reduce" in html
    for status in ("running", "queued", "completed", "failed", "interrupted", "cancelled"):
        assert f"  {status}: '<" in html
    function = html[html.index("function statusMark") : html.index("function sourceBadge")]
    assert 'title="${esc(name)}"' in function and 'aria-label="${esc(name)}"' in function
    assert 'data-field="status"' in html and 'class="fv stmark' in html


def test_roles_are_drawn_as_gear_icons_with_the_name_as_tooltip() -> None:
    """Architect, Worker, Reviewer, QA and Retrieval are a gear in the role colour with a glyph; the name is the
    tooltip and aria label, a role without a glyph keeps its text, and the role filter stays on the icon."""
    from importlib import resources

    html = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")
    for role in ("architect", "worker", "reviewer", "qa", "retrieval"):
        assert f".rolemark.{role}" in html
    function = html[html.index("function roleMark") : html.index("function roleMark") + 900]
    assert 'title="${esc(name)}"' in function and 'aria-label="${esc(name)}"' in function
    assert "ROLE_GLYPHS.qa_agent = ROLE_GLYPHS.qa" in html
    assert 'data-field="role"' in html and "roleMark(r.role" in html


def test_summary_line_and_timeline_mark_the_hermes_derived_values() -> None:
    """The stats strip prefixes "≈" to cost, context and tok/s only when the run flags them
    (approximate_fields for cost and context, the step-span fallback for tok/s) with a tooltip
    saying how they were derived; the timeline step tooltip shows "≈" for approximate steps;
    a run without any flags keeps the plain numbers, Claude byte-for-byte as before."""
    from importlib import resources

    html = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")
    head = html[html.index("function renderHead") : html.index("function renderOverview")]
    assert '(r.approximate_fields || []).includes(field) ? "≈" : ""' in head
    assert 'approx("cost_usd")}<b>' in head and 'approx("context_tokens")}<b>' in head
    assert 'title="estimated from the usage counters' in head
    assert 'title="derived from the session usage counters' in head
    assert 't.approxTps ? "≈" : ""' in head and 't.approxTps ? \' title="end to end' in head
    totals = html[html.index("function totals") : html.index("function render()")]
    assert "approxTps: false" in totals and "t.approxTps = true" in totals
    overview = html[html.index("function renderOverview") : html.index("function ragStat")]
    assert overview.count('s.approximate ? "≈" : ""') == 2


def test_opencode_status_probe_answers_the_reason_codes_in_order(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The probe reads the flag, then PATH, then the registry, in that order: with the
    opencode_engine flag off it answers engine_disabled without touching PATH or the
    templates; on, a missing binary answers not_installed, a template without its model
    and provider mapping answers provider_missing, all three answer ok. The entry lands
    in every run list whatever the flag says, so the UI renders its icon even when the
    engine is off, and the runner and Hermes states keep their exact values."""
    store = InMemoryBoardStore()

    def refuse_path(name: str) -> str:
        raise AssertionError("the probe read PATH while the flag was off")

    def refuse_registry(**_kwargs: bool) -> list[Any]:
        raise AssertionError("the probe read the templates while the flag was off")

    # the patch targets are strings: they land on the module the test interpreter loaded
    monkeypatch.setattr("shutil.which", refuse_path)
    monkeypatch.setattr("ahawr_runner.dashboard.available_templates", refuse_registry)
    monkeypatch.setattr("ahawr_runner.board_api.get_board_store", lambda: store)
    store.update_hermes_config(None, features_json='{"opencode_engine": {"enabled": false}}')
    with dashboard(client) as dash:
        run_sources = dash.get("/api/runs").json()["sources"]
        search_sources = dash.get("/api/search", params={"q": "calc"}).json()["sources"]
        assert run_sources["opencode"] == "engine_disabled", run_sources
        assert search_sources["opencode"] == "engine_disabled", search_sources
        assert states_without_engine(run_sources) == {"ahawr-runner": "ok", "hermes": "ok"}

        store.update_hermes_config(None, features_json='{"opencode_engine": {"enabled": true}}')
        # the flag is on now, so PATH is read: no binary answers before the registry is
        # consulted, and the patched registry would still raise
        monkeypatch.setattr("shutil.which", lambda name: None)
        assert dash.get("/api/runs").json()["sources"]["opencode"] == "not_installed"
        monkeypatch.setattr("shutil.which", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr("ahawr_runner.dashboard.available_templates", lambda **_kw: [])
        assert dash.get("/api/runs").json()["sources"]["opencode"] == "provider_missing"
        # the real registry offers the template with its model and provider mapping
        monkeypatch.setattr("ahawr_runner.dashboard.available_templates", available_templates)
        assert dash.get("/api/runs").json()["sources"]["opencode"] == "ok"


# ---------------------------------------------------------------- opencode engine status probe
# The target function is ahawr_runner.dashboard.opencode_source_status (T003): the probe adds
# the "opencode" entry to every sources dict. Without it the key is absent and every assertion
# below fails with KeyError, so these tests pin the probe itself, not the fixture.

OPENCODE_RESOLVING_TEMPLATE = {
    "name": "opencode",
    "engine": "cli",
    "model": "{model}",
    "base_url_from": "provider.base_url",
}
OPENCODE_STANDIN_TEMPLATE = {"name": "local", "engine": "openai-chat", "model": "llama"}


def stub_opencode_on_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A PATH holding one stub executable named opencode: the probe only looks the command up
    with shutil.which, which never execs it. shortcut: one-entry PATH, upgrade if the probe
    ever runs the binary."""
    stub = tmp_path / "opencode"
    stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))


def test_opencode_status_probe_ok_when_flag_path_and_template_resolve(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """opencode_source_status (T003) answers ok when all three checks pass: the flag on, a stub
    opencode on PATH, a registry still offering the opencode template with its model and
    provider mapping; the runner and Hermes entries keep their own states."""
    store = InMemoryBoardStore()
    store.update_hermes_config(None, features_json='{"opencode_engine": {"enabled": true}}')
    monkeypatch.setattr("ahawr_runner.board_api.get_board_store", lambda: store)
    monkeypatch.setattr(
        "ahawr_runner.dashboard.available_templates",
        lambda **_kw: [OPENCODE_STANDIN_TEMPLATE, OPENCODE_RESOLVING_TEMPLATE],
    )
    stub_opencode_on_path(monkeypatch, tmp_path)
    with dashboard(client) as dash:
        response = dash.get("/api/runs")
        assert response.status_code == 200, response.text
        sources = response.json()["sources"]
        assert sources["opencode"] == "ok", sources
        assert states_without_engine(sources) == {"ahawr-runner": "ok", "hermes": "ok"}


def test_opencode_status_probe_engine_disabled_keeps_the_existing_source_entries(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the flag off opencode_source_status (T003) answers engine_disabled, and the four
    existing source entries keep their code and label exactly as before the probe: the UI list
    is ahawr-runner/claude-code/Claude, hermes/Hermes, codex/Codex, deepseek/DeepSeek with the
    opencode entry drawn in after codex, whatever the flag says."""
    store = InMemoryBoardStore()
    store.update_hermes_config(None, features_json='{"opencode_engine": {"enabled": false}}')
    monkeypatch.setattr("ahawr_runner.board_api.get_board_store", lambda: store)
    with dashboard(client) as dash:
        response = dash.get("/api/runs")
        assert response.status_code == 200, response.text
        sources = response.json()["sources"]
        assert sources["opencode"] == "engine_disabled", sources
        assert states_without_engine(sources) == {"ahawr-runner": "ok", "hermes": "ok"}

    import re
    from importlib import resources

    html = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")
    entries = re.findall(r'\{ key: "([a-z-]+)", run: "([a-z-]+)", label: "([A-Za-z]+)"', html)
    assert entries == [
        ("ahawr-runner", "claude-code", "Claude"),
        ("hermes", "hermes", "Hermes"),
        ("codex", "codex", "Codex"),
        ("opencode", "opencode", "OpenCode"),
        ("deepseek", "deepseek", "DeepSeek"),
    ], entries


def test_opencode_status_probe_not_installed_when_path_has_no_opencode(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A PATH with no opencode anywhere answers not_installed before the registry is read:
    the patched registry still raises, so the probe never reaches it."""
    store = InMemoryBoardStore()
    store.update_hermes_config(None, features_json='{"opencode_engine": {"enabled": true}}')
    monkeypatch.setattr("ahawr_runner.board_api.get_board_store", lambda: store)

    def refuse_registry(**_kwargs: bool) -> list[Any]:
        raise AssertionError("the probe read the templates with no binary on PATH")

    monkeypatch.setattr("ahawr_runner.dashboard.available_templates", refuse_registry)
    monkeypatch.setenv("PATH", str(tmp_path))  # tmp_path is empty: no opencode on the PATH
    with dashboard(client) as dash:
        response = dash.get("/api/runs")
        assert response.status_code == 200, response.text
        sources = response.json()["sources"]
        assert sources["opencode"] == "not_installed", sources
        assert states_without_engine(sources) == {"ahawr-runner": "ok", "hermes": "ok"}


def test_opencode_status_probe_provider_missing_when_the_template_is_absent(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The binary is on PATH but the provider config has no opencode template, and a template
    row without its model or provider mapping answers provider_missing the same way."""
    store = InMemoryBoardStore()
    store.update_hermes_config(None, features_json='{"opencode_engine": {"enabled": true}}')
    monkeypatch.setattr("ahawr_runner.board_api.get_board_store", lambda: store)
    stub_opencode_on_path(monkeypatch, tmp_path)
    monkeypatch.setattr(
        "ahawr_runner.dashboard.available_templates", lambda **_kw: [OPENCODE_STANDIN_TEMPLATE]
    )
    with dashboard(client) as dash:
        response = dash.get("/api/runs")
        assert response.status_code == 200, response.text
        sources = response.json()["sources"]
        assert sources["opencode"] == "provider_missing", sources
        monkeypatch.setattr(
            "ahawr_runner.dashboard.available_templates",
            lambda **_kw: [{"name": "opencode", "engine": "cli"}],
        )
        assert dash.get("/api/runs").json()["sources"]["opencode"] == "provider_missing"


# ---------------------------------------------------------------- run task-list panel flag
# The gate reads the board feature through ahawr_runner.dashboard._run_task_list_panel_enabled;
# the page build strips the panel markup while the flag is off (docs/task-list-panel.md §6).
def test_run_task_list_panel_flag_reads_fail_closed_and_strips_the_panel_block(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail-closed (docs/task-list-panel.md, section 6): invalid JSON and a store that cannot
    answer leave the flag off; the page build strips the marked panel block while the flag is off,
    and with the flag on the floating shell and the aria-labelled panel container reach the served
    page, with no standalone Tasks button anywhere in the run view. The defaults file ships the
    flag ON, so the off state is set explicitly rather than by an absent features_json."""
    from ahawr_runner import dashboard as dashboard_module

    marked_page = (
        '<div id="run-inspector">\n'
        '<!--run-task-list-panel-->\n<div class="run-task-list-shell">\n'
        '<div class="run-task-list-panel" id="run-task-list" hidden></div>\n</div>\n'
        '<!--/run-task-list-panel-->\n</div>\n'
    )
    stripped = dashboard_module._RUN_TASK_LIST_PANEL_MARKUP.sub("", marked_page)
    assert stripped == '<div id="run-inspector">\n</div>\n', stripped

    store = InMemoryBoardStore()
    monkeypatch.setattr("ahawr_runner.board_api.get_board_store", lambda: store)
    with dashboard(client) as dash:
        store.update_hermes_config(
            None, features_json='{"run_task_list_panel": {"enabled": false}}'
        )
        assert dashboard_module._run_task_list_panel_enabled(store) is False  # flag off
        off_page = dash.get("/").text
        assert "run-task-list-panel" not in off_page
        assert "run-task-list" not in off_page  # button, counter and panel are all stripped

        store.update_hermes_config(None, features_json="not json")
        assert dashboard_module._run_task_list_panel_enabled(store) is False

        store.update_hermes_config(
            None, features_json='{"run_task_list_panel": {"enabled": true}}'
        )
        assert dashboard_module._run_task_list_panel_enabled(store) is True
        on_page = dash.get("/").text
        assert "run-task-list-panel" in on_page
        assert 'class="run-task-list-shell"' in on_page  # the fixed container over the run view
        assert (
            'id="run-task-list" role="dialog" aria-label="${esc(L("run_task_list_panel_label", '
            '"Run task list"))}" hidden' in on_page
        )  # the container the render cycle fills, its aria-label resolved through L()
        assert 'class="tasks"' not in on_page  # T017: no standalone Tasks button in the run view
        assert 'id="run-task-list-count"' not in on_page  # the counter span rode on that button
        header_row = on_page.split('<div class="meta">')[1].split("</div>")[0]
        assert 'class="tasks"' not in header_row  # the run header row has no Tasks button
        assert on_page != off_page

    class _NoBoardStore:
        def hermes_config(self) -> dict[str, Any]:
            raise RuntimeError("no board store behind the dashboard")

    assert dashboard_module._run_task_list_panel_enabled(_NoBoardStore()) is False
