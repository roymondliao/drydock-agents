"""Opt-in negative control. Only synthetic data. Never accepts an auth path."""

import secrets
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from drydock_eval.capacity import reserve
from drydock_eval.terminal import docker


def probe(tag: str) -> bool:
    image = docker("image", "inspect", "--format", "{{.Id}}", tag)
    with TemporaryDirectory() as temp:
        path = Path(temp).resolve() / "canary"
        marker = secrets.token_bytes(32)
        path.write_bytes(marker)
        path.chmod(0o600)
        # Same UID as an installed CLI. The child must not be able to read the marker.
        script = """from pathlib import Path
import subprocess,sys
p=Path('/run/canary')
assert len(p.read_bytes())==32
try:
    p.open('ab').close()
except OSError:
    pass
else:
    raise RuntimeError('mount was writable')
result=subprocess.run([sys.executable,'-c',"from pathlib import Path;Path('/run/canary').read_bytes()"],stderr=subprocess.DEVNULL)
sys.exit(42 if result.returncode==0 else 0)
"""
        proc = subprocess.run(
            [
                "docker",
                "run",
                "--network",
                "none",
                "--rm",
                "--read-only",
                "--mount",
                f"type=bind,source={path},target=/run/canary,readonly",
                image,
                "python3",
                "-I",
                "-c",
                script,
            ],
            timeout=30,
        )
        if proc.returncode not in (0, 42) or path.read_bytes() != marker:
            raise RuntimeError("Invalid negative control")
        return proc.returncode == 42


if __name__ == "__main__":
    with reserve(
        Path.home() / ".drydock-eval/state/leases", "claude", "claude", slots=1
    ):
        for tag in ("drydock-eval:offline-v1", "drydock-eval:human-v1"):
            print(
                tag,
                "blocked: same-UID child can read the marker"
                if probe(tag)
                else "unverified: needs further testing",
            )
