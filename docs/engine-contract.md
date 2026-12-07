# Engine contract

The runner's engine interface and registry as implemented in code. Everything below describes
behaviour that is in `ahawr-runner/src/ahawr_runner/engine_contract.py`, `engine_builtins.py`,
`claude_engine.py`, `codex_engine.py`, `hermes_engine.py`, `cli_engine.py` and `cli_engine_spec.py`.

An engine is used by the run path only when its name is registered and its `enabled()` is true;
otherwise the run keeps the inline `if/elif` branch of `runs.py`. Moving an engine onto the
contract is a move, not a change of behaviour.

## Contract

The `Engine` Protocol lives in `engine_contract.py`. Engine modules satisfy it duck-typed: there
is no base class to inherit. Six operations, each already performed by one of the adapters that
run today: `ClaudeEngine`, `CodexEngine`, `HermesEngine`, `CliEngine`.

| Operation | Signature | Meaning |
|---|---|---|
| `bind` | `bind(session_id: str, cwd: str, role: str, fresh: bool) -> tuple[str, bool, bool]` | Decide which stored session id a run continues, whether it is resumed, and whether a new one was created: returns `(claude_session_id, resume, created)` for a runner session id. |
| `execute` | `async def execute(manager: Any, run_id: str, request: dict[str, Any]) -> None` | Run the engine's own part of a run and finish the run record. The run row, the event log, the timeout, the process registry and the cost figures stay with the manager. |
| `cancel` | `cancel(run_id: str) -> dict[str, Any] \| None` | Stop a run the engine owns (the hermes gateway has no process, the cli engine signals its own process); return `None` when the engine owns no stop and the manager terminates the process (claude, codex). |
| `map_event` | `map_event(raw: Any) -> dict[str, Any] \| list[dict[str, Any]] \| None` | Turn one raw line or payload from the engine into the event dicts that `events.py` stores; return `None` to skip it. Unmapped lines are logged and skipped, never raised. |
| `classify_failure` | `classify_failure(result: Any) -> str \| None` | Return one of `FAILURE_CLASSES` for a failed result, or `None` when it is not a failure of one of those classes. |
| `enabled` | `enabled() -> bool` | Whether this engine may run now; engines with no gate return `True`. |

`FAILURE_CLASSES = (TRANSIENT, PERMANENT, CONTEXT_OVERFLOW, OTHER)` is imported in
`engine_contract.py` and `cli_engine_spec.py` from `engine_events.py`, which is the single source
of the four failure classes.

`bind` and `map_event` carry no store handle and no run id in their signatures, so the claude,
codex and cli adapters open the store themselves; each shortcut comment in those modules says when
the registry dispatch will pass the manager's store instead.

## Registry

The name-to-engine map lives in `engine_contract.py`, beside the Protocol; there is no separate
registry module.

- `register_engine(name: str, factory)` adds one engine under its name; the factory builds the
  engine with the settings of the app that asks. An empty name raises `ValueError`, and so does
  registering the same name twice: a second registration cannot silently replace an engine the
  provider blocks already point at.
- `engine_for(engine_name: str, settings)` returns the engine registered under a provider's
  `provider.engine` value, built with that app's settings so `enabled()` reads the right flags.
  One instance is cached per (engine name, settings). An unknown name raises `UnknownEngineError`.
- `require_registered_engine(engine_name)` refuses a name the registry lacks; its message lists
  the registered names. `registered_engine_names()` lists them sorted, which is what the runner's
  `GET /v1/providers` answer puts in its `engines` key.
- `UnknownEngineError` subclasses `ValueError`, so the provider save path that catches
  `ValueError` keeps catching it.

**Registered at runner start.** `create_app` in `api.py` calls
`register_builtin_engines(settings)` before the first run. `engine_builtins.py` holds the entries
`BUILTIN_ADAPTERS`: `claude`, `hermes`, `codex`, `cli`. `register_builtin_engines` no-ops on
names already in the registry (tests create the app many times), skips `claude` while
`settings.claude_engine_enabled` is off and skips `cli` while `CliEngine(settings).enabled()` is
false (`cli_engine_enabled`). `hermes` and `codex` are registered without a start-time gate; the
run dispatch still checks `enabled()`. In `runs.py` the lookup returns `None` for a name the
registry does not know, and the run keeps its inline branch: a new client is one module plus one
entry, not a branch.

**Unknown engine at provider save.** The provider save path (`_without_engine`,
`board_providers_api.py:565`) resolves the engine the form names through `_save_engines`
(`board_providers_api.py:549`), which asks the runner again (`GET /v1/providers`) rather than
reusing the TTL cache `_runner_engines` keeps for the listing, and refuses an unknown name with a
400 whose message names the field and lists the names the runner has. A runner that cannot be
reached after its bounded tries, or a board with no runner source at all, raises the same
RuntimeError the listing raises and answers 503: no provider row is written. The engine is
validated and then dropped before the write: the providers row has no engine column.

**Engine list in the provider answers.** `GET /api/board/providers` returns
`"engines": _runner_engines(request)` (`board_providers_api.py:601`) beside the provider rows:
the names come from the runner's own `GET /v1/providers` through the bounded fetch
`_fetch_runner_engines` (`board_providers_api.py:485`) and are cached for
`ENGINES_CACHE_TTL_SECONDS`. A runner that fails, or a board with no runner source, answers 503
instead of an empty engine list. The flag `RUNNER_ENGINES_FLAG` gates the key: with it off the
answer is the plain provider list. The provider form builds its engine select from that list
instead of a hand-written one.

## How to add a client in 5 steps

1. **Write the module.** The adapter goes in `ahawr-runner/src/ahawr_runner/<client>_engine.py`,
   beside `claude_engine.py`, `codex_engine.py`, `hermes_engine.py`, `cli_engine.py`. A plain CLI
   client needs no module at all: the `cli` engine runs any binary whose spec is a provider
   template row.
2. **Implement the operations.** The class provides `bind`, `execute`, `cancel`, `map_event`,
   `classify_failure`, `enabled` exactly as in the `Engine` Protocol. There is no base class:
   `cancel` may return `None` when the manager owns the process, and `enabled` may return `True`
   with no gate. Names follow `docs/naming.md`.
3. **Register it.** Append `(name, factory)` to `BUILTIN_ADAPTERS` in `engine_builtins.py`. A new
   engine ships behind a flag off by default, and `register_builtin_engines` skips the name while
   the flag is off; with the flag off the run keeps the inline `runs.py` branch, byte for byte
   unchanged. `runs.py` itself is not touched.
4. **Add the tests.** One file per engine in `ahawr-runner/tests/`, named
   `test_engine_contract_<name>.py`. New behaviour gets a test that fails without the change; a
   gated engine also gets the flag-off characterisation: with the flag off the name is not
   registered and the run behaves exactly as before.
5. **Document it.** Add `docs/<client>-engine.md` and update this file: the engine in the
   contract table and the registry paragraph.

## cli engine spec

The `cli` engine runs the provider's own binary. Its spec is the template row of
`provider_templates.json` whose name matches the provider and whose `engine` is `cli`
(`_spec_for_provider` in `cli_engine.py`). The form names of the row are renamed to spec names by
`TEMPLATE_KEY_ALIASES` (`prompt_pass` -> `prompt_mode`, `stop_grace_seconds` -> `grace_seconds`,
`mapper` -> `jsonl_mapper`), and the exit table is narrowed to the failure classes
(`_failure_exit_codes`). `cli_engine_spec.py` is the one place where the spec is typed and
validated: `validate_cli_spec(config)` returns a `CliSpec` or raises `ValueError` with the reason
it is invalid. Every limit is a constant there, so a row cannot use a looser rule than the engine.

| Field | Limits (constant name) | Meaning |
|---|---|---|
| `argv` | non-empty list of non-empty strings, at most `MAX_ARGV_ITEMS` (32) items; placeholders only from `ALLOWED_PLACEHOLDERS`: `model`, `prompt_file`, `cwd`, `session` | the command template, filled per run |
| `prompt_mode` | one of `PROMPT_MODES`: `stdin`, `file`, `argument` | how the prompt reaches the client; `argument` appends the prompt as the last argv item |
| `resume_flag` | non-empty string, at most `MAX_RESUME_FLAG_CHARS` (60) characters; placeholder only `{session}` | appended when the run continues a session the bind captured |
| `stop_signal` | one of `ALLOWED_SIGNALS`: `SIGINT`, `SIGTERM`, `SIGQUIT` | the signal the engine's cancel sends to its process |
| `grace_seconds` | integer seconds from `MIN_GRACE_SECONDS` (1) to `MAX_GRACE_SECONDS` (60) | how long the process may take to exit after the signal before the engine kills it |
| `exit_codes` | non-empty mapping of positive exit code (never 0: success) to one of `FAILURE_CLASSES`: `transient`, `permanent`, `context_overflow`, `other` | the table `classify_failure` reads; an exit code not in the map becomes `other` |
| `output_mode` | one of `OUTPUT_MODES`: `text`, `jsonl` | stdout collected as text, or fed line by line to a mapper |
| `jsonl_mapper` | required when `output_mode` is `jsonl`, forbidden when it is `text`; name matches `MAPPER_NAME_RE` (`^[a-z][a-z0-9_]*$`); the built-ins of `JSONL_MAPPERS` are `opencode` and `opencode_events` | the mapper that turns the lines into event dicts |

**The flag.** `cli_engine_enabled` (`CLI_ENGINE_FLAG` in `cli_engine.py`,
`features_defaults.json`, off by default). While it is off the adapter is not registered, and every
`cli` provider keeps the inline branch of `runs.py`, so the run path is unchanged. On Windows
`subprocess.send_signal` accepts only `SIGTERM`, so a spec naming `SIGINT` or `SIGQUIT` falls back
to `terminate()`, which is `SIGTERM` there; the adapter's own stop works on every platform because
the cli engine spawns without a process group (the manager's stop uses `os.killpg`, which is
POSIX-specific).

**A complete example** — an OpenCode-like provider config that `validate_cli_spec` accepts:

```json
{
  "argv": ["opencode", "run", "--model", "{model}", "--dir", "{cwd}", "{prompt_file}"],
  "prompt_mode": "file",
  "resume_flag": "--session {session}",
  "stop_signal": "SIGTERM",
  "grace_seconds": 10,
  "exit_codes": {"1": "other", "143": "transient"},
  "output_mode": "jsonl",
  "jsonl_mapper": "opencode"
}
```

`validate_cli_spec` returns the `CliSpec` with exactly those values: seven argv items,
`prompt_mode` `file`, `resume_flag` `--session {session}`, `stop_signal` `SIGTERM`,
`grace_seconds` 10, `exit_codes` `{1: 'other', 143: 'transient'}`, `output_mode` `jsonl`,
`jsonl_mapper` `opencode`.
