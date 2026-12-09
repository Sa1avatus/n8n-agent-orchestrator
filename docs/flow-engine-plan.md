# Own workflow engine (AHAWR Flow): plan for review

Status: draft for the operator's review (2026-12-07, version 1.5.010). Nothing here is built. Working name:
**AHAWR Flow** (package `ahawr_runner/flow/`, flags `flow_*`). Section 9 lists the decisions I need from you.
Background and the first estimate: `docs/code-review-2.0.md`, section 4.

## 1. Goal and limits

Goal: be able to run the AHAWR workflows (main workflow, Run Manager, Update Mission Results) without n8n, as a
selectable alternative to it (D10), with the same block
model (nodes, connections, items, expressions, constants, variables, sub-workflows, wait, retry, error output, data
tables), an editor in the AHAWR style, and no loss of what we use today.

Out of scope: any n8n node we do not use (about 400 of them), the n8n marketplace, user accounts of n8n, cloud features.
We add a node type only when a real workflow needs it.

Principles (they come from `CLAUDE.md`):
- Every new function ships behind a flag that is OFF by default; flag off means byte-for-byte unchanged behaviour.
- Parity first: the engine must give the same node outputs as n8n for the same input, proven on recorded executions.
- Cutover is per workflow, reversible by a flag, with a dual-run period.
- No new runtime dependency without your approval (section 9 names the ones I would ask for).
- The engine never stops or recreates containers; host actions keep going through `/v1/host-actions`.

## 2. What the current workflows use (the contract to reproduce)

From the live export (121 + 34 nodes) and the 49 patches in `data-tables/ops`:

| Item | Fact | What it means for the engine |
|---|---|---|
| Node types | Code 57, IF 36, Data Table 23, HTTP 13, Telegram 6, Execute Workflow 5, Set 2, Wait 3, NoOp 1, triggers 2 | only 10 types to implement |
| Settings | `executionOrder: v1`, `binaryMode: separate` | v1 order: depth first by connection order; no binary data needed |
| Expressions | about 275 `={{ }}`; Code nodes read other nodes 166 times with `$('Name').first().json` / `.last()` / `.all()`, `$input` 5, `$getWorkflowStaticData` 1; no `$helpers`, `$env`, `$vars`, `$execution`, `require`, `fetch`, `Buffer` in Code | a small expression surface; static data needs a store |
| Code nodes | 6 300 lines of JS; the biggest: `Constants` 1 550 (configuration as code), `Split Task Notice` 748, `Build Worker Run Input` 728, `Build Architect Run Input` 580, `Build Reviewer Run Input` 483, `Evaluate Architect` 299, `Create Part Missions` 250 | after stage 1 (section 4) most of this is Python in the runner |
| Error handling | retry on fail 13 nodes, error output (`continueErrorOutput`) 3, continue (`continueRegularOutput`) 11, always output 14 | per-node retry, continue, error branch |
| Sub-workflows | Run Manager called 4 times (Architect, Worker, Reviewer, Reviewer Verdict Retry) with the id from `Constants`; `Update Mission Results` by id | call by id with inputs, wait for the result |
| Wait | `QA Wait` 30 s; two waits in the Run Manager (polling a run) | timer that survives a restart |
| HTTP | retrieval `/retrieve`; runner `/v1/qa/requests` (post, poll), `/v1/runs/<id>/cancel`, `/api/board/queue`, `/api/board/missions/create` | plain JSON HTTP with expressions in url and body |
| Data tables | 23 nodes: `Autonomous Agent Task State` (12), `Task Attempts` (2), `missions`, `hermes_config`, `agent_prompts`; operations get 12, upsert 5, create 2 | tables with get/upsert/create/filter; moves into Postgres schema `flow` or the existing `board` schema (decision D3) |
| Triggers | manual trigger; execution started from outside by `launch_mission.sh` and the queue (webhook `QUEUE_N8N_WEBHOOK_*`) | webhook trigger and "run" API |
| History | `queue_watch.py` counts running executions; operators and I read `execution_entity` and `execution_data` for debugging | an executions API with per-node input and output |

## 3. Architecture

```
            editor (AHAWR dashboard, tab "Flows")
                       |  REST  /api/flow/*
   +-------------------+----------------------------+
   |  ahawr_runner.flow                              |
   |   model      workflow JSON (n8n-compatible)     |
   |   executor   items, order v1, branches, retry   |
   |   expr       ={{ }} evaluator                   |
   |   nodes/     code if set noop http wait         |
   |              datatable telegram subworkflow     |
   |              trigger                            |
   |   store      Postgres schema flow               |
   |   scheduler  waits, resume, concurrency limit   |
   +-------------------------------------------------+
        |                     |                  |
    runner API            board / DB          Telegram, retrieval
```

### 3.1 Where it lives

Inside the runner package, started by the `ahawr-queue` container's process or by its own container `ahawr-flow` (decision D1).
Recommendation: its own container from the same image, importing from `/release` like the others, so a flow restart does not
stop runs of the runner. Docker topology change: needs your approval before the mission that adds it.

### 3.2 Data model (Postgres schema `flow`; schema change needs your approval, D3)

- `flow.workflow(id, name, active, updated_at)` and `flow.workflow_version(workflow_id, version, json, author, note, created_at)`:
  every save is a version, the active one is a pointer; diff and restore come free.
- `flow.execution(id, workflow_id, version, mode, status, started_at, finished_at, parent_execution_id, trigger_json)`.
- `flow.node_run(execution_id, node, run_index, status, started_at, finished_at, input_json, output_json, error_json)`:
  this is what the viewer shows and what the replay test compares. Retention by days and by size (setting).
- `flow.wait(execution_id, node, resume_at, payload)`: a timer row; the scheduler resumes after a restart.
- `flow.data_table(name, version)` and `flow.data_row(table, key, row_json, updated_at)` or real tables per schema
  (decision D4); optimistic version check as the board does today.
- `flow.constant(name, value_json)`, `flow.variable(name, value_json)`, `flow.credential(name, kind, secret_ref)`;
  secrets live in the encrypted store (`provider_secrets.py`), the table keeps only the reference.
- `flow.static_data(workflow_id, json)` for `$getWorkflowStaticData`.

### 3.3 Execution model

Items as in n8n: a node receives a list of items `{json}`; Code and Set may produce several. Order `v1`: a node runs when its
inputs are ready, the first output connection first, depth first. IF has two outputs. Execute Workflow runs a child
execution and returns its last node output. Retry: `max_tries`, `wait_between_ms` per node. Error output: when `on_error` is
`continueErrorOutput` the failed item goes to the error branch. Every loop in the engine has a bound
(`max_node_runs_per_execution`, `max_items`), a delay and an exit, as `CLAUDE.md` requires.

### 3.4 Expressions and Code nodes

The surface we need is small (section 2). Decision D2:
- **A (recommended):** a Node subprocess pool, one `vm` context per execution, with a thin library giving `$()`, `$json`,
  `$input`, `$node`, `$getWorkflowStaticData`, `DateTime` replaced by plain `Date`. The runner image already contains Node
  (OpenCode and Claude Code install through npm), so there is no new dependency. Existing Code nodes run unchanged: this is
  what makes the parity test honest.
- **B:** a Python evaluator for a subset of the expression syntax; Code nodes only in Python. Fast to run, but every JS node
  must be ported first (that is stage 1 of section 4).
Plan: A for the first cutover, B for new nodes; the JS surface shrinks as stage 1 moves logic to Python.

### 3.5 Node types (parameters follow n8n names so the importer is a copy)

`manualTrigger`, `webhook`, `scheduleTrigger` (needed for the queue and the watchers later), `code` (js, python), `if`, `set`,
`noOp`, `httpRequest`, `wait` (amount, until), `executeWorkflow`, `executeWorkflowTrigger`, `dataTable` (get, getAll, create,
update, upsert, delete), `telegram` (send message), `stickyNote` (kept, not executed). Anything else: the importer stops with
the node name and type, never skips silently.

### 3.6 Orchestrator contract (D10)

The runner, the queue and the dashboard talk to an orchestrator only through one contract, never to n8n or to the engine
directly. Implementations: `n8n` (default) and `ahawr_flow`; a later orchestrator is a new implementation of the same contract.
- Choice: a setting (stage A), `n8n` by default; with the default, behaviour is unchanged. A mission keeps the orchestrator
  it started with.
- Operations: start a mission, stop it, report running and finished executions, health; per-node history is an optional
  capability (the dashboard hides what an orchestrator cannot give).
- Shared state (missions, live state, task attempts, configuration, prompts) must not depend on which orchestrator runs.
  Today it is in n8n data tables; the persistence nodes (B6) go through the runner API so that the store can be common.
- Shared logic: both orchestrators call the same Python functions of stage 1, so behaviour does not split in two.

## 4. Stage 1 first: move the logic to Python (n8n stays)

This is the first real step toward 2.0 and it pays off even if the engine is never finished.

The Code nodes become Python functions in `ahawr_runner/flow_logic/` (one module per workflow phase), called from the n8n
workflow through one HTTP node per function (`POST /v1/flow/logic/<name>`, input = the items). Behind a flag per function; with
the flag off the original JS node runs. Each port is tested on golden fixtures cut from recorded executions: the same input
must give the same output as the JS node.

Order (largest value and lowest risk first): `Constants` (becomes settings plus the DB), `Build Worker/Architect/Reviewer Run
Input`, `Evaluate Architect/Reviewer`, `Plan Gate`, `Split Task Notice`, `Create Part Missions`, the persistence nodes, the
remaining small Code nodes. The 49 patches stop growing: the logic is in Git and in tests.

## 5. The editor (AHAWR style)

Tab **Flows** in the dashboard, Glass Modern, no new JS dependency (own SVG canvas; D5).

| Screen | Content |
|---|---|
| Workflows | list, active toggle, version, last execution, import/export (n8n JSON) |
| Canvas | pan, zoom, minimap, drag nodes, connect outputs to inputs, multi-select, copy and paste, undo and redo, sticky notes, node status colours while running |
| Node panel | form per node type (parameters, retry, on error), expression editor with autocomplete from upstream nodes and a live preview of the value, Code editor with the input sample |
| Test | run a workflow or from one node, pin data, step through, show per-node input and output |
| Executions | filter (workflow, status, mission), timeline, per-node data, retry from a node, stop, delete |
| Data | constants, variables, data tables (edit with the version check and diff-and-confirm), credentials by reference, static data |
| Versions | list, diff (nodes added, removed, parameters changed), restore, who and when |

Rules from the repository: every `POST/PUT/DELETE` carries `X-AHAWR-Dashboard: 1`; UI texts go through `L(key, "English")` with the
key in both i18n files and `BUNDLED_EN`; save uses the version check; each screen gets a QA contract and scenarios.

## 6. Proof of parity

1. **Corpus.** Export the last 300 finished executions of both workflows from `execution_data` (flatted JSON) into fixtures:
   Architect, Worker, Reviewer, split, QA wait, failure paths, retries. This is possible only because n8n keeps per-node data.
2. **Replay harness.** Run the workflow in the engine with HTTP, Telegram and Data Table nodes answered from the recorded
   outputs; compare every node output with the recording. Report: nodes matched, nodes different, a diff per node.
3. **Shadow mode.** During a real mission the engine receives the same trigger in dry mode (no writes, no sends, HTTP to
   read-only endpoints only) and its node outputs are compared with the n8n execution afterwards.
4. **Dual run.** Per workflow: first N missions on n8n with the engine in shadow, then N missions on the engine with n8n
   ready. Rollback is the orchestrator setting; n8n stays selectable afterwards (D10).
Acceptance for each cutover: replay parity above 99 percent of nodes and every difference explained in writing.

## 7. Missions (ordered; each is split into parts of at most 20 tasks)

Sizes: S about 1 week, M about 2 weeks, L about 3 weeks of one developer; calendar time is shorter with the mission pipeline
but acceptance and QA are not skipped. Missions A are the `.env` and settings work you approved; they come first.

**A. Settings and secrets (prerequisite, approved)**
| ID | Mission | Size |
|---|---|---|
| A1 | one `settings.py`, precedence DB then env then default; settings table and API with version check | M |
| A2 | Settings screen and secrets entry in the dashboard; migrate guards (22 names) first | M |
| A3 | migrate the runner and retrieval tunables; delete dead and duplicate names; `.env` down to about 15 | M |

**B. Stage 1: logic to Python (n8n stays)**
| ID | Mission | Size |
|---|---|---|
| B1 | inventory: the two workflows as a machine-readable spec, node by node notes, the replay corpus (300 executions) and the fixture format | M |
| B2 | `Constants` to settings and the DB; the workflow reads it by one HTTP call | M |
| B3 | Build Worker, Architect, Reviewer Run Input in Python behind a flag per node, golden tests | L |
| B4 | Evaluate Architect and Reviewer, Plan Gate | M |
| B5 | Split Task Notice, Create Part Missions | M |
| B6 | persistence nodes and the rest of the Code nodes; the last JS Code node removed or justified | M |

**C. Engine**
| ID | Mission | Size |
|---|---|---|
| C0 | orchestrator contract and the setting; n8n becomes the first implementation (launch, queue, watcher, dashboard) | M |
| C1 | model and importer: n8n JSON to the engine model and back, round trip test on both workflows; schema `flow` | M |
| C2 | executor: items, order v1, IF, Set, NoOp, branch and merge rules, bounds; in-memory harness | L |
| C3 | expressions and Code node sandbox (D2 A); `$()` family, `$input`, static data | M |
| C4 | HTTP, Execute Workflow, Telegram, trigger nodes; credentials by reference | M |
| C5 | Data Table nodes and the data store; constants and variables | M |
| C6 | persistence, Wait and resume after restart, retry, error output, concurrency limit, retention | L |
| C7 | API and CLI: run, stop, list executions, webhook trigger; Telegram and queue webhooks | M |
| C8 | replay harness and the parity report; first run on the corpus | M |
| C9 | shadow mode and its comparison report | M |

**D. Editor**
| ID | Mission | Size |
|---|---|---|
| D1 | read-only: workflow list, canvas view, executions list and per-node data viewer (already useful during stage C) | L |
| D2 | canvas editing: nodes, connections, undo and redo, save with version check, versions list | L |
| D3 | node forms for the 10 types, expression editor with autocomplete and live preview | L |
| D4 | constants, variables, data tables, credentials screens | M |
| D5 | test and pin data, run from a node, retry an execution, stop | M |
| D6 | diff and restore of versions, import and export, polish, QA contracts for all screens | M |

**E. Engine in production (n8n stays selectable)**
| ID | Mission | Size |
|---|---|---|
| E1 | Run Manager on the engine, dual run for N missions | M |
| E2 | Update Mission Results on the engine | S |
| E3 | main workflow on the engine, queue and Telegram webhooks, dual run | L |
| E4 | both orchestrators supported: fold the 49 patches into a committed n8n workflow in Git, n8n container optional in compose, docs on choosing, version 2.0.0 | M |

Order and parallelism: A first. B and C can overlap after B1 (C does not need B3 to B6). D1 can start as soon as C1 and C6
store data. D2 to D6 follow C. E needs C8, C9 and D1. Rough calendar with the pipeline: A 5 to 6 weeks, B 8 to 10, C 10 to 12
(overlapping B), D 6 to 8 (overlapping C), E 4 to 5: about 5 months from start to 2.0.0, in line with the first estimate.
If stage 1 is done, the JS sandbox (C3) shrinks to the expressions of the thin graph.

## 8. Risks and answers

| Risk | Answer |
|---|---|
| Subtle differences in n8n item and order semantics | replay corpus and shadow mode before any cutover; differences explained in writing |
| The editor eats the schedule | D1 (viewer) first; editing starts only when the engine is proven; editor features limited to the 10 node types |
| Losing n8n's execution viewer while we build ours | n8n stays selectable; D1 gives a viewer early |
| 49 live patches hide behaviour that is in no file | B1 exports the live workflow, not `AHAWR_Workflow.json`; golden fixtures come from live executions |
| A flaw in the engine stops all missions | per-workflow flag, dual run, rollback by one flag; the queue keeps working on n8n until E3 |
| JS sandbox escapes or hangs | separate process, time and memory limit per execution, no network and no file access from Code nodes |
| Mission pipeline itself under-delivers (Glass Modern case) | every mission closes only with a passed QA contract of its own and a replay or parity number where the mission is about behaviour |

## 9. Decisions (operator, 2026-12-07)

- **D1** decided: own container `ahawr-flow` (Docker topology change is approved with this plan; the mission that adds it still states the compose change).
- **D2** decided with a correction: all new logic is Python. A thin Node sandbox stays only for two things that are JavaScript by
  nature: the `={{ }}` expressions in node parameters (the n8n expression syntax is JavaScript) and the Code nodes of an imported
  n8n workflow. No new JavaScript logic is written. The operator may veto; the price of Python only is in section 10.
- **D3** decided: schema `flow`, in the reporting database (`AHAWR_REPORTS_DSN`, same server as the usage cube), not in `board`.
- **D4** decided: one generic JSON row table for data tables.
- **D5** decided: canvas without a library.
- **D6** decided: keep import and export of n8n JSON (cost: the model already follows n8n parameter names, so the importer is
  mostly a copy; round trip tests are in C1).
- **D7** decided: Telegram sending is a runner feature (one place for the token, the limits and the dedupe: the guards and the
  queue watcher already send messages). The `telegram` node of the engine only calls it.
- **D8** decided: execution history lives in the reporting database, in monthly partitions; archiving moves a closed partition
  to a compressed file (JSON lines, gzip) with a manifest, detaches it, and can load it back for viewing. Defaults: 30 days
  of full node data online, summaries for 1 year, then archive; all three values are settings (stage A).
- **D9** decided: A first; B and C run in parallel after B1.

- **D10** decided (operator, 2026-12-08): the engine does not replace n8n. The orchestrator is selectable, n8n or AHAWR Flow,
  and other orchestrators may be attached later (section 3.6). This changes E4: no retirement of n8n.

## 10. What Python only would cost (answer to the operator's question)

Nothing blocks it, and the saving is real but small (about 1 to 1.5 weeks, the part of C3 that wraps Node). The costs:
1. The expressions in node parameters (IF conditions, HTTP urls and bodies, Set values; 275 in total) are written in JavaScript:
   `??`, `?.`, ternaries, `String()`, `.filter`, `Date`, template strings. A Python engine needs its own parser for that JavaScript
   subset, and any difference in `null` versus `undefined`, number formatting or date handling is a silent bug. The parser costs
   about as much as the Node wrapper and is riskier.
2. The proof of parity (replay, shadow) needs the engine to run the real workflow; with Python only it cannot run before B3 to
   B6 (8 to 10 weeks) are finished. With the thin sandbox, C8 can start right after C6.
3. Import of an n8n workflow with Code nodes works only for workflows without Code nodes; D6 (keep the import) is then half true.
The thin sandbox is therefore kept for expressions and imports only, and it is switched off by a setting once no workflow needs it.
