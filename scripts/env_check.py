"""Check which .env variables an install still lacks, per engine. Prints names only, never values.

python scripts/env_check.py [--env .env]
"""
import argparse
import pathlib
import re

REQUIRED = {
    "stack": ["N8N_PG_PASSWORD", "QA_PG_PASSWORD"],
    "provider secrets store": ["CLAUDE_RUNNER_SECRETS_KEY"],
    "claude code": ["ANTHROPIC_API_KEY|CLAUDE_CODE_OAUTH_TOKEN"],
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
    report(read_env(pathlib.Path(parser.parse_args().env)))


def report(values: dict[str, str]) -> None:
    for group, rules in REQUIRED.items():
        for rule in rules:
            print(f"{'ok     ' if is_met(rule, values) else 'MISSING'} {group}: {rule}")


if __name__ == "__main__":
    main()
