"""Opt-in synthetic boundary checks, separate from normal trial execution."""

import asyncio
import hashlib
import json
import subprocess
from importlib.metadata import version
from pathlib import Path

from . import store
from .images import SANDBOX, validate_image_ref
from .store import _atomic_write_json
from .terminal import Residue, boundary, docker, execute, scan

BLOCKED = "blocked:credential_isolation"


def evidence(runtime, platform):
    security = hashlib.sha256()
    for path in (
        Path(__file__),
        Path(__file__).with_name("images.py"),
        Path(__file__).with_name("agent.py"),
        Path(__file__).with_name("terminal.py"),
        Path(__file__).with_name("live.py"),
        SANDBOX / "settings.json",
        SANDBOX / "boundary.py",
    ):
        security.update(path.read_bytes())
    return dict(
        runtime=validate_image_ref(runtime),
        platform=platform,
        harbor=version("harbor"),
        docker=docker("version", "--format", "{{.Server.Version}}"),
        security=security.hexdigest(),
        passed=True,
    )


def record_path(runtime, platform):
    key = hashlib.sha256(f"{runtime}:{platform}".encode()).hexdigest()
    return store.RUN_ROOT / "boundary" / (key + ".json")


def require_record(runtime, platform):
    try:
        path = record_path(runtime, platform)
        if (
            path.is_file()
            and not path.is_symlink()
            and json.loads(path.read_bytes()) == evidence(runtime, platform)
        ):
            return
    except ValueError, OSError, subprocess.SubprocessError:
        pass
    raise RuntimeError(BLOCKED)


def scan_docker(needle, *args):
    with subprocess.Popen(
        ["docker", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT
    ) as proc:
        assert proc.stdout
        scan(proc.stdout, needle)
    if proc.returncode:
        raise RuntimeError("residue scan failed")


def probe(cid, backend, mode, fault):
    if fault == "layer":
        boundary(cid, "leak", backend, mode, user="agent")
    elif fault == "cancel":
        raise asyncio.CancelledError("boundary cancellation")
    elif fault is None:
        docker(
            "exec",
            "-u",
            "root",
            cid,
            "sh",
            "-ec",
            'install -m4755 "$(command -v id)" /tmp/eval-id',
        )
        try:
            boundary(cid, "probe", user="agent")
        finally:
            docker("exec", "-u", "root", cid, "rm", "-f", "/tmp/eval-id")
        boundary(cid, "network", user="agent")


def scan_container(cid, needle, fault, task, runtime):
    scan_docker(needle, "logs", cid)
    if fault is None:
        scan_docker(needle, "image", "save", task, runtime)
    try:
        scan_docker(needle, "export", cid)
    except Residue:
        if fault != "layer":
            raise
    else:
        if fault == "layer":
            raise RuntimeError("writable layer negative control missed")


async def certify(source, row, backend, task, runtime):
    platform = row["platform"]
    path = record_path(runtime, platform)
    path.unlink(missing_ok=True)
    record = evidence(runtime, platform)
    for fault in (None, "layer", "host", "error", "timeout", "cancel"):
        await execute(
            source, row, "native", backend, task, runtime, proof=True, fault=fault
        )
        print("boundary passed", fault or "normal")
    _atomic_write_json(path, record)
    return record
