import fcntl
import json
import os
import stat
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from drydock_agents.core import issue_logs, profiles
from drydock_agents.core.issue_logs import (
    AddReportUpdate,
    CreateReport,
    ReportError,
    ReportReceipt,
    add_report_update,
    create_report,
    format_report_id,
    parse_report_id,
    render_report,
    render_report_update,
    validate_add_report_update,
    validate_create_report,
)

VALID_REPORT_ID = "20261210T081530Z-4bc9a27e12af"
VALID_SESSION_ID = "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0"


def _field_pairs(exc: ReportError) -> set[tuple[str, str]]:
    return {(item.path, item.reason) for item in exc.fields}


def _valid_create_payload() -> dict[str, object]:
    return {
        "what_happened": "呼叫 start 時原生程序無法啟動。",
        "impact": "原定的測試未執行。",
        "action_taken": "已保留 CLI 回覆，等待查證。",
        "evidence_location": {
            "backend": "codex",
            "session_id": None,
            "reference": "尚未取得 session；可回查本次呼叫的 stderr。",
        },
    }


def test_render_create_and_update_matches_lld_full_markdown():
    created = validate_create_report(_valid_create_payload())
    update = validate_add_report_update(
        {
            "report_id": VALID_REPORT_ID,
            "action_taken": "已確認該帳號的專用 profile 尚未初始化。",
        }
    )
    updated_at = datetime(2026, 12, 10, 16, 42, 0, tzinfo=timezone(timedelta(hours=8)))

    initial_md = render_report(VALID_REPORT_ID, created)
    update_md = render_report_update(update, updated_at)

    expected_initial = (
        "# Bug report 20261210T081530Z-4bc9a27e12af\n"
        "\n"
        "## 1. 發生了什麼？\n"
        "> 呼叫 start 時原生程序無法啟動。\n"
        "\n"
        "## 2. 造成什麼影響？\n"
        "> 原定的測試未執行。\n"
        "\n"
        "## 3. main agent 如何處理？\n"
        "> 已保留 CLI 回覆，等待查證。\n"
        "\n"
        "## 4. 這個問題的原始紀錄在哪？\n"
        "- backend: codex\n"
        "- session_id: null\n"
        "- reference:\n"
        "  > 尚未取得 session；可回查本次呼叫的 stderr。\n"
    )
    expected_update = (
        "\n"
        "## 補充 2026-12-10T08:42:00Z\n"
        "\n"
        "### 3. main agent 如何處理？\n"
        "> 已確認該帳號的專用 profile 尚未初始化。\n"
    )
    assert initial_md == expected_initial
    assert update_md == expected_update
    assert initial_md + update_md == expected_initial + expected_update


def test_render_preserves_blank_lines_headings_multiline_evidence_and_unicode():
    created = validate_create_report(
        {
            "what_happened": "第一步 🌱\r\n\r\n# 使用者標題\r\n## 子標題\r\n第二段　細節",
            "impact": "無法驗收。\n\n需要人工核對。",
            "action_taken": "尚未處理\n- 保留輸出",
            "evidence_location": {
                "backend": "claude",
                "session_id": VALID_SESSION_ID.upper(),
                "reference": "輪次 2\n\n### 證據路徑\n/tmp/synthetic-log.txt",
            },
        }
    )
    rendered = render_report(VALID_REPORT_ID, created)
    assert rendered == (
        f"# Bug report {VALID_REPORT_ID}\n"
        "\n"
        "## 1. 發生了什麼？\n"
        "> 第一步 🌱\n"
        ">\n"
        "> # 使用者標題\n"
        "> ## 子標題\n"
        "> 第二段　細節\n"
        "\n"
        "## 2. 造成什麼影響？\n"
        "> 無法驗收。\n"
        ">\n"
        "> 需要人工核對。\n"
        "\n"
        "## 3. main agent 如何處理？\n"
        "> 尚未處理\n"
        "> - 保留輸出\n"
        "\n"
        "## 4. 這個問題的原始紀錄在哪？\n"
        "- backend: claude\n"
        f"- session_id: {VALID_SESSION_ID}\n"
        "- reference:\n"
        "  > 輪次 2\n"
        "  >\n"
        "  > ### 證據路徑\n"
        "  > /tmp/synthetic-log.txt\n"
    )
    assert "\r" not in rendered


def test_render_uuid_without_reference_and_multi_question_update_order():
    created = validate_create_report(
        {
            "what_happened": "症狀描述",
            "impact": "影響描述",
            "action_taken": "處理描述",
            "evidence_location": {
                "backend": "agy",
                "session_id": VALID_SESSION_ID,
            },
        }
    )
    rendered = render_report(VALID_REPORT_ID, created)
    assert (
        "## 4. 這個問題的原始紀錄在哪？\n"
        "- backend: agy\n"
        f"- session_id: {VALID_SESSION_ID}\n"
    ) in rendered
    assert "- reference:" not in rendered

    update = validate_add_report_update(
        {
            "report_id": VALID_REPORT_ID,
            "evidence_location": {
                "backend": "claude",
                "session_id": VALID_SESSION_ID,
            },
            "what_happened": "補上重現步驟。\n\n## 重現指令\npytest",
        }
    )
    rendered_update = render_report_update(
        update, datetime(2026, 12, 10, 9, 0, 5, tzinfo=UTC)
    )
    assert rendered_update == (
        "\n"
        "## 補充 2026-12-10T09:00:05Z\n"
        "\n"
        "### 1. 發生了什麼？\n"
        "> 補上重現步驟。\n"
        ">\n"
        "> ## 重現指令\n"
        "> pytest\n"
        "\n"
        "### 4. 這個問題的原始紀錄在哪？\n"
        "- backend: claude\n"
        f"- session_id: {VALID_SESSION_ID}\n"
    )


def test_evidence_session_id_cases():
    with_uuid = validate_create_report(
        {
            **_valid_create_payload(),
            "evidence_location": {
                "backend": "claude",
                "session_id": VALID_SESSION_ID,
            },
        }
    )
    assert with_uuid.evidence_location.session_id == VALID_SESSION_ID
    assert with_uuid.evidence_location.reference is None

    with_null_and_ref = validate_create_report(_valid_create_payload())
    assert with_null_and_ref.evidence_location.session_id is None
    assert with_null_and_ref.evidence_location.reference is not None

    with pytest.raises(ReportError) as missing_session:
        validate_create_report(
            {
                "what_happened": "症狀",
                "action_taken": "處置",
                "evidence_location": {"backend": "codex"},
            }
        )
    assert missing_session.value.code == "invalid_report"
    assert missing_session.value.exit_code == 2
    assert _field_pairs(missing_session.value) == {
        ("impact", "required"),
        ("evidence_location.session_id", "required"),
    }

    with pytest.raises(ReportError) as null_without_ref:
        validate_create_report(
            {
                **_valid_create_payload(),
                "evidence_location": {"backend": "codex", "session_id": None},
            }
        )
    assert _field_pairs(null_without_ref.value) == {
        ("evidence_location.reference", "required")
    }

    with pytest.raises(ReportError) as null_ref_explicit:
        validate_create_report(
            {
                **_valid_create_payload(),
                "evidence_location": {
                    "backend": "codex",
                    "session_id": VALID_SESSION_ID,
                    "reference": None,
                },
            }
        )
    assert _field_pairs(null_ref_explicit.value) == {
        ("evidence_location.reference", "wrong_type")
    }

    with pytest.raises(ReportError) as bad_uuid:
        validate_create_report(
            {
                **_valid_create_payload(),
                "evidence_location": {
                    "backend": "codex",
                    "session_id": "not-a-uuid",
                },
            }
        )
    assert _field_pairs(bad_uuid.value) == {
        ("evidence_location.session_id", "invalid_format")
    }

    with pytest.raises(ReportError) as blank_session:
        validate_create_report(
            {
                **_valid_create_payload(),
                "evidence_location": {
                    "backend": "codex",
                    "session_id": "   ",
                },
            }
        )
    assert _field_pairs(blank_session.value) == {
        ("evidence_location.session_id", "blank")
    }


def test_create_collects_all_independent_errors_and_never_echoes_raw_values():
    secret_marker = "SYNTHETIC_SECRET_VALUE_999"
    payload = {
        "report_id": VALID_REPORT_ID,
        "extra_top": secret_marker,
        "what_happened": "  \n\t ",
        "impact": 123,
        "evidence_location": {
            "backend": f"codex\n{secret_marker}",
            "session_id": None,
            "extra_nested": secret_marker,
        },
    }
    with pytest.raises(ReportError) as exc_info:
        validate_create_report(payload)

    exc = exc_info.value
    assert exc.code == "invalid_report"
    assert _field_pairs(exc) == {
        ("report_id", "unknown_field"),
        ("extra_top", "unknown_field"),
        ("what_happened", "blank"),
        ("impact", "wrong_type"),
        ("action_taken", "required"),
        ("evidence_location.backend", "invalid_format"),
        ("evidence_location.reference", "required"),
        ("evidence_location.extra_nested", "unknown_field"),
    }
    serialized = json.dumps(exc.payload(), ensure_ascii=False)
    assert secret_marker not in serialized
    assert secret_marker not in str(exc)


def test_surrogate_unknown_keys_and_values_remain_utf8_safe():
    with pytest.raises(ReportError) as exc_info:
        validate_create_report(
            {
                "what_happened": "bad_\ud800_value",
                "impact": "ok",
                "action_taken": "ok",
                "bad_\ud800_key": "ignored",
                "evidence_location": {
                    "backend": "codex",
                    "session_id": VALID_SESSION_ID,
                    "nested_\ud800": 1,
                },
            }
        )

    exc = exc_info.value
    assert _field_pairs(exc) == {
        ("what_happened", "invalid_format"),
        ("bad_?_key", "unknown_field"),
        ("evidence_location.nested_?", "unknown_field"),
    }
    encoded = json.dumps(exc.payload(), ensure_ascii=False).encode("utf-8")
    assert b"bad_?_key" in encoded
    assert b"evidence_location.nested_?" in encoded

    with pytest.raises(ReportError) as only_surrogate_key:
        validate_create_report({**_valid_create_payload(), "only_\ud800": "ignored"})
    assert _field_pairs(only_surrogate_key.value) == {("only_?", "unknown_field")}
    json.dumps(only_surrogate_key.value.payload(), ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize("invalid_root", [None, [], "text", 42, True])
def test_non_object_payload_reports_root_wrong_type(invalid_root: object):
    for validator in (validate_create_report, validate_add_report_update):
        with pytest.raises(ReportError) as exc_info:
            validator(invalid_root)
        assert exc_info.value.code == "invalid_report"
        assert _field_pairs(exc_info.value) == {("$", "wrong_type")}


def test_evidence_missing_or_wrong_type_does_not_emit_nested_errors():
    with pytest.raises(ReportError) as missing_ev:
        validate_create_report(
            {"what_happened": "a", "impact": "b", "action_taken": "c"}
        )
    assert _field_pairs(missing_ev.value) == {("evidence_location", "required")}

    with pytest.raises(ReportError) as null_ev:
        validate_create_report(
            {
                "what_happened": "a",
                "impact": "b",
                "action_taken": "c",
                "evidence_location": None,
            }
        )
    assert _field_pairs(null_ev.value) == {("evidence_location", "wrong_type")}


def test_add_update_validation_distinguishes_omitted_null_blank_and_empty():
    with pytest.raises(ReportError) as empty_add:
        validate_add_report_update({"report_id": VALID_REPORT_ID})
    assert _field_pairs(empty_add.value) == {("$", "at_least_one_question")}

    with pytest.raises(ReportError) as empty_and_bad_id:
        validate_add_report_update({"report_id": "bad-id", "unknown_key": 1})
    assert _field_pairs(empty_and_bad_id.value) == {
        ("report_id", "invalid_format"),
        ("unknown_key", "unknown_field"),
        ("$", "at_least_one_question"),
    }

    with pytest.raises(ReportError) as explicit_nulls:
        validate_add_report_update(
            {
                "report_id": VALID_REPORT_ID,
                "what_happened": None,
                "impact": "   ",
                "evidence_location": None,
            }
        )
    assert _field_pairs(explicit_nulls.value) == {
        ("what_happened", "wrong_type"),
        ("impact", "blank"),
        ("evidence_location", "wrong_type"),
    }

    with pytest.raises(ReportError) as partial_evidence:
        validate_add_report_update(
            {
                "report_id": VALID_REPORT_ID,
                "evidence_location": {"backend": "codex"},
            }
        )
    assert _field_pairs(partial_evidence.value) == {
        ("evidence_location.session_id", "required")
    }

    for payload, expected_reason in (
        ({"what_happened": "a"}, "required"),
        ({"report_id": 123, "what_happened": "a"}, "wrong_type"),
        ({"report_id": "   ", "what_happened": "a"}, "blank"),
    ):
        with pytest.raises(ReportError) as id_err:
            validate_add_report_update(payload)
        assert _field_pairs(id_err.value) == {("report_id", expected_reason)}


@pytest.mark.parametrize(
    ("candidate", "expected_dt"),
    [
        (
            "20261210T081530Z-4bc9a27e12af",
            datetime(2026, 12, 10, 8, 15, 30, tzinfo=UTC),
        ),
        (
            "20240229T235959Z-000000000000",
            datetime(2024, 2, 29, 23, 59, 59, tzinfo=UTC),
        ),
        ("20260229T000000Z-4bc9a27e12af", None),
        ("20261301T000000Z-4bc9a27e12af", None),
        ("20261232T000000Z-4bc9a27e12af", None),
        ("20261210T240000Z-4bc9a27e12af", None),
        ("20261210T086000Z-4bc9a27e12af", None),
        ("20261210T081560Z-4bc9a27e12af", None),
        ("20261210T081530Z-4BC9A27E12AF", None),
        ("20261210T081530Z-4bc9a27e12a", None),
        ("20261210T081530Z-4bc9a27e12af.md", None),
        ("2026-12/20261210T081530Z-4bc9a27e12af", None),
        ("../20261210T081530Z-4bc9a27e12af", None),
        ("20261210T081530Z-4bc9a27e12af\n", None),
        ("２０２６1210T081530Z-4bc9a27e12af", None),
    ],
)
def test_parse_report_id_validates_ascii_format_and_calendar_time(
    candidate: str, expected_dt: datetime | None
):
    assert parse_report_id(candidate) == expected_dt


def test_format_report_id_receipt_error_codes_and_schemas():
    created_at = datetime(2026, 12, 10, 16, 15, 30, tzinfo=timezone(timedelta(hours=8)))
    report_id = format_report_id(created_at, short_id="4bc9a27e12af")
    assert report_id == VALID_REPORT_ID

    generated = format_report_id(created_at)
    assert parse_report_id(generated) == datetime(2026, 12, 10, 8, 15, 30, tzinfo=UTC)

    receipt = ReportReceipt(report_id=report_id, path="/tmp/bug-reports/2026-12/x.md")
    assert receipt.model_dump() == {
        "report_id": report_id,
        "path": "/tmp/bug-reports/2026-12/x.md",
    }

    assert ReportError("invalid_report_input", "Invalid JSON.").exit_code == 2
    assert ReportError("report_not_found", "Report not found.").exit_code == 1
    assert ReportError("report_storage_failed", "Storage failed.").exit_code == 1
    assert ReportError("report_not_found", "Report not found.").payload() == {
        "error": {
            "code": "report_not_found",
            "message": "Report not found.",
            "fields": [],
        }
    }

    create_schema = CreateReport.model_json_schema()
    assert create_schema["additionalProperties"] is False
    assert set(create_schema["required"]) == {
        "what_happened",
        "impact",
        "action_taken",
        "evidence_location",
    }
    evidence_schema = create_schema["$defs"]["EvidenceLocation"]
    assert evidence_schema["additionalProperties"] is False
    assert set(evidence_schema["required"]) == {"backend", "session_id"}
    assert {"type": "null"} in evidence_schema["properties"]["session_id"]["anyOf"]
    assert evidence_schema["properties"]["reference"] == {
        "title": "Reference",
        "type": "string",
    }

    add_schema = AddReportUpdate.model_json_schema()
    assert add_schema["additionalProperties"] is False
    assert add_schema["required"] == ["report_id"]
    for field in ("what_happened", "impact", "action_taken"):
        assert add_schema["properties"][field]["type"] == "string"
        assert "anyOf" not in add_schema["properties"][field]
        assert "default" not in add_schema["properties"][field]
    assert add_schema["properties"]["evidence_location"] == {
        "$ref": "#/$defs/EvidenceLocation"
    }


@pytest.fixture
def isolated_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    account = tmp_path / "account"
    account.mkdir(mode=0o700)
    monkeypatch.setattr(profiles, "account_home", lambda: account)
    return account


def test_create_and_append_each_question_preserves_prefix_and_permissions(
    isolated_account: Path, monkeypatch: pytest.MonkeyPatch
):
    timestamps = iter(
        [
            datetime(2026, 12, 10, 8, 15, 30, tzinfo=UTC),
            datetime(2026, 12, 10, 8, 20, 0, tzinfo=UTC),
            datetime(2026, 12, 10, 8, 25, 0, tzinfo=UTC),
            datetime(2026, 12, 10, 8, 30, 0, tzinfo=UTC),
            datetime(2026, 12, 10, 8, 35, 0, tzinfo=UTC),
        ]
    )
    monkeypatch.setattr(issue_logs, "_utc_now", lambda: next(timestamps))
    monkeypatch.setattr(issue_logs, "_next_short_id", lambda: "4bc9a27e12af")

    receipt = create_report(
        {
            "what_happened": "第一步 🌱\n\n# 標題",
            "impact": "需要人工核對。",
            "action_taken": "先記錄問題。",
            "evidence_location": {
                "backend": "disabled-backend",
                "session_id": VALID_SESSION_ID,
                "reference": "/tmp/already-deleted-artifact.log",
            },
        }
    )
    report_path = Path(receipt.path)
    assert receipt.report_id == VALID_REPORT_ID
    assert report_path.is_absolute()
    assert report_path == (
        isolated_account
        / ".drydock-agents"
        / "bug-reports"
        / "2026-12"
        / f"{VALID_REPORT_ID}.md"
    )
    assert stat.S_IMODE((isolated_account / ".drydock-agents").lstat().st_mode) == 0o700
    assert (
        stat.S_IMODE(
            (isolated_account / ".drydock-agents" / "bug-reports").lstat().st_mode
        )
        == 0o700
    )
    assert stat.S_IMODE(report_path.parent.lstat().st_mode) == 0o700
    assert stat.S_IMODE(report_path.lstat().st_mode) == 0o600

    updates = [
        {"report_id": receipt.report_id, "what_happened": "補充第一題。"},
        {"report_id": receipt.report_id, "impact": "補充第二題。"},
        {"report_id": receipt.report_id, "action_taken": "補充第三題。"},
        {
            "report_id": receipt.report_id,
            "evidence_location": {
                "backend": "claude",
                "session_id": None,
                "reference": "補充第四題線索。",
            },
        },
    ]
    for payload in updates:
        before = report_path.read_bytes()
        updated_receipt = add_report_update(payload)
        assert updated_receipt == receipt
        after = report_path.read_bytes()
        assert after.startswith(before)
        assert len(after) > len(before)

    final_text = report_path.read_text(encoding="utf-8")
    assert "### 1. 發生了什麼？\n> 補充第一題。" in final_text
    assert "### 2. 造成什麼影響？\n> 補充第二題。" in final_text
    assert "### 3. main agent 如何處理？\n> 補充第三題。" in final_text
    assert (
        "### 4. 這個問題的原始紀錄在哪？\n- backend: claude\n- session_id: null"
        in final_text
    )
    assert list(report_path.parent.glob(".tmp-*")) == []


def test_same_second_id_collision_and_publish_race_retry(
    isolated_account: Path, monkeypatch: pytest.MonkeyPatch
):
    fixed_time = datetime(2026, 12, 10, 8, 15, 30, tzinfo=UTC)
    monkeypatch.setattr(issue_logs, "_utc_now", lambda: fixed_time)
    short_ids = iter(["aaaaaaaaaaaa", "aaaaaaaaaaaa", "bbbbbbbbbbbb"])
    monkeypatch.setattr(issue_logs, "_next_short_id", lambda: next(short_ids))

    first = create_report(_valid_create_payload())
    first_bytes = Path(first.path).read_bytes()

    second = create_report({**_valid_create_payload(), "impact": "第二份報告影響。"})
    assert first.report_id == "20261210T081530Z-aaaaaaaaaaaa"
    assert second.report_id == "20261210T081530Z-bbbbbbbbbbbb"
    assert Path(first.path).read_bytes() == first_bytes
    assert (
        Path(second.path)
        .read_text(encoding="utf-8")
        .startswith(f"# Bug report {second.report_id}\n")
    )

    race_ids = iter(["cccccccccccc", "dddddddddddd"])
    monkeypatch.setattr(issue_logs, "_next_short_id", lambda: next(race_ids))
    real_link = os.link
    fail_once = {"done": False}

    def flaky_link(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
        if not fail_once["done"]:
            fail_once["done"] = True
            raise FileExistsError("simulated concurrent link collision")
        return real_link(src, dst, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)

    monkeypatch.setattr(os, "link", flaky_link)
    third = create_report({**_valid_create_payload(), "impact": "發布碰撞重試。"})
    assert third.report_id == "20261210T081530Z-dddddddddddd"
    assert (
        Path(third.path)
        .read_text(encoding="utf-8")
        .startswith(f"# Bug report {third.report_id}\n")
    )
    assert list(Path(third.path).parent.glob(".tmp-*")) == []


def test_cross_month_append_updates_original_month_file(
    isolated_account: Path, monkeypatch: pytest.MonkeyPatch
):
    current_time = {"now": datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)}
    monkeypatch.setattr(issue_logs, "_utc_now", lambda: current_time["now"])
    monkeypatch.setattr(issue_logs, "_next_short_id", lambda: "4bc9a27e12af")

    created = create_report(_valid_create_payload())
    assert "/2026-12/" in created.path

    current_time["now"] = datetime(2027, 1, 5, 10, 0, 0, tzinfo=UTC)
    updated = add_report_update(
        {"report_id": created.report_id, "action_taken": "隔月追加查證結果。"}
    )
    assert updated == created
    assert not (
        isolated_account / ".drydock-agents" / "bug-reports" / "2027-01"
    ).exists()
    text = Path(created.path).read_text(encoding="utf-8")
    assert (
        "## 補充 2027-01-05T10:00:00Z\n\n### 3. main agent 如何處理？\n> 隔月追加查證結果。\n"
        in text
    )


def test_invalid_inputs_do_not_create_root_or_modify_existing(isolated_account: Path):
    with pytest.raises(ReportError) as create_err:
        create_report({"what_happened": "missing rest"})
    assert create_err.value.code == "invalid_report"
    assert not (isolated_account / ".drydock-agents").exists()

    created = create_report(_valid_create_payload())
    before = Path(created.path).read_bytes()
    with pytest.raises(ReportError) as add_err:
        add_report_update({"report_id": created.report_id})
    assert add_err.value.code == "invalid_report"
    assert Path(created.path).read_bytes() == before


def test_add_missing_root_month_or_file_returns_report_not_found(
    isolated_account: Path,
):
    with pytest.raises(ReportError) as missing_root:
        add_report_update({"report_id": VALID_REPORT_ID, "impact": "x"})
    assert missing_root.value.code == "report_not_found"
    assert missing_root.value.exit_code == 1
    assert missing_root.value.fields == []
    assert not (isolated_account / ".drydock-agents").exists()

    created = create_report(_valid_create_payload())
    with pytest.raises(ReportError) as missing_month:
        add_report_update({"report_id": "20250101T000000Z-4bc9a27e12af", "impact": "x"})
    assert missing_month.value.code == "report_not_found"

    Path(created.path).unlink()
    with pytest.raises(ReportError) as missing_file:
        add_report_update({"report_id": created.report_id, "impact": "x"})
    assert missing_file.value.code == "report_not_found"


def test_symlinks_rejected_without_touching_outside_files(
    isolated_account: Path, tmp_path: Path
):
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir(mode=0o700)
    outside_file = outside_dir / "target.md"
    outside_file.write_text("outside content\n", encoding="utf-8")
    outside_file.chmod(0o600)

    profile_dir = isolated_account / ".drydock-agents"
    profile_dir.symlink_to(outside_dir)
    with pytest.raises(ReportError) as profile_link:
        create_report(_valid_create_payload())
    assert profile_link.value.code == "report_storage_failed"
    profile_dir.unlink()

    profile_dir.mkdir(mode=0o700)
    reports_dir = profile_dir / "bug-reports"
    reports_dir.symlink_to(outside_dir)
    with pytest.raises(ReportError) as reports_link:
        create_report(_valid_create_payload())
    assert reports_link.value.code == "report_storage_failed"
    reports_dir.unlink()

    created = create_report(_valid_create_payload())
    report_path = Path(created.path)
    month_dir = report_path.parent
    report_path.unlink()
    report_path.symlink_to(outside_file)
    with pytest.raises(ReportError) as file_link:
        add_report_update({"report_id": created.report_id, "impact": "blocked"})
    assert file_link.value.code == "report_storage_failed"
    assert outside_file.read_text(encoding="utf-8") == "outside content\n"

    report_path.unlink()
    report_path.symlink_to(outside_dir / "missing.md")
    with pytest.raises(ReportError) as dangling_link:
        add_report_update({"report_id": created.report_id, "impact": "blocked"})
    assert dangling_link.value.code == "report_storage_failed"
    report_path.unlink()

    month_dir.rmdir()
    month_dir.symlink_to(outside_dir)
    with pytest.raises(ReportError) as month_link:
        add_report_update({"report_id": created.report_id, "impact": "blocked"})
    assert month_link.value.code == "report_storage_failed"


def test_insecure_permissions_wrong_type_owner_and_lock_errors(
    isolated_account: Path, monkeypatch: pytest.MonkeyPatch
):
    created = create_report(_valid_create_payload())
    report_path = Path(created.path)
    month_dir = report_path.parent
    reports_dir = month_dir.parent

    for bad_mode in (0o644, 0o400, 0o700):
        report_path.chmod(bad_mode)
        with pytest.raises(ReportError) as bad_file_mode:
            add_report_update({"report_id": created.report_id, "impact": "blocked"})
        assert bad_file_mode.value.code == "report_storage_failed"
    report_path.chmod(0o600)

    month_dir.chmod(0o755)
    with pytest.raises(ReportError) as bad_month_mode:
        add_report_update({"report_id": created.report_id, "impact": "blocked"})
    assert bad_month_mode.value.code == "report_storage_failed"
    month_dir.chmod(0o700)

    reports_dir.chmod(0o755)
    with pytest.raises(ReportError) as bad_root_mode:
        create_report(_valid_create_payload())
    assert bad_root_mode.value.code == "report_storage_failed"
    reports_dir.chmod(0o700)

    report_path.unlink()
    report_path.mkdir(mode=0o700)
    with pytest.raises(ReportError) as dir_as_report:
        add_report_update({"report_id": created.report_id, "impact": "blocked"})
    assert dir_as_report.value.code == "report_storage_failed"
    report_path.rmdir()

    created_again = create_report(_valid_create_payload())
    real_fstat = os.fstat

    def foreign_owner(fd: int):
        info = real_fstat(fd)
        return os.stat_result(
            (
                info.st_mode,
                info.st_ino,
                info.st_dev,
                info.st_nlink,
                info.st_uid + 1,
                info.st_gid,
                info.st_size,
                info.st_atime,
                info.st_mtime,
                info.st_ctime,
            )
        )

    monkeypatch.setattr(os, "fstat", foreign_owner)
    with pytest.raises(ReportError) as wrong_owner:
        add_report_update({"report_id": created_again.report_id, "impact": "blocked"})
    assert wrong_owner.value.code == "report_storage_failed"
    monkeypatch.setattr(os, "fstat", real_fstat)

    def broken_flock(*_args):
        raise OSError("lock unavailable")

    monkeypatch.setattr(fcntl, "flock", broken_flock)
    with pytest.raises(ReportError) as lock_failed:
        add_report_update({"report_id": created_again.report_id, "impact": "blocked"})
    assert lock_failed.value.code == "report_storage_failed"


def test_pre_publish_io_failure_leaves_original_intact_and_cleans_temp(
    isolated_account: Path, monkeypatch: pytest.MonkeyPatch
):
    created = create_report(_valid_create_payload())
    report_path = Path(created.path)
    before = report_path.read_bytes()

    def failing_fsync(_fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", failing_fsync)
    with pytest.raises(ReportError) as create_io_err:
        create_report({**_valid_create_payload(), "impact": "should not publish"})
    assert create_io_err.value.code == "report_storage_failed"
    assert list(report_path.parent.iterdir()) == [report_path]

    monkeypatch.undo()
    monkeypatch.setattr(profiles, "account_home", lambda: isolated_account)

    def failing_replace(*_args, **_kwargs) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(ReportError) as add_io_err:
        add_report_update({"report_id": created.report_id, "impact": "must not apply"})
    assert add_io_err.value.code == "report_storage_failed"
    assert report_path.read_bytes() == before
    assert list(report_path.parent.iterdir()) == [report_path]
