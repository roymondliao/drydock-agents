"""User-initiated Claude subscription login and status check."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

MOUNT = "/opt/drydock-eval"
STATUS_FIELDS = ("loggedIn", "authMethod", "apiProvider", "subscriptionType")


def _login_dir(check: bool) -> Path | None:
    root = Path.home() / ".drydock-eval"
    login = root / "claude"
    for path in (root, login):
        if not check:
            try:
                path.mkdir(mode=0o700)
            except FileExistsError:
                pass
        try:
            info = path.lstat()
        except FileNotFoundError:
            print("Run init --harness claude first.", file=sys.stderr)
            return None
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            print(
                f"Unsafe login path {path}: expected a real directory owned by "
                "the current user with mode 0700.",
                file=sys.stderr,
            )
            return None
    return login


BASE_IMAGE = "debian:bookworm-slim"
# fmt: off
HARDENING = (
    "--cap-drop", "ALL",
    "--security-opt", "no-new-privileges",
    "--read-only",
)
# fmt: on


def _argv(runtime: str, platform: str, login: Path, check: bool) -> list[str]:
    uid, gid = os.getuid(), os.getgid()
    if check:
        config, mount, tty = "/tmp/home/claude", f"{login}:/src:ro", []
        command = 'mkdir -p "$CLAUDE_CONFIG_DIR"\n'
        command += 'cp -a /src/. "$CLAUDE_CONFIG_DIR"/\n'
        command += "claude auth status"
    else:
        config, mount, tty = "/login", f"{login}:/login", ["-it"]
        command = "claude auth login --claudeai"
    script = f"export PATH={MOUNT}/bin:$PATH\n{command}"
    # fmt: off
    return [
        "docker", "run", "--rm", *tty,
        "--platform", platform,
        "--user", f"{uid}:{gid}",
        *HARDENING,
        "--tmpfs", f"/tmp/home:uid={uid},gid={gid},mode=0700",
        "-e", "HOME=/tmp/home",
        "-e", f"CLAUDE_CONFIG_DIR={config}",
        "-v", mount,
        "--mount", f"type=image,source={runtime},target={MOUNT},readonly",
        BASE_IMAGE, "sh", "-ec", script,
    ]
    # fmt: on


def run_init(harness: str, runtime: str, check: bool) -> int:
    if harness != "claude":
        print(f"init for {harness} is not supported yet", file=sys.stderr)
        return 2
    login = _login_dir(check)
    if login is None:
        return 3
    if os.getuid() == 0:
        print("Run init as a non-root user.", file=sys.stderr)
        return 3
    inspect = subprocess.run(
        ["docker", "image", "inspect", runtime], capture_output=True, check=True
    )
    image = json.loads(inspect.stdout)[0]
    platform = f"{image['Os']}/{image['Architecture']}"
    if not check:
        result = subprocess.run(_argv(runtime, platform, login, False))
        if result.returncode:
            print("Claude login failed.", file=sys.stderr)
            return 3

    result = subprocess.run(_argv(runtime, platform, login, True), capture_output=True)
    try:
        status = json.loads(result.stdout)
    except ValueError:
        status = None
    if not isinstance(status, dict):
        print("Could not read Claude login status as JSON.", file=sys.stderr)
        return 3
    filtered = {
        key: status[key]
        for key in STATUS_FIELDS
        if key in status and not isinstance(status[key], (list, dict))
    }
    print(json.dumps(filtered))
    return 0 if status.get("loggedIn") is True else 3
