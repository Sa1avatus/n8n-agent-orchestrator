"""RemoteRunManager: the RunManager parts the board stats use, over HTTP (MockTransport)."""

import asyncio
import importlib.util
import json
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from ahawr_runner import remote_manager
from ahawr_runner.api import BATCH_ROUTE_IDS_MAX
from ahawr_runner.remote_manager import (
    BATCH_CHUNK_IDS_MAX,
    NOT_FOUND_CACHE_SIZE,
    NOT_FOUND_TTL_SECONDS,
    SESSION_LIST_CACHE_SIZE,
    SESSION_LIST_TTL_SECONDS,
    STATUS_RECHECK_SECONDS,
    RemoteRunManager,
    RunnerError,
)

PRECHANGE_BACKUP_DIR = "reports/ahawr-runner-stats-optimization-p2-prechange"
PRECHANGE_REMOTE_MANAGER = (
    Path(__file__).resolve().parents[2]
    / PRECHANGE_BACKUP_DIR
    / "ahawr-runner/src/ahawr_runner/remote_manager.py"
)

RUN = {
    "run_id": "run_a", "status": "completed", "role": "worker", "provider": "local",
    "session_id": "s1", "kind": "run",
    "started_at": "2026-10-17T00:00:00+00:00", "finished_at": "2026-10-17T00:30:00+00:00",
    "cost_usd": 0.0,
}
STEP = {
    "seq": 1, "kind": "step", "input_tokens": 10, "output_tokens": 5,
    "cache_read_tokens": 90, "generation_ms": 250,
}
LIVE = {"run_id": "run_live", "status": "running", "session_id": "s_live"}


def manager(calls: list) -> RemoteRunManager:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        assert request.headers["authorization"] == "Bearer k"
        path = request.url.path
        if path == "/v1/runs/run_a":
            # the real GET /v1/runs/{run_id} answers without the list-only fields
            row = {key: value for key, value in RUN.items() if key not in ("provider", "kind")}
            return httpx.Response(200, json=row)
        if path == "/v1/runs/run_old":
            old_worker = {
                "run_id": "run_old", "status": "completed", "role": "worker",
                "model": "qwen3.8-27b",
            }
            return httpx.Response(200, json=old_worker)
        if path == "/v1/runs/run_old_cloud":
            old_reviewer = {
                "run_id": "run_old_cloud", "status": "completed",
                "role": "reviewer", "model": "claude-sonnet-5-5",
            }
            return httpx.Response(200, json=old_reviewer)
        if path == "/v1/runs/run_missing":
            return httpx.Response(404, json={"detail": "not found"})
        if request.method == "POST" and path == "/v1/runs/run_a/cancel":
            return httpx.Response(200, json={"run_id": "run_a", "status": "cancelled"})
        if path == "/v1/runs/run_a/events":
            after = int(request.url.params["after"])
            events = [STEP] if after == 0 else []
            nxt = 1 if events else after
            return httpx.Response(200, json={"run": RUN, "events": events, "next": nxt})
        if path == "/v1/runs/run_live":
            return httpx.Response(200, json={**LIVE, "role": "worker"})
        if path == "/v1/runs/run_live/events":
            after = int(request.url.params["after"])
            events = [STEP] if after == 0 else []
            nxt = 1 if events else after
            return httpx.Response(200, json={"run": LIVE, "events": events, "next": nxt})
        if path == "/v1/runs":
            return httpx.Response(200, json={"runs": [RUN, None]})
        return httpx.Response(404)

    return RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))


def test_get_run_and_missing_run():
    calls: list = []
    m = manager(calls)
    assert m.store.get_run("run_a")["role"] == "worker"
    assert m.store.get_run("run_missing") is None
    m.store.get_run("run_a")
    # a finished run is fetched once: the second read comes from the cache
    assert sum("/v1/runs/run_a" in c and "events" not in c for c in calls) == 1


def test_events_read_pages_until_empty_and_are_cached_when_finished():
    calls: list = []
    m = manager(calls)
    entries, cursor = m.events.read("run_a", 0)
    assert entries == [STEP] and cursor == 1
    n = len(calls)
    assert m.events.read("run_a", 0)[0] == [STEP]
    assert len(calls) == n


def test_list_runs_drops_empty_rows_and_pricing_is_off():
    m = manager([])
    assert [r["run_id"] for r in m.store.list_runs(10, "s1")] == ["run_a"]
    assert m.local_pricing.enabled is False


def test_an_unreachable_runner_gives_empty_results():
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    m = RemoteRunManager("http://runner", transport=httpx.MockTransport(boom))
    assert m.store.get_run("x") is None
    assert m.events.read("x", 0) == ([], 0)
    assert not m.events_cache.data  # a connection failure is not a history, so nothing is cached
    assert m.store.list_runs(5) == []


def test_get_run_has_the_provider_although_the_single_run_endpoint_has_none():
    """The provider the board needs: from the list row, or guessed from the model name."""
    m = manager([])
    run = m.store.get_run("run_a")
    assert run["provider"] == "local" and run["kind"] == "run" and run["cost_usd"] == 0.0
    assert m.store.get_run("run_old")["provider"] == "local"
    assert m.store.get_run("run_old_cloud")["provider"] == "anthropic"


def test_the_list_used_for_the_missing_fields_is_read_once_in_a_while():
    calls: list = []
    m = manager(calls)
    m.store.get_run("run_a")
    m.store.get_run("run_old")
    m.store.get_run("run_old_cloud")
    assert sum(c.endswith("/v1/runs?limit=500") for c in calls) == 1


def test_list_runs_of_a_session_is_cached_within_the_ttl() -> None:
    """Identical (limit, session_id) queries reuse the answer; another session asks again."""
    calls: list[str] = []
    m = manager(calls)
    assert [r["run_id"] for r in m.store.list_runs(500, "s1")] == ["run_a"]
    assert [r["run_id"] for r in m.store.list_runs(500, "s1")] == ["run_a"]
    assert sum(c.startswith("http://runner/v1/runs?") for c in calls) == 1
    m.store.list_runs(500, "s2")
    assert sum(c.startswith("http://runner/v1/runs?") for c in calls) == 2


def test_a_session_list_is_served_from_the_cache_until_the_ttl_expires(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inside the TTL a repeat query skips the runner; past it, the query goes out again."""
    calls: list[str] = []
    clock = {"now": 0.0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/v1/runs":
            return httpx.Response(200, json={"runs": [RUN]})
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])  # same module the manager calls
    assert m.store.list_runs(500, "s1") == [RUN]
    clock["now"] += SESSION_LIST_TTL_SECONDS - 1  # still inside the TTL: the entry answers
    assert m.store.list_runs(500, "s1") == [RUN]
    assert len(calls) == 1
    clock["now"] += SESSION_LIST_TTL_SECONDS  # the entry is past its TTL now
    assert m.store.list_runs(500, "s1") == [RUN]
    assert len(calls) == 2  # the expired entry made the runner asked again


def test_two_sessions_never_share_one_session_list_cache_entry() -> None:
    """One session's rows are never handed to another: each query reaches the runner once."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/v1/runs":
            session = request.url.params.get("session_id")
            if session == "s1":
                return httpx.Response(200, json={"runs": [RUN]})
            if session == "s2":
                return httpx.Response(200, json={"runs": []})
            return httpx.Response(200, json={"runs": []})
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    assert [r["run_id"] for r in m.store.list_runs(500, "s1")] == ["run_a"]
    assert m.store.list_runs(500, "s2") == []  # s1's rows are not reused for s2
    assert [r["run_id"] for r in m.store.list_runs(500, "s1")] == ["run_a"]
    assert m.store.list_runs(500, "s2") == []
    assert len(m.list_cache.data) == 2  # one entry per (limit, session_id), not one shared entry
    assert sum(c.startswith("http://runner/v1/runs?") for c in calls) == 2


def test_a_cached_session_list_expires_after_the_ttl(monkeypatch) -> None:
    """A compaction run created after the cached list is visible once the TTL is past."""
    calls: list[str] = []
    rows = {"runs": [RUN]}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/v1/runs":
            return httpx.Response(200, json={"runs": rows["runs"]})
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    clock = {"now": 0.0}
    monkeypatch.setattr(remote_manager.time, "monotonic", lambda: clock["now"])
    assert [r["run_id"] for r in m.store.list_runs(500, "s1")] == ["run_a"]
    assert len(calls) == 1
    rows["runs"].append({"run_id": "run_compact", "status": "completed"})
    clock["now"] += SESSION_LIST_TTL_SECONDS + 1
    assert [r["run_id"] for r in m.store.list_runs(500, "s1")] == ["run_a", "run_compact"]
    assert len(calls) == 2  # the entry expired: the runner was asked again


def test_a_failed_session_list_is_not_cached() -> None:
    """Non-200 answers are never stored: the next identical query tries the runner again."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(500)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    assert m.store.list_runs(10, "s1") == []
    assert m.store.list_runs(10, "s1") == []
    assert len(calls) == 2


def test_the_session_list_cache_is_bounded_to_its_size() -> None:
    m = manager([])
    for i in range(SESSION_LIST_CACHE_SIZE + 5):
        m.store.list_runs(10, f"s{i}")
    assert len(m.list_cache.data) == SESSION_LIST_CACHE_SIZE


def test_a_definite_404_is_cached_within_the_ttl_and_asked_again_after_it() -> None:
    """The second ask inside the TTL skips the runner; an expired entry makes get_run ask again."""
    calls: list[str] = []
    m = manager(calls)
    assert m.store.get_run("run_missing") is None
    assert m.store.get_run("run_missing") is None
    assert sum("run_missing" in c for c in calls) == 1  # the 404 cache answered the second ask
    expired_at = time.monotonic() - NOT_FOUND_TTL_SECONDS - 1  # force expiry of the cached 404
    m.not_found_cache.put("run_missing", expired_at)
    assert m.store.get_run("run_missing") is None
    assert sum("run_missing" in c for c in calls) == 2  # expired: the runner was asked again


def test_a_confirmed_404_is_repeated_from_the_negative_cache_until_the_ttl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inside the negative TTL the repeat skips the runner; past it, get_run asks again."""
    calls: list[str] = []
    clock = {"now": 0.0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(404, json={"detail": "not found"})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])  # same module the manager calls
    assert m.store.get_run("ghost") is None
    clock["now"] += NOT_FOUND_TTL_SECONDS - 1  # still inside the negative TTL: the cache answers
    assert m.store.get_run("ghost") is None
    assert sum("/v1/runs/ghost" in c for c in calls) == 1
    clock["now"] += NOT_FOUND_TTL_SECONDS  # the entry is expired now
    assert m.store.get_run("ghost") is None
    assert sum("/v1/runs/ghost" in c for c in calls) == 2  # expired: the runner was asked again


def test_transient_answers_leave_no_negative_entry_and_a_later_healthy_get_succeeds() -> None:
    """A timeout, 401, 403 or 5xx is not a 404: nothing is negatively cached and every ask
    reaches the runner; once the runner recovers, get_run serves the record from cache."""
    calls: list[str] = []
    transient: list[int | httpx.HTTPError] = [httpx.ConnectTimeout("timeout"), 401, 403, 500]
    asks = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path != "/v1/runs/reborn":
            return httpx.Response(404)
        if asks["count"] < len(transient):
            answer = transient[asks["count"]]
            asks["count"] += 1
            if isinstance(answer, httpx.HTTPError):
                raise answer
            return httpx.Response(answer)
        return httpx.Response(
            200,
            json={"run_id": "reborn", "status": "completed", "role": "worker", "provider": "local"},
        )

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    for _ in transient:
        assert m.store.get_run("reborn") is None
    assert not m.not_found_cache.data  # timeout/401/403/5xx never enter the negative cache
    calls_before_control = len(calls)
    assert m.store.get_run("vanished") is None  # control: a definite 404 fills that cache
    assert m.store.get_run("vanished") is None  # the repeat of the 404 is answered from the cache
    assert len(calls) == calls_before_control + 1  # only the first ask reached the runner
    assert sum("/v1/runs/reborn" in c for c in calls) == len(transient)
    run = m.store.get_run("reborn")
    assert run and run["status"] == "completed"
    before = len(calls)
    assert m.store.get_run("reborn") is not None
    assert len(calls) == before  # the healthy record is cached: no further ask


def test_transient_get_run_failures_are_never_cached() -> None:
    """500, 403 and a connection error are not a 404: every ask reaches the runner again."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/v1/runs/boom":
            return httpx.Response(500)
        if request.url.path == "/v1/runs/denied":
            return httpx.Response(403)
        raise httpx.ConnectError("down")

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    assert m.store.get_run("boom") is None
    assert m.store.get_run("boom") is None
    assert m.store.get_run("denied") is None
    assert m.store.get_run("denied") is None
    assert m.store.get_run("never") is None  # ConnectError: also not cached
    assert m.store.get_run("never") is None
    assert sum("/v1/runs/boom" in c for c in calls) == 2
    assert sum("/v1/runs/denied" in c for c in calls) == 2
    assert len(calls) == 6


def test_the_negative_404_cache_is_bounded_to_its_size() -> None:
    m = RemoteRunManager(
        "http://runner", "k", transport=httpx.MockTransport(lambda r: httpx.Response(404))
    )
    for i in range(NOT_FOUND_CACHE_SIZE + 5):
        assert m.store.get_run(f"run_absent_{i}") is None
    assert len(m.not_found_cache.data) == NOT_FOUND_CACHE_SIZE


def test_events_of_an_active_run_are_cached_and_grown_from_the_cursor(monkeypatch) -> None:
    """A running run is cached too: inside the cooldown the cache answers without HTTP, after it
    the next read fetches only the events after the saved cursor."""
    calls: list[str] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(remote_manager.time, "monotonic", lambda: clock["now"])
    m = manager(calls)
    assert m.events.read("run_live", 0) == ([STEP], 1)
    assert m.events.read("run_live", 0) == ([STEP], 1)  # inside the cooldown: no request at all
    assert sum("/v1/runs/run_live/events" in c for c in calls) == 2  # only the history pages
    clock["now"] += remote_manager.EVENT_COOLDOWN_SECONDS + 1
    assert m.events.read("run_live", 0) == ([STEP], 1)
    assert len(calls) == 3  # full history pages (after=0, after=1), then one incremental page
    assert sum("after=0" in c for c in calls) == 1  # the warm cache never re-downloads the history
    assert all("/v1/runs/run_live/events" in c for c in calls)


def test_a_warm_active_cache_fetches_only_the_events_after_the_cursor(monkeypatch) -> None:
    """The history of a running run grows: inside the cooldown the cache answers, after it only
    events after the cursor reach the runner."""
    calls: list[str] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(remote_manager.time, "monotonic", lambda: clock["now"])
    history: list[dict[str, int]] = [{"seq": 1, "kind": "step", "input_tokens": 1}]

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/v1/runs/run_live/events":
            after = int(request.url.params["after"])
            page = [event for event in history if event["seq"] > after]
            nxt = max((event["seq"] for event in page), default=after)
            return httpx.Response(200, json={"run": LIVE, "events": page, "next": nxt})
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    entries, cursor = m.events.read("run_live", 0)
    assert [e["seq"] for e in entries] == [1] and cursor == 1
    history.append({"seq": 2, "kind": "step", "input_tokens": 2})
    before = len(calls)
    entries, cursor = m.events.read("run_live", 0)  # inside the cooldown: no request at all
    assert [e["seq"] for e in entries] == [1] and cursor == 1 and len(calls) == before
    clock["now"] += remote_manager.EVENT_COOLDOWN_SECONDS + 1
    entries, cursor = m.events.read("run_live", 0)
    assert [e["seq"] for e in entries] == [1, 2] and cursor == 2
    assert not any("after=0" in url for url in calls[1:])


def test_the_event_cooldown_stays_inside_its_documented_bounds() -> None:
    """The window is clamped: a value outside the bounds is pulled back to the nearest bound."""
    assert remote_manager.EVENT_COOLDOWN_MIN_SECONDS <= remote_manager.EVENT_COOLDOWN_SECONDS
    assert remote_manager.EVENT_COOLDOWN_SECONDS <= remote_manager.EVENT_COOLDOWN_MAX_SECONDS


def test_a_read_one_second_inside_the_window_never_reaches_the_runner(monkeypatch) -> None:
    """The last moment inside the cooldown still answers from the cache; the next second fetches."""
    calls: list[str] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(remote_manager.time, "monotonic", lambda: clock["now"])
    m = manager(calls)
    assert m.events.read("run_live", 0) == ([STEP], 1)
    clock["now"] += remote_manager.EVENT_COOLDOWN_SECONDS - 1
    assert m.events.read("run_live", 0) == ([STEP], 1)
    assert sum("/v1/runs/run_live/events" in c for c in calls) == 2  # only the two history pages
    clock["now"] += 1  # the window is now closed: the runner is reached once
    assert m.events.read("run_live", 0) == ([STEP], 1)
    assert sum("/v1/runs/run_live/events" in c for c in calls) == 3


def test_a_failed_fetch_after_the_window_keeps_the_cache_and_its_stamp(monkeypatch) -> None:
    """A 500 or a 404 after the cooldown is not a success: entries stay, the stamp does not move."""
    calls: list[str] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(remote_manager.time, "monotonic", lambda: clock["now"])
    broken_code = {"status": 0}  # 0: healthy; 500 or 404: a transient failure, nothing is stored

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path != "/v1/runs/run_live/events":
            return httpx.Response(404)
        if broken_code["status"]:
            return httpx.Response(broken_code["status"])
        after = int(request.url.params["after"])
        events = [STEP] if after == 0 else []
        nxt = 1 if events else after
        return httpx.Response(200, json={"run": LIVE, "events": events, "next": nxt})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    assert m.events.read("run_live", 0) == ([STEP], 1)
    clock["now"] += remote_manager.EVENT_COOLDOWN_SECONDS + 1  # the window is closed
    broken_code["status"] = 500
    assert m.events.read("run_live", 0) == ([STEP], 1)  # the 500 is not stored as an empty history
    broken_code["status"] = 404
    assert m.events.read("run_live", 0) == ([STEP], 1)  # a 404 mid-read is transient too
    assert m.events_cache.get("run_live")[3] == 1000.0  # the stamp stayed: no fresh window started
    broken_code["status"] = 0
    assert m.events.read("run_live", 0) == ([STEP], 1)  # asked again at once, no new window
    assert sum("/v1/runs/run_live/events" in c for c in calls) == 5  # history, 500, 404, retry
    assert m.events_cache.get("run_live")[3] == clock["now"]  # only the 200 moved the stamp


def test_appended_events_are_deduplicated_by_their_seq(monkeypatch) -> None:
    """The runner may replay events at the cursor: the cache keeps each seq exactly once."""
    calls: list[str] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(remote_manager.time, "monotonic", lambda: clock["now"])

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/v1/runs/run_live/events":
            events = [{"seq": 1, "kind": "step"}, {"seq": 2, "kind": "step"}]
            return httpx.Response(200, json={"run": LIVE, "events": events, "next": 2})
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    entries, cursor = m.events.read("run_live", 0)  # after=2 replays the same page inside the fetch
    assert [e["seq"] for e in entries] == [1, 2] and cursor == 2
    clock["now"] += remote_manager.EVENT_COOLDOWN_SECONDS + 1  # past the cooldown: the fetch runs
    entries, cursor = m.events.read("run_live", 0)  # warm cache: the replay adds nothing new
    assert [e["seq"] for e in entries] == [1, 2] and cursor == 2
    assert len(calls) == 3


def test_read_with_a_positive_cursor_keeps_the_plain_fetch_semantics() -> None:
    """Cursor callers get a plain runner fetch even when the finished run is cached."""
    calls: list[str] = []
    m = manager(calls)
    m.events.read("run_a", 0)
    assert m.events.read("run_a", 1) == ([], 1)
    event_calls = sum("/v1/runs/run_a/events" in c for c in calls)
    assert event_calls == 3  # after=0, after=1, and the cursor call


def test_a_quiet_finished_run_is_observed_after_a_bounded_metadata_refresh(monkeypatch) -> None:
    """Nothing new at the cursor: the status is refreshed from the run record, not the history."""
    calls: list[str] = []
    clock = {"now": 1000.0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/v1/runs/run_quiet/events":
            after = int(request.url.params["after"])
            events = [STEP] if after == 0 else []
            return httpx.Response(200, json={"events": events, "next": 1 if events else after})
        if request.url.path == "/v1/runs/run_quiet":
            record = {"run_id": "run_quiet", "status": "completed", "provider": "local"}
            return httpx.Response(200, json=record)
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(remote_manager.time, "monotonic", lambda: clock["now"])
    assert m.events.read("run_quiet", 0) == ([STEP], 1)  # the events body carries no status
    assert m.events.read("run_quiet", 0) == ([STEP], 1)  # inside the window: no metadata ask
    assert sum("run_quiet" in c and "events" not in c for c in calls) == 0
    clock["now"] += remote_manager.STATUS_RECHECK_SECONDS + 1
    assert m.events.read("run_quiet", 0) == ([STEP], 1)  # status refreshed from the run record
    assert sum(c == "http://runner/v1/runs/run_quiet" for c in calls) == 1
    before = len(calls)
    assert m.events.read("run_quiet", 0) == ([STEP], 1)  # finished: the immutable cache answers
    assert len(calls) == before
    assert sum("after=0" in c for c in calls) == 1  # the history was downloaded exactly once


def test_the_recheck_clock_does_not_move_with_the_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A run polled every cooldown window keeps its own status-recheck clock: the frequent reads
    move the cooldown stamp, yet the quiet finish is still observed from the run record."""
    calls: list[str] = []
    clock = {"now": 1000.0}
    recheck_deadline = 1000.0 + STATUS_RECHECK_SECONDS
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/v1/runs/run_poll":
            status = "running" if clock["now"] < recheck_deadline else "completed"
            return httpx.Response(
                200, json={"run_id": "run_poll", "status": status, "provider": "local"}
            )
        if request.url.path == "/v1/runs/run_poll/events":
            after = int(request.url.params["after"])
            events = [STEP] if after == 0 else []
            return httpx.Response(200, json={"events": events, "next": 1 if events else after})
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    # bounded: the clock advances by one window per pass, so the loop ends in seconds
    while clock["now"] < recheck_deadline:
        assert m.events.read("run_poll", 0) == ([STEP], 1)
        clock["now"] += remote_manager.EVENT_COOLDOWN_SECONDS  # the dashboard polls every window
    clock["now"] += 1  # past the recheck deadline: the record is asked
    assert m.events.read("run_poll", 0) == ([STEP], 1)
    entry = m.events_cache.get("run_poll")
    assert entry is not None and entry[2] in remote_manager.FINISHED
    assert sum(c.endswith("/v1/runs/run_poll") for c in calls) == 1


def _load_prechange_backup() -> Any:
    """Load the backup copy of remote_manager.py from the pre-change report directory; its
    relative ``from .runs import RunnerError`` resolves against the live package."""
    spec = importlib.util.spec_from_file_location(
        "ahawr_runner.remote_manager_prechange", PRECHANGE_REMOTE_MANAGER
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load the backup copy at {PRECHANGE_REMOTE_MANAGER}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_timeout_after_the_window_is_not_a_success_and_the_cache_stays_warm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A transport failure of the post-window fetch: entries, cursor and the old stamp stay; the
    retry that succeeds is the only fetch that opens a new window."""
    calls: list[str] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    failing = {"down": False}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path != "/v1/runs/run_live/events":
            return httpx.Response(404)
        if failing["down"]:
            raise httpx.ConnectTimeout("runner down")
        after = int(request.url.params["after"])
        events = [STEP] if after == 0 else []
        nxt = 1 if events else after
        return httpx.Response(200, json={"run": LIVE, "events": events, "next": nxt})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    assert m.events.read("run_live", 0) == ([STEP], 1)
    failing["down"] = True  # the runner goes down exactly as the window closes
    clock["now"] += remote_manager.EVENT_COOLDOWN_SECONDS + 1  # the window is closed
    assert m.events.read("run_live", 0) == ([STEP], 1)  # transient: the warm cache answers
    entry = m.events_cache.get("run_live")
    assert entry is not None and entry[3] == 1000.0  # the failed fetch opened no new window
    calls_after_timeout = len(calls)
    failing["down"] = False  # the runner is reachable again: the retry is a success
    clock["now"] += remote_manager.EVENT_COOLDOWN_SECONDS  # the retry is due
    assert m.events.read("run_live", 0) == ([STEP], 1)  # the runner answers: the entry is refreshed
    refreshed = m.events_cache.get("run_live")
    assert refreshed is not None and refreshed[3] == clock["now"]  # the success opened the window
    assert m.events.read("run_live", 0) == ([STEP], 1)
    assert len(calls) == calls_after_timeout + 1  # the retry only: the warm read asked nothing


def test_two_warm_concurrent_reads_after_the_window_fetch_exactly_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Threads racing past the cooldown: the fetch of the first closes the window for the second,
    which answers from the refreshed cache without reaching the runner (no stampede)."""
    calls: list[str] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    seq_two = {"seq": 2, "kind": "step", "input_tokens": 2}
    delay_seconds = 0.05  # bounded: the threads overlap only while the fetch sleeps
    written = {"second_event": False}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path != "/v1/runs/run_live/events":
            return httpx.Response(404)
        after = int(request.url.params["after"])
        page: list[dict[str, Any]] = []
        if after == 0:
            page = [STEP]
        elif after == 1 and written["second_event"]:
            page = [seq_two]
        nxt = after
        for event in page:
            nxt = max(nxt, int(event["seq"]))
        time.sleep(delay_seconds)  # real sleep: the frozen clock keeps the window closed
        return httpx.Response(200, json={"run": LIVE, "events": page, "next": nxt})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    assert m.events.read("run_live", 0) == ([STEP], 1)
    written["second_event"] = True  # the live run wrote an event while the window was open
    clock["now"] += remote_manager.EVENT_COOLDOWN_SECONDS + 1  # closed for both threads
    results: list[tuple[list[dict[str, Any]], int]] = []

    def read_events() -> None:
        results.append(m.events.read("run_live", 0))

    threads = [threading.Thread(target=read_events) for _ in range(2)]
    for thread in threads:
        thread.start()
    join_timeout_seconds = 10.0  # bounded join: the mock handler sleeps at most delay_seconds
    for thread in threads:
        thread.join(timeout=join_timeout_seconds)
    assert not any(thread.is_alive() for thread in threads)
    assert results == [([STEP, seq_two], 2)] * 2
    assert sum("after=1" in url for url in calls) == 2  # the cold probe and one post-window fetch


def test_invalidate_run_drops_the_warm_entry_and_reopens_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The invalidate hook removes the warm entry: the next read refetches, and that fresh fetch
    closes the cooldown window again for the reads that follow."""
    calls: list[str] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    m = manager(calls)
    assert m.events.read("run_live", 0) == ([STEP], 1)
    m.invalidate_run("run_live")
    assert m.events_cache.get("run_live") is None  # the warm entry is gone
    assert m.events.read("run_live", 0) == ([STEP], 1)  # refetched: a new window opened
    before = len(calls)
    assert m.events.read("run_live", 0) == ([STEP], 1)  # inside the new window: no HTTP
    assert len(calls) == before  # pre-change reached the runner again on this read


def test_the_cooldown_probe_fails_against_the_prechange_backup_copy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Change-sensitivity pin: the warm-read-without-HTTP assertion the cooldown tests lean on
    holds on the live code and raises on the backup copy, where a repeat read still fetches."""
    if not PRECHANGE_REMOTE_MANAGER.exists():
        pytest.skip("the pre-change backup copy is not staged at the report path")
    backup = _load_prechange_backup()
    calls: list[str] = []
    clock = {"now": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path != "/v1/runs/run_live/events":
            return httpx.Response(404)
        after = int(request.url.params["after"])
        events = [STEP] if after == 0 else []
        nxt = 1 if events else after
        return httpx.Response(200, json={"run": LIVE, "events": events, "next": nxt})

    m = backup.RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    assert m.events.read("run_live", 0) == ([STEP], 1)
    reached_before = len(calls)
    with pytest.raises(AssertionError):
        # the warm read inside the window must make no request: the backup has no cooldown
        assert m.events.read("run_live", 0) == ([STEP], 1) and len(calls) == reached_before
    assert len(calls) == reached_before + 1  # the backup asked the runner again
    entry = m.events_cache.get("run_live")
    assert entry is not None and len(entry) == 4  # pre-change entry: no separate cooldown stamp


def test_get_and_cancel_go_to_the_runner_over_http():
    import asyncio

    import pytest

    from ahawr_runner.runs import RunnerError

    posted: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/runs/run_live/cancel":
            posted.append(request.url.path)
            return httpx.Response(200, json={"run_id": "run_live", "status": "cancelled"})
        if request.url.path == "/v1/runs/run_live":
            return httpx.Response(200, json={"run_id": "run_live", "status": "running"})
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "", transport=httpx.MockTransport(handler))
    assert m.get("run_live")["status"] == "running"
    with pytest.raises(RunnerError):
        m.get("run_none")
    assert asyncio.run(m.cancel("run_live"))["status"] == "cancelled"
    assert posted == ["/v1/runs/run_live/cancel"]
    with pytest.raises(RunnerError):
        asyncio.run(m.cancel("run_none"))


def test_two_concurrent_reads_of_the_same_cold_key_reach_the_runner_once() -> None:
    """The per-key locks: while one thread cold-fetches, the other waits and hits the cache."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        path = request.url.path
        if path == "/v1/runs/run_a":
            time.sleep(0.05)  # slow enough that the second thread arrives while the first fetches
            return httpx.Response(200, json={**RUN, "provider": "local"})
        if path == "/v1/runs":
            time.sleep(0.05)
            return httpx.Response(200, json={"runs": [RUN]})
        if path == "/v1/runs/run_live/events":
            time.sleep(0.05)
            after = int(request.url.params["after"])
            events = [STEP] if after == 0 else []
            nxt = 1 if events else after
            return httpx.Response(200, json={"run": LIVE, "events": events, "next": nxt})
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))

    def read_all() -> None:
        m.store.get_run("run_a")
        m.store.list_runs(500, "s1")
        m.events.read("run_live", 0)

    threads = [threading.Thread(target=read_all) for _ in range(2)]
    for t in threads:
        t.start()
    join_timeout_seconds = 10.0  # bounded join: the mock handler sleeps at most 0.05 s
    for t in threads:
        t.join(timeout=join_timeout_seconds)
    assert not any(t.is_alive() for t in threads)  # both threads finished inside the bounded join
    assert sum(c == "http://runner/v1/runs/run_a" for c in calls) == 1
    assert sum(c.startswith("http://runner/v1/runs?") for c in calls) == 1  # one query, not two
    assert sum("after=0" in c for c in calls) == 1  # the cold history was downloaded exactly once


def test_concurrent_reads_of_one_cold_events_key_fetch_exactly_once() -> None:
    """Three threads cold-read the same run id: the runner is asked exactly once, the cache entry
    of that key is stored clean and every thread gets the same history."""
    calls: list[str] = []
    calls_lock = threading.Lock()
    delay_seconds = 0.05  # bounded: long enough that the later threads wait on the key lock

    def handler(request: httpx.Request) -> httpx.Response:
        with calls_lock:
            calls.append(str(request.url))
        time.sleep(delay_seconds)
        if request.url.path == "/v1/runs/run_idle/events":
            body: dict[str, Any] = {"run": {"status": "completed"}, "events": [], "next": 0}
            return httpx.Response(200, json=body)
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    results: list[Any] = []

    def read() -> None:
        results.append(m.events.read("run_idle", 0))

    threads = [threading.Thread(target=read) for _ in range(3)]
    for t in threads:
        t.start()
    join_timeout_seconds = 10.0  # bounded join: the mock never blocks longer than delay_seconds
    for t in threads:
        t.join(timeout=join_timeout_seconds)
    assert not any(t.is_alive() for t in threads)
    assert len(calls) == 1  # exactly one transport call for the cold key: no duplicated cold read
    assert results == [([], 0)] * 3
    entry = m.events_cache.get("run_idle")
    assert entry is not None
    assert entry[0] == [] and entry[1] == 0 and entry[2] in remote_manager.FINISHED


def test_transient_failure_never_enters_the_events_or_index_cache() -> None:
    """A 500 on events or the list is not stored: every ask reaches the runner again."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(500)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    assert m.events.read("run_x", 0) == ([], 0)
    assert len(m.events_cache.data) == 0  # the empty result was not stored as a history
    assert m.list_index() == {} and m.list_index() == {}
    assert sum(c.endswith("/v1/runs?limit=500") for c in calls) == 2  # the failure was not cached


def test_cancel_invalidates_the_caches_of_that_run() -> None:
    """After a cancel the record, events and negative entry are dropped: the next read re-asks."""
    calls: list[str] = []
    m = manager(calls)
    assert m.store.get_run("run_a") is not None
    m.events.read("run_a", 0)
    assert len(m.runs.data) == 1 and len(m.events_cache.data) == 1
    assert asyncio.run(m.cancel("run_a"))["status"] == "cancelled"
    assert len(m.runs.data) == 0 and len(m.events_cache.data) == 0
    m.store.get_run("run_a")
    assert sum(c == "http://runner/v1/runs/run_a" for c in calls) == 2


def test_fetch_runs_batch_chunks_dedups_and_feeds_missing_ids_into_the_negative_cache() -> None:
    """Ids above the chunk limit reach the runner in chunks; repeat ids are asked once; ids the
    batch reported missing enter the negative 404 cache: the runner is not asked again."""
    known = {"run_a", "run_old"}
    ids = ["run_a", "run_old", "run_a"] + [f"run_x{i}" for i in range(201)]  # 203 unique ids
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url}")
        if request.method == "POST" and request.url.path == "/v1/runs/batch":
            chunk = json.loads(request.content)["run_ids"]
            assert len(chunk) <= BATCH_CHUNK_IDS_MAX
            found = [
                {"run_id": r, "status": "completed", "role": "worker", "provider": "local",
                 "session_id": "s1"}
                for r in chunk if r in known
            ]
            return httpx.Response(200, json={
                "found": found,
                "missing_ids": [r for r in chunk if r not in known],
                "compactions": [{"run_id": "compact_1", "status": "completed", "kind": "compact"}],
            })
        return httpx.Response(404)  # a per-id GET: the batch client must never reach here

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    result = m.fetch_runs_batch(ids)
    assert sum("batch" in c for c in calls) == 2  # 203 unique ids: chunks of 200 and 3
    assert len(result["found"]) == 2 and len(result["missing_ids"]) == 201
    assert len(result["compactions"]) == 1  # both chunks reported the same compaction row once
    before = len(calls)
    assert m.store.get_run("run_x200") is None  # the negative cache answers, no HTTP
    assert m.store.get_run("run_a")["role"] == "worker"  # the batch record feeds the run cache
    assert len(calls) == before
    assert len(m.not_found_cache.data) == 201  # every miss is remembered


def test_fetch_runs_batch_failure_raises_with_reason_and_no_per_id_fallback() -> None:
    """The batch answer is never silently emptied: a 500 raises with the status, a connection
    failure raises with the reason; no hidden per-id loop runs after the failed batch."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(500, json={"detail": "runner busy"})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    with pytest.raises(RunnerError) as exc:
        m.fetch_runs_batch(["run_a", "run_b"])
    assert exc.value.code == "batch_failed" and exc.value.status_code == 502
    assert "500" in str(exc.value)
    assert all("batch" in c for c in calls)  # the failure did not fall back to per-id GETs

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    m = RemoteRunManager("http://runner", transport=httpx.MockTransport(boom))
    with pytest.raises(RunnerError) as exc:
        m.fetch_runs_batch(["run_a"])
    assert exc.value.code == "runner_unreachable"


def test_a_failed_second_chunk_raises_with_the_reason_and_no_per_id_get_follows() -> None:
    """Chunking never swallows a failure: the second chunk answering 503 raises with the status,
    and no hidden per-id loop runs after it (the good chunk is not turned into a partial answer)."""
    calls: list[str] = []
    chunk_sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url}")
        if request.url.path != "/v1/runs/batch":
            return httpx.Response(404)  # a per-id GET: the batch client must never reach here
        chunk = json.loads(request.content)["run_ids"]
        chunk_sizes.append(len(chunk))
        if len(chunk) < BATCH_CHUNK_IDS_MAX:
            return httpx.Response(503, json={"detail": "runner busy"})  # the last chunk fails
        return httpx.Response(200, json={
            "found": [{"run_id": r, "status": "completed", "role": "worker",
                       "provider": "local", "session_id": "s1"} for r in chunk],
            "missing_ids": [],
            "compactions": [],
        })

    ids = [f"run_c{i}" for i in range(201)]  # 200 ids in the first chunk, one in the second
    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    with pytest.raises(RunnerError) as exc:
        m.fetch_runs_batch(ids)
    assert exc.value.code == "batch_failed" and "503" in str(exc.value)
    assert chunk_sizes == [BATCH_CHUNK_IDS_MAX, 1]
    assert sum(c.startswith("POST") for c in calls) == 2  # two chunks, no per-id GET fallback


def test_fetch_runs_batch_reuses_the_caches_and_a_repeat_reaches_the_runner_zero_times() -> None:
    """Cache reuse of the batch client: a run already in the run cache is not sent in the chunk, a
    duplicate id is asked once, and a repeat of the same ids answers from the caches with no HTTP.
    """
    calls: list[str] = []
    chunks: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url}")
        if request.method == "POST" and request.url.path == "/v1/runs/batch":
            chunk = json.loads(request.content)["run_ids"]
            chunks.append(chunk)
            return httpx.Response(200, json={
                "found": [{"run_id": r, "status": "completed", "role": "worker",
                           "provider": "local", "session_id": "s1"}
                          for r in chunk if r == "run_a"],
                "missing_ids": [r for r in chunk if r == "run_missing"],
                "compactions": [],
            })
        if request.url.path == "/v1/runs/run_a":
            return httpx.Response(
                200, json={"run_id": "run_a", "status": "completed", "role": "worker"}
            )
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    warm = m.store.get_run("run_a")
    assert warm is not None and warm["status"] == "completed"  # warm from the GET only
    result = m.fetch_runs_batch(["run_a", "run_a", "run_missing"])
    assert chunks == [["run_missing"]]  # run_a was cached, the duplicate id collapsed
    assert [r["run_id"] for r in result["found"]] == ["run_a"]
    assert result["missing_ids"] == ["run_missing"]
    before = len(calls)
    again = m.fetch_runs_batch(["run_a", "run_a", "run_missing"])
    assert len(calls) == before  # the repeat: run cache plus negative cache, no HTTP at all
    assert [r["run_id"] for r in again["found"]] == ["run_a"]
    assert again["missing_ids"] == ["run_missing"]
    assert m.store.get_run("run_a") is not None and m.store.get_run("run_missing") is None
    assert len(calls) == before  # finished-run reads answer from the caches, not the network


def test_a_batch_post_refused_by_auth_raises_and_caches_no_id() -> None:
    """A wrong bearer is an error, not an empty answer: no id is reported missing, nothing is
    cached, and no per-id GET runs behind the refused POST."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.headers.get("authorization") != "Bearer good-key":
            return httpx.Response(401, json={"code": "unauthorized", "detail": "bad key"})
        return httpx.Response(404, json={"detail": "the batch route is not mounted"})

    m = RemoteRunManager("http://runner", "wrong-key", transport=httpx.MockTransport(handler))
    with pytest.raises(RunnerError) as exc:
        m.fetch_runs_batch(["run_a", "run_b"])
    assert exc.value.code == "batch_failed" and "401" in str(exc.value)
    assert not m.runs.data and not m.not_found_cache.data  # a refused call caches no ids
    assert calls == ["POST /v1/runs/batch"]  # refused once: no per-id GET fallback behind it


def test_an_empty_id_list_posts_nothing_and_leaves_every_cache_empty() -> None:
    """An empty list never reaches the route: the client posts nothing rather than an empty body
    the route would refuse with 422."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        return httpx.Response(422, json={"detail": "run_ids must be a non-empty list"})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    assert m.fetch_runs_batch([]) == {"found": [], "missing_ids": [], "compactions": []}
    assert not calls and not m.runs.data and not m.not_found_cache.data
    assert not any(m.diagnostics.snapshot()[key] for key in remote_manager.DIAGNOSTIC_KEYS)


def test_the_chunk_boundary_posts_one_post_at_the_limit_and_splits_just_above_it() -> None:
    """Ids exactly at the chunk limit go out in one POST; one id over it becomes its own chunk;
    no chunk of a bigger batch ever carries more ids than the route accepts."""
    posted: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/runs/batch":
            return httpx.Response(404, json={"detail": "per-id reads are not reached"})
        chunk = json.loads(request.content)["run_ids"]
        assert len(chunk) <= BATCH_ROUTE_IDS_MAX, f"{len(chunk)} ids in one POST"
        posted.append(len(chunk))
        return httpx.Response(200, json={"found": [], "missing_ids": chunk, "compactions": []})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    m.fetch_runs_batch([f"at_{index}" for index in range(BATCH_CHUNK_IDS_MAX)])
    m.fetch_runs_batch([f"over_{index}" for index in range(BATCH_CHUNK_IDS_MAX + 1)])
    m.fetch_runs_batch([f"many_{index}" for index in range(2 * BATCH_CHUNK_IDS_MAX + 1)])
    assert posted == [
        BATCH_CHUNK_IDS_MAX,  # exactly the limit: one POST, not two
        BATCH_CHUNK_IDS_MAX, 1,  # one id over the limit travels as its own chunk
        BATCH_CHUNK_IDS_MAX, BATCH_CHUNK_IDS_MAX, 1,
    ]
    assert BATCH_CHUNK_IDS_MAX <= BATCH_ROUTE_IDS_MAX  # a chunk the route never refuses


def test_duplicate_ids_across_chunks_are_asked_once_and_reported_once() -> None:
    """500 entries of 250 unique ids reach the runner as 200 + 50 ids: each id is asked once per
    chunk and reported missing once, never twice."""
    known = {"run_0", "run_1"}
    posted: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/runs/batch":
            return httpx.Response(404, json={"detail": "per-id reads are not reached"})
        chunk = json.loads(request.content)["run_ids"]
        posted.append(chunk)
        return httpx.Response(200, json={
            "found": [{"run_id": run_id, "status": "completed", "role": "worker",
                       "provider": "local", "session_id": "s1"}
                      for run_id in chunk if run_id in known],
            "missing_ids": [run_id for run_id in chunk if run_id not in known],
            "compactions": [],
        })

    ids = [f"run_{index}" for index in range(250)] * 2  # 500 entries, 250 unique ids
    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    answer = m.fetch_runs_batch(ids)
    assert [len(chunk) for chunk in posted] == [BATCH_CHUNK_IDS_MAX, 50]
    assert all(len(chunk) == len(set(chunk)) for chunk in posted)  # the repeats collapsed
    assert len(answer["missing_ids"]) == 248
    assert len(answer["missing_ids"]) == len(set(answer["missing_ids"]))  # reported once
    assert {run["run_id"] for run in answer["found"]} == known


def test_partial_chunk_answers_merge_without_losing_an_asked_id() -> None:
    """201 ids spread over two chunks where neither answers everything: every asked id lands in
    exactly one of found or missing_ids, in the order the chunks were posted."""
    known = {"run_ok1", "run_ok2", "run_ok3"}
    posted: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/runs/batch":
            return httpx.Response(404, json={"detail": "per-id reads are not reached"})
        chunk = json.loads(request.content)["run_ids"]
        posted.append(len(chunk))
        return httpx.Response(200, json={
            "found": [{"run_id": run_id, "status": "completed", "role": "worker",
                       "provider": "local", "session_id": "s1"}
                      for run_id in chunk if run_id in known],
            "missing_ids": [run_id for run_id in chunk if run_id not in known],
            "compactions": [],
        })

    ids = ["run_ok1", "run_ok2"] + [f"run_g{index}" for index in range(198)] + ["run_ok3"]
    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    answer = m.fetch_runs_batch(ids)
    assert posted == [BATCH_CHUNK_IDS_MAX, 1]  # the 201st id is the second chunk, answered late
    assert [run["run_id"] for run in answer["found"]] == ["run_ok1", "run_ok2", "run_ok3"]
    assert len(answer["missing_ids"]) == 198
    assert len(answer["found"]) + len(answer["missing_ids"]) == len(set(ids))  # nothing dropped


def test_a_200_batch_body_that_is_not_an_object_raises_and_caches_nothing() -> None:
    """A chunk that answers 200 with a JSON array is a malformed answer, not an empty one: the
    client raises with the reason instead of walking ``found``/``missing_ids`` off a list, and no
    per-id GET is reached afterwards."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        if request.url.path != "/v1/runs/batch":
            return httpx.Response(404, json={"detail": "per-id reads are not reached"})
        return httpx.Response(200, json=[])

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    with pytest.raises(RunnerError) as raised:
        m.fetch_runs_batch(["run_a", "run_b"])
    assert raised.value.code == "batch_failed" and raised.value.status_code == 502
    assert not m.runs.data and not m.not_found_cache.data  # nothing is cached from a bad answer
    assert m.diagnostics.snapshot()["batch_missing_ids"] == 0
    assert calls == ["POST /v1/runs/batch"]  # the failed chunk stops the batch, no per-id loop


def test_an_asked_id_accounted_for_neither_way_is_reported_missing_once() -> None:
    """The merged answer must cover every asked id: an id the chunk neither found nor reported
    missing is reported missing, ids the caller never asked are not reported, and a partial
    answer is no definite 404, so the id is not cooled down in the negative cache and is asked
    again on the next batch."""
    posted: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/runs/batch":
            return httpx.Response(404, json={"detail": "per-id reads are not reached"})
        posted.append(json.loads(request.content)["run_ids"])
        return httpx.Response(200, json={
            "found": [{"run_id": "run_half", "status": "completed", "role": "worker",
                       "provider": "local", "session_id": "s1"}],
            "missing_ids": ["run_never_asked"],
            "compactions": [],
        })

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    answer = m.fetch_runs_batch(["run_half", "run_dropped"])
    assert answer["missing_ids"] == ["run_dropped"]
    assert "run_never_asked" not in answer["missing_ids"]  # an id never asked is not reported
    assert m.diagnostics.snapshot()["batch_missing_ids"] == 1
    assert "run_dropped" not in m.not_found_cache.data  # a partial answer is not a definite 404
    m.fetch_runs_batch(["run_dropped"])
    assert posted[1] == ["run_dropped"]  # asked again, not cooled down


def test_a_compaction_row_keeps_the_provider_of_its_list_row() -> None:
    """The compaction rows of a batch get the list fields like every other record: the local
    compaction of a session counts as local in the cost figures, not as a cloud run."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/v1/runs/batch":
            return httpx.Response(200, json={
                "found": [{"run_id": "run_a", "status": "completed", "role": "worker",
                           "provider": "local", "session_id": "s1"}],
                "missing_ids": [],
                "compactions": [{"run_id": "compact_1", "status": "completed",
                                 "kind": "compact", "session_id": "s1"}],
            })
        if request.url.path == "/v1/runs":
            return httpx.Response(200, json={"runs": [
                {"run_id": "compact_1", "provider": "local", "kind": "compact",
                 "session_id": "s1", "status": "completed"},
            ]})
        return httpx.Response(404, json={"detail": "per-id reads are not reached"})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    answer = m.fetch_runs_batch(["run_a"])
    assert answer["compactions"][0]["provider"] == "local"
    assert calls == ["/v1/runs/batch", "/v1/runs"]  # one index fetch, no per-id GET


def test_compactions_repeated_by_two_chunks_are_merged_into_one_answer() -> None:
    """Both chunks of a batch report the compaction of the same session, and the last chunk carries
    a second session's compaction too: the merged answer holds each compaction exactly once."""
    posted: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/runs/batch":
            return httpx.Response(404, json={"detail": "per-id reads are not reached"})
        chunk = json.loads(request.content)["run_ids"]
        posted.append(len(chunk))
        compactions = [{"run_id": "compact_s1", "status": "completed", "kind": "compact",
                       "session_id": "s1"}]
        if len(chunk) < BATCH_CHUNK_IDS_MAX:  # the last chunk of the batch
            compactions.append({"run_id": "compact_s2", "status": "completed",
                                "kind": "compact", "session_id": "s2"})
        return httpx.Response(200, json={
            "found": [{"run_id": run_id, "status": "completed", "role": "worker",
                       "provider": "local", "session_id": "s1"} for run_id in chunk],
            "missing_ids": [],
            "compactions": compactions,
        })

    ids = [f"run_{index}" for index in range(250)]
    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    answer = m.fetch_runs_batch(ids)
    assert posted == [BATCH_CHUNK_IDS_MAX, 50]
    assert sorted(run["run_id"] for run in answer["compactions"]) == ["compact_s1", "compact_s2"]


def test_a_finished_run_is_cached_while_an_active_one_is_asked_again() -> None:
    """Cache hit/miss of the batch client: a finished record is warm for the next call, a run still
    in progress is not, because its record changes before the board reads it again."""
    posted: list[list[str]] = []
    status_by_id = {"run_done": "completed", "run_live": "running"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/runs/batch":
            return httpx.Response(404, json={"detail": "per-id reads are not reached"})
        chunk = json.loads(request.content)["run_ids"]
        posted.append(chunk)
        # the mock answers only the ids it was asked for, as the real route does
        return httpx.Response(200, json={
            "found": [{"run_id": run_id, "status": status_by_id[run_id], "role": "worker",
                       "provider": "local", "session_id": "s1"}
                      for run_id in chunk if run_id in status_by_id],
            "missing_ids": [run_id for run_id in chunk if run_id not in status_by_id],
            "compactions": [],
        })

    ids = ["run_done", "run_live"]
    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    m.fetch_runs_batch(ids)
    answer = m.fetch_runs_batch(ids)
    assert posted == [ids, ["run_live"]]  # the finished record is warm, the active one asked again
    counters = m.diagnostics.snapshot()
    assert counters["batch_cache_hits"] == 1 and counters["batch_calls"] == 2
    assert m.runs.get("run_done") is not None and m.runs.get("run_live") is None
    assert sorted(run["run_id"] for run in answer["found"]) == ["run_done", "run_live"]


def test_a_missing_id_is_skipped_until_the_negative_ttl_expires(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A batch-reported missing id cools down in the negative cache: inside the TTL the client asks
    the runner nothing, after the TTL it asks again, so the negative answer is not permanent."""
    clock = {"now": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])  # same module the manager calls
    posted: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/runs/batch":
            return httpx.Response(404, json={"detail": "per-id reads are not reached"})
        chunk = json.loads(request.content)["run_ids"]
        posted.append(chunk)
        return httpx.Response(200, json={"found": [], "missing_ids": chunk, "compactions": []})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    m.fetch_runs_batch(["run_gone"])
    clock["now"] += NOT_FOUND_TTL_SECONDS - 1  # still inside the cooldown
    assert m.fetch_runs_batch(["run_gone", "run_gone"])["missing_ids"] == ["run_gone"]
    assert posted == [["run_gone"]]  # the negative cache answers: no POST at all
    clock["now"] += 2  # past the TTL: the runner is asked again
    assert m.fetch_runs_batch(["run_gone"])["missing_ids"] == ["run_gone"]
    assert posted == [["run_gone"], ["run_gone"]]
    counters = m.diagnostics.snapshot()
    assert counters["batch_negative_skips"] == 1 and counters["batch_calls"] == 2


def test_a_timeout_of_a_batch_post_raises_with_the_reason_and_caches_nothing() -> None:
    """A chunk the runner never answers is an error, not an empty batch: no id is cached as missing
    and no per-id GET is tried after the timeout."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        raise httpx.ReadTimeout("the runner did not answer in time")

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    with pytest.raises(RunnerError) as exc:
        m.fetch_runs_batch(["run_a", "run_b"])
    assert exc.value.code == "runner_unreachable" and exc.value.status_code == 502
    assert not m.runs.data and not m.not_found_cache.data  # a timeout is not a "run does not exist"
    assert calls == ["/v1/runs/batch"]  # bounded: one chunk, no per-id GET behind it


def test_a_404_from_the_batch_route_is_not_taken_for_missing_ids() -> None:
    """The batch route answering 404 is an error, not an empty answer: the asked ids are not pushed
    into the negative cache and no per-id GET rescues the failed batch."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url.path}")
        return httpx.Response(404, json={"detail": "not found"})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    with pytest.raises(RunnerError) as exc:
        m.fetch_runs_batch(["run_a", "run_b"])
    assert exc.value.code == "batch_failed" and "404" in str(exc.value)
    assert not m.not_found_cache.data and not m.runs.data  # no id cached on a refused route
    assert calls == ["POST /v1/runs/batch"]  # the refused batch is not answered by per-id GETs


def test_a_failed_last_chunk_leaves_the_cache_consistent_for_a_clean_retry() -> None:
    """The last chunk failing raises rather than returning a half-batch; the ids the first chunk
    did answer stay warm, and the retry posts only the chunk that failed, never a per-id GET."""
    paths: list[str] = []
    posted: list[int] = []
    healthy = {"answer": False}

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(f"{request.method} {request.url.path}")
        if request.url.path != "/v1/runs/batch":
            return httpx.Response(404, json={"detail": "per-id reads are not reached"})
        chunk = json.loads(request.content)["run_ids"]
        posted.append(len(chunk))
        if not healthy["answer"] and len(chunk) < BATCH_CHUNK_IDS_MAX:
            return httpx.Response(502, json={"detail": "runner busy"})
        return httpx.Response(200, json={
            "found": [{"run_id": run_id, "status": "completed", "role": "worker",
                       "provider": "local", "session_id": "s1"} for run_id in chunk],
            "missing_ids": [],
            "compactions": [],
        })

    ids = [f"run_retry{index}" for index in range(BATCH_CHUNK_IDS_MAX + 1)]
    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    with pytest.raises(RunnerError) as exc:
        m.fetch_runs_batch(ids)
    assert exc.value.code == "batch_failed" and "502" in str(exc.value)
    assert len(m.runs.data) == BATCH_CHUNK_IDS_MAX  # only the answered chunk is warm, nothing else
    healthy["answer"] = True  # the runner is healthy again
    answer = m.fetch_runs_batch(ids)
    assert posted == [BATCH_CHUNK_IDS_MAX, 1, 1]  # the retry asks only the chunk that failed
    assert len(answer["found"]) == BATCH_CHUNK_IDS_MAX + 1  # warm records + the fresh chunk
    assert all(path == "POST /v1/runs/batch" for path in paths)  # no per-id GET rescue anywhere
    assert m.diagnostics.snapshot()["batch_calls"] == 3


def test_the_batch_probe_fails_against_the_prechange_backup_copy() -> None:
    """Change-sensitivity pin for the batch tests: the backup copy has no batch client, so the
    chunk/dedup/negative-cache assertions hold only on the live code."""
    if not PRECHANGE_REMOTE_MANAGER.exists():
        pytest.skip("the pre-change backup copy is not staged at the report path")
    backup = _load_prechange_backup()
    assert not hasattr(backup, "BATCH_CHUNK_IDS_MAX") and not hasattr(backup, "fetch_runs_batch")
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url}")
        return httpx.Response(404)  # the backup answers only per-id GETs

    m = backup.RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    with pytest.raises(AttributeError):
        m.fetch_runs_batch(["run_a", "run_b"])
    assert not any("batch" in c for c in calls)  # the backup never posts to the batch route
    for run_id in ("run_a", "run_b", "run_c"):  # bounded: three ids
        assert m.store.get_run(run_id) is None  # the backup has only the per-id GET path
    assert sum(c.endswith("/v1/runs/run_a") for c in calls) == 1  # the N+1 the batch replaced


def test_diagnostics_hold_fixed_keys_and_batch_sizes_with_no_id_lists() -> None:
    """The counters of the batch path: the keys are fixed, the chunk size is the largest number
    rather than a list per call, and the snapshot holds counts, never ids or secrets."""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method} {request.url}")
        if request.method == "POST" and request.url.path == "/v1/runs/batch":
            chunk = json.loads(request.content)["run_ids"]
            return httpx.Response(200, json={
                "found": [{"run_id": r, "status": "completed", "role": "worker",
                           "provider": "local", "session_id": "s1"}
                          for r in chunk if r != "run_missing"],
                "missing_ids": [r for r in chunk if r == "run_missing"],
                "compactions": [],
            })
        return httpx.Response(404)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    m.fetch_runs_batch(["run_a", "run_a", "run_b", "run_missing"])
    first = m.diagnostics.snapshot()
    assert set(first) == set(remote_manager.DIAGNOSTIC_KEYS)
    assert first["batch_calls"] == 1 and first["batch_ids_posted"] == 3
    assert first["batch_max_ids"] == 3 and first["batch_missing_ids"] == 1
    assert first["batch_cache_hits"] == 0 and first["batch_negative_skips"] == 0
    m.fetch_runs_batch(["run_a", "run_missing"])  # every id is warm now: no POST needed
    second = m.diagnostics.snapshot()
    assert second["batch_calls"] == 1  # the repeat asked for nothing
    assert second["batch_cache_hits"] == 1 and second["batch_negative_skips"] == 1
    assert not any("run_" in key for key in second)  # keys are fixed, never one key per run id


def test_diagnostics_count_event_refreshes_fetched_and_skipped() -> None:
    """The cold read fetches two pages, the read inside the cooldown answers from the cache and
    is counted as a skip: the counters show it without any per-id line in the log."""
    calls: list[str] = []
    m = manager(calls)
    m.events.read("run_live", 0)
    m.events.read("run_live", 0)
    counters = m.diagnostics.snapshot()
    assert counters["event_fetches"] == 2  # pages after=0 and after=1 of the cold read
    assert counters["event_refresh_skips"] == 1  # inside EVENT_COOLDOWN_SECONDS: no HTTP
    assert sum("/events" in call for call in calls) == 2
    assert set(counters) == set(remote_manager.DIAGNOSTIC_KEYS)


def test_the_figure_events_of_a_finished_run_are_asked_once_for_any_number_of_runs() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.params["after"] != "0":
            return httpx.Response(200, json={"events": [], "run": {"status": "completed"}})
        events = [
            {"seq": 1, "kind": "text", "text": "x" * 100},
            {"seq": 2, "kind": "step", "output_tokens": 7, "text": "x" * 100},
        ]
        body = {"events": events, "next": 2, "run": {"status": "completed"}}
        return httpx.Response(200, json=body)

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    ids = [f"run_{i}" for i in range(500)]  # more runs than the full-event cache holds
    for run_id in ids:
        assert m.events.read_for_stats(run_id) == [{"kind": "step", "output_tokens": 7}]
    first_pass = len(calls)
    for run_id in ids:
        m.events.read_for_stats(run_id)
    assert len(calls) == first_pass


def test_the_figure_events_of_a_running_or_unanswered_run_are_not_kept() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "run_down" in str(request.url):
            return httpx.Response(500)
        return httpx.Response(200, json={"events": [], "run": {"status": "running"}})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    assert m.events.read_for_stats("run_down") == []
    assert m.events.read_for_stats("run_live") == []
    assert len(m.stats_events.data) == 0


def test_the_compactions_of_a_quiet_session_are_asked_once_and_of_a_recent_one_again() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        session_id = request.url.params["session_id"]
        calls.append(session_id)
        recent = session_id.startswith("new")
        finished = datetime.now(UTC).isoformat() if recent else "2020-01-01T00:00:00+00:00"
        row = {"run_id": f"c_{session_id}", "kind": "compact", "status": "completed",
               "finished_at": finished}
        return httpx.Response(200, json={"runs": [row]})

    m = RemoteRunManager("http://runner", "k", transport=httpx.MockTransport(handler))
    ids = [f"old_{i}" for i in range(100)] + ["new_1"]  # more than the list cache holds
    for _ in range(2):
        for session_id in ids:
            assert [r["run_id"] for r in m.store.compactions_of(session_id)] == [f"c_{session_id}"]
        m.list_cache.data.clear()  # the 10 s list cache has expired between two passes
    assert calls.count("old_0") == 1
    assert calls.count("new_1") == 2
