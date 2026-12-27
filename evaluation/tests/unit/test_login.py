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

    def test_unsupported(self):
        for harness in ("codex", "agy"):
            self.assertEqual(self.invoke(harness=harness), 2)
        self.assertIn("not supported yet", self.output.getvalue())
        self.run_mock.assert_not_called()
