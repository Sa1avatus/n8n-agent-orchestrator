"""Export scope and backward compatibility (T034b): the mission export refuses an entry
run whose graph reaches a run of another mission (403), answers 404 for a run id the
runner has no row for, no mission lineage for, or whose mission is not on the board, and
answers 200 for the same in-scope entry run.  The dashboard's own export routes keep
their old URL, payload and attachment name: the single run answers ``{run, events}``,
the single session answers ``{session_id, runs}``.

Run: python -m pytest tests/test_export_auth.py -q --no-cov
"""

from typing import Any

import httpx
from fastapi.testclient import TestClient

from ahawr_runner.dashboard import DashboardSettings, create_dashboard_app
from tests.test_board_api import (
    DASH_HEADER,
    _export_client,
    _export_event_stream,
    _export_run_rows,
    _ExportManager,
)
from tests.test_mission_export import (
    ARCHITECT_RUN_ID,
    FOREIGN_MISSION_ID,
    FOREIGN_RUN_ID,
    MISSION_ID,
    UNRELATED_RUN_ID,
    _fixture_export_client,
)

#: the run ids of the fixture graph that carry no run row: the 404 paths ask for them
NO_ROW_RUN_ID = "run_no_row_at_all"

#: the runs the dashboard's legacy export routes read through the stub runner
LEGACY_RUNS: list[dict[str, Any]] = [
    {
        "run_id": "run_oldest",
        "role": "worker",
        "session_id": "s-legacy",
        "status": "completed",
        "created_at": "2026-01-01T09:00:00+00:00",
        "title": "the oldest run",
    },
    {
        "run_id": "run_newest",
        "role": "reviewer",
        "session_id": "s-legacy",
        "status": "completed",
        "created_at": "2026-01-02T09:00:00+00:00",
        "title": "the newest run",
    },
]
LEGACY_EVENTS: dict[str, list[dict[str, Any]]] = {
    "run_oldest": [{"kind": "prompt", "text": "the oldest prompt"}],
    "run_newest": [{"kind": "text", "text": "the newest answer"}],
}


def _legacy_runner_handler(request: httpx.Request) -> httpx.Response:
    """The stub runner the dashboard's legacy export routes talk to: the run list is
    newest first, like ahawr-runner's, filtered by the session_id the source sends, and
    every run answers its own event body."""
    if request.url.path == "/v1/runs":
        session = request.url.params.get("session_id", "")
        runs = [r for r in LEGACY_RUNS if not session or r["session_id"] == session]
        return httpx.Response(200, json={"runs": list(reversed(runs))})
    if request.url.path.endswith("/events"):
        run_id = request.url.path.removeprefix("/v1/runs").removesuffix("/events").lstrip("/")
        run = next((row for row in LEGACY_RUNS if row["run_id"] == run_id), None)
        if run is None:
            return httpx.Response(404, json={"detail": "not found"})
        return httpx.Response(200, json={"run": dict(run), "events": LEGACY_EVENTS[run_id]})
    return httpx.Response(404, json={"detail": "not found"})


def _document_run_ids(document: dict[str, Any]) -> set[str]:
    """Every run id the export document carries, resolved and unresolved alike."""
    return {
        str(entry["run_id"])
        for entry in document["runs"] + document["unresolved_runs"]
    }


async def test_an_in_scope_entry_run_answers_its_own_mission(settings: Any) -> None:
    """The entry run of the fixture mission exports: the document is the board row of that
    mission and every run of it names the same mission_id, nothing foreign."""
    async with _fixture_export_client(settings) as (client, _manager):
        response = await client.get(
            f"/api/export/mission/{ARCHITECT_RUN_ID}",
            params={"max_event_pages": 0},
            headers=DASH_HEADER,
        )
    assert response.status_code == 200
    document = response.json()
    assert document["mission_root"]["mission_id"] == MISSION_ID
    #: an entry with no run row carries no mission_id; a named one must be this mission
    named_missions = {
        str(entry["mission_id"])
        for entry in document["runs"] + document["unresolved_runs"]
        if entry.get("mission_id")
    }
    assert named_missions == {MISSION_ID}, "no run of another mission reached the document"


async def test_a_graph_that_reaches_another_mission_is_refused_in_both_formats(
    settings: Any,
) -> None:
    """The same entry run id: with one run row of a second mission inside the graph the
    JSON and the Markdown routes both answer 403 naming that mission, and no event stream
    of the graph is read before the refusal."""
    async with _fixture_export_client(settings, with_foreign=True) as (client, manager):
        as_json = await client.get(
            f"/api/export/mission/{ARCHITECT_RUN_ID}", headers=DASH_HEADER
        )
        as_markdown = await client.get(
            f"/api/export/mission/{ARCHITECT_RUN_ID}/markdown", headers=DASH_HEADER
        )
    assert as_json.status_code == as_markdown.status_code == 403
    for body in (as_json.json(), as_markdown.json()):
        assert body["code"] == "forbidden"
        assert FOREIGN_MISSION_ID in body["error"]["message"]
    assert manager.events.reads == [], "the refusal happens before any run is read"


async def test_an_out_of_scope_run_of_another_mission_is_answered_404(settings: Any) -> None:
    """A run id that belongs to a mission nothing on the board has: the entry run of the
    second mission answers 404 naming that mission instead of exporting its runs."""
    async with _fixture_export_client(settings, with_foreign=True) as (client, manager):
        response = await client.get(
            f"/api/export/mission/{FOREIGN_RUN_ID}", headers=DASH_HEADER
        )
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    assert FOREIGN_MISSION_ID in response.json()["error"]["message"]
    assert manager.events.reads == []


async def test_a_run_id_with_no_row_is_answered_404(settings: Any) -> None:
    """An id the runner has no run row for is refused before any graph is walked."""
    async with _fixture_export_client(settings) as (client, manager):
        response = await client.get(
            f"/api/export/mission/{NO_ROW_RUN_ID}", headers=DASH_HEADER
        )
    assert response.status_code == 404
    assert NO_ROW_RUN_ID in response.json()["error"]["message"]
    assert manager.events.reads == []


async def test_a_run_with_no_mission_lineage_is_answered_404(settings: Any) -> None:
    """A run row carrying no mission ref has no graph to export: 404 with the reason, not
    an empty document."""
    async with _fixture_export_client(settings) as (client, manager):
        response = await client.get(
            f"/api/export/mission/{UNRELATED_RUN_ID}", headers=DASH_HEADER
        )
    assert response.status_code == 404
    assert "no mission lineage" in response.json()["error"]["message"]
    assert manager.events.reads == []


async def test_the_mission_export_without_the_dashboard_header_is_refused(settings: Any) -> None:
    """The header every dashboard-sent export carries: without it the mission export
    answers 403 before the graph is read."""
    async with _fixture_export_client(settings) as (client, manager):
        response = await client.get(f"/api/export/mission/{ARCHITECT_RUN_ID}")
    assert response.status_code == 403
    assert response.json()["code"] == "guard"
    assert manager.events.reads == []


async def test_the_mission_export_of_a_disabled_mission_is_refused(settings: Any) -> None:
    """A board row with ``enabled`` false is out of scope: the export refuses it with 403
    naming the mission, without reading a run."""
    async with _fixture_export_client(settings, enabled=False) as (client, manager):
        response = await client.get(
            f"/api/export/mission/{ARCHITECT_RUN_ID}", headers=DASH_HEADER
        )
    assert response.status_code == 403
    assert MISSION_ID in response.json()["error"]["message"]
    assert manager.events.reads == []


async def test_the_board_mission_export_reads_only_the_runs_its_namespace_names(
    settings: Any,
) -> None:
    """The mission export the dashboard mounts reads the run ids of the mission's own
    state namespace: a run row of another mission sitting in the store, unnamed by that
    namespace, never enters the document."""
    manager = _ExportManager(
        {
            **_export_run_rows(),
            "run_foreign_m2": {
                "run_id": "run_foreign_m2",
                "mission_id": "m2-other",
                "created_at": "2026-02-01T10:00:00+00:00",
            },
        },
        {run_id: _export_event_stream(2) for run_id in _export_run_rows()},
    )
    async with _export_client(settings, manager) as (client, _store):
        response = await client.get(
            "/api/board/missions/m1/export",
            params={"max_event_pages": 0},
            headers=DASH_HEADER,
        )
    assert response.status_code == 200
    assert "run_foreign_m2" not in _document_run_ids(response.json())
    assert _document_run_ids(response.json()) == set(_export_run_rows())


def test_the_single_run_export_of_the_dashboard_keeps_its_shape() -> None:
    """``GET /api/runs/{run_id}/export`` still answers ``{run, events}`` as a JSON
    attachment, and Markdown for the default format."""
    app = create_dashboard_app(
        DashboardSettings(runner_url="http://runner.test"),
        transport=httpx.MockTransport(_legacy_runner_handler),
    )
    #: the dashboard guards its host header, so the client asks from an allowed host
    with TestClient(app, base_url="http://localhost") as dashboard:
        as_json = dashboard.get(
            "/api/runs/run_oldest/export", params={"format": "json"}
        )
        as_markdown = dashboard.get("/api/runs/run_oldest/export")
    assert as_json.status_code == 200
    body = as_json.json()
    assert set(body) == {"run", "events"}, "not the mission document"
    assert body["run"]["run_id"] == "run_oldest"
    assert [event["kind"] for event in body["events"]] == ["prompt"]
    assert "attachment; filename=" in as_json.headers["content-disposition"]
    assert as_markdown.status_code == 200
    assert as_markdown.headers["content-type"].startswith("text/markdown")
    assert "run-oldest-worker" in as_markdown.text or "the oldest run" in as_markdown.text


def test_the_single_session_export_of_the_dashboard_keeps_its_shape() -> None:
    """``GET /api/sessions/{session_id}/export`` still answers ``{session_id, runs}`` with
    one ``{run, events}`` entry per run, oldest first, and a session Markdown file."""
    app = create_dashboard_app(
        DashboardSettings(runner_url="http://runner.test"),
        transport=httpx.MockTransport(_legacy_runner_handler),
    )
    with TestClient(app, base_url="http://localhost") as dashboard:
        as_json = dashboard.get("/api/sessions/s-legacy/export", params={"format": "json"})
        as_markdown = dashboard.get("/api/sessions/s-legacy/export")
    assert as_json.status_code == 200
    body = as_json.json()
    assert set(body) == {"session_id", "runs"}
    assert body["session_id"] == "s-legacy"
    assert [entry["run"]["run_id"] for entry in body["runs"]] == ["run_oldest", "run_newest"]
    assert all(set(entry) == {"run", "events"} for entry in body["runs"])
    assert as_markdown.status_code == 200
    assert "session-" in as_markdown.headers["content-disposition"]


def test_a_run_or_session_no_source_answers_is_answered_404() -> None:
    """The legacy routes still 404 for an id no source answers: the session export of an
    unnamed session is a 404, not an empty document."""
    app = create_dashboard_app(
        DashboardSettings(runner_url="http://runner.test"),
        transport=httpx.MockTransport(_legacy_runner_handler),
    )
    with TestClient(app, base_url="http://localhost") as dashboard:
        missing_run = dashboard.get("/api/runs/run_never_ran/export")
        missing_session = dashboard.get("/api/sessions/s-none/export")
    assert missing_run.status_code == 404
    assert missing_session.status_code == 404
