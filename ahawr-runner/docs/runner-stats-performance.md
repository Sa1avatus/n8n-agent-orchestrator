# Runner stats performance — request flow, caches, measured request counts

No existing doc covered this (grep for `SESSION_LIST_TTL_SECONDS`, `NOT_FOUND_TTL_SECONDS`
and "remote manager" in `ahawr-runner/docs/` matches only `guards-notes.md`, which lists the
client methods but not the caching). This note records the request flow of the board
statistics, every cache key and TTL constant, the event cursor behaviour and the
before/after request counts pinned by the tests. All line references are to
`ahawr-runner/src/ahawr_runner/` and `ahawr-runner/tests/` as implemented. No timing
estimates: every count below is an assertion that ran.

## 1. Request flow

The dashboard is a separate process without the runner database. `board_stats`,
`mission_stats` and `board_api` read runs through `RemoteRunManager`
(`remote_manager.py`), the read-only stand-in of `RunManager` over HTTP:

- `store.get_run(run_id)` → `GET /v1/runs/{run_id}` (`api.py:518`)
- `store.list_runs(limit, session_id)` → `GET /v1/runs?limit=…&session_id=…`
  (`run_views.py:106`), limit clamped to 500 (`remote_manager.py:157`)
- `events.read(run_id, after)` → `GET /v1/runs/{run_id}/events?after=cursor`
  (`run_views.py:117`); the runner answers with `events`, `next` (`after + len(entries)`,
  `run_views.py:127`) and the `run` record whose status the cache needs
- `local_pricing` is off (`_NoPricing`, `remote_manager.py:52-56`): a local run's cost comes
  from the stored `cost_usd`, never from a recomputation
- the stats ids go through `POST /v1/runs/batch` when `run_stats_batch` is on
  (`_run_ids_with_compactions`, `mission_stats.py:107-113`); section 3 below documents that route

The mission card builds one `StatsSnapshot` per card (`mission_stats.py:45-60`): the linked
run ids are expanded once (the worker sessions' compactions are added), every run record and
event log is read once, and `stats_for_runs` / `token_totals` share that snapshot instead of
each building its own (`mission_stats.py:64-69`).

## 2. Caches of `RemoteRunManager`: keys, TTLs, bounds

| cache | key | ttl_seconds (constant) | size bound | code |
|---|---|---|---|---|
| run record `runs` | `run_id` | none: a finished record is kept until invalidated | `CACHE_RUNS = 400` | `remote_manager.py:35, 134-135` |
| event history `events_cache` | `run_id` | none; `EVENT_COOLDOWN_SECONDS = 4.0` gates refetches, the status is re-read every `STATUS_RECHECK_SECONDS = 60.0` on its own clock | `CACHE_RUNS = 400` | `remote_manager.py:45-48, 207-249` |
| session list `list_cache` | `"{effective_limit}|{session_id}"` | `SESSION_LIST_TTL_SECONDS = 10.0` | `SESSION_LIST_CACHE_SIZE = 64` | `remote_manager.py:37-38, 158-170` |
| negative 404 `not_found_cache` | `run_id` | `NOT_FOUND_TTL_SECONDS = 10.0` | `NOT_FOUND_CACHE_SIZE = 200` | `remote_manager.py:40-41, 124-129` |
| list index `_index` (run id → list row) | one whole `GET /v1/runs?limit=500` | `LIST_TTL = 15.0` | one dict, refetched whole | `remote_manager.py:36, 280-291` |
| key locks `key_locks` | run id or list query | none (per-key lock only) | `KEY_LOCKS_SIZE = 2000` | `remote_manager.py:43, 59-82` |

`FINISHED = ("completed", "failed", "cancelled", "interrupted", "timeout")`
(`remote_manager.py:34`) decides what is immutable. Every `_Cache` is an LRU:
`put` evicts the oldest entry past the size (`remote_manager.py:98-103`). The read-check-
fetch-store of one key runs under that key's lock (`_KeyLocks`, re-entrant because
`events.read` takes the run's lock and then calls `store.get_run` for the same run id),
so two threads asking the same cold key reach the runner exactly once
(`remote_manager.py:17-18, 120, 159, 208`).

## 3. Пакетный обход run-записей: `POST /v1/runs/batch`

Флаг `run_stats_batch` выключен по умолчанию: `run_stats_batch: bool = False`
(`config.py:860`), env-ключ `CLAUDE_RUNNER_RUN_STATS_BATCH` (`config.py:68-70`,
helper `run_stats_batch_enabled` `config.py:692-698`). Гейт проверяет
`_stats_batch_gate` (`mission_stats.py:48-56`): локальный `RunManager` берёт значение
из своих `Settings`, у `RemoteRunManager` dashboard'а `Settings` нет — там тот же
env-ключ.

### Схема маршрута (сторона runner'а)
- `POST /v1/runs/batch` (`api.py:538`) монтируется только при включённом флаге:
  `api.py:537` — `if settings.run_stats_batch:  # no route mounted at all while the flag
  is off`. При выключенном флаге маршрута нет вовсе, и статистика читает idы по одному,
  ровно как раньше (`mission_stats.py:110-113`).
- Тело `BatchRunBody` (`api.py:132-137`): `run_ids` — непустой список (`min_length=1`),
  каждая запись — непустой id (`pattern r"\S"`), не больше
  `BATCH_ROUTE_IDS_MAX = 200` (`api.py:65`): "bodies above it are refused, never
  truncated" (`api.py:64`). Второй лимит, на стороне хранилища: `BATCH_RUN_IDS_MAX = 2000`
  (`runs.py:64`), набор больше — 400 `too_many_ids` (`runs.py:1275-1277`).
- Ответ `RunManager.load_runs_by_ids` (`runs.py:1263-1313`):
  `{"found": [...], "missing_ids": [...], "compactions": [...]}` двумя SELECT'ами с одним
  placeholder на значение. Id без строки и interrupted run (то же правило видимости, что
  у `get`, где interrupted отвечает 404) идут в `missing_ids` (`runs.py:1292-1293, 1300`).
- Auth тот же, что у всех маршрутов `/v1`: `dependencies=[Depends(authorize)]`
  (`api.py:538`), заголовок `Authorization: Bearer <api_key>` проверяется в `authorize`
  (`api.py:397-402`); `RemoteRunManager` строит этот заголовок один раз при создании
  (`remote_manager.py:335`) и batch POST использует тот же `self.headers`
  (`remote_manager.py:421-422`).

### Chunking на стороне dashboard'а
- `_batch_answer` режет ids slice'ами по `BATCH_RUN_IDS_MAX` (`mission_stats.py:74-75`);
  HTTP-менеджер отправляет chunks по `BATCH_CHUNK_IDS_MAX = 200` (`remote_manager.py:50`,
  цикл `remote_manager.py:415-416`) и сливает ответы chunks'ов в один ответ той же формы.
- Idы дедуплицируются с сохранением порядка первого появления (`remote_manager.py:403`);
  idы, уже лежащие в run-кэше (`batch_cache_hits`, `remote_manager.py:405-407`), и idы
  внутри TTL негативного 404 (`batch_negative_skips`, `remote_manager.py:409-412`) в
  POST не отправляются.
- Chunk, на который runner не ответил (транспортная ошибка, любой статус кроме 200,
  не-JSON тело), поднимает `RunnerError` с причиной: ответ не пустится молча и скрытого
  per-id цикла после неудачи нет (`remote_manager.py:424-438`).

### Кэш-правила batch'а
- Сообщённые runner'ом `missing_ids` попадают в негативный кэш на
  `NOT_FOUND_TTL_SECONDS = 10.0` (`remote_manager.py:448-451`); следующий batch отвечает
  по ним из кэша без запроса, пока TTL не истёк (`remote_manager.py:410-412`).
- Finished-запись из `found` кормит run-кэш `CACHE_RUNS = 400` (`remote_manager.py:445-446`).
- Cooldown event-кэша: `EVENT_COOLDOWN_SECONDS = 4.0`, зажат между
  `EVENT_COOLDOWN_MIN_SECONDS = 1.0` и `EVENT_COOLDOWN_MAX_SECONDS = 60.0`
  (`remote_manager.py:46-48`, зажим `remote_manager.py:279-280`): внутри окна warm-активная
  run отвечает из кэша без HTTP (`remote_manager.py:281-283`).

### Правило compaction expansion
- Runner добавляет к ответу compaction-ruны (`kind = 'compact'`) сессий, к которым попали
  найденные idы, исключая interrupted (`runs.py:1302-1311`). HTTP-клиент дедуплицирует
  compaction'ы по `run_id`, потому что "chunks of one session answer twice"
  (`remote_manager.py:452-456`); `_runs_from_batch` ключует по `run_id`, поэтому compaction,
  который одновременно является запрошенным id, входит в набор один раз
  (`mission_stats.py:86-101`). Id без записи просто отсутствует: его Live State и строки
  event-лога остаются как есть (`mission_stats.py:89-90`).

## 4. Event cache and cursor semantics

`events.read(run_id, 0)` (`remote_manager.py:201-227`):

- **cold**: `_fetch` pages `after` until an empty page or the cursor stops moving,
  at most 200 pages (`remote_manager.py:251-260`); the history is stored as
  `(entries, cursor, status, checked_at, rechecked_at)` — the request stamp and the status
  clock, both stamped at the same instant — only when the runner answered 200
  (`remote_manager.py:219-223`).
- **warm, finished run**: the cached history is returned with no request at all
  (`remote_manager.py:216-217`).
- **warm, active run**: only events after the saved cursor are fetched
  (`_fetch(run_id, cursor)`, `remote_manager.py:218`); the runner may replay events at the
  cursor, so appended events are deduplicated by their envelope `seq`
  (`_event_key` `remote_manager.py:174-178`, `_append_new_events` `remote_manager.py:181-192`).
- **status re-check**: while the cached status is not finished, once
  `STATUS_RECHECK_SECONDS` (60.0) passes since the last re-check the status is re-read from
  the run record ahead of the cooldown gate, so a run polled every window still has its quiet
  finish observed (`remote_manager.py:228-236`). Only `checked_at` is stamped by a fetch
  (`remote_manager.py:246-248`), never `rechecked_at`: the two clocks stay separate.
- **cooldown gate**: inside `EVENT_COOLDOWN_SECONDS` (4.0, bounded 1.0-60.0) a warm active
  run answers from the cache with no request (`remote_manager.py:237-240`).
- `after > 0` is a plain fetch at the cursor, never served from the cache
  (`remote_manager.py:209`). A transient answer (transport failure, non-200): the warm
  cache stays as it is and nothing is stored (`remote_manager.py:219-220, 241-242`).

## 5. Invalidation and freshness rules

- `invalidate_run(run_id)` drops the record, the events and the negative entry together;
  `cancel()` calls it right after a successful `POST /v1/runs/{id}/cancel`
  (`remote_manager.py:320-326, 340`).
- A real record beats a stale 404: when `get_run` gets a finished body it also clears that
  id from the negative cache (`remote_manager.py:135-136`).
- Transient answers are never cached (timeout, 401, 403, 5xx, non-JSON body): the next call
  asks the runner again (`remote_manager.py:131-132, 241-242`).
- A failed `list_runs` returns `[]` and is not stored, so a compaction run created after a
  failed query shows up on the next call (`remote_manager.py:167-168`).
- An expired list entry falls through to a fresh fetch, so a new compaction run appears
  once the TTL passes (`remote_manager.py:161-162`).
- Two sessions never share one list entry: the key is the whole `(limit, session_id)` pair
  (`remote_manager.py:158`; pinned by `test_two_sessions_never_share_one_session_list_cache_entry`,
  `test_remote_manager.py:147-168`).
- A failed index refresh leaves the previous index in place; the failure itself is not
  stored (`remote_manager.py:284-291`).

## 6. Dashboard-side mission and task caches (same process)

- `_SUMMARY_CACHE` keyed by `mission_id`: TTL `SUMMARY_TTL_LIVE = 15.0` while the mission
  runs, `SUMMARY_TTL_FINISHED = 21600.0` (6 h) once completed/failed, so a board with many
  cards does not re-read the runner on each refresh (`board_stats.py:385-387, 467`).
- `_STATS_CACHE` holds the full card under the same mission id, stamped at the same time as
  the figures so both expire together; whichever route fills first answers the other
  (`board_stats.py:391-396, 482-484`; `board_api.py:2498-2510`).
- A failed figures read keeps the last good figures and is retried sooner:
  `RETRY_FAILED_SECONDS = 30.0` (`board_stats.py:388, 476-481`). `cached_mission_figures`
  answers from the cache or nulls without waiting and recomputes stale entries in a
  background pool, `FIGURES_WORKERS = 3` (`board_stats.py:389, 494, 507-513`).
- `_TASK_STATS_CACHE` keyed by `(mission_id, task_key)`: `TASK_STATS_TTL_ACTIVE_SECONDS = 15.0`,
  `TASK_STATS_TTL_FINISHED_SECONDS = 21600.0`, pruned on every write down to
  `TASK_STATS_CACHE_MAX_ENTRIES = 300` (expired entries first, then the oldest)
  (`board_api.py:109-117, 130-145`).

## 7. Before/after request counts, as pinned by the tests

"Before" is the same sequence of calls without the cache; "after" is the count asserted
with the cache in place.

| behaviour | without cache | with cache | evidence |
|---|---|---|---|
| repeated `get_run` of a finished run | 1 request each, 2 for 2 asks | 1 total | `assert sum("/v1/runs/run_a" …) == 1  # a finished run is cached` (`test_remote_manager.py:65`) |
| repeated `events.read` of a finished run | 1 request each | 0 extra requests (`assert len(calls) == n`) | `test_remote_manager.py:73-75` |
| definite 404 for a run id | every ask hits the runner (2 asks = 2 requests) | second ask inside `NOT_FOUND_TTL_SECONDS` from cache: 1 total, expired: 2 total | `test_remote_manager.py:220, 224`; same shape at `:243` and `:246` |
| repeated session list | 2 identical `list_runs(500, "s1")` = 2 requests | 1 request; a second session asks again = 2 total | `test_remote_manager.py:118, 120` |
| session list TTL expiry | 2 asks = 2 requests | 1 inside the TTL, 2 once past it | `test_remote_manager.py:141, 144`; new compaction visible after expiry: 2 calls (`:186, 190`) |
| list read for missing provider fields | each of 3 `get_run` asks would fetch its own list | 1 `limit=500` fetch for all three | `assert sum(c.endswith("/v1/runs?limit=500") …) == 1` (`test_remote_manager.py:109`) |
| active-run events | each `read(…, 0)` re-downloads the history | 2 reads = 3 requests (pages `after=0`, `after=1`, one incremental page), exactly one `after=0` | `test_remote_manager.py:326-327`; grown cache: no `after=0` in later calls (`:351`) |
| transient failures (500, 403, ConnectError) | never cached: all 6 asks reach the runner | same — correctness, not saving | `assert len(calls) == 6` (`test_remote_manager.py:308`); transient then healthy: no further ask once cached (`:282-284`) |
| card figures helpers share one snapshot | `stats_for_runs` + `token_totals` without snapshot: 14 `get_run` + 8 event reads | with the shared snapshot: 0 + 0 reads | `test_board_stats.py:388-389` vs `:399-404` |
| one mission card | each run record and event log refetched per figure | fetched once each: 7 `get_run` + 4 event reads (store `list_runs` walks session rows through `get_run`, so linked ids read twice) | `test_board_stats.py:367-373` |
| cache bounds | unbounded growth | `list_cache` stays at 64 after 69 distinct queries; `not_found_cache` at 200 after 205 | `test_remote_manager.py:207-211, 311-317` |

On the runner side the same flow ends in `StatsSnapshot` dedup (section 1), the per-mission
`_SUMMARY_CACHE`/`_STATS_CACHE` (section 6) and the negative-404 and cursor caches
(section 4): a refreshed board with finished missions talks to the runner about every 15 s
per live mission and every 6 h per finished one, instead of on every card render.
