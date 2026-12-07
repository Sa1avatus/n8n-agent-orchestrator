"""Per-run isolated OpenCode config: the ``opencode.json`` directory the runner builds for a run.

Each run gets its own directory keyed by the run id under a private root, never the shared
``~/.config/opencode`; the wiring later points the child at it with ``OPENCODE_CONFIG``. The
provider entry carries the base URL and the model id, and names only the environment variable
that holds the API key: no key value is ever written into the file. The file is created with
mode 0600 and cleanup removes the directory, safe on every exit path (success, failure,
cancellation, timeout) and safe to call twice.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

CONFIG_ROOT_NAME = "ahawr-opencode-config"  # shortcut: temp root; configs live only for one run
CONFIG_FILE_NAME = "opencode.json"
CONFIG_FILE_MODE = 0o600
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
ENV_VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")  # same shape as cli_engine env_vars
#: OpenCode reaches any OpenAI-compatible server through this package (chat completions), the
#: built-in "openai" provider speaks the Responses API that local gateways do not serve
COMPATIBLE_PACKAGE = "@ai-sdk/openai-compatible"
VERSIONED_URL_RE = re.compile(r"/v\d+/?$")


@dataclass(frozen=True)
class CompactionPlan:
    """The window of the model and the compaction OpenCode applies to it, in tokens. The numbers
    come from the rule of the other engines (context_probe.autocompact_trigger): OpenCode
    compacts when the context reaches ``window - reserved_tokens``."""

    window_tokens: int
    output_tokens: int
    reserved_tokens: int
    prompt: str = ""


def _config_root(root: str | None) -> Path:
    return Path(root) if root else Path(tempfile.gettempdir()) / CONFIG_ROOT_NAME


def config_dir_for_run(run_id: str, root: str | None = None) -> Path:
    """The isolated config directory of one run: keyed by run id, never a shared path."""
    if not RUN_ID_RE.fullmatch(run_id):
        raise ValueError(f"run id is not path-safe: {run_id!r}")
    return _config_root(root) / run_id


def build_opencode_config(
    run_id: str,
    provider_id: str,
    base_url: str,
    model: str,
    api_key_env: str,
    root: str | None = None,
    compaction: CompactionPlan | None = None,
) -> Path:
    """Create the run directory with its 0600 ``opencode.json`` and return the directory path.

    The API key reaches the child only through ``api_key_env``, the name of the environment
    variable holding it: the value itself is never written.
    """
    if not ENV_VAR_NAME_RE.fullmatch(api_key_env):
        raise ValueError(f"api key env name is not an env var name: {api_key_env!r}")
    if not provider_id or not base_url or not model:
        raise ValueError("provider_id, base_url and model are required for the OpenCode config")
    #: the model id the provider lists is the part after "<provider>/"
    model_id = model.split("/", 1)[1] if "/" in model else model
    root_url = base_url.rstrip("/")
    if not VERSIONED_URL_RE.search(root_url):
        root_url += "/v1"  # a base URL saved without the API version, as the providers rows hold it
    config: dict[str, object] = {
        "model": model,
        # "opencode run" rejects every permission question, and without this the run ends right
        # there with exit 0 and half a report; the call stays rejected, the model goes on
        "experimental": {"continue_loop_on_deny": True},
        "provider": {
            provider_id: {
                "npm": COMPATIBLE_PACKAGE,
                "name": provider_id,
                "options": {"baseURL": root_url, "apiKey": "{env:" + api_key_env + "}"},
                "models": {model_id: {"name": model_id}},
                # a reference to the variable holding the key, never the key value
                "env": [api_key_env],
            }
        },
    }
    if compaction is not None:
        # without a limit OpenCode does not know the window of a custom model and never compacts
        models = config["provider"][provider_id]["models"]  # type: ignore[index]
        models[model_id]["limit"] = {
            "context": compaction.window_tokens,
            "output": compaction.output_tokens,
        }
        config["compaction"] = {"auto": True, "prune": True, "reserved": compaction.reserved_tokens}
        if compaction.prompt:
            config["agent"] = {"compaction": {"prompt": compaction.prompt}}
    directory = config_dir_for_run(run_id, root)
    directory.mkdir(parents=True, exist_ok=True)
    config_path = directory / CONFIG_FILE_NAME
    # the mode is applied at creation and re-applied after, so the file is never world-readable
    fd = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, CONFIG_FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(config, indent=2) + "\n")
    os.chmod(config_path, CONFIG_FILE_MODE)
    return directory


def cleanup_opencode_config(config_dir: Path) -> None:
    """Remove the run's config directory; a no-op when it is already gone."""
    if config_dir.is_dir():
        shutil.rmtree(config_dir)
