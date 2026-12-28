import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import tempfile

LIMIT = 1024 * 1024
TESTS = Path(__file__).parent


def score(completion):
    try:
        info = completion.lstat()
    except FileNotFoundError:
        return 0
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT:
        return 0
    try:
        answer = completion.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return 0
    prompt = (TESTS / "prompt.txt").read_bytes().decode()
    tests = (TESTS / "test.txt").read_bytes().decode()
    entry = (TESTS / "entry.txt").read_text()
    token = secrets.token_hex(32)
    program = f"{prompt}{answer}\n{tests}\ncheck({entry})\nprint('\\n{token}')\n"
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile() as log:
        nobody = 65534 if os.geteuid() == 0 else None
        if nobody:
            os.chown(work, nobody, nobody)
        try:
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-"],
                input=program.encode(),
                cwd=work,
                env={"LANG": "C.UTF-8"},
                stdout=log,
                stderr=subprocess.DEVNULL,
                timeout=10,
                user=nobody,
                group=nobody,
                extra_groups=[] if nobody else None,
            )
        except subprocess.TimeoutExpired:
            return 0
        marker = f"\n{token}\n".encode()
        if result.returncode or log.tell() < len(marker):
            return 0
        log.seek(-len(marker), os.SEEK_END)
        return int(log.read() == marker)


if __name__ == "__main__":
    reward = score(Path("/app/completion.py"))
    Path("/logs/verifier/reward.txt").write_text(f"{reward}\n")
