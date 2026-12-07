"""Run the same small task on several engines and print a tool-use comparison.

python compare.py --runner http://127.0.0.1:18700 --dashboard http://127.0.0.1:18701 \
    --workdir D:/n8n_clean_run/workspace/smoke --run label=provider[:model] [--run ...]
Needs the workdir to be visible to the runner (inside AHAWR_WORKSPACE_DIR / the mounted drive).
"""
import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from datetime import datetime

HERE = pathlib.Path(__file__).parent


def call(url: str, body: dict | None = None, headers: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def run_one(args: argparse.Namespace, label: str, provider: str, model: str) -> dict:
    work = pathlib.Path(args.workdir) / label
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(HERE / "fixture", work)
    body = {"input": (HERE / "task.md").read_text(encoding="utf-8"), "provider": provider,
            "model": model, "working_directory": str(work).replace("\\", "/"), "role": "worker"}
    run_id = call(f"{args.runner}/v1/runs", body, {"Authorization": f"Bearer {args.token}"} if args.token else None)["run_id"]
    started = time.time()
    status = "running"
    while time.time() - started < args.timeout_seconds:
        status = call(f"{args.runner}/v1/runs/{run_id}")["status"]
        if status not in ("running", "queued", "starting"):
            break
        time.sleep(args.poll_seconds)
    events = call(f"{args.dashboard}/api/runs/{run_id}/events")
    uses = [e for e in events["events"] if e["kind"] == "tool_use"]
    errors = sum(1 for e in events["events"] if e["kind"] == "tool_result" and e.get("is_error"))
    verdict = json.loads(subprocess.run([sys.executable, str(HERE / "check.py"), str(work)],
                                        capture_output=True, text=True).stdout or "{}")
    run = events["run"]
    seconds = round(time.time() - started)
    if run.get("started_at") and run.get("finished_at"):
        # the runner's own clock: free of the polling step
        span = datetime.fromisoformat(run["finished_at"]) - datetime.fromisoformat(run["started_at"])
        seconds = round(span.total_seconds())
    return {"engine": label, "status": status, "seconds": seconds,
            "started_at": run.get("started_at"), "finished_at": run.get("finished_at"),
            "steps": sum(1 for e in events["events"] if e["kind"] == "step"),
            "tool_calls": len(uses), "tool_errors": errors, "by_tool": dict(Counter(e["name"] for e in uses)),
            "tokens": run.get("tokens"), "passed": verdict.get("passed"), "checks": verdict.get("checks"),
            "run_id": run_id}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runner", required=True)
    parser.add_argument("--dashboard", required=True)
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--token", default="")
    parser.add_argument("--run", action="append", required=True)
    parser.add_argument("--timeout-seconds", type=int, default=1500)
    parser.add_argument("--poll-seconds", type=int, default=10)
    args = parser.parse_args()
    rows = []
    for spec in args.run:
        label, _, rest = spec.partition("=")
        provider, _, model = rest.partition(":")
        rows.append(run_one(args, label, provider, model))
    print(f"{'engine':12}{'status':10}{'ok':5}{'sec':>6}{'tools':>7}{'errs':>6}  by tool")
    for r in rows:
        print(f"{r['engine']:12}{r['status']:10}{str(r['passed']):5}{r['seconds']:>6}{r['tool_calls']:>7}{r['tool_errors']:>6}  {r['by_tool']}")
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
