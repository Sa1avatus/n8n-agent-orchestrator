"""HTTP tests for POST /v1/runs/batch.

1. With ``run_stats_batch`` off the route is not mounted at all, and the run routes that
   existed before the batch keep answering exactly as before.
2. With the flag on the route uses the same bearer check as the other run routes, and that check
   runs before the body is read: a refused call makes no store query.
3. A body that is not a list of run ids, an empty list, a malformed entry, or more than
   BATCH_ROUTE_IDS_MAX ids is refused with 422, never truncated; the cap counts the entries the
   client posted, before the ids are deduplicated.
4. The answer holds only the asked ids (and the compactions of the sessions those ids
   belong to); a run the caller did not ask for is not in it, and an interrupted run —
   the one ``GET /v1/runs/{run_id}`` hides — appears only as a missing id.
5. Duplicate ids reach the store once and are reported once; the compactions of every
   session the asked ids spread over come from one query, never from a list call per
   session, so the query count of a batch call stays at two. When no asked id is found,
   there is no session to expand and the batch stops after the ids query.
6. An id older than the newest 500 rows the stats path walks when the flag is off is
   still answered, together with the compaction of its session.
7. A store failure in the middle of a batch is not answered with the rows the first
   query already found: the call errors instead of returning a half-batch.
8. A client with more ids than ``BATCH_ROUTE_IDS_MAX`` posts chunks of
   ``BATCH_CHUNK_IDS_MAX`` against the mounted route and merges the answers, without
   falling back to per-id reads.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from ahawr_runner.api import BATCH_ROUTE_IDS_MAX, create_app
from ahawr_runner.config import Settings
from ahawr_runner.remote_manager import BATCH_CHUNK_IDS_MAX, RemoteRunManager
from ahawr_runner.runs import RunManager
from tests.test_runs import CountingConnection

TOKEN = "test-batch-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def batch_off(settings: Settings) -> Iterator[TestClient]:
    """The app as it is today: the flag off, so no batch route exists."""
    with TestClient(create_app(replace(settings, api_key=TOKEN))) as c:
        yield c


@pytest.fixture
def batch_on(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(replace(settings, api_key=TOKEN, run_stats_batch=True))) as c:
        yield c


class MidFailureConnection:
    """A store connection that fails on its second query, in the middle of a batch lookup.

    shortcut: only ``execute`` is proxied, the one call the batch lookup makes, and the failure
    lands on the compaction SELECT, the second of the two queries of ``load_runs_by_ids``.
    """

    def __init__(self, connection: Any) -> None:
        self.connection = connection
        self.executes = 0

    def execute(self, sql: str, params: tuple[Any, ...]) -> Any:
        self.executes += 1
        if self.executes == 2:
            raise sqlite3.OperationalError("database is locked")
        return self.connection.execute(sql, params)


def _seed(manager: RunManager, run_id: str, session_id: str, kind: str) -> None:
    manager.store.create_run(
        run_id=run_id,
        kind=kind,
        session_id=session_id,
        claude_session_id=f"claude-{session_id}",
        role="worker",
        model="m",
        provider="local",
        cwd="/w",
        input="x",
    )


def test_the_batch_route_is_absent_while_the_flag_is_off(batch_off: TestClient) -> None:
    _seed(batch_off.app.state.manager, "run_a", "s1", "run")
    refused = batch_off.post("/v1/runs/batch", json={"run_ids": ["run_a"]}, headers=AUTH)
    # Only GET /v1/runs/{run_id} matches this path, so the batch POST is refused as an
    # unknown method: nothing new is mounted while the flag is off.
    assert refused.status_code == 405
    assert refused.json()["detail"] == "Method Not Allowed"
    # The run routes that existed before the batch still answer exactly as before.
    assert batch_off.get("/v1/runs/run_a", headers=AUTH).status_code == 200
    stats = batch_off.post("/v1/stats/runs", json={"run_ids": ["run_a"]}, headers=AUTH)
    assert stats.status_code == 200


def test_the_flag_on_mounts_the_route_under_the_existing_bearer_check(
    batch_on: TestClient,
) -> None:
    _seed(batch_on.app.state.manager, "run_a", "s1", "run")
    refused = batch_on.post("/v1/runs/batch", json={"run_ids": ["run_a"]})
    assert refused.status_code == 401
    assert refused.json()["code"] == "unauthorized"
    # The bearer check is the run routes' one, and it runs before the body is read: even a
    # malformed body is refused by auth first.
    wrong_token = batch_on.post(
        "/v1/runs/batch",
        json={"run_ids": "run_a"},
        headers={"Authorization": "Bearer not-the-right-token"},
    )
    assert wrong_token.status_code == 401
    answer = batch_on.post("/v1/runs/batch", json={"run_ids": ["run_a"]}, headers=AUTH).json()
    assert {run["run_id"] for run in answer["found"]} == {"run_a"}


def test_the_batch_route_refuses_a_bad_or_missing_bearer_before_any_store_query(
    batch_on: TestClient,
) -> None:
    """Auth is checked before the body is read: a refused call touches the store zero times."""
    manager = batch_on.app.state.manager
    _seed(manager, "run_a", "s1", "run")
    bodies: list[dict[str, Any]] = [
        {"run_ids": ["run_a"]},
        {"run_ids": ["run_gone"]},
        {"run_ids": 5},  # not a list of ids at all: the bearer check still answers first
    ]
    with _counting_store(manager) as counter:
        for body in bodies:
            for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": ""}):
                refused = batch_on.post(
                    "/v1/runs/batch", json=body, headers=headers
                )
                assert refused.status_code == 401, body
                assert refused.json()["code"] == "unauthorized"
        assert counter.query_count == 0  # no refused call ran a store query
    # the accepted path is the one with the right bearer: two queries, ids then compactions
    with _counting_store(manager) as counter:
        answer = _post_ids(batch_on, ["run_a"])
    assert answer["missing_ids"] == [] and counter.query_count == 2


def test_the_route_cap_counts_the_entries_posted_before_the_ids_are_deduped(
    batch_on: TestClient,
) -> None:
    """201 entries are refused whatever their content, while 200 repeats of one id are accepted
    and answered once: the cap applies to the posted list, not to the ids after dedup."""
    over_cap_with_repeats = ["run_a"] * (BATCH_ROUTE_IDS_MAX + 1)
    refused = batch_on.post(
        "/v1/runs/batch", json={"run_ids": over_cap_with_repeats}, headers=AUTH
    )
    assert refused.status_code == 422
    assert str(BATCH_ROUTE_IDS_MAX) in refused.text

    answer = _post_ids(batch_on, ["run_a"] * BATCH_ROUTE_IDS_MAX)
    assert answer["found"] == []  # nothing seeded: the one id is simply missing
    assert answer["missing_ids"] == ["run_a"]  # 200 entries of one id, reported once
    assert answer["compactions"] == []


def test_a_bad_or_over_cap_body_is_refused_not_truncated(batch_on: TestClient) -> None:
    over_cap = [f"run_{index}" for index in range(BATCH_ROUTE_IDS_MAX + 1)]
    bad_bodies: list[dict[str, Any]] = [
        {"run_ids": "run_a"},  # a bare string is not a list of ids
        {"run_ids": []},  # nothing asked
        {"run_ids": ["run_a", 5]},  # an entry that is not a run id
        {"run_ids": ["   "]},  # a blank id
        {"run_ids": over_cap},  # above the cap, not silently truncated
    ]
    for body in bad_bodies:
        refused = batch_on.post("/v1/runs/batch", json=body, headers=AUTH)
        assert refused.status_code == 422, body
    assert str(BATCH_ROUTE_IDS_MAX) in refused.text

    # Exactly the cap is accepted, and every one of the ids comes back in the answer.
    ids = [f"run_{index}" for index in range(BATCH_ROUTE_IDS_MAX)]
    _seed(batch_on.app.state.manager, ids[0], "s1", "run")
    answer = batch_on.post("/v1/runs/batch", json={"run_ids": ids}, headers=AUTH).json()
    assert len(answer["found"]) == 1
    assert len(answer["missing_ids"]) == BATCH_ROUTE_IDS_MAX - 1


def test_the_answer_stays_inside_the_ids_the_caller_asked_for(batch_on: TestClient) -> None:
    manager = batch_on.app.state.manager
    for run_id, session_id, kind in (
        ("run_a", "s1", "run"),
        ("run_b", "s2", "run"),
        ("compact_a", "s1", "compact"),
        ("compact_b", "s2", "compact"),
        ("run_other", "s3", "run"),
        ("run_dead", "s1", "run"),
    ):
        _seed(manager, run_id, session_id, kind)
    manager.store.update_run("run_dead", status="interrupted", error_message="watchdog stopped it")

    answer = batch_on.post(
        "/v1/runs/batch",
        json={"run_ids": ["run_a", "run_gone", "run_dead"]},
        headers=AUTH,
    ).json()
    assert {run["run_id"] for run in answer["found"]} == {"run_a"}
    assert answer["missing_ids"] == ["run_gone", "run_dead"]
    # the compactions of the sessions the asked ids belong to, and nothing else
    assert {run["run_id"] for run in answer["compactions"]} == {"compact_a"}
    disclosed = {run["run_id"] for run in answer["found"] + answer["compactions"]}
    assert "run_other" not in disclosed  # a run of a session the caller never asked for
    assert "run_b" not in disclosed  # an id of another session, not in the request
    assert "run_dead" not in disclosed  # the run GET /v1/runs/{run_id} hides is never disclosed


@contextmanager
def _counting_store(manager: RunManager) -> Iterator[CountingConnection]:
    """The store connection proxied for one call, so the test reads the queries the call made.

    shortcut: the proxy implements only ``execute``, so the real connection is restored before
    the client's lifespan closes the store."""
    connection = manager.store._db
    counter: Any = CountingConnection(connection)  # Any: the proxy stands in for the connection
    manager.store._db = counter
    try:
        yield counter
    finally:
        manager.store._db = connection


def _post_ids(client: TestClient, run_ids: list[str]) -> dict[str, Any]:
    """One batch POST with the bearer token: the body every test below sends."""
    answer: dict[str, Any] = client.post(
        "/v1/runs/batch", json={"run_ids": run_ids}, headers=AUTH
    ).json()
    return answer


def test_duplicate_ids_are_asked_once_and_reported_once(batch_on: TestClient) -> None:
    """The store sees each id once, whatever the caller repeated."""
    manager = batch_on.app.state.manager
    for run_id, session_id, kind in (
        ("run_a", "s1", "run"),
        ("run_b", "s1", "run"),
        ("compact_a", "s1", "compact"),
    ):
        _seed(manager, run_id, session_id, kind)
    with _counting_store(manager) as counter:
        answer = _post_ids(batch_on, ["run_b", "run_a", "run_a", "run_gone", "run_gone", "run_b"])
    assert {run["run_id"] for run in answer["found"]} == {"run_a", "run_b"}
    assert answer["missing_ids"] == ["run_gone"]  # asked three times, reported once
    assert len(answer["compactions"]) == 1  # the session answered once, not per duplicate
    assert counter.query_count == 2
    assert counter.query_sql[0].count("?") == 3  # three unique ids, not six
    assert counter.query_sql[1].count("?") == 1  # one session, not six


def test_compactions_of_several_sessions_are_found_by_one_query(batch_on: TestClient) -> None:
    """No per-session list call: the query count of a batch stays two however many sessions
    the asked ids spread over."""
    manager = batch_on.app.state.manager
    for index in range(6):
        _seed(manager, f"run_{index}", f"s{index}", "run")
        _seed(manager, f"compact_{index}", f"s{index}", "compact")

    with _counting_store(manager) as counter:
        answer = _post_ids(
            batch_on, [f"run_{index}" for index in range(6)] + ["run_0", "run_5"]
        )
    assert {run["run_id"] for run in answer["compactions"]} == {
        f"compact_{index}" for index in range(6)
    }
    assert counter.query_count == 2  # ids, then compactions: two queries for the whole batch
    assert counter.query_sql[1].count("?") == 6  # the six sessions in one IN clause
    # the compaction discovery never walks the run list (``list_runs(500, session)`` per session)
    assert not any("LIMIT" in sql for sql in counter.query_sql)


def test_a_batch_of_only_missing_ids_expands_no_compactions_and_stops_at_one_query(
    batch_on: TestClient,
) -> None:
    """Nothing found means no session to expand: the batch is one query, not two."""
    manager = batch_on.app.state.manager
    _seed(manager, "run_a", "s1", "run")
    _seed(manager, "compact_a", "s1", "compact")

    with _counting_store(manager) as counter:
        answer = _post_ids(batch_on, ["run_gone", "run_gone", "run_gone2"])
    assert answer["found"] == []
    assert answer["missing_ids"] == ["run_gone", "run_gone2"]
    assert answer["compactions"] == []
    assert counter.query_count == 1  # no sessions to look compactions in

    # one found id opens the session, so the compaction query runs and the answer expands
    with _counting_store(manager) as counter:
        answer = _post_ids(batch_on, ["run_a", "run_gone"])
    assert answer["missing_ids"] == ["run_gone"]
    assert {run["run_id"] for run in answer["compactions"]} == {"compact_a"}
    assert counter.query_count == 2


def test_ids_older_than_the_newest_500_rows_are_still_answered(batch_on: TestClient) -> None:
    """The batch does not depend on the 500-row window the stats path walks with the flag off."""
    manager = batch_on.app.state.manager
    _seed(manager, "run_old", "s1", "run")
    _seed(manager, "compact_old", "s1", "compact")
    for index in range(500):
        _seed(manager, f"run_recent_{index}", "s1", "run")

    window = [run["run_id"] for run in manager.store.list_runs(500, "s1")]
    assert len(window) == 500
    assert "run_old" not in window and "compact_old" not in window  # outside the window

    answer = batch_on.post(
        "/v1/runs/batch",
        json={"run_ids": ["run_old", "run_recent_499"]},
        headers=AUTH,
    ).json()
    assert {run["run_id"] for run in answer["found"]} == {"run_old", "run_recent_499"}
    assert {run["run_id"] for run in answer["compactions"]} == {"compact_old"}


def test_a_store_failure_mid_batch_answers_an_error_not_a_half_batch(
    settings: Settings,
) -> None:
    """The ids the first query did find are not handed back as a success when the second fails."""
    app = create_app(replace(settings, api_key=TOKEN, run_stats_batch=True))
    with TestClient(app, raise_server_exceptions=False) as client:
        manager = app.state.manager
        _seed(manager, "run_a", "s1", "run")
        _seed(manager, "compact_a", "s1", "compact")
        failing = MidFailureConnection(manager.store._db)
        connection = manager.store._db
        manager.store._db = failing
        try:
            # the answer is an error, not a JSON batch body, so the response is read raw
            refused = client.post(
                "/v1/runs/batch", json={"run_ids": ["run_a", "run_gone"]}, headers=AUTH
            )
        finally:
            manager.store._db = connection

    assert refused.status_code == 500
    assert "run_a" not in refused.text  # no half-batch of the rows the first query did find
    assert failing.executes == 2  # the failure reached the batch instead of being swallowed


def test_a_client_above_the_route_cap_posts_chunks_against_the_mounted_route(
    settings: Settings,
) -> None:
    """Each POST stays inside ``BATCH_ROUTE_IDS_MAX`` and the answers of the chunks are merged."""
    app = create_app(replace(settings, api_key=TOKEN, run_stats_batch=True))
    with TestClient(app) as runner:
        manager = app.state.manager
        _seed(manager, "run_0", "s1", "run")
        _seed(manager, "run_1", "s2", "run")
        _seed(manager, "compact_1", "s1", "compact")
        chunks: list[int] = []
        paths: list[str] = []

        def transport_handler(request: httpx.Request) -> httpx.Response:
            paths.append(f"{request.method} {request.url.path}")
            if request.url.path == "/v1/runs/batch":
                ids = json.loads(request.content)["run_ids"]
                assert len(ids) <= BATCH_ROUTE_IDS_MAX, f"{len(ids)} ids in one POST"
                chunks.append(len(ids))
                answer = runner.post("/v1/runs/batch", json={"run_ids": ids}, headers=AUTH)
                return httpx.Response(answer.status_code, content=answer.content)
            return httpx.Response(404, json={"detail": "per-id reads are not reached"})

        remote = RemoteRunManager(
            "http://runner", TOKEN, transport=httpx.MockTransport(transport_handler)
        )
        # 201 unique ids: one POST of the route cap, then the rest (201 at once is refused above)
        answer = remote.fetch_runs_batch(
            [f"run_{index}" for index in range(201)] + ["run_0", "run_1", "run_200"]
        )

    assert chunks == [BATCH_CHUNK_IDS_MAX, 1]
    assert {run["run_id"] for run in answer["found"]} == {"run_0", "run_1"}
    assert len(answer["missing_ids"]) == 199
    assert {run["run_id"] for run in answer["compactions"]} == {"compact_1"}
    # the chunks replaced the per-id reads, they did not add to them
    assert all(path == "POST /v1/runs/batch" for path in paths)
