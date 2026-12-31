import io
import json
import os
import runpy
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from drydock_eval import live, terminal
from drydock_eval.agent import dry_argv
from drydock_eval.backends import agy, codex, trial_usage
from drydock_eval.images import SANDBOX
from drydock_eval.login import PORTABLE


def credentials(h, day):
    date = f"2026-12-{day:02}T00:00:00Z"
    tokens = dict(
        access_token=f"private-access-{day}", refresh_token=f"private-refresh-{day}"
    )
    if h == "codex":
        return dict(
            tokens=dict(tokens, id_token="private-id", account_id="account"),
            OPENAI_API_KEY=None,
            auth_mode="chatgpt",
            last_refresh=date,
        )
    return dict(
        token=dict(tokens, token_type="Bearer", expiry=date),
        auth_method="oauth",
        id_token_email="private@example.org",
        tier_display_name="tier",
        unified=True,
    )


class LivePairTest(unittest.TestCase):
    def test_credentials(self):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, HOME=root):
            for h, (_, files, _) in PORTABLE.items():
                folder = live._login_dir(False, h)
                assert folder
                path = folder / files[-1]
                (folder / "unrelated").write_text("ignore")
                with self.assertRaisesRegex(live.Blocked, "init --harness " + h):
                    live.pack(folder, h)
                old = json.dumps(credentials(h, 1)).encode()
                path.write_bytes(old)
                if h == "agy":
                    with self.assertRaisesRegex(live.Blocked, "init --harness agy"):
                        live.pack(folder, h)
                    (folder / files[0]).touch()
                payload, secrets = live.pack(folder, h)
                with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
                    self.assertEqual(set(archive.getnames()), set(files))
                extract = runpy.run_path(str(SANDBOX / "boundary.py"))["extract_login"]
                target = Path(root) / h
                target.mkdir()
                extract(io.BytesIO(payload), target, files)
                self.assertEqual({p.name for p in target.iterdir()}, set(files))
                with live.archive.set(payload), live.needles.set(secrets):
                    new = credentials(h, 2)
                    # A real agy refresh drops this field.
                    new.pop("tier_display_name", None)
                    key = "tokens" if h == "codex" else "token"
                    invalid = [
                        credentials(h, 1)
                        | {key: dict(credentials(h, 1)[key], access_token="different")},
                        dict(new, extra=True),
                        new | {key: dict(new[key], refresh_token="")},
                        new | {key: dict(new[key], extra="unexpected")},
                    ]
                    if h == "codex":
                        invalid.extend(
                            [
                                dict(new, auth_mode="api"),
                                dict(new, OPENAI_API_KEY="private"),
                                dict(new, tokens=dict(new[key], account_id="wrong")),
                            ]
                        )
                    else:
                        invalid.extend(
                            [
                                dict(new, auth_method="other"),
                                dict(new, id_token_email="other"),
                                {k: v for k, v in new.items() if k != "unified"},
                            ]
                        )
                    for candidate in invalid:
                        with redirect_stderr(io.StringIO()) as errors:
                            live.save_login(json.dumps(candidate).encode(), h)
                        self.assertEqual(errors.getvalue(), "login_not_saved\n")
                        self.assertEqual(path.read_bytes(), old)
                    self.assertIn(b"private-access-2", secrets)
                    self.assertIn(b"private-refresh-1", secrets)
                    live.save_login(json.dumps(new).encode(), h)
                    self.assertEqual(json.loads(path.read_bytes()), new)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_settings(self):
        for h, version, hosts in [
            (
                "agy",
                "1.6.3",
                [
                    "oauth2.googleapis.com",
                    "daily-cloudcode-pa.googleapis.com",
                    "www.googleapis.com",
                ],
            ),
            ("codex", "0.180.0", ["auth.openai.com", "chatgpt.com"]),
            (
                "claude",
                "2.1.357",
                ["api.anthropic.com", "claude.ai", "platform.claude.com"],
            ),
        ]:
            config = live.parity("model", version, version, "high", h)
            self.assertEqual(config["allowed_hosts"], hosts)
            self.assertEqual(config["effort"], "high")
            self.assertEqual(
                live.parity("model", version, version, None, h)["effort"], "default"
            )
            self.assertEqual(bool(config["dry_permission_flags"]), h != "codex")
            self.assertEqual(
                "--worktree" in dry_argv(h, "/app", "model", "high"), h != "codex"
            )
            argv = dry_argv(h, "/app", "model", "high")
            # Drydock accepts 900 + 300n; the longest official task has 12000 s.
            limit = int(argv[argv.index("--timeout-s") + 1])
            self.assertGreater(limit, 12000)
            self.assertEqual((limit - 900) % 300, 0)
            self.assertIn(
                {
                    "codex": "danger-full-access",
                    "agy": "always-proceed",
                    "claude": "bypassPermissions",
                }[h],
                str(config["permissions"]),
            )
        self.assertEqual(
            codex.native_argv("m", "high")[-3:],
            ["-c", 'model_reasoning_effort="high"', "-"],
        )
        self.assertEqual(agy.native_argv("m", "high")[-2:], ["--effort", "high"])

    def measure(self, h, events, dry=False, code=0):
        payload = "\n".join(json.dumps(e) for e in events).encode()
        cmd = dry_argv(h, "/app", "model") if dry else [h]

        def fake(argv, **kw):
            self.assertEqual(os.environ["SSL_CERT_FILE"], "/fake/ca")
            if h == "agy" and not dry:
                self.assertIn("--input-format", argv)
                self.assertEqual(
                    json.loads(kw["input"]),
                    {"event": "user", "message": {"content": "prompt"}},
                )
            return subprocess.CompletedProcess(argv, code, payload, b"private")

        with (
            patch.dict(os.environ),
            patch.object(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"prompt"))),
            patch.object(
                sys,
                "argv",
                ["measure.py", "--live", "drydock" if dry else "native", *cmd],
            ),
            patch("subprocess.run", side_effect=fake),
            patch.object(Path, "glob", return_value=iter([Path("/fake/ca")])),
            redirect_stdout(io.StringIO()) as output,
            self.assertRaises(SystemExit),
        ):
            runpy.run_path(str(SANDBOX / "measure.py"))
        self.assertNotIn("private", output.getvalue())
        return json.loads(output.getvalue())

    def test_codex(self):
        reconnect = {"type": "error", "message": "Reconnecting..."}
        turn = dict(
            type="turn.completed",
            usage=dict(input_tokens=10, cached_input_tokens=4, output_tokens=2),
        )
        data = self.measure("codex", [reconnect, turn])
        self.assertIsNone(data["reason"])
        self.assertIsNone(data["permission_denials"])
        u = trial_usage("codex", data["usage"], "native")
        self.assertEqual((u.input, u.cached, u.scope), (10, 4, "session"))
        for events, code in [
            ([reconnect], 0),
            ([turn, {"type": "turn.failed"}], 0),
            ([turn], 1),
        ]:
            self.assertTrue(self.measure("codex", events, code=code)["reason"])

    def test_agy(self):
        step = dict(
            event="step_update",
            step_update=dict(
                state="ERROR",
                tool_info=dict(
                    error=dict(message="permission check failed for private")
                ),
            ),
        )
        result: dict = dict(
            status="SUCCESS",
            model="gemini-3",
            usage=dict(
                input_tokens=6, cache_read_tokens=4, thinking_tokens=1, output_tokens=2
            ),
        )
        event = dict(event="result", result=result)
        data = self.measure("agy", [step, event])
        self.assertEqual(data["permission_denials"], 1)
        self.assertEqual(data["reported_model"], "gemini-3")
        u = trial_usage("agy", data["usage"], "native")
        self.assertEqual((u.input, u.cached, u.precision), (10, 4, "inferred"))
        result.update(status="ERROR", denied_actions=["private"])
        failed = self.measure("agy", [event])
        self.assertTrue(failed["reason"])
        self.assertEqual(failed["permission_denials"], 1)

    def test_denials(self):
        self.assertEqual(
            self.measure("claude", [dict(permission_denials=["private"])])[
                "permission_denials"
            ],
            1,
        )
        for h in ("agy", "codex", "claude"):
            counts = dict(input_tokens=10, cached_input_tokens=4, output_tokens=2)
            raw = dict(
                backend=h,
                status="completed",
                warnings=[
                    dict(code="tool_permission_denied", detail="private"),
                    dict(code="other"),
                ],
                metadata=dict(
                    model="private",
                    usage={"round" if h == "claude" else "session": counts},
                ),
            )
            data = self.measure(h, [raw], True)
            self.assertEqual(data["permission_denials"], 1)
            self.assertEqual(trial_usage(h, data["usage"], "dry").input, 10)

    def test_shared_pair(self):
        from contextlib import nullcontext
        from drydock_eval.__main__ import main
        from drydock_eval.store import CampaignStore

        for h, version in (("codex", "0.180.0"), ("agy", "1.6.3")):
            with (
                tempfile.TemporaryDirectory() as root,
                patch.dict(os.environ, HOME=root),
            ):
                folder = live._login_dir(False, h)
                assert folder
                for name in PORTABLE[h][1]:
                    (folder / name).touch()
                (folder / live.credential_name(h)).write_text(
                    json.dumps(credentials(h, 1))
                )
                store = CampaignStore(Path(root) / "results", "example")
                with (
                    patch.object(terminal, "resolve", return_value="runtime"),
                    patch.object(live.proof, "require_record"),
                    patch.object(live.capacity, "shared", return_value=nullcontext()),
                    patch.object(
                        terminal, "preflight", return_value=("image", "runtime")
                    ),
                    patch.object(
                        terminal,
                        "check_tools",
                        return_value=(version, {"version": version}),
                    ),
                    patch.object(
                        terminal, "inspect_image", return_value={"Config": {"Env": []}}
                    ),
                    patch.object(
                        terminal,
                        "execute",
                        side_effect=[
                            dict(container_id=m, permission_denials=2, reward=1)
                            for m in ("native", "dry")
                        ],
                    ) as execute,
                    patch("subprocess.run", side_effect=AssertionError),
                    patch("subprocess.check_output", side_effect=AssertionError),
                ):
                    self.assertEqual(
                        main(
                            [
                                "run",
                                "--live",
                                "--campaign",
                                "example",
                                "--source",
                                root,
                                "--results-dir",
                                str(store.results_root),
                                "--suite",
                                "terminal-bench-2.1",
                                "--task",
                                "polyglot-c-py",
                                "--harness",
                                h,
                                "--model",
                                "model",
                            ]
                        ),
                        0,
                    )
                self.assertEqual([c.args[3] for c in execute.call_args_list], [h, h])
                self.assertEqual(
                    [r.harness for r in store.load_snapshot().results], [h, h]
                )
                self.assertIn("denials=2", store.report_path.read_text())

    def test_unreadable_login(self):
        good = {
            "claude": b'{"claudeAiOauth":{"accessToken":"a","refreshToken":"b"}}',
            "codex": b'{"tokens":{"id_token":"a","access_token":"b","refresh_token":"c"}}',
            "agy": b'{"token":{"access_token":"a","refresh_token":"b"}}',
        }
        for harness, data in good.items():
            live.require_tokens(data, harness)
            for bad in (b"", b"{", b"[]", b"{}", data.replace(b'"b"', b"null")):
                with self.assertRaises((ValueError, KeyError, TypeError)):
                    live.require_tokens(bad, harness)

    def test_tmpfs_cleanup(self):
        clean = runpy.run_path(str(SANDBOX / "boundary.py"))["clean_tmpfs"]
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            shm = folder / "shm"
            shm.mkdir()
            (shm / "copy").write_text("fake")
            (folder / "copy").touch()
            mounts = f"tmpfs {folder} tmpfs rw 0 0\ntmpfs {shm} tmpfs rw 0 0"
            with (
                patch.dict(clean.__globals__, UID=os.getuid()),
                patch.object(Path, "read_text", return_value=mounts),
            ):
                clean()
            self.assertEqual(list(folder.iterdir()), [shm])
            self.assertFalse(list(shm.iterdir()))

    def test_cross_chunk(self):
        with self.assertRaises(terminal.Residue):
            terminal.scan(
                io.BytesIO(b"x" * (1024 * 1024 - 3) + b"new-secret"),
                {b"old-secret", b"new-secret"},
            )

    def test_live_error_sources(self):
        for h, limit, login in (
            ("claude", "You've hit your weekly limit", "Please run /login"),
            ("codex", "You've hit your usage limit.", "401 Unauthorized"),
            ("agy", "Individual quota reached", "authentication failed or timed out"),
        ):
            for dry in (False, True):
                for text, reason in (
                    (limit + " " + login, "rate_limited"),
                    ("RESOURCE_EXHAUSTED", "rate_limited"),
                    ("Quota limit reached", "rate_limited"),
                    ("rate limit", "rate_limited"),
                    ("API Error: 429", "rate_limited"),
                    ("last status: 429 Too Many Requests", "rate_limited"),
                    ("05:43:46.429 worker stopped", "command_failed"),
                    (login, "login_unavailable"),
                    (
                        "Eligibility check failed: Get "
                        "https://www.googleapis.com/oauth2/v2/userinfo: EOF",
                        "command_failed",
                    ),
                ):
                    event: dict[str, object]
                    if dry:
                        event = {"error": {"message": text}}
                    elif h == "claude":
                        event = {"is_error": True, "result": text}
                    elif h == "codex":
                        event = {"type": "turn.failed", "error": {"message": text}}
                    else:
                        event = {"event": "result", "result": {"error": text}}
                    event["tool_output"] = "quota 429"
                    self.assertEqual(self.measure(h, [event], dry, 1)["reason"], reason)
            event = {"error": {"code": "authentication_failed"}}
            self.assertEqual(
                self.measure(h, [event], True, 1)["reason"], "login_unavailable"
            )

    def test_limit_precedence_and_tool_output(self):
        for h, event in (
            ("claude", {"is_error": True, "errors": ["usage limit reached"]}),
            ("codex", {"type": "error", "message": "status 429"}),
        ):
            self.assertEqual(self.measure(h, [event], code=1)["reason"], "rate_limited")
        event = {"error": {"code": "authentication_failed", "message": "rate limit"}}
        self.assertEqual(
            self.measure("agy", [event], True, 1)["reason"], "rate_limited"
        )
        tool = {"type": "item.completed", "item": {"output": "429 quota"}}
        self.assertEqual(self.measure("codex", [tool])["reason"], "command_failed")
        reply = {"result": "429 quota", "is_error": False}
        self.assertEqual(
            self.measure("claude", [reply], code=1)["reason"], "command_failed"
        )
