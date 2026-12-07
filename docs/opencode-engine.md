# OpenCode engine: design and mapping (first draft)

First draft of the design for task T007 of `ahawr-engine-opencode`. The operator steps (the rebuild of
the image, the smoke run, the live check, the comparison against the Claude engine, the rollback) are
the sections at the end of this document. Line references are `ahawr-runner/src/ahawr_runner/<file>:<line>`,
as in `docs/engine-contract.md`.

Evidence used: the recorded survey and requirements of the mission
(`data-tables/ops/create_engine_missions.py:71-98`), the contract as it now stands
(`docs/engine-contract.md`, `engine_contract.py`, `engine_builtins.py`), and the event format
(`docs/run-event-format.md`, `events.py`). The recorded OpenCode output fixtures named by the mission
(`ahawr-runner/tests/fixtures/opencode/`) are **not on the host** (see "Evidence still needed"), so
every exit code and event kind below is marked pinned or pending. Two other routes were checked and
returned nothing usable: the runner board API answers on the port the scripts in `data-tables/ops/`
call, but the board stores the objective, the status and the review reason of each task, not run
output; and `grep -ac "opencode run"` on each of the five
`data/pg-backups/*ahawr-engine-opencode*.dump` files returns `0`.

## Design

OpenCode 2.2.6 is the closest match to the runner's run contract: `opencode run` is non-interactive,
SIGTERM cancels the session and exits 143, `-w <name>` runs in a new git worktree, `--archived` hides
scripted sessions, MCP supports `pool: true`, and any OpenAI-compatible provider works, so the local
Strata model is reachable through provider config
(`create_engine_missions.py:71-74`).

The contract exists and no engine is registered yet: the `Engine` Protocol is `engine_contract.py:23-51`,
the registry is `engine_contract.py:65-91` (`register_engine`, `engine_for`, `registered_engine_names`),
and `BUILTIN_ADAPTERS` is still an empty list (`engine_builtins.py:15`). One drift to fix before coding:
`docs/engine-contract.md:19,128` names the registry module `engine_registry.py`, while the functions
actually live in `engine_contract.py`; the OpenCode adapter goes into `engine_builtins.py:15`, not a new
file. The mission's generic `cli` engine is the home for non-interactive clients: an argv template with
`{model}`, `{prompt_file}`, `{cwd}`, `{session}`, a
prompt-pass mode, a resume flag, a stop signal with grace seconds, an exit-code-to-class table, and
an output mode `text` or `jsonl` with a named mapper (`create_engine_missions.py:54-60`). The flag
`cli_engine_enabled` is already in the feature defaults (`features_defaults.json:38`).

Who owns what, once OpenCode runs:

| part of the run path | owner | why |
|---|---|---|
| argv, cwd, prompt pass, resume flag | the generic `cli` engine | declarative spec fields, no OpenCode logic |
| stop signal and grace seconds | the generic `cli` engine | one signal, one wait; the manager already terminates processes (`docs/engine-contract.md:79-82`) |
| exit code → failure class | the generic `cli` engine, reading the provider's table | the table is data in the provider spec, not code |
| event mapping | `opencode_events.py` | OpenCode's own output shape, not generic JSONL |
| worktree guard | the engine module (or the spec plus one guard) | the rule depends on resume state, see "Worktree" |
| session id capture and write-back | `bind` of the engine | `bind(session_id, cwd, role, fresh) -> (session_id, resume, created)` (`engine_contract.py:26-28`) |

A dedicated module is needed, not only the generic spec, because three gaps are not expressible in
the declarative fields:

1. **the mapper is engine-specific.** `text` mode yields one final message, `jsonl` mode yields the
   OpenCode event stream; the generic spec names a mapper but cannot describe its entries. The mapper
   ships as `opencode_events.py`, following `codex_events.py` ("lines that are not JSON, and event or
   item types that are not mapped, are logged and skipped; they never raise", `codex_events.py:5-6`).
2. **the worktree rule is conditional on resume.** The spec has no field meaning "pass this flag only
   when the run is not resuming".
3. **the session id comes from the output.** The runner must capture the OpenCode session id from the
   stream and write it back through the store, as codex does (`codex_run.py:230-231` cited by
   `docs/engine-contract.md:42-43`).

Decision: `register_engine("opencode", ...)` adds one entry to `BUILTIN_ADAPTERS`; `runs.py` gains no
branch (`docs/engine-contract.md:139`). The name is `opencode`, the stored field stays
`provider.engine`, and `enabled()` returns the `opencode_engine` flag (see "Feature flag").

## Provider template

The template lands in `ahawr-runner/src/ahawr_runner/provider_templates.json`, whose entries today carry
`name`, `base_url`, `api_type`, `hint`, `verified` and no engine or cli-spec field at all
(`provider_templates.json:2-8`). The fields below are the additions that entry needs, named per
`docs/naming.md` (snake_case for JSON fields, units in the name) and named as the mission states them,
because the cli engine that reads them does not exist yet (see "Evidence still needed").

| field | value in the template | source |
|---|---|---|
| `engine` | `cli` while the gaps are unproven, `opencode` once `engine_opencode.py` lands | `create_engine_missions.py:83` |
| `argv` | `["opencode", "run", "--model", "{model}", "{prompt_file}"]` plus the mode flag; `{cwd}` is the run's working directory, `{session}` the stored session id | flags named by the survey: `opencode run`, `-w`, `--archived`, `--continue`, `--session` (`create_engine_missions.py:71-92`) |
| `prompt_pass` | `file` (the prompt is written to `{prompt_file}`); `stdin` as the fallback if the CLI does not read a file | pending `run_text.txt` |
| `resume_flag` | `--session {session}` for a captured id, `--continue` for the latest session | `create_engine_missions.py:92` |
| `stop_signal` | `SIGTERM` | `create_engine_missions.py:71` |
| `stop_grace_seconds` | one named integer, not a bare number; the value is set from the fixture of the cancelled run | pending `run_cancelled.txt` |
| `exit_codes` | the table in "Failure classes" | pinned: 0, 143; pending: the rest |
| `output_mode` | `jsonl` when the JSON flag exists, else `text` | the flag itself is pending `flags.txt` |
| `mapper` | `opencode_events` | `create_engine_missions.py:88` |
| `worktree_allowed` | `false` by default in the template; a Worker run may ask for it only when the spec says so | `create_engine_missions.py:91-92` |
| `model_format` | the provider's `provider:model` string passed as `{model}` | provider config |

The model/provider mapping: OpenCode reads its providers from its own config, and any
OpenAI-compatible endpoint works, so the runner passes the base URL and the key from the runner's
provider profile - `provider.base_url` and `provider.api_key` of the stored profile - and never a
literal address in the template or in this document (`create_engine_missions.py:86-87`). A template
line looks like:

```json
{"engine": "cli", "base_url_from": "provider.base_url", "model": "{model}", "worktree_allowed": false}
```

`provider_templates.json` ships two OpenCode rows: `opencode` (the CLI itself) and
`opencodestrata` (the same cli spec aimed at the local Strata gateway the HERMESSTRATA provider
reaches); the `opencode_engine` flag hides both while it is off
(`ahawr-runner/src/ahawr_runner/provider_registry.py:94-102`). Neither row carries an address.

**OPENCODESTRATA is an operator step, not a code entry** (T013): the runner's provider list is the
env blocks plus the providers table (`provider_registry.py:1-4`), and an env block cannot name
engine `cli` - `config.py:201` `ENGINES = ("claude", "codex", "dsh")` and `config.py:375-382`
refuse every other engine name, while the providers row has no engine or spec column
(`board.py:643-647`). A run of that provider resolves its spec from the template row of the same
name (`cli_engine.py:285-295`), so the template above is the whole spec: the operator only has to
create the row. On the dashboard service (`127.0.0.1:8701`, `docker-compose.yml:428`), where the
routes of `board_providers_api.py:499` are mounted (`dashboard.py:47`, `:294`):

1. Apply the `opencodestrata` template. The panel offers it only while `opencode_engine` is on
   (`provider_registry.py:94-102`). The stored name is lowercase (`board_providers_api.py:45`),
   which resolves to the key `OPENCODESTRATA` (`config.py:324-326`).
2. `api_type` and `base_url` are required (`board_providers_api.py:190`): give the same gateway the
   STRATA/HERMESSTRATA profile already points at, the value of `AHAWR_HERMESSTRATA_BASE_URL`
   (`docker-compose.yml:203`). Neither the template nor this document names an address.
3. Add the model quoted from the live STRATA row of `GET /v1/providers`, `qwen3.8-flash-next-q2_0`
   (`POST /api/board/providers/<name>/models`, `board_providers_api.py:640`).
4. Set the key in the panel's key field (`PUT /api/board/providers/<name>/key`,
   `board_providers_api.py:580`): the same reference STRATA holds, `AHAWR_STRATA_API_KEY`
   (`docker-compose.yml:204`, `:212`). The value is never printed here, in a fixture, or in a report.
5. Engine `cli` is checked and dropped (`board_providers_api.py:147-171`); while
   `cli_engine_enabled` is off a row naming `cli` is refused (`provider_registry.py:105-128`).

The same step as one call, the panel's own route:

```
curl -s -X POST http://127.0.0.1:8701/api/board/providers \
  -H 'Content-Type: application/json' -H 'X-AHAWR-Dashboard: 1' \
  -d '{"name": "opencodestrata", "api_type": "openai-chat", "base_url": "the AHAWR_HERMESSTRATA_BASE_URL value"}'
```

Check after it: `GET http://127.0.0.1:8700/v1/providers` lists `opencodestrata` with the model above.
Before the row exists it lists only the env blocks (`CODEXSUB, LOCAL, HERMESSTRATA, CODEXLOCAL,
ANTHROPIC, LLAMACPP, OPENROUTER, STRATA`).

The image side is one build argument, `OPENCODE_VERSION`, empty by default so the default image is
unchanged (`create_engine_missions.py:93-94`); the install step is written here and executed by the
operator in T026.

## Base URL, model and API key: the mechanism (T006 decision)

**One mechanism, (b): a field in the cli spec.** `cli_engine_spec.py` types and validates it,
`cli_engine.py` applies it when it spawns the child. No new module, no second engine name. The
field is `env_vars`: the names of the environment variables the child must receive, taken from the
run's provider profile. The gate is the engine's own flag, `cli_engine_enabled` (`cli_engine.py:81-84`);
no new flag is needed, because with the flag off the adapter is never registered and `_spawn` is
never reached.

Every option was weighed against the code, not against the design notes:

**(a) rejected — the generic cli passes no provider env.** `_spawn` names no environment at all
(`cli_engine.py:349-370`, the spawn call at `:356-364`):

```python
    proc = await asyncio.create_subprocess_exec(
        *manager._limited(argv),
        cwd=cwd or None,
        stdin=stdin,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=STREAM_LIMIT_BYTES,
    )
```

There is no `env=`, so the child inherits the runner's own environment. The provider key is not in
that environment under a name a CLI reads: it arrives as `CLAUDE_RUNNER_PROVIDER_<NAME>__OPENAI_API_KEY`
and is stored as `env={k: v for k, v in block.items() if k not in PROVIDER_RUNNER_KEYS}`
(`config.py:505`). The Claude path shows what has to happen before any CLI runs,
`claude_cli.py:251`: `env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_RUNNER_")}`.
The cli engine does none of this, so what (a) actually passes is the runner env: the key under a name
OpenCode ignores, plus `CLAUDE_RUNNER_*` visible to the CLI's shell tools.

**(b) chosen — argv cannot carry it, so the spec must.** `cli_engine_spec.py:25` is
`ALLOWED_PLACEHOLDERS = frozenset({"model", "prompt_file", "cwd", "session"})` and `cli_engine.py:337`
fills `values = {"model": model, "cwd": cwd, "session": session, "prompt_file": prompt_file}`: the model
already reaches the child through `{model}` (`provider_templates.json:64`, `"--model", "{model}"`), the
base URL and the key have only the environment left. `CliSpec` (`cli_engine_spec.py:39-50`) has no env
field, and `docs/engine-contract.md:99-101` states "`cli_engine_spec.py` is the one place where the spec
is typed and validated", so the field and its limits belong there, not in the engine.

**(c) rejected — a dedicated adapter duplicates the engine that already runs it.**
`engine_builtins.py:22-27` registers `("claude", ClaudeEngine), ("hermes", HermesEngine),
("codex", CodexEngine), ("cli", CliEngine)`, and the OpenCode-specific part is already hooked into the
generic engine: `engine_builtins.py:34-35` `JSONL_MAPPERS[OPENCODE_MAPPER_NAME] = map_event`.
`docs/engine-contract.md:74-76`: "A plain CLI client needs no module at all: the `cli` engine runs any
binary whose spec is a provider template row". The saved row is asserted to be the cli engine today
(`ahawr-runner/tests/test_provider_registry.py:554-555`): `assert rows["opencode"]["engine"] == "cli"`
and `assert resolve_engine(rows["opencode"]["engine"], opencode_engine_enabled=True) == "cli"`. An
`opencode_cli.py` would re-implement the spawn, the stream and the stop that `cli_engine.py` owns and
would rename the stored `provider.engine` for a name that changes no behaviour.

### The environment variables, named per docs/naming.md

`docs/naming.md:21`: "Environment variable | `UPPER_SNAKE`, prefix per component". The variables that
name the child's environment are the CLI's own names (they must match what the client reads, so they
carry no runner prefix); runner-only variables keep the `CLAUDE_RUNNER_` prefix and are stripped.

| variable | where the value comes from | precedent |
|---|---|---|
| `OPENAI_API_KEY` | the provider block key of the run's provider, held in `ProviderProfile.env` (`config.py:505`); the block key is `CLAUDE_RUNNER_PROVIDER_<NAME>__OPENAI_API_KEY` | `DEFAULT_CODEX_API_KEY_VAR = "OPENAI_API_KEY"` (`config.py:204`), used by `codex_cli.py:73-75` |
| `OPENAI_BASE_URL` | the same block mechanism, `CLAUDE_RUNNER_PROVIDER_<NAME>__OPENAI_BASE_URL`; any non-runner key lands in `env` (`docs/provider-block-schema.md:107`) | `ANTHROPIC_BASE_URL` in `CREDENTIAL_VARS` (`config.py:158-163`) |
| `PATH`, `HOME`, `LANG`, `TERM` | the container env, the only base set a child gets | `SHELL_INCLUDE_ONLY = ("PATH", "HOME", "LANG", "TERM")` (`codex_config.py:20`) |
| `CLAUDE_RUNNER_*` | never passed to the child | `claude_cli.py:251` |

No key is added to `PROVIDER_RUNNER_KEYS` (`config.py:180`): (b) reads the profile's `env`, so the block
schema and `config.py` stay untouched. The names are the CLI's own and are pinned on the host, not
assumed: the installed binary answers `opencode --version` = `1.19.6` (the pin `ahawr-runner/Dockerfile:20`
builds), and `opencode run --help` carries **no `--base-url` flag at all** — its whole option list is
`-c, --continue`, `-s, --session`, `-m, --model` ("model to use in the format of provider/model"),
`--format` (`choices: "default", "json"`), `-f, --file`, `-p, --password`. The endpoint can therefore
reach the child only through the environment. `strings` of the same binary carries `OPENAI_API_KEY`,
`OPENAI_BASE_URL` and `OPENCODE_CONFIG_CONTENT`: the first two are the pair (b) passes;
`OPENCODE_CONFIG_CONTENT` (OpenCode's own provider config) stays outside the mechanism until a fixture
shows it is needed. The stored row already says `"OpenCode reads providers from its own config"`
(`provider_templates.json:74`), which is why each name is pinned by the installed binary here and re-checked by a fixture before any
code reads it, and why the row's `{model}` must carry the `provider/model` pair, as the CLI's own help
states (`docs/naming.md:44`).

### The files and functions each later task must change

| file | exact target | change |
|---|---|---|
| `ahawr-runner/src/ahawr_runner/cli_engine_spec.py` | `CliSpec` (`:39-50`), `validate_cli_spec` (`:53-66`), the constants block (`:19-32`) | `env_vars: tuple[str, ...]` plus a `_env_vars` validator; constants `MAX_ENV_VARS = 8` and `ENV_VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")`; an empty tuple is the default, so a row without the field behaves exactly as now |
| `ahawr-runner/src/ahawr_runner/cli_engine.py` | `_spawn` (`:349-370`, the call at `:356`), a new `_child_env(spec, provider)` beside `_spec_for_provider` (`:276-286`), `execute` (`:104`, the `_spawn` call at `:158`) | `create_subprocess_exec(..., env=child_env)`; `child_env` = the four base names (reuse `SHELL_INCLUDE_ONLY`, `codex_config.py:20`) plus every `env_vars` name read from `self._settings.providers[provider_key(provider_name)].env` (`config.py:764`, keyed as at `config.py:503`; `provider_key` is already imported, `cli_engine.py:30`) |
| `ahawr-runner/src/ahawr_runner/provider_api_types.py` | `CLI_SPEC_FIELDS` (`:23-38`), `ProviderTemplate` (`:167-184`) | `"env_vars"` added to both, so `load_templates` (`:204-206`) accepts the row |
| `ahawr-runner/src/ahawr_runner/provider_templates.json` | the `opencode` row (`:58-75`) | `"env_vars": ["OPENAI_API_KEY", "OPENAI_BASE_URL"]`: the names pinned by the survey of the installed binary, re-confirmed by the fixtures when they land |
| `ahawr-runner/src/ahawr_runner/board_providers.js` | `CLI_SPEC_FIELDS` (`:90-110`) | one entry so the form can set the field; `specValue` (`:114-124`) already renders a list as one line per item |
| `ahawr-runner/tests/test_cli_engine_spec.py`, `test_cli_engine.py` | — | a spec test for the field and its limits, and a spawn test that the child env contains the named variables |
| `docs/engine-contract.md` | the cli spec table (`:103-112`) | one row for `env_vars` and its limits |
| `ahawr-runner/src/ahawr_runner/provider_registry.py` | `_profile_from_row` (`:137-143`) | a stored row builds the profile env as `ANTHROPIC_BASE_URL` (`:141`) and `ANTHROPIC_AUTH_TOKEN` (`:143`) only, with the `api_type is not mapped` shortcut at `:138`; the wiring task must land the key and the URL under the names the CLI reads (`OPENAI_API_KEY`, `OPENAI_BASE_URL`), or read them through `manager.provider_profile(name)` (`runs.py:308`) |
| `ahawr-runner/src/ahawr_runner/engine_builtins.py`, `config.py` | — | no change: (b) adds no engine and no provider-block key |

Two gaps the wiring task must close, both read from the code, not assumed:

- `_spec_for_provider` iterates the bundled rows only (`cli_engine.py:280`,
  `for row in load_templates():`), so a provider saved in the database has no cli spec at runtime even
  though the registry validates its row through `spec_of_row` (`cli_engine.py:289`). The wiring task
  names which source the spec comes from: the bundled row, the stored row, or both.
- `base_url_from` (`provider_templates.json:61`) is read only by the srcstate probe
  (`dashboard.py:748-752`); no engine resolves it yet. The task that wires `env_vars` must say whether
  the base URL reaches the child from the provider block (as `OPENAI_BASE_URL`) or from the stored
  provider column, and until then the field is not claimed to work.

## Event mapping

The runner kinds are the ones the dashboard already reads
(`docs/run-event-format.md:79-179`, written by `events.py:78-150` and the `step` entries at
`events.py:256,285`); the mapper turns one raw line into
one or more of those dicts and returns `None` to skip a line (`engine_contract.py:41-42`). Text fields
are clipped to `MAX_TEXT = 20_000` and tool input to `MAX_INPUT = 8_000` (`events.py:24,27`, clipping at
`events.py:34,61-65`).

Each row is a candidate mapping, not a statement about OpenCode output: the right-hand column names the
fixture line that must quote it before the mapper is written, and no row may become code until that line
is read.

| candidate OpenCode output (jsonl mode) | runner entry | fields | which fixture line must confirm it |
|---|---|---|---|
| a message or assistant text block | `kind: "text"` (`docs/run-event-format.md:96-104`) | `text` | a line of `run_json.jsonl`, not yet staged |
| a reasoning block | `kind: "thinking"` (`docs/run-event-format.md:96-104`) | `text` | a line of `run_json.jsonl`, not yet staged |
| a tool call | `kind: "tool_use"` (`docs/run-event-format.md:105-112`) | `id`, `name`, `input` (clipped) | a line of `run_json.jsonl`, not yet staged |
| the result of a tool call | `kind: "tool_result"` (`docs/run-event-format.md:113-120`) | `id`, `is_error`, `text` | a line of `run_json.jsonl`, not yet staged |
| a token/usage record | `kind: "step"` (`docs/run-event-format.md:121-143`) | the usage fields the dashboard reads | a line of `run_json.jsonl`, not yet staged |
| an error or warning line | `kind: "notice"` (`docs/run-event-format.md:240`) | `text` | a line of `run_cancelled.txt` or `run_text.txt`, not yet staged |
| the final answer of the run | `kind: "result"` (`docs/run-event-format.md:165-178`) | the final text and cost, if the fixture carries them | a line of `run_text.txt` or `run_json.jsonl`, not yet staged |
| anything not in the table | skipped, logged, never raised | — | pinned by the mapper rule (`codex_events.py:5-6`) |

`notice` is the kind the runner already writes for unmapped routes (`hermes_events.py:22,136`, documented
at `docs/run-event-format.md:240`) and for unmapped codex items (`codex_events.py:249`); it is reused
here rather than invented.

The kinds and their fields are fixed by the stored schema, not by this doc: `contract_schema.py:64-171`
lists every kind `validate_run_event` accepts (`contract_schema.py:261-274`), and the fields column above
is that schema line by line (`user`/`thinking`/`text` at `:73-75`, `tool_use` at `:76-80`, `tool_result`
at `:81-85`, `step` at `:86-99`, `result` at `:113-123`, `notice` at `:171`). An OpenCode mapper can emit
only these kinds; a kind not in that table would be a change to `contract_schema.py`, outside this task.

`text` mode (no JSON flag): one `text` entry for the final message plus the `result` entry; no tool
entries, so the QA view shows fewer steps than a Claude run of the same task. Which mode the CLI
supports is decided by `flags.txt` once it is staged.

## Failure classes

The four classes are the strings in `engine_events.py:10-13` (`transient`, `permanent`,
`context_overflow`, `other`), named as the single source by `engine_contract.py:5-7,20`; they are not
re-declared in the OpenCode module.

| exit code | class | action | evidence on this host |
|---|---|---|---|
| 0 | none | the run succeeds | no fixture line exists yet; the survey record does not quote it, so it stays the plain success path |
| 143 | not a failure class | the run is marked cancelled, not retried: the manager owns the cancel of a process (`docs/engine-contract.md:79-82`) | SIGTERM cancels and exits 143 (`create_engine_missions.py:71-72`), and the exit-code table is defined as "143 = cancelled, others by the fixtures" (`create_engine_missions.py:85`) |
| every other code | `other` until a fixture names it | the reason text from the run's stderr goes into the failure reason | none: `run_text.txt`, `run_json.jsonl`, `run_resume.txt` are not staged |

The table ships with exactly the two codes above; a third code enters only when a fixture line is quoted
in the mapper test, per the mission rule "others by the fixtures" (`create_engine_missions.py:85`).

The rule for codes the table does not list: `classify_failure` returns `None` when a failed result is
not one of the classes (`engine_contract.py:45-47`), and the cli engine maps an unmapped code to
`other`. Codes are added to the table only when a fixture line shows them, so no code here is guessed.

## Worktree

`-w <name>` runs the session in a new git worktree (`create_engine_missions.py:72`). The engine passes
it only when the provider spec of that run says so (`worktree_allowed` in the template, and a Worker
run may ask for it only if the spec allows it, `create_engine_missions.py:91`).

OpenCode refuses `-w` together with `--continue` or `--session` (`create_engine_missions.py:92`), so
the engine never emits both. When a run resumes a session (`bind` returns `resume=True`), the engine
drops `-w` and logs the drop; a provider spec that asks for a worktree and a resumed session at the
same time is refused at spec validation, at save time, with the reason. The rule is pinned by a test
that reads `run_resume.txt` and asserts that the argv built for a resumed run contains no `-w`.

## Feature flag

> **State on 2026-12-07 (1.5.000):** the flag `opencode_engine` ships ON in `features_defaults.json` on this installation (the operator turned it on to run OpenCode missions); the text below describes the flag as designed, with the flag off. Switch it off on the Features screen or with `{"opencode_engine": {"enabled": false}}` in `features_json`.

`opencode_engine` joins `features_defaults.json` with `"enabled": false`, the same shape as the
existing engine gate entry `cli_engine_enabled` (`features_defaults.json:38`). While the flag is off:

- the `opencode` provider template is not offered in the dashboard provider form;
- a run whose provider says `engine: opencode` is refused with the reason, as the hermes flag refuses
  `ENGINE=hermes` today (`docs/engine-contract.md:154-156`);
- `enabled()` of the engine returns `False`, and the engines already registered behave exactly as
  before - a test pins the unchanged bytes with the flag off (`create_engine_missions.py:97-98`).

While the flag is off the adapter is not appended to `BUILTIN_ADAPTERS`, the way `hermes` is registered
only when `hermes_engine_enabled` is on (`docs/engine-contract.md:138`), so `engine_for("opencode")`
raises `UnknownEngineError` (`engine_contract.py:77-84`), which reaches the provider save path and the
form as a `ValueError` (`engine_contract.py:54-59`).

One gate still lives outside the registry: `ENGINE_VALUES = ("claude", "codex", "hermes")`
(`contract_schema.py:19`) is the accepted list of `provider.engine` in the stored provider block, and the
contract says the registry replaces that list (`docs/engine-contract.md:141-145`). Until that replacement
lands, `opencode` is not an accepted value; the edit belongs to the flag and template tasks, not to this
doc.

## Rebuild

The build argument already exists in the image: `ahawr-runner/Dockerfile:20` declares
`ARG OPENCODE_VERSION=""` and line 38 installs `opencode-ai@<pin>` only when the argument is
non-empty, so an empty value keeps the default image byte-for-byte unchanged.

Operator steps, in order:

1. Add the argument to the build block of the `ahawr-runner` service in `docker-compose.yml` (the
   `args:` list at lines 123-127), one line: `OPENCODE_VERSION: ${OPENCODE_VERSION:-}`.
2. Pause the queue or wait for a task boundary: a runner `recreate` waits while the requesting
run is
   still active and the queue is mid-task (`host_actions.py:228-233,237-238`).
3. Ask the runner for the action. The only action names the whitelist accepts are `recreate` and
   `restart` (`host_actions.py:37`), and `recreate` maps to
   `docker compose up -d --no-deps <service>` (`host_actions.py:105`):

   ```json
   {"action": "recreate", "service": "ahawr-runner", "reason": "runner image rebuild: OpenCode pin"}
   ```

   `ahawr-runner` is tier `CONFIRM` (`host_actions.py:112`), so the record stays `pending` until
   the operator confirms it (the dashboard Host actions panel, or
   `POST /v1/host-actions/<id>/operator`). The executor claims it and reports the result; the
   task reads the outcome later with `GET /v1/host-actions/<id>` and does not wait for the operator.

## Smoke run

1. `docker exec ahawr-runner opencode --version` — the pin in the output must match the build
argument;
   record it in `version.txt` as "Evidence still needed" asks.
2. Turn on `opencode_engine` in the board's `features_json` (the dashboard settings store, read
through
   `api.py:321-323`); the entry ships disabled in `features_defaults.json:41`.
3. Create a provider from the `opencode` template in the provider form
(`provider_templates.json:59`),
then run one short card with that provider and watch the run's steps in the dashboard: at least
   one
   `text` entry and a final `result` must appear (`docs/run-event-format.md:96-104,165-178`).

## Live check

On a throw-away repository (a scratch clone the operator stages, not a live mission repo), queue one
short mission with the `opencode` provider: a two-file edit is enough. Check the card through
the board
the same way a Claude run is checked: the run reaches `review_status`, the QA verdict comes
back, and a
cancelled run exits 143 and is marked cancelled, not retried (see "Failure classes").

## Colour of the srcstate icon

The OpenCode mark in the dashboard strip `#srcstate` turns blue (`#4A9EFF`) only when the status
probe answers `ok`; at any off reason the mark stays grey and the tooltip names the reason once,
through the `dashboard.srcstate.opencode.reason.engine_disabled` / `.not_installed` /
`.provider_missing` keys (`engine disabled`, `not installed`, `provider missing`), so the client
name and the state word each appear exactly once.

Verify after a rebuild: enable `opencode_engine` in the board's `features_json`, put the `opencode`
binary on PATH with the bundled template complete, open the dashboard and look at the OpenCode icon
in the strip: it turns blue when the probe answers `ok`, and stays grey while the probe answers one
of the three reasons. The rule and its mirror are spelled out in
`ahawr-runner/docs/opencode-engine.md:36-59`.

Rollback of the colour: delete the rule at `board.css:657` and its mirror at `dashboard.html:135`.
The class, the marker and the tooltip stay, so only the blue tint disappears.

## Comparison with Claude engine

Fill this table from one pair of identical short missions, one run per engine, on the same
repository
and the same provider profile, after the smoke run passes.

| aspect | Claude engine | OpenCode engine | where the number comes from |
|---|---|---|---|
| steps | fill in | fill in | the run's step entries in the dashboard (`kind: "step"`, `docs/run-event-format.md:121-143`) |
| cost | fill in | fill in | the usage fields of the `step` entries and the final `result` |
| time | fill in | fill in | the run duration in the run record |
| failure classes | fill in | fill in | the review reason per failed run, classified as `transient`, `permanent`, `context_overflow`, `other` (`engine_events.py:10-13`) |

Write one row per failed run, not per retry: the table stays empty until the live check has produced
each cell; an unfilled cell is not a claim about the OpenCode engine.

## Rollback

Set `opencode_engine` back to `"enabled": false` in the board's `features_json`. That is the whole
rollback: the adapter is not registered, `engine_for("opencode")` raises again
(`engine_contract.py:77-84`), the template stops being offered, and every provider that still says
`engine: opencode` is refused with the reason, as the hermes gate refuses `ENGINE=hermes`
(`docs/engine-contract.md:154-156`). No rebuild is needed to roll back: an installed CLI left in the
image is unused while the flag is off; rebuild with an empty `OPENCODE_VERSION` only to drop it.

## Evidence still needed

The fixtures the mission names are not staged on this host. What was checked, attempt 2:

| check | result |
|---|---|
| `ls ahawr-runner/tests/fixtures/` | no `opencode` directory; the fixture dirs present are `board_ops`, `board_part2`, `board_views_e2e`, `codex`, `mission_lint`, `qa_complexity`, `qa_regression`, `review_pack` |
| `find /d/n8n -iname "*opencode*"` | only `docs/opencode-engine.md`, five `data/pg-backups/*ahawr-engine-opencode*.dump` files, `data-tables/ops/wf_before_ahawr-engine-opencode.json`, the plan files |
| `grep -ac "opencode run"` on each dump | `0` on all five (the PGDMP bodies are binary, no recorded text) |
| the runner API on the port the scripts in `data-tables/ops/` call | `GET /api/board/missions/ahawr-engine-opencode` answers (`http_code=200`): T001 "Fixture gate" and T004 "Fixture format analysis" are both `accepted`, and T004's review reason quotes `ls -la ahawr-runner/tests/fixtures/opencode` → "No such file or directory" (exit 2) |
| `grep -n "opencode"` on that mission record | the objective only, no fixture content: the board stores the objective, the status and the review reason, not run output |
| `opencode --version` on this host | `1.19.6`, the pin `ahawr-runner/Dockerfile:20` builds (`ARG OPENCODE_VERSION="1.19.6"`, installed at line 38) |
| `opencode run --help` on this host | the full option list is quoted in the T006 section: no `--base-url` flag exists, `--format` has `choices: "default", "json"`, so the JSON flag is answered by the installed binary while the fixture still confirms it for the pinned version |
| `strings /usr/local/bin/opencode \| grep -oE "OPENAI_API_KEY\|OPENAI_BASE_URL\|OPENCODE_CONFIG_CONTENT"` | all three names present in the binary |

So acceptance criterion 2 cannot be met by a Worker: the acceptance of T004 records the same blocker,
"the operator-staged fixtures are missing (an external prerequisite, not a Worker defect)". Nothing in
this doc asserts a fixture line: every exit code and event kind is marked pinned (from the survey record)
or pending (awaiting the staged file).

So the operator must stage, as `create_engine_missions.py:78-82` already asks:
`ahawr-runner/tests/fixtures/opencode/run_text.txt` (a plain run), `run_json.jsonl` (JSON output, if the
CLI has such a mode), `run_cancelled.txt` (the SIGTERM stop with its exit code), `run_resume.txt` (a
continued session), `flags.txt` (which flag turns JSON on), `version.txt` (`opencode --version`). Until
they are on the host, the doc pins only what the survey record states (143, SIGTERM, `-w`, `--continue`,
`--session`) and every exit code, flag and event kind above stays marked pending - those rows are not
claims about OpenCode output. When the files arrive, each pending row is filled from the quoted fixture
line, and no new kind or code enters the mapper that no line shows. The naming follows the codex
precedent, where each fixture is named by the case it proves: `success.jsonl`, `resume.jsonl`,
`transient_rate_limit.jsonl`, `permanent_auth.jsonl`, `context_overflow.jsonl` in
`ahawr-runner/tests/fixtures/codex/`.

The cli engine is not implemented yet either: there is no `engine_cli.py` in
`ahawr-runner/src/ahawr_runner/` and `docs/engine-contract.md` has no cli-spec section (its headings are
Contract and Registry only), so the spec field names in "Provider template" are the wording of
`create_engine_missions.py:54-60` and must be matched to the real spec when that module lands.

## Live token stream (flag `opencode_live_stream`)

`opencode run --format json` prints a part (reasoning, text, tool call) only when it is complete, so the live view of
a run used to show each thinking or answer block all at once. With the flag `opencode_live_stream` on, the engine
starts an `opencode serve` of its own for the run (loopback, a free port), attaches the run to it with `--attach` and
follows the server's event stream (`message.part.updated` names a part and its type, `message.part.delta` carries the
next piece of its text). `opencode_live.py` maps those events to the Claude-style stream events the live view of
Hermes and Codex already reads (`events.feed_live`), so thinking and text appear token by token.

- Nothing is stored from the stream. The stored events and the step figures (tokens, time, tok/s) still come from the
  stdout of the run. One repair: an attached `opencode run` exits as soon as the session is idle and drops the last
  events, so `PartLog` keeps the finished parts of the stream and `_stream` adds the lines the stdout never printed.
- Decode time of a step counts from its first token (`opencode_events._timed`), so prefill is not divided into the
  tok/s figure: the header and the steps of the run agree.
- A server that does not start leaves the run exactly as it is with the flag off, and a `notice` entry says
  "live token stream unavailable". The flag is `on` in `features_defaults.json`; switch it off on the Features screen.
- Tests: `tests/test_opencode_live.py`, `tests/test_opencode_events.py`.
