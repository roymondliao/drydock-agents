"""No daemon, host profiles or downloads."""

import asyncio
import json
import io
from contextlib import redirect_stdout, redirect_stderr
from sandbox import boundary
import shlex
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch
from uuid import uuid4

from harbor.models.agent.context import AgentContext
from harbor.publisher.packager import Packager
from harbor.utils.path_filter import filter_paths_by_patterns

from drydock_eval import capacity, terminal, proof, store
from drydock_eval.agent import DryModeAgent, NativeAgent
from drydock_eval.images import (
    MOUNT,
    SANDBOX,
    build_spec,
    RuntimeSpec,
    prepare_terminal,
    tree_sha256,
)
from drydock_eval.manifest import load_manifest
from drydock_eval.measure import FakeClock

REF = "local/task@sha256:" + "a" * 64


class TerminalChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(store, "RUN_ROOT", self.root))
        self.docker = self.enterContext(
            patch.object(capacity, "docker", return_value="")
        )

    def test_other_checkout_blocks_dispatch(self):
        self.docker.return_value = "foreign-container"
        with (
            self.assertRaisesRegex(
                RuntimeError, "^Capacity unavailable or cleanup pending$"
            ),
            capacity.exclusive(1),
        ):
            self.fail("dispatched")
        self.docker.assert_called_once_with(
            "ps",
            "-a",
            "--filter",
            "label=drydock.smoke",
            "--format",
            '{{.Label "drydock.smoke"}}',
        )
        self.assertFalse(list((self.root / "leases").glob("*.json")))

    def test_execution_failures_retained(self):
        with patch.object(terminal, "project_containers", return_value=[]):
            errors = (RuntimeError("Harbor"), TimeoutError(), asyncio.CancelledError())
            for error in errors:
                label = "drydock-eval-" + uuid4().hex
                with (
                    self.assertRaises(type(error)),
                    terminal.attempt(label, None, {}) as root,
                ):
                    (root / "trials" / label).mkdir(parents=True)
                    raise error
                self.assertTrue((self.root / "retained-trials" / label).is_dir())
            label = "drydock-eval-" + uuid4().hex
            outcome = {}
            with terminal.attempt(label, None, outcome) as root:
                (root / "trials" / label).mkdir(parents=True)
            path = Path(outcome["retained_trial"])
            self.assertEqual(path.parent, self.root / "retained-trials")
            for directory in (path, path.parent):
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)

    def test_source_and_contract(self):
        src = self.root / "task"
        (src / "tests").mkdir(parents=True)
        (src / "environment").mkdir()
        (src / "tests/test.sh").write_text("exit 0")
        (src / "task.toml").write_text(
            "[agent]\ntimeout_sec=22\n[verifier]\ntimeout_sec=33\n"
            '[environment]\ndocker_image="local/task:1"\ncpus=1\n'
            "memory_mb=256\nstorage_mb=512\nallow_internet=true\n"
        )
        row = dict(
            peak=2,
            platform="linux/amd64",
            source_sha256=tree_sha256(src),
            verifier_sha256=tree_sha256(src / "tests"),
            revision="sha256:" + Packager.compute_content_hash(src)[0],
        )
        with self.assertRaises(ValueError):
            prepare_terminal(
                dict(row, revision="wrong"), src, self.root / "bad", REF, "test"
            )
        task = prepare_terminal(row, src, self.root / "ok", REF, "test")
        self.assertEqual((task.timeout, task.verifier["timeout_sec"]), (22, 33))
        self.assertEqual(task.environment["docker_image"], REF)
        self.assertEqual(tree_sha256(src), row["source_sha256"])
        self.assertEqual(tree_sha256(task.path / "tests"), row["verifier_sha256"])
        (src / "tests/test.sh").write_text("exit 1")
        with self.assertRaises(ValueError):
            prepare_terminal(row, src, self.root / "drift", REF, "test")

    def test_recovery_requires_dead_owner_and_clean_scan(self):
        with self.assertRaises(RuntimeError), capacity.exclusive(2):
            raise RuntimeError()
        attempt = self.root / "trials" / ("drydock-eval-" + uuid4().hex)
        attempt.mkdir(parents=True)
        with self.assertRaises(RuntimeError):
            capacity.recover_smoke(terminal.recover)
        with (
            patch.object(capacity.os, "kill", side_effect=ProcessLookupError),
            patch.object(terminal, "project_containers", return_value=[]),
        ):
            log = attempt / "trials" / attempt.name / "trial.log"
            log.parent.mkdir(parents=True)
            log.write_bytes(terminal.marker(attempt.name))
            with self.assertRaises(RuntimeError):
                capacity.recover_smoke(terminal.recover)
            self.assertTrue(list((self.root / "leases").glob("*.json")))
            self.assertFalse(log.exists())
            capacity.recover_smoke(terminal.recover)
            self.assertFalse(list((self.root / "leases").glob("*.json")))
            self.assertFalse(attempt.exists())

    def test_harbor_hooks_and_reward(self):
        from harbor.trial.hooks import TrialEvent
        from harbor.trial.trial import Trial
        from harbor.models.task.task import Task
        from unittest.mock import AsyncMock

        source = self.root / "original"
        (source / "environment").mkdir(parents=True)
        (source / "environment/Dockerfile").write_text("FROM scratch")
        (source / "tests").mkdir()
        (source / "tests/test.sh").write_text("exit 0")
        (source / "instruction.md").write_text("fixture")
        (source / "task.toml").write_text(
            'schema_version="1.1"\n[task]\nname="evaluation/test"\n'
            "[agent]\ntimeout_sec=22\n[verifier]\ntimeout_sec=33\n"
            '[environment]\ndocker_image="local/task:1"\ncpus=1\n'
            "memory_mb=256\nstorage_mb=512\nallow_internet=true\n"
        )
        row = dict(
            task="test",
            peak=2,
            platform="linux/amd64",
            source_sha256=tree_sha256(source),
            verifier_sha256=tree_sha256(source / "tests"),
            revision="sha256:" + Packager.compute_content_hash(source)[0],
        )
        hooks = {}
        installed = SimpleNamespace()

        async def run():
            with self.assertRaises(RuntimeError):
                await hooks[TrialEvent.VERIFICATION_START](None)
            from drydock_eval.agent import _dispatch

            installed.sandbox_digest = dict(label="test", proof=False, fault=None)
            installed.backend = "codex"
            installed.name = lambda: "native"
            installed.clock = FakeClock()
            installed.worktree = "/app"
            installed.exec_as_agent = AsyncMock()
            await _dispatch(installed, None, ["codex"], "task")
            await hooks[TrialEvent.AGENT_END](None)
            await hooks[TrialEvent.VERIFICATION_START](None)
            if simulate_error:
                return SimpleNamespace(
                    exception_info=SimpleNamespace(
                        exception_type="RuntimeError",
                        exception_message="blocked:credential_isolation\nstdout: private\nstderr: private",
                    )
                )
            agent = AgentContext(metadata=dict(container_id="a", elapsed_ns=42))
            return SimpleNamespace(
                exception_info=None,
                agent_result=agent,
                verifier_result=SimpleNamespace(rewards={"reward": reward}),
            )

        async def create(config):
            self.assertTrue(config.environment.mounts[0]["read_only"])
            self.assertEqual(Task(config.task.path).config.agent.user, "agent")
            self.assertEqual(Task(config.task.path).config.artifacts, [])
            keep = ["reward.txt", "reward.json", "ctrf.json"]
            paths = keep + ["other", ".hidden", "nested/ctrf.json", "a/b/.log"]
            self.assertEqual(config.agent.exclude_logs, ["*"])
            for role, expected in ((config.agent, []), (config.verifier, keep)):
                self.assertEqual(
                    filter_paths_by_patterns(
                        paths, include=role.include_logs, exclude=role.exclude_logs
                    ),
                    expected,
                )
            (config.trials_dir / config.trial_name).mkdir(parents=True)
            return SimpleNamespace(
                task=Task(config.task.path),
                agent=installed,
                add_hook=hooks.__setitem__,
                run=run,
            )

        with (
            patch.object(terminal, "inspect_image", return_value={"Id": "fixture"}),
            patch.object(terminal, "docker", return_value=""),
            patch.object(proof, "scan_docker") as scans,
            patch.object(terminal, "container", return_value="a"),
            patch.object(terminal, "boundary") as boundary,
            patch.object(Trial, "create", AsyncMock(side_effect=create)) as factory,
        ):
            reward = 1
            simulate_error = False
            for wiring in (False, True):
                data = asyncio.run(
                    terminal.execute(
                        source, row, "native", "codex", REF, REF, wiring=wiring
                    )
                )
                self.assertEqual(data["reward"], 1)
                self.assertEqual(data["task"], "wiring" if wiring else row["revision"])
            self.assertEqual(factory.await_count, 2)
            self.assertFalse(list((self.root / "trials").glob("drydock-eval-*")))
            self.assertFalse((self.root / "retained-trials").exists())
            self.assertEqual(
                [call.args[1] for call in boundary.call_args_list],
                ["clean"] * 2,
            )
            scans.assert_not_called()
            asyncio.run(
                terminal.execute(
                    source, row, "native", "codex", REF, REF, proof=True, fault="host"
                )
            )
            for reward in (0, 0.5):
                data = asyncio.run(
                    terminal.execute(source, row, "native", "codex", REF, REF)
                )
                self.assertEqual(data["reward"], reward)
                self.assertNotIn("retained_trial", data)
                self.assertFalse((self.root / "retained-trials").exists())
                self.assertFalse(list((self.root / "trials").glob("drydock-eval-*")))
            simulate_error = True
            with (
                redirect_stderr(io.StringIO()) as errors,
                self.assertRaisesRegex(
                    RuntimeError, "^RuntimeError: blocked:credential_isolation$"
                ),
            ):
                asyncio.run(terminal.execute(source, row, "native", "codex", REF, REF))
            self.assertIn("retained_trial=", errors.getvalue())

    def test_container_sources_and_templates(self):
        from drydock_eval.images import SANDBOX
        import tomllib

        for name in ("boundary.py", "measure.py"):
            compile((SANDBOX / name).read_text(), name, "exec")
        settings = json.loads((SANDBOX / "settings.json").read_text())
        codex = tomllib.loads(settings["codex"]["config.toml"])
        self.assertEqual(codex["sandbox_mode"], "danger-full-access")
        self.assertEqual(codex["approval_policy"], "never")
        self.assertEqual(codex["web_search"], "disabled")
        self.assertFalse(codex["check_for_update_on_startup"])

    def test_runtime_key(self):
        wheel = self.root / "fixture.whl"
        wheel.write_bytes(b"one")
        requirements = self.root / "requirements.txt"
        requirements.write_text("fixture==1")
        (self.root / ".gitignore").touch()
        first = build_spec(self.root, "linux/amd64")
        requirements.write_text("fixture==2")
        self.assertNotEqual(first.key, build_spec(self.root, "linux/amd64").key)
        (self.root / "extra").touch()
        with self.assertRaises(ValueError):
            build_spec(self.root, "linux/amd64")
        spec = RuntimeSpec.read("linux/amd64", wheel)
        self.assertNotEqual(spec.key, RuntimeSpec.read("linux/arm64", wheel).key)
        wheel.write_bytes(b"two")
        self.assertNotEqual(spec.key, RuntimeSpec.read("linux/amd64", wheel).key)
        with self.assertRaises(ValueError):
            RuntimeSpec.read("linux/s390x", wheel)
        for row in load_manifest()["tasks"]:
            self.assertFalse(
                {"image", "timeout_s", "memory_mb", "internet"} & row.keys()
            )

    def test_exclusive_and_restart(self):
        for peak in (None, True, 3, 0):
            with self.assertRaises(ValueError), capacity.exclusive(cast(Any, peak)):
                self.fail()
        with capacity.exclusive(1):
            with self.assertRaises(RuntimeError), capacity.exclusive(1):
                self.fail()
        with self.assertRaises(asyncio.CancelledError), capacity.exclusive(2):
            raise asyncio.CancelledError
        with self.assertRaises(RuntimeError), capacity.exclusive(1):
            self.fail()

    def test_harnesses_share_two_slots(self):
        def refused(context):
            with self.assertRaises(RuntimeError), context:
                self.fail("reserved")

        with capacity.shared(1, "codex"):
            self.assertEqual(capacity.neighbours("codex"), set())
            refused(capacity.shared(1, "codex"))
            refused(capacity.shared(2, "claude"))
            refused(capacity.exclusive(1))
            label = "drydock-eval-" + uuid4().hex
            self.docker.return_value = label
            refused(capacity.shared(1, "claude"))  # Not from this checkout.
            (self.root / "trials" / label).mkdir(parents=True)
            with capacity.shared(1, "claude"):
                self.assertEqual(capacity.neighbours("codex"), {"claude"})
                refused(capacity.shared(1, "agy"))
            self.assertEqual(capacity.neighbours("codex"), set())
        refused(capacity.shared(1, "claude"))  # Left over: no lease covers it.
        self.docker.return_value = ""
        with capacity.exclusive(1):
            refused(capacity.shared(1, "codex"))

    def test_recovery_waits_for_the_other_batch(self):
        with self.assertRaises(RuntimeError), capacity.shared(1, "codex"):
            raise RuntimeError
        (lease,) = (self.root / "leases").glob("*.json")
        dead = json.loads(lease.read_text())
        dead["owner"] = 0x7FFFFFFF
        lease.write_text(json.dumps(dead))
        attempt = self.root / "trials" / ("drydock-eval-" + uuid4().hex)
        attempt.mkdir(parents=True)
        with capacity.shared(1, "claude"):
            with self.assertRaisesRegex(RuntimeError, "owner still alive"):
                capacity.recover_smoke(self.fail)
        cleaned = []
        with patch.object(capacity.os, "kill", side_effect=ProcessLookupError):
            capacity.recover_smoke(cleaned.append)
        self.assertEqual(cleaned, [attempt])
        self.assertFalse(list((self.root / "leases").glob("*.json")))

    def test_residue(self):
        value = terminal.marker(uuid4().hex)
        for name in ("agent", "verifier", "artifacts", "outputs"):
            path = self.root / name
            path.mkdir()
            file = path / "log"
            file.write_bytes(b"." * (1024**2 - 4) + value)
            with self.assertRaisesRegex(RuntimeError, "credential_isolation"):
                terminal.scan_tree(self.root, value)
            file.unlink()
        terminal.scan_tree(self.root, value)

    def test_trial_scan_covers_harbor_files(self):
        with (
            patch.object(terminal, "project_containers", return_value=[]),
        ):
            for name in (
                "result.json",
                "exception.txt",
                "trial.log",
                "config.json",
                "verifier/reward.txt",
                "verifier/reward.json",
                "verifier/ctrf.json",
            ):
                label = "drydock-eval-" + uuid4().hex
                with (
                    self.assertRaises(terminal.Residue),
                    terminal.attempt(label, None) as root,
                ):
                    path = root / "trials" / label / name
                    path.parent.mkdir(parents=True)
                    path.write_bytes(terminal.marker(label))
                self.assertFalse(root.exists())
                self.assertFalse((self.root / "retained-trials").exists())

    def test_mount_and_containerd(self):
        mount = dict(
            Type="image", Name=REF, Source="/snapshot", Destination=MOUNT, RW=False
        )
        host = dict(
            Privileged=False,
            CapAdd=None,
            NetworkMode="container:test",
            Tmpfs={"/home/agent": "rw,exec,uid=21001,gid=21001,mode=0700"},
            SecurityOpt=["no-new-privileges:true"],
        )
        info = dict(Image="id", Mounts=[mount], HostConfig=host)
        terminal.check_mount(info, "id", REF, "runtime")
        for change in (dict(RW=True), dict(Type="bind"), dict(Name="other")):
            with self.assertRaises(RuntimeError):
                terminal.check_mount(
                    dict(info, Mounts=[mount | change]), "id", REF, "runtime"
                )
        with self.assertRaisesRegex(RuntimeError, "bind"):
            terminal.check_mount(
                dict(info, Mounts=[mount, dict(Type="bind", RW=False)]),
                "id",
                REF,
                "runtime",
            )
        with patch.object(terminal, "docker", return_value="overlay2"):
            with self.assertRaisesRegex(RuntimeError, "image_mount_unsupported"):
                terminal.preflight({"peak": 2}, self.root, REF)

    def test_incompatible_and_collision(self):
        with patch.object(
            terminal,
            "docker",
            return_value=json.dumps([{"Os": "linux", "Architecture": "arm64"}]),
        ):
            with self.assertRaisesRegex(RuntimeError, "runtime_incompatible"):
                terminal.inspect_image(REF, "linux/amd64")
        (self.root / "task.toml").write_text('[environment]\ndocker_image="test:1"')
        with (
            patch.object(terminal, "verify_task_source"),
            patch.object(terminal, "resolve", return_value=REF),
            patch.object(
                terminal,
                "inspect_image",
                return_value={"Config": {"WorkingDir": "/app"}},
            ),
            patch.object(
                terminal,
                "docker",
                side_effect=[
                    "io.containerd.snapshotter.v1",
                    "compose",
                    RuntimeError("collision"),
                ],
            ) as docker,
            self.assertRaisesRegex(RuntimeError, "collision"),
        ):
            terminal.preflight({"peak": 2, "platform": "linux/amd64"}, self.root, REF)
        self.assertIn("test ! -e " + MOUNT, docker.call_args.args[-1])

    def test_missing_task_image(self):
        (self.root / "task.toml").write_text('[environment]\ndocker_image="test:1"')
        with (
            patch.object(terminal, "verify_task_source"),
            patch.object(
                terminal,
                "docker",
                side_effect=[
                    "io.containerd.snapshotter.v1",
                    "compose",
                    terminal.subprocess.CalledProcessError(
                        1, "docker image inspect test:1"
                    ),
                ],
            ),
            self.assertRaisesRegex(
                RuntimeError, "docker pull --platform linux/amd64 test:1"
            ),
        ):
            terminal.preflight({"peak": 2, "platform": "linux/amd64"}, self.root, REF)

    def test_tools_use_versions_only(self):
        versions = json.loads((SANDBOX / "versions.json").read_text())
        codex = versions["codex"]["version"]
        output = "\n".join(
            [
                "Python " + versions["python"],
                versions["claude"]["version"] + " (Claude Code)",
                "codex-cli " + codex,
                "agy " + versions["agy"]["version"],
                json.dumps([dict(backend="codex", version=codex, available=True)]),
            ]
        )
        with patch.object(terminal, "docker", return_value=output) as docker:
            terminal.check_tools(REF, "linux/amd64", REF, "codex")
            command = docker.call_args.args[-1]
            self.assertNotIn("sha256sum", command)
            self.assertNotIn("touch", command)
            docker.return_value = output.replace(codex, codex + "0", 1)
            with self.assertRaisesRegex(RuntimeError, "runtime_incompatible"):
                terminal.check_tools(REF, "linux/amd64", REF, "codex")

    def test_build_contract(self):
        installer = (SANDBOX / "install.sh").read_text()
        self.assertIn("/tmp/agy/antigravity bin/agy", installer)
        self.assertNotIn(
            "npm", json.loads((SANDBOX / "versions.json").read_text())["codex"]
        )
        self.assertIn(
            "uv@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f",
            (SANDBOX / "Dockerfile").read_text(),
        )
        self.assertIn(
            "uv export --frozen --no-dev --no-emit-project",
            (SANDBOX / "build.sh").read_text(),
        )
        self.assertLess(
            installer.index("--require-hashes -r /tmp/requirements.txt"),
            installer.index("--no-deps /tmp/*.whl"),
        )

    def test_home(self):
        cache = self.root / ".cache/rosetta"
        cache.mkdir(parents=True)
        boundary.check_initial_home(self.root)
        (cache.parent / "unexpected").touch()
        with self.assertRaises(RuntimeError):
            boundary.check_initial_home(self.root)
        with patch.object(terminal.subprocess, "run") as run:
            for user, home in (("root", "/root"), ("agent", "/home/agent")):
                terminal.boundary("cid", "verify", user=user)
                self.assertIn("HOME=" + home, run.call_args.args[0])

    def test_probes(self):
        import certifi

        with (
            patch.object(boundary.ssl, "create_default_context") as context,
            patch.object(
                boundary.socket, "create_connection", side_effect=TimeoutError
            ),
            self.assertRaises(TimeoutError),
        ):
            boundary.network()
        context.assert_called_once_with(cafile=certifi.where())
        with redirect_stdout(io.StringIO()) as output:
            boundary.fixture("codex", "drydock", "mcp", "list", "--json", "-c", "x")
        self.assertEqual(output.getvalue(), "[]\n")
        fake = self.root / "auth.json"
        fake.write_bytes(terminal.marker(uuid4().hex))
        with (
            patch.object(boundary, "profile", return_value=self.root),
            patch.object(boundary.shutil, "copyfile") as copy,
        ):
            boundary.leak("codex", "native")
            copy.assert_called_once_with(fake, Path("/tmp/negative-control"))

    def test_ordinary_trial_does_not_probe(self):
        identity = dict(
            label="test",
            task_id="id",
            runtime=REF,
            runtime_id="runtime",
            cpus=1,
            memory=2,
            wiring=False,
            proof=False,
            fault=None,
        )
        info = dict(
            Config={"WorkingDir": "/app"},
            HostConfig={"Memory": 2, "NanoCpus": 1, "NetworkMode": "container:sidecar"},
        )
        with (
            patch.object(terminal, "container", return_value="cid"),
            patch.object(
                terminal, "project_containers", return_value=["cid", "sidecar"]
            ),
            patch.object(terminal, "check_mount"),
            patch.object(
                terminal, "docker", return_value=json.dumps([info])
            ) as commands,
            patch.object(terminal, "boundary") as action,
            patch.object(proof, "probe") as probes,
        ):
            asyncio.run(
                terminal.install(
                    SimpleNamespace(default_user="agent", auto_mounting=False),
                    identity,
                    "codex",
                    "native",
                )
            )
            terminal.timed("codex", "native", ["codex"], identity)
            probes.assert_not_called()
            self.assertEqual(commands.call_count, 2)
            self.assertEqual(action.call_args.args[1], "setup")

    def test_one_time_probes(self):
        with (
            patch.object(proof, "docker") as commands,
            patch.object(proof, "boundary") as action,
        ):
            proof.probe("cid", "codex", "native", None)
            self.assertEqual(
                [c.args[1] for c in action.call_args_list], ["probe", "network"]
            )
            self.assertIn("install -m4755", commands.call_args_list[0].args[-1])
            self.assertEqual(commands.call_args.args[-3:], ("rm", "-f", "/tmp/eval-id"))
        with patch.object(proof, "scan_docker") as scan:
            with self.assertRaisesRegex(RuntimeError, "control missed"):
                proof.scan_container("cid", b"fake", "layer", REF, REF)
            scan.side_effect = [None, terminal.Residue()]
            proof.scan_container("cid", b"fake", "layer", REF, REF)

    def test_retention_and_recovery(self):
        with (
            patch.object(terminal, "project_containers", return_value=[]),
            redirect_stderr(io.StringIO()) as errors,
        ):
            for fault in ("error", "timeout", "cancel", "layer"):
                label = "drydock-eval-" + uuid4().hex
                with (
                    self.assertRaises(TimeoutError),
                    terminal.attempt(label, fault) as root,
                ):
                    (root / "trials" / label).mkdir(parents=True)
                    raise TimeoutError
                self.assertFalse(root.exists())
            self.assertFalse((self.root / "retained-trials").exists())
            label = "drydock-eval-" + uuid4().hex
            with (
                self.assertRaises(asyncio.CancelledError),
                capacity.exclusive(2),
                terminal.attempt(label, None) as root,
            ):
                trial = root / "trials" / label
                trial.mkdir(parents=True)
                (trial / "trial.log").write_text("debug")
                raise asyncio.CancelledError
            saved = self.root / "retained-trials" / label
            self.assertIn(str(saved), errors.getvalue())
            with patch.object(capacity.os, "kill", side_effect=ProcessLookupError):
                capacity.recover_smoke(self.fail)
            self.assertEqual((saved / "trial.log").read_text(), "debug")
            with capacity.exclusive(2):
                pass

    def test_host_control_requires_copy_and_cleans(self):
        with (
            patch.object(terminal, "project_containers", return_value=[]),
        ):
            label = "drydock-eval-" + uuid4().hex
            with terminal.attempt(label, "host") as root:
                logs = root / "trials" / label
                logs.mkdir(parents=True)
                (logs / "negative-control").write_bytes(terminal.marker(label))
            self.assertFalse(root.exists())
            with self.assertRaisesRegex(RuntimeError, "negative control missed"):
                with terminal.attempt(label, "host"):
                    pass

    def test_boundary_record(self):
        from unittest.mock import AsyncMock

        row = {"platform": "linux/amd64"}
        args = (self.root, row, "native", "claude", REF, REF)
        with (
            patch.object(proof, "docker", return_value="engine") as docker,
            patch.object(proof, "execute", AsyncMock()) as execute,
        ):
            with self.assertRaisesRegex(RuntimeError, proof.BLOCKED):
                asyncio.run(terminal.execute(*args, live=True))
            asyncio.run(proof.certify(self.root, row, "claude", REF, REF))
            self.assertEqual(
                [call.kwargs["fault"] for call in execute.call_args_list],
                [None, "layer", "host", "error", "timeout", "cancel"],
            )
            proof.require_record(REF, row["platform"])
            with self.assertRaisesRegex(RuntimeError, "Live transport"):
                asyncio.run(terminal.execute(*args, live=True))
            other = REF[:-1] + "b"
            with self.assertRaisesRegex(RuntimeError, proof.BLOCKED):
                proof.require_record(other, row["platform"])
            with patch.object(proof, "version", return_value="changed"):
                with self.assertRaisesRegex(RuntimeError, proof.BLOCKED):
                    proof.require_record(REF, row["platform"])
            docker.return_value = "changed"
            with self.assertRaisesRegex(RuntimeError, proof.BLOCKED):
                proof.require_record(REF, row["platform"])

    def test_failed_boundary_does_not_leave_a_pass(self):
        from unittest.mock import AsyncMock

        with (
            patch.object(proof, "docker", return_value="engine"),
            patch.object(
                proof, "execute", AsyncMock(side_effect=RuntimeError("missed"))
            ),
        ):
            path = proof.record_path(REF, "linux/amd64")
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps(proof.evidence(REF, "linux/amd64")))
            with self.assertRaisesRegex(RuntimeError, "missed"):
                asyncio.run(
                    proof.certify(
                        self.root, {"platform": "linux/amd64"}, "claude", REF, REF
                    )
                )
            self.assertFalse(path.exists())

    def test_preflight_releases_and_reports(self):
        from drydock_eval.__main__ import main

        with (
            patch.object(
                terminal, "preflight", side_effect=RuntimeError("runtime_incompatible")
            ),
            redirect_stderr(io.StringIO()) as errors,
        ):
            code = main(
                [
                    "smoke",
                    "--docker",
                    "--task",
                    "regex-log",
                    "--source",
                    str(self.root),
                    "--runtime",
                    REF,
                    "--harness",
                    "codex",
                ]
            )
            self.assertEqual(code, 3)
            self.assertIn("runtime_incompatible", errors.getvalue())
            with capacity.exclusive(2):
                pass

    def test_agent_pair(self):
        async def check(backend):
            prompts = []

            async def execute(*args, command, **kwargs):
                argv = shlex.split(command)
                if "dry-worker" in argv:
                    self.assertEqual("--worktree" in argv, backend != "codex")
                    prompts.append(json.loads(argv[2])["task"])
                    reply = json.dumps(
                        dict(status="completed", backend=backend, metadata={})
                    )
                else:
                    self.assertEqual(
                        argv[4:],
                        {
                            "claude": [
                                "claude",
                                "-p",
                                "--output-format",
                                "json",
                                "--model",
                                "fixture-model",
                            ],
                            "codex": [
                                "codex",
                                "exec",
                                "--skip-git-repo-check",
                                "--json",
                                "--model",
                                "fixture-model",
                                "-",
                            ],
                            "agy": [
                                "agy",
                                "--output-format",
                                "stream-json",
                                "--model=fixture-model",
                            ],
                        }[backend],
                    )
                    prompts.append(argv[2])
                    reply = "{}\n{}" if backend == "codex" else "{}"
                return SimpleNamespace(stdout=reply)

            for agent_cls in (NativeAgent, DryModeAgent):
                agent = agent_cls(
                    backend=backend,
                    worktree="/app",
                    logs_dir=self.root,
                    model_name="fixture-model",
                    clock=FakeClock(),
                )
                with patch.object(agent, "exec_as_agent", execute):
                    env = cast(Any, SimpleNamespace())
                    await agent.run("task", env, AgentContext())
            self.assertEqual(prompts[0], prompts[1])
            self.assertIn("/app", prompts[0])

        for backend in ("codex", "claude", "agy"):
            asyncio.run(check(backend))
