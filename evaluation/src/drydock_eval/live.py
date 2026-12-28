"""Sequential live trials. No credential data in Harbor configuration."""

import asyncio
import io
import json
import os
import re
import signal
import sys
import tarfile
import tempfile
from pathlib import Path
from contextvars import ContextVar
from importlib.metadata import version
from time import monotonic_ns

from . import capacity, proof, terminal
from .doctor import load_backend
from .campaign import stamp
from .images import SANDBOX, runtime_tag
from .login import _login_dir, PORTABLE
from .manifest import MANIFEST_SHA256
from .measure import TrialResult, Usage, compute_fingerprint
from .report import render_campaign_report
from .scheduler import trial_key
from .store import RETRYABLE, RUN_ROOT, StoreError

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


def preflight(args, manifest, selected, rows):
    errors = []
    try:
        folder = _login_dir(True, args.harness)
        if not folder:
            raise Blocked(f"Run init --harness {args.harness} first")
        if args.harness in PORTABLE:
            login_paths(folder, args.harness)
        else:
            credential = folder / credential_name(args.harness)
            if credential.is_symlink() or not credential.is_file():
                raise Blocked(f"Run init --harness {args.harness} first")
    except (Blocked, OSError) as error:
        errors.append(str(error))

    runtimes = {}
    images = {}
    configs = {}
    prepared = {}
    for trial in selected[::2]:
        row = rows[trial.suite, trial.task]
        platform = row["platform"]
        source = args.source or (
            RUN_ROOT
            / "sources"
            / manifest["suites"][trial.suite]["path"]
            / trial.task.replace("/", "-").lower()
        )
        if platform not in runtimes:
            runtimes[platform] = None
            try:
                runtime = terminal.resolve(
                    args.runtime or runtime_tag(platform), platform
                )
                runtimes[platform] = runtime
                proof.require_record(runtime, platform)
            except Exception as error:
                errors.append(f"{platform}: {proof.BLOCKED} {error}")
        runtime = runtimes[platform]
        try:
            task, _ = terminal.preflight(row, source, runtime, images)
            if not runtime:
                continue
            key = (task, runtime, platform)
            if key not in configs:
                configs[key] = None
                version, entry = terminal.check_tools(
                    task, platform, runtime, args.harness, live=True
                )
                check_env(terminal.inspect_image(task, platform)["Config"])
                configs[key] = parity(
                    args.model, version, entry["version"], args.effort, args.harness
                )
            config = configs[key]
            if config is None:
                continue
            identity = dict(
                task_digest=row["revision"],
                image_digest=task,
                runtime_digest=runtime,
                **config,
            )
            pair = dict(
                schema_version=1,
                campaign=args.campaign,
                pair_id=trial.pair_id,
                suite=trial.suite,
                task_id=trial.task,
                ordinal=trial.ordinal,
                harness=args.harness,
                fingerprint=compute_fingerprint(identity),
                **identity,
            )
            prepared[trial.pair_id] = (row, source, config, identity, pair)
        except Exception as error:
            errors.append(f"{trial.task}: preflight_failed: {error}")
    return prepared, errors


async def run_live(args, store, manifest, selected, rows):
    if (
        not args.harness
        or args.all_selected == bool(args.task)
        or (args.source and not args.task)
        or args.rerun
        or args.mode
        or args.slots not in (None, 1)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]*", args.model)
    ):
        raise StoreError("Specify one task pair or --all-selected")
    plan = dict(
        schema_version=1,
        campaign=args.campaign,
        slots=1,
        run_kind="live",
        manifest=manifest,
        manifest_sha256=MANIFEST_SHA256,
        selection=[trial_key(t) for t in selected],
        harness=args.harness,
        model=args.model,
        effort=args.effort,
        evaluation_version=version("drydock-evaluation"),
    )
    with store.write_lock():
        if store.exists() != args.resume:
            raise StoreError("Use --resume only for an existing campaign")
        prev = store.load_snapshot() if args.resume else None
        if prev and any(prev.plan.get(k) != v for k, v in plan.items()):
            raise StoreError("Campaign configuration changed")
        states = plan["states"] = prev.plan["states"] if prev else {}
        latest = {}
        if prev:
            for result in prev.results:
                latest[trial_key(result)] = result
            for key, state in states.items():
                if state in ("dispatching", "running"):
                    result = latest.get(key)
                    states[key] = (
                        result.outcome
                        if result and result.attempt == prev.plan.get("attempt", 1)
                        else "unknown"
                    )
                elif key not in latest and state not in (
                    "pending",
                    "blocked",
                    "deferred",
                ):
                    states[key] = "unknown"
            store.save_plan(plan)
            store.write_report(render_campaign_report(store.load_snapshot()))

        def blocked(reason):
            print(reason)
            plan["blocked_reason"] = reason
            for trial in selected:
                states.setdefault(trial_key(trial), "blocked")
            store.save_plan(plan)
            store.write_report(render_campaign_report(store.load_snapshot()))
            return 3

        try:
            peak = max(rows[t.suite, t.task]["peak"] for t in selected)
            with capacity.shared(peak, args.harness):
                prepared, errors = preflight(args, manifest, selected, rows)
                for pair_id, (*_, pair) in prepared.items():
                    if prev and pair_id in prev.pairs and prev.pairs[pair_id] != pair:
                        errors.append(
                            f"{pair_id}: image, Runtime or CLI configuration changed"
                        )
                if errors:
                    return blocked("\n".join(errors))
                store.save_plan(plan)
                for pair_id, (*_, pair) in prepared.items():
                    store.save_pair(pair_id, pair)
                loop = asyncio.get_running_loop()
                prior = signal.getsignal(signal.SIGINT)
                stop = asyncio.Event()

                def restore():
                    loop.remove_signal_handler(signal.SIGINT)
                    signal.signal(signal.SIGINT, prior)

                def interrupt():
                    stop.set()
                    restore()

                loop.add_signal_handler(signal.SIGINT, interrupt)
                try:
                    with needles.set(set()):
                        return await dispatch(
                            args, store, selected, plan, prepared, latest, stop
                        )
                except Blocked as error:
                    return blocked(str(error))
                finally:
                    restore()
        except RuntimeError as error:
            if str(error) in (
                proof.BLOCKED,
                "cleanup pending",
                "Capacity unavailable or cleanup pending",
            ):
                return blocked(str(error))
            raise


async def dispatch(args, store, selected, plan, prepared, latest, stop):
    code = 0
    containers = set()
    order = max((r.order for r in latest.values()), default=0)
    for trial in selected:
        key = trial_key(trial)
        previous = latest.get(key)
        if plan["states"].get(key) == "unknown":
            continue
        if previous and previous.reason_code not in RETRYABLE:
            continue
        if stop.is_set():
            return 130
        row, source, config, identity, pair = prepared[trial.pair_id]
        task = identity["image_digest"]
        runtime = identity["runtime_digest"]
        fp = pair["fingerprint"]
        attempt = previous.attempt + 1 if previous else 1
        order += 1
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
        plan["attempt"] = attempt
        plan["states"][key] = "dispatching"
        store.save_plan(plan)
        overlaps = capacity.neighbours(args.harness)
        start = stamp()
        before = monotonic_ns()
        try:
            with archive.set(payload):
                data = await terminal.execute(
                    source,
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
            plan["states"][key] = "unknown"
            raise
        except Exception as error:
            reason = f"execution_failed:{type(error).__name__}"
            if isinstance(error, terminal.Residue):
                reason = "credential_residue"
            elif str(error) == proof.BLOCKED:
                reason = "credential_scan_failed"
            elif str(error) == "cleanup pending":
                reason = "cleanup_pending"
            data = dict(reason=reason)
        overlaps |= capacity.neighbours(args.harness)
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
        retained = data.get("retained_trial")
        raw_usage = data.get("usage")
        reason = data.get("reason") or ("missing_reward" if reward is None else None)
        if reason == "rate_limited":
            outcome = "rate_limited"
        elif reason in (
            "login_unavailable",
            "cleanup_pending",
            *terminal.SCAN_FAILURES,
        ):
            outcome = "infra_error"
        elif reason:
            outcome = "timeout" if reason == "timeout" else "failed_execution"
        else:
            outcome = "passed" if reward == 1 else "failed_verification"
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
                attempt=attempt,
                run_kind="live",
                fingerprint=fp,
                order=order,
                overlaps=sorted(overlaps),
                elapsed_ns=elapsed,
                outcome=outcome,
                verified=outcome == "passed",
                reward=reward,
                usage=usage,
                model=args.model,
                effort=config["effort"],
                reason_code=reason,
                cleaned=reason != "cleanup_pending",
                configured=identity,
                observed={
                    "runtime_digest": runtime,
                    "task_digest": row["revision"],
                    "model": data.get("reported_model"),
                    "permission_denials": data.get("permission_denials"),
                    "error_kind": data.get("error_kind"),
                    "retained_trial": Path(retained).name if retained else None,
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
        store.save_plan(plan)
        store.write_report(render_campaign_report(store.load_snapshot()))
        scan_login(store.campaign_dir)
        if reason == "cleanup_pending":
            raise RuntimeError("cleanup pending")
        # Process SIGINT queued while the report was written before sending again.
        await asyncio.sleep(0)
        if stop.is_set():
            return 130
        if reason in RETRYABLE or reason in terminal.SCAN_FAILURES:
            break
    print(store.report_path)
    return code
