"""HTTP API. ``/v1/runs`` mirrors the Hermes run API, so the AHAWR Run Manager keeps its
start → poll → resume → retry logic unchanged."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import os
import shutil
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import board_stats, export, mission_export, qa_run_record
from .board import BoardStore, Mission, now
from .board_api import (
    EXPORT_EVENT_PAGES_DEFAULT,
    EXPORT_RUNS_DEFAULT,
    EXPORT_RUNS_MAX,
    MISSION_EXPORT_FLAG,
    LiveProviderStore,
    _export_event_fetcher,
    _export_plan,
    _feature_enabled,
    _flag_off_answer,
    _live_plan,
    _require_dashboard_header,
    _store_guard,
    add_board_routes,
)
from .board_ops_redact import scrub
from .claude_cli import child_env
from .cli_engine_spec import opencode_gate_open
from .config import OPENCODE_TEMPLATE_NAMES, Settings
from .engine_builtins import register_builtin_engines
from .engine_contract import registered_engine_names
from .engine_login import EngineLogin, LoginError, engine_login_enabled
from .features_config import parse_features
from .guards import Notifier
from .handoff import session_digest
from .hermes_gateway import GATEWAY_PORT, GatewaySupervisor, gateway_key_of
from .host_actions import (
    TIER_CONFIRM,
    HostActionRequest,
    HostActionStore,
    HostActionStoreFullError,
    HostActionTransitionError,
    WhitelistError,
    host_actions_enabled,
)
from .mem_guard import MemGuard
from .provider_registry import ProviderRegistry, env_provider_row
from .provider_secrets import ProviderSecrets
from .qa_requests import QA_AGENT_LAYER, QaRequestStore, QaTransitionError, qa_agent_enabled
from .report_facts import build_pack, collect_repo_facts, parse_digest
from .roles_config import QA_LAYERS, qa_agent_config
from .run_totals import start_loader, totals_dsn
from .run_views import build_router, source_of
from .runs import RunManager, RunnerError, StartRequest
from .search import DEFAULT_LIMIT, MAX_LIMIT
from .search import search as run_search
from .think_proxy import build_router as build_think_proxy_router
from .think_switch import ThinkSwitch
from .thinking_config import flatten

logger = logging.getLogger("ahawr_runner.api")

QaMode = Literal["final", "ui_tasks"]
QaStatus = Literal["queued", "running", "done", "error", "timeout"]
QaVerdict = Literal["pass", "fail", "skipped", "blocked"]
QA_VERDICT_TEXT_MAX_CHARS = 2000
QA_VERDICTS_MAX = 100
CLI_VERSION_TIMEOUT_SECONDS = 30  # the claude --version probe
# The id cap of one POST /v1/runs/batch call: bodies above it are refused, never truncated.
BATCH_ROUTE_IDS_MAX = 200

# Mission export (T040): the size bounds are the board's own constants (EXPORT_RUNS_DEFAULT
# and EXPORT_RUNS_MAX cap the runs one answer carries, a longer graph is continued with a
# cursor; EXPORT_EVENT_PAGES_DEFAULT caps the pages of one run's event stream, bounded
# hard by mission_export.MAX_EVENT_PAGES).  EXPORT_EVENT_PAGE_DELAY_SECONDS is the wait
# between the pages of one stream, the time bound of the walk.
EXPORT_EVENT_PAGE_DELAY_SECONDS = 0.0  # shortcut: the pages come from the runner's own
# in-process log; upgrade to mission_export.EVENT_PAGE_DELAY_SECONDS when the stream is
# served by a remote source
EXPORT_FOREIGN_MISSIONS_LISTED = 5  # how many foreign mission ids a 403 message names
EXPORT_CURSOR_DESCRIPTION = "created_at|run_id of the last run of the page before it"


QaLayer = Literal["regression", "api", "ui", "agent"]
HostActionState = Literal[
    "pending", "confirmed", "running", "done", "failed", "rejected", "expired"
]
_BodyT = TypeVar("_BodyT", bound=BaseModel)


class QaRequestBody(BaseModel):
    mission_id: str = Field(min_length=1)
    working_directory: str = ""
    mode: QaMode
    nonce: str = Field(min_length=1)
    layers: list[QaLayer] | None = Field(default=None)
    options: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def check_layers(cls, values: dict[str, Any]) -> dict[str, Any]:
        layers = values.get("layers")
        agent_on = qa_agent_enabled(values.get("options") or {})
        allowed = (*QA_LAYERS, QA_AGENT_LAYER) if agent_on else QA_LAYERS
        if layers is not None and not all(name in allowed for name in layers):
            raise ValueError(f"unknown QA layer: {layers}")
        return values


class QaVerdictEntry(BaseModel):
    """A layer verdict: the verdict word plus the layer and the reason the workflow shows."""

    model_config = ConfigDict(extra="allow")

    verdict: QaVerdict
    layer: QaLayer | None = None

    @model_validator(mode="after")
    def check_size(self) -> QaVerdictEntry:
        for key, value in (self.model_extra or {}).items():
            if isinstance(value, str) and len(value) > QA_VERDICT_TEXT_MAX_CHARS:
                raise ValueError(f"verdict field {key!r} exceeds {QA_VERDICT_TEXT_MAX_CHARS}")
        return self


class QaResultBody(BaseModel):
    verdicts: list[QaVerdict | QaVerdictEntry] = Field(
        default_factory=list, max_length=QA_VERDICTS_MAX
    )
    error: str = ""


class HostActionBody(BaseModel):
    action: str = Field(min_length=1)
    service: str = Field(min_length=1)
    reason: str = Field(min_length=1)


class HostActionResultBody(BaseModel):
    ok: bool
    message: str = ""


class HostActionOperatorBody(BaseModel):
    approved: bool


class EngineLoginCodeBody(BaseModel):
    code: str


class BatchRunBody(BaseModel):
    """One chunk of run ids for POST /v1/runs/batch: a non-empty list, never more than
    BATCH_ROUTE_IDS_MAX of them, every entry a non-blank id."""

    run_ids: list[Annotated[str, Field(min_length=1, pattern=r"\S")]] = Field(
        min_length=1, max_length=BATCH_ROUTE_IDS_MAX
    )


@contextmanager
def _qa_refusals(request_id: str) -> Iterator[None]:
    try:
        yield
    except KeyError:
        raise RunnerError(
            "qa_request_not_found", f"QA request {request_id} not found.", 404
        ) from None
    except QaTransitionError as exc:
        raise RunnerError("qa_transition_refused", str(exc), 409) from None


@contextmanager
def _host_action_refusals(action_id: str) -> Iterator[None]:
    try:
        yield
    except KeyError:
        raise RunnerError(
            "host_action_not_found", f"host action {action_id} not found.", 404
        ) from None
    except HostActionTransitionError as exc:
        raise RunnerError("host_action_transition_refused", str(exc), 409) from None


async def _json_body(request: Request, model: type[_BodyT]) -> _BodyT:
    try:
        return model.model_validate(await request.json())
    except ValueError:
        raise RunnerError(
            "bad_body", f"Body is not valid JSON or misses a field of {model.__name__}.", 400
        ) from None


class RunBody(BaseModel):
    input: str = ""
    model: str = ""
    provider: str = ""
    session_id: str = ""
    working_directory: str = ""
    role: str = ""
    # thinking policy of the local Worker from hermes_config
    # (empty / 0 / -1 = use the CLAUDE_RUNNER_THINK_* defaults)
    think_policy: str = ""
    think_policy_from_task: int = 0
    think_off_after_seconds: int = -1
    think_off_after_steps: int = -1
    thinking_json: str = ""
    # the thinking profile the task asks for, gated by the think_profiles feature
    think_profile: str = ""
    features_json: str = ""
    # mission lineage of the run: absent when the dispatch carries no lineage
    mission_id: str | None = None
    task_id: str | None = None
    attempt: int | None = None
    parent_run: str | None = None
    architect_run: str | None = None
    # canonical execution identity of the mission run: the dispatch's execution id and the
    # task's 0-based position in the plan (absent when the dispatch carries no identity)
    execution_id: str | None = None
    task_index: int | None = None


class CompactBody(BaseModel):
    mode: str = Field(default="", pattern="^(|auto|always|off)$")
    min_tokens: int | None = Field(default=None, ge=0)
    model: str = ""


class ReportFactsBody(BaseModel):
    digest: dict[str, Any]
    workdir: str = Field(min_length=1)
    since_ref: str = Field(min_length=1)


async def _cli_version(settings: Settings) -> str:
    binary = shutil.which(settings.claude_bin) or settings.claude_bin
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            "--version",
            env=child_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), CLI_VERSION_TIMEOUT_SECONDS)
        return out.decode("utf-8", "replace").strip() or f"exit {proc.returncode}"
    except (OSError, TimeoutError) as exc:
        return f"unavailable: {exc}"


def _auth_mode() -> str:
    env = child_env()
    for name, label in (
        ("CLAUDE_CODE_USE_BEDROCK", "bedrock"),
        ("CLAUDE_CODE_USE_VERTEX", "vertex"),
        ("CLAUDE_CODE_USE_FOUNDRY", "foundry"),
        ("ANTHROPIC_AUTH_TOKEN", "auth_token"),
        ("ANTHROPIC_API_KEY", "api_key"),
        ("CLAUDE_CODE_OAUTH_TOKEN", "oauth_token"),
    ):
        if env.get(name, "").strip():
            return label
    return "stored_login_or_none"


logger = logging.getLogger("ahawr_runner.api")


async def _send_confirm_notice(notifier: Notifier, created: HostActionRequest) -> None:
    text = (
        f"Host action {created.id} needs confirmation: service {created.service}, "
        f"action {created.action}, reason: {scrub(created.reason)}"
    )
    try:
        delivered = await notifier.send(text)
    except Exception:
        logger.exception("host action %s: confirm notice failed", created.id)
        return
    if not delivered:
        logger.warning("host action %s: confirm notice not delivered", created.id)


def _qa_agent_role_answer(store: Any, mission_id: str | None) -> dict[str, Any]:
    """The qa_agent role of one mission resolved through the roles resolver: provider, model
    name, the full ``provider/model`` string and ``options.fallback`` of that same role; empty
    values when the board config is missing, invalid or has no qa_agent model."""
    try:
        config = qa_agent_config(store, mission_id)
    except (ValueError, RuntimeError) as exc:
        logger.warning("qa_agent fallbacks: %s", exc)
        return {"provider": "", "model": "", "model_spec": "", "fallbacks": []}
    return {
        "provider": config.provider,
        "model": config.model,
        "model_spec": config.model_spec,
        "fallbacks": config.fallbacks,
    }


def _event_schema_enabled(store: Any) -> bool:
    """The ``event_schema_version`` feature of the board's ``features_json``.

    Off when the board database is unreachable or the JSON is invalid: the writer
    then emits the events as before (no stamp).
    """
    try:
        features, errors = parse_features((store.hermes_config() or {}).get("features_json"), None)
    except RuntimeError as exc:  # no board store behind the runner
        logger.warning("event_schema_version: %s", exc)
        return False
    if features is None:
        logger.warning("event_schema_version: invalid features_json: %s", "; ".join(errors))
        return False
    # shortcut: only the global features_json is read; the per-mission override reaches
    # the writer once runs carry the mission's features (see docs/features-config.md)
    return bool(features["event_schema_version"]["enabled"])


def _mission_of_run(request: Request, run_id: str) -> tuple[BoardStore, RunManager, Mission]:
    """The board row the mission lineage of ``run_id`` names.

    A run id with no run row, no mission lineage or no board row is a 404: there is no
    such graph in this runner.  The run row is read before the bearer check because the
    mission's own flag decides whether the path is mounted at all."""
    store = _store_guard(request)
    manager = getattr(request.app.state, "manager", None)
    if manager is None or getattr(manager, "store", None) is None:
        raise RunnerError("unavailable", "no run manager is attached to the runner", 503)
    run = manager.store.get_run(run_id)
    if run is None:
        raise RunnerError("not_found", f"run {run_id!r} is not known to the runner.", 404)
    mission_id = str(run.get("mission_id") or "").strip()
    if not mission_id:
        raise RunnerError("not_found", f"run {run_id!r} carries no mission lineage.", 404)
    mission = store.get_mission(mission_id)
    if mission is None:
        raise RunnerError("not_found", f"mission {mission_id!r} is not on the board.", 404)
    return store, manager, mission


def _graph_run_rows(manager: RunManager, run_ids: list[str]) -> list[dict[str, Any]]:
    """The run rows of one mission's graph: an id the board carried with no run row is
    skipped.  The loop is bounded by ``run_ids``, the ids ``_mission_run_ids`` names."""
    return [run for run in (manager.store.get_run(run_id) for run_id in run_ids) if run]


def _foreign_missions(runs: list[dict[str, Any]], mission_id: str) -> list[str]:
    """The mission ids the graph's runs name besides ``mission_id``.

    A run row with no mission lineage names nothing foreign: the graph reaches only the
    missions its runs actually name."""
    return sorted(
        {
            other
            for run in runs
            if (other := str(run.get("mission_id") or "").strip()) and other != mission_id
        }
    )


def _readable_mission_graph(
    store: BoardStore, manager: RunManager, mission: Mission
) -> list[dict[str, Any]]:
    """The run rows of the mission's graph, refused with a 403 when the actor may not
    see all of them.

    The rule reads the stored data, never a reason text: a disabled board row is not
    readable, and a graph whose runs belong to another mission reaches runs this actor
    has no claim on.  A run row with no mission lineage adds nothing foreign."""
    if not mission.enabled:
        raise RunnerError("forbidden", f"mission {mission.mission_id!r} is not enabled.", 403)
    run_ids = board_stats._mission_run_ids(store, mission.state_namespace)
    runs = _graph_run_rows(manager, run_ids)
    foreign = _foreign_missions(runs, mission.mission_id)
    if foreign:
        listed = ", ".join(foreign[:EXPORT_FOREIGN_MISSIONS_LISTED])
        more = f" ({len(foreign)} in all)" if len(foreign) > EXPORT_FOREIGN_MISSIONS_LISTED else ""
        raise RunnerError(
            "forbidden",
            f"the graph of mission {mission.mission_id!r} reaches runs of {listed}{more}: "
            "the actor may not see every run of the graph.",
            403,
        )
    return runs


def _mission_export_page(
    store: BoardStore,
    manager: RunManager,
    mission: Mission,
    cursor: str,
    max_runs: int,
    max_event_pages: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """One run page of the document and the continuation that reads the rest of the graph.

    A malformed cursor raises ``ValueError`` (``run_page`` names the bad value), which
    the app answers as 400: the page is never replaced by the first page in silence.  The
    event stream of one run is bounded by ``max_event_pages``, whose truncation the
    manifest itself reports."""
    runs = _readable_mission_graph(store, manager, mission)
    page = mission_export.run_page(runs, max_runs, cursor)
    document = mission_export.build_mission_export(
        mission.model_dump(),
        _export_plan(_live_plan(store, mission.state_namespace)),
        page["runs"],
        generated_at=now(),
        fetch_page=_export_event_fetcher(manager) if max_event_pages else None,
        max_event_pages=max_event_pages,
        event_delay_seconds=EXPORT_EVENT_PAGE_DELAY_SECONDS,
    )
    continuation = {
        "cursor": cursor or None,
        "next_cursor": page["next_cursor"],
        "runs_in_page": page["page_runs"],
        "runs_total": page["total_runs"],
        "runs_omitted": page["omitted_runs"],
        "max_runs": max_runs,
        "max_event_pages": max_event_pages,
    }
    return document, continuation


def _continuation_note(continuation: dict[str, Any]) -> str:
    """The Markdown tail naming the runs a page left out and the cursor that reads them:
    nothing in the graph is dropped without saying so."""
    if not continuation["runs_omitted"]:
        return ""
    return (
        "\n\n## Continuation\n\n"
        f"{continuation['runs_omitted']} older runs are not on this page; "
        f"ask for the next page with cursor={continuation['next_cursor']}.\n"
    )


def _export_download_name(mission: Mission, run_id: str, suffix: str) -> str:
    """The file name of one download: the board's own run-name helper, fed the mission
    name and the run id the route was asked for."""
    return export.filename({"title": mission.name, "role": "mission", "run_id": run_id}, suffix)


def _offerable_engines(settings: Settings) -> list[str]:
    """The engine names this runner can offer: the registry, with the OpenCode gate applied.

    engine_builtins.py registers the OpenCode names as soon as the cli adapter they ride on is
    registered, while a closed ``opencode_engine`` flag still refuses their runs
    (cli_engine_spec.require_engine_gate), so the answer lists them only while the gate is
    open (docs/opencode-cli.md, "The two gates and their truth table"). The registry stays
    the only source of engine names; the board reads this answer (board_providers_api.py)."""
    names = sorted(registered_engine_names())
    if opencode_gate_open(settings):
        return names
    return [name for name in names if name not in OPENCODE_TEMPLATE_NAMES]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    # the engine registry the provider save and the run dispatch read: the builtins skip the
    # adapters their gate in settings disables (engine_builtins.register_builtin_engines)
    register_builtin_engines(settings)
    host_actions_on = host_actions_enabled()
    engine_login_on = engine_login_enabled()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        manager = RunManager(settings)
        app.state.manager = manager
        app.state.qa_requests = QaRequestStore(
            str(settings.data_dir / "qa_requests.json"),
            on_timeout=lambda expired: qa_run_record.timed_out(manager, asdict(expired)),
        )
        if engine_login_on:
            app.state.engine_login = EngineLogin()
        if host_actions_on:
            app.state.host_actions = HostActionStore(str(settings.data_dir / "host_actions.json"))
        # the board's stats routes read the run data through the manager, so
        # the board routes must be attached only once the manager exists
        add_board_routes(app, settings)
        # the event writer stamps only when the feature is on in the board's features_json;
        # no run has started yet, so the flag is set before the first event is written
        manager.events.event_schema_version = _event_schema_enabled(app.state.board_store)
        # a failing store at startup must not stop the app: keep the env blocks
        secrets = ProviderSecrets(
            settings.secrets_file or settings.data_dir / "provider-secrets.json"
        )
        registry = ProviderRegistry(
            settings.providers,
            providers_db=settings.providers_db,
            store=LiveProviderStore(app),
            secrets=secrets,
        )  # type: ignore[arg-type]
        app.state.provider_registry = registry
        manager.extra_provider = registry.db_profile
        app.state.provider_poll_stop = registry.start_polling()
        app.state.interrupted = await manager.startup()
        app.state.cli_version = await _cli_version(settings)
        switch_task = None
        policy = settings.think_policy == "off_first"
        if (
            settings.think_flag_file
        ):  # the workflow may send its own settings per run (hermes_config)
            switch = ThinkSwitch(
                manager.store,
                Path(settings.think_flag_file),
                settings.think_off_after_seconds,
                manager.events,
                policy=policy,
                policy_from_task=settings.think_policy_from_task,
                after_steps=settings.think_off_after_steps,
                default_policy=settings.think_policy,
                loop_repeats=settings.think_loop_repeats,
                loop_hold_steps=settings.think_loop_hold_steps,
                noedit_steps=settings.think_stuck_noedit_steps,
                error_repeats=settings.think_stuck_errors,
            )
            manager.on_run_start = (
                switch.tick
            )  # the policy applies before the first request of the run, not 20 s later
            manager.think_flag = (
                switch.flag
            )  # the run's first thinking mode goes to its event log (the local price depends on it)
            switch_task = asyncio.create_task(switch.run())
        guard_task = None
        if (
            settings.mem_guard_proc_mb > 0
        ):  # kills a Worker process that eats the container's memory (mem_guard.py)
            guard = MemGuard(
                manager.store,
                manager.events,
                proc_limit_mb=settings.mem_guard_proc_mb,
                cgroup_percent=settings.mem_guard_cgroup_percent,
            )
            guard_task = asyncio.create_task(guard.run())
        gateway_task = None
        # the Hermes gateway under the runner (hermes_gateway.py)
        if settings.hermes_gateway_enabled:
            gateway_key = gateway_key_of(os.environ)
            if gateway_key:
                gateway_task = asyncio.create_task(
                    GatewaySupervisor(
                        registry.profiles,
                        home=settings.data_dir / "hermes-home",
                        binary=settings.hermes_gateway_bin,
                        port=GATEWAY_PORT,
                        api_key=gateway_key,
                        toolsets=tuple(
                            t.strip() for t in settings.hermes_toolsets.split(",") if t.strip()
                        ),
                    ).run()
                )
            else:
                logger.error("Hermes gateway is on but its key cannot be set")
        totals_url = totals_dsn()
        totals_stop = (
            start_loader(manager.store, manager.events, totals_url) if totals_url else None
        )
        try:
            yield
        finally:
            if totals_stop is not None:
                totals_stop.set()
            if gateway_task is not None:
                gateway_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await gateway_task
            if switch_task is not None:
                switch_task.cancel()
            if guard_task is not None:
                guard_task.cancel()
            if app.state.provider_poll_stop is not None:
                app.state.provider_poll_stop.set()
            await manager.shutdown()

    app = FastAPI(title="ahawr-runner", version="1.13.000", lifespan=lifespan)

    def authorize(authorization: str = Header(default="")) -> None:
        if not settings.api_key:
            return
        token = authorization.removeprefix("Bearer ").strip()
        if not hmac.compare_digest(token.encode(), settings.api_key.encode()):
            raise RunnerError("unauthorized", "Missing or invalid bearer token.", 401)

    def manager(request: Request) -> RunManager:
        return request.app.state.manager  # type: ignore[no-any-return]

    def manager_of(application: FastAPI) -> RunManager:
        return application.state.manager  # type: ignore[no-any-return]

    def qa_store(request: Request) -> QaRequestStore:
        return request.app.state.qa_requests  # type: ignore[no-any-return]

    def host_store(request: Request) -> HostActionStore:
        return request.app.state.host_actions  # type: ignore[no-any-return]

    def authorize_operator(authorization: str = Header(default="")) -> None:
        # dashboard-only secret: the operator route refuses the shared Worker key
        if not settings.host_actions_operator_key:
            raise RunnerError("unauthorized", "Missing or invalid bearer token.", 401)
        token = authorization.removeprefix("Bearer ").strip()
        if not hmac.compare_digest(token.encode(), settings.host_actions_operator_key.encode()):
            raise RunnerError("unauthorized", "Missing or invalid bearer token.", 401)

    @app.exception_handler(RunnerError)
    async def runner_error(_: Request, exc: RunnerError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "status": "failed",
                "error": {"code": exc.code, "message": str(exc)},
                "code": exc.code,
                "status_code": exc.status_code,
            },
        )

    @app.get("/health")
    async def health(request: Request) -> dict[str, Any]:
        runs = manager(request)
        return {
            "status": "ok",
            "claude_code": request.app.state.cli_version,
            "auth": _auth_mode(),
            "workspace": settings.workspace,
            "max_concurrent": settings.max_concurrent,
            "compact_mode": settings.compact_mode,
            "providers": {
                name: {
                    "base_url": provider.env.get("ANTHROPIC_BASE_URL", ""),
                    "credential": next(
                        (
                            k
                            for k in (
                                "ANTHROPIC_AUTH_TOKEN",
                                "ANTHROPIC_API_KEY",
                                "CLAUDE_CODE_OAUTH_TOKEN",
                            )
                            if provider.env.get(k)
                        ),
                        "inherited",
                    ),
                    "tools": provider.tools,
                }
                for name, provider in settings.providers.items()
            },
            "runs": runs.store.counts(),
            "interrupted_on_start": request.app.state.interrupted,
        }

    @app.post("/v1/runs", dependencies=[Depends(authorize)])
    async def start_run(
        body: RunBody,
        request: Request,
        x_hermes_session_id: str = Header(default=""),
        x_hermes_working_directory: str = Header(default=""),
        x_ahawr_role: str = Header(default=""),
    ) -> dict[str, Any]:
        try:
            thinking = flatten(
                body.thinking_json,
                {
                    "worker_think_policy": body.think_policy.strip().lower(),
                    "worker_think_policy_from_task": body.think_policy_from_task,
                    "worker_think_off_after_seconds": body.think_off_after_seconds,
                    "worker_think_off_after_steps": body.think_off_after_steps,
                },
            )
        except ValueError as exc:
            raise RunnerError("bad_thinking_json", str(exc), 422) from None
        return await manager(request).start(
            StartRequest(
                input=body.input,
                model=body.model,
                provider=body.provider,
                session_id=body.session_id or x_hermes_session_id,
                working_directory=body.working_directory or x_hermes_working_directory,
                role=body.role or x_ahawr_role,
                think_policy=thinking["worker_think_policy"],
                think_policy_from_task=thinking["worker_think_policy_from_task"],
                think_off_after_seconds=thinking["worker_think_off_after_seconds"],
                think_off_after_steps=thinking["worker_think_off_after_steps"],
                think_profile=body.think_profile,
                features_json=body.features_json,
                thinking_json=body.thinking_json,
                mission_id=body.mission_id,
                task_id=body.task_id,
                attempt=body.attempt,
                parent_run=body.parent_run,
                architect_run=body.architect_run,
                execution_id=body.execution_id,
                task_index=body.task_index,
            )
        )

    if settings.think_proxy:  # no route at all while the setting is off

        def think_mode() -> str | None:
            flag = manager_of(app).think_flag
            return flag() if flag is not None else None

        app.include_router(
            build_think_proxy_router(
                lambda name: manager_of(app).provider_profile(name),
                lambda: manager_of(app).store.think_providers,
                think_mode,
                repair=settings.think_proxy_repair,
                feedback=settings.think_proxy_feedback,
                sampling=lambda name: settings.think_proxy_sampling.get(name.lower(), {}),
            )
        )

    # Read-only run list and activity (the dashboard's data), e.g. for scripts or n8n.
    app.include_router(
        build_router(lambda: manager_of(app)), prefix="/v1", dependencies=[Depends(authorize)]
    )

    @app.get("/v1/runs/{run_id}", dependencies=[Depends(authorize)])
    async def get_run(run_id: str, request: Request) -> dict[str, Any]:
        return manager(request).get(run_id)

    @app.post("/v1/runs/{run_id}/cancel", dependencies=[Depends(authorize)])
    async def cancel_run(run_id: str, request: Request) -> dict[str, Any]:
        return await manager(request).cancel(run_id)

    # Mission export, keyed by any run id of the graph (T040).  Both routes sit behind
    # the board's own ``mission_export`` flag: with the flag off they answer exactly as
    # a path nothing mounted (a 404), and the dashboard's single-run export route
    # (``GET /api/runs/{run_id}/export``) keeps its URL and its response shape.
    @app.get("/api/export/mission/{run_id}", response_model=None)
    async def mission_export_json(
        request: Request,
        run_id: str,
        authorization: str = Header(default=""),
        cursor: str = Query("", description=EXPORT_CURSOR_DESCRIPTION),
        max_runs: int = Query(EXPORT_RUNS_DEFAULT, ge=1, le=EXPORT_RUNS_MAX),
        max_event_pages: int = Query(
            EXPORT_EVENT_PAGES_DEFAULT, ge=0, le=mission_export.MAX_EVENT_PAGES
        ),
    ) -> dict[str, Any]:
        """One mission as JSON: the board row, the live plan, the run page the cursor
        points at, and the cursor that continues it.  A graph longer than ``max_runs`` is
        continued, never cut: the answer names the runs it left out and the cursor that
        reads them."""
        store, manager, mission = _mission_of_run(request, run_id)
        if not _feature_enabled(store, mission.mission_id, MISSION_EXPORT_FLAG):
            raise _flag_off_answer()  # flag off: the answer of a path nothing mounted
        authorize(authorization)
        _require_dashboard_header(request)
        document, continuation = _mission_export_page(
            store, manager, mission, cursor, max_runs, max_event_pages
        )
        return {**document, "continuation": continuation}

    @app.get("/api/export/mission/{run_id}/markdown")
    async def mission_export_markdown(
        request: Request,
        run_id: str,
        authorization: str = Header(default=""),
        cursor: str = Query("", description=EXPORT_CURSOR_DESCRIPTION),
        max_runs: int = Query(EXPORT_RUNS_DEFAULT, ge=1, le=EXPORT_RUNS_MAX),
        max_event_pages: int = Query(
            EXPORT_EVENT_PAGES_DEFAULT, ge=0, le=mission_export.MAX_EVENT_PAGES
        ),
    ) -> Response:
        """The same page as Markdown, with the runs the page left out named at the end."""
        store, manager, mission = _mission_of_run(request, run_id)
        if not _feature_enabled(store, mission.mission_id, MISSION_EXPORT_FLAG):
            raise _flag_off_answer()  # flag off: the answer of a path nothing mounted
        authorize(authorization)
        _require_dashboard_header(request)
        document, continuation = _mission_export_page(
            store, manager, mission, cursor, max_runs, max_event_pages
        )
        markdown = mission_export.render_mission_markdown(document) + _continuation_note(
            continuation
        )
        name = _export_download_name(mission, run_id, "md")
        return Response(
            content=markdown,
            media_type="text/markdown",
            headers={"Content-Disposition": f"attachment; filename={name}"},
        )

    if settings.run_stats_batch:  # no route mounted at all while the flag is off
        @app.post("/v1/runs/batch", dependencies=[Depends(authorize)])
        async def batch_runs(body: BatchRunBody, request: Request) -> dict[str, Any]:
            """A chunk of run ids answered at once: the records that exist, the ids with no row,
            and the compaction runs of the sessions those ids belong to."""
            return manager(request).load_runs_by_ids(body.run_ids)

    @app.get("/v1/providers", dependencies=[Depends(authorize)])
    async def list_providers(request: Request) -> dict[str, Any]:
        """The provider views and the engine names this runner offers: the board's provider
        save resolves the engine the form names through this answer (board_providers_api.py)."""
        registry: ProviderRegistry = request.app.state.provider_registry
        return {
            "providers": list(registry.views().values()),
            "engines": _offerable_engines(settings),
        }

    @app.get("/v1/providers/env-proposals", dependencies=[Depends(authorize)])
    async def env_provider_proposals(request: Request) -> dict[str, Any]:
        """The env provider blocks as import rows (name, base URL, key set or not); no key value."""
        registry: ProviderRegistry = request.app.state.provider_registry
        return {"providers": [env_provider_row(p) for p in registry.env_profiles().values()]}

    @app.post("/v1/providers/reload", dependencies=[Depends(authorize)])
    async def reload_providers(request: Request) -> dict[str, Any]:
        registry: ProviderRegistry = request.app.state.provider_registry
        registry.reload()
        return {
            "providers": list(registry.views().values()),
            "engines": _offerable_engines(settings),
        }

    @app.get("/v1/processes", dependencies=[Depends(authorize)])
    async def list_processes(request: Request) -> list[dict[str, Any]]:
        """The CLI processes this runner started, from its own registry (T011).
        Each entry has the pid, age, the run's session id, the run id and the run's
        status: no environment values and no command line."""
        return manager(request).list_processes()

    @app.post("/v1/processes/{pid}/terminate", dependencies=[Depends(authorize)])
    async def terminate_process(pid: int, request: Request) -> dict[str, Any]:
        """Stop one of the runner's own CLI processes by pid (T011). Refused with
        404 ``process_not_found`` (not in the registry, or foreign to this runner)
        and 409 ``run_active`` (the run is queued or running); answered with the
        terminate outcome otherwise."""
        result = await manager(request).terminate_pid(pid)
        outcome = result["outcome"]
        if outcome in ("not_found", "not_owned"):
            raise RunnerError(
                "process_not_found",
                f"Process {pid} is not tracked by this runner.",
                404,
            )
        if outcome == "run_active":
            raise RunnerError("run_active", f"Run {result['run_id']} is {result['status']}.", 409)
        return result

    @app.get("/v1/sessions/{session_id}", dependencies=[Depends(authorize)])
    async def get_session(session_id: str, request: Request) -> dict[str, Any]:
        runs = manager(request)
        session = runs.store.get_session(session_id)
        if not session:
            raise RunnerError("session_not_found", f"Session {session_id} not found.", 404)
        active = runs.store.active_run(session_id)
        return {**session, "active_run_id": active["run_id"] if active else ""}

    @app.get("/v1/sessions/{session_id}/digest", dependencies=[Depends(authorize)])
    async def digest(
        session_id: str, request: Request, max_chars: int = Query(12_000, ge=500, le=200_000)
    ) -> dict[str, Any]:
        """What the session already did, for continuing it in a fresh session."""
        runs = manager(request)
        if not runs.store.get_session(session_id):
            raise RunnerError("session_not_found", f"Session {session_id} not found.", 404)
        return session_digest(runs, session_id, max_chars)

    @app.get("/v1/search", dependencies=[Depends(authorize)])
    async def search_endpoint(
        request: Request,
        q: str = Query(""),
        limit: int = Query(DEFAULT_LIMIT, ge=0),
        role: list[str] = Query([]),  # noqa: B008
        model: list[str] = Query([]),  # noqa: B008
        provider: list[str] = Query([]),  # noqa: B008
        cwd: list[str] = Query([]),  # noqa: B008
        status: list[str] = Query([]),  # noqa: B008
        session_id: list[str] = Query([]),  # noqa: B008
    ) -> dict[str, Any]:
        """Search the per-run event logs (case-insensitive substring), the same filters the
        dashboard uses. Runs on a thread so a slow scan never blocks the event loop."""
        runs = manager(request)
        filters = {
            "role": role,
            "model": model,
            "provider": provider,
            "cwd": cwd,
            "status": status,
            "session_id": session_id,
        }
        result = await asyncio.to_thread(
            run_search,
            runs.events.directory,
            q,
            filters,
            store=runs.store,
            limit=min(limit, MAX_LIMIT),
        )
        for found in result.get("runs", []):
            found["source"] = source_of(found.get("provider"), runs)
        return result

    @app.post("/v1/sessions/{session_id}/compact", dependencies=[Depends(authorize)])
    async def compact(
        session_id: str, request: Request, body: CompactBody | None = None
    ) -> dict[str, Any]:
        body = body or CompactBody()
        return await manager(request).compact(session_id, body.mode, body.min_tokens, body.model)

    @app.post("/v1/qa/requests", dependencies=[Depends(authorize)])
    def create_qa_request(body: QaRequestBody, request: Request) -> dict[str, Any]:
        layers: list[str] | None = list(body.layers) if body.layers else None
        created = qa_store(request).create(
            body.mission_id,
            body.working_directory,
            body.mode,
            body.nonce,
            layers,
            body.options,
        )
        return qa_store(request).request_dict(created)

    @app.get("/v1/qa/agent-fallbacks", dependencies=[Depends(authorize)])
    def qa_agent_fallbacks(
        request: Request, mission_id: str | None = None
    ) -> dict[str, Any]:
        return _qa_agent_role_answer(request.app.state.board_store, mission_id)

    @app.get("/v1/qa/requests", dependencies=[Depends(authorize)])
    def list_qa_requests(request: Request, status: QaStatus | None = None) -> list[dict[str, Any]]:
        store = qa_store(request)
        return [store.request_dict(item) for item in store.list_requests(status)]

    @app.get("/v1/qa/requests/{request_id}", dependencies=[Depends(authorize)])
    def get_qa_request(request_id: str, request: Request) -> dict[str, Any]:
        found = qa_store(request).get(request_id)
        if found is None:
            raise RunnerError("qa_request_not_found", f"QA request {request_id} not found.", 404)
        return qa_store(request).request_dict(found)

    @app.post("/v1/qa/requests/{request_id}/claim", dependencies=[Depends(authorize)])
    def claim_qa_request(request_id: str, request: Request) -> dict[str, Any]:
        with _qa_refusals(request_id):
            claimed = qa_store(request).request_dict(qa_store(request).claim(request_id))
        qa_run_record.start(manager(request), claimed)
        return claimed

    @app.post("/v1/qa/requests/{request_id}/result", dependencies=[Depends(authorize)])
    def finish_qa_request(request_id: str, body: QaResultBody, request: Request) -> dict[str, Any]:
        with _qa_refusals(request_id):
            finished = qa_store(request).request_dict(
                qa_store(request).finish(
                    request_id,
                    [
                        v if isinstance(v, str) else v.model_dump(exclude_none=True)
                        for v in body.verdicts
                    ],
                    body.error,
                )
            )
        qa_run_record.finish(manager(request), finished)
        return finished

    @app.post("/v1/report-facts", dependencies=[Depends(authorize)])
    def report_facts(body: ReportFactsBody, request: Request) -> dict[str, str]:
        workdir = manager(request).resolve_cwd(body.workdir)
        try:
            digest = parse_digest(body.digest)
            repo_facts = collect_repo_facts(workdir, body.since_ref)
            markdown = build_pack(digest, repo_facts, settings)
        except ValueError as exc:
            raise RunnerError("invalid_report_facts", str(exc)) from exc
        return {"markdown": markdown}

    if host_actions_on:
        host_notifier = Notifier()

        @app.post("/v1/host-actions", dependencies=[Depends(authorize)])
        async def create_host_action(request: Request) -> dict[str, Any]:
            body = await _json_body(request, HostActionBody)
            try:
                created = host_store(request).create(
                    body.action, body.service, body.reason, "worker"
                )
            except WhitelistError as exc:
                raise RunnerError("host_action_refused", str(exc), 400) from None
            except HostActionStoreFullError as exc:
                raise RunnerError("host_action_store_full", str(exc), 409) from None
            if created.tier == TIER_CONFIRM:
                await _send_confirm_notice(host_notifier, created)
            return asdict(created)

        @app.get("/v1/host-actions", dependencies=[Depends(authorize)])
        def list_host_actions(
            request: Request, status: HostActionState | None = None
        ) -> list[dict[str, Any]]:
            return [asdict(item) for item in host_store(request).list_requests(status)]

        @app.get("/v1/host-actions/{action_id}", dependencies=[Depends(authorize)])
        def get_host_action(action_id: str, request: Request) -> dict[str, Any]:
            found = host_store(request).get(action_id)
            if found is None:
                raise RunnerError(
                    "host_action_not_found", f"host action {action_id} not found.", 404
                )
            return asdict(found)

        @app.post("/v1/host-actions/claim", dependencies=[Depends(authorize)])
        def claim_host_action(request: Request) -> dict[str, Any]:
            claimed = host_store(request).claim()
            if claimed is None:
                raise RunnerError(
                    "host_action_none_ready", "No confirmed host action to claim.", 409
                )
            return asdict(claimed)

        @app.post("/v1/host-actions/{action_id}/result", dependencies=[Depends(authorize)])
        async def finish_host_action(action_id: str, request: Request) -> dict[str, Any]:
            body = await _json_body(request, HostActionResultBody)
            with _host_action_refusals(action_id):
                return asdict(host_store(request).report(action_id, body.ok, body.message))

        @app.post(
            "/v1/host-actions/{action_id}/operator", dependencies=[Depends(authorize_operator)]
        )
        async def operator_host_action(action_id: str, request: Request) -> dict[str, Any]:
            body = await _json_body(request, HostActionOperatorBody)
            with _host_action_refusals(action_id):
                if body.approved:
                    return asdict(host_store(request).confirm(action_id))
                return asdict(host_store(request).reject(action_id))

    if engine_login_on:

        def login_of(request: Request) -> EngineLogin:
            return request.app.state.engine_login  # type: ignore[no-any-return]

        def login_answer(call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
            try:
                return call()
            except LoginError as exc:
                raise RunnerError(exc.code, exc.message, exc.status) from None

        @app.get("/v1/engine-login/{engine}", dependencies=[Depends(authorize_operator)])
        def engine_login_status(engine: str, request: Request) -> dict[str, Any]:
            return login_answer(lambda: login_of(request).status(engine))

        @app.post("/v1/engine-login/{engine}/start", dependencies=[Depends(authorize_operator)])
        async def engine_login_start(engine: str, request: Request) -> dict[str, Any]:
            return login_answer(lambda: login_of(request).start(engine))

        @app.post("/v1/engine-login/{engine}/code", dependencies=[Depends(authorize_operator)])
        async def engine_login_code(engine: str, request: Request) -> dict[str, Any]:
            body = await _json_body(request, EngineLoginCodeBody)
            return login_answer(lambda: login_of(request).submit_code(engine, body.code))

        @app.post("/v1/engine-login/{engine}/cancel", dependencies=[Depends(authorize_operator)])
        async def engine_login_cancel(engine: str, request: Request) -> dict[str, Any]:
            return login_answer(lambda: login_of(request).cancel(engine))

    return app
