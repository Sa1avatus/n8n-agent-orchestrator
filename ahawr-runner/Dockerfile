# ahawr-runner: Hermes-compatible /v1/runs API over the Claude Code CLI.
FROM node:22-bookworm-slim

# Engine versions: a channel (stable, latest) or a number. `python scripts/setup_env.py` writes the latest stable numbers
# into .env (scripts/engine_versions.py), so a new release rebuilds the install layer instead of hitting the cache.
ARG CLAUDE_CODE_VERSION=stable
# Claude Code is installed unless --build-arg INSTALL_CLAUDE_CODE=false (an image for the Codex or Hermes engine
# only); a run that needs it then fails with cli_unavailable.
ARG INSTALL_CLAUDE_CODE=true
# Optional Codex CLI, installed only with --build-arg INSTALL_CODEX_CLI=true; the pin is used then.
ARG INSTALL_CODEX_CLI=true
ARG CODEX_CLI_VERSION=latest
# Optional Hermes agent (the engine behind the HERMES provider), from its repository at a release tag, only with
# --build-arg INSTALL_HERMES=true; the runner starts its gateway (hermes_gateway.py).
ARG INSTALL_HERMES=true
ARG HERMES_REF=latest
# Toolchains the Worker needs to build/test your project, e.g. "python3-pip make g++"
ARG EXTRA_APT_PACKAGES=""
# Optional OpenCode CLI (the engine behind the opencode provider), installed only with --build-arg OPENCODE_VERSION=<pin>;
# empty by default, so the default image is unchanged. npm is the package tool the node image already ships.
ARG OPENCODE_VERSION=latest

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       python3 python3-venv git ca-certificates curl ripgrep procps ${EXTRA_APT_PACKAGES} \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system --add safe.directory '*' \
    && git config --system core.autocrlf true \
    && if [ "$INSTALL_CLAUDE_CODE" = "true" ]; then npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}"; fi \
    && if [ "$INSTALL_CODEX_CLI" = "true" ]; then npm install -g "@openai/codex@${CODEX_CLI_VERSION}"; fi \
    && npm cache clean --force

# Before the runner code is copied: a change of the code does not rebuild this layer.
ENV UV_PYTHON_INSTALL_DIR=/opt/python
RUN if [ "$INSTALL_HERMES" = "true" ]; then       python3 -m venv /tmp/uvvenv && /tmp/uvvenv/bin/pip install --no-cache-dir uv       && ref="$HERMES_REF" && if [ "$ref" = latest ]; then ref=$(curl -fsSL https://api.github.com/repos/NousResearch/hermes-agent/releases/latest | python3 -c "import json,sys; print(json.load(sys.stdin)['tag_name'])"); fi       && git clone --depth 1 --branch "$ref" https://github.com/NousResearch/hermes-agent.git /opt/hermes       && cd /opt/hermes       && UV_PROJECT_ENVIRONMENT=/opt/hermes/venv /tmp/uvvenv/bin/uv sync --frozen --no-dev --extra anthropic --python 3.14       && /tmp/uvvenv/bin/uv pip install --python /opt/hermes/venv/bin/python aiohttp==3.14.3 brotlicffi       && rm -rf /tmp/uvvenv /opt/hermes/.git;     fi

# Optional OpenCode CLI, same rule as Hermes: before the COPY, so the runner code does not rebuild this layer.
# shortcut: not verified offline (no build here, npm pin opencode-ai untested), the operator checks it in the T026 build and smoke run.
# /tmp/opencode is the scratch directory OpenCode tells the model to use; npm creates it as root, and a Worker run that could not
# write it chose another /tmp path, which OpenCode auto-rejects (external_directory), ending the run (T007, 2026-12-06)
RUN if [ -n "$OPENCODE_VERSION" ]; then npm install -g "opencode-ai@${OPENCODE_VERSION}" && mkdir -p /tmp/opencode && chmod 1777 /tmp/opencode; fi

WORKDIR /opt/ahawr-runner
COPY pyproject.toml ./
COPY src ./src
# Claude Code price list for models it does not know (the local Worker model); see README.
COPY managed-settings.json /etc/claude-code/managed-settings.json
# [dev] = pytest, ruff, mypy: Workers run the checks without building their own venv.
# Python 3.12 (Debian bookworm ships 3.11): the Workers' projects (e.g. rag-platform) require >=3.12,
# and a runner on 3.11 made their mypy/pytest baselines impossible. A standalone build from uv, in /opt/python.
ENV UV_PYTHON_INSTALL_DIR=/opt/python
RUN python3 -m venv /tmp/uvvenv \
    && /tmp/uvvenv/bin/pip install --no-cache-dir uv \
    && /tmp/uvvenv/bin/uv venv --seed --python 3.12 /opt/ahawr-runner/venv \
    && /opt/ahawr-runner/venv/bin/pip install --no-cache-dir ".[dev]" \
    && rm -rf /tmp/uvvenv \
    && mkdir -p /data /home/node/.claude /workspace /secrets \
    && chown -R node:node /data /home/node/.claude /secrets

ENV PATH="/opt/ahawr-runner/venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    DISABLE_AUTOUPDATER=1 \
    CLAUDE_CONFIG_DIR=/home/node/.claude \
    CLAUDE_RUNNER_DATA_DIR=/data \
    CLAUDE_RUNNER_WORKSPACE=/workspace

# Non-root: Claude Code refuses bypassPermissions (the Worker profile) as root.
USER node
# 8700: run API (stack network only); 8701: the read-only dashboard (ahawr-dashboard container)
EXPOSE 8700 8701
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8700/health', timeout=3)"
CMD ["ahawr-runner", "--host", "0.0.0.0", "--port", "8700"]
