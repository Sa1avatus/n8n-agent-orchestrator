#!/usr/bin/env python3
"""Stand-in for the OpenCode CLI in the cli engine tests: replay a recorded stream, stop on SIGTERM.

The child prints every line of the jsonl stream named by --events (default: run_json.jsonl next to
this script) on stdout, then keeps running until the stop signal of its spec reaches it. SIGTERM is
answered with exit 143, the code a shell reports for a SIGTERM stop (docs/opencode-engine.md:22),
which the exit table of the OpenCode provider row words "cancelled". No POSIX-only call: the stop
handlers are registered only when the platform offers the signal.

shortcut: run_json.jsonl is a synthetic stand-in, not staged OpenCode output
(docs/opencode-engine.md, "Evidence still needed"): when the operator stages the recorded stream
there, this fake replays it as it is, with no change to the modes below.
"""

from __future__ import annotations

import argparse
import contextlib
import signal
import sys
import time
from pathlib import Path

RECORDED_STREAM = Path(__file__).with_name("run_json.jsonl")
#: a shell exits 143 when SIGTERM stops it; the shipped OpenCode exit table codes 143 "cancelled"
STOPPED_EXIT_CODE = 143
#: bound of the wait after the stream is replayed, so a child nobody stops does not run forever
SLEEP_SECONDS = 30.0
SLEEP_POLL_SECONDS = 0.2  # granularity of the wait loop that checks the stop flag


def replay_stream(path: Path) -> None:
    """Every line of the recorded OpenCode stream, one line per event, written to stdout."""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line:
            print(line, flush=True)


def stop_flag() -> dict[str, bool]:
    """Install the handlers of the stop signals of a cli spec, before the stream is written: a
    child that dies by SIGTERM with no handler reports the signal, not the 143 of its own exit.
    The flag is set when one of those signals reaches this process."""
    flag = {"wanted": False}

    def on_signal(signum: int, frame: object) -> None:
        del signum, frame
        flag["wanted"] = True

    for name in ("SIGINT", "SIGTERM"):
        stop_signal = getattr(signal, name, None)
        if stop_signal is None:
            continue
        # shortcut: a platform that refuses the handler leaves the wait to end by its timeout
        with contextlib.suppress(ValueError, OSError, RuntimeError):
            signal.signal(stop_signal, on_signal)
    return flag


def sleep_until_stop(flag: dict[str, bool], seconds: float) -> int:
    """Run until a stop signal arrives (exit 143, like a shell) or until the bound is reached."""
    waited = 0.0
    while not flag["wanted"] and waited < seconds:
        time.sleep(SLEEP_POLL_SECONDS)
        waited += SLEEP_POLL_SECONDS
    return STOPPED_EXIT_CODE if flag["wanted"] else 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Fake OpenCode CLI for the cli engine tests.",
    )
    parser.add_argument("--events", default=str(RECORDED_STREAM))
    parser.add_argument("--sleep-seconds", type=float, default=SLEEP_SECONDS)
    # the flags of the OpenCode argv template the fake is given but does not act on
    parser.add_argument("--model", default="")
    parser.add_argument("--session", default="")
    args, _ = parser.parse_known_args(argv)
    flag = stop_flag()
    replay_stream(Path(args.events))
    sleep_seconds: float = args.sleep_seconds
    return sleep_until_stop(flag, sleep_seconds)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
