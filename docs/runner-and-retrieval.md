# The runner, retrieval and the local Worker model

Moved here from the README on 2026-12-07. The runner reference is [`ahawr-runner/README.md`](../ahawr-runner/README.md).

## Context Retrieval Layer

`retrieval-service/` is an optional, read-only Context Retrieval Layer that runs as its own container, `ahawr-retrieval`, inside the n8n compose stack (`docker compose up` starts both; n8n reaches it at `http://ahawr-retrieval:8500`, no host port). It gives the Worker and the Reviewer relevant, current, provenance-aware context from repository code and project documentation. It does not take over orchestration (n8n), execution (Hermes) or persistent state (Data Tables), and it is never used for recovery.

- Hybrid retrieval: BM25 + vectors + symbol search, reciprocal-rank fusion, text-only cross-encoder reranking through `reranker-service`, deterministic filters and ranking. Built-in CPU models (no GPU, baked into the image, opt-in): the multilingual-e5-small embedder, which clearly helps on Russian task text, and a small cross-encoder.
- Separate Worker and Reviewer retrieval profiles.
- Every chunk carries provenance: source type, path, symbol/section, chunk id, content hash, snapshot/version, scores and rank.
- Incremental indexing with chunk-level invalidation, and a retrieval cache with semantic query fingerprints for retries.
- Its own local index by default; `rag-platform` can be attached as an external backend, with automatic fallback to the local index.
- An Eval Harness (gold/silver datasets, retrieval, system and AHAWR-level metrics) decides on every later extension.
- Agents can also search during a task: `ahawr-search "query"` in the ahawr-runner image queries the folder it runs in (fail-open, 1500-token budget). The Reviewer's context is focused on the files the Worker changed (`changed_paths`), and `ahawr-retrieval usage` reports per-profile precision, recall and search calls from the retrieval log and the runner events.

`AHAWR_Workflow.json` calls `POST http://ahawr-retrieval:8500/retrieve` before `Worker Start` and `Reviewer Start`. The call is fail-open, and retrieval is off unless `hermes_config.retrieval_enabled` is `true`. Set `AHAWR_WORKSPACE_DIR` and the optional `RETRIEVAL_*` values in `.env` (see `.env.example`); the workspace is mounted read-only into the retrieval container at `/workspace`. See [`docs/retrieval/`](docs/retrieval/ARCHITECTURE.md), [`retrieval-service/README.md`](retrieval-service/README.md) and [`docs/retrieval/INTEGRATION.md`](docs/retrieval/INTEGRATION.md).

**Turning retrieval on (checklist).**
1. In the `hermes_config` row the workflow uses (the enabled `claude-code` row), set `retrieval_enabled = true`. It is `false` by default, and then no request is sent at all.
2. Give the mission a `working_directory` (for example `D:\ClaudeProjects\app`). Its corpus is created from that folder on the first request. Without it, the `retrieval_corpora_json` corpora of `hermes_config` are used (`ahawr-workspace` = `/workspace`).
3. Import the current workflow (older imports do not send `corpus_roots`).
4. Check it:
   * the dashboard (`http://localhost:8701`) shows a **RAG** row under the Worker's and the Reviewer's prompt and `RAG N chunks` in the summary; `RAG none` means no context arrived;
   * `docker exec n8n-autonomous-agents wget -qO- http://ahawr-retrieval:8500/corpora` lists the mission's corpus;
   * when retrieval is on but the context is missing, the n8n execution shows the reason in `retrieval_worker_status` / `retrieval_worker_error` (node *Attach Worker Context*).

The Architect gets no retrieved context; only the Worker and the Reviewer do.

## AHAWR on Claude Code (`ahawr-runner`)

`AHAWR_Workflow.json` is the one workflow for every engine. Claude Code has no HTTP run API of its own. `ahawr-runner/` runs the Claude Code CLI headless behind the `/v1/runs` contract, so orchestration, Data Table state, retries and recovery stay the same.

- Container `ahawr-runner` in the same compose stack: `docker compose up -d --build` builds and starts it together with n8n, `ahawr-retrieval` and `litellm`. n8n reaches it at `http://ahawr-runner:8700`; the run API has no host port.
- `Run_Manager_v1.json` runs, polls and retries the runner runs. Session compaction is `POST /v1/sessions/{id}/compact`, which runs Claude Code `/compact` only above a context threshold.
- Sessions are resumable Claude Code sessions (`--resume`), kept in a volume. A run interrupted by a runner restart is reported as `run_not_found`, so the Run Manager continues the saved session.
- Per-role permissions:
  - Worker: `bypassPermissions`, but it cannot read `.env` and cannot `git commit` or `git push`;
  - Architect and Reviewer: read-only.
- Model access: `ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`), or Bedrock/Vertex/Foundry.
- Projects: `missions.working_directory` (e.g. `D:\OpenAIProjects\app`) is where Claude Code runs and what retrieval indexes for that mission. The drive is mounted into the containers (`AHAWR_HOST_DRIVE`, default `D:\`).
- Providers per role, as with Hermes: roles with `*_provider=anthropic` go to Anthropic, and a role with `*_provider=local` goes through the `litellm` container to a local OpenAI-compatible llama.cpp server. See `litellm/config.yaml` and the `CLAUDE_RUNNER_PROVIDER_LOCAL__*` block of `.env.example`. With the flag `CLAUDE_RUNNER_PROVIDERS_DB=1` providers, models and write-only keys are also managed on the Providers tab of the board (`ahawr-runner/docs/providers.md`).
- Configuration: the `claude-code` row and the `runner_url` column of `hermes_config`. Models are `opus` / `sonnet` / `haiku` or full model names.
- Dashboard at `http://localhost:8701` (container `ahawr-dashboard`; port 8701 is the operator's writable port on 127.0.0.1 only, port 8702 is an optional LAN port with a login). It shows the runs of every role in both variants: Claude Code runs and Hermes sessions (`HERMES_API_URL`, `HERMES_API_KEY`). The layout follows DeepSeek Harness' Trajectory view: a timeline, a colored ledger with thinking, tool calls and their results, steps with TTFT, generation time, tokens and tok/s, and an inspector for each record.

**Local Worker model (llama.cpp through LiteLLM).** Recommended settings for a 64K-token slot (the `CLAUDE_RUNNER_PROVIDER_LOCAL__*` block of `.env.example`):

- `CLAUDE_CODE_MAX_CONTEXT_TOKENS=65536` (match `llama-server -c`), `CLAUDE_CODE_MAX_OUTPUT_TOKENS=8192`. Claude Code then auto-compacts at 65536 − 8192 − 13000 = 44344 tokens. The runner refuses to start if the trigger leaves less than 20000 tokens of headroom.
- The window follows llama-server. Before each local run the runner reads the model's `--ctx-size` from llama-server (`GET /v1/models`; `CONTEXT_PROBE_URL`, set in `docker-compose.yml` to `http://host.docker.internal:8033` with the key `LLAMACPP_API_KEY`) and sets `CLAUDE_CODE_MAX_CONTEXT_TOKENS` and `CLAUDE_CODE_AUTO_COMPACT_WINDOW` to it. The autocompact trigger is a percentage of that window: `COMPACT_PCT` (e.g. `CLAUDE_RUNNER_PROVIDER_LOCAL__COMPACT_PCT=70`), else `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`, else the static trigger's share (44344 / 65536 = 67.66%, so a 64K server compacts where it did before and a 96K one at 66516). It never goes above the window minus room for one reply and one large tool output (a 32K server compacts at 11576). The run's event log has a `context_window` record. When llama-server does not answer, the static values above apply.
- `COMPACT_MIN_TOKENS=40000`: the runner's `/compact` before resuming a session, below Claude Code's own trigger. With the probe it scales with the window like the trigger (40000 / 65536 = 61%: 60000 at 96K), or `COMPACT_MIN_PCT` sets the percentage; it never exceeds the autocompact trigger.
- `BASH_MAX_OUTPUT_LENGTH=12000`, `CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS=10000`: one tool output cannot fill the window.
- `CLAUDE_RUNNER_LOCAL_COMPACT_INSTRUCTIONS=1` (default): a PreCompact hook asks for a short summary (1500–2000 tokens in fixed sections) instead of Claude Code's ~8K-token one. `CLAUDE_RUNNER_COMPACT_TIMEOUT_SECONDS` bounds a compaction.
- `TOOLS=Bash,Read,Edit,Write,Glob,Grep` cuts the system prompt from ~15K to ~4K tokens.

**Retries.** A `needs_changes` retry continues the Worker's session and hands it its previous report and the review. A context overflow forces a compaction before the retry. A failed task resumes where it stopped, and when compaction fails a fresh session gets the old session's digest. The attempt counter takes the highest attempt logged for the task, so `max_attempts_per_task` holds even if `task_attempt` is reset by hand.

**Cost.** The dashboard shows Claude Code's own estimate per run (the run's share, not the session total). The image prices the local model like Claude Sonnet 5 through `ahawr-runner/managed-settings.json`, as a comparison with an all-Anthropic setup.

**Worker tools.** The image has git, pytest, ruff and mypy; build tools can be added with `CLAUDE_RUNNER_EXTRA_APT_PACKAGES` (e.g. `patch build-essential cmake`). The Worker cannot read `.env` files (every variant except `.env.example`), `git commit` or `git push`, and its prompt forbids printing environment variables.

**Thinking of the local model.** `litellm/runtime/local_thinking` (`on`/`off`) switches thinking per request without a restart; the runner turns it off by itself for a task that has run longer than `AHAWR_THINK_OFF_AFTER_SECONDS` (default 3600) and back on for the next task; the chat template `llama/templates/qwen38-same-prefix.jinja` keeps the prompt prefix identical in both modes, so a switch does not drop the llama.cpp prompt cache. Details and setup: [`docs/thinking-control.md`](docs/thinking-control.md).

See [`ahawr-runner/README.md`](ahawr-runner/README.md), [`CHANGELOG.md`](CHANGELOG.md).