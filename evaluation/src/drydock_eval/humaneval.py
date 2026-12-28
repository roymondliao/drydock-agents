from dataclasses import dataclass
import errno
from .images import validate_image_ref
import gzip
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import uuid

MAX_COMPLETION_BYTES = 1_048_576
INFRA_EXIT_CODES = frozenset({125, 126, 127})


@dataclass(frozen=True, slots=True)
class Problem:
    task_id: str
    prompt: str
    entry_point: str
    test: str
    cpus: int = 1
    memory_mb: int = 2048
    platform: str | None = None


@dataclass(frozen=True, slots=True)
class VerifyResult:
    passed: bool
    status: str
    timeout_source: str | None
    cleaned: bool
    returncode: int | None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_problem(gzip_path: str | Path, manifest: dict, row: dict) -> Problem:
    path = Path(gzip_path)
    expected_gz = manifest["suites"][row["suite"]]["sha256"]
    if _sha256(path.read_bytes()) != expected_gz:
        raise ValueError("HumanEval gzip sha256 mismatch")
    task_id = row["task"]
    with gzip.open(path, "rb") as fh:
        for raw_line in fh:
            rec = json.loads(raw_line)
            if rec.get("task_id") != task_id:
                continue
            if _sha256(raw_line) != row["source_sha256"]:
                raise ValueError(f"source_sha256 mismatch for {task_id}")
            test_code = rec["test"]
            if _sha256(test_code.encode("utf-8")) != row["verifier_sha256"]:
                raise ValueError(f"verifier_sha256 mismatch for {task_id}")
            return Problem(
                task_id,
                rec["prompt"],
                rec["entry_point"],
                test_code,
                int(row.get("cpus", 1)),
                int(row.get("memory_mb", 2048)),
                row.get("platform"),
            )
    raise KeyError(f"Task not found: {task_id}")


def read_completion(
    directory: str | Path, max_bytes: int = MAX_COMPLETION_BYTES
) -> bytes:
    root = Path(directory).resolve(strict=True)
    target = root / "completion.py"
    if target.is_symlink():
        raise ValueError("completion.py must not be a symlink")
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError("completion.py must not be a symlink") from exc
        raise
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if (
            st.st_nlink != 1
            or not stat.S_ISREG(st.st_mode)
            or not target.resolve(strict=True).is_relative_to(root)
        ):
            raise ValueError("completion.py must be a regular file inside root")
        if st.st_size > max_bytes or len(data := fh.read(max_bytes + 1)) > max_bytes:
            raise ValueError("completion.py exceeds size limit")
        data.decode("utf-8")
        return data


def verify(
    problem: Problem, completion: bytes, image_digest: str, timeout_s: float
) -> VerifyResult:
    validate_image_ref(image_digest)
    name, mem = (
        f"drydock-eval-humaneval-verify-{uuid.uuid4().hex[:12]}",
        f"{problem.memory_mb}m",
    )
    cmd = [
        "docker",
        "run",
        "--pull=never",
        "--log-driver=none",
        "-i",
        "--rm",
        "--name",
        name,
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        "64",
        "--cpus",
        str(problem.cpus),
        "--memory",
        mem,
        "--memory-swap",
        mem,
        "--user",
        "65534:65534",
    ]
    if problem.platform:
        cmd.extend(["--platform", problem.platform])
    cmd.extend([image_digest, "python3", "-I", "-"])
    script = (
        problem.prompt.encode("utf-8")
        + completion
        + b"\n"
        + problem.test.encode("utf-8")
        + f"\ncheck({problem.entry_point})\n".encode("utf-8")
    )
    try:
        proc = subprocess.run(
            cmd,
            input=script,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout_s,
        )
    except (subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
        try:
            rm = subprocess.run(
                ["docker", "rm", "-f", name], capture_output=True, text=True, timeout=10
            )
            cleaned = rm.returncode == 0 or "No such container" in rm.stderr
        except OSError, subprocess.TimeoutExpired:
            cleaned = False
        if isinstance(exc, KeyboardInterrupt):
            raise
        return VerifyResult(False, "timeout", "verifier", cleaned, None)
    except OSError:
        return VerifyResult(False, "infra_error", None, False, None)
    code = proc.returncode
    if code == 0:
        return VerifyResult(True, "passed", None, True, 0)
    if code in INFRA_EXIT_CODES or code < 0:
        return VerifyResult(False, "infra_error", None, False, code)
    return VerifyResult(False, "failed", None, True, code)


def execute(source: Path, row: dict, mode: str, digest: str) -> dict:
    """Run the fixed delivery double, then verify in a separate container."""
    from .manifest import load_manifest
    from .terminal import docker
    from tempfile import TemporaryDirectory

    problem = load_problem(source, load_manifest(), row)
    name = "drydock-eval-humaneval-agent-" + uuid.uuid4().hex[:12]
    command = ["claude", "-p", "--model", "fixture-model", "--output-format", "json"]
    payload = problem.prompt
    if mode == "dry":
        command = [
            "dry-worker",
            "start",
            "--backend",
            "claude",
            "--worktree",
            "/app",
            "--input-format",
            "json",
            "--json",
            "--model",
            "fixture-model",
        ]
        payload = json.dumps(
            {
                "task": payload,
                "context": "Write only the completion in /app/completion.py",
            }
        )
    try:
        cid = docker(
            "run",
            "-d",
            "--name",
            name,
            "--network",
            "none",
            "--cpus",
            "1",
            "--memory",
            "2g",
            "--pids-limit",
            "128",
            "--workdir",
            "/app",
            digest,
            "sleep",
            "950",
        )
        docker("exec", cid, "touch", "/opt/humaneval")
        proc = subprocess.run(
            ["docker", "exec", "-i", cid, "python3", "/opt/measure.py", *command],
            input=payload.encode(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=900,
        )
        data = json.loads(proc.stdout)
        if (
            data["container_id"] != cid[:12]
            or docker("inspect", "--format", "{{.Image}}", cid) != digest
        ):
            raise RuntimeError("Container mismatch")
        with TemporaryDirectory() as tmp:
            docker("cp", cid + ":/app/completion.py", tmp)
            completion = read_completion(tmp)
    finally:
        docker("rm", "-f", name)
    reply = data["reply"]
    if mode == "dry":
        if reply.get("status") != "completed":
            raise RuntimeError("Dry fixture failed")
        u = reply["metadata"]["usage"]["round"]
        usage = dict(
            input=u["input_tokens"],
            cached=u["cached_input_tokens"],
            output=u["output_tokens"],
        )
    else:
        from .backends.claude import normalize_usage

        tokens = normalize_usage(reply["usage"])
        usage = dict(
            input=tokens.input_tokens,
            cached=tokens.cached_input_tokens,
            output=tokens.output_tokens,
        )
    result = verify(
        problem,
        completion,
        "python@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7",
        10,
    )
    if result.status not in ("passed", "failed") or not result.cleaned:
        raise RuntimeError("Verifier unavailable")
    return dict(
        container_id=cid,
        elapsed_ns=data["elapsed_ns"],
        reward=float(result.passed),
        **usage,
    )
