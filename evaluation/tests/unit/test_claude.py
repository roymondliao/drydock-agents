import io
import json
import subprocess
import sys
from contextlib import redirect_stdout, redirect_stderr
from types import SimpleNamespace
import os
import runpy
import tarfile
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from drydock_eval import live, terminal
from drydock_eval.backends import claude
from drydock_eval.__main__ import main, _build_parser
from drydock_eval.backends.claude import trial_usage
from drydock_eval.images import SANDBOX, runtime_tag
from drydock_eval.store import CampaignStore

VERSION = "2.1.357"
REF = "drydock-eval@sha256:" + "a" * 64
COUNTS = dict(
    input_tokens=10,
    cache_creation_input_tokens=3,
    cache_read_input_tokens=4,
    output_tokens=2,
)


def credentials(expiry, token="fake-access-old"):
    return json.dumps(
        {
            "claudeAiOauth": dict(
                accessToken=token,
                refreshToken="fake-refresh-" + token,
                expiresAt=expiry,
            )
        }
    ).encode()


class ClaudeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.root)))
        self.enterContext(patch("subprocess.run", side_effect=AssertionError))
        self.enterContext(patch("subprocess.check_output", side_effect=AssertionError))
        self.login = self.root / ".drydock-eval" / "claude"
        self.store = CampaignStore(self.root / "results", "pair")
        self.resolve = self.enterContext(
            patch.object(terminal, "resolve", return_value=REF)
        )
        self.record = self.enterContext(patch.object(live.proof, "require_record"))
        self.enterContext(
            patch.object(live.capacity, "shared", return_value=nullcontext())
        )
        self.enterContext(
            patch.object(terminal, "preflight", return_value=("task", REF))
        )
        self.enterContext(
            patch.object(
                terminal, "check_tools", return_value=(VERSION, {"version": VERSION})
            )
        )
        self.env = []
        self.enterContext(
            patch.object(
                terminal, "inspect_image", return_value={"Config": {"Env": self.env}}
            )
        )
        self.harbor_execute = terminal.execute
        self.execute = self.enterContext(patch.object(terminal, "execute"))

    def prepare(self):
        self.login.parent.mkdir(mode=0o700)
        self.login.mkdir(mode=0o700)
        (self.login / ".credentials.json").write_bytes(b"fake-secret")

    def invoke(self, *flags, suite="terminal-bench-2.1", task="polyglot-c-py"):
        return main(
            [
                "run",
                "--live",
                "--suite",
                suite,
                "--task",
                task,
                "--harness",
                "claude",
                "--source",
                str(self.root),
                "--campaign",
                "pair",
                "--results-dir",
                str(self.root / "results"),
                "--model",
                "sonnet",
                *flags,
            ]
        )

    def blocked(self, reason):
        self.assertEqual(self.invoke(), 3)
        self.execute.assert_not_called()
        self.assertIn(reason, self.store.load_snapshot().plan["blocked_reason"])

    def test_missing_login(self):
        self.blocked("init --harness claude")
        self.resolve.assert_called_once()

    def test_boundary(self):
        self.prepare()
        self.record.side_effect = RuntimeError()
        self.blocked("credential_isolation")
        self.record.assert_called_once_with(REF, "linux/amd64")

    def test_env(self):
        self.prepare()
        self.env.append("OTHER_API_KEY=")
        self.blocked("container_credential_variable")

    def test_blank_effort(self):
        for value in ("", "   ", "\t"):
            self.assertEqual(self.invoke("--effort", value), 2)
        self.resolve.assert_not_called()
        self.execute.assert_not_called()

    def test_effort_mismatch(self):
        self.prepare()
        with patch(
            "drydock_eval.agent.dry_argv",
            return_value=[
                "dry-worker",
                "start",
                "--model",
                "sonnet",
                "--effort",
                "other",
            ],
        ):
            self.assertEqual(self.invoke("--effort", "custom"), 3)
        self.execute.assert_not_called()
        self.assertIn(
            "parity_mismatch:effort", self.store.load_snapshot().plan["blocked_reason"]
        )

    def test_parity(self):
        self.prepare()
        config = live.settings("native", "sonnet", VERSION)
        with patch.object(
            live, "settings", side_effect=[config, dict(config, effort="high")]
        ):
            self.blocked("parity_mismatch:effort")

    def test_preflight_message(self):
        self.prepare()
        message = "Task image missing. Run docker pull --platform linux/amd64 task"
        output = io.StringIO()
        with (
            patch.object(terminal, "preflight", side_effect=RuntimeError(message)),
            redirect_stdout(output),
        ):
            self.blocked("preflight_failed: " + message)
        self.assertIn("preflight_failed: " + message, output.getvalue())

    def test_dispatch_exception(self):
        self.prepare()
        self.execute.side_effect = [
            ValueError("private text"),
            RuntimeError("login missing"),
        ]
        self.assertEqual(self.invoke(), 3)
        results = {r.mode: r for r in self.store.load_snapshot().results}
        self.assertEqual(results["native"].reason_code, "execution_failed:ValueError")
        self.assertEqual(results["dry"].reason_code, "execution_failed:RuntimeError")
        self.assertNotIn("private text", self.store.report_path.read_text())

    def test_pair(self):
        self.prepare()
        self.execute.side_effect = [
            dict(
                container_id="one",
                elapsed_ns=100,
                reward=0,
                usage=trial_usage(COUNTS, "native").to_dict(),
            ),
            dict(
                container_id="two",
                elapsed_ns=200,
                reward=None,
                reason="login_unavailable",
                exit_code=17,
                error_kind="auth.failed",
            ),
        ]
        self.assertEqual(self.invoke(), 3)
        self.assertEqual(
            [call.args[2] for call in self.execute.call_args_list], ["native", "dry"]
        )
        results = {r.mode: r for r in self.store.load_snapshot().results}
        self.assertEqual(results["native"].outcome, "failed_verification")
        self.assertEqual(results["native"].usage.cache_creation, 3)
        self.assertEqual(results["dry"].outcome, "infra_error")
        self.assertEqual(results["dry"].reason_code, "login_unavailable")
        self.assertEqual(results["dry"].exit_code, 17)
        self.assertEqual(results["dry"].observed["error_kind"], "auth.failed")
        report = self.store.report_path.read_text()
        self.assertIn("10 / 3 / 4 / 2", report)
        self.assertIn("login_unavailable", report)
        self.assertNotIn("fake-secret", report)

    def test_usage(self):
        for mode in ("native", "dry"):
            u = trial_usage(COUNTS, mode)
            self.assertEqual(
                (u.input, u.plain_input, u.cache_creation, u.cached, u.output),
                (17, 10, 3, 4, 2),
            )
            self.assertTrue(trial_usage({}, mode).missing_reason)
        u = trial_usage(
            dict(input_tokens=17, cached_input_tokens=4, output_tokens=2), "dry"
        )
        self.assertEqual(u.input, 17)
        self.assertTrue(u.missing_reason)

    def test_refresh_between_modes(self):
        import asyncio
        from unittest.mock import AsyncMock
        from drydock_eval.agent import _dispatch

        self.prepare()
        path = self.login / ".credentials.json"
        original = credentials(1)
        refreshed = credentials(2, "fake-access-new")
        path.write_bytes(original)
        observed = []

        async def execute(source, row, mode, *args, **kwargs):
            observed.append(live.sent_credentials())
            if mode == "native":
                agent = SimpleNamespace(
                    sandbox_digest={"live": True, "label": "fake"},
                    backend="claude",
                    name=lambda: "native",
                    clock=SimpleNamespace(monotonic_ns=lambda: 0),
                    worktree="/app",
                    exec_as_agent=AsyncMock(side_effect=RuntimeError("failed")),
                )
                with (
                    patch.object(terminal, "container", return_value="fake"),
                    patch.object(terminal, "timed", return_value=["claude"]),
                    patch(
                        "subprocess.run",
                        return_value=subprocess.CompletedProcess([], 0, refreshed),
                    ) as run,
                    self.assertRaisesRegex(RuntimeError, "failed"),
                ):
                    await asyncio.create_task(_dispatch(agent, None, [], "task"))
                self.assertTrue(run.call_args.kwargs["capture_output"])
                self.assertEqual(
                    run.call_args.args[0][-3:], ["clean", "claude", "native"]
                )
            observed.append(set(live.needles.get()))
            return dict(container_id=mode, reward=1, elapsed_ns=5)

        self.execute.side_effect = execute
        self.assertEqual(self.invoke(), 0)
        self.assertEqual(observed[::2], [original, refreshed])
        for secrets in observed[1::2]:
            self.assertTrue(
                {
                    b"fake-access-old",
                    b"fake-access-new",
                    b"fake-refresh-fake-access-new",
                }
                <= secrets
            )
        self.assertEqual(path.read_bytes(), refreshed)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_rejected_refresh(self):
        self.prepare()
        path = self.login / ".credentials.json"
        old = credentials(10)
        path.write_bytes(old)
        payload, secrets = live.pack(self.login)
        fresh = credentials(12, "rejected-token")
        extra = json.dumps(dict(json.loads(fresh), extra=True)).encode()
        with live.archive.set(payload), live.needles.set(secrets):
            for candidate in (
                old,
                b"",
                b"{}",
                b"malformed",
                extra,
                credentials(12, ""),
                credentials(10, "different"),
                credentials(9),
                credentials(True),
            ):
                with redirect_stderr(io.StringIO()) as errors:
                    live.save_login(candidate)
                self.assertEqual(
                    errors.getvalue(), "" if candidate == old else "login_not_saved\n"
                )
                self.assertEqual(path.read_bytes(), old)
            self.assertIn(b"rejected-token", secrets)
            with (
                patch("os.replace", side_effect=OSError("private")),
                redirect_stderr(io.StringIO()) as errors,
            ):
                live.save_login(fresh)
            self.assertEqual(errors.getvalue(), "login_not_saved\n")
            self.assertEqual(path.read_bytes(), old)
            path.write_bytes(credentials(11))
            with redirect_stderr(io.StringIO()) as errors:
                live.save_login(fresh)
            self.assertEqual(errors.getvalue(), "login_not_saved\n")
            self.assertEqual(path.read_bytes(), credentials(11))
            self.assertEqual(list(self.login.iterdir()), [path])

    def test_clean_refresh(self):
        clean = runpy.run_path(str(SANDBOX / "boundary.py"))["clean"]
        outside = self.root / ".credentials.json"
        outside.write_bytes(b"outside")
        for case in (
            "missing",
            "file_link",
            "dir_link",
            "large",
            "fifo",
            "native",
            "drydock",
        ):
            home = self.root.resolve() / case
            home.mkdir()
            profile = home / (
                ".drydock-agents/claude" if case == "drydock" else ".claude"
            )
            path = profile / ".credentials.json"
            if case == "dir_link":
                profile.symlink_to(self.root)
            else:
                profile.mkdir(parents=True)
                if case == "file_link":
                    path.symlink_to(outside)
                elif case == "large":
                    path.write_bytes(b"x" * 65537)
                elif case == "fifo":
                    os.mkfifo(path)
                elif case in ("native", "drydock"):
                    path.write_bytes(b"updated")
            output = io.BytesIO()
            with (
                patch.dict(
                    clean.__globals__,
                    HOME=home,
                    processes=lambda: [],
                    clean_tmpfs=lambda: None,
                ),
                patch("os.chown"),
                patch.object(Path, "chmod"),
                patch.object(sys, "stdout", SimpleNamespace(buffer=output)),
            ):
                clean("claude", "drydock" if case == "drydock" else "native")
            home.chmod(0o700)
            self.assertFalse(list(home.iterdir()))
            self.assertEqual(
                output.getvalue(), b"updated" if case in ("native", "drydock") else b""
            )
            self.assertEqual(outside.read_bytes(), b"outside")

    def test_archive(self):
        extract = runpy.run_path(str(SANDBOX / "boundary.py"))["extract_login"]
        for name, kind in [
            ("/bad", tarfile.REGTYPE),
            ("../bad", tarfile.REGTYPE),
            ("bad", tarfile.SYMTYPE),
            ("bad", tarfile.LNKTYPE),
            ("bad", tarfile.CHRTYPE),
        ]:
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode="w") as tar:
                info = tarfile.TarInfo(name)
                info.type = kind
                tar.addfile(info)
            stream.seek(0)
            with self.assertRaises(RuntimeError):
                extract(stream, self.root)
        self.prepare()
        extract(io.BytesIO(live.pack(self.login)[0]), self.root)
        self.assertEqual(
            (self.root / ".credentials.json").stat().st_mode & 0o777, 0o600
        )

    def test_real_command_envelope(self):
        def simulate(argv, **kwargs):
            allowed = {
                "HOME": "/home/agent",
                "PATH": "/opt/drydock-eval/bin:/usr/local/bin:/usr/bin:/bin",
            }
            if argv[0] == "claude":
                allowed["CLAUDE_CONFIG_DIR"] = "/home/agent/.claude"
            self.assertEqual(dict(os.environ), allowed)
            self.assertEqual(kwargs["input"], b"task")
            return subprocess.CompletedProcess(argv, 1, payload, stderr)

        for mode, command, payload, stderr, expected, kind in (
            (
                "native",
                "claude",
                b'{"subtype":"failed:cli"}',
                b"not logged in: private",
                "login_unavailable",
                "failed:cli",
            ),
            (
                "drydock",
                "dry-worker",
                b'{"error":{"code":"worker.error"}}',
                b"private author",
                "command_failed",
                "worker.error",
            ),
            (
                "drydock",
                "dry-worker",
                b'{"error":{"code":"private text"}}',
                b"oauth",
                "command_failed",
                None,
            ),
        ):
            output = io.StringIO()
            with (
                patch.dict(os.environ, ANTHROPIC_API_KEY="private"),
                patch.object(sys, "argv", ["measure.py", "--live", mode, command]),
                patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"task"))),
                patch("subprocess.run", side_effect=simulate),
                redirect_stdout(output),
                self.assertRaises(SystemExit),
            ):
                runpy.run_path(str(SANDBOX / "measure.py"))
            measured = json.loads(output.getvalue())
            self.assertEqual(measured["reason"], expected)
            self.assertEqual(measured["exit_code"], 1)
            self.assertEqual(measured["error_kind"], kind)
            self.assertNotIn("private", output.getvalue())

    def test_container_env_before_transfer(self):
        import asyncio

        for name in (
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "CLAUDE_CODE_OAUTH_TOKEN",
        ):
            info = {"Config": {"Env": [name + "=private"]}}
            with (
                patch.object(terminal, "container", return_value="id"),
                patch.object(terminal, "docker", return_value=json.dumps([info])),
                patch.object(terminal, "boundary") as transfer,
                self.assertRaises(live.Blocked),
            ):
                asyncio.run(
                    terminal.install(
                        None, dict(label="x", live=True), "claude", "native"
                    )
                )
            transfer.assert_not_called()

    def test_harbor_failures(self):
        self.harbor_pair(("AgentTimeoutError", "VerifierError"))
        results = {r.mode: r for r in self.store.load_snapshot().results}
        self.assertEqual(results["native"].reason_code, "timeout")
        self.assertEqual(results["native"].outcome, "timeout")
        self.assertEqual(results["dry"].reason_code, "execution_failed:VerifierError")

    def test_harbor_pair(self):
        self.harbor_pair(None)

    def test_harbor_effort(self):
        self.harbor_pair(None, "custom")

    def test_residue_stops_pair(self):
        self.harbor_pair(None, scan_error=terminal.Residue())

    def test_scan_error_stops_pair(self):
        self.harbor_pair(None, scan_error=OSError("private"))

    def harbor_pair(self, failures, effort=None, scan_error=None):
        from drydock_eval.agent import dry_argv
        from drydock_eval.backends.claude import native_argv
        from harbor.trial.hooks import TrialEvent

        self.prepare()
        configs = []
        verified = []

        async def create(config):
            configs.append(config)
            hooks = {}
            policy = SimpleNamespace(
                user="agent",
                network_mode="allowlist",
                allowed_hosts=config.agent.extra_allowed_hosts,
            )

            async def run():
                (config.trials_dir / config.trial_name).mkdir(parents=True)
                await hooks[TrialEvent.AGENT_END](None)
                verified.append(True)
                await hooks[TrialEvent.VERIFICATION_START](None)
                return SimpleNamespace(
                    exception_info=SimpleNamespace(
                        exception_type=failures[len(configs) - 1],
                        exception_message="private",
                    )
                    if failures
                    else None,
                    verifier_result=SimpleNamespace(rewards={"reward": 1}),
                )

            return SimpleNamespace(
                task=SimpleNamespace(config=SimpleNamespace(agent=policy)),
                agent=SimpleNamespace(
                    cleaned_container=config.trial_name,
                    live_metadata=dict(
                        elapsed_ns=200, usage=trial_usage(COUNTS, "native").to_dict()
                    ),
                ),
                run=run,
                add_hook=hooks.__setitem__,
            )

        prepared = SimpleNamespace(
            platform="linux/amd64",
            environment={"memory_mb": 512, "cpus": 1},
            path=self.root,
            workdir="/app",
        )
        with (
            patch.object(terminal, "execute", self.harbor_execute),
            patch.object(terminal.store, "RUN_ROOT", self.root / "run"),
            patch.object(terminal, "prepare_terminal", return_value=prepared),
            patch.object(
                terminal,
                "inspect_image",
                return_value={"Id": "image", "Config": {"Env": []}},
            ),
            patch.object(terminal, "verify_task_source"),
            patch.object(terminal, "docker", return_value=""),
            patch.object(
                live.proof,
                "scan_docker",
                side_effect=[None, scan_error] if scan_error else None,
            ) as scanner,
            patch("harbor.trial.trial.Trial.create", side_effect=create),
        ):
            flags = [] if effort is None else ["--effort", effort]
            self.assertEqual(self.invoke(*flags), 3 if failures or scan_error else 0)
        if scan_error:
            self.assertFalse(verified)
            self.assertEqual(len(configs), 1)
            self.assertTrue(configs[0].environment.delete)
            self.assertEqual(
                [c.args[1] for c in scanner.call_args_list], ["logs", "export"]
            )
            self.assertFalse((self.root / "run/retained-trials").exists())
            (result,) = self.store.load_snapshot().results
            self.assertEqual(
                result.reason_code,
                "credential_residue"
                if isinstance(scan_error, terminal.Residue)
                else "credential_scan_failed",
            )
            return
        snapshot = self.store.load_snapshot()
        pair = next(iter(snapshot.pairs.values()))
        self.assertEqual(pair["effort"], effort or "default")
        self.assertEqual(
            [r.effort for r in snapshot.results], [effort or "default"] * 2
        )
        self.assertEqual(len(configs), 2)
        for config in configs:
            self.assertEqual(config.agent.model_name, "sonnet")
            forwarded = config.agent.kwargs["sandbox_digest"]["effort"]
            self.assertEqual(forwarded, effort)
            for argv in (
                native_argv("sonnet", forwarded),
                dry_argv("claude", "/app", "sonnet", forwarded),
            ):
                if effort is None:
                    self.assertNotIn("--effort", argv)
                else:
                    self.assertEqual(argv[-2:], ["--effort", effort])
            self.assertEqual(config.agent.extra_allowed_hosts, claude.HOSTS[VERSION])
            self.assertNotIn("fake-secret", config.model_dump_json())

    def test_success(self):
        self.prepare()
        self.execute.side_effect = [
            dict(
                container_id=mode,
                elapsed_ns=100,
                reward=1,
                usage=trial_usage(COUNTS, mode).to_dict(),
            )
            for mode in ("native", "dry")
        ]
        self.assertEqual(self.invoke(), 0)
        snapshot = self.store.load_snapshot()
        self.assertEqual(snapshot.plan["slots"], 1)
        self.assertEqual(next(iter(snapshot.pairs.values()))["runtime_digest"], REF)
        self.assertEqual(
            self.store.report_path.read_text().count("| polyglot-c-py |"), 1
        )

    def test_build_always_uses_version_tag(self):
        context = self.root / "context"
        context.mkdir()
        (context / "app.whl").touch()
        (context / "requirements.txt").touch()
        with (
            patch.object(sys, "argv", ["images.py", "amd64", str(context)]),
            patch("subprocess.run") as build,
        ):
            runpy.run_path(
                str(SANDBOX.parent / "src/drydock_eval/images.py"), run_name="__main__"
            )
        build.assert_called_once_with(
            [
                "docker",
                "build",
                "--platform",
                "linux/amd64",
                "-t",
                runtime_tag(),
                str(context),
            ],
            check=True,
        )

    def test_humaneval_live_pair(self):
        self.prepare()
        self.execute.side_effect = [
            dict(container_id=mode, elapsed_ns=100, reward=1)
            for mode in ("native", "dry")
        ]
        result = self.invoke(suite="humaneval", task="HumanEval/0")
        self.assertEqual(result, 0)
        self.resolve.assert_called_once_with(runtime_tag("linux/arm64"), "linux/arm64")
        self.assertEqual(self.execute.await_count, 2)
        self.assertIn("HumanEval/0", self.store.report_path.read_text())

    def test_tags(self):
        for args in (
            ["smoke", "--docker", "--boundary"],
            ["run", "--live", "--campaign", "pair"],
        ):
            self.assertIsNone(_build_parser().parse_args(args).runtime)
        init = _build_parser().parse_args(["init", "--harness", "claude"])
        self.assertEqual(init.runtime, runtime_tag())
        self.assertEqual(runtime_tag("linux/arm64"), "drydock-eval:0.1.0-arm64")
