"""Characterization tests for the queue Reset state contract (T004).

They pin the CURRENT behaviour of ``POST /api/board/missions/{id}/reset-run-state``
(board_api.reset_run_state) before any code changes: the confirm gate, the fields
cleared (``_RUN_MARK_FIELDS``) and the fields preserved, the plan staying
byte-identical, the queue untouched (the route does not re-enqueue), the error
mapping of the route, and that no run is started.  In-memory store only: no DSN,
no live URL, no container."""

from __future__ import annotations

import copy
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from ahawr_runner import board_run_mission
from ahawr_runner.api import create_app
from ahawr_runner.board import InMemoryBoardStore, Mission, QueueEntry, never_ran
from ahawr_runner.board_api import _RUN_MARK_FIELDS
from ahawr_runner.board_run_mission import mission_run_eligibility
from ahawr_runner.config import Settings

RESET_URL = "/api/board/missions/m1/reset-run-state"

# The seeded completed mission's plan: two tasks with id, description, depends_on.
PLAN: dict[str, Any] = {
    "tasks": [
        {"id": "T001", "description": "first task", "depends_on": []},
        {"id": "T002", "description": "second task", "depends_on": ["T001"]},
    ]
}


def _seed_completed_mission(store: InMemoryBoardStore) -> None:
    """One completed mission on the queue: the two-task plan, a non-zero task_index
    and every run-mark field set (the seed upsert stamps ``updated_at`` itself)."""
    store._missions["m1"] = Mission(mission_id="m1", state_namespace="sk1", name="Source")
    store._queue["m1"] = QueueEntry(position=0, mission_id="m1", enabled=True)
    store._queue_order.append("m1")
    store.upsert_live_state(
        "sk1",
        None,
        status="completed",
        plan=copy.deepcopy(PLAN),
        task_index=2,
        task_attempt=1,
        worker_session_id="ws-1",
        worker_run_id="wr-1",
        worker_status="done",
        reviewer_session_id="rs-1",
        reviewer_run_id="rr-1",
        reviewer_status="pass",
        architect_session_id="as-1",
        architect_run_id="ar-1",
        architect_status="done",
        review_feedback="feedback",
        last_review_score=4.5,
        last_review_reason="reason",
    )


@pytest.fixture
async def reset_board(
    settings: Settings,
) -> AsyncIterator[tuple[AsyncClient, InMemoryBoardStore]]:
    """A runner app wired to a seeded in-memory board store (no DSN, no network)."""
    store = InMemoryBoardStore()
    _seed_completed_mission(store)
    app = create_app(settings)
    app.state.board_store = store
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, store


async def test_reset_without_confirm_is_refused_and_changes_nothing(
    reset_board: tuple[AsyncClient, InMemoryBoardStore],
) -> None:
    client, store = reset_board
    live = store.get_live_state("sk1")
    assert live is not None
    live_before = live.model_dump()
    queue_before = [entry.model_dump() for entry in store.queue()]
    r = await client.post(RESET_URL)
    assert r.status_code == 403
    assert r.json()["code"] == "guard"
    live = store.get_live_state("sk1")
    assert live is not None
    assert live.model_dump() == live_before
    assert [entry.model_dump() for entry in store.queue()] == queue_before


async def test_reset_with_confirm_clears_the_run_marks_and_keeps_the_plan(
    reset_board: tuple[AsyncClient, InMemoryBoardStore],
) -> None:
    client, store = reset_board
    live = store.get_live_state("sk1")
    assert live is not None
    before = json.dumps(copy.deepcopy(live.plan), sort_keys=True)
    seed_stamp = live.updated_at
    r = await client.post(RESET_URL, params={"confirm": "true"})
    assert r.status_code == 200
    assert r.json() == {
        "mission_id": "m1",
        "status": "active",
        "cleared": sorted(_RUN_MARK_FIELDS),
    }
    live = store.get_live_state("sk1")
    assert live is not None
    # every run mark is cleared, except updated_at: the store upsert re-stamps it
    # (board.InMemoryBoardStore.upsert_live_state always writes a new updated_at)
    for field in _RUN_MARK_FIELDS:
        if field != "updated_at":
            assert getattr(live, field) is None, field
    assert live.updated_at is not None
    assert live.updated_at != seed_stamp
    assert live.status == "active"
    # the complete plan representation (task definitions, descriptions,
    # dependencies) is byte-identical before/after
    assert json.dumps(live.plan, sort_keys=True) == before
    # the review marks are not run marks: they stay
    assert live.review_feedback == "feedback"
    assert live.last_review_score == 4.5
    assert live.last_review_reason == "reason"


async def test_reset_does_not_requeue_the_mission(
    reset_board: tuple[AsyncClient, InMemoryBoardStore],
) -> None:
    client, store = reset_board
    queue_before = [entry.model_dump() for entry in store.queue()]
    r = await client.post(RESET_URL, params={"confirm": "true"})
    assert r.status_code == 200
    # the current reset sets the status "active" and does not re-enqueue as Queued
    assert r.json()["status"] == "active"
    assert [entry.model_dump() for entry in store.queue()] == queue_before


async def test_reset_twice_keeps_exactly_one_queue_entry(
    reset_board: tuple[AsyncClient, InMemoryBoardStore],
) -> None:
    client, store = reset_board
    for _ in range(2):
        r = await client.post(RESET_URL, params={"confirm": "true"})
        assert r.status_code == 200
    entries = [entry for entry in store.queue() if entry.mission_id == "m1"]
    assert len(entries) == 1


async def test_reset_of_an_unknown_mission_is_not_found(
    reset_board: tuple[AsyncClient, InMemoryBoardStore],
) -> None:
    client, _store = reset_board
    r = await client.post(
        "/api/board/missions/nope/reset-run-state", params={"confirm": "true"}
    )
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


async def test_reset_of_a_mission_without_live_state_is_not_found(
    reset_board: tuple[AsyncClient, InMemoryBoardStore],
) -> None:
    client, store = reset_board
    store._missions["m3"] = Mission(mission_id="m3", state_namespace="sk3", name="NoLive")
    r = await client.post(
        "/api/board/missions/m3/reset-run-state", params={"confirm": "true"}
    )
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


async def test_reset_starts_no_run(
    reset_board: tuple[AsyncClient, InMemoryBoardStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reset route starts nothing: the run starter of the run-now route
    (``board_run_mission.run_now``) is never reached by a reset."""
    client, _store = reset_board
    calls: list[Any] = []

    def fake_run_now(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append((args, kwargs))
        return {}

    monkeypatch.setattr(board_run_mission, "run_now", fake_run_now)
    r = await client.post(RESET_URL, params={"confirm": "true"})
    assert r.status_code == 200
    assert calls == []


async def test_reset_eligibility_rule_current_behaviour(
    reset_board: tuple[AsyncClient, InMemoryBoardStore],
) -> None:
    """The eligibility rule (``board_run_mission.mission_run_eligibility``) as it
    is today: ``completed`` before the reset; after it the re-stamped updated_at
    with the active status reads as ``running``, so the reset does not make the
    mission runnable again (a T005 finding)."""
    client, store = reset_board
    assert mission_run_eligibility(store, "m1") == "completed"
    r = await client.post(RESET_URL, params={"confirm": "true"})
    assert r.status_code == 200
    assert mission_run_eligibility(store, "m1") == "running"
    live = store.get_live_state("sk1")
    assert live is not None
    assert never_ran(live) is False