# Run totals in the reporting database

With `CLAUDE_RUNNER_RUN_TOTALS=1` and `AHAWR_REPORTS_DSN` set (both services), the runner writes every
finished run to the reporting database and the dashboard reads the figures from there. Off by default.

## Tables

| Table | One row per | Holds |
|---|---|---|
| `fact_run` | finished run | ids, role, model, provider, status, mission, task, attempt, thinking mode, times, cost, steps, compactions, token and generation-time totals, `record` (what the dashboard needs: no prompt, output or error text) |
| `fact_step` | figure event of a run (`step`, `compact`, `thinking_state`, `thinking_switch`) | tokens, `generation_ms`, `ttft_ms`, `duration_ms`, `tokens_per_s`, `entry` |
| `schema_version` | applied schema | `1` |

`fact_run.tokens_source` says where the totals come from: `events` (summed from the steps), `usage` (the event
log is gone, the totals are the engine's `details.usage`; no steps and no speed) or `none`.

## Load

A thread of the runner (`run_totals.TotalsLoader`) writes the runs the database does not hold yet, 200 at a
time, 30 s after they finish, and looks again every 60 s. The first start backfills all old runs the same way.
A database that does not answer is logged and tried again; the dashboard then asks the runner as before.

## For the usage cube

The mission `usage-stats-cube` builds on `fact_run` and `fact_step`: it adds the dimension tables and the
queries, and does not write a second loader for these two.
