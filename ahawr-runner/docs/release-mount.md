# Release folder: code goes live with a restart, not an image build

`ahawr-runner`, `ahawr-dashboard` and `ahawr-queue` import the `ahawr_runner` package from
`ahawr-runner/release/` (mounted at `/release`, first on `PYTHONPATH`; bytecode goes to
`/tmp/pycache`). The image still holds the package installed at build time, but the release
folder wins. `ahawr-qa` keeps importing from the working tree (`PYTHONPATH=/d/n8n/ahawr-runner/src`,
the QA tests the tree itself).

## Why a release folder and not the working tree

A Worker edits the tree while a mission runs. A container that read the tree would run a
half-written edit at its next restart. `ahawr_runner.release.promote` is the gate between the two:

1. every `.py` file compiles, every `.json` file parses, every `.js` file passes `node --check`
   (skipped, and recorded as `node_checked: false`, when node is missing);
2. only then the files are copied in place (each file replaced atomically, stale files removed,
   the folder itself never renamed because it is a bind mount); `RELEASE.json` is written last.

A failed gate copies nothing.

## How to deploy

- Dashboard: Control tab, "Operator tools", **Deploy to containers** (action `deploy_containers`,
  behind the `ops_tools` flag, needs the board agent). It promotes the tree and asks the runner
  host-actions for a recreate of `ahawr-dashboard`, `ahawr-qa`, `ahawr-runner`; the runner recreate
  waits while a run is active.
- By hand, from `ahawr-runner/`: `PYTHONPATH=src python -m ahawr_runner.release`, then
  `docker restart ahawr-dashboard` (or `docker compose up -d --no-deps <service>`).

## What still needs an image build

A new dependency in `pyproject.toml`, a change of a Dockerfile, of the OS packages, or of anything
outside the package (`managed-settings.json`, the `qa` extras).

## Files

- `src/ahawr_runner/release.py`: gate and sync, `python -m ahawr_runner.release`.
- `src/ahawr_runner/board_agent/ops_tools.py`: `deploy` (promote + recreate requests), the QA lock
  reset and the ops archive (moves into `ops/_archive/<stamp>/` with a manifest, never deletes).
- `ahawr-runner/release/` is generated and git-ignored.
