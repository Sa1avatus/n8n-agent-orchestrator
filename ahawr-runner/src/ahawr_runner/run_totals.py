"""The long-term store of run figures in the reporting database (``AHAWR_REPORTS_DSN``).

The runner writes one ``fact_run`` row per finished run and one ``fact_step`` row per figure
event; the dashboard reads them back instead of asking the runner run by run.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from .local_pricing import FIELDS

logger = logging.getLogger(__name__)

ENABLED_ENV = "CLAUDE_RUNNER_RUN_TOTALS"
DSN_ENV = "AHAWR_REPORTS_DSN"
CONNECT_TIMEOUT_SECONDS = 10
LOAD_BATCH_RUNS = 200  # runs written per transaction
IDLE_POLL_SECONDS = 60.0  # between two looks for newly finished runs
BACKFILL_PAUSE_SECONDS = 1.0  # between two batches while a backlog is left
SETTLE_SECONDS = 30.0  # a run is read this long after it finished: its last events are on disk

#: the event kinds and fields mission_stats, board_stats and stats_figures read
STATS_EVENT_KINDS = ("step", "compact", "thinking_state", "thinking_switch")
STATS_EVENT_FIELDS = ("kind", "t", "started", "thinking", "generation_ms", *FIELDS)
STEP_COLUMNS = (*FIELDS, "generation_ms", "ttft_ms", "duration_ms")
#: details.usage (Claude Code's names) -> the step field names
USAGE_FIELDS = {
    "input_tokens": "input_tokens",
    "output_tokens": "output_tokens",
    "cache_read_input_tokens": "cache_read_tokens",
    "cache_creation_input_tokens": "cache_write_tokens",
}
#: the run record the dashboard gets back: no prompt, output or error text
RECORD_FIELDS = (
    "run_id", "kind", "session_id", "claude_session_id", "role", "model", "provider", "status",
    "error_code", "cost_usd", "num_turns", "context_tokens", "created_at", "started_at",
    "finished_at",
)
RUN_COLUMNS = (
    *RECORD_FIELDS, "mission_id", "task_id", "attempt", "think_mode", "think_variant", "steps",
    "compactions", *FIELDS, "generation_ms", "tokens_source", "record",
)

SCHEMA_SQL = (
    "CREATE TABLE IF NOT EXISTS schema_version (version integer PRIMARY KEY,"
    " applied_at timestamptz NOT NULL DEFAULT now())",
    "CREATE TABLE IF NOT EXISTS fact_run (run_id text PRIMARY KEY, kind text, session_id text,"
    " claude_session_id text, role text, model text, provider text, status text,"
    " error_code text, cost_usd double precision, num_turns integer, context_tokens bigint,"
    " created_at timestamptz, started_at timestamptz, finished_at timestamptz,"
    " mission_id text, task_id text, attempt integer, think_mode text, think_variant text,"
    " steps integer NOT NULL, compactions integer NOT NULL, input_tokens bigint,"
    " output_tokens bigint, cache_read_tokens bigint, cache_write_tokens bigint,"
    " generation_ms bigint, tokens_source text NOT NULL, record jsonb NOT NULL,"
    " loaded_at timestamptz NOT NULL DEFAULT now())",
    "CREATE INDEX IF NOT EXISTS fact_run_session ON fact_run (session_id, kind)",
    "CREATE INDEX IF NOT EXISTS fact_run_finished ON fact_run (finished_at)",
    "CREATE INDEX IF NOT EXISTS fact_run_mission ON fact_run (mission_id, task_id)",
    "CREATE TABLE IF NOT EXISTS fact_step (run_id text NOT NULL REFERENCES fact_run (run_id)"
    " ON DELETE CASCADE, seq integer NOT NULL, kind text NOT NULL, input_tokens bigint,"
    " output_tokens bigint, cache_read_tokens bigint, cache_write_tokens bigint,"
    " generation_ms bigint, ttft_ms bigint, duration_ms bigint,"
    " tokens_per_s double precision, entry jsonb NOT NULL, PRIMARY KEY (run_id, seq))",
    "INSERT INTO schema_version (version) VALUES (1) ON CONFLICT DO NOTHING",
)


def totals_dsn(env: Mapping[str, str] | None = None) -> str:
    """The reporting database to use, "" while the flag is off or no database is set."""
    values = os.environ if env is None else env
    flag = values.get(ENABLED_ENV, "").strip().lower()
    return values.get(DSN_ENV, "").strip() if flag in {"1", "true", "yes", "on"} else ""


def _whole(value: Any) -> int | None:
    return int(value) if isinstance(value, int | float) else None


def run_facts(
    run: Mapping[str, Any], entries: list[dict[str, Any]]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The ``fact_run`` row of a finished run and the ``fact_step`` rows of its events. A run
    whose event log is gone keeps the token totals the engine reported (``details.usage``)."""
    details = run.get("details") or {}
    rows: list[dict[str, Any]] = []
    for number, entry in enumerate(entries, start=1):
        if entry.get("kind") not in STATS_EVENT_KINDS:
            continue
        row: dict[str, Any] = {name: _whole(entry.get(name)) for name in STEP_COLUMNS}
        row.update(
            run_id=run["run_id"],
            seq=int(entry.get("seq") or number),
            kind=entry["kind"],
            tokens_per_s=entry.get("tokens_per_s"),
            entry={k: entry[k] for k in STATS_EVENT_FIELDS if k in entry},
        )
        rows.append(row)
    steps = [row for row in rows if row["kind"] == "step"]
    usage = details.get("usage") or {}
    if steps:
        source = "events"
        tokens = {name: sum(row[name] or 0 for row in steps) for name in FIELDS}
    else:
        source = "usage" if usage else "none"
        tokens = {name: _whole(usage.get(key)) for key, name in USAGE_FIELDS.items()}
    record = {name: run.get(name) for name in RECORD_FIELDS}
    record["model"] = details.get("model") or run.get("model")
    if details.get("local_cost") is not None:
        record["details"] = {"local_cost": details["local_cost"]}
    fact = {name: run.get(name) for name in RUN_COLUMNS}
    fact.update(
        tokens,
        model=record["model"],
        steps=len(steps),
        compactions=sum(row["kind"] == "compact" for row in rows),
        generation_ms=sum(row["generation_ms"] or 0 for row in steps),
        tokens_source=source,
        record=record,
    )
    return fact, rows


def _insert_sql(table: str, columns: tuple[str, ...]) -> str:
    marks = ", ".join(f"%({name})s" for name in columns)
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})"


class RunTotals:
    """The ``fact_run`` / ``fact_step`` tables. ``connect`` is replaced in tests."""

    def __init__(self, dsn: str, connect: Callable[[], Any] | None = None) -> None:
        self.dsn = dsn
        self._connect = connect or self._psycopg_connect

    def _psycopg_connect(self) -> Any:
        import psycopg

        return psycopg.connect(self.dsn, connect_timeout=CONNECT_TIMEOUT_SECONDS)

    def _query(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        with self._connect() as connection:
            return list(connection.execute(sql, params).fetchall())

    def migrate(self) -> None:
        with self._connect() as connection:
            for statement in SCHEMA_SQL:
                connection.execute(statement)

    def stored_ids(self) -> set[str]:
        return {str(row[0]) for row in self._query("SELECT run_id FROM fact_run")}

    def save(self, facts: list[tuple[dict[str, Any], list[dict[str, Any]]]]) -> None:
        """Write the runs in one transaction; a run already there is replaced."""
        from psycopg.types.json import Jsonb

        step_columns = ("run_id", "seq", "kind", *STEP_COLUMNS, "tokens_per_s", "entry")
        ids = [fact["run_id"] for fact, _ in facts]
        runs = [{**fact, "record": Jsonb(fact["record"])} for fact, _ in facts]
        steps = [{**row, "entry": Jsonb(row["entry"])} for _, rows in facts for row in rows]
        with self._connect() as connection, connection.cursor() as cursor:
            cursor.execute("DELETE FROM fact_run WHERE run_id = ANY(%s)", (ids,))
            cursor.executemany(_insert_sql("fact_run", RUN_COLUMNS), runs)
            if steps:
                cursor.executemany(_insert_sql("fact_step", step_columns), steps)

    def load(self, run_ids: list[str]) -> dict[str, tuple[dict[str, Any], list[dict[str, Any]]]]:
        """run id -> (record, figure events) of the stored runs among ``run_ids``."""
        if not run_ids:
            return {}
        columns = ", ".join(FIELDS)
        found: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
        from_usage: dict[str, dict[str, Any]] = {}
        for run_id, record, source, *tokens in self._query(
            f"SELECT run_id, record, tokens_source, {columns} FROM fact_run"
            " WHERE run_id = ANY(%s)",
            (run_ids,),
        ):
            found[run_id] = (record, [])
            if source == "usage":
                sums = dict(zip(FIELDS, tokens, strict=True))
                from_usage[run_id] = {"kind": "step", "from_usage": True, **sums}
        for run_id, entry in self._query(
            "SELECT run_id, entry FROM fact_step WHERE run_id = ANY(%s) ORDER BY run_id, seq",
            (run_ids,),
        ):
            if run_id in found:
                found[run_id][1].append(entry)
        for run_id, step in from_usage.items():
            found[run_id][1].append(step)
        return found

    def compaction_ids(self, session_ids: list[str]) -> list[str]:
        if not session_ids:
            return []
        rows = self._query(
            "SELECT run_id FROM fact_run WHERE kind = 'compact' AND session_id = ANY(%s)",
            (session_ids,),
        )
        return [str(row[0]) for row in rows]


class TotalsLoader:
    """Writes every finished run that the reporting database does not hold yet: the backfill
    of old runs and the new ones go the same way."""

    def __init__(self, store: Any, events: Any, totals: RunTotals) -> None:
        self.store = store
        self.events = events
        self.totals = totals
        self._stored: set[str] | None = None

    def tick(self) -> int:
        """Write one batch; the number of runs still waiting after it."""
        if self._stored is None:
            self.totals.migrate()
            self._stored = self.totals.stored_ids()
        before = (datetime.now(UTC) - timedelta(seconds=SETTLE_SECONDS)).isoformat()
        waiting = [i for i in self.store.finished_run_ids(before) if i not in self._stored]
        batch = waiting[:LOAD_BATCH_RUNS]
        facts = []
        for run_id in batch:
            run = self.store.get_run(run_id)
            if run:
                facts.append(run_facts(run, self.events.read(run_id, 0)[0]))
        if facts:
            self.totals.save(facts)
        self._stored.update(batch)
        return len(waiting) - len(batch)

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                waiting = self.tick()
            except Exception as exc:  # the thread outlives a database outage; the reason is logged
                logger.warning("run totals not written: %s: %s", type(exc).__name__, exc)
                waiting = 0
            stop.wait(BACKFILL_PAUSE_SECONDS if waiting else IDLE_POLL_SECONDS)


def start_loader(store: Any, events: Any, dsn: str) -> threading.Event:
    """Start the loader thread; set the returned event to end it."""
    stop = threading.Event()
    loader = TotalsLoader(store, events, RunTotals(dsn))
    threading.Thread(target=loader.run, args=(stop,), name="run-totals", daemon=True).start()
    return stop
