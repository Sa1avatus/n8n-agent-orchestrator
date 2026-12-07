# QA agent: design

Status: design. The next tasks implement the modules named below behind the flag `qa_agent`
in the QA settings, OFF by default. With the flag off every QA request, verdict and prompt
is byte-for-byte what it was before.

## Why

QA today is scripted: the layers `regression`, `api` and `ui` (see [qa-layers.md](qa-layers.md))
check what the mission's own tests and the throwaway stack assert. No model looks at the
result: the operator agreed one UI (a mockup variant), the Worker delivered another, and every
check was green because the checks only encode what the mission's own tests assert. The QA
agent adds a separate thinking-model role that checks a mission's UI against an agreed design
contract and shows up in the dashboard Runs with its events.

## The design contract

For each mission with a UI there is a contract:

```
ahawr-runner/qa/contracts/<mission_id>/contract.md
```

plus the agreed reference images (png) next to it. It is written when the operator picks a
design.

Format:

- a title;
- one section per screen with the route or the way to open it, the viewport, the layout in
  plain words, and the reference image file;
- numbered items C1, C2, ... each one checkable by looking at a screenshot or at an API
  answer (what must be visible, where, which texts; what must NOT be there).

Example of one screen section:

```markdown
# Board: providers

## Providers page
- Open: route /providers, viewport 1280x800
- Layout: cards in a row, each with Connection, API key and Models; a Delete provider
  button in the header; a Fetch models line with a name filter and a Free only switch
- Reference image: providers-reference.png
- C1: every provider card shows its connection name and its key's first characters
- C2: the header has exactly one Delete provider button per card
- C3: the list shows no rows while there is no provider in the database
```

The validator `qa_contract.py` parses the contract and checks the format: the title, one
section per screen with its route-or-opening, viewport, layout and reference image, and the
numbered items C1..Cn in order. It also checks that every named image file exists next to the
contract. A contract with a missing image file, a duplicate item number, or an empty item is
rejected; a mission whose folder has no contract is not a format error — the agent simply does
not run (see the rule at the end).

The two planned example contracts, written as the first test of the format:
`ahawr-runner/qa/contracts/ahawr-providers-ui/` (the Providers page) and
`ahawr-runner/qa/contracts/ahawr-guards-detail/` (the Guards page).

## The role `qa_agent`

A new role `qa_agent` in `roles_json`, separate from the scripted `qa` role. It is a run of the
runner like Worker and Reviewer: role `qa_agent`, its own provider and model from `roles_json`,
thinking ON through the existing role option `think` (there is no option named `thinking`; the
option key is `think`, `roles_config.py:16`), and the bounds `max_minutes` and `max_cost_usd`
from the role options (same option keys as the `qa` role, `roles_config.py:17`).

The role gets read-only tools only: Read, Glob, Grep. It reads PNG files with Read; it never
writes a file and never runs a shell command. In the role profile terms
(`config.py:135-147`), that is a `dontAsk` profile with no allowed tools and the read-only and
secret deny lists, the tools set restricted to Read, Glob and Grep.

Default model in the documented example: a thinking model (`anthropic/claude-opus-5-5` in the
operator example below; the operator sets the real one).

The role is defined in both implementations, `roles_config.py` and `board_roles.js` (the JS
core mirrors the Python one and both are tested against the shared `tests/roles_cases.json`,
see `roles-config.md`), with validation cases for the new role in the cases file.

## Capture

The command:

```
python -m ahawr_runner.qa capture --contract <mission_id>
```

It runs inside the QA container like the other `qa` subcommands (a new `capture`
subcommand of `python -m ahawr_runner.qa`, next to `run`, `api`, `smoke`, `regression`
and `baseline`). It:

1. starts the throwaway stack with the existing `qa_stack` (docker, inprocess or postgres
   mode; base URL `http://127.0.0.1:<port>` in every mode);
2. opens every screen of the contract with Playwright — the route, the viewport, and the
   steps to reach the state;
3. saves for each screen a png and a text dump of the visible DOM into the QA run folder
   (`qa-<8 hex chars>` under the QA runs directory, the same run-folder layout the smoke
   crawl and the scenario runs use).

The agent gets the file paths, not a browser. The capture is deterministic and has no model.

## The agent run and its answer

The worker builds the prompt and starts the run through `POST /v1/runs` with role `qa_agent`
(the existing run request carries `role`, `model`, `provider` and the prompt text). The prompt
contains the contract text, the list of screenshots with their screen names, the reference
images, and the answer schema.

The agent compares each screenshot with the reference image and with each item C1..Cn, and
ends with ONE JSON array:

```json
[{"item": "C3", "verdict": "pass|fail|blocked", "evidence": "<screenshot file name or API line>", "reason": "<one sentence>"}]
```

The parser validates the answer strictly:

- every item of the contract appears exactly once — a missing item and a duplicate item fail;
- `verdict` is one of `pass`, `fail`, `blocked`;
- `evidence` is not empty for `pass` and `fail` — an answer without evidence fails;
- any malformed answer (not the schema, not parseable JSON) counts as `fail` with a clear
  reason — no false green;
- `blocked` (the agent could not see the item) fails the gate too, with the reason shown.

## The modules

| Module | What it does |
| --- | --- |
| `qa_contract.py` | parses and validates a contract: screens, items C1..Cn, existing image files |
| `qa_capture.py` | builds the capture plan from a contract (route, viewport, steps), starts the stack, writes a png and a DOM text dump per screen; no model |
| `qa_agent_prompt.py` | builds the prompt: contract text, screenshots with their screen names, reference images, answer schema |
| `qa_agent_verdicts.py` | parses the agent's JSON answer strictly; a missing, duplicate, unevidenced or malformed answer fails with a clear reason |
| `qa_agent_run.py` | starts the run through the runner API with role `qa_agent` and turns the parsed answer into the request's verdicts |

## Integration

- The QA request gets the layer `agent`. The worker runs capture, then the agent, merges the
  agent's verdicts into the request result, and the mission's QA gate fails on any `fail` or
  `blocked` verdict. The `agent` layer joins the existing `regression`, `api` and `ui` layers
  (`QA_LAYERS`, `roles_config.py:21-22`) in both implementations.
- The agent run is a runner run of role `qa_agent` and is visible in the dashboard Runs with
  its events, like the other roles.

## The flag

The whole feature sits behind the flag `qa_agent` in the QA settings, OFF by default. The flag
is read from the `qa` options of `roles_json` in `hermes_config` the same way the `smoke`
flag is read: `options.get("qa_agent") is True`, and the options reader returns `{}` when the
config is missing or unreadable — that is how the flag defaults to OFF (see
[qa-gate.md](qa-gate.md) and `roles-config.md`). With the flag off the scripted QA is untouched:
every request, verdict and prompt is byte-for-byte what it was; a test shows that.

Operator steps to turn the feature on:

1. Add the role to `roles_json`, with a thinking model, thinking on, and the bounds:

   ```json
   {"qa_agent": {"1": "anthropic/claude-opus-5-5", "options": {"think": true, "max_minutes": 20, "max_cost_usd": 1}}}
   ```

2. Write the mission's contract at `ahawr-runner/qa/contracts/<mission_id>/contract.md` with
   its reference images (format above).
3. Set the flag `qa_agent` to `true` in the `qa` options of `roles_json`.
4. Request the layer as `agent` in the QA request; the worker then runs capture and the agent
   and merges their verdicts into the result.

## No contract, no agent run

A mission without a contract does not run the agent: the `qa_contract` validator has nothing to
validate, the capture has no screens, and the request proceeds with the scripted layers only.
Scripted QA stays exactly as it is.

## The config contract: mission-aware resolution, the endpoint, the fallback rule

Status: implemented in the runner. The resolved body is gated by the flag
`qa_agent_model_resolution` of `features_defaults.json` (`features_defaults.json:47`, OFF by
default): with the flag off the run body and the fallback read are byte-for-byte the pre-resolver
ones (`_run_unresolved`, `qa_agent_run.py:126`).

### Root cause

A `qa_agent` run used to start with no provider and no model in the body, and `POST /v1/runs`
filled the model from the runner-wide default: `model = request.model.strip() or
self.settings.default_model` (`runs.py:423`). An unresolvable `qa_agent` role therefore ran the
agent prompt on whatever default model the runner carried, and the role's `options.fallback`
was validated but never used. The contract fixes this at the source: every `qa_agent` run names
`provider` and `model` explicitly, so `default_model` is never reached.

### The mission-aware resolution path

- The resolver is `qa_agent_config(board: BoardStore, mission_id: str | None = None)`
  (`roles_config.py:468`). It resolves the role for attempt 1 through `effective_roles`
  (`roles_config.py:327`) — the global `roles_json` overridden per role by the mission's
  `roles_json` — and returns the frozen `QaAgentConfig` (`roles_config.py:299`): `provider`,
  `model`, `model_spec` (the full `provider/model` string) and `fallbacks` = that same role's
  `options.fallback`, in written order, duplicates dropped, the primary model never repeated as
  a fallback.
- It raises `ValueError` when the role is missing or its model is not written as
  `provider/model`; `qa_agent` has no default model, so the resolver itself has nothing to
  fall back to.

### The endpoint

`GET /v1/qa/agent-fallbacks` (`api.py:650`), bearer-authenticated, with the optional query
parameter `mission_id` (`mission_id: str | None = None`); without it the global `roles_json`
answers the role. The answer keys (`_qa_agent_role_answer`, `api.py:242-255`) are `provider`,
`model`, `model_spec`, `fallbacks`.

### The explicit first-run payload

`run_agent` (`qa_agent_run.py:70`) starts the first `POST /v1/runs` with `input`, `role`,
`working_directory`, `provider` and `model`: the provider and model come from the endpoint
answer, never from implicit role resolution or the runner default.

### The fallback rule

Retries happen **only after a run whose status is `failed`**. A `completed`, `timeout` (polls
exhausted) or `cancelled` (stopped by the cancel route) first outcome is returned as is —
`_run_once`, `qa_agent_run.py:226-248`; a timeout and a cancelled run are not model failures and
start no fallback. For each `fallbacks` entry, in order, the spec is split with `split_model`
and the run is started again with its `provider` and `model`; the first non-`failed` outcome is
returned. Polling is bounded: `DEFAULT_MAX_POLLS = QA_MAX_MINUTES`, `DEFAULT_POLL_SECONDS = 60.0`
(`qa_agent_run.py:46-47`).

### The error rule

- A config error (`ValueError` or `RuntimeError` from the resolver: missing config, invalid
  JSON, no `qa_agent` model, model not written as `provider/model`) keeps the same keys with
  empty values at status 200: `{"provider": "", "model": "", "model_spec": "", "fallbacks": []}`.
  **No default model is substituted in any of these cases** (pinned by
  `tests/test_api_qa.py`).
- Worker side: `_agent_config` (`qa_agent_run.py:179`) raises `QaAgentConfigError`
  (`qa_agent_run.py:54`) when the request fails, the answer is not an object, `provider` or
  `model` is empty, or `model_spec` is not written as `provider/model`. `run_agent` catches it
  before any POST and returns `failed` with the reason: no run is started, so no default model
  ever runs. A fallback spec not written as `provider/model` is dropped from the chain with a
  warning, not sent.

The pinned tests are named in [qa-agent-model-config.md](qa-agent-model-config.md).

## The contract of the mission export: what it pins, and what blocks its capture

The mission export (the routes and the run-head button of section 11 of
[board-design.md](board-design.md)) has one contract,
`qa/contracts/ahawr-tasklist-session-export-complete-v2/contract.md`, and four scripted
scenarios: `qa/scenarios/mission-export.yaml`, `qa/scenarios/mission-export-click.yaml`,
`qa/scenarios/mission-export-labels.yaml`, `qa/scenarios/mission-export-console.yaml`.

- C1 pins the button markup itself: `<button type="button" id="run-export-mission"
  data-export-mission="...">` with the key `run_export_mission_label` and the fallback "Export
  full mission" (`dashboard.html:1321`, `board_i18n_en.json:175-176`, `board_i18n_ru.json:175-176`,
  `BUNDLED_EN` of `board_i18n.js:834-835`), tested at `tests/test_dashboard_run_export.py:35-38`
  and by `qa/scenarios/mission-export-click.yaml`.
- C2 pins the single request: the `#head` listener resolves `[data-export-mission]` and calls
  `exportMission` (`dashboard.html:1109-1113`), which issues one GET of
  `api/export/mission/<run_id>` with `X-AHAWR-Dashboard: 1` ("one direct request, no polling",
  `dashboard.html:1152-1157`), tested at `tests/test_dashboard_run_export.py:43,46`; the scenario
  expects a 2xx on the path substring `/api/export/mission/`, matched by `_is_2xx`
  (`qa_runner.py:871`).
- C3 pins the gating: the two runner routes (`api.py:701`, `api.py:726`) and the two board routes
  (`board_api.py:2283`, `board_api.py:2305`) consult `_feature_enabled(store, mission_id,
  "mission_export")` (`api.py:717-718,739-740`, `board_api.py:195-213`) and answer
  `_flag_off_answer()` when off (`board_api.py:460-464`). A stored `features_json` that is not
  valid JSON leaves every flag off (`board_api.py:207-213`).
- C4 pins the label separation: the span keeps `run_export_run_label` "Export this run" with its
  `.md`/`.json` links on the unchanged single-run routes (`dashboard.py:659-664`,
  `dashboard.py:666-671`), while the button beside it reads "Export full mission"; the old bare
  "export run" label must not survive (`tests/test_dashboard_run_export.py:37`). The scenario
  `qa/scenarios/mission-export-labels.yaml` reads both keys from `/api/board/i18n`.
- C5 pins the clean console: the listener is attached only when a run is selected (`render`
  returns before `renderHead` with no run, `dashboard.html:1274-1276`), and the page requests
  `api/export/mission/*` only on a click.

Two limits of this contract, so its items stay honest:

- Blocker: the contract names the reference image `run-head-export-reference.png`, and the
  contract folder holds only `contract.md`, so the validator reports `screen 1 (...): reference
  image run-head-export-reference.png not found` (`qa_contract.py:138-140`). Only the operator
  can capture it (`QA_STACK_MODE=inprocess python -m ahawr_runner.qa capture --contract
  ahawr-tasklist-session-export-complete-v2`); a Worker has no playwright and no live
  deployment, so no png can be produced from the repository side.
- The QA stack starts Postgres and the dashboard only (`_start_dashboard`, `qa_stack.py:245`)
  and drops `CLAUDE_RUNER_URL` from that process's environment (`dashboard_env_excluded`,
  `qa_stack.py:342-346`), so the fixture has no run and `render()` returns before `renderHead`
  (`dashboard.html:1274-1276`): the export span and the button are never painted on the QA page.
  Everything above is pinned by the greps, the named tests and the named scenarios; the browser
  pass of those scenarios needs the stack and the missing image.

## The contract of the run task-list panel: the dedup, the counters, the states, the provider gaps

The panel of [task-list-panel.md](task-list-panel.md) has one contract,
`qa/contracts/ahawr-run-task-list-panel/contract.md`, thirteen items (C1-C13), and six scenarios:
`qa/scenarios/run_task_list_button.yaml`, `run_task_list_close.yaml`, `run_task_list_states.yaml`,
`run_task_list_live_update.yaml`, `run_task_list_responsive.yaml`, and
`qa/scenarios/task_list_counter.yaml` for the counters.  Each item names the code the QA agent has
to confirm; the repo-side pins, with the identifiers as they now read in the source, are:

- The gate is fail-closed on both sides.  With the flag off the dashboard strips the marker block
  out of the page (`_RUN_TASK_LIST_PANEL_MARKUP`, `dashboard.py:146`, applied at
  `dashboard.py:329-330`), `_run_task_list_panel_enabled` (`dashboard.py:802`) answers false for an
  unreadable store or broken `features_json`, and `flagOn()` (`board_task_list.js:66`) answers false
  when `GET /api/board/features` is unreachable.  `features_defaults.json:50` ships the flag while
  the runner default stays `run_task_list_panel: bool = False` (`config.py:857`, the env key at
  `config.py:1044`), and the route `GET /api/board/runs/{run_id}/task-list` (`board_api.py:2798`)
  answers `_flag_off_answer()` (`:2809`) before the dashboard header check (`:2811`), so with the
  flag off the path behaves as if it were not mounted (C1, C2, C3).
- The state is decided by `_run_task_list_payload` (`board_api.py:1763-1809`) in the precedence
  order error > unsupported > empty, with `loading` only while the run status is in
  `_PANEL_LIVE_STATUSES` (`board_api.py:1687`) and never for a status in `_PANEL_FINAL_STATUSES`
  (`:1695`).  A finished run answers from the payload saved at its first read (`_PANEL_FINAL_CACHE`,
  `:1703`, bounded by `PANEL_FINAL_CACHE_MAX_RUNS = 400`, `:1704`, used at `:2827-2840`), so the
  same final run gives the same payload every time (C9).  The four unavailable texts are four
  distinct keys in both dictionaries (`board_i18n_en.json:164-167`, `board_i18n_ru.json:164-167`)
  painted by four separate branches (`board_task_list.js:190`, `:194`, `:198`, `:202`) (C8).
- The counters rest on the dedup: one entity per task id, keyed engine, provider, run and session
  (`_task_row_key`, `task_list.py:251-269`), folded by the one function every adapter uses,
  `reconcile_task_records` (`task_list.py:385`).  A tool call whose payload carries no task id opens
  a provisional row that is re-keyed to the task id once the result names it (`task_list.py:461-464`),
  and `opened_by_call` (`:424`, `:438`, `:464`) folds the same call read a second time into that row
  instead of opening a second one.  A record with no task id and no event id is keyed by the scope
  plus its identity fields (`_record_identity_key` `:272`), never by title or timestamps; the gate
  `_DEDUP_BY_TASK_IDENTITY` (`:225`) keeps the old path (`_legacy_record_key` `:289`) reachable.  Prose yields no row: the only prose an adapter reads is the
  creation line matched by `_TASK_ID_CONFIRMATION_RE` (`task_list_adapters.py:72`) inside
  `_confirmed_task_records` (`:196-222`), scanning at most `_PROSE_SCAN_MAX_CHARS = 200` characters
  (`:75`).  Pinned by `tests/test_task_list_adapters.py:305`
  (`test_task_create_prose_result_update_duplicate`), `:134` and `:283`, and by
  `tests/board_task_list.test.js:206` (four rows, one per task id, never one per event) and
  `tests/run_task_list.test.js:414` (one row, the last event carrying its status).
- The counters themselves: `completed_count` and `total_count` count the very list `tasks` carries,
  `_panel_task_entities` (`board_api.py:1744`); `cancelled` and `deleted` count in neither
  (`_PANEL_UNCOUNTED_STATUSES`, `:1691`), `unknown` enters the total and never the completed.  Pinned
  by `qa/scenarios/task_list_counter.yaml`, `tests/board_task_list.test.js:225` and
  `tests/run_task_list.test.js:342`.
- The live update is bounded and has no second timer of its own: `POLL_SECONDS = 3`, `MAX_POLLS = 60`
  (`board_task_list.js:13-14`), checked before every schedule in `schedulePoll` (`:328`); rows
  arrive through the dashboard render cycle and `refreshOnCycle` (`:342`) returns early when the
  panel is closed, when the run is not live, or when the payload carries `final` (C10).
- Run and session isolation: `load()` (`board_task_list.js:354`) drops a payload whose `run_id` or
  `session_id` is not the open run's, and `syncAfterRender` (`:486`) closes the panel as soon as
  another run is selected (C11).

The provider event schema the panel answers for is `_PANEL_ADAPTERS` (`board_api.py:1675`), with
`_PANEL_ENGINE_ALIASES` (`:1684`) mapping the registry spellings `claude-code` and `opencode`, and
`_panel_engine` (`:1707`) falling back to `claude` for a name no adapter knows (`:1720`):

| engine | adapter the panel calls | state the panel answers | the reason, in code | the fixture and test that pin it |
|---|---|---|---|---|
| claude | `claude_task_rows` (`task_list_adapters.py:311`), plus `claude_session_task_rows` (`:391`) | supported, or empty for a run whose log carries no task record | the `tool_use` events of `TaskCreate`, `TaskGet`, `TaskList`, `TaskUpdate` (`config.py:73-76`) and their `tool_result` payloads | `tests/fixtures/claude_code_task_list.json`, `tests/fixtures/claude_task_entities_dedup.json`; `tests/test_task_list_adapters.py:305` |
| hermes | `hermes_task_rows` (`task_list_adapters.py:558`) | supported only when a payload names records; otherwise unsupported | `_HERMES_TASK_EVENT_NAMES` (`:107`) and `_HERMES_TASK_LIST_KEYS` (`:129)` decide `confirmed_source`, else the state is `unsupported` (`:594`); a confirmed empty list is the empty state, not unsupported (`:530`) | `tests/fixtures/hermes_task_list.json`, `tests/fixtures/hermes_tool_events.json`; `tests/test_task_list_adapters.py:1116` (unsupported), `:1149` (empty, not unsupported) |
| codex | `codex_task_rows` (`task_list_adapters.py:432`) | unsupported | every item of `_CODEX_PLAN_ITEM_TYPES` (`:101`) is skipped with a logged reason and no Codex plan shape in the repository yields a row (`:485`) | `tests/fixtures/codex_task_list.json`, `tests/fixtures/codex/`; `tests/test_task_list_adapters.py:936`, `:970`, `:992`, `:1040` |
| cli | the panel maps the name `cli` to `opencode_task_rows` (`board_api.py:1678`, `task_list_adapters.py:607`) | unsupported | `_OPENCODE_TASK_EVENT_TYPES` (`:148`) is empty, so every event is skipped (`:632`) and the state is `unsupported` (`:650`), never an empty row list | `tests/fixtures/opencode/run_json.jsonl` holds no pinned task event; `tests/test_task_list_adapters.py:1349` |
| opencode | the same `opencode_task_rows` (`task_list_adapters.py:607`) | unsupported | the same empty gate (`:148`) and the same skip (`:632`), so the answer is `unsupported` (`:650`) | `tests/fixtures/opencode_task_list.json`, `tests/fixtures/opencode/run_json.jsonl`; `tests/test_task_list_adapters.py:1349`, whose fixture asserts `task_format_confirmed` is false |

Two limits of this contract, so its items stay honest:

- Blocker: the contract names the reference images
  `run-task-list-panel-closed-reference.png` and `run-task-list-panel-open-reference.png`, and the
  contract folder holds only `contract.md`, so `validate_contract` (`qa_contract.py:117`) reports
  `screen N (...): reference image ... not found` (`qa_contract.py:139`).  Only the operator can
  capture them; a Worker has no playwright and no live deployment.
- Reachability: the QA stack starts Postgres and the dashboard only (`_start_dashboard`,
  `qa_stack.py:245`) and drops `CLAUDE_RUNER_URL` from that process's environment
  (`dashboard_env_excluded`, `qa_stack.py:342`), so the fixture has no run and the `#head` with the
  Tasks button is never painted.  Items C1, C5, C6, C9, C10, C11 and C12 are therefore pinned by the
  named tests and scenarios above, not by a screenshot.  The contract's own line numbers are older
  than the code they cite (it points at `board_api.py:1545`, `:1549`, `:1553` and `:2563-2620`, which
  are `board_api.py:1687`, `:1691`, `:1695` and `:1763-1809` now): the pins still name real
  identifiers, the line ranges in the contract need the same refresh this note records.
