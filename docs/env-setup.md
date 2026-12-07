# Filling in `.env`

`.env.example` has about 110 names. A working install needs **five or six**; the rest are tunables with working defaults.
Copy the file (`cp .env.example .env`), fill in the table below, then run:

```
python scripts/env_check.py
```

It prints `ok` or `MISSING` per engine and never prints a value.

## Always needed

| Name | What to put |
|---|---|
| `N8N_PG_PASSWORD` | any long random string (password of the n8n database) |
| `QA_PG_PASSWORD` | any random string (docker compose asks for it even when you do not use the QA profile) |
| `CLAUDE_RUNNER_SECRETS_KEY` | Fernet key for the encrypted key store. Generate: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |

Random string: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

## One block per engine you want to use

All engines are installed into the `ahawr-runner` image by default (Claude Code, Codex, Hermes, OpenCode).
Leave one out with `AHAWR_INSTALL_CLAUDE_CODE=false`, `AHAWR_INSTALL_CODEX_CLI=false` or `AHAWR_INSTALL_HERMES=false`
(these are image build flags: rebuild with `docker compose build ahawr-runner`).

| Engine | Needs in `.env` | Notes |
|---|---|---|
| Claude Code | `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`, subscription) **or** `ANTHROPIC_API_KEY` **or** a sign-in from the dashboard (below) | a token or key in `.env` wins over a sign-in |
| Codex | nothing for the ChatGPT subscription | sign in from the dashboard (below). For Codex on the local model see Strata. |
| Hermes | `AHAWR_HERMES_GATEWAY=1` and `AHAWR_HERMES_GATEWAY_KEY` (random string) | the gateway runs inside the runner container; the key is only used between the two |
| OpenCode | nothing in `.env` | add a provider from the `opencode` template in the dashboard (Providers) and enter its key there |
| Strata (local model on the host) | nothing required: add a provider in the dashboard (Providers) and enter the Strata key there. `AHAWR_STRATA_API_KEY` is only the older way for the ready-made `CODEXLOCAL` block | Strata must answer on the host at port 8080 (`curl http://127.0.0.1:8080/health`); change the address with `AHAWR_CODEXLOCAL_BASE_URL` / `AHAWR_HERMESSTRATA_BASE_URL` |

## Signing in from the dashboard instead of a key

Set `AHAWR_ENGINE_LOGIN=1` and `CLAUDE_RUNNER_HOST_ACTIONS_OPERATOR_KEY=<random string>` in `.env`, recreate the runner and the
dashboard, and leave `CLAUDE_CODE_OAUTH_TOKEN` and `ANTHROPIC_API_KEY` empty. Open Providers: the card **Engine sign-in**
shows both engines.

- **Claude Code:** press Sign in, open the link, sign in with the subscription, copy the code the page shows into the field, Send.
- **Codex:** press Sign in, open the link and enter the code shown on the card (device sign-in); nothing to paste back.

The login is kept in the volume `claude-runner-home`, so it survives a rebuild. A sign-in waits at most 15 minutes. The routes are
only on the loopback dashboard port, and the runner takes them only with the operator key.

## Leave empty unless you know you need it

| Group | Names | Default behaviour |
|---|---|---|
| Runner API auth | `CLAUDE_RUNNER_API_KEY` | empty = no auth; the port is bound to 127.0.0.1 |
| Dashboard login / TLS / LAN | `DASHBOARD_*`, `AHAWR_DASHBOARD_LAN_*` | loopback only, no login |
| Telegram | `TELEGRAM_BOT_TOKEN`, `DASHBOARD_TELEGRAM_*`, `DASHBOARD_GUARDS_TG_*` | notices are off |
| Queue webhook | `QUEUE_N8N_WEBHOOK_*` | filled in after you create the n8n credential |
| Retrieval | `RETRIEVAL_*` | built-in embedder and reranker, nothing external |
| Reports | `AHAWR_REPORTS_DSN` | usage cube off |

Values with a default in `docker-compose.yml` (`${NAME:-default}`) can be left out of `.env` altogether.

## Never

Do not commit `.env`. Keys of cloud providers (OpenRouter, DeepSeek, ...) do not go into `.env`: enter them in the dashboard.
