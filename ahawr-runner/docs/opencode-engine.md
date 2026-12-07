# OpenCode engine: operator notes

The engine design and the rebuild steps live in `docs/opencode-engine.md`; this file carries the
operator checks for the srcstate badge only. The Dockerfile is not changed by this mission.

## Event mapping

The table `RUNNER_KIND_BY_TYPE` of `opencode_events.py:30-48` maps the event types of the
`opencode run --format json` stream of the pinned pin `1.19.6` (`ahawr-runner/Dockerfile:20`, the
binary this host answers with `opencode --version` = `1.19.6`). The emitter of that format is the
only stdout writer of the dispatch in the pinned binary:

```js
function r(f,w){if(e.format==="json")return process.stdout.write(JSON.stringify({type:f,timestamp:Date.now(),sessionID:o,...w})+A),!0;return !1}
```

so every line is `{"type": <event type>, "timestamp": <ms>, "sessionID": <id>, ...}`, and the
dispatch calls it for exactly six types, each carrying the part under `part`:

| emitted type | dispatch line of the pinned binary (quoted) | runner kind in `opencode_events.py` |
|---|---|---|
| `tool_use` | `if(n.type==="tool"&&(n.state.status==="completed"||n.state.status==="error")){if(r("tool_use",{part:n}))continue;` | `tool_use`, plus its `tool_result` when the state is done or errored |
| `text` | `if(n.type==="text"&&n.time?.end){if(r("text",{part:n}))continue;` | `text` |
| `reasoning` | `if(n.type==="reasoning"&&n.time?.end&&L){if(r("reasoning",{part:n}))continue;` | `thinking` |
| `step_start` | `if(n.type==="step-start"){if(r("step_start",{part:n}))continue}` | unmapped: skipped and logged |
| `step_finish` | `if(n.type==="step-finish"){if(r("step_finish",{part:n}))continue}` | unmapped: skipped and logged, although the part carries `tokens` and `cost` |
| `error` | `if(a.type==="session.error"){let n=a.properties;...if(T=T?T+A+b:b,r("error",{error:n.error}))continue;` | `notice` |

The tool part itself carries `callID`, `tool` and `state` (`{type:"tool",messageID:...,callID:...}`),
which is what `opencode_events.py:_tool_entries` reads. Nothing else: the rows of the table for
`message`, `assistant`, `thinking`, `tool_call`, `tool_result`, `tool_output`, `usage`, `tokens`,
`token_usage` and `finish` are alias rows this pin never writes, kept for other builds and for the
stand-in stream `tests/fixtures/opencode/run_json.jsonl`; each drops when a recorded stream shows
the real line.

**Task records: this pin ships none.** No event of the emitter carries a task or todo record. The
only task-named line of the dispatch is the subagent guard
`if(n.type==="tool"&&n.tool==="task"&&n.state.status==="running"&&e.format!=="json")`, which the
json format never reaches, and its `state.status` is a tool state, not a task status. So the task
panel has no OpenCode source: `_OPENCODE_TASK_EVENT_TYPES` (`task_list_adapters.py:148`) stays empty
and `opencode_task_rows` answers **unsupported**, never an empty list, for every OpenCode stream
(`docs/task-list-panel.md` section 5, pinned by `tests/test_opencode_adapter.py` and
`tests/fixtures/opencode_task_list.json`). Upgrade when the operator stages a captured
`opencode run --format json` stream whose events carry a task record: name that event type then,
and read no field of a record that line does not show.

## Status icon in srcstate

The dashboard header shows one srcstate icon per client (ahawr-runner, hermes, codex, opencode,
deepseek). The opencode badge is recomputed by the probe in `dashboard.py:733-755`, which checks
the `opencode_engine` flag, then the `opencode` binary on PATH, then the bundled template; it never
execs the binary.

Operator steps, in order:

1. Rebuild the runner image with the build arg `OPENCODE_VERSION`. `ahawr-runner/Dockerfile:20`
   declares `ARG OPENCODE_VERSION="1.19.6"` and line 38 installs `opencode-ai@<pin>` only when the
   argument is non-empty, so passing a pin is what puts the CLI in the image:
   `docker compose build ahawr-runner --build-arg OPENCODE_VERSION=1.19.6`.
2. Recreate the container through `POST /v1/host-actions` (`{"action": "recreate", "service":
   "ahawr-runner", "reason": "runner rebuild: OpenCode pin"}`); the whitelist tiers it and the
   operator confirms it in the Host actions panel, as in the "Rebuild" section of
   `docs/opencode-engine.md`.
3. Wait for the srcstate probe poll: the badge is rebuilt on every `api/runs` response and the
   dashboard reloads it every 3 seconds (`dashboard.html:1582`, `setInterval(loadRuns, 3000)`).
4. Verify the icon: the span class becomes `srcicon ok` instead of `srcicon off` and the title and
   aria-label read `OpenCode: ok`; the ok span also carries the `data-blue-ok='1'` marker that
   colours it blue (`board.css:657`), so the ready state is visible, not just the tooltip.
   If the icon stays grey, the title ends with the reason wording of the
   `dashboard.srcstate.opencode.reason.<code>` key: `OpenCode: not connected: engine disabled`
   (flag off), `...: not installed` (binary missing), `...: provider missing` (template incomplete).
5. Rollback: rebuild with the empty arg, `docker compose build ahawr-runner --build-arg
   OPENCODE_VERSION=""`, and recreate again. Line 38 skips the install, the probe answers
   `not_installed`, and the badge title shows `OpenCode: not connected: not installed` until the pin
   is built in again.

## Colour of the srcstate icon

The blue tint is one rule for the board page, `board.css:657`, and its mirror in the inline styles of
the dashboard page, `dashboard.html:135` (the dashboard page does not load `board.css`, so without the
mirror the marker would have no effect on `#srcstate`):

```css
.srcicon[data-src="opencode"].ok[data-blue-ok="1"] { color: var(--opencode-blue, #4A9EFF); }
```

with the variable `--opencode-blue: #4A9EFF` declared at `board.css:9` and in all three `:root` blocks
of the dashboard (`dashboard.html:58` light/auto, `:74` dark auto, `:86` dark explicit). The rule
targets the opencode icon (`data-src="opencode"`) and the class `ok` only: no other icon carries
`data-src="opencode"`, and the marker `data-blue-ok="1"` is emitted by `sourceBadge` on the opencode ok
span alone (`dashboard.html:656-657`), so an off-state opencode span never matches it either. The
engine stays experimental and the `opencode_engine` flag is off by default: with the flag off the span
is `srcicon off`, the rule never matches, and the badge renders byte for byte as before the rule.

Operator steps for the colour, in order:

1. Rebuild the dashboard: rebuild the runner image and recreate the container as in steps 1-2 of
   "Status icon in srcstate" above; the rule ships inside the runner image (board.css plus the inline
   styles of dashboard.html), so no extra build arg is needed.
2. Verify the green-to-blue change: open the dashboard, let the srcstate probe answer (the poll is
   covered in the steps above), and watch the opencode icon. It turns blue when the probe reports ok
   (which needs the experimental flag switched on) and stays grey when it is off (the grey comes from
   the shared off rule, `#srcstate .srcicon.off { color: var(--src-off); }`, `dashboard.html:136`).
3. Rollback of the colour: delete the rule at `board.css:657` and its mirror at `dashboard.html:135`.
   The class, the marker and the tooltip stay untouched, so only the blue tint disappears; the
   `--opencode-blue` variables become unused and are harmless to leave.

## OPENCODESTRATA: operator steps

The row is created in the panel, not in code (T013, `docs/opencode-engine.md:103-136`). Steps in
order; every value is named here by its reference, never by its content.

1. Read what the runner already has. `GET /v1/providers` (`api.py:560-568`) answers one row per
   provider: `name`, `api_type`, `route`, `models`, `key_state` (`provider_registry.py:259-276`).
   The row carries no base URL and never a key value: `key_state` returns only `has_key` and
   `set_at`.
   The base URL is readable only in the import rows, `GET /v1/providers/env-proposals`
   (`api.py:570-574`), which returns `name`, `base_url` and `has_key` for each env block
   (`provider_registry.py:181-187`). Until the row exists the list is just the env blocks: CODEXSUB,
   LOCAL, HERMESSTRATA, CODEXLOCAL, ANTHROPIC, LLAMACPP, OPENROUTER, STRATA.
2. Create the row. The form offers the `opencodestrata` template only while `opencode_engine` is on
   (`provider_registry.py:94-101`); the stored name is lowercase (`board_providers_api.py:45`) and
   resolves to the key `OPENCODESTRATA` (`config.py:324-326`). `api_type` and `base_url` are
   required (`board_providers_api.py:190`): take the base URL from step 1's HERMESSTRATA row, the
   value of
   `AHAWR_HERMESSTRATA_BASE_URL` (`docker-compose.yml:203`), and paste it into the form only.
3. Add the model the STRATA row of step 1 lists, `qwen3.8-flash-next-q2_0`, through
   `POST /api/board/providers/<name>/models` (`board_providers_api.py:640`).
4. The model string, quoted, not guessed. The mission plan's prerequisite (b) is `docker exec
   ahawr-runner opencode run --model <model> "say OK"`, and its item (2) says the model format "is
   quoted from prerequisite (b); do not guess". The only wording recorded on this host is the
   installed binary's own help, `opencode run --help` of `opencode --version` = `1.19.6`:
   `-m, --model  model to use in the format of provider/model`. The pair goes to `--model` as
   `<provider>/<model>`, and the provider part is copied verbatim from the operator's run of (b):
   nothing on this host records it (`~/.config/opencode/opencode.jsonc` holds only `$schema`, and no
   output of (b) is stored anywhere). The runner's own naming is not the answer: it carries the pair
   with a slash (`roles_config.py:10` `MODEL_SEPARATOR = "/"`) and its role fallbacks read
   `strata/qwen3.8-flash-next-q2_0` (`tests/roles_cases.json:364`), which is runner naming, not an
   OpenCode argument. Until (b) is run the prefix is open and the row is not ready.
5. Stage the key by reference. `PUT /api/board/providers/<name>/key` (`board_providers_api.py:580`)
   stores the value in the provider secrets store; the reference is the one STRATA already holds,
   `AHAWR_STRATA_API_KEY` (`docker-compose.yml:204`, `:212`). Only the reference appears in
   documentation, fixtures or reports, never the value; step 1 reads the state back as
   `has_key`/`set_at`.
6. Engine `cli` is checked and dropped (`board_providers_api.py:147-171`): the providers row has no
   engine column, so the spec of the run comes from the template row of the same name
   (`cli_engine.py:285-295`).

Check after the steps: `GET /v1/providers` lists `opencodestrata` with the model of step 3.

**The flag stays OFF by default.** `features_defaults.json:41-43` declares
`"opencode_engine": {"enabled": false}` and `tests/test_features_config.py:428-438` pins it off. The
provider form offers the OpenCode rows only while the flag is on (`board_providers_form.js:528`).
Read `GET /api/board/features` before turning the engine on.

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
