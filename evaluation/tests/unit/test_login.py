import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from drydock_eval.__main__ import main
from drydock_eval.login import PORTABLE, _portable_script

run_shell = subprocess.run


class LoginTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home, ANTHROPIC_API_KEY="secret"))
        self.login = Path(home) / ".drydock-eval" / "claude"
        self.run_mock = self.enterContext(patch("subprocess.run"))
        self.output = io.StringIO()
        self.enterContext(redirect_stdout(self.output))
        self.enterContext(redirect_stderr(self.output))
        self.inspect = subprocess.CompletedProcess(
            [], 0, b'[{"Os":"linux","Architecture":"arm64"}]'
        )

    def invoke(self, *flags, harness="claude"):
        return main(["init", "--harness", harness, "--runtime", "eval:test", *flags])

    def test_login_then_check(self):
        expected = dict(
            loggedIn=True,
            authMethod="claudeai",
            apiProvider="firstParty",
            subscriptionType="pro",
        )
        status = json.dumps(dict(expected, email="private", unknown="secret"))
        self.run_mock.side_effect = [
            self.inspect,
            subprocess.CompletedProcess([], 0),
            subprocess.CompletedProcess([], 0, status),
        ]
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(json.loads(self.output.getvalue()), expected)
        for path in (self.login.parent, self.login):
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)
        inspect, login, check = self.run_mock.call_args_list
        self.assertEqual(inspect.args[0], ["docker", "image", "inspect", "eval:test"])
        self.assertFalse(login.kwargs)
        self.assertTrue(check.kwargs["capture_output"])
        uid, gid = os.getuid(), os.getgid()
        for call, config in ((login, "/login"), (check, "/tmp/home/claude")):
            argv = call.args[0]
            self.assertEqual(argv[:3], ["docker", "run", "--rm"])
            kind = "login" if call is login else "check"
            self.assertRegex(
                argv[argv.index("--name") + 1],
                f"^drydock-eval-{kind}-claude-[0-9a-f]{{12}}$",
            )
            self.assertIn("--read-only", argv)
            for flag, value in {
                "--user": f"{uid}:{gid}",
                "--platform": "linux/arm64",
                "--cap-drop": "ALL",
                "--security-opt": "no-new-privileges",
                "--tmpfs": f"/tmp/home:uid={uid},gid={gid},mode=0700",
                "--mount": "type=image,source=eval:test,target=/opt/drydock-eval,readonly",
            }.items():
                self.assertEqual(argv[argv.index(flag) + 1], value)
            self.assertEqual(
                [argv[i + 1] for i, arg in enumerate(argv) if arg == "-e"],
                ["HOME=/tmp/home", f"CLAUDE_CONFIG_DIR={config}"],
            )
            self.assertNotIn("API_KEY", str(argv))
            self.assertNotIn("secret", str(argv))
            self.assertIn("export PATH=/opt/drydock-eval/bin:$PATH", argv[-1])
        self.assertIn("-it", login.args[0])
        self.assertIn(f"{self.login}:/login", login.args[0])
        self.assertIn("claude auth login --claudeai", login.args[0][-1])
        self.assertNotIn("-it", check.args[0])
        self.assertIn(f"{self.login}:/src:ro", check.args[0])
        self.assertIn('cp -a /src/. "$CLAUDE_CONFIG_DIR"/', check.args[0][-1])
        self.assertTrue(check.args[0][-1].endswith("claude auth status"))

    def test_check(self):
        self.login.parent.mkdir(mode=0o700)
        self.login.mkdir(mode=0o700)
        for raw, code in [
            ('{"loggedIn":false}', 3),
            ('{"loggedIn":true}', 0),
            ('{"loggedIn":"false"}', 3),
            ("private@example.org", 3),
        ]:
            self.run_mock.side_effect = [
                self.inspect,
                subprocess.CompletedProcess([], 0, raw),
            ]
            self.assertEqual(self.invoke("--check"), code)
        self.assertNotIn("private", self.output.getvalue())
        self.assertIn("JSON", self.output.getvalue())

    def test_missing(self):
        self.assertEqual(self.invoke("--check"), 3)
        self.assertIn("init --harness claude", self.output.getvalue())
        self.assertFalse(self.login.parent.exists())
        self.run_mock.assert_not_called()

    def test_unsafe(self):
        self.login.parent.mkdir(mode=0o700)
        self.login.parent.chmod(0o755)
        self.assertEqual(self.invoke(), 3)
        self.login.parent.chmod(0o700)
        self.login.symlink_to(self.login.parent)
        self.assertEqual(self.invoke("--check"), 3)
        self.assertEqual(self.invoke(), 3)
        self.assertIn("Unsafe", self.output.getvalue())
        self.run_mock.assert_not_called()

    def assert_container(self, call):
        argv = call.args[0]
        self.assertIn("--read-only", argv)
        self.assertIn("no-new-privileges", argv)
        self.assertIn("/tmp:mode=1777", argv)
        self.assertIn(
            f"/home/agent:exec,uid={os.getuid()},gid={os.getgid()},mode=0700", argv
        )
        self.assertIn(
            "type=image,source=eval:test,target=/opt/drydock-eval,readonly", argv
        )
        self.assertEqual(
            [argv[i + 1] for i, x in enumerate(argv) if x == "-e"], ["HOME=/home/agent"]
        )
        self.assertNotIn("secret", str(argv))
        self.assertIn("certifi/cacert.pem", argv[-1])
        self.assertIn('export SSL_CERT_FILE="$ca"', argv[-1])

    def assert_check(self, call, harness):
        self.assert_container(call)
        argv = call.args[0]
        self.assertTrue(call.kwargs["capture_output"])
        self.assertNotIn("-it", argv)
        self.assertIn(f"{self.login.parent / harness}:/src:ro", argv)
        for name in PORTABLE[harness][1]:
            self.assertIn(f"cp /src/{name} ", argv[-1])
        self.assertTrue(argv[-1].endswith(PORTABLE[harness][2]))

    def test_agy_login(self):
        self.run_mock.side_effect = [
            self.inspect,
            subprocess.CompletedProcess([], 0),
            subprocess.CompletedProcess([], 0, b"private", b"private"),
        ]
        self.assertEqual(self.invoke(harness="agy"), 0)
        self.assertEqual(json.loads(self.output.getvalue()), {"loggedIn": True})
        _, interactive, check = self.run_mock.call_args_list
        self.assert_container(interactive)
        self.assertFalse(interactive.kwargs)
        self.assertIn("-it", interactive.args[0])
        self.assertIn(f"{self.login.parent / 'agy'}:/login", interactive.args[0])
        self.assertIn("agy login --no-browser", interactive.args[0][-1])
        self.assert_check(check, "agy")

    def test_codex_host_login(self):
        folder = self.login.parent / "codex"
        folder.parent.mkdir(mode=0o700)
        folder.mkdir(mode=0o700)
        target = folder / "auth.json"
        target.write_text("old")
        homes = []

        def simulate(argv, **kwargs):
            if argv[:2] == ["docker", "image"]:
                return self.inspect
            if argv[:2] == ["docker", "run"]:
                return subprocess.CompletedProcess(
                    [], 0, b"private", b"private\nLogged in using ChatGPT\n"
                )
            self.assertEqual(argv, ["codex", "login"])
            self.assertEqual(set(kwargs), {"env"})
            env = kwargs["env"]
            self.assertEqual(env["PATH"], os.environ["PATH"])
            self.assertEqual(
                [k for k in env if k.startswith(("OPENAI_", "CODEX_"))], ["CODEX_HOME"]
            )
            home = Path(env["CODEX_HOME"])
            homes.append(home)
            self.assertEqual(home.parent, folder.parent)
            self.assertNotEqual(home, folder)
            self.assertEqual(home.stat().st_mode & 0o777, 0o700)
            self.assertEqual(list(home.iterdir()), [home / "config.toml"])
            self.assertEqual(
                (home / "config.toml").read_text().strip(),
                'cli_auth_credentials_store = "file"',
            )
            auth = home / "auth.json"
            if case == "symlink":
                auth.symlink_to(target)
            elif case != "missing":
                auth.write_text("private")
                auth.chmod(0o644)
            if case == "interrupt":
                raise KeyboardInterrupt
            return subprocess.CompletedProcess(argv, int(case == "failed"))

        self.run_mock.side_effect = simulate
        with (
            patch("shutil.which", return_value="/fake/codex"),
            patch.dict(
                os.environ,
                CODEX_HOME="unused",
                CODEX_OTHER="private",
                OPENAI_API_KEY="private",
                OPENAI_BASE_URL="private",
            ),
        ):
            for case in ("failed", "interrupt", "missing", "symlink", "success"):
                self.run_mock.reset_mock()
                with redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(
                        self.invoke(harness="codex"), 0 if case == "success" else 3
                    )
                self.assertFalse(homes[-1].exists())
                if case != "success":
                    self.assertEqual(target.read_text(), "old")
                    self.assertEqual(self.run_mock.call_count, 1)
                else:
                    self.assertEqual(
                        json.loads(out.getvalue()),
                        {"loggedIn": True, "authMethod": "ChatGPT"},
                    )
        self.assertEqual(target.read_text(), "private")
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("private", self.output.getvalue())
        check = self.run_mock.call_args_list[-1]
        self.assert_check(check, "codex")
        self.assertIn('cli_auth_credentials_store = "file"', check.args[0][-1])

    def test_missing_codex(self):
        with (
            patch("shutil.which", return_value=None),
            patch("tempfile.TemporaryDirectory") as temp,
        ):
            self.assertEqual(self.invoke(harness="codex"), 3)
            temp.assert_not_called()
        self.run_mock.assert_not_called()
        self.assertIn("Codex CLI must be installed on the Host", self.output.getvalue())

    def test_rejected_status(self):
        self.login.parent.mkdir(mode=0o700)
        for harness, code, message in (
            ("codex", 0, b"Logged in using API key private"),
            ("codex", 0, b"Logged in using ChatGPT private"),
            ("codex", 1, b"Logged in using ChatGPT"),
            ("agy", 1, b"private email"),
        ):
            folder = self.login.parent / harness
            folder.mkdir(mode=0o700, exist_ok=True)
            for name in PORTABLE[harness][1]:
                (folder / name).touch()
            self.run_mock.side_effect = [
                self.inspect,
                subprocess.CompletedProcess(
                    [], code, b"Logged in using ChatGPT\nprivate", message
                ),
            ]
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(self.invoke("--check", harness=harness), 3)
            self.assertEqual(json.loads(out.getvalue()), {"loggedIn": False})
            self.assertIn(f"init --harness {harness} again", self.output.getvalue())
        self.assertNotIn("private", self.output.getvalue())

    def test_missing_file_and_unsafe_directory(self):
        self.login.parent.mkdir(mode=0o700)
        for harness in PORTABLE:
            folder = self.login.parent / harness
            folder.mkdir(mode=0o700)
            self.assertEqual(self.invoke("--check", harness=harness), 3)
            self.assertIn(f"init --harness {harness} first", self.output.getvalue())
            folder.chmod(0o755)
            self.assertEqual(self.invoke(harness=harness), 3)
            self.assertIn("Unsafe", self.output.getvalue())
        self.run_mock.assert_not_called()

    def test_agy_missing_one_file(self):
        folder = self.login.parent / "agy"
        folder.parent.mkdir(mode=0o700)
        folder.mkdir(mode=0o700)
        for name in PORTABLE["agy"][1]:
            (folder / name).touch()
            self.assertEqual(self.invoke("--check", harness="agy"), 3)
            (folder / name).unlink()
        self.run_mock.assert_not_called()

    def test_failed_agy_login(self):
        for code in (1, 42, 130):
            self.run_mock.reset_mock()
            self.run_mock.side_effect = [
                self.inspect,
                subprocess.CompletedProcess([], code),
            ]
            self.assertEqual(self.invoke(harness="agy"), 3)
            self.assertEqual(self.run_mock.call_count, 2)

    def test_agy_shell_copy(self):
        root = Path.home()
        dest = root / "dest"
        dest.mkdir()
        token = dest / "antigravity-oauth-token-unified"
        session = dest / "antigravity-oauth-token-unified-session"
        token.write_text("old")
        session.write_text("old session")
        stub = root / "agy"
        stub.write_text("""#!/bin/sh
profile="$HOME/.gemini/antigravity-cli"
echo private > "$HOME/log"
if [ "$CASE" != token ]; then echo refreshed > "$profile/antigravity-oauth-token-unified"; fi
if [ "$CASE" != session ]; then : > "$profile/antigravity-oauth-token-unified-session"; fi
test "$CASE" != failed
""")
        stub.chmod(0o700)
        for case, code in (
            ("session", 42),
            ("token", 42),
            ("failed", 1),
            ("success", 0),
        ):
            home = root / case
            home.mkdir()
            script = _portable_script("agy", False).replace("/login/", str(dest) + "/")
            result = run_shell(
                ["/bin/sh", "-ec", script],
                env={"HOME": str(home), "CASE": case, "PATH": f"{root}:/usr/bin:/bin"},
                capture_output=True,
            )
            self.assertEqual(result.returncode, code, result.stderr)
            if code == 42:
                self.assertIn(b"./log", result.stdout)
                self.assertNotIn(b"private", result.stdout)
            self.assertEqual(set(dest.iterdir()), {token, session})
            self.assertEqual(token.read_text().strip(), "old" if code else "refreshed")
            self.assertEqual(session.read_text(), "old session" if code else "")
        for path in (token, session):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
