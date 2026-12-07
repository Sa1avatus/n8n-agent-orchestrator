# Dashboard: the run task-list panel (the Tasks button, its states, its live update, its narrow layout)

> Blocker in one line: the two reference images named below do not exist yet, so `validate_contract`
> reports `screen N: reference image ... not found` (`qa_contract.py:137-139`). They must be captured by
> the operator with `QA_STACK_MODE=inprocess python -m ahawr_runner.qa capture --contract ahawr-run-task-list-panel`
> once chromium is available: `python -c "import playwright"` in this Worker prints `ModuleNotFoundError:
> No module named 'playwright'`, and `_capture` validates the contract before opening a browser
> (`qa.py:354`, browser opened at `qa.py:373`), so no png could be produced here.

> Reachability limit, quoted so the scenarios stay honest: the QA stack starts Postgres and the
> dashboard only (`_start_postgres` and `_start_dashboard` in `qa_stack.py`, the dashboard process at
> `qa_stack.py:336-363`), and that process loses `CLAUDE_RUNNER_URL` from its environment
> (`dashboard_env_excluded`, `qa_stack.py:342-348`), so `app.state.runner` stays unset
> (`dashboard.py:200-204`) and `GET /api/runs` answers with no rows (`sources`, `dashboard.py:314-315`).
> `render()` returns before `renderHead` when no run is selected (`dashboard.html:1054-1057`), and the
> panel shell (toggle plus the panel div, `dashboard.html:1091-1097`) is painted only inside
> `renderHead`. Everything that needs an open panel is therefore pinned by the node
> tests named in the items below, not by a browser scenario.

## Dashboard page: the run head with the Tasks button closed
- Open: route `/`, viewport 1280x800 (the QA fixture has no run, so the head is not rendered: see the
  blocker note above; with a run the head is `#head` after the status mark and the Stop button)
- Layout: `#head` is an `<h2>` then a `<div class="meta">` line holding the status mark, the Stop
  button for a live run, the source mark, the role mark, then the model, provider, session, cwd and
  started spans (`dashboard.html:1084-1090`): the meta row carries no Tasks button. The panel lives in
  a fixed top-right shell right after that row (`dashboard.html:1091-1097`), whose toggle is the only
  opener and whose panel div is `hidden` until a payload paints it (`dashboard.html:1095`).
- Reference image: run-task-list-panel-closed-reference.png
- C1: the button is exactly `<button type="button" class="tasks" aria-expanded="false" aria-controls="run-task-list">Tasks<span id="run-task-list-count" hidden></span></button>`
  (`dashboard.html:1093`, the toggle of the shell): the label is the i18n key `run_task_list_button_label` with the English
  fallback `"Tasks"` (`board_i18n_en.json:157`, `board_i18n_ru.json:157`), and the counter span is
  hidden and empty until a ready payload fills it (`board_task_list.js:129-134`, cleared on close at
  `:160-164`). Pinned by `tests/run_task_list.test.js:329-340` and `tests/dashboard_task_list.test.js:69-75`;
  the scenario `qa/scenarios/run_task_list_button.yaml` pins the marker the button sits in.

## Dashboard page: the panel open in one of its states
- Open: route `/`, click the Tasks button of the selected run, viewport 1280x800
- Layout: the panel `#run-task-list` (class `run-task-list-panel`) holds a Close button first, then
  one state paragraph (`tl-state tl-loading`, `tl-empty`, `tl-unsupported`, `tl-error`) or the count
  line plus one `<li>` per task row (`board_task_list.js:96-116`); the rows are chips plus title,
  description, dependencies, owner and blocked reason (`:73-91`).
- Reference image: run-task-list-panel-open-reference.png
- C2: the markup and its script are inside the `<!--run-task-list-panel-->` marker block
  (`dashboard.html:350-386`, `:1091-1097`), and with the flag off the server strips every
  block out of the page: `_RUN_TASK_LIST_PANEL_MARKUP` (`dashboard.py:143`) applied at
  `dashboard.py:326-327`, so neither the shell nor `<script src="/static/board_task_list.js">`
  (`dashboard.html:385`) is in the HTML. Pinned by `tests/dashboard_task_list.test.js:186-192`.
- C3: the gate is fail-closed in both readers: `_run_task_list_panel_enabled` parses the stored
  `features_json` and returns false for an unreadable store or broken JSON (`dashboard.py:757-772`),
  and `flagOn()` in the client GETs `/api/board/features` and returns false when the route is
  unreachable or the JSON is broken (`board_task_list.js:41-57`); `features_defaults.json:50` ships
  `"enabled": true` while the runner config default stays false (`config.py:794`, `config.py:968`).
  Scenario: `qa/scenarios/run_task_list_button.yaml`.
- C4: opening the panel changes no URL and no route: the panel is a div inside the `#head` shell
  (`dashboard.html:1095`, `role="dialog" aria-label="Run task list"`) and `board_task_list.js`
  contains no `location`, `history` or `hash` call
  (grep over the file reaches none); the panel is not a route and the dashboard never re-navigates.
- C5: the open state is visible on the button itself: `.tasks[aria-expanded="true"] { border-color: var(--accent); background: var(--sel); }`
  (`dashboard.html:359-360`, mirrored in `board.css:674`); `paint` sets `aria-expanded="true"`
  (`board_task_list.js:128`) and `closePanel` sets it back to `"false"` (`:157`).
- C6: exactly four close paths, each returning focus to the Tasks button: the Close button
  (`class="run-task-list-close"`, text from key `run_task_list_close` = "Close task list",
  `board_task_list.js:97`, `closePanel` at `:140-165`), a repeat click on the Tasks button
  (`:248-251`), a click outside the panel (`:252-255`), and Escape (`:261-263`). Pinned by
  `tests/run_task_list.test.js:241, 258, 294, 312` and `tests/dashboard_task_list.test.js:145-159`;
  the shell's own Escape handler (`dashboard.html:808`) keeps its scope, which
  `qa/scenarios/run_task_list_close.yaml` pins on the reachable page.
- C7: Escape is scoped: the panel listener acts only while `openRunId` is set (`board_task_list.js:261-263`),
  so a closed panel is never closed again and never shadows the search clear at `dashboard.html:808`.
- C8: the four unavailable states have distinct texts, never a shared placeholder: error
  "Could not read the task list: {error}" (`board_task_list.js:98-101`), unsupported "Task list not
  supported by {engine}" (`:102-105`), loading "Waiting for task events…" plus the run id in a
  `<code>` (`:106-109`), empty "No tasks reported by {provider}" plus the provenance line
  `source: <engine> · run <run id>` (`:110-113`); the ready state prints "{completed} of {total}
  completed" and the rows (`:114-116`). Every key is in both dictionaries (`board_i18n_en.json:158-164`,
  `board_i18n_ru.json:158-164`, parity checked by `tests/dashboard_task_list.test.js:44-68`). Scenario:
  `qa/scenarios/run_task_list_states.yaml`.
- C9: precedence never downgrades a state: error beats unsupported, unsupported beats empty, empty
  beats loading (`docs/task-list-panel.md:129-130`, `board_api.py:2563-2620`); `loading` appears only
  for a live run (`_PANEL_LIVE_STATUSES`, `board_api.py:1545`) and never for a run in
  `_PANEL_FINAL_STATUSES` (`:1553`); `cancelled` and `deleted` count in neither the progress nor the
  total (`_PANEL_UNCOUNTED_STATUSES`, `:1549`). The route answers 404 with the flag off before the
  header check and 403 without `X-AHAWR-Dashboard: 1` (`board_api.py:2563-2565`).
- C10: the live update is bounded and has no second timer: `POLL_SECONDS = 3`, `MAX_POLLS = 60`
  (`board_task_list.js:12-13`), checked before every schedule in `schedulePoll` (`:167-174`); rows
  arrive through the dashboard cycle (`setInterval(loadRuns, 3000)` at `dashboard.html:1633` →
  `render()` → `RunTaskListPanel.syncAfterRender` at `dashboard.html:1062-1066` → `refreshOnCycle`,
  `board_task_list.js:181-189`), which exits when the run is not live, when this cycle delivered no
  new event count, when a fetch is already in flight, or when the panel is closed; a payload with
  `final: true` stops both (`:185`, `:224`). Scenario: `qa/scenarios/run_task_list_live_update.yaml`;
  the exits are pinned by `tests/run_task_list.test.js:547-585`.
- C11: run and session isolation: `load()` drops a payload whose `run_id` is not the open run's and a
  payload whose `session_id` is not the open run's (`board_task_list.js:200-207`), and
  `syncAfterRender` closes the panel as soon as another run is selected (`:269-271`). Pinned by
  `tests/run_task_list.test.js:661-769`.
- C12: the narrow layout: at `max-width: 760px` the dashboard shell drops to the bottom edge and the
  panel inside it becomes the sheet (`dashboard.html:371-373`, `top: auto; bottom: 8px; left: 8px;
  right: 8px; max-width: none`, panel `max-height: 40vh` with the sheet shadow),
  the board page mirrors it full-bleed at 45vh (`board.css:687-689`), and the shell's own rule puts
  `#side` above the content (`dashboard.html:275-279`), so nothing at 390x844 gains a horizontal
  scroll. Scenario: `qa/scenarios/run_task_list_responsive.yaml`; the sheet rule itself is pinned by
  `tests/dashboard_task_list.test.js:186-192` and the chip CSS by `tests/run_task_list.test.js:899`.
- C13: a long list scrolls inside the panel rather than stretching the page:
  `.run-task-list-panel { max-height: 240px; overflow-y: auto; }` (`dashboard.html:365`,
  `board.css:664`), each row `padding: 6px 10px` with the last row borderless (`dashboard.html:366-368`),
  and the description and blocked reason are clipped to 200 characters on one line for display only
  (`oneLine`, `board_task_list.js:82, 88`) while the payload keeps the full text.
