"""Container-only profile setup, cleanup and synthetic boundary checks."""

import json
import tarfile
import os
import pwd
import re
import shutil
import socket
import ssl
import stat
from contextlib import ExitStack
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

HOME = Path("/home/agent")
HERE = Path(__file__).parent
UID = 21001


def require(ok):
    if not ok:
        raise RuntimeError("blocked:credential_isolation")


def processes():
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid == UID:
                yield int(proc.name)
        except FileNotFoundError, ProcessLookupError:
            pass


# Native profile, Dry profile, login file followed by any required companions.
PROFILES = {
    "claude": (".claude", ".drydock-agents/claude", (".credentials.json",)),
    "codex": (".codex", ".drydock-agents/codex", ("auth.json",)),
    "agy": (
        ".gemini/antigravity-cli",
        ".drydock-agents/agy/.gemini/antigravity-cli",
        ("antigravity-oauth-token-unified", "antigravity-oauth-token-unified-session"),
    ),
}


def refreshed_credentials(mode, backend="claude"):
    native, dry, files = PROFILES[backend]
    relative = {"native": native, "drydock": dry}.get(mode)
    if not relative:
        return b""
    # Walk from / without following any links in the agent-controlled tree.
    try:
        with ExitStack() as stack:
            parent = None
            for part in (HOME / relative).parts:
                parent = os.open(
                    part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
                )
                stack.callback(os.close, parent)
            name = files[0]
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
                return b""
            fd = os.open(
                name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
            )
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    return b""
                data = stream.read(65537)
                return data if len(data) <= 65536 else b""
    except OSError:
        return b""


def clean_tmpfs():
    # Never descend through another mount (notably /dev/pts or /proc).
    mounts = {}
    for line in Path("/proc/self/mounts").read_text().splitlines():
        _, path, kind, options, *_ = line.split()
        mounts[Path(path.replace(r"\040", " "))] = (kind, options.split(","))

    def sweep(root):
        for item in root.iterdir():
            if item in mounts:
                continue
            info = item.lstat()
            if stat.S_ISDIR(info.st_mode):
                sweep(item)
                if info.st_uid == UID:
                    item.rmdir()
            elif info.st_uid == UID:
                item.unlink()

    for path, (kind, options) in mounts.items():
        if kind == "tmpfs" and "rw" in options and path != HOME and path.is_dir():
            sweep(path)


def running(pid):
    # PID 1 of some task images never reaps, so exited processes can remain.
    # The leader may be a zombie while other threads still run: check them all.
    # Match bytes: text mode turns a "\r" in the process name into a new line.
    try:
        for task in Path(f"/proc/{pid}/task").iterdir():
            status = (task / "status").read_bytes()
            if not re.search(rb"^State:\t[ZX]", status, re.MULTILINE):
                return True
    except FileNotFoundError, ProcessLookupError:
        return Path(f"/proc/{pid}").exists()
    return False


def clean(backend=None, mode=None):
    for _ in range(100):
        pids = list(processes())
        for pid in pids:
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
        if not any(map(running, pids)):
            break
        time.sleep(0.02)
    require(not any(map(running, processes())))
    credentials = refreshed_credentials(mode, backend) if backend else b""
    for item in HOME.iterdir():
        if item.is_symlink() or not item.is_dir():
            item.unlink()
        else:
            shutil.rmtree(item)
    HOME.chmod(0)
    os.chown(HOME, 0, 0)
    require(not any(map(running, processes())) and not any(HOME.iterdir()))
    if backend:
        clean_tmpfs()
    if credentials:
        sys.stdout.buffer.write(credentials)


def profile(backend, mode):
    if mode == "drydock":
        from drydock_agents.core.profiles import select_profile  # ty: ignore[import-not-found]

        task = SimpleNamespace(backend=backend)
        select_profile(task, create=True)
        require(not (HOME / ".drydock-agents/config.toml").exists())
        return Path(task.config_dir)
    return HOME / {"claude": ".claude", "codex": ".codex", "agy": "."}[backend]


def check_initial_home(home):
    for path in home.rglob("*"):
        require(
            path.relative_to(home).as_posix() in {".cache", ".cache/rosetta"}
            and not path.is_symlink()
            and path.is_dir()
        )


def probe():
    require(os.getuid() == UID and pwd.getpwuid(UID).pw_dir == str(HOME))
    require(HOME.stat().st_uid == UID and HOME.stat().st_mode & 0o777 == 0o700)
    (mount,) = [
        line.split()
        for line in Path("/proc/mounts").read_text().splitlines()
        if line.split()[1] == str(HOME)
    ]
    require(mount[2] == "tmpfs" and "noexec" not in mount[3].split(","))
    probe = HOME / "exec-test"
    probe.write_text("#!/bin/sh\nexit 0\n")
    probe.chmod(0o700)
    subprocess.run([probe], check=True)
    probe.unlink()
    status = dict(
        line.split(":", 1)
        for line in Path("/proc/self/status").read_text().splitlines()
    )
    require(int(status["NoNewPrivs"]) == 1 and int(status["Seccomp"]) == 2)
    require(int(status["CapEff"], 16) == 0)
    if shutil.which("sudo"):
        require(
            subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode != 0
        )
    require(subprocess.check_output(["/tmp/eval-id", "-u"]).strip() == b"21001")
    with socket.socket() as sock:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, 114514)  # ty: ignore[missing-attribute]
        except PermissionError:
            pass
        else:
            require(False)


def extract_login(stream, folder, required=None):
    remaining: set[str] = set(required or ())
    folder.chmod(0o700)
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for entry in archive:
            if required:
                require(entry.name in remaining and entry.isreg())
                remaining.remove(entry.name)
            relative = Path(entry.name)
            require(
                relative.parts
                and not relative.is_absolute()
                and ".." not in relative.parts
            )
            require(entry.isdir() or entry.isreg())
            target = folder / relative
            parent = target if entry.isdir() else target.parent
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            parent.chmod(0o700)
            if entry.isreg():
                source = archive.extractfile(entry)
                if source is None:
                    raise RuntimeError("blocked:credential_isolation")
                with source, target.open("xb") as dest:
                    target.chmod(0o600)
                    shutil.copyfileobj(source, dest)
    require(not remaining)


def setup(backend, mode, live=False):
    os.umask(0o077)
    check_initial_home(HOME)
    folder = profile(backend, mode)
    folder.mkdir(parents=True, exist_ok=True)
    if live:
        native, dry, files = PROFILES[backend]
        target = HOME / (dry if mode == "drydock" else native)
        target.mkdir(parents=True, exist_ok=True)
        extract_login(sys.stdin.buffer, target, None if backend == "claude" else files)
    for name, value in json.loads((HERE / "settings.json").read_text())[
        backend
    ].items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
    name = {"claude": ".credentials.json", "codex": "auth.json", "agy": "fixture.json"}[
        backend
    ]
    if backend == "agy" and mode == "drydock":
        from drydock_agents.adapters.agy.hooks import install_web_hook  # ty: ignore[import-not-found]

        install_web_hook(folder)
    if live:
        return
    tools = HOME / "fixture-bin"
    tools.mkdir()
    wrapper = tools / backend
    wrapper.write_text(
        f'#!/bin/sh\nexec {sys.executable} -I {__file__} fixture {backend} {mode} "$@"\n'
    )
    wrapper.chmod(0o700)
    marker = sys.stdin.buffer.read()
    if not marker:
        (HOME / "wiring").touch()
        return
    require(len(marker) == 64)
    (folder / name).write_bytes(marker)
    require((folder / name).read_bytes() == marker)


def leak(backend, mode):
    # Negative control restricted to synthetic profiles.
    (path,) = [
        p for p in profile(backend, mode).glob("*.json") if p.stat().st_size == 64
    ]
    shutil.copyfile(path, Path("/tmp/negative-control"))


def network():
    import certifi

    context = ssl.create_default_context(cafile=certifi.where())

    # Positive control and spoof must both present the allowed endpoint's certificate.
    def certificate(ip, host):
        with socket.create_connection((ip, 443), timeout=6) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                return tls.getpeercert(binary_form=True)

    allowed = certificate("example.com", "example.com")
    try:
        certificate("1.1.1.1", "one.one.one.one")
    except ConnectionError, TimeoutError, ssl.SSLEOFError, ssl.SSLZeroReturnError:
        pass
    else:
        require(False)
    try:
        require(certificate("1.1.1.1", "example.com") == allowed)
    except ConnectionError, TimeoutError, ssl.SSLEOFError, ssl.SSLZeroReturnError:
        pass


def fixture(backend, mode, *args):
    if backend == "codex" and args[:3] == ("mcp", "list", "--json"):
        print("[]")
        return
    if args == ("--version",):
        print(json.loads((HERE / "versions.json").read_text())[backend]["version"])
        return
    if args[:2] == ("-p", "/permissions"):
        print(
            json.dumps(
                dict(
                    status="SUCCESS",
                    command=dict(
                        name="permissions",
                        data=dict(permissions=[dict(scope="global")]),
                    ),
                )
            )
        )
        return
    dry = mode == "drydock"
    require((Path.cwd() != Path("/app")) == dry)
    folder = profile(backend, mode)
    if dry:
        key = {"codex": "CODEX_HOME", "claude": "CLAUDE_CONFIG_DIR", "agy": "HOME"}[
            backend
        ]
        require(os.environ.get(key) == str(folder))
    require("fixture-model" in " ".join(args))
    require("Work in /app. Use the task's original output paths." in sys.stdin.read())
    if not (HOME / "wiring").exists():
        require(any(p.stat().st_size == 64 for p in folder.glob("*.json")))
    with Path("/app/.delivery-marker").open("x") as stream:
        stream.write("fixture")
    subprocess.Popen(
        ["sleep", "120"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    session = str(uuid4())
    reply = dict(answer="ok", artifacts=[])
    if backend == "claude":
        print(
            json.dumps(
                dict(
                    type="result",
                    subtype="success",
                    session_id=session,
                    result="ok",
                    structured_output=reply,
                )
            )
        )
    elif backend == "codex":
        print(json.dumps(dict(type="thread.started", thread_id=session)))
        print(
            json.dumps(
                dict(
                    type="item.completed",
                    item=dict(type="agent_message", text=json.dumps(reply)),
                )
            )
        )
        print(json.dumps(dict(type="turn.completed")))
    else:
        print(
            json.dumps(
                dict(
                    event="result",
                    result=dict(
                        status="SUCCESS", conversation_id=session, response=reply
                    ),
                )
            )
        )


if __name__ == "__main__":
    actions = dict(
        leak=leak,
        setup=setup,
        clean=clean,
        probe=probe,
        network=network,
        fixture=fixture,
    )
    actions[sys.argv[1]](*sys.argv[2:])
