"""Check which .env variables an AHAWR install still lacks, per engine. Prints names only, never values.

python scripts/env_check.py [--env .env]
"""
import argparse
import pathlib
import re

REQUIRED = {
    "stack": ["N8N_PG_PASSWORD", "QA_PG_PASSWORD"],
    "provider secrets store": ["CLAUDE_RUNNER_SECRETS_KEY"],
    "claude code": ["ANTHROPIC_API_KEY|CLAUDE_CODE_OAUTH_TOKEN"],
    "codex (ChatGPT login or local Strata)": ["AHAWR_STRATA_API_KEY"],
    "hermes": ["AHAWR_HERMES_GATEWAY=1", "AHAWR_HERMES_GATEWAY_KEY"],
    "strata local (opencode/hermes/claude on it)": ["AHAWR_STRATA_API_KEY"],
}


def read_env(path: pathlib.Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        found = re.match(r"^\s*(?:export\s+)?([A-Z0-9_]+)=(.*)$", line)
        if found:
            values[found.group(1)] = found.group(2).strip().strip("\"'")
    return values


def is_met(rule: str, values: dict[str, str]) -> bool:
    if "=" in rule:
        name, _, wanted = rule.partition("=")
        return values.get(name) == wanted
    return any(values.get(name) for name in rule.split("|"))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", default=".env")
    values = read_env(pathlib.Path(parser.parse_args().env))
    for group, rules in REQUIRED.items():
        for rule in rules:
            print(f"{'ok     ' if is_met(rule, values) else 'MISSING'} {group}: {rule}")


if __name__ == "__main__":
    main()
