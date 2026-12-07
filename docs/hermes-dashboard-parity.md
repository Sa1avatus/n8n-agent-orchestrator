# Hermes dashboard parity

Research for porting the summary line and the step timeline of the run view from the Claude Code
dashboard to the Hermes dashboard. It answers one question per field: **which function and line
compute it, and where the value comes from**. No code change is made by this pass.

Citations are against the live runner files in `ahawr-runner/src/ahawr_runner/` (the dashboard that
renders Claude Code runs). The task scope names the tree `claude-runner/src/claude_runner/...`; that
code is staged at `scratchpad/ct/claude-runner/`, where the same functions sit at different offsets.
Every line number below was re-checked with `grep -n` / `sed -n` on the live files (2026-12-04).

The **Hermes** and **action** columns are now filled. Every Hermes cell cites the API field plus the
gateway version, with evidence as a file:line in the installed gateway source (`/opt/hermes`, version
`0.21.3` per `pyproject.toml:5` and `GET /health`), a fixture in `ahawr-runner/tests/test_dashboard.py`,
or the live probes below. The gateway serves no OpenAPI schema (`/openapi.json` → 404), so the payload
field lists of `_session_response` / `_message_response` are the authority; anything resting on
inference is marked *hypothesis*.

## Summary fields

| field | Claude Code source (file:line) | Hermes 0.21.3 (API field, evidence) | action |
|---|---|---|---|
| turns | `dashboard.html:1411` renders `${m.turns} turns`; the counter is `build()` `dashboard.html:1326` (`if (e.kind === "prompt") turn++;`), returned `dashboard.html:1343`. The run row also carries `num_turns` (`run_views.py:80`, `runs.py:416`) but the strip counts prompt events, not that field | `api_call_count` is the only counter (`api_server.py:2709`, column `hermes_state_common.py:371`, counted from `api_calls` at `agent/background_review.py:737`); no turns counter exists, user turns are `role: "user"` rows (`_message_response` `api_server.py:2722-2725`); fixture `test_dashboard.py:218` asserts `num_turns == 2` at `:316` | show as approximate — it counts API calls, not user turns; count `role: "user"` messages if true turns are needed |
| steps | `dashboard.html:1411` renders `${t.steps} steps`; `t.steps++` in `totals()` `dashboard.html:1352`, over the step map built in `build()` `dashboard.html:1315-1316`; step events emitted by `StepTracker` (`events.py:209`, emitted `events.py:256` and `events.py:285`) | no step field in either payload (`api_server.py:2705-2710`, `:2723-2726`); one assistant message is one model request, steps derived in `hermes_entries` (`sources.py:309`, entry `:330-343`); fixture asserts the kind sequence `prompt, thinking, tool_use, step, …` (`test_dashboard.py:275-284`) | show — derived from assistant messages, reliable one step per request |
| in tokens ("in 6.71M") | `dashboard.html:1413` renders `tok(totalIn)`; `totalIn = t.input + t.cacheRead + t.cacheWrite` at `dashboard.html:1391`; summed per step `dashboard.html:1352`, replaced by the run's result events `dashboard.html:1359-1362`; raw usage `_usage_tokens()` `events.py:200-206` | `input_tokens` on the session (`api_server.py:2707`, column `hermes_state_common.py:349`), session-wide totals only, never per request; fixture `test_dashboard.py:218` asserts `tokens.input == 3000` (`:309-315`) | show as approximate — session totals, not the run's share |
| out tokens ("out 16.6K") | `dashboard.html:1413` renders `tok(t.output)`; summed `dashboard.html:1352`, replaced `dashboard.html:1362`; raw `events.py:205` | `output_tokens` session total (`api_server.py:2707`, column `:350`); per message `token_count` (`api_server.py:2724`, fixture `test_dashboard.py:231` → `sources.py:333`) | show — session total for the summary, per step from `token_count` |
| reasoning tokens | `dashboard.html:1413` renders it only when `t.reasoning` is set; set only on the Hermes path in `totals()` `dashboard.html:1363-1364` (the Claude Code path never sets it) | `reasoning_tokens` (`api_server.py:2708`, column `:353`), carried as `tokens.reasoning` (`sources.py:435`); per message only the reasoning text exists, no count (`api_server.py:2725`) | show — session total, Hermes runs only as today |
| cache hit % ("cache hit 64%") | `dashboard.html:1414`; computed `dashboard.html:1392` (`hit = round(cacheRead / totalIn * 100)`, null when `totalIn` is 0); cacheRead/cacheWrite summed `dashboard.html:1352` / `dashboard.html:1361`, raw `events.py:202-203` | `cache_read_tokens` / `cache_write_tokens` (`api_server.py:2708`, columns `:351-352`), read `sources.py:433-434` | show as approximate — a nonzero cache depends on the upstream provider reporting it (*hypothesis*) |
| tok/s | `dashboard.html:1415`; computed `dashboard.html:1393` (`tps = genOut / (gen / 1000)`); `gen` / `genOut` accumulated per step `dashboard.html:1353-1355`; per-step `generation_ms` / `tokens_per_s` from `StepTracker._close()` `events.py:230` and `events.py:240`, with the think-leak guard `events.py:233-238` and the bound `MAX_PLAUSIBLE_TPS` `events.py:26` | no generation timing anywhere; the runner approximates from the message span (`duration_ms` `sources.py:338`, `tokens_per_s` `sources.py:341`, flagged `"approximate": True` `sources.py:335`); fixture asserts `tokens_per_s == 4.0` and `approximate is True` (`test_dashboard.py:287`) | show as approximate — end-to-end span speed, prompt processing included |
| cost | `dashboard.html:1416`; chosen in `totals()` `dashboard.html:1367` (prefers `S.run.cost_usd`, falls back to the last result's `cost_usd`); the run's share computed by `run_cost()` `runs.py:103-110`, applied `runs.py:1097`, stored in the run row `runs.py:414`; raw result field `claude_cli.py:449` | `actual_cost_usd` preferred, `estimated_cost_usd` fallback (`api_server.py:2708-2709`, columns `:361-362`), read `sources.py:398-399`; an estimate is listed in `approximate_fields` (`sources.py:401-405`; fixture `test_dashboard.py:316` and `:321`) | show — exact when `actual_cost_usd` is set, show as approximate when only the estimate exists |
| context size | `dashboard.html:1417` renders `r.context_tokens`; run row field `runs.py:417`, set `runs.py:1120` from `final_context_tokens()` `claude_cli.py:403-412` | nothing in `_session_response`: only the `has_system_prompt` / `has_model_config` booleans (`api_server.py:2716-2717`); the runner derives prompt tokens ÷ `api_call_count` (`_context_tokens()` `sources.py:60-73`, line `:73`), fixture `test_dashboard.py:320` | show as approximate — the derived figure, or the real window from the llama-server probe (`context_probe.py:68`) |
| tools count ("tools 120") | `dashboard.html:1418` renders `Object.keys(m.tools).length`; the tool map is built in `build()` `dashboard.html:1318-1319` from `tool_use` / `tool_result` events (one id per call, so the count is distinct calls) | `tool_call_count` counts calls, not distinct names (`api_server.py:2707`, column `:348`; kept separate from `api_calls` in the usage rollup, `agent/insights.py:325`); `tool_names` is a DB column (`:386`) but absent from the payload — verified against `_session_response` safe keys (`api_server.py:2705-2710`) | show as approximate — the call count, or distinct names parsed from the messages (`sources.py:318-329`) |
| RAG ("RAG none") | `dashboard.html:1422` emits `ragStat(m, r)`; `ragStat()` `dashboard.html:1458-1475` (worker/reviewer only); blocks parsed by `ragBlocks()` `dashboard.html:1291-1307` into `m.rags` in `build()` `dashboard.html:1335-1342` | the gateway has no RAG field: the prompt text is only inside the message `content` (`api_server.py:2723`), which the page clips at `MAX_TEXT` (`events.py:24`, `:34`); the runner counts blocks and tool searches over the fetched messages (`_rag_counts()` `sources.py:383-396`, `_search_calls()` `sources.py:399-419`) | show — exact for the messages the dashboard read; "not detected" instead of "none" when the read stopped at the `MAX_MESSAGES` bound (`sources.py:562`) |
| wall time | `dashboard.html:1412`; computed `dashboard.html:1395`: `t.durationMs` (sum of result `duration_ms`, `dashboard.html:1368`) else `(end - started_at) * 1000`, `end` at `dashboard.html:1394` | `started_at` / `ended_at` (`api_server.py:2706`, columns `:344-345`) and `last_active` (`:2709`, column `:368`); `_duration_ms()` `sources.py:51`; fixture asserts the open-session span (`test_dashboard.py:318`, `:326`) | show — exact from the session timestamps |
| api time | `dashboard.html:1412` renders `t.apiMs`; chosen `dashboard.html:1369` (`S.run.api_ms` else `result.duration_api_ms`); run row `runs.py:415`, the run's share computed `runs.py:1091-1096`; raw `events.py:153`, `claude_cli.py:450` | none: no timing key in the session payload (`api_server.py:2705-2710`) or the message payload (`:2723-2726`); the messages table stores only `timestamp` (`hermes_state_common.py:391-412`) | not available — see "Not available in Hermes" for the candidate sources |
| live flag | assigned on the poll `dashboard.html:1278` (`S.live = data.live`), poll cadence `dashboard.html:1288` (1 s while active, 8 s otherwise); rendered as the live row `dashboard.html:1547-1549` (kind label + elapsed `ms((now - lb.started) * 1000)`); body key `"live"` `run_views.py:94` and `run_views.py:128`; the block built by `LiveBlock` `events.py:165`, returned by `EventStore.read()` `events.py:389-397`, gated by `settings.live_tokens` `claude_cli.py:163` | sessions and messages are a snapshot: `_summary` reports `"live": False` (`sources.py:440`), the events body `"live": None` (`sources.py:498`); deltas exist only on the run SSE stream (`api_server_runs.py:106`, `message.delta` `:612`) | not available from the session API; show it by subscribing to the SSE stream instead |
| step timings (timeline lanes, tooltip, step panel) | tooltip `dashboard.html:1439` (`step N · duration · TTFT · out · tok/s`); model wait/generation lanes `dashboard.html:1441-1442` from `duration_ms` / `ttft_ms` (`dashboard.html:1438`); tool lanes `dashboard.html:1444-1448`; axis `dashboard.html:1450-1453`; timeline step rows `dashboard.html:1528` (`≈` when `approximate`), detail bits `dashboard.html:1518-1527`; step panel `dashboard.html:1592-1607` (`1604` Total duration, `1605` TTFT, `1606` Generation, `1607` Throughput); values computed in `StepTracker._close()` (`events.py:226` `duration_ms`, `events.py:228` `ttft_ms`, `events.py:230` `generation_ms`, `events.py:240` `tokens_per_s`) | only the timestamp span per step (`sources.py:330-343`; fixture `duration_ms == 10_000` at `test_dashboard.py:286`); a tool's `duration` is on the SSE `tool.completed` event (`api_server_runs.py:47-48`); no first-token or generation split anywhere in the payload | show as approximate — span durations; TTFT and the generation split are not available |

`dashboard.py` computes none of these numbers — it relays: `list_runs` `dashboard.py:479`,
`fetch_events` `dashboard.py:574`, the events route `run_events` `dashboard.py:636`. The body
(`run`, `events`, `next`, `live`) is built in `run_views.py:118-128`. The run row comes from
`runs.py public()` (`runs.py:395-417`), the step events from `events.py`, and the aggregates on the
summary line are computed in the dashboard JavaScript: `build()` `dashboard.html:1310`, `totals()`
`dashboard.html:1349`, `renderHead()` `dashboard.html:1388`, `renderOverview()` `dashboard.html:1426`,
`ragStat()` `dashboard.html:1455`.

## The example line, element by element

`2 turns · 119 steps in 6.71M · out 16.6K cache hit 64% tools 120 RAG none`

The strip is the `<div class="stats glass">` at `dashboard.html:1410`, written by `renderHead()`
(`dashboard.html:1388`);
each element is a separate `<span class="stat">`, so "119 steps in 6.71M" is two adjacent spans, not
one string.

| element of the line | the span that renders it | the value behind it |
|---|---|---|
| `2 turns` | `dashboard.html:1411` `<b>${m.turns}</b> turns` | `m.turns`, the `turn` counter `dashboard.html:1326` — one `kind: "prompt"` event per user turn |
| `119 steps` | `dashboard.html:1411` `<b>${t.steps}</b> steps` | `t.steps++` `dashboard.html:1352`, counting `kind: "step"` entries of the step map `dashboard.html:1315-1316` |
| `in 6.71M` | `dashboard.html:1413` `in <b>${tok(totalIn)}</b>` | `totalIn` `dashboard.html:1391` = input + cacheRead + cacheWrite; `tok()` abbreviates to `6.71M` |
| `out 16.6K` | `dashboard.html:1413` `out <b>${tok(t.output)}</b>` | `t.output` summed `dashboard.html:1352`, replaced by result usage `dashboard.html:1362` |
| `cache hit 64%` | `dashboard.html:1414` `cache hit <b>${hit}%</b>` | `hit` `dashboard.html:1392` = `cacheRead / totalIn * 100`, rounded; shown only when `hit != null` |
| `tools 120` | `dashboard.html:1418` `tools <b>${Object.keys(m.tools).length}</b>` | distinct tool ids in the map built `dashboard.html:1318-1319` |
| `RAG none` | `dashboard.html:1422` → `ragStat(m, r)` `dashboard.html:1458-1475` | for Hermes the badge reads the backend counts, not the page's own parse: chunks when a block is in the stored messages (`_rag_counts()` `sources.py:383-396`), searches when the run ran `ahawr-search` (`_search_calls()` `sources.py:399-419`), "not detected" when the read hit the `MAX_MESSAGES` bound, "none" only after a full read (`sources.py:556-562`); the worker/reviewer gate is unchanged |

Parts of the same strip that the example line does not show: wall and api time (`dashboard.html:1412`,
only when `wall` is truthy), tok/s (`dashboard.html:1415`, only when `tps` is truthy), cost
(`dashboard.html:1416`), context (`dashboard.html:1417`, only when `r.context_tokens` is set),
reasoning tokens (`dashboard.html:1413`, Hermes runs only).

## Producer side: where each number on the line comes from

- **Turn events** — the user prompt arrives as `kind: "prompt"`; the RAG blocks are parsed out of it by
  `ragBlocks()` (`dashboard.html:1291-1307`) on the marker `=== RETRIEVED CONTEXT profile=… request=…
  chunks=N ===`.
- **Step events** — `StepTracker` (`events.py:209-294`): one step per `message_start` when token
  deltas are streamed (`events.py:251-262`), otherwise one step per assistant message
  (`events.py:275-291`). `_close()` (`events.py:220-241`) writes `duration_ms`, `ttft_ms`,
  `generation_ms` and `tokens_per_s`; `events.py:233-238` drops the speed when a proxy buffered the
  reply (the first token then equals the last, so nothing is measurable).
- **Tokens per step** — `_usage_tokens()` (`events.py:200-206`) maps `input_tokens`,
  `cache_read_input_tokens`, `cache_creation_input_tokens`, `output_tokens`.
- **Result event** — normalised at `events.py:144-157` into `num_turns`, `cost_usd`, `duration_ms`,
  `duration_api_ms`, `usage`, `model_usage`; `claude_cli.py:448-450` stores the same fields in the
  run's details.
- **Run row** — `runs.py:395-417` exposes `cost_usd` (414), `api_ms` (415), `num_turns` (416),
  `context_tokens` (417). The run's *share* of the session-wide cost and API time is computed by
  `run_cost()` (`runs.py:103-110`) at `runs.py:1091-1097`, because Claude Code reports cumulative
  figures when a session is resumed.
- **Live block** — `LiveBlock` (`events.py:165`) keeps the block currently being generated from token
  deltas, keeping only the newest `MAX_TEXT` characters; it is served on the events body
  (`run_views.py:128`) and polled by the dashboard (`dashboard.html:1274-1288`).

## Hermes evidence behind the filled Hermes column

Hermes **0.21.3** (release 2026.9.14) is installed in the runner container, source under
`/opt/hermes/...`. The gateway serves no OpenAPI schema (see "Hermes API surface"), so every claim
here is backed by the field list of the installed source; anything resting on inference is marked
*hypothesis*.

| field | what the gateway exposes (file:line) | what the runner already derives | still open |
|---|---|---|---|
| turns | `api_call_count` is the only call counter: session safe keys `api_server.py:2709`, column `hermes_state_common.py:371`; no prompt counter exists, user turns are `role: "user"` rows (`_message_response` `api_server.py:2721-2727`) | mapped to `num_turns` in `_summary` `sources.py:425` | `api_call_count` counts API calls, not user turns |
| steps | no step field; one assistant message is one model request (`hermes_entries` def `sources.py:288`, `step += 1` `sources.py:309`) | steps already built in `hermes_entries`, step entry `sources.py:330-343` | distinct from `tool_call_count` (`api_server.py:2707`, column `:348`), which counts calls |
| in / out tokens | `input_tokens`, `output_tokens` on the session (`api_server.py:2707`, columns `hermes_state_common.py:349-350`) | read into the token block `sources.py:431-435` | session-wide totals, never per request |
| reasoning tokens | `reasoning_tokens` (`api_server.py:2708`, column `:353`) | carried as `tokens.reasoning` `sources.py:435` | per message only the reasoning text exists, not a count (`api_server.py:2725`) |
| cache hit | `cache_read_tokens` / `cache_write_tokens` (`api_server.py:2708`, columns `:351-352`) | read `sources.py:433-434` | whether a local model reports nonzero cache depends on the upstream provider (*hypothesis*) |
| tok/s | none. Approximation from the message span: `duration_ms` `sources.py:338`, `tokens_per_s` `sources.py:341`, both under `"approximate": True` `sources.py:335`; the fixture asserts `tokens_per_s == 4.0` and `approximate is True` (`test_dashboard.py:287`) | step duration from the previous message's timestamp (`previous` `sources.py:296`, span `sources.py:336-338`) | prompt processing is inside the span, so the speed is end-to-end, not generation-only |
| cost | `actual_cost_usd` preferred, `estimated_cost_usd` fallback (`api_server.py:2708-2709`, columns `:361-362`), read `sources.py:398-399`; an estimated cost is listed in `approximate_fields` `sources.py:401-405` | already shown as `≈` by the timeline bits `dashboard.html:1524` | `cost_status` / `cost_source` columns exist (`:363-364`) but are not in the payload (*hypothesis*: deliberately not exposed) |
| context size | nothing in `_session_response`: only the `has_system_prompt` / `has_model_config` booleans (`api_server.py:2716-2717`) | derived as prompt tokens per call by `_context_tokens()` `sources.py:60-73`, attached `sources.py:428`, flagged approximate `sources.py:402-404` | the real window comes from the llama-server probe: `ctx_from_models` `context_probe.py:44`, `probe_context` `context_probe.py:68` |
| tools | `tool_call_count` counts calls (`api_server.py:2707`, column `:348`), surfaced as `tool_call_count` `sources.py:438`; `tool_names` exists in the DB (`:386`) but is absent from the payload (verified: not among the `_session_response` safe keys, `api_server.py:2705-2710`; *hypothesis*: deliberately not exposed) | distinct tool entries built from `tool_calls` / `tool_name` `sources.py:318-329` and `sources.py:351` | names per session are not exposed by the gateway |
| RAG | the user turn text is in `content` (`api_server.py:2724`), so blocks survive only while the prompt text is kept; messages carry `_compressed_summary` (`hermes_state_common.py:410`) and `compacted` (`:412`) | `ragBlocks()` `dashboard.html:1291-1307` parses the marker from the prompt text | *hypothesis*: after compaction the text is replaced, so "RAG none" and "RAG compressed" cannot be told apart |
| wall time | `started_at` / `ended_at` (`api_server.py:2706`, columns `:344-345`), `last_active` (`:2709`, column `:368`) | `_duration_ms()` `sources.py:51`, mapped to `created_at` / `finished_at` / `updated_at` `sources.py:417-421` | — |
| api time | none: neither the session payload (`api_server.py:2705-2710`) nor the message payload (`api_server.py:2723-2727`) carries a timing field; the messages table stores only `timestamp` (`hermes_state_common.py:391-412`) | — | see "Not available in Hermes" |
| live flag | sessions and messages are a snapshot: `_summary` reports `"live": False` `sources.py:440`, the events body `"live": None` `sources.py:498`; deltas exist only on the run SSE stream `GET /v1/runs/{run_id}/events` (`api_server_runs.py:106`): `message.delta` `api_server_runs.py:612`, `tool.started` / `tool.completed` `api_server_runs.py:47` | consumed by the runner's own stream reader `hermes_run.py:177` (`stream_events`) | the live row needs a stream subscription, not the session snapshot |
| step timings | per step the timestamp span only (`sources.py:330-343`); tool duration is on the SSE payload (`tool.completed` → `duration`, `api_server_runs.py:47`) | timeline `≈` marks come from `approximate` (`dashboard.html:1524`, `dashboard.html:1528`) | no first-token or generation split anywhere in the payload |

## Hermes API surface (what the installed gateway exposes)

Reachability probes run from this container on 2026-11-22 and re-run on 2026-12-04 with the same
answers (no key was read, printed or used):

```bash
curl -s -m 5 http://127.0.0.1:8642/openapi.json    # -> 404: Not Found  (no OpenAPI schema is served)
curl -s -m 5 http://127.0.0.1:8642/health         # -> {"status":"ok","platform":"hermes-agent","version":"0.21.3"}
curl -s -m 5 http://127.0.0.1:8642/api/sessions   # -> {"error":{...,"type":"gateway_auth_error","code":"gateway_auth_failed"}}
curl -s -m 5 http://127.0.0.1:8642/v1/models      # -> same gateway_auth_error
```

`/health` needs no key; sessions, messages and model listings require the gateway key, so the one live
session and its messages could not be read here. The gateway URL is loopback-only inside the runner
container (`docker-compose.yml:198`); the dashboard uses the host form (`docker-compose.yml:457`).

Routes registered in the handler table: `/v1/runs`, `/v1/runs/{run_id}`, `.../events`, `.../approval`,
`.../steer`, `.../stop` (`api_server_runs.py:105-109`); sessions and messages are served by
`_handle_session_messages` (`api_server.py:2934`).

Session payload, verbatim safe keys (`api_server.py:2703`, keys at `:2705-2710`): `id`, `source`,
`user_id`, `model`, `title`, `started_at`, `ended_at`, `end_reason`, `message_count`,
`tool_call_count`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cache_write_tokens`,
`reasoning_tokens`, `estimated_cost_usd`, `actual_cost_usd`, `api_call_count`, `parent_session_id`,
`last_active`, `preview`, `_lineage_root_id`, `pinned`, `archived`, `hidden`, plus the
`has_system_prompt` / `has_model_config` booleans (`api_server.py:2716-2717`).

Message payload, verbatim safe keys (`api_server.py:2721-2727`): `id`, `session_id`, `role`, `content`,
`tool_call_id`, `tool_calls`, `tool_name`, `timestamp`, `token_count`, `finish_reason`, `reasoning`,
`reasoning_content`, `display_kind`. No usage, no timing, no cost per message.

Run status payload: `object`, `run_id`, `status`, `updated_at`, `created_at`, `usage`, `output`,
`error`, `pending_steer`, `session_id` (`api_server_runs.py:133-142`). Run usage is the session total,
not a per-request figure: `_USAGE_FIELDS` maps `input_tokens` / `output_tokens` / `total_tokens` from
the session's prompt/completion totals (`api_server_runs.py:41`). SSE events carry `tool.started`
(preview), `tool.completed` (`duration`, `error`) and `reasoning.available`
(`api_server_runs.py:46-49`), plus `message.delta` (`api_server_runs.py:612`).

Underneath, the sessions table (`hermes_state_common.py:328-386`, `tool_names` at `:386`) holds the
same counters plus `billing_*` (`:358-360`), `cost_status` / `cost_source` (`:363-364`),
`last_activity_at` (`:368`) and `api_call_count` (`:371`); the messages table
(`hermes_state_common.py:391-412`) has no usage or timing columns, and `session_model_usage`
(`hermes_state_common.py:420-434`, upsert SQL `hermes_state_usage.py:52`, "per-(model, provider, task)
delta" at `hermes_state_usage.py:371`) aggregates per model and billing class, not per call.

The runner already reads this surface: `HermesSource` `sources.py:361`, `hermes_entries`
`sources.py:288-346`, `_summary` `sources.py:393-440`, and the engine-side note in
`hermes_session.py:1-5` ("the run events stream carries no reasoning and no per-request usage") with
`TOTAL_FIELDS` at `hermes_session.py:28` and `fetch_messages` / `fetch_totals` at
`hermes_session.py:31` and `:44`. Fixtures that pin this shape: `test_dashboard.py:215-219`, the step
and timing assertions in `test_hermes_entries_steps_tools_and_timing` (`test_dashboard.py:273-291`).

## Stop for Hermes

Short answer: **a run can be stopped — `POST /v1/runs/{run_id}/stop`; a session has no stop
endpoint.** The dashboard's `hermes:<id>` cards are sessions, so the dashboard refuses to cancel
them; the gateway serves no OpenAPI schema (`/openapi.json` → 404, probes above), so the evidence
here is the installed gateway source, version 0.21.3, read from the host copy at
`/opt/hermes/gateway/platforms/...` (no key was used; no non-GET route was called).

**Runs: yes.**
- Route table `api_server_runs.py:105-109` ends with
  `("POST", "/v1/runs/{run_id}/stop", self._handle_stop_run)`; the named entry
  `("run_stop", ("POST", "/v1/runs/{run_id}/stop"))` is at `api_server.py:86`, and the handler
  docstring says `"""POST /v1/runs/{run_id}/stop — interrupt a running agent."""`
  (`api_server_runs.py:863`).
- Parameters: only the path `run_id`; auth is the gateway key (`permission="stop"` in
  `_load_owned_run`, `api_server_runs.py:694-713`). No query or body parameters.
- Expected response: `{"run_id": run_id, "status": "stopping"}` (`api_server_runs.py:883`); a run
  already in a terminal status returns its stored status unchanged (`:869-870`); a run with no live
  agent or task in that gateway process answers `409` `run_not_active` (`:871-874`). The interrupt
  itself is `request_hard_interrupt(agent, "Stop requested via API")` (`:879`) plus a reap of that
  run's background processes (`:882`).
- The `run_id` must be a gateway-registered run: ids are minted as `run_<uuid>`
  (`api_server_runs.py:450`); a session id is never a valid `run_id` there.
- The runner already uses this route: `hermes_run.cancel_run`
  (`ahawr-runner/src/ahawr_runner/hermes_run.py:212-218`) POSTs `/v1/runs/{run_id}/stop` and
  requires `run_id` in the response; `hermes_engine.py:120-130` maps runner run ids to those gateway
  run ids so the runner's `POST /v1/runs/{run_id}/cancel` reaches the gateway stop for
  `ENGINE=hermes` runs.

**Sessions: no.** The session route table (`api_server.py:88-96`, registration
`api_server.py:1542-1549`) has create, get, delete, fork, chat, chat/stream, model-lock — no
stop/cancel/interrupt route exists for a session.
- `DELETE /api/sessions/{session_id}` (`api_server.py:2923-2928`) deletes the DB row and answers
  `{"object": "hermes.session.deleted", "id": ..., "deleted": true}`; it does not touch a live chat
  task.
- The `/stop` in the gateway README (`README.md:156`, "Interrupt current work ... `/stop` or send a
  new message") is the CLI TUI command, not an HTTP route.
- The only thing that interrupts a live run behind a session is its SSE stream closing:
  `api_server.py:3242` logs "Session SSE client disconnected; interrupted live run %s". No route
  triggers this.

That is the whole reason of the dashboard's 400: ids starting with `hermes:` are session ids
(`sources.py:469`), the runner-side `cancel` in `sources.py:223` targets the Claude-runner API only,
and `dashboard.py:645-648` answers "Hermes sessions are stopped in Hermes itself" (same code in the
staged copy, `scratchpad/ct/claude-runner/src/claude_runner/dashboard.py:550-557`).

**Alternatives to stop a Hermes session (no session endpoint exists):**
1. Runner-managed sessions (a board mission): the board Stop button posts
   `/api/board/missions/{id}/stop?confirm=true` (`board_actions.js:402-403`), and for
   `ENGINE=hermes` the runner cancel reaches the gateway run stop as above. This needs nothing
   extra on the Hermes side.
2. Stop the n8n execution: in the n8n UI open Executions → the running execution → the Stop button.
   n8n's REST API has a stop endpoint for a running execution
   (`POST /api/v1/executions/{executionId}/stop` per the n8n docs) — not verified from here: this
   worker had no network to docs.n8n.com and n8n :5678 answered nothing to curl, so the operator
   should confirm it against the installed 2.37.4 before relying on the API form.
3. Operator command (heavy, container-wide): `data-tables/ops/_restart_queue_at_end.sh` already
   runs `docker stop` then `docker start n8n-autonomous-agents` when executions still run
   (`ahawr-runner/docs/guards-notes.md:903`, steps 23-30). A plain `docker stop
   n8n-autonomous-agents` ends every execution in flight at once; use it only at a queue boundary.

Verification note: `curl -s http://127.0.0.1:8642/openapi.json | grep -oiE
'"/[^"]*(stop|cancel|interrupt)[^"]*"'` returns nothing because the gateway has no OpenAPI schema
(404), so the route table cited above is the authority.

## Not available in Hermes — where the number could come from

| missing field | why it is not in Hermes (evidence) | proposed source |
|---|---|---|
| real per-step API time (`api_ms`) | no timing field in the session or message payload (`api_server.py:2705-2710`, `api_server.py:2723-2727`); messages store only `timestamp` (`hermes_state_common.py:391-412`) | llama-server slot timings (`prompt eval` / `prompt_n`, `cache_n` — field names are build-dependent, *hypothesis*; the report `docs/mission-reports/T017-mission-report-ru.md:259-260` cites `timings.prompt_n`) or a LiteLLM post-call callback in the proxy (`litellm/config.yaml:39` already registers `ahawr_hooks.proxy_handler_instance` and `think_leak_guard.think_leak_guard`) |
| first token (TTFT) and the generation split (`generation_ms`) | the message payload has `finish_reason` and `token_count` only (`api_server.py:2723-2727`) | LiteLLM callback timing (same hook file), or the SSE stream's `message.delta` timestamps (`api_server_runs.py:612`) as a coarse approximation |
| per-step input / cache tokens | only session totals exist (`api_server.py:2707-2708`); the usage table is per model, not per request (`hermes_state_common.py:420-434`) | LiteLLM response usage via a callback, or the existing per-request prefix trace `litellm/cache_trace.py:78` (`record`), appended to `cache_trace.jsonl` by `_write` (`litellm/cache_trace.py:127-136`) (keys seen in `litellm/trace/cache_trace.jsonl`: `t`, `conv`, `model`, `n`, `chars`, `tools`, `prev_n`) |
| live state (in-flight step, elapsed ms) | sessions/messages are a snapshot (`sources.py:440`, `sources.py:498`); the run status has no in-flight step fields (`api_server_runs.py:133-142`) | the SSE stream `GET /v1/runs/{run_id}/events` (`api_server_runs.py:106`) with `message.delta` and `tool.started` / `tool.completed`, already read by `hermes_run.py:177` (`stream_events`) |
| context size | no field in `_session_response`; only the `has_model_config` boolean (`api_server.py:2716-2717`) | the llama-server probe is already implemented: `context_probe.py:68` (`GET /v1/models` → `ctx_from_models` `context_probe.py:44`) |
| distinct tool names | `tool_call_count` counts calls (`hermes_state_common.py:348`); `tool_names` exists in the DB (`:386`) but is not in the payload (*hypothesis*: deliberately not exposed) | parse `tool_name` / `tool_calls` from the messages (`api_server.py:2724`), as `hermes_entries` already does (`sources.py:318-329`) |
| cost status / pricing source | `cost_status` and `cost_source` columns exist (`hermes_state_common.py:363-364`) but are absent from the payload safe keys (`api_server.py:2705-2710`) | LiteLLM pricing logs, or add the fields to the payload (a schema change — needs approval before it is attempted) |
| RAG presence for compacted sessions | the user text may be replaced by a compaction summary (`hermes_state_common.py:410`, `compacted` at `:412`) | the LiteLLM request trace (`cache_trace.jsonl`) records the prompt prefix size per turn; a text search over the message content is the fallback already used by `ragBlocks()` (`dashboard.html:1291-1307`) |

## Commands the operator can run to confirm the payloads

The key lives in the host `.env` as `AHAWR_HERMES_GATEWAY_KEY` (`docker-compose.yml:197`) and reaches the
runner as `CLAUDE_RUNNER_HERMES_GATEWAY_KEY`. Run these from the host (the gateway binds to the host at
port 8642); substitute the key from the environment, do not paste it into a report:

```bash
# one session list, trimmed to the fields the gateway actually returns
curl -s "http://127.0.0.1:8642/api/sessions?limit=3&source=api_server" \
  -H "Authorization: Bearer ${AHAWR_HERMES_GATEWAY_KEY}" | head -c 1500

# one session row, then its messages (oldest first, a short page)
curl -s "http://127.0.0.1:8642/api/sessions/<session_id>" \
  -H "Authorization: Bearer ${AHAWR_HERMES_GATEWAY_KEY}" | head -c 1200
curl -s "http://127.0.0.1:8642/api/sessions/<session_id>/messages?order=oldest&limit=5" \
  -H "Authorization: Bearer ${AHAWR_HERMES_GATEWAY_KEY}" | head -c 2000

# a finished run's status and usage (run_id from POST /v1/runs)
curl -s "http://127.0.0.1:8642/v1/runs/<run_id>" -H "Authorization: Bearer ${AHAWR_HERMES_GATEWAY_KEY}"
```

If the gateway is not up, `AHAWR_HERMES_GATEWAY` is `0` by default (`docker-compose.yml:196`) and the
calls above fail with a connection error; the `/health` probe answers only when the gateway process is
running. Message paging uses `limit`, `offset` and `order` (`oldest` / `latest`), read in
`_handle_session_messages` (`api_server.py:2934`).

## RAG for Hermes — the confirmed cause: (d) nothing on the Hermes path calls the retrieval service

Read-only pass of 2026-12-05. Every line quoted below was grepped on this host; the file it came
from is named next to it. No code, no workflow node and no other document was touched: this
section replaces the three earlier candidate write-ups (a), (b), (c) of the same pass.

**Verdict — cause (d), confirmed for every component of the Hermes path that is readable here.**
No component of the Hermes path references `http://ahawr-retrieval:8500` or a `/retrieve` call:
not the run manager the Start nodes execute, not the runner's five Hermes modules, not one node of
the staged live workflow export. The only `/retrieve` callers are the two generic chain nodes
`Retrieve Worker Context` and `Retrieve Reviewer Context`, gated by `Worker Retrieval Enabled?` /
`Reviewer Retrieval Enabled?`. Hermes has no retrieval of its own: a Hermes run carries a RAG
block only if that chain already put it into the `input` the run manager forwards. So "RAG none"
on a Hermes row means the chain's append did not happen for that run (gate false, empty corpora,
or a failed request) — it does not mean the dashboard failed to parse a present block.

| command | output |
|---|---|
| `grep -o -i 'retrieval' data-tables/ops/old_workflows/Hermes_Run_Manager_v5.json \| wc -l` | `0` (the copy of "Hermes Run Manager v5", id `nhjwX1G7FiVTO2Ah`, 37 nodes, `active: false`, `updatedAt: null`) |
| `grep -o 'RETRIEVED CONTEXT' data-tables/ops/old_workflows/Hermes_Run_Manager_v5.json \| wc -l` | `0` |
| `grep -o 'full_input' data-tables/ops/old_workflows/Hermes_Run_Manager_v5.json \| wc -l` | `0` |
| `grep -o '8642' data-tables/ops/old_workflows/Hermes_Run_Manager_v5.json \| wc -l` | `4` — the gateway is reached only by `Start / Resume Run`, `Get Run Status`, `Resume Existing Session`, `Start New Session from Handoff`, `http://host.docker.internal:8642/v1/runs` |
| `python3 -c "print(open('scratchpad/live_run_manager_export.json').read().lower().count('retrieval'))"` | `0` — the run manager that is exported live (`Claude Code Run Manager v1`, id `6WE2ATGEDzUopBJH`, 34 nodes, `updatedAt 2026-09-27T16:15:48.083Z`) contains no retrieval node, no `/retrieve` URL and no `RETRIEVED CONTEXT` header, while it does carry `full_input` (7 times): `Normalize Request` reads `full_input: String(i.full_input ?? '')` and `Retry Controller` rebuilds `input:String($json.full_input||$json.input)`. A run manager forwards the whole input it was handed; it never retrieves on its own. |
| `grep -c -i -E 'retrieval\|8500' ahawr-runner/src/ahawr_runner/hermes_engine.py hermes_events.py hermes_gateway.py hermes_run.py hermes_session.py` | `0` in each of the five files |
| `grep -c '8642' data-tables/ops/wf_before_ahawr-hermes-dashboard-parity.json` | `0` — no node of the live workflow talks to the Hermes gateway |
| `grep -o -i 'ahawr-retrieval' data-tables/ops/wf_before_ahawr-hermes-dashboard-parity.json \| wc -l` | `8`, all of them inside `Constants` or the two chain nodes named below |

The staged live export is `data-tables/ops/wf_before_ahawr-hermes-dashboard-parity.json` — "AHAWR
Workflow", id `7oMrsFqTiYMy0JJN`, 121 nodes, `updatedAt 2026-12-04T04:43:47.788Z`. Parsing its
`nodes` list gives exactly four nodes whose name contains `Retrieval` (`Worker Retrieval Enabled?`
(if), `Reviewer Retrieval Enabled?` (if), `Build Worker Retrieval Request`,
`Build Reviewer Retrieval Request` (code) and two whose name contains `Retrieve`:
`Retrieve Worker Context`, `Retrieve Reviewer Context` (httpRequest), plus
`Attach Worker Context`, `Attach Reviewer Context` (code). No node name contains `hermes`; the
`Architect` path has no retrieval node at all.

**What the manager posts to the gateway, and what it does not.** `Normalize Request` in the
manager copy builds the state the POST bodies read:

```js
  input: String(i.input ?? ''),
  resume_input: String(i.resume_input ?? ''),
```

and `Start / Resume Run` sends `{input, model, provider}` plus `session_id` /
`working_directory`. No retrieval field exists anywhere in that body. On the main-workflow side
the block is inside the item the Start nodes receive: `Build Worker Run Input` appends
`s.retrieval_worker_context ? String(s.retrieval_worker_context) : ''` to `__input` and emits both
`input: … __input` and `full_input: __input`. In the runner the same text is the Hermes prompt —
`_launch` records it as a `prompt` event for every run, Hermes included
(`ahawr-runner/src/ahawr_runner/runs.py:603`
`self.events.add(run_id, {"kind": "prompt", "text": prompt, "resume": resume})`) — so a block that
reached the gateway input would be visible on the Hermes dashboard. It is not, because nothing on
the Hermes path produces it.

## The chain that does call the retrieval service (the only one)

`Worker Retrieval Enabled?` gates on `{{ $('Constants').first().json.retrieval_enabled === true }}`;
`Retrieve Worker Context` posts `{{ $('Constants').first().json.retrieval_url + '/retrieve' }}`;
the reviewer mirror is `Reviewer Retrieval Enabled?` → `Build Reviewer Retrieval Request` →
`Retrieve Reviewer Context` → `Attach Reviewer Context`. `Constants` takes the retrieval values
from the row it selects and from nothing else:

```
Constants:12   const row = rows.find(r => String(r.profile_id ?? '').trim() === 'claude-code' && …)
Constants:1500 retrieval_enabled: __override('retrieval_enabled', __retrievalFlat.retrieval_enabled) && retrievalCorpora.length > 0,
Constants:1501 retrieval_url: String(__override('retrieval_url', __retrievalFlat.retrieval_url)).replace(/\/+$/, ''),
Constants:21   run_manager_workflow_id: "nhjwX1G7FiVTO2Ah"   (default, resolved at :1339 from engine_json)
```

`retrieval_enabled` is therefore a property of the `claude-code` row and of the mission's corpora,
not of any Hermes profile, and the request the chain sends carries
"Only task text and opaque correlation keys … never run/session ids" (the comment at the top of
`Build Worker Retrieval Request`), so a retrieval request cannot be attributed to a run or an
engine.

Node-by-node, as a description only — no patch was written, staged or applied:

| node | field | before | after (proposed, not applied) |
|---|---|---|---|
| `Worker Retrieval Enabled?` / `Reviewer Retrieval Enabled?` | gate | `Constants.retrieval_enabled === true`, derived from the `claude-code` row (`Constants:1500`) | unchanged; the gate has no Hermes branch to add, since the chain is engine-independent |
| `Retrieve Worker Context` / `Retrieve Reviewer Context` | `url` | `retrieval_url + '/retrieve'` | unchanged |
| `Attach Worker Context` / `Attach Reviewer Context` | `retrieval_*_context` | raw `resp.context`, no header | unchanged: the header is written by the service (`retrieval-service/src/ahawr_retrieval/context.py:322-323`, `:361`); writing it here would duplicate it and break `_RAG_START` / `_RAG_END` (`ahawr-runner/src/ahawr_runner/export.py:34-38`) |
| `Build Worker Run Input` / `Build Reviewer Run Input` | `full_input`, `input` | already carry the retrieved context | unchanged |
| `Architect Start` | no retrieval field | none exists (`grep -c 'retrieval_architect'` on the staged export → `0`) | would need a new field: a schema change, not a docs finding |
| the Hermes manager start node | unknown | unknown | cannot be described before/after without a fresh export of `nhjwX1G7FiVTO2Ah` (see operator commands under (b)) |

## How Hermes could search from its own environment

There is no retrieval hook inside Hermes. What the runner configures for the gateway process is
only the tool list and the model:

- `docker-compose.yml:195` `- CLAUDE_RUNNER_HERMES_TOOLSETS=${AHAWR_HERMES_TOOLSETS:-terminal,file,web}`
  — the `terminal` toolset is the shell inside the runner container, the same container that hosts
  the gateway (`docker-compose.yml:198` `CLAUDE_RUNNER_HERMES_GATEWAY_URL=http://127.0.0.1:8642`).
- `ahawr-runner/src/ahawr_runner/hermes_gateway.py:79-98` `render_config` writes only
  `providers`, `model`, `compression` and `platform_toolsets` (`{"api_server": [<toolsets>]}`);
  nothing else is configurable through it, and no MCP server is registered by any readable file.
- The search itself ships as two entry points the container installs
  (`ahawr-runner/pyproject.toml:26-27`): `ahawr-search` → `ahawr_runner.search_cli:main`, and
  `ahawr-mcp-search` → `ahawr_runner.mcp_search:main`, whose `SERVER_NAME = "ahawr-search"` and
  `TOOL_NAME = "ahawr_search"` (`mcp_search.py:20`, `:25`) POST the same
  `url + "/retrieve"` body as the CLI (`search_cli.py:82-88`), with no caller identity in the body.

So the only Hermes-side search a run can perform is the shell command `ahawr-search`
(`ahawr-search "words" --k 8`) through the `terminal` toolset, or — if an MCP server is
registered, which no readable file does — the `ahawr_search` tool. The `web` toolset is Hermes'
own internet search, not the ahawr corpus, and `docs/hermes-engine.md:33-39` states that the main
workflow reaches Hermes only through the run manager id, never through a retrieval call.

**What the Hermes search metric should count.** Count Hermes tool-call names from the gateway
session messages: the runner already turns them into `tool_use` entries with a name
(`hermes_session.py:160-169` → `_tool_name`, `:91-92`), and `sources.py` keeps
`tool_call_count` (`:454`) separately from the names. A Hermes run's `ahawr-search` count is the
`tool_use` entries whose name is `ahawr_search`, or whose `Bash` input's first word is
`ahawr-search`. Do not count ahawr-retrieval request logs: every `/retrieve` hit lands in the
service's request store, including the workflow chain's two calls, and neither the chain's body
nor the CLI's carries a run id, engine or caller — `usage.py:466-472` can only correlate requests
to runs by role plus mission/task keys inside a time window. Today's counting for Claude Code runs
works exactly this way: `retrieval-service/src/ahawr_retrieval/usage.py:250-282`
(`opened_files_from_events`) counts `tool_use` events — `ahawr_search_calls += 1` at `:272` for
`mcp__ahawr__ahawr_search` and at `:279` for a Bash command whose first word is `ahawr-search` —
reported as `ahawr_search_calls` (`:439`, summed per profile at `:537`), with the events pulled from
`GET /v1/runs/{run_id}/events` (`:604-610`). The Hermes metric is the same rule applied to the
gateway-derived entries, not a query of the retrieval service.

## Candidate (a) — `retrieval_enabled` in the Hermes profile row: refuted for every readable row, unverifiable for the live row

The example config `hermes_config.example.csv` (semicolon-separated, header line 1: `retrieval_enabled`
24th, `retrieval_corpora_json` 25th, `retrieval_url` 26th) holds four rows and every one sets
`retrieval_enabled=false` with an empty corpora list; there is no `hermes` row in it. The dated
snapshot of the live table, `data-tables/archive-2026-10-15/hermes_config.csv`, has five rows, all
with `retrieval_enabled=true`, `retrieval_url=http://ahawr-retrieval:8500` and
`retrieval_corpora_json=["ahawr-workspace"]`, and only the last carries
`run_manager_workflow_id=6WE2ATGEDzUopBJH`. `ops/hermes_config_before_strata_bench.json` repeats
the `claude-code` row with `true`. So no readable row would turn the chain off, and no readable row
is a Hermes profile: the workflow reads one row (`Constants:12`). The live value cannot be read
from this host — `api.py` exposes no hermes-config route, and the board API returns only
`roles_json` / `features_json`.

Operator command to settle the live value (read-only):

```bash
psql "$N8N_DB_URL" -c 'SELECT profile_id, enabled, retrieval_enabled, retrieval_url,
  retrieval_corpora_json, run_manager_workflow_id
  FROM "data_table_user_1S21PsMqT0FpR7eD";'
```

That table is the one the board store queries (`ahawr-runner/src/ahawr_runner/board_pg.py:58`,
`_HERMES_PROFILE = "claude-code"`). If the row the workflow selects has
`retrieval_enabled = false` or an empty `retrieval_corpora_json`, the chain is off for every run
of that mission and the Hermes "RAG none" line is explained; if it is `true`, (a) is closed and
the answer is the chain never ran for that task.

## Candidate (b) — the run manager drops the block: unverifiable, no live export of the manager

The manager is the workflow the Start nodes execute
(`workflowId = {{ $('Constants').first().json.run_manager_workflow_id }}`, default
`nhjwX1G7FiVTO2Ah`). The only copy of it on this host is the `old_workflows` file quoted above,
which is `active: false` and has no `updatedAt`, so it is not proof of the running definition.
Every Start node's input mapping is empty, so the item the manager gets is whatever the edge
hands it:

```json
"workflowInputs": {"mappingMode": "defineBelow", "value": {}, "matchingColumns": [], "schema": []}
```

and in the staged export the edge is `Build Worker Run Input → Worker Start`.

The narrowest fact that does exist on this host: the manager of the *other* engine is exported live
(`scratchpad/live_run_manager_export.json`, `Claude Code Run Manager v1`, 34 nodes) and its
`Normalize Request` carries `full_input: String(i.full_input ?? '')`, with `Retry Controller`
rebuilding `input:String($json.full_input||$json.input)`. Run managers, as written, hand the whole
prepared input to the runner and contain no retrieval step. What the Hermes manager of id
`nhjwX1G7FiVTO2Ah` does is still unread: no live export of it exists here, and the repo copy
(`old_workflows/Hermes_Run_Manager_v5.json`, 37 nodes, `active: false`) has no `full_input` at all
(its `Normalize Request` reads `input` / `resume_input` only), so the readable copy would drop a
block that the chain had appended.

Operator commands that would make (b) verifiable (write the fresh export beside the older
`scratchpad/live_workflow_export.json`, which is a 2026-10-23 copy of the same workflow id):

```bash
n8n export:workflow --id=7oMrsFqTiYMy0JJN --output=scratchpad/live_workflow_export_t007d.json
n8n export:workflow --id=nhjwX1G7FiVTO2Ah --output=scratchpad/live_hermes_run_manager_export.json
grep -n 'RETRIEVED CONTEXT\|full_input\|"input"' scratchpad/live_hermes_run_manager_export.json
```

Until that export exists, (b) stays open in the strict sense: whether the live Hermes manager reads
`full_input` or only `input`. Nothing here was patched, and the before/after table above is a
description, not a change.

## Candidate (c) — the `ragStat` regex misreads the Hermes message: refuted

`grep -n 'ragStat\|ragBlocks' ahawr-runner/src/ahawr_runner/dashboard.html` gives 1291, 1335,
1342, 1422, 1458; the matcher is `dashboard.html:1292`
`const out = [], re = /^=== RETRIEVED CONTEXT profile=(\S+) request=(\S+) chunks=(\d+) ===$/gm`,
and it only ever sees `kind: "prompt"` entries — which Hermes runs do produce
(`runs.py:603`, `sources.py:319` for gateway messages). Running that regex against the header the
service writes (`context.py:322-323`, `:361`) matches it byte-for-byte; the two Hermes wire
fixtures (`ahawr-runner/tests/test_dashboard.py:229`, `:238`, `:240`) contain no block at all, so
they show the absence of a block, not a failed match.

Operator command to test the "present but unmatched" variant on a real message (the gateway is
loopback-only inside the runner container, `docker-compose.yml:198`; the key comes from the
runner's settings, never pasted here):

```bash
docker exec ahawr-runner sh -c 'curl -s -H "Authorization: Bearer <gateway key>" \
  "http://127.0.0.1:8642/api/sessions/<session_id>/messages?limit=1"' \
  > scratchpad/hermes_user_message_sample.json
grep -c 'RETRIEVED CONTEXT' scratchpad/hermes_user_message_sample.json
```

A `0` closes (c): Hermes sends no block. A `> 0` would mean the runner path, not the regex, is at
fault — check the `MAX_TEXT = 20_000` clip (`events.py:24`, `events.py:34`) and the gateway
compression settings the runner writes (`hermes_gateway.py:94`
`config["compression"] = {"threshold_tokens": trigger}`) before touching the dashboard.

## What is still open

- The live values of `retrieval_enabled`, `retrieval_corpora_json` and `run_manager_workflow_id`
  (operator psql above), and the live definition of `nhjwX1G7FiVTO2Ah` (operator export above).
- Whether the Hermes gateway registers any MCP search server: no readable file registers one, and
  `render_config` (`hermes_gateway.py:79-98`) exposes no field for it.
- Which `run_manager_workflow_id` the live row names: `6WE2ATGEDzUopBJH` (Claude Code manager, the
  one exported live to `scratchpad/live_run_manager_export.json`) or `nhjwX1G7FiVTO2Ah` (the Hermes
  manager, no live export on this host). The psql command in candidate (a) prints it.
