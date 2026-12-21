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
    "image",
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
