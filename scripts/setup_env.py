"""Make .env ready for an install: create it from .env.example and generate the keys that only have
to be random. A key that is already set is never changed; the engine versions are moved to the
latest stable release on every run (engine_versions.py). Prints names only, never key values.

python scripts/setup_env.py [--env .env]
"""
import argparse
import base64
import pathlib
import re
import secrets
from collections.abc import Callable

import engine_versions
from env_check import read_env, report

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOKEN_BYTES = 32


def _token() -> str:
    # URL-safe: the postgres passwords go into connection strings
    return secrets.token_urlsafe(TOKEN_BYTES)


def _fernet_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(TOKEN_BYTES)).decode("ascii")


GENERATORS: dict[str, Callable[[], str]] = {
    "N8N_PG_PASSWORD": _token,
    "QA_PG_PASSWORD": _token,
    "CLAUDE_RUNNER_SECRETS_KEY": _fernet_key,
    "CLAUDE_RUNNER_HOST_ACTIONS_OPERATOR_KEY": _token,
    "QUEUE_N8N_WEBHOOK_TOKEN": _token,
}
# only for a new .env: an existing install may have the compose default stored in a provider
NEW_INSTALL_GENERATORS: dict[str, Callable[[], str]] = {
    "LITELLM_MASTER_KEY": lambda: "sk-" + _token(),
}


def _with_value(text: str, name: str, value: str) -> str:
    line = f"{name}={value}"
    found = re.search(rf"^{name}=[ \t]*(?=\r?$)", text, flags=re.MULTILINE)
    if found:
        return text[: found.start()] + line + text[found.end() :]
    newline = "\r\n" if "\r\n" in text else "\n"
    return text.rstrip("\r\n") + newline + line + newline


def setup(env_path: pathlib.Path, example_path: pathlib.Path) -> list[str]:
    """The names that got a generated value."""
    is_new = not env_path.exists()
    source = example_path if is_new else env_path
    text = source.read_bytes().decode("utf-8")
    values = read_env(source)
    generators = {**GENERATORS, **(NEW_INSTALL_GENERATORS if is_new else {})}
    generated = [name for name in generators if not values.get(name)]
    for name in generated:
        text = _with_value(text, name, generators[name]())
    if is_new or generated:
        env_path.write_bytes(text.encode("utf-8"))
    return generated


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", default=str(ROOT / ".env"))
    env_path = pathlib.Path(parser.parse_args().env)
    for name in setup(env_path, ROOT / ".env.example"):
        print(f"generated {name}")
    # engine versions are not kept: each run moves them to the latest stable release
    for line in engine_versions.update(env_path):
        print(line)
    report(read_env(env_path))


if __name__ == "__main__":
    main()
