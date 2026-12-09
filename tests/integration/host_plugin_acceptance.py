"""Run a fresh Claude, Codex or agy host from staged native plugins."""

import argparse
import asyncio
import json
import os
import re
import shutil
from pathlib import Path
from uuid import uuid4

from drydock_agents.adapters import BACKENDS


def _called(command, operation):
    return bool(re.search(rf"\bdry-worker[\"']?\s+{operation}\b", command))


def _operation(command):
    return next((name for name in ("start", "resume") if _called(command, name)), None)


def verify_trace(host, raw, marker, backend=None):
    commands = []
    # Each output keeps the dry-worker operation of the command that produced it.
    tool_outputs = []
    claude_commands = {}
    skill_read = False
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if host == "claude":
            message = event.get("message")
            content = message.get("content", []) if isinstance(message, dict) else []
            for part in content if isinstance(content, list) else ():
                if part.get("type") == "tool_use" and part.get("name") == "Bash":
                    commands.append(part["input"]["command"])
                    claude_commands[part.get("id")] = part["input"]["command"]
                if part.get("type") == "tool_result" and not part.get("is_error"):
                    output = part.get("content", "")
                    if isinstance(output, str):
                        command = claude_commands.get(part.get("tool_use_id"), "")
                        tool_outputs.append((_operation(command), output))
                        skill_read |= output.startswith(
                            "Launching skill: drydock-agents:dry-worker"
                        )
        elif host == "codex":
            item = event.get("item", {})
            if (
                event.get("type") == "item.completed"
                and item.get("type") == "command_execution"
            ):
                commands.append(item["command"])
                if item.get("exit_code") == 0:
                    output = item.get("aggregated_output", "")
                    tool_outputs.append((_operation(item["command"]), output))
                    skill_read |= (
                        "SKILL.md" in item["command"]
                        and "# Dispatch a dry worker" in output
                    )
        elif event.get("event") == "step_update":
            step = event.get("step_update", {})
            tool = step.get("tool_info") or {}
            parameters = tool.get("parameters") or {}
            output = tool.get("output")
            if step.get("state") != "DONE" or not isinstance(output, str):
                continue
            if tool.get("name") == "read_file":
                path = parameters.get("Path") or ""
                skill_read |= (
                    path.endswith("/skills/dry-worker/SKILL.md") and "bytes" in output
                )
            if tool.get("name") == "run_command":
                command = parameters.get("CommandLine", "")
                commands.append(command)
                if "Command exited with code 0." in output:
                    tool_outputs.append((_operation(command), output))

    backends = False
    rounds = {}
    for operation, output in tool_outputs:
        for line in output.splitlines():
            line = re.sub(r"^\s*\d+\t", "", line).strip()
            if not line.startswith(("{", "[")):
                continue
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, list):
                backends |= any(
                    isinstance(info, dict)
                    and info.get("available")
                    and info.get("backend") in BACKENDS
                    and (backend is None or info["backend"] == backend)
                    for info in value
                )
            elif (
                isinstance(value, dict)
                and value.get("status") == "completed"
                and isinstance(value.get("metadata"), dict)
                and value["metadata"].get("exit_code") == 0
                and operation is not None
                and isinstance(value.get("response"), dict)
                and marker in (value["response"].get("answer") or "")
            ):
                rounds.setdefault(operation, set()).add(
                    tuple(
                        value.get(key) for key in ("backend", "session_id", "workspace")
                    )
                )
    starts = rounds.get("start", set())
    binding = next(iter(starts)) if len(starts) == 1 else None
    same_binding = bool(binding and all(binding) and starts == rounds.get("resume"))
    expected_backend = bool(binding and (backend is None or binding[0] == backend))
    start = any(marker in command and _called(command, "start") for command in commands)
    resume = any(
        marker not in command and _called(command, "resume") for command in commands
    )
    return {
        "passed": bool(
            skill_read
            and backends
            and start
            and resume
            and same_binding
            and expected_backend
        ),
        "skill_read": skill_read,
        "backends": backends,
        "start_command": start,
        "resume_command_without_marker": resume,
        "completed_rounds": len(rounds),
        "same_binding": same_binding,
        "expected_backend": expected_backend,
        "binding": binding,
    }


async def main(args):
    if args.verify:
        saved = json.loads((args.output / "case.json").read_text())
        check = verify_trace(
            saved["host"],
            (args.output / "host.jsonl").read_text(),
            saved["marker"],
            saved.get("backend", args.backend),
        )
        print(json.dumps(check, ensure_ascii=False))
        return 0 if check["passed"] else 2
    bundle = args.bundle.resolve()
    scratch = args.output.resolve()
    scratch.mkdir(mode=0o700)
    env = dict(os.environ, DRY_WORKER_WORKSPACE_ROOT=str(scratch / "workspaces"))
    marker = "HOST-" + uuid4().hex[:8]
    backend = args.backend or ("claude" if args.host == "codex" else "codex")
    worker = args.dry_worker or shutil.which("dry-worker")
    if not worker or not Path(worker).is_absolute():
        raise ValueError("Provide the installed dry-worker's absolute path.")
    host_prompt = (
        f"請從已安裝的 {args.plugin_name} plugin 使用 dry-worker skill，先確實讀取 skill 指引，"
        f"再委派給 {backend} worker。這是只使用背景 CLI 的驗收，先查詢 backend，"
        f"請 worker 記住 {marker}，只回這個代號，不讀寫檔也不用 web。"
        "取得首輪結果後用同一個 session 與 workspace 續接一次，只問剛才的代號，"
        "不要把代號重複放進追問。請報告使用的 skill 名稱、兩輪 worker 全文、"
        "worker 的 session ID、workspace 和兩輪退出碼。不可自行假扮 worker、"
        "跳過 skill 或跳過命令；若受權限、登入或登入環境阻擋，請如實說明。"
        "勿額外查 --help，勿使用 BypassSandbox，勿自動重送 start 或 resume。"
    )
    if args.host == "agy":
        host_prompt += (
            f"三次操作都使用這個 dry-worker 絕對路徑：{worker}。"
            "以 printf 管線提供 UTF-8 stdin，等本次結果再送出下一輪。"
        )
    if args.installed_skill:
        host_prompt += (
            f"請用工具直接讀取本次原生安裝的檔案：{args.installed_skill.resolve()}。"
        )
    if args.host == "claude":
        command = [
            args.executable,
            "--plugin-dir",
            str(bundle / "plugins/claude"),
            "--strict-mcp-config",
            "--tools",
            "Skill,Bash,Read",
            "--output-format",
            "stream-json",
            "--verbose",
            "--allowedTools",
            "Skill",
            "Bash(dry-worker *)",
            "Bash(printf *)",
            "-p",
            host_prompt,
        ]
    elif args.host == "codex":
        command = [
            args.executable,
            "exec",
            "--skip-git-repo-check",
            "--json",
            "-c",
            'marketplaces.drydock-local.source_type="local"',
            "-c",
            f"marketplaces.drydock-local.source={json.dumps(str(bundle))}",
            "-c",
            'plugins."drydock-agents@drydock-local".enabled=true',
            "-c",
            "features.hooks=false",
            host_prompt,
        ]
        if args.profile_home:
            env["CODEX_HOME"] = str(args.profile_home.resolve())
    else:
        command = [
            args.executable,
            "-p",
            host_prompt,
            "--output-format",
            "stream-json",
            "--print-timeout",
            f"{args.print_timeout}s",
        ]
        if args.agy_settings:
            command += ["--settings", str(args.agy_settings.resolve())]
        if args.profile_home:
            env["HOME"] = str(args.profile_home.resolve())
    (scratch / "case.json").write_text(
        json.dumps({"marker": marker, "host": args.host, "backend": backend})
    )
    (scratch / "invocation.json").write_text(
        json.dumps(command, ensure_ascii=False, indent=2)
    )
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=args.cwd.resolve() if args.cwd else scratch,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), args.print_timeout + 30
        )
    except TimeoutError:
        process.terminate()
        await asyncio.wait_for(process.communicate(), 10)
        raise
    (scratch / "host.jsonl").write_bytes(stdout)
    (scratch / "host.stderr").write_bytes(stderr)
    print(
        json.dumps(
            {
                "host": args.host,
                "exit_code": process.returncode,
                "marker": marker,
                "stdout_bytes": len(stdout),
                "stderr_bytes": len(stderr),
                "trace": str(scratch),
            }
        )
    )
    check = verify_trace(args.host, stdout.decode(errors="replace"), marker, backend)
    print(json.dumps(check, ensure_ascii=False))
    return 0 if process.returncode == 0 and check["passed"] else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", choices=["claude", "codex", "agy"])
    parser.add_argument("executable")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--profile-home", type=Path)
    parser.add_argument(
        "--cwd", type=Path, help="Optional native host working directory."
    )
    parser.add_argument("--plugin-name", default="drydock-agents")
    parser.add_argument("--backend", choices=BACKENDS)
    parser.add_argument("--installed-skill", type=Path)
    parser.add_argument("--dry-worker")
    parser.add_argument("--print-timeout", type=int, default=240)
    parser.add_argument("--agy-settings", type=Path)
    parser.add_argument(
        "--verify", action="store_true", help="Only verify existing raw tool traces."
    )
    raise SystemExit(asyncio.run(main(parser.parse_args())))
