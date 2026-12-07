#!/usr/bin/env python3
"""Stand-in for a cli-engine binary in the cli engine tests: modes, prompt, sleep, exit code.

The mode is chosen by --mode: text (one plain answer line), jsonl (event lines the opencode
mapper reads), sleep (runs until the stop signal or the seconds run out), exit (the given exit
code), session (prints the session flag the run passed), argv (prints every argv item it was
given, one per line). The prompt arrives the way a cli spec passes it: --prompt, the
{prompt_file} path in argv, a trailing argv item, or stdin. No POSIX-only call: the stop
handlers are registered only when the platform offers the signal.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import signal
import sys
import time
from pathlib import Path

DEFAULT_SLEEP_SECONDS = 30.0  # a run asked to sleep stops at this bound when no signal comes
#: a shell exits 143 when SIGTERM stops it; the shipped cli exit table codes 143 "cancelled"
STOPPED_EXIT_CODE = 143
MODES = ("text", "jsonl", "sleep", "exit", "session", "argv")
SLEEP_POLL_SECONDS = 0.2  # granularity of the sleep loop that checks the stop flag


def read_prompt(args: argparse.Namespace, positional: list[str]) -> str:
    """The prompt from --prompt, the {prompt_file} path in argv, the trailing argv items (the
    argument mode appends the prompt there) or stdin, in that order."""
    prompt: str | None = args.prompt
    if prompt is not None:
        return prompt
    if args.prompt_file:
        return Path(args.prompt_file).read_text(encoding="utf-8")
    # shortcut: a positional that names an existing file is the prompt file, so an argument-mode
    # prompt that happens to be a real path is read from it; upgrade if a test needs both at once
    for item in positional:
        path = Path(item)
        if path.is_file():
            return path.read_text(encoding="utf-8")
    if positional:
        return " ".join(positional)
    return sys.stdin.read() if not sys.stdin.isatty() else ""


def emit_text(prompt: str) -> None:
    print(f"fake-cli: {prompt.strip()}", flush=True)


def emit_argv(argv: list[str]) -> None:
    """Every item the child was given, one per line, so a test reads the resume flag back."""
    for item in argv:
        print(item, flush=True)


def emit_jsonl(prompt: str) -> None:
    answer = f"fake-cli: {prompt.strip()}"
    for event in ({"type": "usage", "tokens": 3}, {"type": "result", "text": answer}):
        print(json.dumps(event), flush=True)


def sleep_until_stop(seconds: float) -> int:
    """Run until a stop signal arrives (exit 143, like a shell) or until the bound is reached."""
    print("fake-cli: sleeping", flush=True)
    stop_flag = {"wanted": False}

    def on_signal(signum: int, frame: object) -> None:
        del signum, frame
        stop_flag["wanted"] = True

    for name in ("SIGINT", "SIGTERM"):
        stop_signal = getattr(signal, name, None)
        if stop_signal is None:
            continue
        # shortcut: a platform that refuses the handler leaves the sleep to end by its timeout
        with contextlib.suppress(ValueError, OSError, RuntimeError):
            signal.signal(stop_signal, on_signal)

    waited = 0.0
    while not stop_flag["wanted"] and waited < seconds:
        time.sleep(SLEEP_POLL_SECONDS)
        waited += SLEEP_POLL_SECONDS
    return STOPPED_EXIT_CODE if stop_flag["wanted"] else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Fake cli-engine binary for the cli engine tests.",
    )
    parser.add_argument("--mode", choices=MODES, default="text")
    parser.add_argument("--prompt", default=None)
    parser.add_argument("--prompt-file", default="")
    # the flags of an argv template the fake is given but does not act on
    parser.add_argument("--model", default="")
    parser.add_argument("--cwd", default="")
    parser.add_argument("--dir", default="")
    parser.add_argument("--session", default="")
    parser.add_argument("--sleep-seconds", type=float, default=DEFAULT_SLEEP_SECONDS)
    parser.add_argument("--exit-code", type=int, default=1)
    args, positional = parser.parse_known_args(argv)

    if args.mode == "text":
        emit_text(read_prompt(args, positional))
    elif args.mode == "jsonl":
        emit_jsonl(read_prompt(args, positional))
    elif args.mode == "session":
        print(args.session, flush=True)
    elif args.mode == "argv":
        emit_argv(argv)
    elif args.mode == "sleep":
        sleep_seconds: float = args.sleep_seconds
        return sleep_until_stop(sleep_seconds)
    else:
        exit_code: int = args.exit_code
        print(f"fake-cli exiting with code {exit_code}", flush=True)
        return exit_code
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
