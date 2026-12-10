import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from drydock_agents.core.issue_logs import (
    AddReportUpdate,
    CreateReport,
    ReportError,
    ReportReceipt,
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
