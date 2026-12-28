"""Single-attempt Harbor trials."""

import asyncio
import hashlib
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
import shutil
from contextlib import contextmanager
from uuid import uuid4

from . import store
from .capacity import docker as docker, exclusive
from .doctor import drydock_backend_entry, load_backend
from .images import (
    MOUNT,
    SANDBOX,
    prepare_terminal,
    runtime_tag,
    validate_image_ref,
    verify_task_source,
)
from .manifest import load_manifest
from .store import _ensure_private_dir

PYTHON = MOUNT + "/venv/bin/python"
BOUNDARY = MOUNT + "/measurement/boundary.py"


def marker(label: str) -> bytes:
    return hashlib.sha256(("synthetic:" + label).encode()).hexdigest().encode()


class Residue(RuntimeError):
    pass


SCAN_FAILURES = ("credential_residue", "credential_scan_failed")


def scan(stream, needle):
    patterns = (needle,) if isinstance(needle, bytes) else tuple(needle)
    overlap = max(map(len, patterns))
    tail = b""
    while block := stream.read(1024 * 1024):
        data = tail + block
        if any(token in data for token in patterns):
            raise Residue("blocked:credential_isolation")
        tail = data[-overlap:]


def scan_tree(root: Path, needle: bytes):
    for entry in root.iterdir():
        if entry.is_symlink() or needle in entry.name.encode():
            raise RuntimeError("blocked:credential_isolation")
        if entry.is_dir():
            scan_tree(entry, needle)
        elif entry.is_file():
            with entry.open("rb") as stream:
                scan(stream, needle)
        else:
            raise RuntimeError("unexpected output type")


def inspect_image(ref, platform):
    (info,) = json.loads(docker("image", "inspect", ref))
    if info["Os"] + "/" + info["Architecture"] != platform:
        raise RuntimeError("runtime_incompatible")
    return info


def resolve(ref, platform):
    info = inspect_image(ref, platform)
    if "@" in ref:
        return validate_image_ref(ref)
    repo = ref.rsplit(":", 1)[0]
    matches = [
        r
        for r in info["RepoDigests"]
        if r.removeprefix("docker.io/library/")
        .removeprefix("docker.io/")
        .startswith(repo + "@")
    ]
    if len(matches) != 1:
        raise RuntimeError("ambiguous image digest")
    pinned = validate_image_ref(matches[0])
    if inspect_image(pinned, platform)["Id"] != info["Id"]:
        raise RuntimeError("image digest mismatch")
    return pinned


def check_mount(info, task_id, runtime_ref, runtime_id):
    host = info["HostConfig"]
    if any(m["Type"] == "bind" for m in info["Mounts"]):
        raise RuntimeError("unexpected host bind mount")
    mounts = [m for m in info["Mounts"] if m["Destination"] == MOUNT]
    if len(mounts) != 1 or info["Image"] != task_id:
        raise RuntimeError("image identity mismatch")
    mount = mounts[0]
    if (
        mount["Type"] != "image"
        or mount["RW"] is not False
        or mount.get("Name") not in (runtime_ref, runtime_id, runtime_ref.split("@")[1])
    ):
        raise RuntimeError("image_mount_unsupported")
    options = (host.get("Tmpfs") or {}).get("/home/agent", "").split(",")
    if (
        "noexec" in options
        or not {"exec", "uid=21001", "gid=21001", "mode=0700"}.issubset(options)
        or host["Privileged"]
        or host["CapAdd"]
        or not host["NetworkMode"].startswith("container:")
        or host["SecurityOpt"]
        not in (["no-new-privileges:true"], ["no-new-privileges"])
    ):
        raise RuntimeError("blocked:credential_isolation")


def container(label):
    cid = docker("ps", "-q", "--no-trunc", "--filter", "label=drydock.smoke=" + label)
    if not re.fullmatch("[0-9a-f]{64}", cid):
        raise RuntimeError("missing or ambiguous agent")
    return cid


def boundary(cid, action, *args, data=b"", user="root"):
    home = "/root" if user == "root" else "/home/agent"
    refresh = action == "clean" and bool(args)
    result = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            "-u",
            user,
            "-e",
            f"HOME={home}",
            cid,
            PYTHON,
            "-I",
            BOUNDARY,
            action,
            *args,
        ],
        input=data,
        capture_output=refresh or (action == "setup" and "live" in args),
        timeout=40,
        check=True,
    )
    if refresh:
        return result.stdout


async def install(environment, identity, backend, mode):
    cid = container(identity["label"])
    (info,) = json.loads(docker("inspect", cid))
    if identity.get("live"):
        from .live import check_env

        check_env(info["Config"])
    check_mount(info, identity["task_id"], identity["runtime"], identity["runtime_id"])
    if environment.default_user != "agent" or environment.auto_mounting:
        raise RuntimeError("unexpected Harbor user")
    host = info["HostConfig"]
    services = project_containers(identity["label"])
    if len(services) != 2 or set(services) != {
        cid,
        host["NetworkMode"].split(":", 1)[1],
    }:
        raise RuntimeError("unexpected service count")
    if (
        info["Config"]["WorkingDir"] != "/app"
        or host["Memory"] != identity["memory"]
        or host["NanoCpus"] != identity["cpus"]
    ):
        raise RuntimeError("task limits changed")
    docker(
        "exec",
        "-u",
        "root",
        cid,
        "sh",
        "-ec",
        """
        groupadd -g 21001 agent
        useradd -M -u 21001 -g agent -d /home/agent -s /bin/sh agent
        chown -R agent:agent /app
        chown agent:agent /home/agent
        chmod 700 /home/agent
    """,
    )
    if identity.get("live"):
        from .live import archive

        boundary(cid, "setup", backend, mode, "live", user="agent", data=archive.get())
        return
    data = b"" if identity["wiring"] else marker(identity["label"])
    boundary(cid, "setup", backend, mode, user="agent", data=data)


def check_tools(task, platform, runtime, backend, *, live=False):
    prefix = (
        "run",
        "--rm",
        "--network=none",
        "--platform",
        platform,
        "--mount",
        f"type=image,source={runtime},target={MOUNT},readonly",
        task,
        "sh",
        "-ec",
    )

    if live:
        expected = hashlib.sha256((SANDBOX / "settings.json").read_bytes()).hexdigest()
        actual = docker(*prefix, f"sha256sum {MOUNT}/measurement/settings.json")
        if actual.split()[0] != expected:
            from .live import Blocked

            raise Blocked("parity_mismatch:config_digest")
    output = docker(
        *prefix,
        f"""export PATH={MOUNT}/bin:$PATH
dry-worker --help >/dev/null
python --version
claude --version
codex --version
agy --version
dry-worker backends --json""",
    )
    python, *rest = output.splitlines()
    versions = json.loads((SANDBOX / "versions.json").read_text())
    if python != "Python " + versions["python"]:
        raise RuntimeError("runtime_incompatible")
    entries = "\n".join(rest[3:])
    selected = None
    for cli, startup in zip(("claude", "codex", "agy"), rest[:3], strict=True):
        version = versions[cli]["version"]
        actual = re.search(r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?", startup)
        if not actual or actual[0] != version:
            raise RuntimeError("runtime_incompatible")
        entry = drydock_backend_entry(entries, cli)
        print(json.dumps(dict(cli=cli, startup=version, capability=entry)))
        if cli == backend:
            selected = (version, entry)
        if cli == backend and (
            not entry
            or entry.get("available") is not True
            or entry.get("version") != version
            or load_backend(cli).DRY_WORKTREE
            and entry.get("feature_support", {}).get("workspace_access") is not True
        ):
            raise RuntimeError("capability_unsupported")

    return selected


def timed(backend, mode, args, identity):
    if identity["proof"]:
        from .proof import probe

        probe(container(identity["label"]), backend, mode, identity["fault"])
    if identity["fault"] == "timeout":
        return ["sleep", "120"]
    if identity["fault"] == "error":
        raise RuntimeError("synthetic failure")
    fmt = load_backend(backend).NATIVE_FORMAT if mode == "native" else "json"
    return [
        "env",
        "HOME=/home/agent",
        PYTHON,
        "-I",
        MOUNT + "/measurement/measure.py",
        *(["--live", mode] if identity.get("live") else ["--fixture", fmt]),
        *args,
    ]


def preflight(row, source, runtime, cache=None):
    if row.get("peak") != 2 or type(row["peak"]) is not int:
        raise RuntimeError("unknown or unsafe peak")
    if not cache:
        if "io.containerd.snapshotter.v1" not in docker(
            "info", "--format", "{{json .DriverStatus}}"
        ):
            raise RuntimeError("image_mount_unsupported")
        docker("compose", "version")
    verify_task_source(row, source)
    subprocess.run(
        ["harbor", "lint", "--ignore", "shared-verifier", str(source)], check=True
    )
    env = tomllib.loads((source / "task.toml").read_text())["environment"]
    platform = row["platform"]
    image = env["docker_image"]
    key = (platform, image, runtime)
    if cache is None:
        return check_task_image(image, platform), resolve(runtime, platform)
    if key not in cache:
        try:
            cache[key] = check_task_image(image, platform)
        except Exception as error:
            cache[key] = error
    if isinstance(cache[key], Exception):
        raise cache[key]
    return cache[key], runtime


def check_task_image(image, platform):
    try:
        task = resolve(image, platform)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            f"Task image {image} unavailable locally. Run docker pull --platform {platform} {image}"
        ) from exc
    config = inspect_image(task, platform)["Config"]
    if config["WorkingDir"] != "/app" or config.get("User", "") not in (
        "",
        "root",
        "0",
    ):
        raise RuntimeError("unsupported task defaults")
    docker(
        "run",
        "--rm",
        "--network=none",
        "--platform",
        platform,
        task,
        "sh",
        "-ec",
        f"test ! -e {MOUNT} && test ! -L {MOUNT} && test ! -e /home/agent",
    )
    return task


def project_containers(label):
    return docker(
        "ps",
        "-aq",
        "--no-trunc",
        "--filter",
        "label=com.docker.compose.project=" + label + "__env",
    ).split()


def recover(root):
    if root.is_symlink() or not re.fullmatch("drydock-eval-[0-9a-f]{32}", root.name):
        raise RuntimeError("unsafe recovery path")
    needle = marker(root.name)
    containers = project_containers(root.name)
    for cid in containers:
        (info,) = json.loads(docker("inspect", cid))
        if info["Config"]["Labels"].get("drydock.smoke") == root.name:
            docker("stop", cid)
    try:
        scan_tree(root, needle)
    except (OSError, RuntimeError) as exc:
        if (root / "trials").is_dir():
            shutil.rmtree(root / "trials")
        raise RuntimeError("blocked:credential_isolation") from exc
    for cid in containers:
        docker("rm", "-f", cid)
    if project_containers(root.name):
        raise RuntimeError("cleanup pending")
    shutil.rmtree(root)


@contextmanager
def attempt(label, fault, outcome=None, *, live=False):
    root = store.RUN_ROOT / "trials" / label
    _ensure_private_dir(root.parent)
    root.mkdir(mode=0o700)
    trial_dir = root / "trials" / label
    failed = True
    try:
        yield root
        failed = outcome is not None and outcome.get("reward") is None
    finally:
        if project_containers(label):
            raise RuntimeError("cleanup pending")
        discard = (
            live and outcome is not None and outcome.get("reason") in SCAN_FAILURES
        )
        try:
            if not discard and trial_dir.is_dir():
                if live:
                    from .live import scan_login

                    scan_login(trial_dir)
                else:
                    scan_tree(trial_dir, marker(label))
        except Residue:
            shutil.rmtree(root)
            if fault != "host":
                raise
        except (OSError, RuntimeError) as exc:
            shutil.rmtree(root)
            raise RuntimeError("blocked:credential_isolation") from exc
        else:
            if not discard and failed and fault is None and trial_dir.is_dir():
                retained = store.RUN_ROOT / "retained-trials"
                _ensure_private_dir(retained)
                trial_dir.chmod(0o700)
                path = trial_dir.rename(retained / label)
                if outcome is not None:
                    outcome["retained_trial"] = str(path)
                print(f"retained_trial={path}", file=sys.stderr)
            shutil.rmtree(root)
            if fault == "host":
                raise RuntimeError("host negative control missed")


async def execute(
    source,
    row,
    mode,
    backend,
    task,
    runtime,
    *,
    wiring=False,
    fault=None,
    proof=False,
    live=False,
    settings=None,
    effort=None,
):
    from harbor.trial.trial import Trial
    from harbor.trial.hooks import TrialEvent
    from harbor.models.trial.config import (
        TrialConfig,
        AgentConfig,
        EnvironmentConfig,
        TaskConfig,
        VerifierConfig,
    )

    if live:
        from .proof import require_record

        require_record(runtime, row["platform"])
        if (
            not settings
            or backend not in ("claude", "codex", "agy")
            or wiring
            or proof
            or fault
        ):
            raise RuntimeError("Live transport requires checked settings")
        if settings["effort"] != (effort or "default"):
            raise RuntimeError("parity_mismatch:effort")
        hosts = settings["allowed_hosts"]
        model = settings["model"]
    else:
        hosts = [] if wiring else ["example.com"]
        model = "fixture-model"
    label = "drydock-eval-" + uuid4().hex
    needle = marker(label)
    cls = {"dry": "DryModeAgent", "native": "NativeAgent"}[mode]
    outcome = {}
    with attempt(
        label, fault if proof else None, None if proof else outcome, live=live
    ) as root:
        dest = root / row["task"].replace("/", "-").lower()
        prepared = prepare_terminal(row, source, dest, task, label, wiring, hosts)
        identity = dict(
            label=label,
            live=live,
            effort=effort if live else None,
            runtime=runtime,
            wiring=wiring,
            fault=fault,
            proof=proof,
            runtime_id=inspect_image(runtime, prepared.platform)["Id"],
            task_id=inspect_image(task, prepared.platform)["Id"],
            memory=prepared.environment["memory_mb"] * 1024**2,
            cpus=int(prepared.environment["cpus"] * 1e9),
        )
        config = TrialConfig(
            task=TaskConfig(path=prepared.path),
            trials_dir=root / "trials",
            trial_name=label,
            environment=EnvironmentConfig(
                delete=True,
                mounts=[
                    {
                        "type": "image",
                        "source": runtime,
                        "target": MOUNT,
                        "read_only": True,
                    }
                ],
            ),
            verifier=VerifierConfig(
                include_logs=["reward.txt", "reward.json", "ctrf.json"]
            ),
            agent=AgentConfig(
                exclude_logs=["*"],
                import_path=f"drydock_eval.agent:{cls}",
                model_name=model,
                extra_allowed_hosts=hosts,
                override_timeout_sec=1 if fault == "timeout" else None,
                kwargs=dict(
                    backend=backend, worktree=prepared.workdir, sandbox_digest=identity
                ),
            ),
        )
        trial = await Trial.create(config)
        policy = trial.task.config.agent
        if (
            policy.user != "agent"
            or policy.network_mode != ("no-network" if wiring else "allowlist")
            or (policy.allowed_hosts or []) != config.agent.extra_allowed_hosts
        ):
            raise RuntimeError("blocked:credential_isolation")
        cid = None

        async def agent_end(event):
            nonlocal cid
            current = getattr(trial.agent, "cleaned_container", None)
            if live and getattr(trial.agent, "cleanup_failed", False):
                outcome["reason"] = "credential_scan_failed"
                raise RuntimeError("credential_scan_failed")
            if not current:
                if live:
                    outcome["reason"] = "credential_scan_failed"
                    raise RuntimeError("credential_scan_failed")
                return
            if live:
                from .live import needles
                from .proof import scan_docker

                try:
                    for command in ("logs", "export"):
                        scan_docker(needles.get(), command, current)
                except Exception as error:
                    reason = (
                        "credential_residue"
                        if isinstance(error, Residue)
                        else "credential_scan_failed"
                    )
                    outcome.update(getattr(trial.agent, "live_metadata", {}))
                    outcome.update(reason=reason, container_id=current)
                    raise RuntimeError(reason) from None
            if proof:
                from .proof import scan_container

                scan_container(current, needle, fault, task, runtime)
            cid = current

        async def verify(event):
            if not cid:
                raise RuntimeError("blocked:credential_isolation")

        trial.add_hook(TrialEvent.AGENT_END, agent_end)
        trial.add_hook(TrialEvent.VERIFICATION_START, verify)
        try:
            result = await trial.run()
        except Exception:
            if outcome.get("reason") in SCAN_FAILURES:
                return outcome
            raise
        except asyncio.CancelledError as exc:
            if (
                proof
                and cid
                and fault == "cancel"
                and str(exc) == "boundary cancellation"
            ):
                return dict(container_id=cid, fault=fault)
            raise
        finally:
            verify_task_source(row, source)
            if docker("ps", "-aq", "--filter", "label=drydock.smoke=" + label):
                raise RuntimeError("cleanup pending")
        if outcome.get("reason") in SCAN_FAILURES:
            return outcome
        if proof and fault == "cancel":
            raise RuntimeError("expected cancellation not observed")
        if proof and cid and fault in ("error", "timeout"):
            failure = result.exception_info
            if failure and (
                (fault == "timeout" and failure.exception_type == "AgentTimeoutError")
                or (
                    fault == "error"
                    and "synthetic failure" in failure.exception_message
                )
            ):
                return dict(container_id=cid, fault=fault)
            raise RuntimeError("expected fault not observed")
        if live:
            if (
                result.exception_info
                and "container_credential_variable"
                in result.exception_info.exception_message
            ):
                from .live import Blocked

                raise Blocked("container_credential_variable")
            meta = getattr(trial.agent, "live_metadata", {})
            rewards = result.verifier_result.rewards if result.verifier_result else None
            reward = (rewards or {}).get("reward")
            reason = meta.get("reason")
            if reason not in ("login_unavailable", "rate_limited"):
                if result.exception_info:
                    kind = result.exception_info.exception_type
                    reason = (
                        "timeout"
                        if kind == "AgentTimeoutError"
                        else f"execution_failed:{kind}"
                    )
                elif not cid or not meta:
                    reason = reason or "execution_failed:MissingAgentResult"
                elif reward is None:
                    reason = "missing_reward"
            outcome.update(
                meta, container_id=cid, reward=None if reason else reward, reason=reason
            )
            return outcome
        if result.exception_info:
            failure = result.exception_info
            reason = failure.exception_message.partition("\nstdout:")[0].partition(
                "\nstderr:"
            )[0]
            raise RuntimeError(f"{failure.exception_type}: {reason}")
        agent = result.agent_result
        if (
            not cid
            or not agent
            or not result.verifier_result
            or not result.verifier_result.rewards
        ):
            raise RuntimeError("missing_result")
        if proof and fault == "host":
            (config.trials_dir / label / "negative-control").write_bytes(needle)
        meta = agent.metadata or {}
        outcome.update(
            container_id=cid,
            elapsed_ns=meta["elapsed_ns"],
            task=prepared.digest,
            image=task,
            runtime=runtime,
            rw=False,
            mode=mode,
            reward=result.verifier_result.rewards["reward"],
            input=agent.n_input_tokens,
            cached=agent.n_cache_tokens,
            output=agent.n_output_tokens,
        )
    if wiring and outcome["reward"] != 1:
        raise RuntimeError("wiring failed")
    return outcome


async def smoke(
    source: Path,
    task: str,
    backend: str,
    runtime: str | None,
    *,
    wiring=False,
    fault=None,
    prove=False,
):
    (row,) = [r for r in load_manifest()["tasks"] if r["task"] == task]
    runtime = runtime or runtime_tag(row["platform"])
    with exclusive(row["peak"]):
        try:
            images = preflight(row, source, runtime)
            check_tools(images[0], row["platform"], images[1], backend)
        except Exception as exc:
            # Exit the lease normally when no trial was dispatched.
            failure = exc
        else:
            if prove:
                from .proof import certify

                return await certify(source, row, backend, *images)
            modes = ("native", "dry") if row["ordinal"] % 2 else ("dry", "native")
            pair = [
                await execute(
                    source, row, mode, backend, *images, wiring=wiring, fault=fault
                )
                for mode in modes
            ]
            if pair[0]["container_id"] == pair[1]["container_id"]:
                raise RuntimeError("container reused")
            return pair
    raise failure
