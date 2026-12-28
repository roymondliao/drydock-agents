"""User-initiated subscription login and status check."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

MOUNT = "/opt/drydock-eval"
STATUS_FIELDS = ("loggedIn", "authMethod", "apiProvider", "subscriptionType")


def _login_dir(check: bool, harness: str = "claude") -> Path | None:
    root = Path.home() / ".drydock-eval"
    login = root / harness
    for path in (root, login):
        if not check:
            try:
                path.mkdir(mode=0o700)
            except FileExistsError:
                pass
        try:
            info = path.lstat()
        except FileNotFoundError:
            print(f"Run init --harness {harness} first.", file=sys.stderr)
            return None
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            print(
                f"Unsafe login path {path} for {harness}: expected a real directory owned by "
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


PORTABLE = {
    "codex": (".codex", ("auth.json",), "codex login status"),
    "agy": (
        ".gemini/antigravity-cli",
        ("antigravity-oauth-token-unified-session", "antigravity-oauth-token-unified"),
        "agy login --status",
    ),
}
CODEX_CONFIG = 'cli_auth_credentials_store = "file"'


def _codex_login(login: Path) -> bool:
    if not shutil.which("codex"):
        print("Codex CLI must be installed on the Host for this step.", file=sys.stderr)
        return False
    try:
        with tempfile.TemporaryDirectory(dir=login.parent) as home:
            folder = Path(home)
            (folder / "config.toml").write_text(CODEX_CONFIG + "\n")
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith(("CODEX_", "OPENAI_"))
            }
            env["CODEX_HOME"] = home
            result = subprocess.run(["codex", "login"], env=env)
            auth = folder / "auth.json"
            if result.returncode == 0 and stat.S_ISREG(auth.lstat().st_mode):
                auth.chmod(0o600)
                os.replace(auth, login / "auth.json")
                return True
    except OSError, KeyboardInterrupt:
        pass
    print("Codex login failed or was cancelled.", file=sys.stderr)
    return False


def _portable_script(harness: str, check: bool) -> str:
    profile, files, status = PORTABLE[harness]
    # The base image has no CA certificates; use the copy in the Runtime.
    script = f"""umask 077
for ca in {MOUNT}/venv/lib/python3*/site-packages/certifi/cacert.pem; do
    export SSL_CERT_FILE="$ca"
done
profile="$HOME/{profile}"
mkdir -p "$profile"
"""
    if harness == "codex":
        script += f"""export CODEX_HOME="$profile"
echo '{CODEX_CONFIG}' > "$profile/config.toml"
"""
    if check:
        for name in files:
            script += f"""test ! -L /src/{name}
test -f /src/{name}
cp /src/{name} "$profile/"
"""
        return script + status
    if harness != "agy":
        raise ValueError("Codex login runs on the Host")
    return (
        script
        + f"""agy login --no-browser || exit 1
set -- {" ".join(files)}
for name do
    if [ ! -f "$profile/$name" ] || [ -L "$profile/$name" ]; then
        cd "$HOME"
        find . -type f -print
        exit 42
    fi
done
trap 'rm -f "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
for name do
    tmp=$(mktemp /login/.init.XXXXXXXX)
    cat "$profile/$name" > "$tmp"
    chmod 600 "$tmp"
    test ! -d "/login/$name"
    mv -f "$tmp" "/login/$name"
done
"""
    )


def _argv(
    runtime: str, platform: str, login: Path, check: bool, harness: str = "claude"
) -> list[str]:
    uid, gid = os.getuid(), os.getgid()
    mount = f"{login}:/src:ro" if check else f"{login}:/login"
    tty = [] if check else ["-it"]
    private = f"uid={uid},gid={gid},mode=0700"
    if harness in PORTABLE:
        layout = [
            "--tmpfs",
            "/tmp:mode=1777",
            "--tmpfs",
            f"/home/agent:exec,{private}",
            "-e",
            "HOME=/home/agent",
        ]
        command = _portable_script(harness, check)
    else:
        config = "/tmp/home/claude" if check else "/login"
        layout = [
            "--tmpfs",
            f"/tmp/home:{private}",
            "-e",
            "HOME=/tmp/home",
            "-e",
            f"CLAUDE_CONFIG_DIR={config}",
        ]
        command = "claude auth login --claudeai"
        if check:
            command = 'mkdir -p "$CLAUDE_CONFIG_DIR"\ncp -a /src/. "$CLAUDE_CONFIG_DIR"/\nclaude auth status'
    script = f"export PATH={MOUNT}/bin:$PATH\n{command}"
    name = f"drydock-eval-{'check' if check else 'login'}-{harness}-{uuid4().hex[:12]}"
    # fmt: off
    return [
        "docker", "run", "--rm", *tty,
        "--name", name,
        "--platform", platform,
        "--user", f"{uid}:{gid}",
        *HARDENING,
        *layout,
        "-v", mount,
        "--mount", f"type=image,source={runtime},target={MOUNT},readonly",
        BASE_IMAGE, "sh", "-ec", script,
    ]
    # fmt: on


def run_init(harness: str, runtime: str, check: bool) -> int:
    if harness != "claude" and harness not in PORTABLE:
        print(f"init for {harness} is not supported yet", file=sys.stderr)
        return 2
    login = _login_dir(check, harness)
    if login is None:
        return 3
    if check and harness in PORTABLE:
        paths = (login / name for name in PORTABLE[harness][1])
        if any(path.is_symlink() or not path.is_file() for path in paths):
            print(f"Run init --harness {harness} first.", file=sys.stderr)
            return 3
    if os.getuid() == 0:
        print(f"Run init --harness {harness} as a non-root user.", file=sys.stderr)
        return 3
    if not check and harness == "codex" and not _codex_login(login):
        return 3
    inspect = subprocess.run(
        ["docker", "image", "inspect", runtime], capture_output=True, check=True
    )
    image = json.loads(inspect.stdout)[0]
    platform = f"{image['Os']}/{image['Architecture']}"
    if not check and harness != "codex":
        result = subprocess.run(_argv(runtime, platform, login, False, harness))
        if result.returncode:
            if harness == "claude" or result.returncode != 42:
                label = "Claude" if harness == "claude" else harness
                print(f"{label} login failed.", file=sys.stderr)
            return 3

    result = subprocess.run(
        _argv(runtime, platform, login, True, harness), capture_output=True
    )
    if harness in PORTABLE:
        ok = result.returncode == 0
        if harness == "codex":
            ok = ok and b"Logged in using ChatGPT" in result.stderr.splitlines()
        summary: dict[str, bool | str] = {"loggedIn": ok}
        if ok and harness == "codex":
            summary["authMethod"] = "ChatGPT"
        print(json.dumps(summary))
        if not ok:
            print(
                f"Could not confirm the {harness} login. Check the network, "
                f"then run init --harness {harness} again.",
                file=sys.stderr,
            )
        return 0 if ok else 3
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
