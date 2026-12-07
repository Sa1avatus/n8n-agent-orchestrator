"""Static checks of the queue container rules (docs/queue-container.md, section "Rights"):
compose-queue.patch mounts no docker socket, runs unprivileged, adds no cap_add, keeps the
root filesystem read_only, runs as a non-root user, sits behind a profile, sets named limits
(mem_limit, cpus, pids_limit), and mounts the repository and the ops folder read-only;
Dockerfile.queue installs no container CLI and sets a non-root USER."""

from __future__ import annotations

import re
from pathlib import Path

QUEUE_DIR = Path(__file__).resolve().parent.parent / "queue"
PATCH = QUEUE_DIR / "compose-queue.patch"
DOCKERFILE = QUEUE_DIR / "Dockerfile.queue"

# short "source:target[:ro|rw]" volume form in the added lines of the patch, limited to
# the repository and ops-folder sources.
# shortcut: dict-form binds (heartbeat) are not checked; upgrade to a yaml parse if needed.
REPO_OR_OPS_MOUNT = re.compile(
    r"(?m)^\+\s*-\s+(?P<source>\.|\./data-tables/ops):(?P<target>[^\s:]+)(?::(?P<mode>ro|rw))?\s*$"
)
COMPOSE_USER = re.compile(r"(?m)^\+\s*user:\s*(\S+)\s*$")
DOCKERFILE_USER = re.compile(r"(?m)^USER\s+(\S+)")
ROOT_USERS = {"root", "0", "root:0", "0:0"}


def _patch_text() -> str:
    return PATCH.read_text(encoding="utf-8")


def _dockerfile_text() -> str:
    return DOCKERFILE.read_text(encoding="utf-8")


def test_no_docker_socket_mounted() -> None:
    patch = _patch_text()
    dockerfile = _dockerfile_text()
    assert "docker.sock" not in patch, "rule no docker.sock: docker.sock in compose-queue.patch"
    assert "docker.sock" not in dockerfile, "rule no docker.sock: docker.sock in Dockerfile.queue"


def test_no_privileged_mode() -> None:
    patch = _patch_text()
    dockerfile = _dockerfile_text()
    assert "privileged" not in patch, "rule no privileged: privileged in compose-queue.patch"
    assert "privileged" not in dockerfile, "rule no privileged: privileged in Dockerfile.queue"


def test_no_cap_add() -> None:
    assert "cap_add" not in _patch_text(), "rule no cap_add: cap_add in compose-queue.patch"


def test_root_filesystem_is_read_only() -> None:
    patch = _patch_text()
    assert "read_only: true" in patch, "rule read_only true: read_only: true is not in the patch"


def test_queue_user_is_not_root() -> None:
    users = COMPOSE_USER.findall(_patch_text())
    assert users, "rule user not root: compose-queue.patch sets no user for ahawr-queue"
    for user in users:
        uid = user.strip("\"'").split(":")[0]
        assert uid not in ROOT_USERS, f"rule user not root: ahawr-queue runs as user {user!r}"


def test_queue_runs_behind_a_profile() -> None:
    assert "profiles:" in _patch_text(), "rule profiles: compose-queue.patch has no profiles: key"


def test_named_limits_are_set() -> None:
    patch = _patch_text()
    for limit in ("mem_limit", "cpus", "pids_limit"):
        assert f"{limit}:" in patch, f"rule named limits: {limit} is not in compose-queue.patch"


def test_repository_and_ops_binds_are_read_only() -> None:
    mounts = list(REPO_OR_OPS_MOUNT.finditer(_patch_text()))
    assert mounts, "rule repo/ops :ro: no repo or ops bind found"
    writable = [match.group(0).strip() for match in mounts if match["mode"] != "ro"]
    assert not writable, f"rule repo/ops :ro: writable repo or ops bind: {writable}"


def test_dockerfile_user_is_not_root() -> None:
    users = DOCKERFILE_USER.findall(_dockerfile_text())
    assert users, "rule non-root USER: Dockerfile.queue sets no USER"
    assert users[-1] not in ROOT_USERS, f"rule non-root USER: Dockerfile.queue USER {users[-1]}"


def test_dockerfile_installs_no_docker_cli() -> None:
    text = _dockerfile_text()
    instructions = [line for line in text.splitlines() if line and not line.startswith("#")]
    offending = [line for line in instructions if "docker" in line.lower()]
    assert not offending, f"rule no docker install: Dockerfile.queue has docker: {offending}"
