from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("ahawr_runner.qa_stack")
QA_PREFIX = "qa-"
QA_DATABASE_PREFIX = "qa_"
QA_USER = "qa"
QA_PORT = 5432
# the QA stack publishes and probes only on loopback; the dashboard container binds on every address
QA_LOOPBACK_HOST = "127.0.0.1"
QA_CONTAINER_BIND_HOST = "0.0.0.0"
PRODUCTION_HOST_NAMES = frozenset(
    {"postgres", "n8n", "ahawr", "localhost", "127.0.0.1", "0.0.0.0", "::1", "host.docker.internal"}
)
PRODUCTION_DATABASE_NAMES = frozenset({"postgres", "n8n", "ahawr"})
QA_POSTGRES_IMAGE = "postgres:16-alpine"
QA_FIXTURES = ("default", "empty", "mission_dependencies")
STACK_MODES = ("docker", "inprocess", "postgres")
STACK_MODE_ENV = "QA_STACK_MODE"
DASHBOARD_FIXTURE_ENV = "DASHBOARD_QA_FIXTURE"
DASHBOARD_DSN_ENV = "DASHBOARD_BOARD_PG_DSN"
# addresses and keys of live services that a throwaway dashboard must not inherit
DASHBOARD_LIVE_ENV = frozenset({
    DASHBOARD_DSN_ENV,
    "CLAUDE_RUNNER_URL",
    "CLAUDE_RUNNER_API_KEY",
    "DASHBOARD_RUNNER_URL",
    "DASHBOARD_RUNNER_API_KEY",
    "DASHBOARD_HERMES_URL",
    "DASHBOARD_HERMES_API_KEY",
    "AHAWR_REPORTS_DSN",
})
# "postgres" mode: a throwaway Postgres server that already runs (the qa-postgres service of the
# compose profile qa-container); each stack gets its own database there, no Docker access needed
QA_PG_HOST_ENV = "QA_PG_HOST"
QA_PG_PASSWORD_ENV = "QA_PG_PASSWORD"
# the providers routes of the throwaway dashboard mount only in the throwaway stack
PROVIDERS_DB_ENV = "CLAUDE_RUNNER_PROVIDERS_DB"
SECRETS_FILE_ENV = "CLAUDE_RUNNER_SECRETS_FILE"
QA_ADMIN_DATABASE = "qa_admin"
PG_CONNECT_TIMEOUT_SECONDS = 10
DASHBOARD_CONTAINER_PORT = 8701
CLAUDE_RUNNER_DIR = Path(__file__).resolve().parents[2]
DOCKERFILE_PATH = CLAUDE_RUNNER_DIR / "Dockerfile"
BOARD_SCHEMA_PATH = CLAUDE_RUNNER_DIR / "docs" / "board-schema.sql"
N8N_TABLES_PATH = CLAUDE_RUNNER_DIR / "qa" / "fixtures" / "n8n_tables.json"
HERMES_CONFIG_TABLE = "data_table_user_1S21PsMqT0FpR7eD"
HERMES_CONFIG_PROFILE = "claude-code"
FIXTURE_DIR = CLAUDE_RUNNER_DIR / "qa" / "fixtures"
QA_RUNS_ENV = "QA_RUNS_DIR"
RUNS_MOUNT = "/qa-runs"
# verdicts and screenshots: their own writable place when the repository is mounted read-only
QA_RUNS_DIR = Path(os.environ.get(QA_RUNS_ENV) or CLAUDE_RUNNER_DIR / "qa" / "runs")
DOCKER_TIMEOUT_SECONDS = 120
DOCKER_BUILD_TIMEOUT_SECONDS = 900
HEALTH_MAX_POLLS = 30
HEALTH_POLL_SECONDS = 2
HEALTH_REQUEST_SECONDS = 3
ERROR_TEXT_MAX_CHARS = 300
_PASSWORD_BYTES = 24
_RUN_ID_BYTES = 4
_HOST_PATTERN = re.compile(r"qa-[a-z0-9-]{1,40}")
_DATABASE_PATTERN = re.compile(r"qa_[a-z0-9_]{1,40}")
_STACK_ID_PATTERN = re.compile(r"[0-9a-f]{8}")
_PASSWORD_PATTERN = re.compile(r"[A-Za-z0-9_-]+")
_IDENTIFIER_PATTERN = re.compile(r"[a-z_][a-z0-9_]{0,62}")
MIXED_CASE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
N8N_TABLE_PREFIX = "data_table_user_"
N8N_COLUMN_TYPES = ("integer", "double precision", "boolean", "text", "timestamp with time zone")


class QaTargetError(ValueError):
    pass


class QaStackError(RuntimeError):
    """The throwaway stack did not start; a QA run maps this to blocked."""


@dataclass
class QaStack:
    run_id: str
    host: str
    database: str
    dsn: str = field(repr=False)
    dashboard_url: str = ""
    containers: list[str] = field(default_factory=list)
    volumes: list[str] = field(default_factory=list)
    networks: list[str] = field(default_factory=list)
    images: list[str] = field(default_factory=list)
    process: subprocess.Popen[bytes] | None = field(default=None, repr=False)
    shared_server: bool = False


def new_qa_password() -> str:
    return secrets.token_urlsafe(_PASSWORD_BYTES)


def assert_qa_target(host: str, database: str) -> None:
    if host in PRODUCTION_HOST_NAMES:
        raise QaTargetError(f"host {host!r} is a production name, not a throwaway qa- host")
    if not host.startswith(QA_PREFIX):
        raise QaTargetError(f"host {host!r} does not carry the {QA_PREFIX!r} prefix")
    if not _HOST_PATTERN.fullmatch(host):
        raise QaTargetError(f"host {host!r} is not a valid qa- host name")
    if database in PRODUCTION_DATABASE_NAMES:
        raise QaTargetError(f"database {database!r} is a production database, not a throwaway one")
    if not database.startswith(QA_DATABASE_PREFIX):
        raise QaTargetError(
            f"database {database!r} does not carry the {QA_DATABASE_PREFIX!r} prefix"
        )
    if not _DATABASE_PATTERN.fullmatch(database):
        raise QaTargetError(f"database {database!r} is not a valid qa_ database name")


def build_qa_dsn(host: str, database: str, password: str) -> str:
    assert_qa_target(host, database)
    if not _PASSWORD_PATTERN.fullmatch(password):
        raise QaTargetError("password must be made of URL-safe characters")
    return f"postgresql://{QA_USER}:{password}@{host}:{QA_PORT}/{database}"


def mode_from_env() -> str:
    return os.environ.get(STACK_MODE_ENV) or "docker"


def stack_up(fixture: str = "default", mode: str = "docker") -> QaStack:
    if mode not in STACK_MODES:
        raise ValueError(f"mode {mode!r} is not one of {', '.join(STACK_MODES)}")
    if fixture not in QA_FIXTURES:
        raise ValueError(f"fixture {fixture!r} is not one of {', '.join(QA_FIXTURES)}")
    if mode == "inprocess":
        stack = _inprocess_up(fixture)
        _seed_verdict_files(stack.run_id, fixture)
        return stack
    if mode == "postgres":
        return _postgres_up(fixture)
    sql = BOARD_SCHEMA_PATH.read_text(encoding="utf-8") + "\n" + _seed_sql(fixture)
    run_id = secrets.token_hex(_RUN_ID_BYTES)
    password = new_qa_password()
    host = f"{QA_PREFIX}{run_id}"
    database = f"{QA_DATABASE_PREFIX}{run_id}"
    dsn = build_qa_dsn(host, database, password)
    stack = QaStack(run_id=run_id, host=host, database=database, dsn=dsn)
    try:
        _start(stack, password, sql)
        _seed_verdict_files(stack.run_id, fixture)
    except Exception:
        try:
            stack_down(stack)
        except QaStackError:
            log.exception("cleanup of failed QA stack %s is incomplete", run_id)
        raise
    return stack


def stack_from_id(stack_id: str) -> QaStack:
    if not _STACK_ID_PATTERN.fullmatch(stack_id):
        raise ValueError(f"stack id {stack_id!r} is not 8 lowercase hex digits")
    host = f"{QA_PREFIX}{stack_id}"
    return QaStack(
        run_id=stack_id,
        host=host,
        database=f"{QA_DATABASE_PREFIX}{stack_id}",
        dsn="",
        containers=[host, f"{host}-dashboard"],
        volumes=[f"{host}-data"],
        networks=[f"{host}-net"],
        images=[f"{QA_PREFIX}dashboard:{stack_id}"],
    )


def stack_down(stack: QaStack) -> None:
    _remove_seeded_runs(stack.run_id)
    if stack.process is not None:
        _kill_tree(stack.process)
        if stack.shared_server:
            _drop_database(stack)
        return
    failures: list[str] = []
    for command in _teardown_commands(stack):
        if not _present(command[-1]):
            continue
        try:
            _docker_checked(command, DOCKER_TIMEOUT_SECONDS)
        except QaStackError as error:
            failures.append(str(error))
    if failures:
        raise QaStackError(f"teardown of QA stack {stack.run_id} incomplete: {'; '.join(failures)}")


def _start(stack: QaStack, password: str, sql: str) -> None:
    image = f"{QA_PREFIX}dashboard:{stack.run_id}"
    network = f"{QA_PREFIX}{stack.run_id}-net"
    volume = f"{QA_PREFIX}{stack.run_id}-data"
    _docker_checked(
        ["build", "-t", image, "-f", str(DOCKERFILE_PATH), str(CLAUDE_RUNNER_DIR)],
        DOCKER_BUILD_TIMEOUT_SECONDS,
    )
    stack.images.append(image)
    _docker_checked(["network", "create", network], DOCKER_TIMEOUT_SECONDS)
    stack.networks.append(network)
    _docker_checked(["volume", "create", volume], DOCKER_TIMEOUT_SECONDS)
    stack.volumes.append(volume)
    _start_postgres(stack, password, network, volume)
    _docker_checked(
        ["run", "--rm", "-i", "--network", network, QA_POSTGRES_IMAGE,
         "psql", stack.dsn, "-q", "-v", "ON_ERROR_STOP=1"],
        DOCKER_TIMEOUT_SECONDS,
        stdin_text=sql,
    )
    _start_dashboard(stack, image, network)


def _start_postgres(stack: QaStack, password: str, network: str, volume: str) -> None:
    _docker_checked(
        [
            "run", "-d", "--name", stack.host, "--network", network,
            "-v", f"{volume}:/var/lib/postgresql/data",
            "-p", f"{QA_LOOPBACK_HOST}:{_free_port()}:{QA_PORT}",
            "-e", f"POSTGRES_USER={QA_USER}",
            "-e", f"POSTGRES_PASSWORD={password}",
            "-e", f"POSTGRES_DB={stack.database}",
            QA_POSTGRES_IMAGE,
        ],
        DOCKER_TIMEOUT_SECONDS,
    )
    stack.containers.append(stack.host)
    # Probe over TCP: during first-time init the image runs a socket-only server.
    ready_probe = [
        "exec", stack.host, "pg_isready",
        "-h", QA_LOOPBACK_HOST, "-U", QA_USER, "-d", stack.database,
    ]
    _wait_until(lambda: _probe(ready_probe), "postgres")


def _start_dashboard(stack: QaStack, image: str, network: str) -> None:
    dashboard = f"{QA_PREFIX}{stack.run_id}-dashboard"
    host_port = _free_port()
    # the QA panel reads verdict files: the folder of the seeded ones is shared read-only
    QA_RUNS_DIR.mkdir(parents=True, exist_ok=True)
    _docker_checked(
        [
            "run", "-d", "--name", dashboard, "--network", network,
            "-p", f"{QA_LOOPBACK_HOST}:{host_port}:{DASHBOARD_CONTAINER_PORT}",
            "-v", f"{QA_RUNS_DIR}:{RUNS_MOUNT}:ro",
            "-e", f"{QA_RUNS_ENV}={RUNS_MOUNT}",
            "-e", f"DASHBOARD_BOARD_PG_DSN={stack.dsn}",
            image, "ahawr-dashboard", "--host", QA_CONTAINER_BIND_HOST,
        ],
        DOCKER_TIMEOUT_SECONDS,
    )
    stack.containers.append(dashboard)
    _wait_until(lambda: _dashboard_healthy(host_port), "dashboard")
    stack.dashboard_url = f"http://{QA_LOOPBACK_HOST}:{host_port}"


def _inprocess_up(fixture: str) -> QaStack:
    port = _free_port()
    process = _spawn_dashboard(port, FIXTURE_DIR / f"{fixture}.json")
    ready = False
    try:
        _wait_until(lambda: _dashboard_healthy(port), "dashboard")
        ready = True
    finally:
        if not ready:
            _kill_tree(process)
    return QaStack(
        run_id=secrets.token_hex(_RUN_ID_BYTES),
        host="",
        database="",
        dsn="",
        dashboard_url=f"http://{QA_LOOPBACK_HOST}:{port}",
        process=process,
    )


def _postgres_up(fixture: str) -> QaStack:
    host = os.environ.get(QA_PG_HOST_ENV, "")
    password = os.environ.get(QA_PG_PASSWORD_ENV, "")
    if not host or not password:
        raise QaStackError(f"mode postgres needs {QA_PG_HOST_ENV} and {QA_PG_PASSWORD_ENV}")
    run_id = secrets.token_hex(_RUN_ID_BYTES)
    database = f"{QA_DATABASE_PREFIX}{run_id}"
    dsn = build_qa_dsn(host, database, password)
    admin_dsn = build_qa_dsn(host, QA_ADMIN_DATABASE, password)
    sql = BOARD_SCHEMA_PATH.read_text(encoding="utf-8") + "\n" + _seed_sql(fixture)
    stack = QaStack(run_id=run_id, host=host, database=database, dsn=dsn, shared_server=True)
    try:
        _run_sql(admin_dsn, f'CREATE DATABASE "{database}"')
        _run_sql(dsn, sql)
        port = _free_port()
        stack.process = _spawn_dashboard(port, None, dsn)
        _wait_until(lambda: _dashboard_healthy(port), "dashboard")
        stack.dashboard_url = f"http://{QA_LOOPBACK_HOST}:{port}"
        _seed_verdict_files(run_id, fixture)
    except Exception:
        try:
            stack_down(stack)
        except (QaStackError, subprocess.SubprocessError):
            log.exception("cleanup of failed QA stack %s is incomplete", run_id)
        raise
    return stack


def _run_sql(dsn: str, sql: str) -> None:
    import psycopg

    try:
        with psycopg.connect(
            dsn, autocommit=True, connect_timeout=PG_CONNECT_TIMEOUT_SECONDS
        ) as conn:
            conn.execute(sql)
    except psycopg.Error as error:
        raise QaStackError(f"QA postgres: {_reason_text(error, dsn)}") from error


def _reason_text(error: Exception, dsn: str) -> str:
    return str(error).replace(dsn, "<dsn>")[:ERROR_TEXT_MAX_CHARS]


def _drop_database(stack: QaStack) -> None:
    password = os.environ.get(QA_PG_PASSWORD_ENV, "")
    admin_dsn = build_qa_dsn(stack.host, QA_ADMIN_DATABASE, password)
    _run_sql(admin_dsn, f'DROP DATABASE IF EXISTS "{stack.database}" WITH (FORCE)')


def _spawn_dashboard(
    port: int, fixture_file: Path | None, dsn: str | None = None
) -> subprocess.Popen[bytes]:
    search_path = [str(CLAUDE_RUNNER_DIR / "src"), os.environ.get("PYTHONPATH", "")]
    # The QA dashboard uses its isolated database and a stand-in runner (qa_dashboard), never the
    # live one. The QA worker itself retains these settings.
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in DASHBOARD_LIVE_ENV
    }
    env["PYTHONPATH"] = os.pathsep.join(entry for entry in search_path if entry)
    if fixture_file is not None:
        env[DASHBOARD_FIXTURE_ENV] = str(fixture_file)
    if dsn is not None:
        env[DASHBOARD_DSN_ENV] = dsn
    env[PROVIDERS_DB_ENV] = "1"
    # the made-up keys of a run go to a throwaway file: the repository mount is read-only
    env[SECRETS_FILE_ENV] = str(Path(tempfile.gettempdir()) / f"qa-provider-secrets-{port}.json")
    return subprocess.Popen(
        [
            sys.executable, "-m", "ahawr_runner.qa_dashboard",
            "--host", QA_LOOPBACK_HOST, "--port", str(port),
        ],
        env=env,
        start_new_session=sys.platform != "win32",
    )


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                capture_output=True, check=False, timeout=DOCKER_TIMEOUT_SECONDS,
            )
        else:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=DOCKER_TIMEOUT_SECONDS)


def _remove_seeded_runs(run_id: str) -> None:
    """Remove the run dirs seeded for this stack, leaving other qa-* runs."""
    prefix = f"{QA_PREFIX}{run_id}-"
    if not QA_RUNS_DIR.is_dir():
        return
    for path in QA_RUNS_DIR.glob(prefix + "*"):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
            log.info("removed seeded qa run dir %s", path.name)


def _seed_verdict_files(run_id: str, fixture: str) -> None:
    """Write the fixture's seeded verdicts into one run dir per verdict, each
    as verdict.json (the exact name board_api._qa_matches globs:
    ``qa-*/verdict.json``)."""
    fixture_path = FIXTURE_DIR / f"{fixture}.json"
    try:
        data = json.loads(fixture_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("qa fixture %s unreadable: %s", fixture_path.name, type(exc).__name__)
        return
    verdicts = data.get("qa_verdicts")
    if not isinstance(verdicts, list):
        return
    for index, verdict in enumerate(verdicts):
        if not isinstance(verdict, dict):
            log.warning(
                "qa_verdicts entry %d is not an object in %s: %s",
                index, fixture_path.name, type(verdict).__name__,
            )
            continue
        run_dir = QA_RUNS_DIR / f"{QA_PREFIX}{run_id}-{index}"
        run_dir.mkdir(parents=True)
        (run_dir / "verdict.json").write_text(json.dumps(verdict, indent=2), encoding="utf-8")


def _seed_sql(fixture: str) -> str:
    fixture_path = FIXTURE_DIR / f"{fixture}.json"
    fixture_data = json.loads(fixture_path.read_text(encoding="utf-8"))
    tables: dict[str, list[dict[str, object]]] = fixture_data["tables"]

    # Every PostgreSQL QA database needs the default Hermes profile.
    # InMemoryBoardStore provides this baseline implicitly, but the
    # PostgreSQL-backed store requires a physical row to update.
    hermes_rows = tables.setdefault(HERMES_CONFIG_TABLE, [])
    if not any(
        row.get("profile_id") == HERMES_CONFIG_PROFILE
        for row in hermes_rows
    ):
        hermes_rows.append({"profile_id": HERMES_CONFIG_PROFILE})

    statements = _n8n_table_statements()
    # board_pg adds this column when the dashboard starts, which is after the seed rows go in
    statements.append(
        "ALTER TABLE board.queue ADD COLUMN IF NOT EXISTS depends_on jsonb NOT NULL DEFAULT '[]';"
    )
    for table, rows in tables.items():
        for row in rows:
            if table.startswith(N8N_TABLE_PREFIX):
                name = _identifier(table, MIXED_CASE)
                statements.append(
                    _insert_statement(f'public."{name}"', row, quoted=True)
                )
            else:
                statements.append(
                    _insert_statement(f"board.{_identifier(table)}", row)
                )

    statements.extend(_id_sequence_statements(tables))
    statements.extend(_provider_statements(fixture_data.get("providers") or []))
    return "\n".join(statements)


def _id_sequence_statements(tables: dict[str, list[dict[str, object]]]) -> list[str]:
    """Move the id counter of every n8n table past the ids the fixture wrote itself, so a row
    the dashboard inserts later does not collide with a seeded one."""
    statements = []
    for table, rows in tables.items():
        if table.startswith(N8N_TABLE_PREFIX) and any("id" in row for row in rows):
            name = _identifier(table, MIXED_CASE)
            statements.append(
                f"SELECT setval(pg_get_serial_sequence('public.\"{name}\"', 'id'), "
                f'max("id")) FROM public."{name}";'
            )
    return statements


def _provider_statements(providers: list[dict[str, Any]]) -> list[str]:
    """INSERTs of the fixture providers and their models; the api_key is not stored in the
    database (it lives in the secrets file), so it is left out."""
    statements = []
    for provider in providers:
        fields = {k: v for k, v in provider.items() if k not in ("models", "api_key")}
        statements.append(_insert_statement("board.providers", fields))
        for model in provider.get("models", []):
            row = {"provider": provider["name"], **model}
            statements.append(_insert_statement("board.provider_models", row))
    return statements


def _n8n_table_statements() -> list[str]:
    """CREATE TABLE of the four n8n data tables (public schema, mixed-case names) with the column
    layout of the real tables, so a throwaway dashboard finds the tables it reads."""
    layout: dict[str, list[list[str]]] = json.loads(N8N_TABLES_PATH.read_text(encoding="utf-8"))
    statements = []
    for table, columns in layout.items():
        definitions = []
        for column, data_type in columns:
            name = _identifier(column, MIXED_CASE)
            if column == "id":
                definitions.append('"id" integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY')
            elif column in ("createdAt", "updatedAt"):
                definitions.append(f'"{name}" timestamptz NOT NULL DEFAULT now()')
            else:
                definitions.append(f'"{name}" {_column_type(data_type)}')
        table_name = _identifier(table, MIXED_CASE)
        columns_sql = ", ".join(definitions)
        statements.append(f'CREATE TABLE IF NOT EXISTS public."{table_name}" ({columns_sql});')
    return statements


def _column_type(data_type: str) -> str:
    if data_type not in N8N_COLUMN_TYPES:
        raise ValueError(f"column type {data_type!r} is not one of {', '.join(N8N_COLUMN_TYPES)}")
    return data_type


def _insert_statement(table: str, row: dict[str, object], quoted: bool = False) -> str:
    if quoted:
        columns = ", ".join(f'"{_identifier(column, MIXED_CASE)}"' for column in row)
    else:
        columns = ", ".join(_identifier(column) for column in row)
    values = ", ".join(_sql_literal(value) for value in row.values())
    return f"INSERT INTO {table} ({columns}) VALUES ({values});"


def _identifier(name: str, pattern: re.Pattern[str] = _IDENTIFIER_PATTERN) -> str:
    if not pattern.fullmatch(name):
        raise ValueError(f"{name!r} is not a plain SQL identifier")
    return name


def _sql_literal(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    if isinstance(value, list | dict):  # a jsonb column takes its JSON text
        return _sql_literal(json.dumps(value))
    raise ValueError(f"fixture value {value!r} has no SQL literal")


def _teardown_commands(stack: QaStack) -> list[list[str]]:
    commands = [["rm", "-f", name] for name in stack.containers]
    commands += [["volume", "rm", name] for name in stack.volumes]
    commands += [["network", "rm", name] for name in stack.networks]
    commands += [["rmi", "-f", name] for name in stack.images]
    for command in commands:
        _assert_qa_name(command[-1])
    return commands


def _assert_qa_name(name: str) -> None:
    if not name.startswith(QA_PREFIX):
        raise QaTargetError(f"object {name!r} does not carry the {QA_PREFIX!r} prefix")


def _wait_until(ready: Callable[[], bool], what: str, max_polls: int | None = None) -> None:
    polls = HEALTH_MAX_POLLS if max_polls is None else max_polls
    for _poll in range(polls):
        if ready():
            return
        time.sleep(HEALTH_POLL_SECONDS)
    raise QaStackError(f"{what} is not healthy after {polls} polls")


def _probe(args: list[str]) -> bool:
    try:
        return _docker(args, DOCKER_TIMEOUT_SECONDS).returncode == 0
    except QaStackError:
        return False


def _dashboard_healthy(host_port: int) -> bool:
    url = f"http://{QA_LOOPBACK_HOST}:{host_port}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=HEALTH_REQUEST_SECONDS) as response:
            return bool(response.status == 200)
    except (urllib.error.URLError, OSError):
        return False


def _docker_checked(
    args: list[str], timeout_seconds: float, stdin_text: str | None = None
) -> None:
    result = _docker(args, timeout_seconds, stdin_text)
    if result.returncode != 0:
        detail = result.stderr.strip()[-ERROR_TEXT_MAX_CHARS:]
        raise QaStackError(f"docker {args[0]} failed with exit code {result.returncode}: {detail}")


def _present(name: str) -> bool:
    try:
        return _docker(["inspect", name], DOCKER_TIMEOUT_SECONDS).returncode == 0
    except QaStackError:
        return False


def _docker(
    args: list[str], timeout_seconds: float, stdin_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["docker", *args],
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired as error:
        raise QaStackError(f"docker {args[0]} did not finish in {timeout_seconds:g} s") from error
    except OSError as error:
        raise QaStackError(f"docker {args[0]} could not run: {error}") from error


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((QA_LOOPBACK_HOST, 0))
        return int(sock.getsockname()[1])
