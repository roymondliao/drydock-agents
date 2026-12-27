"""Time the CLI command inside the sandbox."""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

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
    if mode == "native":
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
    # Keep free-form replies and diagnostics inside the sandbox.
    try:
        raw = json.loads(result.stdout)
        if not isinstance(raw, dict):
            raw = {}
    except ValueError:
        raw = {}
    dry = mode != "native"
    failed = (
        result.returncode
        or not raw
        or raw.get("is_error")
        or (
            dry and (raw.get("status") != "completed" or raw.get("backend") != "claude")
        )
    )
    reason = None
    if failed:
        text = (result.stdout + result.stderr).lower()
        reason = (
            "login_unavailable"
            if any(
                word in text
                for word in (
                    b"login",
                    b"log in",
                    b"not logged in",
                    b"oauth",
                    b"unauthorized",
                    b"authentication",
                    b"401",
                    b"api key",
                )
            )
            else "command_failed"
        )
    error = raw.get("error")
    error_kind = raw.get("subtype")
    if dry:
        error_kind = error.get("code") if isinstance(error, dict) else None
    if not isinstance(error_kind, str) or not re.fullmatch(
        r"[A-Za-z0-9_.:-]{1,64}", error_kind
    ):
        error_kind = None
    models = raw.get("modelUsage")
    model = (
        (raw.get("metadata") or {}).get("model")
        if dry
        else (
            next(iter(models))
            if isinstance(models, dict) and len(models) == 1
            else None
        )
    )
    if not isinstance(model, str) or not re.fullmatch(
        r"claude-[a-zA-Z0-9.-]{1,100}", model
    ):
        model = None
    usage = (
        ((raw.get("metadata") or {}).get("usage") or {}).get("round")
        if dry
        else raw.get("usage")
    )
    counts = (
        {k: v for k, v in (usage or {}).items() if type(v) is int}
        if isinstance(usage, dict)
        else {}
    )
    keys = (
        "input_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
        "cached_input_tokens",
        "output_tokens",
    )
    print(
        json.dumps(
            dict(
                elapsed_ns=elapsed,
                reason=reason,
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
