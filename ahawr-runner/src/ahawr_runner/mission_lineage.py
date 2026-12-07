"""Pure mission lineage resolver: the execution graph of runs behind a mission plan.

The join keys are the explicit lineage refs the dispatcher stores with a run:
``mission_id``, ``task_id``, ``attempt`` and ``parent_run``.  A session id, a
provider, a cwd, a run time or a similar title never joins two runs: runs sharing
a session are unrelated runs unless their stored lineage says so.  Rows written
before the lineage columns existed land in ``unresolved_runs`` with the reason
they cannot be attributed, never a guessed task.

No storage and no network: every function takes the run rows the caller already
read (the dicts ``Store.get_run`` returns).  Only stdlib imports here, so this
module cannot close an import cycle.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, TypedDict

#: The roles as the dispatcher writes them into the runs ``role`` column.
ARCHITECT_ROLE = "architect"
WORKER_ROLE = "worker"
REVIEWER_ROLE = "reviewer"

# Named bounds on the traversals: the breadth-first walk from an entry run
# (MAX_GRAPH_DEPTH steps) and the walk of one attempt's reviewer re-ask chain.
MAX_GRAPH_DEPTH = 64
MAX_REVIEWER_CHAIN_DEPTH = 64


class AttemptGraph(TypedDict):
    """One task attempt: the Worker run and the Reviewer runs chained after it."""

    attempt: int | None
    worker_run_id: str | None
    reviewer_chain: list[str]
    run_ids: list[str]


class TaskGraph(TypedDict):
    """A plan task and the runs that executed it, attempt by attempt."""

    task_id: str
    dependencies: list[str]
    attempts: list[AttemptGraph]


class MissionGraph(TypedDict):
    """One mission: its Architect runs and its task records."""

    mission_id: str
    architect_run_ids: list[str]
    tasks: dict[str, TaskGraph]


class UnresolvedRun(TypedDict):
    """A run no explicit lineage ref places into a mission or a task."""

    run_id: str
    reason: str


class LineageGraph(TypedDict):
    """The resolved graph: missions grouped by refs, plus the runs left over."""

    missions: dict[str, MissionGraph]
    unresolved_runs: list[UnresolvedRun]


def _clean_ref(value: Any) -> str | None:
    """A lineage column as a stripped string, ``None`` when NULL or blank."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _attempt_sort_key(attempt: int | None) -> tuple[int, int]:
    """Numeric attempts ascending, an attempt-less run after them."""
    return (attempt is None, attempt if attempt is not None else 0)


def _plan_dependencies(plan: Mapping[str, Any] | None) -> dict[str, list[str]]:
    """Plan task ids to their declared ``dependencies`` (the board plan shape)."""
    if plan is None:
        return {}
    dependencies_by_task: dict[str, list[str]] = {}
    for task in plan.get("tasks") or []:
        task_id = _clean_ref(task.get("id") or task.get("task_id"))
        if task_id is None:
            continue
        dependencies_by_task[task_id] = [
            str(item) for item in (task.get("dependencies") or [])
        ]
    return dependencies_by_task


def _reviewer_chain(
    group_runs: Sequence[Mapping[str, Any]],
    worker_run_id: str | None,
    max_depth: int = MAX_REVIEWER_CHAIN_DEPTH,
) -> list[str]:
    """Reviewer ids in ``parent_run`` chain order: the verdict retries of an attempt.

    A reviewer hangs under the run its ``parent_run`` names: first the Worker of
    the attempt, then each re-ask under the Reviewer that asked it.  Reviewers
    whose parent leaves this attempt group join at the end in input order.
    The walk is bounded by ``max_depth`` steps; a cycle is cut because every
    chain link leaves ``remaining`` exactly once and is never re-walked.
    """
    reviewers = [run for run in group_runs if _clean_ref(run.get("role")) == REVIEWER_ROLE]
    remaining = {str(run["run_id"]) for run in reviewers}
    chain: list[str] = []
    current = worker_run_id
    for _step in range(max_depth):
        for run in reviewers:
            run_id = str(run["run_id"])
            if run_id in remaining and _clean_ref(run.get("parent_run")) == current:
                chain.append(run_id)
                remaining.remove(run_id)
                current = run_id
                break
        else:
            break
    # reviewers whose chain did not connect (a parent cycle or a detached parent)
    # join at the end, in input order
    for run in reviewers:
        run_id = str(run["run_id"])
        if run_id in remaining:
            chain.append(run_id)
            remaining.remove(run_id)
    return chain


def _attempt_graph(attempt: int | None, group_runs: list[Mapping[str, Any]]) -> AttemptGraph:
    """One attempt bucket: Worker first, then the Reviewer chain, then the rest."""
    worker_run_id = next(
        (str(run["run_id"]) for run in group_runs if _clean_ref(run.get("role")) == WORKER_ROLE),
        None,
    )
    reviewer_chain = _reviewer_chain(group_runs, worker_run_id)
    run_ids: list[str] = []
    if worker_run_id is not None:
        run_ids.append(worker_run_id)
    run_ids.extend(reviewer_chain)
    for run in group_runs:
        run_id = str(run["run_id"])
        if run_id not in run_ids:
            run_ids.append(run_id)
    return AttemptGraph(
        attempt=attempt,
        worker_run_id=worker_run_id,
        reviewer_chain=reviewer_chain,
        run_ids=run_ids,
    )


def _lineage_walk(
    runs: Sequence[Mapping[str, Any]],
    entry_id: str,
    max_depth: int,
) -> tuple[set[str], set[str]] | None:
    """Ids and missions reachable from the entry run through stored lineage refs.

    Breadth-first over the given rows: a run joins the walk when its
    ``mission_id`` names a mission already reached or its ``parent_run`` names a
    run already reached.  The walk is bounded by ``max_depth`` steps and a
    cycle is cut by ``reached_ids``: a row once reached is never added again.
    ``None`` when no row carries ``entry_id``."""
    rows = list(runs)
    entry = next((run for run in rows if _clean_ref(run.get("run_id")) == entry_id), None)
    if entry is None:
        return None
    reached_ids: set[str] = {entry_id}
    reached_missions: set[str] = set()
    entry_mission = _clean_ref(entry.get("mission_id"))
    if entry_mission is not None:
        reached_missions.add(entry_mission)
    for _step in range(max_depth):
        grown = False
        for run in rows:
            run_id = _clean_ref(run.get("run_id"))
            if run_id is None or run_id in reached_ids:
                continue
            mission = _clean_ref(run.get("mission_id"))
            parent = _clean_ref(run.get("parent_run"))
            if (mission is not None and mission in reached_missions) or parent in reached_ids:
                reached_ids.add(run_id)
                if mission is not None:
                    reached_missions.add(mission)
                grown = True
        if not grown:
            break
    return reached_ids, reached_missions


def _mission_run_ids(mission: MissionGraph) -> list[str]:
    """Every run id a mission graph holds: architect runs plus all attempt runs."""
    run_ids = list(mission["architect_run_ids"])
    for task in mission["tasks"].values():
        for attempt in task["attempts"]:
            run_ids.extend(attempt["run_ids"])
    return run_ids


def _attribute_run(
    run: Mapping[str, Any],
    missions: dict[str, MissionGraph],
    unresolved: list[UnresolvedRun],
    attempts_by_task: dict[tuple[str, str], dict[int | None, list[Mapping[str, Any]]]],
) -> None:
    """Put one run row into its mission/task/attempt bucket or the unresolved list.

    The join keys are only the stored refs ``mission_id``, ``task_id``,
    ``attempt`` and ``parent_run``: session_id, provider, cwd and run time
    never join two runs."""
    run_id = _clean_ref(run.get("run_id"))
    mission_id = _clean_ref(run.get("mission_id"))
    task_id = _clean_ref(run.get("task_id"))
    if run_id is None:
        unresolved.append({"run_id": "", "reason": "the run row has no run_id to join by"})
        return
    if mission_id is None and task_id is None:
        unresolved.append({
            "run_id": run_id,
            "reason": (
                "the run carries no mission_id and no task_id "
                "(legacy row without lineage refs)"
            ),
        })
        return
    if mission_id is None:
        unresolved.append({
            "run_id": run_id,
            "reason": f"task {task_id} referenced by a run with no mission_id",
        })
        return
    if task_id is None:
        if _clean_ref(run.get("role")) == ARCHITECT_ROLE:
            mission = missions.setdefault(
                mission_id,
                MissionGraph(mission_id=mission_id, architect_run_ids=[], tasks={}),
            )
            mission["architect_run_ids"].append(run_id)
        else:
            unresolved.append({
                "run_id": run_id,
                "reason": f"mission {mission_id} referenced by a non-architect run with no task_id",
            })
        return
    raw_attempt = run.get("attempt")
    attempt = (
        raw_attempt
        if isinstance(raw_attempt, int) and not isinstance(raw_attempt, bool)
        else None
    )
    attempts_by_task.setdefault((mission_id, task_id), {}).setdefault(attempt, []).append(run)


def resolve_mission_lineage(
    runs: Sequence[Mapping[str, Any]],
    plan: Mapping[str, Any] | None = None,
    *,
    entry_run_id: str | None = None,
    max_graph_depth: int = MAX_GRAPH_DEPTH,
) -> LineageGraph:
    """Group run rows by mission, task and attempt, chaining reviewers by parent_run.

    ``runs`` are rows of the ``runs`` table as the store reads them; ``plan`` is
    the mission plan dict (``{"tasks": [...]}``) when the caller has one.  Plan
    tasks the runs never executed still appear, with no attempts: shortcut: they
    join to the only mission the runs reference, so a caller mixing several
    missions resolves each mission one at a time.

    ``entry_run_id`` anchors the graph on any Architect, Worker or Reviewer run
    of its mission: the walk out from it, bounded by ``max_graph_depth``, keeps
    only the missions it reaches, and the runs of the unreached missions go to
    ``unresolved_runs`` with why they were not reachable."""
    missions: dict[str, MissionGraph] = {}
    unresolved: list[UnresolvedRun] = []
    attempts_by_task: dict[tuple[str, str], dict[int | None, list[Mapping[str, Any]]]] = {}
    for run in runs:
        _attribute_run(run, missions, unresolved, attempts_by_task)

    dependencies_by_task = _plan_dependencies(plan)
    for (mission_id, task_id), attempt_buckets in attempts_by_task.items():
        mission = missions.setdefault(
            mission_id,
            MissionGraph(mission_id=mission_id, architect_run_ids=[], tasks={}),
        )
        ordered_attempts = sorted(attempt_buckets, key=lambda attempt: _attempt_sort_key(attempt))
        mission["tasks"][task_id] = TaskGraph(
            task_id=task_id,
            dependencies=dependencies_by_task.get(task_id, []),
            attempts=[
                _attempt_graph(attempt, attempt_buckets[attempt]) for attempt in ordered_attempts
            ],
        )

    if entry_run_id is not None:
        entry_id = _clean_ref(entry_run_id)
        anchor = entry_id or str(entry_run_id)
        walk = _lineage_walk(runs, entry_id, max_graph_depth) if entry_id is not None else None
        if walk is None:
            reached_missions: set[str] = set()
            unresolved.append({
                "run_id": anchor,
                "reason": f"the entry run {anchor} is not among the run rows given",
            })
        else:
            _, reached_missions = walk
        for mission_id, mission in missions.items():
            if mission_id in reached_missions:
                continue
            for run_id in _mission_run_ids(mission):
                unresolved.append({
                    "run_id": run_id,
                    "reason": (
                        f"run {run_id} belongs to mission {mission_id}, "
                        f"not reached from the entry run {anchor}"
                    ),
                })
        missions = {
            mission_id: mission
            for mission_id, mission in missions.items()
            if mission_id in reached_missions
        }

    if len(missions) == 1 and dependencies_by_task:
        mission = next(iter(missions.values()))
        for task_id, dependencies in dependencies_by_task.items():
            if task_id not in mission["tasks"]:
                mission["tasks"][task_id] = TaskGraph(
                    task_id=task_id, dependencies=dependencies, attempts=[]
                )
    return {"missions": missions, "unresolved_runs": unresolved}
