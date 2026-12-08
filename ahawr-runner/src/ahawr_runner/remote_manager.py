"""A read-only stand-in for ``RunManager`` that reads the runner over HTTP.

The dashboard is a separate process without the runner's database and event files, but the board's statistics
(``board_stats``, ``mission_stats``) read runs through ``manager.store.get_run / list_runs``, ``manager.events.read``
and ``manager.local_pricing``.  This class offers exactly those calls on top of ``GET /v1/runs``, ``/v1/runs/{id}``
and ``/v1/runs/{id}/events`` of ahawr-runner.  The local price of a run is not recomputed here (``local_pricing`` is
off: the cost of a local run comes from the ``cost_usd`` the runner already stored, or is 0).

A finished run never changes: its record and events are cached (bounded).  An active run keeps an
incremental event cache: ``events.read(run_id, 0)`` reuses the saved entries and fetches only the
events after the cursor; the status of an active run is re-read from its record every
``STATUS_RECHECK_SECONDS`` on a clock the cooldown does not move, so a quiet finish is observed.
Repeat ``after=0`` reads of an
active run inside ``EVENT_COOLDOWN_SECONDS`` answer from the cache with no HTTP: the fetch runs
only when that window closes, and its stamp moves only when the runner answered with 200.
A ``store.list_runs`` answer is reused for ``SESSION_LIST_TTL_SECONDS``: repeats of the same query
skip the runner; a query the runner did not answer is not cached.
A definite ``404`` for a run id is remembered for ``NOT_FOUND_TTL_SECONDS`` (short, bounded):
a missing id does not reach the runner on every ask; transient failures are never cached.
Reads of a cache key (run id, ``(limit, session_id)``) are serialized per key: two threads
asking the same cold key reach the runner once, the second waits and finds the warm cache.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import OrderedDict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from .run_totals import STATS_EVENT_FIELDS, STATS_EVENT_KINDS, RunTotals
from .runs import RunnerError

logger = logging.getLogger(__name__)

FINISHED = ("completed", "failed", "cancelled", "interrupted", "timeout")
CACHE_RUNS = 400
LIST_TTL = 15.0                  # seconds the run list used for the missing fields is kept
SESSION_LIST_TTL_SECONDS = 10.0  # seconds one (limit, session_id) list_runs answer is reused
SESSION_LIST_CACHE_SIZE = 64     # (limit, session_id) entries kept in the bounded list cache
NOT_FOUND_STATUS = 404           # the runner's answer for a run id it does not know
NOT_FOUND_TTL_SECONDS = 3600.0   # seconds a definite 404 (a deleted run) is kept
NOT_FOUND_CACHE_SIZE = 2000      # run ids kept in the bounded negative 404 cache
STATUS_RECHECK_SECONDS = 60.0    # seconds before an active run's status is re-read from its record
EVENT_COOLDOWN_SECONDS = 4.0     # seconds a warm active-run event cache answers with no HTTP
EVENT_COOLDOWN_MIN_SECONDS = 1.0 # lower bound: a shorter window hammers the runner on every read
EVENT_COOLDOWN_MAX_SECONDS = 60.0 # upper bound: longer leaves an active run's cached events stale
KEY_LOCKS_SIZE = 2000  # key locks kept, one per run id or list query, bounded by the size above
# the board warm-up threads walk every run of every mission: a smaller cache never hits and each
# pass asks the runner for all of them again
CACHE_RUN_RECORDS = 50_000  # finished run records, about 1 KB each
CACHE_STATS_RUNS = 50_000   # finished runs whose figure events are kept (STATS_* below)
CACHE_STATS_SESSIONS = 50_000  # quiet sessions whose compaction runs are kept
SESSION_QUIET_SECONDS = 86_400.0  # a session with no run finished for this long gets no new ones
SESSION_KEEP_SECONDS = 21_600.0  # how long its compaction runs are kept before one more look
BATCH_CHUNK_IDS_MAX = 200  # ids per batch POST: the route cap BATCH_ROUTE_IDS_MAX of api.py

# The only keys the aggregate counters of this manager can ever hold: a fixed set, so the
# snapshot has no per-run-id growth and nothing is written to the log for one run.
DIAGNOSTIC_KEYS = (
    "batch_calls",            # POST /v1/runs/batch calls this manager made
    "batch_ids_posted",      # ids sent across those calls
    "batch_cache_hits",      # ids answered from the run cache, no request
    "batch_negative_skips",  # ids skipped because the runner already answered 404
    "batch_missing_ids",     # ids the runner answered with nothing
    "batch_max_ids",         # largest ids list in one batch POST
    "event_fetches",         # event pages the runner answered with 200
    "event_refresh_skips",   # warm event reads answered from cache inside the cooldown
    "event_status_rechecks", # status re-reads of an active run
)


class Diagnostics:
    """Aggregate counters of one manager: only the keys of DIAGNOSTIC_KEYS exist.

    A bump for a key outside that set is ignored, so the snapshot can never grow with run ids;
    the snapshot is a copy of plain integers, with no ids, no prompts and no secrets."""

    def __init__(self, keys: tuple[str, ...] = DIAGNOSTIC_KEYS) -> None:
        self.counts: dict[str, int] = dict.fromkeys(keys, 0)
        self.lock = threading.Lock()

    def bump(self, key: str, amount: int = 1) -> None:
        with self.lock:
            if key in self.counts:
                self.counts[key] += amount

    def note_max(self, key: str, value: int) -> None:
        """Keep the largest size seen for one key, instead of recording every size."""
        with self.lock:
            if key in self.counts and value > self.counts[key]:
                self.counts[key] = value

    def snapshot(self) -> dict[str, int]:
        with self.lock:
            return dict(self.counts)


def guess_provider(model: str) -> str:
    """The provider of a run that is not in the list any more: cloud models are named after the vendor's families."""
    name = model.lower()
    return "anthropic" if name.startswith("claude") or name in ("haiku", "sonnet", "opus") else "local"


class _NoPricing:
    enabled = False

    def cost_from_events(self, path: Any) -> None:
        return None


class _KeyLocks:
    """Per-key re-entrant locks guarding "check cache, cold-fetch, store" for one key.

    Re-entrant because ``events.read`` of a run takes its key lock and then calls
    ``store.get_run`` for the same key. The only nesting is key lock -> cache lock
    -> index lock, never the reverse: no deadlock."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.locks: OrderedDict[str, threading.RLock] = OrderedDict()
        self.map_lock = threading.Lock()

    def get(self, key: str) -> threading.RLock:
        """The lock of one key, created on first use; callers take it before touching a cache."""
        with self.map_lock:
            lock = self.locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self.locks[key] = lock
                while len(self.locks) > self.size:
                    # shortcut: a dropped lock can leave a fetch ungrouped; keys are bounded
                    # run ids and list queries, so the cap above is never reached in practice.
                    self.locks.popitem(last=False)
            return lock


class _Cache:
    def __init__(self, size: int) -> None:
        self.size = size
        self.data: OrderedDict[str, Any] = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key: str) -> Any | None:
        with self.lock:
            value = self.data.get(key)
            if value is not None:
                self.data.move_to_end(key)
            return value

    def put(self, key: str, value: Any) -> None:
        with self.lock:
            self.data[key] = value
            self.data.move_to_end(key)
            while len(self.data) > self.size:
                self.data.popitem(last=False)

    def invalidate(self, key: str) -> None:
        """Drop one entry: the hook for a run whose stored state changed (cancel, finish)."""
        with self.lock:
            self.data.pop(key, None)


class _RemoteStore:
    def __init__(self, owner: RemoteRunManager) -> None:
        self.owner = owner

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        """The finished-run cache, then the negative cache for a definite 404; every other failure
        (timeout, connection error, 401/403, 5xx) re-asks the runner on the next call.  The whole
        read-check-fetch-store of one key is under that key's lock, so two cold asks reach the
        runner exactly once."""
        with self.owner.key_locks.get(run_id):
            cached = self.owner.runs.get(run_id)
            if cached is not None:
                return cached  # type: ignore[no-any-return]
            expired_at = self.owner.not_found_cache.get(run_id)
            if expired_at is not None and time.monotonic() < expired_at:
                return None  # a 404 still inside the TTL: the runner is not asked
            status, body = self.owner.get_json_status(f"/v1/runs/{run_id}")
            if status == NOT_FOUND_STATUS:
                self.owner.not_found_cache.put(run_id, time.monotonic() + NOT_FOUND_TTL_SECONDS)
                return None
            if not body:
                return None  # transient failure: never cached, the next call tries the runner again
            body = self._with_list_fields(run_id, body)
            if body.get("status") in FINISHED:
                self.owner.runs.put(run_id, body)
                self.owner.not_found_cache.invalidate(run_id)  # a real record beats a stale 404
            return body

    def _with_list_fields(self, run_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """``GET /v1/runs/{id}`` has no ``provider``, ``kind``, ``title`` or ``cwd`` (the list rows have): the statistics need
        the provider to tell a local run from a cloud one (speed, real cost). The row comes from the list (read at most every
        ``LIST_TTL`` seconds); a run older than the list falls back to a guess from the model name."""
        if body.get("provider"):
            return body
        row = self.owner.list_index().get(run_id)
        if row:
            return {**row, **{k: v for k, v in body.items() if v is not None}}
        merged = dict(body)
        merged["provider"] = guess_provider(str(body.get("model") or ""))
        return merged

    def list_runs(self, limit: int, session_id: str | None = None) -> list[dict[str, Any]]:
        """Runs of one query, cached per (limit, session_id) for ``SESSION_LIST_TTL_SECONDS``.
        A runner that did not answer is not cached: the next call tries again, so a compaction
        run created after a failure shows up right away. The 500-row unfiltered index in
        ``list_index`` is separate and never replaces a session-scoped query."""
        effective_limit = min(int(limit), 500)
        key = f"{effective_limit}|{session_id or ''}"
        with self.owner.key_locks.get(key):
            cached: tuple[list[dict[str, Any]], float] | None = self.owner.list_cache.get(key)
            if cached is not None and time.monotonic() < cached[1]:
                return cached[0]  # fresh inside the TTL; an expired entry falls through to a fetch
            params: dict[str, str] = {"limit": str(effective_limit)}
            if session_id:
                params["session_id"] = session_id
            body = self.owner.get_json("/v1/runs", params)
            if body is None:
                return []  # failure: not stored, the next call asks the runner again
            rows = [r for r in body.get("runs", []) if r]
            self.owner.list_cache.put(key, (rows, time.monotonic() + SESSION_LIST_TTL_SECONDS))
            return rows


    def get_figure_record(self, run_id: str) -> dict[str, Any] | None:
        """The record the statistics need: from the reporting database, else the runner."""
        stored = self.owner.stored_stats([run_id])[0].get(run_id)
        return stored if stored is not None else self.get_run(run_id)

    def compactions_of(self, session_id: str) -> list[dict[str, Any]]:
        """The compaction runs of a session, for the statistics. A quiet session (every run
        finished long ago) is not asked again for ``SESSION_KEEP_SECONDS``."""
        kept = self.owner.stats_sessions.get(session_id)
        if kept is not None and time.monotonic() < kept[1]:
            return kept[0]  # type: ignore[no-any-return]
        rows = self.list_runs(500, session_id)
        compactions = [row for row in rows if row.get("kind") == "compact"]
        if rows and all(_is_quiet(row) for row in rows):
            expires = time.monotonic() + SESSION_KEEP_SECONDS
            self.owner.stats_sessions.put(session_id, (compactions, expires))
        return compactions


def _is_quiet(run: dict[str, Any]) -> bool:
    if run.get("status") not in FINISHED:
        return False
    try:
        finished = datetime.fromisoformat(str(run.get("finished_at") or ""))
    except ValueError:
        return False
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=UTC)
    return (datetime.now(UTC) - finished).total_seconds() > SESSION_QUIET_SECONDS


def _event_key(event: dict[str, Any]) -> Any:
    """Stable identity of a run event: the envelope ``seq`` (docs/run-event-format.md).
    shortcut: an event without ``seq`` is identified by object identity only."""
    seq = event.get("seq")
    return seq if seq is not None else id(event)


def _append_new_events(
    entries: list[dict[str, Any]], new_events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Copy ``entries`` with the events not seen yet: the runner may replay events at the cursor."""
    seen = {_event_key(event) for event in entries}
    out = list(entries)
    for event in new_events:
        key = _event_key(event)
        if key not in seen:
            seen.add(key)
            out.append(event)
    return out


class _RemoteEvents:
    directory = Path("/nonexistent-runner-events")

    def __init__(self, owner: RemoteRunManager) -> None:
        self.owner = owner

    def read(self, run_id: str, after: int = 0) -> tuple[list[dict[str, Any]], int]:
        """The history of a run and the cursor just past the last known event.

        ``after == 0`` with a warm cache: a finished run returns the cached history untouched; an
        active run answers from the cache inside the cooldown window without reaching the runner,
        and after it appends only the events after the saved cursor, deduplicated by their ``seq``.
        The status of an active run is re-read from its record every ``STATUS_RECHECK_SECONDS`` on
        its own clock, not the cooldown's: a run polled every window still has its quiet finish
        observed.  ``after > 0``: a plain fetch from the runner at the cursor, as before.  The whole
        read of one run id is under that run's key lock: a cold and a concurrent read fetch once."""
        with self.owner.key_locks.get(run_id):
            cached = self.owner.events_cache.get(run_id) if after == 0 else None
            if cached is None:
                entries, cursor, status, answered = self._fetch(run_id, after)
                if after == 0 and answered:
                    now = time.monotonic()
                    self.owner.events_cache.put(run_id, (entries, cursor, status, now, now))
                return entries, cursor
            entries, cursor, status, checked_at, rechecked_at = cached
            if status in FINISHED:
                return entries, cursor  # a finished run never changes: no request at all
            if time.monotonic() - rechecked_at > STATUS_RECHECK_SECONDS:
                run = self.owner.store.get_run(run_id) or {}
                status = run.get("status") or status
                rechecked_at = time.monotonic()
                self.owner.diagnostics.bump("event_status_rechecks")
                self.owner.events_cache.put(
                    run_id, (entries, cursor, status, checked_at, rechecked_at)
                )
                if status in FINISHED:
                    return entries, cursor  # a quiet finish: the cached history is complete
            cooldown = max(EVENT_COOLDOWN_MIN_SECONDS, EVENT_COOLDOWN_SECONDS)
            cooldown = min(cooldown, EVENT_COOLDOWN_MAX_SECONDS)
            if time.monotonic() - checked_at < cooldown:
                self.owner.diagnostics.bump("event_refresh_skips")
                return entries, cursor  # inside the cooldown: the warm cache answers, no HTTP
            appended, cursor, fetched_status, answered = self._fetch(run_id, cursor)
            if not answered:
                return entries, cursor  # transient error: the warm cache stays, clock not moved
            entries = _append_new_events(entries, appended)
            status = fetched_status or status
            self.owner.events_cache.put(
                run_id, (entries, cursor, status, time.monotonic(), rechecked_at)
            )
            return entries, cursor

    def read_for_stats(self, run_id: str) -> list[dict[str, Any]]:
        """The events the figures use. Once a run is finished they are kept in a small form and
        the runner is not asked again; an empty list (an event log the runner has pruned) is
        kept too, a failed read is not."""
        kept = self.owner.stats_events.get(run_id)
        if kept is not None:
            return kept  # type: ignore[no-any-return]
        entries, _ = self.read(run_id, 0)
        warm = self.owner.events_cache.get(run_id)  # stored only when the runner answered
        if warm is None or warm[2] not in FINISHED:
            return entries
        small = [
            {name: entry[name] for name in STATS_EVENT_FIELDS if name in entry}
            for entry in entries
            if entry.get("kind") in STATS_EVENT_KINDS
        ]
        self.owner.stats_events.put(run_id, small)
        return small

    def _fetch(self, run_id: str, after: int) -> tuple[list[dict[str, Any]], int, str, bool]:
        """Pages of events from ``after``: the entries, the cursor reached, the status the
        body carries for the run ("" when the body carries none), and whether the runner
        answered with 200 (a 500, a 404 or a transport failure is transient: never cached)."""
        entries: list[dict[str, Any]] = []
        cursor = after
        status = ""
        answered = False
        for _ in range(200):  # at most 200 pages: a run's log is never that long for a statistic
            fetch_status, body = self.owner.get_json_status(
                f"/v1/runs/{run_id}/events", {"after": str(cursor)}
            )
            if fetch_status != 200:
                break  # no answer (0) or an error status: transient, nothing of it is cached
            self.owner.diagnostics.bump("event_fetches")  # one event page the runner answered
            answered = True
            if not body:
                break
            page = body.get("events") or []
            run = body.get("run") or {}
            status = run.get("status") or status
            if not page:
                break
            entries = _append_new_events(entries, page)
            nxt = int(body.get("next") or cursor)
            if nxt <= cursor:
                break
            cursor = nxt
        return entries, cursor, status, answered


class RemoteRunManager:
    """The subset of ``RunManager`` the board statistics use, over HTTP.

    ``diagnostics`` is the aggregate counters of the batch and event caches: the fixed
    keys of DIAGNOSTIC_KEYS, counts only, never the ids themselves."""

    def __init__(
        self, url: str, api_key: str = "", timeout: float = 20.0, transport: httpx.BaseTransport | None = None,
        totals: RunTotals | None = None,
    ) -> None:
        self.totals = totals
        self.stored = _Cache(CACHE_STATS_RUNS)
        self.url = url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = httpx.Client(timeout=timeout, transport=transport)
        self.runs = _Cache(CACHE_RUN_RECORDS)
        self.stats_events = _Cache(CACHE_STATS_RUNS)
        self.stats_sessions = _Cache(CACHE_STATS_SESSIONS)
        self.events_cache = _Cache(CACHE_RUNS)
        self.list_cache = _Cache(SESSION_LIST_CACHE_SIZE)
        self.not_found_cache = _Cache(NOT_FOUND_CACHE_SIZE)
        self.key_locks = _KeyLocks(KEY_LOCKS_SIZE)
        self.diagnostics = Diagnostics()
        self.store = _RemoteStore(self)
        self.events = _RemoteEvents(self)
        self.local_pricing = _NoPricing()
        self._index: dict[str, dict[str, Any]] = {}
        self._index_at = 0.0
        self._index_lock = threading.Lock()

    def stored_stats(
        self, run_ids: list[str]
    ) -> tuple[dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]]]:
        """(records, figure events) of the runs the reporting database holds, with the
        compaction runs of their sessions. Empty without a database or when it fails: the
        caller then asks the runner."""
        if self.totals is None:
            return {}, {}
        try:
            found = self._stored_runs(run_ids)
            sessions = {str(r.get("session_id") or "") for r, _ in found.values()} - {""}
            found.update(self._stored_runs(self.totals.compaction_ids(sorted(sessions))))
        except Exception as exc:  # the database is optional: the reason is logged
            logger.warning("run totals not read: %s: %s", type(exc).__name__, exc)
            return {}, {}
        records = {run_id: record for run_id, (record, _) in found.items()}
        return records, {run_id: events for run_id, (_, events) in found.items()}

    def _stored_runs(
        self, run_ids: list[str]
    ) -> dict[str, tuple[dict[str, Any], list[dict[str, Any]]]]:
        """A stored run never changes, so it is read from the database once."""
        assert self.totals is not None
        found = {}
        for run_id in run_ids:
            kept = self.stored.get(run_id)
            if kept is not None:
                found[run_id] = kept
        loaded = self.totals.load([run_id for run_id in run_ids if run_id not in found])
        for run_id, value in loaded.items():
            self.stored.put(run_id, value)
        return {**found, **loaded}

    def list_index(self) -> dict[str, dict[str, Any]]:
        """run id -> list row, from one ``GET /v1/runs?limit=500`` kept for ``LIST_TTL`` seconds.
        The refresh is one short atomic section under ``_index_lock``; a transient failure leaves
        the previous index in place (the failure itself is never stored)."""
        with self._index_lock:
            if time.monotonic() - self._index_at > LIST_TTL:
                body = self.get_json("/v1/runs", {"limit": "500"})
                if body is not None:
                    rows = [r for r in body.get("runs", []) if r and r.get("run_id")]
                    self._index = {r["run_id"]: r for r in rows}
                    self._index_at = time.monotonic()
            return self._index

    def get_json(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any] | None:
        return self.get_json_status(path, params)[1]

    def get_json_status(
        self, path: str, params: dict[str, str] | None = None
    ) -> tuple[int, dict[str, Any] | None]:
        """GET ``path`` as ``(status, body)``: status 0 when the request did not reach the runner,
        body None when the status is not 200 or the body is not a JSON object."""
        try:
            response = self.client.get(self.url + path, params=params, headers=self.headers)
        except httpx.HTTPError:
            return 0, None
        if response.status_code != 200:
            return response.status_code, None
        try:
            body = response.json()
        except ValueError:
            return response.status_code, None
        return response.status_code, (body if isinstance(body, dict) else None)

    def get(self, run_id: str) -> dict[str, Any]:
        """One run from ``GET /v1/runs/{id}``; ``RunnerError`` when the runner does not know it."""
        body = self.get_json(f"/v1/runs/{run_id}")
        if body is None:
            raise RunnerError("run_not_found", f"Run {run_id} not found.", 404)
        return body

    def fetch_runs_batch(self, run_ids: list[str]) -> dict[str, Any]:
        """The records of ``run_ids`` through ``POST /v1/runs/batch``, in chunks of at most
        ``BATCH_CHUNK_IDS_MAX`` ids, merged into one ``{"found", "missing_ids", "compactions"}``
        answer like the local ``RunManager.load_runs_by_ids``. Ids already in the run cache or
        still inside the negative 404 TTL are not asked again; ids the batch reports as missing
        enter that cache. A chunk the runner did not answer (transport error or any status other
        than 200) raises ``RunnerError`` with the reason: the answer is never silently emptied,
        and no hidden per-id loop follows the failed batch. Every asked id of a chunk lands in
        ``found`` or ``missing_ids``, also when the chunk answer accounts for it neither way."""
        found: list[dict[str, Any]] = []
        missing_ids: list[str] = []
        compactions: list[dict[str, Any]] = []
        compaction_ids: set[str] = set()
        pending: list[str] = []
        for run_id in dict.fromkeys(run_ids):  # deduplicated, first-seen order kept
            cached = self.runs.get(run_id)
            if cached is not None:
                found.append(cached)
                self.diagnostics.bump("batch_cache_hits")
                continue
            expired_at = self.not_found_cache.get(run_id)
            if expired_at is not None and time.monotonic() < expired_at:
                missing_ids.append(run_id)
                self.diagnostics.bump("batch_negative_skips")
                continue
            pending.append(run_id)
        for start in range(0, len(pending), BATCH_CHUNK_IDS_MAX):
            chunk = pending[start:start + BATCH_CHUNK_IDS_MAX]
            self.diagnostics.bump("batch_calls")
            self.diagnostics.bump("batch_ids_posted", len(chunk))
            self.diagnostics.note_max("batch_max_ids", len(chunk))
            try:
                response = self.client.post(
                    self.url + "/v1/runs/batch", json={"run_ids": chunk}, headers=self.headers
                )
            except httpx.HTTPError as exc:
                raise RunnerError(
                    "runner_unreachable", f"Batch fetch of {len(chunk)} run ids failed: {exc}", 502
                ) from exc
            if response.status_code != 200:
                raise RunnerError(
                    "batch_failed",
                    f"POST /v1/runs/batch answered {response.status_code} "
                    f"for {len(chunk)} run ids.",
                    502,
                )
            try:
                body = response.json()
            except ValueError as exc:
                raise RunnerError("batch_failed", f"Batch answer was not JSON: {exc}", 502) from exc
            if not isinstance(body, dict):
                raise RunnerError(
                    "batch_failed",
                    f"Batch answer is a {type(body).__name__}, not a found/missing_ids object.",
                    502,
                )
            found_ids: set[str] = set()
            for row in body.get("found") or []:
                if not row:
                    continue
                run_id = str(row.get("run_id") or "")
                if not run_id:
                    continue  # a row without a run id answers for no asked id
                row = self.store._with_list_fields(run_id, row)
                found_ids.add(run_id)
                found.append(row)
                if row.get("status") in FINISHED:
                    self.runs.put(run_id, row)  # the finished record feeds the run cache
            asked_ids = set(chunk)
            reported_missing: list[str] = []
            unaccounted_ids = asked_ids - found_ids
            for raw_id in body.get("missing_ids") or []:
                run_id = str(raw_id)
                # an id the caller never asked for is not reported, and caches nothing
                if run_id in unaccounted_ids and run_id not in reported_missing:
                    reported_missing.append(run_id)
            # an asked id the answer accounts for neither way is missing as well, so the merged
            # answer covers every asked id; a partial answer is no definite 404, so these ids
            # stay out of the negative cache and are asked again on the next batch.
            reported_set = set(reported_missing)
            silent_missing = [
                run_id for run_id in chunk
                if run_id in unaccounted_ids and run_id not in reported_set
            ]
            self.diagnostics.bump("batch_missing_ids", len(reported_missing) + len(silent_missing))
            for run_id in reported_missing:
                missing_ids.append(run_id)
                self.not_found_cache.put(run_id, time.monotonic() + NOT_FOUND_TTL_SECONDS)
            missing_ids.extend(silent_missing)
            for row in body.get("compactions") or []:
                run_id = str(row.get("run_id") or "")
                if run_id and run_id not in compaction_ids:  # chunks of one session answer twice
                    compaction_ids.add(run_id)
                    # the compaction row keeps the list fields too: without them a local
                    # compaction reads as a cloud run in the cost figures
                    compactions.append(self.store._with_list_fields(run_id, row))
        return {"found": found, "missing_ids": missing_ids, "compactions": compactions}

    def invalidate_run(self, run_id: str) -> None:
        """Hook for a run whose state changed: drop its record, events and negative entry so
        the next read goes back to the runner and sees the fresh state (cancel, finish)."""
        with self.key_locks.get(run_id):
            self.runs.invalidate(run_id)
            self.events_cache.invalidate(run_id)
            self.not_found_cache.invalidate(run_id)

    async def cancel(self, run_id: str) -> dict[str, Any]:
        """Cancel a run through ``POST /v1/runs/{id}/cancel`` (the sync client runs in a thread)."""
        try:
            response = await asyncio.to_thread(
                self.client.post, f"{self.url}/v1/runs/{run_id}/cancel", headers=self.headers
            )
        except httpx.HTTPError as exc:
            message = f"Cancel of {run_id} failed: {exc}"
            raise RunnerError("runner_unreachable", message, 502) from exc
        if response.status_code != 200:
            message = f"Cancel of {run_id} answered {response.status_code}."
            raise RunnerError("cancel_failed", message, 502)
        self.invalidate_run(run_id)  # the run just changed state: the caches of it are stale
        body = response.json()
        return body if isinstance(body, dict) else {}

    def list_processes(self) -> list[dict[str, Any]]:
        """The runner's own CLI processes from ``GET /v1/processes``: pid, age, the run's
        session id, the run id and the run's status (no environment values, no command line)."""
        try:
            response = self.client.get(self.url + "/v1/processes", headers=self.headers)
        except httpx.HTTPError:
            return []
        if response.status_code != 200:
            return []
        try:
            body = response.json()
        except ValueError:
            return []
        if isinstance(body, list):
            return [p for p in body if isinstance(p, dict)]
        if isinstance(body, dict):
            return [p for p in (body.get("processes") or []) if isinstance(p, dict)]
        return []

    def terminate_process(self, pid: int) -> dict[str, Any] | None:
        """Terminate one of the runner's CLI processes by pid via
        ``POST /v1/processes/{pid}/terminate``; None when the runner does not answer
        with 200 (not found, foreign to the runner, or the run is still active)."""
        try:
            response = self.client.post(
                f"{self.url}/v1/processes/{int(pid)}/terminate", headers=self.headers
            )
        except httpx.HTTPError:
            return None
        if response.status_code != 200:
            return None
        try:
            body = response.json()
        except ValueError:
            return None
        return body if isinstance(body, dict) else None
