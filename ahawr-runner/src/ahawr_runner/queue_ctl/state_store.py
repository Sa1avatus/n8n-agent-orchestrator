"""Atomic dispatch claim store of the queue controller: one claim per dispatch_id.

A dispatch is claimed once. The claim is one ``INSERT ... ON CONFLICT DO NOTHING`` against a table
whose ``dispatch_id`` is UNIQUE, so two concurrent claims of the same dispatch_id cannot both win:
the loser reads the winner's row back and returns it instead of starting a second run.

The database lives on the queue state volume (docs/queue-container.md:900-906) and migrates with the
mechanism of the runner store (store.py:27-121): ``CREATE TABLE IF NOT EXISTS`` plus an additive
``ALTER TABLE ... ADD COLUMN`` for a claims table created before a column existed, each added
column carrying a DEFAULT so its old rows stay readable. The claim files the older file probe wrote
(``<state_dir>/dispatch_<dispatch_id>.json``) are imported once when the store first opens, so
a dispatch claimed before this store existed is still a no-op.

shortcut: SQLite on the state volume, upgrade when the queue service gets its own Postgres role
(docs/queue-container.md "Rights").
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .webhook_client import ID_PATTERN, DispatchRecord

logger = logging.getLogger("ahawr_runner.queue_ctl.state_store")

STATE_DIR_ENV = "QUEUE_STATE_DIR"
# the ahawr-queue-state volume of the queue service, mounted at /state (compose patch:63)
DEFAULT_STATE_DIR = "/state"
# the claim database inside the state volume, written only by this module
STATE_DB_NAME = "queue_state.sqlite3"
CLAIMS_TABLE = "dispatch_claims"
# the claim records of the older file probe, migrated into the table on the first open
CLAIM_FILE_PREFIX = "dispatch_"
CLAIM_FILE_SUFFIX = ".json"
# a claim competing with one in another process waits this long, in milliseconds
CLAIM_BUSY_TIMEOUT_MS = 30000
# the volume is re-opened this many times when a concurrent open finds it locked
OPEN_RETRY_ATTEMPTS = 3
OPEN_RETRY_SECONDS = 0.25

SCHEMA = """
CREATE TABLE IF NOT EXISTS dispatch_claims (
    dispatch_id TEXT NOT NULL UNIQUE,
    mission_id TEXT NOT NULL DEFAULT '',
    execution_id TEXT NOT NULL DEFAULT '',
    run_id TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    claimed_at TEXT NOT NULL DEFAULT ''
);
"""

# the columns an older claims table lacks, each with a DEFAULT that keeps its old rows valid
_ADDED_COLUMNS = (
    ("mission_id", "TEXT NOT NULL DEFAULT ''"),
    ("execution_id", "TEXT NOT NULL DEFAULT ''"),
    ("run_id", "TEXT NOT NULL DEFAULT ''"),
    ("session_id", "TEXT NOT NULL DEFAULT ''"),
)

_CLAIM_INSERT = (
    f"INSERT INTO {CLAIMS_TABLE} (dispatch_id, mission_id, execution_id, claimed_at)"
    " VALUES (?, ?, ?, ?) ON CONFLICT (dispatch_id) DO NOTHING"
)
_CLAIM_SELECT = (
    f"SELECT dispatch_id, mission_id, execution_id, claimed_at FROM {CLAIMS_TABLE}"
    " WHERE dispatch_id = ?"
)
# the execution mapping of one dispatch: the ids of every kind, each in its own column
_IDENTITY_SELECT = (
    f"SELECT dispatch_id, mission_id, execution_id, run_id, session_id FROM {CLAIMS_TABLE}"
    " WHERE dispatch_id = ?"
)

# the runner names its own runs "run_" + uuid4 hex (runs.py:526); an n8n execution id never starts
# with that prefix, so a run id in the execution column means the two kinds were conflated
RUN_ID_PREFIX = "run_"


class IdentityConflictError(ValueError):
    """Two kinds of the execution ids carry the same value or one kind holds the wrong id."""


@dataclass(frozen=True)
class ExecutionIdentity:
    """The execution mapping of one dispatch: every id kind in its own field."""

    dispatch_id: str
    mission_id: str
    execution_id: str  # the n8n execution id the dispatch reply returned
    run_id: str  # the runner run id the mission runs under
    session_id: str  # the runner session that run belongs to


def state_dir_from_env(environ: Mapping[str, str] | None = None) -> Path:
    """The state directory named by the variable, the mounted volume when the name is absent."""
    source = os.environ if environ is None else environ
    return Path((source.get(STATE_DIR_ENV) or "").strip() or DEFAULT_STATE_DIR)


def _row_to_record(row: sqlite3.Row) -> DispatchRecord:
    return DispatchRecord(
        row["dispatch_id"], row["mission_id"], row["execution_id"], row["claimed_at"]
    )


def _row_to_identity(row: sqlite3.Row) -> ExecutionIdentity:
    return ExecutionIdentity(
        row["dispatch_id"],
        row["mission_id"],
        row["execution_id"],
        row["run_id"],
        row["session_id"],
    )


def _validate_identity(identity: ExecutionIdentity) -> ExecutionIdentity:
    """Return the mapping, raising IdentityConflictError when two id kinds are conflated."""
    if identity.execution_id and identity.execution_id == identity.run_id:
        raise IdentityConflictError(
            f"dispatch {identity.dispatch_id}: execution_id and run_id hold the same id"
        )
    if identity.execution_id and identity.execution_id == identity.session_id:
        raise IdentityConflictError(
            f"dispatch {identity.dispatch_id}: execution_id and session_id hold the same id"
        )
    if identity.run_id and identity.run_id == identity.session_id:
        raise IdentityConflictError(
            f"dispatch {identity.dispatch_id}: run_id and session_id hold the same id"
        )
    if identity.run_id and not identity.run_id.startswith(RUN_ID_PREFIX):
        raise IdentityConflictError(
            f"dispatch {identity.dispatch_id}: run_id {identity.run_id!r} is not a runner run id"
        )
    if identity.execution_id.startswith(RUN_ID_PREFIX):
        raise IdentityConflictError(
            f"dispatch {identity.dispatch_id}: execution_id {identity.execution_id!r} "
            "is a runner run id, not an n8n execution id"
        )
    return identity


def _ensure_columns(db: sqlite3.Connection) -> None:
    """Add the claim columns a table created before them has, leaving its rows readable."""
    have = {row["name"] for row in db.execute(f"PRAGMA table_info({CLAIMS_TABLE})")}
    for column, ddl in _ADDED_COLUMNS:
        if column not in have:  # a claims table created by an earlier version of SCHEMA
            db.execute(f"ALTER TABLE {CLAIMS_TABLE} ADD COLUMN {column} {ddl}")


def _insert_claim(db: sqlite3.Connection, record: DispatchRecord) -> int:
    """Insert the claim; the UNIQUE on dispatch_id makes the insert a no-op when it is taken."""
    return db.execute(
        _CLAIM_INSERT,
        (record.dispatch_id, record.mission_id, record.execution_id, record.claimed_at),
    ).rowcount


def _import_file_claims(db: sqlite3.Connection, state_dir: Path) -> int:
    """Move the claim records the older file probe wrote into the table, keeping the table's row."""
    imported = 0
    for path in sorted(state_dir.glob(f"{CLAIM_FILE_PREFIX}*{CLAIM_FILE_SUFFIX}")):
        dispatch_id = path.stem.removeprefix(CLAIM_FILE_PREFIX)
        if not dispatch_id or not ID_PATTERN.fullmatch(dispatch_id):
            logger.warning("claim file %s has a name the store cannot use", path.name)
            continue
        try:
            body: Any = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning("claim file %s was not read, skipped", path.name)
            continue
        if not isinstance(body, dict):
            logger.warning("claim file %s is not a record, skipped", path.name)
            continue
        record = DispatchRecord(
            dispatch_id,
            str(body.get("mission_id", "")),
            str(body.get("execution_id", "")),
            str(body.get("claimed_at", "")),
        )
        if _insert_claim(db, record):
            imported += 1
    return imported


class DispatchClaimStore:
    """The dispatch claims of the queue controller: one row per dispatch_id on the state volume."""

    def __init__(self, state_dir: Path | None = None) -> None:
        # the volume is opened on the first claim, not here: with the dispatch flag OFF nothing is
        # written, and building the launcher must not touch the state volume
        self._state_dir = state_dir or state_dir_from_env()
        self._db_path = self._state_dir / STATE_DB_NAME
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None

    def __repr__(self) -> str:
        return f"DispatchClaimStore({self._db_path})"

    def record(self, dispatch_id: str) -> DispatchRecord | None:
        """The claim of dispatch_id, None when nothing is claimed for it."""
        db = self._open()
        if db is None:
            return None
        with self._lock:
            row = db.execute(_CLAIM_SELECT, (dispatch_id,)).fetchone()
        return None if row is None else _row_to_record(row)

    def identity_by_dispatch(self, dispatch_id: str) -> ExecutionIdentity | None:
        """The mapping of dispatch_id: the n8n execution id and the runner run/session ids.

        None when nothing is claimed for that dispatch; IdentityConflictError when the stored ids
        conflate two kinds.
        """
        db = self._open()
        if db is None:
            return None
        with self._lock:
            row = db.execute(_IDENTITY_SELECT, (dispatch_id,)).fetchone()
        return None if row is None else _validate_identity(_row_to_identity(row))

    def bind_run_identity(
        self, dispatch_id: str, run_id: str, session_id: str
    ) -> ExecutionIdentity | None:
        """Bind the runner run and session ids on the claimed dispatch; None when it is not claimed.

        An empty id keeps the value already stored, so a later read of the live state never blanks
        an already bound run id. The kinds are checked before the write: a conflated pair raises
        IdentityConflictError and nothing is written.
        """
        db = self._open()
        if db is None:
            return None
        with self._lock:
            try:
                row = db.execute(_IDENTITY_SELECT, (dispatch_id,)).fetchone()
                if row is None:
                    return None
                identity = _validate_identity(
                    ExecutionIdentity(
                        row["dispatch_id"],
                        row["mission_id"],
                        row["execution_id"],
                        run_id or row["run_id"],
                        session_id or row["session_id"],
                    )
                )
                db.execute(
                    f"UPDATE {CLAIMS_TABLE} SET run_id = ?, session_id = ? WHERE dispatch_id = ?",
                    (identity.run_id, identity.session_id, dispatch_id),
                )
            except sqlite3.Error as exc:
                logger.warning("dispatch %s run ids not stored: %s", dispatch_id, exc)
                return None
        return identity

    def claim_or_reuse(self, record: DispatchRecord) -> tuple[bool, DispatchRecord]:
        """Claim dispatch_id atomically: True for the winner, the existing row for every later call.

        BEGIN IMMEDIATE around the INSERT and the read-back keeps the claim and the read one
        transaction, so a claim won by another thread or process is always the row returned.
        """
        db = self._open()
        if db is None:
            # shortcut: the state volume is not writable, so the claim is not stored; upgrade when
            # the queue service gets a store it can write
            logger.warning(
                "dispatch %s claim not stored: %s is not usable",
                record.dispatch_id,
                self._db_path,
            )
            return True, record
        with self._lock:
            try:
                db.execute("BEGIN IMMEDIATE")
                won = _insert_claim(db, record)
                row = db.execute(_CLAIM_SELECT, (record.dispatch_id,)).fetchone()
                db.execute("COMMIT")
            except sqlite3.Error as exc:
                logger.warning("dispatch %s claim failed: %s", record.dispatch_id, exc)
                return True, record
        if row is None:  # the committed insert or the table row is gone: the claim did not land
            logger.warning("dispatch %s claim has no row after the insert", record.dispatch_id)
            return True, record
        return won == 1, _row_to_record(row)

    def _open(self) -> sqlite3.Connection | None:
        """Open the claim database and migrate it on first use, retrying a locked volume."""
        if self._db is not None:
            return self._db
        with self._lock:
            if self._db is None:
                for attempt in range(1, OPEN_RETRY_ATTEMPTS + 1):
                    try:
                        self._db = self._connect_and_migrate()
                        break
                    except (OSError, sqlite3.Error) as exc:
                        logger.warning(
                            "dispatch claim store %s not usable (attempt %s/%s): %s",
                            self._db_path,
                            attempt,
                            OPEN_RETRY_ATTEMPTS,
                            exc,
                        )
                        if attempt < OPEN_RETRY_ATTEMPTS:
                            time.sleep(OPEN_RETRY_SECONDS * attempt)
        return self._db

    def _connect_and_migrate(self) -> sqlite3.Connection:
        """One connection to the state volume, with the claim table created and migrated."""
        self._state_dir.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(
            str(self._db_path), check_same_thread=False, isolation_level=None
        )
        try:
            db.row_factory = sqlite3.Row
            db.execute(f"PRAGMA busy_timeout={CLAIM_BUSY_TIMEOUT_MS}")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            _ensure_columns(db)
            migrated = _import_file_claims(db, self._state_dir)
            if migrated:
                logger.info("migrated %s claim files into %s", migrated, self._db_path)
        except sqlite3.Error:
            db.close()
            raise
        return db
