# Code review before 2.0 (2026-12-07, version 1.5.010)

Status: findings and plan. Nothing in this file is changed in code yet. Every number comes from a script run on the
tracked tree on 2026-12-07 (scripts: `rev_scan.py` style AST/hash scan, `git grep` per variable); candidates are
candidates, verify each with grep before deleting (dynamic use, routes, i18n keys, workflow patches).

Not checked: the live `.env` (repository rule: never read it). The list below is built from `.env.example`
(107 names). The live file may hold more or fewer names; compare by names only with
`python -c` over `KEY=` prefixes, never by values.

## 1. Size

| Part | Lines |
|---|---|
| runner `src/*.py` (152 files) | 52 268 |
| runner `src/*.js` (49 files) | 17 366 |
| runner `tests/` | 123 492 |
| live workflow (main) | 121 nodes, 44 Code nodes, 5 851 JS lines, 49 patch files in `data-tables/ops` |
| Run Manager | 34 nodes, 13 Code nodes, 415 JS lines |

Tests are 1.7 times the source. That is healthy; it also means a refactor is protected.

## 2. `.env`: 107 names, target about 15

### 2.1 What the scan found

- **Dead, no reader anywhere:** `TELEGRAM_STATUS_BOT_POLL_SECONDS`, `_TIMEOUT_SECONDS`, `_CONFIRM_TTL_SECONDS`,
  `_AUDIT_TABLE` (4). Delete.
- **Three names for one Hermes key:** `HERMES_API_KEY`, `AHAWR_HERMES_GATEWAY_KEY`, `CLAUDE_RUNNER_HERMES_GATEWAY_KEY`
  (the last one is read by code and missing from `.env.example`). Two Telegram tokens: `TELEGRAM_BOT_TOKEN` and
  `DASHBOARD_TELEGRAM_BOT_TOKEN`. Two LAN ports: `DASHBOARD_LAN_PORT` and `AHAWR_DASHBOARD_LAN_PORT`. Keep one each.
- **Read by code, not documented:** `AHAWR_RETRIEVAL_URL`, `AHAWR_SEARCH_FIRST_EVERY`, `AHAWR_SEARCH_SKIP_PATH`,
  `CLAUDE_RUNNER_BOARD_DSN`, `CLAUDE_RUNNER_URL`, `LITELLM_URL`, `LLAMACPP_API_KEY`, `LLAMACPP_CONTEXT_PROBE_URL`.
- **Environment is read in 40 files** (123 places), not through one settings module. `config.py` holds only part.
- **Feature switches that duplicate flags:** `CLAUDE_RUNNER_HERMES_ENGINE_ENABLED`, `CLAUDE_RUNNER_CLAUDE_ENGINE_ENABLED`,
  `CLAUDE_RUNNER_RUN_TASK_LIST_PANEL`, `DASHBOARD_GUARDS*_ENABLED` (5), `DASHBOARD_OPS_TAB`, `HOST_ACTIONS`. Flags already live
  in `features_defaults.json` and the Features screen; these belong there.

### 2.2 Proposed split

| Where | Names | Count |
|---|---|---|
| **stays in `.env`** (bootstrap and master secrets) | database DSNs (board, reports, QA), `CLAUDE_RUNNER_SECRETS_KEY` (master key of the encrypted store), `CLAUDE_RUNNER_API_KEY`, `DASHBOARD_PASSWORD_HASH`, `DASHBOARD_SESSION_SECRET`, ports and bind (`AHAWR_DASHBOARD_PORT`, LAN port and bind), `AHAWR_WORKSPACE_DIR`, `AHAWR_HOST_DRIVE`, `CLAUDE_CODE_VERSION` (build arg) | about 15 |
| **encrypted secret store in the DB** (the providers store `provider_secrets.py` already exists), entered in the dashboard | `ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`, Telegram token and chat id, Hermes/Strata/LiteLLM/llama keys, retrieval keys (`RETRIEVAL_*_API_KEY`), `QUEUE_N8N_WEBHOOK_TOKEN`, `DASHBOARD_TOKEN`, TLS paths | about 15 |
| **settings table in the DB** (tunables, Settings screen with the existing version check and diff-and-confirm) | `CLAUDE_RUNNER_MAX_*`, `COMPACT_*`, `EXTRA_ARGS`, `TOOLS`, `LITELLM_SYNC`, `LIVE_TOKENS`, `EVENT_RETENTION_DAYS`; all `DASHBOARD_GUARDS_*` (about 22: windows, thresholds, paths); `RETRIEVAL_*` tunables (about 25: timeouts, cache, reranker, prefixes); `DASHBOARD_READONLY`, `HOSTS_EXTRA`; Telegram poll values | about 55 |
| **flags** (`features_defaults.json`) | the engine and panel switches in 2.1 | 9 |
| **delete** | the 4 dead names and the 3 duplicates | 7 |

Result: `.env` about 15 names. Order of work: (1) one `settings.py` that every module reads, with the precedence
DB value, then env value, then default; (2) the Settings screen and the secret entry form; (3) migrate group by group,
guards first (22 names, one consumer file); (4) delete the env name when its value is in the DB and one release passed.
Boundary rule from `CLAUDE.md` holds: DB schema change and authentication need your approval before the work starts.
The retrieval service reads its own env in `retrieval-service/`; it needs its own settings read over the runner API or a
shared table, decide before step 3.

## 3. Code findings

### 3.1 Monster functions (80+ lines: 28; the worst)

| Lines | Function |
|---|---|
| 1 432 | `board_api._build_router` (one function holds every board route) |
| 556 | `api.create_app` |
| 511 | `dashboard.create_dashboard_app` |
| 406 | `board_ops_api._build_router` |
| 270 | `runs._execute` (also `_execute_hermes` 143, `compact` 115) |
| 181 | `board_providers_api._build_router` |
| 168 | `config.Settings.from_env` |
| 145, 140, 135 | `export.run_markdown`, `codex_run.execute`, `cli_engine.execute` |

The repository rule is about 40 lines and nesting 3. Plan: split the router builders into one module per route group
(the routes already have natural groups), keep URLs and tests unchanged; pin behaviour first (route table snapshot test).

### 3.2 Big files

`board_api.py` 3 389, `board_pg.py` 1 931, `board.py` 1 534, `runs.py` 1 472, `board_edit_win.js` 1 327,
`dashboard.py` 1 253, `config.py` 1 168, `api.py` 1 018. Same cure: split by concern.

### 3.3 Duplication

Exact 8-line windows are few (about 100 across 200 files), so there is no mass copy-paste. The repeats are in helpers
with the same name written again:

- Python: `_iso` (3 files), `_read_json` (3), `_bool` (3), `_is_set` (3), `flatten` (6), `_text` (5), `redact` (4),
  `_require` (3), `classify_failure` (3), `_outcome` (4), `_spawn` (3). `CLAUDE.md` forbids a second `_iso` and `_read_json`.
- JS: `flatten` (6 files), `isPlainObject` (3), `isSet` (3), `postJson` (3), `diffHtml` (3), `el` (5), `tr` (4), `L` (11, the
  i18n call, expected).
- Same file repeats: `board_pg.py` 9 windows, `board_plan.py` 8, `board_stats.py` 8; `board_engine.py` and `board_engine.js`
  mirror each other (8 windows), so a rule lives in two languages; `board_actions.js` and `board_mission_save.js` share 7.

Plan: one `util` module per language for the shared helpers; the two engine files get a shared JSON table read by both.

### 3.4 Dead-code candidates (name occurs once outside tests)

`LitellmClient` (`provider_litellm.py`), `OrphanProcessGuard` and `InterruptLoopGuard` (`guards.py`, 0 test hits),
`N8nClient` (`n8n_client.py`, 0 test hits), `try_move` (`board_order.py`), `build_lineage_mission_markdown` (`export.py`),
`neutral_profile` (`config.py`), `build_mission_markdown`, `resolve_qa_agent_config`, `promoted_scope`,
`other_missions_matched`, `detect_hidden_messages`, `detect_overflow`, `detect_untranslated_keys`, `load_whitelist`,
`effective_capabilities`, `effective_api_type`, `settings_flag`, `request_layers`, `parse_task_id`, `stats_diagnostics`,
`qa_layers`. Several are used by tests only (kept alive by tests, not by the product): remove the code with its test,
after a grep of routes and `getattr` use. `N8nClient` and the two guards may be live through a name built at run time: check first.

### 3.5 Error handling

54 `except Exception` places. Rule: no swallow without log or re-raise. Each one needs a look; a script can list the ones
whose body is `pass`.

### 3.6 Process

- 49 workflow patch files, applied in order at every launch (`launch_mission.sh`). The live workflow is a stack of patches,
  not a file in Git. This is the strongest argument for section 4: the patches are the thing a workflow engine of our own
  removes (the workflow becomes code and a table in the DB, versioned).
- Many missions repeat the same job (`-again`, `-repeat`, `-p2-p2`): blue icon x3, runner stats optimisation x4,
  tasklist export x8, engine opencode x6. The first versions were accepted and did not deliver; review score alone does not prove it.
  Glass Modern passed review and looked old. From 2.0: a mission closes only with a passed QA contract of its own.

## 4. Replacing n8n with an own workflow engine: estimate

### 4.1 What we use (from the live export)

Ten node types only: Code 57 (44 + 13), IF 36, Data Table 23, HTTP Request 13, Telegram 6, Execute Workflow 5, Set 2,
Wait 3, NoOp 1, triggers 2. About 155 nodes, 6 300 lines of JavaScript in Code nodes, about 275 `={{ }}` expressions that
use `$('Node').first().json`, `$json`, `$input`. Features we rely on: sub-workflows, Wait with resume, Data Tables as state,
execution history (the queue watcher and my own debugging read `execution_entity`), retry on failure, error output,
Telegram, HTTP.

### 4.2 What an engine of ours needs

1. Graph executor: items, branches (IF), merge of inputs, sub-workflow call, Wait with persisted resume after a restart,
   per-node retry and error path, parallel executions with a limit.
2. Expression engine compatible with the `={{ }}` forms in use, and a JS sandbox for Code nodes (a Node subprocess pool;
   Python cannot run the existing 6 300 lines as they are).
3. The 10 node types, the Data Table store on our Postgres, credentials, constants and variables.
4. Execution history with per-node input and output (needed for debugging as today).
5. Editor in AHAWR style: canvas, drag and drop of blocks, parameter forms, expression editor with autocomplete,
   execution viewer, step test with pinned data, workflow versions and diff.
6. Import of n8n JSON, and a replay of recorded executions from `execution_data` to prove the same results.

### 4.3 Estimate (one senior developer; agent missions speed up code, not review and acceptance)

| Part | Weeks |
|---|---|
| Executor core, resume, retry, concurrency | 3 to 4 |
| Expressions and JS sandbox with n8n-compatible helpers | 2 to 3 |
| The 10 node types, data tables, credentials, variables | 2 |
| History, storage, API | 2 |
| Editor UI (canvas, forms, expression editor, executions viewer) | 6 to 8 |
| Import, replay-based parity tests, dual run, cutover | 4 to 5 |
| **Total** | **19 to 24 weeks**, about 5 months; with our mission pipeline about 3 months of calendar time if the acceptance work is not skipped |

Complexity: the executor is medium; the editor is the largest and the least valuable part per week; JS compatibility is the
main risk. Risks: losing the free execution viewer and the n8n ecosystem, a long dual run, and 49 patches to fold into one
source of truth.

### 4.4 Recommendation

Do it in two stages, so that the decision to build the editor is made late and with data:

1. **2.0 (about 6 to 8 weeks):** move the logic of the 57 Code nodes into Python modules of the runner (they are already close
   to it: the runner owns runs, queue and board). The workflow shrinks to a thin graph of HTTP calls and IF. The patches
   disappear because the logic is in Git. n8n stays, but is replaceable. This stage pays off even if the engine is never built.
2. **2.x:** a small engine for the thin graph (executor, 10 node types, history) and the editor. By then the graph is a few
   dozen nodes of known types and the replay test uses the real history.

Building the engine and the editor before stage 1 would port 6 300 lines of JavaScript twice.

## 5. Next steps

1. You decide: the `.env` split in 2.2 (and the DB and authentication approvals the repository rules require).
2. First mission: one `settings.py` plus the Settings and secrets screens, guards group migrated first.
3. Second: split `board_api._build_router`, `api.create_app`, `dashboard.create_dashboard_app` with a route-table snapshot test.
4. Third: shared helpers and removal of the dead candidates (section 3.3 and 3.4).
5. Fourth: port the Code nodes to Python (section 4.4, stage 1), then decide on the engine.
