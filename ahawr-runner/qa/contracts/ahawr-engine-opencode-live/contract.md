# Board: the OpenCode templates in the provider view

> Note: the reference image `opencodestrata-reference.png` named below does not exist
> yet. The capture needs playwright/chromium against the QA stack (`python -m ahawr_runner.qa
> capture --contract ahawr-engine-opencode-live` with `QA_STACK_MODE=inprocess`), which is
> not installed in this environment; until the operator captures it, the validator reports
> the missing image as the only open blocker of this contract. Every item below is pinned
> by the source and test lines quoted here.
>
> The start command is NOT RUN here: no app is launched by the Worker for this mission, and
> `qa/projects.yaml` has no `ui` block for `ahawr-runner`, so the scenarios of
> `qa/scenarios/` run against the QA stack handle only: `qa.py:407-413` passes a scenario and a
> `stack_mode` to `qa_runner.run_browser_scenario`, no app handle. The QA stack starts the page with
> (`qa_stack.py:349-353`, `QA_LOOPBACK_HOST "127.0.0.1"` at `:29`):
> `python -c "import sys; from ahawr_runner.dashboard import main; sys.exit(main(sys.argv[1:]))" --host 127.0.0.1 --port <port>`
> and readiness is the `GET /healthz` probe of `_dashboard_healthy` (`qa_stack.py:523-530`).

## Providers page: the OpenCode template chips
- Open: route /static/board.html#board/providers with the fixture `empty` (the list view opens
  the first provider of the fixture, `board_providers_view.js:308`, so the chips are
  only reachable in `emptyDetail`), viewport 1280x800
- Layout: the providers detail is empty: the heading "Providers", the line "No providers
  yet." and, under "From a template", one button per template row of the templates answer;
  next to the chips a "Blank provider" button (`board_providers_view.js:247-253`).
- Reference image: opencodestrata-reference.png
- C1: with the `opencode_engine` flag on (written into the stored board features, the
  `api_put` step `qa/scenarios/provider-opencodestrata-visible.yaml:31-34`) the page carries
  the chip "opencodestrata": GET /api/board/providers/templates (`board_providers_api.py:615-618`)
  answers `available_templates` (`provider_registry.py:62-68`) and one button per row is
  built (`board_providers_view.js:248-250`, `textContent: template.name`).
  Scenario: `qa/scenarios/provider-opencodestrata-visible.yaml`.
- C2: with the flag off the same page offers no OpenCode row at all: neither "opencodestrata"
  nor "opencode" is visible, and the "Blank provider" form (the only form with the template
  select, `board_providers_form.js:558-566`) lists neither.
  Scenario: `qa/scenarios/provider-opencodestrata-flag-off.yaml`.
- C3: the flag-off refusal reason is not page text, and no such reason string exists in the
  source any more: `grep -c OPENCODE_ENGINE_DISABLED src/ahawr_runner/provider_registry.py`
  answers `0` (the name is referenced only by `tests/test_provider_registry.py:29,352-353`, and
  that file does not collect: `python -m pytest tests/test_provider_registry.py -q --no-cov`
  answers `ImportError: cannot import name 'INLINE_ENGINES' from 'ahawr_runner.provider_registry'`),
  so the earlier anchor
  `provider_registry.py:49-51` does not exist. Nothing flag-off can appear on the providers
  page or in the new-provider form, because the save path validates and drops the engine name
  in `_without_engine` (`board_providers_api.py:565-586`, raising `UnknownEngineError`,
  `engine_contract.py:55-59`) without reading the `opencode_engine` flag at all. The
  browser-visible flag-off mark is the srcstate
  tooltip "OpenCode: not connected: engine disabled"
  (`board_i18n_en.json:58`, `dashboard.srcstate.opencode.reason.engine_disabled`), which sits
  in a title attribute, so the scenario expectations (`qa_runner.py:43-53`, no attribute key)
  cannot assert it; it stays pinned by `tests/board_srcstate_opencode.test.js:129` (the exact
  title string) and `:155-162` (the L key and the rendered badge).
  Scenario: `qa/scenarios/provider-opencodestrata-flag-off.yaml`.
- C4: clicking the "opencodestrata" chip (`board_providers_view.js:250` calls
  `openForm("", template.name)`) applies the template on open (`board_providers_form.js:588-591`)
  and shows the model-format hint of the row: `templateHintText` (`board_providers_form.js:539-549`)
  builds the visible text from `L("prov.opencode.model_format", ...)` + "; " +
  `L("prov.opencode.strata.hint", ...)` (the `hint` field of `provider_templates.json:93` carries
  the same text, but the strata row is served through the i18n key, not through the JSON field), so
  the page reads "the --model argument takes provider/model; the provider part comes from the
  operator's bare opencode run, see docs/opencode-engine.md step 4; the same OpenCode CLI spec as
  the opencode row above, aimed at the local Strata gateway the HERMESSTRATA provider reaches: the
  base URL, the model and the key reference are read from the provider profile of the run, never
  from this row; the operator mirrors the row into the providers table and the fixture gap of the
  opencode row (run_cancelled.txt) applies here too" — the trailing word
  comes from `verified: false` (`provider_templates.json:94`) appended as " " +
  `L("prov.form.template_unverified", "unverified")` (`board_providers_form.js:581-583`,
  `board_i18n_en.json:56`, mirrored in `board_i18n_ru.json:56` and `BUNDLED_EN`
  `board_i18n.js:672`). The engine of the row is `cli` (`provider_templates.json:82`), so
  the cli spec panel is open: the note "The cli engine runs the command of the engine itself,
  built from the argv template here." and the label "argv template"
  (`prov.cli.note` / `prov.cli.argv`, `board_i18n_en.json:56`). The hint paragraph of the
  `opencodestrata` row spells `provider/model` (`board_i18n_en.json:57`, `templateHintText` of
  `board_providers_form.js:539-549`): the model format itself is quoted from the binary in
  `docs/opencode-engine.md:92` (`-m, --model  model to use in the format of provider/model`) and
  the provider part is the operator's bare run, step 4 of `docs/opencode-engine.md`, so the hint
  paragraph is the browser-checkable text of the model format. The argv value
  `["opencode", "run", "--model", "{model}", "{prompt_file}"]` (`provider_templates.json:83`)
  is the value of an input, not a text node, so it is pinned by the source line, not by the
  screenshot. Scenario: `qa/scenarios/provider-opencodestrata-model-hint.yaml`.

## Local substitute run (T019, first run 2026-11-23, re-executed 2026-11-24 09:34 UTC)

The browser layer cannot run here: `python -c "import playwright"` answers
`ModuleNotFoundError: No module named 'playwright'` and the scenario loader needs the `qa`
extra as well (`import yaml` fails at `qa_runner.py:141`), so `python -m ahawr_runner.qa run`
reads no scenario. Installing playwright/PyYAML is a new runtime dependency and was not done.
The substitute was the node tests plus curl against a dashboard started from the repository
source exactly as `_spawn_dashboard` starts it (`qa_stack.py:334-357`: `PYTHONPATH=<src>`,
`DASHBOARD_QA_FIXTURE=qa/fixtures/<fixture>.json`, `CLAUDE_RUNNER_PROVIDERS_DB=1`,
`CLAUDE_RUNNER_SECRETS_FILE=/tmp/qa-provider-secrets-<port>.json`,
`--host 127.0.0.1 --port 8765`). Readiness came from `GET /healthz` →
`{"status":"ok","sources":["ahawr-runner"]}`.

For the engine rows a mock runner stood in for the real one: the host's runner service already owns
port 8700, so the stub answered `GET /v1/providers` on 8710 with
`{"providers": [], "engines": ["cli", "codex", "hermes"]}`, and the dashboard was started with
`DASHBOARD_RUNNER_URL=http://127.0.0.1:8710` and `DASHBOARD_RUNNER_API_KEY=qa-made-up-placeholder`
(a made-up value, no real key). A second stub on 8711 answered `{"providers": []}` with no `engines`
key, and a second dashboard on 8766 pointed at it, to reach the save-path 503. Each dashboard's
throwaway secrets file (`CLAUDE_RUNNER_SECRETS_FILE`) has to be mode 0600: `provider_secrets.py:114-115`
raises `secrets file mode is wider than 0600`, and the first attempt with a 0644 file returned 500 on
every provider call.

| criterion | status | the run that showed it |
| --- | --- | --- |
| C1 the `opencodestrata` row is offered while the flag is on | API VERIFIED, page NOT RUN | `curl -s http://127.0.0.1:8765/api/board/providers/templates` → `11 ['openrouter', 'deepseek', 'mistral', 'together', 'groq', 'ollama', 'vllm', 'llamacpp', 'opencode', 'opencodestrata', 'azure-openai']`; the chip build from that answer is pinned by `node --test tests/board_providers_form.test.js` (`# tests 22 / # pass 22 / # fail 0`) |
| C2 no OpenCode row while the flag is off | API VERIFIED, page NOT RUN | `PUT /api/board/features` with the dashboard header and body `{"features_json":"{\"opencode_engine\": {\"enabled\": false}}"}` → HTTP 200, then `GET /api/board/providers/templates` → `9 ['openrouter', 'deepseek', 'mistral', 'together', 'groq', 'ollama', 'vllm', 'llamacpp', 'azure-openai']` (no `opencode`, no `opencodestrata`) |
| C3 the flag-off reason is not page text | NOT RUN | the browser never started; the reason string `OPENCODE_ENGINE_DISABLED` is not in `src/ahawr_runner/provider_registry.py` any more (grep finds it only in `tests/test_provider_registry.py:29,352-353`), so the cited `provider_registry.py:49-51` anchor does not exist; the save path that could have shown it is `_without_engine`, `board_providers_api.py:565-586` |
| C4 the strata hint text and the cli panel | NOT RUN (browser), pinned by code | `node --test tests/board_providers_form.test.js` tests 5, 7, 8 at `tests/board_providers_form.test.js:332`, `:389`, `:422` (`the opencode template row shows its label and hint through L`, `opencode: with the row listed, the label of L is rendered`, `opencodestrata: the hint and the model-format text come from L`); the strings are served by the page bundle: `curl -s http://127.0.0.1:8765/static/board_i18n.js` contains `The cli engine runs the command of the engine itself` and `opencode_engine feature flag is off by default` |
| cli spec fields of the opencode row | NOT RUN (browser) | `provider-cli-fields.yaml` cannot execute (no playwright/yaml); the shape of the built spec is pinned by `board_providers_form.test.js:630` (`the cli spec block is rendered only for the engine cli`), `:650` (`the block the form builds is the flat spec validate_cli_spec reads`), `:730` (`a cli save sends the whole spec built from the block`), and by `tests/test_board_providers_api.py`, which currently reports 6 failures in the working tree |
| engine select built from the answer, no hand-list | NOT RUN (blocked) | the select was never populated in a live page: the substitute dashboard answered no engine list, because `runner_engines` is not declared in `src/ahawr_runner/features_defaults.json` and `PUT /api/board/features` with `{"features_json":"{\"runner_engines\":{\"enabled\":true}}"}` → HTTP 400 `features_json: unknown feature "runner_engines"` (`features_config.py:112`), so `_engines_flag_on` (`board_providers_api.py:475-482`, shortcut comment at `:478-479`: an undeclared flag stays off) returns `False` and `GET /api/board/providers` answers `{"providers": [...]}` only (the run printed `engines present: False keys: ['providers']`). The building of the select is pinned, not observed, by `tests/test_board_providers_api.py:365` (`get.answer = (200, {"providers": [], "engines": []})`) and `:421` (the same answer after the 503 of the unreachable runner), and by `tests/board_providers_form.test.js:452` (`the engine options follow the engine list of the provider answer`) and `:487` (`the engine set by a template is read back through select.options`) |
| runner-unavailable note in the select | NOT RUN (browser) | the 503 path is not reachable in the QA stack (blocker note in `provider-runner-unavailable.yaml:9-22`); pinned by `board_providers_form.test.js:531` and `:547` (`the runner-unavailable engine list shows the loading reason, not an empty select`, `a template engine applied while the list did not load keeps the loading reason`) |
| runner unreachable at save | VERIFIED (substitute, server side) | a stub answering `GET /v1/providers` with `{"providers": []}` (no `engines` key) on port 8711 → `POST /api/board/providers` with `"engine":"madeup-engine"` → HTTP 503 `{"status":"failed","error":{"code":"unavailable","message":"runner engines: the runner answered no engines list"}}` (`board_providers_api.py:518`, `_save_engines` at `:549-562` fetches fresh and is not flag-gated). This is the fetch branch, not the unknown-engine branch. |
| unknown engine refused at save | VERIFIED (substitute, server side) | the mock runner on port 8710 answered `GET /v1/providers` → `{"providers": [], "engines": ["cli", "codex", "hermes"]}`; the dashboard was started with `DASHBOARD_RUNNER_URL=http://127.0.0.1:8710` and `DASHBOARD_RUNNER_API_KEY=qa-made-up-placeholder` (`dashboard.py:120-121`); `POST /api/board/providers` with `"engine":"madeup-engine"` → HTTP 400 `engine 'madeup-engine' is not registered; registered engines: cli, codex, hermes` (`board_providers_api.py:582-585`); the same `POST` with `"engine":"cli","api_type":"openai-chat","base_url":"http://127.0.0.1:8710/v1"` → HTTP 200, the row `qa-t019-cli` was written (`"version":"2026-11-24T09:34:41.846804+00:00"`, `"key_state":{"has_key":false}`), `GET /api/board/providers` then lists `['qa-cloud', 'qa-t019-cli']`, and repeating the same `POST` → HTTP 409 `provider 'qa-t019-cli' already exists`. Note: `_without_engine` (`:565-586`) validates the engine and drops it — the provider row has no engine column — so the written row carries no `engine` field. |
| key write-only, raw key never shown | API VERIFIED, page NOT RUN | `PUT /api/board/providers/qa-cloud/key` with `{"key":"sk-qa-marker-5c1e9a7d2b40"}` → HTTP 200 `{"key_state":{"has_key":true,"set_at":"2026-11-24T09:34:42+00:00"}}`; `GET /api/board/providers` then `raw marker in answer: False` |
| version-conflict reload | API VERIFIED, page NOT RUN | `PUT /api/board/providers/qa-cloud` with `{"label":"edited","expected_version":"2020-01-01T00:00:00+00:00"}` → HTTP 409 `provider 'qa-cloud': expected version 2020-01-01T00:00:00+00:00, got 2026-11-24T09:34:41.249408+00:00` |
| mutations need `X-AHAWR-Dashboard: 1` | VERIFIED | `POST /api/board/providers` without the header → HTTP 403 `{"error":"missing X-AHAWR-Dashboard header"}` |
| srcstate OpenCode spans | NOT RUN (browser) | `node --test tests/board_srcstate_opencode.test.js` → `# tests 7 / # pass 7 / # fail 0`, `tests/dashboard_srcstate_opencode.test.js` → `# tests 7 / # pass 7 / # fail 0`, `tests/board_providers_view.test.js` → `# tests 1 / # pass 1 / # fail 0` |

No production step was performed by this run: the runner image was not built or recreated
(`POST /v1/host-actions` never called), no container was restarted, no host/queue cutover was
done, no `opencodestrata` provider row was created in the production providers table, the STRATA
key reference was not staged, the prerequisite `opencode run --model provider/model` bare run was
not executed, and the reference screenshot of this contract was not captured. Mission rules 20
and 22 live in the n8n mission row (a container input this Worker cannot read), so their exact
wording is unverified here; the operator steps of `docs/opencode-engine.md:13-35` and
`:67-108` remain open actions.

Two more open operator actions that this run could not perform:

- declare `runner_engines` in `src/ahawr_runner/features_defaults.json` (it is absent there, and
  `board_providers_api.py:480-481` returns `False` for an undeclared flag). Until it is declared,
  `GET /api/board/providers` answers only `{"providers": [...]}` and the Engine select of the
  provider form has no engine list to build from — in the QA stack and in production alike.
- the off-by-default of this flag contradicts its own pin, and this run did not fix it:
  `features_defaults.json:41-43` ships `"opencode_engine": {"enabled": true}`, while
  `docs/opencode-engine.md:110` says "The flag stays OFF by default." and
  `tests/test_features_config.py:428-432` asserts `{"enabled": False}`.
  `python -m pytest tests/test_features_config.py -q --no-cov` reports 14 `FAILED` lines in the
  working tree, one of them `test_opencode_engine_flag_is_declared_off_by_default`. The substitute
  dashboard therefore had the OpenCode rows on from the defaults, and C2's off state was reached
  only by the explicit `PUT` quoted above; the operator must decide which of the two is intended.
- the runner API key stays server-side and is never surfaced by the UI: `grep runner_api_key` in
  `board_providers_form.js`, `board_providers_view.js`, `board_providers.js` and `dashboard.html`
  returns 0 matches in each file; only `RunnerSource` (`dashboard.py:193`) holds it, so the
  dashboard's own key (`DASHBOARD_RUNNER_API_KEY`, `dashboard.py:121`) must be set in the running
  container, not in the board data.
