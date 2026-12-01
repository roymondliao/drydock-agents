"""Exercise native installers against two isolated Git revisions, without login."""

import argparse
import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAME = "drydock-agents"
PLUGIN = f"{NAME}@{NAME}"
URL = f"https://github.com/roymondliao/{NAME}"
SKILL = Path("skills/dry-worker/SKILL.md")
REPO_SKILL = Path("plugins") / NAME / SKILL
OLD_MARKER = "OLD-DISTRIBUTION-PROBE"


def revision(remote, run, old):
    # Import synthetic history only into the new bare fixture repository.
    stream = bytearray(
        b"commit refs/heads/main\ncommitter Fixture <fixture@example.invalid> "
        b"1000000000 +0000\ndata 7\nfixture\n"
    )
    if not old:
        stream.extend(b"from refs/heads/main^0\n")
    agy_manifest = Path(".antigravity-plugin/plugin.json")
    version = json.loads((ROOT / agy_manifest).read_text())["version"]
    for item in (
        agy_manifest,
        ".agents/plugins/marketplace.json",
        ".claude-plugin/marketplace.json",
        f"plugins/{NAME}",
    ):
        root = ROOT / item
        for path in sorted(root.rglob("*")) if root.is_dir() else [root]:
            if not path.is_file():
                continue
            data = path.read_bytes()
            if old and path.name == "plugin.json":
                data = data.replace(
                    f'"version": "{version}"'.encode(), b'"version": "0.0.9"'
                )
            if old and path.name == "SKILL.md":
                data = data.replace(
                    b"description: ", f"description: {OLD_MARKER} ".encode(), 1
                )
                data += f"\n{OLD_MARKER}\n".encode()
            stream.extend(
                f"M 100644 inline {path.relative_to(ROOT)}\ndata {len(data)}\n".encode()
            )
            stream.extend(data + b"\n")
    run("git", "-C", str(remote), "fast-import", "--quiet", data=bytes(stream) + b"\n")
    print(run("git", "-C", str(remote), "rev-parse", "HEAD").strip())
    return "0.0.9" if old else version


def session_probes(run, home, old, description):
    # Capture the actual Messages API request after native slash-command expansion.
    from test_claude_scoped_rule import message_stream

    claude_requests = []
    agy_catalogs = []

    class Model(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.split("?")[0] == "/v1/messages":
                claude_requests.append(json.dumps(body["messages"], ensure_ascii=False))
                reply = message_stream(
                    {"type": "text", "text": ""},
                    {"type": "text_delta", "text": "OK"},
                    "end_turn",
                )
            elif ":streamGenerateContent" in self.path:
                agy_catalogs.append(
                    json.dumps(body["systemInstruction"], ensure_ascii=False)
                )
                candidate = {
                    "content": {"role": "model", "parts": [{"text": "OK"}]},
                    "finishReason": "STOP",
                }
                reply = (
                    "data: " + json.dumps({"candidates": [candidate]}) + "\n\n"
                ).encode()
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            run(
                "claude",
                "-p",
                f"/{NAME}:dry-worker probe",
                "--no-session-persistence",
                "--strict-mcp-config",
                "--tools",
                "",
                extra_env={
                    "ANTHROPIC_API_KEY": "local-fixture",
                    "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                },
            )
            settings = home / ".gemini/antigravity-cli/settings.json"
            settings.parent.mkdir(parents=True, exist_ok=True)
            settings.write_text(json.dumps({"modelProvider": "gemini"}))
            run(
                "agy",
                "-p",
                "distribution probe",
                "--output-format",
                "json",
                "--print-timeout",
                "10s",
                extra_env={
                    "GEMINI_API_KEY": "local-fixture",
                    "GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{server.server_port}",
                },
            )
        finally:
            server.shutdown()
            thread.join()
    heading = next(
        line
        for line in (ROOT / REPO_SKILL).read_text().splitlines()
        if line.startswith("# ")
    )
    expanded = [request for request in claude_requests if heading in request]
    assert agy_catalogs and all(
        description in catalog and (OLD_MARKER in catalog) == old
        for catalog in agy_catalogs
    )
    assert expanded and all((OLD_MARKER in request) == old for request in expanded)


def exercise(output, probe_sessions):
    output.mkdir(mode=0o700)
    home = output / "home"
    (home / ".codex").mkdir(parents=True)
    cwd = output / "session"
    cwd.mkdir()
    remote = output / "fixture.git"
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "CODEX_HOME": str(home / ".codex"),
        "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "CLAUDE_SECURESTORAGE_CONFIG_DIR": str(home / ".claude"),
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        "GIT_ALLOW_PROTOCOL": "file",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
    }

    def run(*args, data=None, extra_env=None):
        print(*args, flush=True)
        return subprocess.run(
            args,
            input=data or b"",
            cwd=cwd,
            env=env | (extra_env or {}),
            check=True,
            stdout=subprocess.PIPE,
            timeout=90,
        ).stdout.decode()

    for host in ("claude", "codex", "agy"):
        print(run(host, "--version").strip())
    run("git", "init", "--bare", "-b", "main", str(remote))
    run("git", "config", "--global", f"url.{remote.as_uri()}.insteadOf", URL + ".git")
    for old in (True, False):
        version = revision(remote, run, old)
        if old:
            for host in ("claude", "codex"):
                run(host, "plugin", "marketplace", "add", URL + ".git")
            run("claude", "plugin", "install", PLUGIN)
        else:
            run("claude", "plugin", "marketplace", "update", NAME)
            run("claude", "plugin", "update", PLUGIN)
            run("codex", "plugin", "marketplace", "upgrade", NAME)
        run("codex", "plugin", "add", PLUGIN)
        run("agy", "plugin", "install", URL)
        details = run("claude", "plugin", "details", PLUGIN)
        assert version in details and "dry-worker" in details
        listing = json.loads(
            run("codex", "plugin", "list", "--marketplace", NAME, "--json")
        )
        (installed,) = listing["installed"]
        assert installed["enabled"] and installed["version"] == version
        (agy,) = json.loads(run("agy", "plugin", "list", "--json"))
        assert agy["enabled"] and agy["version"] == version
        assert agy["skills"] == ["dry-worker"] and not agy.get("mcpServers")
        for directory in (
            home / f".claude/plugins/cache/{NAME}/{NAME}/{version}",
            home / f".codex/plugins/cache/{NAME}/{NAME}/{version}",
            Path(agy["path"]),
        ):
            assert directory.resolve().is_relative_to(home)
            skill = directory / (
                REPO_SKILL if directory == Path(agy["path"]) else SKILL
            )
            content = skill.read_bytes()
            for name in ("mcp.md", "cli.md"):
                reference = Path("reference") / name
                assert (skill.parent / reference).read_bytes() == (
                    ROOT / REPO_SKILL.parent / reference
                ).read_bytes()
            assert (OLD_MARKER.encode() in content) == old
            if not old:
                assert content == (ROOT / REPO_SKILL).read_bytes()
            assert not (directory / ".mcp.json").exists()
            assert not (directory / "mcp_config.json").exists()
        prompt = run("codex", "debug", "prompt-input", "probe")
        description = (
            (ROOT / REPO_SKILL).read_text().split("description: ", 1)[1].splitlines()[0]
        )
        assert description in prompt and (OLD_MARKER in prompt) == old
        if probe_sessions:
            session_probes(run, home, old, description)
        print(f"Verified installations and Codex session catalog at {version}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New private scratch directory")
    parser.add_argument(
        "--session-probes",
        action="store_true",
        help="Requires loopback access and repo test dependencies.",
    )
    args = parser.parse_args()
    exercise(args.output.resolve(), args.session_probes)
