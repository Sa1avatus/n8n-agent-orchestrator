# Board ops — design

Design of the operations part of the mission board, built on the conventions
recorded in `ahawr-runner/docs/board-ops-notes.md` (T001–T007): one store
(`BoardStore`, optimistic locking), one FastAPI app (the dashboard on port
8701), host-side scripts run detached via `Win32_Process.Create`, no external
packages, parameterized SQL only.

## Architecture

Two components with a strict split of duties:

- **Dashboard (writer)** — the `ahawr-runner` FastAPI app (`dashboard.py`)
  gains the ops routes under `/api/board` using the existing `add_board_routes`
  mounting pattern (board_api.py:137-160) and the existing static-file serving
  pattern (`GET /static/{name}`, `Cache-Control: no-store`, dashboard.py:125-144).
  The browser only *writes* commands (after confirmation for dangerous ones)
  and *reads* results, settings, the agent heartbeat and the published
  watcher/environment data. The dashboard container has no docker and no host
  processes, so it never executes anything.
- **Host agent (executor)** — `data-tables/ops/board_agent.py`: plain Python,
  no external packages, started detached exactly like `queue_watch.py`
  (CIM `Win32_Process.Create` of `D:\Python312\python.exe
  D:\n8n\data-tables\ops\board_agent.py`, per queue_watch.py:170-179). It polls
  `board.commands` every few seconds, executes **only** whitelisted actions,
  writes the `board.agent` heartbeat row, publishes the tail of
  `real_queue.log` into `board.queue_log` and a parsed watcher/environment
  snapshot into `board.host_snapshot`.

Shared rules:

- Commands are rows in `board.commands`; the dashboard writes them, the agent
  executes them. There is no other execution path.
- **No arbitrary shell commands.** Every argv the agent runs is built from
  fixed dictionaries inside the agent (service names, kill patterns, script
  paths, preset names, notification script). Unknown actions, or arguments
  outside the allowed values, are rejected with `status = rejected` and a
  reason recorded in `result_json`.
- **No argument carries a path or a container name** — the allowed values
  (services, scripts, presets) come from the dictionaries in the agent
  itself, not from the request.
- **One command runs at a time**; stale (running past the timeout) commands
  are marked `failed` (see "Command protocol").
- Secrets (`.env` values, keys, tokens, DSN, chat ids) are never read into a
  command result or shown in the UI; results are truncated and scrubbed of
  anything that looks like a credential.

## Engine registry (Runner-owned)

The Runner is the single source of truth for execution engines: `GET
/v1/providers` (api.py:526-533) answers the provider views and the engine
names registered in the runner's `ProviderRegistry`. The board keeps no
engine registry of its own and no manual fallback list: an engine the form
names is accepted only if this answer contains it (unknown name → 400 with
the field named), and a board without a runner source has nothing to check
against.

How the dashboard reads it (server-side only):

- The browser never calls `/v1/providers`; engine names reach it only
  through the board's own endpoints. `dashboard.py:193-194` builds a
  `RunnerSource` from `settings.runner_url` and `settings.runner_api_key`
  (the settings defaults, not values written anywhere in the board or the
  UI), and the request carries the runner's own auth header `Authorization:
  Bearer <runner_api_key>` (sources.py:107), which the runner validates in
  `authorize` (api.py:386-391). The runner API key stays server-side: it is
  never sent to the browser and never appears in any error message the UI
  receives.
- The engine listing is cached for `ENGINES_CACHE_TTL_SECONDS` (10 s,
  board_providers_api.py:75) under a lock (`_runner_engines`,
  board_providers_api.py:541-558); a provider save reads the engines fresh
  with no cache (`_save_engines`, :561-574), so an engine the runner
  dropped inside the TTL is not accepted.

**Runner unavailable — the 503 contract** (`_fetch_runner_engines`,
board_providers_api.py:497-538): every read goes through the `RunnerSource`
(`app.state.runner`) to `GET /v1/providers` with its Bearer header, and
retries are bounded: `PROVIDERS_MAX_ATTEMPTS` tries, `PROVIDERS_RETRY_DELAY_SECONDS`
times the attempt between tries, `PROVIDERS_REQUEST_TIMEOUT_SECONDS` per
request. 401/403 raise "the runner refused the request, check the API key";
404 "the runner has no /v1 providers"; a timeout, a connection error or any
5xx is retried and then raises `EngineRegistryError` naming the status or
the failure kind, never the key. All of these are answered as **503** with
the stable field `engine_registry_error` (`_on_engine_registry_error`,
:577-593), and nothing is cached on failure, so the next request tries
again instead of answering an empty engine list. A save whose runner cannot
be reached, or a board with no runner source at all, is refused with the
same 503 and nothing is written, because the engine check runs before the
store call — there is no local registry to fall back to.

## Tables

All in the `board` schema (per `ahawr-runner/docs/board-schema.sql:7`
`CREATE SCHEMA IF NOT EXISTS board;`), created idempotently the same way the
existing seven tables are. Version columns follow the existing convention:
ISO-8601 / timestamptz stamps compared as the optimistic-locking version.

### board.commands

One row per command. Columns:

| Column | Type | Meaning |
|---|---|---|
| `id` | bigint PK | sequence |
| `action` | text | whitelisted action name |
| `args_json` | jsonb | arguments, validated against the whitelist |
| `status` | text | `new` → `running` → `done` / `failed` / `rejected` |
| `requested_by` | text | dashboard user name |
| `requested_at` | timestamptz | when the dashboard wrote the row |
| `started_at` | timestamptz | when the agent claimed it |
| `finished_at` | timestamptz | terminal state |
| `result_json` | jsonb | result or rejection reason (scrubbed, truncated) |
| `confirm_token` | text | set on dangerous commands at confirmation; kept for the audit trail |

Every write of `status` goes through the same store layer as the rest of the
board (`BoardStore` abstract methods + `InMemoryBoardStore` + `PgBoardStore`,
parameterized SQL, `SELECT ... FOR UPDATE` + version check in the Pg store).

### board.agent

One row per heartbeat, newest first:

| Column | Type | Meaning |
|---|---|---|
| `id` | bigint PK | sequence |
| `heartbeat_at` | timestamptz | last agent poll timestamp |
| `version` | text | agent script version string |
| `host_info_json` | jsonb | host facts (python version, disk free, uptime) |

The UI disables action buttons when `heartbeat_at` is older than **30 s**
(banner "host agent not responding").

### board.settings

Key/value table for operator-tunable values:

| Column | Type | Meaning |
|---|---|---|
| `key` | text PK | settings key |
| `value_json` | jsonb | validated value |
| `updated_at` | timestamptz | version for optimistic locking |

Keys and defaults (defaults equal the current values in `real_queue.sh`):

| Key | Type / range | Default | Used by |
|---|---|---|---|
| `loop_no_progress_runs` | int 1–10 | 3 | real_queue.sh patch |
| `loop_max_runs_per_mission` | int 1–100 | 15 | real_queue.sh patch |
| `loop_max_consecutive_failures` | int 1–10 | 2 | real_queue.sh patch |
| `loop_docker_wait_minutes` | int 10–600 | 120 | real_queue.sh patch |
| `loop_max_failed_launches` | int 1–20 | 6 | real_queue.sh patch |
| `rate_limit_commands_per_minute` | int 1–30 | 5 | command creation |
| `stale_command_timeout_seconds` | int 60–3600 | 600 | stale reaper |
| `model_pairs` | list of `{name, worker_model, worker_provider, reviewer_model, reviewer_provider}` | (the currently approved pairs from `hermes_config`) | `switch_model_pair` |
| `notify_events` | list from {mission_end, mission_failed, alert, docker} | [mission_end, mission_failed] | `send_test_notification` / agent notices |

The dashboard form validates ranges and writes with optimistic locking
(`expected_version` = the row's `updated_at`, ConflictError → 409 like the
board writes); every write lands in `board.changelog` with the previous row.

### board.queue_log

Published tail of `real_queue.log`:

| Column | Type | Meaning |
|---|---|---|
| `id` | bigint PK | sequence |
| `at` | timestamptz | line timestamp (parsed from the line prefix) |
| `line` | text | the log line (verbatim, no secrets in it) |

The agent reads incrementally, the same way `queue_watch.py:new_lines`
tracks byte offsets; it keeps the newest 1000 rows and prunes older ones.
The mission card shows the loop-protection counters from these lines
("no progress in N runs", "giving up", "two failures in a row").

### board.host_snapshot

Published watcher/environment data, one row per agent poll:

| Column | Type | Meaning |
|---|---|---|
| `id` | bigint PK | sequence |
| `at` | timestamptz | snapshot time |
| `data_json` | jsonb | parsed data |

`data_json` contents (all parsed, read-only, no action):

- Docker VM: `avail_mb`, `swap_used_mb`, PSI `mem_some10/mem_full10/io_some10/io_full10` (from the `docker_watchdog.ps1` probe of `/proc/meminfo` + `/proc/pressure/*`, docker_watchdog.ps1:97-103) — the VM memory graph.
- Watchdog: last action, restart count per day, last incident (from `docker_watchdog.csv` / `docker_incidents.csv` tails).
- Queue: alive or not, current mission/task, age of the last event, protection counters (from `real_queue.log` head/tail).
- `queue_watch`: last sent notices (from `queue_watch.state.json` / `real_queue.log`), notices/hour.
- `tg_relay`: alive, last update id (from `tg_relay.offset`), last log line.
- n8n container: running (process count of `n8n-autonomous-agents` via `docker ps`).
- Whitelisted service health: the four `health` booleans (per the health-check table below).
- `hermes_config`: current worker/reviewer/architect model+provider (read-only).
- Memory limits: current `mem_limit`/`memswap_limit` of ahawr-runner and ahawr-retrieval, `CLAUDE_RUNNER_PROC_DATA_LIMIT_MB`, `MEM_GUARD_*` values.
- Hardware (GPU power limit, Afterburner curve, GPU governor): **display only**, never changed — shown from `gpu_power_governor.log` head, display-only per the mission rule.

## Command protocol

Lifecycle: `new → running → done | failed`, with `rejected` possible at
admission time (dashboard validation or agent validation).

**Write (new).** `POST /api/board/commands` with `{action, args, requested_by}`:

1. Server validates the action against the whitelist and the args against the
   allowed values (same dictionary the agent uses; unknown action/arg → 400).
2. Rate limit: reject with 429 if the number of `board.commands` rows with
   `requested_at` in the last 60 s is already `rate_limit_commands_per_minute`.
3. Dangerous actions require a `confirm_token` (see below); without it the
   request gets a pending token, not a row.
4. Otherwise insert a row `status = 'new'` (parameterized INSERT, same
   optimistic-lock store layer as the other board tables).

**Claim (running).** The agent, each poll, in one transaction:

```sql
BEGIN;
SELECT id FROM board.commands WHERE status = 'new'
 ORDER BY requested_at LIMIT 1 FOR UPDATE;
SELECT count(*) FROM board.commands WHERE status = 'running';
-- if the count above is > 0: ROLLBACK and skip this poll
UPDATE board.commands SET status = 'running', started_at = now()
 WHERE id = <claimed id> AND status = 'new';
COMMIT;
```

The `UPDATE ... WHERE status = 'new'` makes the claim atomic; the
"single running command" invariant is the `count(*)` check in the same
transaction (a second concurrent claim rolls back).

**Execute.** The agent runs the whitelisted argv (see the whitelist). Each
step's output is captured; any step that fails aborts the remaining steps.

**Finish (done / failed).** On success: `status = 'done'`, `finished_at = now()`,
`result_json` = per-step summary (truncated, scrubbed). On failure:
`status = 'failed'`, `result_json` = error summary. For actions with a
health check after (rebuild_service), success means the health probe
passed; a failed probe is `failed`, not `done`.

**Rejected.** A command is written `status = 'rejected'` (not `new`) when the
agent finds, at claim time, an argument or precondition it does not accept —
e.g. `rebuild_service` while a mission is running, `restart_tg_relay` when
the relay is already alive or disabled. The reason goes into `result_json`.

**Stale timeout.** A `running` command older than
`stale_command_timeout_seconds` (default 600 s) is marked `failed` with reason
"stale (running longer than timeout)". The agent reaps its own rows; when the
agent heartbeat is itself stale (> 30 s), the dashboard reaper applies the same
rule so a dead agent can never leave a command stuck in `running`.

**Health check per whitelisted service** (read-only reference for the
post-action checks and for the snapshot):

| Service | Health URL / command |
|---|---|
| ahawr-runner | `docker exec ahawr-runner sh -c 'curl -s -m 8 -H "Authorization: Bearer $CLAUDE_RUNNER_API_KEY" localhost:8700/health'` |
| ahawr-dashboard | `http://localhost:8701/healthz` |
| ahawr-retrieval | `docker compose exec ahawr-retrieval python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8500/health').read().decode())"` |
| ahawr-litellm | `docker compose exec litellm python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:4000/health/liveliness', timeout=3)"` |

Task-boundary check (for `rebuild_service`, `pause_at_boundary`,
`set_llama_preset`): the agent polls `GET localhost:8701/api/runs`
(header `X-AHAWR-Dashboard: 1`) the way `_deploy_memguard.sh:8-24` does —
among the first 8 runs take the `role == 'worker'`, `status == 'running'`
one; no such run = no running mission. `pause_at_boundary` waits until the
task id in that run's title changes, with an 8 h deadline.

## Confirmation and rate limit

**confirm_token — 60 s, single use, bound to action and args.**

For a dangerous action the dashboard does not create the command row
immediately:

1. `POST /api/board/commands` with a dangerous action: the server validates
   the action and args, then returns a pending confirmation object
   `{confirm_token, expires_at = issued_at + 60 s, description}` describing
   what will be interrupted/changed (e.g. which run is canceled, which service
   is rebuilt, which memory value is set). No row is written yet.
2. The token is `HMAC-SHA256(server secret, action + args_json + nonce)`
   (first 32 hex chars); the server keeps pending tokens in memory
   `{token: (action, args_json, issued_at)}` and prunes entries older than
   60 s.
3. The user confirms in the UI; the dashboard re-sends
   `POST /api/board/commands/confirm` with `{action, args, confirm_token}`.
   The server checks: the token is present, unexpired, and its binding
   `(action, args_json)` matches the request; the token is then **consumed**
   (removed before the row is inserted), so it is single-use. Only then is
   the row written: `status = 'new'`, `confirm_token` stored in the row for
   the audit trail.
4. A replay of the same token, a token bound to different args, or an
   expired token → 400 ("token expired / already used / does not match").
   The pending-token store is in-memory: a server restart discards unconfirmed
   tokens, which is acceptable because a token is only valid 60 s.

**Rate limit.** At most `rate_limit_commands_per_minute` (default 5) command
rows may be created per 60 s, counting all rows (including rejected) whose
`requested_at` falls in the window. Exceeding it → 429 with the current count.
The limit is itself a `board.settings` key so the operator can tune it.

**One command at a time.** Guaranteed by the claim transaction above: a new
claim is refused while any row is `running`.

## Action whitelist

Fixed dictionary in `board_agent.py`: `action → executor function` with an
argument validator per action. Any action outside this table, or any argument
value outside the allowed values, is rejected with a reason. All argv is
taken from the agent's dictionaries (`SERVICES`, `KILL_PATTERNS`,
`SCRIPTS`, `PRESETS`, `PAIRS`) — the request only supplies dictionary keys.

| Action | Args (allowed values) | Dangerous | Task boundary required | Effect |
|---|---|---|---|---|
| `stop_mission` | none | yes | no | Cancel the running Worker run via the runner API, then kill the queue chain; mission state untouched, a later resume continues from the current task |
| `pause_at_boundary` | none | yes | yes (waits for the boundary itself) | Wait until the worker task id changes (8 h deadline), then stop the queue chain and stop the n8n container |
| `resume` | none | no | no | Start `queue_watch`, which starts the queue itself |
| `restart_queue` | none | no | no | Kill the queue chain, relaunch `real_queue.sh` detached |
| `restart_queue_watch` | none | no | no | Kill `queue_watch`, relaunch it |
| `start_mission_done_watch` | none | no | yes | Start `mission_done_watch.py` (enables the flags of a completed mission and rebuilds the containers) unless it already runs |
| `restart_docker_watchdog` | none | no | no | Relaunch `docker_watchdog.ps1` |
| `restart_tg_relay` | none | no | no | Relaunch `tg_relay` (only when the liveness count is 0 and the `tg_relay.enabled` marker exists; otherwise rejected) |
| `rebuild_service` | `service` ∈ {ahawr-runner, ahawr-dashboard, ahawr-retrieval, ahawr-litellm} | yes | yes (only at a task boundary, or with no mission running) | `docker compose up -d --build <service>`, then the service's health probe must pass |
| `docker_update_memory` | `service` ∈ {ahawr-runner, ahawr-retrieval}; `gb` ∈ {2,3,4,5,6,7,8} | yes | no | `docker update --memory=<gb>g --memory-swap=<gb>g <service>` |
| `set_llama_preset` | `preset` ∈ {`enable_thinking`, `ensure_prod_preset`} | yes | yes | Run the existing `enable_thinking.sh` / `ensure_prod_preset.sh` unmodified, wait up to 450 s for a healthy llama-server |
| `switch_model_pair` | `pair` = a key of `board.settings.model_pairs` | no | no | Parameterized update of `hermes_config` (`worker_model`, `worker_provider`, `reviewer_model`, `reviewer_provider`) with optimistic locking; effective from the next run |
| `send_test_notification` | none | no | no | Send one test message through the host notification path |

**Explicit exclusions.** There are **no actions for GPU/hardware settings**
(GPU power limit, Afterburner curve, GPU governor — display only), and **no
actions for `llama-cpp-server` or `ahawr-postgres`** (llama-cpp-server lives in
a separate compose stack with its own apply scripts; ahawr-postgres is never
started or stopped by the ops scripts and is reached only via
`docker exec ahawr-postgres psql`). No argument in any action carries a path
or a container name; the only service names an argument may take are the
whitelisted ones above.

**argv per action (all from agent dictionaries):**

- `stop_mission`:
  1. `curl -s -m 20 -X POST -H 'X-AHAWR-Dashboard: 1' localhost:8701/api/runs/{run_id}/cancel` — `run_id` is resolved by the agent from `GET /api/runs` (first worker/running run, per the task-boundary check), never taken from the request.
  2. `powershell.exe -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '[r]eal_queue\.sh|[w]ait_mission_end|[l]aunch_mission' } | ForEach-Object { taskkill /PID $_.ProcessId /T /F | Out-Null }"` (bracketed patterns so powershell never matches itself).
- `pause_at_boundary`: task-boundary wait (poll `GET /api/runs`, 8 h deadline), then the queue-chain kill above plus `docker stop -t 30 n8n-autonomous-agents`.
- `resume`: `powershell.exe -NoProfile -Command "Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine='D:\Python312\python.exe D:\n8n\data-tables\ops\queue_watch.py'; CurrentDirectory='D:\n8n\data-tables\ops'} | Out-Null"`.
- `restart_queue`: the queue-chain kill above, then
  `powershell.exe -NoProfile -Command "Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine='C:\Program Files\Git\usr\bin\bash.exe -c \"export PATH=/usr/bin:/mingw64/bin:$PATH; cd /d/n8n/data-tables/ops && NOWAIT=1 /usr/bin/bash real_queue.sh >> real_queue.out 2>&1\"'; CurrentDirectory='D:\n8n\data-tables\ops'} | Out-Null"`.
- `restart_queue_watch`: kill pattern `[q]ueue_watch\.py` (taskkill tree), then the CIM Create of `D:\Python312\python.exe D:\n8n\data-tables\ops\queue_watch.py`.
- `restart_docker_watchdog`: `powershell -NoProfile -ExecutionPolicy Bypass -File D:\n8n\data-tables\ops\docker_watchdog.ps1`.
- `restart_tg_relay`: liveness count of `python.exe` matching the two-piece pattern `tg_relay`+`.py` must be 0 and marker `tg_relay.enabled` must exist, then CIM Create of `D:\Python312\python.exe D:\n8n\data-tables\ops\tg_relay.py`.
- `rebuild_service`: `docker compose up -d --build <service>` (run from `/d/n8n`), then the service's health probe from the table above must pass.
- `docker_update_memory`: `docker update --memory=<gb>g --memory-swap=<gb>g <service>`.
- `set_llama_preset`: `bash D:\n8n\data-tables\ops\enable_thinking.sh` or `bash D:\n8n\data-tables\ops\ensure_prod_preset.sh` (paths from the `SCRIPTS` dictionary; argv: none), then wait up to 450 s for the llama-server health probe.
- `switch_model_pair`: parameterized `UPDATE "data_table_user_1S21PsMqT0FpR7eD" SET ... WHERE "updatedAt" = %s` via `pgdb.x()` — values from the `model_pairs` setting, never from a free-text field.
- `send_test_notification`: run the host notification script (`notify.py` path from the `SCRIPTS` dictionary) with the fixed test message; bot token stays in `.env` and is never read into logs or results.

## Control status contract

What the Control tab (`board_control_view.js`, fed by `GET
/api/board/ops/status`) displays, which component is the authoritative source
of every displayed value, when that value is fresh, and which component
executes each action. Written after the queue moved into the `ahawr-queue`
container (cutover 2026-11-22, `data-tables/ops/cutover_queue.log`: "DONE:
queue is running in ahawr-queue; host queue_watch.py and board_agent.py
remain stopped").

### Root cause of "Queue stopped"

The Control tab labels the queue row "Queue stopped" whenever
`process_panel.queue.alive` is falsy (`board_control_view.js:93,96`). `alive`
is read only from the `queue.alive` field of the newest `board.host_snapshot`
row (`board_ops_api.py:111-118` → `board_ops_state.py:144-149`). That field
was computed by the host board agent from a PowerShell process count of the
host's `real_queue.sh`/`real_queue_board.sh` chain
(`data-tables/ops/board_agent.py:77-83`). After the cutover no publisher of
that field remains:

1. the queue runs inside `ahawr-queue` as `queue_ctl`; no `real_queue.sh`
   process exists on the host, so the old probe would answer 0 even if run;
2. the host agent is retired (`data-tables/ops/board_agent.py:1-5`) and was
   stopped by the cutover (log above);
3. the container agent publishes no snapshot from its main loop
   (`ahawr-runner/src/ahawr_runner/board_agent/commands.py:799-801`), and its
   `queue` section carries no `alive`, `mission` or `task`
   (`board_agent/publish.py:78-91`).

So nothing writes the field the UI reads, and the tab shows "Queue stopped"
whatever the queue's real state; the same stale read decides "Run now"
(`board_run_mission.py:159-168`, `docs/board-run-mission.md:16`). The fix
direction of this contract: the queue agent publishes its own state (see
"Additive heartbeat fields"), and a missing publisher reads as STALE/UNKNOWN,
never as stopped.

### Authoritative sources and freshness

| Displayed value | Source (table/field) | Freshness rule |
|---|---|---|
| Host agent | newest `board.agent` row, `heartbeat_at` (`board_ops_api.py:121-124`), written by the queue agent every tick (`commands.py:784`, `:442-449`) | `alive` when the age ≤ 30 s; missing, unparseable or older = stale (`board_ops_state.py:84-89`) |
| Queue | the queue agent's own `queue_ctl` child: `QueueChild.alive()` (`commands.py:540-541`) and the loop stop reason (`queue_ctl/loop.py:19-25`); published through the additive heartbeat fields | valid only while the agent heartbeat is fresh (≤ 30 s); a missing or stale heartbeat is STALE/UNKNOWN, never STOPPED |
| Mission | the mission the queue agent is working on: the mission of the n8n task state written last, when that state is `active` (not the head of `board.queue`, which may wait for another mission); published as `mission_id` | valid only while the heartbeat is fresh; null when no mission is selected |
| Task | the task id of the current Worker run: the run whose title carries `TASK <id>` (run resolution `commands.py:616-634`; run summaries `board_ops_state.py:92-102`); published as `task_id` | valid only while the heartbeat is fresh and the run is `queued`/`running`; otherwise null |
| Watcher (`mission_done_watch`) | the host process of `mission_done_watch.py` and its state file `mission_done_watch.state.json` (`mission_done_watch.py:40`); the liveness probe is the process count, the check the retired host agent used (`data-tables/ops/board_agent.py:84-90`, `:634-638`) | reported by the host-side bridge executor (`data-tables/ops/host_actions_worker.py:48`); fresh within 3 × the watcher cycle (3 × `POLL_SECONDS` = 60 s, `mission_done_watch.py:43` → 180 s); otherwise STALE/UNKNOWN |

### Freshness threshold

The threshold is **3 × the heartbeat cadence**. The queue agent writes a
`board.agent` heartbeat on every poll tick; the cadence constant is
`HEARTBEAT_SECONDS = 10`
(`ahawr-runner/src/ahawr_runner/board_agent/commands.py:30`; the poll period
is `POLL_SECONDS = 10`, `:29`, and the heartbeat is written every tick,
`:784`). Formula: `stale_threshold_seconds = 3 × cadence = 3 × 10 = 30 s`.
This is the value already in force: `STALE_AGENT_S = 30.0`
(`board_ops_state.py:54`), `THRESHOLDS.agent_stale_seconds = 30`
(`board_control_view.js:7`), the shared fixture `agent_stale_seconds: 30`
(`ahawr-runner/tests/control_view_cases.json:3`) and the "board.agent" table
above ("older than 30 s"). Every displayed value is shown only while its
source was written within this threshold; past it the value is STALE/UNKNOWN.

### Queue state model

The state is the queue agent's own knowledge, published under the freshness
rule above. Each condition is exact:

| State | Condition |
|---|---|
| RUNNING/BUSY | the `queue_ctl` process is alive (`commands.py:540-541`) and a mission is dispatched and not ended yet (`_run_one` waits for the mission end, `queue_ctl/loop.py:46-75`); a Worker run is `queued` or `running` |
| IDLE | `queue_ctl` is alive and the selection returns no mission (`next_mission_id()` is None, `queue_ctl/loop.py:102-109`); the loop idles |
| PAUSED | the boundary pause completed: `pause_at_boundary` ran (`commands.py:645-653`), `queue_ctl` exited with stop reason `paused` (`queue_ctl/loop.py:24`, `:76-78`) after the task in progress ended — the boundary is the point where the Worker task id changes (`board_ops_state.py:20-26`, `:160-178`); a `done` `pause_at_boundary` row exists in `board.commands` |
| STOPPED | **explicit only.** `queue_ctl` was stopped by an explicit command — `stop_mission` (`commands.py:637-642`), `restart_queue` (`:663-666`) or the agent's own SIGTERM shutdown (`board_agent/__main__.py:94-98`) — and an explicit stop record exists (a finished `stop_mission`/`pause_at_boundary` row in `board.commands`, or the agent's own stop record). A missing or stale heartbeat is **never** STOPPED — that is STALE/UNKNOWN |
| STALE/UNKNOWN | the agent heartbeat is older than 30 s (3 × cadence) or missing, so the queue state is unknowable (`board_ops_state.py:84-89`); the UI keeps the last published mission/task, flags them stale and disables every button (`control_view_cases.json`, "stale heartbeat disables every button") |
| ERROR | the agent or the queue reported a failure: a command ended `failed` (`AgentError`, `commands.py:742-743`), `queue_ctl` failed to start (`LAUNCH_FAILED`, `queue_ctl/loop.py:54-56`), or the poll loop exited `EXIT_ERROR` after `MAX_CONSECUTIVE_POLL_ERRORS = 5` consecutive poll failures (`board_agent/__main__.py:38`, `:68-72`) |

### Mission and Task output per queue state

| State | Mission row | Task row |
|---|---|---|
| queued (mission at the head of `board.queue`, not dispatched) | the mission id | — |
| starting (dispatched, the Worker run not visible yet) | the mission id | — |
| finishing (a Worker run is `queued`/`running`) | the mission id | the task id from the run title (`board_ops_state.py:92-102`) |
| paused (boundary pause completed) | the paused mission id — a later resume continues from the current task | — (the boundary task ended, the next has not started) |
| idle (`queue_ctl` alive, nothing selected) | — | — |
| stale (heartbeat > 30 s) | the last published mission id, flagged stale by the banner | the last published task id, flagged stale by the banner |
| stopped (explicit) | — | — (the stop reason lives in the command history) |
| error | the last published values | the last published values, plus the failed command's reason |

### Watcher states (`mission_done_watch`)

| State | Condition |
|---|---|
| RUNNING | the `mission_done_watch.py` process runs (the host-side process-count probe, `data-tables/ops/board_agent.py:84-90`) and its report is fresh |
| STOPPED | an explicit stop record exists (an explicit stop was requested and confirmed). Not inferred from the state file: the watcher writes `mission_done_watch.state.json` only when it processes a mission family (`mission_done_watch.py:366-383`), so its mtime is no liveness signal |
| STALE/UNKNOWN | no fresh report within 3 × the watcher cycle (180 s), the probe is unavailable, or the state file is missing or unreadable |
| ERROR | the watcher log (`mission_done_watch.log`, `mission_done_watch.py:41`) shows a failure, or the last result recorded for the watcher ended `failed` |

### Action routing

- **Queue-native actions** — `stop_mission`, `resume`, `restart_queue`,
  `pause_at_boundary` — are executed by the **queue agent** inside
  `ahawr-queue`: they act on the `queue_ctl` child process (`HANDLERS`,
  `commands.py:669-673`; `execute()`, `:730-743`). The dashboard only writes
  the `board.commands` row; there is no other execution path (this document,
  "Architecture").
- **Container actions** — `rebuild_service` — go through the **host bridge**:
  `POST /v1/host-actions` (`board_agent/host_bridge.py:17`, `:36-61`),
  executed by the host-side `host_actions_worker.py`
  (`data-tables/ops/host_actions_worker.py:79-85`), action and service inside
  the runner whitelist (`host_actions.py:103-117`). The queue agent never
  runs docker.
- **`start_mission_done_watch` / `stop_mission_done_watch`: host bridge
  only.** `mission_done_watch.py` runs `docker compose` commands on the host
  (`mission_done_watch.py:238-240`) and the queue container has no Docker
  socket (`board_agent/publish.py:41-43`), so the queue agent must never
  execute these actions — `execute()` already rejects an action it does not
  implement (`commands.py:738-740`).

### Additive heartbeat fields

The `board.agent` heartbeat carries today only `heartbeat_at`, `version` and
`host_info_json` = `{"pid": ...}` (`commands.py:442-449`); the container
snapshot has no `alive`/`mission`/`task` (`board_agent/publish.py:78-91`) and
the main loop publishes no snapshot (`commands.py:799-801`). The fields the
Control tab needs are therefore missing and are added to `host_info_json` —
additive: a reader of an older row keeps working when a key is absent, the
same pattern as the additive claim columns of `queue_ctl/state_store.py:61-67`:

| Field | Values | Written by |
|---|---|---|
| `queue_state` | `RUNNING`, `IDLE`, `PAUSED`, `STOPPED`, `ERROR` | the queue agent (its own `queue_ctl` state) |
| `mission_id` | string or null | the queue agent |
| `task_id` | string or null | the queue agent (the current Worker run) |
| `watcher_state` | `RUNNING`, `STOPPED`, `STALE`, `ERROR` | the host-side bridge executor — the queue container cannot see host processes (`board_agent/publish.py:41-45`) |

A reader that finds no field (an older row, or an agent that publishes none)
reads every value as STALE/UNKNOWN. This rule replaces the "Queue stopped"
guess.

## Modules

### Python modules (dashboard side)

All under `ahawr-runner/src/ahawr_runner/`, following the existing store/route
patterns of `board.py`, `board_pg.py`, `board_api.py`:

- **`board.py`** — extend the `BoardStore` ABC with the new abstract reads
  (`commands`, `settings`, `agent_heartbeat`, `queue_log`, `host_snapshot`)
  and the status transitions (`claim_command`, `finish_command`,
  `reject_command`, `reap_stale`, `upsert_setting`, `append_queue_log`,
  `insert_host_snapshot`); implement them in `InMemoryBoardStore` with the
  same `_check_version` / `_audit` order as the existing writes.
- **`board_pg.py`** — implement the same methods on `PgBoardStore` with
  parameterized SQL, `SELECT ... FOR UPDATE` + version check in one
  transaction (the claim transaction from "Command protocol"), table-name
  constants for the five new tables, and the changelog audit row for settings
  and status writes.
- **`board_commands.py`** — the command protocol server-side: whitelist
  dictionary shared with the agent (action → allowed args), dangerous-action
  list, `POST /api/board/commands` (validation, rate limit, pending confirm
  token), `POST /api/board/commands/confirm` (token consume + row insert),
  `GET /api/board/commands` (filterable journal), `GET /api/board/commands/{id}`,
  the stale reaper (runs on each dashboard poll when the agent heartbeat is
  stale), result scrubbing (truncate, strip credential-like strings).
- **`board_api.py`** — mount the new routers from `_build_router` /
  `add_board_routes` exactly like the existing board routes.
- **`data-tables/ops/board_settings.py`** — host helper used by the patched
  `real_queue.sh`: `get_setting(key, default)` via `pgdb.q()` with the default
  fallback when the database is unreachable (no external packages).

### Host agent

- **`data-tables/ops/board_agent.py`** — the executor: poll loop (every few
  seconds), whitelist dictionary with per-action argument validators and
  executors (all argv from fixed dictionaries), atomic claim, heartbeat write
  (`board.agent`), `queue_log` tail publication (incremental offset tracking
  like `queue_watch.py:new_lines`), `host_snapshot` publication (parsed
  `real_queue.log` head/tail, `queue_watch.state.json`, `docker_watchdog.csv` /
  `docker_vm.csv` tails, `tg_relay.offset`, `docker ps` for n8n, the four
  health probes), rejection and stale reaping. Execution calls
  (`docker`, `powershell.exe`, `curl`) are isolated behind a small
  `run(argv)` seam so tests substitute a fake executor — no real
  docker/powershell/taskkill in tests.

### Static files

- **`board_ops.html`** — the "Операции" page served at `GET /static/board_ops.html`
  by the existing `_board_static` pattern (dashboard.py:125-144), linked from
  the board tab bar next to "Прогоны | Миссии"; loads
  `board_ops.js` and `board_ops.css`.
- **`board_ops.js`** — panels: processes (queue/watchers/n8n/worker state),
  watchers (VM memory graph, last notices, relay), environment (model pairs,
  presets, memory limits, mem_guard events, hardware display-only), action
  journal with filter and "repeat safe action"; two-step confirmation dialog
  showing the consequences before the token is sent; "host agent not
  responding" banner (heartbeat > 30 s) disabling all action buttons;
  auto-refresh that does not clobber dirty forms; all values through
  `esc()` (board_logic.js:23-31).
- **`board_ops.css`** — light/dark variables and `prefers-color-scheme` block,
  same variable set as `board.css` / `dashboard.html`.

### real_queue.sh patch (described, not applied by the mission)

Five parameter lines of `real_queue.sh` are replaced by reads from
`board.settings` via `board_settings.py` (defaults = current values, so a
database outage keeps the script working):

| real_queue.sh line | Current | Patched source |
|---|---|---|
| 183 `$same -ge 3` | no-progress after 4 runs | `loop_no_progress_runs` |
| 184 `$run -ge 15` | max runs per mission | `loop_max_runs_per_mission` |
| 191 `$fails -ge 2` | consecutive failures stop the queue | `loop_max_consecutive_failures` |
| 54 `lim=${1:-120}` | docker wait minutes | `loop_docker_wait_minutes` |
| 171 `for try in 1 2 3 4 5 6` | max failed launches | `loop_max_failed_launches` |

`real_queue.sh` itself is not modified by the mission; the patch text is
documented here for the operator to apply in a pause.
