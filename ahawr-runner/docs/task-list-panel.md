# Task-list panel: the normalized contract

Design contract for the task-list view: the panel that lists the tasks a provider run reports.
It was written before the code; every rule below is one the shipped code holds, and each section
names the file that enforces it. Paths are relative to `ahawr-runner/` unless shown otherwise. The
shipped parts are `board_task_list.js` (the panel and its states), `task_list_adapters.py` and
`task_list.py` (the rows), the route `GET /api/board/runs/{run_id}/task-list` in `board_api.py`, and
the flag gate in `dashboard.py` and `config.py`.

The panel is separate from the board mission task list that `board_api.py` already serves
(`_cached_task_list`, `board_api.py:1151`): that list comes from the stored plan; this one comes
from the provider. They share no rows and no status vocabulary.

## 1. Where task data may come from

A task row exists only when a machine-readable provider event or artifact says it exists. These are
the accepted sources:

| source | where it lives | how the panel reads it |
|---|---|---|
| run event log | `<data_dir>/events/<run_id>.jsonl` (`docs/run-event-format.md`) | `GET /v1/runs/{run_id}/events` (`run_views.py:117`) |
| engine-mapped events | raw stream lines turned into event dicts by `map_event` (`docs/engine-contract.md:22`) | the same event log |
| provider artifact | a JSON or JSONL file the provider writes itself (a session log, a plan file) | parsed as JSON; a file that is not valid JSON is an error, not an empty list |

What is never a source: natural language, a reason or status sentence written by a model, prose in a
report, a regular expression over plain stdout text. A status recovered from prose is a defect even
when the wording looks right. The board rule already in this repository - statuses come from the
stored data, never from parsing a reason text - applies here unchanged.

The one exception is a task id, never a status: the tool result of a task tool is a machine-written
line, and `Task #<id> created successfully: <subject>` is the confirmed shape Claude Code answers in
(`_confirmed_task_records`, `task_list_adapters.py`). From that line the adapter reads the id only, so
the provisional row the tool call opened is re-keyed to the task id and a later `TaskUpdate` with a
different call id folds into the same row. The subject after the colon and every status-like word on
the line are ignored; a line that confirms no id leaves the row on the call key with `task_id` null
and `status` `unknown`.

A row the panel cannot read is not shown silently: the panel reports how many rows it skipped and
the reason, in the error or unsupported state described below.

## 2. Normalized statuses

The canonical set is exactly these values, snake_case like every API field (`docs/naming.md:19`):

| value | meaning |
|---|---|
| `pending` | the task is known and has not started |
| `in_progress` | started, not finished |
| `completed` | the provider reported the task as finished successfully |
| `blocked` | the task cannot continue until another task or an outside condition changes |
| `cancelled` | the provider dropped the task; it counts neither in progress nor in the total |
| `deleted` | the provider removed the task from its list; same counting rule as `cancelled` |
| `unknown` | any raw provider status the mapping table has no entry for |

Mapping rules:

- The provider's own word is kept in `raw_status`; the canonical value is in `status`. The UI, the
  counters and the totals read `status` only.
- Matching is exact after lowercasing and trimming spaces. The table is the one constant
  `_CONFIRMED_STATUS_BY_RAW` (`task_list.py:55-63`), each entry naming the engine spellings that
  confirm its word; `_PANEL_ENGINES` (`task_list.py:70-72`) is the set of those spellings. A synonym
  enters the table per provider, one entry at a time; it is never inferred from the wording.
- `unknown` is never mapped to `completed`. A raw status becomes `completed` only if that provider's
  mapping table names it; words that merely sound finished (`done`, `closed`, `resolved`, `finished`)
  are `unknown` until they are in the table.
- `unknown` is never mapped to any other canonical value either. It is counted as its own bucket, and
  the row shows the raw word beside it.
- A task event with no status field is `unknown`, not `pending`: missing data is not the same as not
  started.

## 3. Provenance on every row

| field | type | meaning |
|---|---|---|
| `task_id` | string | the id the provider uses; `null` when the provider gives none |
| `title` | string | the provider's own wording, clipped like event text (`events.py:34`, `_clip`) |
| `status` | string | one of the seven canonical values above |
| `raw_status` | string | the provider's status word exactly as it arrived |
| `provider` | string | the provider name from the providers row |
| `engine` | string | the engine name as registered in `engine_contract.py` |
| `run_id` | string | the run the row came from |
| `source_kind` | string | `event` or `artifact` |
| `source_ref` | string | the event `seq`, or the artifact path |
| `observed_at` | float | epoch seconds of the event `t`, or the file modification time for an artifact |

Keys stay snake_case in the API and inside JS objects too (`docs/naming.md:28-30`). A field the panel
has never seen is optional and ignored, never an error - the compatibility rule of
`docs/run-event-format.md:47-48` applies unchanged.

Both paths of the same events - the run event log and the session transcript artifact - fold through
the one function `reconcile_task_records` (`task_list.py:385`), so they answer the same entity set.
A row is one entity by engine, provider, run and session, then by its task id or, with no task id,
by the `event_id` the adapter stamps. The same task id in a different run or session is a different
row: nothing merges across runs. A record with neither is an entity by the scope plus the identity
fields it carries inside it (`_record_identity_key`, `task_list.py:272`): title, description,
timestamps, `seq` and order never take part in that key, so reading one record twice is one row.
The whole identity path is gated on `_DEDUP_BY_TASK_IDENTITY` (`task_list.py:225`); with it False the
pre-T030 key `_legacy_record_key` (`task_list.py:289`) still folds every record of a call into its
own row. Each field holds the value of the newest record that carried it,
ordered by the record `seq`, then by the event time the adapter stamps (`event_time_seconds`), then
by `observed_at`; the stamped event time is what keeps the order, because an artifact row stamps the
file mtime for every record it contains.

## 4. Provider-specific fields

Each engine may report extra fields beside the common ones. They go in `provider_fields` as an opaque
object and are never hoisted into `status` or into a total.

| engine | machine-readable task source | panel state today |
|---|---|---|
| **claude: supported** | the `tool_use` events of the task tools `TaskCreate`, `TaskGet`, `TaskList`, `TaskUpdate` (`config.py:68-73`) and their `tool_result` payloads that parse as JSON, plus the session transcript artifact | supported; a run whose log carries no task record is the **empty** state of section 5, not the unsupported one |
| **codex: supported** | the `todo_list` item of the exec JSONL (`items`: `text`, `completed`), rewritten whole on every update, so the last one is the state; the plan prose and the `plan` item build no row | supported; a stream with no `todo_list` item is **unsupported**, never empty (`task_list_adapters.py:codex_task_rows`) |
| **hermes gateway: supported when the todo tool ran** | the `todo` tool call (`args.todos`: id, content, status), the last call is the state; task-named gateway events as before | supported on such a call, otherwise **unsupported** (`task_list_adapters.py:hermes_task_rows`) |
| **cli (opencode): supported** | the `todowrite` tool call (`state.input.todos`: content, status, priority; captured from opencode 1.19.6), each call carries the whole list, so the last one is the state; the dashboard takes the engine from the run's `source` (`opencode`) because its container has no provider registry (`board_api.py:_panel_engine`) | supported on a `todowrite` call, otherwise **unsupported**, never an empty row list (`task_list_adapters.py:opencode_task_rows`) |
| an engine no adapter knows | none | `_panel_engine` resolves the name to the default engine (`config.py:211-212`), so the run reads as claude |

While a run is still going, an adapter that has seen no list yet answers **loading**, not
unsupported: Codex, Hermes and OpenCode write the list during the run.

The support table is `_PANEL_ADAPTERS` (`board_api.py:1533`): `codex`, `hermes` and `cli` have an
adapter, claude reads its own event entries directly. `_PANEL_ENGINE_ALIASES` (`board_api.py:1542`)
maps the two other spellings the registry uses (`claude-code` and `opencode`). An engine whose task
source is not yet verified is declared **unsupported**, not rendered with a guessed status: the same
rule `docs/engine-contract.md:22` uses for unmapped lines - skip and log, do not raise and do not
invent. Where a source is only a hypothesis (codex plan entry fields, hermes field names), the constant
carries a `shortcut:` comment naming the confirmed source that replaces it.

## 5. The states: four unavailable, one ready

The panel is in exactly one state at a time: `loading`, `empty`, `unsupported`, `error`, or `ready`
once rows exist. The four unavailable states are different states, never interchangeable:

| state | trigger | what the panel shows | what it must not do |
|---|---|---|---|
| loading | the run is live and the task events have not all arrived yet | a bounded "waiting for task events" line with the run id | guess rows from the plan or from prose |
| empty | the source answered successfully with zero task rows | "no tasks reported by {provider}" plus the provenance line | treat an empty list as an error |
| unsupported | the engine has no task-list source at all (hermes, an unmapped cli spec) | "task list not supported by {engine}" | show rows, an empty list, or a total |
| error | the fetch or parse failed: provider unreachable, malformed JSON, missing artifact | the failure reason, with a bounded retry (`poll_seconds` and `max_polls` constants) | fall back to empty, or to a partial list as if it were complete |
| ready | the source answered with rows | the rows, the `completed_count` / `total_count` pair and the provenance line | count a row the provider did not report, or count `unknown` as completed |

`loading` appears only while the run is still going (`queued`, `running`: `_PANEL_LIVE_STATUSES`,
`board_api.py:1545`); a run in `_PANEL_FINAL_STATUSES` (`board_api.py:1553`) is never `loading`. A
ready panel also paints the totals in its header line (`completed_count` / `total_count`), and
`cancelled` and `deleted` rows count in neither the progress nor the total
(`_PANEL_UNCOUNTED_STATUSES`, `board_api.py:1549`).  The payload's `tasks` rows and the
counters are one and the same set: the distinct task entities the route reconciles
(`_panel_task_entities`, `board_api.py:1645`).  A task id named by several events reaches the
payload and a counter once, and an `unknown` row enters the total only when the source
confirmed a distinct task id, never as completed either.

**Read-only, never part of the run.** The panel writes nothing: `_panel_source` and the route only
read the run row and the event log (`board_api.py:1581-1644`), and no run-completion path in
`ahawr_runner` consults it - `grep -rn "task_list" src/ahawr_runner/` reaches only `board_api.py`,
`board_task_list.js`, `task_list_adapters.py`, `config.py`, `dashboard.py`, `features_defaults.json`,
the board CSS, the i18n files and the board MCP tool `mcp_board.py:54` (a different list, the plan).
A run that finishes with no task rows, with an unsupported engine or with a failed read is still a
finished run: the panel state never gates, delays or reverses Run completion, and the route answer
never feeds back into the run manager.

Order of precedence: error beats unsupported, unsupported beats empty, empty beats loading. A state is
never downgraded: an error is never displayed as empty, and unsupported is never displayed as empty.
Every answer carries the `run_id` and `session_id` it was read for; the panel keeps those ids with its
payload and paints only a payload whose `run_id` still matches the open run, so a stale answer from a
run switched while the fetch was in flight is ignored (`board_task_list.js`, `payloadRunId`).
The loading retry has a bound the reader can point to (`poll_seconds` 3 s, `max_polls` 60) and stops
at the bound. A ready panel takes its live updates from the dashboard's own run-poll cycle
(`poll()` -> `render()` -> `RunTaskListPanel.syncAfterRender`, `dashboard.html:949-967, 1064`): the
panel starts no timer of its own, and the refresh exits when the run is no longer live, when the
cycle delivered no new event data, when a fetch is already in flight, or when the panel closes.
A payload of a finished run carries `final: true`: the retry and the cycle refresh stop on it, and
the route answers a finished run from the payload saved at its first read (`_PANEL_FINAL_CACHE`,
`board_api.py`), never from the event log again.

The audio-dub queue checks its pills against this vocabulary
(`ahawr-runner/qa/contracts/audio-dub-ui-redesign/contract.md`, C7-C9): "идёт" is `in_progress`,
"ждёт" is `pending`, "готово" is `completed`, "ошибка" is the error state. `blocked`, `unknown` and the
unsupported state need their own visible labels; they are not folded into the four existing pills.

## 6. Feature-flag behaviour

The panel ships behind the flag `run_task_list_panel` (`config.py:66`, `RUN_TASK_LIST_PANEL_FLAG`).
Its off default is the runner config default: `run_task_list_panel: bool = False` (`config.py:794`)
and the env variable `CLAUDE_RUNNER_RUN_TASK_LIST_PANEL` default false (`config.py:968`). The board
decides the flag per mission or globally through `features_json`, merged over `features_defaults.json`
(`features_config.py:126-133`); the defaults file ships the key as `"enabled": false`
(`features_defaults.json:50`), so a mission that wants the panel sets it `true` explicitly.
The board reads `GET /api/board/features` before rendering and the gate is fail-closed: an
unreachable store or an invalid `features_json` leaves the panel off (`dashboard.py:757-772`).

With the flag off the flag-off rule of this repository holds: `dashboard.py:326` strips the
`<!--run-task-list-panel-->` markup block out of the page, `GET /api/board/runs/{run_id}/task-list`
answers 404 as if the path were not mounted (`board_api.py:2552`, the check at `2563-2564`), the task
tools are not added to the Claude tool list (`config.py:1045-1050`), so no run creates the records the
panel would read,
and the summary and the views answer byte-for-byte as they did before. Turning the flag on adds rows
and states; it changes no existing status name and no existing route. The panel floats over the run in
a fixed top-right shell (`dashboard.html:1160-1162`, `dashboard.html:357`): the run header row carries
no Tasks button and no toggle of its own (T017): the shell holds only the panel container, so the
render cycle is what opens the panel. Its placement is responsive (T037, `board.css:759-784`): at
desktop widths the panel pins into the ledger gutter under the toolbar and timeline bands, left of
the 440px inspector column, with the height clamped to the viewport so the internal scroll stays on
screen; below 760px it becomes a bottom sheet pinned to the bottom edge. Either way the panel sits
clear of the toolbar, timeline, inspector and the `#run-stop` control. Every state paints one head line (`tl-head` in `headerHTML`,
`board_task_list.js:186-187`): the `Task list` title (`run_task_list_title`, `board_i18n_en.json:159`)
next to a one-word sync status (`Synced`, `Syncing…`, `No task source`, `Sync failed`, `SYNC_KEYS`,
`:159-166`) and the fold and close buttons; the counters fill a native `<progress value max>` (`:209`)
so the panel markup carries no inline style (T036, Glass Modern tokens in `board.css:695-717`). A flagged run whose payload carries task rows surfaces the
panel without a click: the render cycle calls `autoShow` behind
the reopen gate (`syncAfterRender`, `board_task_list.js:400-411`, `autoShow`, `:353-359`): the first
attempt for a run is once per selection. A panel the operator closed (`closePanel`, `:241-268`) comes
back for that run only on a genuinely new task event (the run-poll event count moved past the count
read at dismissal) or on a new session for the same run, never on an ordinary render cycle — the rule
is the single function `canReopen` (`:360-365`). The fold button (`run-task-list-collapse`) hides the
rows and keeps the totals line and the progress bar (`setCollapsed`, `:245-247`; the `collapsed` class in
`board.css:719-720` and the mirrored rule in `dashboard.html:368-369`); new task events unfold it again
(`refreshOnCycle`, `:305-314`). A payload that is loading, empty, unsupported or erroring never surfaces
the panel (`hasRecords`, `:111-113`).
The open panel closes on the Close button, on Escape, or on any click outside it
(`board_task_list.js`). With the header button gone there is no trigger to click a second time, so
the `.tasks` branches of `closePanel` stay deleted from the script and from both stylesheets.
The T026 keyboard handling: Escape and Close hand the focus back to the control that held it when
the render cycle surfaced the panel (`previousFocus` captured in `autoShow`, `:378`, restored by
`focusBack`, `:254-256`, the same pattern as the stats popup); a click-outside close does not
return focus, because focus lands on the control the operator clicked. The fold button paints
`aria-expanded` with its collapse state and, when rows exist, `aria-controls` naming the rows
container (`headerHTML`, `:171-175`; `rowsHTML`, `:205-207`); a non-ready panel paints no rows,
so no `aria-controls` dangles. The panel paints no `tabindex` and its only `focus()` call is the
hand-back, so it cannot trap the tab order, and every row prints its status word as readable
chip text beside the `data-status` attribute. `tests/run_task_list.test.js:83-176` asserts the
keyboard, aria and status-label contract, `:241-246` keeps the `.tasks` branches absent, and
`tests/dashboard_task_list.test.js:237-245` pins the fold aria in the script.

## 7. What the QA contract pins

- Every row carries `status`, `raw_status`, `provider`, `engine`, `run_id`, `source_kind`,
  `source_ref`, `observed_at`.
- No row is ever in a status outside the seven values; a raw word not in the table reads as `unknown`
  and never contributes to a completed count.
- The four unavailable states are distinguishable in the UI: loading, empty, unsupported and error
  each have their own text.
- A run whose task data is model prose only produces no rows, and the panel says so; the one line the
  adapter reads from text is the confirmed tool-result id of section 1, and it never yields a status.

## 8. Limits the panel holds today

| limit | value | where it lives | what happens past it |
|---|---|---|---|
| retry of a loading or error panel | `POLL_SECONDS` 3 s, `MAX_POLLS` 60 polls after the first fetch | `board_task_list.js:13-14` | the panel keeps showing its last state and asks no more; the bound is checked before each schedule (`schedulePoll`, `:271-278`) |
| auto-show attempts | one attempt per run selection; a dismissed run reopens only on a new event count or a new session | `board_task_list.js:34-43`, `:298-304` | `canReopen` skips a run already open, already auto-shown, or dismissed with no new event data, so an ordinary cycle does not reopen the panel |
| timers of the panel | one poll timer, no second one | `board_task_list.js:26, 242-245` | `closePanel` clears the timer, so a panel that leaves the page leaves nothing running; live rows ride the dashboard run-poll cycle instead (`refreshOnCycle`, `:285-295`) |
| finished-run payloads kept in memory | `PANEL_FINAL_CACHE_MAX_RUNS` 400 runs | `board_api.py:1562` | shortcut: the cache is dropped whole when it fills (`board_api.py:2590-2593`), so a run outside the 400 newest is re-read and re-cached; upgrade to an eviction-by-age cache if boards grow past 400 finished runs |
| text carried in a row | `MAX_TEXT` 20 000 characters per field | `events.py:24`, `_clip` (`events.py:34`) | a long title or description arrives clipped like every event text; the panel stores the clipped text, never the raw stream line |
| text shown in the panel | 200 characters, one line | `board_task_list.js:135, 141` (`oneLine`) | the description and the blocked reason are cut for display only; the payload keeps the full value |
| scan of a prose tool result | the leading `_PROSE_SCAN_MAX_CHARS` 200 characters, an id of at most 6 digits | `task_list_adapters.py:70, 73`, `_confirmed_task_records` (`:164`) | an id named past the scanned prefix, or longer than 6 digits, is not read, so the row stays keyed by the tool call with `task_id` null |
| who may read the route | only the dashboard, with the `X-AHAWR-Dashboard: 1` header | `board_api.py:2565` | any other client gets 403, so the panel is not a public API for run data |
| engines with an adapter | `codex`, `hermes`, `cli`, plus claude's own events | `board_api.py:1533`, `1542` | an unknown engine name resolves to the default engine (`_panel_engine`, `board_api.py:1565`), which reads claude events and answers `empty` when there are none |

The panel is read-only in every path: no task row is created, no `review_status` is changed, no
`board.queue` position moves, and the run's own final payload is untouched by a panel read.

## The floating shell (2026-12-06)

The panel is a floating window (`.run-task-list-shell`, panel `#run-task-list.run-task-list-panel`) that the user can drag.
Four rules, pinned by `tests/board_task_list.test.js`:

- **The shell lives in `<body>`.** `renderHead` creates it inside `#head`, and `#head` has a `backdrop-filter`, which makes
  it the containing block of fixed children: the panel moved with the header and could not be brought to the front. After
  creation `adoptShell()` moves the shell to `<body>`; `body:has(#tabruns:not(.on)) > .run-task-list-shell` hides it on the
  other tabs.
- **Focus makes it opaque.** The panel is translucent when it is not in use. A focus inside it (`panelActive`) adds
  `tl-active`, which restores full opacity and brings the shell to the front; a click outside removes it.
- **A drag outside the window can be undone.** `endDrag` keeps at least a grip of the header inside the window, so a panel
  dragged out of the window is still reachable and can be dragged back.
- **The scroll position survives a repaint.** The panel repaints on every poll; the scroll offset of the list is read before
  the repaint and set after it, so scrolling down no longer jumps back to the top.
