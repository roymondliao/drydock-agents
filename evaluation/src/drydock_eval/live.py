"""Single sequential live pair. No credential data in Harbor configuration."""

import io
import json
import os
import re
import sys
import tarfile
import tempfile
from pathlib import Path
from contextvars import ContextVar
from time import monotonic_ns

from . import proof, terminal
from .doctor import load_backend
from .campaign import stamp
from .images import SANDBOX
from .login import _login_dir, PORTABLE
from .manifest import MANIFEST_SHA256
from .measure import TrialResult, Usage, compute_fingerprint
from .report import render_campaign_report
from .scheduler import trial_key
from .store import StoreError

archive = ContextVar("login_archive")
needles = ContextVar("login_secrets")


class Blocked(RuntimeError):
    pass


def collect_secrets(secrets, data, name):
    # Tiny noncredential files (e.g. empty JSON) also occur in Harbor logs.
    if len(data) >= 8 or (data and name == ".credentials.json"):
        secrets.add(data)
    # Include individual OAuth values, even in reformatted JSON.
    secrets.update(
        re.findall(rb'(?i)"[^"]*(?:token|secret|key)"\s*:\s*"([^"]+)"', data)
    )
    secrets.update(re.findall(rb"sk-ant-[A-Za-z0-9_-]+", data))

    # Also match the decoded form of JSON-escaped credentials in logs or files.
    def collect_fields(fields):
        for key, value in fields.items():
            if (
                isinstance(value, str)
                and value
                and key.lower().endswith(("token", "secret", "key"))
            ):
                secrets.add(value.encode("utf-8", errors="surrogatepass"))
        return fields

    if name in (".credentials.json", "auth.json", "antigravity-oauth-token-unified"):
        try:
            json.loads(data, object_hook=collect_fields)
        except ValueError, RecursionError:
            pass


def credential_name(harness):
    return PORTABLE[harness][1][-1] if harness in PORTABLE else ".credentials.json"


def sent_credentials(harness="claude"):
    with tarfile.open(fileobj=io.BytesIO(archive.get()), mode="r:") as tar:
        stream = tar.extractfile(credential_name(harness))
        if stream is None:
            raise ValueError
        with stream:
            return stream.read()


TOKEN_FIELDS = {
    "claude": ("claudeAiOauth", "accessToken", "refreshToken"),
    "codex": ("tokens", "id_token", "access_token", "refresh_token"),
    "agy": ("token", "access_token", "refresh_token"),
}


def require_tokens(data, harness):
    group, *names = TOKEN_FIELDS[harness]
    tokens = json.loads(data)[group]
    if any(not isinstance(tokens[n], str) or not tokens[n].strip() for n in names):
        raise ValueError("unreadable login")


def save_login(data, harness="claude"):
    name = credential_name(harness)
    collect_secrets(needles.get(), data, name)
    try:
        sent = sent_credentials(harness)
        if data == sent:
            return
        old, new = json.loads(sent), json.loads(data)
        backend = load_backend(harness)
        if (
            not isinstance(old, dict)
            or not isinstance(new, dict)
            or (old.keys() ^ new.keys()) - getattr(backend, "OPTIONAL_FIELDS", set())
        ):
            raise ValueError
        if not backend.valid_refresh(old, new):
            raise ValueError
        folder = _login_dir(True, harness)
        if folder is None:
            raise ValueError
        target = folder / name
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as temp:
            try:
                os.fchmod(temp.fileno(), 0o600)
                temp.write(data)
                temp.flush()
                os.fsync(temp.fileno())
                if (
                    target.is_symlink()
                    or not target.is_file()
                    or target.read_bytes() != sent
                ):
                    raise ValueError
                os.replace(temp.name, target)
            finally:
                Path(temp.name).unlink(missing_ok=True)
    except Exception:
        # Credential errors must never expose content or affect the trial.
        print("login_not_saved", file=sys.stderr)


def login_paths(folder, harness):
    paths = [folder / name for name in PORTABLE[harness][1]]
    if any(p.is_symlink() or not p.is_file() for p in paths):
        raise Blocked(f"Run init --harness {harness} first")
    return paths


def pack(folder, harness="claude"):
    stream = io.BytesIO()
    secrets = set()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for path in (
            login_paths(folder, harness) if harness in PORTABLE else folder.rglob("*")
        ):
            info = tar.gettarinfo(str(path), str(path.relative_to(folder)))
            if info.isdir():
                tar.addfile(info)
            elif info.isreg():
                data = path.read_bytes()
                tar.addfile(info, io.BytesIO(data))
                collect_secrets(secrets, data, path.name)
            else:
                raise Blocked("unsafe_login_member")
    if not secrets:
        raise Blocked("empty_login")
    return stream.getvalue(), secrets


def scan_login(root):
    for secret in needles.get():
        terminal.scan_tree(root, secret)


def check_env(config):
    for item in config["Env"]:
        name = item.partition("=")[0].upper()
        if name.endswith(("_API_KEY", "_TOKEN")) or name in ("API_KEY", "TOKEN"):
            raise Blocked("container_credential_variable")


def settings(mode, model, version, effort=None, harness="claude"):
    from .agent import dry_argv

    backend = load_backend(harness)
    argv = (
        backend.native_argv(model, effort)
        if mode == "native"
        else dry_argv(harness, "/app", model, effort)
    )
    template = json.loads((SANDBOX / "settings.json").read_bytes())[harness]
    permissions = backend.permissions(template)

    def option(name, default):
        if name in argv:
            return argv[argv.index(name) + 1]
        for arg in argv:
            if arg.startswith(name + "="):
                return arg.split("=", 1)[1]
            if name == "--effort" and arg.startswith("model_reasoning_effort="):
                return json.loads(arg.split("=", 1)[1])
        return default

    return dict(
        model=option("--model", None),
        effort=option("--effort", "default"),
        permissions=option("--permission-mode", permissions),
        config_digest=compute_fingerprint(template),
        cli_version=version,
        allowed_hosts=list(backend.HOSTS[version]),
    )


def parity(model, native_version, dry_version, effort=None, harness="claude"):
    native = settings("native", model, native_version, effort, harness)
    dry = settings("dry", model, dry_version, effort, harness)
    if native["model"] != model or native["effort"] != (effort or "default"):
        raise Blocked("parity_mismatch:requested_settings")
    for field in native:
        if native[field] != dry.get(field):
            raise Blocked("parity_mismatch:" + field)
    return dict(native, dry_permission_flags=load_backend(harness).DRY_FLAGS)


def offline_checks():
    version = json.loads((SANDBOX / "versions.json").read_bytes())["claude"]["version"]
    try:
        parity("runtime", version, version)
        status = "matched"
    except Blocked, KeyError, ValueError, OSError:
        status = "unverified"
    return dict(
        login_directory="safe" if _login_dir(True) else "missing_or_unsafe",
        settings_parity=status,
        checked_at_run_time=[
            "boundary_record",
            "container_environment",
            "model",
            "effort",
            "permissions",
            "allowed_hosts",
            "cli_version",
            "capabilities",
        ],
    )


async def run_pair(args, store, manifest, selected, rows):
    if (
        args.harness not in ("claude", "codex", "agy")
        or args.task != "polyglot-c-py"
        or manifest["suites"][args.suite]["acquisition"] != "registry"
        or (
            args.all_selected
            or args.resume
            or args.rerun
            or args.mode
            or args.slots not in (None, 1)
            or not args.source
            or not args.model
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]*", args.model)
        )
    ):
        raise StoreError("Specify one polyglot-c-py pair, --source and --model")
    row = rows[args.suite, args.task]
    platform = row["platform"]
    states = {}
    plan = dict(
        schema_version=1,
        campaign=args.campaign,
        slots=1,
        run_kind="live",
        manifest=manifest,
        manifest_sha256=MANIFEST_SHA256,
        states=states,
    )

    def blocked(reason):
        print(reason)
        plan["blocked_reason"] = reason
        for trial in selected:
            states.setdefault(trial_key(trial), "blocked")
        store.save_plan(plan)
        store.write_report(render_campaign_report(store.load_snapshot()))
        return 3

    with store.write_lock():
        if store.exists():
            raise StoreError("Campaign already exists")
        # Cheap local prerequisite before even resolving a Docker tag.
        folder = _login_dir(True, args.harness)
        if not folder:
            return blocked(f"Run init --harness {args.harness} first")
        try:
            if args.harness in PORTABLE:
                login_paths(folder, args.harness)
        except Blocked as error:
            return blocked(str(error))
        try:
            runtime = terminal.resolve(args.runtime, platform)
            proof.require_record(runtime, platform)
        except Exception:
            return blocked(proof.BLOCKED)
        folder = _login_dir(True, args.harness)
        if not folder:
            return blocked(f"Run init --harness {args.harness} first")
        try:
            with terminal.exclusive(row["peak"]):
                try:
                    task, runtime = terminal.preflight(row, args.source, runtime)
                    version, entry = terminal.check_tools(
                        task, platform, runtime, args.harness, live=True
                    )
                    check_env(terminal.inspect_image(task, platform)["Config"])
                    config = parity(
                        args.model, version, entry["version"], args.effort, args.harness
                    )
                except Exception as error:
                    return blocked(f"preflight_failed: {error}")
                with needles.set(set()):
                    try:
                        return await dispatch(
                            args, store, selected, row, plan, task, runtime, config
                        )
                    except Blocked as error:
                        return blocked(str(error))
        except RuntimeError as error:
            if str(error) in (
                proof.BLOCKED,
                "cleanup pending",
                "Capacity unavailable or cleanup pending",
            ):
                return blocked(str(error))
            raise


async def dispatch(args, store, selected, row, plan, task, runtime, config):
    first = selected[0]
    identity = dict(
        task_digest=row["revision"], image_digest=task, runtime_digest=runtime, **config
    )
    fp = compute_fingerprint(identity)
    store.save_plan(plan)
    store.save_pair(
        first.pair_id,
        dict(
            schema_version=1,
            campaign=args.campaign,
            pair_id=first.pair_id,
            suite=first.suite,
            task_id=first.task,
            ordinal=first.ordinal,
            harness=args.harness,
            fingerprint=fp,
            **identity,
        ),
    )
    code = 0
    containers = set()
    for order, trial in enumerate(selected, 1):
        try:
            folder = _login_dir(True, args.harness)
            if folder is None:
                raise Blocked("login_pack_failed")
            payload, secrets = pack(folder, args.harness)
            needles.get().update(secrets)
        except Blocked:
            raise
        except Exception:
            raise Blocked("login_pack_failed") from None
        key = trial_key(trial)
        plan["states"][key] = "dispatching"
        store.save_plan(plan)
        start = stamp()
        before = monotonic_ns()
        try:
            with archive.set(payload):
                data = await terminal.execute(
                    args.source,
                    row,
                    trial.mode,
                    args.harness,
                    task,
                    runtime,
                    live=True,
                    settings=config,
                    effort=args.effort,
                )
        except Blocked:
            del plan["states"][key]
            raise
        except Exception as error:
            if str(error) in ("cleanup pending", proof.BLOCKED):
                del plan["states"][key]
                raise
            data = dict(
                reason="login_unavailable"
                if "login" in str(error).lower()
                else f"execution_failed:{type(error).__name__}"
            )
        cid = data.get("container_id")
        if cid and cid in containers:
            raise Blocked("container_reused")
        containers.add(cid)
        raw_reward = data.get("reward")
        reward = (
            float(raw_reward)
            if isinstance(raw_reward, (int, float)) and not isinstance(raw_reward, bool)
            else None
        )
        elapsed = data.get("elapsed_ns")
        if type(elapsed) is not int or elapsed < 0:
            elapsed = monotonic_ns() - before
        exit_code = data.get("exit_code")
        raw_usage = data.get("usage")
        reason = data.get("reason") or ("missing_reward" if reward is None else None)
        outcome = (
            "timeout"
            if reason == "timeout"
            else "failed_execution"
            if reason
            else "passed"
            if reward == 1
            else "failed_verification"
        )
        if reason:
            code = 3
        usage = (
            Usage.from_dict(raw_usage)
            if isinstance(raw_usage, dict) and raw_usage
            else Usage(None, None, None, None, "unknown", args.harness, "not_completed")
        )
        store.save_result(
            TrialResult(
                campaign=args.campaign,
                pair_id=trial.pair_id,
                suite=trial.suite,
                task_id=trial.task,
                ordinal=trial.ordinal,
                harness=args.harness,
                mode=trial.mode,
                attempt=1,
                run_kind="live",
                fingerprint=fp,
                order=order,
                elapsed_ns=elapsed,
                outcome=outcome,
                verified=outcome == "passed",
                reward=reward,
                usage=usage,
                model=args.model,
                effort=config["effort"],
                reason_code=reason,
                cleaned=True,
                configured=identity,
                observed={
                    "runtime_digest": runtime,
                    "task_digest": row["revision"],
                    "model": data.get("reported_model"),
                    "permission_denials": data.get("permission_denials"),
                    "error_kind": data.get("error_kind"),
                },
                started_at=start,
                ended_at=stamp(),
                image_digest=task,
                container_id=data.get("container_id") or "unknown",
                stage="execute" if reason else "verify",
                exit_code=exit_code if type(exit_code) is int else None,
                versions={"cli": config["cli_version"]},
            )
        )
        plan["states"][key] = outcome
        if reason in terminal.SCAN_FAILURES:
            for pending in selected:
                plan["states"].setdefault(trial_key(pending), "blocked")
        store.save_plan(plan)
        store.write_report(render_campaign_report(store.load_snapshot()))
        if reason in terminal.SCAN_FAILURES:
            break
    scan_login(store.campaign_dir)
    print(store.report_path)
    return code
