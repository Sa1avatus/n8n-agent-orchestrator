# Board: the runner-owned engine registry in the provider screen

> Blocker in one line: the reference image `runner-engines-reference.png` named below does not exist yet, and it is the only open blocker of this contract — the capture command `QA_STACK_MODE=inprocess python -m ahawr_runner.qa capture --contract runner-owned-engine-registry` printed `qa: screen 1 (Providers page: the Engine select of the provider form): reference image runner-engines-reference.png not found` and stopped there (`_capture` validates the contract before opening a browser, `qa.py:353-356`), so no png was produced here: chromium needs the qa extra, and `python -c "import playwright"` in this environment prints `ModuleNotFoundError: No module named 'playwright'` (`_capture_screens`, `qa.py:371-375`, raises the `PLAYWRIGHT_HINT` of `qa_runner.py:92-94`). Every item below is pinned by the quoted code line.

## Providers page: the Engine select of the provider form
- Open: route /static/board.html#board/providers, viewport 1280x800
- Layout: the heading "Providers" with a "Back to missions" button
  (`board_providers_view.js:289-292`); on the left the provider rows, with an empty fixture the
  line "No providers yet." (`board_providers_view.js:243`); on the right the template chips under
  "From a template" and the "Blank provider" button (`board_providers_view.js:247-253`); the form
  is the labelled fields Name, Label, API type, Engine, Base URL, Enabled, Notes with the buttons
  Save and Close (`board_providers_form.js:686-698`); directly under the Engine select an empty
  paragraph of class `bad bvprov-engine-note` (`board_providers_form.js:632, 692`).
- Reference image: runner-engines-reference.png
- C1: the engine list is read from the providers answer and never from a hand-list:
  `list_providers` emits the `engines` key only through `_runner_engines`
  (`board_providers_api.py:625-633`), which fetches `GET /v1/providers` of the runner
  (`_fetch_runner_engines`, `board_providers_api.py:497-538`) and caches it for
  `ENGINES_CACHE_TTL_SECONDS = 10` (`board_providers_api.py:75, 541-558`); the view puts that list
  into the form (`board_providers_view.js:64`, copied to the form at :178) and `engineSelect` builds
  one `<option>` per name (`board_providers_form.js:131-139`). The names of `BUILTIN_ADAPTERS`
  (claude, hermes, codex, cli, `engine_builtins.py:22-26`) are the list this replaces and are never
  rendered as options.
  Scenario: `qa/scenarios/runner-owned-engine-registry-engine-select-list.yaml`.
- C2: the blank provider form carries the Engine select with no options and no note text: with the
  flag undeclared `_engines_flag_on` keeps it off (`board_providers_api.py:487-494`,
  `RUNNER_ENGINES_FLAG "runner_engines"` at :73), the answer has no `engines` key
  (`board_providers_api.py:631-632`), `enginesNotLoaded` is false so the note paragraph is empty
  (`board_providers_form.js:631-639`), and the cli spec block is hidden for an engine that is not
  cli (`hidden: engine !== BoardProviders.CLI_ENGINE`, `board_providers_form.js:207`). Scenario:
  `qa/scenarios/runner-owned-engine-registry-open-provider-screen.yaml`.
- C3: applying a template takes the engine from the runner list before setting it:
  `applyTemplate` checks the option against `ui.engines` and writes the compatibility note instead
  of selecting it (`board_providers_form.js:569-593`, the guard at :584-585). The opencode row names
  `engine: "cli"` (`provider_templates.json:59-74`, the key at :63) and is offered only while the
  `opencode_engine` flag is on (`provider_registry.py:62-68`, read at
  `board_providers_api.py:648-651`); `openrouter` carries no engine key
  (`provider_templates.json:2-8`). Scenario:
  `qa/scenarios/runner-owned-engine-registry-template-apply.yaml`.
- C4: the engine never survives the save: `_without_engine` validates it against the registry and
  returns the fields without it (`board_providers_api.py:596-616`), because the providers row has
  no engine column (`board.py:643` `_PROVIDER_FIELDS`); an empty engine skips the registry check
  (`board_providers_api.py:609`). The saved notice is "Provider {name} saved."
  (`prov.form.saved`, `board_i18n_en.json:56`) and the reopened form is headed "Provider {name}"
  (`prov.form.edit`, `board_i18n_en.json:56`). Scenario:
  `qa/scenarios/runner-owned-engine-registry-save-and-reopen.yaml`.
- C5: when the runner does not answer, `GET /api/board/providers` is a 503 with the board's error
  envelope plus the stable field `engine_registry_error` and code `engine_registry_unavailable`
  (`ENGINE_REGISTRY_ERROR_FIELD` at `board_providers_api.py:82`, `ENGINE_REGISTRY_ERROR_CODE` at :84,
  the handler `_on_engine_registry_error` at :577-593), and the form next to the Engine select shows
  `prov.engine.load_error` — "The engine list did not load: {reason}. The engine of the row stays;
  the save is refused until the runner answers." (`board_i18n_en.json:56`,
  `board_providers_form.js:633-637`), so an empty select is never read as "no engines exist"
  (`board_providers_form.js:13-15`).
  Blocker: the QA stack cannot produce that 503 in the browser: `runner_engines` is absent from
  `features_defaults.json` and `features_config.py:111-112` rejects an unknown feature, and
  `qa_stack.py` starts only the dashboard (`_spawn_dashboard`, `qa_stack.py:334-357`) with no runner
  service, so the flag can never be switched on. Scenario
  `qa/scenarios/runner-owned-engine-registry-runner-unavailable.yaml` pins the reachable side (the
  empty select and the silent note); the envelope itself is pinned by
  `tests/test_board_providers_api.py:306-326` and the note text by
  `tests/board_providers_form.test.js:541-556` ("the runner-unavailable engine list shows the loading reason, not an empty select").
- C6: a save with an engine the registry does not have is refused before any write with a 400 that
  names the registered engines: `_without_engine` raises `UnknownEngineError` with
  "engine {name} is not registered; registered engines: {list}" (`board_providers_api.py:613-617`),
  and `UnknownEngineError` is imported from `engine_contract.py` (`board_providers_api.py:28`).
  Blocker: unreachable in the QA stack for the same reason as C5; pinned by
  `tests/test_board_providers_api.py:584-596` and `:739-754`, and the refusal path is documented in
  `qa/scenarios/provider-unknown-engine.yaml:14-18`. The part-1 scenario that exercises the save
  path is `qa/scenarios/runner-owned-engine-registry-save-and-reopen.yaml`, which saves with an
  empty engine and so skips the registry check (`board_providers_api.py:609`).
