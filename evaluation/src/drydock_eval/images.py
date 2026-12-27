from dataclasses import dataclass
import subprocess
import sys
import hashlib
import json
import os
import re
import shutil
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:-]*@sha256:[0-9a-f]{64}$")
_SEC_RE = re.compile(r"^\s*(\[{1,2})\s*([^\[\]]+?)\s*\]{1,2}\s*(?:#.*)?$")
_IMG_RE = re.compile(r"^\s*docker_image\s*=")
_CACHE_KEYS = (
    "task",
    "revision",
    "source_sha256",
    "verifier_sha256",
    "platform",
)


def validate_image_ref(image_ref: str) -> str:
    if not isinstance(image_ref, str) or not _REF_RE.fullmatch(image_ref):
        raise ValueError(f"invalid immutable image ref: {image_ref!r}")
    return image_ref


def tree_sha256(root: Path) -> str:
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"invalid directory: {root}")
    entries: list[tuple[tuple[str, ...], str, str]] = []
    stack = [root]
    while stack:
        with os.scandir(stack.pop()) as it:
            for e in it:
                p = Path(e.path)
                if e.is_symlink():
                    raise ValueError(f"symlink not allowed: {p}")
                if e.is_dir(follow_symlinks=False):
                    stack.append(p)
                elif e.is_file(follow_symlinks=False):
                    rel = p.relative_to(root)
                    with p.open("rb") as fh:
                        entries.append(
                            (
                                rel.parts,
                                rel.as_posix(),
                                hashlib.file_digest(fh, "sha256").hexdigest(),
                            )
                        )
                else:
                    raise ValueError(f"unsupported file type: {p}")
    entries.sort(key=lambda item: item[0])
    raw = json.dumps(
        [[p, d] for _, p, d in entries], ensure_ascii=True, separators=(",", ":")
    ).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def verify_task_source(row: Mapping[str, Any], source: Path) -> None:
    source = Path(source)
    if (
        tree_sha256(source) != row["source_sha256"]
        or tree_sha256(source / "tests") != row["verifier_sha256"]
    ):
        raise ValueError("task source or verifier hash mismatch")


def cache_key(
    row: Mapping[str, Any],
    *,
    base_digest: str = "",
    extra: Mapping[str, Any] | None = None,
) -> str:
    payload = {k: row[k] for k in _CACHE_KEYS} | {
        "base_digest": base_digest,
        "extra": extra,
    }
    raw = json.dumps(
        payload, sort_keys=True, ensure_ascii=True, separators=(",", ":")
    ).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def _override_docker_image(text: str, image_ref: str) -> str:
    before = tomllib.loads(text)
    env = before.get("environment")
    if not isinstance(env, dict):
        raise ValueError("task.toml missing [environment]")
    new_line = f"docker_image = {json.dumps(image_ref)}\n"
    out: list[str] = []
    in_env = found = replaced = False
    for line in text.splitlines(keepends=True):
        if m := _SEC_RE.match(line):
            if in_env and not replaced:
                out.append(new_line)
                replaced = True
            in_env = m.group(1) == "[" and m.group(2) == "environment"
            found |= in_env
        elif in_env and _IMG_RE.match(line):
            out.append(new_line)
            replaced = True
            continue
        out.append(line)
    if in_env and not replaced:
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
        out.append(new_line)
    if not found:
        raise ValueError("task.toml missing [environment] table")
    updated = "".join(out)
    if tomllib.loads(updated) != {
        **before,
        "environment": {**env, "docker_image": image_ref},
    }:
        raise ValueError("task.toml diff exceeds environment.docker_image")
    return updated


def prepare_task(
    row: Mapping[str, Any], source: Path, dest: Path, image_ref: str
) -> Path:
    source, dest = Path(source), Path(dest)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_ref):
        validate_image_ref(image_ref)
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(f"destination already exists: {dest}")
    verify_task_source(row, source)
    if not (toml_path := source / "task.toml").is_file():
        raise ValueError("missing task.toml")
    updated = _override_docker_image(toml_path.read_text(encoding="utf-8"), image_ref)
    shutil.copytree(source, dest, symlinks=False)
    (dest / "task.toml").write_text(updated, encoding="utf-8")
    return dest


SANDBOX = Path(__file__).resolve().parents[2] / "sandbox"
MOUNT = "/opt/drydock-eval"
INPUTS = (
    "Dockerfile",
    "versions.json",
    "install.sh",
    "measure.py",
    "boundary.py",
    "settings.json",
)


@dataclass(frozen=True)
class RuntimeSpec:
    platform: str
    versions: dict[str, Any]
    key: str

    @classmethod
    def read(cls, platform: str, wheel: Path, root: Path = SANDBOX):
        if platform not in ("linux/amd64", "linux/arm64"):
            raise ValueError("runtime_incompatible")
        versions = json.loads((root / "versions.json").read_bytes())
        digest = hashlib.sha256(f"{platform}:glibc".encode())
        for path in [
            wheel,
            wheel.with_name("requirements.txt"),
            *(root / name for name in INPUTS),
        ]:
            if path.is_symlink() or not path.is_file():
                raise ValueError("unsafe runtime input")
            digest.update(
                path.name.encode() + hashlib.sha256(path.read_bytes()).digest()
            )
        return cls(platform, versions, digest.hexdigest())


@dataclass(frozen=True)
class PreparedTask:
    path: Path
    digest: str
    image: str
    platform: str
    workdir: str
    environment: dict[str, Any]
    verifier: dict[str, Any]
    timeout: float
    peak: int


def prepare_terminal(
    row,
    source: Path,
    dest: Path,
    image: str,
    label: str,
    wiring: bool = False,
    hosts=None,
) -> PreparedTask:
    from harbor.publisher.packager import Packager

    if row.get("peak") != 2 or type(row["peak"]) is not int:
        raise ValueError("unknown or unsafe peak")
    verify_task_source(row, source)
    digest = "sha256:" + Packager.compute_content_hash(source)[0]
    if digest != row["revision"]:
        raise ValueError("Harbor task digest mismatch")
    path = prepare_task(row, source, dest, validate_image_ref(image))
    config = path / "task.toml"
    original = config.read_text()
    task = tomllib.loads(original)
    env = task["environment"]
    if env.get("gpus") or env.get("mcp_servers") or task.get("steps"):
        raise ValueError("unsupported services")
    if any(env[k] <= 0 for k in ("cpus", "memory_mb", "storage_mb")):
        raise ValueError("unknown resources")
    policy = (
        'user = "agent"\nnetwork_mode = "allowlist"\nallowed_hosts = '
        + json.dumps(hosts or ["example.com"])
    )
    if wiring:
        # A distinct, unscored control. Never report this verifier as the benchmark.
        path = dest.parent / "wiring"
        path.mkdir()
        (path / "environment").mkdir()
        (path / "environment/Dockerfile").write_text(f"FROM {image}\n")
        (path / "instruction.md").write_text("Write the delivery marker.")
        (path / "tests").mkdir()
        test = path / "tests/test.sh"
        test.write_text(
            '#!/bin/sh\nset -eu\ntest "$(cat /app/.delivery-marker)" = fixture\n'
            'test -z "$(ls -A /home/agent)"\necho 1 > /logs/verifier/reward.txt\n'
        )
        test.chmod(0o755)
        config = path / "task.toml"
        original = original.replace(task["task"]["name"], "evaluation/wiring")
        task = tomllib.loads(original)
        policy = 'user = "agent"\nnetwork_mode = "no-network"'
    updated = original.replace("[agent]\n", f"[agent]\n{policy}\n", 1)
    task["agent"].update(tomllib.loads(policy))
    if tomllib.loads(updated) != task:
        raise ValueError("unexpected task diff")
    config.write_text(updated)
    overlay = path / "environment/docker-compose.yaml"
    with overlay.open("x") as stream:
        json.dump(
            {
                "services": {
                    "main": {
                        "platform": row["platform"],
                        "init": True,
                        "labels": {"drydock.smoke": label},
                        "security_opt": ["no-new-privileges:true"],
                        "tmpfs": [
                            "/home/agent:rw,exec,nosuid,nodev,uid=21001,gid=21001,mode=0700"
                        ],
                    }
                }
            },
            stream,
        )
    if wiring:
        digest = "wiring"
    return PreparedTask(
        path,
        digest,
        image,
        row["platform"],
        "/app",
        env,
        task["verifier"],
        task["agent"]["timeout_sec"],
        2,
    )


def runtime_tag(platform="linux/amd64"):
    from importlib.metadata import version

    if platform not in ("linux/amd64", "linux/arm64"):
        raise ValueError("runtime_incompatible")
    return f"drydock-eval:{version('drydock-evaluation')}-{platform.split('/')[1]}"


def build_spec(context: Path, platform: str) -> RuntimeSpec:
    (wheel,) = context.glob("*.whl")
    allowed = {wheel, context / "requirements.txt", context / ".gitignore"}
    if any(
        p not in allowed or p.is_symlink() or not p.is_file() for p in context.iterdir()
    ):
        raise ValueError("unexpected build context")
    (context / ".gitignore").unlink(missing_ok=True)
    return RuntimeSpec.read(platform, wheel)


if __name__ == "__main__":
    context = Path(sys.argv[2])
    spec = build_spec(context, "linux/" + sys.argv[1])
    for name in INPUTS:
        shutil.copyfile(SANDBOX / name, context / name)
    tag = runtime_tag(spec.platform)
    subprocess.run(
        ["docker", "build", "--platform", spec.platform, "-t", tag, str(context)],
        check=True,
    )
    print(tag)
