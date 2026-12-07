"""T022: the canonical task-entity set of GET /api/board/runs/{run_id}/task-list
(docs/task-list-panel.md sections 2 and 5): the payload lists each provider task id
once, the ``completed_count`` / ``total_count`` pair counts the very rows it returns,
and a failed read or an engine without a task source keeps its own ``state`` key
instead of answering an empty success."""

from __future__ import annotations

from typing import Any

from ahawr_runner.board_api import _panel_task_entities, _run_task_list_payload
from ahawr_runner.task_list_adapters import claude_task_rows
from tests.test_board_api import (
    _PANEL_TASK_EVENTS,
    DASH_HEADER,
    _panel_client,
    _panel_fixture_events,
    _PanelManager,
)


async def test_replayed_events_list_each_task_once_in_the_rows(settings: Any) -> None:
    """The dedup regression fixture handed over twice: every task id arrives as two
    records, yet the payload lists four rows, never eight, and the counters equal the
    entity count the route reconciled."""
    run = {"run_id": "rt1", "provider": "claude", "status": "completed", "session_id": "s-rt1"}
    manager = _PanelManager(run, _panel_fixture_events() * 2)
    async with _panel_client(settings, manager, flag_on=True) as (c, _store):
        body = (await c.get("/api/board/runs/rt1/task-list", headers=DASH_HEADER)).json()
    rows: list[dict[str, Any]] = body["tasks"]
    task_ids = [row["task_id"] for row in rows]
    assert len(task_ids) == len(set(task_ids))  # no task id repeats in the payload
    assert task_ids == ["task-01", "task-02", "task-03", "task-04"]
    assert body["completed_count"] == 4 == body["total_count"] == len(rows)


async def test_a_task_id_named_twice_is_one_row_not_two(settings: Any) -> None:
    """One task id reported by two tool_use events plus two id-less rows the source never
    resolved into tasks: the payload carries the two entities the counters counted, not
    the four rows the adapter built (docs section 2)."""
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
    run = {"run_id": "rt2", "provider": "claude", "status": "completed", "session_id": "s-rt2"}
    manager = _PanelManager(run, events)
    async with _panel_client(settings, manager, flag_on=True) as (c, _store):
        body = (await c.get("/api/board/runs/rt2/task-list", headers=DASH_HEADER)).json()
    assert body["state"] == "ready"
    assert len(body["tasks"]) == 2  # the unknown id-less tool rows are not task rows
    assert [task["task_id"] for task in body["tasks"]] == ["T1", "T2"]
    assert body["completed_count"] == 1
    assert body["total_count"] == 2


def test_ready_tasks_are_exactly_the_entities_behind_the_counters(settings: Any) -> None:
    """The payload's ``tasks`` are, row for row, the output of ``_panel_task_entities``
    for the same run, and both counters recount that very list: a payload whose rows
    disagree with its counters cannot reach the panel."""
    run = {"run_id": "rt3", "provider": "claude", "status": "completed", "session_id": "s-rt3"}
    entries = _panel_fixture_events()
    rows = claude_task_rows(entries, run_id="rt3", provider="claude", engine="claude")
    entities = _panel_task_entities(rows)
    payload = _run_task_list_payload(_PanelManager(run, entries), run)
    assert payload["state"] == "ready"
    assert payload["tasks"] == [entity.model_dump() for entity in entities]
    assert payload["completed_count"] == sum(1 for entity in entities
                                            if entity.status == "completed")
    assert payload["total_count"] == sum(1 for entity in entities
                                        if entity.status not in {"cancelled", "deleted"})


async def test_a_failed_read_answers_error_not_an_empty_success(settings: Any) -> None:
    """The distinguishing field of every panel answer is the documented ``state`` key
    (docs section 5): an unreadable event log of a finished run answers ``error`` with
    its reason and no rows, never ``ready`` with ``tasks: []`` and zero totals."""
    run = {"run_id": "rt4", "provider": "claude", "status": "completed", "session_id": "s-rt4"}
    manager = _PanelManager(run, _PANEL_TASK_EVENTS, fail=True)
    async with _panel_client(settings, manager, flag_on=True) as (c, _store):
        body = (await c.get("/api/board/runs/rt4/task-list", headers=DASH_HEADER)).json()
    assert body["state"] == "error" and body["state"] != "ready"
    assert body["error"]  # the reason the panel shows, never an empty task list
    assert "tasks" not in body and "completed_count" not in body and "total_count" not in body


async def test_an_unsupported_engine_answers_unsupported_not_empty(settings: Any) -> None:
    """The other side of the same rule: a provider whose engine has no task source
    answers ``unsupported`` with a message, so the panel never counts a zero-total
    success for a run it cannot read."""
    run = {"run_id": "rt5", "provider": "hermes", "status": "completed", "session_id": "s-rt5"}
    manager = _PanelManager(run, [{"kind": "text", "text": "the gateway reports no tasks"}])
    async with _panel_client(settings, manager, flag_on=True) as (c, _store):
        body = (await c.get("/api/board/runs/rt5/task-list", headers=DASH_HEADER)).json()
    assert body["state"] == "unsupported"
    assert body["message"] == "task list not supported by hermes"
    assert body.get("tasks", []) == []
    assert "completed_count" not in body and "total_count" not in body
