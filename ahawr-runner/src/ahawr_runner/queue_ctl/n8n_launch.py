"""Prepare the workflows for one mission and start it through the dispatch webhook.

The patch files and their order are the operator's: ``launch_steps.json`` in the ops folder lists
them. Everything goes through the n8n public API, so no docker CLI is needed.
"""

from __future__ import annotations

import json
import logging
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ..n8n_client import N8nClientError
from .dispatch_trigger import GET_MISSION_NODE, add_trigger
from .mission_store import MissionStoreError
from .patching import PatchError, PatchStep, apply_patches, check_syntax
from .webhook_client import DispatchError, DispatchOutcome

logger = logging.getLogger("ahawr_runner.queue_ctl.n8n_launch")

STEPS_FILE_NAME = "launch_steps.json"
DEFAULT_WORKFLOW_NAME = "AHAWR Workflow"
DEFAULT_WEBHOOK_PATH = "queue-dispatch"
# the fields the public API accepts on PUT; anything else of an export is refused
PUT_FIELDS = ("name", "nodes", "connections", "settings", "staticData")
SETTINGS_FIELDS = (
    "saveExecutionProgress",
    "saveManualExecutions",
    "saveDataErrorExecution",
    "saveDataSuccessExecution",
    "executionTimeout",
    "errorWorkflow",
    "timezone",
    "executionOrder",
    "callerPolicy",
    "callerIds",
    "timeSavedPerExecution",
)
DISPATCH_ID_SUFFIX_CHARS = 32


@dataclass(frozen=True)
class LaunchPlan:
    """The content of launch_steps.json; without the file everything is empty."""

    workflow_id: str = ""
    webhook_credential_id: str = ""
    steps: tuple[Mapping[str, Any], ...] = ()
    run_manager_steps: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class Trigger:
    """How the main workflow is found and which webhook starts it."""

    credential_id: Callable[[], str]
    path: str = DEFAULT_WEBHOOK_PATH
    workflow_name: str = DEFAULT_WORKFLOW_NAME


class WorkflowApi(Protocol):
    def export_workflow(self, workflow_id: str) -> dict[str, Any]: ...

    def import_workflow(self, workflow_id: str, workflow: dict[str, Any]) -> None: ...

    def activate(self, workflow_id: str) -> None: ...

    def find_workflow(self, name: str) -> str: ...


class LaunchStore(Protocol):
    def prepare(self, mission_id: str, attempts: int | None) -> None: ...

    def qa_options(self) -> tuple[str, bool]: ...

    def run_manager_id(self) -> str: ...


class Dispatcher(Protocol):
    def dispatch(self, mission_id: str, dispatch_id: str) -> DispatchOutcome: ...


def load_plan(path: Path) -> LaunchPlan:
    """The operator's patch list; an install without operator patches has no file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return LaunchPlan(
            workflow_id=str(data.get("workflow_id") or ""),
            webhook_credential_id=str(data.get("webhook_credential_id") or ""),
            steps=tuple(data["steps"]),
            run_manager_steps=tuple(data["run_manager_steps"]),
        )
    except FileNotFoundError:
        return LaunchPlan()
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise PatchError(f"{path.name} not readable: {exc!r}") from exc


def build_steps(
    entries: tuple[Mapping[str, Any], ...], ops_dir: Path, values: Mapping[str, str]
) -> list[PatchStep]:
    """The patch steps with ``{mission}``-style placeholders of their arguments filled in."""

    def filled(items: Any) -> tuple[str, ...]:
        return tuple(str(item).format_map(values) for item in items or ())

    return [
        PatchStep(
            path=ops_dir / str(entry["file"]),
            args_before=filled(entry.get("before")),
            args_after=filled(entry.get("after")),
            out_flag=str(entry.get("out_flag") or ""),
            out_dir=str(entry.get("out_dir") or ""),
        )
        for entry in entries
    ]


def _node(workflow: dict[str, Any], name: str) -> dict[str, Any]:
    found = [node for node in workflow.get("nodes", []) if node.get("name") == name]
    if len(found) != 1:
        raise PatchError(f"node {name!r} must occur exactly once, found {len(found)}")
    node: dict[str, Any] = found[0]
    return node


def set_mission(workflow: dict[str, Any], mission_id: str) -> None:
    conditions = _node(workflow, GET_MISSION_NODE)["parameters"]["filters"]["conditions"]
    if not conditions or conditions[0].get("keyName") != "mission_id":
        raise PatchError(f"{GET_MISSION_NODE!r} does not filter by mission_id")
    conditions[0]["keyValue"] = mission_id


def referenced_workflows(workflow: Mapping[str, Any]) -> list[str]:
    """Sub-workflow ids the workflow calls by a literal id; n8n publishes it only after them."""
    found: set[str] = set()
    for node in workflow.get("nodes", []):
        if not str(node.get("type", "")).endswith(".executeWorkflow"):
            continue
        reference = node.get("parameters", {}).get("workflowId")
        value = reference.get("value") if isinstance(reference, dict) else reference
        if isinstance(value, str) and value and not value.startswith("="):
            found.add(value)
    return sorted(found)


def put_body(workflow: Mapping[str, Any]) -> dict[str, Any]:
    body = {key: workflow[key] for key in PUT_FIELDS if workflow.get(key) is not None}
    settings = body.get("settings") or {}
    body["settings"] = {k: v for k, v in settings.items() if k in SETTINGS_FIELDS}
    return body


class PreparedLauncher:
    def __init__(
        self,
        api: WorkflowApi,
        store: LaunchStore,
        dispatcher: Dispatcher,
        ops_dir: Path,
        trigger: Trigger,
    ) -> None:
        self._api = api
        self._store = store
        self._dispatcher = dispatcher
        self._ops_dir = ops_dir
        self._trigger = trigger

    def workflow_id(self) -> str:
        plan = load_plan(self._ops_dir / STEPS_FILE_NAME)
        return plan.workflow_id or self._api.find_workflow(self._trigger.workflow_name)

    def start(self, mission_id: str, attempts: int | None = None) -> bool:
        try:
            plan = load_plan(self._ops_dir / STEPS_FILE_NAME)
            self._store.prepare(mission_id, attempts)
            values = self._values(mission_id)
            with tempfile.TemporaryDirectory() as folder:
                self._publish_run_manager(plan, values, Path(folder))
                self._publish_main(plan, values, Path(folder))
            # a dispatch id is new on every launch: a relaunch of a mission must be sent again
            dispatch_id = uuid.uuid4().hex[:DISPATCH_ID_SUFFIX_CHARS]
            outcome = self._dispatcher.dispatch(mission_id, dispatch_id)
        except (PatchError, N8nClientError, MissionStoreError, DispatchError):
            logger.exception("mission %s did not start", mission_id)
            return False
        if not outcome.is_sent():
            logger.error("mission %s not dispatched: %s", mission_id, outcome.reason)
        return outcome.is_sent()

    def _values(self, mission_id: str) -> dict[str, str]:
        qa_mode, qa_agent = self._store.qa_options()
        return {
            "mission": mission_id,
            "qa_mode": qa_mode,
            "qa_agent": "true" if qa_agent else "false",
        }

    def _publish_run_manager(
        self, plan: LaunchPlan, values: Mapping[str, str], folder: Path
    ) -> None:
        """A webhook execution calls published sub-workflows only, so it is activated every time."""
        workflow_id = self._store.run_manager_id()
        if not workflow_id:
            raise PatchError("engine_json has no run_manager_workflow_id")
        current = self._api.export_workflow(workflow_id)
        steps = build_steps(plan.run_manager_steps, self._ops_dir, values)
        patched = apply_patches(current, steps, folder)
        if patched != current:
            check_syntax(patched, folder)
            self._api.import_workflow(workflow_id, put_body(patched))
        self._api.activate(workflow_id)

    def _publish_main(self, plan: LaunchPlan, values: Mapping[str, str], folder: Path) -> None:
        main_id = self.workflow_id()
        workflow = self._api.export_workflow(main_id)
        set_mission(workflow, values["mission"])
        steps = build_steps(plan.steps, self._ops_dir, values)
        patched = apply_patches(workflow, steps, folder)
        credential = plan.webhook_credential_id or self._trigger.credential_id()
        add_trigger(patched, self._trigger.path, credential)
        check_syntax(patched, folder)
        self._api.import_workflow(main_id, put_body(patched))
        for workflow_id in referenced_workflows(patched):
            self._api.activate(workflow_id)
        self._api.activate(main_id)
