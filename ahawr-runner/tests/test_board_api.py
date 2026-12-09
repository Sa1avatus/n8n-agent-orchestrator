"""The mission-board HTTP routes (ahawr_runner/board_api.py): optimistic
locking (409 on a version drift), the confirm gate on dangerous actions,
every write landing in board.changelog, and the 503 with no DSN when the
backend is unavailable.  T015 adds the 409/403/503 mapping on the stats and
readiness routes, the start blocked by an error without confirmation, the
rollback success and conflict, and the dangerous values (script tags and
quotes) answered as data with the HTML/JS never interpolating them
unescaped (board.js uses ``esc()`` for every ``innerHTML`` value)."""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import threading
import time
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from ahawr_runner import board_api, board_stats, mission_export, stats_figures
from ahawr_runner.board import (
    BoardStore,
    ConflictError,
    InMemoryBoardStore,
    LiveState,
    Mission,
    QueueEntry,
)
from ahawr_runner.board_pg import _MISSIONS_TABLE, PgBoardStore
from ahawr_runner.config import Settings
from ahawr_runner.qa_runner import build_verdict
from ahawr_runner.remote_manager import NOT_FOUND_TTL_SECONDS, RemoteRunManager
from ahawr_runner.runs import RunnerError

# The task stats cache and its TTLs for the tests below. mypy strict resolves
# ahawr_runner from the site-packages copy that predates the cache, so these
# names are read through the module dict instead of attribute access.
TASK_STATS_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = board_api.__dict__[
    "_TASK_STATS_CACHE"
]
TASK_STATS_TTL_ACTIVE: float = board_api.__dict__["TASK_STATS_TTL_ACTIVE_SECONDS"]
TASK_STATS_TTL_FINISHED: float = board_api.__dict__["TASK_STATS_TTL_FINISHED_SECONDS"]
_TASK_STATS_TTL = board_api.__dict__["_task_stats_ttl"]


async def _run_lifespan(app) -> None:
    async with app.router.lifespan_context(app):
        pass


@pytest.fixture
async def board_client(settings):
    """A runner app wired to a seeded in-memory board store (no DSN)."""
    store = InMemoryBoardStore()
    store._missions["m1"] = Mission(
        mission_id="m1", state_namespace="sk1", name="Source",
        working_directory="/tmp/x", rules=["r1"],
        acceptance_criteria=["c1"], retrieval_corpora=["corpus"],
        updated_at="2026-01-01T00:00:00+00:00",
    )
    store.set_mission_config("m1", {"required_files": ["/tmp/x/a.md"], "hints": "HINTS"}, None)
    store._queue["m1"] = QueueEntry(position=0, mission_id="m1", enabled=True)
    store._queue_order.append("m1")
    store.upsert_live_state("sk1", None, plan={"tasks": [{"id": "T1", "objective": "one"}]},
                           status="queued")
    # build the app, then swap in the store (the DSN is unset, so the default
    # store is the unavailable stub)
    from ahawr_runner.api import create_app
    app = create_app(settings)
    app.state.board_store = store

    await _run_lifespan(app)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


class TestUnavailableStore:
    async def test_status_is_503_with_no_dsn(self, settings):
        """With no DSN the board routes answer 503 and the reason has no DSN."""
        from ahawr_runner.api import create_app
        app = create_app(settings)
        await _run_lifespan(app)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/board/status")
            assert r.status_code == 503
            # the reason explains why the store is unavailable but never carries the DSN
            assert r.json()["code"] == "unavailable"
            assert "postgresql://" not in r.json()["reason"]

    async def test_missions_is_503_when_unavailable(self, settings):
        from ahawr_runner.api import create_app
        app = create_app(settings)
        await _run_lifespan(app)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/board/missions")
            assert r.status_code == 503
            assert r.json()["code"] == "unavailable"


class TestFilterOptions:
    async def test_filter_options_offer_unknown_stored_values(self, settings):
        """Stored run values the registry and roles_json never knew stay in the lists
        (no whitelist truncation), and the sources stay separate from the providers."""
        from ahawr_runner.api import create_app
        app = create_app(settings)
        store = InMemoryBoardStore()
        app.state.board_store = store
        store.update_hermes_config(None, roles_json=json.dumps({"worker": {}}))
        # the run store is open only while the lifespan is active, so seed and read inside it
        async with app.router.lifespan_context(app):
            app.state.manager.store.create_run(
                run_id="r-1", session_id="s1", claude_session_id="s1", role="qa-extra",
                provider="mystery-engine", status="done", model="m", cwd=str(settings.data_dir),
                input="x", created_at="2026-01-01T00:00:00+00:00",
            )
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as c:
                r = await c.get("/api/board/filter-options")
        assert r.status_code == 200
        body = r.json()
        assert "mystery-engine" in body["providers"]
        assert "qa-extra" in body["roles"]
        assert "done" in body["statuses"]
        # the engine vocabulary the records resolve to, never the provider names merged in
        assert body["sources"] == ["claude-code"]
        assert "mystery-engine" not in body["sources"]

    async def test_filter_options_reads_runs_with_the_arguments_of_the_remote_store(
        self, settings
    ):
        """The dashboard mounts a remote run store whose list_runs takes (limit, session_id):
        a call with role and status positionals raised a TypeError and a 500."""
        from ahawr_runner.api import create_app
        app = create_app(settings)
        app.state.board_store = InMemoryBoardStore()
        async with app.router.lifespan_context(app):
            def remote_list_runs(limit, session_id=None):
                return [{"provider": "p-1", "role": "worker", "status": "done", "source": "codex"}]

            app.state.manager.store.list_runs = remote_list_runs
            app.state.manager.provider_profile = None  # a remote manager has no profiles
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as c:
                r = await c.get("/api/board/filter-options")
        assert r.status_code == 200
        assert "p-1" in r.json()["providers"]
        assert r.json()["sources"] == ["codex"]

    async def test_filter_options_failure_answers_error_envelope(
        self, settings, monkeypatch: pytest.MonkeyPatch
    ):
        """An unavailable store answers the runner error envelope, not empty lists."""
        from ahawr_runner.api import create_app
        # the stub is built when the routes are attached, so the DSN must be absent
        # before create_app, not after
        monkeypatch.delenv("DASHBOARD_BOARD_PG_DSN", raising=False)
        app = create_app(settings)
        async with app.router.lifespan_context(app):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as c:
                r = await c.get("/api/board/filter-options")
        assert r.status_code == 503
        payload = r.json()
        assert payload["status"] == "failed"
        assert payload["code"] == "unavailable"
        assert "providers" not in payload

    async def test_filter_options_collapse_repeats_and_drop_blanks(
        self, settings: Settings) -> None:
        """Each stored value reaches the lists exactly once: duplicate runs do not
        repeat it, and blank provider/role/status values are dropped, not kept as "".
        The lists stay sorted, and a provider name never lands in ``sources``."""
        from ahawr_runner.api import create_app
        app = create_app(settings)
        app.state.board_store = InMemoryBoardStore()
        async with app.router.lifespan_context(app):
            run_store = app.state.manager.store
            for run_id, provider, role, status in (
                ("r-1", "mystery-engine", "qa-extra", "done"),
                ("r-2", "mystery-engine", "qa-extra", "done"),
                ("r-3", " ", "", ""),
            ):
                run_store.create_run(
                    run_id=run_id, session_id=f"s-{run_id}", claude_session_id=run_id,
                    role=role, provider=provider, status=status, model="m",
                    cwd=str(settings.data_dir), input="x",
                    created_at="2026-01-01T00:00:00+00:00",
                )
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as c:
                r = await c.get("/api/board/filter-options")
        assert r.status_code == 200
        body = r.json()
        for key in ("sources", "providers", "roles", "statuses"):
            assert body[key] == sorted(set(body[key]))  # distinct and already sorted
        assert body["providers"].count("mystery-engine") == 1
        assert "" not in body["statuses"] and "" not in body["providers"]
        # the unknown provider and the blank one both resolve to the claude-code engine,
        # and the engine list never carries a provider name
        assert body["sources"] == ["claude-code"]
        assert not set(body["providers"]) & set(body["sources"])

    async def test_filter_options_registry_lookup_failure_answers_envelope(
        self, settings: Settings) -> None:
        """A registry whose profile lookup raises answers the 503 error envelope with a
        non-empty message, never an empty sources/providers success payload."""
        from ahawr_runner.api import create_app

        class FailingRegistry:
            def profiles(self) -> list[str]:
                raise RuntimeError("provider registry lookup failed")

        app = create_app(settings)
        app.state.board_store = InMemoryBoardStore()
        # the registry is mounted by the lifespan, so the stub replaces it inside it
        async with app.router.lifespan_context(app):
            app.state.provider_registry = FailingRegistry()
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as c:
                r = await c.get("/api/board/filter-options")
        assert r.status_code == 503
        payload = r.json()
        assert payload["status"] == "failed"
        assert payload["code"] == "unavailable"
        assert payload["error"]["message"] == "provider registry lookup failed"
        assert "providers" not in payload and "sources" not in payload


class TestMissions:
    async def test_list_missions(self, board_client):
        r = await board_client.get("/api/board/missions")
        assert r.status_code == 200
        assert len(r.json()["missions"]) == 1
        assert r.json()["missions"][0]["mission_id"] == "m1"

    async def test_list_missions_brief_drops_the_long_texts(self, board_client):
        full = (await board_client.get("/api/board/missions")).json()["missions"][0]
        brief = (await board_client.get("/api/board/missions?brief=1")).json()["missions"][0]
        assert {"objective", "rules", "acceptance_criteria"} <= set(full)
        assert not {"objective", "rules", "acceptance_criteria"} & set(brief)
        assert brief["mission_id"] == full["mission_id"] and brief["name"] == full["name"]

    async def test_get_mission(self, board_client):
        r = await board_client.get("/api/board/missions/m1")
        assert r.status_code == 200
        body = r.json()
        assert body["mission"]["mission_id"] == "m1"
        assert body["live_state"] is not None
        assert body["live_state"]["state_key"] == "sk1"
        assert body["config"]["required_files"] == ["/tmp/x/a.md"]

    async def test_get_missing_mission_is_404(self, board_client):
        r = await board_client.get("/api/board/missions/nope")
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"

    async def test_mission_view_data_shape(self, settings):
        """GET /api/board/missions/{id} + GET /api/board/queue carry every
        field the mission view form (T020) renders, from the mission row,
        the queue entry and the mission config object."""
        from ahawr_runner.api import create_app
        from ahawr_runner.board import InMemoryBoardStore, Mission, QueueEntry

        store = InMemoryBoardStore()
        store._missions["m1"] = Mission(
            mission_id="m1", state_namespace="sk1", name="Source",
            working_directory="/tmp/x", rules=["r1"],
            acceptance_criteria=["c1"], retrieval_corpora=["corpus"],
            updated_at="2026-01-01T00:00:00+00:00",
        )
        store.set_mission_config(
            "m1",
            {"required_files": ["/tmp/x/a.md"], "hints": "HINTS",
             "worker_model": "claude-opus-4-8", "worker_provider": "anthropic",
             "reviewer_model": "claude-sonnet-4-5",
             "reviewer_provider": "anthropic", "max_tasks": 10,
             "worker_think_policy": "on",
             "worker_think_policy_from_task": 0},
            None,
        )
        store._queue["m1"] = QueueEntry(
            position=0, mission_id="m1", enabled=True, attempts_per_task=5,
        )
        store._queue_order.append("m1")
        store.upsert_live_state(
            "sk1", None,
            plan={"tasks": [{"id": "T1", "objective": "one"}]},
            status="queued",
        )
        app = create_app(settings)
        app.state.board_store = store
        await _run_lifespan(app)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            detail = (await c.get("/api/board/missions/m1")).json()
            queue = (await c.get("/api/board/queue")).json()

        # the mission row
        m = detail["mission"]
        for field in ("name", "objective", "working_directory", "enabled",
                      "rules", "acceptance_criteria", "retrieval_corpora"):
            assert field in m
        # the queue entry
        entry = [e for e in queue["queue"] if e["mission_id"] == "m1"]
        assert entry and "attempts_per_task" in entry[0] and \
            "enabled" in entry[0]
        # the mission config object
        cfg = detail["config"]
        for field in ("worker_model", "worker_provider", "reviewer_model",
                      "reviewer_provider", "max_tasks", "worker_think_policy",
                      "worker_think_policy_from_task", "hints",
                      "required_files"):
            assert field in cfg

    async def test_update_mission(self, board_client):
        r = await board_client.get("/api/board/missions/m1")
        expected = r.json()["mission"]["updated_at"]
        r = await board_client.post("/api/board/missions/m1", json={
            "expected_version": expected, "objective": "do it", "who": "me",
        })
        assert r.status_code == 200
        assert r.json()["mission"]["objective"] == "do it"
        # the changelog has the update
        r = await board_client.get("/api/board/changelog")
        actions = [e["action"] for e in r.json()["changelog"]]
        assert "mission update" in actions

    async def test_changelog_mission_filter_is_optional(self, board_client):
        r = await board_client.get("/api/board/missions/m1")
        await board_client.post("/api/board/missions/m1", json={
            "expected_version": r.json()["mission"]["updated_at"], "objective": "x", "who": "me",
        })
        everything = (await board_client.get("/api/board/changelog")).json()["changelog"]
        url = "/api/board/changelog?mission_id="
        own = (await board_client.get(url + "m1")).json()["changelog"]
        none = (await board_client.get(url + "no-such")).json()["changelog"]
        assert own and all(e["mission_id"] == "m1" for e in own)
        assert len(own) <= len(everything)
        assert none == []
        limited = (await board_client.get(url + "m1&limit=1")).json()["changelog"]
        assert len(limited) == 1

    async def test_update_mission_version_drift_is_409(self, board_client):
        r = await board_client.get("/api/board/missions/m1")
        expected = r.json()["mission"]["updated_at"]
        # bump the version so the stored version no longer matches
        await board_client.post("/api/board/missions/m1", json={
            "expected_version": expected, "objective": "v2",
        })
        r = await board_client.post("/api/board/missions/m1", json={
            "expected_version": expected, "objective": "v3",
        })
        assert r.status_code == 409
        assert r.json()["code"] == "conflict"

    async def test_delete_mission(self, board_client):
        r = await board_client.delete("/api/board/missions/m1")
        assert r.status_code == 200
        assert r.json()["deleted"] == "m1"
        r = await board_client.get("/api/board/missions")
        assert r.json()["missions"] == []

    async def test_delete_running_mission_needs_confirm(self, board_client):
        await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": (await board_client.get("/api/board/live-states/sk1")).json()["live_state"]["updated_at"],
            "status": "active",
        })
        r = await board_client.delete("/api/board/missions/m1")
        assert r.status_code == 403
        assert r.json()["code"] == "guard"
        r = await board_client.delete("/api/board/missions/m1", params={"confirm": "true"})
        assert r.status_code == 200

    async def test_create_mission(self, board_client):
        r = await board_client.post("/api/board/missions/create", json={
            "mission_id": "m2", "source_mission_id": "m1",
            "objective": "do it", "plan": {"tasks": [{"id": "T1"}]},
        })
        assert r.status_code == 200
        assert r.json()["mission"]["mission_id"] == "m2"
        r = await board_client.get("/api/board/missions")
        assert [m["mission_id"] for m in r.json()["missions"]] == ["m1", "m2"]

    async def test_create_mission_from_the_new_mission_window_body(self, board_client):
        """The window sends the fields it shows, inherit_settings_from and a position behind a
        queued mission; the new mission has those fields, the source's config and that place."""
        r = await board_client.post("/api/board/missions/create", json={
            "mission_id": "m2", "name": "Window", "objective": "plan this",
            "rules": ["own rule", {"k": 1}], "acceptance_criteria": ["own criterion"],
            "retrieval_corpora": ["other"], "working_directory": "/tmp/y",
            "inherit_settings_from": "m1", "queue_note": "from the window", "position": 1,
            "who": "dashboard",
        })
        assert r.status_code == 200
        detail = (await board_client.get("/api/board/missions/m2")).json()
        mission = detail["mission"]
        assert (mission["name"], mission["objective"]) == ("Window", "plan this")
        assert mission["rules"] == ["own rule", {"k": 1}]
        assert mission["acceptance_criteria"] == ["own criterion"]
        assert mission["retrieval_corpora"] == ["other"]
        assert mission["working_directory"] == "/tmp/y"
        assert detail["config"]["hints"] == "HINTS", "the config row of the source is inherited"
        queue = (await board_client.get("/api/board/queue")).json()["queue"]
        assert [e["mission_id"] for e in queue] == ["m1", "m2"]

    async def test_a_split_part_sent_again_is_refreshed_not_refused(self, board_client):
        """The head planned twice sends its parts again: a part that has not started takes the new
        plan, a part that started is kept; nothing answers 500."""
        part = {
            "mission_id": "m1-p2",
            "name": "m1 part 2",
            "objective": "first",
            "plan": {"tasks": [{"id": "T1"}]},
        }
        first = await board_client.post("/api/board/missions/create", json=part)
        assert first.status_code == 200
        again = await board_client.post(
            "/api/board/missions/create",
            json={**part, "objective": "second", "plan": {"tasks": [{"id": "T9"}]}},
        )
        assert again.status_code == 200
        assert again.json() == {"mission_id": "m1-p2", "existing": True, "refreshed": True}
        live = (await board_client.get("/api/board/live-states/m1-p2")).json()["live_state"]
        assert live["plan"]["tasks"][0]["id"] == "T9"
        await board_client.post("/api/board/live-states/m1-p2", json={
            "expected_version": live["updated_at"], "worker_run_id": "run_x", "task_index": 0,
        })
        started = await board_client.post("/api/board/missions/create", json=part)
        assert started.status_code == 200
        assert started.json()["refreshed"] is False
        live = (await board_client.get("/api/board/live-states/m1-p2")).json()["live_state"]
        assert live["plan"]["tasks"][0]["id"] == "T9"

    async def test_a_taken_id_that_is_not_a_split_part_is_still_refused(self, board_client):
        r = await board_client.post("/api/board/missions/create", json={
            "mission_id": "m1", "source_mission_id": "m1", "objective": "again",
        })
        assert r.status_code >= 400


class TestLiveStates:
    async def test_list_live_states(self, board_client):
        r = await board_client.get("/api/board/live-states")
        assert r.status_code == 200
        assert len(r.json()["live_states"]) == 1

    async def test_get_live_state(self, board_client):
        r = await board_client.get("/api/board/live-states/sk1")
        assert r.status_code == 200
        assert r.json()["live_state"]["state_key"] == "sk1"

    async def test_get_missing_live_state_is_404(self, board_client):
        r = await board_client.get("/api/board/live-states/nope")
        assert r.status_code == 404

    async def test_upsert_live_state(self, board_client):
        r = await board_client.get("/api/board/live-states/sk1")
        expected = r.json()["live_state"]["updated_at"]
        r = await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": expected, "status": "active",
        })
        assert r.status_code == 200
        assert r.json()["live_state"]["status"] == "active"


class TestPlan:
    async def test_get_plan(self, board_client):
        r = await board_client.get("/api/board/missions/m1/plan")
        assert r.status_code == 200
        assert r.json()["plan"]["tasks"][0]["id"] == "T1"

    async def test_add_task(self, board_client):
        r = await board_client.post("/api/board/missions/m1/tasks", json={
            "title": "second", "objective": "two",
        })
        assert r.status_code == 200
        assert len(r.json()["plan"]["tasks"]) == 2

    async def test_update_task(self, board_client):
        # add a second task: with the live row still at T001 it is "waiting"
        # and editable, while T001 (the live task) is running and read-only
        r = await board_client.post("/api/board/missions/m1/tasks", json={
            "title": "second", "objective": "two",
        })
        assert r.status_code == 200
        r = await board_client.post("/api/board/missions/m1/tasks/T002", json={
            "expected_version": (await board_client.get("/api/board/missions/m1/plan"))
            .json()["version"],
            "objective": "edited",
        })
        assert r.status_code == 200
        assert r.json()["plan"]["tasks"][1]["objective"] == "edited"

    async def test_delete_task(self, board_client):
        r = await board_client.delete("/api/board/missions/m1/tasks/T1")
        assert r.status_code == 200
        assert r.json()["plan"]["tasks"] == []

    async def test_retry_task(self, board_client):
        # put T1 into the review state: add a second task (the live task stays
        # T001) and let the review fail it, so T001 becomes not_accepted
        await board_client.post("/api/board/missions/m1/tasks", json={
            "title": "second", "objective": "two",
        })
        live = (await board_client.get("/api/board/live-states/sk1")).json()["live_state"]
        await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": live["updated_at"],
            "status": "active", "task_index": 1, "task_attempt": 3,
        })
        await board_client.post("/api/board/missions/m1/preflight", json={
            "items": [{"task_id": "T001", "event_type": "review_parsed",
                       "review_status": "needs_changes", "review_score": 1}],
        })
        r = await board_client.post("/api/board/missions/m1/tasks/T001/retry", json={})
        assert r.status_code == 200
        assert r.json()["changelog"]["live_state"]["task_attempt"] == 1


class TestReadiness:
    async def test_readiness_endpoint(self, board_client):
        r = await board_client.get("/api/board/missions/m1/readiness")
        assert r.status_code == 200
        body = r.json()
        assert "items" in body
        assert any(i["check"] == "working_folder" for i in body["items"])


class TestStartStopDisable:
    async def test_start_guard(self, board_client):
        r = await board_client.post("/api/board/missions/m1/start")
        assert r.status_code == 200
        assert "allowed" in r.json()

    async def test_stop_running_needs_confirm(self, board_client):
        await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": (await board_client.get("/api/board/live-states/sk1")).json()["live_state"]["updated_at"],
            "status": "active",
        })
        r = await board_client.post("/api/board/missions/m1/stop")
        assert r.status_code == 403
        assert r.json()["code"] == "guard"
        r = await board_client.post("/api/board/missions/m1/stop", params={"confirm": "true"})
        assert r.status_code == 200
        assert r.json()["status"] == "stopped"
        assert r.json()["cancelled_runs"] == []

    async def test_disable_running_needs_confirm(self, board_client):
        await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": (await board_client.get("/api/board/live-states/sk1")).json()["live_state"]["updated_at"],
            "status": "active",
        })
        r = await board_client.post("/api/board/missions/m1/disable")
        assert r.status_code == 403
        r = await board_client.post("/api/board/missions/m1/disable", params={"confirm": "true"})
        assert r.status_code == 200
        assert r.json()["enabled"] is False

    async def test_enable_takes_a_disabled_mission_back_to_the_queue_groups(self, board_client):
        await board_client.post("/api/board/missions/m1/disable", params={"confirm": "true"})
        groups = (await board_client.get("/api/board/missions")).json()["groups"]
        assert groups["disabled"] == ["m1"]
        r = await board_client.post("/api/board/missions/m1/enable")
        assert r.status_code == 200
        assert r.json() == {"mission_id": "m1", "enabled": True}
        groups = (await board_client.get("/api/board/missions")).json()["groups"]
        assert groups["disabled"] == []
        assert groups["queued"] == ["m1"]

    async def test_reset_run_state_needs_confirm_and_clears_the_marks(self, board_client):
        got = await board_client.get("/api/board/live-states/sk1")
        await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": got.json()["live_state"]["updated_at"],
            "status": "active",
            "worker_run_id": "run_old",
            "task_index": 3,
        })
        r = await board_client.post("/api/board/missions/m1/reset-run-state")
        assert r.status_code == 403
        url = "/api/board/missions/m1/reset-run-state"
        r = await board_client.post(url, params={"confirm": "true"})
        assert r.status_code == 200
        assert r.json()["status"] == "active"
        live = (await board_client.get("/api/board/live-states/sk1")).json()["live_state"]
        assert live["worker_run_id"] is None
        assert live["task_index"] is None
        assert live["status"] == "active"

    async def test_reset_run_state_of_an_unknown_mission_is_not_found(self, board_client):
        url = "/api/board/missions/nope/reset-run-state"
        r = await board_client.post(url, params={"confirm": "true"})
        assert r.status_code == 404

    async def test_enable_of_an_unknown_mission_is_not_found(self, board_client):
        r = await board_client.post("/api/board/missions/nope/enable")
        assert r.status_code == 404


class TestChangelog:
    async def test_changelog_endpoint(self, board_client):
        r = await board_client.get("/api/board/changelog")
        assert r.status_code == 200
        assert "changelog" in r.json()


class TestRollback:
    async def test_rollback(self, board_client):
        # make a change, find its changelog id, rollback
        r = await board_client.get("/api/board/missions/m1")
        expected = r.json()["mission"]["updated_at"]
        await board_client.post("/api/board/missions/m1", json={
            "expected_version": expected, "objective": "changed",
        })
        r = await board_client.get("/api/board/changelog")
        entry_id = next(
            e["id"] for e in r.json()["changelog"]
            if e["action"] == "mission update" and e["mission_id"] == "m1"
        )
        r = await board_client.post(f"/api/board/changelog/{entry_id}/rollback")
        assert r.status_code == 200
        assert r.json()["restored"]["objective"] == ""


class TestTemplates:
    async def test_list_templates(self, board_client):
        r = await board_client.get("/api/board/templates")
        assert r.status_code == 200
        assert r.json()["templates"] == []

    async def test_save_template(self, board_client):
        r = await board_client.post("/api/board/templates/base", json={"mission_id": "m1"})
        assert r.status_code == 200
        assert r.json()["template"]["name"] == "base"

    async def test_delete_template(self, board_client):
        await board_client.post("/api/board/templates/base", json={"mission_id": "m1"})
        r = await board_client.delete("/api/board/templates/base")
        assert r.status_code == 200
        r = await board_client.get("/api/board/templates")
        assert r.json()["templates"] == []


class TestQueue:
    async def test_get_queue(self, board_client):
        r = await board_client.get("/api/board/queue")
        assert r.status_code == 200
        assert [e["mission_id"] for e in r.json()["queue"]] == ["m1"]

    async def test_add_queue(self, board_client):
        r = await board_client.post("/api/board/queue/add", json={"mission_id": "m2"})
        assert r.status_code == 200
        assert [e["mission_id"] for e in r.json()["queue"]] == ["m1", "m2"]

    async def test_remove_queue(self, board_client):
        r = await board_client.delete("/api/board/queue/m1")
        assert r.status_code == 200
        assert r.json()["queue"] == []


class TestFlags:
    async def test_get_flags(self, board_client):
        r = await board_client.get("/api/board/flags")
        assert r.status_code == 200
        assert r.json()["flags"] == {}

    async def test_set_flag(self, board_client):
        r = await board_client.post("/api/board/flags/test", json={"value": "1"})
        assert r.status_code == 200
        assert r.json()["value"] == "1"

    async def test_remove_flag(self, board_client):
        await board_client.post("/api/board/flags/test", json={"value": "1"})
        r = await board_client.delete("/api/board/flags/test")
        assert r.status_code == 200


class TestPreflight:
    async def test_get_preflight(self, board_client):
        r = await board_client.get("/api/board/missions/m1/preflight")
        assert r.status_code == 200

    async def test_record_preflight(self, board_client):
        r = await board_client.post("/api/board/missions/m1/preflight", json={
            "items": [{"check": "ok"}],
        })
        assert r.status_code == 200
        assert r.json()["preflight"] is not None


class TestConfig:
    async def test_get_config(self, board_client):
        r = await board_client.get("/api/board/missions/m1/config")
        assert r.status_code == 200
        assert r.json()["config"]["required_files"] == ["/tmp/x/a.md"]

    async def test_update_config(self, board_client):
        r = await board_client.get("/api/board/missions/m1/config")
        expected = r.json()["version"]
        r = await board_client.post("/api/board/missions/m1/config", json={
            "expected_version": expected, "hints": "NEW HINTS",
        })
        assert r.status_code == 200
        assert r.json()["config"]["hints"] == "NEW HINTS"


class TestThinking:
    async def test_policy_check(self, board_client):
        r = await board_client.post("/api/board/thinking/policy", json={
            "policy": {"variants": [{"name": "always", "first": [["think", None]]}]},
        })
        assert r.status_code == 200
        assert r.json()["valid"] is True

    async def test_variant(self, board_client):
        r = await board_client.post("/api/board/thinking/variant", json={
            "policy": {"variants": [{"name": "always", "first": [["think", None]]}], "from_task": 1},
            "task_number": 2,
        })
        assert r.status_code == 200
        assert r.json()["variant"] == "always"

    async def test_layout(self, board_client):
        r = await board_client.post("/api/board/thinking/layout", json={
            "policy": {"variants": [{"name": "always", "first": [["think", None]]}]}, "n": 4,
        })
        assert r.status_code == 200
        assert len(r.json()["layout"]) == 4

    async def test_stats(self, board_client):
        r = await board_client.post("/api/board/thinking/stats", json={
            "attempts": [{"variant": "a", "pass": 1, "secs": 100}],
        })
        assert r.status_code == 200
        assert len(r.json()["variants"]) == 1

    async def test_thompson(self, board_client):
        r = await board_client.post("/api/board/thinking/thompson", json={
            "attempts": [{"variant": "a", "pass": 1, "secs": 100}], "samples": 100,
        })
        assert r.status_code == 200
        assert len(r.json()["thompson"]) == 1


# T023: the fake runner behind RemoteRunManager for the request-count tests: every
# GET the manager makes lands in ``calls``, so the tests can pin how often a cold
# key reached the runner instead of being fetched once per asking thread.
RUN_A: dict[str, Any] = {
    "run_id": "run_a",
    "status": "completed",
    "role": "worker",
    "session_id": "s_a",
    "provider": "anthropic",
    "model": "claude",
    "kind": "run",
    "title": "Task one",
    "started_at": "2026-01-01T10:00:00+00:00",
    "finished_at": "2026-01-01T10:20:00+00:00",
    "cost_usd": 2.0,
}
COMPACT_A: dict[str, Any] = {
    "run_id": "compact_a",
    "kind": "compact",
    "status": "completed",
    "role": "worker",
    "session_id": "s_a",
    "provider": "anthropic",
    "model": "claude",
    "started_at": "2026-01-01T10:05:00+00:00",
    "finished_at": "2026-01-01T10:10:00+00:00",
    "cost_usd": 0.1,
}
EVENT_PAGES: dict[str, list[dict[str, Any]]] = {
    "run_a": [{"kind": "step", "seq": 1, "input_tokens": 100, "output_tokens": 20,
               "generation_ms": 2000}],
    "compact_a": [{"kind": "compact", "seq": 1}],
}
FAKE_RUNNER_DELAY_SECONDS = 0.02  # seconds the fake runner waits: threads overlap on cold keys
CONCURRENT_STATS_THREADS = 4  # threads hitting the mission stats route at the same time
JOIN_TIMEOUT_SECONDS = 10.0  # bound on every thread join: the test cannot hang on a deadlock


def _seed_stats_board(run_ids: list[str]) -> InMemoryBoardStore:
    """Mission m1/sk1 with a queued live state and one board event linking each run id."""
    store = InMemoryBoardStore()
    store._missions["m1"] = Mission(mission_id="m1", state_namespace="sk1", name="Card")
    store._queue["m1"] = QueueEntry(position=0, mission_id="m1", enabled=True)
    store._queue_order.append("m1")
    store.upsert_live_state(
        "sk1", None, plan={"tasks": [{"id": "T1", "objective": "one"}]}, status="queued"
    )
    for run_id in run_ids:
        store.append_event(
            "sk1",
            {
                "state_key": "sk1",
                "created_at": "2026-01-01T00:00:00+00:00",
                "task_id": "T1",
                "worker_run_id": run_id,
            },
        )
    return store


def _fake_runner_handler(calls: list[str]) -> Any:
    """A counting fake runner: records every request path; the short delay makes the
    concurrent threads genuinely contend on the same cold key."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(path)
        time.sleep(FAKE_RUNNER_DELAY_SECONDS)
        if path == "/v1/runs/run_a":
            return httpx.Response(200, json=RUN_A)
        if path == "/v1/runs/run_missing":
            return httpx.Response(404, json={"detail": "unknown run"})
        if path.endswith("/events"):
            run_id = path.split("/")[3]  # /v1/runs/{run_id}/events
            after = int(request.url.params.get("after", "0"))
            entries = EVENT_PAGES.get(run_id, []) if after == 0 else []
            return httpx.Response(
                200,
                json={"run": {"status": "completed"}, "events": entries, "next": len(entries)},
            )
        if path == "/v1/runs":
            return httpx.Response(200, json={"runs": [COMPACT_A]})
        return httpx.Response(404)

    return handler


async def _stats_app(settings: Settings, run_ids: list[str], calls: list[str]) -> Any:
    """A runner app with the seeded board store, whose manager is a RemoteRunManager
    over the counting fake runner (the stats route reads runs through it)."""
    from ahawr_runner.api import create_app

    app = create_app(settings)
    app.state.board_store = _seed_stats_board(run_ids)
    await _run_lifespan(app)
    app.state.manager = RemoteRunManager(
        "http://fake-runner", transport=httpx.MockTransport(_fake_runner_handler(calls))
    )
    return app


class TestStats:
    async def test_mission_stats(self, board_client):
        r = await board_client.get("/api/board/missions/m1/stats")
        assert r.status_code == 200

    async def test_task_stats(self, board_client):
        r = await board_client.get("/api/board/missions/m1/tasks/T1/stats")
        assert r.status_code == 200

    async def test_stats_of_a_missing_mission_are_404(self, board_client):
        r = await board_client.get("/api/board/missions/nope/stats")
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"

    async def test_task_stats_of_a_missing_task_are_404(self, board_client):
        r = await board_client.get("/api/board/missions/m1/tasks/T9/stats")
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"

    async def test_concurrent_stats_requests_fetch_a_cold_key_only_once(
        self, settings: Settings
    ) -> None:
        """T023: four threads asking for the same cold mission card at once. The fake
        runner delays every answer so the threads genuinely overlap, and the per-key
        locks of RemoteRunManager let exactly one of them reach the runner."""
        board_stats._SUMMARY_CACHE.clear()
        board_api.__dict__["_STATS_CACHE"].clear()
        calls: list[str] = []
        app = await _stats_app(settings, ["run_a"], calls)

        async def ask() -> tuple[int, dict[str, Any]]:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                r = await c.get("/api/board/missions/m1/stats")
                return r.status_code, r.json()

        results: list[tuple[int, dict[str, Any]]] = []
        threads = [
            threading.Thread(target=lambda: results.append(asyncio.run(ask())))
            for _ in range(CONCURRENT_STATS_THREADS)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=JOIN_TIMEOUT_SECONDS)
        assert not any(thread.is_alive() for thread in threads), "a stats thread hung"

        assert len(results) == CONCURRENT_STATS_THREADS
        assert all(status == 200 for status, _ in results)
        cards = {json.dumps(card, sort_keys=True) for _, card in results}
        assert len(cards) == 1, "concurrent requests returned different cards"
        # cold keys: the run record, its events and the session list each reached the runner once
        assert calls.count("/v1/runs/run_a") == 1
        assert calls.count("/v1/runs/run_a/events") == 2  # one page, then the empty page
        assert calls.count("/v1/runs/compact_a/events") == 2
        assert calls.count("/v1/runs") == 1  # the compaction search of session s_a

    async def test_a_confirmed_404_is_not_asked_again_inside_the_negative_ttl(
        self, settings: Settings
    ) -> None:
        """T023: a run id the runner answered 404 for is not re-fetched while the
        negative TTL of ``RemoteRunManager`` is still open."""
        board_stats._SUMMARY_CACHE.clear()
        board_api.__dict__["_STATS_CACHE"].clear()
        calls: list[str] = []
        app = await _stats_app(settings, ["run_a", "run_missing"], calls)

        async def ask() -> tuple[int, dict[str, Any]]:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
                r = await c.get("/api/board/missions/m1/stats")
                return r.status_code, r.json()

        first = await ask()
        assert first[0] == 200
        assert calls.count("/v1/runs/run_missing") == 1
        board_api.__dict__["_STATS_CACHE"].clear()
        board_stats._SUMMARY_CACHE.clear()
        started = time.monotonic()
        second = await ask()
        assert second[0] == 200
        assert time.monotonic() - started < NOT_FOUND_TTL_SECONDS
        assert second[1] == first[1]
        assert calls.count("/v1/runs/run_missing") == 1, "the confirmed 404 was re-fetched"
        assert calls.count("/v1/runs/run_a") == 1
        assert calls.count("/v1/runs") == 1

    async def test_summary_then_card_computes_the_card_only_once(
        self, board_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """T021: the figures path stores the card it built in _STATS_CACHE, so the
        card route does not recompute it after the summary route, and the card
        route writes the figures through to _SUMMARY_CACHE for the summary route."""
        board_stats._SUMMARY_CACHE.clear()
        board_api._STATS_CACHE.clear()
        board_stats._REFRESHING.clear()
        calls: list[str] = []

        def stub_card(
            manager: Any, store: Any, state_key: str, mission_id: str | None = None
        ) -> dict[str, Any]:
            calls.append(state_key)
            return {
                "mission_id": "m1",
                "status": "queued",
                "tasks": {"T1": {"attempts": 2}},
                "worker_hours": 1.5,
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_ratio": 0.5,
                "cost_usd": 2.0,
                "tok_per_s": 8.0,
                "tok_per_s_local": 5.0,
                "tok_per_s_cloud": 3.0,
                "thinking_steps": 4,
                "thinking_runs": 1,
            }

        monkeypatch.setattr(board_stats, "mission_card_stats", stub_card)
        # the background figures refresh runs synchronously to keep the test
        # deterministic; the refresh lock must become reentrant, because the inline
        # call happens while cached_mission_figures already holds it.
        monkeypatch.setattr(board_stats, "_REFRESH_LOCK", threading.RLock())
        monkeypatch.setattr(
            board_stats._REFRESH_POOL, "submit", lambda fn, *args: fn(*args)
        )
        summary = await board_client.get("/api/board/summary")
        card = await board_client.get("/api/board/missions/m1/stats")
        assert summary.status_code == 200
        assert card.json()["worker_hours"] == 1.5
        assert calls == ["sk1"]  # the card route answered from _STATS_CACHE
        # the reverse order: the card route wrote the figures through to _SUMMARY_CACHE
        board_stats._SUMMARY_CACHE.clear()
        board_api._STATS_CACHE.clear()
        await board_client.get("/api/board/missions/m1/stats")
        summary_rows = (await board_client.get("/api/board/summary")).json()["missions"]
        row = next(r for r in summary_rows if r["mission_id"] == "m1")
        assert row["hours"] == 1.5
        assert len(calls) == 2  # the summary row came from the write-through, not a compute

    async def test_task_stats_cache_answers_from_cache_and_stores_only_success(
        self, board_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """T020: the task stats route caches per (mission_id, task_key) and stores only
        a successful (200) result."""
        board_api._TASK_STATS_CACHE.clear()
        calls: list[float] = []

        def stub(manager: Any, store: Any, state_key: str, task_id: str) -> dict[str, Any]:
            calls.append(1.0)
            return {"task_id": task_id, "runs": float(len(calls))}

        monkeypatch.setattr(board_stats, "task_stats", stub)
        first = (await board_client.get("/api/board/missions/m1/tasks/T1/stats")).json()
        second = (await board_client.get("/api/board/missions/m1/tasks/T1/stats")).json()
        assert first == second == {"task_id": "T1", "runs": 1.0}
        assert len(calls) == 1  # the second answer came from the cache
        # a failed compute is never stored: a 503 leaves the cache empty
        board_api._TASK_STATS_CACHE.clear()

        def failing(manager: Any, store: Any, state_key: str, task_id: str) -> None:
            raise RuntimeError("runner unreachable")

        monkeypatch.setattr(board_stats, "task_stats", failing)
        r = await board_client.get("/api/board/missions/m1/tasks/T1/stats")
        assert r.status_code == 503
        assert not board_api._TASK_STATS_CACHE

    async def test_task_stats_cache_is_bounded_and_expiry_shows_updates(
        self, board_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """T020: an expired entry is recomputed (the TTL makes task updates visible)
        and every write keeps the cache at TASK_STATS_CACHE_MAX_ENTRIES."""
        board_api._TASK_STATS_CACHE.clear()
        calls: list[float] = []

        def stub(manager: Any, store: Any, state_key: str, task_id: str) -> dict[str, Any]:
            calls.append(1.0)
            return {"task_id": task_id, "runs": float(len(calls))}

        monkeypatch.setattr(board_stats, "task_stats", stub)
        # a stale entry must not shadow the fresh figures: the 15 s TTL is what expires it
        board_api._TASK_STATS_CACHE[("m1", "T1")] = (0.0, {"task_id": "T1", "runs": 99.0})
        r = (await board_client.get("/api/board/missions/m1/tasks/T1/stats")).json()
        assert r == {"task_id": "T1", "runs": 1.0}
        # writes past the cap prune the oldest: the store never grows above MAX_ENTRIES
        for i in range(board_api.TASK_STATS_CACHE_MAX_ENTRIES + 100):
            board_api._task_stats_cache_put((f"m9_{i}", f"T{i}"), {"task_id": f"T{i}"})
        assert len(board_api._TASK_STATS_CACHE) <= board_api.TASK_STATS_CACHE_MAX_ENTRIES
        board_api._TASK_STATS_CACHE.clear()

    async def test_task_stats_show_a_new_attempt_after_the_entry_expires(
        self, board_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """T022: a task attempt added after the cached entry expires becomes
        visible: an entry older than TASK_STATS_TTL_ACTIVE_SECONDS is never served."""
        cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = TASK_STATS_CACHE
        cache.clear()
        calls: list[int] = []

        def stub(manager: Any, store: Any, state_key: str, task_id: str) -> dict[str, Any]:
            calls.append(1)
            return {"task_id": task_id, "attempts": 2.0}  # the run now has two attempts

        monkeypatch.setattr(board_stats, "task_stats", stub)
        cache[("m1", "T1")] = (
            time.monotonic() - TASK_STATS_TTL_ACTIVE - 1.0,
            {"task_id": "T1", "attempts": 1.0},
        )
        r = (await board_client.get("/api/board/missions/m1/tasks/T1/stats")).json()
        assert r == {"task_id": "T1", "attempts": 2.0}  # the fresh attempt is visible
        assert len(calls) == 1  # the expired entry was recomputed, not served
        cache.clear()

    async def test_active_mission_ttl_expires_fast(
        self, board_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """T022: a running mission caches for TASK_STATS_TTL_ACTIVE_SECONDS only:
        a fresh entry answers from the cache, one past the TTL recomputes."""
        cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = TASK_STATS_CACHE
        cache.clear()
        active_ttl = TASK_STATS_TTL_ACTIVE
        probe = InMemoryBoardStore()
        probe.upsert_live_state("sk1", None, status="queued")
        assert _TASK_STATS_TTL(probe, "sk1") == active_ttl
        calls: list[int] = []

        def stub(manager: Any, store: Any, state_key: str, task_id: str) -> dict[str, Any]:
            calls.append(1)
            return {"task_id": task_id, "attempts": len(calls)}

        monkeypatch.setattr(board_stats, "task_stats", stub)
        cache[("m1", "T1")] = (time.monotonic(), {"task_id": "T1", "attempts": 0})
        r = (await board_client.get("/api/board/missions/m1/tasks/T1/stats")).json()
        assert r == {"task_id": "T1", "attempts": 0}
        assert not calls  # inside the window the entry answered without computing
        cache[("m1", "T1")] = (
            time.monotonic() - active_ttl - 1.0,
            {"task_id": "T1", "attempts": 0},
        )
        r = (await board_client.get("/api/board/missions/m1/tasks/T1/stats")).json()
        assert r == {"task_id": "T1", "attempts": 1}  # past the TTL it recomputes
        cache.clear()

    async def test_finished_mission_ttl_stays_long(
        self, board_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """T022: a completed mission keeps the entry TASK_STATS_TTL_FINISHED_SECONDS:
        past the active TTL but inside the finished one it still answers from cache."""
        cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = TASK_STATS_CACHE
        cache.clear()
        live = (await board_client.get("/api/board/live-states/sk1")).json()
        r = await board_client.post(
            "/api/board/live-states/sk1",
            json={"expected_version": live["live_state"]["updated_at"], "status": "completed"},
        )
        assert r.status_code == 200
        finished_ttl = TASK_STATS_TTL_FINISHED
        active_ttl = TASK_STATS_TTL_ACTIVE
        probe = InMemoryBoardStore()
        probe.upsert_live_state("sk1", None, status="completed")
        assert _TASK_STATS_TTL(probe, "sk1") == finished_ttl
        calls: list[int] = []

        def stub(manager: Any, store: Any, state_key: str, task_id: str) -> dict[str, Any]:
            calls.append(1)
            return {"task_id": task_id, "attempts": len(calls)}

        monkeypatch.setattr(board_stats, "task_stats", stub)
        cache[("m1", "T1")] = (
            time.monotonic() - active_ttl - 1.0,
            {"task_id": "T1", "attempts": 7},
        )
        r = (await board_client.get("/api/board/missions/m1/tasks/T1/stats")).json()
        assert r == {"task_id": "T1", "attempts": 7}
        assert not calls  # the finished entry lives past the active TTL
        cache[("m1", "T1")] = (
            time.monotonic() - finished_ttl - 1.0,
            {"task_id": "T1", "attempts": 7},
        )
        r = (await board_client.get("/api/board/missions/m1/tasks/T1/stats")).json()
        assert r == {"task_id": "T1", "attempts": 1}
        assert len(calls) == 1  # only past the finished TTL does it recompute
        cache.clear()

    async def test_transient_error_answer_is_not_cached(
        self, board_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """T022: a transient 503 from the compute is never stored; the next success
        recomputes and is cached. The status codes and the header guard stay pinned."""
        cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = TASK_STATS_CACHE
        cache.clear()

        def failing(manager: Any, store: Any, state_key: str, task_id: str) -> None:
            raise RuntimeError("runner unreachable")

        monkeypatch.setattr(board_stats, "task_stats", failing)
        r = await board_client.get("/api/board/missions/m1/tasks/T1/stats")
        assert r.status_code == 503
        assert r.json()["code"] == "unavailable"
        assert not cache
        # a missing task raises before the compute: a plain 404, nothing cached
        r = await board_client.get("/api/board/missions/m1/tasks/T9/stats")
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"
        assert not cache
        # GET stats needs no dashboard header; a header-gated write still answers 403
        r = await board_client.put("/api/board/project-rules", json={"rules": []})
        assert r.status_code == 403
        assert r.json()["code"] == "guard"
        r = await board_client.get("/api/board/missions/m1/tasks/T1/stats")
        assert r.status_code == 503  # still a transient 503, not a header 403

        def ok(manager: Any, store: Any, state_key: str, task_id: str) -> dict[str, Any]:
            return {"task_id": task_id, "attempts": 1.0}

        monkeypatch.setattr(board_stats, "task_stats", ok)
        r = (await board_client.get("/api/board/missions/m1/tasks/T1/stats")).json()
        assert r == {"task_id": "T1", "attempts": 1.0}
        assert cache[("m1", "T1")][1] == {"task_id": "T1", "attempts": 1.0}
        cache.clear()

    async def test_stats_detail_routes_recompute_never_touch_the_cache(
        self, board_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """T022: the bench detail routes (stats_popup is on by default) are never
        served from the task stats cache: every call computes the figures afresh."""
        cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = TASK_STATS_CACHE
        cache.clear()
        calls: list[str] = []

        def mission_figures(manager: Any, store: Any, state_key: str) -> dict[str, Any]:
            calls.append("mission")
            return {"mission_id": "m1", "seq": len(calls)}

        def task_figures(
            manager: Any, store: Any, state_key: str, task_id: str
        ) -> dict[str, Any]:
            calls.append("task")
            return {"task_id": task_id, "seq": len(calls)}

        monkeypatch.setattr(stats_figures, "mission_figures", mission_figures)
        monkeypatch.setattr(stats_figures, "task_figures", task_figures)
        r = (await board_client.get("/api/board/missions/m1/stats/detail")).json()
        assert r["seq"] == 1
        r = (await board_client.get("/api/board/missions/m1/stats/detail")).json()
        assert r["seq"] == 2  # recomputed, never answered from a stored entry
        r = (await board_client.get("/api/board/missions/m1/tasks/T1/stats/detail")).json()
        assert r["seq"] == 3
        assert not cache  # the detail routes never write _TASK_STATS_CACHE
        cache.clear()


class TestStartBlockedOnError:
    """The start is refused (allowed=false, blocked_by the error items) while
    an error check stands and no confirmation is passed; the confirmation
    lets it through (allowed=true)."""

    async def test_start_blocked_by_an_error_without_confirm(self, board_client):
        # drop the working folder so the readiness gets an error item
        await board_client.post("/api/board/missions/m1", json={
            "expected_version": (await board_client.get("/api/board/missions/m1"))
            .json()["mission"]["updated_at"],
            "working_directory": "/no/such/folder",
        })
        r = await board_client.post("/api/board/missions/m1/start")
        assert r.status_code == 200
        assert r.json()["allowed"] is False
        assert "working_folder" in r.json()["reason"]
        # with confirmed=true the start goes through
        r = await board_client.post("/api/board/missions/m1/start",
                                   params={"confirmed": "true"})
        assert r.status_code == 200
        assert r.json()["allowed"] is True
        assert r.json()["confirmed"] is True
        assert r.json()["blocked_by"] == []


class TestRollbackApi:
    async def test_rollback_success_and_backup_row(self, board_client):
        # make a change and find its changelog entry
        r = await board_client.get("/api/board/missions/m1")
        expected = r.json()["mission"]["updated_at"]
        await board_client.post("/api/board/missions/m1", json={
            "expected_version": expected, "objective": "changed",
        })
        r = await board_client.get("/api/board/changelog")
        entry = next(
            e for e in r.json()["changelog"]
            if e["action"] == "mission update" and e["mission_id"] == "m1"
        )
        # the backup row was saved before the change
        assert entry["before_json"]["objective"] == ""
        assert entry["after_json"]["objective"] == "changed"
        r = await board_client.post(f"/api/board/changelog/{entry['id']}/rollback")
        assert r.status_code == 200
        assert r.json()["restored"]["objective"] == ""
        r = await board_client.get("/api/board/missions/m1")
        assert r.json()["mission"]["objective"] == ""

    async def test_rollback_conflicts_when_the_row_changed_after_the_entry(
        self, board_client
    ):
        r = await board_client.get("/api/board/missions/m1")
        expected = r.json()["mission"]["updated_at"]
        await board_client.post("/api/board/missions/m1", json={
            "expected_version": expected, "objective": "changed",
        })
        r = await board_client.get("/api/board/changelog")
        entry = next(
            e for e in r.json()["changelog"]
            if e["action"] == "mission update" and e["mission_id"] == "m1"
        )
        # a second change after the entry makes the row drift from the
        # entry's after_json: the rollback is a 409
        r = await board_client.post("/api/board/missions/m1", json={
            "expected_version": (await board_client.get("/api/board/missions/m1"))
            .json()["mission"]["updated_at"],
            "objective": "changed again",
        })
        assert r.status_code == 200
        r = await board_client.post(f"/api/board/changelog/{entry['id']}/rollback")
        assert r.status_code == 409
        assert r.json()["code"] == "conflict"
        assert r.json()["status"] == "failed"

    async def test_rollback_of_an_unknown_entry_is_404(self, board_client):
        r = await board_client.post("/api/board/changelog/9999/rollback")
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"


class TestDangerousValues:
    """Dangerous values (script tags, quotes) are answered as data: the
    endpoints echo them back exactly, and the page's script never
    interpolates an unescaped value into ``innerHTML`` (the only ``esc``
    in the page escapes ``& < > " '`` and every interpolated value goes
    through it)."""

    async def test_dangerous_values_are_returned_as_data(self, board_client):
        evil = "<script>alert('x')</script>"
        r = await board_client.post("/api/board/missions/m1", json={
            "expected_version": (await board_client.get("/api/board/missions/m1"))
            .json()["mission"]["updated_at"],
            "objective": evil,
        })
        assert r.status_code == 200
        assert r.json()["mission"]["objective"] == evil
        r = await board_client.get("/api/board/missions/m1")
        assert r.json()["mission"]["objective"] == evil
        # the JSON body carries the value verbatim: it is data, not markup
        body = r.content.decode("utf-8")
        assert evil in body
        # the raw markup is not escaped away by the transport either
        assert "&lt;script&gt;" not in body

    async def test_dangerous_objective_is_in_the_changelog_as_data(
        self, board_client
    ):
        evil = '<img src=x onerror="alert(1)"'
        r = await board_client.post("/api/board/missions/m1", json={
            "expected_version": (await board_client.get("/api/board/missions/m1"))
            .json()["mission"]["updated_at"],
            "objective": evil,
        })
        assert r.status_code == 200
        r = await board_client.get("/api/board/changelog")
        entry = next(
            e for e in r.json()["changelog"]
            if e["action"] == "mission update" and e["mission_id"] == "m1"
        )
        assert entry["after_json"]["objective"] == evil

    def test_page_script_escapes_every_innerhtml_value(self):
        """Static check: the page's script escapes every value it writes into
        ``innerHTML`` through ``esc()`` (the page is dashboard.html; the board
        routes serve the same page).  A value like ``<script>`` therefore
        reaches the page as text, never as markup."""
        from pathlib import Path

        from ahawr_runner import __file__ as module_file

        text = Path(module_file).with_name("dashboard.html").read_text(encoding="utf-8")
        # the esc() definition exists and escapes all five dangerous characters
        assert "const esc = (s) =>" in text
        assert 'String(s ?? "")' in text
        for entity in ("&lt;", "&quot;", "&#39;", "&gt;", "&amp;"):
            assert entity in text
        # every innerHTML write that carries data (a ${...} interpolation) must
        # pass its values through esc(); the only writes without a value are
        # the static reset (box.innerHTML = "") and fixed markup.
        unescaped = [
            line.strip()
            for line in text.splitlines()
            if ".innerHTML" in line and "${" in line and "esc(" not in line
        ]
        assert not unescaped, (
            "innerHTML values are not escaped through esc(): " + repr(unescaped)
        )


class TestConfirmGate:
    """Every dangerous action is refused with 403 while the mission is
    running and no ``confirm=true`` is passed; the confirmation lets the
    action through and the change lands in the changelog."""

    async def _make_running(self, board_client) -> None:
        await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": (await board_client.get("/api/board/live-states/sk1"))
            .json()["live_state"]["updated_at"],
            "status": "active",
        })

    async def test_delete_running_mission_without_confirm_is_403(self, board_client):
        await self._make_running(board_client)
        r = await board_client.delete("/api/board/missions/m1")
        assert r.status_code == 403
        assert r.json()["code"] == "guard"

    async def test_delete_running_mission_with_confirm_is_200_and_audited(
        self, board_client
    ):
        await self._make_running(board_client)
        r = await board_client.delete("/api/board/missions/m1", params={"confirm": "true"})
        assert r.status_code == 200
        r = await board_client.get("/api/board/changelog")
        assert any(
            e["action"] == "mission delete" and e["mission_id"] == "m1"
            for e in r.json()["changelog"]
        )

    async def test_stop_running_mission_without_confirm_is_403(self, board_client):
        await self._make_running(board_client)
        r = await board_client.post("/api/board/missions/m1/stop")
        assert r.status_code == 403
        assert r.json()["code"] == "guard"

    async def test_stop_running_mission_with_confirm_is_200_and_audited(
        self, board_client
    ):
        await self._make_running(board_client)
        r = await board_client.post("/api/board/missions/m1/stop", params={"confirm": "true"})
        assert r.status_code == 200
        r = await board_client.get("/api/board/changelog")
        assert any(
            e["action"] == "live state upsert"
            and e["after_json"].get("status") == "stopped"
            for e in r.json()["changelog"]
        )

    async def test_disable_running_mission_without_confirm_is_403(self, board_client):
        await self._make_running(board_client)
        r = await board_client.post("/api/board/missions/m1/disable")
        assert r.status_code == 403
        assert r.json()["code"] == "guard"

    async def test_disable_running_mission_with_confirm_is_200_and_audited(
        self, board_client
    ):
        await self._make_running(board_client)
        r = await board_client.post("/api/board/missions/m1/disable", params={"confirm": "true"})
        assert r.status_code == 200
        assert r.json()["enabled"] is False
        r = await board_client.get("/api/board/changelog")
        assert any(
            e["action"] == "mission update"
            and e["after_json"].get("enabled") is False
            for e in r.json()["changelog"]
        )

    async def test_remove_queue_running_mission_without_confirm_is_403(self, board_client):
        await self._make_running(board_client)
        r = await board_client.delete("/api/board/queue/m1")
        assert r.status_code == 403
        assert r.json()["code"] == "guard"

    async def test_remove_queue_running_mission_with_confirm_is_200_and_audited(
        self, board_client
    ):
        await self._make_running(board_client)
        r = await board_client.delete("/api/board/queue/m1", params={"confirm": "true"})
        assert r.status_code == 200
        r = await board_client.get("/api/board/changelog")
        assert any(e["action"] == "queue remove" for e in r.json()["changelog"])


class TestStaleVersion409:
    """A version drift is a 409 with code ``conflict``: after a successful
    write a second write with the old version must be refused.  The 409 must
    hold even when both writes land in the same wall second (the row stamps
    must be distinct, otherwise the optimistic lock cannot see the drift)."""

    async def test_stale_version_is_409_on_config(self, board_client):
        expected = (await board_client.get("/api/board/missions/m1/config")).json()["version"]
        r = await board_client.post("/api/board/missions/m1/config", json={
            "expected_version": expected, "hints": "first",
        })
        assert r.status_code == 200
        # a second write with the old version: the version drift is a conflict
        r = await board_client.post("/api/board/missions/m1/config", json={
            "expected_version": expected, "hints": "second",
        })
        assert r.status_code == 409
        assert r.json()["code"] == "conflict"

    async def test_stale_version_is_409_on_live_state(self, board_client):
        expected = (await board_client.get("/api/board/live-states/sk1")).json()["live_state"]["updated_at"]
        r = await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": expected, "status": "active",
        })
        assert r.status_code == 200
        # the same write again with the old version: the drift is a conflict
        # (both writes land in the same second — the stamps must still differ)
        r = await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": expected, "status": "stopped",
        })
        assert r.status_code == 409
        assert r.json()["code"] == "conflict"

    async def test_stale_version_is_409_on_task_update(self, board_client):
        await board_client.post("/api/board/missions/m1/tasks", json={
            "title": "second", "objective": "two",
        })
        expected = (await board_client.get("/api/board/missions/m1/plan")).json()["version"]
        r = await board_client.post("/api/board/missions/m1/tasks/T002", json={
            "expected_version": expected, "objective": "edited once",
        })
        assert r.status_code == 200
        r = await board_client.post("/api/board/missions/m1/tasks/T002", json={
            "expected_version": expected, "objective": "edited twice",
        })
        assert r.status_code == 409
        assert r.json()["code"] == "conflict"


class Test422Validation:
    """The 400 (422-class) mapping for a request body that is malformed (a
    value the schema rejects or a field that carries no usable value).
    The board answers with a readable message: a named ``code`` and an
    ``error`` message, never a bare 500."""

    async def test_invalid_policy_body_answers_with_the_problems(self, board_client):
        # the policy check is a validation endpoint: a malformed body (a
        # policy without a usable variants list) is answered as data with
        # valid=false and the named problems — never a bare 500, and never
        # a 409/403/503 (the board keeps its own error codes for those)
        r = await board_client.post("/api/board/thinking/policy", json={
            "policy": {"variants": []},
        })
        assert r.status_code == 200
        assert r.json()["valid"] is False
        assert "variants" in r.json()["problems"][0]

    async def test_mission_id_with_space_and_slash_is_400_on_create(self, board_client):
        # a space and a slash make the id an unusable field on the create body
        r = await board_client.post("/api/board/missions/create", json={
            "mission_id": "bad id/slash", "objective": "x",
        })
        assert r.status_code in (400, 422)
        assert r.json()["code"] == "bad_mission_id"
        assert "not a valid slug" in r.json()["error"]["message"]


class TestChangelogAudit:
    """Every write endpoint leaves a row in ``board.changelog`` (the before
    row is saved first, so the action and the changed field are visible)."""

    async def _actions(self, board_client) -> list[str]:
        r = await board_client.get("/api/board/changelog")
        return [e["action"] for e in r.json()["changelog"]]

    async def test_update_mission_writes_a_changelog_row(self, board_client):
        r = await board_client.get("/api/board/missions/m1")
        expected = r.json()["mission"]["updated_at"]
        r = await board_client.post("/api/board/missions/m1", json={
            "expected_version": expected, "objective": "audited",
        })
        assert r.status_code == 200
        r = await board_client.get("/api/board/changelog")
        entry = next(
            e for e in r.json()["changelog"]
            if e["action"] == "mission update" and e["mission_id"] == "m1"
        )
        assert entry["after_json"]["objective"] == "audited"

    async def test_create_mission_writes_a_changelog_row(self, board_client):
        r = await board_client.post("/api/board/missions/create", json={
            "mission_id": "m2", "source_mission_id": "m1",
            "objective": "new mission",
        })
        assert r.status_code == 200
        r = await board_client.get("/api/board/changelog")
        assert any(
            e["action"] == "mission create" and e["mission_id"] == "m2"
            for e in r.json()["changelog"]
        )

    async def test_upsert_live_state_writes_a_changelog_row(self, board_client):
        r = await board_client.get("/api/board/live-states/sk1")
        expected = r.json()["live_state"]["updated_at"]
        r = await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": expected, "status": "active",
        })
        assert r.status_code == 200
        r = await board_client.get("/api/board/changelog")
        assert any(
            e["action"] == "live state upsert"
            and e["after_json"]["status"] == "active"
            for e in r.json()["changelog"]
        )

    async def test_add_task_writes_a_changelog_row(self, board_client):
        r = await board_client.post("/api/board/missions/m1/tasks", json={
            "title": "audited", "objective": "two",
        })
        assert r.status_code == 200
        # the plan edit is audited through the live-state write that carries the
        # new plan
        r = await board_client.get("/api/board/changelog")
        entries = [
            e for e in r.json()["changelog"]
            if e["action"] == "live state upsert"
            and (e["after_json"] or {}).get("plan")
            and len((e["after_json"]["plan"] or {}).get("tasks") or []) == 2
        ]
        assert entries
        assert any(
            t.get("title") == "audited" for t in entries[0]["after_json"]["plan"]["tasks"]
        )

    async def test_update_task_writes_a_changelog_row(self, board_client):
        # add a second task: with the live row still at T001 it is "waiting"
        # and editable, while T001 (the live task) is running and read-only
        await board_client.post("/api/board/missions/m1/tasks", json={
            "title": "second", "objective": "two",
        })
        expected = (await board_client.get("/api/board/missions/m1/plan")).json()["version"]
        r = await board_client.post("/api/board/missions/m1/tasks/T002", json={
            "expected_version": expected, "objective": "edited",
        })
        assert r.status_code == 200
        # the plan edit is audited through the live-state write that carries
        # the new plan
        r = await board_client.get("/api/board/changelog")
        entry = next(
            e for e in r.json()["changelog"]
            if e["action"] == "live state upsert"
            and e["after_json"].get("plan")
        )
        assert entry["after_json"]["plan"]["tasks"][1]["objective"] == "edited"

    async def test_set_task_hint_writes_a_changelog_row(self, board_client):
        # add a second task: with the live row still at T001 it is "waiting"
        # and the hint is settable, while T001 (the live task) is running and
        # read-only
        await board_client.post("/api/board/missions/m1/tasks", json={
            "title": "second", "objective": "two",
        })
        expected = (await board_client.get("/api/board/missions/m1/plan")).json()["version"]
        r = await board_client.post("/api/board/missions/m1/tasks/T002/hint", json={
            "expected_version": expected, "hint": "audited hint",
        })
        assert r.status_code == 200
        # the hint lives in the task override, audited as its own row
        r = await board_client.get("/api/board/changelog")
        entry = next(
            e for e in r.json()["changelog"]
            if e["action"] == "task_override set" and e["task_key"] == "T002"
        )
        assert entry["after_json"]["hint"] == "audited hint"

    async def test_update_config_writes_a_changelog_row(self, board_client):
        expected = (await board_client.get("/api/board/missions/m1/config")).json()["version"]
        r = await board_client.post("/api/board/missions/m1/config", json={
            "expected_version": expected, "hints": "audited hints",
        })
        assert r.status_code == 200
        # the config edit is audited through the config row's own audit
        r = await board_client.get("/api/board/changelog")
        entry = next(
            e for e in r.json()["changelog"]
            if e["action"] == "mission_config set" and e["mission_id"] == "m1"
        )
        assert entry["after_json"]["config_json"]["hints"] == "audited hints"

    async def test_delete_task_writes_a_changelog_row(self, board_client):
        r = await board_client.delete("/api/board/missions/m1/tasks/T1")
        assert r.status_code == 200
        # the plan edit is audited through the live-state write that carries
        # the new plan
        r = await board_client.get("/api/board/changelog")
        entry = next(
            e for e in r.json()["changelog"]
            if e["action"] == "live state upsert"
            and e["after_json"].get("plan")
        )
        assert entry["after_json"]["plan"]["tasks"] == []

    async def test_remove_queue_writes_a_changelog_row(self, board_client):
        r = await board_client.delete("/api/board/queue/m1")
        assert r.status_code == 200
        r = await board_client.get("/api/board/changelog")
        assert any(e["action"] == "queue remove" for e in r.json()["changelog"])


class TestChangelogCoverage:
    """Every write endpoint of the board router writes a ``board.changelog``
    row on success: the row count grows by exactly the expected amount after
    each write (create and delete each write two rows; every other write one)."""

    async def test_every_write_endpoint_writes_a_changelog_row(self, board_client):
        async def count() -> int:
            return len((await board_client.get("/api/board/changelog")).json()["changelog"])

        baseline = await count()

        # mission create: the mission row and the queue snapshot are two rows
        await board_client.post("/api/board/missions/create", json={
            "mission_id": "m2", "source_mission_id": "m1", "objective": "new",
        })
        assert await count() == baseline + 2

        # mission delete: the mission row and the queue snapshot are two rows
        # (delete m1 while m2 is still there: m1 is not running, no confirm needed)
        await board_client.delete("/api/board/missions/m1")
        assert await count() == baseline + 4

        # a plan edit (adding a task) is audited through the live-state row
        await board_client.post("/api/board/missions/m2/tasks", json={
            "title": "added", "objective": "two",
        })
        assert await count() == baseline + 5

        # the plan must then hold a second, waiting task for the task edit and
        # delete below to be valid (a fresh mission's only task is the live
        # one and read-only)
        await board_client.post("/api/board/missions/m2/tasks", json={
            "title": "second", "objective": "two",
        })
        assert await count() == baseline + 6

        # a task edit is audited through the live-state row too
        expected = (await board_client.get("/api/board/missions/m2/plan")).json()["version"]
        await board_client.post("/api/board/missions/m2/tasks/T002", json={
            "expected_version": expected, "objective": "edited",
        })
        assert await count() == baseline + 7

        # deleting a task is a live-state write (the new plan)
        await board_client.delete("/api/board/missions/m2/tasks/T002")
        assert await count() == baseline + 8

        # the config row writes its own audit row
        expected = (await board_client.get("/api/board/missions/m2/config")).json()["version"]
        await board_client.post("/api/board/missions/m2/config", json={
            "expected_version": expected, "hints": "audited",
        })
        assert await count() == baseline + 9

        # the live-state row writes its own audit row
        expected = (await board_client.get("/api/board/live-states/m2")).json()["live_state"]["updated_at"]
        await board_client.post("/api/board/live-states/m2", json={
            "expected_version": expected, "status": "active",
        })
        assert await count() == baseline + 10

        # queue add and queue remove each write the queue snapshot row
        await board_client.post("/api/board/queue/add", json={"mission_id": "m3"})
        assert await count() == baseline + 11
        await board_client.delete("/api/board/queue/m2", params={"confirm": "true"})
        assert await count() == baseline + 12

        # flag set and flag remove each write the flag row
        await board_client.post("/api/board/flags/pause", json={"value": "1"})
        assert await count() == baseline + 13
        await board_client.delete("/api/board/flags/pause")
        assert await count() == baseline + 14

        # template set and template remove each write the template row
        await board_client.post("/api/board/templates/base", json={"mission_id": "m2"})
        assert await count() == baseline + 15
        await board_client.delete("/api/board/templates/base")
        assert await count() == baseline + 16

        # the confirmed stop and the confirmed disable each write their live row
        await board_client.post("/api/board/missions/m2/stop", params={"confirm": "true"})
        assert await count() == baseline + 17
        await board_client.post("/api/board/missions/m2/disable", params={"confirm": "true"})
        assert await count() == baseline + 18


class TestErrorMapping:
    """The status mapping the board routes must keep: 409 on a version
    drift, 403 on a guarded action, 503 when the store is unavailable."""

    async def test_update_mission_with_stale_version_is_409(self, board_client):
        r = await board_client.get("/api/board/missions/m1")
        stale = r.json()["mission"]["updated_at"]
        await board_client.post("/api/board/missions/m1", json={
            "expected_version": stale, "objective": "first",
        })
        r = await board_client.post("/api/board/missions/m1", json={
            "expected_version": stale, "objective": "second",
        })
        assert r.status_code == 409
        assert r.json()["code"] == "conflict"

    async def test_guarded_actions_are_403(self, board_client):
        # stop a running mission without confirm
        await board_client.post("/api/board/live-states/sk1", json={
            "expected_version": (await board_client.get("/api/board/live-states/sk1"))
            .json()["live_state"]["updated_at"],
            "status": "active",
        })
        r = await board_client.post("/api/board/missions/m1/stop")
        assert r.status_code == 403
        assert r.json()["code"] == "guard"

    async def test_store_unavailable_is_503_on_the_stats_routes(self, settings):
        from ahawr_runner.api import create_app
        app = create_app(settings)
        await _run_lifespan(app)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            for path in ("/api/board/missions/m1/stats",
                        "/api/board/missions/m1/readiness",
                        "/api/board/changelog"):
                r = await c.get(path)
                assert r.status_code == 503
                assert r.json()["code"] == "unavailable"


class TestSummary:
    """GET /api/board/summary: every mission in one response (state group,
    position, project, tasks, cached figures) and the projects (stored rules
    plus the default).  A failing or absent runner gives null figures and
    HTTP 200."""

    def test_summary_helpers_use_the_live_states_they_are_given(self):
        """The Live State rows carry whole plans: one read of all rows serves every mission,
        a read per mission made the summary of 340 missions take 15 s."""
        import time

        from ahawr_runner import board_api, board_stats
        from ahawr_runner.board import InMemoryBoardStore

        class SingleReadCounter(InMemoryBoardStore):
            reads = 0

            def get_live_state(self, state_key):
                self.reads += 1
                return super().get_live_state(state_key)

        store = SingleReadCounter()
        store.upsert_live_state("zsk", None, plan={"tasks": [{"id": "T1", "objective": "o"}]},
                                status="completed")
        live_states = {row.state_key: row for row in store.list_live_states()}
        board_api._cached_task_list(store, "zsk", live_states)  # the cold read fills the cache
        board_stats._SUMMARY_CACHE["zm"] = (time.monotonic(), {"attempts": 1})
        store.reads = 0

        tasks = board_api._cached_task_list(store, "zsk", live_states)
        figures = board_stats.cached_mission_figures(object(), store, "zsk", "zm", live_states)

        assert [task["id"] for task in tasks] == ["T1"]
        assert figures == {"attempts": 1}
        assert store.reads == 0
        board_stats._SUMMARY_CACHE.pop("zm", None)

    async def test_summary_shape_with_a_failing_manager(self, settings):
        """With a manager that raises, the figures are nulls but the route
        still answers HTTP 200 (a failing or absent runner never errors)."""
        from ahawr_runner.api import create_app
        from ahawr_runner.board import InMemoryBoardStore, Mission, QueueEntry

        class FailingManager:
            def __getattr__(self, name):
                raise RuntimeError("runner unreachable")

        store = InMemoryBoardStore()
        store._missions["m1"] = Mission(
            mission_id="m1", state_namespace="sk1", name="Source",
            working_directory="/tmp/x", rules=["r1"],
            acceptance_criteria=["c1"], retrieval_corpora=["corpus"],
            updated_at="2026-01-01T00:00:00+00:00",
        )
        store._queue["m1"] = QueueEntry(position=0, mission_id="m1", enabled=True)
        store._queue_order.append("m1")
        store.upsert_live_state("sk1", None, plan={"tasks": [{"id": "T1", "objective": "one"}]},
                              status="queued")
        app = create_app(settings)
        app.state.board_store = store
        # set the failing manager after the lifespan (the lifespan wires the real one)
        await _run_lifespan(app)
        app.state.manager = FailingManager()
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/board/summary")
        assert r.status_code == 200
        body = r.json()
        assert "missions" in body and "projects" in body
        m = body["missions"][0]
        for field in ("mission_id", "name", "state_group", "position",
                      "project", "tasks", "attempts", "hours", "tokens",
                      "cache_ratio", "cost", "tok_s", "thinking_share"):
            assert field in m
        # the manager raises: every figure is null
        for field in ("attempts", "hours", "tokens", "cache_ratio", "cost",
                      "tok_s", "thinking_share"):
            assert m[field] is None
        # the single mission is in the default project (its last folder name)
        assert len(body["projects"]) == 1
        assert body["projects"][0]["mission_ids"] == ["m1"]

    async def test_summary_project_rule_merges_matching_folders(self, settings):
        """A stored project rule 'D:/ClaudeProjects/model-bench/*/rag-platform'
        merges missions whose working directory matches it into one project."""
        from ahawr_runner.api import create_app
        from ahawr_runner.board import InMemoryBoardStore, Mission, QueueEntry

        store = InMemoryBoardStore()
        store.put_project_rules(
            [{"name": "model-bench",
              "pattern": "D:/ClaudeProjects/model-bench/*/rag-platform",
              "position": 1}],
            None,
        )
        store._missions["mb1"] = Mission(
            mission_id="mb1", state_namespace="skb1", name="Bench A",
            working_directory="D:/ClaudeProjects/model-bench/run1/rag-platform",
            rules=["r1"], acceptance_criteria=["c1"], retrieval_corpora=["c"],
            updated_at="2026-01-01T00:00:00+00:00",
        )
        store._missions["mb2"] = Mission(
            mission_id="mb2", state_namespace="skb2", name="Bench B",
            working_directory="D:/ClaudeProjects/model-bench/run2/rag-platform",
            rules=["r1"], acceptance_criteria=["c1"], retrieval_corpora=["c"],
            updated_at="2026-01-01T00:00:00+00:00",
        )
        store._queue["mb1"] = QueueEntry(position=0, mission_id="mb1", enabled=True)
        store._queue["mb2"] = QueueEntry(position=1, mission_id="mb2", enabled=True)
        store._queue_order.append("mb1")
        store._queue_order.append("mb2")
        store.upsert_live_state("skb1", None, plan={"tasks": []}, status="queued")
        store.upsert_live_state("skb2", None, plan={"tasks": []}, status="queued")
        app = create_app(settings)
        app.state.board_store = store
        await _run_lifespan(app)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/board/summary")
        assert r.status_code == 200
        body = r.json()
        # both missions match the stored rule: one project, two mission_ids
        assert len(body["projects"]) == 1
        p = body["projects"][0]
        assert p["key"] == "model-bench"
        assert p["name"] == "model-bench"
        assert p["rule"] == "D:/ClaudeProjects/model-bench/*/rag-platform"
        assert sorted(p["mission_ids"]) == ["mb1", "mb2"]
        # each mission carries the project
        for m in body["missions"]:
            assert m["project"] == {"key": "model-bench", "name": "model-bench",
                                    "rule": "D:/ClaudeProjects/model-bench/*/rag-platform"}
        # positions are taken from the queue
        by_id = {m["mission_id"]: m for m in body["missions"]}
        assert by_id["mb1"]["position"] == 0
        assert by_id["mb2"]["position"] == 1

    async def test_summary_task_status_mapping_and_attempts(self, settings):
        """The summary maps the mission-card status to its vocabulary and flags
        an accepted task retried to ``accepted_retry``; task ids are parsed as
        T[0-9]+[A-Z]*."""
        from ahawr_runner.api import create_app
        from ahawr_runner.board import InMemoryBoardStore, Mission, QueueEntry

        store = InMemoryBoardStore()
        store._missions["m1"] = Mission(
            mission_id="m1", state_namespace="sk1", name="Source",
            working_directory="/tmp/x", rules=["r1"],
            acceptance_criteria=["c1"], retrieval_corpora=["c"],
            updated_at="2026-01-01T00:00:00+00:00",
        )
        store._queue["m1"] = QueueEntry(position=0, mission_id="m1", enabled=True)
        store._queue_order.append("m1")
        store.upsert_live_state(
            "sk1", None,
            plan={"tasks": [
                {"id": "T1", "objective": "one", "dependencies": ["T0"]},
                {"id": "T2", "objective": "two"},
            ]},
            status="active", task_index=1,
        )
        # T1 is behind the current task (task_index=1 -> T2 is current): its
        # last review_status is "pass", so it derives to "accepted"; it has
        # two attempts, hence "accepted_retry" in the summary.
        store.append_event("sk1", {
            "task_id": "T1", "task_attempt": 1,
            "event_type": "review_parsed",
            "review_reason": "all good", "review_status": "pass", "review_score": 5,
            "worker_run_id": "run_a",
        })
        store.append_event("sk1", {
            "task_id": "T1", "task_attempt": 2,
            "event_type": "review_parsed",
            "review_reason": "all good", "review_status": "pass", "review_score": 5,
            "worker_run_id": "run_b",
        })
        # T2 is the current task (task_index=1) with no events yet: "running"
        app = create_app(settings)
        app.state.board_store = store
        await _run_lifespan(app)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/board/summary")
        assert r.status_code == 200
        tasks = r.json()["missions"][0]["tasks"]
        by_id = {t["id"]: t for t in tasks}
        # T1 is accepted and retried twice -> accepted_retry, attempts 2
        assert by_id["T1"]["status"] == "accepted_retry"
        assert by_id["T1"]["attempts"] == 2
        assert by_id["T1"]["deps"] == ["T0"]
        # T2 is the current task, no events: running
        assert by_id["T2"]["status"] == "running"
        assert by_id["T2"]["attempts"] == 0


class TestTimeline:
    """GET /api/board/missions/{id}/timeline: accepted reviews and the
    obstacles (rejected_3x, timeout, interrupted) from the event log and the
    manager; empty lists on missing data or a missing/failing manager."""

    def _store_with_events(self, settings, events):
        from ahawr_runner.api import create_app

        store = InMemoryBoardStore()
        store._missions["m1"] = Mission(
            mission_id="m1", state_namespace="sk1", name="Source",
            working_directory="/tmp/x", rules=["r1"],
            acceptance_criteria=["c1"], retrieval_corpora=["corpus"],
            updated_at="2026-01-01T00:00:00+00:00",
        )
        store._queue["m1"] = QueueEntry(position=0, mission_id="m1", enabled=True)
        store._queue_order.append("m1")
        store.upsert_live_state("sk1", None, plan={"tasks": []}, status="queued")
        for e in events:
            store.append_event("sk1", e)
        app = create_app(settings)
        app.state.board_store = store
        return app

    async def test_timeline_no_events_returns_empty_lists(self, settings):
        """A mission with no events: 200 with both lists empty."""
        app = self._store_with_events(settings, [])
        await _run_lifespan(app)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/board/missions/m1/timeline")
        assert r.status_code == 200
        assert r.json() == {"accepted": [], "obstacles": []}

    async def test_timeline_accepted_and_rejected_3x(self, settings):
        """A pass review (carrying only review_reason, as the events store it)
        lands in accepted; three needs_changes reviews give a rejected_3x
        obstacle.  ts may be None: assert only on task and kind."""
        app = self._store_with_events(settings, [
            {"task_id": "T1", "event_type": "review_parsed",
             "review_reason": "pass"},
            {"task_id": "T2", "event_type": "review_parsed",
             "review_reason": "needs_changes"},
            {"task_id": "T2", "event_type": "review_parsed",
             "review_reason": "needs_changes"},
            {"task_id": "T2", "event_type": "review_parsed",
             "review_reason": "needs_changes"},
        ])
        await _run_lifespan(app)
        app.state.manager = None
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/board/missions/m1/timeline")
        assert r.status_code == 200
        body = r.json()
        assert len(body["accepted"]) == 1
        assert body["accepted"][0]["task"] == "T1"
        assert len(body["obstacles"]) == 1
        assert body["obstacles"][0]["kind"] == "rejected_3x"
        assert body["obstacles"][0]["task"] == "T2"

    async def test_timeline_missing_or_failing_manager_gives_empty_lists(self, settings):
        """manager=None and a manager that raises both answer 200 with both
        lists empty, even when events are present."""
        app = self._store_with_events(settings, [
            {"task_id": "T1", "event_type": "review_parsed",
             "review_reason": "pass", "worker_run_id": "run_a"},
        ])
        await _run_lifespan(app)
        app.state.manager = None
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/board/missions/m1/timeline")
        assert r.status_code == 200
        assert r.json() == {"accepted": [], "obstacles": []}

        class FailingManager:
            def __getattr__(self, name):
                raise RuntimeError("runner unreachable")

        app.state.manager = FailingManager()
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/board/missions/m1/timeline")
        assert r.status_code == 200
        assert r.json() == {"accepted": [], "obstacles": []}

    async def test_timeline_unknown_mission_gives_404(self, settings):
        app = self._store_with_events(settings, [])
        await _run_lifespan(app)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/board/missions/unknown/timeline")
        assert r.status_code == 404


PLAN_TASKS = [
    {"id": "T001", "objective": "one"},
    {"id": "T002", "objective": "two"},
    {"id": "T003", "objective": "three"},
    {"id": "T004", "objective": "four"},
]
STALE_VERSION = "1999-01-01T00:00:00+00:00"


@asynccontextmanager
async def _plan_client(settings, tasks=PLAN_TASKS, status="queued", task_index=0, events=()):
    """A client on mission m1 whose live row holds ``tasks``; the live task is ``task_index``."""
    from ahawr_runner.api import create_app

    store = InMemoryBoardStore()
    store._missions["m1"] = Mission(
        mission_id="m1", state_namespace="sk1", name="Source",
        working_directory="/tmp/x", rules=["r1"],
        acceptance_criteria=["c1"], retrieval_corpora=["corpus"],
        updated_at="2026-01-01T00:00:00+00:00",
    )
    store._queue["m1"] = QueueEntry(position=0, mission_id="m1", enabled=True)
    store._queue_order.append("m1")
    store.upsert_live_state("sk1", None, plan={"tasks": copy.deepcopy(tasks)},
                            status=status, task_index=task_index, task_attempt=0)
    for e in events:
        store.append_event("sk1", e)
    app = create_app(settings)
    app.state.board_store = store
    await _run_lifespan(app)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c, store


async def _live(c) -> dict:
    return (await c.get("/api/board/live-states/sk1")).json()["live_state"]


def _task(plan: dict, objective: str) -> dict:
    return next(t for t in plan["tasks"] if t["objective"] == objective)


def _objectives(plan: dict) -> list[str]:
    return [t["objective"] for t in plan["tasks"]]


def _ui_check(needed: bool = False, **over) -> dict:
    check = {"needed": needed, "why": "shows the form", "scenario": "submit", "steps": ["open"]}
    check.update(over)
    return check


class TestPlanUiCheckAndQa:
    """The optional per-task ui_check and plan-level qa: old plans stay valid
    and unchanged, the fields survive a save, and malformed values get a 400
    with the reason."""

    async def test_plan_without_the_fields_is_saved_unchanged(self, settings):
        plan = {"tasks": [{"id": "T1", "objective": "one"}]}
        async with _plan_client(settings) as (c, _store):
            live = await _live(c)
            r = await c.post("/api/board/live-states/sk1", json={
                "expected_version": live["updated_at"], "plan": copy.deepcopy(plan),
            })
            assert r.status_code == 200
            assert r.json()["live_state"]["plan"] == plan

    async def test_ui_check_and_qa_round_trip_through_a_save(self, settings):
        plan = {
            "tasks": [
                {"id": "T1", "objective": "one", "ui_check": _ui_check(needed=True)},
                {"id": "T2", "objective": "two", "ui_check": _ui_check(needed=False)},
            ],
            "qa": {"needed": True, "reasons": ["form"], "scenarios": ["submit"]},
        }
        async with _plan_client(settings) as (c, _store):
            live = await _live(c)
            r = await c.post("/api/board/live-states/sk1", json={
                "expected_version": live["updated_at"], "plan": copy.deepcopy(plan),
            })
            assert r.status_code == 200
            assert r.json()["live_state"]["plan"] == plan
            assert (await _live(c))["plan"] == plan

    @pytest.mark.parametrize("check, reason", [
        ({"needed": "yes", "why": "w", "scenario": "s", "steps": []}, "ui_check.needed"),
        ({"needed": True, "why": "w", "scenario": "s"}, "ui_check must be an object"),
        ({"needed": True, "why": "w", "scenario": "s", "steps": "open"}, "ui_check.steps"),
        ({"needed": True, "why": 3, "scenario": "s", "steps": []}, "ui_check.why"),
    ])
    async def test_malformed_ui_check_is_400_with_the_reason(self, settings, check, reason):
        plan = {"tasks": [{"id": "T1", "objective": "one", "ui_check": check}]}
        async with _plan_client(settings) as (c, _store):
            live = await _live(c)
            r = await c.post("/api/board/live-states/sk1", json={
                "expected_version": live["updated_at"], "plan": plan,
            })
            assert r.status_code == 400
            assert r.json()["code"] == "bad_request"
            assert reason in r.json()["error"]["message"]

    async def test_qa_needed_without_a_needed_ui_check_is_400(self, settings):
        plan = {
            "tasks": [{"id": "T1", "objective": "one", "ui_check": _ui_check(needed=False)}],
            "qa": {"needed": True, "reasons": ["form"], "scenarios": ["submit"]},
        }
        async with _plan_client(settings) as (c, _store):
            live = await _live(c)
            r = await c.post("/api/board/live-states/sk1", json={
                "expected_version": live["updated_at"], "plan": plan,
            })
            assert r.status_code == 400
            assert "no task has a needed ui_check" in r.json()["error"]["message"]

    async def test_more_than_three_needed_ui_checks_is_400(self, settings):
        plan = {"tasks": [
            {"id": f"T{i}", "objective": f"o{i}", "ui_check": _ui_check(needed=True)}
            for i in range(1, 5)
        ]}
        async with _plan_client(settings) as (c, _store):
            live = await _live(c)
            r = await c.post("/api/board/live-states/sk1", json={
                "expected_version": live["updated_at"], "plan": plan,
            })
            assert r.status_code == 400
            assert "at most 3" in r.json()["error"]["message"]

    async def test_create_rejects_a_malformed_ui_check(self, board_client):
        r = await board_client.post("/api/board/missions/create", json={
            "mission_id": "m2", "source_mission_id": "m1", "objective": "x",
            "plan": {"tasks": [{"id": "T1", "ui_check": {"needed": 1}}]},
        })
        assert r.status_code == 400
        assert "ui_check" in r.json()["error"]["message"]

    async def test_create_accepts_a_valid_ui_check(self, board_client):
        r = await board_client.post("/api/board/missions/create", json={
            "mission_id": "m2", "source_mission_id": "m1", "objective": "x",
            "plan": {"tasks": [{"id": "T1", "ui_check": _ui_check(needed=True)}]},
        })
        assert r.status_code == 200


class TestPlanWrites:
    """Reorder, dependency and move writes on the in-memory store: the status
    codes (200, 403 guard, 409 conflict, 422 cycle) and running_warning."""

    async def test_reorder_independent_waiting_tasks_logs_a_change(self, settings):
        async with _plan_client(settings) as (c, store):
            before = len(store.changelog(1000))
            live = await _live(c)
            r = await c.post("/api/board/missions/m1/tasks/reorder", json={
                "expected_version": live["updated_at"], "order": ["T004", "T003", "T002"],
            })
            assert r.status_code == 200
            body = r.json()
            assert _objectives(body["plan"]) == ["one", "four", "three", "two"]
            assert body["changelog"]["action"] == "task reorder"
            assert body["running_warning"] is False
            assert len(store.changelog(1000)) > before
            assert any(e.action == "live state upsert" for e in store.changelog(1000))

    async def test_reorder_breaking_a_dependency_gives_403(self, settings):
        tasks = copy.deepcopy(PLAN_TASKS)
        tasks[1]["dependencies"] = ["T004"]
        async with _plan_client(settings, tasks=tasks) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/reorder", json={
                "expected_version": (await _live(c))["updated_at"],
                "order": ["T002", "T003", "T004"],
            })
            assert r.status_code == 403
            assert r.json()["code"] == "guard"
            assert r.json()["broken"] == [["T004", "T002"]]
            assert _objectives((await _live(c))["plan"]) == ["one", "two", "three", "four"]

    async def test_reorder_moving_the_running_task_gives_403(self, settings):
        async with _plan_client(settings) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/reorder", json={
                "expected_version": (await _live(c))["updated_at"],
                "order": ["T001", "T002", "T003", "T004"],
            })
            assert r.status_code == 403
            assert r.json()["code"] == "guard"
            assert r.json()["locked"] == ["T001"]

    async def test_reorder_stale_version_gives_409(self, settings):
        async with _plan_client(settings) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/reorder", json={
                "expected_version": STALE_VERSION, "order": ["T004", "T003", "T002"],
            })
            assert r.status_code == 409
            assert r.json()["code"] == "conflict"
            assert _objectives((await _live(c))["plan"]) == ["one", "two", "three", "four"]

    async def test_add_then_remove_dependency(self, settings):
        async with _plan_client(settings) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/T004/dependencies", json={
                "expected_version": (await _live(c))["updated_at"],
                "action": "add", "dependency": "T002",
            })
            assert r.status_code == 200
            body = r.json()
            assert body["changelog"]["action"] == "task dependency add"
            assert _task(body["plan"], "four")["dependencies"] == ["T002"]
            assert body["running_warning"] is False

            r = await c.post("/api/board/missions/m1/tasks/T004/dependencies", json={
                "expected_version": (await _live(c))["updated_at"],
                "action": "remove", "dependency": "T002",
            })
            assert r.status_code == 200
            assert r.json()["changelog"]["action"] == "task dependency remove"
            assert _task(r.json()["plan"], "four")["dependencies"] == []

    async def test_dependency_closing_a_cycle_gives_422_with_the_pair(self, settings):
        tasks = copy.deepcopy(PLAN_TASKS)
        tasks[2]["dependencies"] = ["T002"]
        async with _plan_client(settings, tasks=tasks) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/T002/dependencies", json={
                "expected_version": (await _live(c))["updated_at"],
                "action": "add", "dependency": "T003",
            })
            assert r.status_code == 422
            assert r.json()["code"] == "cycle"
            assert r.json()["closing_pair"] == ["T003", "T002"]
            assert _task((await _live(c))["plan"], "two").get("dependencies", []) == []

    async def test_new_dependency_already_violated_repairs_the_order(self, settings):
        async with _plan_client(settings) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/T002/dependencies", json={
                "expected_version": (await _live(c))["updated_at"],
                "action": "add", "dependency": "T004",
            })
            assert r.status_code == 200
            plan = r.json()["plan"]
            assert _objectives(plan) == ["one", "three", "four", "two"]
            assert _task(plan, "two")["dependencies"] == [
                next(t["id"] for t in plan["tasks"] if t["objective"] == "four"),
            ]

    async def test_dependency_stale_version_gives_409(self, settings):
        async with _plan_client(settings) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/T002/dependencies", json={
                "expected_version": STALE_VERSION, "action": "add", "dependency": "T004",
            })
            assert r.status_code == 409
            assert r.json()["code"] == "conflict"

    async def test_dependency_on_the_running_task_gives_403(self, settings):
        async with _plan_client(settings) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/T001/dependencies", json={
                "expected_version": (await _live(c))["updated_at"],
                "action": "add", "dependency": "T002",
            })
            assert r.status_code == 403
            assert r.json()["code"] == "guard"
            assert r.json()["locked"] == ["T001"]

    async def test_running_warning_for_an_active_mission(self, settings):
        async with _plan_client(settings, status="active") as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/reorder", json={
                "expected_version": (await _live(c))["updated_at"],
                "order": ["T004", "T003", "T002"],
            })
            assert r.status_code == 200
            assert r.json()["running_warning"] is True

            r = await c.post("/api/board/missions/m1/tasks/T002/dependencies", json={
                "expected_version": (await _live(c))["updated_at"],
                "action": "add", "dependency": "T003",
            })
            assert r.status_code == 200
            assert r.json()["running_warning"] is True

    async def test_move_running_task_gives_403(self, settings):
        async with _plan_client(settings) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/T001/move", json={
                "expected_version": (await _live(c))["updated_at"], "to_position": 2,
            })
            assert r.status_code == 403
            assert r.json()["code"] == "guard"

    async def test_move_accepted_task_gives_403(self, settings):
        events = [{"task_id": "T001", "event_type": "review_parsed", "review_status": "pass"}]
        async with _plan_client(settings, task_index=1, events=events) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/T001/move", json={
                "expected_version": (await _live(c))["updated_at"], "to_position": 3,
            })
            assert r.status_code == 403
            assert r.json()["code"] == "guard"

    async def test_move_stale_version_gives_409(self, settings):
        async with _plan_client(settings) as (c, _):
            r = await c.post("/api/board/missions/m1/tasks/T003/move", json={
                "expected_version": STALE_VERSION, "to_position": 1,
            })
            assert r.status_code == 409
            assert r.json()["code"] == "conflict"


def test_queue_version_accepts_a_method() -> None:
    """The Pg store computes the queue version in a method; a bound method must never reach the JSON response."""
    from ahawr_runner.board_api import _queue_version

    class WithMethod:
        def _queue_version(self) -> str:
            return "2026-10-17T00:00:00+00:00"

    class WithStamp:
        _queue_version = "v7"

    class Empty:
        _queue_version = ""

    assert _queue_version(WithMethod()) == "2026-10-17T00:00:00+00:00"
    assert _queue_version(WithStamp()) == "v7"
    assert _queue_version(Empty()) is None


QA_SCENARIO = "kanban stale queue version shows the refresh message"
PNG_BYTES = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def qa_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    runs = tmp_path / "runs"
    nightly = tmp_path / "nightly-verdict.json"
    monkeypatch.setattr(board_api, "RUNS_DIR", runs)
    monkeypatch.setattr(board_api, "NIGHTLY_VERDICT_PATH", nightly)
    return runs, nightly


async def _plan_qa(client, scenarios: list[str]) -> None:
    store = client._transport.app.state.board_store
    plan = {"tasks": [{"id": "T1", "objective": "one"}],
            "qa": {"needed": True, "reasons": ["ui"], "scenarios": scenarios}}
    store.upsert_live_state("sk1", None, plan=plan, status="queued")


def _write_run(runs: Path, name: str, verdict: dict) -> Path:
    run = runs / name
    run.mkdir(parents=True)
    (run / "verdict.json").write_text(json.dumps(verdict), encoding="utf-8")
    (run / "step-2.png").write_bytes(PNG_BYTES)
    return run


class TestMissionQa:
    async def test_no_verdict_is_an_empty_answer(self, board_client, qa_dirs) -> None:
        await _plan_qa(board_client, [QA_SCENARIO])
        response = await board_client.get("/api/board/missions/m1/qa")
        assert response.status_code == 200
        assert response.json() == {"verdict": None, "verdicts": []}

    async def test_plan_without_scenarios_gets_no_verdict(self, board_client, qa_dirs) -> None:
        runs, _ = qa_dirs
        _write_run(runs, "qa-ab12", build_verdict(scenario=QA_SCENARIO, failed_step=2))
        await _plan_qa(board_client, [])
        response = await board_client.get("/api/board/missions/m1/qa")
        assert response.json() == {"verdict": None, "verdicts": []}

    async def test_failing_verdict_names_the_step_and_links_the_screenshot(
        self, board_client, qa_dirs
    ) -> None:
        runs, _ = qa_dirs
        _write_run(runs, "qa-ab12", build_verdict(
            scenario=QA_SCENARIO, failed_step=2, failed_reason="no refresh message",
            screenshots=["qa-ab12/step-2.png"]))
        await _plan_qa(board_client, [QA_SCENARIO])
        verdict = (await board_client.get("/api/board/missions/m1/qa")).json()["verdict"]
        assert verdict["verdict"] == "fail"
        assert verdict["failed_step"] == 2
        assert verdict["failed_reason"] == "no refresh message"
        assert verdict["screenshots"] == [
            {"name": "qa-ab12/step-2.png", "url": "/api/board/qa/screenshots/qa-ab12/step-2.png"}
        ]

    async def test_blocked_verdict_carries_its_reason(self, board_client, qa_dirs) -> None:
        runs, _ = qa_dirs
        _write_run(runs, "qa-cd34", build_verdict(
            scenario=QA_SCENARIO, blocked_reason="stack did not start"))
        await _plan_qa(board_client, [QA_SCENARIO])
        verdict = (await board_client.get("/api/board/missions/m1/qa")).json()["verdict"]
        assert verdict["verdict"] == "blocked"
        assert verdict["blocked_reason"] == "stack did not start"

    async def test_nightly_file_is_read_when_no_run_matches(self, board_client, qa_dirs) -> None:
        _, nightly = qa_dirs
        nightly.write_text(json.dumps([build_verdict(scenario=QA_SCENARIO)]), encoding="utf-8")
        await _plan_qa(board_client, [QA_SCENARIO])
        verdict = (await board_client.get("/api/board/missions/m1/qa")).json()["verdict"]
        assert verdict["verdict"] == "pass"

    async def test_nightly_dict_file_is_read_from_scenarios_key(
        self, board_client, qa_dirs
    ) -> None:
        _, nightly = qa_dirs
        nightly.write_text(
            json.dumps({"scenarios": [build_verdict(scenario=QA_SCENARIO)], "layers": []}),
            encoding="utf-8",
        )
        await _plan_qa(board_client, [QA_SCENARIO])
        verdict = (await board_client.get("/api/board/missions/m1/qa")).json()["verdict"]
        assert verdict["verdict"] == "pass"

    async def test_text_is_redacted_on_the_way_out(self, board_client, qa_dirs) -> None:
        runs, _ = qa_dirs
        secret = "sk-abcdefghijklmnopqrstuvwxyz0123"
        _write_run(runs, "qa-ab12", build_verdict(
            scenario=QA_SCENARIO, failed_step=0, failed_reason=f"token {secret}"))
        await _plan_qa(board_client, [QA_SCENARIO])
        response = await board_client.get("/api/board/missions/m1/qa")
        assert secret not in response.text

    async def test_unknown_mission_is_not_found(self, board_client, qa_dirs) -> None:
        response = await board_client.get("/api/board/missions/nope/qa")
        assert response.status_code == 404

    async def test_screenshot_is_served_from_the_runs_directory(
        self, board_client, qa_dirs
    ) -> None:
        runs, _ = qa_dirs
        _write_run(runs, "qa-ab12", build_verdict(scenario=QA_SCENARIO))
        response = await board_client.get("/api/board/qa/screenshots/qa-ab12/step-2.png")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        assert response.content == PNG_BYTES

    async def test_traversal_out_of_the_runs_directory_is_refused(
        self, board_client, qa_dirs, tmp_path
    ) -> None:
        runs, _ = qa_dirs
        _write_run(runs, "qa-ab12", build_verdict(scenario=QA_SCENARIO))
        (tmp_path / "secret.png").write_bytes(PNG_BYTES)
        for path in ("qa-ab12/..%2F..%2Fsecret.png", "..%2F..%2Fsecret.png/x.png",
                     "qa-ab12/%2e%2e%2fsecret.png", "qa-ab12/notes.txt"):
            response = await board_client.get(f"/api/board/qa/screenshots/{path}")
            assert response.status_code == 404, path


OVERRIDES_VALID = '{"retrieval": {"enabled": true, "corpora": ["made-corpus-a"]}}'


async def _mission_version(board_client) -> str:
    return (await board_client.get("/api/board/missions/m1")).json()["mission"]["updated_at"]


async def _stored_overrides(board_client) -> str | None:
    mission = (await board_client.get("/api/board/missions/m1")).json()["mission"]
    return mission["overrides_json"]


async def test_save_overrides_json_through_the_version_check(board_client):
    r = await board_client.post("/api/board/missions/m1", json={
        "expected_version": await _mission_version(board_client),
        "overrides_json": OVERRIDES_VALID,
    })
    assert r.status_code == 200
    assert r.json()["mission"]["overrides_json"] == OVERRIDES_VALID
    assert r.json()["mission"]["retrieval_corpora"] == ["corpus"]


async def test_invalid_overrides_json_is_rejected_and_not_stored(board_client):
    r = await board_client.post("/api/board/missions/m1", json={
        "expected_version": await _mission_version(board_client),
        "overrides_json": '{"retrieval": {"timeout_ms": 500}, "warp": 1}',
    })
    assert r.status_code == 400
    assert r.json()["error"]["message"] == (
        "overrides_json: retrieval.timeout_ms must be an integer >= 1000, got 500; "
        'overrides_json: unknown key "warp"'
    )
    assert await _stored_overrides(board_client) is None


async def test_overrides_json_text_that_is_not_json_is_rejected(board_client):
    r = await board_client.post("/api/board/missions/m1", json={
        "expected_version": await _mission_version(board_client),
        "overrides_json": '{"retrieval": ',
    })
    assert r.status_code == 400
    assert r.json()["error"]["message"] == "overrides_json: invalid JSON"


async def test_overrides_json_save_with_stale_version_is_409(board_client):
    r = await board_client.post("/api/board/missions/m1", json={
        "expected_version": "2000-01-01T00:00:00+00:00",
        "overrides_json": OVERRIDES_VALID,
    })
    assert r.status_code == 409
    assert await _stored_overrides(board_client) is None


class _FakePgCursor:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows

    def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _FakePgConn:
    def __init__(self, rows: list[dict[str, Any]], columns: set[str] | None = None) -> None:
        self.rows = rows
        self.columns = columns or set()
        self.sql: list[str] = []
        self.executed: list[tuple[str, Any]] = []

    def execute(self, sql: str, params: Any = ()) -> _FakePgCursor:
        self.sql.append(sql)
        self.executed.append((sql, params))
        if "information_schema" in sql:
            return _FakePgCursor([{"column_name": c} for c in sorted(self.columns)])
        if "count(*)" in sql:
            return _FakePgCursor([{"count": 0}])
        return _FakePgCursor(self.rows)

    def transaction(self) -> nullcontext[None]:
        return nullcontext()


def _pg_store(
    rows: list[dict[str, Any]], columns: set[str] | None = None
) -> tuple[PgBoardStore, _FakePgConn]:
    store = PgBoardStore.__new__(PgBoardStore)
    conn = _FakePgConn(rows, columns)
    store._conn = cast(Any, conn)
    store._lock = threading.RLock()
    store._columns = {}
    return store, conn


def _pg_mission_row(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "mission_id": "m1", "name": "Mission", "objective": "do it", "working_directory": "/w",
        "version": 1.0, "enabled": True, "rules_json": "[]", "acceptance_criteria_json": "[]",
        "overrides_json": None, "createdAt": None, "updatedAt": None,
        "state_namespace": "m1", "retrieval_corpora_json": '["legacy"]',
    }
    row.update(over)
    return row


def test_pg_mission_with_legacy_keys_reads_them() -> None:
    store, conn = _pg_store([_pg_mission_row(state_namespace="ns-1")])
    mission = store.get_mission("m1")
    assert mission is not None
    assert mission.state_namespace == "ns-1"
    assert mission.retrieval_corpora == ["legacy"]
    assert "->> 'retrieval_corpora_json' AS retrieval_corpora_json" in conn.sql[0]


def test_pg_mission_without_legacy_keys_reads_without_error() -> None:
    row = _pg_mission_row()
    del row["state_namespace"]
    del row["retrieval_corpora_json"]
    store, _ = _pg_store([row])
    missions = store.list_missions()
    assert [m.mission_id for m in missions] == ["m1"]
    assert missions[0].state_namespace == "m1"
    assert missions[0].retrieval_corpora is None


def test_pg_mission_legacy_and_json_only_rows_are_equal_with_equal_json() -> None:
    overrides = '{"retrieval": {"corpora": ["from-json"]}}'
    with_legacy, _ = _pg_store([_pg_mission_row(overrides_json=overrides)])
    row = _pg_mission_row(overrides_json=overrides)
    del row["state_namespace"]
    del row["retrieval_corpora_json"]
    without_legacy, _ = _pg_store([row])
    assert with_legacy.get_mission("m1") == without_legacy.get_mission("m1")
    assert with_legacy.get_mission("m1").retrieval_corpora == ["from-json"]


_MISSION_COLUMNS = {
    "mission_id", "name", "objective", "working_directory", "version", "enabled", "rules_json",
    "acceptance_criteria_json", "overrides_json", "createdAt", "updatedAt",
}
_LEGACY_COLUMNS = {"state_namespace", "retrieval_corpora_json"}
_HERMES_COLUMNS = {
    "profile_id", "enabled", "architect_model", "worker_provider", "worker_model",
    "max_tasks", "roles_json", "features_json", "thinking_json", "retrieval_json",
    "engine_json", "updatedAt",
}


def _create_pg_mission(columns: set[str]) -> _FakePgConn:
    store, conn = _pg_store([], columns)
    mission = Mission(mission_id="m1", state_namespace="ns-1", retrieval_corpora=["a"])
    store.create_mission_rows(mission, LiveState(state_key="ns-1"), None)
    return conn


def _mission_insert(conn: _FakePgConn) -> tuple[str, Any]:
    return next(
        (sql, params) for sql, params in conn.executed
        if sql.startswith(f"INSERT INTO {_MISSIONS_TABLE} ")
    )


def test_pg_create_without_legacy_columns_omits_them() -> None:
    sql, params = _mission_insert(_create_pg_mission(_MISSION_COLUMNS))
    assert "state_namespace" not in sql
    assert "retrieval_corpora_json" not in sql
    assert "m1" in params
    assert '["a"]' not in params


def test_pg_create_with_legacy_columns_writes_them() -> None:
    sql, params = _mission_insert(_create_pg_mission(_MISSION_COLUMNS | _LEGACY_COLUMNS))
    assert "state_namespace" in sql
    assert "retrieval_corpora_json" in sql
    assert "ns-1" in params
    assert '["a"]' in params


def test_pg_update_drops_legacy_field_when_column_is_gone() -> None:
    store, conn = _pg_store([_pg_mission_row()], _MISSION_COLUMNS)
    store.update_mission("m1", None, name="renamed", state_namespace="ns-2")
    update = next(sql for sql, _ in conn.executed if sql.startswith("UPDATE "))
    assert "name = %s" in update
    assert "state_namespace" not in update


def test_pg_update_hermes_drops_legacy_field_when_column_is_gone() -> None:
    store, conn = _pg_store([{"updatedAt": "2026-01-01T00:00:00+00:00"}], _HERMES_COLUMNS)
    store.update_hermes_config(None, max_tasks=3, retrieval_url="http://example.invalid")
    update = next(sql for sql, _ in conn.executed if sql.startswith("UPDATE "))
    assert "max_tasks = %s" in update
    assert "retrieval_url" not in update


_STAND_IN_REQUEST: Any = {"type": "http", "method": "GET", "path": "/probe"}


def test_conflict_handler_maps_conflict_error_to_409_conflict() -> None:
    """Pinned: board_api._on_conflict answers 409 with code conflict and the
    exception message as error.message (the handler ignores the request, so a
    bare scope stand-in stands for any Request)."""
    response = board_api._on_conflict(_STAND_IN_REQUEST, ConflictError("queue already busy"))
    assert response.status_code == 409
    assert json.loads(bytes(response.body)) == {
        "status": "failed",
        "error": {"code": "conflict", "message": "queue already busy"},
        "code": "conflict",
        "status_code": 409,
    }


def test_missing_handler_maps_key_error_to_404_not_found() -> None:
    """Pinned: board_api._on_missing answers 404 with code not_found and the
    key repr as the message (str(KeyError) keeps the quotes)."""
    response = board_api._on_missing(_STAND_IN_REQUEST, KeyError("m9"))
    assert response.status_code == 404
    assert json.loads(bytes(response.body)) == {
        "status": "failed",
        "error": {"code": "not_found", "message": "'m9'"},
        "code": "not_found",
        "status_code": 404,
    }


def test_value_handler_maps_value_error_to_400_bad_request() -> None:
    """Pinned: board_api._on_value answers 400 with code bad_request and the
    exception message as error.message."""
    response = board_api._on_value(_STAND_IN_REQUEST, ValueError("mission_id is empty"))
    assert response.status_code == 400
    assert json.loads(bytes(response.body)) == {
        "status": "failed",
        "error": {"code": "bad_request", "message": "mission_id is empty"},
        "code": "bad_request",
        "status_code": 400,
    }


def test_runtime_handler_maps_runtime_error_to_503_unavailable() -> None:
    """Pinned: board_api._on_runtime answers 503 with code unavailable and the
    exception message as error.message."""
    response = board_api._on_runtime(_STAND_IN_REQUEST, RuntimeError("pg connection lost"))
    assert response.status_code == 503
    assert json.loads(bytes(response.body)) == {
        "status": "failed",
        "error": {"code": "unavailable", "message": "pg connection lost"},
        "code": "unavailable",
        "status_code": 503,
    }


#: The board router's registration order, pinned as data (the "before"
#: snapshot of T002): every method/path pair ``board_api.router`` registers,
#: in the order it registers them.  A route added, dropped or re-ordered
#: shows up here as a diff instead of a silent change.
_BOARD_ROUTE_ORDER: list[tuple[str, str]] = [
    ("GET", "/api/board/status"),
    ("GET", "/api/board/missions"),
    ("GET", "/api/board/missions/{mission_id}"),
    ("GET", "/api/board/missions/{mission_id}/qa"),
    ("GET", "/api/board/qa/screenshots/{run_name}/{file_name}"),
    ("POST", "/api/board/missions/create"),
    ("POST", "/api/board/missions/{mission_id}"),
    ("DELETE", "/api/board/missions/{mission_id}"),
    ("GET", "/api/board/filter-options"),
    ("GET", "/api/board/live-states"),
    ("GET", "/api/board/live-states/{state_key}"),
    ("POST", "/api/board/live-states/{state_key}"),
    ("GET", "/api/board/missions/{mission_id}/plan"),
    ("POST", "/api/board/missions/{mission_id}/tasks/reorder"),
    ("POST", "/api/board/missions/{mission_id}/tasks/{task_key}/dependencies"),
    ("POST", "/api/board/missions/{mission_id}/tasks/{task_key}"),
    ("POST", "/api/board/missions/{mission_id}/tasks"),
    ("DELETE", "/api/board/missions/{mission_id}/tasks/{task_key}"),
    ("POST", "/api/board/missions/{mission_id}/tasks/{task_key}/move"),
    ("POST", "/api/board/missions/{mission_id}/tasks/{task_key}/duplicate"),
    ("POST", "/api/board/missions/{mission_id}/tasks/{task_key}/hint"),
    ("POST", "/api/board/missions/{mission_id}/tasks/{task_key}/retry"),
    ("GET", "/api/board/missions/{mission_id}/readiness"),
    ("POST", "/api/board/missions/{mission_id}/start"),
    ("POST", "/api/board/missions/{mission_id}/stop"),
    ("POST", "/api/board/missions/{mission_id}/reset-run-state"),
    ("POST", "/api/board/missions/{mission_id}/disable"),
    ("POST", "/api/board/missions/{mission_id}/enable"),
    ("POST", "/api/board/missions/{mission_id}/run-next"),
    ("POST", "/api/board/missions/{mission_id}/run-now"),
    ("GET", "/api/board/missions/{mission_id}/export"),
    ("POST", "/api/board/missions/{mission_id}/export"),
    ("POST", "/api/board/changelog/{changelog_id}/rollback"),
    ("GET", "/api/board/templates"),
    ("POST", "/api/board/templates/{name}"),
    ("DELETE", "/api/board/templates/{name}"),
    ("GET", "/api/board/queue"),
    ("POST", "/api/board/queue"),
    ("POST", "/api/board/queue/add"),
    ("DELETE", "/api/board/queue/{mission_id}"),
    ("POST", "/api/board/queue/move"),
    ("POST", "/api/board/queue/set-enabled"),
    ("POST", "/api/board/queue/reorder"),
    ("POST", "/api/board/queue/first"),
    ("POST", "/api/board/queue/last"),
    ("POST", "/api/board/queue/retry-not-completed"),
    ("GET", "/api/board/missions/{mission_id}/config"),
    ("POST", "/api/board/missions/{mission_id}/config"),
    ("GET", "/api/board/flags"),
    ("POST", "/api/board/flags/{key}"),
    ("DELETE", "/api/board/flags/{key}"),
    ("GET", "/api/board/missions/{mission_id}/preflight"),
    ("POST", "/api/board/missions/{mission_id}/preflight"),
    ("GET", "/api/board/missions/{mission_id}/claudemd"),
    ("PUT", "/api/board/missions/{mission_id}/claudemd"),
    ("GET", "/api/board/changelog"),
    ("GET", "/api/board/missions/{mission_id}/stats"),
    ("GET", "/api/board/missions/{mission_id}/tasks/{task_key}/stats"),
    ("GET", "/api/board/missions/{mission_id}/stats/detail"),
    ("GET", "/api/board/missions/{mission_id}/tasks/{task_key}/stats/detail"),
    ("GET", "/api/board/projects/{project}/stats"),
    ("GET", "/api/board/missions/{mission_id}/timeline"),
    ("GET", "/api/board/runs/{run_id}/task-list"),
    ("GET", "/api/board/summary"),
    ("POST", "/api/board/thinking/policy"),
    ("POST", "/api/board/thinking/variant"),
    ("POST", "/api/board/thinking/layout"),
    ("POST", "/api/board/thinking/stats"),
    ("POST", "/api/board/thinking/thompson"),
    ("GET", "/api/board/project-rules"),
    ("PUT", "/api/board/project-rules"),
    ("GET", "/api/board/roles"),
    ("PUT", "/api/board/roles"),
    ("GET", "/api/board/missions/{mission_id}/roles"),
    ("PUT", "/api/board/missions/{mission_id}/roles"),
    ("GET", "/api/board/features"),
    ("PUT", "/api/board/features"),
    ("GET", "/api/board/thinking"),
    ("PUT", "/api/board/thinking"),
    ("GET", "/api/board/retrieval"),
    ("PUT", "/api/board/retrieval"),
    ("GET", "/api/board/engine"),
    ("PUT", "/api/board/engine"),
    ("GET", "/api/board/missions/{mission_id}/features"),
    ("PUT", "/api/board/missions/{mission_id}/features"),
    ("GET", "/api/board/i18n"),
    ("POST", "/api/board/i18n/languages"),
    ("PUT", "/api/board/i18n/{lang}/{key}"),
    ("GET", "/api/board/missions/{mission_id}/lessons"),
    ("GET", "/api/board/missions/{mission_id}/lessons/stats"),
    ("GET", "/api/board/lessons/stats"),
    ("GET", "/api/board/missions/{mission_id}/tasks/{task_id}/lessons"),
    ("GET", "/api/board/lessons/{lesson_id}"),
    ("PUT", "/api/board/lessons/{lesson_id}"),
    ("POST", "/api/board/lessons/{lesson_id}/retire"),
    ("POST", "/api/board/lessons/{lesson_id}/promote"),
    ("POST", "/api/board/lessons/{lesson_id}/restore"),
    ("DELETE", "/api/board/lessons/{lesson_id}"),
    ("POST", "/api/board/lessons/write"),
    ("POST", "/api/board/lessons/select"),
    ("POST", "/api/board/lessons/outcome"),
]


def test_board_router_lists_routes_in_registration_order() -> None:
    """Pinned: the board router registers exactly the method/path pairs of
    ``_BOARD_ROUTE_ORDER``, in this order — ``/missions/create`` ahead of
    ``/missions/{mission_id}`` so the literal path matches, and the lessons
    section last."""
    # router.routes is typed as list[BaseRoute]; the entries are APIRoute
    registered: list[tuple[str, str]] = [
        (sorted(route.methods)[0], route.path)
        for route in cast(list[Any], board_api.router.routes)
    ]
    assert len(registered) == len(_BOARD_ROUTE_ORDER)
    assert registered == _BOARD_ROUTE_ORDER


class TestFirstRouteGroup:
    """The first group of the board router: the ``status`` section and the
    ``missions`` section (routes 1-8 of ``_BOARD_ROUTE_ORDER`)."""

    async def test_status_route_answers_ok_when_a_store_is_wired(
        self, board_client: AsyncClient
    ) -> None:
        """GET /api/board/status is {"status": "ok"} whenever a store is on
        app.state.board_store; the 503 branch is TestUnavailableStore."""
        r = await board_client.get("/api/board/status")
        assert r.status_code == 200
        assert r.json() == {"status": "ok"}

    async def test_missions_route_lists_queue_groups_and_mission_rows(
        self, board_client: AsyncClient
    ) -> None:
        r = await board_client.get("/api/board/missions")
        assert r.status_code == 200
        body = r.json()
        assert body["groups"] == {
            "running": [],
            "queued": ["m1"],
            "completed": [],
            "not_completed": [],
            "stopped": [],
            "disabled": [],
        }
        assert [mission["mission_id"] for mission in body["missions"]] == ["m1"]

    async def test_mission_route_returns_mission_state_config_and_defaults(
        self, board_client: AsyncClient
    ) -> None:
        r = await board_client.get("/api/board/missions/m1")
        assert r.status_code == 200
        body = r.json()
        assert sorted(body) == [
            "config",
            "defaults",
            "live_state",
            "mission",
            "task_overrides",
            "task_views",
        ]
        assert body["mission"]["mission_id"] == "m1"
        assert body["live_state"]["state_key"] == "sk1"
        assert body["config"]["hints"] == "HINTS"

    async def test_mission_route_is_404_for_an_unknown_mission(
        self, board_client: AsyncClient
    ) -> None:
        r = await board_client.get("/api/board/missions/absent")
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"
        assert "mission 'absent' not found" in r.json()["error"]["message"]

    async def test_mission_qa_route_answers_empty_with_no_verdict(
        self, board_client: AsyncClient
    ) -> None:
        r = await board_client.get("/api/board/missions/m1/qa")
        assert r.status_code == 200
        assert r.json() == {"verdict": None, "verdicts": []}

    async def test_qa_qa_route_is_404_for_an_unknown_mission(
        self, board_client: AsyncClient
    ) -> None:
        r = await board_client.get("/api/board/missions/absent/qa")
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"

    async def test_screenshot_route_is_404_when_the_file_is_not_on_disk(
        self, board_client: AsyncClient
    ) -> None:
        r = await board_client.get("/api/board/qa/screenshots/qa-absent/missing.png")
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"
        assert "screenshot 'missing.png' not found" in r.json()["error"]["message"]

    async def test_create_route_needs_a_source_mission_or_a_template(
        self, board_client: AsyncClient
    ) -> None:
        r = await board_client.post(
            "/api/board/missions/create", json={"mission_id": "m3", "objective": "x"}
        )
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"

    async def test_create_route_returns_mission_state_queue_and_diff(
        self, board_client: AsyncClient
    ) -> None:
        r = await board_client.post(
            "/api/board/missions/create",
            json={
                "mission_id": "m2",
                "source_mission_id": "m1",
                "objective": "do it",
                "plan": {"tasks": [{"id": "T1"}]},
            },
        )
        assert r.status_code == 200
        body = r.json()
        assert sorted(body) == ["diff", "live_state", "mission", "queue"]
        assert body["mission"]["mission_id"] == "m2"
        assert body["mission"]["objective"] == "do it"

    async def test_update_route_needs_at_least_one_field(self, board_client: AsyncClient) -> None:
        r = await board_client.post("/api/board/missions/m1", json={"who": "operator"})
        assert r.status_code == 400
        assert r.json()["code"] == "bad_request"
        assert r.json()["error"]["message"] == "no fields to update"

    async def test_update_route_with_expected_version_returns_the_mission(
        self, board_client: AsyncClient
    ) -> None:
        r = await board_client.post(
            "/api/board/missions/m1",
            json={"expected_version": "2026-01-01T00:00:00+00:00", "objective": "pinned"},
        )
        assert r.status_code == 200
        assert list(r.json()) == ["mission"]
        assert r.json()["mission"]["objective"] == "pinned"

    async def test_update_route_is_404_for_an_unknown_mission(
        self, board_client: AsyncClient
    ) -> None:
        r = await board_client.post(
            "/api/board/missions/absent", json={"expected_version": "x", "objective": "y"}
        )
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"

    async def test_delete_route_removes_the_mission_and_its_queue_entry(
        self, board_client: AsyncClient
    ) -> None:
        """m1 is queued, not running, so the confirm gate does not apply."""
        r = await board_client.delete("/api/board/missions/m1")
        assert r.status_code == 200
        assert r.json() == {"deleted": "m1"}
        assert (await board_client.get("/api/board/missions")).json()["missions"] == []
        assert (await board_client.get("/api/board/queue")).json()["queue"] == []

    async def test_delete_route_needs_confirm_for_a_running_mission(
        self, board_client: AsyncClient
    ) -> None:
        """A live state that is active blocks the delete; confirm=true clears
        the guard and the save still returns the deleted id."""
        r = await board_client.get("/api/board/live-states/sk1")
        state = r.json()["live_state"]
        r = await board_client.post(
            "/api/board/live-states/sk1",
            json={"expected_version": state["updated_at"], "status": "active"},
        )
        assert r.status_code == 200
        r = await board_client.delete("/api/board/missions/m1")
        assert r.status_code == 403
        assert r.json()["code"] == "guard"
        r = await board_client.delete("/api/board/missions/m1", params={"confirm": "true"})
        assert r.status_code == 200
        assert r.json() == {"deleted": "m1"}


def test_task_attempts_reads_the_event_log_once() -> None:
    """The event rows carry whole run outputs: the attempts come from one read, not one per task."""
    from ahawr_runner import board_api
    from ahawr_runner.board import InMemoryBoardStore, LiveState

    class Counting(InMemoryBoardStore):
        reads = 0

        def events(self, state_key):  # type: ignore[no-untyped-def]
            Counting.reads += 1
            return super().events(state_key)

    store = Counting()
    store._live["sk"] = LiveState(
        state_key="sk", status="active", task_index=1, task_attempt=1,
        plan={"tasks": [{"id": "T001"}, {"id": "T002"}, {"id": "T003"}]},
    )
    store._events["sk"] = [
        {"task_id": "T001", "task_attempt": 1}, {"task_id": "T001", "task_attempt": 2},
        {"task_id": "T002", "task_attempt": 1},
    ]
    Counting.reads = 0
    assert board_api._task_attempts(store, "sk") == {"T001": 2, "T002": 1, "T003": 0}
    assert Counting.reads == 2  # one for the attempts, one inside task_views


class _PanelRunStore:
    """A run store that answers only ``get_run``: any other attribute access is a write
    the task-list route must never make (docs/task-list-panel.md: read-only panel)."""

    def __init__(self, run: dict[str, Any] | None) -> None:
        self._run = run

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        if self._run is not None and self._run.get("run_id") == run_id:
            return dict(self._run)
        return None

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the task-list route touched store.{name}")


class _PanelProfile:
    def __init__(self, engine: str) -> None:
        self.engine = engine


class _PanelEvents:
    """The event log of one run; ``fail`` makes the read raise, the error state."""

    def __init__(self, entries: list[dict[str, Any]], fail: bool = False) -> None:
        self._entries = entries
        self._fail = fail

    def read(self, run_id: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        if self._fail:
            raise RunnerError("unavailable", f"run {run_id}: the event log could not be read")
        return list(self._entries), None


class _CountingPanelEvents(_PanelEvents):
    """The same log, counting how many times it was opened: a finished run answered from
    its saved payload must not read the log again (T024)."""

    def __init__(self, entries: list[dict[str, Any]], fail: bool = False) -> None:
        super().__init__(entries, fail=fail)
        self.reads = 0

    def read(self, run_id: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        self.reads += 1
        return super().read(run_id)


class _TruncatedPanelEvents(_PanelEvents):
    """A log whose read raises the ValueError a cut-off transcript line raises
    (task_list_adapters._transcript_lines): the route answers the error state, never an
    empty task list (docs/task-list-panel.md section 5)."""

    def read(self, run_id: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        raise ValueError("truncated transcript line: not valid JSON")


class _PanelManager:
    """A run manager exposing the two reads the panel needs: the run row and its events."""

    def __init__(
        self,
        run: dict[str, Any] | None,
        entries: list[dict[str, Any]],
        *,
        engine: str | None = None,
        fail: bool = False,
        count_reads: bool = False,
    ) -> None:
        self.store = _PanelRunStore(run)
        # Any: the counting stub adds a `reads` counter the plain stub does not have.
        self.events: Any = (_CountingPanelEvents(entries, fail=fail)
                            if count_reads else _PanelEvents(entries, fail=fail))
        self._engine = engine

    def provider_profile(self, provider: str) -> Any:
        return None if self._engine is None else _PanelProfile(self._engine)


#: The task-tool calls of one Claude run: a create answered with JSON, an update, a
#: status word the mapping table has no entry for ("done" stays unknown), a cancelled
#: task, and a tool answer in prose (never a row, docs/task-list-panel.md section 1).
_PANEL_TASK_EVENTS = [
    {"kind": "tool_use", "id": "c1", "name": "TaskCreate", "t": 1,
     "input": {"task_id": "T1", "title": "one", "status": "pending"}},
    {"kind": "tool_result", "id": "c1", "t": 2,
     "text": json.dumps({"task_id": "T1", "status": "completed"})},
    {"kind": "tool_use", "id": "c2", "name": "TaskUpdate", "t": 3,
     "input": {"task_id": "T2", "title": "two", "status": "in_progress"}},
    {"kind": "tool_use", "id": "c3", "name": "TaskCreate", "t": 4,
     "input": {"task_id": "T3", "title": "three", "status": "done"}},
    {"kind": "tool_use", "id": "c4", "name": "TaskUpdate", "t": 5,
     "input": {"task_id": "T4", "title": "four", "status": "cancelled"}},
    {"kind": "tool_result", "id": "c9", "t": 6, "text": "Task #1 created successfully"},
]

#: The dedup regression fixture the route is tested against below: four task ids, each
#: created with a title and updated with a status only (tests/fixtures/
#: tasklist_dedup_regression.json, the shape the real provider stream answered).
TASKLIST_FIXTURE = Path(__file__).parent / "fixtures" / "tasklist_dedup_regression.json"


def _panel_fixture_events() -> list[dict[str, Any]]:
    """The fixture's event log, re-read per call so a test may mutate its own copy."""
    payload: dict[str, Any] = json.loads(TASKLIST_FIXTURE.read_text(encoding="utf-8"))
    events: list[dict[str, Any]] = payload["events"]
    return events


DASH_HEADER = {"X-AHAWR-Dashboard": "1"}
FLAG_ON = '{"run_task_list_panel": {"enabled": true}}'
# features_defaults.json ships run_task_list_panel off, so both sides of the gate are
# spelled out explicitly: an empty features_json already falls back to off.
FLAG_OFF = '{"run_task_list_panel": {"enabled": false}}'


@asynccontextmanager
async def _panel_client(settings, manager, *, flag_on: bool = False):
    """An app with a stub run manager and the board store, the panel flag as given."""
    from ahawr_runner.api import create_app

    store = InMemoryBoardStore()
    store.update_hermes_config(None, features_json=FLAG_ON if flag_on else FLAG_OFF)
    app = create_app(settings)
    app.state.board_store = store
    await _run_lifespan(app)
    app.state.manager = manager
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, store


class TestRunTaskListPanel:
    """GET /api/board/runs/{run_id}/task-list (docs/task-list-panel.md): the flag gate,
    the dashboard header, the four states of section 5, and totals from provider rows
    only, never from the board plan or from a reason sentence."""

    async def test_flag_off_answers_404(self, settings):
        """With ``run_task_list_panel`` off the path behaves as if it were not mounted."""
        manager = _PanelManager({"run_id": "r1", "provider": "claude", "status": "completed"},
                               _PANEL_TASK_EVENTS)
        async with _panel_client(settings, manager) as (c, _store):
            r = await c.get("/api/board/runs/r1/task-list", headers=DASH_HEADER)
        assert r.status_code == 404

    async def test_only_get_is_mounted(self, settings):
        manager = _PanelManager({"run_id": "r1", "provider": "claude", "status": "completed"},
                                _PANEL_TASK_EVENTS)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.post("/api/board/runs/r1/task-list", headers=DASH_HEADER, json={})
        assert r.status_code == 405

    async def test_missing_dashboard_header_is_403(self, settings):
        manager = _PanelManager({"run_id": "r1", "provider": "claude", "status": "completed"},
                                _PANEL_TASK_EVENTS)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r1/task-list")
        assert r.status_code == 403
        assert r.json()["code"] == "guard"

    async def test_claude_rows_counts_and_provenance(self, settings):
        """Every row comes from a task-tool record; "done" is unknown, a cancelled task
        counts in neither the progress nor the total (sections 2 and 7)."""
        run = {"run_id": "r1", "provider": "claude", "status": "completed", "session_id": "s-1"}
        manager = _PanelManager(run, _PANEL_TASK_EVENTS, engine="claude-code")
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r1/task-list", headers=DASH_HEADER)
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "ready"
        assert body["final"] is True  # the run is completed: this payload is the last one
        assert body["run_id"] == "r1" and body["engine"] == "claude"
        assert body["session_id"] == "s-1"
        assert len(body["tasks"]) == 4
        assert body["completed_count"] == 1
        assert body["total_count"] == 3  # T4 cancelled is out of the total
        statuses = {task["task_id"]: task["status"] for task in body["tasks"]}
        assert statuses == {"T1": "completed", "T2": "in_progress",
                           "T3": "unknown", "T4": "cancelled"}
        row = next(t for t in body["tasks"] if t["task_id"] == "T3")
        assert row["raw_status"] == "done"
        assert row["source_kind"] == "event" and row["run_id"] == "r1"

    async def test_finished_run_with_no_rows_is_empty(self, settings):
        """A finished run whose log carries no task records is empty, not an error."""
        run = {"run_id": "r2", "provider": "claude", "status": "completed"}
        manager = _PanelManager(run, [{"kind": "text", "text": "no task tools here"}])
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r2/task-list", headers=DASH_HEADER)
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "empty"
        assert body["tasks"] == []
        assert body["completed_count"] == 0 and body["total_count"] == 0
        assert "claude" in body["message"]

    async def test_live_run_with_no_rows_is_loading(self, settings):
        run = {"run_id": "r3", "provider": "claude", "status": "running"}
        manager = _PanelManager(run, [])
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r3/task-list", headers=DASH_HEADER)
        body = r.json()
        assert body["state"] == "loading"
        assert body["final"] is False  # the run is live: the bounded retry keeps polling
        assert "waiting for task events" in body["message"]

    async def test_engines_without_a_task_source_are_unsupported(self, settings):
        """hermes and the cli engine answer unsupported with no rows and no totals,
        never as an empty list (section 5)."""
        for provider in ("hermes", "cli"):
            run = {"run_id": "r4", "provider": provider, "status": "completed"}
            manager = _PanelManager(run, [{"kind": "text",
                                           "text": "the gateway reports the run finished"}])
            async with _panel_client(settings, manager, flag_on=True) as (c, _store):
                r = await c.get("/api/board/runs/r4/task-list", headers=DASH_HEADER)
            body = r.json()
            assert body["state"] == "unsupported", provider
            assert body["message"] == f"task list not supported by {provider}"
            assert "tasks" not in body
            assert "completed_count" not in body and "total_count" not in body

    async def test_a_live_run_with_no_todo_list_yet_is_loading(self, settings):
        """OpenCode, Hermes and Codex write their list during the run: "not supported" is the
        answer of a finished run only, a live one is still waiting for it."""
        for provider in ("strata@opencode", "strata@hermes", "@codex"):
            run = {"run_id": "r12", "provider": provider, "status": "running"}
            manager = _PanelManager(run, [{"kind": "text", "text": "reading the files"}])
            async with _panel_client(settings, manager, flag_on=True) as (c, _store):
                r = await c.get("/api/board/runs/r12/task-list", headers=DASH_HEADER)
            assert r.json()["state"] == "loading", provider

    async def test_unreadable_event_log_answers_error(self, settings):
        """A failing read is the error state, never an empty or partial list."""
        run = {"run_id": "r5", "provider": "claude", "status": "completed"}
        manager = _PanelManager(run, _PANEL_TASK_EVENTS, fail=True)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r5/task-list", headers=DASH_HEADER)
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "error"
        assert "could not be read" in body["error"]
        assert "tasks" not in body

    async def test_finished_run_answers_from_the_saved_payload(self, settings: Any) -> None:
        """A finished run's rows are read once and saved: the second request for the same
        run answers the saved payload without opening the event log again (T024)."""
        run = {"run_id": "r11", "provider": "claude", "status": "completed",
               "session_id": "s-11"}
        manager = _PanelManager(run, _PANEL_TASK_EVENTS, engine="claude-code",
                                count_reads=True)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            first = (await c.get("/api/board/runs/r11/task-list", headers=DASH_HEADER)).json()
            second = (await c.get("/api/board/runs/r11/task-list", headers=DASH_HEADER)).json()
        assert first["state"] == "ready" and first["final"] is True
        assert second == first
        assert manager.events.reads == 1  # the log is opened only on the first read

    async def test_a_live_run_is_read_again_on_every_request(self, settings: Any) -> None:
        """Only finished runs keep a saved payload: a live run answers fresh every time,
        so rows that arrive late still reach the panel (T024, the other side)."""
        run = {"run_id": "r12", "provider": "claude", "status": "running",
               "session_id": "s-12"}
        manager = _PanelManager(run, _PANEL_TASK_EVENTS, engine="claude-code",
                                count_reads=True)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            first = (await c.get("/api/board/runs/r12/task-list", headers=DASH_HEADER)).json()
            second = (await c.get("/api/board/runs/r12/task-list", headers=DASH_HEADER)).json()
        assert first["state"] == "ready" and first["final"] is False
        assert second["final"] is False
        assert manager.events.reads == 2

    async def test_a_failed_read_of_a_finished_run_is_not_saved(self, settings: Any) -> None:
        """The error state of a finished run is not frozen into the cache: the saved
        payload rule applies only to data that was actually read (T024)."""
        run = {"run_id": "r13", "provider": "claude", "status": "failed"}
        manager = _PanelManager(run, _PANEL_TASK_EVENTS, fail=True, count_reads=True)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            first = (await c.get("/api/board/runs/r13/task-list", headers=DASH_HEADER)).json()
            second = (await c.get("/api/board/runs/r13/task-list", headers=DASH_HEADER)).json()
        assert first["state"] == "error" and first["final"] is True
        assert second["state"] == "error"
        assert manager.events.reads == 2  # the error is re-read, not the saved payload

    async def test_unknown_run_is_404(self, settings):
        manager = _PanelManager(None, [])
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/nope/task-list", headers=DASH_HEADER)
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"

    async def test_session_filter_keeps_only_the_matching_run(self, settings):
        run = {"run_id": "r6", "provider": "claude", "status": "completed",
               "session_id": "s-1", "claude_session_id": "cs-1"}
        manager = _PanelManager(run, _PANEL_TASK_EVENTS)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            ok = await c.get("/api/board/runs/r6/task-list", headers=DASH_HEADER,
                             params={"session_id": "cs-1"})
            other = await c.get("/api/board/runs/r6/task-list", headers=DASH_HEADER,
                                params={"session_id": "s-9"})
        assert ok.status_code == 200 and ok.json()["state"] == "ready"
        assert other.status_code == 404 and other.json()["code"] == "not_found"

    async def test_every_state_answers_the_run_and_session_it_was_read_for(self, settings):
        """The payload carries run_id and session_id in all four states, so the panel can
        tell its own payload from a stale one of another run (docs section 5)."""
        run = {"run_id": "r8", "provider": "hermes", "status": "completed",
               "session_id": "s-8", "claude_session_id": "cs-8"}
        manager = _PanelManager(run, [{"kind": "text",
                                       "text": "the gateway reports the run finished"}])
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r8/task-list", headers=DASH_HEADER,
                            params={"session_id": "cs-8"})
        body = r.json()
        assert body["state"] == "unsupported"
        assert body["run_id"] == "r8" and body["session_id"] == "s-8"

        loading = {"run_id": "r9", "provider": "claude", "status": "running", "session_id": "s-9"}
        async with _panel_client(settings, _PanelManager(loading, []), flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r9/task-list", headers=DASH_HEADER)
        body = r.json()
        assert body["state"] == "loading"
        assert body["run_id"] == "r9" and body["session_id"] == "s-9"

        broken = {"run_id": "r10", "provider": "claude", "status": "completed",
                 "session_id": "s-10"}
        async with _panel_client(settings, _PanelManager(broken, [], fail=True),
                                 flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r10/task-list", headers=DASH_HEADER)
        body = r.json()
        assert body["state"] == "error"
        assert body["run_id"] == "r10" and body["session_id"] == "s-10"

    async def test_the_route_writes_nothing(self, settings):
        """The panel reads: no run write, no task status, no queue or board change."""
        run = {"run_id": "r7", "provider": "claude", "status": "completed"}
        manager = _PanelManager(run, _PANEL_TASK_EVENTS)
        async with _panel_client(settings, manager, flag_on=True) as (c, store):
            before = store.changelog()
            r = await c.get("/api/board/runs/r7/task-list", headers=DASH_HEADER)
            assert r.status_code == 200
            assert store.changelog() == before
            assert manager.store.get_run("r7") == run

    async def test_characterize_ready_payload_row_count_and_counters(self, settings) -> None:
        """Characterization of the ready payload with a small inline event log: the two
        rows of one task are two distinct entities, one with a confirmed task id and one
        without.  A task created without a task id and updated later with an id answers
        two rows (the same duplicate pinned in tests/test_task_list.py), so the counters
        count both entities: the id-less row carries a status the table named."""
        events = [
            {"kind": "tool_use", "id": "c1", "name": "TaskCreate", "t": 1,
             "input": {"subject": "one", "status": "pending"}},
            {"kind": "tool_use", "id": "c2", "name": "TaskUpdate", "t": 2,
             "input": {"task_id": "T1", "title": "one", "status": "completed"}},
            {"kind": "tool_result", "id": "c9", "t": 3,
             "text": "Task #1 created successfully"},
        ]
        run = {"run_id": "r18", "provider": "claude", "status": "completed",
              "session_id": "s-18"}
        manager = _PanelManager(run, events)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r18/task-list", headers=DASH_HEADER)
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "ready" and body["final"] is True
        assert body["run_id"] == "r18" and body["session_id"] == "s-18"
        assert body["provider"] == "claude" and body["engine"] == "claude"
        assert body["message"] == ""
        assert len(body["tasks"]) == 2  # the entities: the confirmed T1 row then the id-less row
        assert [task["task_id"] for task in body["tasks"]] == ["T1", None]
        assert [task["status"] for task in body["tasks"]] == ["completed", "pending"]
        assert [task["raw_status"] for task in body["tasks"]] == ["completed", "pending"]
        assert body["completed_count"] == 1  # derived from the rows, not the event lines
        assert body["total_count"] == 2  # two entities: the id-less create row and T1
        assert set(body["tasks"][0]) == {
            "task_id", "title", "status", "raw_status", "provider", "engine", "run_id",
            "source_kind", "source_reference", "observed_at", "owner", "dependencies",
            "created_at", "updated_at", "provider_fields",
        }

    async def test_counters_count_task_entities_not_events_or_rows(self, settings: Any) -> None:
        """T010: the counters read the distinct task entities of the reconciled rows, not
        the rows or the events.  One task id reported by two events is one entity, a tool
        result that no task id resolves is no entity when its status is unknown, and an
        unknown status enters the total only when the source confirmed a distinct task
        (docs/task-list-panel.md section 2)."""
        events = [
            {"kind": "tool_use", "id": "e1", "name": "TaskUpdate", "t": 1,
             "input": {"task_id": "T1", "title": "alpha", "status": "completed"}},
            {"kind": "tool_use", "id": "e2", "name": "TaskUpdate", "t": 2,
             "input": {"task_id": "T1", "title": "alpha again", "status": "completed"}},
            {"kind": "tool_result", "id": "e1", "t": 3, "content": {"status": "archived"}},
            {"kind": "tool_use", "id": "e3", "name": "TaskCreate", "t": 4,
             "input": {"subject": "beta", "status": "archived"}},
            {"kind": "tool_use", "id": "e4", "name": "TaskCreate", "t": 5,
             "input": {"task_id": "T2", "title": "gamma", "status": "archived"}},
        ]
        run = {"run_id": "r19", "provider": "claude", "status": "completed",
               "session_id": "s-19"}
        manager = _PanelManager(run, events)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r19/task-list", headers=DASH_HEADER)
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "ready"
        assert len(body["tasks"]) == 2  # T022: the payload lists the entities, not the four rows
        assert [task["task_id"] for task in body["tasks"]] == ["T1", "T2"]
        assert body["completed_count"] == 1  # T1 named twice reaches the progress once
        assert body["total_count"] == 2  # T1 and T2: the two unknown id-less rows are out
        assert body["run_id"] == "r19" and body["session_id"] == "s-19"

    async def test_ready_counters_equal_the_rows_the_client_gets(self, settings: Any) -> None:
        """T016: the counters are recomputed from the payload's own ``tasks`` rows:
        ``total_count`` equals the number of returned rows whose status the table counts
        and ``completed_count`` the completed ones among them; the row whose provider said
        "done" keeps an unknown status: it enters the total, never the progress."""
        events = [
            {"kind": "tool_use", "id": "u1", "name": "TaskUpdate", "t": 1,
             "input": {"task_id": "T1", "title": "one", "status": "completed"}},
            {"kind": "tool_use", "id": "u2", "name": "TaskUpdate", "t": 2,
             "input": {"task_id": "T2", "title": "two", "status": "done"}},
            {"kind": "tool_use", "id": "u3", "name": "TaskUpdate", "t": 3,
             "input": {"task_id": "T3", "title": "three", "status": "cancelled"}},
        ]
        run = {"run_id": "r21", "provider": "claude", "status": "completed",
              "session_id": "s-21"}
        manager = _PanelManager(run, events, engine="claude-code")
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r21/task-list", headers=DASH_HEADER)
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "ready"
        rows = body["tasks"]
        assert len(rows) == 3
        assert body["total_count"] == sum(1 for t in rows if t["status"] != "cancelled")
        assert body["completed_count"] == sum(1 for t in rows if t["status"] == "completed")
        assert body["completed_count"] == 1  # the "done" row is unknown: never completed
        assert body["total_count"] == 2  # T1 and T2: the cancelled T3 is out of the total
        assert {t["raw_status"] for t in rows} == {"completed", "done", "cancelled"}

    async def test_task_list_route_answers_the_regression_fixture_with_four_tasks(
        self, settings: Any,
    ) -> None:
        """GET /api/board/runs/{run_id}/task-list on the dedup regression fixture: the
        eight records of four task ids fold into exactly four rows, all four completed,
        and the sparse update event keeps the title the create event gave it (T013)."""
        run = {"run_id": "r20", "provider": "claude", "status": "completed",
              "session_id": "s-20"}
        manager = _PanelManager(run, _panel_fixture_events(), engine="claude-code")
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r20/task-list", headers=DASH_HEADER,
                            params={"session_id": "s-20"})
            wrong_session = await c.get("/api/board/runs/r20/task-list", headers=DASH_HEADER,
                                        params={"session_id": "s-other"})
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "ready"
        assert len(body["tasks"]) == 4  # eight records, four ids: one row per task
        assert [task["task_id"] for task in body["tasks"]] == [
            "task-01", "task-02", "task-03", "task-04"]
        assert body["completed_count"] == 4
        assert body["total_count"] == 4
        assert body["tasks"][0]["raw_status"] == "completed"
        assert body["tasks"][0]["title"] == (
            "Examine runs.py for CLI dispatch branch and engine registration")
        assert wrong_session.status_code == 404  # the session filter never leaks another run


    async def test_task_list_route_counts_a_replayed_fixture_task_once(
        self, settings: Any,
    ) -> None:
        """GET /api/board/runs/{run_id}/task-list on the fixture log handed over twice
        (the provider re-delivering every event): still four rows and 4/4, one task is
        never duplicated."""
        run = {"run_id": "r21", "provider": "claude", "status": "completed",
              "session_id": "s-21"}
        manager = _PanelManager(run, _panel_fixture_events() * 2)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            body = (await c.get("/api/board/runs/r21/task-list",
                                headers=DASH_HEADER)).json()
        assert [task["task_id"] for task in body["tasks"]] == [
            "task-01", "task-02", "task-03", "task-04"]
        assert body["completed_count"] == 4
        assert body["total_count"] == 4

    async def test_task_list_route_fixture_with_an_unknown_status_is_not_completed(
        self, settings: Any,
    ) -> None:
        """GET /api/board/runs/{run_id}/task-list on the fixture with a status word the
        mapping table has no entry for: the task stays ``unknown``, the progress drops to
        3 while the total stays 4 (docs/task-list-panel.md section 2)."""
        events = _panel_fixture_events()
        events[-1]["message"]["content"][0]["input"]["raw_status"] = "done"
        run = {"run_id": "r22", "provider": "claude", "status": "completed",
              "session_id": "s-22"}
        manager = _PanelManager(run, events)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            body = (await c.get("/api/board/runs/r22/task-list",
                                headers=DASH_HEADER)).json()
        assert body["state"] == "ready"
        assert body["completed_count"] == 3
        assert body["total_count"] == 4
        assert body["tasks"][3]["raw_status"] == "done" and body["tasks"][3]["status"] == "unknown"

    async def test_task_list_route_on_a_truncated_tail_is_error_not_a_partial_list(
        self, settings: Any,
    ) -> None:
        """GET /api/board/runs/{run_id}/task-list when the end of the log is cut
        mid-JSON: the parse failure answers the error state with its reason, and the
        panel never answers the rows readable before the cut as if the log were
        complete, nor an empty list (docs/task-list-panel.md sections 1, 5)."""
        events = _panel_fixture_events()
        events.append({"seq": 9, "timestamp": "2026-11-27T10:00:48.000Z", "type": "assistant",
                       "message": {"content": [{"type": "tool_use", "id": "call_09",
                                               "name": "TaskUpdate",
                                               "input": '{"task_id": "task-05", "raw_status"'}]}})
        events.append({"seq": 10, "type": "user",
                       "message": {"content": [{"type": "tool_result", "tool_use_id": "call_09",
                                               "content": '{"task_id": "task-05", "raw_'}]}})
        run = {"run_id": "r23", "provider": "claude", "status": "completed",
              "session_id": "s-23"}
        manager = _PanelManager(run, events)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            body = (await c.get("/api/board/runs/r23/task-list",
                                headers=DASH_HEADER)).json()
        assert body["state"] == "error"
        assert body["state"] not in {"ready", "empty", "unsupported"}
        assert "tasks" not in body and "completed_count" not in body and "total_count" not in body
        assert "truncated task-list payload" in body["error"]

    async def test_task_list_route_on_a_damaged_source_is_error_not_empty(
        self, settings: Any,
    ) -> None:
        """GET /api/board/runs/{run_id}/task-list on a source whose read dies with the
        ValueError a cut transcript line raises: the error state answers, with no task
        list and no counters, never the empty state (docs/task-list-panel.md section 5)."""
        run = {"run_id": "r24", "provider": "claude", "status": "completed",
              "session_id": "s-24"}
        manager = _PanelManager(run, [])
        manager.events = _TruncatedPanelEvents([])
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r24/task-list", headers=DASH_HEADER)
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "error" and body["state"] != "empty"
        assert "tasks" not in body and "completed_count" not in body and "total_count" not in body
        assert "truncated" in body["error"]


class _PanelRunsStore:
    """A run store holding several runs: it answers ``get_run`` with the live row and
    raises on every other attribute, so a write the route makes on a run store is caught."""

    def __init__(self, runs: dict[str, dict[str, Any]]) -> None:
        self._runs = runs

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        return self._runs.get(run_id)  # the live row: the isolation checks compare it after

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the task-list route touched store.{name}")


class _PanelPerRunEvents:
    """Event logs keyed by run id: a read answers only the entries of that run."""

    def __init__(self, entries_by_run: dict[str, list[dict[str, Any]]]) -> None:
        self._entries_by_run = entries_by_run
        self.reads: list[str] = []

    def read(self, run_id: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        self.reads.append(run_id)
        return list(self._entries_by_run.get(run_id, [])), None


class _PanelMultiRunManager:
    """A manager with several finished runs, each with its own event log: the panel must
    answer every request with only the run it was asked for (run isolation, docs section 5)."""

    def __init__(
        self,
        runs: dict[str, dict[str, Any]],
        entries_by_run: dict[str, list[dict[str, Any]]],
        *,
        engine: str | None = None,
    ) -> None:
        self.store = _PanelRunsStore(runs)
        self.events = _PanelPerRunEvents(entries_by_run)
        self._engine = engine

    def provider_profile(self, provider: str) -> Any:
        return None if self._engine is None else _PanelProfile(self._engine)


class TestRunTaskListIsolation:
    """GET /api/board/runs/{run_id}/task-list pinned against run bleed-through, the
    unknown-status rule and the read-only guarantee (T031, docs/task-list-panel.md
    sections 2 and 5): every assertion below fails if the endpoint answers one run with
    another run's data, calls an unknown raw status completed, or writes task state."""

    async def test_two_finished_runs_never_answer_with_each_other_rows(
        self, settings: Any,
    ) -> None:
        """Each request answers its own run only: no task id, run_id or row of the other
        run reaches the payload, and each run's log is read only for its own request."""
        run_a = {"run_id": "ra", "provider": "claude", "status": "completed", "session_id": "sa"}
        run_b = {"run_id": "rb", "provider": "claude", "status": "completed", "session_id": "sb"}
        events_by_run = {
            "ra": [{"kind": "tool_use", "id": "a1", "name": "TaskCreate", "t": 1,
                    "input": {"task_id": "A1", "title": "run a task", "status": "completed"}},
                   {"kind": "tool_use", "id": "a2", "name": "TaskCreate", "t": 2,
                    "input": {"task_id": "A2", "title": "second of a", "status": "pending"}}],
            "rb": [{"kind": "tool_use", "id": "b1", "name": "TaskCreate", "t": 3,
                    "input": {"task_id": "B1", "title": "run b task", "status": "in_progress"}},
                   {"kind": "tool_use", "id": "b2", "name": "TaskCreate", "t": 4,
                    "input": {"task_id": "A1", "title": "other run", "status": "pending"}}],
        }
        manager = _PanelMultiRunManager({"ra": run_a, "rb": run_b}, events_by_run)
        before = json.loads(json.dumps({"runs": {"ra": run_a, "rb": run_b},
                                        "events": events_by_run}))
        async with _panel_client(settings, manager, flag_on=True) as (c, store):
            changelog_before = store.changelog()
            a = (await c.get("/api/board/runs/ra/task-list", headers=DASH_HEADER)).json()
            b = (await c.get("/api/board/runs/rb/task-list", headers=DASH_HEADER)).json()
            own_session = await c.get("/api/board/runs/ra/task-list", headers=DASH_HEADER,
                                      params={"session_id": "sa"})
            other_session = await c.get("/api/board/runs/ra/task-list", headers=DASH_HEADER,
                                        params={"session_id": "sb"})
        assert a["run_id"] == "ra" and b["run_id"] == "rb"
        assert {task["task_id"] for task in a["tasks"]} == {"A1", "A2"}
        assert {task["task_id"] for task in b["tasks"]} == {"A1", "B1"}
        assert all(row["run_id"] == "ra" for row in a["tasks"])
        assert all(row["run_id"] == "rb" for row in b["tasks"])
        # the shared task id "A1" answers each run's own row, never the other run's
        a_row = next(row for row in a["tasks"] if row["task_id"] == "A1")
        b_row = next(row for row in b["tasks"] if row["task_id"] == "A1")
        assert a_row["title"] == "run a task" and b_row["title"] == "other run"
        assert a_row["run_id"] == "ra" and b_row["run_id"] == "rb"
        assert a["completed_count"] == 1 and b["completed_count"] == 0
        assert a["total_count"] == 2 and b["total_count"] == 2
        assert own_session.status_code == 200  # the run's own session still answers
        assert other_session.status_code == 404  # another run's session is not its panel
        assert manager.events.reads == ["ra", "rb"]  # each log read only for its own run
        assert store.changelog() == changelog_before
        assert manager.store.get_run("ra") == before["runs"]["ra"]
        assert manager.store.get_run("rb") == before["runs"]["rb"]
        assert events_by_run == before["events"]  # the log rows were not mutated either

    async def test_unknown_raw_status_is_never_answered_completed(self, settings: Any) -> None:
        """A status word the mapping table has no entry for stays ``unknown``, never
        ``completed``, and counts in the total but not in the progress (section 2)."""
        run = {"run_id": "r14", "provider": "claude", "status": "completed", "session_id": "s-14"}
        events = [{"kind": "tool_use", "id": "u1", "name": "TaskCreate", "t": 1,
                   "input": {"task_id": "U1", "title": "wird word", "status": "archived"}},
                  {"kind": "tool_use", "id": "u2", "name": "TaskUpdate", "t": 2,
                   "input": {"task_id": "U2", "title": "done word", "status": "done"}}]
        manager = _PanelManager(run, events)
        async with _panel_client(settings, manager, flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r14/task-list", headers=DASH_HEADER)
        assert r.status_code == 200
        body = r.json()
        assert body["state"] == "ready"
        assert [task["status"] for task in body["tasks"]] == ["unknown", "unknown"]
        assert [task["raw_status"] for task in body["tasks"]] == ["archived", "done"]
        assert body["completed_count"] == 0
        assert body["total_count"] == 2

    async def test_unsupported_and_error_states_are_never_empty(self, settings: Any) -> None:
        """An engine with no task source answers unsupported and an unreadable log answers
        error: neither collapses into the empty state with a missing run payload (section 5)."""
        unsupported_run = {"run_id": "r15", "provider": "hermes", "status": "completed",
                           "session_id": "s-15"}
        broken = {"run_id": "r16", "provider": "claude", "status": "completed",
                  "session_id": "s-16"}
        gateway = [{"kind": "text", "text": "the gateway reports the run finished"}]
        async with _panel_client(settings, _PanelManager(unsupported_run, gateway),
                                 flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r15/task-list", headers=DASH_HEADER)
        body = r.json()
        assert body["state"] == "unsupported" and body["state"] != "empty"
        assert "tasks" not in body and "completed_count" not in body and "total_count" not in body
        async with _panel_client(settings, _PanelManager(broken, [], fail=True),
                                 flag_on=True) as (c, _store):
            r = await c.get("/api/board/runs/r16/task-list", headers=DASH_HEADER)
        body = r.json()
        assert body["state"] == "error" and body["state"] != "empty"
        assert "tasks" not in body

    async def test_the_route_mutates_no_task_state(self, settings: Any) -> None:
        """The panel is read-only in the strictest sense: no run row gains a field and no
        event row changes while its payload is answered (docs: read-only panel)."""
        run = {"run_id": "r17", "provider": "claude", "status": "completed", "session_id": "s-17"}
        run_snapshot = copy.deepcopy(run)  # compared after, so a route write shows up
        events = copy.deepcopy(_PANEL_TASK_EVENTS)
        manager = _PanelMultiRunManager({"r17": run}, {"r17": events})
        async with _panel_client(settings, manager, flag_on=True) as (c, store):
            before = store.changelog()
            r = await c.get("/api/board/runs/r17/task-list", headers=DASH_HEADER)
            after = store.changelog()
        assert r.status_code == 200 and r.json()["state"] == "ready"
        assert store.changelog() == before == after  # nothing audited
        assert manager.store.get_run("r17") == run_snapshot  # the row is unchanged
        assert events == _PANEL_TASK_EVENTS  # the event log rows were not touched
# ------------------------------------------------------------------ mission export (T036)
# GET/POST /api/board/missions/{mission_id}/export: the flag gate (with the flag off the
# path answers exactly as a path nothing mounted), the dashboard header, the mission
# check, the run and event-page bounds, and the read-only guarantee.

EXPORT_FLAG_ON = '{"mission_export": {"enabled": true}}'
# features_defaults.json ships mission_export off, so a features_json that carries no
# mission_export key answers the gate with the shipped default: off.
EXPORT_DEFAULTS_ONLY = '{"plan_no_truncate": {"enabled": true}}'
EXPORT_FLAG_OFF = '{"mission_export": {"enabled": false}}'


def _export_run_rows() -> dict[str, dict[str, Any]]:
    """Five mission runs, stored in an order that is neither their creation order nor
    their id order: run_old oldest and linked to no task of the plan, then run_c, then
    run_a, then run_b and run_e sharing a created_at stamp (the run_id tie-break), with
    run_e the only run of T2 that has no engine and no parent."""
    return {
        "run_e": {"run_id": "run_e", "created_at": "2026-01-03T11:00:00+00:00",
                  "task_id": "T2", "status": "completed", "role": "worker"},
        "run_c": {"run_id": "run_c", "created_at": "2026-01-01T09:00:00+00:00",
                  "task_id": "T1", "status": "completed", "role": "worker",
                  "started_at": "2026-01-01T09:05:00+00:00",
                  "finished_at": "2026-01-01T09:07:00+00:00"},
        "run_a": {"run_id": "run_a", "created_at": "2026-01-02T10:00:00+00:00",
                  "task_id": "T2", "status": "completed", "role": "reviewer",
                  "parent_run": "run_c",
                  "started_at": "2026-01-02T10:02:00+00:00",
                  "finished_at": "2026-01-02T10:04:00+00:00"},
        "run_b": {"run_id": "run_b", "created_at": "2026-01-03T11:00:00+00:00",
                  "task_id": "T1", "status": "running", "role": "worker",
                  "parent_run": "run_x"},
        "run_old": {"run_id": "run_old", "created_at": "2025-12-31T08:00:00+00:00",
                    "status": "failed", "role": "worker"},
    }


def _export_event_stream(count: int) -> list[dict[str, Any]]:
    """A run log of ``count`` text events numbered from 0: the paging tests read it."""
    return [{"kind": "text", "seq": index, "text": f"event {index}"} for index in range(count)]


class _ExportEventLog(_PanelPerRunEvents):
    """The per-run event log the export walks by cursor: ``read(run_id, after)`` answers
    the entries at or after the cursor, the rows the base class already holds."""

    def read(
        self, run_id: str, after: int = 0
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        self.reads.append(run_id)
        return list(self._entries_by_run.get(run_id, []))[after:], None


class _ExportManager:
    """The manager the export route reads: the run rows in its store and the event log
    per run.  ``_PanelRunsStore`` raises on any other attribute, so a write the route
    makes on a run row surfaces instead of answering a silent 200."""

    def __init__(
        self,
        runs: dict[str, dict[str, Any]],
        entries_by_run: dict[str, list[dict[str, Any]]],
    ) -> None:
        self.store = _PanelRunsStore(runs)
        self.events = _ExportEventLog(entries_by_run)


@asynccontextmanager
async def _export_client(settings, manager, *, features_json: str = EXPORT_FLAG_ON):
    """An app with one mission on the board (m1 / sk1), its live plan and the given stub
    run manager; the event log carries a run id that has no run row at all (run_ghost)."""
    from ahawr_runner.api import create_app

    store = InMemoryBoardStore()
    store._missions["m1"] = Mission(
        mission_id="m1", state_namespace="sk1", name="Export source",
        working_directory="/tmp/x", rules=["r1"], acceptance_criteria=["c1"],
        retrieval_corpora=["corpus"], updated_at="2026-01-01T00:00:00+00:00",
    )
    store.update_hermes_config(None, features_json=features_json)
    store.upsert_live_state(
        "sk1", None,
        plan={
            "summary": "two tasks",
            "tasks": [
                {"id": "T1", "objective": "first", "dependencies": []},
                {"id": "T2", "objective": "second", "dependencies": ["T1"]},
            ],
        },
        status="queued",
        worker_run_id="run_a",
        reviewer_run_id="run_b",
    )
    store.append_event("sk1", {"worker_run_id": "run_ghost", "note": "attempt with no row"})
    # the mission's run ids come from the live state and the event log: every run of
    # the fixture is named there, run_ghost is named but has no run row
    store.append_event("sk1", {"worker_run_id": "run_old", "note": "the first, failed try"})
    store.append_event("sk1", {"worker_run_id": "run_c", "note": "first task run"})
    store.append_event("sk1", {"reviewer_run_id": "run_e", "note": "a later review"})
    app = create_app(settings)
    app.state.board_store = store
    await _run_lifespan(app)
    app.state.manager = manager
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, store


class TestMissionExport:
    """GET/POST /api/board/missions/{mission_id}/export (T036): the 200/403/404 paths,
    the run and event-page bounds, the deterministic run order and the read-only
    guarantee; the single-run export routes of the dashboard stay untouched."""

    async def test_flag_off_answers_404_exactly_like_an_unmounted_path(
        self, settings: Any,
    ) -> None:
        """With ``mission_export`` off both paths answer like a path nothing mounted: the
        same status, the same body, no mission check and no run read in between."""
        manager = _ExportManager(_export_run_rows(), {})
        async with _export_client(settings, manager, features_json=EXPORT_FLAG_OFF) as (c, _store):
            off_get = await c.get("/api/board/missions/m1/export", headers=DASH_HEADER)
            off_post = await c.post(
                "/api/board/missions/m1/export", headers=DASH_HEADER, json={}
            )
            never_mounted = await c.get("/api/board/missions/m1/export-not-a-route")
        assert off_get.status_code == 404 and off_post.status_code == 404
        assert off_get.json() == off_post.json() == never_mounted.json()
        assert off_get.json() == {"detail": "Not Found"}
        assert manager.events.reads == []  # the flag-off answer reads no run at all

    async def test_shipped_default_is_off(self, settings: Any) -> None:
        """A features_json with no mission_export key falls back to the shipped default,
        which is off: the routes are not reachable without turning the flag on."""
        manager = _ExportManager(_export_run_rows(), {})
        async with _export_client(
            settings, manager, features_json=EXPORT_DEFAULTS_ONLY
        ) as (c, _store):
            r = await c.get("/api/board/missions/m1/export", headers=DASH_HEADER)
        assert r.status_code == 404

    async def test_flag_on_get_answers_one_document_of_mission_plan_and_runs(
        self, settings: Any,
    ) -> None:
        """The 200 document: the board row, the plan graph with the board's
        ``dependencies`` read as ``depends_on``, every run of the mission, the
        completeness summary."""
        runs = _export_run_rows()
        events = {"run_c": _export_event_stream(3), "run_a": _export_event_stream(2)}
        manager = _ExportManager(runs, events)
        async with _export_client(settings, manager) as (c, _store):
            r = await c.get("/api/board/missions/m1/export", headers=DASH_HEADER)
        assert r.status_code == 200
        body = r.json()
        assert body["schema_version"] == 1
        assert body["mission_root"]["mission_id"] == "m1"
        assert body["mission_root"]["state_namespace"] == "sk1"
        assert body["plan"]["summary"] == "two tasks"
        graph = body["plan"]["task_graph"]
        assert [task["task_id"] for task in graph] == ["T1", "T2"]
        assert graph[0]["depends_on"] == [] and graph[1]["depends_on"] == ["T1"]
        assert graph[0]["run_ids"] == ["run_c", "run_b"]
        assert graph[1]["run_ids"] == ["run_a", "run_e"]
        assert [run["run_id"] for run in body["runs"]] == ["run_c", "run_a", "run_b", "run_e"]
        # run_old names no task of the plan: it is kept, in unresolved_runs, not dropped
        assert [run["run_id"] for run in body["unresolved_runs"]] == ["run_old"]
        completeness = body["completeness"]
        assert completeness["mission_id"] == "m1" and completeness["run_count"] == 5
        assert completeness["resolved_run_count"] == 4
        assert completeness["unresolved_run_count"] == 1
        assert completeness["task_count"] == 2 and completeness["tasks_without_runs"] == []
        assert completeness["orphan_parent_refs"] == ["run_x"]  # run_b's parent is not a run
        assert completeness["generated_at"]  # the document is stamped when it is built
        manifest = body["events_manifest"]
        assert manifest["complete"] is True and manifest["run_count"] == 5
        assert manifest["total_event_count"] == 5
        counts = {entry["run_id"]: entry["event_count"] for entry in manifest["runs"]}
        assert counts == {
            "run_c": 3, "run_a": 2, "run_b": 0, "run_e": 0, "run_old": 0,
        }

    async def test_missing_dashboard_header_is_403_on_both_methods(
        self, settings: Any,
    ) -> None:
        """The same guard the other dashboard-sent board routes use: no header, no data,
        before any run or plan is read (the flag is on, so the gate does not hide it)."""
        manager = _ExportManager(_export_run_rows(), {})
        async with _export_client(settings, manager) as (c, _store):
            get = await c.get("/api/board/missions/m1/export")
            post = await c.post("/api/board/missions/m1/export", json={})
        assert get.status_code == 403 and post.status_code == 403
        assert get.json()["code"] == "guard" and post.json()["code"] == "guard"
        assert manager.events.reads == []

    async def test_an_unknown_mission_is_404_with_the_board_envelope(
        self, settings: Any,
    ) -> None:
        """A mission with no board row answers the board's own not-found envelope on
        both methods, before any run is read."""
        manager = _ExportManager(_export_run_rows(), {})
        async with _export_client(settings, manager) as (c, _store):
            missing_get = await c.get("/api/board/missions/m9/export", headers=DASH_HEADER)
            missing_post = await c.post(
                "/api/board/missions/m9/export", headers=DASH_HEADER, json={}
            )
        assert missing_get.status_code == 404 and missing_post.status_code == 404
        assert missing_get.json() == missing_post.json()
        assert missing_get.json()["code"] == "not_found"
        assert manager.events.reads == []

    async def test_the_run_order_is_deterministic_across_calls(self, settings: Any) -> None:
        """Two calls of the same mission answer the same runs in the same order: the
        order is created_at then run_id, ascending, whatever order the store gave them."""
        manager = _ExportManager(_export_run_rows(), {})
        async with _export_client(settings, manager) as (c, _store):
            first = (await c.get("/api/board/missions/m1/export", headers=DASH_HEADER)).json()
            second = (await c.get("/api/board/missions/m1/export", headers=DASH_HEADER)).json()
        assert [run["run_id"] for run in first["runs"]] == [
            "run_c", "run_a", "run_b", "run_e"
        ]
        assert [run["run_id"] for run in second["runs"]] == [
            run["run_id"] for run in first["runs"]
        ]
        stamps = [run["created_at"] for run in first["runs"]]
        assert stamps == sorted(stamps)

    async def test_max_runs_keeps_the_newest_runs(self, settings: Any) -> None:
        """The bound of the run list: ``max_runs=2`` carries the two newest runs and
        drops the older ones, in the query and in the body alike."""
        manager = _ExportManager(_export_run_rows(), {})
        async with _export_client(settings, manager) as (c, _store):
            query = (
                await c.get(
                    "/api/board/missions/m1/export",
                    headers=DASH_HEADER,
                    params={"max_runs": 2},
                )
            ).json()
            body = (
                await c.post(
                    "/api/board/missions/m1/export",
                    headers=DASH_HEADER,
                    json={"max_runs": 2},
                )
            ).json()
        assert [run["run_id"] for run in query["runs"]] == ["run_b", "run_e"]
        assert query["completeness"]["run_count"] == 2
        assert [run["run_id"] for run in body["runs"]] == ["run_b", "run_e"]

    async def test_a_run_id_with_no_run_row_is_skipped(self, settings: Any) -> None:
        """run_ghost is in the live state and the event log of the mission but has no run
        row: it is left out of the document rather than answered with a null record."""
        manager = _ExportManager(_export_run_rows(), {})
        async with _export_client(settings, manager) as (c, _store):
            r = await c.get("/api/board/missions/m1/export", headers=DASH_HEADER)
        body = r.json()
        assert "run_ghost" not in {run["run_id"] for run in body["runs"]}
        assert body["completeness"]["run_count"] == 5

    async def test_zero_event_pages_reads_no_stream(self, settings: Any) -> None:
        """``max_event_pages=0`` leaves every stream unread: no manifest, no reads, the
        plain document, and the completeness summary claims nothing about events."""
        manager = _ExportManager(_export_run_rows(), {"run_c": _export_event_stream(3)})
        async with _export_client(settings, manager) as (c, _store):
            r = await c.post(
                "/api/board/missions/m1/export",
                headers=DASH_HEADER,
                json={"max_event_pages": 0},
            )
        body = r.json()
        assert r.status_code == 200
        assert "events_manifest" not in body
        assert body["completeness"]["events_complete"] is None
        assert body["completeness"]["partial_event_runs"] == []
        assert manager.events.reads == []

    async def test_the_page_bound_is_reported_as_partial_not_silently(self, settings: Any) -> None:
        """A stream longer than the page bound stops at the bound, labelled truncated with
        its reason, never complete; the in-process walk needs no delay, so it is quick."""
        manager = _ExportManager(
            _export_run_rows(), {"run_c": _export_event_stream(250)}
        )
        async with _export_client(settings, manager) as (c, _store):
            started = time.monotonic()
            r = await c.post(
                "/api/board/missions/m1/export",
                headers=DASH_HEADER,
                json={"max_event_pages": 2},
            )
            elapsed_seconds = time.monotonic() - started
        body = r.json()
        entry = next(
            item for item in body["events_manifest"]["runs"] if item["run_id"] == "run_c"
        )
        assert entry["pages_read"] == 2 and entry["event_count"] == 200
        assert entry["truncated"] is True and entry["complete"] is False
        assert "bound of 2 pages" in entry["reason"]
        assert body["events_manifest"]["complete"] is False
        assert body["completeness"]["partial_event_runs"] == ["run_c"]
        assert elapsed_seconds < 1.0  # the bound of pages, not a per-page wait, ends the walk

    async def test_out_of_range_limits_are_refused(self, settings: Any) -> None:
        """The bounds of the query (422 from the route's own ``ge``/``le``) and of the
        body (400 with the reason naming the key) refuse a limit outside 1..1000 or
        0..MAX_EVENT_PAGES, and a non-number or a boolean alike."""
        manager = _ExportManager(_export_run_rows(), {})
        over_pages = mission_export.MAX_EVENT_PAGES + 1
        async with _export_client(settings, manager) as (c, _store):
            query_runs_low = await c.get(
                "/api/board/missions/m1/export",
                headers=DASH_HEADER,
                params={"max_runs": 0},
            )
            query_pages_high = await c.get(
                "/api/board/missions/m1/export",
                headers=DASH_HEADER,
                params={"max_event_pages": over_pages},
            )
        assert query_runs_low.status_code == 422
        assert query_pages_high.status_code == 422
        for bad_body in (
            {"max_runs": 0},
            {"max_runs": "two"},
            {"max_runs": True},
            {"max_runs": board_api.EXPORT_RUNS_MAX + 1},
            {"max_event_pages": -1},
            {"max_event_pages": over_pages},
        ):
            async with _export_client(settings, manager) as (c, _store):
                r = await c.post(
                    "/api/board/missions/m1/export", headers=DASH_HEADER, json=bad_body
                )
            assert r.status_code == 400, bad_body
            assert r.json()["code"] == "bad_request"

    async def test_the_export_reads_no_sql_and_writes_nothing(self, settings: Any) -> None:
        """No raw query: the run ids and rows come from the store and manager methods. And
        the route is read-only: no changelog row, no board row and no event row changes."""
        helper_source = "".join(
            inspect.getsource(helper)
            for helper in (
                board_api._export_limit,
                board_api._export_plan,
                board_api._export_run_records,
                board_api._export_event_fetcher,
                board_api._mission_export_document,
            )
        )
        assert "SELECT" not in helper_source.upper()
        assert "sql" not in helper_source.lower()
        runs = _export_run_rows()
        events = {"run_c": _export_event_stream(2)}
        manager = _ExportManager(runs, events)
        async with _export_client(settings, manager) as (c, store):
            before = store.changelog()
            r = await c.get("/api/board/missions/m1/export", headers=DASH_HEADER)
            after = store.changelog()
            log_rows = store.events("sk1")
        assert r.status_code == 200
        assert store.changelog() == before == after
        assert manager.store.get_run("run_c") == runs["run_c"]  # the row was not touched
        assert events["run_c"] == _export_event_stream(2)
        assert any(row.get("worker_run_id") == "run_ghost" for row in log_rows)

    def test_the_single_run_export_routes_stay_mounted(self) -> None:
        """Backward compatibility: the new mission routes sit beside, not over, the
        dashboard's own single-run and single-session export routes, and the mount is
        unconditional: the flag gates the answer, not the path.  The board router is
        included lazily in this FastAPI version, so the mounted set is read from the
        app's OpenAPI paths rather than app.routes."""
        from ahawr_runner.dashboard import DashboardSettings, create_dashboard_app

        exported_paths = create_dashboard_app(DashboardSettings()).openapi()["paths"]
        export_paths = sorted(path for path in exported_paths if path.endswith("/export"))
        assert export_paths == [
            "/api/board/missions/{mission_id}/export",
            "/api/runs/{run_id}/export",
            "/api/sessions/{session_id}/export",
        ]
        assert set(exported_paths["/api/runs/{run_id}/export"]) == {"get"}
        assert set(exported_paths["/api/sessions/{session_id}/export"]) == {"get"}
        assert set(exported_paths["/api/board/missions/{mission_id}/export"]) == {
            "get",
            "post",
        }


def test_run_missions_names_the_mission_of_every_run_in_the_live_states_and_the_event_log() -> None:
    from types import SimpleNamespace

    from ahawr_runner import board_api

    mission = SimpleNamespace(state_namespace="ns1", mission_id="m-one", name="One")
    state = SimpleNamespace(
        state_key="ns1",
        model_dump=lambda: {
            "state_key": "ns1",
            "worker_run_id": "run_live",
            "architect_run_id": "run_arch",
            "reviewer_run_id": "not-a-run",
        },
    )
    store = SimpleNamespace(
        list_missions=lambda: [mission],
        list_live_states=lambda: [state],
        events=lambda key: [{"worker_run_id": "run_old", "reviewer_run_id": "run_rev"}],
    )
    store.run_id_rows = lambda: BoardStore.run_id_rows(store)
    board_api._RUN_MISSIONS_CACHE.clear()
    answer = board_api._run_missions(store)
    assert set(answer) == {"run_live", "run_arch", "run_old", "run_rev"}
    assert answer["run_old"] == {"mission_id": "m-one", "name": "One"}


def test_mission_export_lineage_comes_from_the_event_log_and_keeps_stored_values() -> None:
    from types import SimpleNamespace

    from ahawr_runner import board_api

    store = SimpleNamespace(
        events=lambda key: [
            {"task_id": "T001", "task_attempt": 1.0, "worker_run_id": "run_w",
             "reviewer_run_id": "run_r"},
        ]
    )
    refs = board_api._export_lineage(store, "ns")  # type: ignore[arg-type]
    assert refs["run_w"] == {"task_id": "T001", "attempt": 1}
    assert refs["run_r"]["parent_run"] == "run_w"
    manager = SimpleNamespace()
    runs = [
        {"run_id": "run_w", "provider": "opencodestrata"},
        {"run_id": "run_r", "provider": "anthropic", "task_id": "KEEP", "engine": "claude"},
    ]
    done = board_api._with_lineage(runs, "m1", refs, manager)
    assert done[0]["task_id"] == "T1" and done[0]["mission_id"] == "m1"
    assert done[0]["engine"] == "opencode"
    assert done[1]["task_id"] == "KEEP" and done[1]["parent_run"] == "run_w"


@asynccontextmanager
async def _split_client(settings):
    """A client on a store holding one split-part mission (``m-split``) in the queue.
    Its Live State row is seeded by the test directly, the way the workflow writes the
    data tables: no update time and no run id unless the test sets them."""
    from ahawr_runner.api import create_app

    store = InMemoryBoardStore()
    store._missions["m-split"] = Mission(
        mission_id="m-split", state_namespace="sk-split", name="Split part",
        objective="part 1 of a split plan", updated_at="2026-01-01T00:00:00+00:00",
    )
    store._queue["m-split"] = QueueEntry(position=0, mission_id="m-split", enabled=True)
    store._queue_order.append("m-split")
    app = create_app(settings)
    app.state.board_store = store
    await _run_lifespan(app)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c, store


async def _groups(c) -> dict[str, list[str]]:
    r = await c.get("/api/board/missions")
    assert r.status_code == 200
    return r.json()["groups"]


class TestMissionGroupsCharacterization:
    """T008: the group derivation of ``GET /api/board/missions`` (``board.mission_groups``)
    pinned before the change: a split part seeded by the plan gate stays Queued, a first
    task running without a saved run id still reads Queued, and only a saved run id
    moves the mission to Running."""

    async def test_split_mission_never_ran_stays_queued(self, settings) -> None:
        live = LiveState(
            state_key="sk-split", status="active",
            plan={"tasks": [
                {"id": "T001", "objective": "one", "status": "waiting"},
                {"id": "T002", "objective": "two", "status": "waiting"},
            ]},
        )
        async with _split_client(settings) as (c, store):
            store._live[live.state_key] = live
            groups = await _groups(c)
        assert groups["queued"] == ["m-split"]
        assert groups["running"] == [] and groups["not_completed"] == []

    async def test_first_task_running_without_run_id_still_reads_queued(self, settings) -> None:
        live = LiveState(
            state_key="sk-split", status="active", task_index=0, task_attempt=1,
            plan={"tasks": [
                {"id": "T001", "objective": "one", "status": "running"},
                {"id": "T002", "objective": "two", "status": "waiting"},
            ]},
        )  # the plan says the first task runs, but no run id and no update time was saved
        async with _split_client(settings) as (c, store):
            store._live[live.state_key] = live
            groups = await _groups(c)
        assert groups["queued"] == ["m-split"]  # today the board ignores the plan and says queued
        assert groups["running"] == []

    async def test_second_task_start_with_saved_run_id_moves_it_to_running(self, settings) -> None:
        live = LiveState(
            state_key="sk-split", status="active", task_index=0, task_attempt=1,
            plan={"tasks": [
                {"id": "T001", "objective": "one", "status": "running"},
                {"id": "T002", "objective": "two", "status": "waiting"},
            ]},
        )
        async with _split_client(settings) as (c, store):
            store._live[live.state_key] = live
            assert (await _groups(c))["queued"] == ["m-split"]
            # the second task starts: its run id is saved and the update time is stamped
            r = await c.post("/api/board/live-states/sk-split", json={
                "status": "active", "task_index": 1, "task_attempt": 1,
                "worker_run_id": "run-split-2",
                "plan": {"tasks": [
                    {"id": "T001", "objective": "one", "status": "accepted"},
                    {"id": "T002", "objective": "two", "status": "running"},
                ]},
            })
            assert r.status_code == 200
            assert r.json()["live_state"]["updated_at"]  # the write stamps the update time
            groups = await _groups(c)
        assert groups["running"] == ["m-split"]
        assert groups["queued"] == []

    async def test_the_start_marker_alone_moves_the_mission_to_running(
        self, settings: Settings
    ) -> None:
        """T011: the Running group is decided by the store, not the API layer:
        ``BoardStore.mission_groups`` reads the durable start marker of
        ``ensure_mission_started`` -- a mission whose first run started and
        saved no Architect/Worker/Reviewer run id yet is Running, not Queued."""
        async with _split_client(settings) as (c, store):
            store.ensure_mission_started("m-split")  # the marker: active + write time, no run id
            groups = await _groups(c)
        assert groups["running"] == ["m-split"]
        assert groups["queued"] == []


def test_brief_mission_list_leaves_out_the_long_texts(monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemoryBoardStore()
    mission = Mission(
        mission_id="m1", state_namespace="ns1", name="One", objective="long text",
        rules=["r"], acceptance_criteria=["a"],
    )
    store.list_missions = lambda: [mission]  # type: ignore[method-assign]
    monkeypatch.setattr(board_api, "_store_guard", lambda _request: store)
    request = cast(Any, None)
    full = board_api.list_missions(request)["missions"][0]
    brief = board_api.list_missions(request, brief=True)["missions"][0]
    assert full["objective"] == "long text"
    assert brief["name"] == "One"
    assert not {"objective", "rules", "acceptance_criteria"} & set(brief)


def test_run_missions_reads_the_run_ids_once_not_mission_by_mission() -> None:
    store = InMemoryBoardStore()
    store.list_missions = lambda: [  # type: ignore[method-assign]
        Mission(mission_id="m1", state_namespace="ns1", name="One"),
    ]
    store.run_id_rows = lambda: [  # type: ignore[method-assign]
        {"state_key": "ns1", "worker_run_id": "run_a", "reviewer_run_id": None},
        {"state_key": "unknown", "worker_run_id": "run_b"},
    ]
    store.events = lambda key: pytest.fail("the event log is read per mission")  # type: ignore[assignment]

    assert board_api._run_missions(store) == {"run_a": {"mission_id": "m1", "name": "One"}}
