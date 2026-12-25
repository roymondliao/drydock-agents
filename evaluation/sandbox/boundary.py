"""Container-only synthetic credential checks. Never launch inference."""

import json
import os
import pwd
import shutil
import socket
import ssl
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
        except FileNotFoundError:
            pass


def clean():
    for _ in range(100):
        pids = list(processes())
        if not pids:
            break
        for pid in pids:
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
        time.sleep(0.02)
    require(not list(processes()))
    for item in HOME.iterdir():
        if item.is_symlink() or not item.is_dir():
            item.unlink()
        else:
            shutil.rmtree(item)
    HOME.chmod(0)
    os.chown(HOME, 0, 0)
    require(not list(processes()) and not any(HOME.iterdir()))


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


def setup(backend, mode):
    os.umask(0o077)
    check_initial_home(HOME)
    folder = profile(backend, mode)
    folder.mkdir(parents=True, exist_ok=True)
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
