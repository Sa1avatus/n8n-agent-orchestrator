# Why the stack works this way

Moved here from the README on 2026-12-07 (the README keeps the overview). Everything below was checked
against the code of 1.5.000 except where a section says it is history. The Hermes TUI/WebSocket compression
and the Hermes-only Run Manager notes of older READMEs were dropped: the Hermes engine now runs inside the
runner (see [`hermes-engine.md`](hermes-engine.md)).

## Constraints and workarounds

Several parts of this stack look odd until you know what they work around. The Worker is usually a small quantized local model (Qwen3.8 Flash-next at 2-bit (Q2_0, on Strata), MTP speculative decoding, one 12 GB GPU, a 64K–96K context window, roughly 25–30 tokens per second), while the Architect and the Reviewer run on Opus (about 130 tokens per second). Three facts drive most decisions: **the window is small**, **generation and uncached prefill are slow** (a full 78K-token prefill takes about 4 minutes, a compaction about 7), and **a cheap Worker is only useful if something checks its work**. Each item below says what the workaround is, why it exists, and what it costs.

**1. The mission and the plan are translated into English first; the report comes back in the mission's language.**
- *What.* The Architect writes the summary and every task in English whatever language the mission is written in. The Worker writes notes, reports and code comments in English and the Reviewer answers in English. Texts that must appear exactly as given (paths, identifiers, commands, UI strings, headings the mission requires) stay verbatim in the original language and in quotes. For a non-English mission the Architect adds a last task, `Mission report (<language>)`, that depends on all others; the Worker writes a report of the whole mission in the mission's language without changing files, the Reviewer checks language, coverage and facts, and the `✅ WORKFLOW APPROVED` Telegram notice carries that report.
- *Why.* The same text takes 5–15% fewer tokens in English (measured on one task: Qwen 490 → 416, Claude 753 → 675), which matters when the window is 64K and every retry resends the task. The small local model also follows rules written in English more reliably when the task, its own notes and the files are in one language; with a Russian task and English system rules it mixed both. The final report in the mission's language is there because the operator reads the result in their own language; making it a separate last task keeps the working language English for everything the models read during the run.
- *Cost.* One extra task per mission, and a translation step that can lose meaning. That is why anything that must match exactly is kept verbatim and quoted, and why the Reviewer checks the report against the facts. Prompts: `agent_prompts.example.csv` (the `LANGUAGE:` blocks).

**2. Compaction is short, early and sized to the model's real window.**
- *What.* A PreCompact hook asks the local model for a 1500–2000-token summary in fixed sections (Task, Findings, Changed files, Checks, Next step). Before each local run the runner reads `--ctx-size` from llama-server and sets the context window and the auto-compact trigger as a percentage of it; the runner's own `/compact` before a retry scales the same way. Tool output is capped (`BASH_MAX_OUTPUT_LENGTH`, `CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS`) and the tool list is trimmed, which cuts the system prompt from about 15K to about 4K tokens. The runner refuses to start if the trigger leaves less than 20000 tokens of headroom.
- *Why.* Claude Code's default summary is about 8K tokens, which took about 6 minutes at local generation speed; a fixed 40000-token pre-resume threshold compacted a 96K Worker at 46–52K, so the compaction took longer than the retry it preceded. A window that is changed on the server but not in the runner makes the model fail with an overflow instead of compacting.
- *Cost / open problem.* Every compaction still costs minutes, because the llama-server prompt cache is not reused for the compaction request (a full re-prefill of the prefix). The cause is not found yet; see "Known open problems" below.

**3. Retries, attempt limits and the operator.**
- *What.* A `needs_changes` retry resumes the Worker's session (`--resume`) and hands it its previous full report and the review; the Reviewer checks that parts it accepted earlier are still there. The retry counter takes the highest attempt logged for the task, and a task stops at `max_attempts_per_task` instead of retrying forever. A context overflow forces a compaction before the retry; if compaction fails, a fresh session gets the old session's digest (`GET /v1/sessions/{id}/digest`). `CLAUDE_RUNNER_RETRY_FRESH_SESSION=1` (off by default) starts a fresh session on a review retry instead of compacting the old one; the retry input is the task, the review, the previous report and the digest, with a character budget.
- *Why.* The local model sometimes cannot fix a review finding in three attempts, and a Reviewer can keep finding new issues in each attempt. An unbounded loop burns hours of GPU time, so the limit is hard.
- *How a failed task is handled.* The operator reads the last review, fixes or accepts the result by hand, and closes the task: the history gets an `operator_accept` row (not a Reviewer verdict) and the mission moves on. The record keeps the operator's closure visible, so statistics do not count it as a Reviewer pass.
- *The Reviewer's verdict is parsed leniently.* A local Reviewer wrote unescaped double quotes inside `reason` and failed the run; `Parse Review` now reads such a verdict leniently and, with no verdict at all, asks the same session again for the JSON only (up to `reviewer_max_retries`).

**4. Agents are made to search first, by a hook, not by a prompt.**
- *What.* `ahawr-search "<question>"` in the ahawr-runner image asks the retrieval layer for the most relevant fragments of the folder the agent works in. With `SEARCH_FIRST` a PreToolUse hook refuses exploratory `grep`/`rg`/`find`/`Grep`/`Glob` until the session has used `ahawr-search`, and reminds the agent every few searches afterwards. The command is fail-open (exit 0 when the service is down), says why it failed (rejected request, service error, unreachable, timeout), accepts the usual spellings of `--k`/`--budget`, and clamps the budget.
- *Why.* A prompt rule ("MANDATORY: search with ahawr-search first") was followed in 4 of 26 local Worker runs, and only early in the run, against 413 `grep` commands. Retrieval context at the start of a task is also not enough: the Worker's file-level precision was 46% and recall 25%, and one 3408-line patch file took 44.8% of the context tokens. So retrieval is on demand, the Reviewer's context is focused on the files the Worker changed, and large `.patch` files are demoted.
- *Cost.* A search costs a few seconds, and the first search of a new folder indexes it inside the request (8–9 s for 30 small files, hence the 30 s default timeout).

**5. The Reviewer can read, but not write.**
- *What.* The Reviewer profile runs in `dontAsk` mode with a read-only Bash allow-list (`ahawr-search`, `grep`, `ls`, `wc`, `head`, `tail`, `cat`, `diff`, `bash -n`, read-only `git`), and denies redirections to files and `git … --output`. `CLAUDE_RUNNER_REVIEWER_ALLOWED_TOOLS` replaces the list.
- *Why.* In `dontAsk` a command runs only if a rule allows it; one local mission logged 105 denied Bash calls from its Reviewers, which then judged reports they could not check.
- *Result placement.* The Reviewer cannot see `/tmp` of the Worker. The optional result placement rule asks agents to put files the Reviewer must verify into the mission working directory and to cite the exact path in the report.

**6. What the Reviewer cannot verify is accepted by the operator.**
The Reviewer judges the Worker's report and the files it can read. The Worker cannot run Docker, build a GPU image or run a live service, so a mission that needs those can pass review and still not work (a patch series once passed all reviews while it did not apply; a rebuilt image then crashed on the first request). For such missions the acceptance criteria say what the operator runs (for example `docker build` and a benchmark), and the mission is not considered done until that has passed. A change made by hand in a working tree must also end up in the artifact (the patch, the file under version control), not only in the tree; reviews cannot see the difference.

**7. Cost numbers are estimates.**
Claude Code reports a cost for every run. For the local model the image prices it like Claude Sonnet 5 (`ahawr-runner/managed-settings.json`) so that a local run can be compared with an all-Anthropic one; this is not a bill. Real spending is the Anthropic roles (usually the Opus Reviewer and Architect). The run's `cost_usd` is its own share: Claude Code restores the session's total on `--resume`, so the runner subtracts the previous run's total.

**8. Telegram notices are short and safe.**
Task and review notices carry the task id, the attempt, the score and the reason cut at a sentence, not the whole review. The text is cut first and HTML-escaped after, because escaping first and cutting second can split an entity and make Telegram reject the message.

**9. The Telegram control bot.**
`AHAWR_Status_Bot.json` is the control bot: it does not poll Telegram itself: n8n has no way to read the bot token inside an HTTP node, so a small host process, `data-tables/ops/tg_relay.py`, long-polls `getUpdates` with the token from `.env` (`TELEGRAM_BOT_TOKEN`) and posts each update to the workflow's webhook node `Telegram Update` (`AHAWR_TG_WEBHOOK_PATH`). The relay saves its offset only after n8n accepted an update, sets the bot's "/" menu with `setMyCommands` (the command list with descriptions is `tg_commands.py`, the same list `/help` and `/commands` print), and is started again by `queue_watch.py` when it is gone (`tg_relay.enabled` marks it as wanted). The bot answers only the chats named in `hermes_config.telegram_chat_id`; other chats are counted silently. It has two access levels — admin (control and edit commands) and viewer (view commands only) — and every mutating command (control and edit) is applied only after a confirmation (inline Approve/Deny buttons or a one-time code, 2-minute TTL, per-chat and one-time use). Every confirmed mutation is written to the `AHAWR Bot Audit Log` table by a dedicated insert node, and the write is verified by re-reading the row before the "было -> стало" reply. The bot cannot launch runs itself: confirmed `/start`, `/resume` and `/restart` insert a row into the `AHAWR Command Queue` table and the reply states the operator launch line (the operator executes it); confirmed `/retry` and `/accept` set the Live State flags the main workflow consumes during a running mission. The main workflow carries the control flags (`pause`, `stop_requested`, `accept_requested`, `retry_requested`, `steer_note`, `queue`) in its Live State row and gates on them between tasks (pause gate before each new task, stop check after each step, `Review Passed?` accepts on `accept_requested`, `Retry Current Task` allows one extra attempt on `retry_requested`, `Clear Consumed Flags` clears the consumed flags). Replies are sent with the Telegram node and the `telegramApi` n8n credential (HTML mode, inline buttons only when a reply has any); the token is never in a workflow file, and `AHAWR_Status_Bot.json` carries placeholders for the chat id and the webhook path (`data-tables/ops/patch_bot_webhook.py` fills them when the workflow is deployed). If Hermes' gateway runs its own Telegram bot, that bot needs its own token: one token can have only one `getUpdates` consumer. The commands that change a running mission need the control-flag patch of the main workflow, which is not wired into the live workflow yet; the view and help commands work.

The commands, by category:

| Category | Commands |
|---|---|
| view (read-only) | `/status [mission]`, `/missions`, `/mission <id>`, `/progress [mission]`, `/agents` (alias `/tasks`), `/usage [reset]`, `/insights [days]`, `/errors [N]`, `/config`, `/profile`, `/version`, `/whoami`, `/audit [N]` |
| control (confirmation required) | `/start <mission>`, `/resume [mission]`, `/stop`, `/restart`, `/pause [reason \| off]`, `/retry`, `/accept [reason]`, `/steer <text>`, `/queue [add \| list \| rm \| move \| clear]` |
| edit (confirmation required) | `/set <key> <value>`, `/model <role> <model> [--provider name]`, `/mission <id> edit <field> …`, `/undo [N]` |
| confirm | `/approve [session \| always]`, `/deny [all] [reason]` |
| help | `/help [<filter>]`, `/commands [page]`, `/start_greet` |

Only the fields in the allow-list in `docs/telegram-bot.md` (model/provider, poll and retry limits, mission name/objective/working folder/enabled) are editable; secrets are never shown or editable. The optional columns `telegram_status_bot_poll_seconds`, `telegram_status_bot_timeout_seconds`, `telegram_status_bot_confirm_ttl_seconds` and `telegram_status_bot_audit_table` in `hermes_config.example.csv` are empty (defaults 30, 30, 120, `AHAWR Bot Audit Log`).

**10. Operational details that are easy to miss.**
- The image sets `core.autocrlf=true`, so a Windows checkout mounted into the container does not show every CRLF file as modified (85 false changes once confused a scope check).
- Runs may last up to `CLAUDE_RUNNER_MAX_RUN_SECONDS` (10800 in this stack's `.env`); evaluation-heavy Worker runs hit two hours.
- Live Data Table exports and mission files are kept out of git (`data-tables/`); the repository ships `hermes_config.example.csv`, `agent_prompts.example.csv` and `missions.example.csv`.
- Data Tables live in n8n's database. This installation runs n8n on Postgres 16 (`ahawr-postgres` service in `docker-compose.yml`, `N8N_PG_PASSWORD` in `.env`) because SQLite on a Windows bind mount ended executions with `SQLITE_BUSY`; the tables are named `data_table_user_<id>` (quote them: the names are mixed case). Take a `pg_dump` before editing them directly. Prefer the n8n UI where it is enough.
- Worker and Reviewer cannot read `.env` files (every variant except `.env.example`) and cannot `git commit` or `git push`; the operator commits.

**11. The Worker model changes by attempt, and after a heavy task.**
- *What.* `roles_json` (the `hermes_config` row, or a mission's own) sets the model per attempt: for example attempt 1 on Haiku, attempt 2 on the local model, attempt 4 and later on Sonnet. A second key, `worker_escalate`, moves a task to a stronger model when the task was heavy: more than `above_steps` steps in the last run and a review score below `below_score` (the retry goes to the stronger model), or a split part whose split came from that many steps (the whole part runs on it). Example and every field: [`ahawr-runner/docs/roles-config.md`](ahawr-runner/docs/roles-config.md).
- *Why.* The local 2-bit Worker is cheap and fast, and it solves most tasks, but on a hard task it burns 150 steps and a whole attempt for nothing. A cloud model on the first attempt wastes money on easy tasks, so the cheap model goes first and the expensive one is called only on evidence: many steps and a poor score, or a split.
- *Why steps and score, and why after the task.* Stopping a run in the middle throws away work, and stopping a runaway run is the job of the adaptive split. The step count and the score are known only when a run has ended, so the choice is made for the next attempt or the next task. A first plain version, a score condition inside a chain value, was dropped: a chain stays a plain list of models and the exceptions live in one separate block.
- *Cost.* Missing data (the runner does not answer, no previous run) counts as unknown and the block does nothing; the chain then decides alone.

**12. One mission can use different clients, one per role.**
- *What.* The role in `roles_json` is written as `provider/model`, and the provider decides the client that runs it: Claude Code (`anthropic/...`), Codex (`codexsub/...` on a ChatGPT subscription, `codexlocal/...` on a local engine) or Hermes (`hermesstrata/...`). Each role, and each attempt of a role, picks its own. Example, the Worker in Codex and the Reviewer in Claude Code:

```json
{
  "worker":   {"1": "codexsub/gpt-5.6-terra"},
  "reviewer": {"1": "anthropic/sonnet"}
}
```

- *Why.* Both clients sign in with a subscription, so the runs are paid from its limits and not per API request. The workflow needs no change: it only calls the runner, and the runner starts the client of the role's provider.
- *Limits.* A Codex run on a ChatGPT subscription accepts only the models of that account (today `gpt-6-luna`, `gpt-5.6-terra`, `gpt-5.6-luna`), and every subscription has its own usage limit. Checked with one short run per client; a whole mission in such a mix has not been run yet. Fields and per-mission override: [`ahawr-runner/docs/roles-config.md`](ahawr-runner/docs/roles-config.md).

**Known open problems.**
- The llama-server prompt cache is not reused when Claude Code sends a compaction request, so each compaction re-prefills the whole prefix (about 7 minutes at 78K tokens; seven of them in one task). The cause (server build, Claude Code version or cache settings) is not established.
- The retrieval usage metric reports 0 opened files on live data, because runner run summaries carry no mission or task id to join them with retrieval requests.
- The built-in hashing embedder ranks rare identifiers poorly.
- Quality, price and speed comparisons between the local model and Anthropic models are single runs; see `CHANGELOG.md` for measured numbers.


## Troubleshooting

**Mission has no `state_namespace`.** The mission row needs a non-empty `state_namespace`, and the `Load Mission`
nodes must pass it on. It must be unique for independent missions, otherwise the state of another mission is reused.

**A run never finishes.** Check the runner (`GET /v1/runs/<id>`), the model provider, `*_max_polls` and
`*_poll_seconds` in `hermes_config`, and `CLAUDE_RUNNER_MAX_RUN_SECONDS`.

**The Reviewer keeps asking for changes.** Read the Worker report, the Reviewer prompt, the acceptance criteria and
the attempt limit. A rejection is not an infrastructure failure. A mission that fails after its last attempt stays
`failed`: the queue retries it once only when the entry has `retry_failed`, and spends that flag after the retry
(`queue_board.py spend-retry`), so a deterministic failure no longer loops.

## Design principles

- Orchestration is separate from content: the workflow runs the loop, Data Tables hold configuration, prompts and missions.
- Secrets are separate from configuration: n8n credentials and `.env`, never Git.
- Asynchronous execution is explicit: long model calls are run ids and polling.
- Tasks are reviewed one at a time by an independent Reviewer.
- State is persistent per mission (`mission -> state_namespace -> persisted state`).
- A new function ships behind a flag that is off by default; with the flag off behaviour is unchanged.
