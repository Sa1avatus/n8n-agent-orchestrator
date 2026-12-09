<p align="center"><img src="docs/img/banner.svg" alt="AHAWR: Agentic Hub for Automation Workflow Routing" width="100%"></p>

<p align="center">
Long coding missions on local and cloud models: planned, built, reviewed and watched.<br>
An n8n workflow drives the loop, <code>ahawr-runner</code> runs the models, a dashboard shows everything.
</p>

<p align="center">
<a href="CHANGELOG.md">Changelog</a> · <a href="ROADMAP.md">Roadmap</a> · <a href="https://sa1avatus.github.io/n8n-agent-orchestrator/roadmap.html"><b>Roadmap page</b></a> · <a href="#installation">Installation</a> · <a href="#documentation">Documentation</a> · <a href="#русская-версия">Русская версия</a>
</p>

<!-- stats:start -->
| Version | Missions completed | Executors | Models in use |
|:---:|:---:|:---:|:---:|
| **1.15.020** | **31** | Claude Code · Codex · Hermes · OpenCode (experimental) | local Qwen3.8 Flash-next Q2_0 · Haiku 5.5 · Sonnet 5.5 · Opus 5.5 · Fable 5.2 |
<!-- stats:end -->

## How a mission runs

<p align="center"><img src="docs/img/flow.svg" alt="Mission, Architect, Worker, Reviewer, QA; n8n, ahawr-runner, models, dashboard" width="100%"></p>

1. A **mission** (objective, rules, acceptance criteria, working folder) is taken from the queue.
2. The **Architect** splits it into small tasks. A task that runs too long is split again (adaptive split).
3. The **Worker** does one task at a time, in its own session, with context from the retrieval service.
4. An independent **Reviewer** scores the result: pass, or retry with the review as feedback. A task stops at its attempt limit and the operator decides.
5. The **QA agent** can check the user interface of a finished task against a contract (optional, per mission).
6. After the last task the result is reported (dashboard, Telegram). State is kept in Postgres and in n8n Data Tables, so an interruption resumes where it stopped.

Each role can use a different client and model, and each attempt of a role can use its own (`roles_json`): for example the Worker on the local model first and on Sonnet after two failures, the Reviewer on Opus.

## What is inside

| Part | What it does |
|---|---|
| **n8n workflows** | `AHAWR_Workflow.json` (the loop, retries, persistence, notices), `Run_Manager_v1.json` (run, poll, retry, compaction), `AHAWR_Mission_Results.json` (per-mission totals), `AHAWR_Status_Bot.json` (Telegram control) |
| **`ahawr-runner`** | one `/v1/runs` API in front of the executors: Claude Code, Codex, Hermes and, experimentally, OpenCode; sessions, compaction, thinking policy, providers, host actions |
| **Dashboard and board** | live runs with cost, cache and speed, filters and search, the run task-list panel, mission export; the mission board (Projects, Kanban, Lanes, Sprint, Grid), Providers, Control and Guards tabs, statistics popups |
| **Queue container** | `ahawr-queue` starts the missions of the board queue one by one (flag `queue_container`) |
| **QA** | `ahawr-qa`: scenario and contract based checks of the dashboard, run by an agent or by the gate |
| **Retrieval service** | hybrid search over the workspace for the Worker and the Reviewer |
| **LiteLLM + llama.cpp** | the local model (Qwen3.8 Flash-next Q2_0 on Strata) with prompt cache and speculative decoding |
| **Postgres** | n8n's database and the board schema (missions, queue, statistics, providers, lessons) |

## Where we are

<!-- status:start -->
| | |
|---|---|
| ✅ **Done** | Claude Code runner · mission board and its views (0.5 – 0.7) · guards, cloud thinking control, adaptive split (0.8) · QA role and Guards tab (0.9) · features config, QA gate and container (0.10) · host actions, queue from the board, providers, report tasks, lessons, QA agent (0.11) · Hermes engine, think proxy (0.13) · three executors behind one API (1.0) · queue container, runner-owned engine registry, OpenCode engine, run task-list panel, mission export, Glass Modern, unified dashboard with filters and mission groups (1.1 – 1.5) |
| 🔄 **Now** | Usage statistics and reports (a separate reports database, a cube-like view with XLSX export) · OpenCode live token stream · the queue container cutover |
| ➡️ **Next** | The runner works with any of the clients in every role · lessons library on · DeepSeek Harness evaluated · the review and refactor mission before the next major release |
<!-- status:end -->

Full plan with milestones and progress: [ROADMAP.md](ROADMAP.md) · page version: [sa1avatus.github.io/n8n-agent-orchestrator](https://sa1avatus.github.io/n8n-agent-orchestrator/roadmap.html).

## Which engine to choose

All engines ship in the runner image, so there is nothing extra to install: you pick one per role. **Start with Claude Code**, also with a local model.

The same small coding task ([`scripts/engine_smoke`](scripts/engine_smoke): fix two bugs, rename a constant, add a function with its test; 9 checks), 5 runs per engine on one local model (Qwen4 35B on Strata), December 2026:

| Engine | Passed | Median time (min–max) | Steps | Tool calls | Tool errors in 5 runs | Output tokens |
|---|---|---|---|---|---|---|
| **Claude Code** 2.1.337 | 5/5 | **76 s** (66–82) | 10 | 22 | 2 | 4 563 |
| OpenCode 1.19.6 | 4/5 | 92 s (77–114) | 11 | 22 | 0 | 4 725 |
| Codex 0.174.0 | 5/5 | 116 s (112–163) | 14 | 20 | 3 | 7 340 |
| Hermes 0.23.6 | 5/5 | 183 s (135–358) | 24 | 34 | 7 | 10 243 |

- **Local model:** Claude Code was the fastest and the most even. OpenCode is close, but one run did not meet the task. Codex and Hermes also pass, they take more steps and write more.
- **Cloud models**, one run each: Claude Code with Haiku 5.5 took 28 s, Codex with GPT-5.6-terra on a ChatGPT subscription 84 s; both passed.
- This is one small task on one machine: read it as an order of magnitude, not a benchmark. Repeat it on your own model with the script above.

## Quick start

```powershell
git clone https://github.com/Sa1avatus/n8n-agent-orchestrator.git
cd n8n-agent-orchestrator
python scripts/setup_env.py   # makes .env and generates the random keys; never commit .env
docker compose up -d
```

Then import the workflows, create the Data Tables and run the first mission: [step by step](#installation).

## Installation

Requirements: Git, Docker Desktop (Compose v2), and at least one way to reach a model: an Anthropic API key or a `claude setup-token` token, a ChatGPT subscription for Codex, or a local OpenAI-compatible server (llama.cpp) behind LiteLLM. The reference setup is Windows with the drive mounted into the containers (`AHAWR_HOST_DRIVE`).

1. **Clone and configure.** Run `python scripts/setup_env.py` (it makes `.env` and generates the random keys), then add your accounts: [docs/env-setup.md](docs/env-setup.md). Every setting is commented in `.env.example`. `.env` is never committed and no agent reads it.
2. **Start the stack.** `docker compose up -d --build` starts Postgres, n8n (`http://localhost:5678`), `ahawr-retrieval`, `ahawr-runner`, LiteLLM and `ahawr-dashboard`. The optional containers `ahawr-qa`, `qa-postgres` and `ahawr-queue` have their own switches in `docker-compose.yml` and [`queue-container.md`](ahawr-runner/docs/queue-container.md), [`qa-container.md`](ahawr-runner/docs/qa-container.md). Check with `docker compose ps`.
3. **Import the workflows** in n8n: `Run_Manager_v1.json` first, then `AHAWR_Workflow.json`, and optionally `AHAWR_Mission_Results.json` and `AHAWR_Status_Bot.json`. Copy the id of the imported Run Manager from its URL (`/workflow/<id>`) into the `run_manager_workflow_id` column of `hermes_config` when it differs from the one in the example. Credentials (Telegram, n8n API) are created in n8n, never in the workflow files.
4. **Create the Data Tables** `hermes_config`, `agent_prompts` and `missions` from `hermes_config.example.csv`, `agent_prompts.example.csv` and `missions.example.csv` (the first and the last use `;`). Enable exactly one `claude-code` row of `hermes_config`: all roles on Anthropic, the Worker on the local model, or another mix. Every mission needs a non-empty `state_namespace`. Create three more tables for the state the workflows write (the board looks all five tables up by these exact names, so a wrong name shows as `unavailable` on the board), from the headers of `task_state.example.csv` (name it `Autonomous Agent Task State`), `task_attempts.example.csv` (`Autonomous Agent Task Attempts`) and `live_state.example.csv` (`Autonomous Agent Live State`). Set the column types on import: `task_index`, `task_attempt`, `total_tasks`, `last_review_score` and `review_score` are numbers; `paused`, `stop_requested`, `accept_requested` and `retry_requested` are booleans; the rest are text. The board finds all tables by these names. Then create the board's own tables, and run the second file again if it warns about missing tables:

   ```
   docker exec -i ahawr-postgres psql -U n8n -d n8n -v ON_ERROR_STOP=1 < ahawr-runner/docs/board-schema.sql
   docker exec -i ahawr-postgres psql -U n8n -d n8n -v ON_ERROR_STOP=1 < ahawr-runner/docs/board-role.sql
   docker exec -i ahawr-postgres psql -U n8n -d n8n -v ON_ERROR_STOP=1 < ahawr-runner/docs/lessons.sql
   docker exec -i ahawr-postgres psql -U n8n -d n8n -v ON_ERROR_STOP=1 < ahawr-runner/docs/board-ops-agent-schema.sql
   ```
5. **Add providers.** The Providers tab of the board (flag `providers_db`) manages providers, models and write-only keys; see [`providers.md`](ahawr-runner/docs/providers.md). The engine of a provider (`claude`, `codex`, `hermes`, `cli`) decides which client runs it.
6. **Run a small first mission**, read-only, for example "read this file and return a short summary", and watch it on the dashboard (`http://localhost:8701`). Only after Architect, Worker and Reviewer work end to end start real missions.
7. **Optional:** retrieval for the Worker and the Reviewer (`retrieval_enabled`), the local model, Telegram notices and the control bot. See [`docs/runner-and-retrieval.md`](docs/runner-and-retrieval.md), [`docs/thinking-control.md`](docs/thinking-control.md) and [`docs/telegram-bot.md`](docs/telegram-bot.md).

Operation after the install: the operator tools (`data-tables/ops`: queue scripts, patches of the live workflow) are not part of the repository. The live workflow is exported at launch and patched by `data-tables/ops/*_patch.py`, so `AHAWR_Workflow.json` is the source and not what is running; facts about the running workflow come from a fresh export.

## Configuration

| Where | What |
|---|---|
| `hermes_config` (Data Table) | per profile: models and providers of the roles, `roles_json` (model per attempt and escalation), poll and retry limits, retrieval, thinking, `features_json` (flags and their parameters), `runner_url`, the Run Manager workflow id |
| `agent_prompts` (Data Table) | versioned prompts of the Architect, the Worker and the Reviewer, kept outside the workflow |
| `missions` (Data Table) and the board | objective, rules, acceptance criteria, working folder, `state_namespace` (state isolation), per-mission overrides of the settings above |
| `.env` | secrets and deployment addresses; see `.env.example` |
| `ahawr-runner/src/ahawr_runner/features_defaults.json` | the single list of feature flags and their parameter minimums; the Features screen of the board and `PUT /api/board/features` change the live values ([`features-config.md`](ahawr-runner/docs/features-config.md)) |

New functions ship behind a flag. The defaults file lists the flags that this installation keeps on; a fresh checkout with its own `features_json` can switch each one.

Secrets stay out of Git: `.env`, database files, runtime state, API keys, tokens, passwords, model weights and local logs. Use n8n Credentials, `.env` or the write-only key store of the Providers tab.

## Repository layout

```text
.
├── AHAWR_Workflow.json            the one workflow for every engine
├── Run_Manager_v1.json            run / poll / retry / compaction sub-workflow of the runner
├── AHAWR_Mission_Results.json     writes the per-mission results table
├── AHAWR_Status_Bot.json          Telegram status and control bot
├── *.example.csv                  Data Table examples: hermes_config, agent_prompts, missions
├── ahawr-runner/                  the runner API, dashboard, board, guards, queue controller, QA; its tests and docs
├── retrieval-service/             ahawr-retrieval (Context Retrieval Layer)
├── litellm/, llama/               LiteLLM config and hook, llama.cpp chat templates
├── docs/                          engines, retrieval, thinking control, Telegram, the roadmap page (GitHub Pages)
├── scripts/, evals/               helper scripts and the evaluation harness
├── docker-compose.yml, Dockerfile the stack
├── .env.example                   every setting, commented
├── CLAUDE.md                      rules for coding agents working in this repository
├── ARCHITECTURE_CONTRACT.md       the retrieval integration contract (written for the Hermes-era workflow; history)
├── CHANGELOG.md, ROADMAP.md
└── README.md
```

`data-tables/` (your exports and the operator scripts) and `data/` are kept out of Git.

## Documentation

| | |
|---|---|
| [`CHANGELOG.md`](CHANGELOG.md) · [`ROADMAP.md`](ROADMAP.md) | every release, newest first · milestones and the mission queue |
| [`ahawr-runner/README.md`](ahawr-runner/README.md) | the runner, its API and settings |
| [`docs/design-notes.md`](docs/design-notes.md) | why the stack is built this way: constraints of a small local model and the workarounds, troubleshooting, principles |
| [`docs/runner-and-retrieval.md`](docs/runner-and-retrieval.md) | Claude Code in the runner, the local Worker model settings, the retrieval layer and its checklist |
| [`docs/engine-contract.md`](docs/engine-contract.md) | the engine contract: one interface, the registry, the engines `claude`, `codex`, `hermes`, `cli` |
| [`docs/opencode-engine.md`](docs/opencode-engine.md) · [`opencode-cli.md`](ahawr-runner/docs/opencode-cli.md) | OpenCode through the generic `cli` engine (flag `opencode_engine`), the live token stream (`opencode_live_stream`), the status icon, the operator steps |
| [`docs/hermes-engine.md`](docs/hermes-engine.md) · [`codex-executor.md`](docs/codex-executor.md) · [`deepseek-harness.md`](docs/deepseek-harness.md) | the Hermes and Codex executors, the DeepSeek Harness evaluation |
| [`docs/thinking-control.md`](docs/thinking-control.md) · [`cold-prefill`](docs/cold-prefill) · [`cloud-thinking.md`](docs/cloud-thinking.md) | thinking policy, cold prefill, cloud thinking |
| [`docs/run-event-format.md`](docs/run-event-format.md) · [`provider-block-schema.md`](docs/provider-block-schema.md) | the stable contracts: run events, the provider block |
| [`docs/adaptive-split.md`](docs/adaptive-split.md) · [`mission-dependencies.md`](docs/mission-dependencies.md) · [`mission-authoring.md`](docs/mission-authoring.md) | splitting long tasks, dependencies between missions, writing missions |
| [`docs/telegram-bot.md`](docs/telegram-bot.md) · [`dashboard-lan-access.md`](docs/dashboard-lan-access.md) | the Telegram bot, the LAN dashboard port |
| [`docs/retrieval/`](docs/retrieval/ARCHITECTURE.md) · [`retrieval-service/README.md`](retrieval-service/README.md) | the retrieval layer |
| [`ahawr-runner/docs/board-design.md`](ahawr-runner/docs/board-design.md) · [`board-data-model.md`](ahawr-runner/docs/board-data-model.md) · [`board-views.md`](ahawr-runner/docs/board-views.md) · [`board-ops.md`](ahawr-runner/docs/board-ops.md) | the board: design, data model, views, operations |
| [`dashboard-tab-registry.md`](ahawr-runner/docs/dashboard-tab-registry.md) · [`task-list-panel.md`](ahawr-runner/docs/task-list-panel.md) · [`stats-popup.md`](ahawr-runner/docs/stats-popup.md) · [`runner-stats-performance.md`](ahawr-runner/docs/runner-stats-performance.md) | the unified dashboard, the run task-list panel, statistics popups and the statistics request flow |
| [`providers.md`](ahawr-runner/docs/providers.md) · [`roles-config.md`](ahawr-runner/docs/roles-config.md) · [`features-config.md`](ahawr-runner/docs/features-config.md) | providers and keys, roles per attempt, the feature flags |
| [`host-actions.md`](ahawr-runner/docs/host-actions.md) · [`queue-from-board.md`](ahawr-runner/docs/queue-from-board.md) · [`queue-container.md`](ahawr-runner/docs/queue-container.md) · [`release-mount.md`](ahawr-runner/docs/release-mount.md) | container actions by request, the queue in the board, the queue container, the release folder the containers import from |
| [`report-pack.md`](ahawr-runner/docs/report-pack.md) · [`lessons.md`](ahawr-runner/docs/lessons.md) | report tasks, the lessons library |
| [`qa-agent.md`](ahawr-runner/docs/qa-agent.md) · [`qa-container.md`](ahawr-runner/docs/qa-container.md) · [`qa-gate.md`](ahawr-runner/docs/qa-gate.md) | the QA agent, container and gate |
| [`docs/naming.md`](docs/naming.md) · [`CLAUDE.md`](CLAUDE.md) | naming rules, the rules for coding agents |

## Versioning

The stack has one version, the version of the `ahawr-runner` package (`ahawr-runner/pyproject.toml`, also reported by the runner API in `api.py`). The number is `X.Y.Z`:

- a step with new functions raises the middle number by 1 (`1.4.600` → `1.5.000`) and sets the last number to 0;
- a release that only fixes bugs raises the last number by 100 (`1.5.000` → `1.5.100`);
- a small change (documentation, wording, a small fix) raises it by 10, a tiny one (a typo, a link) by 1.

Every push adds an entry to [`CHANGELOG.md`](CHANGELOG.md) with the version and the changes. **1.0.0** (2026-11-05) froze the contracts, not the feature list: the `/v1/runs` API, the run event format, the provider block and the JSON settings of `hermes_config`. A change to any of them is a new middle number and is announced in the changelog.

## License

Add the license that matches your intended distribution model.

---

## Русская версия

**AHAWR** (Agentic Hub for Automation Workflow Routing) запускает длинные кодовые миссии на локальных и облачных моделях: Архитектор делит миссию на задачи, Исполнитель (Worker) делает по одной задаче, независимый Ревьюер оценивает результат, при необходимости задачу переделывают, а n8n ведёт весь цикл. Состояние хранится в Postgres и таблицах n8n, поэтому прерванная миссия продолжается с того же места.

**Из чего состоит.** Воркфлоу n8n (`AHAWR_Workflow.json`, `Run_Manager_v1.json`, `AHAWR_Mission_Results.json`, `AHAWR_Status_Bot.json`); `ahawr-runner` с единым API `/v1/runs` перед исполнителями Claude Code, Codex, Hermes и (экспериментально) OpenCode; дашборд и доска миссий (Проекты, Канбан, Дорожки, Спринт, Таблица, вкладки Провайдеры, Управление и Стражи, панель списка задач запуска, экспорт миссии); контейнер очереди `ahawr-queue`; QA-агент; сервис поиска по рабочей папке `ahawr-retrieval`; LiteLLM и llama.cpp для локальной модели.

**Какой движок выбрать.** Все движки уже есть в образе раннера, выбирается движок для роли. По нашим прогонам на локальной модели начинать стоит с Claude Code (5/5, медиана 76 с); OpenCode близко (92 с, но 4/5), Codex (116 с) и Hermes (183 с) делают больше шагов. Таблица и условия: [Which engine to choose](#which-engine-to-choose).

**Установка** (подробно в разделе [Installation](#installation)): выполнить `python scripts/setup_env.py` (создаст `.env` и сгенерирует случайные ключи) и добавить свои учётные записи ([docs/env-setup.md](docs/env-setup.md)); `docker compose up -d --build`; импортировать в n8n `Run_Manager_v1.json`, затем `AHAWR_Workflow.json`; создать таблицы `hermes_config`, `agent_prompts`, `missions` из примеров `*.example.csv` (включить ровно одну строку `claude-code`; у каждой миссии непустой `state_namespace`); добавить провайдеров на вкладке Providers; запустить маленькую миссию «только чтение» и смотреть её на дашборде `http://localhost:8701`.

**Настройка.** Модели и провайдеры ролей, `roles_json` (модель по номеру попытки и эскалация), лимиты опроса и повторов, поиск, мышление и флаги функций (`features_json`) лежат в `hermes_config`; промпты в `agent_prompts`; цели, правила и критерии приёмки в `missions` и на доске. Секреты не попадают в Git: `.env`, ключи, токены, базы и локальные журналы.

**Версии.** `X.Y.Z`: шаг с новыми функциями увеличивает среднее число на 1 (`1.4.600` → `1.5.000`), исправление ошибок добавляет 100 к последнему числу, небольшая правка 10, мелкая 1. Каждый пуш добавляет запись в [`CHANGELOG.md`](CHANGELOG.md); план в [`ROADMAP.md`](ROADMAP.md).

**Документация.** Таблица [Documentation](#documentation) выше; почему система устроена именно так (ограничения маленькой локальной модели и обходные пути): [`docs/design-notes.md`](docs/design-notes.md).
