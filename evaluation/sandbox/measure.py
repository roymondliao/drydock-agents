"""Time the CLI command inside the sandbox."""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

MODEL_PATTERNS = {
    "claude": r"claude-[a-zA-Z0-9.-]{1,100}",
    "codex": r"(?:gpt-|o[1-9]|codex-)[a-zA-Z0-9.-]{1,100}",
    "agy": r"(?:gemini-|claude-|gpt-)[a-zA-Z0-9._-]{1,100}",
}


def obj(value):
    return value if isinstance(value, dict) else {}


LOGIN = {
    "claude": (
        r"\bAPI Error:\s*401\b|\bauthentication_error\b|\bnot logged in\b"
        r"|please run /login|\bfailed to authenticate\b"
    ),
    "codex": (
        r"\b401 Unauthorized\b|\bnot signed in\b|\bcodex login\b"
        r"|\bno codex credentials were found\b"
    ),
    "agy": r"\bauthentication required\b|\bauthentication failed\b|\bnot authenticated\b",
}


def classify(backend, errors, stderr, auth):
    text = (
        json.dumps(errors, ensure_ascii=False) + "\n" + stderr.decode(errors="replace")
    )
    if re.search(
        r"hit your [^\n]*?limit|usage limit reached|individual quota reached"
        r"|(?:error|status|code|http)\W{0,3}429\b|\b429 too many"
        r"|quota limit reached|rate[ _-]?limit|RESOURCE_EXHAUSTED",
        text,
        re.I,
    ):
        return "rate_limited"
    if auth or re.search(LOGIN[backend], text, re.I):
        return "login_unavailable"
    return "command_failed"


def parse_live(stdout, backend, dry, errors):
    denials = None
    model = None
    kind = None
    if dry or backend == "claude":
        raw = obj(json.loads(stdout))
        if dry:
            errors.append(obj(raw.get("error")))
            meta = obj(raw.get("metadata"))
            usage = obj(meta.get("usage")).get(
                "round" if backend == "claude" else "session"
            )
            model = meta.get("model")
            warnings = raw.get("warnings")
            if isinstance(warnings, list):
                denials = sum(
                    obj(w).get("code") == "tool_permission_denied" for w in warnings
                )
            failed = raw.get("status") != "completed" or raw.get("backend") != backend
            kind = obj(raw.get("error")).get("code")
        else:
            errors.append(raw.get("errors"))
            if raw.get("is_error"):
                errors.append(raw.get("result"))
            models = obj(raw.get("modelUsage"))
            model = next(iter(models)) if len(models) == 1 else None
            denied = raw.get("permission_denials")
            if isinstance(denied, list):
                denials = len(denied)
            failed = not raw or raw.get("is_error")
            kind = raw.get("subtype")
            usage = raw.get("usage")
    else:
        events = [obj(json.loads(line)) for line in stdout.splitlines() if line.strip()]
        if backend == "codex":
            for event in events:
                if event.get("type") == "turn.failed":
                    errors.append(obj(event.get("error")).get("message"))
                elif event.get("type") == "error":
                    errors.append(event.get("message"))
            completed = [e for e in events if e.get("type") == "turn.completed"]
            turn_failed = any(e.get("type") == "turn.failed" for e in events)
            failed = not completed or turn_failed
            last = completed[-1] if completed else {}
            usage = last.get("usage")
            model = last.get("model")
            if failed:
                kind = "turn.failed" if turn_failed else "missing_completion"
        else:
            results = [
                obj(e.get("result")) for e in events if e.get("event") == "result"
            ]
            errors.extend(r.get("error") for r in results)
            last = results[0] if len(results) == 1 else {}
            failed = last.get("status") != "SUCCESS"
            kind = "result_error" if failed else None
            model = last.get("model")
            usage = last.get("usage")
            denied = last.get("denied_actions")
            steps = [
                obj(e.get("step_update"))
                for e in events
                if e.get("event") == "step_update"
            ]
            count = 0
            for step in steps:
                message = obj(obj(step.get("tool_info")).get("error")).get("message")
                if (
                    step.get("state") == "ERROR"
                    and isinstance(message, str)
                    and message.strip().startswith("permission check failed for")
                ):
                    count += 1
            if results:
                denials = count or (len(denied) if isinstance(denied, list) else 0)
    if not isinstance(model, str) or not re.fullmatch(MODEL_PATTERNS[backend], model):
        model = None
    if not isinstance(kind, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", kind):
        kind = None
    return failed, model, kind, obj(usage), denials


payload = sys.stdin.buffer.read()
args = sys.argv[1:]
fmt = "json"
live = args[0] == "--live"
fixture = args[0] == "--fixture"
if live:
    mode = args[1]
    args = args[2:]
    os.environ.clear()
    os.environ.update(
        HOME="/home/agent", PATH="/opt/drydock-eval/bin:/usr/local/bin:/usr/bin:/bin"
    )
    dry = mode != "native"
    backend = (
        args[args.index("--backend") + 1]
        if dry and "--backend" in args
        else "claude"
        if dry
        else args[0]
    )
    ca = next(
        Path("/opt/drydock-eval/venv/lib").glob(
            "python3*/site-packages/certifi/cacert.pem"
        ),
        None,
    )
    if ca:
        os.environ["SSL_CERT_FILE"] = str(ca)
    if not dry and backend == "agy":
        args[1:1] = ["--input-format", "stream-json"]
        payload = (
            json.dumps({"event": "user", "message": {"content": payload.decode()}})
            + "\n"
        ).encode()
    if not dry and backend == "codex":
        os.environ["CODEX_HOME"] = "/home/agent/.codex"
    if not dry and backend == "claude":
        os.environ["CLAUDE_CONFIG_DIR"] = "/home/agent/.claude"
if fixture:
    fmt = args[1]
    args = args[2:]
    os.environ["PATH"] = "/home/agent/fixture-bin:/usr/bin:/bin"
    if args[0] == "dry-worker":
        args[0] = "/opt/drydock-eval/bin/dry-worker"
    else:
        args[0] = "/home/agent/fixture-bin/" + args[0]
start = time.monotonic_ns()
result = subprocess.run(
    args,
    input=payload,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE if live else subprocess.DEVNULL,
)
elapsed = time.monotonic_ns() - start
if live:
    errors = []
    # Keep free-form replies and diagnostics inside the sandbox.
    try:
        failed, model, error_kind, usage, denials = parse_live(
            result.stdout, backend, dry, errors
        )
    except ValueError, RecursionError:
        failed, model, error_kind, usage, denials = (
            True,
            None,
            "invalid_output",
            {},
            None,
        )
    failed = failed or result.returncode
    reason = None
    if failed:
        reason = classify(
            backend,
            errors,
            result.stderr,
            dry and error_kind == "authentication_failed",
        )
    counts = {k: v for k, v in usage.items() if type(v) is int}
    keys = (
        "input_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "cached_input_tokens",
        "thinking_tokens",
        "cache_read_tokens",
        "output_tokens",
    )
    print(
        json.dumps(
            dict(
                elapsed_ns=elapsed,
                reason=reason,
                permission_denials=denials,
                exit_code=result.returncode,
                error_kind=error_kind,
                reported_model=model,
                usage={k: counts[k] for k in keys if k in counts},
            )
        )
    )
    raise SystemExit()
if result.returncode:
    raise SystemExit(result.returncode)
print(
    json.dumps(
        {
            "reply": json.loads(
                result.stdout.splitlines()[-1] if fmt == "jsonl" else result.stdout
            ),
            "elapsed_ns": elapsed,
            **(
                {}
                if fixture
                else {"container_id": Path("/etc/hostname").read_text().strip()}
            ),
        }
    )
)
