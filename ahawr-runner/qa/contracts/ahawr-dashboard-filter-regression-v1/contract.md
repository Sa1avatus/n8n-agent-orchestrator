# Dashboard filter bar: add-by-click, one tag per value, remove one value, clear all, hash restore, session narrowing

> Blocker in one line: the three reference images named below do not exist yet, so `validate_contract`
> reports `screen N (…): reference image … not found` (`qa_contract.py:137-139`). They must be captured
> by the operator with `QA_STACK_MODE=inprocess python -m ahawr_runner qa capture --contract
> ahawr-dashboard-filter-regression-v1` once chromium is available: `python -c "import playwright"` in
> this Worker prints `ModuleNotFoundError: No module named 'playwright'`, and `_capture` validates the
> contract before opening the browser (`qa.py:354`, the browser opens at `qa.py:377`), so no png could
> be produced here.

> Reachability limit, quoted so the scenarios stay honest: the QA stack starts Postgres and the
> dashboard only (`_start_dashboard`, `qa_stack.py:245`, the process built in `_spawn_dashboard`,
> `qa_stack.py:336-350`), and that process loses `CLAUDE_RUNNER_URL`
> (`dashboard_env_excluded`, `qa_stack.py:342-346`), so `app.state.runner` is `None`
> (`dashboard.py:200-204`) and `GET /api/runs` answers with no rows (`sources`, `dashboard.py:314-315`).
> With fixture `empty` (`qa/fixtures/empty.json`) there is no run row and no run head, so the click that
> adds a value (`onValueClick`, `dashboard.html:694-705`) has no `[data-field]` element to hit: the
> scenarios drive the same state by opening the hash that the clicks write, and the row-level narrowing
> is pinned by the node tests named in C7.

## Dashboard page: the tag row painted from the hash
- Open: route `/#/role=worker&role=reviewer`, viewport 1280x800
- Layout: `#tags` (`dashboard.html:413`) holds one `<span class="tag">` per (field, value) as
  `<b>label</b>: value` plus a `<button class="x">✕</button>` (`dashboard.html:912`), followed by the
  `<button class="tag all" title="Clear all filters">clear all</button>` (`dashboard.html:915`); the
  hint `#taghint` (`dashboard.html:414`) sits right below it, `#srcstate` (`dashboard.html:415`) holds
  the source marks, and `#empty` (`dashboard.html:431`) still reads "Select a run." while the list
  (`dashboard.html:804`) reads "No runs yet.".
- Reference image: dashboard-filter-tags-reference.png
- C1: a click on a `[data-field]` value adds exactly one chip for that value and repeats the field in
  the URL: `onValueClick` (`dashboard.html:694-705`) calls `toggleValue` (`dashboard.html:541-553`),
  `renderTags` (`dashboard.html:903-921`) and `writeUrl` (`dashboard.html:708-719`), and
  `filterToQuery` (`dashboard.html:577-583`) writes one `field=value` pair per value, so two clicks of
  `role=worker` then `role=reviewer` land on `#/role=worker&role=reviewer` and the list request
  `loadRuns` builds (`dashboard.html:779-780`) carries both parameters. Scenario:
  `qa/scenarios/dashboard_filter_add_two_values.yaml`; the chip markup and the "clear all" button are pinned
  by `tests/dashboard_hash.test.js:439`.
- C2: a value written twice in the hash paints one tag, never two: `normalizeFilterValue`
  (`dashboard.html:521-540`) is the single normalizer ("the normalized state has no duplicates",
  `dashboard.html:531`), `parseFilter` normalizes every parsed field (`dashboard.html:608`), and the tag
  row text is the whole `#tags` container, so `#/role=worker&role=worker` reads
  `role: worker✕clear all` and not `role: worker✕role: worker✕clear all`. Scenario:
  `qa/scenarios/dashboard_filter_duplicate_one_tag.yaml`; pinned by `tests/dashboard_hash.test.js:439`.

## Dashboard page: the filter bar cleared to the empty state
- Open: route `/`, viewport 1280x800 (the state is reached inside the page by clicking a chip's `✕` or
  the "clear all" button, which is how the scenarios get there)
- Layout: with no chip left, `#tags` and `#taghint` are `hidden` (`dashboard.html:919-920`), so nothing of
  the tag row is on the page; `#empty` (`dashboard.html:431`) keeps "Select a run." and the search input
  `#fq` with `placeholder="Search events (2+ chars)"` and `aria-label="Search run events"`
  (`dashboard.html:417`) stays next to its own `✕` button `#fqx` (`dashboard.html:418`).
- Reference image: dashboard-filter-empty-reference.png
- C3: one `✕` removes only its own value and keeps the others of the same field: the tag row listener
  (`dashboard.html:922-932`) routes the button to `removeValue` (`dashboard.html:554-562`, the delete of
  the field only when nothing remains, `dashboard.html:559`), repaints the row and reloads the list,
  so `#/session=hermes:qa-one&session=hermes:qa-two&role=worker` minus the first chip still shows
  `Session: qa-two` and `role: worker` and asks `/api/runs?limit=150&session_id=hermes%3Aqa-two&role=worker`
  (`filterToQuery`, `dashboard.html:577-583`). Scenario: `qa/scenarios/dashboard_filter_remove_one_tag.yaml`;
  pinned by `tests/dashboard_hash.test.js:458` and `:221`.
- C4: "clear all" empties every tag and writes no filter in the URL: `clearFilter`
  (`dashboard.html:563-566`) deletes every field, `renderTags` hides `#tags` and `#taghint`
  (`dashboard.html:919-920`), and `writeUrl` produces an empty hash for an empty filter
  (`dashboard.html:715`), so the reloaded page has no chip, no hint and no filter parameter while
  `loadRuns` (`dashboard.html:779-780`) asks the plain list. Scenario:
  `qa/scenarios/dashboard_filter_clear_all.yaml` (its `reload_persistence` re-reads the page from the URL
  the click wrote, `qa_runner.py:577-585`); pinned by `tests/dashboard_hash.test.js:478`.
- C5: the search `✕` is not a filter control: `#fqx` (`dashboard.html:418`) is bound to `clearSearch`
  (`dashboard.html:889`, `dashboard.html:841-847`), which only empties `#fq` and re-renders the list; the
  filter chips are untouched, and Escape on the input takes the same path (`dashboard.html:888`).

## Dashboard page: the deep-linked run and its session narrowing
- Open: route `/#/source=claude-code&role=worker&provider=strata&cwd=/d/n8n&run=qa-fake-run-0001`,
  viewport 1280x800
- Layout: the startup parse of the hash (`dashboard.html:1705-1714`, `parseRunsHash`
  `dashboard.html:614-630`) paints one chip per field/value pair, then `select` (`dashboard.html:963-991`)
  replaces `#runview` with the run head plus the toolbar whose buttons are "Timeline" and "Back"
  (`dashboard.html:972`, `dashboard.html:974`); the missing run answers 404 (`dashboard.py:556`) and the
  poll renders the error line inside `#head` (`dashboard.html:1029`), never a console log.
- Reference image: dashboard-filter-hash-restore-reference.png
- C6: restoring that hash paints its four tags — `source: claude-code`, `role: worker`,
  `provider: strata`, `cwd: /d/n8n` — and reaches the run view without a console error: no filter value
  on this path is a non-string, so the `TypeError` branches of `normalizeFilterValue`
  (`dashboard.html:528`, `dashboard.html:539`) are never reached, and the only console log the page
  emits is `console.error("dashboard render failed", e)` when a render throws
  (`dashboard.html:1038`). Scenario: `qa/scenarios/dashboard_filter_hash_restore.yaml`; pinned by
  `tests/dashboard_hash.test.js:534` and by `:340`, `:350` for the hash keeping tags and run id.
- C7: the session filter narrows the Runs list and its request: `parseFilter` maps the hash name
  `session` to the canonical field `session_id` (`FILTER_FIELD_ALIASES`, `dashboard.html:588`, applied at
  `dashboard.html:603`), `filterToQuery` carries it to the list request (`dashboard.html:577-583`,
  `dashboard.html:779-780`) and to the header search (`searchUrl`, `dashboard.html:811-817`, whose
  `session_id` parameter `api_search` reads, `dashboard.py:575`), and `runMatches`
  (`dashboard.html:568-575`) gates the runs the polling cycle adds (`dashboard.html:787-788`), so
  removing the session chip returns the query to
  `/api/runs?limit=150`. Scenario: `qa/scenarios/dashboard_filter_session_narrow.yaml`; the row filter
  itself is pinned by `tests/dashboard_hash.test.js:375`, `:383`, `:390`, `:407`.
