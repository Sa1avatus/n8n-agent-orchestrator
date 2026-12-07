"""The full queue loop of the container: supervisor, launch preparation and board writes."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from ahawr_runner.queue_ctl import supervise
from ahawr_runner.queue_ctl.board_queue import BoardQueue, Pick
from ahawr_runner.queue_ctl.dispatch_trigger import WEBHOOK_NODE, add_trigger, credential_id
from ahawr_runner.queue_ctl.full_queue import full_queue_enabled
from ahawr_runner.queue_ctl.n8n_launch import (
    STEPS_FILE_NAME,
    PreparedLauncher,
    Trigger,
    put_body,
)
from ahawr_runner.queue_ctl.webhook_client import DispatchOutcome


class FakeWorld:
    """Queue, launcher, state, executions and notices of one supervisor run."""

    def __init__(self, picks: list[str], statuses: dict[str, list[str]]) -> None:
        self.picks = picks
        self.statuses = statuses
        self.launched: list[tuple[str, int | None]] = []
        self.removed: list[str] = []
        self.spent: list[str] = []
        self.sent: list[str] = []
        self.running: list[str | None] = []
        self.events = 0
        self.progress = 1
        self.launch_ok = True

    def pick(self, skipped: frozenset[str]) -> Pick | None:
        for mission_id in self.picks:
            if mission_id not in skipped and mission_id not in self.removed:
                return Pick(mission_id, 3)
        return None

    def remove(self, mission_id: str) -> None:
        self.removed.append(mission_id)

    def spend_retry(self, mission_id: str) -> None:
        self.spent.append(mission_id)

    def start(self, mission_id: str, attempts: int | None = None) -> bool:
        self.launched.append((mission_id, attempts))
        return self.launch_ok

    def status(self, mission_id: str) -> str:
        values = self.statuses[mission_id]
        if not self.launched and not self.running_seen:
            return ""
        return values.pop(0) if len(values) > 1 else values[0]

    running_seen = False

    def event_count(self, mission_id: str) -> int:
        self.events += self.progress
        return self.events

    def running_mission(self) -> str | None:
        value = self.running.pop(0) if self.running else None
        self.running_seen = self.running_seen or value is not None
        return value

    def send(self, text: str, mission_id: str = "") -> bool:
        self.sent.append(text)
        return True


def supervisor(world: FakeWorld) -> supervise.QueueSupervisor:
    return supervise.QueueSupervisor(
        world,
        world,
        world,
        world,
        world,
        stop_requested=lambda: False,
        sleep=lambda _: None,
        max_idle_polls=1,
    )


def test_interrupted_mission_is_relaunched_and_a_completed_one_leaves_the_queue() -> None:
    world = FakeWorld(["a"], {"a": ["active", "completed"]})
    assert supervisor(world).run() == supervise.IDLE_TIMEOUT
    assert world.launched == [("a", 3), ("a", 3)]
    assert world.removed == ["a"]


def test_two_failures_in_a_row_stop_the_queue_and_spend_the_retries() -> None:
    world = FakeWorld(["a", "b", "c"], {name: ["failed"] for name in "abc"})
    # the pick reads the state before the first launch; later picks read "failed", not completed
    assert supervisor(world).run() == supervise.TWO_FAILURES
    assert [mission for mission, _ in world.launched] == ["a", "b"]
    assert world.spent == ["a", "b"]


def test_a_mission_without_progress_is_given_up() -> None:
    world = FakeWorld(["a"], {"a": ["active"]})
    world.progress = 0
    assert supervisor(world).run() == supervise.IDLE_TIMEOUT
    assert len(world.launched) == supervise.MAX_RUNS_WITHOUT_PROGRESS + 1


def test_a_running_execution_is_waited_for_and_not_started_again() -> None:
    world = FakeWorld([], {"a": ["completed"]})
    world.running = ["a", "a"]
    assert supervisor(world).run() == supervise.IDLE_TIMEOUT
    assert world.launched == []
    assert world.removed == ["a"]


def test_a_mission_that_does_not_start_is_tried_a_bounded_number_of_times() -> None:
    world = FakeWorld(["a"], {"a": [""]})
    world.launch_ok = False
    supervisor(world).run()
    assert len(world.launched) == supervise.LAUNCH_TRIES


def test_the_full_queue_flag_is_off_by_default() -> None:
    assert not full_queue_enabled({})
    assert full_queue_enabled({"QUEUE_N8N_LAUNCH": "1"})


SET_NAME_PATCH = """
import json, sys
path, name = sys.argv[1], sys.argv[2]
workflow = json.load(open(path, encoding="utf-8"))
workflow["name"] = name
json.dump(workflow, open(path, "w", encoding="utf-8"))
"""


def execute_node(workflow_id: Any) -> dict[str, Any]:
    kind = "n8n-nodes-base.executeWorkflow"
    return {"name": "call", "type": kind, "parameters": {"workflowId": workflow_id}}


def main_workflow() -> dict[str, Any]:
    conditions = [{"keyName": "mission_id", "keyValue": "old"}]
    return {
        "id": "main",
        "active": True,
        "versionId": "v",
        "shared": [],
        "name": "wf",
        "connections": {},
        "settings": {"executionOrder": "v1", "binaryMode": "separate"},
        "nodes": [
            {"name": "Get Mission", "parameters": {"filters": {"conditions": conditions}}},
            {"name": WEBHOOK_NODE, "credentials": {"httpHeaderAuth": {"name": "token"}}},
            {"name": "Dispatch Ack 202"},
            execute_node({"value": "results"}),
            execute_node({"value": "={{ $json.id }}"}),
        ],
    }


class FakeApi:
    def __init__(self) -> None:
        self.imported: dict[str, dict[str, Any]] = {}
        self.activated: list[str] = []
        self.credentials: list[dict[str, str]] = []

    def export_workflow(self, workflow_id: str) -> dict[str, Any]:
        if workflow_id == "main":
            return main_workflow()
        return {"name": "run manager", "nodes": [], "connections": {}}

    def import_workflow(self, workflow_id: str, workflow: dict[str, Any]) -> None:
        self.imported[workflow_id] = workflow

    def activate(self, workflow_id: str) -> None:
        self.activated.append(workflow_id)

    def find_workflow(self, name: str) -> str:
        assert name == "AHAWR Workflow"
        return "main"

    def create_credential(self, name: str, kind: str, data: dict[str, str]) -> str:
        self.credentials.append(data)
        return f"cred{len(self.credentials)}"


class FakeStore:
    prepared: list[tuple[str, int | None]] = []

    def prepare(self, mission_id: str, attempts: int | None) -> None:
        self.prepared.append((mission_id, attempts))

    def qa_options(self) -> tuple[str, bool]:
        return "off", False

    def run_manager_id(self) -> str:
        return "rm"


class FakeDispatcher:
    def __init__(self) -> None:
        self.ids: list[str] = []

    def dispatch(self, mission_id: str, dispatch_id: str) -> DispatchOutcome:
        self.ids.append(dispatch_id)
        return DispatchOutcome("accepted", dispatch_id, 1, "1")


def test_launch_patches_publishes_both_workflows_and_dispatches_a_new_id(tmp_path: Path) -> None:
    (tmp_path / "name.py").write_text(SET_NAME_PATCH, encoding="utf-8")
    plan = {
        "workflow_id": "main",
        "webhook_credential_id": "cred1",
        "steps": [{"file": "name.py", "after": ["for-{mission}"]}],
        "run_manager_steps": [],
    }
    (tmp_path / STEPS_FILE_NAME).write_text(json.dumps(plan), encoding="utf-8")
    api, dispatcher = FakeApi(), FakeDispatcher()
    launcher = PreparedLauncher(
        api, FakeStore(), dispatcher, tmp_path, Trigger(credential_id=lambda: "other")
    )

    assert launcher.start("m1", 5)
    assert launcher.start("m1", 5)

    body = api.imported["main"]
    assert body["name"] == "for-m1"
    assert body["nodes"][0]["parameters"]["filters"]["conditions"][0]["keyValue"] == "m1"
    assert body["nodes"][1]["credentials"]["httpHeaderAuth"]["id"] == "cred1"
    assert "rm" not in api.imported  # unchanged by its patches: published, not rewritten
    assert api.activated == ["rm", "results", "main"] * 2
    assert len(set(dispatcher.ids)) == 2


def test_an_install_without_patch_files_gets_the_webhook_and_its_credential(
    tmp_path: Path,
) -> None:
    api, dispatcher = FakeApi(), FakeDispatcher()
    trigger = Trigger(credential_id=lambda: credential_id(api, "secret", tmp_path / "state"))
    launcher = PreparedLauncher(api, FakeStore(), dispatcher, tmp_path, trigger)

    assert launcher.start("m1") and launcher.start("m2")

    assert len(api.credentials) == 1  # made once, then read from the state folder
    body = api.imported["main"]
    assert body["nodes"][1]["credentials"]["httpHeaderAuth"]["id"] == "cred1"
    assert "secret" not in (tmp_path / "state" / "webhook_credential.json").read_text()


def test_a_changed_token_gets_a_new_credential(tmp_path: Path) -> None:
    api = FakeApi()
    assert credential_id(api, "one", tmp_path) == "cred1"
    assert credential_id(api, "two", tmp_path) == "cred2"


def test_a_broken_steps_file_starts_nothing(tmp_path: Path) -> None:
    (tmp_path / STEPS_FILE_NAME).write_text("{", encoding="utf-8")
    dispatcher = FakeDispatcher()
    trigger = Trigger(credential_id=lambda: "c")
    assert not PreparedLauncher(FakeApi(), FakeStore(), dispatcher, tmp_path, trigger).start("m1")
    assert dispatcher.ids == []


def test_the_trigger_is_added_once_beside_get_mission() -> None:
    workflow = main_workflow()
    pair = (WEBHOOK_NODE, "Dispatch Ack 202")
    workflow["nodes"] = [n for n in workflow["nodes"] if n["name"] not in pair]
    add_trigger(workflow, "queue-dispatch", "c1")
    add_trigger(workflow, "queue-dispatch", "c2")
    names = [node["name"] for node in workflow["nodes"]]
    assert names.count(WEBHOOK_NODE) == 1
    links = workflow["connections"][WEBHOOK_NODE]["main"][0]
    assert [link["node"] for link in links] == ["Dispatch Ack 202", "Get Mission"]


def test_put_body_keeps_only_what_the_public_api_accepts() -> None:
    body = put_body(main_workflow())
    assert sorted(body) == ["connections", "name", "nodes", "settings"]
    assert body["settings"] == {"executionOrder": "v1"}


class FakeBoard:
    def __init__(self, entries: list[dict[str, Any]], live: list[dict[str, Any]]) -> None:
        self.entries = entries
        self.live = live
        self.writes: list[tuple[str, str, Any]] = []

    def __call__(self, request: Any, timeout: float = 0) -> io.BytesIO:
        url = request if isinstance(request, str) else request.full_url
        method = "GET" if isinstance(request, str) else request.get_method()
        if method != "GET":
            data = json.loads(request.data) if request.data else None
            self.writes.append((method, url, data))
            payload: Any = {"version": "2"}
        elif url.endswith("/api/board/queue"):
            payload = {"queue": self.entries, "version": "1"}
        elif url.endswith("/api/board/live-states"):
            payload = {"live_states": self.live}
        elif url.endswith("/api/board/missions"):
            payload = {"groups": {}}
        else:
            payload = {"error": {"code": "timeout"}}
        return io.BytesIO(json.dumps(payload).encode())


def entry(mission_id: str, **extra: Any) -> dict[str, Any]:
    base = {"position": 0, "mission_id": mission_id, "enabled": True, "retry_failed": False}
    return {**base, **extra}


def test_a_runner_timeout_is_relaunched_at_most_twice(tmp_path: Path) -> None:
    live = [{"state_key": "a", "status": "failed", "worker_run_id": "r1", "task_index": 0}]
    board = FakeBoard([entry("a")], live)
    queue = BoardQueue("http://board", "http://runner", tmp_path / "c.json", opener=board)
    picks = [queue.pick(frozenset()) for _ in range(3)]
    assert [pick.mission_id if pick else None for pick in picks] == ["a", "a", None]


@pytest.mark.parametrize("retry", [True, False])
def test_spend_retry_writes_only_when_the_flag_is_set(tmp_path: Path, retry: bool) -> None:
    board = FakeBoard([entry("a", retry_failed=retry)], [])
    queue = BoardQueue("http://board", "http://runner", tmp_path / "c.json", opener=board)
    queue.spend_retry("a")
    assert len(board.writes) == (1 if retry else 0)
    if retry:
        assert board.writes[0][2]["entries"][0]["retry_failed"] is False


def test_remove_deletes_a_queued_mission(tmp_path: Path) -> None:
    board = FakeBoard([entry("a")], [])
    queue = BoardQueue("http://board", "http://runner", tmp_path / "c.json", opener=board)
    queue.remove("a")
    queue.remove("gone")
    assert [(m, u) for m, u, _ in board.writes] == [("DELETE", "http://board/api/board/queue/a")]
