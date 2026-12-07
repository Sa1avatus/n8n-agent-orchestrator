"""The dispatch claim store: one row per dispatch_id, claimed atomically on the state volume."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pytest

from ahawr_runner.queue_ctl.state_store import (
    CLAIMS_TABLE,
    STATE_DB_NAME,
    DispatchClaimStore,
    IdentityConflictError,
    state_dir_from_env,
)
from ahawr_runner.queue_ctl.webhook_client import DispatchRecord

MISSION_ID = "ahawr-queue-mission"
DISPATCH_ID = "disp-0001"
CLAIMED_AT = "2026-12-06T09:00:00+00:00"
RUN_ID = "run_9f2c1d3e4f5a"
SESSION_ID = "sess-77"
CONCURRENT_CLAIMS = 8


def db_path(state_dir: Path) -> Path:
    """The claim database on the state volume, as the store names it."""
    return state_dir / STATE_DB_NAME


def claim(dispatch_id: str, execution_id: str) -> DispatchRecord:
    return DispatchRecord(dispatch_id, MISSION_ID, execution_id, CLAIMED_AT)


class TestStateDir:
    def test_the_named_variable_wins_over_the_mounted_volume(self) -> None:
        env_dir = state_dir_from_env({"QUEUE_STATE_DIR": "/tmp/queue-state"})
        assert env_dir == Path("/tmp/queue-state")

    def test_the_mounted_volume_is_used_when_the_variable_is_absent(self) -> None:
        assert state_dir_from_env({}) == Path("/state")
        assert state_dir_from_env({"QUEUE_STATE_DIR": "  "}) == Path("/state")


class TestClaimOrReuse:
    def test_the_first_claim_wins_and_a_later_one_reuses_its_row(self, tmp_path: Path) -> None:
        store = DispatchClaimStore(tmp_path / "state")
        assert store.record(DISPATCH_ID) is None
        won, first = store.claim_or_reuse(claim(DISPATCH_ID, "exec-1"))
        assert won is True
        assert first.execution_id == "exec-1"
        won_again, reused = store.claim_or_reuse(claim(DISPATCH_ID, "exec-second-run"))
        assert won_again is False
        assert reused == first

    def test_the_unique_key_refuses_a_second_row(self, tmp_path: Path) -> None:
        store = DispatchClaimStore(tmp_path / "state")
        store.claim_or_reuse(claim(DISPATCH_ID, "exec-1"))
        with sqlite3.connect(str(db_path(tmp_path / "state"))) as db, pytest.raises(
            sqlite3.IntegrityError
        ):
            db.execute(
                f"INSERT INTO {CLAIMS_TABLE} (dispatch_id, mission_id) VALUES (?, ?)",
                (DISPATCH_ID, "other-mission"),
            )

    def test_a_claim_is_shared_between_two_store_instances(self, tmp_path: Path) -> None:
        state_dir = tmp_path / "state"
        first = DispatchClaimStore(state_dir)
        first.claim_or_reuse(claim(DISPATCH_ID, "exec-1"))
        second = DispatchClaimStore(state_dir)
        won, reused = second.claim_or_reuse(claim(DISPATCH_ID, "exec-other"))
        assert won is False
        assert reused.execution_id == "exec-1"

    def test_the_database_file_is_created_inside_the_state_dir(self, tmp_path: Path) -> None:
        DispatchClaimStore(tmp_path / "state").record(DISPATCH_ID)
        assert db_path(tmp_path / "state").is_file()


class TestExecutionIdentity:
    """The mapping of one dispatch: the n8n execution id and the runner run/session ids apart."""

    def test_the_lookup_maps_a_dispatch_to_its_execution_and_run_ids(self, tmp_path: Path) -> None:
        store = DispatchClaimStore(tmp_path / "state")
        store.claim_or_reuse(claim(DISPATCH_ID, "exec-1"))
        bound = store.bind_run_identity(DISPATCH_ID, RUN_ID, SESSION_ID)
        assert bound is not None
        assert bound.dispatch_id == DISPATCH_ID
        assert bound.mission_id == MISSION_ID
        assert bound.execution_id == "exec-1"
        assert bound.run_id == RUN_ID
        assert bound.session_id == SESSION_ID
        assert store.identity_by_dispatch(DISPATCH_ID) == bound

    def test_an_unclaimed_dispatch_has_no_mapping(self, tmp_path: Path) -> None:
        assert DispatchClaimStore(tmp_path / "state").identity_by_dispatch("never-claimed") is None

    def test_an_empty_run_id_keeps_the_stored_one(self, tmp_path: Path) -> None:
        """A live state with no worker run yet must not blank the ids already bound."""
        store = DispatchClaimStore(tmp_path / "state")
        store.claim_or_reuse(claim(DISPATCH_ID, "exec-1"))
        store.bind_run_identity(DISPATCH_ID, RUN_ID, SESSION_ID)
        bound = store.bind_run_identity(DISPATCH_ID, "", "")
        assert bound is not None
        assert (bound.run_id, bound.session_id) == (RUN_ID, SESSION_ID)

    def test_a_run_id_without_the_runner_prefix_is_refused(self, tmp_path: Path) -> None:
        """The runner run ids are "run_" + hex (runs.py:526), so a foreign id is not a run id."""
        store = DispatchClaimStore(tmp_path / "state")
        store.claim_or_reuse(claim(DISPATCH_ID, "exec-1"))
        with pytest.raises(IdentityConflictError, match="run_id"):
            store.bind_run_identity(DISPATCH_ID, "exec-1", SESSION_ID)
        stored = store.identity_by_dispatch(DISPATCH_ID)
        assert stored is not None
        assert stored.run_id == ""

    def test_a_run_id_in_the_execution_column_is_refused(self, tmp_path: Path) -> None:
        """A reply that returned the runner run id leaves the two kinds conflated in the row."""
        store = DispatchClaimStore(tmp_path / "state")
        store.claim_or_reuse(claim(DISPATCH_ID, RUN_ID))
        with pytest.raises(IdentityConflictError, match="execution_id"):
            store.identity_by_dispatch(DISPATCH_ID)

    def test_the_same_value_in_two_id_kinds_is_refused(self, tmp_path: Path) -> None:
        store = DispatchClaimStore(tmp_path / "state")
        store.claim_or_reuse(claim(DISPATCH_ID, "exec-1"))
        with pytest.raises(IdentityConflictError, match="run_id and session_id"):
            store.bind_run_identity(DISPATCH_ID, RUN_ID, RUN_ID)
        stored = store.identity_by_dispatch(DISPATCH_ID)
        assert stored is not None
        assert stored.run_id == ""

    def test_the_run_and_session_columns_are_added_to_a_legacy_table(self, tmp_path: Path) -> None:
        state_dir = tmp_path / "state"
        state_dir.mkdir()
        with sqlite3.connect(str(db_path(state_dir))) as db:
            db.execute(
                "CREATE TABLE dispatch_claims ("
                "dispatch_id TEXT NOT NULL UNIQUE, claimed_at TEXT NOT NULL DEFAULT '')"
            )
            db.execute(
                "INSERT INTO dispatch_claims (dispatch_id, claimed_at) VALUES (?, ?)",
                (DISPATCH_ID, CLAIMED_AT),
            )
        identity = DispatchClaimStore(state_dir).bind_run_identity(DISPATCH_ID, RUN_ID, SESSION_ID)
        assert identity is not None
        assert identity.execution_id == ""
        assert (identity.run_id, identity.session_id) == (RUN_ID, SESSION_ID)


class TestConcurrentClaims:
    def test_only_one_of_eight_threads_claims_the_same_dispatch_id(self, tmp_path: Path) -> None:
        """Each claim comes from its own store instance, so the UNIQUE key decides the winner."""
        state_dir = tmp_path / "state"
        winners: list[str] = []
        reused_execution_ids: list[str] = []
        barrier = threading.Barrier(CONCURRENT_CLAIMS)

        def claim_from_a_thread(index: int) -> None:
            barrier.wait()
            won, record = DispatchClaimStore(state_dir).claim_or_reuse(
                claim(DISPATCH_ID, f"exec-{index}")
            )
            if won:
                winners.append(record.execution_id)
            else:
                reused_execution_ids.append(record.execution_id)

        threads = [
            threading.Thread(target=claim_from_a_thread, args=(index,))
            for index in range(CONCURRENT_CLAIMS)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert len(winners) == 1
        assert len(reused_execution_ids) == CONCURRENT_CLAIMS - 1
        assert set(reused_execution_ids) == {winners[0]}
        with sqlite3.connect(str(db_path(state_dir))) as db:
            rows = db.execute(f"SELECT COUNT(*) FROM {CLAIMS_TABLE}").fetchone()[0]
        assert rows == 1


class TestBackwardCompatibility:
    def test_a_table_created_before_the_columns_keeps_its_old_rows(self, tmp_path: Path) -> None:
        state_dir = tmp_path / "state"
        state_dir.mkdir()
        with sqlite3.connect(str(db_path(state_dir))) as db:
            db.execute(
                "CREATE TABLE dispatch_claims ("
                "dispatch_id TEXT NOT NULL UNIQUE, claimed_at TEXT NOT NULL DEFAULT '')"
            )
            db.execute(
                "INSERT INTO dispatch_claims (dispatch_id, claimed_at) VALUES (?, ?)",
                ("legacy-0001", "2026-12-05T08:00:00+00:00"),
            )

        store = DispatchClaimStore(state_dir)
        legacy = store.record("legacy-0001")
        assert legacy is not None
        assert legacy.claimed_at == "2026-12-05T08:00:00+00:00"
        assert legacy.mission_id == ""
        assert legacy.execution_id == ""

        won, reused = store.claim_or_reuse(claim("legacy-0001", "exec-now"))
        assert won is False
        assert reused.claimed_at == "2026-12-05T08:00:00+00:00"

        won_new, added = store.claim_or_reuse(claim("new-0002", "exec-new"))
        assert won_new is True
        assert added.execution_id == "exec-new"

        with sqlite3.connect(str(db_path(state_dir))) as db:
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({CLAIMS_TABLE})")}
        assert columns == {
            "dispatch_id",
            "claimed_at",
            "mission_id",
            "execution_id",
            "run_id",
            "session_id",
        }

    def test_the_claim_files_of_the_older_probe_are_imported_once(self, tmp_path: Path) -> None:
        state_dir = tmp_path / "state"
        state_dir.mkdir()
        (state_dir / f"dispatch_{DISPATCH_ID}.json").write_text(
            json.dumps(
                {
                    "dispatch_id": DISPATCH_ID,
                    "mission_id": MISSION_ID,
                    "execution_id": "exec-from-file",
                    "claimed_at": "2026-12-05T10:00:00+00:00",
                }
            ),
            encoding="utf-8",
        )
        (state_dir / "dispatch_bad id.json").write_text("{}", encoding="utf-8")

        store = DispatchClaimStore(state_dir)
        imported = store.record(DISPATCH_ID)
        assert imported is not None
        assert imported.execution_id == "exec-from-file"
        assert store.record("bad id") is None

        won, reused = store.claim_or_reuse(claim(DISPATCH_ID, "exec-second-run"))
        assert won is False
        assert reused.execution_id == "exec-from-file"
        with sqlite3.connect(str(db_path(state_dir))) as db:
            rows = db.execute(f"SELECT COUNT(*) FROM {CLAIMS_TABLE}").fetchone()[0]
        assert rows == 1

    def test_an_unusable_state_volume_keeps_the_dispatch_working(self, tmp_path: Path) -> None:
        """No volume, no claim: the store answers "nothing claimed" and lets the send through."""
        blocked = tmp_path / "state-as-file"
        blocked.write_text("not a directory", encoding="utf-8")
        store = DispatchClaimStore(blocked / "claims")
        assert store.record(DISPATCH_ID) is None
        won, record = store.claim_or_reuse(claim(DISPATCH_ID, "exec-1"))
        assert won is True
        assert record.execution_id == "exec-1"
