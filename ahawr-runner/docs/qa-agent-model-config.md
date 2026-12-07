# QA agent model config: the resolver, the endpoint and its fallback rule

Status: implemented in the runner; the live-board rollout (last section) is an
operator step and was not run.

## Root cause: the empty model reached `settings.default_model`

A `qa_agent` run used to be started without provider and model in the body.
`POST /v1/runs` then filled the model from the runner-wide default:
`model = request.model.strip() or self.settings.default_model` (`runs.py:423`),
where `default_model` comes from `CLAUDE_RUNNER_DEFAULT_MODEL` (`config.py:701`,
`config.py:883`). An unresolvable `qa_agent` role therefore ran the agent prompt
on whatever default the runner happened to carry, and `options.fallback` of the
role was validated but never used (CHANGELOG, 1.4.400).

The contract fixes this at the source: the QA worker reads the resolved role from
the runner endpoint and names `provider` and `model` explicitly in every run
body, so the default-model substitution in `runs.py` is never reached by a
`qa_agent` run (`qa_agent_run.py:5-8`).

## The resolver

`roles_config.py:468`:

```python
def qa_agent_config(board: BoardStore, mission_id: str | None = None) -> QaAgentConfig:
```

- resolves the `qa_agent` role for attempt 1 through `resolve()`
  (`roles_config.py:347`): global `roles_json` overridden per role by the
  mission's `roles_json` (`effective_roles`, `roles_config.py:327-331`);
- returns the frozen dataclass `QaAgentConfig` (`roles_config.py:298-306`):
  `provider`, `model`, `model_spec` (the full `provider/model` string) and
  `fallbacks` = the role's `options.fallback`, in written order, duplicates
  dropped, the primary model never repeated as a fallback;
- raises `ValueError` when the role is missing or its model is not written as
  `provider/model`; `qa_agent` is not in `DEFAULT_MODELS` (`roles_config.py:285`),
  so the resolver itself has no default model to fall back to.

## The endpoint

`GET /v1/qa/agent-fallbacks` (`api.py:650-654`), bearer-authenticated
(`dependencies=[Depends(authorize)]`).

Request parameters:

- `mission_id` (optional query parameter, `mission_id: str | None = None`);
  without it the global `roles_json` answers the role.

Response keys (`api.py:251-255`): `provider`, `model`, `model_spec`, `fallbacks`.

Controlled error cases (`_qa_agent_role_answer`, `api.py:242-256`): when the
resolver raises `ValueError` or `RuntimeError` (missing config, invalid JSON, no
`qa_agent` model, model not written as `provider/model`), the answer keeps the
same keys with empty values and status 200:

```json
{"provider": "", "model": "", "model_spec": "", "fallbacks": []}
```

**No default model is substituted in any of these cases**: `settings.default_model`
is never in the payload (pinned by `tests/test_api_qa.py`, the
`test_agent_fallbacks_answer_empty_for_a_broken_qa_config` parametrized test).

## The client side

- `_agent_config(mission_id: str) -> QaAgentConfig` (`qa_agent_run.py:98-134`)
  GETs `/v1/qa/agent-fallbacks?mission_id=<url-encoded mission>` and raises
  `QaAgentConfigError` (`qa_agent_run.py:38-41`) when the request fails, the
  answer is not an object, provider or model is empty, or `model_spec` is not
  written as `provider/model`.
- `run_agent` (`qa_agent_run.py:54-95`) catches that error before any POST and
  returns `failed` with the reason: no run is started, so no default model runs.

## The fallback rule

Retries happen **only after a run whose status is `failed`**
(`qa_agent_run.py:85-95`): if the first outcome is not `failed` the run returns
as is. A `timeout` (polls exhausted, `qa_agent_run.py:159`) and a `cancelled`
run stopped by the cancel route (`qa_agent_run.py:152-155`) are not model
failures and start no fallback. For each `fallbacks` entry, in order, the spec
is split with `split_model` and the run is started again with its `provider` and
`model` named in the body; the first non-`failed` outcome is returned. Polling
is bounded: `DEFAULT_MAX_POLLS = QA_MAX_MINUTES`, `DEFAULT_POLL_SECONDS = 60.0`
(`qa_agent_run.py:30-33`).

## Operator rollout steps (not run)

These are live-board and container steps, outside a Worker's reach, and none of
them was executed by the code tasks:

1. Add `"options": {"fallback": [...]}` to the `qa_agent` role in the live
   `roles_json` through the n8n board interface. The staged snapshot
   (`data-tables/ops/bench_engines_roles_saved.json.done`) still shows
   `qa_agent` with only `think`, `max_minutes` and `max_cost_usd` and no
   `fallback`, so on the live board the resolver answers an empty `fallbacks`.
2. Make the runner code live by recreating the runner service through
   `POST /v1/host-actions` (the runner's whitelist decides the tier; no Worker
   runs `docker`).
3. Run one live mission with a broken or model-less `qa_agent` role to confirm
   the controlled empty answer and a real `failed`-then-fallback cycle end to
   end; no such run is recorded.

Tests pinned in git cover the resolver and the endpoint shape:
`tests/test_roles_config.py` (fallbacks from the same resolved role, repeats
dropped), `tests/test_api_qa.py` (global and mission roles, the empty error
answer), `tests/test_qa_agent_run.py` (the `failed`-only retry order).
