import json
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

from drydock_agents.core import profiles
from drydock_agents.core.issue_logs import create_report

_CONCURRENT_WORKER_SCRIPT = """
import json
import os
import sys
import time
from pathlib import Path

from drydock_agents.core import profiles
from drydock_agents.core.issue_logs import add_report_update

account = Path(sys.argv[1])
barrier = Path(sys.argv[2])
worker_id = sys.argv[3]
report_id = sys.argv[4]
note = sys.argv[5]

profiles.account_home = lambda: account
(barrier / f"ready-{worker_id}").touch()
deadline = time.monotonic() + 10
while not (barrier / "go").exists() and time.monotonic() < deadline:
    time.sleep(0.01)

real_fsync = os.fsync
if worker_id == "1":
    held = {"done": False}
    def delayed_fsync(fd):
        real_fsync(fd)
        if not held["done"]:
            held["done"] = True
            (barrier / "worker1-in-lock").touch()
            time.sleep(0.15)
    os.fsync = delayed_fsync
else:
    wait_deadline = time.monotonic() + 5
    while not (barrier / "worker1-in-lock").exists() and time.monotonic() < wait_deadline:
        time.sleep(0.01)

receipt = add_report_update({"report_id": report_id, "action_taken": note})
print(json.dumps(receipt.model_dump()))
"""

_INTERRUPTED_WORKER_SCRIPT = """
import os
import signal
import sys
from pathlib import Path

from drydock_agents.core import profiles
from drydock_agents.core.issue_logs import add_report_update

account = Path(sys.argv[1])
marker = Path(sys.argv[2])
report_id = sys.argv[3]

profiles.account_home = lambda: account

def abort_before_replace(*_args, **_kwargs):
    marker.touch()
    os.kill(os.getpid(), signal.SIGKILL)

os.replace = abort_before_replace
add_report_update(
    {
        "report_id": report_id,
        "action_taken": "THIS INTERRUPTED UPDATE MUST NEVER BE PUBLISHED",
    }
)
"""

_FOLLOWUP_WORKER_SCRIPT = """
import json
import sys
from pathlib import Path

from drydock_agents.core import profiles
from drydock_agents.core.issue_logs import add_report_update

account = Path(sys.argv[1])
report_id = sys.argv[2]
note = sys.argv[3]

profiles.account_home = lambda: account
receipt = add_report_update({"report_id": report_id, "action_taken": note})
print(json.dumps(receipt.model_dump()))
"""


def _seed_report(account: Path, monkeypatch) -> tuple[str, Path]:
    account.mkdir(mode=0o700, exist_ok=True)
    monkeypatch.setattr(profiles, "account_home", lambda: account)
    receipt = create_report(
        {
            "what_happened": "並行測試初始問題描述。",
            "impact": "需要驗證多程序鎖與原子發布。",
            "action_taken": "建立初始報告。",
            "evidence_location": {
                "backend": "claude",
                "session_id": "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0",
            },
        }
    )
    return receipt.report_id, Path(receipt.path)


def test_concurrent_subprocesses_append_updates_without_losing_either(
    tmp_path: Path, monkeypatch
):
    account = tmp_path / "account"
    barrier = tmp_path / "barrier"
    barrier.mkdir()
    report_id, report_path = _seed_report(account, monkeypatch)
    initial_bytes = report_path.read_bytes()

    note_one = "程序一的補充內容：第一次重跑失敗。"
    note_two = "程序二的補充內容：沙箱外重跑通過。"

    proc_one = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _CONCURRENT_WORKER_SCRIPT,
            str(account),
            str(barrier),
            "1",
            report_id,
            note_one,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    proc_two = subprocess.Popen(
        [
            sys.executable,
            "-c",
            _CONCURRENT_WORKER_SCRIPT,
            str(account),
            str(barrier),
            "2",
            report_id,
            note_two,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if (barrier / "ready-1").exists() and (barrier / "ready-2").exists():
                break
            time.sleep(0.01)
        assert (barrier / "ready-1").exists() and (barrier / "ready-2").exists()
        (barrier / "go").touch()
        out_one, err_one = proc_one.communicate(timeout=15)
        out_two, err_two = proc_two.communicate(timeout=15)
    finally:
        for proc in (proc_one, proc_two):
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    assert proc_one.returncode == 0, err_one
    assert proc_two.returncode == 0, err_two
    assert json.loads(out_one) == {"report_id": report_id, "path": str(report_path)}
    assert json.loads(out_two) == {"report_id": report_id, "path": str(report_path)}

    final_bytes = report_path.read_bytes()
    assert final_bytes.startswith(initial_bytes)
    final_text = final_bytes.decode("utf-8")
    assert final_text.count(note_one) == 1
    assert final_text.count(note_two) == 1
    assert stat.S_IMODE(report_path.lstat().st_mode) == 0o600
    assert list(report_path.parent.glob(".tmp-*")) == []


def test_sigkill_before_publish_preserves_report_and_releases_lock(
    tmp_path: Path, monkeypatch
):
    account = tmp_path / "account"
    marker = tmp_path / "before-replace"
    report_id, report_path = _seed_report(account, monkeypatch)
    before_bytes = report_path.read_bytes()

    killed = subprocess.run(
        [
            sys.executable,
            "-c",
            _INTERRUPTED_WORKER_SCRIPT,
            str(account),
            str(marker),
            report_id,
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert marker.exists()
    assert killed.returncode == -signal.SIGKILL
    assert report_path.read_bytes() == before_bytes

    followup_note = "前一個寫入者中斷後，下一個程序成功取得鎖並追加。"
    followup = subprocess.run(
        [
            sys.executable,
            "-c",
            _FOLLOWUP_WORKER_SCRIPT,
            str(account),
            report_id,
            followup_note,
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert followup.returncode == 0, followup.stderr
    assert json.loads(followup.stdout) == {
        "report_id": report_id,
        "path": str(report_path),
    }

    final_bytes = report_path.read_bytes()
    assert final_bytes.startswith(before_bytes)
    final_text = final_bytes.decode("utf-8")
    assert followup_note in final_text
    assert "THIS INTERRUPTED UPDATE MUST NEVER BE PUBLISHED" not in final_text
    assert stat.S_IMODE(report_path.lstat().st_mode) == 0o600
