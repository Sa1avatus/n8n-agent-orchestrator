# OpenCode CLI engine — dispatch, gates, config, rebuild

Operator view of the OpenCode engine added by T011–T020: how a run reaches the
`opencode` binary, the two feature gates that control it, the provider-record
reuse decision, the per-run config lifecycle, the build pin and the rollback.
The CLI contract itself (argv, flags, fixture recordings) lives in
`docs/opencode-engine.md`; this file is the dispatch and ops path.

## The dispatch path

OpenCode rides the generic `cli` engine; it has no engine identity of its own.

- `create_app` registers the built-in adapters at start-up through
  `register_builtin_engines` (`engine_builtins.py:38`); the `cli` adapter is
  registered only while `cli_engine_enabled` is on (`engine_builtins.py:23-28`,
  gate check at `engine_builtins.py:51`).
- A provider row whose template is `opencode` or `opencodestrata` resolves to
  the engine name `cli` (`provider_registry.py:36-42`, `_CLI_TEMPLATE_NAMES`).
- `RunManager._run_engine` (`runs.py:431`) resolves the engine of a run: it
  calls `require_registered_engine` (`engine_contract.py:82`) and then
  `engine_for(CLI_ENGINE_NAME, settings)` (`runs.py:459`). A row naming an
  engine the registry has no adapter for is refused with the engine name and
  the list of registered engines; a closed CLI gate is refused with the flag
  that closed it (`runs.py:468`). There is no silent re-bind to `claude`.
- The session is bound with `CliEngine.bind` (`cli_engine.py:127`,
  `runs.py:507`) and executed by `engine_for(CLI_ENGINE_NAME, settings).execute`
  (`cli_engine.py:145`, `runs.py:660`). Output is JSONL, mapped by the mapper
  registered as `"opencode"` and its alias `"opencode_events"`
  (`engine_builtins.py:33-36`, mapping function `opencode_events.map_event`).
- Stop uses `CliEngine.cancel` (`cli_engine.py:275`): SIGTERM to the child
  group, then the spec's `stop_grace_seconds` (`provider_templates.json:68-69`),
  with exit code `143` read as cancelled (`provider_templates.json:70`).

## The two gates and their truth table

`cli_engine_enabled` and `opencode_engine` ship OFF
(`features_defaults.json:38-43`, pinned by
`tests/board_features.test.js:135-146`). The gate pair is read by
`engine_gate_flags`, `cli_gate_open` and `opencode_gate_open`
(`cli_engine_spec.py:54,68,73`), and a run or a save that names OpenCode calls
`require_engine_gate` (`cli_engine_spec.py:78`, called at
`cli_engine_spec.py:121`); the refusal is `CliEngineDisabledError` naming the
flag that closed (`cli_engine_spec.py:47`).

| `cli_engine_enabled` | `opencode_engine` | What happens | Pinned by |
|---|---|---|---|
| on | on | `cli` adapter registered, `opencode`/`opencodestrata` templates offered, the gate passes, the run executes | `test_api_providers.py:349-350` (both gates on), `test_config.py:133` |
| on | off | `cli` adapter registered, the OpenCode templates are not offered (`provider_registry.py:74-78`), `require_engine_gate` raises `CliEngineDisabledError` naming `opencode_engine`, the engine answer of `GET /v1/providers` holds no OpenCode names (`api.py:_offerable_engines`), the board srcstate answers `engine_disabled` (`dashboard.py:741,775`) | `test_api_providers.py:335-360`, fixture `(True, False)`; `test_the_engine_list_holds_the_opencode_names_only_while_its_gate_is_open` |
| off | on | `cli` adapter never registered (`engine_builtins.py:51`), `engine_for` raises `UnknownEngineError` naming the engine and the registered engines (`engine_contract.py:82-97`), never a `claude` fallback | `test_api_providers.py:263` fixture `(False, True)`, `test_engine_contract.py:190,232` |
| off | off | nothing registered, nothing offered: the same refusals apply | `test_config.py:123`, `test_engine_contract.py:232-247` |

The fixture asserts one thing beyond the table: the OpenCode row always resolves
to the `cli` engine identity (`profile.engine == CLI_ENGINE_NAME`,
`test_api_providers.py:348`), only the gate call differs.

## Provider record reuse

Decision: reuse the existing `OPENCODE` and `OPENCODESTRATA` provider rows — no
new record, no new column (the engine name is validated then dropped at the
store boundary, `notes-08` of the mission report).

- **Endpoint, LiteLLM vs Strata.** `route: "litellm"` names only the translator
  class for the `openai-chat` api type (`provider_api_types.py:146 route_for`),
  not a URL. The concrete endpoint is what the operator writes into the row's
  `base_url` through the settings save; the template rows keep
  `base_url: ""` with `base_url_from: provider.base_url`
  (`provider_templates.json:59-61,79-81`) so no URL ships in the template: the
  `opencode` row is meant for a LiteLLM-style proxy, the `opencodestrata` row
  for the local Strata gateway the `HERMESSTRATA` provider reaches.
- **Auth scheme.** OpenAI-compatible: the child gets `OPENAI_BASE_URL` and
  `OPENAI_API_KEY` (`provider_templates.json:74,94`), filled from the run's
  provider profile. `CliEngine._child_env` (`cli_engine.py:369`) refuses to
  spawn a child whose profile carries no base URL or no key. The per-run
  `opencode.json` names only the variable holding the key, never its value
  (`opencode_config.py:55-63`).
- **Provider id.** The provider part of the model string `provider/model`
  (`roles_config.py:12 MODEL_SEPARATOR`): it is the key of the provider block in
  the run config and it comes from the operator's bare `opencode run`, see
  `docs/opencode-engine.md` step 4 and the `prov.opencode.model_format` hint.
- **Model id format.** `--model` takes `provider/model`, filled from the argv
  placeholder `{model}` (`provider_templates.json:64`), pinned by the recorded
  flags for opencode 1.19.6 (`tests/fixtures/opencode/flags.txt`).

## Per-run isolated config

Each CLI run of a row that names OpenCode gets its own config directory, never
the shared `~/.config/opencode` (`opencode_config.py`):

- `config_dir_for_run` builds it under the temp root
  `ahawr-opencode-config/<run_id>/` (`opencode_config.py:20,31`, run id checked
  path-safe).
- `build_opencode_config` writes `opencode.json` with mode 0600 containing the
  model, the provider `baseURL` and the env-var **name** of the key
  (`opencode_config.py:38-74`).
- `CliEngine._run_config_dir` (`cli_engine.py:424`) creates it for the run and
  `_spawn` points the child at it with `OPENCODE_CONFIG`
  (`cli_engine.py:515,533`).
- The logged command is redacted (`_redacted_command`, `cli_engine.py:443`).
- `cleanup_opencode_config` removes the directory on every exit path — success,
  failure, cancellation, timeout — and is safe to call twice
  (`opencode_config.py:77-81`); concurrency and failure paths are pinned by
  `test_cli_engine.py:1402-1532`.

## Rebuild pin and rollback

The binary is pinned at `OPENCODE_VERSION="1.19.6"`
(`ahawr-runner/Dockerfile:20`), installed only when the arg is non-empty
(`ahawr-runner/Dockerfile:38`). The build and the container recreation go
through the host-action flow, never a Docker command run by a Worker:

1. Submit the rebuild/recreate with `POST /v1/host-actions`
   (`api.py:723`) as `{action, service, reason}`; the whitelist tiers it which
   service and tier may run (`docs/opencode-engine.md` steps 1-2).
2. Read the outcome later with `GET /v1/host-actions/<action_id>`
   (`api.py:744`); the task does not wait for the operator.
3. Rollback A (no rebuild needed): turn `opencode_engine` or `cli_engine_enabled`
   off in the feature save — the adapter is not registered, the templates
   disappear, and behaviour is byte-for-byte the pre-OpenCode behaviour.
4. Rollback B (remove the binary): rebuild with `OPENCODE_VERSION=""` through
   the host-action flow and recreate again; the install line is skipped, and the
   srcstate probe `opencode_source_status` (`dashboard.py:775`) answers
   `not_installed` instead of `ok`.
