"""Write the latest stable version of every engine into .env, so the next image build installs it.

python scripts/engine_versions.py [--env .env]

Concrete versions, not channel names, go into .env: Docker caches the install layer by its build
arguments, so a fixed word like "latest" keeps the old version; a new number rebuilds the layer.
Sources: npm dist-tags (Claude Code "stable", Codex and OpenCode "latest", which carry no alpha
builds) and the latest GitHub release of Hermes (pre-releases excluded).
"""
import argparse
import json
import pathlib
import re
import urllib.request
from collections.abc import Callable

ROOT = pathlib.Path(__file__).resolve().parents[1]
TIMEOUT_SECONDS = 20
NPM_TAGS_URL = "https://registry.npmjs.org/-/package/{package}/dist-tags"
HERMES_RELEASE_URL = "https://api.github.com/repos/NousResearch/hermes-agent/releases/latest"


def _json(url: str) -> dict[str, object]:
    request = urllib.request.Request(url, headers={"User-Agent": "engine-versions"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        data = json.load(response)
    if not isinstance(data, dict):
        raise ValueError(f"{url}: not a JSON object")
    return data


def _npm(package: str, tag: str) -> Callable[[], str]:
    return lambda: str(_json(NPM_TAGS_URL.format(package=package))[tag])


def _hermes() -> str:
    return str(_json(HERMES_RELEASE_URL)["tag_name"])


#: .env name -> how its latest stable version is read
SOURCES: dict[str, Callable[[], str]] = {
    "CLAUDE_CODE_VERSION": _npm("@anthropic-ai/claude-code", "stable"),
    "CODEX_CLI_VERSION": _npm("@openai/codex", "latest"),
    "OPENCODE_VERSION": _npm("opencode-ai", "latest"),
    "HERMES_REF": _hermes,
}


def _set(text: str, name: str, value: str) -> str:
    line = f"{name}={value}"
    found = re.search(rf"^{name}=[^\r\n]*", text, flags=re.MULTILINE)
    if found:
        return text[: found.start()] + line + text[found.end() :]
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.rstrip("\r\n") + newline + line + newline


def current(text: str, name: str) -> str:
    found = re.search(rf"^{name}=([^\r\n]*)", text, flags=re.MULTILINE)
    return found.group(1).strip() if found else ""


def update(env_path: pathlib.Path) -> list[str]:
    """Lines "NAME: old -> new" for every engine whose version changed; a source that cannot be
    read leaves its value as it is and reports why."""
    text = env_path.read_bytes().decode("utf-8")
    report: list[str] = []
    for name, read in SOURCES.items():
        try:
            latest = read()
        except (OSError, ValueError, KeyError) as exc:
            kept = current(text, name) or "the default"
            report.append(f"{name}: not checked ({exc}), kept {kept}")
            continue
        before = current(text, name)
        if before != latest:
            text = _set(text, name, latest)
            report.append(f"{name}: {before or 'default'} -> {latest}")
    env_path.write_bytes(text.encode("utf-8"))
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", default=str(ROOT / ".env"))
    lines = update(pathlib.Path(parser.parse_args().env))
    print("\n".join(lines) if lines else "engine versions are the latest stable ones")


if __name__ == "__main__":
    main()
