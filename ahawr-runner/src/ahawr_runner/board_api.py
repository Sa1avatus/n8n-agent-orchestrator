"""The mission board as HTTP routes (the dashboard's board tab, scriptable).

The store (``board.get_board_store``) owns the data and the version checks:
every mutation here takes an ``expected_version`` (the row's ``updatedAt`` as
read by the caller) and the store's optimistic lock raises
:class:`ConflictError` (HTTP 409) on a mismatch; every write is audited to
``board.changelog`` by the store itself.  ``board_plan`` holds the server-side
guards (the task status is re-derived from the event log, never taken from
the browser); ``board_ready`` the readiness checks, the start guard, the
rollback and the atomic mission creation; ``board_stats`` the mission/task
cards (reusing ``mission_stats.stats_for_runs``); ``board_think`` the
thinking-policy statistics.  The runner service supplies the run data the
stats need.

Dangerous actions (deleting a mission, stopping or disabling a running one)
need ``confirm=true``; everything else writes through the store's own audited
writes.  Connection errors never leak the DSN: the store's unavailable stub
reports ``status()`` and its reason carries no host/port.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from fastapi import APIRouter, Body, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse

from . import (
    board_dependencies,
    board_engine,
    board_order,
    board_plan,
    board_ready,
    board_run_mission,
    board_stats,
    board_think,
    engine_collector,
    engine_samples,
    features_config,
    mission_export,
    overrides_config,
    retrieval_config,
    roles_config,
    run_views,
    stats_figures,
    thinking_config,
)
from .board import (
    BoardStore,
    ConflictError,
    GuardError,
    InMemoryBoardStore,
    LiveState,
    Mission,
    QueueEntry,
    get_board_store,
    now,
)
from .board_common import _error, _on_conflict, _on_missing, _on_runtime, _on_value, _unavailable
from .board_lessons import InMemoryLessonStore, PgLessonStore
from .board_lessons_extract import build_candidate, decide, render_lessons_block, select_lessons
from .board_ops_redact import scrub
from .board_ops_store import OpsStore
from .board_ops_store_pg import UnavailableOpsStore, get_ops_store
from .board_pg import UnavailableBoardStore
from .board_plan import update_mission_config
from .board_ready import (
    MissionIdError,
    _clean_plan,
    create_mission,
    rollback,
    save_template,
    start_guard,
)
from .board_stats import (
    _STATS_CACHE,
    lesson_block_shown,
    lessons_stats,
    lessons_stats_overall,
)
from .config import RUN_TASK_LIST_PANEL_FLAG, RUNS_LIST_MAX_ROWS
from .engine_route import split_route
from .events import usage_from_steps
from .mission_stats import figure_record
from .qa import NIGHTLY_VERDICT_PATH
from .qa_runner import RUN_DIR_PREFIX, RUNS_DIR
from .runs import RunManager, RunnerError
from .provider_registry import cli_template_identity
from .task_list import TaskView
from .task_list_adapters import (
    TaskSourceResult,
    claude_task_rows,
    codex_task_rows,
    hermes_task_rows,
    opencode_task_rows,
)

if TYPE_CHECKING:
    # for the cast only: board_providers_api imports this module at run time
    from .board_providers_api import ProviderStore

__all__ = ["router", "add_board_routes", "start_engine_collector"]

logger = logging.getLogger(__name__)
_QA_SCREENSHOT_RE = re.compile(r"^qa-[0-9a-f]+/[A-Za-z0-9_.-]+\.png$")


# The mission card cache lives in board_stats.py as _STATS_CACHE and shares its
# expiry window with _SUMMARY_CACHE there (SUMMARY_TTL_LIVE while a mission runs,
# SUMMARY_TTL_FINISHED once it is finished): see the comment in board_stats.py.

# The per-task stats cache keyed by (mission_id, task_key), like the mission cache:
# the TTLs mirror SUMMARY_TTL_* in board_stats.py (live runs change per attempt,
# finished missions do not change their runs), and the cache is pruned on every
# write to stay bounded.
_TASK_STATS_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_TASK_STATS_LOCK = threading.Lock()
TASK_STATS_TTL_ACTIVE_SECONDS = 15.0  # a live task's figures move with its attempts
TASK_STATS_TTL_FINISHED_SECONDS = 21600.0  # 6 h: a finished mission's runs do not change
TASK_STATS_CACHE_MAX_ENTRIES = 300  # bound: prune drops expired entries, then the oldest

# Mission export limits: the flag of features_defaults.json that gates the two
# routes, the run list one document carries, and the size of the event pages the
# export builder walks per run.  The event walk itself is bounded by
# mission_export.MAX_EVENT_PAGES and mission_export.EVENT_PAGE_DELAY_SECONDS.
MISSION_EXPORT_FLAG = "mission_export"
EXPORT_RUNS_DEFAULT = 200  # runs of one mission in one export document
EXPORT_RUNS_MAX = 1000  # a mission with a longer history is answered with its newest runs
EXPORT_EVENT_PAGES_DEFAULT = 20  # pages of one run's event stream
EXPORT_EVENT_PAGE_SIZE = 100  # events per page of that stream


def _task_stats_ttl(store: BoardStore, state_key: str) -> float:
    """The cache TTL for one task: long once the mission is finished, short while it runs."""
    live = store.get_live_state(state_key)
    return (
        TASK_STATS_TTL_FINISHED_SECONDS
        if live is not None and live.status in ("completed", "failed")
        else TASK_STATS_TTL_ACTIVE_SECONDS
    )


def _task_stats_cache_put(key: tuple[str, str], payload: dict[str, Any]) -> None:
    """Store one successful task's figures, pruning expired and oldest entries to the cap."""
    now = time.monotonic()
    with _TASK_STATS_LOCK:
        _TASK_STATS_CACHE[key] = (now, payload)
        expired = [
            k for k, (stored_at, _) in _TASK_STATS_CACHE.items()
            if now - stored_at > TASK_STATS_TTL_FINISHED_SECONDS
        ]
        for k in expired:
            del _TASK_STATS_CACHE[k]
        overflow = len(_TASK_STATS_CACHE) - TASK_STATS_CACHE_MAX_ENTRIES
        if overflow > 0:
            for k, _ in sorted(_TASK_STATS_CACHE.items(), key=lambda item: item[1][0])[:overflow]:
                del _TASK_STATS_CACHE[k]

# The live-state fields that mark a mission as started; reset_run_state clears them (a mission with
# none of them and no update time counts as never run, see board.never_ran).
_RUN_MARK_FIELDS = (
    "updated_at",
    "task_index",
    "task_attempt",
    "worker_session_id",
    "worker_run_id",
    "worker_status",
    "reviewer_session_id",
    "reviewer_run_id",
    "reviewer_status",
    "architect_session_id",
    "architect_run_id",
    "architect_status",
)

async def _cancel_live_runs(request: Request, live: Any) -> list[str]:
    """Cancel the runs of the live state that still run, so a stopped mission stops working;
    an id of a finished or forgotten run is skipped. The task position stays."""
    manager = getattr(request.app.state, "manager", None)
    if manager is None:
        return []
    cancelled: list[str] = []
    for run_id in (live.worker_run_id, live.reviewer_run_id, live.architect_run_id):
        if not run_id or run_id in cancelled:
            continue
        try:
            run = manager.get(run_id)
            if run.get("status") in ("queued", "running"):
                await manager.cancel(run_id)
                cancelled.append(run_id)
        except RunnerError:
            continue
    return cancelled


def _feature_enabled(store: BoardStore, mission_id: str | None, feature: str) -> bool:
    """The state of one feature flag for a mission (the board's own when no mission
    is given): the stored JSON parsed by ``features_config``; an invalid stored JSON
    leaves every flag off."""
    mission_features = (
        (store.mission_config(mission_id) or {}).get("mission_features_json")
        if mission_id
        else None
    )
    features, errors = features_config.parse_features(
        (store.hermes_config() or {}).get("features_json"), mission_features
    )
    if errors:
        logger.warning(
            "feature flags for %s are invalid, every flag stays off: %s",
            mission_id or "the board",
            "; ".join(errors),
        )
    return bool(features and features[feature]["enabled"])


def _run_window(manager: RunManager, run_ids: list[str]) -> tuple[str, str] | None:
    """The time window the given runs cover: the earliest start and the latest
    finish (a run still going finishes now); None when no run has a start time."""
    moment = datetime.now(UTC).isoformat()
    starts: list[str] = []
    ends: list[str] = []
    for run_id in run_ids:
        run = figure_record(manager, run_id)
        if not run or not run.get("started_at"):
            continue
        starts.append(run["started_at"])
        ends.append(run.get("finished_at") or moment)
    if not starts:
        return None
    return min(starts), max(ends)


def _store_connection(store: Any) -> Any | None:
    """The database connection of a board store; an in-memory store has none.
    shortcut: the private ``_conn`` attribute; upgrade when a store exposes a
    connection accessor."""
    return getattr(store, "_conn", None)


def _engine_block(store: BoardStore, manager: RunManager, run_ids: list[str]) -> dict[str, Any]:
    """The engine figures of the window the runs cover (``engine_window_figures``);
    null with ``NO_SAMPLES_REASON`` when the window holds no samples, never zeros."""
    window = _run_window(manager, run_ids)
    conn = _store_connection(store)
    if window is None or conn is None:
        return {"engine": None, "engine_reason": engine_samples.NO_SAMPLES_REASON}
    figures = engine_samples.engine_window_figures(
        engine_samples.engine_window(conn, window[0], window[1])
    )
    if figures is None:
        return {"engine": None, "engine_reason": engine_samples.NO_SAMPLES_REASON}
    return {"engine": figures}


def _project_missions(store: BoardStore, project_key: str) -> list[Mission]:
    """The missions the stored project rules put under ``project_key``."""
    rules, _ = store.get_project_rules()
    return [
        mission
        for mission in store.list_missions()
        if board_stats._mission_project(mission.working_directory, rules)["key"] == project_key
    ]


def _project_exists(store: BoardStore, project_key: str) -> bool:
    """A project is known when a rule names it or a mission falls under its key."""
    rules, _ = store.get_project_rules()
    return (
        any(str(rule.get("name", "")) == project_key for rule in rules)
        or bool(_project_missions(store, project_key))
    )


def _project_run_ids(store: BoardStore, project_key: str) -> list[str]:
    """The run ids of every mission of the project (the window the project's engine
    block is sampled over)."""
    return sorted(
        {
            run_id
            for mission in _project_missions(store, project_key)
            for run_id in board_stats._mission_run_ids(store, mission.state_namespace)
        }
    )


STORE_RETRY_SECONDS = 5.0


def live_store(app: Any) -> BoardStore:
    """The board store of the app; an unavailable one is rebuilt at most once per
    ``STORE_RETRY_SECONDS``, so a database that starts after the dashboard is picked up
    without a restart (the first requests answer 503 meanwhile)."""
    store: BoardStore = app.state.board_store
    if _unavailable(store) is None:
        return store
    now = time.monotonic()
    if now - getattr(app.state, "board_store_tried", float("-inf")) < STORE_RETRY_SECONDS:
        return store
    app.state.board_store_tried = now
    app.state.board_store = get_board_store()
    return app.state.board_store  # type: ignore[no-any-return]


class LiveProviderStore:
    """The provider reads of the registry, through ``live_store``: a registry made while the
    database was still down (the runner and Postgres start together after a reboot) loads the
    database providers once the store is rebuilt, not only after a restart."""

    def __init__(self, app: Any) -> None:
        self._app = app

    def providers_updated_at(self) -> str:
        return live_store(self._app).providers_updated_at()

    def list_providers(self) -> list[dict[str, Any]]:
        return live_store(self._app).list_providers()


def _store_guard(request: Request) -> BoardStore:
    """The board store, with a 503 when it is unavailable (the runner's
    error shape, so a client sees one consistent envelope)."""
    store = live_store(request.app)
    refuse = _unavailable(store)
    if refuse is not None:
        raise RuntimeError(refuse["reason"])
    return store


_I18N_LANG_RE = re.compile(r"[a-z]{2,8}")


def _require_dashboard_header(request: Request) -> None:
    if request.headers.get("x-ahawr-dashboard") != "1":
        raise GuardError("missing X-AHAWR-Dashboard header")


def _role_provider_names(request: Request) -> set[str]:
    """What a role may name: the enabled provider rows, and the env blocks. The rows are read from
    the board because the dashboard app has no provider registry; env block keys are upper case,
    roles write them in lower case."""
    registry = getattr(request.app.state, "provider_registry", None)
    settings = request.app.state.settings
    profiles = registry.profiles() if registry else getattr(settings, "providers", {})
    rows = cast("ProviderStore", _store_guard(request)).list_providers()
    names = {str(row["name"]) for row in rows if row.get("enabled", True)}
    return names | set(profiles) | {str(key).lower() for key in profiles}


def _roles_text(request: Request, body: dict[str, Any]) -> str:
    text = body.get("roles_json", "")
    if not isinstance(text, str):
        raise ValueError("roles_json must be a string holding the JSON text")
    if not text.strip():
        return ""
    report = roles_config.validate_roles_json(text, _role_provider_names(request))
    if report.errors:
        raise ValueError("; ".join(report.errors))
    return text


def _make_lessons_store(store: BoardStore) -> InMemoryLessonStore | PgLessonStore:
    """The lessons table when the board runs on PostgreSQL (own connection, like the board store);
    the in-memory store otherwise, or when the table cannot be reached (logged)."""
    dsn = getattr(store, "_dsn", None)
    if not isinstance(dsn, str):
        return InMemoryLessonStore()
    try:
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=True, prepare_threshold=None)
        conn.execute("SET search_path TO board, public")
        conn.execute("SELECT 1 FROM board.lessons LIMIT 1")
    except Exception as exc:  # noqa: BLE001 - any connection or schema failure falls back, loudly
        logger.warning("lessons table not reachable, lessons stay in memory: %s", exc)
        return InMemoryLessonStore()
    return PgLessonStore(conn)


def _lessons_store(request: Request) -> InMemoryLessonStore | PgLessonStore:
    store: InMemoryLessonStore | PgLessonStore = request.app.state.lessons_store
    return store


def _lesson_text(body: dict[str, Any], key: str) -> str:
    text = body.get(key)
    if not isinstance(text, str):
        raise ValueError(f"{key} must be a string")
    return text


def _lesson_version(body: dict[str, Any]) -> str | None:
    version = body.get("expected_version")
    if version is None or isinstance(version, str):
        return version
    raise ValueError("expected_version must be a string or null")


def _lessons_int(body: dict[str, Any], key: str, minimum: int) -> int:
    value = body.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{key} must be a whole number of at least {minimum}")
    return value


def _lessons_texts(body: dict[str, Any], key: str) -> list[str]:
    value = body.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{key} must be a list of strings")
    return value


def _lessons_events(body: dict[str, Any]) -> list[dict[str, Any]]:
    value = body.get("events")
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError("events must be a list of event objects")
    return value


def _lessons_enabled(request: Request) -> bool:
    return _store_guard(request).hermes_config().get("lessons_enabled") is True


def _features_text(body: dict[str, Any], key: str) -> str:
    text = body.get(key, "")
    if not isinstance(text, str):
        raise ValueError(f"{key} must be a string holding the JSON text")
    return text


def _i18n_file(lang: str) -> dict[str, str]:
    return json.loads(Path(__file__).with_name(f"board_i18n_{lang}.json").read_text("utf-8"))


def _ensure_i18n_seed(request: Request, store: BoardStore) -> None:
    if getattr(request.app.state, "i18n_seeded", False):
        return
    store.seed_i18n({
        "languages": [{"code": "en", "name": "English"}, {"code": "ru", "name": "Русский"}],
        "strings": {"en": _i18n_file("en"), "ru": _i18n_file("ru")},
    })
    request.app.state.i18n_seeded = True


def _i18n_view(store: BoardStore) -> dict[str, Any]:
    data = store.list_i18n()
    if not any(lang["code"] == "en" for lang in data["languages"]):
        data["languages"].insert(0, {"code": "en", "name": "English", "enabled": True})
    # the shipped texts fill the keys the database does not have yet (a key added in a later release);
    # a text edited in the translation editor is in the database and wins
    shipped = [lang["code"] for lang in data["languages"] if (Path(__file__).with_name(f"board_i18n_{lang['code']}.json")).exists()]
    for code in ["en", *[c for c in shipped if c != "en"]]:
        table = data["strings"].setdefault(code, {})
        for key, text in _i18n_file(code).items():
            table.setdefault(key, text)
    return data


def _queue_version(store: BoardStore) -> str | None:
    """The queue's version: the in-memory store keeps one stamp for the whole
    queue; the Pg store has no queue version of its own, so ``None`` (the
    optimistic check is then off)."""
    version = getattr(store, "_queue_version", None)
    if callable(version):  # the Pg store computes it (a method), the in-memory store keeps a stamp
        version = version()
    return version or None


def _flag_off_answer() -> HTTPException:
    """The 404 a path nothing mounted produces.  The run routes raise it while
    ``run_mission_from_card`` is off (and while the board store cannot be read,
    since unreadable flags count as off), so the board behaves byte-for-byte as
    if the routes did not exist."""
    return HTTPException(status_code=404)


def _require_mission_on_board(store: BoardStore, mission_id: str) -> Mission:
    """The run routes' mission check: an empty path segment is a 400, a mission
    with no board row the same 404 envelope the other "not found" answers carry.
    The board row comes back so the caller does not fetch it a second time."""
    if not mission_id.strip():
        raise ValueError("mission id must not be empty")
    mission = store.get_mission(mission_id)
    if mission is None:
        raise KeyError(f"mission {mission_id!r} is not on the board")
    return mission


def _export_limit(body: dict[str, Any], key: str, default: int, minimum: int, maximum: int) -> int:
    """One bounded limit of the export body: the default when the key is absent,
    a 400 when it is not a whole number inside ``minimum``..``maximum``."""
    value = default if body.get(key) is None else body[key]
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{key} must be a whole number between {minimum} and {maximum}")
    return value


def _export_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """The live plan in the shape the export builder reads: the board's task edges are
    keyed ``dependencies``, the builder reads ``depends_on``; every other task field is
    carried as it is.  An empty plan answers with no tasks, not with an error."""
    raw_tasks = plan.get("tasks") or []
    if not isinstance(raw_tasks, list):
        raise ValueError("plan tasks must be a list")
    tasks = [
        {**task, "depends_on": task.get("depends_on") or task.get("dependencies")}
        for task in raw_tasks
        if isinstance(task, dict)
    ]
    return {"summary": plan.get("summary"), "tasks": tasks}


def _export_run_records(manager: Any, run_ids: list[str], max_runs: int) -> list[dict[str, Any]]:
    """The run records of a mission: the newest ``max_runs`` of its run ids.

    An id the live state or an event row carried with no run row is skipped.  The
    newest are those with the highest created_at, run_id breaking ties: the one key
    the export builder sorts the document by, so the same mission answers the same
    runs in the same order on every call."""
    records = [manager.store.get_run(run_id) for run_id in run_ids]
    found = [run for run in records if run]
    found.sort(
        key=lambda run: (str(run.get("created_at") or ""), str(run.get("run_id") or "")),
        reverse=True,
    )
    return found[:max_runs]


def _export_lineage(store: BoardStore, state_key: str) -> dict[str, dict[str, Any]]:
    """The lineage refs of the runs of one mission, read from the board's event log.

    The dispatcher stores no ``task_id``, ``attempt`` or ``parent_run`` with a run, but every
    event row of the board names the task, the attempt and the worker and reviewer run of it; a
    reviewer's parent is the worker run of the same row. The latest row naming a run wins."""
    refs: dict[str, dict[str, Any]] = {}
    for event in store.events(state_key):
        task_id = str(event.get("task_id") or "")
        raw_attempt = event.get("task_attempt")
        attempt = int(raw_attempt) if isinstance(raw_attempt, int | float) else None
        worker = str(event.get("worker_run_id") or "")
        reviewer = str(event.get("reviewer_run_id") or "")
        if worker.startswith("run_"):
            refs[worker] = {"task_id": task_id, "attempt": attempt}
        if reviewer.startswith("run_"):
            refs[reviewer] = {"task_id": task_id, "attempt": attempt,
                              "parent_run": worker if worker.startswith("run_") else ""}
    return refs


def _with_lineage(
    runs: list[dict[str, Any]], mission_id: str, refs: dict[str, dict[str, Any]], manager: Any
) -> list[dict[str, Any]]:
    """The run records with the refs the store did not keep: mission, task, attempt, parent run
    and the engine of the provider. A value the record already carries is never replaced."""
    enriched: list[dict[str, Any]] = []
    for run in runs:
        merged = dict(run)
        merged.setdefault("mission_id", mission_id)
        if not merged.get("mission_id"):
            merged["mission_id"] = mission_id
        for key, value in refs.get(str(run.get("run_id") or ""), {}).items():
            if value not in (None, "") and not merged.get(key):
                merged[key] = value
        if not merged.get("engine"):
            engine = _panel_engine(manager, str(run.get("provider") or ""))
            merged["engine"] = "opencode" if engine == "cli" else engine
        enriched.append(merged)
    return enriched


def _with_usage(runs: list[dict[str, Any]], manager: Any) -> list[dict[str, Any]]:
    """The run records with the token totals of their step events, as the run page shows them:
    the runner's run record carries no totals.  A record that has its own usage keeps it.
    The loop is bounded by ``runs`` (at most ``max_runs``)."""
    out: list[dict[str, Any]] = []
    for run in runs:
        details = run.get("details")
        has_usage = isinstance(details, dict) and details.get("usage")
        if has_usage or run.get("tokens"):
            out.append(run)
            continue
        usage = usage_from_steps(manager.events.read(str(run.get("run_id") or ""))[0])
        if usage:
            base = details if isinstance(details, dict) else {}
            run = {**run, "details": {**base, "usage": usage}}
        out.append(run)
    return out


def _export_event_fetcher(manager: Any) -> Callable[[str, int], dict[str, Any]]:
    """The page reader of one run's event stream, in the shape the export builder walks.

    shortcut: the local log read answers every entry after the cursor, so the page is
    sliced here; upgrade to a range read of the log once the stream is served
    paginated."""

    def fetch_page(run_id: str, cursor: int) -> dict[str, Any]:
        entries, _ = manager.events.read(run_id, after=cursor)
        page = entries[:EXPORT_EVENT_PAGE_SIZE]
        return {"events": page, "next": cursor + len(page)}

    return fetch_page


def _mission_export_document(
    store: BoardStore,
    manager: Any,
    mission: Mission,
    max_runs: int,
    max_event_pages: int,
) -> dict[str, Any]:
    """One mission's export document: the board row, the live plan, the newest
    ``max_runs`` run records and, when the pages are read, the event manifest.

    ``max_event_pages`` of 0 leaves the event streams unread (no fetcher), so the
    document carries no manifest; the walk of each stream is bounded by
    ``mission_export.MAX_EVENT_PAGES`` and delayed by its own seconds."""
    state_key = mission.state_namespace
    runs = _export_run_records(
        manager, board_stats._mission_run_ids(store, state_key), max_runs
    )
    runs = _with_lineage(runs, mission.mission_id, _export_lineage(store, state_key), manager)
    if max_event_pages:  # zero pages means no event stream is read at all
        runs = _with_usage(runs, manager)
    return mission_export.build_mission_export(
        mission.model_dump(),
        _export_plan(_live_plan(store, state_key)),
        runs,
        generated_at=now(),
        fetch_page=_export_event_fetcher(manager) if max_event_pages else None,
        max_event_pages=max_event_pages,
        event_delay_seconds=0.0,  # shortcut: the in-process log read needs no wait;
        # upgrade to mission_export.EVENT_PAGE_DELAY_SECONDS once pages come from a
        # remote source
    )


def _run_expected_version(body: dict[str, Any], store: BoardStore) -> str | None:
    """The queue version the body claims for the store's optimistic lock, or the
    current one when the body omits it; a stale stamp raises ``ConflictError`` (409)."""
    expected = body.pop("expected_version", _queue_version(store))
    if expected is not None and not isinstance(expected, str):
        raise ValueError("expected_version must be a string or null")
    return expected


def _ops_store_guard(request: Request) -> OpsStore:
    """The ops store the "run now" route needs for the "is a mission running"
    fact and the ``resume`` row.  ``board_ops_api`` keeps its store on the app,
    but the dashboard never mounts the ops routes, so the DSN factory is tried
    here too.  An unavailable store is rebuilt at most once per
    ``STORE_RETRY_SECONDS`` (the same bound as ``live_store``), so a database
    that starts after the dashboard is picked up without a restart; while it
    stays unreachable the answer is 503 with the store's own reason (no DSN)."""
    app = request.app
    store: OpsStore | None = getattr(app.state, "board_ops_store", None)
    if store is None:
        store = get_ops_store()
        app.state.board_ops_store = store
    if isinstance(store, UnavailableOpsStore):
        tried = time.monotonic()
        last = getattr(app.state, "board_ops_store_tried", float("-inf"))
        if tried - last >= STORE_RETRY_SECONDS:
            app.state.board_ops_store_tried = tried
            app.state.board_ops_store = store = get_ops_store()
    refuse = _unavailable(store)
    if refuse is not None:
        raise RuntimeError(refuse["reason"])
    return store


def _mission_statuses(store: BoardStore) -> dict[str, str]:
    """The Live State status of every mission by mission id ("" when it has no
    Live State row, which the dependency rule treats as an unmet dependency)."""
    return store.mission_status_map()


def _stored_dependencies(store: BoardStore, mission_id: str) -> list[str]:
    """The ``depends_on`` ids stored for one queue entry, read through the store verb
    that owns the column.

    shortcut: a store without that verb has no dependency column (the in-memory
    store), so it reports none; upgrade when ``QueueEntry`` carries the field."""
    getter = getattr(store, "list_dependencies", None)
    if getter is None:
        return []
    return list(getter(mission_id))


def _dependency_fields(verdict: board_dependencies.DependencyState) -> dict[str, Any]:
    """The answer keys of one verdict: the ids, the state and the reason."""
    return {
        "depends_on": verdict["depends_on"],
        "dependency_state": verdict["state"],
        "dependency_reason": verdict["reason"],
    }


def _queue_dependency_rows(
    store: BoardStore, entries: list[QueueEntry]
) -> list[dict[str, Any]]:
    """The queue rows with ``depends_on``, ``dependency_state`` and
    ``dependency_reason``, classified once by ``board_dependencies.classify_queue``
    (the rule lives only in that module)."""
    rows = [entry.model_dump() for entry in entries]
    depends_on = store.list_all_dependencies()
    raw_entries = [
        {"mission_id": row["mission_id"], "depends_on": depends_on.get(row["mission_id"], [])}
        for row in rows
    ]
    verdicts = board_dependencies.classify_queue(raw_entries, _mission_statuses(store))
    for row in rows:
        row.update(_dependency_fields(verdicts[row["mission_id"]]))
    return rows


def _add_summary_dependencies(store: BoardStore, missions: list[dict[str, Any]]) -> None:
    """Add the dependency keys to the queued missions of the summary: the kanban
    cards draw their "after:" line and state chip from them."""
    rows = {row["mission_id"]: row for row in _queue_dependency_rows(store, store.queue())}
    for mission in missions:
        row = rows.get(mission["mission_id"])
        if row is None:
            continue
        for key in ("depends_on", "dependency_state", "dependency_reason"):
            mission[key] = row[key]


def _mission_dependency_fields(store: BoardStore, mission_id: str) -> dict[str, Any]:
    """The dependency fields of one mission, by the same ``classify_queue`` rule."""
    verdict = board_dependencies.classify_queue(
        [{"mission_id": mission_id, "depends_on": _stored_dependencies(store, mission_id)}],
        _mission_statuses(store),
    )
    return _dependency_fields(verdict[mission_id])


#: The title of a mission's report task, the pattern the workflow's "Approved
#: Result" node matches when it builds the final report.
_REPORT_TASK_TITLE_RE = re.compile(r"^Mission report\b", re.IGNORECASE)


def _dependency_report_text(store: BoardStore, mission: Mission) -> str:
    """The last worker output logged for one mission's report task, "" when the
    mission has no report task or nothing was logged.

    The report is carried as data by the block builder: nothing here reads an
    instruction from it.  The rows are read newest-last because the event log is
    ordered oldest first and an attempt rewrites the output."""
    report_ids = {
        view.task_id
        for view in store.task_views(mission.state_namespace)
        if _REPORT_TASK_TITLE_RE.search(view.title)
    }
    if not report_ids:
        return ""
    outputs = [
        str(event.get("worker_output") or "")
        for event in store.events(mission.state_namespace)
        if str(event.get("task_id")) in report_ids and event.get("worker_output")
    ]
    return outputs[-1] if outputs else ""


def _dependency_context(store: BoardStore, mission_id: str) -> str:
    """The Architect dependency block of one mission, "" when it has no dependencies.

    Every value comes from stored rows: the name and the state of a dependency
    from the missions and Live State tables, its report from the event log, its
    plan summary from the plan column.  The text itself is built by
    ``board_dependencies.build_dependency_context``, which owns the limits.
    """
    mission = store.get_mission(mission_id)
    if mission is None:
        return ""
    dependencies = _stored_dependencies(store, mission_id)
    if not dependencies:
        return ""
    missions_by_id = {item.mission_id: item for item in store.list_missions()}
    live_by_key = {live.state_key: live for live in store.list_live_states()}
    # shortcut: the report of each dependency is read one by one; a single batch
    # read of the event log replaces this when a mission can name many dependencies.
    rows: list[dict[str, Any]] = []
    for dependency in dependencies:
        dep = missions_by_id.get(dependency)
        live = live_by_key.get(dep.state_namespace) if dep is not None else None
        plan = dict(live.plan or {}) if live is not None else {}
        rows.append(
            {
                "mission_id": dependency,
                "name": dep.name if dep is not None else "",
                "report": _dependency_report_text(store, dep) if dep is not None else "",
                "summary": str(plan.get("summary") or ""),
            }
        )
    return board_dependencies.build_dependency_context(
        {"depends_on": dependencies}, rows, _mission_statuses(store)
    )


def _dependency_problems(store: BoardStore, mission_id: str, dependencies: list[str]) -> list[str]:
    """The refusal messages for one proposed ``depends_on``, decided by the rule
    module against the current queue and the completed missions."""
    entries = store.queue()
    statuses = _mission_statuses(store)
    return board_dependencies.validate_dependencies(
        mission_id,
        dependencies,
        [entry.mission_id for entry in entries],
        [
            done_id
            for done_id, status in statuses.items()
            if status == board_dependencies.COMPLETED_STATE
        ],
        {
            entry.mission_id: _stored_dependencies(store, entry.mission_id)
            for entry in entries
        },
    )


def _queue_dependency_entries(store: BoardStore) -> list[dict[str, Any]]:
    """The queue entries in the shape the pure move rule reads: position, mission
    id and the stored ``depends_on``."""
    return [
        {
            "mission_id": entry.mission_id,
            "position": entry.position,
            "depends_on": _stored_dependencies(store, entry.mission_id),
        }
        for entry in store.queue()
    ]


_START_BODY = Body(default=None)  # FastAPI sentinel: the "Run now" body may be absent or empty


def _dependency_start_refusal(store: BoardStore, mission_id: str) -> JSONResponse | None:
    """The refusal for a start of a mission that still waits on or is blocked by a
    dependency, or ``None`` when every dependency is met."""
    fields = _mission_dependency_fields(store, mission_id)
    state = fields["dependency_state"]
    if state not in (board_dependencies.WAITING_STATE, board_dependencies.BLOCKED_STATE):
        return None
    return _refusal(
        403,
        "guard",
        f"mission {mission_id} is {state}: {fields['dependency_reason']}; pass run_anyway: true",
        blocked_by=fields["depends_on"],
        dependency_state=state,
    )


def _dependency_move(
    store: BoardStore,
    mission_id: str,
    target_position: int,
    move_dependents: bool,
    expected_version: str | None,
) -> dict[str, Any] | JSONResponse:
    """One queue move checked against the stored dependencies, applied through
    ``store.move_queue`` position by position.

    A refused move returns the guard envelope and touches nothing; a move that
    carries its dependents (``move_dependents``) lands the whole group as
    individual store moves, never a raw queue write.
    """
    entries = _queue_dependency_entries(store)
    statuses = _mission_statuses(store)
    problems = board_dependencies.find_move_problems(
        entries, target_position, mission_id, move_dependents, statuses
    )
    if problems:
        return _refusal(
            403,
            "guard",
            "; ".join(problems),
            blocked_by=board_dependencies.find_move_blockers(
                entries, target_position, mission_id, move_dependents, statuses
            ),
        )
    planned = board_dependencies.plan_move_order(
        entries, target_position, mission_id, move_dependents, statuses
    )
    current = [entry["mission_id"] for entry in entries]
    version = expected_version
    for position, wanted in enumerate(planned):  # bounded by the queue length
        if current[position] == wanted:
            continue
        from_position = current.index(wanted)
        store.move_queue(wanted, position, version)
        # shortcut: the later moves of one group use the store's own fresh stamp,
        # so the group does not conflict with its own first move; upgrade when the
        # routes carry a per-move expected_version
        version = _queue_version(store)
        current.pop(from_position)
        current.insert(position, wanted)
    queue = [entry.model_dump() for entry in store.queue()]
    return {"queue": queue, "version": _queue_version(store)}


def _write_dependencies(store: BoardStore, mission_id: str, dependencies: list[str]) -> None:
    """Write one validated ``depends_on`` through the store's own verb, which keeps
    the audit row and the queue version check."""
    setter = getattr(store, "set_dependencies", None)
    if setter is None:
        raise ValueError("the board store has no depends_on column to write dependencies into")
    # shortcut: the stamp passed is the store's own queue version, so a client that
    # sent a stale queue stamp is not refused here; pass the body's expected_version
    # when the queue save routes start carrying one
    setter(mission_id, dependencies, _queue_version(store))


def _dependency_queue_position(store: BoardStore, dependencies: list[str]) -> int | None:
    """The earliest queue position a newly created mission may take: one past the
    last queued entry it still waits on, so the queue runs the dependency before it.

    ``None`` when no dependency is queued (none given, or every dependency
    already completed), in which case the caller keeps the requested position."""
    position_by_id = {entry.mission_id: entry.position for entry in store.queue()}
    statuses = _mission_statuses(store)
    waiting_positions = [
        position_by_id[dependency]
        for dependency in dependencies
        if dependency in position_by_id
        and statuses.get(dependency, "") != board_dependencies.COMPLETED_STATE
    ]
    return max(waiting_positions) + 1 if waiting_positions else None


def _state_key_of(store: BoardStore, mission_id: str) -> str:
    mission = store.get_mission(mission_id)
    if mission is None:
        raise KeyError(f"mission {mission_id!r} not found")
    return mission.state_namespace


def _live_plan(store: BoardStore, state_key: str) -> dict[str, Any]:
    live = store.get_live_state(state_key)
    return dict(live.plan or {}) if live is not None else {}


def _plan_guard(store: BoardStore, mission_id: str) -> dict[str, Any]:
    """The board data a plan edit needs: the live row's status/position and
    the event log (the statuses are re-derived server-side)."""
    state_key = _state_key_of(store, mission_id)
    live = store.get_live_state(state_key)
    return {
        "state_key": state_key,
        "live_status": live.status if live is not None else None,
        "live_task_index": live.task_index if live is not None else None,
        "live_task_attempt": live.task_attempt if live is not None else None,
        "events": store.events(state_key),
        "stored_version": live.updated_at if live is not None else None,
    }


def _confirm_needed(running: bool, confirmed: bool, action: str) -> None:
    """Refuse a dangerous action on a running mission without confirm=true."""
    if running and not confirmed:
        raise GuardError(f"{action}: the mission is running; pass confirm=true")


def _refusal(status: int, code: str, reason: str, **fields: Any) -> JSONResponse:
    """A refused plan edit: the board error envelope plus the refusal details."""
    return JSONResponse(
        status_code=status,
        content={
            "status": "failed",
            "error": {"code": code, "message": reason},
            "code": code,
            "status_code": status,
            "reason": reason,
            **fields,
        },
    )


def _waiting_graph(plan: dict[str, Any], statuses: dict[str, str]) -> tuple[list[str], dict[str, list[str]]]:
    """The waiting task ids in plan order, and every task's dependency list."""
    waiting = [t["id"] for t in plan["tasks"] if statuses[t["id"]] == "waiting"]
    deps = {t["id"]: list(t.get("dependencies") or []) for t in plan["tasks"]}
    return waiting, deps


def _reordered_plan(
    plan: dict[str, Any], statuses: dict[str, str], order: list[str], deps: dict[str, list[str]]
) -> dict[str, Any]:
    """The plan with the waiting tasks in ``order`` (locked tasks keep their
    slots), renumbered like ``board_plan.move_task`` and with dependencies
    pointing at the new ids."""
    by_id = {t["id"]: t for t in plan["tasks"]}
    slots = iter(order)
    tasks = [by_id[next(slots)] if statuses[t["id"]] == "waiting" else t for t in plan["tasks"]]
    mapping = {t["id"]: f"T{i + 1:03d}" for i, t in enumerate(tasks)}
    return {
        **plan,
        "tasks": [
            {**t, "id": mapping[t["id"]], "dependencies": [mapping.get(d, d) for d in deps[t["id"]]]}
            for t in tasks
        ],
    }


def _stamp(value: Any) -> Any:
    """A timestamp as the store compares it (isoformat), not as the JSON
    encoder writes it (``Z``)."""
    return value.isoformat() if hasattr(value, "isoformat") else value


def _config_version(store: BoardStore, mission_id: str) -> str | None:
    """The mission-config row's version, from its ``updatedAt`` stamp."""
    if isinstance(store, InMemoryBoardStore):
        return store._mission_config_version.get(mission_id, None)
    config = store.mission_config(mission_id)
    return (config or {}).get("updated_at")


_UI_CHECK_KEYS = frozenset({"needed", "why", "scenario", "steps"})
_PLAN_QA_KEYS = frozenset({"needed", "reasons", "scenarios"})
_MAX_NEEDED_UI_CHECKS = 3


def _is_str_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _check_ui_check(label: str, check: Any) -> None:
    if not isinstance(check, dict) or set(check) != _UI_CHECK_KEYS:
        keys = sorted(_UI_CHECK_KEYS)
        raise ValueError(f"task {label}: ui_check must be an object with the keys {keys}")
    if not isinstance(check["needed"], bool):
        raise ValueError(f"task {label}: ui_check.needed must be true or false")
    if not isinstance(check["why"], str) or not isinstance(check["scenario"], str):
        raise ValueError(f"task {label}: ui_check.why and ui_check.scenario must be strings")
    if not _is_str_list(check["steps"]):
        raise ValueError(f"task {label}: ui_check.steps must be a list of strings")


def _check_plan_qa(qa: Any, needed_ui_checks: int) -> None:
    if not isinstance(qa, dict) or set(qa) != _PLAN_QA_KEYS:
        raise ValueError(f"qa must be an object with the keys {sorted(_PLAN_QA_KEYS)}")
    if not isinstance(qa["needed"], bool):
        raise ValueError("qa.needed must be true or false")
    if not _is_str_list(qa["reasons"]) or not _is_str_list(qa["scenarios"]):
        raise ValueError("qa.reasons and qa.scenarios must be lists of strings")
    if qa["needed"] and not needed_ui_checks:
        raise ValueError("qa.needed is true but no task has a needed ui_check")


def _check_plan(plan: Any) -> None:
    if not isinstance(plan, dict):
        return
    tasks = plan.get("tasks") or []
    if not isinstance(tasks, list):
        raise ValueError("plan tasks must be a list")
    needed = 0
    for index, task in enumerate(tasks):
        if isinstance(task, dict) and "ui_check" in task:
            _check_ui_check(str(task.get("id") or index + 1), task["ui_check"])
            if task["ui_check"]["needed"]:
                needed += 1
    if needed > _MAX_NEEDED_UI_CHECKS:
        raise ValueError(f"at most {_MAX_NEEDED_UI_CHECKS} tasks may carry a needed ui_check")
    if "qa" in plan:
        _check_plan_qa(plan["qa"], needed)


PROJECT_STATS_MAX_AGE_SECONDS = 1800.0
PROJECT_STATS_WARM_SECONDS = 300.0
_PROJECT_STATS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_PROJECT_STATS_LOCK = threading.Lock()


def _project_stats_payload(store: BoardStore, manager: Any, project: str) -> dict[str, Any]:
    figures = stats_figures.project_figures(manager, store, project)
    if _feature_enabled(store, None, "stats_engine_sampler"):
        figures.update(_engine_block(store, manager, _project_run_ids(store, project)))
    return figures


def _cached_project_stats(store: BoardStore, manager: Any, project: str) -> dict[str, Any]:
    """The project figures kept for ``PROJECT_STATS_MAX_AGE_SECONDS``: the full computation took
    240 s on the n8n project (2026-11-09), so the warm-up thread refreshes it and a request only
    computes when nothing fresh is stored (the lock keeps two requests from computing at once)."""
    with _PROJECT_STATS_LOCK:
        hit = _PROJECT_STATS_CACHE.get(project)
        if hit is not None and time.monotonic() - hit[0] < PROJECT_STATS_MAX_AGE_SECONDS:
            return hit[1]
        payload = _project_stats_payload(store, manager, project)
        _PROJECT_STATS_CACHE[project] = (time.monotonic(), payload)
        return payload


def _warm_project_stats(app: Any, stop: threading.Event) -> None:
    """Recomputes the figures of every project that has missions, every
    ``PROJECT_STATS_WARM_SECONDS``, while ``stats_popup`` is on."""
    while not stop.is_set():
        store = live_store(app)
        if _unavailable(store) is None and _feature_enabled(store, None, "stats_popup"):
            try:
                rules, _ = store.get_project_rules()
                keys = sorted(
                    {
                        board_stats._mission_project(m.working_directory, rules)["key"]
                        for m in store.list_missions()
                    }
                )
                for key in keys:
                    if stop.is_set():
                        break
                    payload = _project_stats_payload(store, app.state.manager, key)
                    with _PROJECT_STATS_LOCK:
                        _PROJECT_STATS_CACHE[key] = (time.monotonic(), payload)
            except Exception:
                logger.exception(
                    "project stats warm-up failed, retrying in %s s", PROJECT_STATS_WARM_SECONDS
                )
        stop.wait(PROJECT_STATS_WARM_SECONDS)


def start_project_stats_warm(app: Any) -> threading.Event:
    """Starts the project stats warm-up thread; setting the returned event stops it."""
    stop = threading.Event()
    threading.Thread(
        target=_warm_project_stats, args=(app, stop), name="project-stats-warm", daemon=True
    ).start()
    return stop


WARM_INTERVAL_SECONDS = 60.0


def _warm_summary(app: Any, stop: threading.Event) -> None:
    """Keeps the summary caches filled, so a board opened after a restart or a quiet hour does not
    wait for them: the task lists first (seconds), then the figures (they read the runner)."""
    while not stop.is_set():
        store = live_store(app)
        if _unavailable(store) is None:
            try:
                for mission in store.list_missions():
                    _cached_task_list(store, mission.state_namespace)
                    board_stats.cached_mission_figures(
                        app.state.manager, store, mission.state_namespace, mission.mission_id
                    )
            except Exception:
                logger.exception("summary warm-up failed, retrying in %s s", WARM_INTERVAL_SECONDS)
        stop.wait(WARM_INTERVAL_SECONDS)


def start_summary_warm(app: Any) -> threading.Event:
    """Starts the warm-up thread; setting the returned event stops it."""
    stop = threading.Event()
    worker = threading.Thread(
        target=_warm_summary, args=(app, stop), name="summary-warm", daemon=True
    )
    worker.start()
    return stop


def _run_engine_collector(collector: engine_collector.EngineCollector) -> None:
    """The collector loop in its own thread: it exits on the stop event or when
    the bounded database retries are spent; anything else is logged with reason."""
    try:
        collector.run()
    except Exception as exc:
        logger.error("engine collector stopped early: %s", exc)


def start_engine_collector(app: Any) -> threading.Event:
    """Starts the engine log snapshot collector when the stats_engine_sampler
    feature flag is on; setting the returned event stops it.

    With the flag off, no board store, no database behind it or a store whose
    connection is gone, nothing starts and the dashboard keeps serving."""
    stop = threading.Event()
    store = getattr(app.state, "board_store", None)
    if store is None or _unavailable(store) is not None:
        logger.info("engine collector not started: the board store is unavailable")
        return stop
    try:
        flag_on = _feature_enabled(store, None, "stats_engine_sampler")
    except Exception as exc:
        logger.warning("engine collector not started: feature flags unread: %s", exc)
        return stop
    if not flag_on:
        return stop
    conn = _store_connection(store)
    if conn is None:
        logger.info("engine collector not started: the board store has no database connection")
        return stop
    settings = engine_collector.CollectorSettings.from_env()
    collector = engine_collector.EngineCollector(settings, conn, stop_event=stop)
    worker = threading.Thread(
        target=_run_engine_collector,
        args=(collector,),
        name="engine-collector",
        daemon=True,
    )
    worker.start()
    logger.info(
        "engine collector started: polling %s every %s s",
        settings.log_path,
        settings.poll_seconds,
    )
    return stop


def add_board_routes(app: Any, settings: Any) -> None:
    """Attach the board routes to a runner app (``create_app``).

    The store is created from the DSN (``DASHBOARD_BOARD_PG_DSN``); without it
    the routes answer 503 with the store's own reason (no DSN leaked)."""
    # a store set before lifespan (the in-memory store in tests) is kept
    # instead of the DSN-driven one
    existing = getattr(app.state, "board_store", None)
    if existing is not None and not isinstance(existing, UnavailableBoardStore):
        store = existing
    else:
        store = get_board_store()
    app.state.board_store = store
    app.state.settings = settings
    if getattr(app.state, "lessons_store", None) is None:
        app.state.lessons_store = _make_lessons_store(store)

    # exception handlers must live on the FastAPI app (APIRouter has none)
    app.add_exception_handler(ConflictError, _on_conflict)
    app.add_exception_handler(GuardError, _on_guard)
    app.add_exception_handler(MissionIdError, _on_mission_id)
    app.add_exception_handler(KeyError, _on_missing)
    app.add_exception_handler(ValueError, _on_value)
    app.add_exception_handler(RuntimeError, _on_runtime)

    app.include_router(_build_router())


def _on_guard(_: Request, exc: GuardError) -> JSONResponse:
    return _error(exc, "guard", 403)


def _on_mission_id(_: Request, exc: MissionIdError) -> JSONResponse:
    return _error(exc, "bad_mission_id", 400)


_TASK_ID_RE = re.compile(r"^T[0-9]+[A-Z]*$")
#: A project key is a rule name or the last folder of a working directory: one
#: segment (no slash), no control characters, never empty.
_PROJECT_KEY_RE = re.compile(r"^[^/\x00-\x1f\x7f]+$")

#: The mission card's task status mapped to the summary's vocabulary.
_TASK_STATUS_MAP = {
    "waiting": "waiting",
    "running": "running",
    "review_pending": "running",
    "accepted": "accepted",
    "completed": "accepted",
    "not_accepted": "rejected",
    "failed": "rejected",
}


def _task_attempts(store: BoardStore, state_key: str) -> dict[str, int]:
    """The per-task attempt counts (the distinct ``task_attempt`` values of each
    task's event rows)."""
    seen: dict[str, set[int]] = {}
    for event in store.events(state_key):  # one read: the rows carry the whole run outputs
        if event.get("task_attempt") is not None:
            attempt = int(float(event["task_attempt"]))
            seen.setdefault(str(event.get("task_id")), set()).add(attempt)
    return {view.task_id: len(seen.get(view.task_id, ())) for view in store.task_views(state_key)}


# The hermes_config row (profile claude-code) holds the values a mission uses when its own config is empty;
# only these keys are shown on the board (the row also carries chat ids and URLs).
_DEFAULT_KEYS = (
    "architect_provider", "architect_model", "worker_provider", "worker_model", "reviewer_provider",
    "reviewer_model", "max_tasks", "max_attempts_per_task", "worker_think_policy", "worker_think_policy_from_task",
)


def _thinking_fields(row: dict[str, Any]) -> dict[str, Any]:
    flat = thinking_config.flatten(row.get("thinking_json"), row)
    return {
        key: value
        for key, value in flat.items()
        if value != thinking_config.DEFAULTS[key] or row.get(key) not in (None, "")
    }


def _config_defaults(store: BoardStore) -> dict[str, Any]:
    try:
        row = store.hermes_config() or {}
    except Exception:
        return {}
    try:
        roles = roles_config.parse_roles(row.get("roles_json"))
    except ValueError:
        roles = {}
    try:
        thinking = _thinking_fields(row)
    except ValueError:
        thinking = {}
    try:
        max_attempts = board_stats.configured_value(row, "max_attempts_per_task")
        engine = {"max_attempts_per_task": max_attempts}
    except ValueError:
        engine = {}
    flat = {**roles_config.flatten(roles, row), **thinking, **engine}
    out: dict[str, Any] = {}
    for key in _DEFAULT_KEYS:
        value = flat.get(key, row.get(key))
        if value in (None, ""):
            continue
        if isinstance(value, float) and value == int(value):
            value = int(value)
        elif isinstance(value, str) and value.endswith(".0") and value[:-2].lstrip("-").isdigit():
            value = value[:-2]
        out[key] = value
    return out


def _mission_task_list(
    store: BoardStore, state_key: str
) -> list[dict[str, Any]]:
    """The mission's tasks: id (parsed as T[0-9]+[A-Z]*), title, status
    (the mission card's status mapped to the summary's vocabulary, a retried
    accepted task is ``accepted_retry``), attempts and dependencies."""
    views = store.task_views(state_key)
    live = store.get_live_state(state_key)
    plan = live.plan if live is not None else None
    tasks = plan.get("tasks") if isinstance(plan, dict) else []
    tasks_by_id = {str(t.get("id") or ""): t for t in tasks or []}
    attempts_by_id = _task_attempts(store, state_key)
    result: list[dict[str, Any]] = []
    for view in views:
        task_id = view.task_id
        if not _TASK_ID_RE.match(task_id):
            continue
        deps = [d for d in tasks_by_id.get(task_id, {}).get("dependencies") or []]
        attempts = attempts_by_id.get(task_id, 0)
        status = _TASK_STATUS_MAP.get(view.status, view.status)
        if status == "accepted" and attempts > 1:
            status = "accepted_retry"
        result.append(
            {"id": task_id, "title": view.title, "status": status,
             "attempts": attempts, "deps": deps}
        )
    return result


_TASKLIST_CACHE: dict[str, tuple[float, list[dict[str, Any]], Any]] = {}


TASKLIST_FINISHED_SECONDS = 21600.0  # a finished mission's tasks do not change
TASKLIST_PENDING_SECONDS = 30.0
TASKLIST_LIVE_SECONDS = 5.0
_TASKLIST_REFRESHING: set[str] = set()
_TASKLIST_LOCK = threading.Lock()
_TASKLIST_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tasklist")


def _refresh_task_list(store: BoardStore, state_key: str) -> list[dict[str, Any]]:
    try:
        tasks = _mission_task_list(store, state_key)
        _TASKLIST_CACHE[state_key] = (time.monotonic(), tasks, store)
        return tasks
    finally:
        with _TASKLIST_LOCK:
            _TASKLIST_REFRESHING.discard(state_key)


def _cached_task_list(
    store: BoardStore,
    state_key: str,
    live_states: dict[str, LiveState] | None = None,
) -> list[dict[str, Any]]:
    """_mission_task_list for the summary: kept 6 h for a finished mission and 5 s for the
    others. An expired entry is answered at once and recomputed in the background, so only the
    very first read of a mission waits (reading the tasks of 176 missions took 24 s).
    ``live_states`` is the caller's Live State rows read once for every mission."""
    live = store.get_live_state(state_key) if live_states is None else live_states.get(state_key)
    if live is None:
        ttl = TASKLIST_PENDING_SECONDS
    elif live.status in ("completed", "failed"):
        ttl = TASKLIST_FINISHED_SECONDS
    else:
        ttl = TASKLIST_LIVE_SECONDS
    hit = _TASKLIST_CACHE.get(state_key)
    if hit is None or hit[2] is not store:
        with _TASKLIST_LOCK:
            _TASKLIST_REFRESHING.add(state_key)
        return _refresh_task_list(store, state_key)
    if time.monotonic() - hit[0] >= ttl:
        with _TASKLIST_LOCK:
            start = state_key not in _TASKLIST_REFRESHING
            _TASKLIST_REFRESHING.add(state_key)
        if start:
            _TASKLIST_POOL.submit(_refresh_task_list, store, state_key)
    return hit[1]


def _summary_projects(
    rules: list[dict[str, Any]], missions: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The projects: the stored rules (key, name, rule) plus the default
    project for missions with no matching rule; each project's ``mission_ids``
    are the missions whose project is it."""
    by_key: dict[str, dict[str, Any]] = {}
    for mission in missions:
        project = mission["project"]
        entry = by_key.setdefault(
            project["key"],
            {"key": project["key"], "name": project["name"],
             "rule": project["rule"], "mission_ids": []},
        )
        entry["mission_ids"].append(mission["mission_id"])
    # a stored rule's name is the project key; keep its rule and name
    for rule in rules:
        name = str(rule.get("name", ""))
        if name in by_key:
            by_key[name]["name"] = name
            by_key[name]["rule"] = rule.get("pattern")
    return [by_key[k] for k in sorted(by_key)]


def _read_qa_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("qa file %s unreadable: %s", path.name, type(exc).__name__)
        return None


def _qa_matches(scenarios: set[str]) -> list[tuple[float, dict[str, Any]]]:
    matches: list[tuple[float, dict[str, Any]]] = []
    if RUNS_DIR.is_dir():
        for path in RUNS_DIR.glob(f"{RUN_DIR_PREFIX}*/verdict.json"):
            verdict = _read_qa_json(path)
            if isinstance(verdict, dict) and verdict.get("scenario") in scenarios:
                matches.append((path.stat().st_mtime, verdict))
    if NIGHTLY_VERDICT_PATH.is_file():
        nightly = _read_qa_json(NIGHTLY_VERDICT_PATH)
        items: list[dict[str, Any]] = []
        if isinstance(nightly, dict):
            items = nightly.get("scenarios", [])
            if not isinstance(items, list):
                items = []
        elif isinstance(nightly, list):
            items = [item for item in nightly if isinstance(item, dict)]
        if items:
            mtime = NIGHTLY_VERDICT_PATH.stat().st_mtime
            matches.extend(
                (mtime, item) for item in items if item.get("scenario") in scenarios
            )
    return matches


def _qa_view(verdict: dict[str, Any]) -> dict[str, Any]:
    """The verdict with its text scrubbed again and its screenshots as links;
    only names matching the qa output layout become links."""
    failed_step = verdict.get("failed_step")
    shots = verdict.get("screenshots") or []
    links = [
        {"name": shot, "url": f"/api/board/qa/screenshots/{shot}"}
        for shot in shots
        if isinstance(shot, str) and _QA_SCREENSHOT_RE.match(shot)
    ]
    return {
        "scenario": scrub(str(verdict.get("scenario", ""))),
        "verdict": str(verdict.get("verdict", "")),
        "layer": str(verdict.get("layer", "")) if verdict.get("layer") else None,
        "blocked_reason": _scrubbed_or_none(verdict.get("blocked_reason")),
        "failed_step": failed_step if isinstance(failed_step, int) else None,
        "failed_reason": scrub(str(verdict.get("failed_reason") or "")),
        "reason": _scrubbed_or_none(verdict.get("reason")),
        "console_errors": _scrubbed_list(verdict.get("console_errors")),
        "network_errors": _scrubbed_list(verdict.get("network_errors")),
        "screenshots": links,
    }


def _scrubbed_or_none(value: object) -> str | None:
    return None if value is None else scrub(str(value))


def _scrubbed_list(value: object) -> list[str]:
    items = value if isinstance(value, list) else []
    return [scrub(str(item)) for item in items]


def status(request: Request) -> dict[str, Any] | JSONResponse:
    store = live_store(request.app)
    refuse = _unavailable(store)
    if refuse is not None:
        return JSONResponse(status_code=503, content=refuse)
    return {"status": "ok"}


#: the long texts of a mission: most of the list's size, and the board lists do not show them
_BRIEF_OMITTED_FIELDS = {"objective", "rules", "acceptance_criteria"}


def list_missions(request: Request, brief: bool = False) -> dict[str, Any]:
    store = _store_guard(request)
    omitted = _BRIEF_OMITTED_FIELDS if brief else None
    return {
        "groups": store.mission_groups(),
        "missions": [m.model_dump(exclude=omitted) for m in store.list_missions()],
    }


def get_mission(request: Request, mission_id: str) -> dict[str, Any]:
    store = _store_guard(request)
    mission = store.get_mission(mission_id)
    if mission is None:
        raise KeyError(f"mission {mission_id!r} not found")
    live = store.get_live_state(mission.state_namespace)
    answer: dict[str, Any] = {
        "mission": mission.model_dump(),
        "live_state": live.model_dump() if live is not None else None,
        "task_views": [v.model_dump() for v in store.task_views(mission.state_namespace)],
        "config": store.mission_config(mission_id),
        "defaults": _config_defaults(store),
        "task_overrides": store.task_overrides(mission_id),
    }
    if _feature_enabled(store, mission_id, "mission_dependencies"):
        answer.update(_mission_dependency_fields(store, mission_id))
        context = _dependency_context(store, mission_id)
        if context:
            answer["dependency_context"] = context
    return answer


def mission_qa(request: Request, mission_id: str) -> dict[str, Any]:
    store = _store_guard(request)
    plan_qa = _live_plan(store, _state_key_of(store, mission_id)).get("qa")
    scenarios = set(plan_qa.get("scenarios") or []) if isinstance(plan_qa, dict) else set()
    matches = _qa_matches(scenarios) if scenarios else []
    if not matches:
        return {"verdict": None, "verdicts": []}
    latest = max(matches, key=lambda match: match[0])[1]
    verdicts = [_qa_view(item) for _, item in sorted(matches, key=lambda match: match[0])]
    return {"verdict": _qa_view(latest), "verdicts": verdicts}


def qa_screenshot(run_name: str, file_name: str) -> FileResponse:
    if not _QA_SCREENSHOT_RE.match(f"{run_name}/{file_name}"):
        raise KeyError(f"screenshot {file_name!r} not found")
    path = (RUNS_DIR / run_name / file_name).resolve()
    if not path.is_relative_to(RUNS_DIR.resolve()) or not path.is_file():
        raise KeyError(f"screenshot {file_name!r} not found")
    return FileResponse(path, media_type="image/png")


_CREATE_FIELD_KEYS = ("name", "rules", "acceptance_criteria", "retrieval_corpora", "working_directory")
INHERIT_SETTINGS_KEY = "inherit_settings_from"


def _inherited_settings(store: BoardStore, body: dict[str, Any]) -> dict[str, Any]:
    """The settings a new mission (a part of a split) takes from the mission named
    in ``inherit_settings_from``: its ``overrides_json`` (roles, features, retrieval),
    its config row (hints, ``mission_features_json``) and the attempts of its queue
    entry.  Empty when the key is absent; a missing parent is refused."""
    parent_id = str(body.get(INHERIT_SETTINGS_KEY) or "").strip()
    if not parent_id:
        return {}
    parent = store.get_mission(parent_id)
    if parent is None:
        raise KeyError(f"mission {parent_id!r} not found")
    entry = next((e for e in store.queue() if e.mission_id == parent_id), None)
    return {
        "overrides_json": parent.overrides_json,
        "config": dict(store.mission_config(parent_id) or {}),
        "attempts_per_task": entry.attempts_per_task if entry else None,
    }


_SPLIT_PART_ID = re.compile(r"^(?P<head>.+)-p\d+$")


def _part_started(live: Any) -> bool:
    """A part counts as started when a run, a session, a task position or a status other than
    "active" is recorded; the update time is not used (a new row carries one)."""
    marks = (
        live.worker_run_id, live.worker_session_id, live.reviewer_run_id, live.architect_run_id,
        live.task_index,
    )
    return live.status not in (None, "active") or any(m not in (None, "") for m in marks)


def _refresh_split_part(store: BoardStore, body: dict[str, Any]) -> dict[str, Any] | None:
    """A split plan sent again names a part that already exists (the head was planned a second
    time): a part that has not started takes the new objective and plan, a started part is kept as
    it is. Returns None when the body is not a part of an existing split head, so the normal
    creation (and its refusal of a taken id) runs."""
    mission_id = str(body.get("mission_id", ""))
    found = _SPLIT_PART_ID.match(mission_id)
    existing = store.get_mission(mission_id) if found else None
    if (
        found is None
        or existing is None
        or body.get("source_mission_id")
        or body.get("template_name")
        or store.get_mission(found.group("head")) is None
    ):
        return None
    live = store.get_live_state(existing.state_namespace)
    if live is not None and _part_started(live):
        return {"mission_id": mission_id, "existing": True, "refreshed": False}
    if body.get("objective"):
        store.update_mission(
            mission_id, existing.updated_at, who=body.get("who", ""), objective=body["objective"]
        )
    if body.get("plan"):
        store.upsert_live_state(
            existing.state_namespace,
            live.updated_at if live is not None else None,
            plan=_clean_plan(body["plan"]),
            status="active",
            who=body.get("who", ""),
        )
    return {"mission_id": mission_id, "existing": True, "refreshed": True}



def create(request: Request, body: dict[str, Any]) -> dict[str, Any]:
    """Create a mission (copy of a source, from a template, or the fields a
    splitting mission sends for its parts).

    With the ``mission_dependencies`` flag on the body's ``depends_on`` (or the
    source's, for a copy) is validated before anything is written: an unknown
    id or a cycle is refused with 400 and nothing is created.  A new mission
    that waits on a not-yet-completed dependency is placed in the queue
    directly after its last such dependency: a sent ``position`` is kept when
    it is already at or after that spot, and moved up when it is before it.
    With the flag off the body's ``depends_on`` is dropped like any unknown
    field and the position stays as sent."""
    store = _store_guard(request)
    _check_plan(body.get("plan"))
    again = _refresh_split_part(store, body)
    if again is not None:
        return again
    mission_id = body.get("mission_id", "")
    position = body.get("position")
    dependencies: list[str] | None = None
    dependency_flag = _feature_enabled(store, mission_id, "mission_dependencies")
    if dependency_flag:
        if "depends_on" in body:
            dependencies = board_dependencies.build_dependencies(body["depends_on"])
        elif body.get("source_mission_id"):
            # a copy keeps the dependencies its source has
            dependencies = _stored_dependencies(store, body["source_mission_id"])
        if dependencies is not None:
            problems = _dependency_problems(store, mission_id, dependencies)
            if problems:
                raise ValueError("; ".join(problems))
            if dependencies:
                after = _dependency_queue_position(store, dependencies)
                if after is not None and (position is None or position < after):
                    position = after
    inherited = _inherited_settings(store, body)
    overrides_text = inherited.get("overrides_json") or ""
    if overrides_text:
        errors = overrides_config.validate(overrides_text)
        if errors:
            raise ValueError("; ".join(errors))
    fields = {k: body[k] for k in _CREATE_FIELD_KEYS if k in body}
    if inherited.get("config"):
        fields["config"] = inherited["config"]
    answer = create_mission(
        store,
        mission_id,
        source_mission_id=body.get("source_mission_id"),
        template_name=body.get("template_name"),
        objective=body.get("objective", ""),
        plan=body.get("plan"),
        position=position,
        queue_note=body.get("queue_note"),
        who=body.get("who", ""),
        fields=fields,
        overrides_json=overrides_text,
        attempts_per_task=inherited.get("attempts_per_task"),
    )
    if dependencies:
        _write_dependencies(store, mission_id, dependencies)
    if dependency_flag:
        answer.update(_mission_dependency_fields(store, mission_id))
    return answer


def update_mission(request: Request, mission_id: str, body: dict[str, Any]) -> dict[str, Any]:
    store = _store_guard(request)
    mission = store.get_mission(mission_id)
    if mission is None:
        raise KeyError(f"mission {mission_id!r} not found")
    expected = body.pop("expected_version", mission.updated_at)
    fields = {k: v for k, v in body.items() if k not in ("who", "mission_id")}
    if not fields:
        raise ValueError("no fields to update")
    dependency_flag = _feature_enabled(store, mission_id, "mission_dependencies")
    proposed_dependencies: list[str] | None = None
    if dependency_flag and "depends_on" in fields:
        proposed_dependencies = board_dependencies.build_dependencies(fields.pop("depends_on"))
        problems = _dependency_problems(store, mission_id, proposed_dependencies)
        if problems:
            raise ValueError("; ".join(problems))
    if "overrides_json" in fields:
        text = _features_text(fields, "overrides_json")
        errors = overrides_config.validate(text)
        if errors:
            raise ValueError("; ".join(errors))
        fields["overrides_json"] = text
    updated = (
        store.update_mission(mission_id, expected, who=body.get("who", ""), **fields)
        if fields
        else mission
    )
    if proposed_dependencies is not None:
        _write_dependencies(store, mission_id, proposed_dependencies)
    answer = {"mission": updated.model_dump()}
    if dependency_flag:
        answer.update(_mission_dependency_fields(store, mission_id))
    return answer


def delete_mission(request: Request, mission_id: str,
                   confirm: bool = Query(False)) -> dict[str, Any]:
    """Delete a mission's row, its Live State row and its queue entry.

    Deleting a mission that is running needs ``confirm=true``; a
    disabled mission is always deletable.  Only the in-memory store
    supports deletion (the Pg store has no delete API)."""
    store = _store_guard(request)
    if not isinstance(store, InMemoryBoardStore):
        raise ValueError("deleting a mission is only supported by the in-memory store")
    mission = store.get_mission(mission_id)
    if mission is None:
        raise KeyError(f"mission {mission_id!r} not found")
    running = mission.mission_id in {m.mission_id for m in store.running_missions()}
    _confirm_needed(running, confirm, "deleting a running mission")
    with store._lock:
        store._audit(
            "mission delete",
            before=mission.model_dump(),
            after=None,
            mission_id=mission_id,
        )
        store._missions.pop(mission_id, None)
        store._live.pop(mission.state_namespace, None)
        store._queue.pop(mission_id, None)
        if mission_id in store._queue_order:
            store._queue_order.remove(mission_id)
        store._queue_audit("mission delete", [dict(e.model_dump()) for e in store.queue()])
        store._mission_config.pop(mission_id, None)
        store._mission_config_version.pop(mission_id, None)
    return {"deleted": mission_id}


#: the columns of a live state or an event-log row that name a run
_RUN_ID_FIELDS = ("worker_run_id", "reviewer_run_id", "architect_run_id")
#: seconds a run-to-mission answer is reused: the whole event log is read to build it
RUN_MISSIONS_TTL_SECONDS = 30
_RUN_MISSIONS_CACHE: dict[int, tuple[float, dict[str, dict[str, str]]]] = {}


def _run_missions(store: BoardStore) -> dict[str, dict[str, str]]:
    """``{run_id: {mission_id, name}}`` for every run named by a live state or an event-log row."""
    cached = _RUN_MISSIONS_CACHE.get(id(store))
    if cached is not None and time.monotonic() - cached[0] < RUN_MISSIONS_TTL_SECONDS:
        return cached[1]
    found: dict[str, dict[str, str]] = {}
    by_key = {m.state_namespace: m for m in store.list_missions()}

    def note(state_key: str, row: dict[str, Any]) -> None:
        mission = by_key.get(state_key)
        if mission is None:
            return
        for field in _RUN_ID_FIELDS:
            run_id = str(row.get(field) or "")
            if run_id.startswith("run_"):
                found[run_id] = {"mission_id": mission.mission_id, "name": mission.name}

    for row in store.run_id_rows():
        note(str(row.get("state_key") or ""), row)
    _RUN_MISSIONS_CACHE.clear()  # one entry per store: a replaced store must not pile up
    _RUN_MISSIONS_CACHE[id(store)] = (time.monotonic(), found)
    return found


# ------------------------------------------------------------------ run task-list panel
#: The engines whose adapter answers with a TaskSourceResult (docs/task-list-panel.md
#: section 4).  Claude is not in the table: its task records are the task tools in the
#: same event entries, so a run whose log carries none is the empty state of section 5,
#: not the unsupported one.
_PANEL_ADAPTERS: dict[str, Callable[..., TaskSourceResult]] = {
    "codex": codex_task_rows,
    "hermes": hermes_task_rows,
    "cli": opencode_task_rows,  # provider_registry.py:50 names the OpenCode engine "cli"
}

#: engine names the panel knows under another spelling: ``run_views.source_of`` calls the
#: Claude engine "claude-code", and an engine no adapter knows is the default Claude
#: engine (config.py:211-212), so a name here is never left unresolved.
_PANEL_ENGINE_ALIASES: dict[str, str] = {"claude-code": "claude", "opencode": "cli"}

#: a run in one of these statuses is still going, so a panel with no rows yet is loading
_PANEL_LIVE_STATUSES: frozenset[str] = frozenset({"queued", "running"})

#: statuses that count in neither the progress nor the total (docs/task-list-panel.md
#: section 2), so they reach neither ``completed_count`` nor ``total_count``.
_PANEL_UNCOUNTED_STATUSES: frozenset[str] = frozenset({"cancelled", "deleted"})

#: a run in one of these statuses is finished: its task rows cannot change any more, so
#: the panel answers the saved final payload and the browser stops re-fetching it.
_PANEL_FINAL_STATUSES: frozenset[str] = frozenset(
    {"completed", "failed", "interrupted", "cancelled"}
)

#: the payload saved for every finished run, keyed by run id and checked against the
#: manager that read it (the panel must never show a payload from a detached manager).
#: At most PANEL_FINAL_CACHE_MAX_RUNS finished runs are kept; the cache is dropped whole
#: when it fills, a shortcut acceptable because a finished payload never changes.
_PANEL_FINAL_CACHE: dict[str, tuple[Any, dict[str, Any]]] = {}
PANEL_FINAL_CACHE_MAX_RUNS = 400  # finished run payloads held in memory


def _panel_engine(manager: Any, provider: str) -> str:
    """The adapter engine of one run's provider (docs/task-list-panel.md section 4).

    The provider row's own ``engine`` when the manager can read the registry, otherwise
    the provider name; a name no adapter knows is the default engine, the one every
    provider config falls back to."""
    # a run of "server@engine" (strata@opencode) names its engine itself
    engine = split_route(provider)[1]
    profile_fn = getattr(manager, "provider_profile", None)
    if not engine and callable(profile_fn):
        profile = profile_fn(provider)
        engine = str(getattr(profile, "engine", "") or "").strip().lower()
    # a manager that cannot read the registry (the dashboard container) still knows a provider
    # named after a cli template (opencode, opencodestrata) by its name, the way the runner does
    if not engine:
        engine = cli_template_identity({"name": provider})
    name = engine or (provider or "").strip().lower()
    name = _PANEL_ENGINE_ALIASES.get(name, name)
    return name if name in _PANEL_ADAPTERS else "claude"


def _panel_source(manager: Any, run: dict[str, Any]) -> TaskSourceResult:
    """The task rows one run reports, read from the run's own event entries.

    A failing read or a malformed artifact raises: the caller answers with the error
    state, never with an empty list (docs/task-list-panel.md section 5).  Nothing here
    writes: the run row and the event log are only read."""
    run_id = str(run.get("run_id") or "")
    provider = str(run.get("provider") or "")
    engine = _panel_engine(manager, provider)
    entries, _ = manager.events.read(run_id)
    if engine == "claude":
        return TaskSourceResult(
            state="supported",
            rows=claude_task_rows(entries, run_id=run_id, provider=provider, engine=engine),
        )
    adapter = _PANEL_ADAPTERS.get(engine)
    if adapter is None:
        return TaskSourceResult(state="unsupported", rows=[])
    return adapter(entries, run_id=run_id, provider=provider, engine=engine)


def _panel_task_entities(rows: list[TaskView]) -> list[TaskView]:
    """The distinct task entities the counters are derived from.

    One entity per provider task id, the row reported last for that id winning, so a
    task the provider named twice reaches the counters once and never as a flat row per
    event.  A row with no task id is a tool call or a tool result the provider never
    resolved into a task: it is an entity only when it carries a status the mapping
    table named; with an ``unknown`` status the source confirmed no distinct task, so
    the row is not an entity at all (docs/task-list-panel.md section 2)."""
    confirmed: dict[str, TaskView] = {}
    unresolved: list[TaskView] = []
    for row in rows:
        if row.task_id:
            confirmed[row.task_id] = row
        elif row.status != "unknown":
            unresolved.append(row)
    return list(confirmed.values()) + unresolved


def _run_task_list_payload(manager: Any, run: dict[str, Any]) -> dict[str, Any]:
    """The panel answer for one run, in exactly one of the four states of
    docs/task-list-panel.md section 5, in the precedence order error > unsupported >
    empty; ``loading`` only while the run is still going with no rows yet.

    The payload's ``tasks`` are those reconciled entities themselves
    (``_panel_task_entities``), one row per provider task id, and
    ``completed_count`` and ``total_count`` count the very same set: a task reported
    twice reaches the rows and the counters once, never as one flat row per event
    (section 2).  ``unknown`` enters the total only when the source confirmed a
    distinct task, and ``unknown`` is never completed.  Every state answers carry the
    ``run_id`` and ``session_id`` they were read for, so the panel can tell a payload of
    another run apart from its own (run and session isolation, docs section 5)."""
    run_id = str(run.get("run_id") or "")
    provider = str(run.get("provider") or "")
    engine = _panel_engine(manager, provider)
    session_id = str(run.get("session_id") or run.get("claude_session_id") or "")
    final = run.get("status") in _PANEL_FINAL_STATUSES
    try:
        source = _panel_source(manager, run)
    except (RunnerError, OSError, ValueError) as exc:
        logger.warning("run task list for run %s could not be read: %s", run_id, exc)
        return {"run_id": run_id, "session_id": session_id,
                "provider": provider, "engine": engine,
                "state": "error", "final": final, "error": str(exc)}
    if source.state == "unsupported" and run.get("status") not in _PANEL_LIVE_STATUSES:
        # section 5: an unsupported source shows no rows and no totals; a live run may still
        # write its first list, so it is loading
        return {"run_id": run_id, "session_id": session_id,
                "provider": provider, "engine": engine,
                "state": "unsupported", "final": final,
                "message": f"task list not supported by {engine}"}
    rows = source.rows
    if not rows and run.get("status") in _PANEL_LIVE_STATUSES:
        return {"run_id": run_id, "session_id": session_id,
                "provider": provider, "engine": engine,
                "state": "loading", "final": final,
                "message": "waiting for task events"}
    entities = _panel_task_entities(rows)
    return {"run_id": run_id, "session_id": session_id,
            "provider": provider, "engine": engine,
            "state": "empty" if not rows else "ready", "final": final,
            "message": "" if rows else f"no tasks reported by {provider}",
            "tasks": [entity.model_dump() for entity in entities],
            "completed_count": sum(1 for entity in entities
                                   if entity.status == "completed"),
            "total_count": sum(1 for entity in entities
                               if entity.status not in _PANEL_UNCOUNTED_STATUSES)}


def _register_status_and_missions_routes(router: APIRouter) -> None:
    """Register the first group of the board router: the status and the
    missions routes (routes 1-8 of the router).

    The handlers are the module-level helpers above, so this stays short: the
    call order below is the registration order, with ``/missions/create``
    ahead of ``/missions/{mission_id}`` so Starlette matches the literal path.
    """
    # ------------------------------------------------------------------ status
    router.get("/status", response_model=None)(status)

    # ------------------------------------------------------------------ missions
    router.get("/missions")(list_missions)
    router.get("/missions/{mission_id}")(get_mission)
    router.get("/missions/{mission_id}/qa")(mission_qa)
    router.get("/qa/screenshots/{run_name}/{file_name}")(qa_screenshot)
    router.post("/missions/create")(create)
    router.post("/missions/{mission_id}")(update_mission)
    router.delete("/missions/{mission_id}")(delete_mission)


def _filter_option_values(values: Iterable[str]) -> list[str]:
    """Distinct non-empty values sorted: unknown values stay verbatim, no whitelist
    is applied here, so a value the registry or roles_json never knew still reaches the UI."""
    return sorted({str(value).strip() for value in values if str(value or "").strip()})


def _filter_options(store: BoardStore, manager: RunManager, registry: Any) -> dict[str, Any]:
    """The distinct values for the board run filters: sources, providers, roles, statuses.

    Providers come from the registry's merged profiles plus the provider names stored in
    the run records; sources come from the run records alone: the ``source`` the runner
    stored in the summary, else ``run_views.source_of`` (a remote run manager has no
    provider profiles).
    The two lists stay separate: a provider name never lands in ``sources`` and an engine
    name never lands in ``providers``. Roles come from the stored ``roles_json`` and the
    roles the runs used; statuses from the stored run status values."""
    runs = manager.store.list_runs(RUNS_LIST_MAX_ROWS)
    providers = set(registry.profiles()) if registry is not None else set()
    providers.update(str(run.get("provider") or "") for run in runs)
    sources = {
        str(run.get("source") or "") or run_views.source_of(run.get("provider"), manager)
        for run in runs
    }
    roles = set(roles_config.parse_roles(store.hermes_config().get("roles_json")))
    roles.update(str(run.get("role") or "") for run in runs)
    return {
        "sources": _filter_option_values(sources),
        "providers": _filter_option_values(providers),
        "roles": _filter_option_values(roles),
        "statuses": _filter_option_values(str(run.get("status") or "") for run in runs),
    }


def _build_router() -> APIRouter:
    """The mission board as an APIRouter under ``/api/board``.

    The module-level ``router`` is this object, importable on its own:
    ``router = _build_router()``.  The store (``app.state.board_store``) owns
    the data and the version checks; every mutation here is audited by the
    store to ``board.changelog``."""
    router = APIRouter(prefix="/api/board", tags=["board"])

    # ------------------------------------------------------------------ status and missions
    _register_status_and_missions_routes(router)

    # ------------------------------------------------------------------ filter options
    @router.get("/filter-options")
    def filter_options(request: Request) -> dict[str, Any]:
        """The values the board run filters offer: sources, providers, roles, statuses.

        A store that is unavailable or a run manager that is not mounted answers 503 with
        the runner's error envelope (``{"status": "failed", "error": {...}}``), never with
        an empty success."""
        store = _store_guard(request)
        registry = getattr(request.app.state, "provider_registry", None)
        manager = getattr(request.app.state, "manager", None)
        if manager is None or getattr(manager, "store", None) is None:
            raise RuntimeError("filter-options: the run manager with its run store is not mounted")
        return _filter_options(store, manager, registry)

    # ------------------------------------------------------------------ live state
    @router.get("/live-states")
    def list_live_states(request: Request) -> dict[str, Any]:
        store = _store_guard(request)
        return {"live_states": [s.model_dump() for s in store.list_live_states()]}

    @router.get("/run-missions")
    def run_missions(request: Request) -> dict[str, Any]:
        """The mission of every run the board knows: the run ids of the live states and of the
        whole event log, so a run keeps its mission tag after the mission moved on."""
        return {"runs": _run_missions(_store_guard(request))}

    @router.get("/live-states/{state_key}")
    def get_live_state(request: Request, state_key: str) -> dict[str, Any]:
        store = _store_guard(request)
        live = store.get_live_state(state_key)
        if live is None:
            raise KeyError(f"live state {state_key!r} not found")
        return {"live_state": live.model_dump()}

    @router.post("/live-states/{state_key}")
    def upsert_live_state(request: Request, state_key: str, body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        live = store.get_live_state(state_key)
        expected = body.pop("expected_version", live.updated_at if live is not None else None)
        fields = {k: v for k, v in body.items() if k not in ("who", "state_key")}
        if not fields:
            raise ValueError("no fields to update")
        _check_plan(fields.get("plan"))
        updated = store.upsert_live_state(state_key, expected, who=body.get("who", ""), **fields)
        return {"live_state": updated.model_dump()}

    # ------------------------------------------------------------------ plan / tasks
    @router.get("/missions/{mission_id}/plan")
    def get_plan(request: Request, mission_id: str) -> dict[str, Any]:
        store = _store_guard(request)
        data = _plan_guard(store, mission_id)
        live = store.get_live_state(data["state_key"])
        answer: dict[str, Any] = {
            "plan": live.plan if live is not None and live.plan else None,
            "version": data["stored_version"],
            "tasks": [v.model_dump() for v in store.task_views(data["state_key"])],
        }
        if _feature_enabled(store, mission_id, "mission_dependencies"):
            context = _dependency_context(store, mission_id)
            if context:
                answer["dependency_context"] = context
        return answer

    @router.post("/missions/{mission_id}/tasks/reorder")
    def reorder_tasks(request: Request, mission_id: str, body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        data = _plan_guard(store, mission_id)
        expected = body.pop("expected_version", data["stored_version"])
        try:
            board_plan._check_version(expected, data["stored_version"])
        except ConflictError as exc:
            return _refusal(409, "conflict", str(exc))
        plan = board_plan._normalize_plan(_live_plan(store, data["state_key"]))
        statuses = board_plan._statuses(
            plan, data["live_status"], data["live_task_index"], data["live_task_attempt"], data["events"]
        )
        waiting, deps = _waiting_graph(plan, statuses)
        order = body.get("order")
        if not isinstance(order, list) or not all(isinstance(i, str) for i in order):
            raise ValueError("order must be a list of task ids")
        unknown = [i for i in order if i not in deps]
        if unknown:
            raise ValueError(f"unknown task id(s): {unknown}")
        locked = [i for i in order if i not in waiting]
        if locked:
            return _refusal(403, "guard", "a locked task would move", locked=locked)
        if sorted(order) != sorted(waiting):
            raise ValueError("order must list every waiting task exactly once")
        broken = board_order.violations(order, deps)
        if broken:
            return _refusal(403, "guard", "the order breaks a dependency", broken=broken)
        new_plan = _reordered_plan(plan, statuses, order, deps)
        try:
            store.upsert_live_state(data["state_key"], expected, plan=new_plan, who=body.get("who", ""))
        except ConflictError as exc:
            return _refusal(409, "conflict", str(exc))
        return {
            "plan": new_plan,
            "changelog": board_plan._changelog("task reorder", new_plan, order=order),
            "running_warning": data["live_status"] == "active",
        }

    @router.post("/missions/{mission_id}/tasks/{task_key}/dependencies")
    def task_dependencies(request: Request, mission_id: str, task_key: str,
                          body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        data = _plan_guard(store, mission_id)
        expected = body.pop("expected_version", data["stored_version"])
        try:
            board_plan._check_version(expected, data["stored_version"])
        except ConflictError as exc:
            return _refusal(409, "conflict", str(exc))
        plan = board_plan._normalize_plan(_live_plan(store, data["state_key"]))
        statuses = board_plan._statuses(
            plan, data["live_status"], data["live_task_index"], data["live_task_attempt"], data["events"]
        )
        waiting, deps = _waiting_graph(plan, statuses)
        action = body.get("action")
        dependency = body.get("dependency")
        if not isinstance(dependency, str) or task_key not in deps or dependency not in deps:
            raise ValueError(f"unknown task {task_key!r} or dependency {dependency!r}")
        if task_key not in waiting:
            return _refusal(403, "guard", "a locked task cannot change its dependencies", locked=[task_key])
        if action == "add":
            closing = board_order.would_cycle(deps, task_key, dependency)
            if closing:
                return _refusal(422, "cycle", "the dependency closes a cycle", closing_pair=closing)
            if dependency not in deps[task_key]:
                deps[task_key].append(dependency)
        elif action == "remove":
            deps[task_key] = [d for d in deps[task_key] if d != dependency]
        else:
            raise ValueError("action must be add or remove")
        order = board_order.repair_order(waiting, deps)
        new_plan = _reordered_plan(plan, statuses, order, deps)
        try:
            store.upsert_live_state(data["state_key"], expected, plan=new_plan, who=body.get("who", ""))
        except ConflictError as exc:
            return _refusal(409, "conflict", str(exc))
        return {
            "plan": new_plan,
            "changelog": board_plan._changelog(
                f"task dependency {action}", new_plan, task_key=task_key, dependency=dependency
            ),
            "running_warning": data["live_status"] == "active",
        }

    @router.post("/missions/{mission_id}/tasks/{task_key}")
    def update_task(request: Request, mission_id: str, task_key: str, body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        data = _plan_guard(store, mission_id)
        expected = body.pop("expected_version", data["stored_version"])
        fields = {k: v for k, v in body.items() if k not in ("who",)}
        # normalize the requested key the same way the renumbering does: a key
        # like "T1" names the task at that plan position (the stored plan's
        # ids are the renumbered keys)
        plan = _live_plan(store, data["state_key"])
        tasks = plan.get("tasks") or []
        try:
            index = int(task_key[1:]) - 1
        except ValueError:
            index = None
        if index is not None and 0 <= index < len(tasks):
            task_key = tasks[index].get("id") or f"T{index + 1:03d}"
        plan, payload = board_plan.update_task(
            plan,
            expected,
            data["stored_version"],
            task_key,
            data["live_status"],
            data["live_task_index"],
            data["live_task_attempt"],
            events=data["events"],
            **fields,
        )
        store.upsert_live_state(data["state_key"], None, plan=plan, who=body.get("who", ""))
        return {"plan": plan, "changelog": payload}

    @router.post("/missions/{mission_id}/tasks")
    def add_task(request: Request, mission_id: str, body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        data = _plan_guard(store, mission_id)
        expected = body.pop("expected_version", data["stored_version"])
        plan, payload = board_plan.add_task(
            _live_plan(store, data["state_key"]),
            expected,
            data["stored_version"],
            body.get("title", ""),
            body.get("objective", ""),
            body.get("acceptance_criteria"),
            body.get("after_key"),
            data["live_status"],
            data["live_task_index"],
        )
        store.upsert_live_state(data["state_key"], None, plan=plan, who=body.get("who", ""))
        return {"plan": plan, "changelog": payload}

    @router.delete("/missions/{mission_id}/tasks/{task_key}")
    def delete_task(request: Request, mission_id: str, task_key: str,
                    confirm: bool = Query(False)) -> dict[str, Any]:
        store = _store_guard(request)
        data = _plan_guard(store, mission_id)
        live = store.get_live_state(data["state_key"])
        running = live is not None and live.status == "active"
        _confirm_needed(running, confirm, "deleting a task of a running mission")
        plan, payload = board_plan.delete_task(
            _live_plan(store, data["state_key"]),
            data["stored_version"],
            data["stored_version"],
            task_key,
            data["live_status"],
            data["live_task_index"],
        )
        store.upsert_live_state(data["state_key"], None, plan=plan, who="api")
        return {"plan": plan, "changelog": payload}

    @router.post("/missions/{mission_id}/tasks/{task_key}/move")
    def move_task(request: Request, mission_id: str, task_key: str, body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        data = _plan_guard(store, mission_id)
        expected = body.pop("expected_version", data["stored_version"])
        plan, payload = board_plan.move_task(
            _live_plan(store, data["state_key"]),
            expected,
            data["stored_version"],
            task_key,
            int(body.get("to_position", -1)),
            data["live_status"],
            data["live_task_index"],
        )
        store.upsert_live_state(data["state_key"], None, plan=plan, who=body.get("who", ""))
        return {"plan": plan, "changelog": payload}

    @router.post("/missions/{mission_id}/tasks/{task_key}/duplicate")
    def duplicate_task(request: Request, mission_id: str, task_key: str,
                       body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        data = _plan_guard(store, mission_id)
        expected = body.pop("expected_version", data["stored_version"])
        plan, payload = board_plan.duplicate_task(
            _live_plan(store, data["state_key"]),
            expected,
            data["stored_version"],
            task_key,
            body.get("after_key"),
            data["live_status"],
            data["live_task_index"],
        )
        store.upsert_live_state(data["state_key"], None, plan=plan, who=body.get("who", ""))
        return {"plan": plan, "changelog": payload}

    @router.post("/missions/{mission_id}/tasks/{task_key}/hint")
    def set_hint(request: Request, mission_id: str, task_key: str,
                body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        data = _plan_guard(store, mission_id)
        expected = body.pop("expected_version", data["stored_version"])
        hint = body.get("hint")
        plan, payload = board_plan.set_task_hint(
            _live_plan(store, data["state_key"]),
            expected,
            data["stored_version"],
            task_key,
            hint,
            data["live_status"],
            data["live_task_index"],
            data["live_task_attempt"],
            events=data["events"],
        )
        overrides = store.task_overrides(mission_id)
        row = next((o for o in overrides if o.get("task_key") == task_key), None)
        store.set_task_override(
            mission_id, task_key, hint, body.get("extra"),
            expected_version=row.get("updated_at") if row is not None else None,
            who=body.get("who", ""),
        )
        return {"plan": plan, "override": payload.get("override")}

    @router.post("/missions/{mission_id}/tasks/{task_key}/retry")
    def retry_task(request: Request, mission_id: str, task_key: str,
                   body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        data = _plan_guard(store, mission_id)
        expected = body.pop("expected_version", data["stored_version"])
        plan, payload = board_plan.request_retry(
            _live_plan(store, data["state_key"]),
            expected,
            data["stored_version"],
            task_key,
            data["live_status"],
            data["live_task_index"],
            data["live_task_attempt"],
            events=data["events"],
        )
        live = store.get_live_state(data["state_key"])
        store.upsert_live_state(
            data["state_key"],
            live.updated_at if live is not None else None,
            task_attempt=payload["live_state"]["task_attempt"],
            who=body.get("who", ""),
        )
        return {"plan": plan, "changelog": payload}

    # ------------------------------------------------------------------ readiness / start / stop
    @router.get("/missions/{mission_id}/readiness")
    async def readiness(request: Request, mission_id: str,
                        host_visible: bool = Query(True),
                        preflight_max_age_seconds: float = Query(3600.0)) -> dict[str, Any]:
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        return await board_ready.collect_readiness(
            store, mission, request.app.state.settings,
            host_visible=host_visible,
            preflight_max_age_seconds=preflight_max_age_seconds,
        )

    # response_model=None keeps FastAPI from building a model from the
    # dict-or-JSONResponse return type of the dependency guard
    @router.post("/missions/{mission_id}/start", response_model=None)
    async def start(
        request: Request,
        mission_id: str,
        confirmed: bool = Query(False),
        body: dict[str, Any] | None = _START_BODY,
    ) -> dict[str, Any] | JSONResponse:
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        if (
            _feature_enabled(store, None, "mission_dependencies")
            and not (body or {}).get("run_anyway")
        ):
            refusal = _dependency_start_refusal(store, mission_id)
            if refusal is not None:
                return refusal
        # the start decision uses the mission's full readiness (the same
        # checks the /readiness endpoint reports): any error item blocks
        # the start unless the caller confirms it.
        summary = await board_ready.collect_readiness(store, mission, request.app.state.settings)
        return start_guard(summary, confirmed=confirmed)

    @router.post("/missions/{mission_id}/stop")
    async def stop(
        request: Request, mission_id: str, confirm: bool = Query(False)
    ) -> dict[str, Any]:
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        live = store.get_live_state(mission.state_namespace)
        if live is None:
            raise KeyError(f"mission {mission_id!r} has no live state")
        running = live.status == "active"
        _confirm_needed(running, confirm, "stopping a running mission")
        # no version check: the operator's stop must land even when the row changed meanwhile
        store.upsert_live_state(mission.state_namespace, None, status="stopped", who="api")
        cancelled = await _cancel_live_runs(request, live)
        return {"mission_id": mission_id, "status": "stopped", "cancelled_runs": cancelled}

    @router.post("/missions/{mission_id}/reset-run-state")
    def reset_run_state(
        request: Request, mission_id: str, confirm: bool = Query(False)
    ) -> dict[str, Any]:
        """Clear the marks of an old run (run ids, sessions, task position, update time) so a
        mission stuck as "running" is waiting again; the saved plan stays. Needs confirm."""
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        live = store.get_live_state(mission.state_namespace)
        if live is None:
            raise KeyError(f"mission {mission_id!r} has no live state")
        _confirm_needed(True, confirm, "resetting the run state of a mission")
        cleared = dict.fromkeys(_RUN_MARK_FIELDS)
        store.upsert_live_state(
            mission.state_namespace, None, status="active", who="api", **cleared
        )
        return {"mission_id": mission_id, "status": "active", "cleared": sorted(cleared)}

    @router.post("/missions/{mission_id}/disable")
    def disable(request: Request, mission_id: str, confirm: bool = Query(False)) -> dict[str, Any]:
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        running = mission.mission_id in {m.mission_id for m in store.running_missions()}
        _confirm_needed(running, confirm, "disabling a running mission")
        store.update_mission(mission_id, mission.updated_at, enabled=False)
        return {"mission_id": mission_id, "enabled": False}

    @router.post("/missions/{mission_id}/enable")
    def enable(request: Request, mission_id: str) -> dict[str, Any]:
        """Take a disabled mission out of the Disabled column: the mission row and its queue entry are enabled."""
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        store.update_mission(mission_id, mission.updated_at, enabled=True)
        entries = store.queue()
        if any(e.mission_id == mission_id and not e.enabled for e in entries):
            store.set_queue(
                [e.model_copy(update={"enabled": True}) if e.mission_id == mission_id else e for e in entries],
                _queue_version(store),
            )
        return {"mission_id": mission_id, "enabled": True}

    # ------------------------------------------------------------------ run from the card
    # Both routes are mounted always: with ``run_mission_from_card`` off they
    # answer exactly like a path nothing mounted (``_flag_off_answer``), so the
    # board behaves byte-for-byte as before the routes existed.
    @router.post("/missions/{mission_id}/run-next", response_model=None)
    def run_next_from_card(
        request: Request, mission_id: str, body: dict[str, Any]
    ) -> dict[str, Any] | JSONResponse:
        """Send the mission to the front of the queue (``board_run_mission.run_next``)."""
        store = live_store(request.app)
        if _unavailable(store) is not None or not _feature_enabled(
            store, mission_id, "run_mission_from_card"
        ):
            raise _flag_off_answer()
        _require_dashboard_header(request)
        _require_mission_on_board(store, mission_id)
        expected = _run_expected_version(body, store)
        queue = board_run_mission.run_next(store, mission_id, expected)
        return {"queue": [e.model_dump() for e in queue], "version": _queue_version(store)}

    @router.post("/missions/{mission_id}/run-now", response_model=None)
    def run_now_from_card(
        request: Request, mission_id: str, body: dict[str, Any]
    ) -> dict[str, Any] | JSONResponse:
        """Front-of-queue move plus the queue wake (``board_run_mission.run_now``);
        the "is something running now" fact and the ``resume`` row come from the
        ops store, so an unreachable ops store answers 503."""
        store = live_store(request.app)
        if _unavailable(store) is not None or not _feature_enabled(
            store, mission_id, "run_mission_from_card"
        ):
            raise _flag_off_answer()
        _require_dashboard_header(request)
        _require_mission_on_board(store, mission_id)
        expected = _run_expected_version(body, store)
        result = board_run_mission.run_now(
            store, mission_id, _ops_store_guard(request), expected
        )
        return {
            **result,
            "queue": [e.model_dump() for e in store.queue()],
            "version": _queue_version(store),
        }

    # ------------------------------------------------------------------ mission export
    # Both routes are mounted always: with ``mission_export`` off they answer exactly
    # like a path nothing mounted (``_flag_off_answer``), so the board behaves
    # byte-for-byte as before the routes existed.  They read only: no run, no plan,
    # no queue position and no changelog row is touched, and the single-run export
    # routes of the dashboard (``/api/runs/{run_id}/export``) stay untouched.
    @router.get("/missions/{mission_id}/export", response_model=None)
    def mission_export_get(
        request: Request,
        mission_id: str,
        max_runs: int = Query(EXPORT_RUNS_DEFAULT, ge=1, le=EXPORT_RUNS_MAX),
        max_event_pages: int = Query(
            EXPORT_EVENT_PAGES_DEFAULT, ge=0, le=mission_export.MAX_EVENT_PAGES
        ),
    ) -> dict[str, Any]:
        """One mission as one JSON document: the board row, the live plan, its run
        records (newest ``max_runs`` of them) and, when the event pages are read, the
        manifest of each run's stream."""
        store = _store_guard(request)
        if not _feature_enabled(store, mission_id, MISSION_EXPORT_FLAG):
            raise _flag_off_answer()
        _require_dashboard_header(request)
        mission = _require_mission_on_board(store, mission_id)
        manager = getattr(request.app.state, "manager", None)
        if manager is None or getattr(manager, "store", None) is None:
            raise RuntimeError("no run manager is attached to the dashboard")
        return _mission_export_document(store, manager, mission, max_runs, max_event_pages)

    @router.post("/missions/{mission_id}/export", response_model=None)
    def mission_export_post(
        request: Request, mission_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        """The same document, with the limits of the body: ``max_runs`` and
        ``max_event_pages`` (0 leaves the event streams unread)."""
        store = _store_guard(request)
        if not _feature_enabled(store, mission_id, MISSION_EXPORT_FLAG):
            raise _flag_off_answer()
        _require_dashboard_header(request)
        mission = _require_mission_on_board(store, mission_id)
        max_runs = _export_limit(body, "max_runs", EXPORT_RUNS_DEFAULT, 1, EXPORT_RUNS_MAX)
        max_event_pages = _export_limit(
            body,
            "max_event_pages",
            EXPORT_EVENT_PAGES_DEFAULT,
            0,
            mission_export.MAX_EVENT_PAGES,
        )
        manager = getattr(request.app.state, "manager", None)
        if manager is None or getattr(manager, "store", None) is None:
            raise RuntimeError("no run manager is attached to the dashboard")
        return _mission_export_document(store, manager, mission, max_runs, max_event_pages)

    # ------------------------------------------------------------------ rollback
    @router.post("/changelog/{changelog_id}/rollback")
    def rollback_entry(request: Request, changelog_id: int, who: str = Query("")) -> dict[str, Any]:
        store = _store_guard(request)
        return rollback(store, changelog_id, who=who)

    # ------------------------------------------------------------------ templates
    @router.get("/templates")
    def list_templates(request: Request) -> dict[str, Any]:
        store = _store_guard(request)
        return {"templates": store.templates()}

    @router.post("/templates/{name}")
    def save_template_route(request: Request, name: str,
                           mission_id: str = Body(..., embed=True),
                           who: str = Body("", embed=True)) -> dict[str, Any]:
        store = _store_guard(request)
        template = save_template(store, mission_id, name, who=who)
        return {"template": template}

    @router.delete("/templates/{name}")
    def delete_template(request: Request, name: str) -> dict[str, Any]:
        store = _store_guard(request)
        if not any(t.get("name") == name for t in store.templates()):
            raise KeyError(f"template {name!r} not found")
        store.remove_template(name, expected_version=None)
        return {"deleted": name}

    # ------------------------------------------------------------------ queue
    @router.get("/queue")
    def get_queue(request: Request) -> dict[str, Any]:
        store = _store_guard(request)
        entries = store.queue()
        if _feature_enabled(store, None, "mission_dependencies"):
            queue = _queue_dependency_rows(store, entries)
        else:
            queue = [entry.model_dump() for entry in entries]
        return {"queue": queue, "version": _queue_version(store)}

    @router.post("/queue")
    def set_queue(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        expected = body.pop("expected_version", _queue_version(store))
        entries = [QueueEntry(**e) for e in body.get("entries", [])]
        updated = store.set_queue(entries, expected)
        return {"queue": [e.model_dump() for e in updated], "version": _queue_version(store)}

    @router.post("/queue/add")
    def add_queue(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        expected = body.pop("expected_version", _queue_version(store))
        updated = store.add_queue(
            body.get("mission_id", ""),
            expected,
            position=body.get("position"),
            enabled=body.get("enabled", True),
            attempts_per_task=body.get("attempts_per_task"),
            retry_failed=body.get("retry_failed", False),
            note=body.get("note"),
        )
        return {"queue": [e.model_dump() for e in updated], "version": _queue_version(store)}

    @router.delete("/queue/{mission_id}")
    def remove_queue(request: Request, mission_id: str, confirm: bool = Query(False)) -> dict[str, Any]:
        store = _store_guard(request)
        expected = _queue_version(store)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        running = mission.mission_id in {m.mission_id for m in store.running_missions()}
        _confirm_needed(running, confirm, "removing a running mission from the queue")
        updated = store.remove_queue(mission_id, expected, confirmed=confirm)
        return {"queue": [e.model_dump() for e in updated], "version": _queue_version(store)}

    @router.post("/queue/move", response_model=None)
    def move_queue(request: Request, body: dict[str, Any]) -> dict[str, Any] | JSONResponse:
        store = _store_guard(request)
        expected = body.pop("expected_version", _queue_version(store))
        if not _feature_enabled(store, None, "mission_dependencies"):
            updated = store.move_queue(
                body.get("mission_id", ""), int(body.get("to_position", -1)), expected
            )
            return {"queue": [e.model_dump() for e in updated], "version": _queue_version(store)}
        return _dependency_move(
            store,
            body.get("mission_id", ""),
            int(body.get("to_position", -1)),
            bool(body.get("move_dependents")),
            expected,
        )

    @router.post("/queue/set-enabled")
    def set_queue_enabled(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        expected = body.pop("expected_version", _queue_version(store))
        mission_id = body.get("mission_id", "")
        if not mission_id:
            raise ValueError("mission_id is required")
        updated = store.set_queue(
            [
                e.model_copy()
                if e.mission_id != mission_id
                else e.model_copy(update={"enabled": bool(body.get("enabled", True))})
                for e in store.queue()
            ],
            expected,
        )
        return {"queue": [e.model_dump() for e in updated], "version": _queue_version(store)}

    @router.post("/queue/reorder")
    def reorder_queue(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        """Replace the queue order by mission id (ids keep their stored
        fields; unknown ids are refused)."""
        store = _store_guard(request)
        expected = body.pop("expected_version", _queue_version(store))
        ids = body.get("mission_ids", [])
        if not isinstance(ids, list) or not ids:
            raise ValueError("mission_ids must be a non-empty list")
        by_id = {e.mission_id: e for e in store.queue()}
        if not set(ids) <= set(by_id):
            raise ValueError(f"unknown mission id(s): {sorted(set(ids) - set(by_id))}")
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate mission id(s)")
        updated = store.set_queue([by_id[i] for i in ids], expected)
        return {"queue": [e.model_dump() for e in updated], "version": _queue_version(store)}

    @router.post("/queue/first", response_model=None)
    def first_queue(request: Request, body: dict[str, Any]) -> dict[str, Any] | JSONResponse:
        store = _store_guard(request)
        expected = body.pop("expected_version", _queue_version(store))
        mission_id = body.get("mission_id", "")
        if not _feature_enabled(store, None, "mission_dependencies"):
            updated = store.move_queue(mission_id, 0, expected)
            return {"queue": [e.model_dump() for e in updated], "version": _queue_version(store)}
        if bool(body.get("run_anyway")):
            # run_anyway: the operator asked to start it despite its dependencies, so
            # the position move goes through as it does with the flag off
            updated = store.move_queue(mission_id, 0, expected)
            return {"queue": [e.model_dump() for e in updated], "version": _queue_version(store)}
        refusal = _dependency_start_refusal(store, mission_id)
        if refusal is not None:
            return refusal
        return _dependency_move(
            store, mission_id, 0, bool(body.get("move_dependents")), expected
        )

    @router.post("/queue/last", response_model=None)
    def last_queue(request: Request, body: dict[str, Any]) -> dict[str, Any] | JSONResponse:
        store = _store_guard(request)
        expected = body.pop("expected_version", _queue_version(store))
        # the store clamps positions to [0, n-1], so "last" is n-1, not -1
        n = len(store.queue())
        if not _feature_enabled(store, None, "mission_dependencies"):
            updated = store.move_queue(body.get("mission_id", ""), n - 1, expected)
            return {"queue": [e.model_dump() for e in updated], "version": _queue_version(store)}
        return _dependency_move(
            store, body.get("mission_id", ""), n - 1, bool(body.get("move_dependents")), expected
        )

    @router.post("/queue/retry-not-completed")
    def retry_not_completed(request: Request) -> dict[str, Any]:
        """Re-enable every queued mission whose state is not ``completed``;
        the queue order and version stay untouched."""
        store = _store_guard(request)
        groups = store.mission_groups()
        ids = groups["not_completed"] + groups["stopped"] + groups["queued"]
        if not ids:
            return {"queue": [e.model_dump() for e in store.queue()],
                    "version": _queue_version(store), "changed": []}
        expected = _queue_version(store)
        updated = store.set_queue(
            [
                e.model_copy()
                if e.mission_id not in ids
                else e.model_copy(update={"enabled": True})
                for e in store.queue()
            ],
            expected,
        )
        return {"queue": [e.model_dump() for e in updated],
                "version": _queue_version(store), "changed": sorted(ids)}

    # ------------------------------------------------------------------ config / flags / preflight
    @router.get("/missions/{mission_id}/config")
    def get_config(request: Request, mission_id: str) -> dict[str, Any]:
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        return {
            "config": store.mission_config(mission_id),
            "version": _config_version(store, mission_id),
        }

    @router.post("/missions/{mission_id}/config")
    def update_config(request: Request, mission_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Edit the mission config (``expected_version`` optimistic lock).

        ``dry_run=true`` previews the diff without writing: the store and the
        changelog stay untouched; a stale version still answers 409."""
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        running = mission.mission_id in {m.mission_id for m in store.running_missions()}
        config = store.mission_config(mission_id) or {}
        expected = body.pop("expected_version", None)
        fields = {k: v for k, v in body.items() if k not in ("who", "mission_id", "dry_run")}
        if not fields:
            raise ValueError("no fields to update")
        dry_run = bool(body.get("dry_run", False))
        new_config, payload = update_mission_config(
            config, expected, _config_version(store, mission_id),
            mission_running=running, **fields,
        )
        diff = {
            k: {"before": config.get(k), "after": v}
            for k, v in fields.items() if config.get(k) != v
        }
        if dry_run:
            return {
                "dry_run": True,
                "changed": bool(diff),
                "diff": diff,
                "config": new_config,
            }
        store.set_mission_config(mission_id, new_config,
                                expected_version=_config_version(store, mission_id),
                                who=body.get("who", ""))
        return {"config": new_config, "changelog": payload}

    @router.get("/flags")
    def get_flags(request: Request) -> dict[str, Any]:
        store = _store_guard(request)
        return {"flags": store.flags()}

    @router.post("/flags/{key}")
    def set_flag(request: Request, key: str, body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        value = body.get("value", "")
        expected = body.pop("expected_version", None)
        store.set_flag(key, str(value), expected)
        return {"key": key, "value": str(value)}

    @router.delete("/flags/{key}")
    def remove_flag(request: Request, key: str) -> dict[str, Any]:
        store = _store_guard(request)
        if key not in store.flags():
            raise KeyError(f"flag {key!r} not found")
        store.remove_flag(key, expected_version=None)
        return {"deleted": key}

    @router.get("/missions/{mission_id}/preflight")
    def get_preflight(request: Request, mission_id: str) -> dict[str, Any]:
        store = _store_guard(request)
        return {"preflight": store.preflight(mission_id)}

    @router.post("/missions/{mission_id}/preflight")
    def record_preflight(request: Request, mission_id: str, body: dict[str, Any]) -> dict[str, Any]:
        store = _store_guard(request)
        items = body.get("items", [])
        if not isinstance(items, list):
            raise ValueError("items must be a list")
        store.record_preflight(mission_id, items)
        return {"preflight": store.preflight(mission_id)}

    # ------------------------------------------------------------------ CLAUDE.md
    @router.get("/missions/{mission_id}/claudemd")
    def get_claude_md(request: Request, mission_id: str) -> dict[str, Any]:
        """The mission's CLAUDE.md: the file in the working folder when it is
        mounted, otherwise the copy kept in the config (``source`` marks where
        it lives)."""
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        config = store.mission_config(mission_id) or {}
        if mission.working_directory:
            try:
                text = Path(mission.working_directory).joinpath("CLAUDE.md").read_text(encoding="utf-8")
            except OSError:
                if "claudemd" in config:
                    return {"source": "db", "text": config["claudemd"]}
                # no file here (the folder is not mounted into the dashboard, or it has none yet) and no copy
                # in the config: the editor starts empty and the text is stored in the config
                return {"source": "db", "text": "", "note": "CLAUDE.md not found in the working folder"}
            return {"source": "file", "text": text}
        return {"source": "db", "text": config.get("claudemd", "")}

    @router.put("/missions/{mission_id}/claudemd")
    def set_claude_md(request: Request, mission_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Write the mission's CLAUDE.md: to the file in the working folder
        when it is mounted, otherwise to the config (``claudemd``), which
        'применяет оператор' (the operator applies it)."""
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        text = body.get("text", "")
        who = body.get("who", "")
        if mission.working_directory:
            try:
                Path(mission.working_directory).joinpath("CLAUDE.md").write_text(text, encoding="utf-8")
            except OSError as exc:
                raise ValueError(f"cannot write CLAUDE.md in {mission.working_directory!r}: {exc}") from exc
            # the file write is not an audited store write, so stamp the
            # config with the write time and let the store log it
            config = store.mission_config(mission_id) or {}
            store.set_mission_config(
                mission_id, {**config, "claudemd_file_written_at": now()},
                expected_version=_config_version(store, mission_id), who=who,
            )
            return {
                "source": "file",
                "path": str(Path(mission.working_directory) / "CLAUDE.md"),
                "config_version": _config_version(store, mission_id),
            }
        config = store.mission_config(mission_id) or {}
        store.set_mission_config(
            mission_id, {**config, "claudemd": text},
            expected_version=_config_version(store, mission_id), who=who,
        )
        return {
            "source": "db",
            "config_version": _config_version(store, mission_id),
            "note": "applied by the operator",
        }

    # ------------------------------------------------------------------ changelog
    @router.get("/changelog")
    def get_changelog(
        request: Request,
        limit: int = Query(200, ge=1, le=1000),
        mission_id: str | None = Query(None, min_length=1, max_length=200),
    ) -> dict[str, Any]:
        store = _store_guard(request)
        rows = store.changelog(limit) if mission_id is None else store.changelog(limit, mission_id)
        return {"changelog": [e.model_dump() for e in rows]}

    # ------------------------------------------------------------------ stats
    @router.get("/missions/{mission_id}/stats")
    def mission_stats(request: Request, mission_id: str) -> dict[str, Any]:
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        # T021: the card cache and the figures cache of board_stats.py expire in one
        # window (SUMMARY_TTL_LIVE while the mission runs, SUMMARY_TTL_FINISHED once
        # it is finished), so when the summary route filled _SUMMARY_CACHE first,
        # mission_figures stored the same card in _STATS_CACHE and this request is
        # answered without a second mission_card_stats.
        live = store.get_live_state(mission.state_namespace)
        status = live.status if live is not None else None
        ttl = (
            board_stats.SUMMARY_TTL_FINISHED
            if status in ("completed", "failed")
            else board_stats.SUMMARY_TTL_LIVE
        )
        hit = _STATS_CACHE.get(mission_id)
        if hit is not None and time.monotonic() - hit[0] < ttl:
            return hit[1]
        result = board_stats.mission_card_stats(
            request.app.state.manager, store, mission.state_namespace
        )
        stamp = time.monotonic()
        _STATS_CACHE[mission_id] = (stamp, result)
        # write-through: the figures are derived from this very card, so the summary
        # route answers from _SUMMARY_CACHE in the same window without recomputing
        board_stats._SUMMARY_CACHE[mission_id] = (
            stamp,
            board_stats._figures_from_card(result),
        )
        return result

    @router.get("/missions/{mission_id}/tasks/{task_key}/stats")
    def task_stats(request: Request, mission_id: str, task_key: str) -> dict[str, Any]:
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        views = store.task_views(mission.state_namespace)
        if not any(v.task_id == task_key for v in views):
            raise KeyError(f"task {task_key!r} not found")
        # the cache is checked before the heavy compute: only a successful (200)
        # result is stored, guards and compute errors raise before the store
        key = (mission_id, task_key)
        ttl = _task_stats_ttl(store, mission.state_namespace)
        with _TASK_STATS_LOCK:
            hit = _TASK_STATS_CACHE.get(key)
        if hit is not None and time.monotonic() - hit[0] < ttl:
            return hit[1]
        manager = request.app.state.manager
        result = board_stats.task_stats(manager, store, mission.state_namespace, task_key)
        _task_stats_cache_put(key, result)
        return result

    # the stats detail behind the stats_popup flag: the bench figures of a mission
    # (per-task rows), of a task (per-attempt rows) and of a project
    @router.get("/missions/{mission_id}/stats/detail")
    def mission_stats_detail(request: Request, mission_id: str) -> dict[str, Any]:
        """The bench figures of one mission (``stats_popup``): the run figures plus a
        row per reviewed task; the engine block only when ``stats_engine_sampler``
        is on."""
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        if not _feature_enabled(store, mission_id, "stats_popup"):
            raise KeyError(f"mission {mission_id!r} stats detail is not enabled (stats_popup off)")
        manager = request.app.state.manager
        figures = stats_figures.mission_figures(manager, store, mission.state_namespace)
        if _feature_enabled(store, mission_id, "stats_engine_sampler"):
            figures.update(
                _engine_block(
                    store, manager, board_stats._mission_run_ids(store, mission.state_namespace)
                )
            )
        return figures

    @router.get("/missions/{mission_id}/tasks/{task_key}/stats/detail")
    def task_stats_detail(request: Request, mission_id: str, task_key: str) -> dict[str, Any]:
        """The bench figures of one task (``stats_popup``): the run figures plus a row
        per attempt; the engine block only when ``stats_engine_sampler`` is on."""
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        if not _TASK_ID_RE.match(task_key):
            raise ValueError(f"task key {task_key!r} is not a valid task id")
        views = store.task_views(mission.state_namespace)
        if not any(view.task_id == task_key for view in views):
            raise KeyError(f"task {task_key!r} not found")
        if not _feature_enabled(store, mission_id, "stats_popup"):
            raise KeyError(f"task {task_key!r} stats detail is not enabled (stats_popup off)")
        manager = request.app.state.manager
        figures = stats_figures.task_figures(manager, store, mission.state_namespace, task_key)
        if _feature_enabled(store, mission_id, "stats_engine_sampler"):
            figures.update(
                _engine_block(
                    store, manager,
                    board_stats._task_run_ids(store, mission.state_namespace, task_key),
                )
            )
        return figures

    @router.get("/projects/{project}/stats")
    def project_stats(request: Request, project: str) -> dict[str, Any]:
        """The bench figures of one project (``stats_popup``): the run figures over
        every run of every mission of the project, with the per-mission breakdown;
        the engine block only when ``stats_engine_sampler`` is on. The flags read are
        the board's own (a project spans several missions). A project a rule names but
        with no missions yet is a valid empty scope."""
        store = _store_guard(request)
        if not _PROJECT_KEY_RE.match(project):
            raise ValueError(f"project {project!r} is not a valid project key")
        if not _feature_enabled(store, None, "stats_popup"):
            raise KeyError(f"project {project!r} stats detail is not enabled (stats_popup off)")
        if not _project_exists(store, project):
            raise KeyError(
                f"project {project!r} not found (no project rule or mission uses that key)"
            )
        return _cached_project_stats(store, request.app.state.manager, project)

    @router.get("/missions/{mission_id}/timeline")
    def mission_timeline(request: Request, mission_id: str) -> dict[str, Any]:
        store = _store_guard(request)
        mission = store.get_mission(mission_id)
        if mission is None:
            raise KeyError(f"mission {mission_id!r} not found")
        return board_stats.mission_timeline(
            getattr(request.app.state, "manager", None), store, mission.state_namespace
        )

    @router.get("/runs/{run_id}/task-list")
    def run_task_list(request: Request, run_id: str,
                      session_id: str = Query("")) -> dict[str, Any]:
        """The task-list panel of one run (docs/task-list-panel.md): only the rows the
        provider's own task records give, never the board plan.  Read-only: nothing here
        writes a run, a task status or a queue position.  A finished run is answered from
        the payload saved at its first read, so its panel shows the saved final state
        without re-opening the event log.  The flag and the dashboard header checks are
        the board's own, so with ``run_task_list_panel`` off the path behaves
        byte-for-byte as if it were not mounted (404)."""
        store = _store_guard(request)
        if not _feature_enabled(store, None, RUN_TASK_LIST_PANEL_FLAG):
            raise _flag_off_answer()
        _require_dashboard_header(request)
        run_id = run_id.strip()
        if not run_id:
            raise ValueError("run_id must not be empty")
        manager = getattr(request.app.state, "manager", None)
        if manager is None:
            return {"run_id": run_id, "provider": "", "engine": "",
                    "state": "error", "error": "no run manager is attached"}
        run = manager.store.get_run(run_id)
        if run is None:
            raise KeyError(f"run {run_id!r} not found")
        if session_id:
            sessions = {str(run.get("session_id") or ""),
                        str(run.get("claude_session_id") or "")}
            if session_id.strip() not in sessions:
                raise KeyError(f"run {run_id!r} is not in session {session_id!r}")
        if run.get("status") in _PANEL_FINAL_STATUSES:
            hit = _PANEL_FINAL_CACHE.get(run_id)
            if hit is not None and hit[0] is manager:
                return hit[1]  # the saved final state: the event log is not read again
            payload = _run_task_list_payload(manager, run)
            if payload.get("state") == "error":
                # A failed read is not a saved state: it is not cached, so the next
                # request can still answer with the rows if the read succeeds.
                return payload
            if len(_PANEL_FINAL_CACHE) >= PANEL_FINAL_CACHE_MAX_RUNS:
                # shortcut: the cache is dropped whole when full; upgrade to a
                # per-entry eviction if finished runs ever outgrow the bound
                _PANEL_FINAL_CACHE.clear()
            _PANEL_FINAL_CACHE[run_id] = (manager, payload)
            return payload
        return _run_task_list_payload(manager, run)

    # ------------------------------------------------------------------ summary
    @router.get("/summary")
    def summary(request: Request) -> dict[str, Any]:
        """One response for the whole board: every mission (state group,
        position, project, its tasks, and its cached figures) and the projects
        (the stored rules plus the default project).  A failing or absent
        runner gives null figures (HTTP 200, never an error)."""
        store = _store_guard(request)
        manager = request.app.state.manager
        rules, _ = store.get_project_rules()
        groups = store.mission_groups()
        group_of: dict[str, str] = {}
        for group, ids in groups.items():
            for mission_id in ids:
                group_of[mission_id] = group
        queue_of = {e.mission_id: e.position for e in store.queue()}
        times = store.mission_times()
        numbers = store.mission_numbers()
        # one read of every Live State row (each carries its plan) instead of two reads per mission
        live_states = {row.state_key: row for row in store.list_live_states()}
        missions: list[dict[str, Any]] = []
        for mission in store.list_missions():
            state_key = mission.state_namespace
            figures = board_stats.cached_mission_figures(
                manager, store, state_key, mission.mission_id, live_states
            )
            missions.append(
                {
                    "mission_id": mission.mission_id,
                    "number": numbers.get(mission.mission_id),
                    "name": mission.name,
                    "state_group": group_of.get(mission.mission_id),
                    "position": queue_of.get(mission.mission_id),
                    "created_at": mission.created_at,
                    "started_at": (times.get(state_key) or {}).get("first"),
                    "last_at": (times.get(state_key) or {}).get("last"),
                    "project": board_stats._mission_project(mission.working_directory, rules),
                    "tasks": _cached_task_list(store, state_key, live_states),
                    "attempts": figures["attempts"],
                    "hours": figures["hours"],
                    "tokens": figures["tokens"],
                    "cache_ratio": figures["cache_ratio"],
                    "cost": figures["cost"],
                    "tok_s": figures["tok_s"],
                    "thinking_share": figures["thinking_share"],
                }
            )
        if _feature_enabled(store, None, "mission_dependencies"):
            _add_summary_dependencies(store, missions)
        return {"missions": missions, "projects": _summary_projects(rules, missions)}

    # ------------------------------------------------------------------ thinking policy
    @router.post("/thinking/policy")
    def policy_check(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        problems = board_think.validate_policy(body.get("policy"))
        return {"valid": not problems, "problems": problems}

    @router.post("/thinking/variant")
    def variant(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        policy = body.get("policy") or {}
        return {"variant": board_think.variant_for_task(policy, int(body.get("task_number", 1)))}

    @router.post("/thinking/layout")
    def layout(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        policy = body.get("policy") or {}
        return {"layout": board_think.layout_preview(policy, int(body.get("n", 12)))}

    @router.post("/thinking/stats")
    def thinking_stats(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        rows = body.get("attempts") or []
        return {"variants": board_think.variant_stats(rows, body.get("control", "off"),
                                                      int(body.get("min_arm", 100)))}

    @router.post("/thinking/thompson")
    def thompson(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        rows = body.get("attempts") or []
        return {"thompson": board_think.thompson_best(
            rows, int(body.get("seed", 7)), int(body.get("samples", 10000)))}

    @router.get("/project-rules")
    def get_project_rules(request: Request) -> dict[str, Any]:
        store = _store_guard(request)
        rules, version = store.get_project_rules()
        return {"rules": rules, "version": version}

    @router.put("/project-rules")
    def put_project_rules(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store = _store_guard(request)
        rules = body.get("rules")
        if not isinstance(rules, list) or not all(
            isinstance(r, dict) and isinstance(r.get("name"), str)
            and isinstance(r.get("pattern"), str) and isinstance(r.get("position"), int)
            for r in rules
        ):
            raise ValueError("rules must be a list of {name, pattern, position} objects")
        store.put_project_rules(rules, body.get("expected_version"), actor=body.get("who", ""))
        rules, version = store.get_project_rules()
        return {"rules": rules, "version": version}

    @router.get("/roles")
    def get_roles(request: Request) -> dict[str, Any]:
        row = _store_guard(request).hermes_config() or {}
        return {"roles_json": row.get("roles_json") or "", "version": _stamp(row.get("updatedAt"))}

    @router.put("/roles")
    def put_roles(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store = _store_guard(request)
        text = _roles_text(request, body)
        store.update_hermes_config(body.get("expected_version"), roles_json=text)
        return {"roles_json": text, "version": _stamp(
            (store.hermes_config() or {}).get("updatedAt"))}

    @router.get("/missions/{mission_id}/roles")
    def get_mission_roles(request: Request, mission_id: str) -> dict[str, Any]:
        store = _store_guard(request)
        if store.get_mission(mission_id) is None:
            raise KeyError(f"mission {mission_id!r} not found")
        config = store.mission_config(mission_id) or {}
        return {
            "roles_json": config.get("roles_json") or "",
            "version": _config_version(store, mission_id),
        }

    @router.put("/missions/{mission_id}/roles")
    def put_mission_roles(
        request: Request, mission_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        _require_dashboard_header(request)
        store = _store_guard(request)
        if store.get_mission(mission_id) is None:
            raise KeyError(f"mission {mission_id!r} not found")
        text = _roles_text(request, body)
        config = store.mission_config(mission_id) or {}
        store.set_mission_config(
            mission_id, {**config, "roles_json": text},
            expected_version=body.get("expected_version"), who=body.get("who", ""),
        )
        return {"roles_json": text, "version": _config_version(store, mission_id)}

    @router.get("/features")
    def get_features(request: Request) -> dict[str, Any]:
        row = _store_guard(request).hermes_config() or {}
        return {"features_json": row.get("features_json") or "", "version": _stamp(
            row.get("updatedAt")),
            "feature_defaults": features_config.FEATURE_DEFAULTS,
            "param_minimums": features_config.PARAM_MINIMUMS}

    @router.put("/features")
    def put_features(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store = _store_guard(request)
        text = _features_text(body, "features_json")
        errors = features_config.validate_features_json(text, None)
        if errors:
            raise ValueError("; ".join(errors))
        store.update_hermes_config(body.get("expected_version"), features_json=text)
        return {"features_json": text, "version": _stamp(
            (store.hermes_config() or {}).get("updatedAt"))}

    @router.get("/thinking")
    def get_thinking(request: Request) -> dict[str, Any]:
        row = _store_guard(request).hermes_config() or {}
        return {"thinking_json": row.get("thinking_json") or "", "version": _stamp(
            row.get("updatedAt"))}

    @router.put("/thinking")
    def put_thinking(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store = _store_guard(request)
        text = _features_text(body, "thinking_json")
        errors = thinking_config.validate(text)
        if errors:
            raise ValueError("; ".join(errors))
        store.update_hermes_config(body.get("expected_version"), thinking_json=text)
        return {"thinking_json": text, "version": _stamp(
            (store.hermes_config() or {}).get("updatedAt"))}

    @router.get("/retrieval")
    def get_retrieval(request: Request) -> dict[str, Any]:
        row = _store_guard(request).hermes_config() or {}
        return {"retrieval_json": row.get("retrieval_json") or "", "version": _stamp(
            row.get("updatedAt"))}

    @router.put("/retrieval")
    def put_retrieval(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store = _store_guard(request)
        text = _features_text(body, "retrieval_json")
        errors = retrieval_config.validate(text)
        if errors:
            raise ValueError("; ".join(errors))
        store.update_hermes_config(body.get("expected_version"), retrieval_json=text)
        return {"retrieval_json": text, "version": _stamp(
            (store.hermes_config() or {}).get("updatedAt"))}

    @router.get("/engine")
    def get_engine(request: Request) -> dict[str, Any]:
        row = _store_guard(request).hermes_config() or {}
        return {"engine_json": row.get("engine_json") or "", "version": _stamp(
            row.get("updatedAt"))}

    @router.put("/engine")
    def put_engine(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store = _store_guard(request)
        text = _features_text(body, "engine_json")
        errors = board_engine.validate_engine_json(text)
        if errors:
            raise ValueError("; ".join(errors))
        store.update_hermes_config(body.get("expected_version"), engine_json=text)
        return {"engine_json": text, "version": _stamp(
            (store.hermes_config() or {}).get("updatedAt"))}

    @router.get("/missions/{mission_id}/features")
    def get_mission_features(request: Request, mission_id: str) -> dict[str, Any]:
        store = _store_guard(request)
        if store.get_mission(mission_id) is None:
            raise KeyError(f"mission {mission_id!r} not found")
        config = store.mission_config(mission_id) or {}
        return {
            "mission_features_json": config.get("mission_features_json") or "",
            "version": _config_version(store, mission_id),
        }

    @router.put("/missions/{mission_id}/features")
    def put_mission_features(
        request: Request, mission_id: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        _require_dashboard_header(request)
        store = _store_guard(request)
        if store.get_mission(mission_id) is None:
            raise KeyError(f"mission {mission_id!r} not found")
        text = _features_text(body, "mission_features_json")
        global_text = (store.hermes_config() or {}).get("features_json") or ""
        errors = features_config.validate_features_json(global_text, text)
        if errors:
            raise ValueError("; ".join(errors))
        config = store.mission_config(mission_id) or {}
        store.set_mission_config(
            mission_id, {**config, "mission_features_json": text},
            expected_version=body.get("expected_version"), who=body.get("who", ""),
        )
        return {"mission_features_json": text, "version": _config_version(store, mission_id)}

    @router.get("/i18n")
    def get_i18n(request: Request) -> dict[str, Any]:
        store = _store_guard(request)
        _ensure_i18n_seed(request, store)
        return _i18n_view(store)

    @router.post("/i18n/languages")
    def add_i18n_language(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store = _store_guard(request)
        _ensure_i18n_seed(request, store)
        code, name = body.get("code"), body.get("name")
        if not isinstance(code, str) or not _I18N_LANG_RE.fullmatch(code):
            raise ValueError("code must match ^[a-z]{2,8}$")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("name must be a non-empty string")
        store.add_i18n_language(code, name.strip())
        return _i18n_view(store)

    @router.put("/i18n/{lang}/{key}")
    def put_i18n_string(request: Request, lang: str, key: str, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        store = _store_guard(request)
        _ensure_i18n_seed(request, store)
        text = body.get("text", "")
        if not isinstance(text, str):
            raise ValueError("text must be a string")
        known = {lang_row["code"] for lang_row in store.list_i18n()["languages"]} | {"en"}
        if lang not in known:
            raise KeyError(lang)
        store.put_i18n_string(lang, key, text, actor=body.get("who", ""))
        return {"lang": lang, "key": key, "text": text}

    @router.get("/missions/{mission_id}/lessons")
    def list_lessons(request: Request, mission_id: str) -> dict[str, Any]:
        lessons = _lessons_store(request).list(mission_id)
        return {"lessons": [lesson.model_dump() for lesson in lessons]}

    @router.get("/missions/{mission_id}/lessons/stats")
    def mission_lessons_stats(request: Request, mission_id: str) -> dict[str, Any]:
        store = _store_guard(request)
        return lessons_stats(
            store, _lessons_store(request), _state_key_of(store, mission_id), mission_id
        )

    @router.get("/lessons/stats")
    def all_lessons_stats(request: Request) -> dict[str, Any]:
        store = _store_guard(request)
        return lessons_stats_overall(store, _lessons_store(request), store.list_missions())

    @router.get("/missions/{mission_id}/tasks/{task_id}/lessons")
    def task_lessons(request: Request, mission_id: str, task_id: str) -> dict[str, Any]:
        store = _store_guard(request)
        plan = _live_plan(store, _state_key_of(store, mission_id))
        ids = [str(task.get("id") or task.get("task_id")) for task in plan.get("tasks") or []]
        if task_id not in ids:
            raise KeyError(f"task {task_id!r} not found in mission {mission_id!r}")
        # lesson task_index is the 1-based position of the task in the plan
        shown = _lessons_store(request).lessons_for_task(mission_id, ids.index(task_id) + 1)
        return {"lessons": [lesson.model_dump() for lesson in shown]}

    @router.get("/lessons/{lesson_id}")
    def get_lesson(request: Request, lesson_id: int) -> dict[str, Any]:
        lesson = _lessons_store(request).get(lesson_id)
        if lesson is None:
            raise KeyError(f"lesson {lesson_id} not found")
        return {"lesson": lesson.model_dump()}

    @router.put("/lessons/{lesson_id}")
    def put_lesson(request: Request, lesson_id: int, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        lesson = _lessons_store(request).edit_text(
            lesson_id, _lesson_text(body, "situation"), _lesson_text(body, "lesson"),
            _lesson_version(body),
        )
        return {"lesson": lesson.model_dump()}

    @router.post("/lessons/{lesson_id}/retire")
    def retire_lesson(request: Request, lesson_id: int, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        lesson = _lessons_store(request).set_status(lesson_id, "retired", _lesson_version(body))
        return {"lesson": lesson.model_dump()}

    @router.post("/lessons/{lesson_id}/promote")
    def promote_lesson(request: Request, lesson_id: int, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        lesson = _lessons_store(request).promote(lesson_id, _lesson_version(body))
        return {"lesson": lesson.model_dump()}

    @router.post("/lessons/{lesson_id}/restore")
    def restore_lesson(request: Request, lesson_id: int, body: dict[str, Any]) -> dict[str, Any]:
        _require_dashboard_header(request)
        lesson = _lessons_store(request).set_status(lesson_id, "active", _lesson_version(body))
        return {"lesson": lesson.model_dump()}

    @router.delete("/lessons/{lesson_id}")
    def delete_lesson(request: Request, lesson_id: int,
                      confirm: bool = Query(False)) -> dict[str, Any]:
        _require_dashboard_header(request)
        _lessons_store(request).delete(lesson_id, confirm)
        return {"deleted": lesson_id}

    @router.post("/lessons/write")
    def write_lesson(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        if not _lessons_enabled(request):
            return {"result": "off"}
        mission = _lesson_text(body, "mission")
        candidate = build_candidate(
            _lessons_events(body), mission, _lessons_int(body, "max_attempts", 1)
        )
        if candidate is None:
            return {"result": "none"}
        store = _lessons_store(request)
        decision = decide(
            candidate, store.list(mission, "active"), _lesson_text(body, "mission_text")
        )
        if isinstance(decision, tuple):
            return {"result": "bump", "lesson": store.bump_duplicate(decision[1]).model_dump()}
        if decision == "drop":
            return {"result": "drop"}
        return {"result": "add", "lesson": store.add(candidate).model_dump()}

    @router.post("/lessons/select")
    def select_lesson_block(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        if not _lessons_enabled(request):
            return {"block": "", "lesson_ids": []}
        mission = _lesson_text(body, "mission")
        task_index = _lessons_int(body, "task_index", 1)
        if not lesson_block_shown(_store_guard(request).hermes_config(), task_index):
            return {"block": "", "lesson_ids": []}
        store = _lessons_store(request)
        chosen = select_lessons(
            store.list(mission, "active"),
            _lesson_text(body, "task_title"),
            _lesson_text(body, "objective"),
            _lessons_texts(body, "scope"),
            _lessons_texts(body, "files"),
        )
        lesson_ids = [lesson.id for lesson in chosen]
        if lesson_ids:
            store.record_shown(mission, task_index, lesson_ids)
        return {"block": render_lessons_block(chosen), "lesson_ids": lesson_ids}

    @router.post("/lessons/outcome")
    def record_lesson_outcome(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        if not _lessons_enabled(request):
            return {"recorded": False}
        passed = body.get("first_attempt_passed")
        if not isinstance(passed, bool):
            raise ValueError("first_attempt_passed must be true or false")
        _lessons_store(request).record_outcome(
            _lesson_text(body, "mission"), _lessons_int(body, "task_index", 1), passed
        )
        return {"recorded": True}

    return router


router = _build_router()
