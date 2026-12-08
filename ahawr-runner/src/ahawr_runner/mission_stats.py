"""Numbers for a set of runs (a mission's runs), for the ``mission_results`` table in n8n.

``POST /v1/stats/runs`` takes the run ids the AHAWR history table holds and answers with the
time, cost, speed and cache figures the dashboard would show, so the workflow does not read the
events itself. Compaction runs of the same sessions are counted too (they cost time and money).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .config import run_stats_batch_enabled
from .remote_manager import Diagnostics
from .runs import BATCH_RUN_IDS_MAX, RunManager

ROLES = ("worker", "reviewer", "architect")

# The only keys the stats-path counters can ever hold: counts, never ids, so no run id, prompt
# or secret is recorded and the snapshot cannot grow with the number of runs.
STATS_DIAGNOSTIC_KEYS = (
    "stats_snapshots",      # StatsSnapshot objects built
    "stats_ids_requested",  # run ids asked through the stats path
    "stats_slices",         # slices of ids the batch fetch was asked for
    "stats_max_slice_ids",  # largest ids in one slice, instead of every slice size
    "stats_missing_ids",    # ids the batch answered with nothing
    "stats_event_reads",    # event-log reads behind the snapshots
)
_stats_diagnostics = Diagnostics(STATS_DIAGNOSTIC_KEYS)


def stats_diagnostics() -> dict[str, int]:
    """The aggregate counters of the stats path: a copy of the fixed keys, no ids, no run data."""
    return _stats_diagnostics.snapshot()


def _minutes(run: dict[str, Any]) -> float:
    start, end = run.get("started_at"), run.get("finished_at")
    if not start or not end:
        return 0.0
    try:
        delta = datetime.fromisoformat(end) - datetime.fromisoformat(start)
        return max(0.0, delta.total_seconds() / 60)
    except ValueError:
        return 0.0


def _stats_batch_gate(manager: Any) -> bool:
    """The ``run_stats_batch`` gate of the process that answers the snapshot.

    A local ``RunManager`` carries its Settings; the dashboard's ``RemoteRunManager`` has none,
    so there the gate is the same environment key the runner route uses."""
    settings = getattr(manager, "settings", None)
    if settings is not None:
        return bool(getattr(settings, "run_stats_batch", False))
    return run_stats_batch_enabled()


def _batch_answer(manager: Any, run_ids: list[str]) -> dict[str, Any]:
    """The ``{"found", "missing_ids", "compactions"}`` answer of ``run_ids``.

    The ids are asked in slices of ``BATCH_RUN_IDS_MAX`` (the bound of the loop): the local
    ``RunManager`` rejects a larger set, the dashboard's manager chunks a slice further at
    200 ids per POST.

    shortcut: a manager with neither batch method falls back to the per-run reads, so the
    slice loop is reached only by the two managers the stats path actually uses."""
    fetch = getattr(manager, "load_runs_by_ids", None)
    if fetch is None:
        fetch = manager.fetch_runs_batch  # the dashboard reads the runner over HTTP
    unique_ids = list(dict.fromkeys(run_ids))
    _stats_diagnostics.bump("stats_ids_requested", len(unique_ids))
    answer: dict[str, Any] = {"found": [], "missing_ids": [], "compactions": []}
    for start in range(0, len(unique_ids), BATCH_RUN_IDS_MAX):
        part_ids = unique_ids[start : start + BATCH_RUN_IDS_MAX]
        _stats_diagnostics.bump("stats_slices")
        _stats_diagnostics.note_max("stats_max_slice_ids", len(part_ids))
        part = fetch(part_ids)
        answer["found"].extend(part.get("found") or [])
        answer["missing_ids"].extend(part.get("missing_ids") or [])
        answer["compactions"].extend(part.get("compactions") or [])
    _stats_diagnostics.bump("stats_missing_ids", len(answer["missing_ids"]))
    return answer


def _runs_from_batch(answer: dict[str, Any]) -> list[dict[str, Any]]:
    """One record per run id of a batch answer: the ids with a record, then the compaction runs
    of their sessions. Keying by run_id means a compaction that is also a requested id, and the
    same session answered by two chunks, enters the set once. An id with no record is simply
    absent, so no aggregate counts it while its Live State and event-log lines stay as they are."""
    runs: dict[str, dict[str, Any]] = {}
    for run in answer["found"]:
        run_id = str(run.get("run_id") or "")
        if run_id:
            runs[run_id] = run
    for run in answer["compactions"]:
        run_id = str(run.get("run_id") or "")
        if not run_id:
            continue
        # shortcut: the public run view has no `kind` column, and stats_figures._snapshot_view
        # keeps a run only if it is a requested id or a compaction of a requested session.
        run.setdefault("kind", "compact")
        runs.setdefault(run_id, run)
    return list(runs.values())


def _run_ids_with_compactions(manager: RunManager, run_ids: list[str]) -> list[dict[str, Any]]:
    """The records of ``run_ids`` plus the compaction runs of the sessions they belong to.

    With ``run_stats_batch`` on the ids and the compactions come from one batch answer (two
    queries in the runner, one POST per chunk over HTTP); with the flag off every id and every
    session is read one by one, exactly as before."""
    if _stats_batch_gate(manager):
        return _runs_from_batch(_batch_answer(manager, run_ids))
    runs: dict[str, dict[str, Any]] = {}
    sessions: set[str] = set()
    for run_id in run_ids:
        run = manager.store.get_run(run_id)
        if run:
            runs[run_id] = run
            if run.get("session_id"):
                sessions.add(run["session_id"])
    # a remote store keeps the compactions of quiet sessions; a local one reads its own table
    kept = getattr(manager.store, "compactions_of", None)
    for session_id in sessions:
        rows = kept(session_id) if kept else manager.store.list_runs(500, session_id)
        for run in rows:
            if run.get("kind") == "compact":
                runs.setdefault(run["run_id"], run)
    return list(runs.values())


def figure_record(manager: RunManager, run_id: str) -> dict[str, Any] | None:
    """One run record for the statistics; the dashboard's store has a stored copy of it."""
    store = manager.store
    read = getattr(store, "get_figure_record", store.get_run)
    return read(run_id)


class StatsSnapshot:
    """One fetch of the run records and event entries behind a set of run ids.

    The same runs feed several figures of the mission card: the snapshot expands
    the compaction runs once and reads every run's events once, so
    ``token_totals`` and ``stats_for_runs`` share it instead of re-fetching.
    """

    def __init__(self, manager: RunManager, run_ids: list[str]) -> None:
        # the dashboard reads finished runs from the reporting database, the rest from the runner
        stored = getattr(manager, "stored_stats", None)
        records, events = stored(run_ids) if stored else ({}, {})
        rest = [run_id for run_id in run_ids if run_id not in records]
        runs = _run_ids_with_compactions(manager, rest)
        if records:
            merged = {**{run["run_id"]: run for run in runs}, **records}
            linked = [merged.pop(run_id) for run_id in run_ids if run_id in merged]
            runs = linked + list(merged.values())
        self.expanded_runs = runs
        linked_ids = set(run_ids)
        self.runs = [run for run in self.expanded_runs if run["run_id"] in linked_ids]
        # a remote manager keeps the figure events of finished runs; a local one reads its own log
        kept = getattr(manager.events, "read_for_stats", None)
        self.events: dict[str, list[dict[str, Any]]] = {}
        for run in self.expanded_runs:
            run_id = run["run_id"]
            if run_id in events:
                self.events[run_id] = events[run_id]
            else:
                self.events[run_id] = (
                    kept(run_id) if kept else manager.events.read(run_id, 0)[0]
                )
        _stats_diagnostics.bump("stats_snapshots")
        _stats_diagnostics.bump("stats_event_reads", len(self.events))


def token_totals(
    manager: RunManager, run_ids: list[str], snapshot: StatsSnapshot | None = None
) -> dict[str, int]:
    """The raw token sums of the runs' steps (``input``, ``output``,
    ``cache_read`` and ``cache_write``), the figures the mission card shows
    alongside the derived speed and cache ratio."""
    snap = snapshot if snapshot is not None else StatsSnapshot(manager, run_ids)
    totals = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    for run in snap.expanded_runs:
        for entry in snap.events[run["run_id"]]:
            if entry.get("kind") != "step":
                continue
            totals["input"] += int(entry.get("input_tokens") or 0)
            totals["output"] += int(entry.get("output_tokens") or 0)
            totals["cache_read"] += int(entry.get("cache_read_tokens") or 0)
            totals["cache_write"] += int(entry.get("cache_write_tokens") or 0)
    return totals


def _tok_per_s(out_tokens: int, gen_ms: int) -> float:
    return round(out_tokens / (gen_ms / 1000), 1) if gen_ms else 0.0


def stats_for_runs(
    manager: RunManager, run_ids: list[str], snapshot: StatsSnapshot | None = None
) -> dict[str, Any]:
    minutes = dict.fromkeys(ROLES, 0.0)
    cost = cost_real = 0.0
    uncached = cached = compactions = 0
    # output tokens and generation ms of the worker steps
    speed = {"local": [0, 0], "cloud": [0, 0]}
    snap = snapshot if snapshot is not None else StatsSnapshot(manager, run_ids)
    runs = snap.expanded_runs
    for run in runs:
        role = run.get("role") or ""
        if role in minutes:
            minutes[role] += _minutes(run)
        value = float(run.get("cost_usd") or 0.0)
        cost += value
        if (run.get("provider") or "") != "local":
            cost_real += value
        side = "local" if (run.get("provider") or "") == "local" else "cloud"
        for entry in snap.events[run["run_id"]]:
            kind = entry.get("kind")
            if kind == "compact":
                compactions += 1
            elif kind == "step":
                uncached += int(entry.get("input_tokens") or 0)
                cached += int(entry.get("cache_read_tokens") or 0)
                if role == "worker" and entry.get(
                    "generation_ms"
                ):  # steps the proxy sent at once have no measured speed
                    speed[side][0] += int(entry.get("output_tokens") or 0)
                    speed[side][1] += int(entry.get("generation_ms") or 0)
    return {
        "runs": len(runs),
        "worker_hours": round(minutes["worker"] / 60, 2),
        "reviewer_minutes": round(minutes["reviewer"], 1),
        "architect_minutes": round(minutes["architect"], 1),
        "cost_estimate_usd": round(cost, 2),
        "cost_real_usd": round(cost_real, 2),
        "tok_per_s": _tok_per_s(
            speed["local"][0] + speed["cloud"][0], speed["local"][1] + speed["cloud"][1]
        ),
        "tok_per_s_local": _tok_per_s(*speed["local"]),
        "tok_per_s_cloud": _tok_per_s(*speed["cloud"]),
        "cache_ratio": round(cached / (cached + uncached), 3) if cached + uncached else 0.0,
        "compactions": compactions,
    }
