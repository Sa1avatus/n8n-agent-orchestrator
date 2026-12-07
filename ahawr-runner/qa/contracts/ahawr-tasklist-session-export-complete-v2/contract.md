# Dashboard: the mission export in the run head (the Export full mission button, its GET, its labels, its console)

> Blocker in one line: the reference image named below does not exist yet, so `validate_contract`
> reports `screen 1 (Dashboard page: the run head with both export controls painted): reference
> image run-head-export-reference.png not found` (`qa_contract.py:138-139`). It must be captured
> by the operator with `QA_STACK_MODE=inprocess python -m ahawr_runner.qa capture --contract
> ahawr-tasklist-session-export-complete-v2` once chromium is available: a Worker has no
> playwright and no live deployment (mission rule 21), so no png could be produced here.

> Reachability limit, quoted so the scenarios stay honest: the QA stack starts Postgres and the
> dashboard only (the dashboard process at `qa_stack.py:336-363`), and that process loses
> `CLAUDE_RUNER_URL` from its environment (`dashboard_env_excluded`, `qa_stack.py:342-348`), so
> `GET /api/runs` answers with no rows (`dashboard.py:314-315`) and `render()` returns before
> `renderHead` when no run is selected (`dashboard.html:1274`). The export span and the button are
> painted only inside `renderHead` (`dashboard.html:1287-1321`), so the QA page never shows them.
> Every item below is pinned by a grep on the source, by the named test, or by the scenario that
> runs against the QA stack; the browser run itself is NOT RUN in this task (mission rule 21).

## Dashboard page: the run head with both export controls painted
- Open: route `/`, viewport 1280x800 (the QA fixture has no run, so the head is not rendered: see
  the note above; with a run the export controls sit in the `#head` meta row, after the status mark)
- Layout: the span `#run-export` (class `exports glass`, `dashboard.html:1319`) holds the single-run
  label, then the `.md` and `.json` download links, then the mission button (`dashboard.html:1321`).
- Reference image: run-head-export-reference.png
- C1: the button is exactly `<button type="button" id="run-export-mission"
  data-export-mission="${esc(r.run_id)}">${esc(L("run_export_mission_label", "Export full mission"))}</button>`
  (`dashboard.html:1321`): the label is the i18n key `run_export_mission_label` with the English
  fallback `"Export full mission"` (`board_i18n_en.json:176`) and the Russian
  `"Экспорт всей миссии"` (`board_i18n_ru.json:176`), mirrored in `BUNDLED_EN` (`board_i18n.js:834-835`).
  Pinned by `tests/test_dashboard_run_export.py:35-38`; scenarios
  `qa/scenarios/mission-export.yaml` (the page renders, the markers are absent without a run) and
  `qa/scenarios/mission-export-click.yaml`.
- C2: a click issues exactly one GET and nothing else: the `#head` listener resolves
  `[data-export-mission]` and calls `exportMission(btn.dataset.exportMission)`
  (`dashboard.html:1109-1113`); `exportMission` fetches
  `api/export/mission/${encodeURIComponent(runId)}` carrying `X-AHAWR-Dashboard: 1`, "one direct
  request, no polling" (`dashboard.html:1152-1157`). Pinned by
  `tests/test_dashboard_run_export.py:43,46`. Scenario `qa/scenarios/mission-export-click.yaml`
  expects `request_2xx` on `/api/export/mission/`, matched by path substring in `_is_2xx`
  (`qa_runner.py:868-869`); the UI half of the header rule is covered by
  `qa/scenarios/mutations_send_dashboard_header.yaml`.
- C3: the routes are gated: `@app.get("/api/export/mission/{run_id}")` (`api.py:701`) and
  `@app.get("/api/export/mission/{run_id}/markdown")` (`api.py:726`) consult
  `_feature_enabled(store, mission.mission_id, MISSION_EXPORT_FLAG)` (`api.py:717,739`;
  `MISSION_EXPORT_FLAG = "mission_export"`, `board_api.py:125`; invalid stored JSON leaves every
  flag off, `board_api.py:195-206`) and answer the 404 of "a path nothing mounted" when off
  (`api.py:697-700`, `_flag_off_answer`, `board_api.py:460-464`); `features_defaults.json:53-55`
  ships `"mission_export": {"enabled": false}`. A run id with no run row, no mission lineage or no
  board row is a 404 before the flag check (`api.py:324-339`). The server never strips the button
  markup (unlike the `<!--run-task-list-panel-->` block, `dashboard.py:143`): with the flag off the
  click reports the status, and "hide the button once the dashboard learns the feature flags" is
  the upgrade comment at `dashboard.html:1154`.
- C4: the single-run export label is distinguishable from the mission button: the span text is the
  key `run_export_run_label` with the fallback `"Export this run"` (`dashboard.html:1319`), its
  `.md`/`.json` links keep pointing at the unchanged single-run route
  `GET /api/runs/{run_id}/export?format=md|json` (`dashboard.py:659-664`, kept by the gate comment
  `api.py:699-700`), while the button beside it reads `"Export full mission"`; the old bare
  `export run` label must not survive (`tests/test_dashboard_run_export.py:37`). Scenario
  `qa/scenarios/mission-export-labels.yaml` extracts both keys from `/api/board/i18n`
  (`board_api.py:3085-3089`), where a missing key raises in `extract` (`qa_runner.py:760-764`).
- C5: no console error on the export UI: the `#head` listener is attached only when a run is
  selected (`select`, `dashboard.html:1089`, listener at `:1109-1113`) and the page requests
  `api/export/mission/*` only on a click (`dashboard.html:1157`), so the plain page renders clean
  with the flag stored. Scenario: `qa/scenarios/mission-export-console.yaml`.
