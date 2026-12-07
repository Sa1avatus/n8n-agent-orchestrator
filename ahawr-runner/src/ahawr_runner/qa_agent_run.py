"""Start and poll the run of the ``qa_agent`` role.

The run is started through ``POST /v1/runs`` with role ``qa_agent``, the prompt of
the agent and the provider and model of the mission's ``qa_agent`` role, read from
the runner endpoint ``/v1/qa/agent-fallbacks`` (the resolver
``roles_config.qa_agent_config``): the body names provider and model instead of
leaving them to the runner's implicit role resolution or ``default_model``. When
the first run fails (not on a timeout or a cancelled run), it is started again for
each ``fallback`` model of the same role in order, named in the body. The run is polled with a
bounded number of polls and a delay; when it ends, its output is returned as the
final text. A timeout or a failed run returns a status the caller turns into a
FAIL for every item. The HTTP calls reuse the QA worker's runner helper
(``qa_worker._call``), so there is no second fetch helper.

The ``qa_agent_model_resolution`` flag of ``features_defaults.json`` gates this path: off (the
default) the run body is the pre-resolver one (no provider and no model) and the role's fallbacks
are read leniently as before; on, the body names the provider and model of the mission's
``qa_agent`` role and the run stops with no POST when that role cannot be resolved. The flag is
read from ``features_config.FEATURE_DEFAULTS``, the only feature source this process sees: the QA
worker has no ``BoardStore`` and the ``/v1/qa/*`` routes carry no ``features_json``, so the board's
override of the flag does not reach the worker.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from ahawr_runner import qa_worker
from ahawr_runner.board import BoardStore
from ahawr_runner.config import QA_MAX_MINUTES
from ahawr_runner.features_config import FEATURE_DEFAULTS
from ahawr_runner.roles_config import (
    QaAgentConfig,
    qa_agent_config,
    split_model,
)

logger = logging.getLogger(__name__)

# The agent run is bounded by the role's max_minutes (default 20): one poll
# per minute, one poll per max_minutes.
DEFAULT_MAX_POLLS = QA_MAX_MINUTES
DEFAULT_POLL_SECONDS = 60.0
QA_AGENT_ROLE = "qa_agent"
QA_AGENT_CONFIG_PATH = "/v1/qa/agent-fallbacks"
#: the flag of features_defaults.json that gates the resolved body of the qa_agent run
QA_AGENT_MODEL_RESOLUTION_FLAG = "qa_agent_model_resolution"


class QaAgentConfigError(Exception):
    """The ``qa_agent`` primary config is unusable: the config request failed, the
    answer was malformed, or the resolved role has no primary model. Raised by
    ``_agent_config`` before any run is started, so no default model is ever used."""


@dataclass(frozen=True)
class AgentOutcome:
    """The agent run result: ``completed`` with the final text, or a timeout or
    failure the caller turns into a FAIL for every item."""

    status: str
    final_text: str = ""
    reason: str = ""


def run_agent(
    prompt: str,
    working_directory: str,
    mission_id: str = "",
    max_polls: int = DEFAULT_MAX_POLLS,
    poll_seconds: float = DEFAULT_POLL_SECONDS,
) -> AgentOutcome:
    """Start the qa_agent run and poll it until it ends.

    With ``qa_agent_model_resolution`` on, the first body names the role, the prompt, the
    working directory and the provider and model of the mission's ``qa_agent`` role; an
    unresolvable role (missing config, invalid config, unreachable runner) returns ``failed``
    without any POST, so no default model is used. A failed run (not a timeout or a run the
    cancel route stopped) is started again for each ``options.fallback`` model of the role in
    order, with provider and model named in the body. With the flag off the run is started
    through ``_run_unresolved`` instead. On completion the output is ``final_text``; on a
    timeout, a failure or a cancelled run it is empty and ``reason`` says why.
    """
    if not _model_resolution_enabled():
        return _run_unresolved(prompt, working_directory, max_polls, poll_seconds)
    try:
        config = _agent_config(mission_id)
    except QaAgentConfigError as exc:
        logger.warning("qa_agent config unusable, no run is started: %s", exc)
        return AgentOutcome("failed", reason=str(exc))
    body: dict[str, Any] = {
        "input": prompt,
        "role": QA_AGENT_ROLE,
        "working_directory": working_directory,
        "provider": config.provider,
        "model": config.model,
    }
    outcome = _run_once(body, max_polls, poll_seconds)
    if outcome.status != "failed":
        return outcome
    for spec in config.fallbacks:
        provider, name = split_model(spec)
        logger.warning(
            "qa_agent on %s failed (%s); retrying on %s", config.model_spec, outcome.reason, spec
        )
        outcome = _run_once({**body, "provider": provider, "model": name}, max_polls, poll_seconds)
        if outcome.status != "failed":
            return outcome
    return outcome


def _model_resolution_enabled() -> bool:
    """The gate of the resolved body: ``qa_agent_model_resolution`` of features_defaults.json,
    off by default, so with the flag off the run runs exactly as before the resolver.

    shortcut: the shipped defaults are the only feature source this process has (no board
    store, no route carries features_json), so the board's override of the flag is not seen;
    upgrade when a runner route returns the resolved features of the mission."""
    return bool(FEATURE_DEFAULTS.get(QA_AGENT_MODEL_RESOLUTION_FLAG, {}).get("enabled", False))


def _run_unresolved(
    prompt: str, working_directory: str, max_polls: int, poll_seconds: float
) -> AgentOutcome:
    """The flag-off path, byte-for-byte the body before T024: the first POST names only the
    role, the prompt and the working directory (the runner takes provider and model from
    ``roles_json``); on a failed run the role's fallbacks are read leniently, and an
    unreachable runner logs and starts no retry rather than failing the run."""
    body: dict[str, Any] = {
        "input": prompt,
        "role": QA_AGENT_ROLE,
        "working_directory": working_directory,
    }
    outcome = _run_once(body, max_polls, poll_seconds)
    if outcome.status != "failed":
        return outcome
    for spec in _fallback_models():
        provider, name = split_model(spec)
        logger.warning("qa_agent failed (%s); retrying on %s", outcome.reason, spec)
        outcome = _run_once({**body, "provider": provider, "model": name}, max_polls, poll_seconds)
        if outcome.status != "failed":
            return outcome
    return outcome


def _fallback_models() -> list[str]:
    """The role's fallback models from the runner; empty when it cannot say."""
    try:
        answer = qa_worker._call("GET", QA_AGENT_CONFIG_PATH)
    except qa_worker.RunnerError as exc:
        logger.warning("qa_agent fallbacks not read: %s", exc)
        return []
    models = answer.get("fallbacks") if isinstance(answer, dict) else None
    return [str(item) for item in models] if isinstance(models, list) else []


def resolve_qa_agent_config(store: BoardStore, mission_id: str | None = None) -> dict[str, Any]:
    """The ``qa_agent`` role of one mission, read straight from the board store.

    Attempt 1 of the role comes from ``effective_roles`` (the global roles_json
    overridden by the mission's roles_json) through ``resolve``, and the primary pair is
    split by ``split_model``. ``fallback`` is that same role's ``options.fallback`` in the
    written order, without repeats and without the primary model. Raises
    ``QaAgentConfigError`` when roles_json is not JSON, the role is not configured or its
    model is not written as ``provider/model``: ``qa_agent`` has no default model, so
    there is nothing to return instead.
    """
    try:
        config = qa_agent_config(store, mission_id)
    except ValueError as exc:
        raise QaAgentConfigError(f"the {QA_AGENT_ROLE} roles config is unusable: {exc}") from exc
    return {"provider": config.provider, "model": config.model, "fallback": list(config.fallbacks)}


def _agent_config(mission_id: str) -> QaAgentConfig:
    """The ``qa_agent`` role of the mission from the runner: provider, model and the
    role's fallbacks. Raises ``QaAgentConfigError`` naming the failing step and the
    reason when the request fails, the answer is not an object, the role has no
    provider or model, or the model spec is not written as ``provider/model``."""
    path = f"{QA_AGENT_CONFIG_PATH}?mission_id={quote(mission_id)}"
    try:
        answer = qa_worker._call("GET", path)
    except qa_worker.RunnerError as exc:
        raise QaAgentConfigError(f"the {QA_AGENT_ROLE} config request failed: {exc}") from exc
    if not isinstance(answer, dict):
        raise QaAgentConfigError(
            f"the {QA_AGENT_ROLE} config answer is not an object: got {type(answer).__name__}"
        )
    provider = str(answer.get("provider", ""))
    model = str(answer.get("model", ""))
    if not provider or not model:
        raise QaAgentConfigError(
            f"the {QA_AGENT_ROLE} role has no primary model: provider or model is empty"
        )
    model_spec = str(answer.get("model_spec", ""))
    spec_provider, spec_name = split_model(model_spec)
    if not spec_provider or not spec_name:
        raise QaAgentConfigError(
            f"the {QA_AGENT_ROLE} primary model {model_spec!r} is not written as provider/model"
        )
    raw_fallbacks = answer.get("fallbacks")
    specs = [str(item) for item in raw_fallbacks] if isinstance(raw_fallbacks, list) else []
    # dict.fromkeys keeps the declared order while dropping repeats; the primary model is
    # never a fallback of itself.
    ordered = list(dict.fromkeys(spec for spec in specs if spec != model_spec))
    # A spec without provider/model would start a retry with an empty provider field, so it
    # is dropped from the chain rather than sent.
    fallbacks = [spec for spec in ordered if all(split_model(spec))]
    if len(fallbacks) != len(ordered):
        logger.warning(
            "qa_agent fallbacks skipped for specs not written as provider/model: %s",
            [spec for spec in ordered if spec not in fallbacks],
        )
    return QaAgentConfig(
        provider=provider,
        model=model,
        model_spec=model_spec,
        fallbacks=fallbacks,
    )


def _run_once(body: dict[str, Any], max_polls: int, poll_seconds: float) -> AgentOutcome:
    try:
        run = qa_worker._call("POST", "/v1/runs", body)
    except qa_worker.RunnerError as exc:
        return AgentOutcome("failed", reason=f"the run could not be started: {exc}")
    run_id = str(run.get("run_id", ""))
    status = ""
    for _ in range(max_polls):
        try:
            view = qa_worker._call("GET", f"/v1/runs/{run_id}")
        except qa_worker.RunnerError as exc:
            return AgentOutcome("failed", reason=f"the run could not be polled: {exc}")
        status = str(view.get("status", ""))
        if status == "completed":
            return AgentOutcome("completed", str(view.get("output", "")))
        if status == "cancelled":
            # A run stopped by the cancel route is not a model failure: retrying the
            # fallbacks would restart a run the operator ended on purpose.
            return AgentOutcome("cancelled", reason=_failure_reason(view))
        if status not in ("queued", "running"):
            return AgentOutcome("failed", reason=_failure_reason(view))
        time.sleep(poll_seconds)
    return AgentOutcome("timeout", reason=f"still {status} after {max_polls} polls")


def _failure_reason(view: dict[str, Any]) -> str:
    """The failed run's reason from its error field, or a plain sentence."""
    error = view.get("error")
    if isinstance(error, dict) and error.get("message"):
        return str(error["message"])
    return "the run ended failed"
