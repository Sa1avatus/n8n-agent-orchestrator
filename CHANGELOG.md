# Changelog

Notable changes to the AHAWR stack: n8n workflows, `claude-runner`, `ahawr-retrieval`,
LiteLLM, the dashboard and the missions. Newest first. Commit ids are in brackets.

Version: **1.16.000** (ahawr-runner `1.15.020` → `1.16.000`, 2026-12-09; ahawr-runner `1.15.010` → `1.15.020`, 2026-12-09; ahawr-runner `1.15.000` → `1.15.010`, 2026-12-09; ahawr-runner `1.14.000` → `1.15.000`, 2026-12-09; ahawr-runner `1.13.010` → `1.14.000`, 2026-12-09; ahawr-runner `1.13.000` → `1.13.010`, 2026-12-09; ahawr-runner `1.12.200` → `1.13.000`, 2026-12-09; ahawr-runner `1.12.100` → `1.12.200`, 2026-12-09; ahawr-runner `1.12.000` → `1.12.100`, 2026-12-09; ahawr-runner `1.11.000` → `1.12.000`, 2026-12-08; ahawr-runner `1.10.000` → `1.11.000`, 2026-12-08; ahawr-runner `1.9.000` → `1.10.000`, 2026-12-07; ahawr-runner `1.8.100` → `1.9.000`, 2026-12-07; ahawr-runner `1.8.000` → `1.8.100`, 2026-12-07; ahawr-runner `1.7.100` → `1.8.000`, 2026-12-07; ahawr-runner `1.7.000` → `1.7.100`, 2026-12-07; ahawr-runner `1.6.000` → `1.7.000`, 2026-12-07; ahawr-runner `1.5.120` → `1.6.000`, 2026-12-07; ahawr-runner `1.4.600` → `1.5.000`, 2026-11-19; `1.2.000` → `1.2.010`, 2026-11-16; `1.1.310` → `1.2.000`, 2026-11-16; `1.1.300` → `1.1.310`, 2026-11-14; `1.1.200` → `1.1.300`, 2026-11-14; `1.1.150` → `1.1.200`, 2026-11-14; `1.1.140` → `1.1.150`, 2026-11-13; `1.1.130` → `1.1.140`, 2026-11-13; `1.1.120` → `1.1.130`, 2026-11-13; `1.1.110` → `1.1.120`, 2026-11-11; `1.1.100` → `1.1.110`, 2026-11-10; `1.1.0` → `1.1.100`, 2026-11-10; `1.0.210` → `1.1.0`, 2026-11-09; `1.0.200` → `1.0.210`, 2026-11-09; `1.0.100` → `1.0.200`, 2026-11-08; `1.0.0` → `1.0.100`, 2026-11-07; `0.13.100` → `1.0.0`, 2026-11-05; `0.13.0` → `0.13.100`, 2026-11-03; `0.12.020` → `0.13.0`, 2026-11-03; `0.12.10` → `0.12.020`, 2026-11-03; `0.12.0` → `0.12.10`, 2026-11-02; `0.11.930` → `0.12.0`, 2026-11-02; `0.11.920` → `0.11.930`, 2026-10-31; `0.11.910` → `0.11.920`, 2026-10-30; `0.11.900` → `0.11.910`, 2026-10-30; `0.11.800` → `0.11.900`, 2026-10-30; `0.11.700` → `0.11.800`, 2026-10-29; `0.11.600` → `0.11.700`, 2026-10-28; `0.11.500` → `0.11.600`, 2026-10-28; `0.11.400` → `0.11.500`, 2026-10-28; `0.11.300` → `0.11.400`, 2026-10-27; `0.11.200` → `0.11.300`, 2026-10-27; `0.11.110` → `0.11.200`, 2026-10-27; `0.11.100` → `0.11.110`, 2026-10-27; `0.11.0` → `0.11.100`, 2026-10-27; `0.10.100` → `0.11.0`, 2026-10-27; `0.10.0` → `0.10.100`, 2026-10-23; `0.9.0` → `0.10.0`, 2026-10-23; `0.8.0` → `0.9.0`, 2026-10-21; `0.7.400` → `0.8.0`, 2026-10-21; `0.7.300` → `0.7.400`, 2026-10-19; `0.7.200` → `0.7.300`, 2026-10-19; `0.7.100` → `0.7.200`, 2026-10-19; `0.7.0` → `0.7.100`, 2026-10-19; `0.6.100` → `0.7.0`, 2026-10-19; `0.6.0` → `0.6.100`, 2026-10-19; `0.5.510` → `0.6.0`, 2026-10-18; `0.5.500` → `0.5.510`, 2026-10-18; `0.5.400` → `0.5.500`, 2026-10-18; `0.5.300` → `0.5.400`, 2026-10-18; `0.5.200` → `0.5.300`, 2026-10-18; `0.5.100` → `0.5.200`, 2026-10-18; `0.5.0` → `0.5.100`, 2026-10-17; `0.4.200` → `0.5.0`, 2026-10-17; `0.4.100` → `0.4.200`, 2026-10-15; `0.4.0` → `0.4.100`, 2026-10-15; `0.3.0` → `0.4.0`, 2026-10-14; `0.2.0` → `0.3.0`, 2026-10-12; `0.1.0` → `0.2.0` on 2026-10-06); the stack's single version number is the runner's, see the README section "Versioning". Rule: new functions raise the middle number by 1 (`0.4.0` → `0.5.0`); a bug-fix-only release raises the last number by 100 (`0.5.0` → `0.5.100`) and its entry lists the fixed bugs; every push adds an entry with the version and the changes.

## 2026-12-09 (1.16.000)

Added:
- A double click on a mission (Kanban, Grid, Sprint, Projects) opens it for editing in one window of nine steps: Mission,
  Execution, Context, Tasks, Thinking, Readiness, History, CLAUDE.md, Review. The panels of the mission screen are moved into
  the window while a step is open and back when it closes; a fixed window height keeps Back / Next / Cancel in place and the
  body scrolls. A loading line shows until the window is up; closing (cross, Cancel, Esc, a saved change) returns to the view
  the double click came from. The button "Edit launch settings" on the mission page opens the same window and stays on the page.
  There is no flag for this: it replaces the double click that led to the runs tab (operator request).
- `GET /api/board/changelog?mission_id=<id>`: only the rows of that mission (optional; without it the answer is as before). The
  History panel uses it: 33 KB instead of 5 MB, and a mission whose rows are older than the last 200 now shows them all.

Changed:
- Every checkbox is the switch of the Features tab (board.css, global); the file chooser button and single-choice selects follow
  the control set of 1.15.020.
- The mission screen opens faster: the task table is drawn from the plan, the per-task figures load three at a time afterwards,
  and the think / readiness / history / QA / lessons panels start after the screen is drawn (fallback 4 s). Measured on a
  17-task mission: 3.6-9.5 s before, 0.2-0.6 s after.
- Task table, dependency chips and the lessons block (table, buttons, figures) are styled like the rest; the lessons and QA
  panels are hidden outside the mission screen (they stayed under the Kanban); the empty status line and empty notes take no room.
- The Kanban hint says that a double click opens the mission for editing.

Fixed:
- The window disappeared a few seconds after it opened when the mission screen was drawn again.

## 2026-12-09 (1.15.020)

Changed:
- One control set on every tab (`glass_modern.css`, section 6b): buttons, selects and inputs of Missions, Providers,
  Control and Guards share the height (32 px, small 26 px), the radius (10 px), the fill, the border and the hover; selects
  get their own arrow; Save and the wizard's Next are the only accent-filled buttons; the Statistics button has margins.
- README, install step 4: the board finds all five data tables by exact name (a wrong name shows as `unavailable`).
- `scripts/env_check.py` prints a note for Hermes, Codex and OpenCode (where the account lives, which variables are optional).

## 2026-12-09 (1.15.010)

Changed:
- The Features tab (flag `flags_tab`) is ON by default (operator, 2026-12-09): a fresh install shows the tab. Turn it off in
  the tab itself or with `PUT /api/board/features`; the tests and pinned fixtures follow (`ON_BY_DEFAULT`).

## 2026-12-09 (1.15.000)

New (dashboard):
- Features tab (flag `flags_tab`, OFF by default; `Фичи` in Russian). Every feature flag of the board in groups that fold
  (Plan and queue, Engines and providers, Interface, Statistics and events, Operations and QA; the fold is remembered).
  A row is a flag with a switch; the selected row opens its card under it: what the flag does, the default, the value now,
  the parameters (counters with minus and plus, for example `max_tasks`), `Apply` and `Reset to default`. A flag that differs
  from its default carries a `changed` badge; the search looks at names and descriptions and `Changed` keeps the changed ones.
  A change shows the diff, asks for confirmation and sends one `PUT /api/board/features` with the version read last.
  The list comes from `feature_defaults`, so a flag added to `features_defaults.json` shows up on its own; its description
  is the i18n key `flags.help.<name>` and its group an entry of `FLAG_GROUPS` in `board_flags.js` (tests fail without them).
  Where to see it: turn `flags_tab` on, then the `Features` tab next to Runs and Missions.

Bugs fixed (QA):
- Final QA of `ahawr-settings-screen-v1-p2` failed five scenarios at step 0 (`/api/board/features answered 400`): they switch
  `settings_store`, which was missing from `features_defaults.json`. The flag is registered now (OFF).
- `tests/test_qa_scenario_flags.py` fails when a QA scenario switches a flag the board does not list; `CLAUDE.md` says a new
  flag is registered in `features_defaults.json` in the same change.
- Scenarios of 1.14.000: `mission-export-toolbar.yaml` (it tested the removed button) is deleted, and
  `mission_dependencies_create_with_dependency.yaml` pins `new_mission_wizard` off because it drives the old form.

Not in this commit: the Settings tab itself (`settings_store`) and the work of the other missions in the tree stay uncommitted.

## 2026-12-09 (1.14.000)

New (board):
- New mission window. The wide `New mission` button and its inline form are replaced, behind the flag
  `new_mission_wizard` (ON by default), by a `+ New mission` button in the views toolbar that opens a window of four
  steps in the style of the launch settings window: Start from (a new project, or a project: its main settings are
  copied, or another mission: its fields are copied), Mission (id, name, objective rules, acceptance criteria, corpora,
  working directory), Execution (queue position, note, dependencies, whether to inherit the settings of the source) and
  Review (a summary of every field before the mission is created). The window checks the id (lower case, unique) and
  creates the mission through `POST /api/board/missions/create`. With the flag off the old button and form are unchanged.
  Where to see it: the board, the views toolbar, `+ New mission`.

Bugs fixed (runs page, mission export):
- The toolbar button `Full Mission Export` is removed: it duplicated `Export full mission` of the run header and always
  answered 404 (the route it called is not on the dashboard).
- `Export full mission` did not work on QA scripted runs (`Не удалось определить mission_id`): a QA run is not in the
  live states, so the mission id is now taken from the run title (`QA request <id> of mission <mission_id> ...`).
- The mission export left token totals empty for every run and dropped the error code and message of a failed run
  (the dashboard reads the runner's public run view: `tokens`, `error {code, message}`, `api_ms`). Totals now come from the
  step events the way the run page shows them; the error and the api time are read from the public view.
  Still empty by design: `edits.files_changed` and `edits.count` (the runner does not keep them for these engines).

## 2026-12-09 (1.13.010)

Bugs fixed:
- Logo: the header logo had a dark plate of its own, so in the light theme it was a dark square. The plate is gone (the
  background is transparent) and the light theme has its own colouring of the logo.
- Clean install, runs page: with no runs yet the Filters button stayed an empty circle and the console showed
  `FILTER_ICON is not defined` (the icon constant was declared after its first use). It is declared first now.
- Clean install: the scratch folder of the runner defaulted to a fixed host path (`D:\n8n\runner-scratch`) in `docker-compose.yml` and
  `.env.example`; the default is `./runner-scratch` now (the same folder on this host).

Checked on a clean clone of `main` (`ad5d34d`) in an isolated compose project: all six containers start and become
healthy, Claude Code 2.1.332, Codex 0.175.0, OpenCode 1.19.6 and Hermes 2026.9.24 are in the image; after the four board
SQL files of the README and the four n8n Data Table structures the board answers (features, providers, queue,
missions). Not covered: importing the workflows and creating the Data Tables in a new n8n (needs an owner account).

## 2026-12-09 (1.13.000)

New (dashboard, runs page):
- Run names. A run is named by the task number and its description (`T018 · Secrets section`), a review as
  `T018 · Review: ...`, a plan as `Plan: ...`; the mission alias stands above the name, and the open run's header
  carries all of it. Before, a run was named by the first line that started with `TASK`.
- The runs of the selected run's task (worker, reviews, the `/compact` the reviewer made before a review) are drawn
  as one block in the style of the selected row. Nothing is grouped while no run is selected.
- Every run row has a muted bar on the left in the colour of its role (architect, worker, reviewer, QA).
- The meta line of a row is one line with fixed columns: status, engine, role, model, provider, age. A long model or
  provider name is cut; the full name is in the tooltip.
- The engine marks moved under the header buttons, right aligned, and the buttons span the same width. The mark of an
  engine with a run going right now blinks slowly (2.4 s; off when the system asks for less motion).
- The Filters button is a funnel icon at the end of the search row, with a tooltip and the number of chosen filters.

Bugs fixed:
- Run names: the headings `TASK LIST:` (Worker prompt) and `TASK SIZE` (Architect prompt) were taken for the task
  line, so every Worker and Architect run was called "TASK LIST:" or "TASK SIZE". Only `TASK T<number>` counts now.

Also: the Worker prompt has a progress-tracking block (task tool, one step done and checked per call), version 4 in
the `agent prompts` table of n8n (not in git).

## 2026-12-09 (1.12.200)

Bugs fixed:
- Task list panel: a provider written as `server@engine` (`strata@opencode`) was read as Claude and showed no tasks.
- Task list panel: the list jumped back to the top on every refresh of the page.
- Task list panel: Codex never had a list, because its `todo_list` item was not written to the run log.
- Task list panel: a running run without a list yet said "not supported" instead of waiting.
- Telegram: completed missions were announced again after the queue container started (it publishes its last log
  lines again). A dated line is now known by its text.
- Guards: when Postgres was still starting at boot, the guards that read the ops store stayed without it until the
  dashboard was restarted. They now connect when first needed.

Also: the 2.0 plan makes the orchestrator selectable (n8n or AHAWR Flow) instead of retiring n8n, and CLAUDE.md asks
reports to describe every change.

## 2026-12-09 (1.12.100)

Bugs fixed:
- QA: the throwaway dashboard of a QA run could inherit addresses of live services (reporting database, dashboard
  runner and Hermes). It now gets a stand-in runner (`qa_dashboard.py`) with no runs, and no live address or key.
- QA: the fixture of mission dependencies could not be seeded, and creating a mission on a seeded stand answered 500
  (the id counters stayed behind the fixture rows).
- QA: a run that went over its time stayed open. The time limit is 40 minutes (was 20), and a timed-out request
  closes its run record.
- QA: scenarios may expect a refused request (400, 403), and a translation key with dots can be read from an answer.
- QA scenarios follow the present interface (all 77 pass). The click on mission export moved to
  `qa/scenarios_needing_a_run`: it needs a finished run, which the stand cannot seed yet.
- Board: Kanban cards never showed mission dependencies; `/api/board/summary` now carries them for queued missions
  (flag `mission_dependencies`).
- Dashboard filters: a cleared filter came back after a reload; filter chips could keep untranslated labels; a
  filtered link pasted into the open page did nothing.

## 2026-12-08 (1.12.000)

New:
- The header of the left panel carries the AHAWR logo and four icon buttons with tooltips: language (flags), theme
  (half circle, sun, crescent), view (auto, phone, desktop) and interface translations. Inside the dashboard the board
  no longer repeats the language, theme and translations controls, and the Providers page has no "Back to missions"
  button (the tabs lead back). Design: `ahawr-runner/docs/sidebar-toolbar-mockup.html`.
- Interface translations open in a popup window like the launch settings; a second press of the button, the close
  button, Escape or a click outside closes it.
- The Control tab shows the name of the running task next to its number.

Faster:
- The Missions tab opens in about 3 s instead of more than 20 s. The run-to-mission map reads the run ids in one query
  instead of reading the event log once per mission (about 10 s to 0.4 s); `GET /api/board/missions?brief=1` leaves out
  the long mission texts (4.5 MB to 160 KB); the queue reads the dependencies and the statuses in one query each.

Bugs fixed:
- `brief=1` was sent by the board and ignored by the server, and the batch reads of the queue were missing: their tests
  have been in the repository since 1.5.000 without the code.

## 2026-12-08 (1.11.000)

New:
- The runner keeps the totals and the step figures of every finished run in the reporting database (flag
  `CLAUDE_RUNNER_RUN_TOTALS`, off by default; tables `fact_run` and `fact_step` in `AHAWR_REPORTS_DSN`), including the
  old runs. The dashboard reads the figures from there instead of asking the runner run by run
  (`ahawr-runner/docs/run-totals.md`).

Changed:
- Event logs are no longer deleted after 14 days (`CLAUDE_RUNNER_EVENT_RETENTION_DAYS` now defaults to 0 = keep).
- Agent processes do not inherit `AHAWR_REPORTS_DSN`.

Bugs fixed:
- The dashboard sent tens of thousands of requests to the runner in a few minutes: run records, figure events and the
  compactions of quiet sessions are now cached.
- The Control tab showed the wrong name of the running mission and a stray colon after the task id.
- The Kanban column counts did not follow the project filter and the search.

## 2026-12-07 (1.10.000)

New:
- Codex has settings on the Providers page: on/off, label, icon, notes and a list of models that the role settings
  offer. They are stored as a provider row with the address of the ChatGPT account; the runner treats it as the Codex
  sign-in, not as a server, so it needs no key. The Settings button of the tile makes the row on first use.

Changed:
- The two sign-in tiles come first, side by side; the Claude tile is titled `claudecode` (the provider keeps its name
  in the role settings).

## 2026-12-07 (1.9.000)

New:
- The mission queue can run wholly in the `ahawr-queue` container (flag `QUEUE_N8N_LAUNCH`, off by default): it prepares
  and publishes the workflows, starts a mission through a dispatch webhook, relaunches an interrupted one, takes a
  completed one off the queue, stops after two failures, sends notices and shows its log on the Control tab; after a
  container restart it goes on. The webhook and its n8n credential are made by the container; `scripts/setup_env.py`
  generates the password.

Bugs fixed (found by an install from zero):
- The shipped workflow failed when any setting was left empty: `structuredClone` does not exist in n8n Code nodes.
- The Run Manager and the main workflow named two data tables by the id of one installation; now by name.
- `missions.example.csv` had no `overrides_json` column, so the board queue answered 500.
- The installation steps did not create the tables of the Control tab, and the schema file lacked `board.settings`.
- The queue image had no `curl`, and the queue agent asked the runner, not the dashboard, for the runs.

## 2026-12-07 (1.8.100)

Bugs fixed:
- The Control tab showed no mission and no task: the host agent publishes no queue state, and the tab read nothing else.
  Both now come from the stored Live State when the agent publishes none.
- The Control tab got the translator of the Guards tab, so its hints (also under the operator tools list) never showed
  and the tab stayed English in the Russian interface.

## 2026-12-07 (1.8.000)

New:
- The Providers page shows tiles with an icon per provider; the Claude and Codex sign-in sits in its tile and Cancel is
  shown only while a sign-in waits. Flag `provider_cards`, on by default; off gives the old list.
- A provider can carry its own icon (PNG, JPEG, WebP or SVG up to 128 KB), attached when it is created or later:
  `PUT`/`DELETE /api/board/providers/{name}/icon`. The icons are kept in `provider-icons.json` beside the provider keys;
  the database schema did not change.
- The Control tab has a new layout: four state tiles (host agent, queue, mission, task), action buttons with icons and
  the reason why one is off, and a short history with readable names, local time and equal rows counted. A queue state
  that nobody publishes reads "State unknown" instead of "Queue stopped".
- The README says which engine to choose, with the numbers of our runs on one local model (`scripts/engine_smoke`).

Fixed:
- The Providers page stayed empty for several seconds, until the sign-in state of the engines had answered.
- `DASHBOARD_OPS_TAB` of `.env.example` did not reach the dashboard container, so a new install could not show the
  Control tab. `docker-compose.yml` passes it now (default `0`).
- The roadmap page still showed "After 0.12.0: Quality and reach" as next, although its missions finished on 2026-10-27.
- `docs/roadmap.json` did not carry the 1.7.100 change of the roadmap and the README, so a rebuild went back to 1.7.000.

## 2026-12-07 (1.7.100)

Bugs fixed:
- An OpenCode run ended at the first rejected tool call (`opencode run` rejects every permission question) with exit 0 and
  half a report, which the Reviewer then scored. The run's config now sets `experimental.continue_loop_on_deny`: the call
  stays rejected and the model goes on. No permission is widened.
- The role settings could not be saved from the dashboard: the check knew only the env provider blocks, not the provider
  rows of the database, and refused the stored QA option `qa_agent` (the browser check also `smoke` and `project_apps`).
- A run on a routed provider (`strata@claude`, `strata@opencode`) did not get the flat price of its server.
- The board read the n8n Data Tables by the table ids of one install, so a new install had an empty or failing board. They
  are now found by name (`missions`, `hermes_config`, `Autonomous Agent Task State`, `Autonomous Agent Task Attempts`,
  `Autonomous Agent Live State`), also in `docs/board-role.sql`; the old ids remain only as the fallback.
- The README did not say how to create the three state tables and the board's own tables; example headers are added
  (`task_state.example.csv`, `task_attempts.example.csv`, `live_state.example.csv`).

## 2026-12-07 (1.7.000)

Added:
- One provider is one model server (address, key, models), and the engine is named where it is used: `<provider>@claude`,
  `@codex`, `@hermes`, `@opencode`; `@claude` and `@codex` alone use the engine's own sign-in. Accepted in `roles_json` and in
  the `provider` field of `POST /v1/runs`. A name without `@` behaves as before.
- `scripts/setup_env.py`: makes `.env` for an install and generates the keys that only have to be random (database passwords,
  secrets-store key, operator key, in a new `.env` the LiteLLM key); a set value is never changed, no value is printed.

Changed:
- The compose blocks `HERMESSTRATA`, `CODEXLOCAL`, `CODEXSUB` and the variable `AHAWR_STRATA_API_KEY` are removed: server keys
  are entered in the dashboard only. Migration of role settings that name those blocks: `CODEXSUB` → `@codex`,
  `CODEXLOCAL` → `<server>@codex`, `HERMESSTRATA` → `<server>@hermes`.
- The engine comparison (`scripts/engine_smoke/compare.py`) also counts steps (model replies) per run.
- The runner image installs the latest stable release of every engine: `scripts/engine_versions.py` (run by `setup_env.py`)
  writes the numbers into `.env` (Claude Code npm `stable`, Codex and OpenCode npm `latest`, the latest Hermes GitHub release),
  and an empty value means that channel at build time. Before: Hermes was pinned to `v2026.9.14` (0.21.3, now `v0.23.6`),
  Codex to `0.159.0` (now `0.174.0`), and the compose default of Claude Code was `2.1.325`. Hermes is installed on
  Python 3.14, which its 0.23 releases require (the 3.12 build failed on them).

Bugs fixed:
- The `mission_notice` guard of the dashboard read the last review from the ops store, which has no events: every
  "mission not completed" line failed the guard and its notice was not sent. Reviews now come from the board's event log,
  under the mission's `state_namespace`.

## 2026-12-07 (1.6.000)

Added:
- Sign-in of Claude Code and Codex from the dashboard instead of a key in `.env`: the card **Engine sign-in** on the Providers page
  runs `claude auth login` / `codex login --device-auth` in the runner container, shows the link and (Codex) the one-time code,
  takes the code the browser shows (Claude Code), and polls until the login is stored in the `claude-runner-home` volume.
  Routes `/v1/engine-login/<engine>` of the runner (operator key) behind the flag `AHAWR_ENGINE_LOGIN` (default off); one session
  per engine, at most 15 minutes, the pasted code is never stored or logged.
- `docs/env-setup.md` and `scripts/env_check.py`: which `.env` names a working install needs, per engine, and a check that prints
  names only.
- `scripts/engine_smoke/`: one small task (a failing test, a rename across files, a new function with a test, a UI change) run on every
  engine with `compare.py`; a hidden checker and a table of tool calls, tool errors, tokens and seconds per engine.

Bugs fixed (clean install):
- `.env.example` had no `N8N_PG_PASSWORD`, which the postgres service requires.
- The n8n volumes were fixed to `D:\n8n\data` and `D:\n8n\scripts`; they are now `./data` and `./scripts`.
- Codex and Hermes were not installed by default (`AHAWR_INSTALL_CODEX_CLI` and `AHAWR_INSTALL_HERMES` defaulted to false); all engines
  are in the image now.
- The volume `docker-live_strata-data` was `external`, so a host without Strata failed to start; it is created when missing.
- `ahawr-runner` had no `DASHBOARD_BOARD_PG_DSN` in the compose file, so providers added in the dashboard never reached it.
- `HERMESSTRATA` ran on the claude engine by default (its runs showed the Claude icon); Hermes is the default now, its gateway
  is on, the loopback key is made at start, and `HERMES_API_URL` is empty in `.env.example` (an unreachable external server made the
  Hermes icon show 401).
- Codex and Hermes runs showed empty token fields in the run list; totals are summed from the steps for every engine.
- The new look (`glass_modern`) and `runner_engines` are on by default (a fresh install showed the old look).

## 2026-12-07 (1.5.120)

Bugs fixed:
- OpenCode never compacted its context: the per-run `opencode.json` named no window for the model, so a Worker run grew to
  194K and 213K tokens on a 256K window with no compaction. The config now carries `limit.context` and `limit.output`,
  `compaction.reserved` (window minus the trigger of `context_probe.autocompact_trigger`, about 177K at 256K) and the runner's
  summary sections as `agent.compaction.prompt`; the window comes from the provider row (`context_tokens`), the same source as
  Claude Code. A provider without a stored window keeps the defaults of OpenCode (`cli_engine._compaction_plan`,
  `opencode_config.CompactionPlan`).
- `qa nightly` ran for over an hour and lost its result: the verdict file was written into the repository, which the QA
  container mounts read-only (`Read-only file system`). It is now written to the `qa-runs` volume, which the dashboard reads
  (`qa.NIGHTLY_VERDICT_PATH`).
- Data change (not code): `context_tokens` of the providers `opencodestrata` (none) and `strata` (131072) set to 262144, the
  window of the Strata container.

## 2026-12-07 (1.5.020)

- Code review before 2.0: `docs/code-review-2.0.md` (`.env` of 107 names split into about 15 that stay, secrets and tunables in the
  database, 4 dead and 3 duplicate names, 28 functions over 80 lines, repeated helpers, 23 dead-code candidates).
- Plan of the own workflow engine: `docs/flow-engine-plan.md` (10 node types in use, stages A to E, 30 missions, decisions D1 to D9).
- Roadmap: stages A to E of the way to 2.0.0 added. The settings missions A1 to A3 are queued (not part of this commit).

## 2026-12-07 (1.5.010)

- Run statistics are the same for every engine: an OpenCode run now stores its token totals (input, output,
  cache read, cache write) in the run details, summed from its steps, under the keys Claude Code uses. Before this
  `/v1/runs` showed null tokens for OpenCode runs. Reasoning tokens count inside the output tokens, as they do for
  Claude Code (`cli_engine._usage_of`, `opencode_events._usage_step`). Runs made before 1.5.010 keep null tokens.

## 2026-12-07 (1.5.000)

The release of everything built since 1.4.600 (the 2026-11-19 to 2026-12-06 entries below are its parts). This push adds the
following on top of them.

New functions:

- **OpenCode live token stream** (flag `opencode_live_stream`, `opencode_live.py`): thinking and text of an OpenCode run appear
  token by token, like Claude's. The engine starts an `opencode serve` of its own, attaches the run to it and maps
  `message.part.updated` / `message.part.delta` to the Claude-style live events; the events the attached client drops at
  session end are repaired from the stream (`PartLog`); a server that does not start leaves a notice and the old behaviour.
  Documented in `docs/opencode-engine.md`.
- **Mission `usage-stats-cube`** (queued, last): a separate reports database with its own tables, a cube-like view, saved views
  and XLSX export, a Reports tab; the DSN `AHAWR_REPORTS_DSN` is in `docker-compose.yml` and `.env.example`.
- **Free-only filter** of the Providers screen also accepts model ids that end with `-free` (`FREE_ID_SUFFIXES` in
  `board_providers_api.py`); `deepseek-v4.1-flash-free` of the `opencode` provider is the fallback of the Architect, Reviewer
  and QA roles.
- **Feature defaults**: 17 flags are on in `features_defaults.json` (`plan_no_truncate`, `adaptive_split`, `run_hygiene`,
  `event_schema_version`, `think_profiles`, `stats_popup`, `stats_engine_sampler`, `mission_dependencies`,
  `run_mission_from_card`, `queue_container`, `cli_engine_enabled`, `opencode_engine`, `opencode_blue_icon`,
  `qa_agent_model_resolution`, `run_task_list_panel`, `mission_export`, `opencode_live_stream`); `glass_modern`,
  `ops_tools` and `runner_engines` stay off. The pinned tests and fixtures follow (`ON_BY_DEFAULT`, `features_cases.json`,
  `features_pinned.json`, `board_features_pinned.json`, `features_constants_pinned.txt`); the table is in
  `ahawr-runner/docs/features-config.md`.

Fixed bugs:

- OpenCode speed: the header showed 11.7 tok/s while the steps showed 40-69, because prefill time was divided into the speed;
  decode time now counts from the first token (`opencode_events._timed`), and the dashboard total uses the decode share
  (`dashboard.html` `totals()`).
- The run task-list panel (`board_task_list.js`, `dashboard.html`): a panel dragged out of the window could not be dragged back;
  it did not come to the front on focus (its shell sat inside `#head`, whose `backdrop-filter` made it the containing block of
  fixed children, so the shell is now moved to `<body>`); it stayed translucent when in use; and the list jumped to the top
  on every repaint while scrolling. Tests: `board_task_list.test.js`, `panel_dom_stub.js`.
- The Projects view dropped missions without a project key (`groupByProject` in `board_view_projects.js`).
- The queue relaunched a failed mission with `retry_failed` every 5 minutes, and each run sent the same stored Worker report to
  the Reviewer again (8 Opus reviews of `ahawr-dashboard-compact-cards-navigation`, 2026-12-06). The retry is now spent after
  one launch: `queue_board.py spend-retry <mission>` clears the flag and `real_queue_board.sh` calls it when a board entry
  ends `failed`. (Operator scripts, not in Git; the live workflow resuming a failed task at the Reviewer of the stored report
  is still open, see the roadmap.)

- The Reviewer of a failed task ran again on the stored Worker report at every relaunch. `Persist Reviewer State` and
  `Prepare Workflow Failure Persistence` stored the reviewer run, session and status read BEFORE the review (an old run id,
  a blank status) instead of the finished review, so `Resume Reviewer?` saw an unfinished run each time. The live-workflow
  patch `data-tables/ops/reviewer_state_persist_patch.py` takes them from `Evaluate Reviewer` (same task index and attempt);
  `launch_mission.sh` applies it at the next mission launch (checked on a fresh export of the live workflow and with a stub
  run of the failure node).
- OpenCode Worker runs ended at the first use of a scratch path: `/tmp/opencode`, the directory OpenCode tells the model to
  use, was created by the image build as root and not writable, the model picked another `/tmp` path and OpenCode
  auto-rejected it (`external_directory`), which ended the run with a half-written report (T007 of
  `ahawr-dashboard-compact-cards-navigation`, three attempts). The `ahawr-runner/Dockerfile` makes it `1777`; the running
  container was fixed with `chmod`.

- The QA run failed before any check, so QA never showed in the runs: two scenarios of the mission export
  (`qa/scenarios/mission-export-click.yaml`, `mission-export-toolbar.yaml`) carried the tag `export`, which `qa_runner.TAGS`
  does not know, and the whole `qa run` ended with code 1 and no verdicts ("run printed no JSON verdicts"; the final QA of
  `ahawr-dashboard-control-runtime` on 2026-12-06 was reported `failed`). The tag is removed; all 78 scenarios load.
  Still open: QA runs only at the end of a mission, and a mission without a contract in `qa/contracts/` has no agent layer
  (`qa_agent layer skipped`); per-task QA is the unplanned mission `ahawr-qa-task-trajectory`.

Tests and tidy-up:

- Tests that assumed "off by default" assert the explicit off state (`stats_popup`, `mission_dependencies`); the
  stale assertions of three finished missions follow the code (`dashboard_hash.test.js` reads `Object.assign(S.filter, ...)`,
  `run_task_list.test.js` and `dashboard_task_list.test.js` read the `tl-row-head` markup, `board_mission_groups.test.js`
  checks only its own section of `glass.css`).
- Removed `tests/test_queue_launcher.py`, `tests/test_mission_lint.py` and `tests/test_all_patches_constants_roles.py`: they tested
  operator scripts that are no longer in `data-tables/ops`.
- The working tree was cleaned of backups and scratch files (`*_backup.*`, `AHAWR_Workflow_backup.json`, `.reg_group_run*.txt`,
  worker notes, diagnostics); `.claude/` is ignored.

Documentation:

- `README.md` rewritten: the Hermes-gateway era chapters (the Hermes-only workflow files, the TUI compression, installation
  against Hermes) are gone, the install steps, the configuration, the layout, the documentation index and the Russian summary
  describe the current stack. The kept material moved to `docs/design-notes.md` (constraints and workarounds,
  troubleshooting, principles) and `docs/runner-and-retrieval.md` (Claude Code in the runner, the local Worker model,
  retrieval). `ahawr-runner/README.md` has a current introduction.
- `ahawr-runner/docs/features-config.md` (the flag table), `docs/opencode-engine.md` and `ahawr-runner/docs/opencode-engine.md` (the live
  stream), `ahawr-runner/docs/task-list-panel.md` (the floating shell).
- `docs/roadmap.json` is the source of `ROADMAP.md`, `docs/roadmap.html` and the two blocks of the README (`scripts/make_roadmap.py`):
  the 1.5.000 phase was added, the OpenCode items moved out of "After 1.0.0".

Checks: `node --test tests/*.test.js` (see the commit message for the final counts); `pytest` on the flag tests
(`test_features_config.py`, `test_board_features_api.py`, `test_features_config_patch.py`) passes except
`test_features_defaults_missing_or_malformed_file_raises_with_reason`, which fails on Windows paths before and after this change.

## 2026-12-04 (1.5.000: the Glass Modern docs and the filter hash rules)

Task T053: documentation only — a new section 12 in `ahawr-runner/docs/board-design.md` and this
entry. No code, no version bump.

- Glass Modern system: the token file `ahawr-runner/src/ahawr_runner/glass.css` (988 lines, 13
  sections: theme-independent structure `:65`, light/auto base `:105`, auto dark `:169`, explicit
  dark `:231`, explicit light `:292`, accessibility scopes `:297`, forced colors `:344`, filter
  panel `:370`, mission groups `:594`, task list overlay `:676`, run page `:744`, Providers and
  Control `:855`, Guards `:963`) is served after `board.css` at `dashboard.html:441`.
- Filter panel semantics: `ahawr-runner/src/ahawr_runner/board_filters.js` reads the offered values
  from `GET /api/board/filter-options` (`:23`), OR inside one field and AND across fields
  (`runMatches:95`), and serializes the panel state into the URL hash with canonical field names
  (`filterToHash:136`, `parseFilterHash:151`); the one legacy alias `session` folds into
  `session_id` (`FILTER_FIELD_ALIASES:126`, `canonicalField:128`).
- Mission grouping: `GROUP_MODES` `dashboard.html:662`, `groupRunsByMission` `:677`, the
  "Unassigned" group last (`:901`), styled by the mission section `glass.css:594`.
- Task List fix: the counters paint a native `<progress class="tl-progress">` instead of the div
  with an inline `width: N%` (`board_task_list.js:209`), the head line appears in every panel state
  (`:186-187`), and the panel stays gated by `run_task_list_panel` (`features_defaults.json:50`).
- Export lineage: the resolver joins only on `mission_id`, `task_id`, `attempt`, `parent_run`,
  `architect_run` with the bounds `MAX_GRAPH_DEPTH = 64` and `MAX_REVIEWER_CHAIN_DEPTH = 64`
  (`mission_lineage.py:27-28`); the routes, schema, redaction and paging rules are section 11 of
  `ahawr-runner/docs/board-design.md:454-607`.

Checks: documentation only, no code touched: `git diff --check` (exit 0, no whitespace errors);
every quoted line number above was re-checked with `grep -n` against the working files.

## 2026-12-03 (1.5.000: the export lineage docs and the test coverage matrix)

Task T044: documentation only — the export-lineage section and the test coverage matrix in
`ahawr-runner/docs/dashboard-tab-registry.md`, and this entry. No code, no version bump: the
feature set this release carries bumps `1.4.600` → `1.5.000` (`pyproject.toml:7`, the version
line above).

- Unified dashboard: one shell, five panes — tab bar `dashboard.html:425`, Guards and Control
  appended at `dashboard.html:1651` and `:1743`, the single `TAB` variable at `:1585` and
  `setTab` at `:1587`, the hash as the tab state at `:1609`; the registry's tab table
  (`docs/dashboard-tab-registry.md:10-16`) is the single place that lists them.
- Filters: queue redraw guard `board_queue.js:154` `QUEUE_REDRAW_GUARD_LIMIT = 3` and
  `parseQueueHash` at `:158`; forward guard `dashboard.html:1913` `HASH_FORWARD_GUARD_LIMIT = 3`
  with its re-entry flag at `:1914`; mission grouping `GROUP_MODES` `dashboard.html:648`,
  `selectedCount` `:655`, `groupRunsByMission` `:663`.
- Task List: shell markup `dashboard.html:365`, CSS block `board.css:689-720` (panel at `:695`,
  sync dots `:710-717`, status chips `:720`); fetch and render in `board_task_list.js`
  (`fetchTaskList:87`, `rowHTML:124`, `headerHTML:178`, the bounded poll `schedulePoll:328`);
  gated by the `run_task_list_panel` flag (`features_defaults.json:50`).
- Export: `api.py:722` `GET /api/export/mission/{run_id}` (JSON, plus the `continuation` block)
  and `api.py:747` (Markdown); board entry points `board_api.py:2284` (GET) and `:2306` (POST),
  gated by `MISSION_EXPORT_FLAG` (`board_api.py:125`); schema, paging and redaction in
  `mission_export.py` (`SCHEMA_VERSION = 1` `:36`, `MAX_EVENT_PAGES = 200` `:38`,
  `EVENT_PAGE_DELAY_SECONDS = 0.5` `:39`, `SECRET_REDACTIONS` `:58-66`, cursor paging `:139-168`,
  events manifest `:355-386`, document assembly `:430-481`); the lineage layer in `export.py`
  (`build_lineage_mission_export:493-557`, Markdown render `:745-756` and `:759-789`); the join
  keys and depth bounds in `mission_lineage.py` (`resolve_mission_lineage:260-336`,
  `MAX_GRAPH_DEPTH = 64` `:27`).

Checks: `python -m pytest tests/test_export.py tests/test_mission_export.py
tests/test_mission_lineage.py -q --no-cov` (86 passed), `node --test
tests/board_mission_exports_stay.test.js` (1 pass, 0 fail), `python -m ruff check
src/ahawr_runner/export.py src/ahawr_runner/mission_export.py src/ahawr_runner/mission_lineage.py`
(All checks passed!), `python -m mypy` on the same three modules (no issues),
`git diff --check` (exit 0, no whitespace errors).

## 2026-12-03 (1.5.000: the panel head line, its sync word, and the glass panel surface)

Task T036: the compact floating Task List panel markup and its Glass Modern styling, no version bump
(the panel still ships only behind the `run_task_list_panel` flag, which stays off by default).

- `ahawr-runner/src/ahawr_runner/board_task_list.js:159-166`: `SYNC_KEYS` and `syncHTML` paint one
  short sync word per payload state (`Synced`, `Syncing…`, `No task source`, `Sync failed`), with a
  dot whose colour comes from the state class; an unknown state falls back to the ready word.
- `ahawr-runner/src/ahawr_runner/board_task_list.js:186-187`: one `<div class="tl-head">` head line
  (the `<h2 class="tl-panel-title">Task list</h2>` title plus the tools: sync word, fold, close) is
  emitted in every state, so the panel is titled, foldable and dismissable before any rows exist.
- `ahawr-runner/src/ahawr_runner/board_task_list.js:209`: the counters now fill a native
  `<progress class="tl-progress" value="…" max="…" aria-label="Task progress">` instead of a div with
  an inline `width: N%`, which is the last inline style in the panel markup
  (`grep -c 'style="' board_task_list.js`: 1 before, 0 after).
- `ahawr-runner/src/ahawr_runner/board.css:695-717, 742-745`: the panel takes the glass surface, ink,
  border and radius tokens and the head/sync rules; `.tl-progressfill` is gone and the native bar is
  styled through `appearance: none` plus the `::-webkit-progress-*` / `::-moz-progress-bar` pseudo
  elements. The floating placement (`:764`) and the mobile block (`:780`) keep their old geometry.
- `ahawr-runner/src/ahawr_runner/dashboard.html:365-436`: the mirrored panel rules take the same glass
  tokens with the old values as fallbacks, so the dashboard page still renders correctly without
  `board.css`.
- New keys `run_task_list_title`, `run_task_list_sync_ready`, `run_task_list_sync_loading`,
  `run_task_list_sync_unsupported`, `run_task_list_sync_error` in `board_i18n_en.json`,
  `board_i18n_ru.json` and `BUNDLED_EN` of `board_i18n.js`.
- `ahawr-runner/tests/board_task_list.test.js` (36 checks, 30 before): new pins for "no inline
  `style=`/`onclick=`/inline `<script>` in the marker block", the head line emitted exactly once per
  paint, the sync key parity in all three tables, and the native progress markup with its CSS and
  mirror selectors.
- `ahawr-runner/qa/scenarios/run_task_list_states.yaml`: the title, the ready sync word and the
  completion line are pinned as served i18n key values (the panel cannot be painted in the QA stack
  without a run), and the empty page now asserts the head texts are absent.

Checks: `node --test ahawr-runner/tests/board_task_list.test.js` (36 pass, 0 fail),
`node --test ahawr-runner/tests/run_task_list.test.js` (64 pass, 0 fail),
`node --test ahawr-runner/tests/dashboard_task_list.test.js` (pass after three stale literal pins were
matched to the current source), `node --test ahawr-runner/tests/board_i18n.test.js` and
`node --test ahawr-runner/tests/board_i18n_ui.test.js` (pass), `git diff --check` clean.

Task T022: one set behind the rows and the totals of `GET /api/board/runs/{run_id}/task-list`, no version bump.

- `ahawr-runner/src/ahawr_runner/board_api.py:1805`: `"tasks"` is now
  `[entity.model_dump() for entity in entities]`, the output of `_panel_task_entities`
  (`board_api.py:1744-1762`), instead of one flat row per provider event — a task id reported
  by two events reaches the rows and the counters once (`docs/task-list-panel.md` section 2).
  The docstring at `board_api.py:1763-1771` states the rule; `completed_count` and `total_count`
  (`board_api.py:1801-1808`) already counted that set.
- The states of a failed read and of an engine with no task source were already distinguishable
  by the `state` key (`board_api.py:1782-1792`); the new tests pin that they carry no rows and no
  totals, so an empty success cannot hide an unreadable log.
- New `ahawr-runner/tests/test_task_api.py` (5 tests): the dedup fixture replayed twice lists four
  task ids and not eight rows; a task id named twice gives two entity rows and not four; the ready
  payload equals `_panel_task_entities` row for row; a failed read answers `state: "error"`;
  `hermes` answers `state: "unsupported"`.
- `ahawr-runner/tests/test_board_api.py:3202-3267`: the two characterization tests of the old
  raw-row payload are re-pinned to the entity rows (confirmed tasks first, unknown id-less rows
  counted only in the total).

Checks: `pytest tests/test_task_api.py -q --no-cov` (5 passed), `pytest tests/test_board_api.py -k TestRunTaskListPanel` (23 passed),
`pytest tests/test_task_list.py tests/test_task_list_adapters.py` (91 passed), `node --test tests/board_task_list.test.js` (28 passed),
`ruff check` clean on `board_api.py`, `test_board_api.py`, `test_task_api.py`; mypy counts for the touched files unchanged (16 and 184).

## 2026-12-03 (1.5.000: the panel paints the route's entities, it folds them no more)

Task T023: the renderer consumes the canonical payload rows, no version bump.

- `ahawr-runner/src/ahawr_runner/board_task_list.js`: the renderer-side fold `uniqueRows`
  (the old `:98-107`) is gone; `rowsHTML` `:191` maps `p.tasks` entity by entity (`:195`) and
  `hasRecords` `:99` counts that array. The visible `X of Y completed` line is filled from
  the payload counters alone (`headerHTML` `:158-187`, fill at `:182-183`), so painted rows and totals
  can no longer disagree — the text the QA scenario T043 reads.
- Tests: `board_task_list.test.js` now feeds the route's folded entities in `tasks` (the
  payload shape of T022), pins that no `uniqueRows`/`byTaskId` fold remains in the script,
  and pins three rows for three entities with `1 of 3 completed · 33%` from the counters;
  `dashboard_task_list.test.js` re-pins the two checks that demanded the fold;
  `run_task_list.test.js` feeds the one-entity-per-task payloads the route now builds.
- `ahawr-runner/docs/dashboard-tab-registry.md:180`: render step 7 drops "dedups the rows
  once more" and points to the new line numbers.

Checks: `node --test tests/board_task_list.test.js` (30 passed, 0 failed),
`node --test tests/run_task_list.test.js` (64 passed, 0 failed),
`node --test tests/dashboard_task_list.test.js` (all wiring checks ok).

## 2026-12-02 (1.5.000: the docs of the mission export, its routes, its button and the flag that gates them)

Task T048: documentation only — the new section 11 of `ahawr-runner/docs/board-design.md`, the
export-contract section of `ahawr-runner/docs/qa-agent.md`, this entry. No code, no version bump.

- Part 3 mounted the mission export routes: `GET /api/export/mission/{run_id}` and
  `GET /api/export/mission/{run_id}/markdown` (`ahawr-runner/src/ahawr_runner/api.py:701,726`),
  `GET` and `POST /api/board/missions/{mission_id}/export` (`board_api.py:2283,2305`). All four are
  gated per mission by the `mission_export` flag (`board_api.py:125`) and answer the 404 of "a path
  nothing mounted" when the flag is off (`board_api.py:460-464`), so with the flag off the board
  behaves byte-for-byte as before the routes.
- The new UI action: the "Export full mission" button `id="run-export-mission"` in the run head
  (`dashboard.html:1321`), reached by the `#head` listener (`dashboard.html:1109-1113`) and issuing
  exactly one GET (`dashboard.html:1152-1157`). The label key `run_export_mission_label` is in
  `board_i18n_en.json:176`, `board_i18n_ru.json:176` and `BUNDLED_EN` of `board_i18n.js:834-835`.
- What the document is: `build_mission_export` (`mission_export.py:430-439`) writes
  `schema_version` (`SCHEMA_VERSION = 1`, `:36`), `mission_root`, `plan`, `runs`,
  `unresolved_runs`, `events_manifest`, `completeness` (`:470-480`); the run-keyed routes add
  `continuation` on top (`api.py:414-422`). The join keys are the refs the dispatcher stores with the
  run (`mission_id`, `task_id`, `attempt`, `parent_run`, `architect_run`, `runs.py:227,230,232`),
  never a session, a provider, a cwd or a title (`mission_lineage.py:3-8`).
- Redaction happens before the builder reads a payload: seven patterns of `SECRET_REDACTIONS`
  (`mission_export.py:58-66`) replace the secret part with `[REDACTED]` (`provider_secrets.py:23`),
  counted per run and in total.
- Paging: `run_page` (`mission_export.py:139-168`) orders newest first and continues by the
  `created_at|run_id` cursor instead of cutting a long history; `read_event_pages` stops at the end
  of a stream, at `MAX_EVENT_PAGES = 200` (`:38`) or at a failed page, and each stop is named in the
  manifest's reason.
- Backward compatibility: `GET /api/runs/{run_id}/export` and `GET /api/sessions/{session_id}/export`
  keep their URLs and shapes (`dashboard.py:659-664,666-671`); the run head keeps its single-run
  label and its two links (`dashboard.html:1319`) beside the new button.
- Open discrepancy, not decided here: `features_defaults.json:53-55` of the working copy carries
  `"mission_export": {"enabled": true}` (git HEAD has no such key), while
  `docs/dashboard-tab-registry.md:175` and `tests/test_board_api.py:3567,3691-3699` record it as
  off; `python -m pytest tests/test_board_api.py -k test_shipped_default_is_off -q --no-cov` fails
  with `assert 200 == 404` at `tests/test_board_api.py:3699`.

## 2026-12-01 (1.5.000: the filter hash reloads the queue view, and both hashchange handlers name their loop guard)

Task T018: the filter/grouping hash round trip in `ahawr-runner/src/ahawr_runner/board_queue.js` and the
forward handler of `ahawr-runner/src/ahawr_runner/dashboard.html`, no version bump.

- The queue side of the hash: `parseQueueHash` (`board_queue.js:158-176`) reads the filter fields the
  queue can answer on, `QUEUE_FILTER_FIELDS` (`:149`, `mission` only), and returns no filter for
  `#board`, `#board/<id>`, `#board/<id>/<task>` and garbage; the runs fields (`status`, `role`,
  `provider`, `model`, `cwd`), the `group=` mode and `from=` stay out of the queue filter. shortcut:
  this parse mirrors `dashboard.html`'s `parseFilter`; upgrade when a shared parser module
  (`board_logic.js`) exists, so the two copies cannot drift.
- `renderQueue(data, filter = null)` (`board_queue.js:183`) and `render(data, filter = null)` (`:216`)
  draw only the missions the `mission` values name; with no filter the markup is byte-for-byte the old
  one (pinned by `BQ.renderQueue(data, null) === html`). `BoardQueue` caches the loaded data in
  `lastQueueData` and re-renders with the same filter (`:252-276`).
- `onQueueHashChange` (`board_queue.js:288-295`) redraws the queue for a forwarded filter hash and
  `stopPropagation()` before `board.js`'s `route()` reports it as an unrecognized hash; `#board...`
  hashes still reach `route()`. The guard constant `QUEUE_REDRAW_GUARD_LIMIT` (`:154`) bounds redraws of
  one identical hash through `queueRedrawAllowed` (`:299-308`).
- The shell's forward: `HASH_FORWARD_GUARD_LIMIT` (`dashboard.html:1822`) plus the re-entry flag
  `forwarding` (`:1823`, `:1829`, cleared in the `finally` at `:1840`) and the `forwardAttempts` counter
  (`:1825`, bounded at `:1833`, raised at `:1836`), next to the existing
  `view.location.hash !== location.hash` compare.
- Tests: `tests/board_queue.test.js:131-162` (documented hash, repeated values, board paths, percent
  escapes, the filtered markup, the guard sequence `true,true,true,false,false`);
  `tests/dashboard_hash.test.js:555-611` (the written hash reloads to the same chips, grouping and run;
  the load path rehydrates `S.filter`, `S.group` and `BACK`; the deep link and the back target survive a
  reload; the forward handler names its guard).

## 2026-12-01 (1.5.000: the runs filter counts its selected chips and the list groups by mission)

Task T017: the filter UI of the run list in `ahawr-runner/src/ahawr_runner/dashboard.html`, no version
bump.

- The tag row prints the active count before the chips: `selectedCount` (`dashboard.html:634`) totals
  the values of every field and `renderTags` (`dashboard.html:1022`) paints
  `<span class="tag selcount">N selected</span>` (`dashboard.html:1027`) ahead of the per-value chips,
  so the per-value `✕` (`dashboard.html:1036`) and the "clear all" button (`dashboard.html:1039`) stay
  contiguous in the text the QA scenarios of T043 read. The count chip is not a removable chip: it
  carries no `data-field`.
- The grouping toggle: `#grouprow` (`dashboard.html:432`) holds one button per mode of `GROUP_MODES`
  (`recent`, `mission`), painted by `renderGroupRow` (`dashboard.html:874-883`) with `aria-pressed`,
  and a `mission map unavailable` note while the board store answers 503. The mode travels in the hash
  as `group=mission` only when it differs from `recent` (`writeUrl`, `dashboard.html:763-765`), is read
  back by `parseRunsHash` (`dashboard.html:669`) and never reaches the run filter or the query.
- Mission grouping: `groupRunsByMission` (`dashboard.html:642-660`) keys the groups by the canonical
  `mission_id`, keeps the newest-first order inside each group, and puts the runs with no mission in
  the last group, labelled `Unassigned`. The run-to-mission map comes from the live states of the
  missions (`loadMissionMap`, `dashboard.html:888-912`); shortcut: only the run ids a live state still
  names get a mission, the older runs of a mission show under `Unassigned`; upgrade when a run record
  carries `mission_id`. The two reads are bounded by `MISSION_MAP_TTL_MS` (60 s,
  `dashboard.html:887`).
- i18n: `dashboard.filter.selected`, `dashboard.group.recent`, `dashboard.group.mission`,
  `dashboard.group.unassigned` in `board_i18n_en.json`, `board_i18n_ru.json` (line 58) and
  `BUNDLED_EN` of `board_i18n.js` (`:694-697`).
- Tests: `tests/dashboard_hash.test.js` now pins the count chip and its change on removal (`:506-516`),
  the mode round trip through the hash (`:518-548`), mission_id keying with the orphan group last
  (`:550-564`) and the toggle markup (`:566-575`); the four hash-shape asserts expect `group: "recent"`.

## 2026-11-30 (1.5.000: status normalization reads one confirmed mapping table)

Task T016: confirmed status normalization in `ahawr-runner/src/ahawr_runner/task_list.py`, no version
bump.

- One named constant replaces the scattered literals: `_CONFIRMED_STATUS_BY_RAW` (`task_list.py:55-63`)
  holds every raw provider word and the engines whose own fixture or tool schema confirms it, in place
  of the four per-provider dicts, the engine-spelling table and the derived merged table. `success`
  reaches `completed` only for `cli` and `opencode` (the OpenCode ToolPart state, `opencode_events.py:59`);
  `canceled` is the US spelling providers also write; no entry names `done`, `closed`, `finished`,
  `resolved`, `archived`, `parked`, `interrupted`, `failed` or `error`.
- `normalize_status` (`task_list.py:121-138`) looks the trimmed, lowercased word up in that constant:
  a word with no entry is `unknown`, and so is a word the entry does not name for the row's engine, with
  `_PANEL_ENGINES` (`task_list.py:70-72`) naming the six engine spellings the mapping is keyed by. A row
  with no engine key or an engine the panel does not know falls back to every confirmed word.
- An unconfirmed value is visible in the payload rather than dropped: `raw_status` keeps the provider's
  word even when `status` is `unknown` (`task_list.py:177-178`), and `completed_count` counts entities
  whose canonical status is `completed` (`board_api.py:1706-1707`), so no `cancelled`, `blocked`,
  `failed` or unconfirmed `closed`/`finished` row lands in it.
- Tests: `test_confirmed_mapping_is_one_named_constant_with_no_unconfirmed_word`
  (`tests/test_task_list.py:53-79`) and `test_unconfirmed_status_stays_visible_in_the_row_and_not_dropped`
  (`:82-92`); `tests/test_task_list_adapters.py` docstrings now name the constant instead of a
  per-provider table.

## 2026-11-30 (1.5.000: the Claude task adapter folds create, result and update into one row)

Task T013: task correlation in `ahawr-runner/src/ahawr_runner/task_list_adapters.py`, no version bump.

- The confirmed Claude tool-result line `Task #<id> created successfully: <subject>` is read for the
  task id only (`_confirmed_task_records`, `task_list_adapters.py:164`; regex `_TASK_ID_CONFIRMATION_RE`
  `:70`; bound `_PROSE_SCAN_MAX_CHARS` 200 characters `:73`): the row the tool call opened is re-keyed to
  that id, so a later `TaskUpdate` carrying a different call id folds into the same row. The subject and
  any status-like word on the line are ignored, so prose still supplies no status.
- A line that confirms no id leaves the row on the tool-call key: `task_id` null, `status` `unknown`
  (the rule of `docs/task-list-panel.md` section 1, documented in the comment at
  `task_list_adapters.py:370-373`).
- Re-processing one stream answers the same rows: a tool call read twice folds into the row it already
  opened (`opened` map in `_merge_record`, `task_list_adapters.py:214`, `:232-236`, `:251`).
- Tests: `tests/test_task_list_adapters.py:73-179` pin the confirmed shape, the create/result/update
  merge, the no-status case, the unknown-id row and the duplicate-delivery idempotency.
- Malformed and truncated artifacts answer with a reason, not with rows: a payload that looks like JSON
  but stops mid-structure raises `ValueError("truncated task-list payload: …")`
  (`task_list_adapters.py:179-182`, the shape check `_JSON_SHAPED_PREFIX` `:82`), a Claude transcript
  line cut mid-JSON raises `Claude transcript <path>: line <N> is not valid JSON` (`:448-450`), and cut
  Codex plan entries raise `truncated Codex plan entries` (`:509-511`). The panel route maps the raise to
  the `error` state with the reason (`board_api.py:1683`), never to an empty list.
- Cancelled and deleted tasks keep a row instead of vanishing: the gateway verbs `task.cancelled` and
  `task.deleted` are task event names (`task_list_adapters.py:109-110`), and where the record carries no
  status word the verb states it (`_HERMES_VERB_STATUS_WORDS` `:121`, `_hermes_event_status_word`
  `:628-636`). `cancelled`, `canceled` and `deleted` are already confirmed statuses in
  `_CONFIRMED_STATUS_BY_RAW` (`task_list.py:55-64`), so the counters skip them
  (`_PANEL_UNCOUNTED_STATUSES`, `board_api.py:1592`) while the card still shows the task. Dependencies,
  owner and a blocked reason of the record survive as provider data (`provider_fields`,
  `task_list.py:119`).
- Event kinds the adapter does not read are skipped with a logged reason through
  `log = logging.getLogger(__name__)` (`task_list_adapters.py:55`): not-an-object `:384`, `:566`, `:703`,
  `:752`; no task record `:389`, `:590`, `:708`, `:765`; a tool that is not a task tool `:399`, `:668`.
- Tests for this part: `tests/test_task_list_adapters.py:616`, `:627`, `:645`, `:683`, `:798`, `:811`,
  `:1072`, `:1098`, `:1284`. The fixtures gained a cancelled Claude task (`T7`, with its dependency and
  owner) and a deleted Hermes task (`H8`), so `tests/test_task_list.py:619-650` pins the nine Hermes rows
  and the eight counted entities, and `tests/test_board_api.py:3330` pins the error state on a truncated
  tail.

## 2026-11-29 (1.5.000: an OpenCode run is dispatched by the cli engine with its own per-run config)

Task T035: the OpenCode engine change — dispatch, gates, provider reuse, per-run config cleanup — no version
bump (`pyproject.toml` and `api.py` stay where they are).

- Dispatch: `_run_engine` (`runs.py:431-466`) resolves the engine from the template row the provider rides and
  checks it against the registry: an unregistered engine is refused with `engine_not_registered`
  (`runs.py:454`, `:462`), a closed gate with `engine_disabled` (`runs.py:466`), never with a silent claude
  re-bind; the run executes through `CliEngine.execute` (`runs.py:660`, `cli_engine.py:145`) and stops through
  `CliEngine.cancel` (`cli_engine.py:275`): SIGTERM, the grace period, then the group kill bounded by
  `KILL_WAIT_SECONDS = 3` (`cli_engine.py:76`).
- Gates: `cli_engine_enabled` and `opencode_engine` ship off (`features_defaults.json:38`, `:41`);
  `require_engine_gate` (`cli_engine_spec.py:78`) refuses a closed gate naming the flag, and the OpenCode gate
  opens only when its own flag and the cli engine it rides on are both on (`cli_engine_spec.py:68`, `:73`);
  the `opencode` and `opencodestrata` template rows are offered only while the flag is on
  (`provider_registry.py:74-80`); the truth table of the two gates is documented in
  `ahawr-runner/docs/opencode-cli.md`.
- Provider reuse: OpenCode runs on the existing provider rows, the engine identity comes from the template row
  (`provider_registry.py:36-42`), no new provider record and no new column are added.
- Per-run config cleanup: each run builds its own `opencode.json` in a directory keyed by the run id
  (`opencode_config.py:31`, file mode `0600` at `:22`) before the first command (`cli_engine.py:440`) and
  points the child at it with `OPENCODE_CONFIG` (`cli_engine.py:64`); the API key reaches the child only as
  the name of the variable that holds it (`opencode_config.py:62`), the logged command line carries
  `REDACTED_VALUE` placeholders (`cli_engine.py:67`, `:450`); the directory is removed in the engine's
  `finally` on every exit path and is safe to call twice (`cli_engine.py:268-273`,
  `cleanup_opencode_config` at `opencode_config.py:77`).
- Pin: the runner image installs OpenCode only when built with `--build-arg OPENCODE_VERSION=1.19.6`
  (`ahawr-runner/Dockerfile:20`, the conditional install at `:38`); the rebuild is an operator step through
  `POST /v1/host-actions` (`ahawr-runner/docs/opencode-engine.md`).
- Version: `ahawr-runner/pyproject.toml` and `api.py` are not changed; the release bump stays the operator's
  step.

## 2026-11-29 (1.5.000: cooldown событий, пакетный endpoint для run-ids, счётчики и лимиты пути статистики)

Задача T026: cooldown для событий, пакетный endpoint, счётчики и лимиты пути статистики, без повышения
версии (`pyproject.toml` и `api.py` остаются как есть).

- **Cooldown событий.** `EVENT_COOLDOWN_SECONDS = 4.0` (`remote_manager.py:46`): внутри этого окна тёплый
  кэш событий активной run отвечает без HTTP; значение зажато между `EVENT_COOLDOWN_MIN_SECONDS = 1.0`
  и `EVENT_COOLDOWN_MAX_SECONDS = 60.0` (`remote_manager.py:47-48`, зажим `:279-280`).
- **Пакетный endpoint.** `POST /v1/runs/batch` монтируется только при включённом флаге (`api.py:537-538`);
  гейт `run_stats_batch` по умолчанию выключен (`Settings.run_stats_batch: bool = False` — `config.py:860`,
  и из environment-ключа `RUN_STATS_BATCH_ENV` (`config.py:692-698`): при выключенном флаге маршрут не
  монтируется вовсе, а статистика читает каждую run по одной, ровно как раньше (`mission_stats.py:107-127`).
- **Лимиты.** Тело пакетного вызова — не более `BATCH_ROUTE_IDS_MAX = 200` id (`api.py:65`, `BatchRunBody`
  `api.py:132-138`), большее отсекается на валидации, не обрезается; dashboard отправляет куски по
  200 id (`BATCH_CHUNK_IDS_MAX = 200`, `remote_manager.py:50`); slice на стороне runner — не более
  `BATCH_RUN_IDS_MAX = 2000` id, большее даёт `too_many_ids` 400 (`runs.py:64`, проверка `:1275-1277`);
  ответ 404 кэшируется на
  `NOT_FOUND_TTL_SECONDS = 10.0` (`remote_manager.py:43`).
- **Счётчики.** `_stats_diagnostics` (`mission_stats.py:21-29`, accessor `stats_diagnostics()` `:32-34`):
  ключи `stats_snapshots`, `stats_ids_requested`, `stats_slices`, `stats_max_slice_ids`, `stats_missing_ids`,
  `stats_event_reads`; счётчики менеджера `DIAGNOSTIC_KEYS` (`remote_manager.py:54-63`): `batch_calls`,
  `batch_ids_posted`, `batch_cache_hits`, `batch_negative_skips`, `batch_missing_ids`, `batch_max_ids`,
  `event_fetches`, `event_refresh_skips`, `event_status_rechecks`. Это только счётчики, без run-ид,
  промптов и секретов: снимок не может расти от числа runs.
- Версия: `ahawr-runner/pyproject.toml` и `api.py` не изменены; повышение версии остаётся шагом оператора.

## 2026-11-29 (1.5.000: the mission and task stats read one shared snapshot and answer from caches)

Task T027: the statistics and caching work, no version bump (`pyproject.toml` and `api.py` stay
where they are).

- One `StatsSnapshot` per mission card (`mission_stats.py:45-60`): the linked run ids are expanded
  once (the worker sessions' compaction runs added), every run record and event log read once, and
  `token_totals` and `stats_for_runs` take it as a parameter (`mission_stats.py:64-69, 87-94`)
  instead of each building its own: the two figure helpers without a snapshot made 14 `get_run`
  and 8 event reads, with the shared snapshot they make none.
- The card route builds the card once (`board_stats.py:318`) and stores it in `_STATS_CACHE`
  (`board_stats.py:396`) stamped together with the `_SUMMARY_CACHE` figures, so both expire in one
  window (`SUMMARY_TTL_LIVE = 15.0` while the mission runs, `SUMMARY_TTL_FINISHED = 21600.0` once
  finished, `board_stats.py:386-387`); whichever route fills first answers the other
  (`board_api.py:2490-2521`) and the figures come from `_figures_from_card` (`board_stats.py:399-415`)
  derived from that card with no reads.
- `_TASK_STATS_CACHE` keyed by `(mission_id, task_key)` (`board_api.py:113`):
  `TASK_STATS_TTL_ACTIVE_SECONDS = 15.0`, `TASK_STATS_TTL_FINISHED_SECONDS = 21600.0`
  (`board_api.py:115-117`); every put is under `_TASK_STATS_LOCK` and prunes to
  `TASK_STATS_CACHE_MAX_ENTRIES = 300` (expired entries first, then the oldest)
  (`board_api.py:120-144`). The project figures have their own `_PROJECT_STATS_CACHE`
  (`board_api.py:892`).
- `task_stats` reads the task event rows once and feeds the same snapshot to the per-attempt times
  (`board_stats.py:532-547`); `_run_seconds` and `_thinking_split` consume the records the caller
  already loaded (`board_stats.py:79, 116-118`).
- The fetch counts are pinned by tests: the `_counted_fetches` helper (`test_board_stats.py:155`)
  and `test_the_card_reads_each_run_and_event_log_once` (`:347`),
  `test_the_shared_snapshot_stops_the_figures_from_refetching` (`:375`),
  `test_task_stats_fetches_the_runs_through_the_snapshot` (`:755`),
  `test_the_task_figures_fetch_each_run_and_event_log_once` (`:795`); in `test_mission_stats.py`,
  `test_snapshot_expands_and_reads_each_run_once` (`:563`) and
  `test_snapshot_matches_the_no_snapshot_call` (`:600`).
- New doc `ahawr-runner/docs/runner-stats-performance.md`: the request flow, every cache key, TTL
  and bound (`CACHE_RUNS = 400`, `SESSION_LIST_TTL_SECONDS = 10.0`, `NOT_FOUND_TTL_SECONDS = 10.0`,
  the event cursor and the `STATUS_RECHECK_SECONDS = 60.0` status re-check), the invalidation rules
  and the before/after request counts, each one an assertion that ran.
- Version: `ahawr-runner/pyproject.toml` and `api.py` are not changed (outside the files of this
  task); the rule for new functions (middle number rises) gives `1.5.000` → `1.6.000` as the next
  heading number, the bump being the operator's step.

## 2026-11-27 (1.5.000: the run task-list panel documented in task-list-panel.md)

Task T039: documentation of the shipped panel, no version bump (`pyproject.toml` and `api.py` stay
where they are).

- The panel is gated by the default-off flag `run_task_list_panel` (`config.py:66`): the runner
  config default is `run_task_list_panel: bool = False` (`config.py:794`) and
  `CLAUDE_RUNNER_RUN_TASK_LIST_PANEL` defaults false (`config.py:968`), so the task tools
  `TaskCreate`, `TaskGet`, `TaskList`, `TaskUpdate` (`config.py:68-73`) reach a run only when the flag
  is on. The board reads the same key from `features_json` merged over `features_defaults.json`
  (`features_config.py:120-130`), which ships `"run_task_list_panel": {"enabled": true}`
  (`features_defaults.json:50`) so a board turns it on from its own settings. With the flag off the
  dashboard strips the panel markup block (`dashboard.py:142-145`, applied at `dashboard.py:326`),
  `GET /api/board/runs/{run_id}/task-list` answers 404 as if it were not mounted
  (`board_api.py:2552`, the check at `2563-2564`), and the page and the views answer byte-for-byte as
  before.
- Supported engines: claude reads its own task-tool events and session transcript; `codex`, `hermes`
  and `cli` have adapters (`_PANEL_ADAPTERS`, `board_api.py:1533`, aliases in `:1542`). Codex yields
  rows only when a plan item with entries is confirmed, hermes reports no per-task rows and OpenCode
  has no confirmed task event type (`_OPENCODE_TASK_EVENT_TYPES` empty,
  `task_list_adapters.py:90-98`): those engines are declared **unsupported** rather than guessed.
- The panel is in one of five states - `loading`, `empty`, `unsupported`, `error`, `ready` - decided
  in the precedence order error > unsupported > empty (`_run_task_list_payload`,
  `board_api.py:1602-1644`), each with its own text. A raw provider status the mapping table does not
  name is `unknown` and is never mapped to `completed` (`task_list.py:55-63`, the constant
  `_CONFIRMED_STATUS_BY_RAW`); `cancelled` and
  `deleted` count in neither the progress nor the total (`_PANEL_UNCOUNTED_STATUSES`,
  `board_api.py:1549`).
- The data is read-only and never part of the run: the route reads the run row and the event log and
  writes nothing (`board_api.py:1581-1644`), no run-completion path consults it, and a run that
  finishes empty, unsupported or with a failed read is still a finished run. A finished run is
  answered from the payload saved at its first read (`_PANEL_FINAL_CACHE`,
  `PANEL_FINAL_CACHE_MAX_RUNS` 400, `board_api.py:1562`, cleared whole at `2590-2593`).
- Bounds the docs now name: `POLL_SECONDS` 3 s and `MAX_POLLS` 60 polls (`board_task_list.js:13-14`),
  one poll timer cleared when the panel closes (`:188-202`), live rows riding the dashboard's own
  run-poll cycle rather than a timer of the panel, titles clipped like event text
  (`MAX_TEXT` 20 000, `events.py:24`).
- Task T015, one row per task: the panel prints the deduped entities (`uniqueRows`,
  `board_task_list.js:80-89`, the same last-wins rule as `_panel_task_entities`,
  `board_api.py:1645-1661`) numbered `Task N`, with the `✓` marker and the `tl-completed` class only
  for status `completed`, and the header `X of Y completed · N%` filled from the payload counters
  (`progressPercent`, `board_task_list.js:100-105`). The panel surfaces itself once per run selection
  when the flag is on and the payload carries rows (`autoShow`, `:287-293`); a panel the operator
  closed for that run stays closed (`closePanel`, `:196`).

## 2026-11-24 (1.5.000: the engine-registry contract documented in board-ops.md)

Task T019: documentation only, no behaviour changes.

- `ahawr-runner/docs/board-ops.md` "Engine registry (Runner-owned)" names the exact route the
  dashboard reads (`GET /v1/providers` through the `RunnerSource` built in `dashboard.py:193-194`,
  with the runner's `Authorization: Bearer <runner_api_key>` header, `sources.py:107`, validated in
  `authorize`, `api.py:386-391`), states that the browser never receives the route or the key, and
  carries the TTL cache (`ENGINES_CACHE_TTL_SECONDS` = 10 s, `_runner_engines` `board_providers_api.py:541-558`,
  uncached save `_save_engines` `:561-574`) and the bounded-retry 503 contract with the stable field
  `engine_registry_error` (`_on_engine_registry_error` `:577-593`). Stale line refs of the section
  (`api.py:519-527`, `board_providers_api.py:485-526/529-546/549-562`) are updated to the current lines.

## 2026-11-24 (1.5.000: the QA agent names the provider and model of its role)

- The QA agent run names the provider and model of the resolved `qa_agent` role: `_agent_config`
  (`qa_agent_run.py:98-134`) reads `provider`, `model` and `model_spec` from
  `GET /v1/qa/agent-fallbacks?mission_id=...` and `run_agent` (`:73-83`) puts them in the
  `POST /v1/runs` body instead of leaving them to the runner's implicit role resolution or
  `default_model`; the fallback retries (`:87-92`) name provider and model too.
- A missing or invalid QA config raises the controlled `QaAgentConfigError` (`qa_agent_run.py:38-41`),
  raised by `_agent_config` (`:104-123`) for a failed config request, an answer that is not an object,
  an empty provider or model, or a model spec not written as `provider/model`; `run_agent` catches it
  (`:74-76`) and returns `failed` with that reason before any POST, so no default model is used.
- A fallback spec in that list that is not written as `provider/model` is dropped from the retry chain
  (`qa_agent_run.py:205-216`, logged as a warning), so no retry is ever started with an empty provider.
- The runner answers that config on the mission-aware endpoint `GET /v1/qa/agent-fallbacks?mission_id=...` (`api.py:650-654`), resolving the `qa_agent` role of that mission through `qa_agent_config` (`roles_config.py:468`); `_qa_agent_role_answer` (`api.py:242-256`) returns empty `provider`/`model`/`model_spec`/`fallbacks` when the board config is missing or invalid instead of raising.

## 2026-11-23 (1.5.000: the provider save resolves the engine through the runner)

Task T009: the engine of a provider `POST`/`PUT` is decided by the runner, not by the registry of the app that hosts the board.

- The runner answers its own registry: `GET /v1/providers` and `POST /v1/providers/reload` return
  `providers` plus `engines: sorted(registered_engine_names())` (`api.py:519-526`, `:536-541`), so the form's engine
  select and the save check read one list; with `claude_engine_enabled` off the runner lists no `claude`
  (`tests/test_api_providers.py:173-181`).
- Save path: `_without_engine` (`board_providers_api.py:565`) calls `_save_engines` (`:549`), which fetches
  `GET /v1/providers` fresh with no TTL cache, so an engine the runner dropped inside `ENGINES_CACHE_TTL_SECONDS`
  (`:74`) is refused rather than accepted from the listing cache `_runner_engines` (`:529`) keeps. An engine the
  runner does not list is a 400 naming the field and the names it has; a runner that fails after its bounded tries,
  or a board with no `app.state.runner` at all, is a 503 and no row is written. A save that names no engine still
  does not ask the runner.
- Line refs of the 2026-11-19 entry are stale: `_engine` (`board_providers_api.py:135-142`) and `ui.engines`
  (`:486`) no longer exist; the helpers are `_runner_engines` (`:529`), `_save_engines` (`:549`) and
  `_fetch_runner_engines` (`:485`). `docs/engine-contract.md:62-78` carries the current wording.

QA chain task T008; `ahawr-runner/pyproject.toml` and `api.py` stay `1.5.000` (the version bump is outside this task's files).
A contract without a `Project:` header still captures against the throwaway QA stack dashboard, with the prompt and the
verdicts byte-for-byte as before; the app path opens only for a contract that names a project and with the role option
`project_apps` on (`roles_config.py:256`, off by default).

- Capture against the project app: `_capture_agent_screens` (`qa_worker.py:620-654`) starts the app of the resolved ui
  profile with `qa_app.app_up(ui_profile)` (`:638`) and hands that handle's `handle.base_url` to
  `_capture_with_playwright` (`:643`, `:645`) instead of `stack.dashboard_url`; the `finally` tears the handle down with
  the stack on every path, a successful capture and a raising one alike (`:650-653`). The function returns the manifest,
  the error string and the base URL it captured from, and the base URL plus the project name go to the prompt step
  (`:701-708`), which T009 reads.
- A start that does not answer on the health path yields one verdict: `blocked: app did not start: <tail>` (`:640-642`),
  the tail being the last `APP_LOG_TAIL_LINES = 5` lines of the failure text (`:91-94`), and no agent runs. shortcut:
  `qa_app.app_up` keeps no stdout or stderr of the child, so the tail comes from the exception text; upgrade when
  `app_up` writes a log file.
- Wrong-app landmark rule: `_target_lines` (`qa_agent_prompt.py:54-71`) names the project and the captured URL and adds
  the guard that every screenshot must be a page of that app; a capture of the stack dashboard (a board of mission cards
  and a queue) makes every item `blocked` with the reason `"wrong app captured"` and never `pass`.
  `qa_agent_verdicts.py` needed no change: its parser already accepts `blocked`.
- Tab steps: `_step_locators` (`qa_capture.py:105-120`) chooses how a step `tab "Новая задача"` is found: the
  accessible role first, the exact visible text second (`TAB_ROLE`, `:25`, bounded by `MAX_TAB_LOCATOR_TRIES`, `:28`),
  never a selector string built from the name; `_click_step` (`:123-142`) tries them in order and records
  `tab not found: <text>` when neither matches. A step that names nothing (`tab ""`) or an explicit selector
  (`click text=Connection`) still runs as written, so the capture records a failing step instead of aborting the
  capture. The dub tabs are `<button role="tab">` (`services/dub-dashboard/app/static/index.html:20-26`), so the
  role locator matches.
- Profile: `qa/projects.yaml:57-98` adds `audio-translation` (the demo dashboard start
  `python scripts/run_dashboard_demo.py`, `DUB_DASHBOARD_PORT` as the port env, `/healthz` health path, the four offline
  regression commands of the project). shortcut: `qa/scenarios/audio-translation` and `qa/baselines/audio-translation.json`
  are not staged on the host, so until the operator stages them the ui and regression layers of this project have nothing
  to run.
- Contracts: `Project: audio-translation` sits before the first screen in `qa/contracts/audio-dub-ui-redesign/contract.md:3`
  and `qa/contracts/audio-dub-output-format/contract.md:3`, and their screens open with `tab "Новая задача"`,
  `tab "Очередь"`, `tab "Настройки"`.
- Tests: `tests/test_qa_worker.py` (`test_agent_layer_captures_against_the_project_app_and_stops_the_handle`,
  `test_app_handle_is_stopped_when_the_capture_raises`, `test_project_app_that_is_not_healthy_blocks_without_the_agent`,
  `test_capture_without_a_project_target_keeps_the_dashboard_url`), `tests/test_qa_capture.py` (the Cyrillic tab selectors
  and the capture of a tab step), `tests/test_qa_agent_prompt.py` (the target section and the landmark rule),
  `tests/test_qa_profile_ui.py` (the new profile).

QA chain task T010: `GET /v1/qa/agent-fallbacks` now takes an optional `mission_id` and answers the resolved
role instead of only its fallbacks.

- The handler accepts `mission_id` (`api.py:650-654`) and the helper `_qa_agent_role_answer` (`api.py:242-253`)
  resolves the role once through `qa_agent_config(store, mission_id)` (the T009 resolver), returning that role's
  `provider`, `model`, `model_spec` and `fallbacks`; a missing, invalid or model-less config yields empty values.
  The old `effective_roles(store, "")` call is gone, so the mission's own `roles_json` is used. The auth line
  (`dependencies=[Depends(authorize)]`) is unchanged and a call without a bearer is still refused.
- `qa_agent_run.py:74-82` reads the plural `fallbacks` key as before, so the QA worker's retries are unaffected;
  it does not yet pass `mission_id`. Tests: `tests/test_api_qa.py` (the mission role, the global role with no
  mission id, the bearer check).

## 2026-11-19 (1.5.000)

New functions, so the middle number rises: `1.4.600` → `1.5.000`. The runner engines now share one contract and one registry (`docs/engine-contract.md`); with the engine flags off the behaviour is unchanged; OpenCode joins as a provider row of the generic cli engine (no engine identity of its own) behind `opencode_engine`, off by default until its fixtures are recorded.

- Contract and registry: `engine_contract.py` holds the `Engine` Protocol (`:24-52`) with the six operations every engine already performs (`bind`, `execute`, `cancel`, `map_event`, `classify_failure`, `enabled`) and the registry (`:70-98`: `register_engine`, `engine_for`, `registered_engine_names`). An unknown name raises `UnknownEngineError` (`:55-59`), a `ValueError` subclass, so the provider save path that catches `ValueError` keeps catching it.
- Three engines migrated onto the contract, one adapter each: `claude_engine.py`, `codex_engine.py`, `hermes_engine.py`. `engine_builtins.py` registers them at runner start (`BUILTIN_ADAPTERS`, `api.py:299`); `claude` only when `claude_engine_enabled` is on, `hermes` only when `hermes_engine_enabled` is on, `codex` always. While a flag is off the adapter is not registered and the run keeps the inline `if/elif` branch of `runs.py`, exactly as before.
- The generic cli engine behind the flag `cli_engine_enabled` (`features_defaults.json:38`, off by default): `cli_engine.py` runs any non-interactive CLI from a declarative spec (`cli_engine_spec.py`) — the argv template with `{model}`, `{prompt_file}`, `{cwd}`, `{session}`, the prompt-pass mode, the resume flag, the stop signal with grace seconds, the exit-code-to-class table and the output mode `text` or `jsonl` with a named mapper. With the flag off nothing is registered and a `cli` provider runs the inline branch as today.
- Save-time check: the OpenCode rows are offered only while `opencode_engine` is on (`available_templates`, `provider_registry.py:62-68`); the engine a row names is checked against the runner's registry (`_without_engine`, `board_providers_api.py:613-635`) — a name it lacks is refused with the registered names listed, while the engines `runs.py` still runs inline stay unregistered as long as their flags are off (`runs.py:437`, `:441`, `:585`, `:590`). A row whose engine is `cli` must carry a spec the validator accepts (`validate_cli_spec`, `cli_engine_spec.py:60`, called by `_without_cli_spec`, `board_providers_api.py:638-648`).
- OpenCode as a provider row of the generic cli engine (no engine identity of its own), experimental and behind the flag `opencode_engine` (`features_defaults.json:41`, off by default): it runs through the generic cli engine, so `runs.py` gains no branch. The provider template `opencode` (`provider_templates.json:59-74`) carries the declarative spec: argv `opencode run --model {model} {prompt_file}` (`:64`), the resume flag `--session`, the stop signal SIGTERM, the exit-code table with 143 as cancelled and `mapper: opencode` (`:72`). With the flag off the template is not offered in the form and a run whose provider names engine `opencode` is refused with the reason (`test_api_providers.py:312`, `test_board_providers_api.py:448`), the other engines unchanged.
- OpenCode provider setup (operator step, end-to-end run not yet recorded): the `opencodestrata` template row (`provider_templates.json:78-94`) is the spec a run would use (engine `cli` at `:82`, argv `opencode run --model {model} {prompt_file}` at `:83`, prompt through a file, resume `--session {session}`, SIGTERM stop with `stop_grace_seconds 10`, exit codes `0` success and `143` cancelled, mapper `opencode`), and it is offered only while the flag `opencode_engine` is on: the flag ships `enabled: false` (`features_defaults.json:41-43`) and `tests/test_features_config.py:428-438` pins it off, so the declaration and the pinned test agree; both OpenCode template rows still read `"verified": false` (`provider_templates.json:75`, `:94`) and the staged `tests/fixtures/opencode` replays `fake_opencode.py`, not a live binary run. The provider itself is an operator row created in the provider form, not a code entry, and the model of the run is the `provider/model` pair the pinned binary's own help quotes (`docs/opencode-engine.md:89-92`); the base URL, the model and the key reference come from the provider profile of the run, never from the template row and never as a value in the docs. Steps: `ahawr-runner/docs/opencode-engine.md#opencodestrata-operator-steps`, check `GET /v1/providers` lists `opencodestrata`.
- Mapper `opencode_events.py`: assistant text, reasoning, tool calls and their results, usage as `step`, errors as `notice` and the final answer as `result`, in the kinds and fields of `events.py`; registered in `engine_builtins.py` (`JSONL_MAPPERS`, `:34-35`) under the names `opencode` and `opencode_events`. A line that is not JSON or an event type that is not mapped is logged and skipped, never raised. `classify_failure` reads the exit code and the error events: the SIGTERM stop is `cancelled`, rate limit and network/5xx are transient, a context or token limit is context overflow, anything else named is permanent. shortcut: the key names come from the mapping table of `docs/opencode-engine.md`, not from a staged fixture (`tests/fixtures/opencode` is not on the host); pin each row when the fixtures land.
- Worktree rule in `cli_engine.py`: the spec's worktree flag is passed only for a fresh run (`:340-341`); a worktree asked for on a resumed session is refused with the reason and logged, not dropped silently (`:144-153`).
- Image: `ahawr-runner/Dockerfile` declares `ARG OPENCODE_VERSION=""` (`:20`) and installs `opencode-ai@<pin>` only when it is non-empty (`:38`), so the default image content is unchanged; the rebuild is an operator step through `POST /v1/host-actions` (`docs/opencode-engine.md:98`, `:196-217`).
- OpenCode status icon in the dashboard srcstate section (experimental, off by default): the probe `opencode_source_status` (`dashboard.py:733-755`) checks the `opencode_engine` flag, then the `opencode` binary on PATH, then the bundled template, and answers `ok` or the first failing reason (`engine_disabled`, `not_installed`, `provider_missing`); the icon's tooltip reads `OpenCode: ok` when ready and `OpenCode: not connected: <reason>` otherwise, the reason wording coming from the keys `dashboard.srcstate.opencode.reason.engine_disabled` / `.not_installed` / `.provider_missing` so neither the client name nor the state word repeats (`dashboard.html:647-657`, `board_i18n_en.json:58`, `board_i18n_ru.json:58`, `board_i18n.js:690-694`). Tests: `tests/test_dashboard.py` (`test_opencode_status_probe_*`), `tests/dashboard_srcstate_opencode.test.js`.
- Blue tint of the OpenCode srcstate icon (experimental, the flag `opencode_engine` still off by default): a ready OpenCode icon is blue `#4A9EFF` rather than green, through the rule `.srcicon[data-src="opencode"].ok[data-blue-ok="1"]` (`board.css:657`) and its mirror
in the inline styles of the dashboard page `#srcstate .srcicon.ok[data-src="opencode"][data-blue-ok="1"]`
(`dashboard.html:135`, the dashboard page does not link `board.css`), both reading the variable
`--opencode-blue: #4A9EFF` declared at `board.css:9` and in the three `:root` blocks of the dashboard
(`dashboard.html:58`, `:74`, `:86`). The marker `data-blue-ok='1'` is emitted only on the OpenCode ok span (`dashboard.html:655`), so an OpenCode icon in the off state and every other icon keep their grey. Label fix: the span's `aria-label` and `title` come from the keys `dashboard.srcstate.opencode.ok` / `.off` (`board_i18n_en.json:58`, `board_i18n_ru.json:58`) instead of the built string, so the tooltip says `OpenCode: ok` and not `ok: ok`. Tests: `tests/board_srcstate_opencode.test.js` (`test_the_blue_marker_is_the_hook_of_the_board_css_blue_rule`, `test_the_fixed_labels_come_from_the_loaded_i18n_strings`, `test_flag_off_opencode_span_is_off_with_the_fixed_label_and_engine_disabled_in_the_title`). Docs: `ahawr-runner/docs/opencode-engine.md#colour-of-the-srcstate-icon`.
- Tests: `test_opencode_events.py` (mapper entries and failure classes), the flag-off checks above, the cli spec checks of `test_board_providers_api.py:258`, `:264`, `:278`. Docs: `docs/opencode-engine.md`.
- Provider form: the engine select is built from the engines registered in the providers answer (`ui.engines`, `board_providers_api.py:486`), the cli spec panel appears only for the cli engine (`board_providers_form.js`). Texts: keys `prov.engine`, `prov.cli.*` in `board_i18n_en.json`, `board_i18n_ru.json` and `BUNDLED_EN` of `board_i18n.js`.
- Provider save and the engine: the form sends the engine it selected (`board_providers_form.js:185`); the client checks only its shape (`engineCheck`, `board_providers.js:189-191`). `_engine` (`board_providers_api.py:135-142`) refuses a name the registry lacks with the message that lists the registered engines, which the form shows in its existing error place (`failed` of `board_providers_form.js:102-106`); `_without_engine` (`:145-149`) drops the engine before the write because the providers row has no engine column. With no `engines` key in the answer (an older runner) the select keeps the options of the row or template only.
- Tests: `test_engine_contract.py`, `test_claude_engine.py`, `test_codex_engine.py`, `test_hermes_engine.py`, `test_cli_engine.py`, `test_cli_engine_spec.py`, plus the registry checks of `test_provider_registry.py`.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.4.600` → `1.5.000`.

## 2026-11-17 (1.4.600)

Documentation only (no runtime code changed). The kanban card buttons **Run next** and **Run now** (function of 1.2.000, mission `ahawr-board-run-mission`) are recorded in one place:

- Buttons: **Run next** moves the mission to the front of `board.queue`; **Run now** does the same and asks the queue to start (the `resume` ops action).
- Flag: `run_mission_from_card`. It shipped OFF by default (1.2.000) and with the flag off the board behaves as before; the shipped defaults have it ON since 1.3.010.
- Routes: `POST /api/board/missions/{id}/run-next` and `POST /api/board/missions/{id}/run-now` (`board_api.py`, logic in `board_run_mission.py`).
- Tests: `tests/test_board_run_mission.py` (pytest) and `tests/board_run_mission.test.js` (node).
- Version: `ahawr-runner/pyproject.toml` and `api.py` are not changed (outside the files of this task); `1.4.600` is the next heading number, the version files stay `1.4.500` until the operator bumps them.

## 2026-11-18 (1.4.600)

Bug-fix step. Fixed bug:

- The answer of Run next / Run now ("The mission is now first in the queue.") was written to `#boardstate`, which is hidden while a view (Kanban) is shown, so neither the operator nor QA saw it; `showState` of `board_actions.js` now also shows it in the visible notice line (found by the QA scenario of the mission ahawr-board-run-mission-p2, whose five QA returns looped the queue). Test: `tests/board_actions.test.js`.
- The four QA scenarios `qa/scenarios/board-run-mission*.yaml` and `docs/board-run-mission.md` of that mission are added; `qa run --tag ui`: 24 pass / 0 fail.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.4.500` → `1.4.600`.

## 2026-11-17 (1.4.500)

Bug-fix step. Fixed bugs:

- Three kanban QA scenarios (`kanban queued card moves to the top`, `... dropped below the last card moves to the end`, `queue mutations send the dashboard header and survive a reload`) failed with `order is not ...`: the Run next/Run now and Reset state buttons made the queued cards so tall that the third card was below the screen and could not be dragged onto. The card buttons are now small (`board.css`). `qa run --tag ui`: 17 pass / 3 fail before, 20 pass / 0 fail after.
- The QA gate failed on them and sent the last task back (attempts 2 and 3) although the Reviewer had passed it; the workflow patch `qa_return_label_patch.py` (operator side, not in git) now labels such a return as `QA RETURNED the task (the Reviewer passed it; QA return N of 2)` in the notice and the feedback.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.4.400` → `1.4.500`.

## 2026-11-17 (1.4.400)

Bug-fix step. Fixed bug:

- The QA agent had no fallback model: `options.fallback` of the `qa_agent` role was only validated, never used. A failed `qa_agent` run (not a timeout) now starts again on each fallback model in order, with `provider` and `model` named in the body; the runner serves the list on `GET /v1/qa/agent-fallbacks` (read from `roles_json`).
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.4.300` → `1.4.400`.

## 2026-11-17 (1.4.300)

Bug-fix step. Fixed bug:

- The Reviewer's fallback did not work on the verdict re-ask. When the primary model hit its limit and the fallback answered, an unreadable verdict made `Prepare Verdict Retry` ask again in the same session, but on the PRIMARY model and without any fallback field: the Run Manager retried the limited model five times and the mission failed ("provider unavailable"). The operator patch `data-tables/ops/verdict_retry_fallback_patch.py` (not in git, wired in `launch_mission.sh`) sends the re-ask to the model that answered and passes the models after it as fallbacks. Tests: `tests/test_verdict_retry_fallback_patch.py` with the node code fixture and a harness that runs it with stub nodes.
- Roles of the live config (not in git): Worker Sonnet 5.5 with the local model as fallback; Architect, Reviewer and QA on Opus 5.5.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.4.200` → `1.4.300`.

## 2026-11-17 (1.4.200)

Bug-fix step. Fixed bugs:

- **Stop** and **Reset state** answered 409: they sent the `updated_at` of the live row as the version, which the store compares with another column. Both now write without a version check.
- **Stop** answered 500 on the dashboard: `RemoteRunManager` had no `get` or `cancel`. Both are added (HTTP to the runner) and the stop cancels the runs that still run; test in `test_remote_manager.py`.
- **Run next / Run now** answered 409 when the queue changed since the board was drawn: the page sends the request once more without the stale stamp (`board_run_mission.js`); tests for the retry and for a non-409 error.
- The board redraws at once after a card move or a card action (`board:refresh` makes the views fetch the summary) and polls every 5 s instead of 15 s (`board_views.js`, `board_actions.js`); the tick test follows.
- The reset button is on the cards of the Running, Queued, Not completed and Stopped columns; the Not completed column gets its action buttons.
- The fix of 1.4.100 (a split part sent again is refreshed, not refused) also runs in `ahawr-runner`, the container n8n calls; before only `ahawr-dashboard` had it, so the head of `ahawr-queue-container` kept looping on the Architect.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.4.100` → `1.4.200`.

## 2026-11-17 (1.4.100)

Bug-fix step. Fixed bugs:

- A split head planned a second time looped on the Architect: the n8n node `Create Part Mission` sent `POST /api/board/missions/create` for parts that already exist, the route answered 500, the execution ended with an error after the Architect, the queue saw "interrupted, 0 events" and relaunched the mission (each cycle about $0.3-0.8 and 8 minutes; seen on `ahawr-queue-container`, 6 Architect runs). Now `create` treats a body for `<head>-pN` of an existing head as a refresh: a part that has not started takes the new objective and plan, a started part is kept as it is (`refreshed: false`); any other taken id is still refused. Tests in `test_board_api.py`.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.4.0` → `1.4.100`.
- Not changed (operator script, not in git): `real_queue_board.sh` gives up after 4 runs without progress; two would be enough.

## 2026-11-17 (1.4.0)

New function (board).

- A mission shown as "running" because of the marks of an old run can be reset by the operator: the **reset state** button on a running card asks to confirm and calls `POST /api/board/missions/{id}/reset-run-state?confirm=true`. The route clears the run and session ids, the task position and the update time of the live state and sets the status to `active`, so the mission waits again; the saved plan stays. Without `confirm=true` the route answers 403; the change is in the audit log of the live state.
- **Stop** now also cancels the runs of the mission that still run (worker, reviewer, architect) and answers `cancelled_runs`; the mission goes to the Stopped column and keeps its task position, so Retry continues it. **Reset state** starts from the first task. The dangerous buttons (stop, reset state, disable) are red.
- Texts `action.reset` and `action.reset.title` in `board_i18n_en.json`, `board_i18n_ru.json` and `BUNDLED_EN`; tests in `test_board_api.py`, `board_actions.test.js`; the route-order list names the route.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.3.010` → `1.4.0`.

## 2026-11-17 (1.3.010)

Small change (defaults of two flags, operator request).

- `features_defaults.json`: `adaptive_split` and `run_mission_from_card` are `enabled: true` by default; the other flags stay OFF.
- Tests follow: `features_cases.json` (legacy constants: `adaptive_split` 1), the pinned fixtures `features_pinned.json`, `board_features_pinned.json` and `features_constants_pinned.txt` regenerated, `test_features_config.py` states which flags are on by default.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.3.0` → `1.3.010`.

## 2026-11-17 (1.3.0)

New functions (board, roles). The flags `mission_dependencies`, `run_mission_from_card`, `adaptive_split`, `plan_no_truncate`, `run_hygiene`, `stats_popup` and `stats_engine_sampler` are ON in the live features config; the file defaults stay OFF.

- Kanban: the new column **Stopped** (a stopped mission; a Stop button on a Running card moves it there) and the column **Disabled** (disabled missions, highlighted); a Disabled card is enabled by a button or by dragging it to Queued (`POST /api/board/missions/{id}/enable`). The other views (grid, projects, lanes, sprint, queue) know the Stopped group; "retry not completed" also takes the stopped ones.
- Roles: `options.fallback` may be a list of models (`["a/b", "c/d"]`): the first is the usual fallback, the rest are tried in order, each with the same retries. Operator patch `data-tables/ops/fallback_chain_patch.py` (not in git) plus `tests/test_fallback_chain_patch.py`; the roles check (`roles_config.py`, `board_roles.js`) accepts a string or a list.
- `tests/test_board_api.py`: the route-order list names `run-next` and `run-now` (the test failed since 1.2.0).
- QA contracts and scenarios of `ahawr-mission-dependencies` and `-p2`; `docs/mission-dependencies.md` rewritten by the mission.
- Roles of the live config: Architect, Reviewer and QA on Opus 5.5 (Fable 5.2 needs usage credits).
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.2.030` → `1.3.0`.

## 2026-11-17 (1.2.030)

Small change (tests of the host command agent; the agent file itself is an operator script, not in git).

- The dashboard Resume and the queue buttons did nothing: the host agent `data-tables/ops/board_agent.py` started only `queue_watch` and answered "already running" while it lived, and its patterns and command line named the old `real_queue.sh` instead of `real_queue_board.sh` (pause, stop and restart never found the board queue). Now `resume()` starts the queue chain first and `queue_watch` second, each only when its process is absent; the patterns and the command line name `real_queue_board.sh`.
- `tests/test_board_agent.py`: the two resume tests are replaced by three (nothing starts when both run; the chain starts when only the watcher runs; both start when both are gone) and one test pins the board script name; `SpawnGuard` takes a list of replies.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.2.020` → `1.2.030`.

## 2026-11-16 (1.2.020)

Small change (dashboard icon, documentation).

- The Hermes icon of the dashboard follows the state of `ahawr-runner` (`follows`), because the Hermes engine runs inside the runner; it showed offline (503) after the host Hermes was retired.
- README, `docs/roadmap.json` and the generated `ROADMAP.md`/`docs/roadmap.html`: the local model is Qwen3.8 Flash-next Q2_0 (Fable 5.2 added), the version is 1.2.020, and the 1.1.x/1.2.x lines the generator had dropped are back.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.2.010` → `1.2.020`.

## 2026-11-16 (1.2.010)

Small change (documentation of an operator step; no runtime code of the runner changed).

- The runner image pins Claude Code `2.1.325` (`ARG CLAUDE_CODE_VERSION` in `ahawr-runner/Dockerfile`, the default of both build args in
  `docker-compose.yml`) instead of `latest`: a cached layer kept `2.1.286`, which the Fable and Opus models refuse (API error 400,
  "version 2.1.290 or newer is required"), so every Architect run fell back to the free model.
- The adaptive split never reached the stored plan (seen on `ahawr-mission-dependencies-p4` T038 on 2026-11-16, three launches). Three causes, all in the
  operator patches (`data-tables/ops`, not in git): the split answer allowed at most 4 tasks of 2 files (now 6, `MAX_PARTS` and the prompt in
  `split_prompt_limit_patch.py`); `Persist Retry State` read `Reviewer State`, which a resumed timeout never runs; and the node stored the
  old plan, not the one in `$json.state` (`split_persist_guard_patch.py`). Both patches are idempotent and run from `launch_mission.sh`.
- The dashboard mounts the ops routes (`add_ops_routes`) when `DASHBOARD_OPS_TAB=1`, so the Control tab and "Run now" can queue commands
  for the host agent; with the variable unset nothing changes. The tables of `board-ops-agent-schema.sql` plus `board.settings` are
  created in the board database and `board_operator` is granted on them (operator step, done 2026-11-16).
- The flag `run_mission_from_card` (1.2.000) made every mission launch fail at the `Constants` node of the n8n workflow when it was turned on:
  the node checks `features_json` against the features it knows ("unknown feature"), and the flag was not in that list. The list is
  `CORE_FEATURES` of `data-tables/ops/features_config_patch.py` (an operator script, not in git): the flag is added there and the patch
  writes it into `Constants` at the next mission launch.
- `docs/run-from-card.md` gains the "Turning the flag on" section: patch first (check that the live `Constants` lists the flag), flag second.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.2.000` → `1.2.010`; `ROADMAP.md` carries the matching timeline line.

## 2026-11-16 (1.2.000)

New function: **Run next / Run now on the kanban card** (mission `ahawr-board-run-mission`), behind the flag `run_mission_from_card`, OFF by default
(with the flag off the kanban markup and the API answers are unchanged).

- Backend (`board_run_mission.py`, routes `POST /api/board/missions/{id}/run-next` and `/run-now` in `board_api.py`): the mission goes to
  position 0 of `board.queue` through `store.move_queue`; `run-now` also enqueues the `resume` ops action when no mission is running, and
  stops nothing when one is (the answer offers `pause_at_boundary`). Disabled, failed-without-retry, running and completed missions are
  refused with a reason code taken from stored data. Both routes need the header `X-AHAWR-Dashboard: 1` and answer 403 on the read-only port.
- Frontend (`board_run_mission.js`, hooks in `board_actions.js` and `board_view_kanban.js`): two buttons on the cards of the Running, Queued
  and Not completed columns, a confirm step before the request, buttons disabled with the reason, no buttons on a Completed card; the
  read-only page hides them by label (`board_readonly.js`). Twelve board texts in `board_i18n_en.json`, `board_i18n_ru.json` and `BUNDLED_EN`.
- Tests: `tests/test_board_run_mission.py` (backend, 31) and `tests/board_run_mission.test.js` (node, 9).
- The review of the mission by an independent reviewer found the frontend, the texts, the node test and these entries missing (the mission
  had been marked completed while the Reviewer was a free model during the cloud limit); this step adds them.
- Version: `ahawr-runner/pyproject.toml` and `api.py` `1.1.310` → `1.2.000`; `ROADMAP.md` carries the matching timeline line.

## 2026-11-14 (1.1.310)

Documentation step (no runtime code changed; the version moves by 10 as a small change).

- `docs/mission-dependencies.md` is the final note for the mission dependency work: the `depends_on`
  column of `board.queue` and the store methods that read and write it, the rule due / waiting /
  blocked and the validation of ids, cycles and moves, the dashboard side (drag-and-drop refusal,
  "Move them too", "Run anyway", the i18n keys), the split parts that wait for the part before them,
  the Architect block with its limits (`DEPENDENCY_REPORT_MAX_CHARS = 700`,
  `ARCHITECT_BLOCK_MAX_CHARS = 4000`) and the plan lint, the flag `mission_dependencies`, and an
  "Operator steps" section that lists, in order, the store migration, the three patch files with
  their commands and the flag turn. The research maps of the earlier attempts (T001-T005) and the
  design names that never shipped are removed. The note states plainly that no patch has been
  applied to the live workflow.
- The mission dependencies themselves (`ahawr-mission-dependencies` parts p1-p4; the code of the
  earlier parts shipped before this step, it is recorded here) are in the runner behind the flag
  `mission_dependencies`, **OFF by default**: `depends_on` (the ids that must finish
  before this mission runs) is stored on the `board.queue` row and read or written only through
  `list_dependencies` and `set_dependencies` (`board_pg.py`); `board_dependencies.py` is a pure
  module (no DB, no I/O) that classifies every entry as due, waiting or blocked — an id that is
  neither in the queue nor completed counts as unmet, a `failed` dependency makes the entry blocked —
  and `next_mission` in `data-tables/ops/queue_board.py` skips what is not due; part N of an adaptive
  split waits for part N-1 and part 1 waits for nothing; the queue and kanban cards show the
  `after: <ids>` line and the waiting/blocked chip (`board_mission_dependencies.js`, CSS `q-deps`,
  `dep-chip`), a drag, "to the top" or "to the end" that would put a mission before the one it waits
  for is refused with "Move them too" or "only the dragged one", and starting a waiting or blocked
  mission needs `run_anyway: true`; the Architect receives the dependency block and `Evaluate
  Architect` lints the part order once (`LINT_RETRY_LIMIT = 1`). With the flag off no answer carries a
  dependency key, no move, drop or start is guarded and the Architect prompt is unchanged: byte for
  byte the old behaviour. Tests: `tests/test_mission_dependencies.py` (80),
  `tests/test_board_dependencies.py`, `tests/test_queue_board.py`, `tests/test_split_dependencies.py`
  (9), `tests/test_architect_dependencies.py` (27), `tests/board_mission_dependencies.test.js` (node).
- Operator steps, not run yet: the migration of the store (the `depends_on` column is added when the
  board store is built, `board_pg.py:422`, no hand-run SQL), the three patches of `data-tables/ops`
  (`split_dependencies_patch.py`, `architect_prompt_dependency_block.py`,
  `plan_dependency_lint_patch.py`) applied to a fresh export of the live workflow and imported in the
  n8n interface, then the flag turned on in `features_json`. Until then the rule runs only on the
  runner side.
- Version: `ahawr-runner/pyproject.toml` and `ahawr-runner/src/ahawr_runner/api.py` `1.1.300` →
  `1.1.310`; `ROADMAP.md` carries the matching timeline line.

## 2026-11-14 (1.1.300)

Bug-fix step. The final QA of `ahawr-mission-dependencies-p2` failed four UI scenarios that also fail on the clean 1.1.200 tree;
the mission's last task (tests only) could not fix them and the mission stopped.

Fixed bugs:

- **Kanban "moves down one place" and "dropped below the last card" never dropped.** The drop point near the bottom of the target card lay below
  the 720 px viewport after the board header grew, so the browser fired no drop. `qa_runner._drag` now scrolls the target card to the middle first.
- **Grid "sorts by every column" got the wrong State and Tasks order.** The in-process QA stack did not load the event log of the fixture, so
  every task showed as rejected or waiting (`qa_fixture.py` now seeds it), and the fixture missions m01 and m02 had no worker session, so the
  `never_ran` rule grouped them as waiting instead of running (`qa/fixtures/default.json`).
- **The Features panel scenario waited for a second `/api/board/features` request after "Next ›".** The launch settings wizard loads the route
  once, when it opens (step 1 of the scenario checks that request); the repeated expectation was removed (operator decision).
- **Board: "mission … is not in the queue" on "to the top", "to the end", up, down and drag of a waiting mission without a queue row**
  (for example `audio-dub-speed` after the queue cleanup). `BoardDnd.ensureQueued` adds the row first, then the move runs.
- Tests: `test_qa_fixture.py` (event log and running group), `test_qa_runner.py` (scroll before the drop), `board_dnd_ensure_queued.test.js`,
  `board_actions.test.js`. QA UI suite on the in-process stack: 18 of 20 pass; `kanban stale queue version` and `launch settings window saves
  a changed model` fail on the 1.1.200 tree as well and stay open.

## 2026-11-14 (1.1.200)

Bug-fix step. The commit also takes the finished work of the missions `ahawr-features-one-source` (features defaults served by one JSON,
`features_defaults.json`) and the part of `ahawr-mission-dependencies` done so far (`board_dependencies.py`).

Fixed bugs:

- **The Features section of the launch settings window showed "no feature defaults were received" for every row.** `board_features.js` keeps no
  copy of the defaults, and `loadFeatures()` in `board_edit_win.js` never handed it the answer of `/api/board/features`. It now calls
  `setFeatureDefaults` and reports a bad answer through `ew.feat.invalid`.
- **The Statistics button never appeared until the launch settings window had been opened.** `board_stats_popup.js` parsed the flags without the
  defaults. It now feeds the route answer to `setFeatureDefaults` before every parse.
- Tests: 12 failing Features tests and 6 failing popup tests were brought to the new contract (stubs answer with the shipped defaults,
  `tests/features_route_defaults.js`); new test `loadFeatures hands the answer of /api/board/features to setFeatureDefaults`. `node --test tests/*.test.js`: 590 pass, 0 fail.

## 2026-11-13 (1.1.150)

Small change: the feature defaults and the parameter minimums are written once in `features_defaults.json`;
the runner, the dashboard and the Constants patch read that file. No behaviour change: all features stay OFF.

- New `ahawr-runner/src/ahawr_runner/features_defaults.json` with the sections `features` and `param_minimums`;
  `features_config.py` loads it at import (no literal defaults in the code), the route `GET /api/board/features`
  answers with `feature_defaults` and `param_minimums` from it, `board_features.js` takes its defaults only from
  that answer (`setFeatureDefaults`), and `data-tables/ops/features_config_patch.py` embeds the same values into
  the Constants node when it patches the workflow.
- Tests: `tests/test_features_config.py`, `tests/test_board_features_api.py`, `tests/board_features.test.js` and
  `tests/test_features_config_patch.py` check that all three readers match the shipped file.

## 2026-11-13 (1.1.140)

Small change: the limits of the provider form (text lengths, number ranges) are written once in `settings_defaults.json`
(section `provider_limits`); `board_providers_api.py` and `board_providers.js` both read them. `docs/stats-collector.md` no longer says
"NOT applied".

## 2026-11-13 (1.1.130)

Small change: the runner address, the engine retry settings and the retrieval limits are written once.

- New `settings_defaults.json` with the sections `runner`, `engine` and `retrieval`; `settings_defaults.py` reads it for the Python
  modules, and `board_defaults.js` (generated by `python -m ahawr_runner.settings_defaults`) gives the same values to the dashboard.
- `board_engine`, `board_retrieval`, `board_overrides`, `overrides_config`, `retrieval_config`, `search_cli`, `config`, `dashboard`,
  `qa_worker`, `guards`, `runs`, `events` and others read the shared values or named constants instead of inline literals.
- The Constants-node patches (`engine_config_patch.py`, `overrides_config_patch.py`, `retrieval_config_patch.py`) embed the same
  defaults through `core_defaults.py`.
- A reviewer failure with a Cloudflare "Attention Required" page (HTTP 403) is a transient error and is retried
  (`cloudflare_403_patch.py`, the legacy rules and the recommended rules).
- Tests: `tests/test_settings_defaults.py` (generated file current, one writing place for the shared literals).

## 2026-11-11 (1.1.120)

Small change: the Completed column of the kanban is sorted from the newest to the oldest finished mission (by the time of the last
event, else the creation time), as the Lanes view already was. The other columns keep their order. Test:
`the completed column lists the newest finished mission first` in `tests/board_view_kanban.test.js`.

## 2026-11-10 (1.1.110)

Small change: the adaptive split can create its part missions again.

Fixed bugs:

- **A mission that splits itself failed with `500 mission None not found`.** The "Create Part Mission" node of the workflow sends the
  row fields (name, rules, acceptance criteria, retrieval corpora, working directory) and no source mission, because the original
  mission is running and cannot be copied. `create_mission` (`board_ready.py`) refused a request without a source or a template, so
  every long plan died at the split and the mission ended as `failed`. `POST /api/board/missions/create` now passes the fields
  through and `create_mission` builds the starting rows from them when neither a source nor a template is given; a request with
  nothing at all still answers "not found". Tests: `test_create_from_request_fields_without_a_source`,
  `test_create_without_a_source_or_fields_is_refused` in `tests/test_board_ready.py`. Live check: `audio-dub-ui` split into three
  missions, `audio-dub-ui-p2` and `-p3` stand in the board queue right after it.
- **After the parts were created the run died with "Node 'Prepare Current Task' hasn't been executed".** The plan gate branch runs
  before the planning branch, and its last node `Restore Task Context` read `Prepare Current Task`, which has not run at planning
  time. The original mission never received its plan. The operator patch `data-tables/ops/split_restore_context_patch.py` (not in
  Git, called from `launch_mission.sh`) makes the node end the gate branch when no task has been prepared. Live check: the Architect
  planned 40 tasks, the gate cut them on phase borders (T001-T014, T015-T028 phase 4, T029-T040 phases 5-6) and part 1 took its
  14 tasks while the run went on.

## 2026-11-10 (1.1.100)

Bug-fix step: the live view of Codex and Hermes runs now shows what Claude runs show, and both engines get the same context
rules and a smaller tool list as Claude. The new settings are ON in `docker-compose.yml` and OFF in code.

Fixed bugs:

- **Codex: no speed, no cache hit, no reasoning in the dashboard.** `codex exec --json` carried none of them. Codex now runs
  through `codex app-server` (`codex_appserver.py`, flag `codex_app_server`): reasoning and answer stream into the live block,
  every request is a step with cache and speed, and the usage a resumed thread replays is not a step. The speed is exact when the
  engine answers `/v1/telemetry` (`ExactSteps` in `strata_telemetry.py`), otherwise marked "≈".
- **Hermes: cache hit 0%, no reasoning, no per-step speed.** The run events carry none of it. A run now reads the gateway's session
  API (`hermes_session.py`, flag `hermes_session_stats`): reasoning, tool calls and per-request tokens with cache; the live answer
  and tool blocks come from the run stream. No log reading, no dependence on Strata.
- **Codex did not compact its context.** The runner reads the engine window (`meta.n_ctx` accepted by `context_probe.ctx_from_models`)
  and writes `model_context_window` and the auto-compact limit with the Claude rule; a `context_window` event is logged.
- **Codex and Hermes sent every tool on every request.** Flag `codex_trim_tools` switches off 8 unused Codex features and
  `web_search` (kept for a ChatGPT login): 9 tools / 17.8K chars become 3 / 3.9K. Setting `hermes_toolsets` (default
  `terminal,file,web`) limits the gateway's `api_server` tools; the Hermes window and compression trigger are written when the
  profile has a window.

Checks: the new and touched test files pass; known Windows-only failures (`test_flag_off_*` in `test_hermes_run.py`, fake-CLI tests)
are unchanged. Live Codex run: steps with exact tok/s and cache, `context_window` probe 131072.

## 2026-11-09 (1.1.0)

Step with new functions: the statistics popup with an engine-log sampler, QA of other projects' apps, and a faster project
statistics route. Both statistics flags are OFF by default; with them off the board behaves as in 1.0.210.

- **Statistics popup** (flag `stats_popup`, `docs/stats-popup.md`, `board_stats_popup.js`, `stats_figures.py`): bench figures of a
  mission, a task or a project (run-based metrics, per-task and per-attempt review rows) behind
  `GET /api/board/missions/{id}/stats/detail`, `.../tasks/{key}/stats/detail` and `GET /api/board/projects/{key}/stats`.
- **Engine-log sampler** (flag `stats_engine_sampler`, `docs/stats-collector.md`, `engine_log.py`, `engine_samples.py`,
  `engine_collector.py`, `engine_backfill.py`): the dashboard reads the Strata engine log (volume `docker-live_strata-data`,
  read-only, `docker-compose.yml`) and stores decode figures for the Engine tab. Poll, batch cap and database retries are
  settings (`DASHBOARD_ENGINE_*`).
- **Project statistics cache**: the first request of a project took 240-350 s; the result is now cached (30 minutes) and a
  warm-up thread refreshes it every 5 minutes (`board_api.py`, started and stopped by the dashboard lifespan); a second request
  takes 0.1 s. Test: `test_project_stats_are_computed_once_while_fresh`.
- **QA of other projects' apps** (`qa_app.py`, `qa_regression.py`, `qa_runner.py`, `qa_worker.py`, `roles_config.py`): a
  strict `ui` block in a project profile (start command, ready URL and timeout, environment with a scrubbed child environment),
  the role option `project_apps`, and a first profile, `mi-find-tracker` (`qa/projects.yaml`, scenarios in
  `qa/scenarios/mi-find-tracker/`). Report: `reports/ahawr-qa-project-targets-report-ru.md`.
- **Board**: the Lanes view lists running missions first and keeps inert groups apart; new texts in both language files.
- **Reports** (`reports/`): the audio-dubbing report, the KV bench series (`bench-kv-series-ru.md`, `bench-kv-series-tasks-ru.md`),
  the statistics dashboard report and checks, and the table of 27B and Flash-Next quants (`quants-27b-vs-flash-next-table-ru.md`).

Checks: statistics, engine collector, features, roles, QA regression, QA runner and board API tests pass except the host-only
failures below; `node --test` for the popup, mission, task, Lanes and Projects views: 45 of 45; ruff clean on the new files
and no new errors in the changed ones (28 + 7 + 2 E501 in `board_api.py`, `test_board_api.py`, `test_qa_runner.py` are older).
Known on the Windows host: `test_qa_app.py` (3) and the `ui_layer` tests of `test_qa_worker.py` (5) fail there with WinError 10106
(the scrubbed child environment has no SYSTEMROOT, so a Python child cannot open a socket); the runner container is Linux.

## 2026-11-09 (1.0.210)

Small change: one n8n workflow for every engine, and only that workflow in the repository.

- The workflow is `AHAWR Workflow` (file `AHAWR_Workflow.json`, formerly `AHAWR_v13_ClaudeCode.json`); its sub-workflow is
  `Run Manager v1` (`Run_Manager_v1.json`, formerly `Claude_Code_Run_Manager_v1.json`). The workflow carries no engine name:
  the runner picks Claude Code, Codex or Hermes from the provider of each role (`provider/model` in `roles_json`), checked
  against a fresh export of the live workflow and its Run Manager (no engine branch in any node).
- The live workflow got the same names and a neutral failure reason (`<role> failed.` instead of `Hermes <role> failed.`):
  `data-tables/ops/engine_neutral_patch.py` (idempotent, not in git).
- Removed from the repository (kept outside git, last present in `9bf0266`): `AHAWR_v13.json` and
  `Hermes_Run_Manager_v5.json`, the Hermes-gateway workflow pair. Kept: `AHAWR_Workflow.json`, `Run_Manager_v1.json`,
  `AHAWR_Status_Bot.json` (Telegram) and `AHAWR_Mission_Results.json`.
- References follow the new file names: `scripts/check_workflows.py`, `scripts/patch_task_started_notice.py`,
  `tests/n8n-code/run.js`, `ahawr-runner/tests/test_review_calibration_patch.py`, `README.md`, `ARCHITECTURE_CONTRACT.md`,
  `CLAUDE.md` and the design notes.

## 2026-11-08 (1.0.200)

Bug-fix step: a stopped mission no longer shows a task in progress; the dashboard draws status and role as icons.

Fixed bugs:

- The board (Lanes, Kanban) showed the current task of a **stopped** mission as "In progress" because a `worker_status`
  of `running` was left over from the stop (for example `ahawr-codex-subscription`, stopped 2026-11-02). `_derive_status`
  and `TaskStatuses.derive` now return `waiting` for the current task of a mission whose Live State is `stopped`
  (`docs/board-data-model.md` states it). Test: `test_current_task_of_a_stopped_mission_is_waiting_not_running`.
- The dark theme block `:root[data-theme="dark"]` of the dashboard lacked the client brand colours, so the client icons
  lost their colour after an explicit dark choice (`test_dashboard_theme_switcher` failed).

Changes in the dashboard (`dashboard.html`, `board_guards.js`, `board_guards.css`):

- Run status is an 18 px icon without text and without the dot: running (turns; no turn with reduced motion), queued
  (clock, still), completed, failed, interrupted, cancelled, unknown. The name is the tooltip; the status filter in the
  run detail stays on the icon.
- Role is a gear in the role colour with a glyph (Architect ruler, Worker code, Reviewer eye, QA bug, Retrieval
  magnifier); the name is the tooltip; a role without a glyph keeps its text; the role filter stays on the icon.
- The status of a guard or heartbeat on the Guards tab is the same kind of icon (ok, warning, error, off).
- Tests: `test_run_status_is_an_icon_with_the_name_as_tooltip_and_only_running_spins`,
  `test_roles_are_drawn_as_gear_icons_with_the_name_as_tooltip`.

Not in this commit: the board-summary speed fix (the figures read the whole mission list once per mission, about 19 s per
summary; the warm-up thread) shares files with the unfinished `ahawr-stats-dashboard` mission and goes in with it.

## 2026-11-07 (1.0.100)

Bug-fix step: the board and the provider registry recover after the database comes up late.

Fixed bugs:

- The board answered "board store unavailable" (503) until the runner was restarted when Postgres was not reachable at
  the runner's start. `board_api.live_store` now rebuilds an unavailable store at most once per `STORE_RETRY_SECONDS`
  (5 s); the ops store (`board_ops_api`) does the same.
- The provider registry kept an empty list of database providers when the database was down at the start, so a mission
  on a database provider (STRATA) failed at once with "issue with the selected model". It now reads providers through
  `LiveProviderStore`, which follows the rebuilt store.
- `UnavailableBoardStore.providers_updated_at()` raised an unclear `AttributeError`; it now refuses with the reason.
- Tests: `test_board_api_store_retry.py` (new), `test_board_ops_api.py` (store rebuild). 51 tests pass with
  `test_provider_registry.py`.

Bench result recorded in this step (no code): the KV and routing series on Strata Qwen3.8-Flash-Next Q2_0 chose
KV q4_0 + `ROUTE_PRIOR 1` + `TAIL_SKIP 5` (api 90.7, web 90.8, writing 89.6; engine 66.3 tok/s against 63.3 for the
k8v4 baseline). `ROUTE_PRIOR 2` is clearly worse; `TAIL_SKIP 5` alone on k8v4 loses on the writing mission.
Report: `reports/bench-kv-series-ru.md`.

## 2026-11-05 (1.0.0)

Release 1.0.0: the contracts are frozen (`/v1/runs`, the run event format, the provider block, the JSON settings). Three executors behind one API: Claude Code, Codex and Hermes. This release also holds the cleanup missions `ahawr-refactor-1..5`, the thinking profiles (flag OFF) and the event schema stamp (flag OFF).

Step: the rename `claude-runner` -> `ahawr-runner`.

- The directory is `ahawr-runner/`, the Python package `ahawr_runner` (`ahawr-runner` console script), the compose
  service, container and image `ahawr-runner`. Paths in older entries below keep the old name.
- Kept on purpose: the environment prefix `CLAUDE_RUNNER_*` and the volumes `claude-runner-home` and
  `claude-runner-data` (a rename would lose the data and break every deployed `.env`). The service answers to the
  network alias `claude-runner` too, so the live n8n `runner_url` (`http://claude-runner:8700`) keeps working.
- `data-tables/ops/rename_runner.py` did the text rename (dry run by default); the QA baseline file is now
  `ahawr-runner/qa/baselines/ahawr-runner.json`.
- Also in this release, not yet listed: the Codex engine finish (workspace-write profile with `.env` denied, the
  seccomp profile for bubblewrap, ChatGPT-subscription login), the Hermes gateway inside the runner image
  (`INSTALL_HERMES`, `hermes_gateway.py`), the build flags `INSTALL_CLAUDE_CODE`/`INSTALL_CODEX_CLI`/`INSTALL_HERMES`,
  and the dashboard source filter (`codex`, `claude-code`, `hermes`) that follows the engine.
- Checks: 35 targeted tests pass (`test_hermes_gateway`, `test_codex_config`, `test_codex_cli`,
  `test_dashboard_source_filter`, `test_run_summary_fields`); `ruff check` shows no import-order errors after the
  rename (the 193 other findings are older E501/SIM). Live after the rename: a Codex run (CODEXLOCAL) and a Hermes run
  (HERMESSTRATA) both answered "pong"; a Hermes-engine run was listed as `claude-code` in the dashboard, fixed in
  `run_views.source_of` (the engine of the provider: `codex`, `hermes`, else `claude-code`).

Feature behind a flag, off by default: the `schema_version` stamp on new run events (`event_schema_version`).

- The shared event writer (`events.py`) prefixes each event it appends with `schema_version: 1` only when the
  `event_schema_version` feature in `features_json` is on; the runner reads the flag from the board's
  `features_json` at app start (`api.py`), default off. With the flag off the written line is byte-for-byte
  what it was before: the same keys, the same order, the same separators. Events already on disk without the
  stamp are still read and still count as version 0 (`docs/run-event-format.md`, `claude-runner/docs/features-config.md`).
- The two schema documents the validator reads are `docs/run-event-format.md` (the envelope and the fields of
  each event kind) and `docs/provider-block-schema.md` (one provider block), checked by
  `claude-runner/src/claude_runner/contract_schema.py` (`validate_run_event`, `validate_provider_block`):
  a field not in the table is ignored, a missing required field is an error naming the field
  (`missing required field seq in run event`), and a wrong type names the field, the expected type and the
  type it got.
- Tests: `test_events.py` (the off path reproduces the old bytes, the on path stamps every event, the only
  difference is the stamp, an unstamped event still reads), `test_features_config.py` (the flag is known, defaults
  off, adds no flattened constant, a mission-only override works), `test_board_features_api.py` (the writer flag
  follows the board's `features_json`, bad JSON falls back to off with a logged error).

Feature behind a flag, off by default: the per-task thinking profiles (`think_profiles`).

Note: the RULES and ACCEPTANCE CRITERIA of mission `ahawr-think-profiles` were copied from `ahawr-lessons-library` by mistake; the mission followed its OBJECTIVE and DESIGN. Lessons stay as released in 0.11.200 (flag OFF).

- The runner flag `think_profiles` in `features_json` is OFF by default (`claude-runner/src/claude_runner/features_config.py`).
  With it off the behaviour is byte-for-byte as in 0.13.100: the request field `think_profile` (`api.py`, `RunBody`)
  stays empty and the task keeps the global policy. With it on, `think_profiles.py` resolves the profile the task
  names against the catalog of the `thinking_json` settings, the `"profiles"` key: a profile name -> variants
  parsed by `think_policy.parse` plus a `cap_steps`; a missing or unknown name resolves to None so the global
  policy is kept, an invalid entry is skipped with the reason logged. The chosen name is stored on the run row
  as `think_variant` (`runs.py`, `store.py`).
- Tests: `test_think_profiles.py` (catalog parsing, unknown or missing name -> None, cap applied to the thinking
  steps), `test_think_profiles_patch.py` (the field is added to the launch request exactly once).
- The n8n side is the patch file `data-tables/ops/think_profiles_patch.py`: it adds `think_profile` to the node
  "Build Worker Run Input" only when the task of the plan carries a `thinking` field. This entry is a proposal
  only: nothing was applied — the patch is not imported into n8n, the live workflow is unchanged, and the flag
  stays off.
- Open point, not changed here: `board_stats.py` does not group the stats by `think_variant` (the column has
  existed in the run store since T001, but a grep of `think_variant` in `board_stats.py` returns no matches);
  grouping the QA figures by variant is a later task.

## 2026-11-03 (0.13.100)

Bug-fix step: the price of the runs of an engine that costs nothing per token (the `strata` provider).

Bugs fixed:

- A Strata run showed a price of a made-up cloud model: Claude Code does not know the model name and prices it with a flat
  fallback table, and the runner priced only the provider `local` by its own table (`runs.py`). A Strata Worker run of 213K
  input tokens showed $1.32; the refactoring mission showed $67 for work that costs nothing per token. The runner now prices
  a provider named in `CLAUDE_RUNNER_FLAT_PRICE_PROFILES` (`provider=profile` pairs; compose default `strata=sonnet`) from the
  token counts of the run's own steps at that one profile, whatever the thinking mode (`LocalPricing.cost_from_events(...,
  flat_profile=...)`), and stores it in `cost_usd` and `details.local_cost` as for `local`. The setting is empty by default in
  the code: with it empty the prices are as in 0.13.0. Rates: the `CLAUDE_RUNNER_LOCAL_PRICE_SONNET` row (2 / 10 / 0.2 / 4 USD
  per million tokens).
- Tests: `test_local_pricing.py` (a flat profile prices every mode alike; it works without the mode mapping; an unknown
  profile gives nothing), `test_config.py::test_flat_price_profiles_parse_pairs_and_default_to_none`. Not covered by a test:
  the run finish itself (the run tests need the fake Claude CLI, which does not run on the Windows host).
- Operator step, done on 2026-11-03: the 98 finished Strata runs were re-priced from their event logs
  (`data-tables/ops/strata_cost_backfill.py`, not in git): 139.39 USD -> 61.61 USD. The runner container is recreated at the
  next mission start.

## 2026-11-03 (0.13.0)

Step: the Hermes engine in the runner, a think proxy for local engines that ignore Claude Code's thinking settings, and
quality gates for the QA review. New functions: middle number + 1 from 0.12.020. Every new function is behind a flag that
is OFF by default; with the flags off the runner behaves as in 0.12.020.

- Hermes as a third engine of the runner: a provider block with `ENGINE=hermes` runs its role through the Hermes gateway
  (`hermes_run.py` is the pure client, `hermes_events.py` maps the poll result to the dashboard entries and failure classes,
  `engine_events.py` holds the classes and text helpers they share, `RunManager._execute_hermes` keeps the run row, events,
  session and result). Flag `CLAUDE_RUNNER_HERMES_ENGINE_ENABLED`; the block keys `HERMES_BASE_URL_VAR`,
  `HERMES_API_KEY_VAR`, `HERMES_START_TIMEOUT_MS`, `HERMES_POLL_INTERVAL_MS`, `HERMES_RUN_TIMEOUT_MS`, `HERMES_MAX_POLLS`
  (the poll loop is bounded by `HERMES_MAX_POLLS`). With the flag off `ENGINE=hermes` is a configuration error as any
  unknown value. Design and mapping: `docs/hermes-engine.md`. Tests: `test_hermes_run.py`, `test_hermes_events.py`,
  `fake_hermes.py`, the engine cases of `test_config.py`.
- Think proxy (`think_proxy.py`, flag `AHAWR_THINK_PROXY`): a provider whose endpoint reports `service: strata` on
  `GET /health` ignores `MAX_THINKING_TOKENS` and the effort settings, so the runner sends its requests through
  `/think-proxy/<provider>`, which adds `thinking: disabled` while the thinking flag file says `off` and forwards the
  client's own credentials; loopback callers only. The engine is found by the endpoint, not by a provider name. The thinking
  policy (`ThinkSwitch`, compaction, stuck detector, price) follows such a provider like the local one
  (`Store.think_providers`). Tests: `test_think_proxy.py`.
- QA gates, both off: the complexity gate (`qa_complexity.py`: function length and nesting by `ast`, C901 by ruff, against a
  saved baseline; thresholds in settings; plugged into `qa_regression.py`) and risk tiers (`risk_tiers.py`: core or
  supporting by path patterns; the report pack lists the changed files by tier). Settings: `CLAUDE_RUNNER_QA_COMPLEXITY_*`,
  `CLAUDE_RUNNER_RISK_TIERS_ENABLED`. Tests: `test_qa_complexity.py`, `test_risk_tiers.py`, the cases of
  `test_qa_regression.py` and `test_report_facts.py`.
- Read-only code audit and baseline of the review mission: `reports/audit-python.json`, `reports/audit-frontend.json`,
  `reports/review-baseline.json`. No code was refactored in this step; the findings are candidates for the cleanup before 1.0.
- A run that ends several turns (background-task notifications resume the process) adds up the turns and the token usage of
  every result instead of keeping the last one (`StreamState.turns_total`, `usage_total`; the run totals of the dashboard).

Bug fixes in this step:

- The QA scenarios `providers_add_key_marker` and `providers_edit_save` opened a dead address and looked for texts the
  Providers screen no longer has; the board opens `#board/providers` directly, and the second `open` is a real reload.
- `handoff.py` imported `RunManager` at run time only for a type, which closed an import cycle with `runs.py`; the import is
  now for type checking only.
- `test_risk_tiers.py` required a file of the operator scripts folder, which is not in git; the check skips that pattern.

Not part of this release: the Codex executor stays uncommitted until it is verified against a live run.

## 2026-11-03 (0.12.020)

Small fix: a provider kept in the database (`board.providers`) now gets its stored `context_tokens` as the context window.
`provider_registry._profile_from_row` ignored the field, so the runs of such a provider (the `strata` provider) had no window
settings: `CLAUDE_CODE_MAX_CONTEXT_TOKENS`, `CLAUDE_CODE_AUTO_COMPACT_WINDOW` and `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` came only
from the llama-server probe. Claude Code did not know the 131072-token window of the model and never compacted; a Worker
run reached 130475 tokens and failed. The row value now goes through `window_env` (the same trigger rules as the probe).
Tests: `test_stored_context_window_sets_the_autocompact_env`, `test_without_a_stored_window_the_env_has_no_window_keys`.
Operator step: set `context_tokens` of the provider (131072 for `strata`) and recreate `claude-runner`; checked live.

## 2026-11-02 (0.12.10)

Small change: the `ahawr-dashboard` container mounts the `qa-runs` volume read-only and sets `QA_RUNS_DIR=/qa-runs`
(`docker-compose.yml`). The board could not see the QA verdicts and captures before, because only the runner and
`ahawr-qa` had the volume. A mission without a QA contract still shows an empty QA panel (the panel lists the scenarios of
the mission plan only). Checked live: the recreated container sees the runs, ports 8701 and 8702 answer 200.

## 2026-11-02 (0.12.0)

Step: the configuration of `hermes_config` and of the missions moves into JSON settings, one per concern, with the legacy
columns as the fallback; the adaptive split is wired into the launch; the dashboard has two ports. New functions: middle
number + 1 from 0.11.930. No column is removed in this release (`docs/config-cutover.md` lists the order and the rollback).

- `roles_json` (Worker, Architect, Reviewer, service: provider, model and per-attempt chains, polling options),
  `thinking_json`, `retrieval_json`, `engine_json` (attempts, retry delays, runner URL, run manager, Telegram chat),
  `features_json` (plan gate, adaptive split, run hygiene) and the mission `overrides_json`. A key given in the JSON wins,
  then the legacy column when it is set, then the code default; an empty JSON keeps today's behaviour. Python cores
  (`roles_config.py`, `thinking_config.py`, `retrieval_config.py`, `overrides_config.py`, `board_engine.py`) with the same
  checks in the browser (`board_roles.js`, `board_thinking.js`, `board_retrieval.js`, `board_overrides.js`,
  `board_engine.js`); the launch window edits them; `GET`/`PUT /api/board/thinking`, `/retrieval`, `/engine` with the
  version check. Operator steps and rollback: `docs/config-*.md`.
- Error rules: a failed poll is matched against `engine_json.error_rules` (first match wins); an empty list keeps the
  legacy rules (`LEGACY_ERROR_RULES`, `RECOMMENDED_ERROR_RULES`, `match_error_rule` in `claude_cli.py`); the rule table is
  in the engine settings.
- Lessons library: the `scope` field and the operator promote route (`POST /lessons/{id}/promote`); the library stays OFF
  (`lessons_enabled`); `claude-runner/docs/lessons_scope.sql` is not applied. Memory layers: `docs/memory.md`.
- The launch script now applies `engine_config_patch`, `retrieval_config_patch`, `overrides_config_patch`,
  `features_config_patch`, `adaptive_split_patch` (also on the report-pack forms of the Worker and Architect input),
  `legacy_columns_optional_patch` (Constants reads a legacy column only when it is set); the mission `overrides_json` is
  handed on by the Mission node. The adaptive flags are read from `features_json`; they are ON in the live
  `features_json`, so the next launch plans the whole mission and splits a task the Worker cannot finish.
- Dashboard on two ports: 8701 loopback only, open and writable; 8702 (`DASHBOARD_LAN_PORT`) with the login and the
  read-only mode (`AHAWR_DASHBOARD_LAN_BIND`, `AHAWR_DASHBOARD_LAN_PORT`).

Bug fixes in this step:

- The QA stack database had no `overrides_json`, `engine_json`, `thinking_json`, `retrieval_json` and `lessons_enabled`
  columns, so every board call of a QA run answered 500 and all UI scenarios failed (`qa/fixtures/n8n_tables.json`,
  `test_qa_table_layout_has_the_columns_the_board_reads`).
- The QA review at a mission end read the poll node of the last loop run only and reported "runner unreachable" after many
  polls; it now finds the finished poll (`qa_review.test.js`, `test_review_reads_the_finished_poll_after_many_polls`).
- `legacy_columns_optional_patch` inserted its role fallback inside `num()` and lacked the roles core; the mission
  `overrides_json` was never passed on by the Mission node; the retrieval and overrides patches clashed on their anchors
  in either order.
- QA fixture names and the `lan_port` check in the dashboard (`dashboard_auth.py`) typed for mypy.
- The QA scenario `mission save blocks a bad JSON policy...` typed into the removed `worker_think_policy` field; it uses the
  `Thinking settings (JSON)` field of the launch window now. The QA failure notice names the scenarios and reasons
  (`QA failed (ui 3 of 20 scenarios):` and the first three) instead of `ui, ui, ui, ...`.
- Known, not fixed: the two QA scenarios of the Providers page fail on HEAD as well (the Providers button is not shown by
  the throwaway dashboard); the dashboard container has no `qa-runs` volume, so the board does not show QA captures.

Checks: see the commit message. Not tested live: the adaptive split on a real task (the flags turn ON at the next launch),
the JSON settings with non-empty values in a running mission.

## 2026-10-31 (0.11.930)

Step: the dashboard on the LAN with a login and a read-only mode, the mobile layout, and the QA agent at the normal mission end.

- Dashboard on the LAN: password login with a signed session cookie, a login page, a rate limit, optional TLS, and the variables `AHAWR_DASHBOARD_BIND`, `DASHBOARD_USER`, `DASHBOARD_PASSWORD_HASH`, `DASHBOARD_SESSION_SECRET`, `DASHBOARD_TOKEN`, `DASHBOARD_HOSTS_EXTRA`, `DASHBOARD_TLS_CERT`, `DASHBOARD_TLS_KEY` (`dashboard_auth*.py`, `dashboard_login.html`, `docs/dashboard-lan-access.md`, `claude-runner/README.md` "Dashboard on the LAN"). A non-loopback bind without auth refuses to start.
- Read-only mode: `DASHBOARD_READONLY=1` answers every write request with 403 and hides the write controls (new mission, edit, queue, stop, providers) in the board and the dashboard; `GET /api/ui-mode` tells the page (`dashboard_auth.py`, `board_readonly.js`, `dashboard.py`). `docker-compose.yml` passes the variables to the dashboard service.
- Mobile layout: the four top blocks no longer stay pinned on a phone, the board scrolls as a page, and the Kanban shows two columns on a narrow screen (`board.css`, `dashboard.html`); manifest and icon for the home screen. The QA contract `ahawr-dashboard-lan-mobile` item C5 is reworded for read-only.
- QA at the normal mission end: the branch `Task Completed After State Save?` led straight to `Approved Result` and skipped QA; it now goes through the final QA nodes (`data-tables/ops/qa_workflow_patch.py`, applied at each launch). The stale QA Review code is replaced when the node exists.
- QA stack in the postgres mode seeds the fixture's providers and models, so the providers screens have data (`qa_stack.py`).

Checks: `test_qa_workflow_patch.py` 41 passed; `test_qa_stack.py`, `test_dashboard.py`, the auth and mobile tests passed; the security tests pass in the `ahawr-qa` container only (the Windows loop blocks the network). Ruff is clean for the changed files. Known and not mine: `test_ops_patches_qa.py::test_all_launch_patches_twice_on_a_fresh_export` fails on the "Advance Task" patch (`await` outside async).

## 2026-10-30 (0.11.920)

Step: a small change. The QA stack gets a provider, so the QA agent can check the providers screens.

- The QA fixture takes an optional `providers` list (each with its models); `board_store_from_rows` creates them in the in-process store (`qa_fixture.py`). The default fixture has the provider `qa-cloud` with two models and a made-up key (no real secret). Tests added (`test_qa_fixture.py`).
- Limit: only the in-process QA stack reads the JSON fixture; the docker and postgres stacks seed by SQL and have no provider yet. The `ahawr-qa` image needs a rebuild before the next agent run.

## 2026-10-30 (0.11.910)

Step: small fixes found while checking 0.11.900 live.

Fixed bugs:

- **A failed mission put back in the queue stayed in the Not completed column.** The drag worked (the queue row was enabled with the retry flag), but the group of a mission came from its status only, so a `failed` mission showed as not completed. A failed or stopped mission whose queue row is enabled with the retry flag now counts as queued (`board.py`, `mission_groups`; test added), and the Kanban moves the card into the Queued column and updates both counters at once (`board_view_kanban.js`; test extended). The missions `strata-engine-check` and `ahawr-search-prewarm`, queued with the retry flag, show under Queued too.
- **The QA agent could not read its captures:** the captures live in the volume `qa-runs` of the `ahawr-qa` container, which the runner did not mount, so the path `/qa-runs/...` did not exist for the agent. The runner mounts the volume read-only (`docker-compose.yml`). First live run after this: 5 items pass, 6 are blocked because the throwaway QA stack has no provider (the fixture does not seed one yet), none fail.

Checks: `node --test tests/*.test.js` 321 pass, 0 fail; `tests/test_board.py` passes; ruff shows no new error in `board.py` and `test_board.py` (4 and 1 old ones).

## 2026-10-30 (0.11.900)

Step: the first live checks of the QA agent and the fixes they found, the board fixes from the operator's screenshots. Bug-fix step with two small functions.

Fixed bugs:

- **The QA agent could not read its captures.** The role runs in `dontAsk` with Read, Glob and Grep and may read only the working directory; the captures are in `/qa-runs`, so all items came back `blocked`. The role now has `--add-dir /qa-runs` (`config.py`; an empty `ADD_DIRS` in the environment no longer drops a profile default).
- **The QA request API refused the layer `agent` (422) and dropped `options`.** `QaLayer` and `QaRequestBody.options`, `check_layers` and the store keep the options; the layer needs the flag `qa_agent`.
- **The QA agent never ran inside a mission:** the `QA Request` node sent no options. `qa_workflow_patch.py` takes an `agent` flag (read from the `qa` options of `roles_json` by `launch_mission.sh`) and adds `options: { qa_agent: true }` to the body, also in a workflow patched earlier; the QA worker runs the agent beside the default run when the flag is on and no layers are named.
- **A Worker kept calling a provider that answered 429.** When the next attempt uses the same model, the failover goes to the first later attempt that uses the local model (`failover_patch.py`, `tests/test_failover_patch.py`).
- **The mission board showed "503" until a manual reload.** The board retries every 15 seconds, at most 20 times, then stops.
- **The redundant "Runs" link on the board and the Providers panel showing in other tabs** (`board.html`, `board.css`).
- **The mission card showed 0 tok/s for a mission whose Worker used a cloud provider.** The speed is counted per side: `tok_per_s_local`, `tok_per_s_cloud` next to the combined `tok_per_s` (`mission_stats.py`, `board_stats.py`); the cards, Kanban, Sprint and Grid show both when both providers took part.
- **The Reviewer could not read a line range** (`sed -n` was denied in `dontAsk`, so the check of a report was blind); `sed -n` is on its read-only list, `sed -i` and redirections stay denied.

Small functions:

- **Drag a not-completed mission into the queue:** in Kanban a card of the column "Not completed" is dragged onto the Queued column (or onto a queued card); the mission is enabled with the retry flag, added when the queue has no row for it, and moved to the drop slot (`board_dnd.js`, `board_view_kanban.js`).
- **A design contract for the mobile dashboard mission** (`claude-runner/qa/contracts/ahawr-dashboard-lan-mobile`, 8 items, the reference image is a capture from before the mission).

Also in this commit (earlier work, flags as before): the compaction request of LiteLLM can run with thinking off (`AHAWR_COMPACTION_THINKING_OFF`, default on in `docker-compose.yml`), the MCP search default, the roadmap files.

Checks: `node --test tests/*.test.js` 321 pass, 0 fail; the touched pytest files (`test_config.py`, `test_qa_worker.py`, `test_qa_workflow_patch.py`, `test_qa_requests_api.py`, `test_failover_patch.py`, `test_mission_stats.py`, `test_board_stats.py`) pass; ruff clean for the touched source files. Old failures stay: `test_board_js_escaping` (`${dash(r.reason)}`), the Windows-path tests, 4 unused imports in `test_mission_stats.py`.

## 2026-10-29 (0.11.800)

Step: the QA agent, the RAG quality tools and the search gate. All new functions are behind flags that are off by default.

- **QA agent** (`qa_contract.py`, `qa_capture.py`, `qa_agent_prompt.py`, `qa_agent_run.py`, `qa_agent_verdicts.py`, role `qa_agent` in
  `roles_config.py` and `board_roles.js`, `docs/qa-agent.md`): a separate thinking-model role with read-only tools (Read, Glob,
  Grep) compares the screens of a mission with an agreed design contract (`claude-runner/qa/contracts/<mission>/contract.md` and
  reference images). The capture is deterministic (Playwright, no model); the agent answers one JSON array and a strict parser
  fails any missing, unevidenced or malformed answer (no false green). The QA request gets the layer `agent`; the flag `qa_agent`
  in the options of the `qa` role is off by default and with it off requests, verdicts and prompts are unchanged. Two contracts:
  Providers and Guards.
- **Fixes found in the first checks of the QA agent:** the capture ignored `QA_STACK_MODE` and asked for docker inside the QA
  container (also in the worker path); a click step is followed by a wait for the network and a settle pause; the DOM text of a
  frame (the dashboard shows the board in a frame) is part of the dump; the Providers contract used a prose step instead of a
  selector; the Guards reference image had no visible text. Not run live with a model yet; the Guards contract needs a stack with
  the Guards tab on.
- **RAG quality** (`search_cli.py`, `retrieval-service` eval and `usage.py`, `docs/rag-quality.md`): an offline set of 90 real
  queries (`ahawr-retrieval-eval run --dataset real`), about 20 variants of query shape, fusion, fragments and cutoff measured on
  the hashing embedder and on e5: none passed the threshold, nothing is changed in the defaults. The search gate
  `AHAWR_SEARCH_SKIP_PATH` (an `ahawr-search` query that is an existing path is skipped) is ON in `docker-compose.yml`; `usage`
  shows precision and recall by role, query type and day. Comparison of rerankers and embedders on CPU (bge, jina, MiniLM, Horizon,
  ettin; bge-small, jina, arctic): none beats e5-small without a reranker (`reports/ahawr-rag-quality-report-ru.md`).
- **MCP servers and masking** (`mcp_search.py`, `mcp_board.py`, `redact.py`, `docs/mcp-search.md`, `docs/mcp-board.md`): an MCP
  server for search and one for the board (reads, plan edits), the local Worker gets the search tool when `mcp_search` is on
  (off by default); secrets are masked in text before it is stored or shown.
- **Failover test** (`test_failover_patch.py`) follows the restore-nodes fix of the failover patch.
- Tests: `test_qa_contract.py`, `test_qa_capture.py`, `test_qa_agent_*.py`, `test_qa.py`, `test_qa_worker.py`, `test_search_cli.py`,
  `test_mcp_*.py`, `test_redact.py`, `test_claude_cli.py`, `test_config.py`; retrieval-service `test_usage.py`, `test_ranking*.py`,
  `test_chunking.py`, `test_context.py`, `test_real_queries.py`, `test_eval_real.py`. On the Windows host `test_search_cli.py` and
  `test_dashboard.py` fail for POSIX reasons (paths, fake CLI); in the QA container `test_search_cli.py` passes and
  `test_dashboard.py::test_board_static_whitelist_pattern` fails (the Guards tab code in `dashboard.html`, from 0.11.400).

## 2026-10-28 (0.11.700)

Small step: every QA scenario is visible in its run.

- **QA scenarios as run events** (`qa_run_record.py`, `dashboard.html`): the run of a QA request now holds one `qa_scenario`
  event per verdict: scenario, layer, verdict and the reason (the blocker, the failed step, the failure reason or the first
  console or network error, up to 400 characters). The events list shows them as QA PASS / QA FAIL / QA SKIPPED / QA BLOCKED.
  Screenshots and logs stay in the QA container and are not shown yet.
- Tests: `test_qa_requests_api.py` (`test_every_scenario_is_an_event_of_the_qa_run`).

## 2026-10-28 (0.11.600)

Small step: QA is visible in the dashboard runs, plus fixes.

- **QA requests as runs** (`qa_run_record.py`, `api.py`): the runner records each QA request as a run of role `qa` (model `scripted`,
  cost 0): opened at the claim, closed with the verdicts (a summary and the failed scenarios in the output, a `qa_verdict` event;
  `failed` on any fail or error). A failing record never stops the QA itself. The QA is scripted (scenarios, API checks, the smoke
  crawl): no model was ever called, so no run existed.
- **Role names in the dashboard** (`dashboard.html`): `qa` is shown as "quality assurance · scenario" and the coming model role
  `qa_agent` as "quality assurance · agent", in the run list, the run header and the group line (filters keep the raw role).
- **Smoke failure reason** (`qa_smoke.py`): a failed smoke verdict names the number of error findings and the first one (it was empty).
- `/api/guards` keeps its previous shape when the guards are off (`edit` and `windows` only with the master switch on).
- Mission `ahawr-qa-agent` queued (a separate thinking-model QA role that checks a mission's UI against an agreed design contract).
- Tests: `test_qa_requests_api.py`, `test_qa_smoke.py`.

## 2026-10-28 (0.11.500)

Small step: providers from the database in runs, a failover for refusing providers, and fixes.

- **Runs use providers of the database** (`runs.py`, `provider_registry.py`, `api.py`): a run whose `provider` has no env block in `.env`
  now takes the provider created in the web UI (base URL and stored key as the Claude Code environment). An env block of the same name
  always wins. Before, such a run went to the default endpoint and failed with `unrecognized_model`.
- **Fetch models for gateways**: the list of a provider on a non-Anthropic address (OpenRouter, LiteLLM) is asked with a Bearer key only,
  so it comes back whole and with prices (it was 20 models in the Anthropic page format, without prices); the real Anthropic list is paged.
- **Failover on 429 and 5xx** (`data-tables/ops/failover_patch.py`, not in git; `docs/roles-config.md`): after two refused retries the Run
  Manager runs the same task on the model the roles chain names for the next attempt, once, in a fresh session; the attempt is not
  counted. Test: `tests/test_failover_patch.py`. Worker retries in hermes_config: 6 tries, delays 60 to 900 s.
- **Repository guide** (`CLAUDE.md`): inputs that live in a container are staged on the host and named in the plan; a Worker that cannot
  find a named input stops in its first attempt with a blocker.
- Tests: `test_provider_registry.py`, `test_board_providers_api.py`.

## 2026-10-27 (0.11.400)

Small step: the Providers and Guards pages, the Worker escalation and fixes.

- **Providers page** (`board_providers_view.js`, `board_providers_form.js`, `board.css`): look of variant A (cards: Connection, API key,
  Models), a Delete provider button (refused with the reason while a role uses the provider; the notice is shown on the page, it was
  hidden before), and the page opens from a Providers tab next to Guards in the dashboard shell (first click after a fresh load works).
- **Fetch models** (`GET /api/board/providers/{name}/available-models`): lists what the provider itself offers (`/models`, `/v1/models`
  for the Anthropic type), with the stored key; the page filters by name and "Free only" (OpenRouter prices, `:free`) and adds the picked
  models with their prices. LiteLLM with a wildcard route lists its own catalogue, not the local models: list the models through the
  llama-server provider instead.
- **Guards page, list and detail** (`board_guards.js`, `guards.py`, `PUT /api/guards/{name}`): per guard an on/off switch, the poll interval
  (1 to 86400 s) and the health window (1h, 24h, 7d) with ok share, checks and errors in the window. Changes act at once (the task of the
  guard starts, stops or restarts) and are kept in `guards_overrides.json` of the state directory. Flag `DASHBOARD_GUARDS_EDIT`
  (OFF by default; the master switch and dry run stay stronger).
- **Escalation block `from_attempt`** (`roles_config.py`, `board_roles.js`, `docs/roles-config.md`): the score rule of `worker_escalate` fires
  only from that attempt on (default 2). The Worker chain in `hermes_config` (all missions): attempt 1 OpenRouter nemotron 550b free,
  attempts 2 and 3 local, attempt 3 on Sonnet 5.5 when attempt 2 scored under 50, attempt 4 on: Sonnet 5.5.
- **Dashboard tabs**: a run that starts or ends no longer pulls the reader from Providers, Guards or Missions to Runs; the list follows
  the live run in the background and only a click or a `#run=` link opens the Runs tab.
- Tests: `test_guards_overrides.py`, `board_providers_view.test.js`, `test_board_providers_api.py`, `roles_cases.json` (shared by Python and JS).

## 2026-10-27 (0.11.300)

Small change: the Providers page and the import from the environment.

- **Providers page as master and detail** (`board_providers_view.js`, `board_providers_form.js`, `board.css`): the providers on the left
  (key state), New provider and the import rows under them; the form of the selected provider, its models and Test/Probe on the right;
  with nothing selected the templates (a template fills in name, API type and base URL). The rest of the board is hidden while the page
  is open; Back to missions closes it. Seven new texts in both languages.
- **Import from the environment works in the dashboard.** The dashboard does not hold the provider blocks of `.env`; the runner lists
  them at `GET /v1/providers/env-proposals` (name, base URL, key set or not; no key value) and the dashboard reads that list. An env block
  without `ANTHROPIC_BASE_URL` is proposed with `https://api.anthropic.com`.
- Tests: `board_providers_view.test.js`, `test_board_providers_api.py`, `test_api_providers.py`.

## 2026-10-27 (0.11.200, lessons library)

New function, OFF by default. Nothing is applied to the database or the live workflow yet.

- **Lessons library** (`claude-runner/docs/lessons.md`, `board_lessons*.py`, `board_lessons_ui.js`, `docs/board-lessons.sql`,
  `data-tables/ops/lessons_patch.py`). When a task is accepted after a failed attempt, or stops at the attempt cap, the runner stores one
  short lesson for the mission, checked against the Reviewer's reasons. The next Worker prompt of the same mission may get up to five of
  them as data. Switches: `lessons_enabled` (hermes_config, OFF) and `lessons_holdout_enabled` (mission config, OFF; every second task is
  the control). The activation steps and the measurement plan are in `claude-runner/docs/lessons.md`, "Activation (operator)".
- **Lessons in the mission and task views.** Routes `GET /api/board/missions/{id}/lessons/stats` and `GET /api/board/missions/{id}/tasks/{task_id}/lessons`; the Lessons panel with the statistics and the alternation switch (with confirm) in the mission view, the lessons given in the task view; `board.html` loads `board_lessons_ui.js`.
- The lessons table `board.lessons` is used when the board runs on PostgreSQL (own connection; the in-memory store with a logged warning when the table is not reachable).

## 2026-10-27 (0.11.200, stuck detector and review calibration)

New functions. The stuck detector is on by default (`0` turns each trigger off); the review calibration ships
with its flag OFF and is not applied to n8n.

- **Review calibration: `task_type` and Reviewer text** (`docs/review-calibration.md`, `data-tables/ops/review_calibration_patch.py`,
  not in git, not applied to the live workflow). An optional `task_type` on each task (`research`, `code`, `docs`,
  `ops`; missing, empty or unknown means `code`). `research` and `docs` tasks get a Reviewer text that checks only
  the acceptance criteria and the facts, not wording or style. `code` and `ops` keep the current Reviewer prompt
  and the `pass` condition. The patch edits the Code nodes `Parse Plan`, `Restore Saved Task State`,
  `Build Reviewer Run Input`, `Constants` and `Retry Current Task`, and is idempotent and anchor-checked.
- **Escalation to the Architect after 3 rejections** (same patch, flag `review_escalation_enabled`, OFF by default).
  Three consecutive stored `review_status` values that are not `pass` set the marker `escalation_to_architect`
  before the retry limit stops the task; the Architect input then gets a short summary of the three attempts
  (at most 300 characters of review feedback each). The routing of the Architect answer and the per-attempt
  `review_status` history are operator steps in the n8n interface; the patch does not change them.
- **Stuck detector for the local Worker** (`think_switch.py`, `config.py`, `api.py`, `claude-runner/README.md`,
  `.env.example`). Two triggers join the loop guard and turn thinking on for `loop_hold_steps` model calls, each
  with its own reason in the `thinking_switch` event:
  - `no file edit in N model steps`: after the first 6 model calls, `CLAUDE_RUNNER_THINK_STUCK_NOEDIT_STEPS`
    (default `12`) model calls without an `Edit`, `Write`, `NotebookEdit` or a `Bash` command with `>` or `sed -i`.
  - `the same error K times in a row`: `CLAUDE_RUNNER_THINK_STUCK_ERRORS` (default `3`) tool errors with the same
    first 160 characters, among the last 16 errors of the run.
  - Shortcut: the edit check reads only the last 256 KB of the run log, so an edit older than that is not seen.
- **Tests:** `claude-runner/tests/test_think_switch.py` (the no-edit, error and default-value cases), and
  `claude-runner/tests/test_review_calibration_patch.py` (anchors, idempotency, a failing anchor writes nothing;
  skipped when `data-tables/ops` or the export is missing).

## 2026-10-27 (0.11.110)

Small change: the providers in the web UI are switched on, with the provider keys encrypted.

- `cryptography` is a runtime dependency of `claude-runner` (`pyproject.toml`).
- `CLAUDE_RUNNER_PROVIDERS_DB=1` on `claude-runner` and `ahawr-dashboard` in `docker-compose.yml` (`litellm_sync` stays off).
  The tables `board.providers` and `board.provider_models` exist in the n8n database and `board_operator` has the
  grants on them.
- The keys are stored in `/secrets/provider-secrets.json` on the new volume `ahawr-provider-secrets`, shared by both
  containers, encrypted with a Fernet master key from `CLAUDE_RUNNER_SECRETS_KEY` (host `.env`, back it up).
- `docs/providers.md` section 10 records the decision, section 12a the activation steps.

## 2026-10-27 (0.11.100)

Bug-fix step. No new functions.

Fixed bugs:

- A Worker that compared its files with HEAD wiped the uncommitted edits of the whole working tree three
  times on 2026-10-26 and 2026-10-27 (a `git stash` followed by a dropped stash, six path stashes, and
  `git show HEAD:<file> > <file>` for twelve files). The runner log of the Worker runs showed the commands.
  - The Worker profile now denies `git stash`, `checkout`, `restore`, `reset`, `clean`, `switch`, `rebase` and
    `apply` (also as `git -C <dir> ...`) and writing `git show` output to a file, next to the existing
    `commit` and `push` denial.
  - Before every Worker run the runner keeps a restore point of the tracked changes under
    `refs/ahawr/snapshots/<run_id>` (`git_snapshot.py`, `git stash create`: the tree and the stash list stay
    untouched; the newest 100 are kept; flag `CLAUDE_RUNNER_WORKER_GIT_SNAPSHOT`, off in the code and on in
    `docker-compose.yml`). A file comes back with `git checkout <ref> -- <file>`.

## 2026-10-27 (0.11.0)

New functions. Every one is behind a flag that is off by default; with the flag off behaviour is unchanged.

- **Host actions** (`HOST_ACTIONS`, `host_actions.py`, `docs/host-actions.md`): a task or the dashboard asks the
  runner to recreate or restart a container (`POST /v1/host-actions`). A whitelist decides the service and the
  tier: automatic for the dashboard and helper services, operator confirmation (Telegram notice and the dashboard
  Control tab) for `claude-runner`, n8n and llama. No task runs `docker` or touches the Docker socket.
- **Queue from the board** (`QUEUE_FROM_BOARD`, on by default, `0` turns it off): the queue shell reads the next
  mission from `board.queue` through `queue_board.py` and falls back to the static list. A mission that never
  ran (no Live State row yet) is taken from the board's queued group instead of being skipped.
- **Providers in the web UI** (`providers_db`, `litellm_sync`, `docs/providers.md`): provider type (API
  compatibility), models, prices and write-only API keys on a Providers tab; `/api/board/providers`, the provider
  registry in the runner, a secrets file (mode 0600, Fernet encryption when `cryptography` and a key are present)
  and LiteLLM route sync. Keys are never stored in the database or returned by the API.
- **Report pack** (`ahawr-report-pack`, `report_facts.py`, `GET /v1/report-facts`, `report_pack_patch.py`, flag
  `report_pack`, off): a generated facts pack for mission report tasks, a Reviewer rubric with a threshold, and a
  Telegram notice after two failed report attempts. The patch is in the live workflow; the flag is off and the
  cloud Worker for reports is not configured yet.
- **Telegram task position**: notices read `Task 27 of 29 (T027)` and, for a split plan, the part numbers
  (`telegram_progress_patch.py`, imported into the live workflow together with the report-pack patch).
- QA: the Postgres stack mode, the provider scenarios, DELETE with the version in the query, a secrets file
  in a temporary folder for the throwaway dashboard.

Known open items: 11 container tests fail for reasons outside this step (POSIX process groups, the static
whitelist test, the guards route, the queue dry run); the LiteLLM sync was not run against a real LiteLLM; the
design text of `docs/providers.md` sections 9, 10 and 15 still says "design only".

## 2026-10-23 (0.10.100)

Bug-fix step after the first real run of the QA container and a check of the whole QA path. No new
functions.

Fixed bugs:

- The QA container found its data (scenarios, fixtures, baselines) next to the installed copy of the
  code, where it does not exist (`no scenario files`). The container now runs the code from the
  read-only repository mount (`PYTHONPATH` in the `ahawr-qa` service).
- QA verdicts and screenshots were written into the read-only repository mount. New `QA_RUNS_DIR`
  (`qa_stack.QA_RUNS_DIR`, used by the runner, the stack and the CLI) points them at the writable
  `qa-runs` volume; `Dockerfile.qa` creates the folder with the user `node` as owner.
- The QA panel scenario failed on the Docker stack: the seeded verdict files lay on the host and the
  dashboard container could not see them. The folder is now shared with the dashboard container read-only.
- The QA worker moved from the retired `data-tables/ops/qa_worker.py` to `python -m claude_runner.qa_worker`
  (host mode, Docker stack).
- Role colours in the dashboard follow the logo (Architect amber, Worker orange, Reviewer violet,
  QA rose, Retrieval teal); QA no longer shows teal.
- The `ahawr-qa` service moves to the compose profile `qa-container` and the runner port 8700 stays
  published on 127.0.0.1: the in-process stack fails 9 of 17 UI scenarios that the Docker stack passes
  (Kanban order, stale-version message, Grid sort, launch settings), so UI QA keeps running on the
  host until the in-process stack is at parity. The API layer passes 49 of 49 in the container.
  See `claude-runner/docs/qa-container.md`.

## 2026-10-23 (0.10.0)

New functions of the missions that ran since 0.9.0: the workflow features as one JSON setting, all of QA
(a request queue that works, its own container, three layers, a smoke crawl), the Worker model by attempt
with an escalation block, and fixes found by the QA scenarios and the operator. Every new switch defaults
to off; with the switches off behaviour is unchanged. The release also takes the two missions that were
planned as 0.11.0 (the QA container and the QA layers): their code is in, their activation steps are the
operator's (see the reports in `reports/`).

- **Features config** (mission ahawr-features-config). `features_json` in `hermes_config` and the optional
  `mission_features_json` hold the workflow features (adaptive split, plan without truncation, run hygiene)
  as one JSON setting, validated by `features_config.py` and `board_features.js`; a Features section in
  the launch settings window (a row per feature plus the free JSON); the split patches are anchored
  edits; Telegram notices show the position of the task and of the part. `claude-runner/docs/features-config.md`.
- **QA gate** (mission ahawr-qa-gate). QA runs on the host through a request queue in the runner
  (`qa_requests.py`, `/v1/qa/requests`, claim and result) served by the host worker `qa_worker.py`; the
  workflow asks and waits with QA nodes; a failing QA sends the mission back at most twice, a blocked
  QA never rejects (fail-open or fail-closed by setting). The runner port is published on 127.0.0.1 only.
  Mode per `roles_json` (`qa.options.mode`: off, final, ui_tasks, nightly).
- **QA container** (mission ahawr-qa-container). `claude-runner/qa/Dockerfile.qa` (Chromium, pytest, ruff,
  mypy, node; non-root; no Docker socket) and `qa/compose-qa.patch` (service `ahawr-qa`, read-only root,
  tmpfs, `qa-runs` volume); the stack mode `inprocess` for the UI and API layers
  (`qa --stack docker|inprocess`); the dashboard fixture `DASHBOARD_QA_FIXTURE`; the worker moves into
  the package (`claude_runner.qa_worker`). Not built or started by the mission: `docs/qa-container.md`.
- **QA layers** (mission ahawr-qa-layers). One request runs up to three layers: `regression` (pytest, node,
  ruff, mypy against a per-project baseline), `api` and `ui`; each layer has its own verdict, a failing layer
  does not skip the others; opt in with `layers` in the `qa` options (default `["ui"]`). The QA panel on
  the mission page reads the verdicts grouped by layer. `docs/qa-layers.md`.
- **QA smoke crawl** (mission ahawr-qa-smoke). `python -m claude_runner.qa smoke`: opens the board, follows
  its links and the first three missions, clicks each control once within bounds (40 pages, 25 clicks per
  page, 10 minutes), never clicks the destructive list of `qa/smoke_seeds.yaml`, refuses hosts other than
  127.0.0.1, localhost and `qa-` containers. Detectors: console and page errors, responses >= 400, null or
  undefined in URLs, a mutation without the dashboard header, bad text, hidden messages, overflow, raw
  i18n keys, no-effect clicks. Off by default (`qa.options.smoke`). Known gap: a click crawl does not
  reproduce the three replayed bugs (a drag and a forced 409 are needed); the proposal is in the report.
- **Worker model by attempt and escalation.** `roles_json` sets the model per attempt (Haiku, then the
  local model, then Sonnet); the new key `worker_escalate` (`model`, `above_steps`, `below_score`) moves a
  task to a stronger model after a heavy task: a retry after more than `above_steps` steps with a score
  below `below_score`, or a whole split part whose split came from that many steps (the split writes
  `split_steps`). Validated in `roles_config.py` and `board_roles.js`. `docs/roles-config.md`.
- **Board store reconnects.** The dashboard rebuilds an unavailable board store (the database that starts
  after it) at most every 5 seconds, a lost connection counts as unavailable, and the board shows a loading
  note and retries a 503 for about 20 seconds instead of a permanent offline message.
- **Kanban.** An interrupted mission that stays in the queue waits in Queued instead of Running
  (`RUNNING_STALE_HOURS`); the board queue is synchronised with the queue shell.
- **Telegram relay in the dashboard container**; the host relay is retired.

Fixed bugs:

- Saving the Features section of the launch settings failed with 409: the `hermes_config` version was sent
  with a `Z` suffix and compared with `+00:00`.
- `PUT /api/board/features` and `PUT /api/board/roles` answered 500: the changelog audit could not
  serialize the timestamps of the `hermes_config` row (`board_pg._audit`).
- The QA runner step `type` with `replace` called a Playwright method that does not exist.
- The Features textareas had no accessible name (`aria-label`), so scenarios could not find them.
- The QA fixture schema lacked the `features_json` column.
- The smoke crawl waited 30 seconds for a control that a re-rendering page had removed (all controls are
  now read in one call) and never visited mission pages.
- A QA scenario clicked Next on the Review page, where the button reads Save changes.

## 2026-10-21 (0.9.0)

New functions of the missions that ran since 0.8.0: the QA role with its stack and runner, the
guards moved into the dashboard with their own tab, the per-attempt worker chain, and fixes found
by the QA scenarios. Every new switch defaults to off; with the switches off behaviour is unchanged.

- **QA role** (missions ahawr-qa-acceptance, ahawr-worker-attempt-chain). `python -m claude_runner.qa
  stack|run|nightly`: a throwaway Docker stack (`qa-*` containers with the four n8n data tables and
  a fixture board), a Playwright runner that clicks through the dashboard like a user (14 scenarios in
  `claude-runner/qa/scenarios`: Kanban drag-and-drop and conflict, settings, plan edit, language,
  guards strip and others), a verdict JSON per run and QA panels on the board. QA is OFF by default
  and is not yet connected to the workflow (the workflow patch follows `ahawr-features-config`).
  The Worker chain (`roles_json`): provider and model per role and per attempt (cloud first, local
  retries) read by the launch settings window and the workflow. See `claude-runner/docs/qa-acceptance.md`.
- **Guards moved into the dashboard container** (mission ahawr-guards-migration). New guards
  `mission_notice`, `idle`, `queue_restart`, `host_heartbeat` and `tg_relay` (the Telegram long-poll
  relay) in `guard_queue.py`, `guard_restart.py`, `guard_heartbeat.py` and `guard_relay.py`; dry-run
  mode and automatic disabling after three errors in a row; a host launcher `queue_launcher.py` that
  executes a restart request written by the container; heartbeat lines in `docker_watchdog.ps1` and
  `gpu_power_governor.py`. Cut over by the operator: `tg_relay` runs in the container; the notice
  guards wait for a host publisher of the queue log (`board.queue_log` is not fed yet), so
  `queue_watch.py` stays on the host. What cannot move (restart of the queue shell, `taskkill`,
  PowerShell, Docker Desktop) is listed in [`docs/guards.md`](docs/guards.md).
- **Guards tab** (`DASHBOARD_GUARDS_TAB`, off by default). A third dashboard tab next to Runs and
  Missions with three views (cards, flow diagram, timelines), a history of the last 500 checks per
  guard saved to the state volume, and `GET /api/guards/history?window=1h|24h|7d`. All texts are
  board i18n keys in English and Russian. With the flag on the old strip above the tabs is hidden.
- **Logo and diagrams:** the Result gear is replaced by a QA gear (rose, bug icon) in `mark.svg`,
  `logo.svg`, `favicon.svg`, `banner.svg` and `flow.svg` (`scripts/make_logo.py`).
- **Fixed bugs:** the settings window could not save a mission's launch settings when the mission had
  no config row yet; the Kanban version-conflict message was invisible; the mission cost was not shown
  in the report rows; Telegram notices vanished (silent retries with an unchecked chat id).
- **Store:** the Postgres board connection no longer uses prepared statements
  (`prepare_threshold=None`), which broke after the database restarted.
- **Docs:** `docs/config-columns-plan.md` (plan to move the `hermes_config` columns into JSON),
  `docs/guards.md` sections for the migration and the Guards tab.

## 2026-10-21 (0.8.0)

New functions of the missions that ran since 0.7.400: the guard supervisor in the dashboard,
thinking control for cloud runs, adaptive split of wide plans and tasks, and the agent guide.
Every new switch defaults to off; with the switches off behaviour is unchanged.

- **Guard supervisor in the dashboard app** (mission ahawr-guards-in-dashboard).
  `GuardSupervisor` (`guards.py`) is created in the dashboard `lifespan`, started there and
  stopped at shutdown. With `DASHBOARD_GUARDS` unset no guard task runs; with
  `DASHBOARD_GUARDS=1` each registered guard runs in its own task. `GET /api/guards` is
  read-only like the other dashboard read routes and returns `enabled`, `dry_run`, `running`
  and, per guard, `name`, `status`, `last_run`, `last_result`, `last_action`, `error_count`;
  no environment values. `.env.example` lists the variable names without values
  (`DASHBOARD_GUARDS`, `DASHBOARD_GUARDS_DRY_RUN`, `DASHBOARD_TELEGRAM_BOT_TOKEN`,
  `DASHBOARD_TELEGRAM_CHAT_ID`). See [`docs/guards.md`](docs/guards.md).
- **Cloud thinking control** (mission ahawr-cloud-thinking-control). `CLAUDE_RUNNER_CLOUD_THINK`
  (default off, `config.py`): when on, each cloud attempt runs with the policy's per-attempt
  mode (first attempt `first[0]`, retry `retry[0]`), each attempt as a fresh CLI process.
  `cloud_think.py` holds the mapping; `claude_cli.py` passes the mode to the child env
  (`CLOUD_THINK_ENV_VARS`). See [`docs/cloud-thinking.md`](docs/cloud-thinking.md).
- **Adaptive split** (mission ahawr-adaptive-split). Three switches in `hermes_config`
  (`adaptive_split`, `plan_no_truncate`, `run_hygiene`), all off:
  - *Plan gate* (`plan_gate.js`): flags wide tasks; a plan of more than `max_tasks` (15) tasks
    is no longer cut silently but cut into 2-5 parts at phase boundaries (a part may reach
    `max_tasks_hard`, 30), each part its own mission; a plan needing more than 5 parts is
    refused.
  - *Runtime split* (`shouldSplit`, `task_split.js`): a task that timed out, had 2 compactions
    or 150+ steps is replaced by 2-4 narrower tasks with letter-suffixed ids (T013A); at most 6
    splits and 40 tasks.
  - *Run hygiene*: a new run cancels the previous run of the same session.
  - Runner: the run summary gains `compactions`, `steps`, `edits`, `files_changed`; cancel,
    interrupt and timeout kill the whole process group; superseded queued runs never start; a
    watchdog ends hung children and orphans (`child_hung`, `orphan`); task-id parsers accept
    letter suffixes.
  - Ops: `data-tables/ops/adaptive_split_patch.py` (idempotent, not applied to the live
    workflow) and `mission_lint.py`. See [`docs/adaptive-split.md`](docs/adaptive-split.md) and
    [`docs/mission-authoring.md`](docs/mission-authoring.md).
- **Agent guide.** `CLAUDE.md` (loaded for every Worker, Reviewer and Architect run) and
  [`docs/naming.md`](docs/naming.md); the plan of the code review and refactoring after 1.0 is
  [`docs/review-refactor-plan.md`](docs/review-refactor-plan.md).

## 2026-10-19 (0.7.400)

Bug-fix release: Kanban drag-and-drop and the queue; the Projects layout; the mission number in the Grid.

- **Fixed: cards could not be dragged in the Kanban** (four causes). (1) The `board.queue` table was empty (the live order lives in `real_queue.sh`), so there was nothing to move: it is filled with the waiting missions in the script order. (2) The drag request, the Lanes task reorder, task edits and the Thinking calls were sent without `X-AHAWR-Dashboard` and got 403; a test now checks that every mutation fetch of the board carries the header. (3) Moving, adding and removing queue rows ended with a duplicate-key error (500): the positions are shifted through negative numbers now. (4) The queue version check compared with a stamp kept in the process and gave a false conflict; it compares with the database now. The screen no longer waits for the slow redraw of the hidden queue list after a move, and the Queued column is drawn in the queue order.
- **Fixed: the mission rows of a project card** were unevenly aligned (status, name, tasks and hours); they sit in columns now, the card has more room.
- **Grid:** a `#` column with the number of the mission (its row in the missions table, `number` in `GET /api/board/summary`), sortable; the alias stays in the ID column.
- Queued mission `ahawr-qa-acceptance` (QA by user-level UI scenarios on a throwaway stack; at the end of a mission and nightly, not after every task); roadmap item added.

## 2026-10-19 (0.7.300)

Bug-fix release: mixed languages on the board; the Grid sorts by id and shows dates.

- **Fixed: the tab names above the board stayed Russian** after English was chosen (`dashboard.html`); they follow the board language now (and switch at once).
- **Fixed: texts in one language only.** The task editor was Russian only; task cards and the task page, Thinking, Readiness and History panels (titles, buttons, table headers, confirmations, errors, task and check statuses) were English only. All use the translation tables now (`L(key, English)` in the modules, the English text stays the fallback). The server text "not enough data, N more attempts per variant needed" is English and shown in the board language; server notes (CLAUDE.md, host check, database unavailable) are English.
- **Fixed: new Russian texts never reached the board.** `GET /api/board/i18n` filled the keys missing in the database only for English; a key added to `board_i18n_ru.json` after the first seeding stayed English in the Russian mode. Every shipped language is filled now, a text edited in the translation editor still wins. A test checks that the English and Russian tables have the same keys.
- **Grid:** the columns ID, Started and Last activity with sorting by a click on the header (a mission without a date goes last). The dates come from the first and the last event of the mission in the event log (one query for the whole board, `mission_times()`), for a mission without events from the creation of its row. Kanban cards show "since <date>". `GET /api/board/summary` carries `started_at`, `last_at` and `created_at`.

## 2026-10-19 (0.7.200)

Bug-fix release: task statuses of the board and the Sprint view.

- **Fixed: accepted tasks were shown as rejected.** `_derive_status` (`board.py`) compared the Reviewer's free text (`review_reason`) with "pass" instead of the verdict `review_status`, so every task the workflow had moved past was "not_accepted" (the summary showed "rejected"). Lanes had all old tasks in the Rejected column, Sprint and the Kanban chips counted "0 out of N". The status is derived from `review_status` now, as in `TaskStatuses.derive`; the test data of `test_board_api.py` carries a real verdict.
- **Fixed: the Sprint view opened an empty mission.** The backlog was sorted alphabetically and the first queued mission (without a plan, "0 out of 0") was selected. Running missions come first now, then the queue in its order; the running mission is selected. A mission that the Architect has not planned yet says so; the thinking share of the KPI tile is filled.

## 2026-10-19 (0.7.100)

Bug-fix release: the launch settings window showed empty fields, and the board read and wrote the wrong hermes_config profile.

- **Fixed: the launch settings fields were empty.** The form showed only the mission's own config, which is empty for most missions; models, providers, attempts per task, max tasks and the thinking policy come from the hermes_config profile. `GET /api/board/missions/{id}` has a `defaults` object now (a whitelist of the profile keys, no chat ids or URLs); an empty field shows the default as grey placeholder text, the summary card shows the effective values.
- **Fixed: `PgBoardStore.hermes_config()` read an arbitrary row.** The table has several profiles (`default`, `test`, `openrouter`, `opencode`, `claude-code`); the read took the first row and `update_hermes_config` ran an `UPDATE` without `WHERE`, which would have changed every profile. Both use the `claude-code` profile now.

## 2026-10-19 (0.7.0)

New function: the launch settings of a mission are edited in a window with steps (mockup `claude-runner/docs/board-mission-edit-mockup.html`), and the n8n data tables no longer bloat.

- **Launch settings window** (`board_edit_win.js`): the form of the mission page is replaced by a summary card and the button "Edit launch settings". The window has four steps (Mission; Execution from "attempts per task" with Worker, Reviewer and Architect as one line "model + provider"; Context; Review with the before/after table and "Save changes"), a progress bar, an "unsaved changes" badge, expand (⤢), Esc/✕ with a discard question, and pauses the auto-refresh while it is open. The form controls are moved into the window, so reading, the dirty check and the save route are the old ones. English and Russian texts.
- **Fixed: the data tables of n8n grew to 170 MB** (limit 200 MB, a warning in n8n). The board kept one Postgres connection without autocommit, so the first read left a transaction open for hours; it pinned the vacuum horizon and "Autonomous Agent Task State" (196 rows) took 154 MB. The connections of `board_pg.py`, `board_ops_store_pg.py` and `board_ops_livestate.py` use autocommit now (writes stay in explicit `transaction()` blocks); the two tables were shrunk with `VACUUM FULL` (154 MB → 0.7 MB).
- **Removed from the repository** (`docs/`): everything that was produced by mission runs, not written as documentation of the stack: the cheaper-retries notes and design, the cold-prefill analysis and part A, the compaction analysis, the prefill profile, the retrieval worklog and its fixture, and the whole `docs/telegram/` folder (findings, reviews, test logs). The documentation that stays: `docs/retrieval/{ARCHITECTURE,EVALUATION,INTEGRATION,ROADMAP}.md`, `telegram-bot.md`, `thinking-control.md` and the roadmap page. The files are in the git history.
- The next step, the rename of `claude-runner` to `ahawr-runner`, moves to 0.8.0.

## 2026-10-19 (0.6.100)

Bug-fix release: the board looks like the agreed mockup (`claude-runner/docs/board-views-mockup.html`) and the mission screen no longer breaks.

- Kanban, Lanes, Sprint and Grid had no styles of the mockup in `board.css` (only Projects had); they are styled now (cards with a state stripe, lane notes by state, sprint columns, KPI tiles, the grid table with task segments), light and dark.
- The mission and task screens replace the queue list and the view body and the whole page scrolls (before, the queue list stayed on top and each panel got a thin slice of the height); going back to a view hides them.
- The mission screen is split into pages with a tab bar and a Back/Next pager (`board_tabs.js`): Launch, Tasks, Thinking, Readiness, History, CLAUDE.md; the launch form is a card with labels on the left; the page is remembered per browser tab.
- The "Runs" links of the board open in the top window: inside the board frame they loaded the dashboard a second time (a doubled side menu).

## 2026-10-19 (0.6.0)

The mission board: four missions in one release (board-ui2, ops-control, board-views, board-views-2), new functions, so the middle number rises.

- **Operations control** (`board_ops_*`): process control and loop protection from the board, schema in `docs/board-ops-schema.sql`, notes in `docs/board-ops.md`.
- **Task cards and plan editing** (board-ui2): task cards with stats and attempts, plan editor, thinking panel, readiness checks and history; notes in `docs/board-part2-notes.md`.
- **Board views** (`docs/board-views.md`): `GET /api/board/summary`, project rules (`GET`/`PUT /api/board/project-rules`), the Projects, Kanban, Lanes, Sprint and Grid views, task ordering by dependencies (`board_order.js` and `board_order.py`), `POST /api/board/missions/{id}/tasks/reorder`, `POST .../tasks/{task}/dependencies`, `GET /api/board/missions/{id}/timeline`, `GET /api/runs?mission=`.
- **Translations**: English and Russian tables (`board_i18n_en.json`, `board_i18n_ru.json`), `GET /api/board/i18n`, a translation editor.
- Run list of the dashboard shows provider, kind, title and tok/s of remote runs (`remote_manager.py`); mission cards of the queue have their own CSS.
- Fixes found while releasing: the static route did not serve names with digits (`board_i18n.js` gave 404 and broke the whole board, now covered by a test); the i18n scripts load before the scripts that use them and `BoardI18n.load` no longer needs `getJSON` to exist; `BUNDLED_EN` lacked 8 keys (`board_i18n.test.js` was red); the summary route no longer reads the runner for every mission before it answers (figures are filled in the background, task lists are cached; a cold call took 100 s, a warm one now takes about 3 s); the board opens on the Projects view and the old flat queue list is hidden behind the views (it requested ~175 URLs per refresh).
- Known open points: the Postgres board connection is not rolled back after an SQL error (InFailedSqlTransaction poisons it until a restart); the Windows host fails 63 tests of files outside this release (POSIX fake CLI and `/d/...` paths), they are meant for Linux; the Playwright e2e of the new views was not run to the end.
- Mission `ahawr-dashboard-board-views-2`: T015 (the Russian report) failed review four times; the operator wrote the report (`data-tables/ops/_reports/board-views-2-report-ru.md`) and closed the mission.

## 2026-10-18 (0.5.510)

Small step (documentation and images, no runtime code changed).

- New logo set in `docs/img`, built by `scripts/make_logo.py`: `banner.svg`, `logo.svg`, `mark.svg`, `favicon.svg` and `flow.svg`. The mark is a ring of six meshed gears around the n8n axis (Missions, Architect, Retrieval, Worker, Reviewer, Result), the legend of the banner has the same colours and abstract descriptions (roles, not models). The "How a mission runs" scheme uses the same colours. The roadmap page has the favicon.
- README "Versioning": the scale of the last number is complete (+100 a bug-fix release, +10 a small change, +1 a tiny one).

## 2026-10-18 (0.5.500)

Fixed bugs in the roadmap and the README figures (documentation only, no runtime code changed).

- Fixed: "Missions in the queue" counted the missions of other projects (JSA, the llama.cpp fork) and the finished ones: 34. `scripts/make_roadmap.py --from-queue` now counts only the missions whose working directory is this repository (7 completed, 14 still in the queue).
- Fixed: the roadmap listed work of other projects (JSA missions, llama.cpp server and benchmark missions, the prefill-kernels failure and the GPU power sweep). The roadmap is the AHAWR roadmap only; those items are removed, the later phase is "Parallel missions and Hermes parity".

## 2026-10-18 (0.5.400)

Documentation step (no runtime code changed): the link to the published roadmap page is in the quick links at the top of `README.md` (before it was only in the "Where we are" block).

## 2026-10-18 (0.5.300)

Documentation step (no runtime code changed).

- The roadmap page is published with GitHub Pages from `main`, folder `/docs`: https://sa1avatus.github.io/n8n-agent-orchestrator/roadmap.html (`docs/index.html` redirects to it, `docs/.nojekyll` keeps the Markdown files in `docs/` as plain files). `README.md` and `ROADMAP.md` link to it; `docs/roadmap.json` has the new `page_url` field.
- The open decisions of the roadmap no longer list the key rotation (an operator note that does not belong on a public page).

## 2026-10-18 (0.5.200)

Documentation step (no runtime code changed; the version number moves by 100 as for a fix release because the middle number is kept for the 0.6.0 board views release).

- `README.md` has a new front page: banner, quick links, the figures table, the mission flow diagram, what is inside, where we are, quick start and the documentation index. The old introduction is kept under "About"; the rest of the README is unchanged. The figures table and the "where we are" block are generated.
- New `ROADMAP.md` and `docs/roadmap.html` (a self-contained page: Graphite-and-Amber, light variant for light systems, timeline with expandable milestones). Both are built from `docs/roadmap.json` by `scripts/make_roadmap.py` (`--check` tells when they are stale, `--from-queue` fills the mission counts from the queue on the operator machine); the page template is `scripts/roadmap_template.html`.
- Images `docs/img/banner.svg` and `docs/img/flow.svg` (no external fonts).
- Rule: every project keeps a `ROADMAP.md`, updated in the same commit as the changelog entry.
- Telegram task notice: "(out of N)" instead of "(from N)" in `AHAWR_v13.json`, `AHAWR_v13_ClaudeCode.json` and the patch scripts that re-apply the wording at every mission start.

## 2026-10-17 (0.5.100)

Bug-fix step (dashboard).

- Fixed: the runs page could not be scrolled to the end of a run. 0.5.0 put the run view into a new `#runview` block inside `#main`; neither was a flex column with `min-height: 0`,
  so the event ledger grew to its full height (3 900 px and more), and the page (`overflow: hidden`) cut it at the window edge. A run looked frozen at its first minutes while it went on
  (seen on `TASK T017`: the last visible row was step 5 of 43). `#main` and `#runview` are flex columns with `min-height: 0` again; the ledger scrolls inside the window.
- Fixed: the polling of one run stopped for good after a drawing error or a request that never answered (the timer was set only after a successful draw). A drawing error is now shown in the
  header and logged, the polling goes on; every `GET` of the page gives up after 25 s.
- Fixed: a `#board` link was read as a run filter (`/api/runs?board=` answered 400) and the board tab was left collapsed to a strip when the page was opened on it; the board tab owns its hash now.
- Added the approved design of the board views as a reference for the next board missions: `claude-runner/docs/board-views-mockup.html`.

## 2026-10-17 (0.5.0)

New functions: the mission board in the dashboard, board statistics over HTTP, a retrieval request that never waits for the index sync.

- **Mission board** ("Миссии" tab of the dashboard, `/static/board.html`; mission `ahawr-dashboard-mission-board`, 30 tasks). Missions of the n8n tables as cards in five groups
  (running, queued, finished, not finished, disabled) with task n of N, attempts, time, tokens, cache share, cost, speed and thinking share; the figures are loaded after the
  first draw, three cards at a time. Queue cards move with drag-and-drop or "выше/ниже" buttons (a running card is not draggable; the server refuses a stale version with 409).
  A mission opens as a form "Конфигурация запуска" (name, objective, rules, acceptance criteria, folder, enabled, attempts 3/5/10, models and providers per role, max tasks,
  Worker thinking policy and `from_task`, retrieval corpora, hints, required files): "Сохранить" shows the diff of the changed fields only, asks to confirm and sends only those
  fields with the expected version; "Сбросить"; "Скопировать из другой миссии". A CLAUDE.md editor with four templates (large file, where the data is, what not to do, GGUF) shows
  whether the text goes to the folder or stays in the config. "Новая миссия" takes another mission or a stored template as the pattern. All values are escaped (`esc()`, `textContent`).
- Board backend `/api/board` (`board_api.py`, `board.py`, `board_pg.py`, `board_plan.py`, `board_ready.py`, `board_stats.py`, `board_think.py`): store interface with an in-memory and a
  Postgres implementation (schema `board`, role `board_operator`; `claude-runner/docs/board-schema.sql`, `board-role.sql`), server-side guards (a task that ran cannot be edited),
  optimistic locking, `board.changelog` with rollback, readiness checks, thinking-policy validation and per-variant statistics, mission statistics linked to runs. The dashboard gets
  the DSN from `DASHBOARD_BOARD_PG_DSN` (docker-compose passes it, `.env` holds it). Documents: `claude-runner/docs/board-*.md`.
- `remote_manager.py`: the dashboard has no runner database, so the board statistics read runs, events and sessions over the runner HTTP API (finished runs are cached;
  a finished mission's figures are kept for 10 minutes).
- Retrieval: `RETRIEVAL_SYNC_WAIT_SECONDS` defaults to 0 (was 15): a request answers at once from the current index and the sync runs in the background (-1 keeps the
  synchronous mode). The usage metric accepts task ids with a letter suffix (`T013A`).
- Mission reports (`docs/*mission-report*`) are no longer in the repository; `docs/mission-reports/` is ignored.
- Checked with Playwright (35 checks on the live dashboard: tabs, groups, statistics, drag-and-drop and buttons, the form, diff and save, 409, CLAUDE.md, templates of a new
  mission, XSS values, 503, mobile width, dark theme). The check found and fixed before the release: the queue read failed for a version method of the Postgres store (400); table
  names with capital letters were not quoted (every Postgres call failed); an empty plan of a mission being planned failed the whole list; the board statistics needed a local
  run manager the dashboard does not have; the cards loaded one by one (about 30 s) and the queue render was replaced by the mission render because the board scripts shared one
  global scope (each file is wrapped now); text fields were number inputs; the diff listed every list and number field as changed and saved lists as text; the CLAUDE.md editor was
  never called and failed on a missing file; the new-mission form crashed and was removed by the redraw; the dashboard rewrote a `#board` link into a run filter and left the
  board pane collapsed to a strip.
- Known gaps (not in the 30 tasks of the mission): the task cards view of a mission (per-task figures and editing), the thinking-policy statistics and layout preview, the
  preflight / backup / rollback screens and the queue-to-`real_queue.sh` apply step are in the API but not in the page yet; the board queue table starts empty.

## 2026-10-15 (0.4.200)

Bug-fix step (retrieval).

- Fixed: the retrieval lexical query took minutes on large corpora. A task text gives 64 terms joined by OR, which matched every chunk of the corpus (78 232 of 78 232), and `ts_rank_cd` scored them all (median 121 s on `routeweaver-test`; 8 terms 3 s, 16 terms 18 s, 32 terms 54 s). The Postgres store now keeps the rarest terms by document frequency within a budget of 10 000 matched chunks (at least 3, at most 16; frequencies cached for ten minutes). New queries on the largest corpus take 0.4-1.7 s in the lexical stage and about 3-4 s end to end.
- Fixed: every request waited up to 15 s for a corpus sync that was already running and never finished while files changed. A request that finds a sync running now waits at most 1 s; only the request that starts a sync waits for it.
- Fixed: the usage metric (`ahawr-retrieval usage`) reported 0 opened files and 0 searches for every profile. The runner API gives a run only a title, so no run was matched to a request; the correlation keys are now taken from the nearest earlier request of the same role (and task id from the title), command words (`grep`, `echo`, `-20;`) are no longer counted as opened files, and `--runner-key` is accepted. Measured 11-15.10: Worker precision 8.6%, recall 16.9%; Reviewer 5.4% and 44%.

## 2026-10-15 (0.4.100)

Bug-fix step.

- Fixed: in the dashboard a click on the role, model, provider, status or source in a run card of the left list created a filter, so merely selecting a run could change the filter by accident. The list no longer makes filters; only the values in the header of the open run do (`dashboard.html`, `renderList`; tests in `test_dashboard.py` updated).

## 2026-10-15

- Local runs get `CLAUDE_CODE_ATTRIBUTION_HEADER=0` and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` (`AHAWR_LOCAL_SHARED_PREFIX`, default on): the first request of every task started with a per-task hash (char 47) and a working-directory path (char ~2700), so no two tasks shared a prefix; now 85% of it is the same. Measured by capturing the first request of three tasks.

- Loop guard for the local Worker thinking: the same tool call (name and arguments) 4 times in a row turns thinking on and holds it for 12 more model calls (`CLAUDE_RUNNER_THINK_LOOP_REPEATS`, `CLAUDE_RUNNER_THINK_LOOP_HOLD_STEPS`; 0 = off). Seen: 170 identical `grep -c` calls in 11 minutes.

- Worker memory safety. A Worker script that read the 9 GB model file into RAM (anon-rss 7-9 GB, six times in a night) made the Docker VM kernel kill processes and restart the VM. Now: `claude-runner` has `mem_limit: 6g`, `ahawr-retrieval` 4g; the claude process and everything a Worker starts run under `prlimit --data` (`CLAUDE_RUNNER_PROC_DATA_LIMIT_MB`, default 4096), so a script that allocates too much gets a `MemoryError` with a traceback and can fix itself, while a memory-mapped big file still works; the Worker's system prompt carries a MEMORY RULE (stream big files, use `gguf`); `mem_guard.py` is the backstop (kills the biggest process when one holds more than `CLAUDE_RUNNER_MEM_GUARD_PROC_MB`, default 5000, or the container passes `CLAUDE_RUNNER_MEM_GUARD_CGROUP_PERCENT`, default 85, of its limit) and writes a `mem_guard` event to the run log.

## 2026-10-14 (0.4.0)

- Dashboard: clickable filter values and full-text search. Clicking a status/source/role/model/provider value in the list (or cwd/session in the run header) toggles it in
  the active filter; fields combine with AND and values of one field with OR. A tag chip row with a "clear all" button replaces the old f-source/f-role/f-status
  selects and session chip. The filter is persisted in the URL hash (`#field=value&…`) and parsed back on load. A new run is auto-selected only when it matches
  the filter, and never when the filter already holds a session. `GET /api/runs` takes repeated params (model, provider, cwd, role, status), `session_id`, `source`
  and `limit` (after the filter, capped at 500); a non-matching provider/cwd filter hides the Hermes runs (provider `hermes`, cwd `""`). `GET /api/search` and
  `GET /v1/search` do case-insensitive full-text search over the per-run event logs with the same filters; limits are module constants (≥2-char query, 5 matches/run,
  default 50, max 200 results, 2000 runs scanned, 3 s budget, 160-char snippets) and a search stopped early sets the `incomplete` flag. Search covers Claude Code
  runs only — Hermes text lives in session messages, so that source returns no runs and notes it.
- Telegram control bot works (it never did: it read no messages). `tg_relay.py` long-polls Telegram with the token from `.env` (`TELEGRAM_BOT_TOKEN`) and posts each update to
  the bot workflow's webhook (`AHAWR_TG_WEBHOOK_PATH`); the workflow no longer polls. Fixed in `AHAWR_Status_Bot.json`: placeholder chat id, the update
  shape passed to Parse Command, data-loading nodes that had no incoming connection (status reads the active mission from the task state table), Switch nodes in a
  shape n8n ignores (every command went to the view handler), replies that referenced a node absent on most paths (HTML mode, buttons only when there are any).
  The bot menu ("/" list with descriptions) is set with `setMyCommands`; `/help` and `/commands` list the commands with descriptions (`tg_commands.py`).
  Commands that change the running mission still need the control-flag patch of the main workflow (not wired yet).
- Retrieval service uses PostgreSQL (`RETRIEVAL_DATABASE_URL`, database `retrieval` in `ahawr-postgres`, `sqlite_to_postgres.py` copied the embeddings) and runs with a
  1.5 GB memory limit; agents use it again (`hermes_config.retrieval_enabled`).
- Slot cache: `slot_keeper.py` runs in the `llama-cpp-dashboard` container (restores the slot when llama is healthy and again after a restart, runs the save loop,
  samples the GPU to a CSV); the watchdog and the apply scripts restore the slot after a llama restart; `slot_cache.py` reads the key from `.env` when the environment has none.
- The Reviewer may read the llama.cpp tree (`CLAUDE_RUNNER_REVIEWER_ADD_DIRS`), so missions that check files there are not judged from the text alone.
- Profile of cold prefill on the RTX 3060: `docs/prefill-profile-2026-10-14.md` (110 W against 170 W, Nsight kernel table); mission report of `llamacpp-prefill-cost`:
  `docs/mission-report-prefill-cost-ru.md`.

- Thinking policy of the local Worker as JSON (`hermes_config.worker_think_policy`): variants with weights, each a timeline of `["think"|"off", calls]` segments for first attempts and
  retries (default: 8 calls with thinking, 25 without, a 10-call burst, then without; a control variant without thinking), validated by `set_think_policy.py`; the older `pulse:O:T:P[:fN][:rN]` strings
  still work (`think_policy.py`, `think_switch.py`, `docs/thinking-control.md` section 2c). `data-tables/ops/think_report.py` gives the statistics by mode, attempt, duration, era and variant.

### Other changes of 2026-10-14

- The cost shown for a local run is what it would have cost on a cloud model: the steps made without thinking are priced as Haiku, the steps made with
  thinking as Sonnet (`claude_runner/local_pricing.py`, settings `AHAWR_LOCAL_PRICE_*`). The runner writes the thinking mode the run starts in
  (`thinking_state`) to its event log, the switches are already there (`thinking_switch`); the figure is computed from the steps' token counts when the
  run ends, with the Sonnet and Haiku totals of the whole run kept in `details.local_cost.by_profile`. Rebuild the runner image to apply.
- `slot_cache.py`: works with the router mode of llama-server (model in every request, slot report from `GET /slots?model=`, the model is loaded before a restore)
  and accepts Git Bash paths (`/d/llama-slots`).

## 2026-10-13

- Thinking of the local Worker can be limited by steps as well as by time: `hermes_config.worker_think_off_after_steps` (default `AHAWR_THINK_OFF_AFTER_STEPS`, 0 = none); time limit of a retry lowered to 30 minutes in `hermes_config`.
- Reviewer prompt: hints for the next attempt are concrete (no placeholders), complete in one pass and tracked point by point on a retry.

## 2026-10-12 (0.3.0)

- n8n database moved from SQLite to Postgres 16 (`ahawr-postgres` service): no more `SQLITE_BUSY` execution crashes.
- Thinking switch for local models without a llama restart (`litellm/runtime/local_thinking`, read by the LiteLLM hook per request).
- Task-started Telegram notice is split into several messages of up to 4096 characters.
- Dashboard: live generation text auto-scrolls to the end.
- Worker scratch folder `/tmp/dcfr-work` is a host bind mount and survives container recreation.
- Reviewer can search any folder under `/d` with `ahawr-search --root`.
- Thinking is switched off for a local task that has run longer than an hour (`AHAWR_THINK_OFF_AFTER_SECONDS`, default 3600;
  `claude_runner/think_switch.py`): the runner sums the runs of the Worker session, writes `off` to the LiteLLM flag and
  restores `on` when the task ends; a manual `off` is never touched.
- `CLAUDE_RUNNER_MAX_RUN_SECONDS` for a single run raised from 7200 to 10800 on this installation.
- Chat template `llama/templates/qwen38-same-prefix.jinja` (the effort paragraph is always emitted) keeps the prompt prefix equal with
  thinking on and off, so switching it no longer makes llama.cpp evaluate the whole context again (215 s for 52k tokens measured before).
  Mount `llama/templates` into the llama container and set `chat-template-file` in the preset; see `docs/thinking-control.md`.
- README: Data Tables are described for Postgres, not SQLite; new `docs/thinking-control.md`.
- Thinking policy `off_first` for the local Worker (first attempt at a task without thinking, a retry after a review with it, the hour limit
  counts the retries only), configurable in `hermes_config` (`worker_think_policy`, `worker_think_policy_from_task`,
  `worker_think_off_after_seconds`; example CSV updated) with the `.env` values as defaults. Workflows: `Constants`, `Build Worker Run Input`,
  Run Manager `Normalize Request` and the three run request nodes (patch `data-tables/ops/think_config_patch.py`); the runner stores the settings
  with each run (`runs.think_policy`, `think_from`, `think_after`). The repo copy of the Run Manager was re-synced with the live one.
- Prompt-cache diagnostics (`litellm/cache_trace.py`, `AHAWR_CACHE_TRACE`, output `litellm/trace/cache_trace.jsonl`): per request, the first
  message that differs from the previous request of the same conversation. Measured before: 96% of prompt tokens come from the cache;
  the misses are mostly the first step of a run (21%), mid-run partial misses and thinking switches.


## 2026-10-11

### Telegram control bot
- `AHAWR_Status_Bot.json` (generated by `scripts/patch_status_bot_control.py`, 39 nodes): long-polls
  Telegram every 60 s (getUpdates timeout 25 s as a request parameter, HTTP client timeout 30 s, ~1440
  executions/day) and answers only the chats named in `hermes_config.telegram_chat_id`; other chats are
  counted silently. Runs cannot overlap: a static-data `poll_in_progress` flag is set before each
  getUpdates and cleared after it, so a trigger that finds the flag set skips the run — the polling
  fix. Every mutating command is confirmed (inline Approve/Deny buttons or a one-time code, 2-minute
  TTL) before anything is applied.
- Confirmation codes: per-chat pending (a callback or `/approve` from another chat is rejected),
  2-minute TTL, one-time use (reuse leaves the value unchanged), expired codes are rejected with
  "code expired".
- Insert-based audit: every confirmed mutation is written to the `AHAWR Bot Audit Log` table (7 columns,
  `id` auto-increment) by a dedicated insert node; write verification re-reads the written row and the
  reply is only "было -> стало" if the re-read row carries the written value — a write failure audits
  `failed`. Queued commands (`/start`, `/resume`, `/restart`) are checked before re-read: the queue row
  has no key/value pair, so the reply is the operator launch line and the audit row says `approved`
  with `after = queued: <action>`.
- Honest queue replies: the bot cannot launch runs itself — confirmed `/start`, `/resume` and `/restart`
  insert a row into the `AHAWR Command Queue` table and the reply states the operator launch line
  (the operator executes it); confirmed `/retry` and `/accept` set the Live State flags the main
  workflow consumes during a running mission.
- Main-workflow control flags (both v13 workflows, patched by `scripts/patch_main_control_flags.py`):
  a pause gate that reads Live State before each new task starts (never mid-attempt); a stop check
  after the current step that sets `workflow_status = stopped` and clears the owner; `steer_note`
  appended to the review feedback of the next attempt only, then cleared; `accept_requested` OR'd into
  `Review Passed?` (reason recorded in `last_control`); `retry_requested` allowing one attempt beyond
  `max_attempts_per_task`; a `Clear Consumed Flags` node that clears `steer_note`, `accept_requested`
  and `retry_requested` before the next task starts.
- `tests/n8n-code/run.js` — 243 passed, 0 failed (n8n stub harness; the 101-assertion suite of
  `patch_status_bot_control.py` is a subset of this).
- The README gained the "The Telegram control bot" section (long-polling, chat allow-list, admin/viewer
  access levels, confirmation of mutating commands, audit log, the command list by category, and the
  two-bot/two-token constraint); the full command registry stays in `docs/telegram-bot.md`.
- `.env.example` documents four optional `TELEGRAM_STATUS_BOT_*` settings (descriptions only, no values):
  `TELEGRAM_STATUS_BOT_POLL_SECONDS` (default 30), `TELEGRAM_STATUS_BOT_TIMEOUT_SECONDS` (default 30,
  keep 25..30), `TELEGRAM_STATUS_BOT_CONFIRM_TTL_SECONDS` (default 120) and `TELEGRAM_STATUS_BOT_AUDIT_TABLE`
  (default `AHAWR Bot Audit Log`). The bot token itself stays in the n8n `telegramApi` credential,
  never in a version-controlled file.
- `hermes_config.example.csv` gained four optional columns — `telegram_status_bot_poll_seconds`,
  `telegram_status_bot_timeout_seconds`, `telegram_status_bot_confirm_ttl_seconds`,
  `telegram_status_bot_audit_table` — left empty in every row, so they fall back to the defaults above.

## 2026-10-06

### AHAWR workflow
- Reviewer result access (item 5): the `RESULT PLACEMENT RULE` is opt-in prompt text,
  not in the shipped defaults. The `architect` and `worker` rows of
  `agent_prompts.example.csv` do not carry the rule; to enable it, an operator appends
  the exact paragraph (given in `docs/ahawr-cheaper-retries.md` §5.3) to the
  `system_prompt` column of the `architect` and `worker` rows in the mission's
  `agent_prompts` data table. Files the Reviewer must verify (notes, artifacts, logs)
  then go into the mission working directory or a subfolder of it, never /tmp, and the
  Worker cites the exact path in its report. The Reviewer stays read-only:
  `config.py:326` (`dontAsk`, allowed tools read-only Bash only, `Edit`/`Write`/
  `NotebookEdit` and `Bash(* >*)` denied), covered by
  `tests/test_config_cli.py::test_reviewer_default_profile_allows_read_only_bash_and_ahawr_search`
  and `test_result_placement_rule_in_prompts_keeps_reviewer_read_only` (asserts the rule is
  absent from the shipped default rows while the Reviewer profile stays read-only).
  No workflow node, per-run flag, or restart changes; `CLAUDE_RUNNER_REVIEWER_ADD_DIRS`
  remains the alternative (wider read access, restart). The example T001 of
  `ahawr-dashboard-theme` (notes in `/tmp/ahawr-theme/T001-notes.md`) would now pass on
  the first review with the rule enabled: notes land in the mission folder the Reviewer
  can read. Documented in `docs/ahawr-cheaper-retries.md` §5.3, including the exact opt-in
  paragraphs, the enable step, and the example task.

### AHAWR workflow
- Mission results table. `AHAWR_Mission_Results.json` (sub-workflow "AHAWR Mission Results", id `AhawrMissionRes01`)
  keeps the n8n data table `mission_results` up to date: AHAWR calls it, without waiting, after every saved stage
  (worker result, reviewer result, parsed review, workflow failure, approval) through two new nodes, `Prepare Results
  Update` and `Update Mission Results`. It reads the task history and the state, asks claude-runner
  (`POST /v1/stats/runs`) for the time, cost, speed and cache figures of the mission's runs and upserts one row per
  mission (status, tasks closed, reviewer/operator split, average score, attempts per task, Worker hours, cost
  estimate/real, tok/s, cache). Every new node continues on error, so a failure never stops a mission; if the runner
  has no such endpoint, only the progress columns are written. `verified_works` is the operator's note and is never
  written by the workflow. Import the sub-workflow first, then the patched AHAWR.

### claude-runner
- `POST /v1/stats/runs` (read-only, same bearer as the other `/v1` views): time, cost, tok/s and cache figures for a list
  of run ids and the compactions of their sessions (`mission_stats.py`, test `test_stats_for_a_set_of_runs`).
- The `compact` event now carries `duration_ms`, taken from Claude Code's `compact_metadata` (summary request included); the dashboard shows it ("context compacted (auto): 59.9K → 9.75K tokens in 2.3min") and the Markdown export too. Older Claude Code builds that do not report it leave it empty. The same number was already stored in `details.compact` of finished runs, so past compactions can be read from there.
- Fresh-session retry: `CLAUDE_RUNNER_RETRY_FRESH_SESSION=1` (default `0`) makes a retry with a
  previous `session_id` start a new Claude Code session instead of compacting and resuming the
  old one. The retry input carries the task, review findings, previous report, and the previous
  session's digest (newest last); `CLAUDE_RUNNER_RETRY_INPUT_CHARS` (default 32000) is the
  character budget — only the digest is cut, and a marker notes the cut. Both settings are
  overridable per provider with `…__RETRY_FRESH_SESSION` and `…__RETRY_INPUT_CHARS`.
  `tests/test_runs.py` gained `test_retry_fresh_session_per_provider_override` (on → new
  session, off → resume existing, per-provider override), `test_retry_input_cut_keeps_the_fixed_parts`
  (digest cut, fixed parts kept, unchanged when it fits), `test_compact_skipped_when_fresh_session_retry_is_on`
  (compact endpoint returns `skipped` with reason `fresh_session_retry` when the switch is on), and
  `test_compact_runs_when_fresh_session_retry_is_off` (compact still runs when the switch is off).
  `.env.example` documents the two new variables; `claude-runner/README.md` has a "Fresh-session retry"
  section. `RunManager.compact()` returns `skipped("fresh_session_retry")` when
  `retry_fresh_session_for` is true, so no `/compact` runs when fresh-session retry is on.
- `tests/conftest.py` now puts `src/` first on `sys.path`, so tests always run against the source
  tree even when the venv has a stale (non-editable) copy of `claude_runner`.

## 2026-10-02

### claude-runner
- The dashboard gained an Auto/Light/Dark theme switcher in the sidebar. An inline script in
  `<head>` (before any stylesheet) reads the `ahawr-dashboard-theme` localStorage key and applies
  `data-theme` to `<html>` before first paint, so there is no flash of the wrong theme; it is
  wrapped in try/catch and falls back to Auto on error. `:root` sets `color-scheme: light dark`
  with `light` for `[data-theme="light"]` and `dark` for `[data-theme="dark"]`, and each palette
  defines the full set of CSS variables (the `--mono` monospace stack is theme-invariant). The
  choice is persisted via localStorage and cycles Auto → Light → Dark with the "Theme" button.
- `tests/test_dashboard.py` gained `test_dashboard_theme_switcher`: it checks the "Theme" button
  and the `ahawr-dashboard-theme` key, the Auto → Light → Dark cycle, that the localStorage
  read is in `<head>` before any stylesheet, and that the dark palette defines every visual
  variable the light one does.
- `claude-runner/README.md` documents the Theme button: Auto follows the OS
  `prefers-color-scheme`, the localStorage persistence (with Auto removing the key), the early
  `<head>` script and the `color-scheme` declarations.

## 2026-10-05

### AHAWR workflow
- `Parse Review` no longer fails the run on an unreadable verdict. A final
  `{"status","score","reason","next_task"}` object whose strings contain unescaped double quotes (a
  local Reviewer wrote a shell command with `""` in `reason`) is read leniently; with no verdict at
  all the new loop (`Review Parsed?` → `Prepare Verdict Retry` → `Reviewer Verdict Retry Start` →
  `Verdict Retry Result`) asks the Reviewer again in the same session for the JSON only, up to
  `hermes_config.reviewer_max_retries` times, and fails with the original error when they run out.

### claude-runner
- Search-first hook: with `SEARCH_FIRST` a PreToolUse hook refuses exploratory `grep`/`rg`/`find`/
  `Grep`/`Glob` until the session has used `ahawr-search` and reminds every few searches after it.
  Over 26 local Worker runs the prompt rule ("MANDATORY: search with ahawr-search first") gave 4
  runs with a call, and only early in the run, against 413 `grep` commands. Enabled for the `LOCAL`
  provider in `docker-compose.yml`.
- `ahawr-search` accepts `--query`/`-q`, an unquoted multi-word query and the usual spellings of
  `--k` and `--budget`; an unknown option is reported and ignored.
- `ahawr-search` no longer hides why it failed. A Worker ran `ahawr-search "docs/PORT.md"
  /d/…/project --max 20` and got `retrieval unavailable`: argparse had taken `--max` as an
  abbreviation of `--max-tokens`, the service rejected a budget of 20 (HTTP 422, minimum 100),
  and every failure printed the same line. Now `--max`, `-n` and `--count` set the number of
  fragments, abbreviations are off, the budget is clamped to 100–100000, an existing folder
  given as an extra path argument (`/…`, `./…`, `../…`) becomes the root unless `--root` is set,
  and the failure line says what happened: request rejected (with the HTTP status and detail),
  service failed, unreachable, or no answer in time (a folder searched for the first time is
  indexed by that call, so repeat it or add `--timeout 120`). The default timeout is 30 s instead
  of 10: the first search of a folder indexes it inside the request, which took 8-9 s for 30 small
  files, so in a live mission every new folder timed out (four calls in a row, the same folder
  three times) while the service went on indexing. `--help` shows how to search
  another folder with `--root`. Applies after the runner is rebuilt.
- The Reviewer profile allows read-only Bash by default (`ahawr-search`, `grep`, `ls`, `wc`, `head`,
  `tail`, `cat`, `diff`, `bash -n`, read-only `git` incl. `git -C <dir>`) and denies Bash redirections
  to a file and `git … --output`. In `dontAsk` a command runs only if a rule allows it, and a local
  mission logged 105 denied Bash calls from its Reviewers, so they judged reports they could not
  check. `CLAUDE_RUNNER_REVIEWER_ALLOWED_TOOLS` replaces the list (empty = no Bash as before).
  Applies after the runner is rebuilt.

## 2026-10-01

### ahawr-retrieval (mission ahawr-rag-effectiveness)
- Measured first: in the GDN mission the Worker's file-level precision was 46% and recall 25%; one
  3408-line `.patch` took 34.4% of the selected fragments and 44.8% of the tokens; the Worker never
  searched (RAG was one context block at task start).
- `changed_paths` request field (optional) and an automatic Reviewer focus: files the Worker changed
  after its request for the same task are boosted for the reviewer profile; part of the cache key.
- `corpus_roots`: a corpus for the agent's actual working folder is indexed on first use and
  incrementally after that; a corpus whose root is gone is reported stale and serves nothing.
- Related tests (`tests/test_x.py`, `conftest.py`, imported fakes) are added to the context after the
  original fragments, at most 3 files. Same-corpus A/B on the gold sets: nDCG@5 and MRR unchanged,
  ContextRecall +0.008. Open: gold-v1 latency +50% mean / +120% p95 in a single run per version.
- Backups and edit artefacts are no longer indexed (`RETRIEVAL_EXCLUDE_GLOBS` replaces the list);
  `.patch`/`.diff` files over 1000 lines are demoted unless the query names them.
- An intentionally disabled reranker is a note, not `degraded`.
- `ahawr-retrieval usage`: per-profile precision/recall, used token share, `ahawr-search` calls and
  missed files from the retrieval log joined with claude-runner events.
  Open: on live data it reports 0 opened files, because claude-runner run summaries carry no
  mission/task id to match runs to requests (the fixtures assumed one).
- Fixed on deploy: an existing retrieval log failed to open (`no such column: trace_mission_id`)
  because the new indexes were created before the column migration.

### claude-runner
- `ahawr-search "query" [--k N] [--budget T]` in the image: on-demand retrieval for agents from the
  folder they run in, 1500-token default budget, fail-open (exit 0 when the service is down).
- Runs may last up to `CLAUDE_RUNNER_MAX_RUN_SECONDS` (raised to 10800 in this stack's `.env`):
  eval-heavy Worker runs hit the 2-hour limit.
- git in the image uses `core.autocrlf=true`, so a Windows checkout mounted into the container no
  longer shows every CRLF file as modified (85 false changes confused a scope check).
- The dashboard's summary strip showed the Claude session's cumulative cost and API time: a
  resumed Worker run of 19.6 min showed $4.07 and 90 min of API time, the sum of three attempts.
  It now shows the run's own share, which the runner already stored as `cost_usd`; the runner also
  stores the run's API time (`api_ms` in `GET /v1/runs/{run_id}`, `run_duration_api_ms` in
  `details`) as the difference to the previous run of the same session.

## 2026-09-30

### claude-runner
- The runner's `/compact` before resuming a session follows the probed window too:
  `COMPACT_MIN_TOKENS` is taken as a share of 65536 (40000 → 60000 at 96K), or `COMPACT_MIN_PCT`
  sets the percentage, never above the autocompact trigger. With the fixed 40000 a 96K Worker was
  compacted at 46-52K before each retry, which took longer (4.6-7.1 min) than the retry itself.
- The local model's context window follows llama-server. Before each run of a provider with
  `CONTEXT_PROBE_URL` (set in `docker-compose.yml` to `http://host.docker.internal:8033`, key from
  `LLAMACPP_API_KEY`) the runner reads the model's `--ctx-size` from `GET /v1/models` and sets
  `CLAUDE_CODE_MAX_CONTEXT_TOKENS` and `CLAUDE_CODE_AUTO_COMPACT_WINDOW` to it. The autocompact
  trigger is a percentage of that window (`COMPACT_PCT`, else `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`,
  else 67.66% = the static 44344 / 65536), capped so one reply and one large tool output still
  fit: 64K compacts at 44344 as before, 96K (the transactional-replay + `--cpu-mtp` build fits it
  on 12 GB) at 66516, 32K IQ3_XXS at 11576. The run's event log gets a `context_window` record;
  without an answer the static settings apply.

### Prompts and workflow
- Working language is English. The Architect writes the plan and every task in English whatever
  the mission's language, keeping verbatim texts (paths, identifiers, required strings and
  headings) in the original language; the Worker writes notes, reports and code comments in
  English; the Reviewer writes `reason` and `next_task` in English. Measured on the GDN mission:
  English takes 5-15% fewer tokens (Qwen 490 → 416 on a task, Claude 753 → 675), and the Worker
  no longer mixes English rules with a Russian task and its own Russian notes.
- Mission report in the mission's language. For a non-English mission the Architect adds a last
  task `Mission report (<language>)` that returns a report of the whole mission in that language
  without changing files; the Reviewer checks the language, coverage and facts. `Approved Result`
  takes that task's Worker output as `final_report`, and the `✅ WORKFLOW APPROVED` Telegram
  notice shows it instead of the last review's reason.

## 2026-09-29

Results of the `ahawr-fast-compaction` mission, plus fixes found while it ran [11a278e].

### claude-runner
- Shorter compaction summaries for the local provider. A PreCompact hook, passed with
  `--settings`, gives Claude Code short compact instructions: 1500–2000 tokens in fixed
  sections (Task, Findings, Changed files, Checks, Next step). Before this, summaries were
  about 8K tokens and took about 6 minutes.
  - Turn it on or off with `CLAUDE_RUNNER_LOCAL_COMPACT_INSTRUCTIONS`.
  - Override the text with `CLAUDE_RUNNER_COMPACT_INSTRUCTIONS`.
  - Bound a compaction with `CLAUDE_RUNNER_COMPACT_TIMEOUT_SECONDS`.
- Startup check of the auto-compact headroom. The runner refuses to start if Claude Code's
  trigger leaves less than 20000 tokens below the context window. The recommended local
  settings use a 65536-token window and the built-in trigger at 44344. See the
  `CLAUDE_RUNNER_PROVIDER_LOCAL__*` block of `.env.example`.
- Tool output is capped for the local provider, so one Bash or Read result cannot fill the
  window: `BASH_MAX_OUTPUT_LENGTH=12000`, `CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS=10000`.
- A final report cut at `max_tokens` is now stored whole. Before, only the continuation was
  kept.
- `cost_usd` is now this run's own share. Claude Code restores the session's total cost on
  `--resume`, so the runner subtracts the previous run's total. The cumulative value stays in
  `details`.
- The local Worker model is priced like Claude Sonnet 5 ($2 in, $10 out, $0.20 cache read,
  $2.50 cache write per Mtok) through `/etc/claude-code/managed-settings.json`. This is an
  estimate for comparison, not a bill.
- pytest, ruff and mypy are installed in the image, so Workers do not build their own venv.
- Deny rules cover `.env`, `.env.local`, `.env.*.local`, `.env.production` and the other
  variants, but keep `.env.example` readable.

### n8n workflows
- Claude Code Run Manager: `context_overflow` is passed through, so a "Prompt is too long"
  error forces a compaction before the retry.
- AHAWR (both variants): the retry counter takes the highest attempt logged for the task.
  Resetting `task_attempt` by hand no longer lets a task run past `max_attempts_per_task`.
- Worker and Reviewer prompts are in English. The Worker now:
  - starts from RETRIEVED CONTEXT and reads files by line range;
  - batches independent reads into one turn;
  - never prints environment variables;
  - checks every acceptance criterion with evidence before reporting.

### Other
- Data Table CSVs: the repository keeps `hermes_config.example.csv` (profiles for Hermes, Claude
  Code on Anthropic, Claude Code with a local Worker, OpenAI), `agent_prompts.example.csv` and
  `missions.example.csv`; live exports and mission files live in the gitignored `data-tables/`.
- Repository renamed to `n8n-agent-orchestrator`.
- An AHAWR task now stops at `max_attempts_per_task`; before, the failure route was lost and the
  task was retried without end.
- LiteLLM hook test (`litellm/test_ahawr_hooks.py`).
- `docs/compaction-analysis.md`: how Claude Code 2.1.283 compacts, and what can be tuned.
- New missions: `llamacpp-speed-tuning`, `ahawr-rag-effectiveness` (v2, on-demand
  `ahawr-search`) and `ahawr-retry-and-microcompact`.

## 2026-09-28

### Retries and recovery
- A retried Worker gets its previous full report back and must return a complete updated
  report. The Reviewer checks that the parts it accepted earlier are still there [9c406ec].
- The Worker keeps its session across `needs_changes` retries [162b793].
- A failed or timed-out task resumes where it stopped [590de39]:
  - a context overflow is retried, and every retry goes through compaction;
  - `GET /v1/sessions/{id}/digest` hands progress to a fresh session when compaction fails;
  - resuming sends RESUME TASK with the acceptance criteria, not the whole task again.
- A passed review now advances to the next task. Each new task starts new Worker and
  Reviewer sessions [ae2cc88].
- The Reviewer gets the current task and the latest Worker result. The attempt counter now
  grows [5adc24a].

### Dashboard (`http://localhost:8701`)
- Live runs of Claude Code and Hermes in a Trajectory layout: a timeline, a ledger, steps
  with TTFT, tokens and tok/s, and an inspector [03f6364, 1d186bc].
- Export of runs and sessions, and the RAG context of each prompt [585e297].
- A Stop button for Claude Code runs. It also stops the tool processes the run started
  [6f6126b].

### Retrieval
- Built-in CPU embedder (multilingual-e5-small) and optional reranker, 8 chunks per file
  [561cd69].
- Dockerfile variants and patches are indexed [10024b1]. Indexing follows `.gitignore`, and
  the context is line-numbered and trimmed [c3e9e63].

### Other
- Telegram messages are sent as plain text and cut to Telegram's limit [2d0dba5].
- Every role resolves paths against the mission folder, which the TASK STARTED notice shows
  [ec9f47a, 897a69d].
- Missions for JSA, the llama.cpp prompt cache and RAG admin auth [35dee91, 2dfe04d].

## 2026-09-27

- **AHAWR on Claude Code**: `claude-runner` runs the Claude Code CLI headless behind the
  Hermes-compatible `/v1/runs` API. Added `Claude_Code_Run_Manager_v1.json` and
  `AHAWR_v13_ClaudeCode.json` [da320d7].
- LiteLLM container between Claude Code and a local llama.cpp server [2ce5372]. It is built
  and started with the rest of the stack [0d7998f].
- Each role is routed to its own provider (`CLAUDE_RUNNER_PROVIDER_<NAME>__<VAR>`)
  [b582a55]. The local model is chosen only in `hermes_config` [a3daaf7].
- A LiteLLM hook moves Claude Code's mid-conversation system messages into user messages
  for Qwen-style chat templates [1ad5e08].
- Run Manager calls no longer depend on workflow ids or input mapping [7f2a81f]. Dropped
  the n8n credential from the runner HTTP nodes [b33de5c].
- Projects: `missions.working_directory` selects the folder and the retrieval corpus, and
  the host drive is mounted at `/d` [190a0ad, 667d044, 631251b].
- **Context Retrieval Layer** (`ahawr-retrieval`, AHAWR v13): hybrid BM25, vector and symbol
  search with provenance, and an eval harness. It runs as its own container in the compose
  stack [189f7d0, 61b3e75, 82242ca].
- Hermes Run Manager v5: fixed the `retry_count` reset and the stale compression target
  [78ed272].

## 2026-09-11 – 2026-09-17

- First n8n + Hermes workflows (AHAWR, Hermes Run Manager), Data Tables for config, prompts
  and missions, a Dockerfile and scripts, and bug fixes [8e07cf0 … d79545f].
