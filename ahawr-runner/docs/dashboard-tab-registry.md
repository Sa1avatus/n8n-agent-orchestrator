# Dashboard tab registry — top level

Research of the dashboard shell as it actually exists: `src/ahawr_runner/dashboard.py` and
`src/ahawr_runner/dashboard.html` (line numbers are of the working tree, 2026-12-01). Each
section is one top-level tab; every entry below is a grep hit in those two files. The
inside of the board frame is out of scope in the tables above; the screens nested inside a tab
(`board_views.js`, `board_view_*.js`, `board_guards.js`, `features_defaults.json`) are listed in the
nested part at the end of this file.

## How the shell registers the tabs

| What | Where |
| --- | --- |
| the tab bar | `dashboard.html:425` `<nav class="tabs" id="viewtabs"><button id="tabruns" class="on" type="button">Runs</button><button id="tabboard" type="button">Missions</button><button id="tabprov" type="button">Providers</button></nav>` |
| Guards and Control are appended, not in the markup | `dashboard.html:1651` `document.getElementById("viewtabs").appendChild(btn);` (guards) and `dashboard.html:1743` (control) |
| one variable holds the visible pane | `dashboard.html:1585` `let TAB = "runs";`, changed by `dashboard.html:1587` `function setTab(name) {`, mirrored on the document: `dashboard.html:1592` `document.documentElement.dataset.pane = name;` |
| the hash is the tab state | `dashboard.html:1609` `function syncTab() {` → `dashboard.html:1611` `setTab(h.startsWith("#board") ? "board" : h === "#guards" && guardsTabOn ? "guards" : "runs");` |
| the page is one route | `dashboard.py:321` `@app.get("/", response_class=HTMLResponse)`; the template is read at `dashboard.py:260` `page = resources.files("ahawr_runner").joinpath("dashboard.html").read_text("utf-8")` |

## Runs

| Route / hash key | Open method | Template | API / data source |
| --- | --- | --- | --- |
| no own route: the whole shell is `/` (`dashboard.py:321`). The filter lives in the hash: `dashboard.html:611` `// the runs hash is "#field=value&...&from=board/<...>#run=<id>"`, read by `dashboard.html:614` `function parseRunsHash(hash) {`; a board hash is not a run filter: `dashboard.html:616` `if (h.startsWith("#board")) return { filter: {}, from: "", run: "" };  // the board tab owns this hash`; deep link written at `dashboard.html:715` `const newHash = (query ? "#" + query : "") + (S.sel ? "#run=" + encodeURIComponent(S.sel) : "");` | button `id="tabruns"` (`dashboard.html:425`), click at `dashboard.html:1663` clears the board/guards hash (`dashboard.html:1664`) then `dashboard.html:1665` `setTab("runs");`; the tab is `on` by default in the markup | `dashboard.html` itself (`dashboard.py:260`), run list in `<nav id="list">` (`dashboard.html:421`) | `dashboard.py:474` `@app.get("/api/runs")`; `dashboard.py:565` `@app.get("/api/search")`; `dashboard.py:609` `@app.get("/api/runs/{run_id}/events")`; `dashboard.py:613` `@app.post("/api/runs/{run_id}/cancel")`; `dashboard.py:634` `@app.get("/api/runs/{run_id}/export")`; `dashboard.py:641` `@app.get("/api/sessions/{session_id}/export")` |

Runs state keys: `dashboard.html:501` `const S = { runs: [], sel: null, run: null, entries: [], next: 0, live: null, pick: null, tab: "summary",`; the run-detail sub-tabs are separate from the top level — `dashboard.html:1403` `<div class="tabs">${tabs.map((t) => `<button class="${t === S.tab ? "on" : ""}" data-tab="${t}">…` with `dashboard.html:1400` `if (!tabs.includes(S.tab)) S.tab = tabs[0];`.

## Missions

| Route / hash key | Open method | Template | API / data source |
| --- | --- | --- | --- |
| hash `#board` plus the board's own sub-hash, which the shell forwards into the frame: `dashboard.html:1670` `location.hash = "#board";`, `dashboard.html:1691` `window.addEventListener("hashchange", () => {` → `dashboard.html:1695` `if (view && view.location.hash !== location.hash) view.location.hash = location.hash;` | button `id="tabboard"` (`dashboard.html:425`), click handler `dashboard.html:1667`, sets `TAB = "board"` through `dashboard.html:1611`; the frame is created empty and given its src on demand: `dashboard.html:1604` `if (board && !boardframe.src) boardframe.src = boardFrameUrl();` | the board document: `dashboard.html:1433` `function boardFrameUrl() { return "/static/board.html" + (location.hash \|\| "#board"); }`, served by `dashboard.py:340` `@app.get("/static/{name}", response_class=Response)` against the allowlist `dashboard.py:333` `_board_static = re.compile(r"^board[a-z0-9_]*[.](js|css|html)$")`; frame element `dashboard.html:427` `<iframe id="boardframe" title="Missions" hidden></iframe>` | `dashboard.py:284` `board_api.add_board_routes(app, settings)`; mutation routes are gated by the dashboard header at `dashboard.py:273` `path.startswith(("/api/board/", "/api/host-actions/"))`; the shell's tab labels come from `dashboard.html:1451` `fetch("/api/board/i18n", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null))` |

The Providers page is a page *inside* this pane, so the pane's state also carries
`dashboard.html:1586` `let providersOpen = false;  // the Providers page of the board frame is shown`.

## Providers

| Route / hash key | Open method | Template | API / data source |
| --- | --- | --- | --- |
| no hash of its own: the shell keeps the board hash — `dashboard.html:1676` `if (!(location.hash \|\| "").startsWith("#board")) location.hash = "#board";` | button `id="tabprov"` (`dashboard.html:425`), click at `dashboard.html:1675`; it opens the view object of the frame: `dashboard.html:1681` `else boardframe.addEventListener("load", () => { const view = loadedView(); if (view) view.open(); }, { once: true });` with `dashboard.html:1678` `const loadedView = () => boardframe.contentWindow && boardframe.contentWindow.BoardProvidersView;`; open/close is mirrored back by postMessage: `dashboard.html:1684` `if (ev.origin !== location.origin \|\| !ev.data \|\| ev.data.ahawr !== "providers") return;` → `dashboard.html:1685` `providersOpen = ev.data.open === true;` | the Providers page of `board.html` (same frame as Missions); the scripts and sheets come through `dashboard.py:340` `/static/{name}` | `dashboard.py:308` `add_provider_routes(app, secrets, env_source=runner_env_providers)` (the provider routes under `/api/board/…`, header-gated at `dashboard.py:273`) |

Providers state: the tab is marked `dashboard.html:1601` `if (tabprov) tabprov.classList.toggle("on", board && providersOpen);`; in read-only mode the tab is not shown at all — `dashboard.html:188` `html[data-readonly="1"] .stop, html[data-readonly="1"] #tabprov { display: none; }`, the flag from `dashboard.html:435` `<script>fetch("/api/ui-mode", { credentials: "same-origin" })…` (`dashboard.py:317` `@app.get("/api/ui-mode")`).

## Guards

| Route / hash key | Open method | Template | API / data source |
| --- | --- | --- | --- |
| hash `#guards`: `dashboard.html:1656` `btn.addEventListener("click", () => { location.hash = "#guards"; syncTab(); });`; recognised in `dashboard.html:1611`; the runs URL writer never touches it — `dashboard.html:710` `if (location.hash === "#guards") return;  // so does the Guards tab (it may still be loading)` | the tab exists only when the flag says so: `dashboard.html:1567` `if (d && d.tab) enableGuardsTab();` (`dashboard.py:389` `body["tab"] = True`); `dashboard.html:1640` `async function enableGuardsTab() {` creates `dashboard.html:1648` `btn.id = "tabguards";` and the pane `dashboard.html:1653` `pane.id = "guardspane";` inserted after the board pane (`dashboard.html:1655`). With the flag off instead a one-line strip is used: `dashboard.html:424` `<div id="guardstrip"></div>`, filled by `dashboard.html:1545` `function renderGuardStrip(d) {` where `dashboard.html:1550` `el.hidden = !!(d && d.tab);` | `board_guards.css` at `dashboard.html:1645` `css.href = "/static/board_guards.css";`, scripts `dashboard.html:1658` `await loadScript("/static/board_guards_view.js");` and `dashboard.html:1659` `await loadScript("/static/board_guards.js");`, all through `dashboard.py:340` `/static/{name}` | `dashboard.py:369` `@app.get("/api/guards")` (state from `dashboard.py:376` `state = request.app.state.guards.state()`); `dashboard.py:398` `@app.put("/api/guards/{name}")`; `dashboard.py:424` `@app.get("/api/guards/history")`; the supervisor is built in the lifespan: `dashboard.py:227` `app.state.guards = GuardSupervisor(` and started at `dashboard.py:238` `await app.state.guards.start()`; history (hence the tab flag) only exists when the tab is on — `dashboard.py:224` `if guard_settings.tab` |

Guards state: `dashboard.html:1615` `let guardsTabOn = false;`, `dashboard.html:1616` `let guardsMounted = false;`, cached payload `dashboard.html:1560` `let guardCache = null;` refreshed by `dashboard.html:1561` `function loadGuards() {`.

## Control (the ops tab)

| Route / hash key | Open method | Template | API / data source |
| --- | --- | --- | --- |
| hash `#control`: `dashboard.html:1762` `btn.addEventListener("click", () => { location.hash = "#control"; });`; opened on load and on every hash change: `dashboard.html:1772` `globalThis.addEventListener("hashchange", () => showControl(location.hash === "#control"));` and `dashboard.html:1773` `showControl(location.hash === "#control");` | the whole block is between markers — `dashboard.html:1717` `<!--ops-tab-->` … `dashboard.html:1776` `<!--/ops-tab-->`. `dashboard.py:261` `if _bool(dict(os.environ), "DASHBOARD_OPS_TAB", False):` keeps it (`dashboard.py:262`), otherwise it is removed from the page (`dashboard.py:264` `page = re.sub(r"<!--ops-tab-->\n.*?<!--/ops-tab-->\n", "", page, flags=re.DOTALL)`). Inside the block: `dashboard.html:1740` `btn.id = "tabcontrol";` appended to the bar (`dashboard.html:1743`), pane `dashboard.html:1736` `pane.id = "controlpane";` inserted after the board pane (`dashboard.html:1738`); `dashboard.html:1745` `function showControl(on) {` hides the other panes (`dashboard.html:1749` `document.getElementById("main").hidden = true;`, `dashboard.html:1750` `document.getElementById("boardpane").hidden = true;`); the Runs and Missions clicks clear it (`dashboard.html:1763`–`dashboard.html:1764`) | `dashboard.html:1718` `<link rel="stylesheet" href="/static/board_control.css">`, scripts `dashboard.html:1766` `await loadScript("/static/board_control_view.js");` and `dashboard.html:1767` `await loadScript("/static/board_control.js");` | routes are registered only with the same flag: `dashboard.py:285` `if _bool(dict(os.environ), "DASHBOARD_OPS_TAB", False):` → `dashboard.py:286` `add_ops_routes(app, settings)  # the Control tab and run-now talk to these routes` (the ops router lives in `board_ops_api.py`, out of scope). Host actions are defined in the shell itself: `dashboard.py:437` `@app.get("/api/host-actions")`, `dashboard.py:452` `@app.post("/api/host-actions/{request_id}/confirm")`, `dashboard.py:468` `@app.post("/api/host-actions/{request_id}/reject")`; their header gate is `dashboard.py:273` |

Control state: local mount flag `dashboard.html:1744` `let mounted = false;`; Control does not set `TAB`, it uses its own `showControl` (its pane and button are siblings of the ones `setTab` handles).

## Shell-level routes that belong to no tab

| Route | Line | Purpose |
| --- | --- | --- |
| `/healthz` | `dashboard.py:354` | liveness |
| `/manifest.json` | `dashboard.py:359` | PWA manifest, linked at `dashboard.html:7` |
| `/icon.svg` | `dashboard.py:364` | favicon, linked at `dashboard.html:8` |
| `/api/ui-mode` | `dashboard.py:317` | read-only flag, read at `dashboard.html:435` |
| `/static/{name}` | `dashboard.py:340` | the only way board assets reach the page (`dashboard.py:333`) |
| login routes | `dashboard.py:281` `app.routes.extend(login_routes(auth_settings, LoginLimiter()))` | auth, not a tab |

## localStorage and in-page keys of the shell

| Key | Line |
| --- | --- |
| `ahawr-dashboard-theme` | `dashboard.html:12` `const t = localStorage.getItem("ahawr-dashboard-theme");` (also `dashboard.html:438`) |
| `ahawr-dashboard-view` | `dashboard.html:20` `const KEY = "ahawr-dashboard-view";` (mobile/desktop view) |
| `board.lang` | `dashboard.html:1437` `function shellLang() { try { return localStorage.getItem("board.lang") \|\| "en"; } catch (e) { return "en"; } }` — shared with the frame, `dashboard.html:1580` `window.addEventListener("storage", (e) => { if (e.key === "board.lang") renderGuardStrip(guardCache); });` |
| `TAB` / `dataset.pane` | `dashboard.html:1585`, `dashboard.html:1592` |
| `providersOpen` | `dashboard.html:1586` |
| `guardsTabOn`, `guardsMounted` | `dashboard.html:1615`, `dashboard.html:1616` |

## Flags that add or hide a top-level tab

| Flag | Line |
| --- | --- |
| `DASHBOARD_OPS_TAB` (Control) | `dashboard.py:261` (page block) and `dashboard.py:285` (routes) |
| Guards tab (`guard_settings.tab`, seen by the shell as `d.tab`) | `dashboard.py:224`, `dashboard.py:389`, comment `dashboard.html:1613` `// The Guards tab exists only when /api/guards says the tab flag is on (DASHBOARD_GUARDS_TAB): the` |
| guard supervisor on/off | `dashboard.py:216` `# the runner's lifespan): DASHBOARD_GUARDS unset, no tasks run` |
| guard editing | `dashboard.py:401` `…Needs DASHBOARD_GUARDS_EDIT=1 and the dashboard` |

## How a nested view is registered and opened (the board frame)

Second level of the registry: the screens inside a top-level tab. Sources:
`src/ahawr_runner/board_views.js`, `board_view_*.js`, `board_guards.js`, `board_guards_view.js`,
`board_control_view.js`, `board_tabs.js`, `board_readonly.js`, `board_stats_popup.js`, `board_qa.js`,
`board_i18n_ui.js`, `board_features.js`, `features_defaults.json` (line numbers of the working tree,
2026-12-01). The sub-view ids are short — `proj`, `kan`, `lane`, `spr`, `grid` — so a grep for the
words "kanban", "lanes", "sprint", "grid" finds nothing in `features_defaults.json` (it holds flag
names, not view names) and only the module comment and the export object in `board_view_kanban.js`.

| What | Where |
| --- | --- |
| the sub-view bar | `board_views.js:16-22` `VIEW_TABS = [["proj","tab.proj"], ["kan","tab.kan"], ["lane","tab.lane"], ["spr","tab.spr"], ["grid","tab.grid"]]`, drawn `board_views.js:138-145` with `aria-pressed` per tab |
| the sub-hash | `board_views.js:56-69` `parseViewHash` reads `#board/view/<view>?project=<key>`; `board_views.js:71-75` `buildViewHash` writes it; the shell forwards the whole hash into the frame (`dashboard.html:1695`) |
| the state of the switcher | `board_views.js:25` `const state = { view: null, project: null, query: "", data: null, json: "", stale: false };` |
| registration | `board_views.js:48-54` `register(name, impl)` stores `{ render, select, open }`; `select` and `open` stay `null` when a module does not supply them |
| click selects, double click opens | `board_views.js:331-338` and `board_views.js:339-345`; a view without `open` falls back to `#board/<mission_id>` (`board_views.js:344`) |
| the view a bare `#board` opens | `board_views.js:13` `const DEFAULT_VIEW = "proj";`, rewritten into the hash at `board_views.js:350-354` |
| the containers | `board.html:30` `<div id="boardviews"></div>`, the body created at `board_views.js:222-229` (`#boardviewbody`), the loading line `board.html:31` `<div id="boardstate" data-i18n="board.loading"></div>`, the QA panel `board.html:32` `<div id="boardqa"></div>` |
| what a sub-view hides | `board_views.js:267-268` `MISSION_PANELS = ["boardmission", "boardtasks", "boardplanedit", "boardthink", "boardready", "boardhistory", "boardclaudem", "boardtask", "boardtabs", "boardpager"]`, toggled by `board_views.js:270-284` `setBodyMode`; the flat queue `#boardqueue` is hidden the same way (`board_views.js:275-276`) |
| the shared filter | project chips `board_views.js:146-160`, search box `board_views.js:161-167`, `applyFilter` `board_views.js:193-200` sets `card.hidden = !(projectOk && queryOk)` |
| live data and its states | `board_views.js:11` `SUMMARY_URL = "/api/board/summary"`, `board_views.js:12` `REFRESH_MS = 5000`; `refreshOnce` `board_views.js:248-264` returns `"deferred"` while a drag is running or a save form is dirty (`busy()` `board_views.js:231-237`), otherwise `"redrawn"` or `"unchanged"`; the timer starts at `board_views.js:393` and is cleared by `stopTick` `board_views.js:417-421` on `pagehide` (`board_views.js:404-412`) |
| a view nothing can open | `board_views.js:216-218` renders `tr("part2.note")` when no module is registered for the view in the hash |

## Missions pane: Projects, Kanban, Lanes, Sprint, Grid

| Sub-view | state key | open method (double click) | gating condition | loading / empty / error / disabled state |
| --- | --- | --- | --- | --- |
| Projects | `#board/view/proj`, `board_view_projects.js:187` `register("proj", impl)` with `impl = { render, open }` (`:182`): no `select` | `board_view_projects.js:178-180` → `#board/view/kan?project=<key>`: a project card opens the Kanban of that project; the mission rows inside a card bypass the registry and go straight to `#board/<id>` (`board_view_projects.js:95-98`) | the projects come from the summary payload (`board_views.js:111-113`); the Statistics button is added only when the module is loaded (`board_view_projects.js:172`) and the `stats_popup` flag is on for that scope (`board_stats_popup.js:458`) | no summary data → `board.offline` (`:156`); no projects → `proj.hint` (`:161`); cards start collapsed, `openKeys` `:16`, the arrow carries `aria-expanded` (`:117`, set `:145`); the "now" line is `proj.now` / `proj.none` (`:108`) |
| Kanban | `#board/view/kan`, `board_view_kanban.js:495` with `render`, `select`, `open` | `board_view_kanban.js:484-486` leaves the frame: `location.href = "/#mission=<id>&from=<back>"` — the shell's run deep link | the columns are `COLUMNS = ["run","q","stp","ok","bad","off"]` (`:27`); the "New mission" button is not created when the actions module has no `toggleNewMission` (`:232-234`); the Stop/Enable buttons attach only on `ACTION_COLUMNS = ["run","bad","stp","off"]` (`:92`, loop `:94-101`), the Run next/Run now buttons on every column except `ok` (`:106-115`) and only while `run_mission_from_card` is on (`:105`); a card may be dragged onto Disabled only from `DISABLE_GROUPS = ["queued","not_completed","stopped"]` (`:123`, checked `:181`), and a drop there enables the mission before requeueing (`:165-172`); `REQUEUE_GROUPS = ["not_completed","stopped","disabled"]` (`:120`) marks the columns a drop can requeue from | while the queue is still loading `loadingQueue` (`:30`, guard `:454-455`) holds the columns; a failed queue load sets `queueFailed` (`:463`) and the column body is replaced by `board.load_failed` (`:262-263`, `:472`) |
| Lanes | `#board/view/lane`, `board_view_lanes.js:383` `register("lane", { render })`: no `select`, no `open` | none — the double click falls back to `#board/<mission_id>` (`board_views.js:344`) | only active missions: `isActive` `:73-76` drops `INERT_GROUPS = ["disabled","not_completed","stopped","completed"]` (`:71`); the first `SHOW_FIRST = 6` rows show (`:9`), the rest behind the "more" button (`:331-338`); the review column is deliberately empty (`:16`) | state keys `showAll, notice, warning, saving, drag` (`:21-26`, reset `_reset` `:351-360`); waiting tasks show `not.run` (`:158`), figures not yet fetched show "—" via `…` (`:158`, `:161`); a rejected reorder opens the warning box (`warningBox` defined `:242`, appended `:328`) |
| Sprint | `#board/view/spr`, `board_view_sprint.js:254` with `render`, `select`, `open` | `board_view_sprint.js:244-246` → `#board/<id>` (the mission screen) | the backlog is the missions whose `state_group` maps through `STATE_OF_GROUP = { running: "run", queued: "q" }` (`:14`); the timeline is a second screen fetched after the render from `GET /api/board/missions/<id>/timeline` (`:100-102`), guarded by the `timelineSeq` token (`:20`, `:111`, `:116`, `:138`) | no data → `board.offline` (`:195`); hint `spr.hint` (`:198`); empty backlog reuses `grid.empty` (`:204`); empty timeline chart → `spr.empty` (`:121`), no obstacles → `spr.noobst` (`:125`), a failed load → `board.offline` (`:139-140`); an unplanned waiting task shows `spr.noplan` (`:170`) |
| Grid | `#board/view/grid`, `board_view_grid.js:208` with `render`, `select`, `open` | `board_view_grid.js:201-203` → `#board/<id>` | 13 sortable columns `COLUMNS` (`:63-77`); sort state `sortState = { key: "name", dir: 1 }` (`:23`); the header cell carries `aria-sort` (`:161`) and flips the direction on click (`:164-169`) | no data → `board.offline` (`:184`); hint `grid.hint` (`:187`); no missions → `grid.empty` (`:189`); a missing value renders "—" (`fmtDate` `:50-56`, `formatNumber` `:94-96`) and sorts last (`:84-87`) |

Two "lanes" exist and are not the same screen: the board sub-view `lane` ("Lanes", key `tab.lane`) and
the Guards sub-view `lanes`, whose label is "Timelines" (`board_i18n_en.json:51`
`"guards.tab.view.lanes":"Timelines"`, `board_i18n.js:511`).

## Guards pane: Detail, Cards, Flow, Timelines

| Sub-view | state key | open method | gating condition | loading / empty / disabled state |
| --- | --- | --- | --- | --- |
| Detail (default) | `board_guards.js:27` `state = { view: "detail", window: "24h", model: null, host: null, selected: "" }`; the choice survives in localStorage `guards.prefs` (`:13`, `loadPrefs` `:30-34`, `savePrefs` `:37-38`); tab bar `board_guards.js:190` from `VIEWS = ["detail","cards","flow","lanes"]` (`:9`), dispatch `:167-171` | a click on a tab sets `state.view`; a click on a guard name sets `state.selected` (buttons built `:156`, handled `:259`, `:265`) | the guard list is `model.guards`; the enable/disable toggle is `disabled` unless `model.edit` is true, i.e. `DASHBOARD_GUARDS_EDIT` (`dashboard.py:401`), otherwise the settings card says `set.off` (`board_guards.js:136`) | no guards → `none` "—" (`:154`); no recent actions → "—" (`actionRows` `:126-128`); a guard never run → "—" (`:160`); the `detail` tab has no i18n key, so the label falls back to the raw view name (`ctx.t("tab.view." + v, v)` at `:190`) |
| Cards | same `state.view` | — | one card per guard; the Host watchers section is rendered only when `model.heartbeats` is non-empty (`:83-84`) | a guard with no run in the strip shows `tab.never` (`:71`); a missing last run or heartbeat age shows "—" (`:72`, `:78`) |
| Flow | same `state.view` | — | three fixed columns `FLOW_COLUMN_X = { hosts, guards, receivers }` (`board_guards.js:12`); a wire is drawn only when both ends have a position (`:100`) | a node label carries `V.statusShape(n.status)` (`:111`); an empty wire set leaves the SVG with nodes only (`:113`) |
| Timelines (`lanes`) | `state.window`, `WINDOWS = ["1h","24h","7d"]` (`:10`), buttons `board_guards.js:117` | a window button sets `state.window` | dots come from `V.lanes(g.series, state.window, now)` (`:118-120`) | a guard with no events in the window renders an empty track |
| Host actions panel (below the tabs, not a tab) | `state.host` | — | `hostHtml` returns "" when `!host.visible` (`board_guards.js:177-178`); visibility is set in `board_guards_view.js:133` from the `HOST_ACTIONS` flag (`host_actions.py:23`, read at `dashboard.py:435`) | confirm and reject buttons appear only for rows that allow them (`:179-181`); no rows → "—" (`:184`) |

The whole pane reloads every `REFRESH_MS = 10000` (`board_guards.js:8`, timer `:276`); a failed load
replaces the pane with `guards.tab.error` (`:236`).

## Control pane: the buttons and their reasons

| Part | Line | State |
| --- | --- | --- |
| the action set | `board_control_view.js:8` `ACTIONS = ["resume","pause_at_boundary","stop_mission","restart_queue","start_mission_done_watch"]` | each button is `{ action, label, enabled, disabled_reason }` (`:43-46`) |
| why a button is disabled | `board_control_view.js:35-42` | the agent banner reason wins over the queue reason: `resume` is disabled when the queue already runs, `pause_at_boundary` and `stop_mission` when it does not; all five are disabled when the host agent is not running (`control.reason_agent_not_running`) |
| the agent state | `board_control_view.js:7` `THRESHOLDS = { agent_stale_seconds: 30 }`, `agentModel` `:16-25` | `status` is `alive` or `dead`; a dead agent adds the banner `control.agent_down` |
| the history rows | `board_control_view.js:49-52` | empty history renders no rows |
| the disabled tooltip | `board_control.js:48-49` | the `disabled_reason` text is the button title |
| the load error | `board_control.js:79`, `:90` | the strip is replaced by `control.error` |

## Nested screens opened from a card, a panel or a flag

| Screen | How it opens | Gating | Its state and empty/error keys |
| --- | ---| ---| ---|
| the mission sub-tabs | `board_tabs.js:11` `const KEY = "ahawr-board-tab";`, `PAGES` `:12-19` (launch, tasks, think, ready, history, claude md); the bar is drawn only when at least two panels exist (`:82-83`: pages filtered `:82`, the bar returns early when fewer remain `:83`) | a page with no live panel is filtered out (`:82`) | `current` is clamped to the pages (`:56`); prev and next are `disabled` at the ends (`:71-72`); the position label `:73` |
| the QA verdict panel | `board_mission.js:332-334` calls `renderQaSection(container("boardqa"), …)` inside the mission screen | read-only: there is no rerun control (`board_qa.js:3-10`) | no verdict renders nothing; the rows for scenario, failed step, blocked and skipped reasons are conditional (`board_qa.js:81-98`), the verdict words come from `VERDICT_LABELS` (`:30-35`); a failed fetch writes the error into the container (`board_mission.js:333-334`) |
| the Statistics modal | `attach(host, scope)` adds the button to a project, mission or task card (`board_stats_popup.js:447`) | the `stats_popup` flag of that scope: `scopeFlags` (`:341`) is read at `:452` and `:458` returns without adding the button | the tab bar is built by `tabHtml` (`:260-270`, buttons `:269`); each scope has an `emptyKey` spec (`:120`, `:134`, `:148`) and an empty row set renders `noteHtml` (`:178`, branch at `:201`), the engine tab without samples says `sp.no_samples` (`:234`); a failed load shows `errorHtml` with a retry button (`:255-257`) |
| the translations editor | the `bv-tr` button in the sub-view header (`board_views.js:175`) dispatches the event `boardviews:translations` (`:316`), handled by `board_i18n_ui.js` | the editor lists only languages other than `en` (`board_i18n_ui.js:47-48`) | state `{ languages, strings, lang, onlyMissing, error, root }` (`:17`); the error line is written by `state.error` (`:77`, `:94`); `onlyMissing` filters the shown keys (`:103`) |
| the Providers page | the top-level Providers tab (`dashboard.html:1675-1681`) calls `BoardProvidersView.open()` (`board_providers_view.js:300`), which sets the class `provopen` on the board (`:273-274`) and posts the state back to the shell (`:276`) | hidden entirely in read-only mode (`dashboard.html:188`) | the engine list comes from the provider answer (`board_providers_form.js:11-13`), with a select at `:123` and `:134`; template fields render selects at `:174-175` |
| the run task list panel | the floating panel on the Runs tab (`dashboard.html:350` marker `<!--run-task-list-panel-->`) | stripped from the page when `run_task_list_panel` is off (`dashboard.py:146-147` the markup regex `_RUN_TASK_LIST_PANEL_MARKUP`, applied at `:329-330`, `_run_task_list_panel_enabled` `:802`) | collapsed state hides the list and its proven (`dashboard.html:368-369`) |
| the run detail sub-tabs | `dashboard.html:1400` `if (!tabs.includes(S.tab)) S.tab = tabs[0];`, bar at `:1403` | the tabs a run offers | `S.tab` is the state (`dashboard.html:501`) |

## Task pipeline (provider events to panel rows, the run task list panel)

One row per provider task entity, from the raw stream to the rendered `<li>`; every stage
with its exact line. The panel is read-only: nothing in this chain writes a task row to the
database (docs/task-list-panel.md section 5).

The counters and the panel states come from the same folded entities: `_run_task_list_payload`
(`board_api.py:1763`) answers exactly one state in the precedence order error (`:1787`) >
unsupported (`:1792`) > empty, with `loading` (`:1798`) only while the run status is in
`_PANEL_LIVE_STATUSES` (`board_api.py:1687`); `completed_count` (`board_api.py:1806`) and
`total_count` (`:1808`) are summed from the very list `tasks` is built from, statuses in
`_PANEL_UNCOUNTED_STATUSES` (`board_api.py:1691`) reach neither, and a status in
`_PANEL_FINAL_STATUSES` (`board_api.py:1695`) marks the payload `final` so the browser stops
re-fetching it.

| Stage | What happens | Where |
| --- | --- | --- |
| 1. provider stream | `claude -p --output-format stream-json` emits one JSON event per line; `StreamState.feed` parses each line into a stream event | `claude_cli.py:162` the command, `claude_cli.py:321` `def feed(self, line: str)` |
| 2. ingestion | the run pumps stdout through `state.feed` and hands every parsed event to the event log | `runs.py:831` `event = state.feed(raw.decode(...))`, `runs.py:834` `self.events.feed(run_id, event)` |
| 3. normalization | `entries_from` turns a stream event into run-log entries: task tool calls become `kind tool_use` with `id`/`name`/`input`, results become `kind tool_result` with `id` and `text` | `events.py:68` `def entries_from`, tool_use `:84-92`, tool_result `:97-105`; `EventLog.feed` `events.py:356` stamps `seq`/`t` and stores the entry in `EventLog.add` `events.py:344` (stamp `:349`, entry rebuilt `:350`, disk write `:353`) |
| 4. adapter | `claude_task_rows` reads the stored entries: the task tool calls of TaskCreate/TaskUpdate/TaskList (`_TASK_TRACKING_TOOLS`, `config.py:72`) and their results | `task_list_adapters.py:311` `def claude_task_rows`, calls `:345-357` (`_task_tool_uses` `:243`), results `:359-364` (`_task_result_contents` `:267`); the transcript-artifact path is `claude_session_task_rows` `:391` |
| 5. upsert fold | every record is upserted into one row per entity: the first record creates the row, later records update it field by field; the row a tool call opened is re-keyed from the call id to the task id once the result names it | `task_list.py:385` `reconcile_task_records` (insert `:452`, re-key `:461-464`, `opened_by_call` `:424`, read `:438`, written `:464`), key rule `_task_row_key` `:251-269` (engine/provider/run/session, then task id, else the event id at `:268`), the id-less fallback `_record_identity_key` `:272` and the gate `_DEDUP_BY_TASK_IDENTITY` `:225`, view built by `build_task_view` `:178` |
| 6. API | `GET /api/board/runs/{run_id}/task-list` answers the payload: flag gate, dashboard header, final-state cache, counters from the folded entities | `board_api.py:2798` the route, flag `:2809`, header `:2811`, cache `:1703` (bound by `PANEL_FINAL_CACHE_MAX_RUNS = 400` `:1704`) used `:2828-2840`; payload assembled by `_run_task_list_payload` `:1763`, rows read by `_panel_source` `:1723` (`manager.events.read` `:1732`, `claude_task_rows` `:1736`), entities counted by `_panel_task_entities` `:1744` |
| 7. board render | `board_task_list.js` fetches the payload, prints the entities the route already reconciled one row per entity (no renderer-side fold, T023), paints header and rows | fetch `board_task_list.js:87-92` (header `:91`), passthrough rule `:95-97`, `hasRecords` `:101`, progress `:108`, `rowHTML` `:124-166`, the rows `<ul>` `:219`, `paint` `:249`, live refresh bound by `POLL_SECONDS`/`MAX_POLLS` `:13-14` and `refreshOnCycle` `:342` |

### Where the Claude 4-tasks → 8-rows duplication was created

- The TaskCreate call input `{"subject": …}` passes `_is_task_record` because `subject` is
  a title key (`_TITLE_KEYS` `task_list.py:84`, check `task_list.py:229-231`), so the call
  itself yields a record with `event_id` = its tool call id and no task id:
  `claude_task_rows` appends it at `task_list_adapters.py:356-357` via
  `_record_with_provenance` (`:225`).
- The function that inserts the phantom row is `reconcile_task_records`
  (`task_list.py:330`): a record with no task id is keyed on its event id
  (`_task_row_key` fallback `task_list.py:250`), and `merged_rows[key] = row`
  (`task_list.py:396`) creates the row on the call key with `task_id` None.
- Claude Code answers the creation in prose, not JSON: `Task #<id> created successfully: …`
  inside the tool_result `content` block list. Before the block-payload fix,
  `_confirmed_task_records` (`task_list_adapters.py:196-222`, regex
  `_TASK_ID_CONFIRMATION_RE` `:72`) read the line only from a plain string payload, so a
  block-shaped payload confirmed no id and the phantom row stayed keyed on the call.
- The later TaskUpdate arrives under its own tool call id with a `taskId` in its input: its
  record keys on the task id (`task_list.py:380`), opening a second row next to the
  phantom one — 4 TaskCreate calls and 4 TaskUpdate calls fold to 8 rows instead of 4.
- The fix reads the id from the text of the blocks (`task_list_adapters.py:211-214`, the scan
  bounded by `_PROSE_SCAN_MAX_CHARS` `:75`); the id-bearing record re-keys the call row
  (`task_list.py:405-408`) and `opened_by_call` (`:364`, `:382`, `:408`) folds the update into
  that one row. Pinned by `tests/test_task_list_adapters.py:305`
  (`test_task_create_prose_result_update_duplicate`, the block payload), `:134`
  (`test_prose_creation_line_folds_call_result_and_later_update_into_one_row`) and `:283`
  (`test_prose_id_folds_create_and_update_of_other_call_into_one_row`).
- The frontend no longer re-folds: the rule lives only in `_panel_task_entities`
  (`board_api.py:1744-1759`), and `board_task_list.js:95-97` states that the renderer prints
  the entities the route already reconciled, as they arrive (T023).

## Flags in `features_defaults.json` that show or hide a nested screen

| Flag | Default | What it gates | Read at |
| --- | --- | --- | --- |
| `stats_popup` (line 23-24) | true | the Statistics button and the modal | `board_stats_popup.js:458`; the detail routes refuse without it: `board_api.py:2731-2732`, warm cache `board_api.py:1021` |
| `stats_engine_sampler` (26-27) | true | the Engine tab of the modal and its collector | `board_api.py:998`, `:1092-1103`; the engine block is documented at `board_api.py:2725` |
| `mission_dependencies` (29-30) | true | the dependency field of the mission form | `board_actions.js:545` (off: the field is not built), `board_mission.js:197` |
| `run_mission_from_card` (32-33) | true | Run next / Run now on Kanban cards | `board_actions.js:236-242` (false while the features route is still loading), `board_run_mission.js:7` |
| `run_task_list_panel` (50-51) | true | the floating task list on the Runs tab | `dashboard.py:326`, `dashboard.py:757` |
| `mission_export` (53-54) | false | the export screens; the routes stay mounted and answer without the document | `board_api.py:125` `MISSION_EXPORT_FLAG`, `board_api.py:2278` |
| `opencode_engine` (41-42) | true | the OpenCode engine templates in the providers form | `board_providers_api.py:680-681`; the form hint at `board_providers_form.js:542` still says the flag is "off by default", which does not match line 42 — open risk |
| `cli_engine_enabled` (38-39) | true | the generic cli engine registration | `config.py:221` `CLI_ENGINE_FLAG`, used at `config.py:413` |
| `think_profiles` (20-21) | true | the thinking profile of a task | `api.py:188-189` |
| `plan_no_truncate` (3-7), `adaptive_split` (8-13) | true | no view: they clamp the planner | `param_minimums` (57-63) bound `max_tasks`, `max_tasks_hard`, `split_steps`, `max_splits`, `max_total_tasks` via `checkLimits` (`board_features.js:89`) |
| `run_hygiene` (14-15), `event_schema_version` (17-18), `queue_container` (35-36), `opencode_blue_icon` (44-45), `qa_agent_model_resolution` (47-48) | true | no view: runner behaviour | the features route only |

Scope resolution: `board_features.js:81` `resolveFeatures(global, mission)` — the defaults above, then
the global `features_json`, then the per-mission override.

## Permissions and roles that hide a nested control

| Role | Line | Effect |
| --- | --- | --- |
| read-only mode from `/api/ui-mode` (`dashboard.py:317`, read at `dashboard.html:435`) | `board_readonly.js:5-12` | `WRITE_LABEL_KEYS` names every write control (Run next, Run now, enable, disable, stop, save, provider add/edit/delete, `tabs.launch`, `control.button_stop_mission`); `hideWriteControls` (`:24-29`) hides the control matched by `WRITE_CONTROL_SELECTOR` (`:13`) and clears `draggable` (`:29`) |
| the shell CSS | `dashboard.html:188` | `html[data-readonly="1"] .stop, html[data-readonly="1"] #tabprov { display: none; }` |
| guard editing | `board_guards.js:158` | the toggle is `disabled` without `DASHBOARD_GUARDS_EDIT`; the settings card loses its inputs (`:134-136`) |

## Dropdowns and selects that switch a screen

| Control | Line |
| --- | --- |
| guards window buttons | `board_guards.js:117` (`1h/24h/7d` from `WINDOWS`), the settings select `:140` only when `model.edit` |
| the guards guard list | `board_guards.js:156` the `data-select` buttons pick `state.selected` |
| the language select | `board_views.js:168-173`, handler `board_views.js:324-327` |
| the theme button | `board_views.js:174`, `THEMES` `:15`, `cycleTheme` `:92-101`, key `ahawr-dashboard-theme` `:14` |
| the provider engine and template selects | `board_providers_form.js:123`, `:134`, `:174-175` |
| the mission dependency select | built only with the flag, `board_mission.js:197` |
| the run detail tabs | `dashboard.html:1403` |

## Responsive breakpoints that change a visible screen

| Breakpoint | Line | Effect |
| --- | --- | --- |
| `max-width: 760px` and coarse pointer under 1100px | `dashboard.html:21-22` | `view-mobile` / `view-desktop` classes set at `:36-37` from the stored choice |
| 1100px | `dashboard.html:274` | the inspector becomes a fixed overlay |
| 760px | `dashboard.html:275-277` | the side column moves |
| mobile rules | `dashboard.html:304-322` | the side panel is hidden for the board and guards panes (`:306`); tap targets are 44px (`:311`); the overview is hidden unless the mission panel is open (`:322`) |
| coarse pointer under 1100px | `dashboard.html:325-347` | the mobile rules are mirrored without the `view-mobile` class |

## Token audit (T007)

Grep evidence from `src/ahawr_runner/board.css` (732 lines) and `src/ahawr_runner/dashboard.html`
(1778 lines, two `<style>` blocks: `:50-349` and `:351-404`). `board.html` has no token block of its
own; `board_control.css` and `board_guards.css` define no `:root` and no theme rule, so they are
clean consumers of `board.css` tokens. The verification grep finds no `--token-*` name anywhere:
every token is a short name (`--bg`, `--panel`, …). Usage counts are `var(--name)` occurrences per
file.

### Theme switch plumbing

| Part | Where |
| --- | --- |
| storage key `ahawr-dashboard-theme` | `dashboard.html:12` (head bootstrap), `dashboard.html:438-460` (cycle; Auto removes `data-theme`), `board_views.js:14`, `board.html:10` and `board.html:16` (the bootstrap is written twice in the frame) |
| theme button | `dashboard.html:412`; on the board `board_views.js:174`, `THEMES` `:15`, `cycleTheme` `:92-101` |
| Auto (no attribute) | `board.css:13-21` `@media (prefers-color-scheme: dark)` on `:root:not([data-theme="light"])`; `dashboard.html:66-77` the same |
| explicit light | `board.css:12`, `dashboard.html:64-66` |
| explicit dark | `board.css:23-30`, `dashboard.html:78-88` |
| theme mirrored onto the board iframe | `dashboard.html:454-458` and `dashboard.html:1692` |

Every palette is declared three times: a light base, a media-dark block and an explicit-dark block.
The two dark blocks are byte-identical in each file: base palette `board.css:16-20` vs `:25-29`,
mockup palette `board.css:292` vs `:293`, dashboard palette `dashboard.html:67-76` vs `:79-88`.

### Base token family (board.css:5-10 light; dark duplicated as above)

| Token | Uses in board.css | Duplicates / notes |
| --- | --- | --- |
| --muted | 57 | one value declared 3× |
| --line | 55 | 3 declarations; `--line2` (22 uses, `:291-293`) is the mockup's parallel "stronger border" |
| --acc | 39 | mockup clone of `--accent` (17 uses, `:6`); both drive outlines and buttons |
| --panel | 37 | 3 declarations; `--panel2` (22) is the mockup's second surface (`:291-293`) |
| --ink | 33 | 3 declarations |
| --mut | 22 | mockup clone of `--muted` |
| --panel2 | 22 | no base counterpart; raised surface, declared 3× |
| --line2 | 22 | no base counterpart; declared 3× |
| --ok | 21 | 3 declarations; `--okbg` (6) tints it |
| --mono | 18 | single declaration `:10`, mirrored in `dashboard.html:60` |
| --err | 17 | 3 declarations; `--bad` (13) is the mockup clone of it |
| --accent | 17 | 3 declarations |
| --accbg | 16 | accent tint, mockup-only |
| --hover | 13 | 3 declarations |
| --bad | 13 | mockup clone of `--err` |
| --faint | 12 | 3 declarations |
| --bg | 12 | 3 declarations |
| --dis | 11 | 3 declarations; used in dashboard with hard-coded fallback (`dashboard.html:399`) |
| --warn | 9 | mockup-only |
| --retry | 9 | 3 declarations |
| --warnbg | 7 | mockup-only |
| --sel | 7 | 3 declarations |
| --disbg | 7 | 3 declarations |
| --run | 6 | mockup-only; near-clone of `--accent` (`#6ea0ff` vs `#6f9ef6`) |
| --okbg | 6 | mockup-only |
| --badbg | 5 | mockup-only |
| --shadow | 4 | 3 declarations (`:8`, `:20`, `:29`); bypassed at `:472` |
| --code | 4 | 3 declarations |
| --runbg | 1 | mockup-only, declared but essentially unused |
| --opencode-blue | 1 | defined `:9`, consumed with fallback `var(--opencode-blue, #4A9EFF)` (`:657`) |

`dashboard.html:50-61` re-declares the same base family and adds a second family no other file
defines: timeline tokens (`--user`, `--system`, `--init`, `--think`, `--assistant`, `--tool`,
`--compact`, `--model-wait`, `--model-gen`, `--tool-bar`, `--rag`), brand tokens
(`--brand-claude/hermes/codex/deepseek`, `--src-off`) and role tokens
(`--r-architect/worker/reviewer/qa/retrieval`). The mockup family
(`--panel2/line2/mut/acc/accbg/okbg/warn/warnbg/bad/badbg/run/runbg`, `board.css:291-293`) is
never seen by the dashboard page. Two tokens cross the boundary wrong: `board.css:117` uses
`var(--r-qa, var(--acc))` because `--r-qa` is defined only in `dashboard.html:60`; and
`dashboard.html:399` falls back to hard-coded `#7c4dc4`/`#efe9fa` because the dashboard page does
not load `board.css` and its `--dis`/`--disbg` are re-declared with the same light values.

### Radius, padding and typography are literals, not tokens

Radius (board.css): 8px ×29, 5px ×15, 6px ×10, 12px ×7, 10px ×6, 99px ×5, 999px ×5, 4px ×2,
2px ×2, 3px ×1, 16px ×1 (`:472`) — eleven different values, no ladder. dashboard.html carries its
own 24 px radius declarations (6px ×7, 4px ×4, 8px ×3, 7px ×3, 2px ×2, 99px ×2, 3/5/10px ×1) plus a
`50%` (`:251`) that do not match board.css's set.

Padding (board.css): `8px 12px` ×10, `12px 14px` ×8, `8px 10px` ×6, `6px 14px` ×4, `6px 12px` ×4,
`4px 6px` ×4, `4px 10px` ×4, `3px 10px` ×4, `14px 16px` ×3, `10px 14px` ×3. dashboard.html repeats
the same strings (`8px 10px` ×3, `3px 9px` ×3, `4px 6px` ×2, `12px 14px` ×2, `10px 12px` ×2).

Typography: no size token; body is `font: 13.5px/1.45 system-ui…` (`board.css:34`); sizes 12px ×49,
12.5px ×29, 13px ×19, 11px ×14, 11.5px ×13, plus one-off 10.5/11.8/14/15/15.5/16/17/18/20px. The
mono shorthand `font: <n>px var(--mono)` is written 13 times (`:75, :103, :125, :131, :207, :218,
:274, :279, :689`, …).

Hard-coded literals bypassing the tokens: `board.css:470` scrim `rgba(8, 12, 20, .62)`;
`board.css:472` modal shadow `rgba(0, 0, 0, .55)` where `--shadow` exists; `board.css:651` hover
`color: #fff`; `board.css:657` and `dashboard.html:399` inline fallback hexes.

### Duplicated CSS blocks

| Selector | First definition | Duplicate | Note |
| --- | --- | --- | --- |
| `.pill` | `board.css:258` | `board.css:297` | identical copy |
| `.kc` | `board.css:253` | `:312`, `:565` | mockup layer re-sets background, grid, padding |
| `.stack .s-run/.s-q/.s-bad` | `board.css:242-245` (`--accent/--muted/--err`) | `:309-311` (`--run/--line2/--bad`) | same segments, second palette |
| `.pr` / `.prh` | `board.css:235` / `:237` | `:306` / `:569` | mockup overrides background and grid |
| warn strip | `board.css:347` `.warnbox` | `:493` `.ew-warn` | same `--warn/--warnbg` pattern, `8px 10px` vs `8px 11px` |
| button shape | `board.css:47` (`--line`, 8px, `6px 12px`) | `:304, :389, :399, :448, :464, :532, :536, :543, :583` | `--line2`, 8px, padding 4–6px ×14px variants, rewritten per screen |
| form-field shape | `board.css:95, :138, :165` (5px, `3px 6px`) | `:409, :501, :587` (8px, `7px 10px`) | two generations of the same field |
| chips | `:280` `.dep-chip` | `:328` `.kchip`, `:434` `.ch` | same 5px chip, `--panel2` vs `--accbg` vs `--panel2` fills |
| progress bar | `:272-273` `.qbar/.qbarfill` (6px) | `:742-745` native `.tl-progress` with `::-webkit-progress-value` (5px) | the panel bar is a native `<progress value max>`, so it needs no fill div; the 5px height keeps the mockup bar size |
| run-task-list panel | `board.css:695-780` (radius `var(--glass-radius)`) | `dashboard.html:365-436` (same token with fallbacks) | deliberate mirror; the dashboard page does not load `board.css`; explicit dark overrides live at `board.css:775-776` |
| theme bootstrap | `dashboard.html:12` | `board.html:10` and `board.html:16` | the same key read twice inside the frame |

### Which screens reuse tokens and which carry parallel styling

- Reuse cleanly (var() only, no local palette): queue, mission, task, think, ready, history
  (`board.css:39-219`), providers (`:573-643`), the run task list panel (`:659-732`),
  `board_control.css` and `board_guards.css`.
- Parallel styling: the mockup layer `board.css:291-313` re-declares `.pill`, `.pr`, `.kc`,
  `.stack` against the second palette; the kanban card block (`:425-440`), the mission editor
  (`:470-543`) and the provider form (`:573-587`) each re-write the button and input shape;
  the timeline and role colours (`--user`, `--r-*`) exist only in `dashboard.html` and never
  reach the board.

### Missing-token candidates to add in T009

Named CSS variables proposed for the `:root` theme blocks; none exists today, so T009 adds them:

- `--surface` and `--surface-raised` — collapse `--panel` (37 uses) and `--panel2` (22 uses)
  into one surface ladder instead of two palettes.
- `--border` and `--border-strong` — collapse `--line` (55 uses) and `--line2` (22 uses).
- `--radius-sm: 4px`, `--radius-md: 6px`, `--radius-card: 8px`, `--radius-lg: 12px`,
  `--radius-pill: 999px` — replaces the eleven radius values listed above.
- `--space-1: 4px`, `--space-2: 8px`, `--space-3: 12px` — the padding ladder
  (`8px 12px`, `12px 14px`, `8px 10px`, …).
- `--focus: var(--accent)` — one focus outline instead of `--acc` (`board.css:503`) and `--accent`
  (`dashboard.html:224`, `dashboard.html:365`) competing for the same role.
- `--text-xs: 11px`, `--text-sm: 12px`, `--text-md: 13px`, `--text-lg: 15px` — the type ladder
  (optional; the radius/padding/border families are the ones the criteria name).

## QA runner contract (T008)

What a QA scenario may contain, as parsed by `qa_runner.parse_scenario` — every other key is
rejected (`_mapping`, `qa_runner.py:216-222`), so these are the complete allowed sets.

| Level | Allowed keys | Source |
| --- | --- | --- |
| scenario top level | `name`, `tags`, `preconditions`, `steps`, `reload_persistence`, `allow_http_status`, `freeze_refresh`, `target` | `qa_runner.py:61-66` |
| tags | `ui`, `queue`, `settings`, `i18n`, `nightly` | `qa_runner.py:25` |
| preconditions | `fixture` only | `qa_runner.py:251-256` |
| step | exactly one action key plus `expect` | `qa_runner.py:265-271` |
| actions | `open`, `click`, `drag`, `type`, `press`, `wait_for_text`, `switch_language`, `viewport`, `color_scheme`, `api_post`, `api_put`, `api_delete`, `api_get` | `qa_runner.py:26-42` |
| expectations | `text_visible`, `text_absent`, `order`, `placeholder_visible`, `request_2xx`, `no_console_error`, `no_mutation_without_header`, `no_horizontal_scroll` | `qa_runner.py:43-54` |
| target | `dashboard` (the QA stack) or `app` (the handle passed to the runner) | `qa_runner.py:58-60` |
| allow_http_status | `400`, `403`, `409` | `qa_runner.py:68` |

The demo-run start command and health path, from the `ui` block of the audio-translation profile
in `qa/projects.yaml` — the local dashboard demo run (uvicorn on 127.0.0.1, demo SQLite under
`{data_dir}`):

- start command: `start_command: ["python", "scripts/run_dashboard_demo.py"]` —
  `qa/projects.yaml:107`;
- health path: `health_path: /healthz` — `qa/projects.yaml:113`, the route the dashboard serves at
  `dashboard.py:354` `@app.get("/healthz")`;
- the same ui keys also exist on the mi-find-tracker profile: `start_command: ["python", "-m",
  "mifind"]` (`qa/projects.yaml:54`) and `health_path: /health` (`qa/projects.yaml:73`).

The ui block of a profile is read by `qa_app` with the keys `start_command`, `env`, `port_env`,
`health_path`, `ready_timeout_seconds` (`qa_app.py:73`, `:98-100`, `:136`); `scenarios_dir` names
the folder of scenario files for that project (`qa/projects.yaml:75`, `:118`).

## QA scenario results (T042)

Run on 2026-12-03 against the working tree, `stack_mode="inprocess"`. The verification command
named in the task names a script that does not exist:

- attempted: `python ahawr-runner/qa/qa_runner.py --scenarios ahawr-runner/qa/scenarios` →
  `python: can't open file '/d/n8n/ahawr-runner/qa/qa_runner.py': [Errno 2] No such file or directory`
  (the CLI is `python -m ahawr_runner.qa`, `qa.py:55-70`);
- the runner's own command, `python -m ahawr_runner.qa run --stack inprocess`, aborts before any
  scenario runs: `qa: mission-export-click.yaml: tags[1]: unknown tag 'export'` (`ScenarioError`,
  `qa_runner.py:99`, raised by `load_scenarios`, `qa_runner.py:437`).

The per-scenario pass then called `qa_runner.run_browser_scenario` on every one of the 74 files:
the throwaway dashboard starts every time (`stack id: …` on stderr), 72 scenarios get a runner
verdict, 2 are rejected at parse time. **No scenario passes**: chromium cannot start in this
container. `ldd` on `~/.cache/ms-playwright/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell`
reports 20 missing shared libraries and running it directly answers
`error while loading shared libraries: libglib-2.0.so.0: cannot open shared object file`, and the
QA user is not root (`apt-get install libglib2.0` → "Unable to acquire the dpkg frontend lock …
are you root?"). Every verdict below is verbatim from the `verdict.json` the runner wrote under the
gitignored `qa/runs/`; the run seconds are the per-scenario wall clock.

Groups and their quoted runner line:

- **A — browser scenarios, 65**: `blocked` with
  `Playwright is not available: install the qa extra with pip install -e '.[qa]', then run python -m playwright install chromium (BrowserType.launch: Target page, context or browser has been closed Browser logs: <launching> /home/node/.cache/ms-playwright/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell …)`
  — the import branch of `qa_runner.py:477-478` fires first, the launch branch of
  `qa_runner.py:531` names the dying binary.
- **B — dependency fixtures, 7**: `blocked` with
  `QA stack did not start: fixture 'mission_dependencies' is not one of default, empty` —
  `qa/fixtures/mission_dependencies.json` exists but `QA_FIXTURES` holds only `default, empty`
  (`qa_stack.py:36`, raised at `:138-139`, caught at `qa_runner.py:491`).
- **C — rejected at parse, 2**: `qa: mission-export-toolbar.yaml: tags[1]: unknown tag 'export'` —
  `export` is not in `TAGS` (`qa_runner.py:25`).

| Scenario file | Status | Run seconds |
| --- | --- | --- |
| `ahawr-dashboard-opencode-blue-icon.yaml` | NOT RUN, blocked (A) | 4.8 |
| `ahawr-dashboard-opencode-grey-icon.yaml` | NOT RUN, blocked (A) | 2.6 |
| `board-qa-panel.yaml` | NOT RUN, blocked (A) | 2.5 |
| `board-run-mission-click.yaml` | NOT RUN, blocked (A) | 2.5 |
| `board-run-mission-completed.yaml` | NOT RUN, blocked (A) | 2.5 |
| `board-run-mission-disabled.yaml` | NOT RUN, blocked (A) | 2.5 |
| `board-run-mission.yaml` | NOT RUN, blocked (A) | 2.7 |
| `board_features_panel.yaml` | NOT RUN, blocked (A) | 2.6 |
| `board_features_rows.yaml` | NOT RUN, blocked (A) | 2.6 |
| `board_srcstate_opencode_flag_off.yaml` | NOT RUN, blocked (A) | 4.7 |
| `board_srcstate_opencode_flag_off_engine_disabled.yaml` | NOT RUN, blocked (A) | 4.7 |
| `board_srcstate_opencode_flag_on.yaml` | NOT RUN, blocked (A) | 4.6 |
| `board_srcstate_opencode_flag_on_blue_ok.yaml` | NOT RUN, blocked (A) | 4.6 |
| `dashboard_filter_add_two_values.yaml` | NOT RUN, blocked (A) | 4.7 |
| `dashboard_filter_clear_all.yaml` | NOT RUN, blocked (A) | 4.7 |
| `dashboard_filter_duplicate_one_tag.yaml` | NOT RUN, blocked (A) | 4.7 |
| `dashboard_filter_hash_restore.yaml` | NOT RUN, blocked (A) | 4.6 |
| `dashboard_filter_remove_one_tag.yaml` | NOT RUN, blocked (A) | 4.6 |
| `dashboard_filter_session_narrow.yaml` | NOT RUN, blocked (A) | 4.6 |
| `export_button.yaml` | NOT RUN, blocked (A) | 4.6 |
| `filters_clear_all.yaml` | NOT RUN, blocked (A) | 2.5 |
| `grid_sort_columns.yaml` | NOT RUN, blocked (A) | 6.6 |
| `grouping_unassigned.yaml` | NOT RUN, blocked (A) | 2.6 |
| `i18n_language_switch_en_ru_en.yaml` | NOT RUN, blocked (A) | 4.5 |
| `kanban_conflict.yaml` | NOT RUN, blocked (A) | 4.6 |
| `kanban_move_down.yaml` | NOT RUN, blocked (A) | 4.9 |
| `kanban_move_to_end.yaml` | NOT RUN, blocked (A) | 4.7 |
| `kanban_move_to_top.yaml` | NOT RUN, blocked (A) | 4.7 |
| `kanban_move_up.yaml` | NOT RUN, blocked (A) | 4.6 |
| `kanban_open_order.yaml` | NOT RUN, blocked (A) | 4.7 |
| `kanban_persistence.yaml` | NOT RUN, blocked (A) | 4.8 |
| `lanes_drag_rejected.yaml` | NOT RUN, blocked (A) | 4.7 |
| `mission-export-click.yaml` | NOT RUN, rejected (C) | 0 |
| `mission-export-console.yaml` | NOT RUN, blocked (A) | 4.7 |
| `mission-export-labels.yaml` | NOT RUN, blocked (A) | 4.6 |
| `mission-export-toolbar.yaml` | NOT RUN, rejected (C) | 0 |
| `mission-export.yaml` | NOT RUN, blocked (A) | 4.7 |
| `mission_dependencies_create_with_dependency.yaml` | NOT RUN, blocked (B) | 0 |
| `mission_dependencies_drop_before_dependency_refused.yaml` | NOT RUN, blocked (B) | 0 |
| `mission_dependencies_editor_cycle.yaml` | NOT RUN, blocked (B) | 0 |
| `mission_dependencies_editor_unknown_id.yaml` | NOT RUN, blocked (B) | 0 |
| `mission_dependencies_kanban_blocked.yaml` | NOT RUN, blocked (B) | 0 |
| `mission_dependencies_queue_waiting.yaml` | NOT RUN, blocked (B) | 0 |
| `mission_dependencies_run_next_run_anyway.yaml` | NOT RUN, blocked (B) | 0 |
| `mutations_send_dashboard_header.yaml` | NOT RUN, blocked (A) | 4.9 |
| `provider-cli-fields.yaml` | NOT RUN, blocked (A) | 4.7 |
| `provider-engine-list.yaml` | NOT RUN, blocked (A) | 4.7 |
| `provider-form-console.yaml` | NOT RUN, blocked (A) | 4.7 |
| `provider-opencode-flag-off.yaml` | NOT RUN, blocked (A) | 4.7 |
| `provider-opencode-flag-on.yaml` | NOT RUN, blocked (A) | 4.8 |
| `provider-opencodestrata-flag-off.yaml` | NOT RUN, blocked (A) | 4.7 |
| `provider-opencodestrata-model-hint.yaml` | NOT RUN, blocked (A) | 4.6 |
| `provider-opencodestrata-visible.yaml` | NOT RUN, blocked (A) | 4.7 |
| `provider-runner-unavailable.yaml` | NOT RUN, blocked (A) | 4.6 |
| `provider-unknown-engine.yaml` | NOT RUN, blocked (A) | 4.7 |
| `providers_add_key_marker.yaml` | NOT RUN, blocked (A) | 4.7 |
| `providers_edit_save.yaml` | NOT RUN, blocked (A) | 4.5 |
| `responsive_breakpoints.yaml` | NOT RUN, blocked (A) | 2.5 |
| `run_task_list_button.yaml` | NOT RUN, blocked (A) | 2.5 |
| `run_task_list_close.yaml` | NOT RUN, blocked (A) | 2.5 |
| `run_task_list_live_update.yaml` | NOT RUN, blocked (A) | 2.5 |
| `run_task_list_responsive.yaml` | NOT RUN, blocked (A) | 2.5 |
| `run_task_list_states.yaml` | NOT RUN, blocked (A) | 2.5 |
| `runner-owned-engine-registry-engine-select-list.yaml` | NOT RUN, blocked (A) | 4.5 |
| `runner-owned-engine-registry-open-provider-screen.yaml` | NOT RUN, blocked (A) | 2.5 |
| `runner-owned-engine-registry-runner-unavailable.yaml` | NOT RUN, blocked (A) | 2.5 |
| `runner-owned-engine-registry-save-and-reopen.yaml` | NOT RUN, blocked (A) | 2.5 |
| `runner-owned-engine-registry-template-apply.yaml` | NOT RUN, blocked (A) | 4.5 |
| `save_validation_error_then_persist.yaml` | NOT RUN, blocked (A) | 2.5 |
| `settings_launch_window.yaml` | NOT RUN, blocked (A) | 4.5 |
| `tabs_navigation.yaml` | NOT RUN, blocked (A) | 2.5 |
| `task_list_counter.yaml` | NOT RUN, blocked (A) | 4.5 |
| `views_open_default_fixture.yaml` | NOT RUN, blocked (A) | 4.6 |
| `views_open_empty_database.yaml` | NOT RUN, blocked (A) | 2.6 |

Open risks a rerun cannot close from this host: group A needs chromium system libraries installed
as root, group B needs `mission_dependencies` in `QA_FIXTURES` (`qa_stack.py:36`), and group C
needs the two export scenarios retagged (the runner has no `export` tag) or `TAGS` widened. The
historical verdict files under `qa/runs/` are from earlier runs, not this one.

## Runs filter values, chips, search and hash round-trip (T015)

Where the filter is made, rendered, searched, cleared and persisted in the Runs tab.

### Where filter values come from

| What | Where |
| --- | --- |
| a filter is a field -> list of values | `dashboard.html:508-510` (contract comment), `normalizeFilterValue` `:523-542`, `toggleValue` `:543-555`, `removeValue` `:556-564`, `clearFilter` `:565-568`, `runMatches` `:570-577` (AND across fields, OR within a field) |
| server-side filterable fields | `dashboard.py:479-485` (`session_id`, `role`, `status`, `model`, `provider`, `cwd`, `source`, `mission` query params); the OR/AND match only covers `model`, `provider`, `cwd`, `role`, `status` — the hardcoded field tuple at `dashboard.py:497-504`; `source` is applied separately by `_runs_from` (`:707-710`), `session_id` by the source split at `:505-516` |
| values as the user sees them | the selected run's header emits the clickable `data-field`/`data-value` pairs: status `dashboard.html:1155`, source `:1157` (`r.source || "claude-code"` default), role `:1158`, model/provider `:1159`, session_id `:1160`, cwd `:1161`; the list rows `:798-806` carry marks without `data-field` (the list never makes filters, comment at `dashboard.html:893` area, the handler is `onValueClick` `:696-707`) |
| status value normalization | `_with_display_status` `dashboard.py:699-704` maps a superseded queued run to status `cancelled` before matching |
| hardcoded provider/source whitelist | `dashboard.html:723-734` `SOURCE_CLIENTS`: the five sources drawn as marks are literally `ahawr-runner` (run `claude-code`), `hermes`, `codex`, `opencode`, `deepseek` (lines `:725`, `:726`, `:728`, `:731`, `:733`); `sourceStates` `:774-779` prints icons from this list and falls back to raw `key: state` text for any other source key |
| hardcoded role whitelist (labels/glyphs/colors) | `ROLE_LABELS` `dashboard.html:638` (qa, qa_agent), `ROLE_GLYPHS` `:643-650` (architect, worker, reviewer, qa, retrieval; `qa_agent` aliased at `:650`), role colours at `:59`, `:75`, `:87` and CSS rules `:154-155`, `:160-161`. The filter itself is not limited: `roleLabel` `:639` falls back to the raw value, `roleMark` `:651-656` renders any role. |
| hardcoded status set for icons | `STATUS_ICONS` `dashboard.html:742-749` (running, queued, completed, failed, interrupted, cancelled) plus the dashed unknown icon `:750`; `statusMark` `:751-755` accepts any status string |

### Chips, clear-all, search

| What | Where |
| --- | --- |
| chip row rendering | `renderTags` `dashboard.html:905-922`; field label from i18n `fieldLabel` `:904`; session tail shortcut `:910-913`; the chip markup `:914`; **clear all** chip `:917`; "back to board" chip `:918`; container `#tags` markup `:415`, hint line `:416` |
| chip click: remove one value / clear all | `dashboard.html:924-934`: `removeValue` at `:926`, `clearFilter` at `:927`, then `S.known = null` `:929`, `renderTags` `:930`, `writeUrl` `:931`, `loadRuns` `:932`, re-search `:933` |
| value click from the header | `onValueClick` `dashboard.html:696-707` (toggle, `writeUrl`, `loadRuns`, re-search) |
| search box | markup `dashboard.html:418-420`; input handler `:888` (debounce), Escape/✕ clear `:890-891` (debounce), Escape/✕ clear `:890-891`; `searchUrl` `:813-818` sends `api/search` with the active filter fields appended; `doSearch` `:827-838`, `scheduleSearch` (300 ms) `:839-842`, `clearSearch` `:843-849` |
| grouping in search results | `renderSearch` `dashboard.html:856-883`: grouped by session (`groups = new Map()` `:860`, key `session_id || run_id` `:862`, `.sgroup` blocks `:874`) — not by mission |
| grouping by mission | only server-side: `mission` param `dashboard.py:485`, run set built via `_mission_run_ids` (`dashboard.py:495`, the import at `dashboard.py:46`, defined `board_stats.py:42`), applied `dashboard.py:543-544`; the Runs UI has no mission grouping — mission grouping lives in the board iframe (`board_views.js`, see "How a nested view is registered" above, `board_views.js:146-160` project chips) |

### Hash round-trip

| What | Where |
| --- | --- |
| filter -> query string | `filterToQuery` `dashboard.html:579-585` (repeated `field=value` params) |
| query string -> filter | `parseFilter` `:593-612`, alias map `FILTER_FIELD_ALIASES` `:590` (`session` -> `session_id`), normalized at `:610` |
| runs hash shape | `parseRunsHash` `:616-632`: `#field=value&...&from=board/...#run=<id>`; `#board` hashes are owned by the board tab (`:618`), `from`/`run` taken out of the filter (`:621-625`) |
| hash write | `writeUrl` `:710-721` (skips when the board or guards tab owns the hash, `:711-712`; `history.replaceState` at `:719`) |
| read at load | boot block `:1711-1721` (`parseRunsHash` at `:1712`, `renderTags` `:1716`, `loadRuns` `:1717`); later hash changes: `fromHash` `:1703-1709` registered `:1710`; tab sync `syncTab` `:1611-1613`; forwarding to the board frame `:1697-1702`, frame url `boardFrameUrl` `:1435` |
| hashchange loop guard | the forward into the board frame is bounded by `HASH_FORWARD_GUARD_LIMIT` `dashboard.html:1822`, the re-entry flag `forwarding` (`:1823`, checked `:1829`, cleared in the `finally` `:1840`) and the `forwardAttempts` counter (`:1825`, checked `:1833`, raised `:1836`); inside the frame `onQueueHashChange` `board_queue.js:288-295` redraws the queue from a forwarded filter hash (`parseQueueHash` `:158-176`) and bounds the redraws of one identical hash with `QUEUE_REDRAW_GUARD_LIMIT` `:154` (`queueRedrawAllowed` `:299-308`) |

## Engine adapter audit (T029)

The audit of the adapter registry: every engine name the runner can select, the adapter that
name resolves to, and the task data the audit found for it. Two greps fix the population of
adapters: `register_engine` is defined at `engine_contract.py:70` and called only at
`engine_builtins.py:93` (the other call sites are tests, `test_engine_contract.py` and
`test_runs.py:472`), and the only adapter modules in `src/ahawr_runner/` are
`claude_engine.py:73`, `hermes_engine.py:28`, `codex_engine.py:23` and `cli_engine.py:103`.
There is no adapter for any engine beyond these four; the OpenCode names ride the generic cli
adapter (`engine_builtins.py:27-47`).

### Engines the registry can select

| Engine | Adapter evidence | Gate | Status | Task data the audit found |
| --- | --- | --- | --- | --- |
| `claude` | `engine_builtins.py:55` -> `claude_engine.py:73` | `claude_engine_enabled`, `engine_builtins.py:80`, `config.py:871` | supported | `tests/fixtures/claude_code_task_list.json`, `tests/fixtures/events_claude_code.jsonl`, `tests/fixtures/claude_session/` |
| `hermes` | `engine_builtins.py:56` -> `hermes_engine.py:28` | none in the registry (`engine_builtins.py:77-93` gates only claude and cli/OpenCode) | supported only when a payload names task records: `_HERMES_TASK_EVENT_NAMES` (`task_list_adapters.py:107`) and `_HERMES_TASK_LIST_KEYS` (`:129`) decide `confirmed_source`, otherwise the answer is `state="unsupported"` (`:594`, pinned `tests/test_task_list_adapters.py:1116`); a confirmed empty task list is the empty state, not unsupported (`:530`, pinned `:1149`) | `tests/fixtures/hermes_task_list.json`, `tests/fixtures/hermes_tool_events.json`, `tests/fixtures/events_hermes.jsonl` |
| `codex` | `engine_builtins.py:57` -> `codex_engine.py:23` | none | supported as an adapter, unsupported as a task source: `codex_task_rows` (`task_list_adapters.py:432`) turns every item of `_CODEX_PLAN_ITEM_TYPES` (`:101`) into a logged skip and answers `state="unsupported"` (`:485`) — no Codex plan shape yields a row; pinned by `tests/test_task_list_adapters.py:936`, `:970`, `:992`, `:1040` | `tests/fixtures/codex_task_list.json`, `tests/fixtures/codex/` |
| `cli` | `engine_builtins.py:58` -> `cli_engine.py:103` | `cli_engine_enabled`, `engine_builtins.py:84`, `features_defaults.json:38` | supported as an adapter, unsupported as a task source: the panel maps the engine name `cli` to `opencode_task_rows` (`board_api.py:1678`), whose `_OPENCODE_TASK_EVENT_TYPES` gate is empty (`task_list_adapters.py:148`), so every event is skipped (`:632`) and the state is `unsupported` (`:650`) | `tests/fixtures/fake_cli_engine.py` streams a run with no task records; `tests/fixtures/opencode/run_json.jsonl` is a run stream with no pinned task event |
| `opencode` | `engine_builtins.py:59` -> `opencode_engine_adapter` (`engine_builtins.py:27-47`) -> `CliEngine` | `cli_engine_enabled` + `opencode_engine`, `engine_builtins.py:88` | supported as an adapter, unsupported as a task source: the gate `_OPENCODE_TASK_EVENT_TYPES` is empty (`task_list_adapters.py:148`), so `opencode_task_rows` (`:607`) skips every event (`:632`) and answers `state="unsupported"` (`:650`); pinned `tests/test_task_list_adapters.py:1349`, whose fixture asserts `task_format_confirmed` is false | `tests/fixtures/opencode_task_list.json`, `tests/fixtures/opencode/run_json.jsonl` |
| `opencodestrata` | `engine_builtins.py:60` -> the same cli adapter | the same two flags | same as `opencode` | the OpenCode fixture above; no fixture of its own |
| the panel's engine keys | `_PANEL_ADAPTERS` `board_api.py:1675-1679`, aliases `board_api.py:1684` (`claude-code` -> claude, `opencode` -> cli); `board_api.py:1720` falls back to `claude` for a name no adapter knows | — | — | — |

Each engine in the first table already has a fixture test of its task data:
`tests/test_task_list_adapters.py:790` (claude, every status path), `:1242` (hermes, every
status path), `:1040` (codex), `:1349` (opencode). The unsupported and empty answers are pinned
one by one: `:936` (a Codex plan item builds no row and answers unsupported), `:970` (a Codex
stream with no plan item is unsupported, not empty), `:992` (the staged Codex run fixtures answer
unsupported), `:1040` (every Codex plan shape), `:1116` (a Hermes stream with no task source is
unsupported, not empty), `:1149` (a confirmed empty Hermes list is the empty state, not
unsupported), `:1155` (raw Hermes status words outside the mapping table stay unknown), `:1188`
(a Hermes event verb states the status the payload leaves blank), `:1214` (a blocked record keeps
its reason as provider data), `:1349` (OpenCode answers unsupported with no fabricated rows).
The audit tests in `tests/test_provider_registry.py` replay the same fixtures through
the names the registry holds, so a name dropped from `BUILTIN_ADAPTERS` fails the audit instead of
falling back to `DEFAULT_ENGINE` silently.

### Engines with no adapter, recorded unsupported

A provider template row with no `engine` key has no adapter: `provider_registry.py:155` resolves
the row to `DEFAULT_ENGINE` (`config.py:216`), so the run takes the inline Claude branch. Such a
name is refused by `require_registered_engine` (`engine_contract.py:82`) with the message the
audit test quotes.

| Engine or API shape | Evidence | Status |
| --- | --- | --- |
| `openrouter` | `provider_templates.json:3` — `api_type: openai-chat`, no `engine` key | unsupported (no adapter) |
| `deepseek` | `provider_templates.json:10` | unsupported (no adapter) |
| `mistral` | `provider_templates.json:17` | unsupported (no adapter) |
| `together` | `provider_templates.json:24` | unsupported (no adapter) |
| `groq` | `provider_templates.json:31` | unsupported (no adapter) |
| `ollama` | `provider_templates.json:38` | unsupported (no adapter) |
| `vllm` | `provider_templates.json:45` | unsupported (no adapter) |
| `llamacpp` | `provider_templates.json:52` | unsupported (no adapter) |
| `azure-openai` | `provider_templates.json:99` | unsupported (no adapter) |
| `openai-responses` api shape | `provider_api_types.py:115` — an API shape, not an engine; no engine adapter writes it | unsupported (no adapter) |
| any other engine name | `engine_contract.py:82` refuses it; the audit test asserts the registry holds exactly the six names above | unsupported (no adapter) |

`tests/fixtures/` holds no task data for any of the rows in the second table, which is why the
audit records them unsupported instead of adding a fixture test: `tests/test_provider_registry.py`
asserts both the engine population and the absence of fixture data for those names.

### Event schema backward compatibility

The event schema is unchanged by this audit: the stamp the writer adds is `EVENT_SCHEMA_VERSION = 1`
(`events.py:29`, written at `events.py:349` under the `event_schema_version` feature), and the
consumers read the envelope and kind tables of `contract_schema.py:56-70` and
`EVENT_KIND_FIELDS` (`contract_schema.py:65`) as before. The backward-compatibility test in
`tests/test_provider_registry.py` feeds the two recorded streams through `validate_run_event`
(`contract_schema.py:261`) and the task adapters, and pins that a line carrying the
`schema_version` stamp parses to the same rows as the identical line without it.

## Mission execution identity (T030)

The `runs` table of `runner.sqlite` holds the canonical identity of the mission execution that
created a run. The values are written once, at run creation, and the result and review updates
(`update_run`, `store.py:168`) never touch them, so the identity survives every attempt of the
run.

| Column | Type | Written from | Value when the dispatch carries no identity |
| --- | --- | --- | --- |
| `run_id` | TEXT | the runner's own id, `run_` + hex (`runs.py:526`) | always set |
| `mission_id` | TEXT | `body.mission_id` -> `StartRequest.mission_id` (`api.py:678`, `runs.py:227`) | NULL |
| `task_id` | TEXT | `body.task_id` (`api.py:220`, `runs.py:228`) | NULL |
| `attempt` | INTEGER | 1-based attempt of the task (`api.py:221`, `runs.py:229`) | NULL |
| `parent_run` | TEXT | the run this one follows (`api.py:222`, `runs.py:230`) | NULL |
| `architect_run` | TEXT | the Architect run whose plan this run executes (`api.py:223`, `runs.py:232`) | NULL |
| `execution_id` | TEXT | the dispatch's execution id (`api.py:226`, `runs.py:235`) | the run's own id: a run is its own execution (`runs.py:549`) |
| `task_index` | INTEGER | the task's 0-based position in the plan (`api.py:227`, `runs.py:236`) | NULL |

Migration: the change is additive only. The `CREATE TABLE` in `store.py:38-76` lists the columns
for a fresh database, and the loop at `store.py:98-121` runs `ALTER TABLE runs ADD COLUMN
execution_id TEXT` and `ALTER TABLE runs ADD COLUMN task_index INTEGER` on the first open of a
database that predates them. Nothing is backfilled and no existing row is rewritten, so a row
written before T030 reads as NULL for every identity column; readers that already tolerate a
missing lineage (`board-design.md:454-490`, the join keys of the board) tolerate NULL exactly as
before. There is no flag guarding this: the columns are optional in the request body
(`RunBody`, `api.py:201-227`), so a dispatch that sends no identity produces the same rows it
produced before, apart from `execution_id` holding the run's own id.

The tests pin the shape: `tests/test_runs.py:894` opens a database without the columns and asserts
the ALTER adds them without disturbing the old row, `:958` asserts what a `StartRequest` stores
with and without an identity, and `:1032` asserts what a `POST /v1/runs` body stores.

## Mission export and lineage schema (T044)

Line numbers are the working copy at 2026-12-03. The export walks the mission identity of the
`runs` table (the section above): the only join keys are `mission_id`, `task_id`, `attempt` and
`parent_run` (`mission_lineage.py:3-8`); session id, provider, cwd and time are never joins, so a
lineage never depends on them. Graph depth is bounded: `MAX_GRAPH_DEPTH = 64` and
`MAX_REVIEWER_CHAIN_DEPTH = 64` (`mission_lineage.py:27-28`).

### Routes and gating

| Route | Code | What it answers |
| --- | --- | --- |
| `GET /api/export/mission/{run_id}` | `api.py:722` | the lineage JSON plus a `continuation` block (`api.py:419-427`: `cursor`, `next_cursor`, `runs_in_page`, `runs_total`, `runs_omitted`, `max_runs`, `max_event_pages`) |
| `GET /api/export/mission/{run_id}/markdown` | `api.py:747` | the same document rendered as Markdown |
| `GET /api/board/missions/{mission_id}/export` | `board_api.py:2284` | the JSON of the mission behind the board card |
| `POST /api/board/missions/{mission_id}/export` | `board_api.py:2306` | the same, the button entry point |

The two board routes are gated by `MISSION_EXPORT_FLAG = "mission_export"` (`board_api.py:125`);
with the flag off the paths answer as unmounted routes (`board_api.py:2279-2282`), so a
flag-off client sees exactly what it saw before the export existed.

### JSON document (`build_mission_export`, `mission_export.py:430-481`)

Top-level keys: `schema_version` (`SCHEMA_VERSION = 1`, `:36`), `mission_root`, `plan`
(`summary` + `task_graph`, built in plan order with `task_index`, `depends_on` null when there is
no dependency, and the run ids per task, `:255-276`), `runs` (only plan-linked runs),
`unresolved_runs`, `events_manifest` (present only when an event fetcher is given), and
`completeness` (always). Paging (`:139-168`): run pages come newest-first by
`(created_at, run_id)` as tie-break, the cursor is `created_at|run_id`, and the page carries
`runs`, `next_cursor`, `total_runs`, `page_runs`, `omitted_runs`; a limit below 1 raises. The
limits themselves come from `api.py:25-27` (`EXPORT_RUNS_DEFAULT`, `EXPORT_RUNS_MAX`,
`EXPORT_EVENT_PAGES_DEFAULT`).

Each run entry (`_run_entry`, `:184-252`) carries the normalized engine view, the model,
`session_ids` (`runner_session_id`, `engine_session_id`), timestamps, `durations`
(`wall_seconds`, `api_ms`), `tokens` (input, output, cache read, cache write), errors with the
message scrubbed, `edits` (`count`, `files_changed`) and `links` (`task_id`, `task_known`,
`attempt`, `parent_run_id`, `parent_known`, `mission_id`).

### Events manifest (`read_event_pages` `:279-352`, `build_events_manifest` `:355-386`)

Event streams are read page by page per run, bounded by `MAX_EVENT_PAGES = 200` (`:38`) with a
sleep of `EVENT_PAGE_DELAY_SECONDS = 0.5` between pages (`:39`). Each run gets its own entry:
`run_id`, `event_count`, `pages_read`, `redacted_occurrences`, `complete`, `partial`, `truncated`,
`failed`, `reason`. Fetch errors are recorded in the entry, never swallowed; payloads are scrubbed
before counting. The manifest is `complete` only when every stream was read to its end, and adds
`run_count`, `total_event_count`, `total_redacted_occurrences`, `complete_run_count`,
`partial_run_count` and the per-run list.

Redaction (`SECRET_REDACTIONS`, `:58-66`): known secret shapes are replaced by the fixed text
`REDACTED_TEXT`, applied in a fixed order and counted once per match (`:69-84`), so the same
secret on one line is counted once, not per pattern.

`completeness` (`:389-427`): `generated_at`, `mission_id`, `run_count`,
`resolved`/`unresolved_run_count`, `task_count`, `tasks_without_runs`, `runs_without_engine`,
`orphan_parent_refs`, `events_complete` (null when no fetcher ran, so it is unknown, not false),
and `partial_event_runs`.

### Lineage layer (`build_lineage_mission_export`, `export.py:493-557`)

On top of the mission document the lineage export adds an `export` header (`:383-399`:
`schema_version`, `generated_at`, `mission_id`, `entry_run_id`, `lineage_mission_ids`,
`event_pages_allowed`), an `execution_root` (`:369-380`: mission id, working directory, entry run,
sorted `architect_run_ids`), a `run_index` (`:344-357`: position, role, task id, attempt,
`has_plan_link`), and `attempt_chains` (`:324-341`: mission id, task id, attempt, worker run,
reviewer chain, run ids). Unresolved runs get a `reason` (`:550-556` through `_lineage_reason`
`:301-321`: architect runs have no task *by design*, otherwise "task id ... is not in the plan"
or "no task id in the record"; legacy rows without an identity become unresolved with their reason,
`mission_lineage.py:223-231`). Each entry gets its own `events` block (`:430-440`), the task graph
is pruned of unresolved runs (`:479-490`), and completeness gains the lineage counts
(`:443-462`: attempt, review runs, tasks without runs) and the event flags (`:402-427: not_read,
complete, partial, truncated, failed, the per-state run counts, `event_reasons`,
`event_pages_read`, `total_event_count`). BFS starts at `entry_run_id` (`mission_lineage.py:300-327`);
missions never reached are unresolved with a reason; plan tasks of the single mission without any
run are kept with an empty attempt list (`:329-335`).

### Markdown semantics (`_render_lineage_markdown` `export.py:745-756`)

The Markdown is the JSON document rendered, not a second computation
(`build_lineage_mission_markdown:759-789`): no value appears in Markdown that is not in the JSON.
Section order: summary (`:606-633`), plan tasks (`:636-666`), attempt chains (`:669-683`),
unresolved runs with their reason (`:686-700`), completeness (`:703-742`, including the lines
"event streams: not read" and "manifest: complete/incomplete"). Run rows come from `:569-603`;
result snippets are `RESULT_SNIPPET_CHARS = 200` characters (`mission_export.py:484`) and pass
through `redact_text` (`export.py:560-566`) like every other emitted string.

## Test coverage matrix (T044)

What ran for this task and what did not. The change is documentation only, so the checks are
scoped to the modules the docs describe; CLAUDE.md asks for the narrow run, not the full suite.

| Check | Command | Ran | Result |
| --- | --- | --- | --- |
| pytest, export chain | `python -m pytest tests/test_export.py tests/test_mission_export.py tests/test_mission_lineage.py -q --no-cov` | yes | `86 passed, 1 warning in 9.26s` |
| pytest, full suite | `python -m pytest tests/ -q` | no | docs-only change: no test can be affected; CLAUDE.md "run only the tests your change can affect" |
| node, export UI | `node --test tests/board_mission_exports_stay.test.js` | yes | `# pass 1`, `# fail 0` |
| node, full suite | `node --test tests/*.test.js` | no | no JS file was touched |
| ruff, changed chain | `python -m ruff check src/ahawr_runner/export.py src/ahawr_runner/mission_export.py src/ahawr_runner/mission_lineage.py` | yes | `All checks passed!` |
| ruff, whole package | `python -m ruff check src/ahawr_runner/` | yes | `Found 92 errors.` — all pre-existing in untouched files (e.g. `F822 PgBoardStore` in `board.py:32`); the count is unchanged by a Markdown-only diff |
| mypy, export chain | `python -m mypy src/ahawr_runner/mission_lineage.py src/ahawr_runner/mission_export.py src/ahawr_runner/export.py` | yes | `Success: no issues found in 3 source files` |
| mypy, board modules | `python -m mypy src/ahawr_runner/board_api.py src/ahawr_runner/board_pg.py` | no | untouched files with the known old errors (CLAUDE.md: compare before/after, do not fix) |
| whitespace | `git diff --check` | yes | exit 0; only "LF will be replaced by CRLF" warnings, no whitespace errors |
| QA / host actions | QA scenario runs, `POST /v1/host-actions` | no | docs-only change; the Worker has no docker and no container was touched |

## Deployment and rollback plan (T045)

Plan only: nothing in this section was executed. The Worker has no docker and no access to
the live runner, so every Docker and live step below is marked **NOT RUN** and waits for
operator approval through `POST /v1/host-actions`.

### Changed files, against the working diff

`git status --short` reports 155 modified tracked files (` M` lines) and 155 untracked new
files. `git diff --name-only` lists 108 of them with content against HEAD: the other 47 show
as modified in status but have no content diff (the `LF will be replaced by CRLF` warnings
in the status output — line-ending artifacts, not changes). Note: the verification command
`git status --short | grep '^M'` matches nothing, because modified files are prefixed by a
space; `grep '^ M'` is the form that returns the 155 entries.

The files the lineage identity change (T030 identity columns, T044 export) touches, each
confirmed in the status output:

| File | Status in diff | Role |
| --- | --- | --- |
| `ahawr-runner/src/ahawr_runner/api.py` | ` M` | identity fields in `RunBody`/`StartRequest`, export routes `:722`, `:747`, export limits `:25-27` |
| `ahawr-runner/src/ahawr_runner/runs.py` | ` M` | writes the identity columns at run creation (`:227-236`) |
| `ahawr-runner/src/ahawr_runner/store.py` | ` M` | `CREATE TABLE runs` `:38-76`, the ALTER loop `:98-121` |
| `ahawr-runner/src/ahawr_runner/export.py` | ` M` | lineage JSON `:493-557`, Markdown `:745-789` |
| `ahawr-runner/src/ahawr_runner/mission_export.py` | `??` new | mission document, paging, redaction, completeness |
| `ahawr-runner/src/ahawr_runner/mission_lineage.py` | `??` new | lineage walk and the depth bounds `:27-28` |
| `ahawr-runner/src/ahawr_runner/board_api.py` | ` M` | export routes gated by `MISSION_EXPORT_FLAG` (`:125`, `:2279-2306`) |
| `ahawr-runner/src/ahawr_runner/features_defaults.json` | ` M` | the `mission_export` flag entry `:53-55` |
| `ahawr-runner/tests/test_runs.py`, `test_board_api.py` | ` M` | identity and route tests |
| `ahawr-runner/tests/test_export.py`, `test_export_auth.py`, `test_export_redaction.py`, `test_mission_export.py`, `test_mission_lineage.py`, `test_dashboard_run_export.py` | `??` new | export-chain tests of the T044 matrix above |
| `ahawr-runner/tests/fixtures/mission20_task_fixture.json`, `fixtures/build_mission20_task_fixture.py` | `??` new | the 32-row lineage fixture |
| `ahawr-runner/tests/board_mission_exports_stay.test.js` | no entry | unchanged — `git status --short` on this path returns nothing |
| `ahawr-runner/docs/dashboard-tab-registry.md` | `??` new | this document |

The remaining roughly 100 modified files (root configs, board UI JS/CSS, QA contracts,
engine adapters, litellm, evals, scripts) belong to earlier tasks of the mission: the same
rebuild ships them, but no lineage-specific step depends on them. For spot-checking against
the verification command, the first 30 entries of `git status --short` are: `.env.example`,
`.gitignore`, `AHAWR_Workflow.json`, `CHANGELOG.md`, `CLAUDE.md`, `Dockerfile`, `README.md`,
`ROADMAP.md`, `ahawr-runner/Dockerfile`, `ahawr-runner/docs/board-design.md`,
`ahawr-runner/docs/board-ops.md`, `ahawr-runner/docs/guards-notes.md`,
`ahawr-runner/docs/qa-agent.md`, `ahawr-runner/docs/search-latency.md`,
`ahawr-runner/pyproject.toml`, `ahawr-runner/qa/Dockerfile.qa`,
`ahawr-runner/qa/contracts/audio-dub-output-format/contract.md`,
`ahawr-runner/qa/contracts/audio-dub-ui-redesign/contract.md`, `ahawr-runner/qa/projects.yaml`,
`ahawr-runner/src/ahawr_runner/api.py`, `ahawr-runner/src/ahawr_runner/board.css`,
`ahawr-runner/src/ahawr_runner/board_actions.js`, `ahawr-runner/src/ahawr_runner/board_api.py`,
`ahawr-runner/src/ahawr_runner/board_control.css`,
`ahawr-runner/src/ahawr_runner/board_control_view.js`,
`ahawr-runner/src/ahawr_runner/board_dnd.js`, `ahawr-runner/src/ahawr_runner/board_i18n.js`,
`ahawr-runner/src/ahawr_runner/board_i18n_en.json`,
`ahawr-runner/src/ahawr_runner/board_i18n_ru.json`,
`ahawr-runner/src/ahawr_runner/board_providers.js`.

### Migration and upgrade notes for the lineage identity fields

- The schema change is additive only: the ALTER loop at `store.py:98-121` adds
  `mission_id`, `task_id`, `attempt`, `parent_run`, `architect_run`, `execution_id`,
  `task_index` to `runs` on the first open of a pre-existing `runner.sqlite`; a fresh
  database already declares them in the `CREATE TABLE` (`store.py:38-76`). There is no
  manual migration command and no backfill.
- Rows written before T030 keep NULL identity. Export readers tolerate it: such rows land in
  `unresolved_runs` with their reason (`mission_lineage.py:223-231`), and the board joins
  already treat NULL as "no lineage" (`board-design.md:454-490`). Nothing to clean up.
- No new runtime dependency and no new n8n data-table column: the export reads only the
  `runs` table. If the operator wants to store export artifacts in a data table, the
  columns must be added in the n8n interface, never by SQL (repository convention).
- The shipped default is `"mission_export": {"enabled": true}`
  (`features_defaults.json:53-55`). The routes are always mounted and answer as unmounted
  routes while the flag is off (`board_api.py:2279-2282`), so turning the flag off is a
  complete functional rollback without touching the database.
- Downgrade note: an older runner code version simply ignores the extra columns; no
  reverse migration exists or is needed.

### Services affected

| Service | Effect | Restart/recreation needed |
| --- | --- | --- |
| `ahawr-runner` container (API + dashboard + board static assets) | new routes, new modules, flag entry | yes, if the operator deploys the files into the container |
| `runner.sqlite` | columns added on first open of the new code | none beyond the code change |
| n8n workflow (`AHAWR_Workflow.json`, patched live by `data-tables/ops/*_patch.py`) | no patch is added by this change | none |
| QA stack (`ahawr-runner/qa/`) | untouched by the lineage chain | none |
| litellm / queue containers | unrelated to this change | none |

### Runtime checks (to run at and after deployment)

The checks below were run for the code itself (see the T044 matrix above); the live,
against-the-running-service checks were **NOT RUN** because this Worker has no docker.

| Check | Command | Status |
| --- | --- | --- |
| export chain unit tests | `python -m pytest tests/test_export.py tests/test_mission_export.py tests/test_mission_lineage.py -q --no-cov` | ran (T044): `86 passed, 1 warning in 9.26s` |
| static checks on the chain | `ruff check` and `mypy` on `export.py`, `mission_export.py`, `mission_lineage.py` | ran (T044): clean |
| whitespace | `git diff --check` | ran here: exit 0, only CRLF-normalization warnings |
| live route smoke | `curl` the four export routes; the board routes must return 403 without `X-AHAWR-Dashboard: 1` | **NOT RUN** — needs the live runner |
| flag-off parity | with `mission_export` off, the two board export paths answer as before T044 | **NOT RUN** — needs the live runner |
| QA scenarios of Run next / Run now | QA scenario runs against the deployed runner | **NOT RUN** — operator-gated |

### Deployment steps — NOT RUN

1. Stage and commit the changed files (the Worker never commits, per repository rules) —
   **NOT RUN**.
2. Rebuild or recreate the `ahawr-runner` container via `POST /v1/host-actions` with
   `{action, service, reason}` on the runner — **NOT RUN, pending operator approval**. The
   whitelist decides the tier; no task runs `docker` directly.
3. Apply the `data-tables/ops/*_patch.py` patches to the live workflow — **NOT RUN**; this
   change adds no patch, so deployment needs none.
4. After the container is up, read the outcome with `GET /v1/host-actions/<id>` — **NOT RUN**.
5. Run the live smoke checks of the table above against the deployed service — **NOT RUN**.

### Rollback

1. First line: set `mission_export` off through the settings save (version check and
   diff-and-confirm of the existing settings path). With the flag off the export routes
   answer as unmounted routes, so the behaviour returns to exactly pre-T044; the database
   is not touched.
2. If code must be reverted: restore the files listed in the table to HEAD and delete the
   new modules and tests. No data is lost: no row was rewritten, the added columns stay in
   `runs` harmlessly (older code ignores them), and `execution_id`/`task_index` stay NULL or
   self-referential exactly as before.
3. Verify the rollback with the same test commands from the matrix above.

### Open risks

- The 47 status-only entries (no content diff) are CRLF artifacts: committing them can turn
  into line-ending churn in Git; worth pinning `.gitattributes` if the operator wants.
- Line numbers cited in this document are the working copy at 2026-12-03 and move when the
  files are committed.
- The flag default is currently `true`, so the export routes are live as soon as the code
  is deployed; operators who want a staged rollout must flip the flag before the container
  goes up.
