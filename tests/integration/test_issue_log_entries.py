import json
import os
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from tasks_stdio import mcp_stdio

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


def test_cli_report_issue_create_and_add_without_native_workers(
    fixture_entry, tmp_path: Path
):
    account = tmp_path / "empty-account"
    account.mkdir(mode=0o700)
    env = {
        **os.environ,
        "FIXTURE_ACCOUNT_HOME": str(account),
        "PATH": "",
        "DRY_WORKER_BACKENDS": "nonexistent-backend",
    }
    create_payload = {
        "what_happened": "呼叫 start 時原生程序無法啟動。\n\n# 細節",
        "impact": "原定的測試未執行。",
        "action_taken": "已保留 CLI 回覆，等待查證。",
        "evidence_location": {
            "backend": "codex",
            "session_id": None,
            "reference": "尚未取得 session；沒有安裝原生 worker。",
        },
    }
    created = subprocess.run(
        [*fixture_entry, "report-issue"],
        cwd=tmp_path,
        env=env,
        input=json.dumps(create_payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert created.returncode == 0, created.stderr
    assert created.stderr == b""
    create_receipt = json.loads(created.stdout)
    report_path = Path(create_receipt["path"])
    assert report_path.is_absolute()
    assert report_path.is_relative_to(account / ".drydock-agents" / "bug-reports")
    assert stat.S_IMODE(report_path.lstat().st_mode) == 0o600
    initial_bytes = report_path.read_bytes()

    update_payload = {
        "report_id": create_receipt["report_id"],
        "action_taken": "重新執行同一個測試後通過，已將失敗範圍縮小到 worker 的執行環境。",
    }
    updated = subprocess.run(
        [*fixture_entry, "report-issue", "add"],
        cwd=tmp_path,
        env=env,
        input=json.dumps(update_payload, ensure_ascii=False).encode("utf-8"),
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert updated.returncode == 0, updated.stderr
    assert updated.stderr == b""
    assert json.loads(updated.stdout) == create_receipt

    final_bytes = report_path.read_bytes()
    assert final_bytes.startswith(initial_bytes)
    final_text = final_bytes.decode("utf-8")
    assert (
        "## 1. 發生了什麼？\n> 呼叫 start 時原生程序無法啟動。\n>\n> # 細節\n"
        in final_text
    )
    assert "## 補充 " in final_text
    assert (
        "### 3. main agent 如何處理？\n"
        "> 重新執行同一個測試後通過，已將失敗範圍縮小到 worker 的執行環境。\n"
    ) in final_text


@pytest.mark.parametrize("subcommand", [(), ("add",)], ids=("create", "add"))
@pytest.mark.parametrize(
    "raw_stdin",
    [
        pytest.param(b"\xff\xfe", id="invalid_utf8"),
        pytest.param(b"", id="empty"),
        pytest.param(b'{"what_happened":', id="truncated_json"),
        pytest.param(b"{}{}", id="trailing_json"),
        pytest.param(b'{"what_happened": NaN}', id="nan_constant"),
        pytest.param(b"[" * 200_000, id="deeply_nested_json"),
    ],
)
def test_cli_report_issue_rejects_invalid_utf8_and_json(
    worker_cli, fixture_env: Path, subcommand: tuple[str, ...], raw_stdin: bytes
):
    result = worker_cli("report-issue", *subcommand, prompt=raw_stdin)
    assert result.returncode == 2
    error = json.loads(result.stdout)["error"]
    assert error["code"] == "invalid_report_input"
    assert error["fields"] == []
    assert b"invalid_report_input" in result.stderr
    assert not (fixture_env / "account" / ".drydock-agents" / "bug-reports").exists()


def test_cli_report_issue_multi_field_error_not_found_and_corrected_resubmit(
    worker_cli, fixture_env: Path
):
    bug_reports_dir = fixture_env / "account" / ".drydock-agents" / "bug-reports"

    # Multi-field invalid payload (including surrogate unknown key) must preserve all fields.
    invalid = worker_cli(
        "report-issue",
        prompt=(
            b'{"what_happened":"ok","action_taken":"ok",'
            b'"bad_\\uD800_key":"x",'
            b'"evidence_location":{"backend":"codex"}}'
        ),
    )
    assert invalid.returncode == 2
    invalid_error = json.loads(invalid.stdout)["error"]
    assert invalid_error["code"] == "invalid_report"
    assert {(item["path"], item["reason"]) for item in invalid_error["fields"]} == {
        ("impact", "required"),
        ("evidence_location.session_id", "required"),
        ("bad_?_key", "unknown_field"),
    }
    assert b"invalid_report" in invalid.stderr
    assert not bug_reports_dir.exists()

    # Valid report_id that does not exist yet must exit 1 with report_not_found.
    missing = worker_cli(
        "report-issue",
        "add",
        prompt=json.dumps(
            {
                "report_id": "20261210T081530Z-4bc9a27e12af",
                "impact": "嘗試追加不存在的報告。",
            },
            ensure_ascii=False,
        ).encode("utf-8"),
    )
    assert missing.returncode == 1
    missing_error = json.loads(missing.stdout)["error"]
    assert missing_error["code"] == "report_not_found"
    assert missing_error["fields"] == []
    assert b"report_not_found" in missing.stderr
    assert not bug_reports_dir.exists()

    # Correcting the fields and resubmitting succeeds.
    corrected = worker_cli(
        "report-issue",
        prompt=json.dumps(
            {
                "what_happened": "已修正缺漏欄位。",
                "impact": "驗證補正重送。",
                "action_taken": "補齊 impact 與 session_id 後重送。",
                "evidence_location": {
                    "backend": "codex",
                    "session_id": "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0",
                },
            },
            ensure_ascii=False,
        ).encode("utf-8"),
    )
    assert corrected.returncode == 0, corrected.stderr
    assert corrected.stderr == b""
    receipt = json.loads(corrected.stdout)
    assert Path(receipt["path"]).is_file()
    assert Path(receipt["path"]).is_relative_to(bug_reports_dir)


@pytest.mark.asyncio
async def test_mcp_issue_tools_schema_foreground_calls_and_cross_entry_interoperability(
    fixture_env: Path, fixture_entry, worker_cli
):
    bug_reports_dir = fixture_env / "account" / ".drydock-agents" / "bug-reports"

    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        listing = (await mcp.request("tools/list", {}))["result"]["tools"]
        tools = {tool["name"]: tool for tool in listing}

        create_schema = tools["report_issue"]["inputSchema"]
        assert create_schema["additionalProperties"] is False
        assert set(create_schema["required"]) == {
            "what_happened",
            "impact",
            "action_taken",
            "evidence_location",
        }
        assert "payload" not in create_schema["properties"]
        ev_schema = create_schema["properties"]["evidence_location"]
        assert ev_schema["type"] == "object"
        assert ev_schema["additionalProperties"] is False
        assert set(ev_schema["required"]) == {"backend", "session_id"}
        assert {"type": "null"} in ev_schema["properties"]["session_id"]["anyOf"]
        assert ev_schema["properties"]["reference"]["type"] == "string"

        add_schema = tools["add_issue_update"]["inputSchema"]
        assert add_schema["additionalProperties"] is False
        assert add_schema["required"] == ["report_id"]
        assert "payload" not in add_schema["properties"]
        for field in ("what_happened", "impact", "action_taken"):
            assert add_schema["properties"][field]["type"] == "string"
            assert "anyOf" not in add_schema["properties"][field]
        add_ev_schema = add_schema["properties"]["evidence_location"]
        assert add_ev_schema["type"] == "object"
        assert "anyOf" not in add_ev_schema
        assert set(add_ev_schema["required"]) == {"backend", "session_id"}

        # Direction 1: MCP create (without Tasks capability) -> CLI add.
        mcp_create_reply = await mcp.request(
            "tools/call",
            {
                "name": "report_issue",
                "arguments": {
                    "what_happened": "透過 MCP 建立的問題描述。",
                    "impact": "無法完成自動化驗收。",
                    "action_taken": "先記錄初始觀察。",
                    "evidence_location": {
                        "backend": "claude",
                        "session_id": "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0",
                        "reference": "第一輪驗收缺少測試證據。",
                    },
                },
            },
            modern=False,
        )
        mcp_create_result = mcp_create_reply["result"]
        assert mcp_create_result.get("isError", False) is False
        assert "taskId" not in mcp_create_result
        receipt_one = mcp_create_result["structuredContent"]
        path_one = Path(receipt_one["path"])
        assert path_one.is_file()
        assert path_one.is_relative_to(bug_reports_dir)
        before_one = path_one.read_bytes()

        cli_add = worker_cli(
            "report-issue",
            "add",
            prompt=json.dumps(
                {
                    "report_id": receipt_one["report_id"],
                    "action_taken": "重新執行同一個測試後通過，已將失敗範圍縮小到 worker 的執行環境。",
                },
                ensure_ascii=False,
            ).encode("utf-8"),
        )
        assert cli_add.returncode == 0, cli_add.stderr
        assert json.loads(cli_add.stdout) == receipt_one
        after_one = path_one.read_bytes()
        assert after_one.startswith(before_one)
        text_one = after_one.decode("utf-8")
        assert "## 1. 發生了什麼？\n> 透過 MCP 建立的問題描述。\n" in text_one
        assert "## 補充 " in text_one
        assert (
            "### 3. main agent 如何處理？\n"
            "> 重新執行同一個測試後通過，已將失敗範圍縮小到 worker 的執行環境。\n"
        ) in text_one

        # Direction 2: CLI create -> MCP add (without Tasks capability).
        cli_create = worker_cli(
            "report-issue",
            prompt=json.dumps(
                {
                    "what_happened": "透過 CLI 建立的問題描述。",
                    "impact": "需要人工複檢。",
                    "action_taken": "尚未處理。",
                    "evidence_location": {
                        "backend": "codex",
                        "session_id": None,
                        "reference": "派工前即失敗，尚未取得 session。",
                    },
                },
                ensure_ascii=False,
            ).encode("utf-8"),
        )
        assert cli_create.returncode == 0, cli_create.stderr
        receipt_two = json.loads(cli_create.stdout)
        path_two = Path(receipt_two["path"])
        before_two = path_two.read_bytes()

        mcp_add_reply = await mcp.request(
            "tools/call",
            {
                "name": "add_issue_update",
                "arguments": {
                    "report_id": receipt_two["report_id"],
                    "impact": "確認只影響單一專案的設定。",
                },
            },
            modern=False,
        )
        mcp_add_result = mcp_add_reply["result"]
        assert mcp_add_result.get("isError", False) is False
        assert "taskId" not in mcp_add_result
        assert mcp_add_result["structuredContent"] == receipt_two
        after_two = path_two.read_bytes()
        assert after_two.startswith(before_two)
        text_two = after_two.decode("utf-8")
        assert "## 1. 發生了什麼？\n> 透過 CLI 建立的問題描述。\n" in text_two
        assert "### 2. 造成什麼影響？\n> 確認只影響單一專案的設定。\n" in text_two

        # Exactly two reports created across both round-trips.
        assert {p.name for p in bug_reports_dir.rglob("*.md")} == {
            path_one.name,
            path_two.name,
        }


@pytest.mark.asyncio
async def test_mcp_and_cli_return_identical_multi_field_and_not_found_errors(
    fixture_env: Path, fixture_entry, worker_cli
):
    bug_reports_dir = fixture_env / "account" / ".drydock-agents" / "bug-reports"
    invalid_create = {
        "what_happened": "ok",
        "action_taken": "ok",
        "extra_field": "unexpected",
        "evidence_location": {"backend": "codex"},
    }
    invalid_add = {
        "report_id": "20261210T081530Z-4bc9a27e12af",
    }
    missing_add = {
        "report_id": "20261210T081530Z-4bc9a27e12af",
        "impact": "嘗試追加不存在的報告。",
    }

    async with mcp_stdio(fixture_entry, fixture_env) as mcp:
        for tool_name, cli_args, payload, expected_code, expected_exit, modern in (
            (
                "report_issue",
                ("report-issue",),
                invalid_create,
                "invalid_report",
                2,
                False,
            ),
            (
                "add_issue_update",
                ("report-issue", "add"),
                invalid_add,
                "invalid_report",
                2,
                False,
            ),
            (
                "add_issue_update",
                ("report-issue", "add"),
                missing_add,
                "report_not_found",
                1,
                True,
            ),
        ):
            cli_res = worker_cli(
                *cli_args,
                prompt=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            )
            assert cli_res.returncode == expected_exit
            cli_error = json.loads(cli_res.stdout)["error"]

            mcp_reply = await mcp.request(
                "tools/call",
                {"name": tool_name, "arguments": payload},
                modern=modern,
            )
            mcp_result = mcp_reply["result"]
            assert "taskId" not in mcp_result
            assert mcp_result["isError"] is True
            mcp_error = mcp_result["structuredContent"]["error"]

            assert cli_error["code"] == mcp_error["code"] == expected_code
            assert {(f["path"], f["reason"]) for f in cli_error["fields"]} == {
                (f["path"], f["reason"]) for f in mcp_error["fields"]
            }

    assert not bug_reports_dir.exists()
