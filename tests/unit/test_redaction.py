import time

import pytest

from drydock_agents.core.redaction import (
    native_credential_line,
    redact_authorization_headers,
    redact_native_detail,
)

COMPOSITE_INPUT = (
    "curl -u demo:EXAMPLE_ONE "
    '"https://demo:EXAMPLE_TWO@svc.test/a?page=2&access_token=EXAMPLE_THREE" '
    '--password "EXAMPLE FOUR" --max-tokens 100'
)
COMPOSITE_EXPECTED = (
    "curl -u [redacted] "
    '"https://[redacted]@svc.test/a?page=2&access_token=[redacted]" '
    "--password [redacted] --max-tokens 100"
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param("", "", id="empty_string"),
        pytest.param(COMPOSITE_INPUT, COMPOSITE_EXPECTED, id="composite_acceptance"),
        pytest.param(
            'client --password "EXAMPLE TWO" --max-tokens 100',
            "client --password [redacted] --max-tokens 100",
            id="handoff_quoted_password",
        ),
        pytest.param(
            "Authorization: Bearer EXAMPLE",
            "Authorization: [redacted]",
            id="line_authorization_header",
        ),
        pytest.param(
            "\taUtHoRiZaTiOn:\tBearer sk-1234567890\t \r\nX-Request-ID: keep-1\r\n",
            "\taUtHoRiZaTiOn:\t[redacted]\t \r\nX-Request-ID: keep-1\r\n",
            id="mixed_case_authorization_overlap_crlf_trailing_ws",
        ),
        pytest.param(
            "Proxy-Authorization: Basic EXAMPLE\nCookie: a=1; b=2\nSet-Cookie: sid=EXAMPLE; HttpOnly\nX-API-Key: EXAMPLE_KEY",
            "Proxy-Authorization: [redacted]\nCookie: [redacted]\nSet-Cookie: [redacted]\nX-API-Key: [redacted]",
            id="line_structured_headers",
        ),
        pytest.param(
            'curl -H "Authorization: Bearer EXAMPLE" -H "X-Request-ID: keep-id" --max-tokens 100',
            'curl -H "Authorization: [redacted]" -H "X-Request-ID: keep-id" --max-tokens 100',
            id="quoted_header_preserves_quotes_and_options",
        ),
        pytest.param(
            "curl -H 'Proxy-Authorization: Basic EXAMPLE' -H 'Cookie: sid=EXAMPLE; theme=dark'",
            "curl -H 'Proxy-Authorization: [redacted]' -H 'Cookie: [redacted]'",
            id="single_quoted_headers",
        ),
        pytest.param(
            'curl -H "Authorization: Bearer \\"EXAMPLE\\"" --max-tokens 100',
            'curl -H "Authorization: [redacted]" --max-tokens 100',
            id="quoted_header_escaped_quotes",
        ),
        pytest.param(
            'curl -H "aUtHoRiZaTiOn: Bearer EXAMPLE\nnext line',
            'curl -H "aUtHoRiZaTiOn: [redacted]\nnext line',
            id="quoted_header_unclosed_to_eol",
        ),
        pytest.param(
            "Rejected Bearer EXAMPLE_ONE and Basic EXAMPLE_TWO.",
            "Rejected [redacted authorization] and [redacted authorization]",
            id="standalone_bearer_and_basic",
        ),
        pytest.param(
            '{"access_token": "EXAMPLE_ONE", "refresh_token": "EXAMPLE_TWO", "id_token": "EXAMPLE_THREE", "session_id": "keep-session"}',
            '{"access_token": [redacted], "refresh_token": [redacted], "id_token": [redacted], "session_id": "keep-session"}',
            id="json_diagnostic_fields_preserve_session_id",
        ),
        pytest.param(
            '{"api_key": EXAMPLE, "other": 1}',
            '{"api_key": [redacted], "other": 1}',
            id="json_bare_field_stops_at_comma",
        ),
        pytest.param(
            "With api_key=EXAMPLE, password= EXAMPLE_TWO and apikey: EXAMPLE_THREE; session_token=EXAMPLE_FOUR",
            "With api_key=[redacted], password= [redacted] and apikey: [redacted]; session_token=[redacted]",
            id="diagnostic_fields_space_after_equals_and_delimiters",
        ),
        pytest.param(
            "session_id=abc key_id=k1 token_count=5 max_tokens=100 input_tokens=11 cache_key=keep primary_key=keep",
            "session_id=abc key_id=k1 token_count=5 max_tokens=100 input_tokens=11 cache_key=keep primary_key=keep",
            id="non_sensitive_names_and_lowercase_suffixes_preserved",
        ),
        pytest.param(
            "SERVICE_TOKEN=EXAMPLE CACHE_KEY=EXAMPLE_TWO MYTOKEN=EXAMPLE_THREE FOOSECRET=EXAMPLE_FOUR DB_PWD=EXAMPLE_FIVE PWD=/fixture OLDPWD=/old",
            "SERVICE_TOKEN=[redacted] CACHE_KEY=[redacted] MYTOKEN=[redacted] FOOSECRET=[redacted] DB_PWD=[redacted] PWD=/fixture OLDPWD=/old",
            id="uppercase_env_vars_including_no_underscore_and_exclusions",
        ),
        pytest.param(
            "MYTOKEN=a,b)c]d}e SERVICE_TOKEN=x,y)z cmd",
            "MYTOKEN=[redacted] SERVICE_TOKEN=[redacted] cmd",
            id="shell_env_bare_values_with_comma_and_brackets",
        ),
        pytest.param(
            "DBPASSWORD=ONE MYPASSWD=TWO MYCREDENTIALS=THREE SESSION_ID=keep KEY_ID=keep MAX_TOKENS=100 TOKEN_COUNT=5",
            "DBPASSWORD=[redacted] MYPASSWD=[redacted] MYCREDENTIALS=[redacted] SESSION_ID=keep KEY_ID=keep MAX_TOKENS=100 TOKEN_COUNT=5",
            id="uppercase_env_additional_suffixes_and_preserved_upper",
        ),
        pytest.param(
            'client --api-key=EXAMPLE --session-token EXAMPLE_TWO --client-secret "a \\"b\\" c" --input-tokens 10 --token-count 5 --session-id s1 --key-id k1',
            "client --api-key=[redacted] --session-token [redacted] --client-secret [redacted] --input-tokens 10 --token-count 5 --session-id s1 --key-id k1",
            id="long_flags_space_equals_escaped_quotes_and_preserved",
        ),
        pytest.param(
            "client --password a,b)c]d}e --api-key=x,y)z --max-tokens 100",
            "client --password [redacted] --api-key=[redacted] --max-tokens 100",
            id="shell_long_flags_bare_values_with_comma_and_brackets",
        ),
        pytest.param(
            'client --password "unclosed secret value\r\nnext line',
            "client --password [redacted]\r\nnext line",
            id="long_flag_unclosed_quote_crlf",
        ),
        pytest.param(
            "client --use-token --max-tokens 100",
            "client --use-token --max-tokens 100",
            id="boolean_token_flag_does_not_eat_next_flag",
        ),
        pytest.param(
            'curl -u demo:EXAMPLE_ONE -u "demo:EXAMPLE TWO" --user=demo:EXAMPLE_THREE --user demo:a,b)c docker run -u 1000:1000',
            "curl -u [redacted] -u [redacted] --user=[redacted] --user [redacted] docker run -u [redacted]",
            id="user_flags_redacted",
        ),
        pytest.param(
            "python -u script.py && git push -u origin main && tool -u https://svc.test/a && curl -u demo:",
            "python -u script.py && git push -u origin main && tool -u https://svc.test/a && curl -u demo:",
            id="user_flags_preserved_cases",
        ),
        pytest.param(
            "https://demo:EXAMPLE@svc.test:8443/a ssh://git@svc.test:2222/a https://demo:@svc.test/a",
            "https://[redacted]@svc.test:8443/a ssh://git@svc.test:2222/a https://demo:@svc.test/a",
            id="url_userinfo_redacted_and_preserved",
        ),
        pytest.param(
            "https://svc.test/a?access_token=EXAMPLE_ONE&page=2&access_token=EXAMPLE_TWO&client_secret=YWJjZA==#top",
            "https://svc.test/a?access_token=[redacted]&page=2&access_token=[redacted]&client_secret=[redacted]#top",
            id="url_query_sensitive_duplicates_base64_and_fragment",
        ),
        pytest.param(
            "?access_token=EXAMPLE&page=2#top",
            "?access_token=[redacted]&page=2#top",
            id="bare_query_without_scheme_preserves_following_params",
        ),
        pytest.param(
            'GET /v1/items?access_token=ONE&page=2&access_token=TWO#top HTTP/1.1 "?api_key=THREE&page=3" Why? api_key=FOUR',
            'GET /v1/items?access_token=[redacted]&page=2&access_token=[redacted]#top HTTP/1.1 "?api_key=[redacted]&page=3" Why? api_key=[redacted]',
            id="relative_path_and_quoted_bare_queries",
        ),
        pytest.param(
            "(https://svc.test/a?page=2&api_key=EXAMPLE_ONE), https://svc.test/b?session_id=keep&max_tokens=10",
            "(https://svc.test/a?page=2&api_key=[redacted]), https://svc.test/b?session_id=keep&max_tokens=10",
            id="url_trailing_punctuation_and_non_sensitive_query",
        ),
        pytest.param(
            "SERVICE_TOKEN=https://demo:EXAMPLE@svc.test/a?page=2",
            "SERVICE_TOKEN=[redacted]",
            id="outer_sensitive_param_redacts_whole_url",
        ),
        pytest.param(
            '{"api_key": ["EXAMPLE_ONE", "EXAMPLE_TWO"], "next_key": "keep"}',
            '{"api_key": [redacted], "next_key": "keep"}',
            id="json_array_value_redacted_without_swallowing_next_key",
        ),
        pytest.param(
            '{"credentials": {"token": "ONE", "nested": ["TWO"]}, "next_key": "keep"}',
            '{"credentials": [redacted], "next_key": "keep"}',
            id="json_object_value_redacted_without_swallowing_next_key",
        ),
        pytest.param(
            '{"api_key": [], "next_key": "keep"}',
            '{"api_key": [], "next_key": "keep"}',
            id="json_empty_array_preserved",
        ),
        pytest.param(
            '{"api_key": [\n  "EXAMPLE_ONE",\n  "EXAMPLE_TWO"\nNarrative line stays intact.\nnext_key: keep',
            '{"api_key": [redacted]\nNarrative line stays intact.\nnext_key: keep',
            id="truncated_multiline_json_array_preserves_following_prose_and_diagnostics",
        ),
        pytest.param(
            '{"credentials": {\n  "user": "demo",\n  "secret": "EXAMPLE"\nNarrative line stays intact.',
            '{"credentials": [redacted]\nNarrative line stays intact.',
            id="truncated_multiline_json_object_preserves_following_prose",
        ),
        pytest.param(
            '{"api_key": [\n  "EXAMPLE_ONE"\n  "next_key": "keep"',
            '{"api_key": [redacted]\n  "next_key": "keep"',
            id="truncated_multiline_json_array_stops_before_next_key",
        ),
        pytest.param(
            '{"api_key":\n  "EXAMPLE",\n  "next_key": "keep"}\n{"api_key"\n  : [\n    "ONE",\n    "TWO"\n  ],\n  "next_key": "keep"}\napi_key:\n  EXAMPLE\nnext_key: keep',
            '{"api_key":\n  [redacted],\n  "next_key": "keep"}\n{"api_key"\n  : [redacted],\n  "next_key": "keep"}\napi_key:\n  [redacted]\nnext_key: keep',
            id="multiline_field_separator_and_values_preserve_next_key",
        ),
        pytest.param(
            '{"api_key":\n  "next_key": "keep"}\napi_key=\nnext_key=keep',
            '{"api_key":\n  "next_key": "keep"}\napi_key=\nnext_key=keep',
            id="empty_multiline_field_does_not_swallow_next_key",
        ),
        pytest.param(
            'password=ab"cd next api_key=foo\'bar, status=401 client --password a"b"c --max-tokens 100',
            "password=[redacted] next api_key=[redacted], status=401 client --password [redacted] --max-tokens 100",
            id="bare_values_with_embedded_quotes_do_not_leak_suffix",
        ),
        pytest.param(
            '{"cmd": "client --password EXAMPLE"} ["--api-key=EXAMPLE"]',
            '{"cmd": "client --password [redacted]"} ["--api-key=[redacted]"]',
            id="quoted_command_containers_preserve_closing_quotes",
        ),
        pytest.param(
            "client --no-password https://svc.test/a --no-token status --no-password=false host.test",
            "client --no-password https://svc.test/a --no-token status --no-password=false host.test",
            id="negative_boolean_flags_preserve_next_argument",
        ),
        pytest.param(
            "https://outer.test/r?next=https://demo:EXAMPLE@svc.test/a?access_token=SECRET&page=2",
            "https://outer.test/r?next=https://[redacted]@svc.test/a?access_token=[redacted]&page=2",
            id="nested_plaintext_url_inside_general_query_value",
        ),
        pytest.param(
            "?next=https://demo:EXAMPLE@svc.test/a?access_token=SECRET&page=2",
            "?next=https://[redacted]@svc.test/a?access_token=[redacted]&page=2",
            id="nested_plaintext_url_inside_bare_query_value",
        ),
        pytest.param(
            'Authorization:   \napi_key=\n\nnext\n--api-key= --max-tokens 100\n--password ""\nhttps://svc.test/a?access_token=&page=2\n?access_token=&page=2#top',
            'Authorization:   \napi_key=\n\nnext\n--api-key= --max-tokens 100\n--password ""\nhttps://svc.test/a?access_token=&page=2\n?access_token=&page=2#top',
            id="empty_values_preserved_without_eating_neighbors",
        ),
        pytest.param(
            "Found sk-1234567890 and AIzaSyFakeKey12345678901234 🌱  ",
            "Found [redacted] and [redacted] 🌱  ",
            id="key_prefixes_unicode_and_trailing_spaces",
        ),
        pytest.param(
            "Authorization: [redacted]\nAuthorization: [redacted authorization]\n--password [redacted]\napi_key=[redacted authorization]\n[redacted authorization]",
            "Authorization: [redacted]\nAuthorization: [redacted]\n--password [redacted]\napi_key=[redacted]\n[redacted authorization]",
            id="existing_redaction_markers_produce_no_residue",
        ),
        pytest.param(
            "token=Bearer sk-1234567890 --secret Bearer EXAMPLE",
            "token=[redacted] --secret [redacted]",
            id="field_or_flag_with_bearer_value_is_idempotent",
        ),
    ],
)
def test_redact_native_detail_table_and_idempotency(raw: str, expected: str):
    redacted = redact_native_detail(raw)
    assert redacted == expected
    assert redact_native_detail(redacted) == expected
    assert redact_authorization_headers(redacted) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", ""),
        ("Authorization: Bearer EXAMPLE", "Authorization: [redacted]"),
        (
            "\taUtHoRiZaTiOn:\tBearer EXAMPLE\t \r\nCookie: keep-cookie\r\napi_key=keep-key\r\n",
            "\taUtHoRiZaTiOn:\t[redacted]\t \r\nCookie: keep-cookie\r\napi_key=keep-key\r\n",
        ),
        (
            "Inline Authorization: Bearer EXAMPLE stays untouched",
            "Inline Authorization: Bearer EXAMPLE stays untouched",
        ),
        ("Authorization:   \nnext", "Authorization:   \nnext"),
    ],
)
def test_redact_authorization_headers_only_touches_line_start(raw: str, expected: str):
    redacted = redact_authorization_headers(raw)
    assert redacted == expected
    assert redact_authorization_headers(redacted) == expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("  api_key=EXAMPLE", True),
        ('{"access_token": "EXAMPLE"}', True),
        (', "client_secret": "EXAMPLE"', True),
        ("  Authorization: Bearer EXAMPLE", True),
        ("  Proxy-Authorization: Basic EXAMPLE", True),
        ("  Cookie: sid=EXAMPLE", True),
        ("  X-API-Key: EXAMPLE", True),
        ("  Bearer EXAMPLE", True),
        ("  SERVICE_TOKEN=EXAMPLE", True),
        ("  MYTOKEN=EXAMPLE", True),
        ("  CACHE_KEY=EXAMPLE", True),
        ("  PWD=/fixture", False),
        ('{"session_id": "abc"}', False),
        ('{"max_tokens": 100}', False),
        ("The following is a literal example in the answer.", False),
        ("", False),
    ],
)
def test_native_credential_line(line: str, expected: bool):
    assert native_credential_line(line) is expected


def test_redaction_avoids_quadratic_blowup():
    long_word = "a" * 50_000
    many_parens_url = "https://svc.test/a?access_token=EXAMPLE" + (")" * 5_000)
    many_urls = " ".join(
        f"https://svc.test/{i}?page={i}&access_token=EXAMPLE_{i}" for i in range(400)
    )
    deep_nested_url = (
        "https://outer.test/r?" + "next=https://inner.test/r?" * 300 + "page=1"
    )
    many_json_arrays = (
        "[" + ",".join('{"api_key":["EX"],"ok":1}' for _ in range(2_000)) + "]"
    )
    many_unclosed_containers = (
        "\n".join(f'api_key: ["EX_{i}"' for i in range(2_000))
        + "\nTrailing prose stays intact."
    )
    started = time.monotonic()
    assert redact_native_detail(long_word) == long_word
    assert redact_native_detail(many_parens_url) == (
        "https://svc.test/a?access_token=[redacted]" + (")" * 5_000)
    )
    redacted_many = redact_native_detail(many_urls)
    assert "EXAMPLE_" not in redacted_many
    assert "page=399" in redacted_many
    assert redact_native_detail(deep_nested_url) == deep_nested_url
    redacted_arrays = redact_native_detail(many_json_arrays)
    assert '"EX"' not in redacted_arrays
    assert redacted_arrays.count('"ok":1') == 2_000
    redacted_unclosed = redact_native_detail(many_unclosed_containers)
    assert "EX_" not in redacted_unclosed
    assert redacted_unclosed.endswith("\nTrailing prose stays intact.")
    assert time.monotonic() - started < 2.0
