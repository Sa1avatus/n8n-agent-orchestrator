# Executor-neutral role profile format

Defines one role-profile shape for every executor: the Claude runner, the Hermes gateway, and
the future OpenAI Codex CLI executor (mission `ahawr-codex-executor`). The existing
`RoleProfile` is the reference: an empty profile reproduces today's behaviour. Paths are the
real ones (`ahawr-runner/src/ahawr_runner/`); the task's `claude-runner/...` grep paths are the
stale mirror name and do not exist. Evidence for the Hermes rows is in the sections at the end.

## Role profile format (executor-neutral)

One JSON/YAML object per role, stored like `features_defaults.json`. An empty field means
"inherit what the role has today", so a profile carrying only `role` is byte-for-byte today's
behaviour:

| Field | Type | Default | Meaning |
|---|---|---|---|
| `role` | string | required; an unknown role falls back to `generic` (`Settings.profile`, `config.py:1091-1092`) | which role the profile governs |
| `allowed_tools` | list of tool names or patterns | the role's current allow-list (empty today for every role except `reviewer`) | tools the role may use; `Bash(git status *)`-style patterns where the executor supports them |
| `disallowed_tools` | list of tool names or patterns | the role's current deny-list (`DEFAULT_PROFILES`, `config.py:623-640`) | tools or patterns the role must not use; deny is applied before allow, as Claude Code does |
| `toolset` | list, or `""` | `""` = inherit the executor's default tool set | the whole tool family offered to the role (runner `--tools`) |
| `extra_instructions` | string | `""` = none | text appended to the system prompt for this role |
| `max_turns` | int | `0` = no limit | per-run turn budget |
| `budget` | float, USD | `0.0` = no budget | per-run cost budget; cost accounting still uses the provider `PRICE_USD_PER_MILLION_TOKENS` |
| `workdir` | string | `""` = the run's workspace (`CLAUDE_RUNNER_WORKSPACE`, default `/workspace`, `config.py:924`) | the run's working directory |
| `extra_dirs` | list of paths | the role's current add-dirs: empty except `qa_agent` (`/qa-runs`) | folders the role may touch outside `workdir` |
| `secret_denylist` | list of file patterns | `_SECRET_ENV_FILES` (`config.py:85-96`) | files no role may read, turned into `Read(<path>)` deny rules |
| `read_only` | bool | `false` | when true the executor denies the write tools (`Edit`, `Write`, `NotebookEdit` and their equivalents) |

Example: a profile that equals today's Worker behaviour — every field left at its default,
which keeps the role's deny-list instead of replacing it:

```json
{
  "role": "worker",
  "extra_dirs": [],
  "max_turns": 0,
  "budget": 0.0,
  "read_only": false
}
```

## Defaults: an empty profile means today's behaviour

Unset fields inherit the role's `DEFAULT_PROFILES` entry (`config.py:623-640`) and the current
env defaults (`_MAX_TURNS=0`, `CLAUDE_RUNNER_MAX_BUDGET_USD=0.0` `config.py:979`,
`CLAUDE_RUNNER_WORKSPACE=/workspace` `config.py:924`). Per role, today's profile is:

| role | today's defaults |
|---|---|
| `architect` | dontAsk; deny `_READ_ONLY_DENY + _SECRET_DENY` |
| `worker` | bypassPermissions; deny `_SECRET_DENY + _GIT_DENY` |
| `reviewer` | dontAsk; allow `_REVIEWER_BASH_ALLOW`; deny `_READ_ONLY_DENY + _SECRET_DENY + _REVIEWER_BASH_DENY` |
| `qa` | dontAsk; deny `_READ_ONLY_DENY + _SECRET_DENY` |
| `qa_agent` | dontAsk; deny `_READ_ONLY_DENY + _SECRET_DENY`; toolset `Read,Glob,Grep`; add-dirs `/qa-runs` |
| `generic` (fallback) | dontAsk; deny `_READ_ONLY_DENY + _SECRET_DENY` |

`read_only` defaults to `false` for every role: today's read-only roles (`reviewer`, `qa`,
`qa_agent`) reach that state through the deny lists above, and the flag is the format's
shorthand for the same deny list, not a second gate.

## Optional columns in `hermes_config.example.csv`

The settings data table stores the profile as columns on one row per setup (`default`,
`claude-code`, …), semicolon-delimited. Seven optional columns are appended to the shipped
example, each carrying its default so the row behaves exactly as today:

| CSV column | Example value | Default | Effect left at the default |
|---|---|---|---|
| `allowed_tools` | empty | empty | the role keeps its current allow-list (empty except `reviewer`) |
| `disallowed_tools` | empty | empty | the role keeps its current deny-list (`DEFAULT_PROFILES`) |
| `toolset` | empty | empty | the executor's default tool set; the runner `--tools` flag is untouched |
| `extra_instructions` | empty | `""` | nothing is appended to the system prompt |
| `max_turns` | empty | `0` | no turn limit |
| `extra_dirs` | empty | empty | the role's current add-dirs (only `qa_agent` has `/qa-runs`) |
| `role_profile_enabled` | `false` | `false` (off) | the switch is off, so the six columns above are ignored and behaviour is byte-for-byte today's |

`role_profile_enabled` is the per-row switch: while it is `false` the profile columns are
read but not applied. The column names match the format fields above (`toolset` is the
same field the runner exposes as `--tools`).

The operator adds these columns to the **live n8n data table in the n8n interface** (Data
Table → columns), never with SQL: n8n creates table columns only through the UI, and the
workflow reads them by name. Until the columns exist, the rows simply lack them and the
defaults above apply. The example file lists them in the order
`allowed_tools;disallowed_tools;toolset;extra_instructions;max_turns;extra_dirs;role_profile_enabled`
and pads every row to the same field count (48 fields including the header), so a CSV import
does not silently drop trailing columns.

## Workflow change (Hermes_Run_Manager_v5.json)

Read with a script, not as text (`python3 -c "import json; ..."`), because the file is a 77 KB
n8n export. Working copy: `data-tables/ops/old_workflows/Hermes_Run_Manager_v5.json` — 37 nodes,
`active: false`, workflow name `Hermes Run Manager v5`. There is no root copy of this file any
more (CHANGELOG.md:922-923: "Removed from the repository (kept outside git, last present in
`9bf0266`): `AHAWR_v13.json` and `Hermes_Run_Manager_v5.json`, the Hermes-gateway workflow pair"),
and it is **the untracked copy, not the live workflow** (`docs/hermes-engine.md:12-17` still
names the root path `Hermes_Run_Manager_v5.json`; `ls` on the root returns "No such file or
directory", the file now exists only under `data-tables/ops/old_workflows/`): before
writing a patch the anchors below must be re-asserted once against a fresh live export, per the
patch convention. The patch file that will carry
them is `data-tables/ops/role_profile_run_params_patch.py` (same style as the other `*_patch.py`:
idempotent, each anchor asserted exactly once); it is not written by this task.

**No node in this file reads the `hermes_config` table**: `grep -o "hermes_config" … | wc -l` = 0
on the file. The config columns arrive as run parameters from the parent workflow
(`Load Config` → `Build Architect/Worker/Reviewer Run Input` in `AHAWR_Workflow.json`, 5
`hermes_config` references), and the run manager consumes them through the trigger
(`When Executed by Parent Workflow`, `inputSource: passthrough`) → `Normalize Request`. So the
new columns are passed as *run parameters*, and the run manager only needs to read them.

### Nodes that touch the Hermes request (name, type, parameter path, connections)

| Node | Type | Request parameter path | Connections |
|---|---|---|---|
| Normalize Request | `n8n-nodes-base.code` | `parameters.jsCode` (builds the state object) | trigger → this node → `Has Session?` |
| Start / Resume Run | `n8n-nodes-base.httpRequest` | `parameters.jsonBody` (`method: POST`, `specifyBody: json`), `url: http://host.docker.internal:8642/v1/runs` | `Has Session?` (branch 1), `Compression Target?` (branch 1), `Retry Wait` → `Capture Run Response` |
| Get Run Status | `n8n-nodes-base.httpRequest` | `parameters.url` only — no body (`sendBody: false`, method unset → GET) | `Poll Wait` → `Evaluate Status` |
| Resume Existing Session | `n8n-nodes-base.httpRequest` | `parameters.jsonBody` (POST, json), same `/v1/runs` URL | `Compression Target?` (branch 0) → `Capture Run Response` |
| Start New Session from Handoff | `n8n-nodes-base.httpRequest` | `parameters.jsonBody` (POST, json), same `/v1/runs` URL | `Build Compression Handoff` → `Capture Run Response` |
| Hermes Dashboard Login, Get TUI WS Ticket | `n8n-nodes-base.httpRequest` | dashboard port 9119, `sendBody: false` (no body) | compression branch; **no change** |

Values that already come from `hermes_config` through the run input, and the nodes that carry
them: `Normalize Request` (`poll_seconds`, `max_polls`, `max_retries`, `retry_delays`, `model`,
`provider`, `working_directory`), `Poll Wait` (`poll_seconds`), `Retry Controller`
(`max_retries`, `retry_delays`), `Restore Runner State — Status` / `— Run Context` and
`Build Persist State — Run Context` / `— Status` (they re-emit the same fields for the next
round). The profile fields do **not** need to be added to those four state nodes: every body
node reads the profile straight from `$('Normalize Request').first().json` (the same reference
pattern nodes 7 and 32 already use for `working_directory`).

### Node-by-node change (anchor → new text → flag-off behaviour)

Anchors and new texts are the **raw JSON-string form**: every `\n` below is the two-character
escape as stored in the file. All four anchors were counted with the script and occur exactly
once (see the count table below).

1. **Normalize Request** — field `parameters.jsCode`, the state object.
   - Anchor (count 1): `  retry_delay_seconds: 0,\n`
   - New text (the anchor line kept with its two leading spaces, then the seven keys, one per
     line):
     ```
       retry_delay_seconds: 0,\n  role_profile_enabled: String(i.role_profile_enabled ?? 'false').trim().toLowerCase() === 'true',\n  profile_instructions: String(i.extra_instructions ?? '').trim(),\n  profile_toolset: String(i.toolset ?? '').trim(),\n  profile_allowed_tools: String(i.allowed_tools ?? '').trim(),\n  profile_disallowed_tools: String(i.disallowed_tools ?? '').trim(),\n  profile_max_turns: Math.max(0, Number(i.max_turns ?? 0)),\n  profile_extra_dirs: String(i.extra_dirs ?? '').trim(),\n
     ```
   - Flag off: `role_profile_enabled` is `false` (the column is empty or absent), every
     `profile_*` field is `''` / `0`. Nothing else changes, so the request bodies are identical.

2. **Start / Resume Run** — field `parameters.jsonBody`.
   - Anchor (count 1): `  const body = {\n    input: String($json.input || $json.resume_input || ''),\n    model: String($json.model ?? ''),\n    provider: String($json.provider ?? '')\n  };\n  if (sid) body.session_id = sid;\n  if (wd) body.working_directory = wd;\n  return body;`
   - New text: the same, with `const profile = $('Normalize Request').first().json;` as the
     first line and, before `return body;`, the line
     `  if (profile.role_profile_enabled && profile.profile_instructions) body.instructions = profile.profile_instructions;`
   - Flag off: the `if` never fires → `body` is exactly the object of today, key order
     unchanged (`input`, `model`, `provider`, then optional `session_id`, `working_directory`).

3. **Resume Existing Session** — field `parameters.jsonBody`.
   - Anchor (count 1): `  const p = {\n    input: resume ? String($json.resume_input || $json.input || '') : String($json.input || ''),\n    model: String($json.model),\n    provider: String($json.provider)\n  };\n  if (s) p.session_id = s;\n  if (wd) p.working_directory = wd;\n  return p;`
   - New text: same, plus `const profile = $('Normalize Request').first().json;` first and
     `  if (profile.role_profile_enabled && profile.profile_instructions) p.instructions = profile.profile_instructions;`
     before `return p;`.
   - Flag off: the appended line is skipped; `p` is byte-for-byte today's object.

4. **Start New Session from Handoff** — field `parameters.jsonBody`.
   - Anchor (count 1): `  const body = {\n    input: String($json.handoff_input ?? $json.input ?? $json.resume_input ?? ''),\n    model: String($json.model ?? ''),\n    provider: String($json.provider ?? '')\n  };\n  if (wd) body.working_directory = wd;\n  return body;`
   - New text: same, plus `const profile = $('Normalize Request').first().json;` first and
     `  if (profile.role_profile_enabled && profile.profile_instructions) body.instructions = profile.profile_instructions;`
     before `return body;`.
   - Flag off: no extra key; the handoff body is unchanged.

5. **Get Run Status** — no anchor, no change. It has no body (`sendBody: false`, GET), so the
   flag cannot make its request differ; the run-parameter flag never reaches it.

6. **Hermes Dashboard Login / Get TUI WS Ticket** — no change: they talk to the dashboard port
   9119 with `sendBody: false`; role profiles are not part of that path.

### Which columns reach the body, and which do not

The gateway reads only these body fields (`gateway/platforms/api_server_runs.py:257,411,428-431`,
see "Hermes forms observed" below): `input`, `model`, `provider`, `previous_response_id`,
`conversation_history`, `instructions`, `session_id`. Per-request overrides are
`provider`/`model`/`model_options` only (`gateway/platforms/api_server.py:336-345`).

- Sent in the body when the flag is on: `extra_instructions` → `instructions`
  (`ephemeral_system_prompt`).
- Normalized into the state but **not** sent: `allowed_tools`, `disallowed_tools`, `toolset`,
  `max_turns`, `extra_dirs`. shortcut: only gateway-global knobs exist
  (`platform_toolsets`, `agent.disabled_toolsets`, `agent.max_turns`), so a per-run value cannot
  be passed; upgrade when the gateway gains a per-run toolset/turn argument. They still travel
  as run parameters so the per-role gateway render (one gateway process per role,
  `api_server.py:37`) can read them later.
- `workdir` / `extra_dirs` are ignored by the gateway (`docs/hermes-engine.md:100`), so they
  never enter the body either.

### Anchor counts (script output)

| Node | Field | Anchor count |
|---|---|---|
| Normalize Request | `parameters.jsCode` | 1 |
| Start / Resume Run | `parameters.jsonBody` | 1 |
| Resume Existing Session | `parameters.jsonBody` | 1 |
| Start New Session from Handoff | `parameters.jsonBody` | 1 |

The counting command that ran (the anchor as it reads after JSON decoding, counted inside the
node's own parameter string):

```
python3 - <<'PY'
import json
w = json.load(open("data-tables/ops/old_workflows/Hermes_Run_Manager_v5.json"))
targets = {
    "Normalize Request": "retry_delay_seconds: 0,\n",
    "Start / Resume Run": "  if (sid) body.session_id = sid;\n  if (wd) body.working_directory = wd;\n  return body;",
    "Resume Existing Session": "  if (s) p.session_id = s;\n  if (wd) p.working_directory = wd;\n  return p;",
    "Start New Session from Handoff": "  if (wd) body.working_directory = wd;\n  return body;",
}
for n in w["nodes"]:
    if n["name"] in targets:
        text = n["parameters"].get("jsCode") or n["parameters"].get("jsonBody") or ""
        print(n["name"], "->", text.count(targets[n["name"]]))
PY
```

Output: `Normalize Request -> 1`, `Start / Resume Run -> 1`, `Resume Existing Session -> 1`,
`Start New Session from Handoff -> 1`. The profile column names (`role_profile_enabled`,
`extra_instructions`, `allowed_tools`, `toolset`, `max_turns`, `extra_dirs`,
`profile_instructions`) occur 0 times in the file, so no existing code collides with the new
names.

### Flag-off proof (ran)

`node --check` on the patched `jsCode` / `jsonBody` extracts of all four nodes: syntax OK
(4 files). A simulated run of the old and new `Start / Resume Run` body builders with the same
mock `$json`: `flag off identical: true`, `flag on, empty instructions identical: true`,
`flag on adds only instructions: true` (the body gains exactly one key,
`"instructions":"..."`, at the end).

Prerequisite (outside this file, not patched here): the parent `Build * Run Input` nodes must
add the seven columns from the `hermes_config` row to the run input. Until they do, the
run manager reads `role_profile_enabled ?? 'false'` and stays on today's behaviour.

## Mapping: Claude runner / Hermes / OpenAI Codex

| Field | Claude runner (today) | Hermes gateway 0.21.3 | OpenAI Codex CLI (placeholder) |
|---|---|---|---|
| `role` | key of `Settings.profiles`; per-role env overrides `CLAUDE_RUNNER_<ROLE>_...` (`config.py:931-948`) | one profile per gateway process (`api_server.py:37`): a role needs its own gateway or a future per-request override | placeholder — decided by the `ahawr-codex-executor` mission |
| `allowed_tools` | `--allowedTools` (`claude_cli.py:176`) | `platform_toolsets.<platform>` allow-list (`run_turn.py:2162`), toolset granularity only; wired today via `CLAUDE_RUNNER_HERMES_TOOLSETS` (`api.py:547-548` → `hermes_gateway.py:97-98`); no argument patterns | placeholder |
| `disallowed_tools` | `--disallowedTools` (`claude_cli.py:178`) | `agent.disabled_toolsets` (`run_turn.py:2171`): toolset subtraction only, operator-set; no command rules — the `terminal` toolset is all-or-nothing (`toolsets.py:355`), the tirith command-scan (`cli-config.yaml.example:510-514`) is a safety scanner, not a per-role rule | placeholder |
| `toolset` | `--tools` (`claude_cli.py:183`) | `platform_toolsets.api_server`, gateway-wide (`hermes_gateway.py:97-98`) | placeholder |
| `extra_instructions` | `--append-system-prompt` (`claude_cli.py:190`) | body field `instructions` → `ephemeral_system_prompt` (`api_server_runs.py:257,495`) exists, but the runner never sends it (`hermes_run.py:115-118`) | placeholder |
| `max_turns` | `--max-turns` when set (`claude_cli.py:191-193`) | `agent.max_turns` → `max_iterations` (`run_startup.py:760`); gateway-global, not per run (`api_server.py:336-345`) | placeholder |
| `budget` | `--max-budget-usd` when `max_budget_usd > 0` (`claude_cli.py:194-195`; stop event `error_max_budget_usd`, `claude_cli.py:481`) | none (no match in the gateway source); accounting stays runner-side (`PRICE_USD_PER_MILLION_TOKENS`) | placeholder |
| `workdir` | `CLAUDE_RUNNER_WORKSPACE` and the run's working directory (`config.py:924`) | none: the gateway ignores `working_directory` and `X-Hermes-Working-Directory` (`hermes_run.py:118,123`; `subagent_lifecycle.py:226-227`) | placeholder |
| `extra_dirs` | `--add-dir` per folder (`claude_cli.py:173-174`) | none (same missing-directory evidence) | placeholder |
| `secret_denylist` | `_SECRET_DENY`, `Read(<env file>)` rules (`config.py:85-96`) | no rule engine; only the approval gate (`cli-config.yaml.example:514`, `api_server_runs.py:596`) | placeholder |
| `read_only` | `_READ_ONLY_DENY` + reviewer allow/deny (`config.py:62,117-159`) | none at rule level: the `file` toolset bundles read and write (`toolsets.py:120-123`), so a read-only file toolset does not exist | placeholder |

The Codex column is a placeholder until the `ahawr-codex-executor` mission ships
(`README.md:565`): that mission decides the mapping, this format only fixes the field names.
`permission_mode` (dontAsk / bypassPermissions, `config.py:164`) is deliberately not a field:
it is carried by `allowed_tools`, `disallowed_tools` and `read_only`. Hermes has no per-run
mode knob (`api_server_runs.py:257,431`), only the approval system
(`waiting_for_approval`, `POST /v1/runs/{run_id}/approval`, `api_server_runs.py:107,596`).

## Operator instructions (Hermes settings this repository cannot set)

The runner writes the gateway's `config.yaml` only through `render_config`
(`hermes_gateway.py`): `providers`, `model.provider` / `model.context_length`,
`compression.threshold_tokens` and `platform_toolsets.api_server`, and injects the provider key
env through `gateway_env` (`hermes_gateway.py:113-129`). Everything else lives in the gateway
home (`/opt/hermes`) and the operator must set it by hand:

- `agent.max_turns` — the turn budget. It is gateway-global, so per-role enforcement means one
  gateway process per role (one `config.yaml` per process, `api_server.py:37`).
- `agent.disabled_toolsets` — the deny-list; the profile's `disallowed_tools` can only be
  approximated by subtracting whole toolsets.
- Dangerous-command approval gate (`cli-config.yaml.example:514`) — the only runtime control
  near the argument-level guard rails (`Read(.env)`, git bans); it asks, it does not deny by
  rule, so `secret_denylist` and `read_only` cannot be enforced exactly.
- Gateway inactivity timeout for agent runs (`cli-config.yaml.example:1073-1075`) — tune it per
  gateway; it is not the runner's polling control: `HERMES_START_TIMEOUT_MS`,
  `HERMES_POLL_INTERVAL_MS`, `HERMES_RUN_TIMEOUT_MS`, `HERMES_MAX_POLLS` (`config.py:336-343`)
  stay runner-side.
- Removing a toolset to approximate read-only also removes `search_files`: the `file` toolset
  is one bundle (`toolsets.py:120-123`). Either accept the loss or keep the full toolset.

## What the runner defines

- `neutral_profile(role, profile)` (`config.py:177-205`) converts a `RoleProfile` to the dict
  shape above: `append_system_prompt` → `extra_instructions`, `tools` → `toolset` (a list, or
  `""` when unset), `add_dirs` → `extra_dirs`, the `Read(<path>)` secret rules →
  `secret_denylist`, and `read_only` is `true` when the deny rules contain `Edit`, `Write` and
  `NotebookEdit`. `budget` and `workdir` keep the format defaults (`0.0`, `""`): the runner has
  no per-role budget or working directory yet. Nothing reads the dict today; the converter only
  fixes the format so both executors can share it.
- `RoleProfile` (`config.py:163-173`): `permission_mode`, `allowed_tools`, `disallowed_tools`,
  `append_system_prompt`, `max_turns`, `tools`, `add_dirs`. Defaults per role in
  `DEFAULT_PROFILES` (`config.py:623-640`), overridable per role through
  `CLAUDE_RUNNER_<ROLE>_PERMISSION_MODE` / `_ALLOWED_TOOLS` / `_DISALLOWED_TOOLS` / `_TOOLS` /
  `_APPEND_SYSTEM_PROMPT` / `_MAX_TURNS` / `_ADD_DIRS` (`config.py:931-948`).
- These become CLI flags in `claude_cli.py:172-193`: `--permission-mode`, `--add-dir`,
  `--allowedTools`, `--disallowedTools`, `--tools`, `--append-system-prompt`, `--max-turns`.
- Provider settings `CLAUDE_RUNNER_PROVIDER_<NAME>__<KEY>` (`config.py:184`,
  `PROVIDER_RUNNER_KEYS` `config.py:199-219`); the Hermes keys are `HERMES_BASE_URL_VAR`,
  `HERMES_API_KEY_VAR`, `HERMES_START_TIMEOUT_MS`, `HERMES_POLL_INTERVAL_MS`,
  `HERMES_RUN_TIMEOUT_MS`, `HERMES_MAX_POLLS` (`config.py:336-343`).
- Guard constants the deny lists build from: `_READ_ONLY_DENY` `config.py:62`,
  `_SECRET_ENV_FILES`/`_SECRET_DENY` `config.py:85-96`, `_GIT_DENY` `config.py:102-110`,
  reviewer allow/deny `config.py:117-159`.

## Hermes forms observed

Evidence source: the installed gateway source, version 0.21.3, readable on the host at
`/opt/hermes` (the same host copy `docs/hermes-dashboard-parity.md` cites). The gateway serves no
OpenAPI (`/openapi.json` 404, parity doc), so forms come from the gateway source itself.

- `POST /v1/runs` body fields read by the handler: `input`, `model`, `provider`,
  `previous_response_id`, `conversation_history`, `instructions`, `session_id`
  (`gateway/platforms/api_server_runs.py:257,411,428-431`). Per-request model overrides only:
  `provider`, `model`, `model_options` (`gateway/platforms/api_server.py:336-345`).
- Config keys the gateway consumes: `providers:` (`hermes_gateway.py:53-67,79-99`),
  `platform_toolsets` (allow-list per platform, `gateway/run_turn.py:2162`, example
  `cli-config.yaml.example:1285`), `agent.disabled_toolsets` (`gateway/run_turn.py:2171`),
  `agent.max_turns` → `max_iterations` (`gateway/run_startup.py:760`, example
  `cli-config.yaml.example:1071`), approval transport (`cli-config.yaml.example:514`).
- The gateway is a single-profile gateway (`gateway/platforms/api_server.py:37`): one
  `config.yaml` per gateway process, so role profiles cannot coexist in one gateway.

## Runner settings outside the profile format

| Setting | Runner source (file:line) | Hermes form | Available | Evidence |
|---|---|---|---|---|
| provider `BASE_URL` / key | `config.py:184,199-219` | `providers:` entries `{base_url, key_env, api_mode}` written to config.yaml from the runner registry (`hermes_gateway.py:53-67,79-99`); keys only through the gateway env (`gateway_env`, `hermes_gateway.py:113-129`) | yes | one provider catalog shared by both engines |
| `COMPACT_MIN_TOKENS` / `COMPACT_PCT` | `config.py:201-205` | `model.context_length` + `compression.threshold_tokens` (`hermes_gateway.py:92-94`) | partial | absolute trigger only, no percentage form |
| `HERMES_START_TIMEOUT_MS`, `HERMES_POLL_INTERVAL_MS`, `HERMES_RUN_TIMEOUT_MS`, `HERMES_MAX_POLLS` (`config.py:338-343`) | client behaviour `hermes_run.py:83,159-171` | no gateway form; the gateway has its own inactivity timeout for agent runs (`cli-config.yaml.example:1073-1075`) | no (runner-side) | these bound the runner's polling client, not the Hermes process; the nearest gateway knob is the idle timeout, which is not a poll control |
| `PRICE_USD_PER_MILLION_TOKENS`, `SEARCH_FIRST`, `RETRY_FRESH_SESSION` (`config.py:206-207,218`) | runner accounting | none | no | runner-side accounting/retry logic; Hermes has no counterpart in the gateway source (no match in `gateway/`) |

## Verification (commands that ran)

- `git diff --check -- docs/executor-role-profile.md` → no output (exit 0); note the doc is a new
  untracked file (`git status --short docs/executor-role-profile.md` → `?? docs/executor-role-profile.md`),
  so the diff check has nothing to compare. The whitespace check that does apply:
  `grep -c '[[:space:]]$' docs/executor-role-profile.md` → `0`,
  `grep -c $'\t' docs/executor-role-profile.md` → `0`.
- `csv.reader(open('hermes_config.example.csv', newline='', encoding='utf-8-sig'), delimiter=';')`
  → 5 rows, every row 48 fields (`[48]`); the 7 new columns are the last 7 fields of each row.
  Note: the plain `csv.reader(...)` check with the default dialect (comma delimiter) fails on
  this file before and after the change — `retry_delays_json` holds `[15,30,60,120,300]`, so
  the header (1 comma-split field) can never match the data rows (5). Parsing a semicolon file
  needs `delimiter=';'`.
- `grep -n '^## ' docs/executor-role-profile.md` → the format, defaults, mapping and operator
  sections listed above are present.
- `grep -n "class RoleProfile" -A 12 ahawr-runner/src/ahawr_runner/config.py` →
  `163:class RoleProfile:` with `164:permission_mode` … `173:add_dirs`.
- `grep -n "permission-mode\|--tools\|--max-turns" ahawr-runner/src/ahawr_runner/claude_cli.py` →
  `172: --permission-mode`, `175-178: --allowedTools/--disallowedTools`, `183: --tools`,
  `190: --append-system-prompt`, `193: --max-turns`.
- `grep -rn "platform_toolsets\|disabled_toolsets\|max_turns" /opt/hermes/gateway` →
  `run_turn.py:2162,2171`, `run_startup.py:760 (agent.max_turns from config.yaml)`,
  `cli-config.yaml.example:1285,1071`.
- `grep -rn "working_directory" /opt/hermes/gateway` → no match in the runs handler; only
  `agent/subagent_lifecycle.py:226-227` (explicitly unsupported).
- `sed -n '120,123p' /opt/hermes/toolsets.py` → the `file` toolset is
  `["read_file", "write_file", "patch", "search_files"]`; `resolve_toolset` (`toolsets.py:355`)
  expands a toolset name into a tool-name list, and the allow-list accepts toolset names only.
- `grep -rn "PRICE_USD_PER_MILLION\|SEARCH_FIRST\|RETRY_FRESH" /opt/hermes/gateway` → no match
  (backs the "no" rows for those runner keys).
- `python3 -c "import json; w=json.load(open('data-tables/ops/old_workflows/Hermes_Run_Manager_v5.json')); print(len(w['nodes']), [(n['name'], n['type']) for n in w['nodes']]"`
  → `37` nodes, all listed in the table of the Workflow change section; the three Hermes POST
  nodes are `Start / Resume Run`, `Resume Existing Session`, `Start New Session from Handoff`.
- `grep -o "hermes_config" data-tables/ops/old_workflows/Hermes_Run_Manager_v5.json | wc -l` →
  `0` (no node in this workflow touches the config table).
- The anchor-count command in the Workflow change section → `1` for each of the four anchors.
- `node --check` on the four patched parameter extracts (written to scratch files first) →
  syntax OK for all four.

Not run: any live Hermes call (the gateway is inside the runner container, not reachable read-only
from the host without the API key); all forms above come from the host source copy and the runner
source itself.
