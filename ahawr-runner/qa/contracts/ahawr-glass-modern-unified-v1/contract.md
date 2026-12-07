# AHAWR glass modern unified UI v1: the filter panel, separated fields, chips, the grouping toggle, the task-list overlay, tab coverage

> Images: NOT RUN for every screen below. No png was captured in this task: the Worker has no
> chromium and no live deployment to point a browser at (`qa_contract.py:149-152` checks the
> reference pngs next to the contract; the operator captures them later with
> `QA_STACK_MODE=inprocess python -m ahawr_runner.qa capture --contract
> ahawr-glass-modern-unified-v1`). Each screen section carries an explicit "Reference image:
> NOT RUN" line naming the png the capture must produce.
>
> Prerequisite the operator must stage: the plate skeleton exists in the dashboard shell
> (`dashboard.html:461-467`, `#filterpanel.filter-panel` still `hidden`) and its glass rules exist
> (`glass.css:370-586`), but no page mounts it: `grep -rn "BoardFilters\." src/ahawr_runner`
> returns only the export at `board_filters.js:380-384` and the node test. The second gap is
> grouping: the glass rules of the `.mission-group` family (`glass.css:594-673`) target markup no
> page emits — `board_mission_groups.js` is loaded only by its node test
> (`tests/board_mission_groups.test.js:35`), not by `dashboard.html` or `board.html` (whose script
> list, `board.html:34-74`, does not name it), while the Mission mode of the shell paints `.mgroup`
> sections (`dashboard.html:902-903`) that `glass.css` has no rule for. The criteria below are
> written against what the shell actually renders, so a scenario that screenshots a raised plate
> or a raised group needs the mount wired first.
>
> Routes: the page is the single route `/` (`dashboard.py:324-325`); the offered filter values
> come from `GET /api/board/filter-options` (`board_api.py:1875`, built by `_filter_options`
> at `board_api.py:1840`); the task list data comes from `GET /api/board/runs/{run_id}/task-list`
> (`board_api.py:2842`). The glass token layer is added after the base sheet: `board.css` then
> `glass.css` (`dashboard.html:439-441`).

## Filter panel plate in the runs sidebar
- Open: route `/`, viewport 1280x800 and 430x900 (at 760px and below the plate is a fixed drawer)
- Layout: `<aside id="filterpanel" class="filter-panel" hidden>` sits in the sidebar under the
  group row `#grouprow` (`dashboard.html:455,461-467`); the glass layer raises it as a raised
  surface with the children left unblurred (`glass.css:389-392,401`); its head is the title plus
  the count badge, then the search, then the hint, then the chips, then the fields, then the
  clear button (`dashboard.html:462-467`).
- Reference image: NOT RUN — no png captured; the capture must save `filter-panel-plate-reference.png`.
- C1: the plate head in the skeleton is `<div class="filter-head"><h2 class="filter-title" id="filtertitle"
  data-i18n="filter.title"></h2><span class="filter-count" id="filtercount" hidden></span></div>`
  (`dashboard.html:462`); the painter replaces the whole plate with its own head
  `<div class="filter-head"><span class="filter-title">Filters</span>` and appends the count span
  `N selected` only when `selectedCount(filter) > 0` (`board_filters.js:302-307`); the count takes
  the badge tint, never a colour the JS invents (`glass.css:407`).
- C2: before the options answer arrives the plate holds exactly
  `<p class="filter-loading">Loading...</p>`, and after a failed answer exactly
  `<p class="filter-error">Could not load filter options: <reason></p>` (`board_filters.js:291-300`;
  tints `glass.css:417-422`). In both states no field, no chip and no clear button is painted
  (`board_filters.js:296,300`).
- C3: the search box `<input type="search" id="filtersearch" class="filter-search">` and the hint
  `<p class="filter-hint">Values in one field match with OR, different fields with AND.</p>` are
  on the plate (`dashboard.html:463-464`); the mount builds the search node itself
  (`board_filters.js:359-362`) and the hint is repainted on every paint
  (`board_filters.js:309-313`).
- C4: at 430x900 the plate is the fixed bottom drawer (bottom and side insets from the glass
  gap tokens, `glass.css:566-570`; at 520px and below the insets tighten to the small gap,
  `glass.css:586-588`), and every control inside it is at least `--glass-touch-min` tall
  (`glass.css:580`, the token defined at `glass.css:97,312`).

## Filter fields: source, provider, role and status in separate groups
- Open: route `/`, the plate painted from `GET /api/board/filter-options`, viewport 1280x800 and 900x600
- Layout: `.filter-fields#filterfields` is a row of `.filter-field` groups, one per field, each
  opening with its own `.filter-field-label` (`dashboard.html:466`, `glass.css:505-510`); at
  900px and below the groups become one column and the search spans the plate (`glass.css:557-561`).
- Reference image: NOT RUN — no png captured; the capture must save `filter-fields-separated-reference.png`.
- C5: the four fields come from four separate answer groups, `OPTION_GROUPS = { source: "sources",
  provider: "providers", role: "roles", status: "statuses" }` (`board_filters.js:22`), so each
  field paints its own group with its own label and no value of one field appears in another
  field's group (`board_filters.js:324-331`).
- C6: an option button carries class `filter-option`, and the class `sel` only when its value is
  in that field's list (`board_filters.js:269-271`); the `sel` tint is defined only by the
  selected token pair (`glass.css:525-527`), never by a class the JS invents.
- C7: a group the map does not know still paints under its own name with the values exactly as
  the answer sent them (`board_filters.js:199-210`), and the search keeps whole values: a value
  either matches as a whole substring or is not offered at all (`board_filters.js:232-242`), so
  nothing is truncated on the plate.

## Filter chips and the clear-all control
- Open: route `/` with at least two values selected in the filter state, viewport 1280x800
- Layout: the chips row `.filter-chips#filterchips` sits between the head and the fields
  (`dashboard.html:465`), one chip per selected value, and the single button
  `.filter-clear#filterclear` closes the plate (`dashboard.html:467`).
- Reference image: NOT RUN — no png captured; the capture must save `filter-chips-clear-reference.png`.
- C8: every chip is `<span class="filter-chip"><span class="filter-chip-label">Field: value</span><button
  class="filter-chip-remove" data-field="…" data-value="…">✕</button></span>`
  (`board_filters.js:244-257`), and the row is appended only when there is at least one chip
  (`board_filters.js:318-319`).
- C9: the tint of a status chip comes from the attributes of its own remove button, never from a
  reason text: the four rules are keyed on `data-field="status"` with `data-value` completed /
  running|in_progress / failed|interrupted / cancelled|deleted (`glass.css:480-501`).
- C10: the `Clear all` button is painted only while `selectedCount(filter) > 0`
  (`board_filters.js:335`, accent text token `glass.css:537-540`), and clicking it clears every
  field, so on the repaint the chips row, the count badge and the button are all gone
  (`board_filters.js:89-92,318-319,335`).

## Grouping toggle and mission groups
- Open: route `/` with the runs list, click the Mission mode of `#grouprow`, viewport 1280x800
- Layout: `#grouprow.grouprow` (`dashboard.html:455`) holds one `.gbtn` per entry of
  `GROUP_MODES = ["recent", "mission"]` (`dashboard.html:662`) painted by `renderGroupRow`
  (`dashboard.html:909-918`); in Mission mode each group is a `section.mgroup` inside `#list`
  (`dashboard.html:899-904`), styled by the base sheet (`dashboard.html:122-125`) with no rule in
  the glass layer.
- Reference image: NOT RUN — no png captured; the capture must save `grouping-toggle-reference.png`.
- C11: the row shows exactly the buttons Recent and Mission, the active one carrying class `on`
  and `aria-pressed="true"` (`dashboard.html:913-914`, base rule `dashboard.html:120`); when the
  board read failed the row still keeps both buttons and appends the span
  `mission map unavailable` (`dashboard.html:916`).
- C12: every group is `<section class="mgroup"><div class="mhead"><b>label</b><span class="mcount">N</span></div>`
  followed by its run rows, and the count equals the number of runs in the group
  (`dashboard.html:890-903`); each run row keeps the status, source, role, model and time marks in
  its own `.item` (`dashboard.html:891-897`).
- C13: the runs no live mission state names land under the group labelled `Unassigned` from the
  i18n key `dashboard.group.unassigned`, and that group is always last, after every named mission
  group, in the order the runs list already has (`dashboard.html:675-692`).
- C14: the mode is page state written to the hash as `group=mission` and dropped when it is
  `recent`, so a reload or a shared link keeps the Mission grouping; any other value falls back to
  `recent` (`dashboard.html:800,906-908,665`). No group carries a fold control in this shell: the
  `data-fold` markup and its glass rules (`board_mission_groups.js:243-247`, `glass.css:660-662`)
  are unexercised on `/`, so the scenario must assert no fold button on `.mgroup` rather than a
  collapsed state.

## Run task list overlay
- Open: route `/` with a run selected while the feature `run_task_list_panel` is on
  (`features_defaults.json:50`), viewport 1280x800 and 390x844
- Layout: the overlay is the fixed shell `.run-task-list-shell` (`dashboard.html:370`) holding the
  panel `.run-task-list-panel#run-task-list role="dialog"` (`dashboard.html:1404-1406`); its
  opener is the `Tasks` toggle `#run-task-list-toggle` in `#run-toolbar` (`dashboard.html:1130`).
- Reference image: NOT RUN — no png captured; the capture must save `task-list-overlay-reference.png`.
- C15: the toggle carries `aria-controls="run-task-list"` and `aria-expanded`, and its accent
  border shows only when expanded (`dashboard.html:1130`, rules `dashboard.html:372-373`). With
  the flag off the whole marked block is stripped from the page, so neither the `Tasks` button nor
  the shell exists (`dashboard.py:143-147`).
- C16: the glass layer sizes the shell to the 340-380px width band and puts it above the page
  content (`glass.css:688-694`), and the panel to the 40-45vh height band with its own scroll
  (`glass.css:695-707`); at 900px and below the width band gives up and the panel caps at 40vh
  (`glass.css:709-710`), at 760px and below the shell spans the bottom edge and the panel caps at
  45vh (`glass.css:715-716`, base sheet rule `dashboard.html:402-403`).
- C17: the panel head `.tl-head` with `.tl-panel-title` and the sync word `.tl-sync` is painted in
  every state before any row exists — loading, empty, unsupported, error — each state carrying its
  own tint (`dashboard.html:388-391` for the head rules, `dashboard.html:429-433` for the state
  tints, head markup `board_task_list.js:168,185`).
- C18: at 390x844 the overlay sits on the bottom edge and the page has no horizontal scroll, and
  at 520px and below the head wraps and every panel button takes `--glass-touch-min`
  (`glass.css:718-724`).

## Tab coverage of the glass panes
- Open: route `/`, each tab in turn, viewport 1280x800
- Layout: the strip `<div id="guardstrip" class="glass-strong">` (`dashboard.html:472`, the tint
  rule `board.css:798`) sits above the tab bar `<nav class="tabs" id="viewtabs">`
  (`dashboard.html:473`); the bar holds Runs, Missions and Providers, Providers is hidden in the
  read-only page (`dashboard.html:200`), the Guards button and its `#guardspane.glass` pane are
  appended only when the guard history answers (`dashboard.py:221-227,393`, appended at
  `dashboard.html:1895-1899`), and the Control block is stripped unless `DASHBOARD_OPS_TAB` is on
  (`dashboard.py:264-267`, block `dashboard.html:1989-2044`).
- Reference image: NOT RUN — no png captured; the capture must save `tab-coverage-reference.png`.
- C19: the Runs region takes the glass surfaces section by section: `#run-toolbar`
  (`glass.css:756`), the run head `#head` (`glass.css:785`), the metric band `.stats`
  (`glass.css:801`, markup `dashboard.html:1410`), `#run-timeline` (`glass.css:816`, markup
  `dashboard.html:1134`), `#run-ledger` (`glass.css:826`) and `#run-inspector` (`glass.css:841`,
  markup `dashboard.html:1136`).
- C20: the Providers, Control and Guards panes tint from the state names the JS already paints,
  not from a reason string: the pills `.bvprov-pill` and `.bvprov-pill.off` (`glass.css:872,877`),
  the Control chips `#controlpane .ct-st.ok|done`, `.error|failed|rejected`, `.off`
  (`glass.css:924-934`), and the guard rows `#guardspane .gt-item`, `.gt-item.on`, `.gt-loading`
  (`glass.css:969,975,986`).

### Scenario map for T049-T051 (every criterion above belongs to exactly one scenario)
- `qa/scenarios/glass_filter_panel.yaml` — C1, C2, C3, C4 (plate, loading, error, mobile drawer).
- `qa/scenarios/glass_filter_fields.yaml` — C5, C6, C7 (four separated groups, the `sel` state,
  unknown group and whole-value search).
- `qa/scenarios/glass_filter_chips.yaml` — C8, C9, C10 (chip markup, status tint from attributes,
  clear all).
- `qa/scenarios/glass_grouping_toggle.yaml` — C11, C12, C13, C14 (mode buttons, group shell, fold,
  Unassigned has no fold).
- `qa/scenarios/glass_task_list_overlay.yaml` — C15, C16, C17, C18 (toggle aria, width and height
  bands, head in every state, mobile sheet).
- `qa/scenarios/glass_tab_coverage.yaml` — C19, C20 (runs region surfaces, Providers/Control/Guards
  tint states).
