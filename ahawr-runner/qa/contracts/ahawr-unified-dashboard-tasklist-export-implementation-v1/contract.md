# Dashboard: unified mission screens (tabs, filter chips and clear all, mission grouping, the task-list counter, the export button, responsive breakpoints)

> Images: NOT RUN for every screen below. No png was captured in this task: the Worker has
> no chromium and no live deployment to point a browser at (`qa_contract.py` checks the
> reference pngs next to the contract at `qa_contract.py:149-152`; the operator captures them
> later with `QA_STACK_MODE=inprocess python -m ahawr_runner.qa capture --contract
> ahawr-unified-dashboard-tasklist-export-implementation-v1`). Each screen section carries an
> explicit "Reference image: NOT RUN" line naming the png the capture must produce.
> Every route named here exists in `ahawr-runner/src/ahawr_runner/dashboard.py`: the page is
> the single route `/` (`dashboard.py:324`); the data routes are `/api/runs` (`dashboard.py:477`),
> `/api/filter-values` (`dashboard.py:551`), `/api/runs/{run_id}/export` (`dashboard.py:659`)
> and `/api/sessions/{session_id}/export` (`dashboard.py:666`).

## Tabs navigation
- Open: route `/`, viewport 1280x800 and 430x900 (the tab bar wraps only in the mobile view)
- Layout: the tab bar `<nav class="tabs" id="viewtabs">` sits under the guards strip
  `#guardstrip` (`dashboard.html:458-459`); it holds three buttons — Runs (`id="tabruns"`),
  Missions (`id="tabboard"`), Providers (`id="tabprov"`). The active tab carries class `on`
  (accent colour and accent underline, `dashboard.html:272-274`). The Missions tab swaps in
  `#boardpane` with the iframe `#boardframe` (`dashboard.html:460-462`); the runs tab keeps
  `#runview` inside `#main` (`dashboard.html:297-301`).
- Reference image: NOT RUN — no png captured; the capture must save `tabs-navigation-reference.png`.
- C1: the tab bar has exactly three buttons, Runs, Missions and Providers, and only the
  active one carries class `on` (`dashboard.html:459`, `.tabs button.on` at `dashboard.html:274`).
- C2: the guards strip `#guardstrip` is above the tab bar and visible in both tabs
  (comment "always visible in both tabs", `dashboard.html:303`; CSS `dashboard.html:305-309`);
  it is hidden only via its own `[hidden]` attribute (`dashboard.html:306`).
- C3: clicking Missions opens the board iframe `#boardframe` inside `#boardpane`
  (`dashboard.html:460-462`) without removing the tab bar from the page
  (the shared `#content` note, `dashboard.html:297-299`).
- C4: the Providers tab button is absent when the page is read-only:
  `html[data-readonly="1"] #tabprov { display: none; }` (`dashboard.html:200`; the flag is
  computed server-side at `dashboard.py:322`).

## Filters chips: the clear-all control
- Open: route `/`, select values offered by `GET /api/filter-values` (`dashboard.py:551`), viewport 1280x800
- Layout: the tag row `#tags` sits in the sidebar header (`dashboard.html:446`), hidden while
  no chip exists (`dashboard.html:1064-1065`). Chips paint in order: the count chip, one chip
  per selected field value with its own `✕` remove button, then the `clear all` button
  (`renderTags`, `dashboard.html:1043-1061`); the hint `#taghint` explains AND/OR combining
  (`dashboard.html:447`).
- Reference image: NOT RUN — no png captured; the capture must save `filters-clear-all-reference.png`.
- C5: with at least one filter value the first chip is `<span class="tag selcount">N selected</span>`
  printed before the field chips (`dashboard.html:1046-1048`); it has no `data-field` and no
  remove button, so it is not removable (`dashboard.html:1048`).
- C6: the last control before the back link is exactly
  `<button class="tag all" title="Clear all filters">clear all</button>` (`dashboard.html:1060`),
  and clicking it runs `clearFilter(S.filter)` (`dashboard.html:1070`).
- C7: after removing every value the tag row and its hint disappear: `box.hidden = !chips.length`
  and `$("#taghint").hidden = !chips.length` (`dashboard.html:1064-1065`).

## Grouping: the Unassigned group
- Open: route `/` with the Runs list, click the Mission mode in `#grouprow`, viewport 1280x800
- Layout: `#grouprow` (`dashboard.html:453`) holds one button per mode of
  `GROUP_MODES = ["recent", "mission"]` (`dashboard.html:648`) painted by `renderGroupRow`
  (`dashboard.html:895-903`), plus a `mission map unavailable` note when the board read fails
  (`dashboard.html:902`). In mission mode the list is sections `.mgroup` with a header label
  and a run count (`dashboard.html:888-890`).
- Reference image: NOT RUN — no png captured; the capture must save `grouping-unassigned-reference.png`.
- C8: the group row shows exactly the buttons `Recent` and `Mission`, the active one with
  `aria-pressed="true"` (`dashboard.html:899-900`); the mode survives reload through
  `group=mission` in the hash (`writeUrl` `dashboard.html:779`, read by `parseRunsHash` `dashboard.html:682`).
- C9: runs whose mission is not named by a live board state land in one last group labelled
  `Unassigned`: `groupRunsByMission` takes the label from
  `L("dashboard.group.unassigned", "Unassigned")` (`dashboard.html:888`; the orphan rule is
  documented at `dashboard.html:661-663`); the key exists in `board_i18n_en.json:58` and
  `board_i18n_ru.json`.
- C10: while the board store is unreachable the row keeps both mode buttons and appends the
  span `mission map unavailable` (`dashboard.html:902`), bounded by `MISSION_MAP_TTL_MS`
  (`dashboard.html:908`).

## Task List: the "X of Y completed" counter
- Open: route `/` with a run selected (`GET /api/runs`, `dashboard.py:477`) and the
  `run_task_list_panel` feature on, viewport 1280x800 and 390x844
- Layout: the panel lives in the fixed shell `.run-task-list-shell` top-right,
  `max-width: 320px` (`dashboard.html:367-371`); its opener is the `Tasks` toggle
  `#run-task-list-toggle` in `#run-toolbar` (`dashboard.html:1116`). At 760px and below the
  shell becomes a bottom sheet: `top: auto; bottom: 8px; left: 8px; right: 8px; max-width: none`
  (`dashboard.html:400-402`). The header shows the totals line then the progress bar, then
  the task rows.
- Reference image: NOT RUN — no png captured; the capture must save `task-list-counter-reference.png`.
- C11: the header renders exactly `<p class="tl-count">{completed} of {total} completed · {percent}%</p>`
  filled from the i18n key `run_task_list_completed_count` = "{completed} of {total} completed"
  (`board_task_list.js:204-205,210`, `board_i18n_en.json:168`).
- C12: the same counters drive a native bar `<progress class="tl-progress" value=… max=…
  aria-label="Task progress">` (`board_task_list.js:209`), the percent being rounded by
  `progressPercent` (`board_task_list.js:105-108`).
- C13: at viewport 390x844 the answer page has no horizontal scroll and the toolbar, tabs and
  strip wrap: pinned by scenario `qa/scenarios/run_task_list_responsive.yaml` (steps at 390x844
  and 1280x800, `no_horizontal_scroll: true`).

## Export button
- Open: route `/` with a run selected; the links hit `/api/runs/{run_id}/export`
  (`dashboard.py:659`) and `/api/sessions/{session_id}/export` (`dashboard.py:666`), viewport 1280x800
- Layout: the run head ends with the span `#run-export.exports`: the label "Export this run",
  run `.md`/`.json` links, a `· session` pair of `.md`/`.json` links, and the button
  `#run-export-mission` labelled "Export full mission" (`dashboard.html:1389-1391`). The run
  toolbar separately holds `#run-export-full-mission` labelled "Full Mission Export"
  (`dashboard.html:1117`).
- Reference image: NOT RUN — no png captured; the capture must save `export-button-reference.png`.
- C14: every export anchor points at the mounted routes: `api/runs/{run_id}/export?format=md|json`
  matches `/api/runs/{run_id}/export` (`dashboard.py:659`) and
  `api/sessions/{sessionKey}/export?format=md|json` matches `/api/sessions/{session_id}/export`
  (`dashboard.py:666`) (`dashboard.html:1389-1390`).
- C15: the toolbar button `#run-export-full-mission` is present for every selected run
  (`dashboard.html:1117`), wired at `dashboard.html:1126` to `exportMissionFull`, which fetches
  `api/export/mission/{runId}` and its `/markdown` variant (`dashboard.html:1220-1236`) and
  shows an alert on failure (`dashboard.html:1236`).
- C16: in the mobile view the export block stacks vertically and each link and button gets at
  least 44px touch size: `.exports { flex-direction: column }` and
  `button, .exports a { min-height: 44px; min-width: 44px }` (`dashboard.html:324,326`).

## Responsive breakpoints
- Open: route `/`, viewport 1280x800 (also pinned at 390x844 and 430x900)
- Layout: three breakpoint families drive the page: at ≤1100px the inspector overlays fixed
  (`dashboard.html:288`); at ≤760px the body stacks column, `#side` caps at 38vh and the run
  row grid re-sizes (`dashboard.html:289-296`); at ≤430px or on coarse pointers ≤1100px the
  whole page moves to touch layout: 44px controls, wrapping tab bar, sidebar hidden on the
  board/guards panes (`dashboard.html:340-362`). The JS picks the mode with
  `matchMedia("(max-width: 760px)")` and the coarse probe
  (`dashboard.html:21-22`), and the `View` button `#viewbtn` (`dashboard.html:445`) toggles the
  `view-mobile` / `view-desktop` classes on `<html>` (`dashboard.html:36-37`).
- Reference image: NOT RUN — no png captured; the capture must save `responsive-breakpoints-reference.png`.
- C17: the narrow probe is exactly `(max-width: 760px)` and the coarse probe is
  `(pointer: coarse) and (hover: none) and (max-width: 1100px)` (`dashboard.html:21-22`).
- C18: at 1280x800 the page shows side-by-side (`#side` left, content right) with the tab bar
  intact and no horizontal scroll (`dashboard.html:297-301`; the QA scenario asserts
  `no_horizontal_scroll: true` at 1280x800, `qa/scenarios/run_task_list_responsive.yaml:36-40`).
- C19: at 390x844 (≤760px) the run rows become the compact grid
  `grid-template-columns: 44px 50px 76px 1fr` with the gut hidden (`dashboard.html:292`) and the
  tab bar wraps (`dashboard.html:329`).
