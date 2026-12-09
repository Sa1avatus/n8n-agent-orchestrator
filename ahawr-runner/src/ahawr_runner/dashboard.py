"""AHAWR dashboard: every agent run in one place.

It merges two sources:

* ahawr-runner (``DASHBOARD_RUNNER_URL``): Claude Code runs of every role and provider;
* a Hermes Agent API server (``DASHBOARD_HERMES_URL`` + ``DASHBOARD_HERMES_API_KEY``): the
  Hermes sessions of the Hermes variant of AHAWR.

It runs in its own container: the Hermes key must not sit in ahawr-runner, whose Worker runs
arbitrary commands. Besides reading, it can only stop a ahawr-runner run (cancelling an n8n
execution leaves the run going). It answers only to ``DASHBOARD_HOSTS`` (publish it on
127.0.0.1 only), and the stop request must carry the ``X-AHAWR-Dashboard`` header, which a
page on another site cannot send without a CORS preflight that the dashboard never allows.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import shutil
import socket
import sys
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response

from . import board_api, export, settings_defaults
from .board import BoardStore
from .board_common import _unavailable
from .board_ops_api import add_ops_routes
from .board_ops_store import InMemoryOpsStore
from .board_ops_store_pg import UnavailableOpsStore, get_ops_store
from .board_pg import DSN_ENV, UnavailableBoardStore, get_board_store
from .board_providers_api import add_provider_routes
from .board_stats import _mission_run_ids
from .config import (
    DASHBOARD_BIND_HOST,
    DASHBOARD_PORT,
    RUN_TASK_LIST_PANEL_FLAG,
    RUNS_LIST_DEFAULT_ROWS,
    RUNS_LIST_MAX_ROWS,
    SEARCH_DEFAULT_ROWS,
    SEARCH_MAX_ROWS,
    _bool,
)
from .dashboard_auth import AuthGuard, login_routes, request_is_readonly
from .dashboard_auth_config import DashboardAuthSettings, validate_startup
from .dashboard_auth_limit import LoginLimiter
from .engine_login import ENGINES as LOGIN_ENGINES
from .engine_login import engine_login_enabled
from .features_config import parse_features
from .guard_heartbeat import HeartbeatSettings, HostHeartbeatGuard
from .guard_queue import (
    STALL_MINUTES_DEFAULT,
    STALL_RUNS_LIMIT,
    MissionNoticeGuard,
    SeenStore,
    StallGuard,
)
from .guard_relay import TelegramRelay
from .guard_restart import QueueRestartGuard
from .guards import (
    Finding,
    Guard,
    GuardSettings,
    GuardSupervisor,
    Notifier,
)
from .guards_history import WINDOWS_S, GuardHistory
from .host_actions import host_actions_enabled
from .provider_icons import ICONS_FILE_NAME, ProviderIcons
from .provider_registry import (
    OPENCODE_ENGINE_FLAG,
    OPENCODE_TEMPLATE_NAME,
    available_templates,
)
from .provider_secrets import ProviderSecrets
from .qa_fixture import board_store_from_rows, load_fixture
from .remote_manager import RemoteRunManager
from .run_totals import RunTotals, totals_dsn
from .sources import HERMES_PREFIX, HermesSource, RunnerSource, SourceError

logger = logging.getLogger("ahawr_runner.dashboard")
QA_FIXTURE_ENV = "DASHBOARD_QA_FIXTURE"
# Fail-closed bind used when AHAWR_DASHBOARD_BIND is unset or empty (see main()).
LOOPBACK_BIND_HOST = "127.0.0.1"
#: the srcstate entry the OpenCode probe answers, and the reason codes its off answers carry
#: (the dashboard.html label reads them through dashboard.srcstate.opencode.reason.<code>)
OPENCODE_SOURCE_KEY = "opencode"
OPENCODE_BINARY_NAME = "opencode"
REASON_ENGINE_DISABLED = "engine_disabled"
REASON_BINARY_NOT_INSTALLED = "not_installed"
REASON_PROVIDER_MISSING = "provider_missing"
#: reason code of a stop Hermes refuses: the dashboard 'hermes:' id holds a session id and
#: the gateway stops only run ids (docs/hermes-dashboard-parity.md, "Stop for Hermes")
HERMES_STOP_REASON = "no_session_stop_route"
#: what the UI can show under the error: where the operator can stop the run instead
HERMES_STOP_ALTERNATIVES = (
    "stop the session in the Hermes app itself",
    "stop the board mission that owns the run",
    "stop the n8n execution of the run",
)
#: the fields /api/filter-values counts distinct values from, and the runs tab offers as filters
RUN_FILTER_FIELDS = ("source", "provider", "role", "status", "model", "session_id", "cwd")


@dataclass(frozen=True)
class DashboardSettings:
    runner_url: str = settings_defaults.runner_url()
    runner_api_key: str = ""
    host_actions_operator_key: str = ""
    hermes_url: str = ""
    hermes_api_key: str = ""
    hermes_session_source: str = ""
    hosts: tuple[str, ...] = ("localhost", "127.0.0.1")
    timeout_seconds: float = 15.0
    providers_db: bool = False
    secrets_file: Path | None = None

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> DashboardSettings:
        env = dict(os.environ if env is None else env)
        hosts = [h.strip() for h in env.get("DASHBOARD_HOSTS", "").split(",") if h.strip()]
        return cls(
            runner_url=env.get("DASHBOARD_RUNNER_URL", cls.runner_url).strip(),
            runner_api_key=env.get("DASHBOARD_RUNNER_API_KEY", "").strip(),
            host_actions_operator_key=env.get(
                "CLAUDE_RUNNER_HOST_ACTIONS_OPERATOR_KEY", ""
            ).strip(),
            hermes_url=env.get("DASHBOARD_HERMES_URL", "").strip(),
            hermes_api_key=env.get("DASHBOARD_HERMES_API_KEY", "").strip(),
            hermes_session_source=env.get("DASHBOARD_HERMES_SOURCE", "").strip(),
            hosts=tuple(hosts) or cls.hosts,
            providers_db=env.get("CLAUDE_RUNNER_PROVIDERS_DB", "").strip() in ("1", "true"),
            secrets_file=(
                Path(env["CLAUDE_RUNNER_SECRETS_FILE"])
                if env.get("CLAUDE_RUNNER_SECRETS_FILE")
                else None
            ),
        )


_HOST_ACTION_ID = re.compile(r"[0-9a-f]{32}")

#: the panel block of the run task list, marked like the ops tab so the page build can strip it
#: when the ``run_task_list_panel`` flag is off (docs/task-list-panel.md, section 6)
_RUN_TASK_LIST_PANEL_MARKUP = re.compile(
    r"<!--run-task-list-panel-->.*?<!--/run-task-list-panel-->\n?",
    re.DOTALL,
)


async def runner_host_action(
    settings: DashboardSettings,
    method: str,
    path: str,
    key: str,
    *,
    params: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    try:
        async with httpx.AsyncClient(timeout=settings.timeout_seconds) as client:
            response = await client.request(
                method,
                settings.runner_url + path,
                params=params,
                json=body,
                headers={"Authorization": f"Bearer {key}"},
            )
    except httpx.HTTPError as exc:
        return 502, {"error": _describe_error(exc)}
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, {"error": "runner returned no JSON"}


async def _host_action_decision(
    settings: DashboardSettings, request_id: str, approved: bool
) -> JSONResponse:
    code, payload = await runner_host_action(
        settings,
        "POST",
        f"/v1/host-actions/{request_id}/operator",
        settings.host_actions_operator_key,
        body={"approved": approved},
    )
    return JSONResponse(payload, status_code=code)


def create_dashboard_app(
    settings: DashboardSettings | None = None, transport: httpx.AsyncBaseTransport | None = None
) -> FastAPI:
    settings = settings or DashboardSettings.from_env()
    auth_settings = DashboardAuthSettings.from_env(dict(os.environ))
    qa_fixture = _qa_fixture_path(dict(os.environ))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with httpx.AsyncClient(
            timeout=settings.timeout_seconds, transport=transport
        ) as client:
            app.state.runner = (
                RunnerSource(client, settings.runner_url, settings.runner_api_key)
                if settings.runner_url
                else None
            )
            app.state.hermes = (
                HermesSource(
                    client,
                    settings.hermes_url,
                    settings.hermes_api_key,
                    settings.hermes_session_source,
                )
                if settings.hermes_url
                else None
            )
            # the guard supervisor starts here and stops at shutdown (matching
            # the runner's lifespan): DASHBOARD_GUARDS unset, no tasks run
            guard_settings = GuardSettings.from_env()
            history = (
                GuardHistory(
                    os.path.join(guard_settings.state_dir, "guards_history.json")
                    if guard_settings.state_dir
                    else ""
                )
                if guard_settings.tab
                else None
            )
            app.state.guards = GuardSupervisor(
                guard_settings,
                _build_guards(
                    guard_settings,
                    Notifier(),
                    app.state.runner,
                    lambda: _active_missions(app),
                ),
                Notifier(),
                history,
            )
            await app.state.guards.start()
            warm_stop = board_api.start_summary_warm(app)
            # the engine snapshot collector is a guard-style watcher: it starts only
            # when stats_engine_sampler is on, and the stop event ends its bounded loop
            engine_stop = board_api.start_engine_collector(app)
            project_stats_stop = board_api.start_project_stats_warm(app)
            try:
                yield
            finally:
                engine_stop.set()
                project_stats_stop.set()
                warm_stop.set()
                await app.state.guards.stop()

    app = FastAPI(
        title="AHAWR dashboard", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(settings.hosts) + list(auth_settings.extra_hosts),
    )
    app.add_middleware(AuthGuard, settings=auth_settings)
    page = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")
    if _bool(dict(os.environ), "DASHBOARD_OPS_TAB", False):
        page = re.sub(r"<!--/?ops-tab-->\n", "", page)
    else:
        page = re.sub(r"<!--ops-tab-->\n.*?<!--/ops-tab-->\n", "", page, flags=re.DOTALL)

    # Mutation routes (POST/PUT/DELETE under /api/board and /api/host-actions) require the
    # X-AHAWR-Dashboard header as cancel_run does; read-only routes are open.
    async def board_header_guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        path = request.url.path
        if (
            path.startswith(("/api/board/", "/api/host-actions/", "/api/engine-login/"))
            and request.method in ("POST", "PUT", "DELETE")
            and request.headers.get("x-ahawr-dashboard") != "1"
        ):
            return JSONResponse({"error": "missing X-AHAWR-Dashboard header"}, status_code=403)
        return await call_next(request)

    app.middleware("http")(board_header_guard)
    app.routes.extend(login_routes(auth_settings, LoginLimiter()))
    if qa_fixture is not None:
        app.state.board_store = board_store_from_rows(load_fixture(qa_fixture))
    board_api.add_board_routes(app, settings)
    if _bool(dict(os.environ), "DASHBOARD_OPS_TAB", False):
        add_ops_routes(app, settings)  # the Control tab and run-now talk to these routes
    if settings.providers_db:
        secrets_path = settings.secrets_file or Path("provider-secrets.json")
        secrets = ProviderSecrets(secrets_path)

        def runner_env_providers() -> list[dict[str, Any]]:
            """Ask the runner, which holds the env provider blocks, for the import rows."""
            try:
                response = httpx.get(
                    settings.runner_url + "/v1/providers/env-proposals",
                    headers=(
                        {"Authorization": f"Bearer {settings.runner_api_key}"}
                        if settings.runner_api_key
                        else {}
                    ),
                    timeout=settings.timeout_seconds,
                )
                response.raise_for_status()
                return list(response.json()["providers"])
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                logger.warning("env provider list from the runner failed: %s", _describe_error(exc))
                return []

        icons = ProviderIcons(secrets_path.with_name(ICONS_FILE_NAME))
        add_provider_routes(app, secrets, env_source=runner_env_providers, icons=icons)
    if getattr(app.state, "manager", None) is None:
        # the board statistics read runs through a RunManager-like object; the dashboard has no
        # runner database, so it reads the runner over HTTP
        reports_url = totals_dsn()
        app.state.manager = RemoteRunManager(
            settings.runner_url,
            settings.runner_api_key,
            totals=RunTotals(reports_url) if reports_url else None,
        )

    def sources(request: Request) -> list[Any]:
        return [s for s in (request.app.state.runner, request.app.state.hermes) if s]

    @app.get("/api/ui-mode")
    async def ui_mode(request: Request) -> dict[str, bool]:
        return {"readonly": request_is_readonly(auth_settings, request)}

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> HTMLResponse:
        # Off means no panel markup and no fetch of its rows: the page answers byte-for-byte as
        # before, since dashboard.html carries no such block until the panel ships.
        body = page
        if not _run_task_list_panel_enabled(board_api.live_store(request.app)):
            body = _RUN_TASK_LIST_PANEL_MARKUP.sub("", body)
        return HTMLResponse(body, headers={"Cache-Control": "no-store"})

    # Board static assets: board*.js, board*.css and board*.html (created by
    # T017-T020), plus the glass layer glass.css (T015) and any future
    # glass*.js. Anything else is 404; a file that does not exist yet is 404
    # with a short message, so the app still starts.
    _board_static = re.compile(r"^(?:board[a-z0-9_]*|glass[a-z0-9_]*)[.](js|css|html)$")
    _board_media = {
        "js": "application/javascript",
        "css": "text/css; charset=utf-8",
        "html": "text/html; charset=utf-8",
    }

    @app.get("/static/{name}", response_class=Response)
    async def board_static(name: str) -> Response:
        m = _board_static.fullmatch(name)
        if m is None:
            return Response("unknown static file", status_code=404)
        filename = m.group(0)
        try:
            body = resources.files("ahawr_runner").joinpath(filename).read_bytes()
        except (FileNotFoundError, LookupError):
            return Response("board static file not found", status_code=404)
        return Response(
            body, media_type=_board_media[m.group(1)], headers={"Cache-Control": "no-store"}
        )

    @app.get("/healthz")
    async def healthz(request: Request) -> dict[str, Any]:
        return {"status": "ok", "sources": [s.name for s in sources(request)]}

    # Public install metadata: no run data, no service worker, no caching.
    @app.get("/manifest.json")
    async def manifest() -> Response:
        body = resources.files("ahawr_runner").joinpath("dashboard_manifest.json").read_bytes()
        return Response(body, media_type="application/manifest+json")

    @app.get("/icon.svg")
    async def icon() -> Response:
        body = resources.files("ahawr_runner").joinpath("dashboard_icon.svg").read_bytes()
        return Response(body, media_type="image/svg+xml")

    @app.get("/api/guards")
    async def api_guards(request: Request) -> dict[str, Any]:
        """The guard supervisor's state: whether it is enabled, dry-run mode,
        and each guard's name, status, last run, last result, last action and
        error count. The host heartbeat entries (docker_watchdog and
        gpu_power_governor) appear only when the supervisor is enabled.
        It carries no environment values."""
        state = request.app.state.guards.state()
        body: dict[str, Any] = {
            "enabled": request.app.state.guards.settings.master,
            "dry_run": state["dry_run"],
            "running": state["running"],
            "guards": list(state["guards"].values()),
        }
        if request.app.state.guards.settings.master:
            body["heartbeats"] = _heartbeat_entries(
                request.app.state.guards.guards, request.app.state.guards.settings
            )
        history = request.app.state.guards.history
        if history is not None:
            body["tab"] = True
            body["history_summary"] = history.summary()
            for guard in body["guards"]:
                guard["health"] = history.health(guard["name"], guard["health_window"])
        if request.app.state.guards.settings.master:  # off: the body keeps its previous shape
            body["edit"] = request.app.state.guards.settings.edit
            body["windows"] = list(WINDOWS_S)
        return body

    @app.put("/api/guards/{name}")
    async def api_guard_update(name: str, request: Request) -> dict[str, Any]:
        """Change one guard at run time: ``enabled``, ``interval_s`` (seconds) and
        ``health_window`` (1h, 24h or 7d). Needs DASHBOARD_GUARDS_EDIT=1 and the dashboard
        header."""
        supervisor = request.app.state.guards
        if request.headers.get("x-ahawr-dashboard") != "1":
            raise HTTPException(status_code=403, detail="missing X-AHAWR-Dashboard header")
        if not supervisor.settings.edit:
            raise HTTPException(status_code=403, detail="guard editing is off")
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="the body must be a JSON object")
        try:
            await supervisor.apply_override(
                name,
                enabled=body.get("enabled"),
                interval=body.get("interval_s"),
                health_window=body.get("health_window"),
            )
        except KeyError:
            raise HTTPException(status_code=404, detail=f"unknown guard {name!r}") from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"guard": supervisor.state()["guards"][name]}

    @app.get("/api/guards/history")
    async def api_guards_history(request: Request, window: str = "24h") -> dict[str, Any]:
        """Checks of every guard inside the window (1h, 24h or 7d), thinned; empty
        unless the Guards tab is on.  It carries no environment values."""
        history = request.app.state.guards.history
        if history is None:
            return {"window": window, "guards": {}}
        if window not in WINDOWS_S:
            raise HTTPException(status_code=422, detail="window must be 1h, 24h or 7d")
        return {"window": window, "guards": history.window(window)}

    engine_login_on = engine_login_enabled()

    async def engine_login_call(
        method: str, engine: str, tail: str = "", body: dict[str, Any] | None = None
    ) -> Any:
        if not engine_login_on or engine not in LOGIN_ENGINES:
            return JSONResponse({"error": "engine sign-in is off"}, status_code=404)
        code, payload = await runner_host_action(
            settings,
            method,
            f"/v1/engine-login/{engine}{tail}",
            settings.host_actions_operator_key,
            body=body,
        )
        return JSONResponse(payload, status_code=code)

    @app.get("/api/engine-login")
    async def api_engine_login_flag() -> dict[str, Any]:
        return {"enabled": engine_login_on, "engines": list(LOGIN_ENGINES)}

    @app.get("/api/engine-login/{engine}")
    async def api_engine_login_status(engine: str) -> Any:
        return await engine_login_call("GET", engine)

    @app.post("/api/engine-login/{engine}/start")
    async def api_engine_login_start(engine: str) -> Any:
        return await engine_login_call("POST", engine, "/start", {})

    @app.post("/api/engine-login/{engine}/code")
    async def api_engine_login_code(engine: str, request: Request) -> Any:
        try:
            payload = await request.json()
        except ValueError:
            return JSONResponse({"error": "body must be JSON"}, status_code=422)
        code = payload.get("code") if isinstance(payload, dict) else None
        if not isinstance(code, str):
            return JSONResponse({"error": "code must be a string"}, status_code=422)
        return await engine_login_call("POST", engine, "/code", {"code": code})

    @app.post("/api/engine-login/{engine}/cancel")
    async def api_engine_login_cancel(engine: str) -> Any:
        return await engine_login_call("POST", engine, "/cancel", {})

    host_actions_on = host_actions_enabled()

    @app.get("/api/host-actions")
    async def api_host_actions(status: str = "") -> Any:
        if not host_actions_on:
            return {"enabled": False}
        code, payload = await runner_host_action(
            settings,
            "GET",
            "/v1/host-actions",
            settings.runner_api_key,
            params={"status": status} if status else None,
        )
        if code != 200:
            return JSONResponse(payload, status_code=code)
        return {"enabled": True, "requests": payload}

    @app.post("/api/host-actions/{request_id}/confirm")
    async def api_host_action_confirm(request_id: str) -> Any:
        if not host_actions_on or _HOST_ACTION_ID.fullmatch(request_id) is None:
            return JSONResponse({"error": "host action not found"}, status_code=404)
        code, found = await runner_host_action(
            settings, "GET", f"/v1/host-actions/{request_id}", settings.runner_api_key
        )
        if code != 200:
            return JSONResponse(found, status_code=code)
        if found.get("tier") != "CONFIRM" or found.get("state") != "pending":
            return JSONResponse(
                {"error": "only a pending CONFIRM-tier host action can be confirmed"},
                status_code=409,
            )
        return await _host_action_decision(settings, request_id, approved=True)

    @app.post("/api/host-actions/{request_id}/reject")
    async def api_host_action_reject(request_id: str) -> Any:
        if not host_actions_on or _HOST_ACTION_ID.fullmatch(request_id) is None:
            return JSONResponse({"error": "host action not found"}, status_code=404)
        return await _host_action_decision(settings, request_id, approved=False)

    @app.get("/api/runs")
    async def list_runs(
        request: Request,
        limit: int = Query(RUNS_LIST_DEFAULT_ROWS, ge=1, le=RUNS_LIST_MAX_ROWS),
        session_id: list[str] = Query([]),  # noqa: B008
        role: list[str] = Query([]),  # noqa: B008
        status: list[str] = Query([]),  # noqa: B008
        model: list[str] = Query([]),  # noqa: B008
        provider: list[str] = Query([]),  # noqa: B008
        cwd: list[str] = Query([]),  # noqa: B008
        source: list[str] = Query([]),  # noqa: B008
        mission: str = "",
    ) -> Any:
        # repeated values of one field are matched with OR; fields combine with AND
        mission_runs: set[str] | None = None
        if mission:
            store = board_api.live_store(request.app)
            refuse = _unavailable(store)
            if refuse is not None:
                return JSONResponse(refuse, status_code=503)
            found = store.get_mission(mission)
            mission_runs = set(_mission_run_ids(store, found.state_namespace)) if found else set()
        values: dict[str, set[str]] = {}
        for field, seen in (
            ("model", model),
            ("provider", provider),
            ("cwd", cwd),
            ("role", role),
            ("status", status),
        ):
            values[field] = {v for v in seen if v}
        hermes_sessions = {
            v.removeprefix(HERMES_PREFIX) for v in session_id if v.startswith(HERMES_PREFIX)
        }
        runner_sessions = {v for v in session_id if v and not v.startswith(HERMES_PREFIX)}
        chosen = sources(request)
        if hermes_sessions or runner_sessions:  # a session belongs to exactly one source
            chosen = [
                s
                for s in chosen
                if (isinstance(s, HermesSource) and hermes_sessions)
                or (not isinstance(s, HermesSource) and runner_sessions)
            ]
        # role/status/model/provider/cwd are matched after the fetch, so the sources are
        # not narrowed by them (narrowing by role[0] would drop the other role values)
        fetch = RUNS_LIST_MAX_ROWS if any(values.values()) or mission else limit
        # each source serves the sessions of its kind (the 'hermes:' prefix is
        # stripped before the call); with no session of its kind it is read unfiltered
        calls: list[tuple[Any, Any]] = []
        for s in chosen:
            is_hermes = isinstance(s, HermesSource)
            ids = [
                v.removeprefix(HERMES_PREFIX) if is_hermes else v
                for v in session_id
                if v.startswith(HERMES_PREFIX) == is_hermes
            ] or [""]
            calls.extend((s, s.list_runs(fetch, sid, "", "")) for sid in ids)
        results = await asyncio.gather(*(c[1] for c in calls), return_exceptions=True)
        runs: list[dict[str, Any]] = []
        states: dict[str, str] = {}
        for (src, _), result in zip(calls, results, strict=True):
            if isinstance(result, BaseException):
                states[src.name] = _describe_error(result)
            else:
                states.setdefault(src.name, "ok")
                runs += result
        states[OPENCODE_SOURCE_KEY] = opencode_source_status(board_api.live_store(request.app))
        runs = _runs_match([_with_display_status(r) for r in runs], values)
        runs = _runs_from(runs, source)
        if mission_runs is not None:
            runs = [r for r in runs if r.get("run_id") in mission_runs]
        runs.sort(key=lambda r: str(r.get("updated_at") or r.get("created_at") or ""), reverse=True)
        return {"runs": runs[:limit], "sources": states}

    @app.get("/api/filter-values")
    async def filter_values(request: Request) -> dict[str, Any]:
        """The selectable filter values for the Runs tab, derived from the fetched run records.

        Every field maps a value to the number of run records carrying it; counts are per
        record, not per session group. There is no static list here: a role, provider or
        status no source has used yet is selectable as soon as a record carries it.
        """
        calls: list[tuple[Any, Any]] = [
            (s, s.list_runs(RUNS_LIST_MAX_ROWS, "", "", "")) for s in sources(request)
        ]
        results = await asyncio.gather(*(c[1] for c in calls), return_exceptions=True)
        runs: list[dict[str, Any]] = []
        states: dict[str, str] = {}
        for (src, _), result in zip(calls, results, strict=True):
            if isinstance(result, BaseException):
                states[src.name] = _describe_error(result)
            else:
                states.setdefault(src.name, "ok")
                runs += [_with_display_status(r) for r in result]
        return {"total": len(runs), "values": _distinct_filter_values(runs), "sources": states}

    async def fetch_events(request: Request, run_id: str, after: int = 0) -> Any:
        """The run's activity, or a JSONResponse error."""
        src = (
            request.app.state.hermes
            if run_id.startswith(HERMES_PREFIX)
            else request.app.state.runner
        )
        if src is None:
            return JSONResponse({"error": "source not configured"}, status_code=404)
        try:
            body = await src.events(run_id, after)
        except (SourceError, httpx.HTTPError) as exc:
            return JSONResponse({"error": _describe_error(exc)}, status_code=502)
        if body is None:
            return JSONResponse({"error": f"run {run_id} not found"}, status_code=404)
        return body

    @app.get("/api/search")
    async def api_search(
        request: Request,
        q: str = Query(""),
        limit: int = Query(SEARCH_DEFAULT_ROWS, ge=1, le=SEARCH_MAX_ROWS),
        role: list[str] = Query([]),  # noqa: B008
        model: list[str] = Query([]),  # noqa: B008
        provider: list[str] = Query([]),  # noqa: B008
        cwd: list[str] = Query([]),  # noqa: B008
        status: list[str] = Query([]),  # noqa: B008
        session_id: list[str] = Query([]),  # noqa: B008
        source: list[str] = Query([]),  # noqa: B008
    ) -> dict[str, Any]:
        query = q.strip()
        if len(query) < 2:
            return {"runs": [], "incomplete": False, "note": "query too short"}
        chosen = sources(request)
        calls = [
            (
                s,
                s.search(query, limit, role, model, provider, cwd, status, session_id),
            )
            for s in chosen
        ]
        results = await asyncio.gather(*(c[1] for c in calls), return_exceptions=True)
        runs: list[dict[str, Any]] = []
        states: dict[str, str] = {}
        incomplete = False
        note: str | None = None
        for (src, _), result in zip(calls, results, strict=True):
            if isinstance(result, BaseException):
                states[src.name] = _describe_error(result)
            else:
                states.setdefault(src.name, "ok")
                runs += result.get("runs", [])
                if result.get("incomplete"):
                    incomplete = True
                if result.get("note") and not note:
                    note = result["note"]
        states[OPENCODE_SOURCE_KEY] = opencode_source_status(board_api.live_store(request.app))
        runs = _runs_from(runs, source)
        runs.sort(key=lambda r: str(r.get("started_at") or r.get("created_at") or ""), reverse=True)
        return {"runs": runs[:limit], "incomplete": incomplete, "sources": states, "note": note}

    @app.get("/api/runs/{run_id}/events")
    async def run_events(request: Request, run_id: str, after: int = Query(0, ge=0)) -> Any:
        return await fetch_events(request, run_id, after)

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel_run(request: Request, run_id: str) -> Any:
        if request.headers.get("x-ahawr-dashboard") != "1":
            return JSONResponse({"error": "missing X-AHAWR-Dashboard header"}, status_code=403)
        if request_is_readonly(auth_settings, request):
            return JSONResponse({"error": "dashboard is in read-only mode"}, status_code=403)
        if run_id.startswith(HERMES_PREFIX):
            hermes = request.app.state.hermes
            if hermes is None:
                return JSONResponse({"error": "source not configured"}, status_code=404)
            try:
                body = await hermes.cancel(run_id)
            except (SourceError, httpx.HTTPError) as exc:
                return _hermes_stop_refusal(_describe_error(exc))
            if body is None:
                return _hermes_stop_refusal(
                    f"Hermes: no gateway run with id {run_id.removeprefix(HERMES_PREFIX)}"
                )
            return body
        runner = request.app.state.runner
        if runner is None:
            return JSONResponse({"error": "source not configured"}, status_code=404)
        try:
            body = await runner.cancel(run_id)
        except (SourceError, httpx.HTTPError) as exc:
            return JSONResponse({"error": _describe_error(exc)}, status_code=502)
        if body is None:
            return JSONResponse({"error": f"run {run_id} not found"}, status_code=404)
        return body

    @app.get("/api/runs/{run_id}/export")
    async def export_run(request: Request, run_id: str, format: str = "md") -> Any:
        body = await fetch_events(request, run_id)
        if isinstance(body, JSONResponse):
            return body
        return _download(body["run"], [body], format, body["run"].get("session_id", ""))

    @app.get("/api/sessions/{session_id}/export")
    async def export_session(request: Request, session_id: str, format: str = "md") -> Any:
        """Every run of a session, oldest first (a Hermes session is one run)."""
        if session_id.startswith(HERMES_PREFIX):
            ids = [session_id]
        else:
            runner = request.app.state.runner
            if runner is None:
                return JSONResponse({"error": "source not configured"}, status_code=404)
            try:
                runs = await runner.list_runs(500, session_id, "", "")
            except (SourceError, httpx.HTTPError) as exc:
                return JSONResponse({"error": _describe_error(exc)}, status_code=502)
            # ahawr-runner lists newest first (by creation, then insertion order)
            ids = [r["run_id"] for r in reversed(runs)]
        if not ids:
            return JSONResponse({"error": f"session {session_id} not found"}, status_code=404)
        items = []
        for run_id in ids:
            body = await fetch_events(request, run_id)
            if isinstance(body, JSONResponse):
                return body
            items.append(body)
        return _download(items[-1]["run"], items, format, session_id, whole_session=True)

    return app


def _download(
    run: dict[str, Any],
    items: list[dict[str, Any]],
    fmt: str,
    session_id: str,
    whole_session: bool = False,
) -> Response:
    """Markdown or JSON export as a file download."""
    prefix = "session-" if whole_session else ""
    runs = [{"run": item["run"], "events": item["events"]} for item in items]
    if fmt == "json":
        payload: dict[str, Any] = (
            {"session_id": session_id, "runs": runs} if whole_session else runs[0]
        )
        content = json.dumps(payload, ensure_ascii=False, indent=2)
        name, media = export.filename(run, "json", prefix), "application/json"
    else:
        content = (
            export.session_markdown(session_id, runs)
            if whole_session
            else export.run_markdown(runs[0]["run"], runs[0]["events"])
        )
        name, media = export.filename(run, "md", prefix), "text/markdown; charset=utf-8"
    return Response(
        content,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


def _with_display_status(run: dict[str, Any]) -> dict[str, Any]:
    """Queued and running rows keep their status; a superseded queued run shows as cancelled."""
    error = run.get("error")
    if isinstance(error, dict) and error.get("code") == "superseded":
        return {**run, "status": "cancelled"}
    return run


def _runs_from(runs: list[dict[str, Any]], wanted: list[str]) -> list[dict[str, Any]]:
    """Keep the runs whose ``source`` (claude-code, codex, hermes) is one of ``wanted``."""
    chosen = {v for v in wanted if v}
    return [r for r in runs if r.get("source") in chosen] if chosen else runs


def _runs_match(runs: list[dict[str, Any]], values: dict[str, set[str]]) -> list[dict[str, Any]]:
    """Filter runs after the sources have been read.

    Each field keeps its active values in ``values``; a run matches a field when its
    value (a missing provider/cwd counts as ``""``) is one of them (OR within a field,
    AND across fields).
    """
    active = {field: allowed for field, allowed in values.items() if allowed}
    if not active:
        return runs
    out: list[dict[str, Any]] = []
    for run in runs:
        for field, allowed in active.items():
            if str(run.get(field) or "") not in allowed:
                break
        else:
            out.append(run)
    return out


def _distinct_filter_values(runs: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Distinct values per filter field and how many run records carry each.

    Empty values are not offered; values sort by count descending, then by value.
    """
    counts: dict[str, Counter[str]] = {field: Counter() for field in RUN_FILTER_FIELDS}
    for run in runs:
        for field in RUN_FILTER_FIELDS:
            value = str(run.get(field) or "")
            if value:
                counts[field][value] += 1
    return {
        field: {
            value: count
            for value, count in sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))
        }
        for field, cnt in counts.items()
    }


def _describe_error(exc: BaseException) -> str:
    if isinstance(exc, httpx.ConnectError):
        return f"unreachable ({exc.request.url.host}:{exc.request.url.port})"
    if isinstance(exc, httpx.TimeoutException):
        return "timed out"
    return str(exc) or type(exc).__name__


def _hermes_stop_refusal(detail: str) -> JSONResponse:
    """400 with the reason Hermes refused the stop and the alternatives for the UI text."""
    return JSONResponse(
        {
            "error": detail,
            "reason": HERMES_STOP_REASON,
            "alternatives": list(HERMES_STOP_ALTERNATIVES),
        },
        status_code=400,
    )


def _opencode_engine_enabled(store: Any) -> bool:
    """The ``opencode_engine`` flag of the board: an unreachable store or an invalid
    ``features_json`` leaves it off, the same fail-closed read as ``_event_schema_enabled``."""
    try:
        features, errors = parse_features(
            (store.hermes_config() or {}).get("features_json"), None
        )
    except RuntimeError as exc:  # no board store behind the dashboard
        logger.warning("opencode_engine: %s", exc)
        return False
    if features is None:
        logger.warning("opencode_engine: invalid features_json: %s", "; ".join(errors))
        return False
    return bool(features[OPENCODE_ENGINE_FLAG]["enabled"])


def _run_task_list_panel_enabled(store: Any) -> bool:
    """The ``run_task_list_panel`` flag of the board (docs/task-list-panel.md, section 6).

    An unreachable store or an invalid ``features_json`` leaves it off, the same fail-closed
    read as ``_opencode_engine_enabled``; the defaults file states the flag as false."""
    try:
        features, errors = parse_features(
            (store.hermes_config() or {}).get("features_json"), None
        )
    except RuntimeError as exc:  # no board store behind the dashboard
        logger.warning("run_task_list_panel: %s", exc)
        return False
    if features is None:
        logger.warning("run_task_list_panel: invalid features_json: %s", "; ".join(errors))
        return False
    return bool(features[RUN_TASK_LIST_PANEL_FLAG]["enabled"])


def opencode_source_status(store: Any) -> str:
    """The srcstate answer of the OpenCode mark (docs/opencode-engine.md, "Status probe").

    Flag first, then PATH, then the provider templates: the disabled engine answers before
    anything is looked up, and a binary that is not on PATH is checked before the registry.
    The command is looked up only, never run."""
    if not _opencode_engine_enabled(store):
        return REASON_ENGINE_DISABLED
    if shutil.which(OPENCODE_BINARY_NAME) is None:
        return REASON_BINARY_NOT_INSTALLED
    for template in available_templates(opencode_engine_enabled=True):
        row: dict[str, Any] = dict(template)
        if row.get("name") != OPENCODE_TEMPLATE_NAME:
            continue
        if row.get("model") and row.get("base_url_from"):
            return "ok"
    return REASON_PROVIDER_MISSING


def _build_guards(
    settings: GuardSettings,
    notifier: Notifier,
    runner: RunnerSource | None = None,
    active_missions: Callable[[], list[str] | None] = lambda: None,
) -> list[Guard]:
    """The container guards of the supervisor.

    With ``settings.master`` off the list is empty: no guard is registered and
    no per-guard task is started.  Each guard is registered regardless of
    whether its source is configured: a missing source keeps the guard inert
    (unknown state, no action) instead of failing its check.  Paths and the
    DSN come from environment variable names only; their values are never
    logged or returned."""
    if not settings.master:
        return []
    env = dict(os.environ)
    guards: list[Guard] = []
    ops_store = _ops_store(env)
    guards.append(
        StallGuard(
            lambda: _runner_runs(runner),
            active_missions,
            notifier,
            interval=settings.interval("stall"),
            stall_minutes=_stall_minutes(env),
            dry_run=lambda: settings.dry_run_for("stall"),
        )
    )
    seen_path = env.get("DASHBOARD_GUARDS_QUEUE_STATE_PATH", "").strip()
    seen = SeenStore(seen_path) if seen_path else _EmptySeenStore()
    guards.append(
        MissionNoticeGuard(
            ops_store,
            _mission_events(env),
            seen,
            notifier,
            interval=settings.interval("mission_notice"),
            dry_run=lambda: settings.dry_run_for("mission_notice"),
        )
    )
    request_dir = env.get("DASHBOARD_GUARDS_QUEUE_REQUEST_DIR", "").strip()
    request_path = f"{request_dir}/queue_restart.req" if request_dir else ""
    guards.append(
        QueueRestartGuard(
            _queue_state(ops_store),
            request_path,
            interval=settings.interval("queue_restart"),
            dry_run=lambda: settings.dry_run_for("queue_restart"),
        )
    )
    guards.append(
        HostHeartbeatGuard(
            HeartbeatSettings.from_env(env),
            notifier,
            interval=settings.interval("host_heartbeat"),
            dry_run=lambda: settings.dry_run_for("host_heartbeat"),
        )
    )
    guards.append(_RelayGuard(settings, env))
    return guards


def _active_missions(app: FastAPI) -> list[str] | None:
    """State keys of the missions whose stored status is ``active``; ``None`` when the board
    store cannot be read."""
    try:
        states = board_api.live_store(app).list_live_states()
    except RuntimeError as exc:
        logger.warning("stall guard: the board store is not readable: %s", exc)
        return None
    return [state.state_key for state in states if state.status == "active"]


def _stall_minutes(env: dict[str, str]) -> int:
    try:
        return max(int(env.get("DASHBOARD_GUARDS_STALL_MINUTES", "")), 1)
    except ValueError:
        return STALL_MINUTES_DEFAULT


async def _runner_runs(runner: RunnerSource | None) -> list[dict[str, Any]]:
    """The newest runs of the runner for the stall guard; an empty list when they cannot be read."""
    if runner is None:
        return []
    try:
        return await runner.list_runs(STALL_RUNS_LIMIT, "", "", "")
    except (SourceError, httpx.HTTPError) as exc:
        logger.warning("stall guard: the runner run list is not readable: %s", _describe_error(exc))
        return []


def _heartbeat_entries(guards: list[Guard], settings: GuardSettings) -> list[dict[str, object]]:
    """The two host heartbeat entries (docker_watchdog, gpu_power_governor)."""
    for guard in guards:
        if isinstance(guard, HostHeartbeatGuard):
            entries = guard.status_entries()
            dry_run = settings.dry_run_for("host_heartbeat")
            last_result = guard.state.last_result
            out: list[dict[str, object]] = []
            for entry in entries:
                out.append(
                    {
                        "name": entry["name"],
                        "status": entry["status"],
                        "time": entry["time"],
                        "last_action": entry["last_action"],
                        "last_result": str(entry["detail"]) or last_result,
                        "dry_run": dry_run,
                    }
                )
            return out
    return []


def _qa_fixture_path(env: dict[str, str]) -> Path | None:
    value = env.get(QA_FIXTURE_ENV, "").strip()
    if not value:
        return None
    if env.get(DSN_ENV, "").strip():
        raise RuntimeError(
            f"{QA_FIXTURE_ENV} and {DSN_ENV} cannot both be set: "
            "a QA fixture must never run against a database"
        )
    return Path(value)


def _ops_store(env: dict[str, str]) -> Any:
    """The ops store for the guard sources: ``None`` without a DSN (the guards stay
    registered but inert), else a store that connects when it is first needed."""
    if env.get(QA_FIXTURE_ENV, "").strip():
        return InMemoryOpsStore()
    dsn = env.get("DASHBOARD_BOARD_PG_DSN", "").strip()
    if not dsn:
        return None
    return _LateOpsStore(dsn)


class _LateOpsStore:
    """The ops store of the guards. Postgres may still be starting when the dashboard does, so it
    is connected on first use and tried again on the next one while it is unavailable."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._store: Any = None

    def __getattr__(self, name: str) -> Any:
        store = self._store
        if store is None:
            store = get_ops_store(self._dsn)
            if not isinstance(store, UnavailableOpsStore):
                self._store = store
        return getattr(store, name)


def _queue_state(ops_store: Any) -> Any:
    """Queue liveness and run count from the published snapshot rows; an inert
    state (unknown, never an error) when the store or the data is unknown, so
    the restart guard stays inert."""
    if ops_store is None:
        return _InertQueueState()
    try:
        return _LiveQueueState(_queue_alive(ops_store), _queue_running(ops_store))
    except Exception as exc:
        logger.exception("queue state read failed: %s", exc)
        return _InertQueueState()


def _snapshot_data(ops_store: Any) -> dict[str, Any]:
    """The newest host_snapshot row's ``data_json`` (``{}`` when there is none
    or it is not an object)."""
    if ops_store is None:
        return {}
    for row in ops_store.get_snapshot("host_snapshot", limit=1):
        data = row.get("data_json")
        if isinstance(data, dict):
            return data
    return {}


def _queue_alive(ops_store: Any) -> bool | None:
    """Whether the queue process is alive, from the published snapshot rows.
    Returns ``None`` when no snapshot is present (unknown, never an error)."""
    data = _snapshot_data(ops_store)
    queue = data.get("queue")
    alive = queue.get("alive") if isinstance(queue, dict) else None
    if isinstance(alive, bool):
        return alive
    value = data.get("alive")
    if isinstance(value, bool):
        return value
    return None


def _queue_running(ops_store: Any) -> int | None:
    """The queue's running run count (executions plus runner runs, the queue
    watcher's own ``running`` total); ``None`` when unknown."""
    data = _snapshot_data(ops_store)
    value = data.get("running")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


class _LiveQueueState:
    def __init__(self, alive: bool | None, running: int | None) -> None:
        self._alive = alive
        self._running = running

    def is_alive(self) -> bool | None:
        return self._alive

    def running_count(self) -> int | None:
        return self._running


class _InertQueueState:
    """A queue state that is always unknown: the restart guard never acts."""

    def is_alive(self) -> bool | None:
        return None

    def running_count(self) -> int | None:
        return None


class _EmptySeenStore(SeenStore):
    """A seen store with no keys: every line is unseen, so notices would fire
    but dry-run or the inert sources keep them from being sent."""

    def __init__(self) -> None:
        self.fresh = True

    def has(self, key: str) -> bool:
        return False

    def add(self, key: str) -> None:
        pass

    def add_all(self, keys: list[str]) -> None:
        pass

    def save(self) -> None:
        pass


class _EmptyEventSource:
    """An event source that returns no events: the mission notice guard finds
    no review data, which is inert when the store is missing."""

    def events(self, state_key: str) -> list[dict[str, Any]]:
        return []


class _BoardEventSource:
    """Mission events from the board store, keyed by the mission id the queue log
    names: the event log is keyed by the mission's ``state_namespace``."""

    def __init__(self, board: BoardStore) -> None:
        self._board = board

    def events(self, mission_id: str) -> list[dict[str, Any]]:
        mission = self._board.get_mission(mission_id)
        return self._board.events(mission.state_namespace if mission else mission_id)


def _mission_events(env: dict[str, str]) -> Any:
    """The event source for mission reviews: an empty source when the board
    database is not set or not reachable, so the notice guard stays inert
    without failing its check."""
    dsn = env.get("DASHBOARD_BOARD_PG_DSN", "").strip()
    if not dsn:
        return _EmptyEventSource()
    board = get_board_store(dsn)
    if isinstance(board, UnavailableBoardStore):
        return _EmptyEventSource()
    return _BoardEventSource(board)


class _RelayGuard(Guard):
    """The Telegram relay as a registered guard: its check reports the relay's
    state (config, dry-run, running) and its act is inert — the relay itself
    runs as a task of the supervisor, started when the guard starts and
    stopped when it stops."""

    def __init__(self, settings: GuardSettings, env: dict[str, str]) -> None:
        super().__init__("tg_relay", settings.interval("tg_relay"))
        self._settings = settings
        self._env = env
        self._relay: TelegramRelay | None = None
        self._stop_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None
        self._configured = False
        self._dry_run = False
        self._last_state: str | None = None

    def _configure(self) -> None:
        from .guard_relay import (
            TOKEN_VAR,
            build_telegram_client,
            build_webhook_client,
            load_relay_settings,
        )

        try:
            relay_settings = load_relay_settings(self._env)
            token = self._env.get(TOKEN_VAR, "").strip()
            if not token:
                return
            telegram = build_telegram_client(self._env)
            webhook = build_webhook_client()
            self._relay = TelegramRelay(relay_settings, telegram, webhook)
            self._configured = True
            self._dry_run = relay_settings.dry_run
        except (ValueError, KeyError):
            self._configured = False

    async def check(self) -> list[Finding]:
        self._configure()
        if self._task is None and self._configured:
            self._stop_event = asyncio.Event()
            self._task = asyncio.create_task(self._run())
        state = (
            "dry-run"
            if (self._configured and self._dry_run)
            else ("running" if self._configured else "unconfigured")
        )
        if state != self._last_state:
            self._last_state = state
            return [Finding(detail=f"relay {state}")]
        return []

    async def act(self, findings: list[Finding]) -> str | None:
        return None

    async def _run(self) -> None:
        if self._relay is None or self._stop_event is None:
            return
        await self._relay.run(self._stop_event)

    def stop_task(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        if self._stop_event is not None:
            self._stop_event.set()
        self._task = None
        self._stop_event = None


def _listen_sockets(host: str, ports: list[int | None]) -> list[socket.socket]:
    sockets = []
    for port in filter(None, ports):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sockets.append(sock)
    return sockets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ahawr-dashboard")
    parser.add_argument("--host", default=DASHBOARD_BIND_HOST)
    parser.add_argument("--port", type=int, default=DASHBOARD_PORT)
    args = parser.parse_args(argv)

    import uvicorn

    settings = DashboardAuthSettings.from_env(dict(os.environ))
    # The container binds 0.0.0.0 inside; the published address is
    # AHAWR_DASHBOARD_BIND when set and non-empty, otherwise the container
    # is only reachable on loopback.
    # shortcut: inside the container the published bind is only known via
    # AHAWR_DASHBOARD_BIND; when it is absent or empty, treat as loopback.
    bind_host = (
        settings.bind_address
        if "AHAWR_DASHBOARD_BIND" in os.environ and settings.bind_address
        else LOOPBACK_BIND_HOST
    )
    # With DASHBOARD_LAN_PORT the container listens on two ports: --port is published on
    # loopback only (open, writable), the LAN port needs a login and is read-only if asked.

    try:
        validate_startup(settings, bind_host)
    except ValueError as exc:
        print(f"dashboard startup check failed: {exc}", file=sys.stderr)
        return 1

    uvicorn_kwargs: dict[str, Any] = {
        "host": args.host,
        "port": args.port,
        "log_level": "warning",
    }
    if settings.tls_cert is not None and settings.tls_key is not None:
        for label, path in (
            ("DASHBOARD_TLS_CERT", settings.tls_cert),
            ("DASHBOARD_TLS_KEY", settings.tls_key),
        ):
            if not Path(path).is_file():
                print(
                    f"dashboard startup check failed: {label}={path} does not exist on disk",
                    file=sys.stderr,
                )
                return 1
        uvicorn_kwargs["ssl_certfile"] = settings.tls_cert
        uvicorn_kwargs["ssl_keyfile"] = settings.tls_key

    if settings.lan_port is None:
        uvicorn.run(create_dashboard_app(), **uvicorn_kwargs)
        return 0
    # shortcut: TLS (when set) covers both ports, so loopback tools need https; upgrade: per-port
    server = uvicorn.Server(uvicorn.Config(create_dashboard_app(), **uvicorn_kwargs))
    server.run(sockets=_listen_sockets(args.host, [args.port, settings.lan_port]))
    return 0
