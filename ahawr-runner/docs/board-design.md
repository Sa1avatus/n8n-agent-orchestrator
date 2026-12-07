# Board design

## Dashboard integration notes

This maps the existing dashboard so the mission board can plug in without breaking it.
Everything below is read-only research of the current code; no source file was modified.

## 1. FastAPI app and routes — `ahawr-runner/src/ahawr_runner/dashboard.py`

The whole page is served from one app built by `create_dashboard_app(settings, transport)`
(line 61), run under `main()` (line 341) with uvicorn on port 8701 (line 344).
Middleware: `TrustedHostMiddleware` on `DASHBOARD_HOSTS` (line 91). The page HTML is read
from the package resource at line 92 and returned verbatim by `GET /` (line 97) with
`Cache-Control: no-store` (line 99).

Route list (decorator, handler, line):

| Method | Path | Handler | Line |
| --- | --- | --- | --- |
| GET | `/` | `index` — returns `dashboard.html` | 97 |
| GET | `/healthz` | `healthz` — source names | 101 |
| GET | `/api/runs` | `list_runs` — multi-value filters, per-source fetch via `asyncio.gather` | 105 |
| GET | `/api/search` | `api_search` — full-text search over run events | 183 |
| GET | `/api/runs/{run_id}/events` | `run_events` — via `fetch_events` (line 166) | 225 |
| POST | `/api/runs/{run_id}/cancel` | `cancel_run` — requires `X-AHAWR-Dashboard: 1` header | 229 |
| GET | `/api/runs/{run_id}/export` | `export_run` — md/json download via `_download` (line 283) | 248 |
| GET | `/api/sessions/{session_id}/export` | `export_session` — whole-session download | 255 |

Supporting helpers: `sources(request)` (line 94) picks the configured sources; `_runs_match`
(line 313) post-filters runs (OR within a field, AND across fields); `_describe_error`
(line 333) maps transport errors to short strings.

## 2. `dashboard.html` structure (1009 lines, served as one file)

Layout: left `<aside id="side">` (header at lines 220-230, run list `<nav id="list">` line 231),
`<main id="main">` (line 233) which is filled dynamically with `#head`, `#run-toolbar`,
`#run-timeline`, `#run-ledger` and `#run-inspector` (see line 585).

- **Theme toggle**: an early `<script>` in `<head>` (lines 7-15) reads
  `localStorage["ahawr-dashboard-theme"]` before any CSS; CSS palettes for
  `:root[data-theme="light"]` (line 28), dark via `prefers-color-scheme` (line 31) and
  `:root[data-theme="dark"]` (line 42); the toggle button `#themebtn` is in the header
  (line 222), its IIFE script is lines 235-265 cycling auto/light/dark.
- **Mobile CSS**: `@media (max-width: 1100px)` (line 207, fixed `#run-inspector`) and
  `@media (max-width: 760px)` (lines 208-215, column layout, collapsed run-list columns).
- **Run view surfaces**: `board.css` is linked before `</head>`, so the toolbar, timeline,
  ledger, inspector, stop button and export chips carry `class="glass"` and take the
  `--glass-*` tokens there; geometry (padding, widths, grid columns) stays inline.
- **`esc()` helper**: defined at line 339 —
  `const esc = (s) => String(s ?? "").replace(/[&<>"']/g, ...)` — escape every interpolated
  string with it.
- **Hash routing**: the filter lives in the URL hash as `#field=value&...`
  (`urlFilter()` line 381, `writeUrl()` line 389, `parseFilter()` line 320); deep links
  append `#run=<id>` and `fromHash()` (line 996) on `hashchange` (line 997) selects the run.
- **Auto-refresh**: `setInterval(loadRuns, 3000)` (line 1005); the selected run polls its
  events every 1 s when active, 8 s when not (`poll()`, `S.timer = setTimeout(poll, ...)`
  at line 632, retry 4000 ms on error at line 626).

## 3. What `sources.py` polls (394 lines)

The dashboard has exactly two sources, held on `app.state` by the lifespan
(dashboard.py lines 66-86):

- **`RunnerSource`** (line 69, name `"ahawr-runner"`): polls ahawr-runner's own read-only
  API — `list_runs` (79, `GET /v1/runs`), `events` (95, `GET /v1/runs/{id}/events`),
  `cancel` (104, `POST /v1/runs/{id}/cancel`), `search` (114, `GET /v1/search`).
- **`HermesSource`** (line 248, name `"hermes"`, id prefix `HERMES_PREFIX = "hermes:"` line 24):
  polls the Hermes Agent API — `list_runs` (319, `GET /api/sessions` or
  `GET /api/sessions/{id}`), `events` (358, messages via `GET /api/sessions/{id}/messages`),
  `search` (377 — returns a note, Hermes text is not searched).

Shared helpers: `_check` (49), `_rows` (59), `hermes_entries` (175), `SourceError` (45).
**Note:** `sources.py` does not poll LiteLLM or llama-server health — nothing in the dashboard
reaches them. LiteLLM/llama are only used as the model backend of `provider="local"` runs
(`litellm/Dockerfile`, `.env.example`); there is no health endpoint in scope for the board.

## 4. Reusable functions for time / cost / speed / cache / thinking, by list of run_id

- **`mission_stats.stats_for_runs(manager: RunManager, run_ids: list[str]) -> dict`**
  (`mission_stats.py:45`) — the single function that computes everything for a mission:
  `runs`, `worker_hours`, `reviewer_minutes`, `architect_minutes`, `cost_estimate_usd`,
  `cost_real_usd` (excludes `provider="local"`), `tok_per_s`, `cache_ratio`, `compactions`
  (lines 72-82). Internals: `_minutes` (line 18) and `_run_ids_with_compactions`
  (line 29, pulls in the sessions' `kind="compact"` runs).
- Exposed to callers via **`POST /v1/stats/runs`** in `run_views.py:86`
  (`run_stats`, body `StatsBody.run_ids` max 2000, line 54) — the board can call this
  instead of reading events itself.
- **`run_views.summary(run, manager) -> dict`** (`run_views.py:17`) — per-run summary dict
  (title, status, model, provider, `cost_usd`, `context_tokens`, token breakdown, `live`)
  returned by `GET /v1/runs` (line 61) and `GET /v1/runs/{run_id}/events` (line 72).

## 5. Reusable functions in `store.py`, `events.py`, `local_pricing.py`

`store.py` (class `Store`, SQLite; methods are instance methods, line 68):
- `list_runs(limit=50, session_id="", role="", status="")` — line 308, newest first.
- `get_run(run_id)` — line 144.
- `session_run_ids(session_id, since=None)` — line 246.
- `running_local_workers()` — line 191 (run id, session, prompt head, think-policy fields).
- `local_compaction_running()` — line 182.
- `session_seconds_since(session_id, since)` — line 228; `counts()` — line 335.

`events.py` (class `EventLog`, line 289):
- `read(run_id, after=0) -> (entries, live_block)` — line 368.
- `is_live(run_id)` — line 365; `add` — line 330; `feed` — line 341; `prune` — line 308.
- Free functions: `entries_from(event)` — line 60; `StepTracker.feed` — line 235.

`local_pricing.py`:
- `LocalPricing.from_env(env)` — line 56 (reads `CLAUDE_RUNNER_LOCAL_PRICE_*` settings).
- `LocalPricing.enabled` (property) — line 74.
- `cost_from_events(path, default_mode="on") -> dict` — line 78, returns
  `cost_usd`, `by_profile`, `by_mode` (thinking on/off split) for one run's event log.
- `parse_rates(text)` — line 32.

## 6. Test organization

- `tests/conftest.py` — shared fixtures: `fake_bin` (fake `claude` binary, line 26),
  `workspace` (line 34), plus the `calls`/`wait_for` helpers used by dashboard tests;
  the venv is forced to import the local `src` tree (lines 14-17).
- `tests/test_dashboard.py` — 36 tests: activity logging, live block, filters
  (single/multi-value/OR/AND), search merge, stop-a-run, source-error reporting, host guard
  (`test_dashboard_settings_and_host_guard`, line 806), theme switcher (line 323), escaping
  (line 418), data-attributes/handler (line 348).
- `tests/test_dashboard_filters.py` — 6 fixtures for the Runs filter contract: OR inside one
  field and AND across fields on `/api/runs`, the dynamic `/api/filter-values` values (a role
  no record used is not offered until one carries it, an unknown role selects nothing), the
  counters counting run records rather than session groups, the mission filter keeping the runs
  of no mission in the unfiltered list, and the hash round trip with the bounded forwarding
  guard. The JS part is extracted like `test_dashboard_js.py` and runs in node; without node
  it skips with the reason in the message.
- `tests/test_dashboard_js.py` — 2 node-based tests: extracts the pure filter functions
  between the marker comments `// === pure filter functions (no DOM) ===` (dashboard.html
  line 274) and `// === end pure filter functions ===` (line 336), runs them in node
  and asserts `toggleValue`/`removeValue`/`clearFilter`/`runMatches`/`filterToQuery`/
  `parseFilter`; skips with a manual procedure if node is absent.
- `tests/test_board_ui.py` — pytest wrapper for the pure board logic in
  `src/ahawr_runner/board_logic.js` (T017 part 1): runs `tests/board_logic.test.js`
  in node, asserts the module has no DOM references, and checks the exported
  functions `esc`/`reorder`/`dropPosition`/`mergeServerIntoForm`/`parseHash`/
  `buildHash` load. Skips when node is missing; the manual check steps are in
  the test file's docstring: load `board_logic.js` in a scratch file, run the
  assertions from `board_logic.test.js` by hand (reorder front/middle/end and
  clamping, dropPosition chained with reorder for before/after, drop onto
  self as a no-op, the running-mission refusal and the running target staying
  first, merge keeping local edits with the `server_changed` flag set/cleared,
  hash round-trip, `esc`), and confirm `all ok` in node.
- Other suites: `test_runs.py` (24), `test_local_pricing.py` (8), `test_think_switch.py`
  (23), `test_search*.py` (12/22/8), `test_config_cli.py` (18), `test_context_probe.py`
  (7), `test_providers.py` (7), `test_think_policy.py` (8), `test_handoff.py` (1),
  `test_mem_guard.py` (14).

## 7. Where the board ('Прогоны | Миссии') tabs and static files go

Current markup has **no tab bar**: the only `.tabs` CSS (lines 191-193) styles the
inspector's internal Summary/Details tabs (`S.tab = "summary"`, line 270; inspector
rendering from line 896). The top-level layout is `#side` (left, lines 219-232) +
`#main` (line 233, filled by the script at line 585).

- **Tab bar insertion point**: add a `<nav class="tabs">` with two buttons
  (`Прогоны` = existing run view, `Миссии` = board) at the top of `<main>`, right after
  the `<main id="main">` open tag (line 233) and before the dynamic `#empty`/sections
  content — i.e. between line 233 and the first script insertion at line 585. The
  existing `.tabs` CSS (lines 191-193) can be reused for styling; the new tab state
  belongs in the `S` object (line 270). Hash routing: keep the `#run=...` deep link
  (`fromHash`, line 996) and add a `#view=...` (or similar) fragment handled in `urlFilter`/
  `writeUrl` (lines 381-394) so deep links stay shareable.
- **Static file serving**: currently there is none — `dashboard.html` is inlined via
  `importlib.resources` at dashboard.py line 92 and only `GET /` serves it (line 97).
  To serve board static assets (css/js), add an explicit route in `create_dashboard_app`,
  e.g. `@app.get("/static/{name}")` registered after `index` (after line 99), serving files
  from a new package resource folder with the same `no-store` headers. No change to
  `GET /` or to the existing API routes is required.
- **Board data source**: reuse `POST /v1/stats/runs` (`run_views.py:86`,
  `stats_for_runs` `mission_stats.py:45`) for per-mission time/cost/speed/cache, and
  `GET /api/runs` with `session_id=` filters (`dashboard.py:105`) or `store.session_run_ids`
  (`store.py:246`) to resolve a mission's run ids; thinking-mode split comes from
  `LocalPricing.cost_from_events` (`local_pricing.py:78`) per run's event log.

## 8. Environment and driver decision

Checked 2026-10-15 in the test venv (`python3 -m venv /tmp/venv`;
`/tmp/venv/bin/pip install -e 'ahawr-runner[dev]'`).

**Installed driver packages (absence):**
- `psycopg` — not installed.
- `psycopg2` — not installed.
- `asyncpg` — not installed.

Confirmed by `/tmp/venv/bin/pip list | grep -i -E 'psycopg|asyncpg'` → no output (exit 1).
`ahawr-runner/pyproject.toml` declares no Postgres dependency at all (only
`pydantic`, `fastapi`, `uvicorn`, `httpx`; `[dev]` adds `pytest`, `pytest-cov`,
`ruff`, `mypy`). The Dockerfile for `ahawr-dashboard` (built from the same
`ahawr-runner/Dockerfile`) installs only `python3 python3-venv git ca-certificates curl
ripgrep procps` via apt plus `uv` + `.[dev]` into a Python 3.12 venv — no `libpq`
and no `psycopg`/`psycopg2`/`asyncpg` anywhere. So there is **no Postgres driver
available in the dashboard image today**.

**Node:** available, v22.23.3 (`which node` → `/usr/local/bin/node`; `node --version`
→ `v22.23.3`). This is the same major line as the runner image base
(`node:22-bookworm-slim`), so the two node-based dashboard tests
(`tests/test_dashboard_js.py`) run in the venv rather than skipping.

**Networks of `ahawr-dashboard` and `ahawr-postgres`:**
docker-compose.yml declares **no explicit `networks:` block**, so both services sit on
the compose default bridge network (one shared stack network). `ahawr-postgres`
publishes **no port** to the host; inside the stack it is reachable at
`ahawr-postgres:5432`. `ahawr-dashboard` publishes only
`127.0.0.1:${AHAWR_DASHBOARD_PORT:-8701}:8701` (loopback-only) and reaches its
sources at `http://ahawr-runner:8700` and the Hermes API via `host.docker.internal`.
The network route from the dashboard to Postgres **already exists** (default network,
host `ahawr-postgres:5432`); what is missing is only the driver and the DSN. Note:
`RETRIEVAL_DATABASE_URL` (docker-compose.yml:90) belongs to the `ahawr-retrieval`
service, not to ahawr-runner. The dashboard's environment today carries no DSN
setting at all (`DASHBOARD_RUNNER_URL`, `DASHBOARD_RUNNER_API_KEY`,
`DASHBOARD_HERMES_URL`, `DASHBOARD_HERMES_API_KEY`, `DASHBOARD_HERMES_SOURCE` only).

**Dashboard tests pass in /tmp/venv:**
Command: `cd ahawr-runner && PYTHONPATH=src /tmp/venv/bin/pytest tests -k dashboard --no-cov -q`
Result: **38 passed, 169 deselected, 1 warning** (exit 0). The 38 = 36 from
`test_dashboard.py` + 2 from `test_dashboard_js.py` (the node-based ones, since
node is present).

**Windows-only known failures:** none recorded. The only platform-conditional test
is `tests/test_dashboard_js.py`, which skips with a manual procedure **if node is
absent** — node is present here, so both of those tests ran and passed. No other
test is documented as Windows-only.

**Chosen approach — direct `psycopg[binary]` connection from `ahawr-dashboard` via
`DASHBOARD_BOARD_PG_DSN`.**

Justification:
- The board needs **reads and writes** with **optimistic locking** and a
  **transaction** for the changelog; a helper HTTP endpoint would itself need a
  driver, a DSN and a new service, and would still have to talk to Postgres from
  somewhere. `psycopg[binary]` is the one dependency the mission allows, so the
  dashboard connects directly.
- The role is **least-privilege** (board-role.sql).
- `ahawr-dashboard` and `ahawr-postgres` already share the compose default network
  (route exists: `ahawr-postgres:5432`), so **only the env variable**
  (`DASHBOARD_BOARD_PG_DSN`, referenced in docker-compose.yml without a value) is
  needed there; no published port and no new network.
- The `psycopg[binary]` wheel **ships its own libpq**, so **no apt package is
  required** (the Dockerfile's apt line stays as it is: `python3 python3-venv git
  ca-certificates curl ripgrep procps`, plus `uv` + `.[dev]` into the 3.12 venv,
  Dockerfile lines 11 and 27-30).

## 9. Host scripts (`data-tables/ops`, read-only study T005)

### `real_queue.sh` (194 lines)

- `QUEUE` — line 16 (22 mission ids, lines 16-38; telegram first, then the
  llama speed-up missions, then the rest). Companion lists: `RETRY_FAILED`
  line 39, `ATTEMPTS10` line 40, `ATTEMPTS5` line 41, `NEEDS_FILE` line 42,
  `JSA` path line 43.
- Helpers: `running()` line 47 (count of AHAWR v13 executions in
  running/new/waiting), `status_of()` line 48 (mission state from the Live
  State table), `progress_of()` line 49 (event count so far), `alert()` line 50.
  `docker_wait()` line 53, `n8n_up()` line 62, `ensure_stack()` line 72
  (llama-cpp-server, ahawr-runner, ahawr-litellm + n8n health, up to 20 min).
- `check_env` — line 87: llama-cpp-server healthy and serving the prod model
  `qwen3.8-27b-gsq-rco-iq2-s-mtp` with `--ctx-size 131072` and
  `override-tensor` (lines 89-95), ahawr-runner and ahawr-litellm healthy
  (line 97); returns 1 on any problem, problems go to stdout.
- `db_window` — line 102 (`db_window <mission_id>|- [attempts]`): waits for
  zero running executions (line 105), dumps the four data tables to
  `/d/n8n/data/pg-backups` (line 109), then a Python heredoc via `pgdb`
  updates the hermes_config row `id=5`: `worker_model=<prod local model>`,
  `worker_provider='local'`, `reviewer_model='sonnet'`, `architect_model='opus'`,
  `max_attempts_per_task=<att>` (lines 110-122) and enables the mission in the
  missions table when `mid != "-"` (line 120). The first window (`mid="-"`,
  lines 123-131) additionally runs `sync_missions_db.py`, `enable_thinking.sh`,
  `ensure_prod_preset.sh` and recreates ahawr-runner; `n8n_up` at line 133.
- DRY mode: lines 137-150 — `check_env` (line 139), per-mission enabled/state
  report (lines 140-148), exit 0.
- Real start: wait for the bench marker in `model_bench.log` (line 152),
  `check_env` to `.real_env.txt` (line 154), first `db_window - 3` (line 155).
- Mission loop: `fails=0` line 157; `for m in $QUEUE` line 158:
  skip `completed` (line 160), skip `failed` unless in `RETRY_FAILED` (line
  161), skip if its `NEEDS_FILE` is absent (line 162), attempt count 3/5/10
  (line 163), `db_window "$m" "$att"` (line 164), optional publish export
  (line 165). Inner run loop (lines 168-187): up to 6 `launch_mission.sh`
  tries (lines 171-175), then `wait_mission_end.sh` (line 178); if the state
  is still `active` the mission is relaunched, with "no progress in 4 runs"
  (lines 181-183), "15 runs" (line 184) and 60 s delay (line 186) exits.
  Per mission end: `ended $m: $st` (line 188); on success `fails=0`, otherwise
  `fails++` and "two failures in a row" stops the queue (lines 189-192).
  Final log line 194.
- **Where a pause flag could be checked between missions** (no such check
  exists today — the loop only skips, it does not stop): between the start of
  iteration and `db_window` at line 164, i.e. after line 163 — e.g.
  `if [ "$PAUSED" = 1 ]; then sleep <interval>; continue; fi` inserted before
  line 164. An alternative location is at the top of the loop, after line
  158, before the status checks. Either spot is per-mission, so a pause stops
  the queue without disturbing an already running mission.

### `launch_mission.sh` (60 lines)

Pre-flight: no AHAWR execution running (line 14), no A/B/C test container on
8033 (line 15), prod llama healthy when the Worker is local (line 18). It
exports the workflow `7oMrsFqTiYMy0JJN`, re-points the `Get Mission` filter to
the mission id (lines 20-32), runs the idempotent patches (notice split,
telegram model/mission, retry, blind guard, `think_config_patch.py` lines
33-38), ensures the mission's Live State row exists (line 40), patches and
re-imports the Run Manager workflow (lines 42-52), validates the Telegram
expressions and imports the patched workflow (lines 53-56), then starts the
execution detached via `n8n-exec-dt.js` (lines 58-59).

### `sync_missions_db.py` (27 lines)

Updates or inserts mission rows in the missions table from
`data-tables/missions/mission_*.csv`: version, enabled, name, objective,
rules_json, acceptance_criteria_json, state_namespace, working_directory
(lines 20-26); asserts no `\n8n` in `working_directory`+`objective` (line 19).

### `pgdb.py` (61 lines)

Postgres helper (no deps): `T(name)` quotes a table name (line 15), `lit(v)`
escapes a value (lines 20-30), `_psql` runs psql inside `ahawr-postgres`
(lines 44-49), `q(sql, params)` returns a list of dicts via
`json_agg` (lines 52-54), `x(sql, params)` returns the number of rows changed
(lines 57-61).

### `queue_watch.py` (266 lines, notifications only)

Every 60 s: notices for new `real_queue.log` lines — mission ended/not
completed (with the last review via `last_review`, line 100), ALERT lines,
queue stopped/done (lines 203-217); `docker_watchdog.log` notices (lines
218-224); restarts the queue when its bash process is gone, at most 4 times
per hour and only when no AHAWR execution runs (`queue_alive` line 122,
`executions_running` line 129, `start_queue` line 182, restart block lines
230-241); one idle notice after 20 minutes (lines 243-251); notices capped
at 20/hour (lines 42-52, pending retries lines 55-66); every 6 h calls
`think_archive.py` (`archive_think_steps`, lines 161-167); keeps `tg_relay.py`
alive (`ensure_relay`, lines 170-179).

## 10. Thinking statistics formulas (for reimplementation in `board_think.py`
without importing ops)

Shared source — `think_data.load_attempts` (think_data.py lines 31-64),
`load_attempts(real_only=True, refresh=False)`:
- join the event table `data_table_user_ceJ7PFzVJvPN0LsV` rows with
  `event_type in ('worker_completed','review_parsed')`, keyed by
  (state_key, task_index, task_attempt); an attempt needs both events and the
  worker run to exist in the step archive.
- for the attempt's worker run, `mine` = all runs in the same session with
  `finished_at <= worker_completed time + 2 min`; if there was a previous
  attempt, additionally `started_at >= previous review time - 2 min`.
- `steps` = concatenation of the per-run step records; attempts with fewer
  than 3 steps are dropped.
- per attempt: `pass` = `review_status == 'pass'`; `score` =
  `review_score` (0 if none); `secs` = sum of (finished_at - started_at) over
  `mine`; `prev_score` = score of attempt-1's review (0 if none); `policy` =
  the last non-empty `think_policy` among `mine`; `variant` = the variant name
  for `task` (1-based) under that policy; `mode` = "think" if
  `think_share >= 0.3`, "nothink" if `<= 0.05`, else "mixed", where
  `think_share` = fraction of steps with `think` true. `task` is 1-based
  (`task_index + 1`).

Policy JSON format (think_policy.py, also the docstring of
`ahawr-runner/src/ahawr_runner/think_policy.py`):
- a policy is a JSON object: `{"variants": [...], "from_task": N}`.
- a variant: `{"name", "weight", "first", "retry", "repeat"}`;
  `first`/`retry` are timelines of segments `[mode, calls]`, mode in
  `{"think","off"}`, `calls` a whole number >= 1 or `null` (null = until the
  attempt ends; only the last segment may be null).
- `first` = the first attempt at a task; `retry` = an attempt after a review;
  one missing = a copy of the other; both missing = never thinks (`[["off",null]]`).
- `repeat: true` repeats the timeline from the start when it is over (then
  every segment needs a number of calls).
- `weight` 1..20 (default 1): the share of tasks; task n uses the variant at
  position `(n - 1) mod (sum of weights)` of the weights laid out in order
  (expand each variant `weight` times; the runner's `Policy.variant_for`,
  think_policy.py line 73).
- `from_task`: the policy applies from this task number on (default 0 = the
  workflow's setting).
- the text is lower-cased on its way from the workflow.
- legacy form: `pulse:O:T:P[:fN][:rN]` with `|`-separated variants; for a
  string policy, `variant_name` returns the part at
  `(task_number - 1) % count` (think_policy.py lines 169-177).

Mode bucket: `mode = "think" if share >= 0.3 else ("nothink" if share <= 0.05
else "mixed")` (think_data.py line 61, think_report.py line 67), where
`share = sum(1 for s in steps if s["think"]) / len(steps)`.

Uplift — `think_uplift.py` (lines 1-110):
- filter to attempts whose policy contains `|`, starts with `pulse`, or equals
  `off`; group by variant (lines 24-30).
- `tasks_of(items)` (lines 34-47): per (mission, task), attempts needed to
  finish = attempts up to the first passing one (or the last one if none);
  `mins` = their total seconds / 60; `first` = whether attempt 1 passed.
- bootstrap 90% intervals (lines 50-58): 2000 resamples with replacement (seed
  1), each sample = one draw per item; interval = the 5th and 95th percentiles
  of `mean(sample_x) - mean(sample_y)`.
- per variant vs the control variant (default `off`): pass-rate difference in
  percentage points with a bootstrap interval (line 79-80); time to finish a
  task (minutes) and attempts per task with bootstrap intervals when both arms
  have at least 5 tasks (lines 81-86).
- minimum-data threshold: `MIN_ARM = 100` (line 21); a T-learner runs only
  when both arms have at least `MIN_ARM` attempts (lines 87-90), otherwise it
  reports how many more attempts are missing.
- T-learner (lines 91-102): features known at call 10 of an attempt —
  `attempt_ge2 = 1 if attempt >= 2 else 0`, `prev_score`, `task` — standardized
  (`StandardScaler`) over both arms; one `LogisticRegression(C=0.5)` per arm
  on `pass`; uplift = `P_arm1(pass) - P_arm0(pass)` on all attempts; reported
  mean uplift and share of attempts with uplift > 0.
- retries only (attempt >= 2) per variant (lines 104-110).

Bandit — `think_bandit.py` (lines 1-64):
- reward of a variant = passes per hour of Worker time. Per variant:
  `passes` = number of passing attempts; pass probability ~
  `Beta(1 + passes, 1 + fails)` (line 37); time per attempt resampled
  (bootstrap) from its attempts, at least 5 draws, mean in hours (line 38);
  `rate = p / hours` (line 39).
- 10 000 Monte-Carlo draws (line 32, seed 7, line 30): per draw, sample one
  Beta draw per variant, take the best rate, count wins; `P(best) = wins / N`
  (line 45).
- proposed policy: each variant gets `max(1, round(8 * wins/N))` slots (line
  46), trimmed to at most 8 total (lines 47-48). If the current policy is JSON
  (starts with `{`), set each variant's `weight` to its slot count and keep the
  JSON (lines 51-58); otherwise build a string policy `variant|variant|...` in
  descending slot order (line 60). `--apply` writes it to
  `hermes_config.worker_think_policy` (row id 5, line 63).

Features — `think_features.features(steps, k, attempt=1, task=1, prev_score=0.0)`
(think_features.py lines 11-44), pure Python, over the first `k` steps:
- from the tools of those steps (each tool: `name`, `key`, `err`, step index i):
  `tools_per_step`, `bash_share`/`read_share`/`grep_share` (Grep+Glob)/
  `edit_share` (Edit/Write/NotebookEdit/MultiEdit), `err_count`,
  `err_rate`, `err_last10` (errors in the last 10 tool calls), `edits`,
  `files_edited` (distinct tool keys), `stall` = steps since the last edit
  (or all steps if none), `max_repeat` = most frequent (name,key) pair,
  `repeat_ratio` = 1 - distinct_pairs/tools, `bash_repeat` = most frequent Bash
  command key.
- tests (TEST_WORDS list, line 8): `tests`, `tests_err`, `tests_err_rate`,
  `tests_passed_last`/`tests_failed_last` (from the last tool call with
  `tests`), `test_runs_with_result`, `tests_best_passed`.
- timing: `elapsed_min`, `sec_per_step`, `tok_s` (out tokens per second of
  generation), `out_mean`.
- context: `ctx_last`, `ctx_growth`.
- thinking: `think_share`.
- identity: `k`, `attempt_ge2`, `attempt`, `task`, `prev_score`.
- `denied` = Bash/Read tools with an error (line 43).

Report — `think_report.py` (lines 1-231), sections: era (before policy /
`off_first` / `pulse`) x mode x first-attempt vs retry (lines 101-108); mode x
attempt number (lines 110-117); mode x duration buckets and x steps (lines
119-131); retry after a failed attempt, with vs without thinking, and score
change (lines 133-157); finishing a task: time/attempts by the mode of the
first attempt and era (lines 159-193); per mission (lines 195-204); time lost
in long failed attempts (lines 206-216); variants of the pulse policy (lines
219-231). `era` = the run's `think_policy` (`off_first` if that exact text,
`pulse` if any other non-empty policy, else "before"); `variant` only in the
pulse era (lines 63-65).

## 11. Mission export: the lineage the export joins on, the document, the redaction, the paging

Part 3 of the export work: the board routes (`board_api.py:2277-2282`), the run-keyed runner
routes the code names T040 (`api.py:697-700`), the dashboard button the code names T041
(`dashboard.html:1152`). Two modules hold the logic: `mission_lineage.py` (the pure graph resolver)
and `mission_export.py` (the builder, the redaction, the paging). Every export route reads
only: no run, no plan, no queue position and no changelog row is touched (`board_api.py:2277-2282`).

### 11.1 The lineage model

- The join keys are the refs the dispatcher stores with the run: `mission_id`, `task_id`,
  `attempt`, `parent_run`, `architect_run` (`StartRequest` fields `runs.py:227,230,232`, passed
  through at `runs.py:540-544`; the `runs` columns `store.py:69,72,73` and the `ALTER` list
  `store.py:106,109,110`). A session id, a provider, a cwd, a run time or a similar title
  never joins two runs — the rule is quoted in the docstring (`mission_lineage.py:3-8`).
- `resolve_mission_lineage(runs, plan, *, entry_run_id=None, max_graph_depth=MAX_GRAPH_DEPTH)`
  (`mission_lineage.py:260-266`) groups the rows the caller already read into a `LineageGraph`
  (`:63-67`): `missions` of `MissionGraph` (`:48-53`) holding `architect_run_ids` and `tasks`
  of `TaskGraph` (`:40-45`), each task holding `attempts` of `AttemptGraph` (`:31-37`), plus
  `unresolved_runs` (`:56-61`) for every row the refs cannot place.
- Roles as the dispatcher writes them: `architect`, `worker`, `reviewer` (`:21-23`). One
  attempt's reviewer re-ask chain walks `parent_run` (`_reviewer_chain`, `:98-132`): first the
  Worker of the attempt, then each re-ask under the reviewer that asked it.
- Both walks are bounded: `MAX_GRAPH_DEPTH = 64`, `MAX_REVIEWER_CHAIN_DEPTH = 64` (`:27-28`);
  a cycle is cut because a reached row is never added again (`_lineage_walk`, `:158-194`,
  `_reviewer_chain`, `:110-124`).
- Rows written before the lineage columns exist land in `unresolved_runs` with the reason they
  cannot be attributed, never a guessed task (`_attribute_run`, `:206-250`).
- `entry_run_id` anchors the graph on any Architect, Worker or Reviewer run of its mission: the
  walk keeps only the missions it reaches and the runs of the unreached missions go to
  `unresolved_runs` with why (`:300-327`).
- shortcut: the resolver is consumed by the tests only (`tests/test_mission_lineage.py:15`,
  `tests/test_mission_export.py:38`); the export routes build the graph without it, from the run
  ids the board names (`board_stats._mission_run_ids`, `board_stats.py:42-53`); upgrade when a
  route needs the task/attempt grouping itself.

### 11.2 The routes and the `mission_export` flag

| Method | Path | Handler | Line |
| --- | --- | --- | --- |
| GET | `/api/export/mission/{run_id}` | `mission_export_json` — the document plus `continuation` | `api.py:701` |
| GET | `/api/export/mission/{run_id}/markdown` | `mission_export_markdown` — the same page as Markdown | `api.py:726` |
| GET | `/api/board/missions/{mission_id}/export` | `mission_export_get` | `board_api.py:2283` |
| POST | `/api/board/missions/{mission_id}/export` | `mission_export_post` — limits from the body | `board_api.py:2305` |

- All four are mounted always and gated per mission: `_feature_enabled(store, mission_id,
  MISSION_EXPORT_FLAG)` (`board_api.py:195-213`, the flag name `board_api.py:125`; invalid
  stored JSON leaves every flag off, `board_api.py:207-213`) answers `_flag_off_answer()`
  (`board_api.py:460-464`), the 404 of "a path nothing mounted" (`api.py:717,739`). With the
  flag off the behaviour is byte-for-byte the pre-route behaviour.
- The run-keyed routes resolve the mission from the run row before the bearer check: no run
  row, no mission lineage or no board row is a 404 (`_mission_of_run`, `api.py:321-339`). The
  graph is refused with a 403 when the board row is disabled or when its runs name a mission
  besides the requested one, listing up to `EXPORT_FOREIGN_MISSIONS_LISTED = 5` ids
  (`api.py:90`, `_readable_mission_graph`, `api.py:363-386`). Stored data decides this, never a
  reason text.
- Limits: `EXPORT_RUNS_DEFAULT = 200`, `EXPORT_RUNS_MAX = 1000`, `EXPORT_EVENT_PAGES_DEFAULT = 20`,
  `EXPORT_EVENT_PAGE_SIZE = 100` (`board_api.py:126-129`); `max_event_pages = 0` leaves the
  streams unread (no fetcher, `board_api.py:557`). Every route requires `X-AHAWR-Dashboard: 1`.
- `exportMission` in the dashboard sends exactly one GET, "one direct request, no polling"
  (`dashboard.html:1152-1157`), reached from the `#head` listener for
  `[data-export-mission]` (`dashboard.html:1112-1113`).

### 11.3 The document: `schema_version` 1 keys

`build_mission_export(mission, plan, runs, generated_at=…, fetch_page=…, max_event_pages=…,
event_delay_seconds=…, sleep=…)` (`mission_export.py:430-439`) returns, in this order:

- `schema_version` — the constant `SCHEMA_VERSION = 1` (`mission_export.py:36`, key at `:470`).
- `mission_root` — the board row, `mission.model_dump()` (`:471`).
- `plan` — `{"summary": ..., "task_graph": [...]}` (`:472`); the task graph carries each task's
  `run_ids`, `task_index`, `task_id` and `depends_on` (`_task_graph`, `:255-276`), and a plan
  task the runs
  never executed still appears, with no attempts.
- `runs` — the runs whose `task_id` names a task of the plan (`:473`, split by
  `links["task_known"]`, `:452-453`). Each entry keeps every record field as it is and adds the
  normalized views `engine`, `model`, `refs`, `session_ids`, `timestamps`, `durations`,
  `tokens`, `errors`, `edits`, `links` (`_run_entry`, `:184-252`); `links` reports
  `task_known` (`:246`), `attempt`, `parent_run_id` and `parent_known` (`:249`), `mission_id`.
- `unresolved_runs` — the same entry shape for the runs no plan link places (`:474`).
- `events_manifest` — present only when a fetcher read the streams (`:476-477`):
  `complete`, `run_count`, `total_event_count`, `total_redacted_occurrences`,
  `complete_run_count`, `partial_run_count`, `runs` (`build_events_manifest`, `:355-386`).
- `completeness` — always (`:478-480`): `generated_at`, `mission_id`, `run_count`,
  `resolved_run_count`, `unresolved_run_count`, `task_count`, `tasks_without_runs`,
  `runs_without_engine`, `orphan_parent_refs`, `events_complete`, `partial_event_runs`
  (`_completeness`, `:389-427`).

The run-keyed routes add `continuation` on top of the document: `cursor`, `next_cursor`,
`runs_in_page`, `runs_total`, `runs_omitted`, `max_runs`, `max_event_pages` (`api.py:414-422`).

### 11.4 The redaction rules

`SECRET_REDACTIONS` (`mission_export.py:58-66`) applies seven named patterns in a fixed order,
each replacing the secret part with `REDACTED_TEXT = "[REDACTED]"` (`provider_secrets.py:23`):
an env assignment (`_ENV_ASSIGNMENT`, `:45`), a DSN password (`_DSN`, `:53`), an `authorization`
header (`_AUTH_HEADER`, `:50`), a bare bearer value (`_BEARER_VALUE`, `:51`), a cookie value
(`_COOKIE_VALUE`, `:52`), a loose provider/Slack token (`_SECRET_TOKEN`, `:46-49`) and a
`password`/`secret`/`api_key`/`token` assignment (`_SECRET_ASSIGNMENT`, `:54-56`).

- Text with no secret shape comes back unchanged, so the export keeps the plain record text.
- The scrub runs before the builder reads a payload: each event page body is scrubbed once in
  `read_event_pages` (`:322`) and the run record's `error_message` in `_run_entry`
  (`:204-208`); the replaced matches are counted per run (`redacted_occurrences`) and in total
  (`total_redacted_occurrences`). A fetch failure or a bad page body is recorded with a reason
  that is itself scrubbed (`:308-317`).

### 11.5 Paging and completeness

- Runs: `run_page(runs, limit, cursor)` (`mission_export.py:139-168`) orders newest first by
  `_sort_key` = `created_at`, `run_id` breaking ties (`:120-124`); `cursor` is the
  `created_at|run_id` of the last run of the page before it (`api.py:91`, `_cursor_key`, `:131`),
  and only rows strictly older than that key remain. The answer carries `runs`, `next_cursor`,
  `total_runs`, `page_runs`, `omitted_runs`: a history longer than `limit` is continued, not cut
  (`:162-167`). A malformed cursor raises `ValueError` naming the bad value (`_cursor_key`,
  `:131-136`); the docstring of `_mission_export_page` states the app answers it as 400
  (`api.py:399-400`) and the route itself catches nothing (`api.py:716-724`), so a page is never
  replaced by the first page in silence.
- Event streams: `read_event_pages` walks the cursor pages of `GET /runs/{run_id}/events` up to
  `MAX_EVENT_PAGES = 200` with `EVENT_PAGE_DELAY_SECONDS = 0.5` between pages
  (`mission_export.py:38-39,279-286`). It stops at the end of the stream (`complete`), at the
  page bound (`truncated`, with the unread cursor named in the reason, `:340-342`) or at a failed
  page (`failed`), and each entry flags `partial` as the inverse of `complete` (`:344-351`). The
  manifest is complete only when every stream read to the end (`:377-379`). The runner routes
  pass `EXPORT_EVENT_PAGE_DELAY_SECONDS = 0.0` because the pages come from the runner's own
  process (`api.py:85-87`), and `_mission_export_document` passes the same 0.0
  (`board_api.py:535-557`); `board_api._export_event_fetcher` slices one page of
  `EXPORT_EVENT_PAGE_SIZE = 100` events (`board_api.py:520-532`).
- Markdown: `render_mission_markdown(document)` (`mission_export.py:665`) plus
  `_continuation_note(continuation)` names the runs the page left out and the cursor that reads
  them (`api.py:426-434`); one run's output bullet is cut at `RESULT_SNIPPET_CHARS = 200`
  (`mission_export.py:484`).

### 11.6 Backward compatibility of the single-run export

- `GET /api/runs/{run_id}/export` and `GET /api/sessions/{session_id}/export` keep their URLs and
  their response shape (`dashboard.py:659-664`, `dashboard.py:666-671`); the mission routes sit
  beside them and never replace them (`api.py:697-700`, `board_api.py:2279-2282`).
- The run head keeps the single-run label and its two download links (`dashboard.html:1319`,
  key `run_export_run_label` "Export this run") and adds the button
  `id="run-export-mission"`, `data-export-mission="${esc(r.run_id)}"`, label key
  `run_export_mission_label` "Export full mission" (`dashboard.html:1321`), the two keys present
  in `board_i18n_en.json:175-176`, `board_i18n_ru.json:175-176` and `BUNDLED_EN` of
  `board_i18n.js:834-835`. The server does not strip the button markup: with the flag off the
  click reports the status, and "hide the button once the dashboard learns the feature flags" is
  the upgrade comment at `dashboard.html:1154`.
- Shipped default of the flag: `features_defaults.json:53-55` of the working copy carries
  `"mission_export": {"enabled": true}` (the enablement is an uncommitted diff; git HEAD has no
  `mission_export` key at all), while `docs/dashboard-tab-registry.md:175` and
  `tests/test_board_api.py:3567,3691-3699` still record it as off, so
  `pytest tests/test_board_api.py -k test_shipped_default_is_off -q --no-cov` fails with
  `assert 200 == 404` at `tests/test_board_api.py:3699`. Which state a given board answers is
  the stored `features_json` of that mission (`_feature_enabled`, `board_api.py:195-213`), not
  the file; do not read the flag from this document.

## 12. Glass Modern layer: the token file, the external asset wiring, the hash canonicalization

The layer ships in pieces: the token file is T015, the filter panel and its hash are T019-T021,
the mission groups T027, the task list overlay T033/T036, the run, Providers/Control and Guards
view states T040, T042 and T043.

### 12.1 The token file `ahawr-runner/src/ahawr_runner/glass.css`

- `glass.css` (988 lines) is the one `--glass-*` token layer: section 1 theme-independent scale
  steps (`:65`, only the steps `board.css` does not already fix, per the header note `:66-69`),
  themes in sections 2-5 (light/auto base `:105`, auto dark `:169`, explicit dark `:231`, explicit
  light `:292`), accessibility scopes (`:297`), forced colors (`:344`), then the component sections:
  filter panel (`:370`), mission groups (`:594`), task list overlay (`:676`), run page region
  (`:744`), Providers and Control states (`:855`), Guards containers (`:963`).
- The surface-to-ink contract (page, card/pane, overlay, modal, chips, states) is a comment only
  (`:44-63`): no rule enforces it, and every `--*-text` value was checked against its tinted
  surface to stay at 4.5:1 or better in each theme; the Auto theme inherits whichever block its
  scope resolves to.
- Explicit dark must win over any system setting, so the dark scope repeats the values of the
  auto-dark block (`:231-234`).

### 12.2 External asset wiring

- The dashboard head links the layer after `board.css`:
  `<link rel="stylesheet" href="/static/glass.css?v=1.5.000">` (`dashboard.html:440-441`) — the
  base tokens stay, the new steps are added.
- Every board asset comes from the whitelist route `GET /static/{name}` (`dashboard.py:344-356`):
  the pattern `^(?:board[a-z0-9_]*|glass[a-z0-9_]*)[.](js|css|html)$` (`dashboard.py:337`) answers
  js/css/html with the media types of `_board_media` (`:338-342`) and `Cache-Control: no-store`;
  anything else is 404 "unknown static file" (`:347-348`), and a file that does not exist yet is
  404 "board static file not found" (`:352-353`) so the app still starts.
- The mirrored panel blocks in `dashboard.html` (for example `.run-task-list-panel ...` at
  `:397-431`) carry the same rules with the old values as fallbacks, so the page renders correctly
  without `glass.css`.

### 12.2a The Glass Modern look and its flag

- `glass_modern.css` carries the look of the approved prototype
  (`qa/references/ahawr-glass-modern-filters-missions.html`): the page gradient, blurred translucent
  plates, rounded frame and cards, the violet accent, pill tabs. Every rule sits under
  `:root[data-glass="modern"]`; the file re-points the palette, radius and blur tokens of `board.css`
  and `glass.css`, so the shell, the Runs page and the board views follow without their own rules.
- `glass_flag.js` (loaded by `dashboard.html` and `board.html`) sets `data-glass="modern"` on `<html>`
  when the flag `glass_modern` is on (the live `features_json` override, else the default, which is
  off). The last answer is kept in `localStorage` (`ahawr-glass-modern`) so the first paint is right.
  With the flag off nothing in `glass_modern.css` matches.
- Blur is switched off for `prefers-reduced-transparency` and forced colors; transitions for
  `prefers-reduced-motion`.
- The filter panel (`board_filters.js`) is mounted from the sidebar button "Filters" on its first
  opening; it reads `GET /api/board/filter-options` and shares `S.filter` with the tag chips.
- The board remembers the last chosen view and project in `localStorage` (`ahawr-board-view`): a bare
  `#board` (reload, tab switch) opens on them instead of on the Projects view.

### 12.3 Hash canonicalization rules — `ahawr-runner/src/ahawr_runner/board_filters.js`

- The hash shape is `#field=value&field=value...` — one repeated field per value, both halves
  percent-encoded (`filterToHash:136-146`); a deep-linked run appends `#run=<id>` at the end, an
  empty filter produces an empty hash (shortcut comment at `:133-135`: the panel owns filter+run
  only, no `from`/`group` part; upgrade when a shared `board_logic.js` parser exists).
- Canonical field names are the ones the server accepts on `/api/runs` and `/api/search`; there is
  exactly one documented legacy alias, `session` for `session_id` (`FILTER_FIELD_ALIASES:126`,
  `canonicalField:128`): decode folds the alias into the canonical field even when both spellings
  appear in one hash, encode writes only the canonical name, so the filter never carries two
  parallel session params.
- Decode (`parseFilterHash:151-177`): a `#board...` hash belongs to the board tab and carries no
  filter; a malformed percent escape contributes no param and no run; values are trimmed and
  deduplicated in order (`normalizeFilterValue:42`).
- Matching semantics match the Runs filter of the dashboard: OR inside one field, AND across
  fields, an absent field matches everything (`runMatches:95-102`).
- Write-loop guard: `writeFilterHash:182-193` re-serializes only when the hash differs from the
  last one written, so `replaceState` fires no `hashchange` for an unchanged filter; loops of one
  identical hash are bounded twice more, by `QUEUE_REDRAW_GUARD_LIMIT = 3` (`board_queue.js:154`)
  and `HASH_FORWARD_GUARD_LIMIT = 3` (`dashboard.html:1944`).
