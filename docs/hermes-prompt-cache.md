# Hermes prompt cache: what the LiteLLM path sends to llama-server

Research, plus one implemented hook change: no request was sent to llama-server (127.0.0.1:8033) or
to LiteLLM, and no container was restarted; the implemented change (`litellm/ahawr_hooks.py:299-308`)
is gated OFF by default, so the live path is unchanged until the operator applies the flag. Files read:
`litellm/config.yaml`, `litellm/ahawr_hooks.py`, `litellm/cache_trace.py`, `litellm/think_leak_guard.py`,
`docker-compose.yml`, `.env.example`, `ahawr-runner/README.md`, `docs/thinking-control.md`,
and the trace the litellm container writes to `litellm/trace/cache_trace.jsonl`.
Everything below that is not marked *hypothesis* is a line in the repository.

Verification command that ran:

```
grep -n 'cache_prompt\|id_slot\|slot\|drop_params\|extra_body' litellm/config.yaml litellm/ahawr_hooks.py
litellm/config.yaml:22:      additional_drop_params: ["prompt_cache_key"]
litellm/config.yaml:41:  drop_params: true
litellm/ahawr_hooks.py:36:# The prompt-cache slot the patched prod llama-server keys its transactional cache on: the
litellm/ahawr_hooks.py:222:# (extra_body), so the Qwen template closes the think block and the model answers at once. ...
litellm/ahawr_hooks.py:290:                extra = data.get("extra_body")
litellm/ahawr_hooks.py:295:                data["extra_body"] = extra
litellm/ahawr_hooks.py:300:            # on the fixed slot, the pair the operator probes send (alt_cache_test.py,
litellm/ahawr_hooks.py:304:                extra = data.get("extra_body")
litellm/ahawr_hooks.py:306:                extra.setdefault("cache_prompt", True)
litellm/ahawr_hooks.py:307:                extra.setdefault("id_slot", CACHE_PROMPT_SLOT)
litellm/ahawr_hooks.py:308:                data["extra_body"] = extra
```

## Repository findings

### 1. `cache_prompt`: absent on the LiteLLM path (nothing sets it)

- Before this task `grep -c 'cache_prompt\|id_slot' litellm/config.yaml litellm/ahawr_hooks.py` gave
  `0` and `0`: neither file mentioned the field. After it the hooks mention the pair
  (`litellm/ahawr_hooks.py:306-307`, inside the `AHAWR_CACHE_PROMPT` gate at `:303`), `litellm/config.yaml`
  still gives `0`, and `grep -rn 'cache_prompt\|id_slot' ahawr-runner/src/ | wc -l` → `0`: the runner
  never puts it in a request either. With the flag unset the hook never reaches those lines.
- The only `cache_prompt` in the repository is in operator probes that talk to llama-server
  directly, bypassing LiteLLM: `data-tables/ops/queue_watch.py:231-233` (`for cache_prompt in
  (True, False)` with `"cache_prompt": cache_prompt`), `data-tables/ops/alt_cache_test.py:9`,
  `data-tables/ops/bench_reasoning.py:78`, `data-tables/ops/longctx_profile.sh:31`,
  `data-tables/ops/ngram_profile.sh:35`, `data-tables/ops/profile_prefill.sh:31,57`.
- The body LiteLLM builds for the Hermes route therefore contains no cache field. **Hypothesis:**
  LiteLLM has no `cache_prompt` in its OpenAI request builder, so a key of that name would be
  dropped by `drop_params: true` (`litellm/config.yaml:41`) rather than forwarded; this was not
  verified against the LiteLLM source (the package only exists inside the `ahawr-litellm`
  container, `litellm/Dockerfile:9`).

### 2. The Anthropic cache fields are stripped before llama-server

- `litellm/config.yaml:22` — `additional_drop_params: ["prompt_cache_key"]` on the `"*"` entry
  (`litellm/config.yaml:16-22`), i.e. on every local model name.
- `litellm/config.yaml:41` — `drop_params: true`, so any parameter the OpenAI provider does not
  know is dropped instead of failing the call.
- `ahawr-runner/README.md:368` — the same statement in the runner docs: "Anthropic-only fields are
  not forwarded to llama.cpp".
- `litellm/cache_trace.py:31-33` — the diagnostics explicitly ignore `cache_control` markers,
  because they move from request to request; the raw request does carry them
  (`litellm/trace/cache_trace.jsonl.false-positives:2` contains
  `"cache_control": {"type": "ephemeral"}`). **Hypothesis:** for `openai/*` models LiteLLM drops
  those breakpoints too, so llama.cpp never sees a cache breakpoint.
- `CLAUDE_RUNNER_PROVIDER_LOCAL__DISABLE_PROMPT_CACHING=1` is only an example in
  `.env.example:356` (commented), documented at `ahawr-runner/README.md:375`; when unset Claude
  Code keeps its cache fields for the local model, and they are then dropped by LiteLLM.

### 3. Slot id: no `id_slot` is sent through LiteLLM

- `id_slot` appears only in operator-side direct calls and logs:
  `data-tables/ops/profile_prefill.sh:31` (`"id_slot": 0`), `data-tables/ops/docker_watchdog.log:214`
  and `data-tables/ops/pause_profile.log:28` (llama-server answers `"id_slot":0`).
- `ahawr-runner/src/` names no slot. The hooks now write `extra_body` twice:
  `litellm/ahawr_hooks.py:290-295` (`chat_template_kwargs`) and `:304-308` (`cache_prompt` +
  `id_slot`, the block added by this task, entered only when `AHAWR_CACHE_PROMPT=1`). Before the
  change `:287-292` was the only `extra_body` write.
- **Hypothesis:** the prod llama-server ("variant F", transactional prompt cache, one slot, per
  `data-tables/ops/make_mission_hermes.py:15`) needs `cache_prompt` plus a stable `id_slot` to
  engage its transactional cache; without them it falls back to llama.cpp's ordinary per-slot
  prefix reuse. Nothing in the repository sets either field, so the LiteLLM path is the plain one.

### 4. Hooks on the request path: what rewrites the prompt between turns

Both callbacks of `litellm/config.yaml:39` run for every model name matched by `"*"`.

| Hook | Where | Always or gated | Effect on the prompt prefix |
|---|---|---|---|
| `move_mid_system_messages` | `litellm/ahawr_hooks.py:174-189`, called at `:270` | always | Turns a mid-conversation `system` message into a `<system-reminder>` block appended to the preceding user turn (`:183-186`) — an edit inside the history, not an append at the end. Applied to every request of the session, so an unchanged history still renders as the same prefix. |
| `move_variable_reminders_to_tail` | `litellm/ahawr_hooks.py:102-165`, tags at `:54-65`, gated at `:275-276` | `AHAWR_STABLE_PREFIX=1`, default 0; the flag is not in `docker-compose.yml` (only `:560,561,563` set hook flags), so it is OFF in the live container | Moves the `<total_tokens>`, `<date>`, run id, attempt and working-directory reminders out of the first user turn into its tail, so sessions differing only in those values share the prefix. |
| compaction `max_tokens` cap | `litellm/ahawr_hooks.py:31,278-279` | always for a request whose last user text starts with `CRITICAL: Respond with TEXT ONLY` (`:260`) | Request parameter, not prompt text (`:11-15`); does not break the prefix. |
| pop `thinking` / `reasoning_effort` | `litellm/ahawr_hooks.py:283-285` | non-`claude` model names only | Parameter only. |
| `extra_body` `chat_template_kwargs: {"enable_thinking": false}` | `litellm/ahawr_hooks.py:289-295`, flag `:289` | when `litellm/runtime/local_thinking` says `off` (currently `on`, `litellm/runtime/local_thinking`) or `AHAWR_COMPACTION_THINKING_OFF=1` (compose default 1, `docker-compose.yml:563`) | Changes the rendered prompt; `docs/thinking-control.md:95,111` mounts `llama/templates/qwen38-same-prefix.jinja` so the prefix stays identical (`:73`: "The prompt prefix stays the same ... a switch costs only the tail"). |
| `drop_history_thinking` | `litellm/ahawr_hooks.py:192-217`, gated `:297-298` | `AHAWR_DROP_HISTORY_THINKING=1`, compose default 0 (`docker-compose.yml:560`) | Removes earlier steps' thinking so the prefix before the last turn stays cacheable (`:198-199`). |
| `extra_body` `cache_prompt: true` + `id_slot: 0` (this task) | `litellm/ahawr_hooks.py:36-38,299-308` | `AHAWR_CACHE_PROMPT=1`, default 0; the flag is not in `docker-compose.yml` either, so it is OFF in the live container | No prompt text changes: the fields are request parameters. Whether llama-server honours them through LiteLLM is a hypothesis (item 1) and was not measured. |
| `cache_trace.record(...)` | `litellm/ahawr_hooks.py:310-315`, `litellm/cache_trace.py:78` | `AHAWR_CACHE_TRACE=1` (compose default 1, `docker-compose.yml:561`) | Read-only: never changes the request (`cache_trace.py:7`). Conversation key = first system message + first user message + model (`cache_trace.py:73-75`). |
| `think_leak_guard` | `litellm/config.yaml:39`, `litellm/think_leak_guard.py:207` | always | A post-call streaming hook only; it reads `request_data["messages"]` (`:208-214`) to detect compaction but does not rewrite the request. |

No hook adds a per-request id, nonce or timestamp: the only `time` use in `ahawr_hooks.py` is the 2 s
cache of the thinking flag (`:225-242`), and the trace writes its own timestamp to a file. The only
constant the new block uses is the slot number (`CACHE_PROMPT_SLOT = 0`, `:36-38`).

### 5. Hermes route vs the Claude route

- **Hermes route.** The gateway maps every runner provider to an Anthropic Messages endpoint
  (`ahawr-runner/src/ahawr_runner/hermes_gateway.py:33` `BASE_URL_VAR = "ANTHROPIC_BASE_URL"`,
  `:35` `API_MODE = "anthropic_messages"`, `:59-66` catalog from the profile's base url), and the
  profile base url for provider `local` is `http://litellm:4000` (`.env.example:327`,
  `provider_registry.py:158`). LiteLLM then matches the model name to the `"*"` entry
  (`litellm/config.yaml:16-22`) and calls `LLAMACPP_API_BASE` (`docker-compose.yml:554`, default
  `http://host.docker.internal:8080/v1`; the runner's context probe uses port 8033,
  `docker-compose.yml:171`), with `/v1/messages` rewritten to `/v1/chat/completions`
  (`litellm/config.yaml:44`). The hooks of item 4 apply to it.
- **Claude route.** Roles whose provider has no LiteLLM block ("anthropic") use the Anthropic
  credential and go to Anthropic directly (`.env.example:305,310-311`; `ahawr-runner/README.md:360`: "A Reviewer with
  `provider=anthropic` went to Anthropic with the OAuth token, and none of its traffic reached the
  local server"). The `anthropic/claude-*` entries in `litellm/config.yaml:26-30` are commented out,
  so the Claude path does not currently run through LiteLLM. For a request that does (a model name
  starting with `claude`), the local-only tweaks — the new `cache_prompt` block included — are skipped
  by the gate at `litellm/ahawr_hooks.py:283`, while `move_mid_system_messages` (`:270`) still runs.
`provider_registry.py:158` writes `ANTHROPIC_BASE_URL` from the provider row, and `:203` reports the
same variable as the provider's endpoint.

### 6. Numbers from the trace the repository already holds

`litellm/trace/cache_trace.jsonl` (30,369 lines; written by the litellm container through the mount
`docker-compose.yml:569`), read line by line:

- 28,459 requests (`93.7%`) are a pure extension of the previous request of the same conversation
  (`first_diff` null), 1,202 lines say "new conversation", and 29,167 lines carry a comparison with a
  previous request (`grep -c '"tools_changed"'`). Of those 29,167 pairs, 708 diverge mid-history
  (`2.4%`).
- Of those 708: 535 diverge in the last message (`from_end 1`), 75 three messages from the end, the
  deepest 61 messages from the end (2 at 61, 2 at 59, 1 at 57; `from_end 41` occurs 5 times); median
  `redo_tokens_est` 2,401, mean 3,236, max 30,768. Everything before the divergence still matches the
  cached prefix.
- `tools_changed` true in 15 requests (`grep -c '"tools_changed": true'`), 14 of them among the 708
  mid-history diffs; `thinking_off` true in 24,490 requests vs false in 5,879, i.e. 757 changes of the
  flag across the trace (each change alters the rendered prompt unless the same-prefix template
  (`docs/thinking-control.md:95,111`) is mounted).
- Typical diff text: the previous turn's `<system-reminder>\n<total_tokens>...` block replaced by
  the compaction marker or a resume notice (e.g. `first_diff 66`, `"CRITICAL: Respond with TEXT ONLY"`).

## Answers to the task questions

1. **Does `cache_prompt` and a stable slot reach llama-server for the Hermes route?** It did not, and
   it still does not in the live container. The hooks can now send the pair
   (`litellm/ahawr_hooks.py:304-308`), but `AHAWR_CACHE_PROMPT` is unset in `docker-compose.yml`, so
   the flag is off and the deployed path sends nothing. `prompt_cache_key` stays dropped
   (`litellm/config.yaml:22`) with `drop_params: true` (`:41`). **Hypothesis:** the transactional cache
   of the prod llama-server ("variant F") engages only when the request carries `cache_prompt` and a
   fixed `id_slot`; whether LiteLLM forwards those two keys inside `extra_body`, or whether the patched
   server defaults to slot 0 without them, is outside the repository and was not measured
   ("Measure before/after" gives the two checks that settle it).
2. **Does repository code change the prompt prefix between turns?** Only two things do: the always-on
   folding of mid-conversation system messages into user turns (`ahawr_hooks.py:174-189`), and the
   thinking switch in `extra_body` (`:289-295`), which the same-prefix chat template neutralises. The
   new `cache_prompt` block (`:304-308`) touches no message text, and is off by default. The
   prefix-stabilising hooks are OFF by default (`AHAWR_STABLE_PREFIX` unset,
   `AHAWR_DROP_HISTORY_THINKING` 0 in compose). No hook injects per-turn ids or timestamps. The trace
   shows the message list is a pure extension in 93.7% of local requests, and 76% of the remaining
   diffs sit in the last message.

## Changes in the LiteLLM hooks (this task)

One gated block, one constant, no config edit. `git diff --stat -- litellm/` reports
`litellm/ahawr_hooks.py | 13 +` (13 added, 0 removed) and the 6 added lines in
`litellm/config.yaml` are the OpenCode upstream entry another mission had already put there — this
task touched no YAML.

Before (`litellm/ahawr_hooks.py:293-296`, the tail of the non-claude branch: the last `extra_body`
write was the thinking switch at `:287-292`, and no request ever carried a cache field):

```python
            # Flag AHAWR_DROP_HISTORY_THINKING=1 (default 0): do not carry earlier steps' thinking in the context.
            if os.environ.get("AHAWR_DROP_HISTORY_THINKING", "0") == "1" and isinstance(data.get("messages"), list):
                data["messages"], _ = drop_history_thinking(data["messages"])
            # Flag AHAWR_CACHE_TRACE=1 (default 0): log where this request stops matching the previous one (cache_trace.py).
```

After (`:299-308`, plus the constant at `:36-38`):

```python
            # Flag AHAWR_CACHE_PROMPT=1 (default 0): ask llama-server for its prompt cache
            # on the fixed slot, the pair the operator probes send (alt_cache_test.py,
            # profile_prefill.sh). An unpatched llama.cpp ignores unknown fields, so the
            # flag is a no-op there; the Hermes route only, inside the non-claude gate.
            if os.environ.get("AHAWR_CACHE_PROMPT", "0") == "1":
                extra = data.get("extra_body")
                extra = dict(extra) if isinstance(extra, dict) else {}
                extra.setdefault("cache_prompt", True)
                extra.setdefault("id_slot", CACHE_PROMPT_SLOT)
                data["extra_body"] = extra
```

Why this shape:

- `AHAWR_CACHE_PROMPT` defaults to `"0"`, like every other hook flag: with the flag off the block is
  never entered, the request dict is returned exactly as before, and the behaviour is byte-for-byte
  unchanged. `litellm/test_ahawr_hooks.py:558-589` pins both sides — flag off means no `extra_body`
  at all, flag on means the two fields, and a `claude*` model stays untouched.
- The merge is the same pattern the thinking switch uses (`:290-295`), so a request that already has
  `extra_body` keeps its `chat_template_kwargs`; `setdefault` does not overwrite a value the caller
  set. Slot `0` is the one the operator probes use (`data-tables/ops/profile_prefill.sh:31`).
- Only the Hermes route is affected: the block sits inside the `if not ... startswith("claude")`
  gate (`:283`).
- **Hypothesis, not verified here:** LiteLLM merges `extra_body` into the body sent to
  `/v1/chat/completions`, and `drop_params: true` (`litellm/config.yaml:41`) drops parameters the
  provider does not know, not unknown keys inside `extra_body`. The LiteLLM package exists only
  inside the `ahawr-litellm` container (`litellm/Dockerfile:9`), so neither claim could be read from
  source on this host. If the forwarding does not happen, the flag is inert and harmless.
- `additional_drop_params: ["prompt_cache_key"]` (`litellm/config.yaml:22`) is deliberately left
  alone: it drops the Anthropic field Claude Code sends, which is a different thing from the
  llama-server cache request.

Still open: `AHAWR_STABLE_PREFIX=1` / `AHAWR_DROP_HISTORY_THINKING=1` in the compose would move the
variable inserts out of the prefix and drop old thinking blocks; that is a compose decision, not a
code change, and this task does not flip it. `CLAUDE_RUNNER_PROVIDER_LOCAL__DISABLE_PROMPT_CACHING=1`
only changes what Claude Code sends, not what llama-server receives.

## Changes in Hermes (operator)

Hermes' own request template lives outside `D:\n8n`, so the repository cannot change it. These are the
rules the operator applies on the agent/server side, each with the repo-side piece that already
supports it.

1. **Keep the system prompt identical every turn.** The trace shows no diff at message 0 in any of the
   708 mid-history divergences (`litellm/trace/cache_trace.jsonl`, Analysis), so on the LiteLLM path the
   system text is already stable; Hermes must be confirmed the same way by dumping two consecutive
   bodies (section A). The gateway config the runner writes is stable per session:
   `ahawr-runner/src/ahawr_runner/hermes_gateway.py:79-99` (`render_config`: providers,
   `model.context_length`, `compression.threshold_tokens` at `:94`, `platform_toolsets` at
   `:98-99`) and `:132-137` (`fingerprint` restarts the gateway only when one of those values
   changes). What varies turn to turn is what the agent puts into the messages.
2. **Put the per-turn variable text at the tail of the last turn, not in the first.** The date, the
   token counter, the run id and the attempt number are exactly the parts that change each turn
   (item 6: 391 of the 708 diffs are a `<total_tokens>` block being replaced in place). The repo-side
   equivalent already exists as `move_variable_reminders_to_tail`
   (`litellm/ahawr_hooks.py:102-165`), gated by `AHAWR_STABLE_PREFIX` (default 0, not set in
   `docker-compose.yml`); the same rule for Hermes means Hermes appends its counters after the
   conversation instead of writing them into the opening turn.
3. **Do not change the tool list mid-session.** `tools_changed` is true in 15 of the 30,369 trace
   lines (14 of them mid-history). The runner fixes the tool set per session with
   `CLAUDE_RUNNER_HERMES_TOOLSETS` (`docker-compose.yml:195`, default `terminal,file,web`), which
   reaches the config as `platform_toolsets.api_server` (`api.py:547-549`, `hermes_gateway.py:98-99`).
   A tool set that grows mid-session is the second-largest prefix breaker after the reminder swap.
4. **Send the cache request with the slot the probes use**: `cache_prompt: true` plus `id_slot: 0`, the
   pair `data-tables/ops/profile_prefill.sh:31` and `data-tables/ops/queue_watch.py:231-233` already
   send when they talk to llama-server directly. **Hypothesis:** the patched "variant F" server keys
   its transactional cache on that slot, and a request with no `id_slot` still lands in slot 0
   (`data-tables/ops/pause_profile.log:28` answers `"id_slot":0`); neither was measured here. The repo
   mirror of this item is the flag `AHAWR_CACHE_PROMPT` (off by default).

## Apply

Commands listed here; none of them were run by this task, and a Worker has no `docker`.

1. Put the flag next to the other hook flags in the litellm service, after
   `docker-compose.yml:563`:
   ```yaml
      # 1 = ask llama-server for its prompt cache on slot 0 (ahawr_hooks.py, AHAWR_CACHE_PROMPT)
      - AHAWR_CACHE_PROMPT=${AHAWR_CACHE_PROMPT:-1}
   ```
   and set `AHAWR_CACHE_PROMPT=1` in `.env` (or keep the compose default and flip it to `-0` to turn
   it off).
2. The environment is fixed when the container is created, so a plain restart keeps the old
   environment. Recreate it through the runner, not with `docker`
   (`host_actions.py:103-115`: action `recreate` = `docker compose up -d --no-deps <service>`, service
   `litellm` = container `ahawr-litellm`, tier `CONFIRM`):
   ```
   curl -sS -X POST http://127.0.0.1:8700/v1/host-actions \
     -H "Authorization: Bearer $CLAUDE_RUNNER_API_KEY" \
     -H "Content-Type: application/json" \
     -d '{"action":"recreate","service":"litellm","reason":"AHAWR_CACHE_PROMPT added to the compose env"}'
   ```
   The record comes back `"status":"pending"`; the operator confirms it in the dashboard
   (`POST /api/host-actions/<id>/confirm`, `dashboard.py:465`), and the task reads the outcome later
   with `GET /v1/host-actions/<id>`. `HOST_ACTIONS` must be on for the route to answer
   (`host_actions.py:79` reads it; it is empty in `.env.example:174`).
3. Turn on the prefix flags in the same recreate if the goal is the 4.4 k checkpoint loss too:
   `AHAWR_DROP_HISTORY_THINKING=1` (`docker-compose.yml:560`, default `0`) and `AHAWR_STABLE_PREFIX=1`
   (not in compose at all, so it needs the same insert as item 1). They change prompt content, so
   measure them separately (next section), not together with the cache flag.
4. Rollback: set the flag to `0` and recreate — with the flag off the hook returns the request dict
   exactly as before, so nothing else needs reverting.

## Measure before/after

**Before** — the numbers the repository already holds (Analysis section, no fresh measurement):
median `redo_tokens_est` 2,401 across 708 mid-history diffs of 30,369 trace lines; seven collapse
tasks restore 4,381-4,383 of 8,908-12,455 tokens, cache share 0.352-0.492, 13.9-25.6 s of prompt eval
each; 55 `erased invalidated context checkpoint` lines in `data-tables/ops/_llama_full.log`.

**After** — one Worker session, flag on, nothing else changed, same model:

1. Two consecutive bodies of that session with the section-A route A, and the llama lines of the same
   two requests from section B. `grep -o '"cache_prompt":[^,]*' /d/rag-tmp/hermes-cache/litellm.log |
   head -3` shows whether LiteLLM kept the field; if it is absent the flag never reaches the server and
   the rest of the measurement is moot.
2. Server-side share with the script of section B: `task %d prompt_n %d cache_n %d share %.3f`. The
   number to compare is the share of the *second* request of a session that previously sat in the
   0.35-0.49 cluster.
3. The checkpoint side: `grep -c 'erased invalidated context checkpoint'` in the new llama log, and
   the restored `n_past` values — the 4,381-4,383 cluster is the thing that should move up.
4. The message-list side stays in `litellm/trace/cache_trace.jsonl`: median `redo_tokens_est` for the
   same window, computed the same way as in the trace section. It measures the request, not the
   server's reuse, so it answers "did the prefix stop changing", while 2 and 3 answer "did the server
   reuse the prefix".

A control that needs no code change and no restart: `python data-tables/ops/alt_cache_test.py
<label>` already sends `cache_prompt: true` straight to port 8033 (`alt_cache_test.py:9-10`); its
`timings` line gives `prompt_n` and `cache_n`. If the direct probe shows a share and the LiteLLM body
does not, the difference is LiteLLM's forwarding, not the server.

Compare only a session of the same model with the flag on and off; the seven collapse tasks in the
before numbers are grouped by their shared restored prefix (4,381-4,383), not by a session id, so they
are a baseline, not a matched pair.

Everything goes to `D:\rag-tmp\hermes-cache` (MSYS `/d/rag-tmp/hermes-cache`); its `README.txt`
names the files. A Worker has no docker, so these commands run on the operator host, and a task
that needs the dumps states them as a prerequisite ("operator copy at D:\rag-tmp\hermes-cache").
No command here prints a key: secrets are blanked by the redaction step before anything is saved.

### A. Two consecutive request bodies of one Hermes session

**Route A — the LiteLLM container log.** `ahawr-litellm` (`docker-compose.yml:548`) is the
container that builds the body, so its log is the shortest way to get two bodies of the same
session:

```
docker logs --since 30m ahawr-litellm > /d/rag-tmp/hermes-cache/litellm.log 2>&1
grep -c 'chat/completions' /d/rag-tmp/hermes-cache/litellm.log
```

If the count is 0, the log level of the container does not print the body. LiteLLM 1.102.1 is
pinned (`litellm/Dockerfile:6`); the shape of the body lines could not be checked here because the
package is not present on this host (`python -c "import litellm; print(litellm.__file__)"` → `None`,
an empty namespace directory, no module code), and `LITELLM_LOG` appears nowhere in the repository
(`grep -rn "LITELLM_LOG" --include='*.yml' --include='*.py' --include='*.md' .` matches only this
document). So `LITELLM_LOG=DEBUG` is a *hypothesis* — run the grep above first, and if it returns 0,
the level has to be set in the container environment through the compose file and applied with
`POST /v1/host-actions`, not with `docker` from a task.

Split the log into conversations and write the last two requests of the chosen one. The grouping
key is the first message plus the model: the trace hashes the first two messages
(`litellm/cache_trace.py:73-75`), and a reminder folded into turn 1 changes that hash, so two turns
of one session would be split into two groups. Argument 1 is the log, argument 2 the output
directory; the optional argument 3 is one of the conversation keys the script prints, and without it
the longest conversation is used:

```
python - /d/rag-tmp/hermes-cache/litellm.log /d/rag-tmp/hermes-cache <<'PY'
import hashlib, json, re, sys

SECRET = re.compile(r"api_key|apikey|authorization|master_key|secret|token", re.I)

def redact(obj):
    if isinstance(obj, dict):
        return {k: "<redacted>" if SECRET.search(k) else redact(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        return re.sub(r"Bearer [A-Za-z0-9._-]+|sk-[A-Za-z0-9._-]+", "<redacted>", obj)
    return obj

bodies = []
for line in open(sys.argv[1], encoding="utf-8", errors="replace"):
    m = re.search(r"(\{.*\})\s*$", line)
    if not m:
        continue
    try:
        body = json.loads(m.group(1))
    except ValueError:
        continue
    if isinstance(body, dict) and "messages" in body:
        bodies.append(redact(body))

def conv_key(body):
    # shortcut: keys on the first message only. The trace keys on the first two messages
    # (litellm/cache_trace.py:73-75), and a reminder folded into turn 1 changes that key, so
    # two turns of one session would land in two groups. Upgrade: group by session id when
    # the gateway dump (route B) is present.
    head = str((body.get("messages") or [{}])[0].get("content", ""))[:80]
    return hashlib.sha1((head + "|" + body.get("model", "")).encode("utf-8", "replace")).hexdigest()[:12]

groups = {}
for body in bodies:
    groups.setdefault(conv_key(body), []).append(body)
print("bodies with messages:", len(bodies), "| conversations:", len(groups))
for key, items in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:8]:
    print(" ", key, len(items), "requests, last has", len(items[-1].get("messages", [])), "messages")
items = max(groups.values(), key=len) if len(sys.argv) < 4 else groups.get(sys.argv[3], [])
if len(items) < 2:
    sys.exit("not enough requests for that conversation; pick a key printed above")
for n, body in enumerate(items[-2:], 1):
    with open("%s/req%d.json" % (sys.argv[2], n), "w", encoding="utf-8") as handle:
        json.dump(body, handle, ensure_ascii=False, indent=1)
print("wrote req1.json and req2.json")
PY
```

Re-runnable proof. A two-line log `/tmp/split-test/litellm.log` holds two bodies of one
conversation: system `You are Hermes. Date: 2026-12-05`, then the user turn `Fix the board queue.`
in request 1 and the same turn with `\n<reminder>Reply with the verdict.</reminder>` appended in
request 2, plus `tools`, `api_key: sk-secret-1234567890`, `request_id`. Running the heredoc above on
it (third argument omitted) prints, verbatim:

```
bodies with messages: 2 | conversations: 1
  d5ab39b7bc14 2 requests, last has 4 messages
wrote req1.json and req2.json
```

with `d5ab39b7bc14` passed as the third argument the same two files are written; with a wrong key the
script exits `not enough requests for that conversation; pick a key printed above`.
`grep -c 'sk-secret' req1.json req2.json` → `req2.json:0`, `req1.json:0`; the field reads
`"api_key": "<redacted>"`.

**Route B — the gateway's session API** (host ports, no docker; Hermes gateway port 8642,
`hermes_gateway.py:29`, `docker-compose.yml:463`; these are the paths the runner already uses,
`ahawr-runner/src/ahawr_runner/hermes_session.py:31,44`):

```
HERMES=http://host.docker.internal:8642
SESSION=<session id of the run>
curl -s -H "Authorization: Bearer $API_KEY" "$HERMES/api/sessions/$SESSION" > /d/rag-tmp/hermes-cache/hermes_session.json
curl -s -H "Authorization: Bearer $API_KEY" "$HERMES/api/sessions/$SESSION/messages?order=oldest&limit=500" > /d/rag-tmp/hermes-cache/hermes_messages.json
```

The session totals carry `input_tokens`, `output_tokens`, `cache_read_tokens`,
`cache_write_tokens` (`hermes_session.py:28`). *Hypothesis*, never measured: for a local llama
model those two cache fields are 0, so they cannot confirm a cache hit; record them anyway.
Route B gives the message list Hermes keeps, not the exact body: only route A shows what
llama-server actually received.

**Route C — the trace the container already writes** (`AHAWR_CACHE_TRACE=1`,
`docker-compose.yml:561`, mounted to `./litellm/trace`, `:571`):

```
cp litellm/trace/cache_trace.jsonl /d/rag-tmp/hermes-cache/cache_trace.jsonl
```

It carries fragments, not bodies: `first_diff`, `at_char`, `old`, `new`, `redo_tokens_est`
(`litellm/cache_trace.py:113-119`). Enough to say *where* the prefix breaks; not enough to diff
the whole request.

### B. The llama-server lines for the same two requests

```
docker logs --since 30m llama-cpp-server > /d/rag-tmp/hermes-cache/llama_cache.log 2>&1
grep -E 'new prompt, n_ctx_slot|cached n_tokens|prompt eval time|restored context checkpoint' \
  /d/rag-tmp/hermes-cache/llama_cache.log
```

The container is named `llama-cpp-server` and lives in a separate compose file
(`ahawr-runner/docs/board-ops-notes.md:332-333`). Shapes verified in the staged log
`data-tables/ops/_llama_full.log`:

```
5870:...slot   operator(): id  0 | task 0 | new prompt, n_ctx_slot = 131072, n_keep = 0, task.n_tokens = 12253
5871:...slot   operator(): id  0 | task 0 | cached n_tokens = 0, memory_seq_rm [0, end)
453: ...slot print_timing: id  0 | task 5 | prompt eval time =   72980.25 ms / 23255 tokens (   3.14 ms per token,  318.65 tokens per second)
7500:...slot   operator(): id  0 | task 2212 | restored context checkpoint (pos_min = 4380, pos_max = 4380, n_tokens = 4381, n_past = 4381, size = 166.843 MiB)
```

`prompt_n` = `task.n_tokens`; `cache_n` = `task.n_tokens` minus the token count of the `prompt eval
time` line (the tokens llama.cpp did *not* evaluate), and the checkpoint line's `n_past` is the
length of the prefix it could restore. The mapping is checked on one task: task 2212 has
`task.n_tokens = 11970` (`_llama_full.log:7490`), `cached n_tokens = 4381` (`:7509`) and
`prompt eval time = ... / 7589 tokens` (`:7547`); 11970 − 7589 = 4381, exactly the cached line.
This build prints no `prompt_n`/`cache_n` names —
`grep -c 'prompt_n\|cache_n' data-tables/ops/_llama_full.log` → `0`, which matches
`docs/hermes-dashboard-parity.md:237-246`.

The slot API answers only `n_prompt_tokens` and `is_processing` on `GET /slots?model=NAME`, and
`GET /slots/N` is 404 (`data-tables/ops/_patch_slot_cache_router.py:2-4`). Two ports exist:
LiteLLM talks to 8080 (`docker-compose.yml:554`), `data-tables/ops/slot_cache.py:43` defaults to
8033 — check which one answers before quoting numbers from it.

### C. The config and flags that shape the prompt

```
grep -n 'AHAWR_' docker-compose.yml > /d/rag-tmp/hermes-cache/flags.txt
```

The whole `docker-compose.yml` range 548-571 is *not* safe to copy: it contains
`LITELLM_MASTER_KEY=${LITELLM_MASTER_KEY:-sk-ahawr-local-change-me}` (`:553`) and
`LLAMACPP_API_KEY=${LLAMACPP_API_KEY:-none}` (`:555`). The `AHAWR_` grep gives 63 lines; three of
them name a key variable with an empty default (`:197`
`CLAUDE_RUNNER_HERMES_GATEWAY_KEY=${AHAWR_HERMES_GATEWAY_KEY:-}`, `:204` and `:212`
`...STRATA_API_KEY:-}`), never its value.

The live values of the flags are in the container environment, which a Worker may not read; the
compose defaults are `AHAWR_DROP_HISTORY_THINKING=0` (`:560`), `AHAWR_CACHE_TRACE=1` (`:561`),
`AHAWR_COMPACTION_THINKING_OFF=1` (`:563`), and `AHAWR_STABLE_PREFIX` is not set at all, so it is
off (item 4 above).

The prompt-shaping config comes from three places, and each is dumped separately into
`hermes_config.json`:
- the gateway `config.yaml` the runner writes (`hermes_gateway.py:79-99`, written at `:177-178`
  under `settings.data_dir / "hermes-home"`, `api.py:543`): provider list, `model.context_length`,
  `compression.threshold_tokens`, `platform_toolsets.api_server` (which tool set, hence tool order);
- the mission's `hermes_config` row (model names per role, `api.py:541-547`);
- the llama preset section and the mounted chat template: the operator's source is
  `/d/OpenAIProjects/llama.cpp/docker-entrypoint.sh` and `llama/templates/qwen38-same-prefix.jinja`
  (`ahawr-runner/docs/board-ops-notes.md:455-490`).

No keys: dump the keys' *names*, not their values.

## Analysis

At the time of writing the staging folder holds only its README:

```
ls -la /d/rag-tmp/hermes-cache
total 4
drwxrwxrwx 1 root root  512 Dec  5 14:11 .
-rw-r--r-- 1 node node 1849 Dec  5 14:11 README.txt
```

Evidence note: this document is untracked in git — `git status --porcelain docs/hermes-prompt-cache.md`
→ `?? docs/hermes-prompt-cache.md` — so `git diff --check` on it is a no-op and proves nothing about
its content. The two sections this task added are cited by line instead: `153` (`## Operator data
collection`) and `346` (`## Analysis`).

So the body diff cannot be run yet. Exactly what is missing, and what each file unlocks:

| file | status | without it you cannot say |
|---|---|---|
| `req1.json`, `req2.json` | absent | which field of the body changes between two turns of one session (system prompt, memory block, date/reminder, tool order, request id) |
| `llama_cache.log` of those same two requests | absent | the real `cache_n`/`prompt_n` of the pair, i.e. whether the prefix llama.cpp restored is the whole prompt or a part of it |
| `hermes_config.json` | absent | whether the tool set, context length or compression threshold changed between the two turns |
| `flags.txt` | absent | whether `AHAWR_STABLE_PREFIX` / `AHAWR_DROP_HISTORY_THINKING` were on in that window |
| `notes.txt` | absent | which session and run the dumps belong to, so the numbers cannot be tied to a Worker |

The diff and the ratio, to run the moment the files are present (both scripts below were tested
on synthetic input and on the staged log):

```
python - /d/rag-tmp/hermes-cache/req1.json /d/rag-tmp/hermes-cache/req2.json <<'PY'
import json, sys
A = json.load(open(sys.argv[1], encoding="utf-8"))
B = json.load(open(sys.argv[2], encoding="utf-8"))
ma, mb = A.get("messages", []), B.get("messages", [])
for key in sorted(set(A) | set(B)):
    if key != "messages":
        print("%s: %s" % (key, "same" if A.get(key) == B.get(key) else "DIFFERENT"))
first = next((i for i in range(min(len(ma), len(mb))) if ma[i] != mb[i]), None)
if first is None:
    print("messages: pure extension, whole prefix of", len(ma), "messages still matches")
else:
    a, b = ma[first], mb[first]
    print("first differing message:", first, "of", len(mb), "(from_end", len(mb) - first, ")")
    for field in sorted(set(a) | set(b)):
        x, y = str(a.get(field, "")), str(b.get(field, ""))
        if x != y:
            at = next((i for i in range(min(len(x), len(y))) if x[i] != y[i]), min(len(x), len(y)))
            print("  field %s differs at char %d, length %d -> %d" % (field, at, len(x), len(y)))
PY
```

On the synthetic pair of the paragraph above, the same script prints, verbatim:

```
api_key: same
model: same
request_id: DIFFERENT
tools: DIFFERENT
first differing message: 1 of 4 (from_end 3 )
  field content differs at char 20, length 20 -> 65
```

`api_key: same` is not informative — the redaction blanks it before the comparison, so only
`tools`, `model` and top-level keys carry real signal here. Message 1, the user turn of the previous
request, gained the reminder text at char 20. In the trace this shape is 173 of the 708 mid-history
diffs (`from_end` > 1); the more common 535 change the last message (`from_end 1`). Either way
llama.cpp can reuse only the messages before the first difference, so a change at message 1 costs
everything after it.

```
python - /d/rag-tmp/hermes-cache/llama_cache.log <<'PY'
import re, sys
prompt, ev = {}, {}
for line in open(sys.argv[1], encoding="utf-8", errors="replace"):
    m = re.search(r"task (\d+) \| new prompt, n_ctx_slot = \d+, n_keep = \d+, task\.n_tokens = (\d+)", line)
    if m: prompt[int(m.group(1))] = int(m.group(2))
    m = re.search(r"task (\d+) \| prompt eval time =\s+([\d.]+) ms /\s+(\d+) tokens", line)
    if m: ev[int(m.group(1))] = ev.get(int(m.group(1)), 0) + int(m.group(3))
pairs = [(t, prompt[t], ev[t]) for t in prompt if t in ev and prompt[t]]
for t, n, e in pairs:
    print("task %d prompt_n %d cache_n %d share %.3f" % (t, n, n - e, (n - e) / n))
PY
```

**The "before" numbers**, taken from the artifacts the repository already holds (not from a fresh
dump of the two bodies — that is the part still missing):

- Staged llama log `data-tables/ops/_llama_full.log`: 344 tasks where a `new prompt ...
  task.n_tokens` line pairs with a `prompt eval time` line; median cache share **0.995**, max 0.999,
  min −0.001. Prompt-eval time over all 757 `prompt eval time` lines (746 distinct tasks) is
  3,151.5 s; 338 of those lines took more than 2 s each (2,557.7 s, 81.2% of the total). Eleven tasks
  have two `prompt eval time` lines (a task that restarted mid-prompt), so their eval tokens are
  summed, which is why task 0 reads `cache_n −15`.
- The share collapses in one cluster: seven tasks restore exactly 4,381-4,383 tokens and re-evaluate
  the rest. `prompt_n / eval / cached / share`: `task 11858 12455 / 8072 / 4383 / 0.352` (eval 25.6 s),
  `task 11379 12179 / 7796 / 4383 / 0.360` (24.7 s), `task 13000 12116 / 7733 / 4383 / 0.362` (24.2 s),
  `task 2212 11970 / 7589 / 4381 / 0.366` (22.9 s), `task 5951 11781 / 7398 / 4383 / 0.372` (22.5 s),
  `task 8567 10992 / 6609 / 4383 / 0.399` (20.3 s), `task 5031 8908 / 4525 / 4383 / 0.492` (13.9 s).
  Two more outliers: `task 97 32442 prompt / 17949 eval / 14493 cached / 0.447`, and `task 3206
  12288 / 12288 / 0 / 0.000` — the cold first request of a conversation.
- The restored checkpoints say the same thing: `restored context checkpoint (... n_past = 4381 ...)`
  (`_llama_full.log:7500`), `n_past = 4383` (`:9824`, `:10618`, `:14147`, `:17685`, `:18089`, `:18783`),
  `n_past = 17148` (`:10401`), `n_past = 44075` (`:17415`) — the server restores a prefix of about
  4.4 k tokens where it was sent 12 k. And it says *why* the older prefix is lost: task 5031's log
  walks `checking checkpoint with [56406, 56406] against 4570...` down to `[4382, 4382]`, then
  `erased invalidated context checkpoint` for each of the eight longer checkpoints
  (`_llama_full.log:9815-9832`). Across the whole log there are 55 such erase lines: a previously
  cached 56 k-token prefix is thrown away because the new request no longer shares its first 4,383
  tokens.
- The trace `litellm/trace/cache_trace.jsonl` (30,369 lines, first ts 1791802946.5, last
  1795590245.3, i.e. 2026-10-12 to 2026-11-25): 28,459 requests (93.7%) are a pure extension of the
  previous request, 1,202 are the first request of a new conversation, and **708 diverge
  mid-history**: 535 in the last message (`from_end 1`), 173 later in the history. Not one of the
  708 has `first_diff == 0` — the system message never changes. `kind_new` is
  `user:text+tool_result` in 679 of them and `user:text` in 29. 15 lines report `tools_changed`
  (14 of them also diverge mid-history); median `redo_tokens_est` 2,401, mean 3,236, max 30,768.
  The Oct 13 snapshot `docs/cold-prefill/partB-cache-trace-snapshot.jsonl` (1,271 lines) has the
  same median redo.
- Inside those 708 diffs the text at `at_char` is the injected block, not the tool list: 391 records
  show the previous turn's `<system-reminder>\n<total_tokens>14917718 tokens left</total_tokens>`
  replaced at the same offset by the compaction prompt `CRITICAL: Respond with TEXT ONLY. Do NOT
  call any tools.` (the marker `litellm/ahawr_hooks.py:35`, detected at `:260`; the text itself comes
  from the harness, not from the hook). The median-redo record is exactly such a swap: conversation
  `b8fa397f4886`, model `qwen3.8-27b-gsq-rco-iq2-s-mtp`, message 66 of 67 (`from_end 1`,
  `at_char 530`), `redo_tokens_est 2401` of 264,954 characters. Two records are a
  content-representation flip (`{"content": [{...}]` versus `{"content": "..."`): hypothesis, the
  chat template may render both the same, but the serialized prefix the trace sees changes either
  way.

**Root cause, as far as the repository allows — three links, each with its own evidence:**

1. The LiteLLM path as deployed never asks for the transactional cache: no `cache_prompt`, no
   `id_slot` in the body, `prompt_cache_key` dropped (`litellm/config.yaml:22`,
   `additional_drop_params`). So llama.cpp's ordinary per-slot prefix reuse is all there is, and that
   reuse cuts at the first differing token. Since this task the hook can send the pair behind
   `AHAWR_CACHE_PROMPT` (`litellm/ahawr_hooks.py:304-308`); the flag is unset, so nothing reaches the
   server, and by itself it would not repair link 2 — a cache keyed on a prefix that stops matching at
   4.4 k still redoes the rest (reasoning from the trace, not a measurement).
2. The prefix diverges inside a user turn, not in the system prompt: 0 of the 708 trace diffs sit at
   message 0, 679 sit on a user turn that carries `tool_result` blocks, and 391 of those show the
   appended block changing — `<system-reminder>\n<total_tokens>…` in the previous request, the
   compaction prompt `CRITICAL: Respond with TEXT ONLY` in the next. Mid-system messages are folded
   into the last user turn on every request by `move_mid_system_messages`
   (`litellm/ahawr_hooks.py:174-189`, called unconditionally in `async_pre_call_hook`, `:270`);
   `AHAWR_STABLE_PREFIX`, the flag that would move the variable parts to the tail
   (`:275`, default `0`), is not set in `docker-compose.yml`. That is where the server's restored
   prefix stops: ≈4.4 k of ≈12 k, and the checkpoint log shows 56 k-token checkpoints being erased.
3. The redo is real and costly: the seven collapse tasks re-evaluate 4,525-8,072 tokens each
   (13.9-25.6 s of prompt-eval time per request, at ≈320 tokens/s).

**What is missing to name it without a hypothesis**: the two bodies of one session
(`req1.json`, `req2.json`) and the llama lines of those same two requests (`llama_cache.log`), plus
`flags.txt` to show which hooks were on in that window and `notes.txt` to tie them to a run. Until
those four files are in the folder, "the injected reminder/compaction block, not the missing cache
request, is what costs the 7-8 k redo tokens" is supported by the trace, the checkpoint sizes and
the eval times, but not measured on one pair of requests.

## What was not checked

- No request was sent to LiteLLM or llama-server, so `prompt_n` / `cache_n` from llama-server logs
  ("до/после" numbers) are not available here; they need the operator's server logs.
- The `AHAWR_CACHE_PROMPT` block was never exercised against a running llama-server: the flag is off in
  the live container, and the test (`litellm/test_ahawr_hooks.py:558-589`) asserts the request dict the
  hook returns, not the body that arrives at the server. No `POST /v1/host-actions` was sent and no
  container was recreated by this task.
- LiteLLM's internal handling of unknown parameters (`drop_params`, `extra_body`) was read from the
  config and hooks only, not from the LiteLLM source, which lives only in the container.
- What the Hermes agent itself sends (its own request template, `hermes_config` rows) is outside
  `D:\n8n`; the repo-side evidence is only the gateway catalog (`hermes_gateway.py:53-66`).
- The trace counts come from `litellm/trace/cache_trace.jsonl` written on 2026-11-25, a mixed
  Claude Code/Hermes window, not one Hermes session; per-session Hermes-only numbers are not split out.
- Route A was never run on a real body log: the litellm package is not on this host (see section A),
  so the `grep -c 'chat/completions'` count and the `LITELLM_LOG=DEBUG` setting are unverified until
  the operator runs them inside the container.
- The staged llama log `data-tables/ops/_llama_full.log` carries task numbers but no session or body,
  so the seven collapse tasks in the Analysis section are grouped by the shared restored prefix length
  (4,381-4,383 tokens), not by a session id. That they are seven different Worker sessions is
  inference from the matching prefix size, not a measurement.
