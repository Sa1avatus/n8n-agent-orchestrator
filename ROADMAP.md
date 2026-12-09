# AHAWR Development Roadmap

_Agentic Hub for Automation Workflow Routing · 2026 – 2027_

**Page version:** https://sa1avatus.github.io/n8n-agent-orchestrator/roadmap.html

AHAWR runs long coding missions on local and cloud models: an Architect plans, a Worker implements, a Reviewer scores, and n8n drives the loop. This roadmap lists the milestones from the first workflows to version 1.0.

> **Note:** The plan follows the mission queue (data-tables/ops/real_queue.sh) and the changelog. Dates are start dates of the work; the order of the next missions can change when a mission fails or a decision is made. Hardware tuning of the llama.cpp fork is tracked in its own repository.

## Version 1.0.0

**1.0.0 · November 5, 2026** — Three executors behind one runner API: Claude Code, Codex and Hermes; the runner is ahawr-runner

Current version: **1.16.000** · Missions completed: **31** · Missions in the queue: **3** · Next milestone: **2.0.0: settings in the database, logic in Python, own workflow engine**

The board shows every mission with its tasks, attempts, time, tokens and cost in five views (Projects, Kanban, Lanes, Sprint, Grid), a Guards tab with the guards of the dashboard, orders tasks by their dependencies, edits the plan and the project rules, and speaks English and Russian. QA runs on the host through a request queue; the mission queue can run in its own container.

## Timeline

### before 0.1.0: Foundations — Done (September 2026)

before 0.1.0 · n8n + Hermes, Data Tables, prompts and missions · 4/4 milestones, 100%

- [x] First n8n and Hermes workflows (AHAWR, Run Manager)
- [x] Data Tables for config, prompts and missions
- [x] Dockerfile and scripts
- [x] Bug fixes

### 0.1.0 – 0.2.0: AHAWR on Claude Code — Done (September 27 – October 11)

0.1.0 – 0.2.0 · ahawr-runner + LiteLLM + local llama: one runner API for Claude Code and the local model · 8/8 milestones, 100%

- [x] ahawr-runner runs the Claude Code CLI headless behind /v1/runs
- [x] LiteLLM between Claude Code and the local llama.cpp
- [x] Retrieval service for the Worker and the Reviewer
- [x] Thinking policy, compaction and retry tuning
- [x] Telegram notices and a control bot
- [x] Dashboard with live runs, cost and cache
- [x] Prefill and speed missions on llama.cpp
- [x] Model benchmark: cloud and local Workers

### 0.3.0: Postgres and thinking switch — Done (October 12)

0.3.0 · A stable store and per-request thinking control · 5/5 milestones, 100%

- [x] n8n database moved from SQLite to Postgres 16
- [x] Thinking switched without a llama restart
- [x] Telegram task notice split into several messages
- [x] Worker scratch folder survives container recreation
- [x] Reviewer can search any folder

### 0.4.0 – 0.4.200: Dashboard filters and search — Done (October 14 – 15)

0.4.0 – 0.4.200 · Clickable filter values and full-text search over runs · 4/4 milestones, 100%

- [x] Every value of a run is a click-filter, combined with AND/OR
- [x] Filter persisted in the URL hash
- [x] Full-text search over event logs
- [x] Run-list fixes and the version rule

### 0.5.0 – 0.5.510: Mission board — Done (October 17 – 18)

0.5.0 – 0.5.510 · The queue and the missions as cards · 6/6 milestones, 100%

- [x] Five groups of cards with statistics
- [x] Queue drag-and-drop with version checks
- [x] Mission form with guarded saves
- [x] Board statistics over HTTP, no wait for the retrieval sync
- [x] Run page scroll and polling fixes
- [x] Roadmap page (GitHub Pages), ROADMAP.md and the new README (0.5.200 – 0.5.300)

### 0.6.0 – 0.6.100: Board views, task cards, operations control — Done (October 18 – 19)

0.6.0 – 0.6.100 · Four board missions in one release: operations control, task cards, views and translations · 5/5 milestones, 100%

- [x] Operations control: process control, loop protection (ops-control)
- [x] Task cards, plan editing, thinking panel, readiness and history (board-ui2)
- [x] Board views part 1: summary route, project rules, i18n tables (Haiku 5.5)
- [x] Board views part 2: smart task ordering, Lanes and Sprint views (Haiku 5.5, report of the last task written by hand)
- [x] Releases 0.6.0 and 0.6.100: tests and browser checks

### 0.7.0 – 0.7.400: Settings window and board fixes — Done (October 19)

0.7.0 – 0.7.400 · Mission settings in a step-by-step window; fixes of statuses, languages and Kanban drag-and-drop · 4/4 milestones, 100%

- [x] Launch settings window with steps, Review table and expand (0.7.0); data tables no longer bloat
- [x] Fixes 0.7.100 – 0.7.400: launch settings fields, task statuses, board languages, Kanban drag-and-drop and the queue
- [x] Documentation cleaned: mission run notes and reports removed from docs/
- [x] Releases 0.7.0 – 0.7.400: tests and browser checks

### 0.8.0: Guards in the dashboard, cloud thinking, adaptive split — Done (October 21)

0.8.0 · Guard supervisor, thinking control for cloud runs, plan size gate with automatic split, the agent guide · 4/4 milestones, 100%

- [x] ahawr-guards-in-dashboard: all watchers inside the dashboard container (0.8.0; the migration of the host watchers is ahawr-guards-migration)
- [x] ahawr-cloud-thinking-control: thinking policy for cloud Workers (0.8.0)
- [x] ahawr-adaptive-split: plan size gate and automatic split (0.8.0; files and patch, not yet applied to the live workflow)
- [x] CLAUDE.md: the agent guide for the Worker, Reviewer and Architect

### 0.9.0: QA, guards migration and the Guards tab — Done (October 21 – 22)

0.9.0 · QA role and runner, guards moved into the dashboard container with their own tab, attempt chains · 5/5 milestones, 100%

- [x] ahawr-worker-attempt-chain: provider and model per attempt as a setting (0.9.0)
- [x] ahawr-qa-acceptance: QA by user-level UI scenarios (Playwright on a throwaway stack) at the end of a mission and nightly, not after every task (0.9.0; QA is OFF by default and is connected to the workflow after ahawr-features-config)
- [x] ahawr-guards-migration: guards of the host watchers moved into the dashboard container, host launcher and heartbeats (0.9.0; the notice guards wait for a host publisher of the queue log)
- [x] Guards tab in the dashboard: cards, flow and timelines with a history of checks (0.9.0)
- [x] Logo: the Result gear is replaced by a QA gear

### 0.10.0 – 0.10.100: Features config and all of QA — Done (October 22 – 23)

0.10.0 – 0.10.100 · Workflow features as one JSON setting with a live adaptive split, and all of QA in one version: a request queue, its own container, regression, API and UI layers, and a smoke crawl · 8/8 milestones, 100%

- [x] ahawr-features-config: features_json for the workflow features, surgical split patch, Features section in the launch settings, Telegram progress numbers; the live proof of the split is an operator step
- [x] ahawr-qa-gate: QA runs on the host through a request queue in the runner, the workflow asks and waits; a fail sends the mission back at most twice, a blocked QA never rejects (switched on 2026-10-22, the first live mission with UI changes is still to come)
- [x] Kanban: an interrupted mission that stays in the queue waits in Queued instead of Running; the board queue is synchronised with the queue shell
- [x] Telegram relay runs in the dashboard container; the host relay is retired
- [x] ahawr-qa-container: QA in its own Linux container (Playwright, pytest, ruff, mypy, node), read-only mounts, no Docker socket, a light in-process stack for the UI and API layers (built and run once: the API layer passes in the container, the in-process UI layer fails 9 of 17 scenarios, so UI QA stays on the host; the image, the parity check, retiring the host worker and closing the runner port are operator steps)
- [x] ahawr-qa-layers: regression (pytest, node, ruff, mypy against a baseline), API routes, UI scenarios with smoke, nightly run; the QA panel mounted on the mission page
- [x] ahawr-qa-smoke: universal QA smoke crawl without per-mission scenarios (the crawl does not yet reproduce the three replayed bugs: a drag and a forced 409 are the next step)
- [x] 0.10.0 release: changelog, version, roadmap. Open QA steps: make the in-process UI stack pass all 17 scenarios, take the regression baseline, retire the host worker, close the runner port (not before that)

### 0.11.0 – 0.11.930: Host actions, the queue from the board, providers and report tasks, the QA agent and RAG quality — Done (October 24 – 29)

0.11.0 – 0.11.930 · Container actions by request, board.queue as the single source of the mission order, providers in the web UI, reports that pass review, a lessons library, review calibration, a separate QA agent and offline measurement of the search quality · 14/14 milestones, 100%

- [x] ahawr-host-actions: a request queue for recreate and restart of a container with a whitelist and safe conditions: automatic for the dashboard and helper services, operator confirmation for ahawr-runner, n8n and llama (flag HOST_ACTIONS, off by default)
- [x] ahawr-queue-from-board: the queue shell reads the next mission from board.queue (on by default, QUEUE_FROM_BOARD=0 turns it off), fallback to the static list
- [x] ahawr-providers-ui: provider type (API compatibility: OpenAI, Anthropic, others), models, prices and write-only API keys in the web UI
- [x] ahawr-report-pack: a generated facts pack (report_facts.py), a Reviewer rubric and a Telegram notice after two failed report attempts, as a workflow patch behind the flag report_pack (off by default; the patch is imported into the live workflow, the flag is not turned on and the cloud Worker for reports is not set yet)
- [x] 0.11.100 – 0.11.110: a guard against a Worker wiping uncommitted work (compare with HEAD); the providers database switched on, cryptography as a runtime dependency, keys in a separate secrets volume
- [x] 0.11.200: lessons library (board.lessons, the Lessons panel in the mission and task views), review calibration with task types and escalation to the Architect after 3 rejections (flag, off by default), stuck detector for the local Worker
- [x] 0.11.300 – 0.11.400: Providers page as master and detail with fetch models, import from the environment; Guards page with a switch and interval per guard; escalation block from_attempt; dashboard tabs keep the reader in place
- [x] 0.11.500: runs use providers of the database, failover to a second provider on 429 and 5xx, fetch models for gateways, repository guide for container inputs
- [x] 0.11.600 – 0.11.700: every QA request is a run of the role qa in the dashboard with one event per scenario, role names spelled out, smoke failure reason
- [x] 0.11.800: the QA agent (design contract per mission, role qa_agent, strict verdict parser, flag qa_agent off by default), RAG quality tools (90 real queries, about 20 variants measured, none passed the threshold), search gate AHAWR_SEARCH_SKIP_PATH, MCP servers for search and board
- [x] 0.11.900: the QA agent runs in missions (the QA Request sends the flag, a contract for the mobile dashboard mission, the agent may read its captures), drag a not-completed mission into the queue, local and cloud speed apart in every board view, the Reviewer reads a line range with sed -n, the Worker failover goes to the first local model
- [x] 0.11.910: a failed mission put back in the queue is shown in the Queued column at once (the queue row with the retry flag decides), the QA agent reads its captures from the qa-runs volume of the runner
- [x] 0.11.920: the QA fixture can seed providers with models (the default fixture has qa-cloud with a made-up key), so the QA agent checks the providers screens instead of blocking on them
- [x] 0.11.930: the dashboard on the LAN with password login and a read-only mode (no write controls), the mobile layout fixes, and the normal mission end now goes through the QA agent
- [x] Reranker and embedder comparison on CPU (bge-reranker, jina, MiniLM, Horizon, ettin; bge, jina, arctic embedders): none beats e5-small without a reranker, report in reports/ahawr-rag-quality-report-ru.md
- [x] 0.11.0 – 0.11.930 releases: changelog, versions, roadmap

### 0.12.0: Configuration columns to JSON and the rename to ahawr-runner (released) — Done (November 2026)

0.12.0 · Six JSON settings in hermes_config and the missions (roles, thinking, retrieval, engine with error rules, overrides, features); the legacy columns stay as the fallback and are removed one release later · 4/4 milestones, 100%

- [x] Configuration columns to JSON (docs/config-columns-plan.md): roles_json, thinking_json, retrieval_json, engine_json (with error_rules), missions overrides_json, features_json; the legacy columns stay as the fallback, their removal is planned one release later (docs/config-cutover.md)
- [x] Adaptive split of long tasks, the plan gate and run hygiene in the launch script (flags in features_json); the dashboard with two ports; the QA stack knows the new columns
- [x] Rename ahawr-runner to ahawr-runner (folder, package, container, CLAUDE_RUNNER_* aliases), at a queue pause, after the JSON configuration works
- [x] 0.12.0 release: changelog, version, roadmap

### 0.13.0: Hermes engine, think proxy and QA gates — Done (November 3)

0.13.0 · Hermes as a third engine of the runner, a think proxy for local engines that ignore Claude Code's thinking settings, complexity and risk-tier gates in QA, the read-only code audit · 4/4 milestones, 100%

- [x] Hermes engine in the runner (ENGINE=hermes, flag off by default): client, event mapper, run path, tests, docs/hermes-engine.md
- [x] Think proxy: the thinking policy reaches a local engine that ignores the client's settings (found by its /health, flag off by default)
- [x] QA gates behind flags: function complexity against a baseline, risk tiers in the report pack
- [x] Read-only code audit and baseline (reports/audit-python.json, audit-frontend.json, review-baseline.json); the refactoring itself is not done

### 1.0.0: More executors — Done (November 2026)

1.0.0 · Codex as a third executor next to Hermes and Claude Code; the runner then works with any of the three clients · 3/3 milestones, 100%

- [x] Code review and refactoring mission, the cleanup part, together with the Codex code (the audit and the baseline are done in 0.13.0; the refactoring steps wait for the approval of the ranked findings; before 1.0, after the 0.x feature and JSON configuration missions, before the Codex executor: 1.0 freezes the formats): dead code, duplicate functions, hard-coded values that should be settings, names brought to docs/naming.md, import and run-time cycles, a measured performance pass, old stop-gaps, mypy and ruff debt, scripts outside git (plan: docs/review-refactor-plan.md)
- [x] Stable provider-block configuration and event format
- [x] 1.0.0 release: changelog, README “What 1.0 means”, roadmap
- [x] 1.1.100: live view of Codex and Hermes like Claude (reasoning, per-step cache and speed), the same context rules and a smaller tool list for both
- [x] 1.1.110: a mission that splits itself creates its part missions again (the create route accepts the row fields without a source mission)
- [x] 1.1.120: the Completed column of the kanban lists the newest finished mission first
- [x] 1.1.130: shared defaults (runner address, retry settings, retrieval limits) in one JSON; Cloudflare 403 of the reviewer is retried
- [x] 1.1.140: provider form limits in one JSON for the dashboard and the API
- [x] 1.1.150: feature defaults and minimums in one JSON for the runner, the dashboard and the Constants patch
- [x] 1.1.200: bug fixes: the Features panel and the Statistics button read the defaults from the features route
- [x] 1.1.300: bug fixes: the four QA scenarios that failed `ahawr-mission-dependencies-p2` (Kanban moves, Grid sort, Features panel); queue moves of a waiting mission without a queue row
- [x] 1.2.000: Run next / Run now buttons on the kanban card behind the flag `run_mission_from_card` (off by default)
- [x] 1.2.010: the flag `run_mission_from_card` is known to the workflow Constants (operator patch), documented in `docs/run-from-card.md`; the runner image pins Claude Code 2.1.325; the Control tab routes are mounted with `DASHBOARD_OPS_TAB=1`; the adaptive split is stored in the plan (operator patches)
- [x] 1.2.020: the Hermes icon of the dashboard follows the runner (Hermes runs inside ahawr-runner); README and roadmap name the current local model (Qwen3.8 Flash-next Q2_0) and the version
- [x] 1.2.030: the dashboard Resume starts the queue chain and the watcher (the host agent named the old queue script); tests of the command agent
- [x] 1.3.0: the kanban gets the Stopped and Disabled columns (Stop moves a card to Stopped; a Disabled card is enabled by drag or button); a role may list several fallback models; the mission-dependencies and run-from-card features are switched on
- [x] 1.3.010: `adaptive_split` and `run_mission_from_card` are ON in the shipped defaults; the pinned fixtures and tests follow
- [x] 1.4.0: a running card has a Reset state button (POST /api/board/missions/{id}/reset-run-state, confirm required) that clears the marks of an old run; the plan stays
- [x] 1.4.100: bug fix: a split head planned a second time no longer loops (the part creation answered 500 and the queue relaunched the Architect); Stop cancels the running runs
- [x] 1.4.200: bug fixes: Stop and Reset state answered 409/500; Run next/now retries a stale queue stamp; the board redraws at once after a move or an action
- [x] 1.4.300: bug fix: the Reviewer verdict re-ask keeps the model that answered and its fallbacks (it went back to the limited primary model and the mission failed); Worker is Sonnet 5.5 with the local model as fallback
- [x] 1.4.400: bug fix: the QA agent had no fallback model; a failed `qa_agent` run now starts again on each `options.fallback` model, like Worker, Reviewer and Architect
- [x] 1.4.500: bug fixes: the kanban card buttons made queued cards too tall to drag onto (3 QA scenarios failed and sent a passed task back); a QA return is labelled as such in the notice
- [x] 1.4.600: bug fix: the Run next / Run now answer was invisible in the Kanban view (hidden line), which made QA return the task five times and loop the queue

### 1.5.000: engine contract, OpenCode, queue container, unified dashboard — Done (November – December 2026)

1.5.000 · Every client behind one engine interface, OpenCode as a fourth client, the queue as a container, one dashboard with filters, task list and export · 12/13 milestones, 92%

- [x] Engine contract (1.5.000): the `Engine` protocol and the registry (`engine_contract.py`), adapters for claude, codex and hermes, the generic `cli` engine (flag `cli_engine_enabled`); the runner owns the engine list and the provider form reads it from the runner
- [x] OpenCode through the generic cli engine (flag `opencode_engine`): the event mapper `opencode_events.py`, the per-run `opencode.json`, the `opencodestrata` and `opencode` provider templates, the worktree rule, the status icon and the blue icon of the srcstate strip; decode speed counts from the first token
- [x] OpenCode live token stream (flag `opencode_live_stream`): `opencode_live.py` follows the event stream of a server of its own and feeds thinking and text token by token; the last events the attached client drops are repaired from the stream; first run on a real Worker pending
- [x] Queue container `ahawr-queue` (flag `queue_container`): the queue controller `queue_ctl`, the webhook trigger patch, the board queue status; cutover waits for the Strata rebuild; a spent retry flag (`queue_board.py spend-retry`) ends the 5-minute relaunch loop of a failed mission
- [x] QA agent: the model of its role is resolved from the role config and the provider is named in the run (flag `qa_agent_model_resolution`); the contract `Project:` header picks the app to check (`qa/projects.yaml`)
- [x] Run task-list panel (flag `run_task_list_panel`): rows of Claude, Codex, Hermes and OpenCode runs, states, a floating shell that is dragged, focused, kept in view and scrolled without jumps; the session export of the task list
- [x] Mission export with lineage (flag `mission_export`): JSON and Markdown, the parent run and Architect chain joined on ids, paged events, redaction
- [x] Unified dashboard: one shell with five tabs, the filter panel with the URL hash, mission grouping of runs, a project filter; Glass Modern theme behind `glass_modern`; the statistics request flow reads one snapshot and answers from caches
- [x] Defaults: 17 flags are on in `features_defaults.json` on this installation (`glass_modern`, `ops_tools` and `runner_engines` stay off); the pinned tests and fixtures follow
- [x] Release folder: containers import from `ahawr-runner/release`; `python -m ahawr_runner.release` promotes a tree, no image build
- [~] usage-stats-cube (1.6.0): a separate reports database with its own tables, a Power-BI-like cube of engines, models and costs, saved views, XLSX export, a Reports tab; the mission is last in the queue
- [x] 1.5.010: OpenCode runs store token totals under the Claude Code keys, so run statistics are the same for every engine (cli_engine._usage_of)
- [x] Code review before 2.0 (docs/code-review-2.0.md): .env split approved, monster functions, repeated helpers, dead-code candidates; plan of the own workflow engine (docs/flow-engine-plan.md) with decisions D1 to D5
- [x] 1.5.020: settings missions A1 to A3 created and queued (ahawr-settings-store-v1, ahawr-settings-screen-v1, ahawr-settings-migrate-env-v1)
- [x] 1.7.000: one provider per model server, the engine named in the run (strata@codex, @claude); the per-engine env blocks are gone
- [x] 1.7.100: fixes after 1.7.000: OpenCode runs go on after a rejected tool call, role settings save with database providers, routed runs are priced by their server, the board finds the n8n tables by name
- [x] 1.8.100: the Control tab shows the running mission and task; its hints and texts follow the interface language
- [x] 1.9.000: the mission queue runs wholly in the ahawr-queue container (flag QUEUE_N8N_LAUNCH); fixes of an install from zero
- [x] 1.10.000: Codex has settings like the other providers (on/off, models), the two sign-in tiles come first, the Claude tile is named claudecode
- [x] 1.11.000: run totals and steps kept in the reporting database (flag CLAUDE_RUNNER_RUN_TOTALS), event logs are not deleted any more, far fewer requests from the dashboard to the runner
- [x] 1.12.000: the AHAWR logo with language, theme, view and translation buttons in the left panel header, the task name on the Control tab, the Missions tab opens in about 3 s instead of more than 20 s
- [x] 1.12.100: fixes of the QA stand and its scenarios (77 pass), mission dependencies on Kanban cards, three dashboard filter bugs
- [x] 1.12.200: task list panel works for every engine and keeps its scroll; Telegram no longer repeats old mission notices; guards reconnect to the database
- [x] 1.13.000: run names with the mission, the task number and the description; the runs of the selected task as one block; role colours on run rows; engine marks under the header buttons, blinking while an engine works; filters as an icon in the search row; one-line run rows with fixed columns
- [x] 1.13.010: logo on a transparent background with a light-theme colouring; clean install fixes (filters icon error without runs, scratch folder default)
- [x] 1.14.000: New mission window (flag new_mission_wizard, on by default): four steps, copy from a project or a mission, a summary at the end; the duplicate Full Mission Export button is removed, Export full mission works for QA runs, the mission export fills token totals and errors
- [x] 1.15.000: Features tab in the dashboard (flag flags_tab): every feature flag in groups that fold, with a description, switches, parameters and reset; QA scenarios and a test that keep their flags registered (settings_store added)
- [x] 1.15.010: the Features tab (flag flags_tab) is on by default
- [x] 1.15.020: one control set on every tab (buttons, selects, inputs: same height, radius, fill, hover); README names the five data tables; env_check lists every engine
- [x] 1.16.000: the mission opens in one window with every section (Mission, Execution, Context, Tasks, Thinking, Readiness, History, CLAUDE.md, Review) from a double click, closing returns to the same view; one switch look for every checkbox; faster open; history route filters by mission
- [x] 1.8.000: the Providers page as tiles with icons, own icon per provider (flag provider_cards, on by default); a new layout of the Control tab; engine comparison in the README
- [x] 1.6.000: clean install fixed (N8N_PG_PASSWORD, relative n8n volumes, all engines installed by default, Strata volume), sign-in of Claude Code and Codex from the dashboard (flag AHAWR_ENGINE_LOGIN), docs/env-setup.md, engine comparison task
- [x] 1.5.120: OpenCode compacts by the same rule as the other engines (window of the provider row, trigger of autocompact_trigger, runner summary sections); the nightly QA verdict is written to the qa-runs volume

### Stage A of 2.0: one settings module, secrets and settings in the database — Next (December 2026 – January 2027)

1.6.x · The .env shrinks from 107 names to about 15; tunables and secrets are edited in the dashboard · 0/0 milestones, 0%

- [ ] ahawr-settings-store-v1 (A1): settings.py with a typed registry, table board.settings, encrypted secret table, API with version check, flag settings_store
- [ ] ahawr-settings-screen-v1 (A2): Settings tab, secrets entry, the guards group (22 names) and one Telegram token
- [ ] ahawr-settings-migrate-env-v1 (A3): all tunables and secrets out of .env, import-env command, switches to flags, dead and duplicate names deleted

### Stage B of 2.0: the logic of the Code nodes moves to Python (n8n stays) — Later (Q1 2027)

1.7.x · 57 Code nodes, 6 300 lines of JavaScript, become Python modules of the runner behind a flag per node, tested on golden fixtures cut from recorded executions · 0/0 milestones, 0%

- [ ] B1 inventory and replay corpus of 300 executions; B2 Constants to settings and the database
- [ ] B3 Build Worker, Architect and Reviewer run input; B4 Evaluate Architect and Reviewer, Plan Gate; B5 Split Task Notice, Create Part Missions; B6 persistence nodes and the rest

### Stage C of 2.0: the engine AHAWR Flow — Later (Q1 – Q2 2027)

1.8.x · Own executor for the 10 node types in use, schema flow in the reporting database with archiving, import and export of n8n JSON, replay and shadow proof of parity · 0/0 milestones, 0%

- [ ] C0 orchestrator contract and setting with n8n as the first implementation; C1 model and importer, C2 executor, C3 expressions and Python code nodes with a thin Node sandbox only for expressions and imported JavaScript
- [ ] C4 HTTP, Execute Workflow, Telegram through the runner, trigger nodes; C5 data tables, constants, variables; C6 persistence, Wait, retry, retention and archive; C7 API and CLI; C8 replay harness; C9 shadow mode

### Stage D of 2.0: the Flows editor — Later (Q2 2027)

1.9.x · Canvas, node forms, expression editor, executions viewer, versions with diff, in the Glass Modern style without a new JS dependency · 0/0 milestones, 0%

- [ ] D1 read-only viewer and executions; D2 canvas editing and versions; D3 node forms and expression editor; D4 constants, variables, data tables; D5 test, pin data, retry; D6 diff, restore, import and export, QA contracts

### 2.0.0: the orchestrator is selectable (n8n or AHAWR Flow) — Later (Q2 – Q3 2027)

2.0.0 · Run Manager, Update Mission Results and the main workflow run on the engine after a dual run; n8n stays a supported choice and one orchestrator contract leaves room for others · 0/0 milestones, 0%

- [ ] E1 Run Manager on the engine; E2 Update Mission Results; E3 main workflow, queue and Telegram; E4 both orchestrators supported: the 49 patches folded into a committed n8n workflow, n8n container optional

### After 1.0.0: Parallel missions and Hermes parity — Later (2027)

after 1.0.0 · Several missions at once and Hermes parity · 0/4 milestones, 0%

- [ ] ahawr-parallel-missions: one workflow, per-mission model and folder
- [ ] Hermes runs on par with Claude Code on the dashboard
- [ ] Mission templates and A/B of executors
- [ ] DeepSeek Harness evaluated as an executor

## Open decisions

- Haiku 5.5 vs local Qwen: first attempt on Haiku, retries on the local model is running on the board missions; a full A/B is on hold.
- RAG precision stays at 8.6%: the quality mission is queued.
- Executors for 1.0: Hermes and Claude Code already work; Codex is the third (code in the runner, checked on a local model and on the subscription); DeepSeek Harness is evaluated after 1.0.
- Problem: The agent shell of a Worker has no docker and no Playwright: tasks that need them are done by the operator on the host (a fresh workflow export, QA runs).
- Problem: The local Worker loops on hard tasks (T010B ran 160+ steps): adaptive split is not live yet, so wide tasks are not cut automatically.
- Problem: A Worker ran git stash against the rule and hid uncommitted work; restored from the stash. Missions now forbid stash; a technical guard is open.
- Problem: The notice guards (mission_notice, idle) cannot leave the host until a host publisher fills board.queue_log; queue_watch.py stays on the host until then.
- Problem: The tg_relay guard reports ok while the relay logs HTTP 409; relay errors are not yet part of the guard status.
- Problem: The QA nodes of the workflow are proven only on a copy of the export: the first live mission with UI changes is the real test; the board QA panel is not mounted yet (ahawr-qa-layers).
- Problem: The mission queue exists twice (real_queue.sh and board.queue): synchronised by hand until ahawr-queue-from-board.
- Problem: gpu_power_governor is not running since 2026-10-19 (the operator decides); llamacpp-prefill-kernels failed earlier and waits for a decision.
- Problem: Telegram token and database password rotation are pending; the runner API key is empty (no bearer check) and the runner port is published on the loopback only.
- Problem: Reviewers sometimes accept a task that was not run, or reject for a missing file the agent shell cannot create: calibration is in ahawr-improvements.
- Problem: QA is executed by a host process with the operator's rights, and the Windows host fails about 100 tests for POSIX reasons (the regression baseline would be dirty): ahawr-qa-container moves QA into a Linux container without the Docker socket.
- Lessons library: built and released in 0.11.200 but OFF (`lessons_enabled`), and `lessons_scope.sql` (scope, promote) is not applied; decide when to switch it on. The rules of `ahawr-think-profiles` were copied from its mission by mistake.
- Problem: a failed mission with `retry_failed` was relaunched every 5 minutes and re-reviewed the same stored Worker report (8 Reviewer runs on 2026-12-06); the retry flag is now spent after one retry, but a relaunch of a failed task still starts at the Reviewer of the stored report instead of a new Worker attempt: a patch of the live workflow is open.
- Decision: the operator turned 17 feature flags on in `features_defaults.json`; 1.5.000 ships them on and the pinned tests follow. A fresh installation can switch each one off in `features_json`.
- Decision (2026-12-07): the own workflow engine follows docs/flow-engine-plan.md; D1 own container ahawr-flow, D3 schema flow in the reporting database with archiving, D4 one generic JSON row table, D5 canvas without a library, D6 keep n8n JSON import and export; D2 thin Node sandbox only for expressions and imported code, new logic in Python (see the plan, section 3.4).
- Decision (2026-12-08): the own engine does not replace n8n: the orchestrator is selectable (n8n by default or AHAWR Flow), behind one contract that other orchestrators can implement later (plan, section 3.6).

---
Generated by `scripts/make_roadmap.py` from `docs/roadmap.json` · AHAWR
