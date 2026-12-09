import re
from bisect import bisect_right

_REDACTED = "[redacted]"
_REDACTED_AUTHORIZATION = "[redacted authorization]"
_MAX_URL_NESTING = 4

_SENSITIVE_NAMES = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "api_key",
        "apikey",
        "password",
        "passwd",
        "secret",
        "credential",
        "credentials",
        "authorization",
    }
)
_SENSITIVE_SUFFIXES = (
    "_token",
    "_api_key",
    "_apikey",
    "_password",
    "_passwd",
    "_secret",
    "_credential",
    "_credentials",
)
_SENSITIVE_HEADER_NAMES = frozenset(
    {
        "authorization",
        "proxy_authorization",
        "cookie",
        "set_cookie",
        "x_api_key",
    }
)
_UPPER_ENV_EXCLUDED = frozenset({"PWD", "OLDPWD"})
_UPPER_ENV_SUFFIXES = (
    "TOKEN",
    "SECRET",
    "KEY",
    "PASSWORD",
    "PASSWD",
    "CREDENTIALS",
    "_PWD",
)

_URL_SCHEME_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+.-"
)
_URL_STOP_CHARS = frozenset(" \t\r\n\"'<>")
_SHELL_BARE_STOP_CHARS = frozenset(" \t\r\n")
_FIELD_BARE_STOP_CHARS = frozenset(" \t\r\n,;}]")
_QUOTE_BOUNDARY_AFTER = frozenset(" \t\r\n,;}])")
_AUTH_TOKEN_STOP_CHARS = frozenset(" \t\r\n,;\"'()[]{}")

_LINE_BREAK_PATTERN = re.compile(r"[\r\n]")
_LINE_HEADER_PATTERN = re.compile(
    r"^[ \t]*([A-Za-z][A-Za-z0-9-]*)[ \t]*:[ \t]*([^ \t\r\n](?:[^\r\n]*[^ \t\r\n])?)",
    re.MULTILINE,
)
_QUOTED_HEADER_PREFIX = re.compile(r"[ \t]*([A-Za-z][A-Za-z0-9-]*)[ \t]*:[ \t]*")
_FLAG_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])(?:(-u)([ \t]+)|(--[A-Za-z][A-Za-z0-9_-]*)(?:(=)|([ \t]+)))"
)
_FIELD_PATTERN = re.compile(
    r"""(?<![A-Za-z0-9_-])(?:(["'])([A-Za-z][A-Za-z0-9_-]*)\1|([A-Za-z][A-Za-z0-9_-]*))([ \t]*(?:\r?\n[ \t]*)?)([:=])"""
)
_NEXT_FIELD_START = re.compile(
    r"""(?:(["'])[A-Za-z][A-Za-z0-9_-]*\1|[A-Za-z][A-Za-z0-9_-]*)[ \t]*(?:\r?\n[ \t]*)?[:=]"""
)
_UNCLOSED_ARRAY_VALUE = re.compile(r"""(?:["'\[{0-9-]|(?:true|false|null)\b)""")
_UNCLOSED_OBJECT_PROPERTY = re.compile(r"""["'][A-Za-z0-9_.-]+["'][ \t]*:""")
_STANDALONE_AUTH_PREFIX = re.compile(
    r"(?<![A-Za-z0-9_-])(?:bearer|basic)[ \t]+",
    re.IGNORECASE,
)
_KEY_PREFIX_PATTERN = re.compile(r"\b(?:sk-[\w-]{8,}|AIza[\w-]{20,})\b")
_CREDENTIAL_LINE_PREFIX = re.compile(r"[ \t]*(?:[{,][ \t]*)?")
_CREDENTIAL_LINE_FIELD = re.compile(
    r"""(?:(["'])([A-Za-z][A-Za-z0-9_-]*)\1|([A-Za-z][A-Za-z0-9_-]*))[ \t]*([:=])"""
)
_CREDENTIAL_LINE_AUTH = re.compile(
    r"""(?:bearer|basic)[ \t]+[^\s,;"']+""",
    re.IGNORECASE,
)

# Half-open text slice (start, end, priority, replacement).
# Lower priority wins when overlapping spans share a start or merge:
# 0 = URLs & headers, 1 = CLI flags, 2 = env/diagnostic fields,
# 3 = standalone Bearer/Basic, 4 = native key prefixes.
type _Span = tuple[int, int, int, str]


def _normalize_name(name: str, *, strip_flag_prefix: bool = False) -> str:
    if strip_flag_prefix and name.startswith("--"):
        name = name[2:]
    return name.lower().replace("-", "_")


def _is_sensitive_name(normalized: str) -> bool:
    return (
        normalized in _SENSITIVE_NAMES
        or normalized.endswith(_SENSITIVE_SUFFIXES)
        or normalized.endswith(("api_key", "apikey"))
    )


def _is_sensitive_header_name(name: str) -> bool:
    normalized = _normalize_name(name)
    return normalized in _SENSITIVE_HEADER_NAMES or _is_sensitive_name(normalized)


def _is_http_header_name(name: str) -> bool:
    normalized = _normalize_name(name)
    if normalized in _SENSITIVE_HEADER_NAMES:
        return True
    return "-" in name and _is_sensitive_name(normalized)


def _is_upper_env_identifier(name: str) -> bool:
    return "-" not in name and name.isupper()


def _is_sensitive_upper_env(name: str) -> bool:
    if name in _UPPER_ENV_EXCLUDED:
        return False
    return name.endswith(_UPPER_ENV_SUFFIXES)


def _inside_ranges(pos: int, starts: list[int], ends: list[int]) -> bool:
    idx = bisect_right(starts, pos) - 1
    return idx >= 0 and pos < ends[idx]


def _scan_marker(text: str, pos: int) -> int | None:
    if text.startswith(_REDACTED_AUTHORIZATION, pos):
        return pos + len(_REDACTED_AUTHORIZATION)
    if text.startswith(_REDACTED, pos):
        return pos + len(_REDACTED)
    return None


def _scan_quoted(text: str, pos: int) -> tuple[int, bool]:
    quote = text[pos]
    i = pos + 1
    length = len(text)
    while i < length and text[i] not in ("\r", "\n"):
        if text[i] == "\\" and i + 1 < length and text[i + 1] not in ("\r", "\n"):
            i += 2
            continue
        if text[i] == quote:
            return i + 1, True
        i += 1
    return i, False


def _line_end(text: str, pos: int) -> int:
    match = _LINE_BREAK_PATTERN.search(text, pos)
    return match.start() if match is not None else len(text)


def _build_container_ends(text: str) -> dict[int, int]:
    """Index balanced `[...]` and `{...}` end offsets in one amortized O(n) pass."""
    ends: dict[int, int] = {}
    stack: list[tuple[int, str]] = []
    open_brackets = 0
    open_braces = 0
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if ch == '"' or (ch == "'" and (i == 0 or not text[i - 1].isalnum())):
            i, _closed = _scan_quoted(text, i)
            continue
        if ch == "[":
            stack.append((i, "]"))
            open_brackets += 1
        elif ch == "{":
            stack.append((i, "}"))
            open_braces += 1
        elif ch == "]" and open_brackets > 0:
            while stack:
                open_pos, expected = stack.pop()
                if expected == "]":
                    open_brackets -= 1
                    ends[open_pos] = i + 1
                    break
                open_braces -= 1
        elif ch == "}" and open_braces > 0:
            while stack:
                open_pos, expected = stack.pop()
                if expected == "}":
                    open_braces -= 1
                    ends[open_pos] = i + 1
                    break
                open_brackets -= 1
        i += 1
    return ends


def _scan_unclosed_container(text: str, pos: int) -> int:
    """Consume an unclosed JSON container over its line and indented JSON continuations only."""
    opener = text[pos]
    end = _line_end(text, pos)
    length = len(text)
    while end < length:
        next_line = end + (
            2 if text[end] == "\r" and end + 1 < length and text[end + 1] == "\n" else 1
        )
        content_pos = next_line
        while content_pos < length and text[content_pos] in (" ", "\t"):
            content_pos += 1
        if (
            content_pos == next_line
            or content_pos >= length
            or text[content_pos] in ("\r", "\n")
        ):
            break
        if opener == "[":
            if not _UNCLOSED_ARRAY_VALUE.match(
                text, content_pos
            ) or _NEXT_FIELD_START.match(text, content_pos):
                break
        elif not _UNCLOSED_OBJECT_PROPERTY.match(text, content_pos):
            break
        end = _line_end(text, content_pos)
    return end


def _scan_value(
    text: str,
    pos: int,
    *,
    stop_chars: frozenset[str],
    container_ends: dict[int, int] | None = None,
) -> tuple[int, int, str] | None:
    length = len(text)
    if pos >= length or text[pos] in " \t\r\n":
        return None
    if (marker_end := _scan_marker(text, pos)) is not None:
        return pos, marker_end, text[pos:marker_end]
    if text[pos] in ('"', "'"):
        end, closed = _scan_quoted(text, pos)
        inner_end = end - 1 if closed else end
        if inner_end <= pos + 1:
            return None
        return pos, end, text[pos + 1 : inner_end]
    if container_ends is not None and text[pos] in ("[", "{"):
        if (end := container_ends.get(pos)) is not None:
            if not text[pos + 1 : end - 1].strip():
                return None
            return pos, end, text[pos:end]
        end = _scan_unclosed_container(text, pos)
        return pos, end, text[pos:end]
    i = pos
    while i < length:
        ch = text[i]
        if ch in stop_chars:
            break
        if ch in ('"', "'") and (
            i + 1 >= length or text[i + 1] in _QUOTE_BOUNDARY_AFTER
        ):
            break
        i += 1
    if i == pos:
        return None
    return pos, i, text[pos:i]


def _trim_url_end(text: str, url_start: int, url_end: int) -> int:
    if text[url_end - 1] not in ",;)]}":
        return url_end
    segment = text[url_start:url_end]
    parens = segment.count(")") - segment.count("(")
    brackets = segment.count("]") - segment.count("[")
    braces = segment.count("}") - segment.count("{")
    while url_end > url_start:
        ch = text[url_end - 1]
        if ch in (",", ";"):
            url_end -= 1
        elif ch == ")" and parens > 0:
            parens -= 1
            url_end -= 1
        elif ch == "]" and brackets > 0:
            brackets -= 1
            url_end -= 1
        elif ch == "}" and braces > 0:
            braces -= 1
            url_end -= 1
        else:
            break
    return url_end


def _collect_query_spans(
    text: str,
    query_start: int,
    before_frag: int,
    spans: list[_Span],
    *,
    depth: int = 0,
    covered_starts: list[int] | None = None,
    covered_ends: list[int] | None = None,
) -> None:
    pos = query_start
    while pos <= before_frag:
        amp_idx = text.find("&", pos, before_frag)
        seg_end = amp_idx if amp_idx != -1 else before_frag
        eq_idx = text.find("=", pos, seg_end)
        if eq_idx != -1:
            param_name = text[pos:eq_idx]
            val_start = eq_idx + 1
            if val_start < seg_end:
                if _is_sensitive_name(_normalize_name(param_name)):
                    spans.append((val_start, seg_end, 0, _REDACTED))
                elif depth < _MAX_URL_NESTING:
                    sep_idx = text.find("://", val_start, seg_end)
                    if sep_idx != -1:
                        scheme_start = sep_idx
                        while (
                            scheme_start > val_start
                            and text[scheme_start - 1] in _URL_SCHEME_CHARS
                        ):
                            scheme_start -= 1
                        if (
                            scheme_start < sep_idx
                            and text[scheme_start].isascii()
                            and text[scheme_start].isalpha()
                            and not (
                                covered_starts is not None
                                and covered_ends is not None
                                and _inside_ranges(
                                    scheme_start, covered_starts, covered_ends
                                )
                            )
                        ):
                            _collect_url_spans(
                                text,
                                sep_idx + 3,
                                seg_end,
                                spans,
                                depth=depth + 1,
                            )
        if amp_idx == -1:
            break
        pos = amp_idx + 1


def _collect_url_spans(
    text: str, scheme_end: int, url_end: int, spans: list[_Span], *, depth: int = 0
) -> None:
    auth_end = url_end
    for delim in ("/", "?", "#"):
        idx = text.find(delim, scheme_end, auth_end)
        if idx != -1:
            auth_end = idx
    at_idx = text.rfind("@", scheme_end, auth_end)
    if at_idx != -1:
        userinfo = text[scheme_end:at_idx]
        if ":" in userinfo and userinfo.split(":", 1)[1] != "":
            spans.append((scheme_end, at_idx, 0, _REDACTED))
    frag_idx = text.find("#", auth_end, url_end)
    before_frag = frag_idx if frag_idx != -1 else url_end
    q_idx = text.find("?", auth_end, before_frag)
    if q_idx != -1:
        _collect_query_spans(text, q_idx + 1, before_frag, spans, depth=depth)


def _collect_urls(text: str, spans: list[_Span]) -> tuple[list[int], list[int]]:
    url_starts: list[int] = []
    url_ends: list[int] = []
    length = len(text)
    search_pos = 0
    while (sep_idx := text.find("://", search_pos)) != -1:
        scheme_start = sep_idx
        while scheme_start > 0 and text[scheme_start - 1] in _URL_SCHEME_CHARS:
            scheme_start -= 1
        if (
            scheme_start == sep_idx
            or not text[scheme_start].isascii()
            or not text[scheme_start].isalpha()
        ):
            search_pos = sep_idx + 3
            continue
        scheme_end = sep_idx + 3
        url_end = scheme_end
        while url_end < length and text[url_end] not in _URL_STOP_CHARS:
            url_end += 1
        if url_end == scheme_end:
            search_pos = url_end
            continue
        url_end = _trim_url_end(text, scheme_start, url_end)
        if url_end <= scheme_end:
            search_pos = scheme_end
            continue
        url_starts.append(scheme_start)
        url_ends.append(url_end)
        _collect_url_spans(text, scheme_end, url_end, spans)
        search_pos = url_end
    bare_ranges: list[tuple[int, int]] = []
    search_pos = 0
    while (q_idx := text.find("?", search_pos)) != -1:
        if _inside_ranges(q_idx, url_starts, url_ends):
            idx = bisect_right(url_starts, q_idx) - 1
            search_pos = url_ends[idx]
            continue
        query_start = q_idx + 1
        if (
            query_start >= length
            or text[query_start] in _URL_STOP_CHARS
            or text[query_start] in ("?", "&", "#", "=")
        ):
            search_pos = query_start
            continue
        query_end = query_start
        while query_end < length and text[query_end] not in _URL_STOP_CHARS:
            query_end += 1
        query_end = _trim_url_end(text, q_idx, query_end)
        if query_end <= query_start:
            search_pos = query_start
            continue
        frag_idx = text.find("#", query_start, query_end)
        before_frag = frag_idx if frag_idx != -1 else query_end
        if text.find("=", query_start, before_frag) == -1:
            search_pos = query_end
            continue
        bare_ranges.append((q_idx, query_end))
        _collect_query_spans(
            text,
            query_start,
            before_frag,
            spans,
            covered_starts=url_starts,
            covered_ends=url_ends,
        )
        search_pos = query_end
    if not bare_ranges:
        return url_starts, url_ends
    combined = sorted([*zip(url_starts, url_ends, strict=True), *bare_ranges])
    merged_starts: list[int] = []
    merged_ends: list[int] = []
    for start, end in combined:
        if merged_ends and start <= merged_ends[-1]:
            if end > merged_ends[-1]:
                merged_ends[-1] = end
        else:
            merged_starts.append(start)
            merged_ends.append(end)
    return merged_starts, merged_ends


def _collect_line_headers(
    text: str, spans: list[_Span], *, authorization_only: bool = False
) -> None:
    for match in _LINE_HEADER_PATTERN.finditer(text):
        name = match.group(1)
        if authorization_only:
            if name.lower() != "authorization":
                continue
        elif not _is_http_header_name(name):
            continue
        spans.append((match.start(2), match.end(2), 0, _REDACTED))


def _collect_quoted_headers(text: str, spans: list[_Span]) -> None:
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if ch in ('"', "'") and (i == 0 or not text[i - 1].isalnum()):
            end_idx, closed = _scan_quoted(text, i)
            inner_start = i + 1
            inner_end = end_idx - 1 if closed else end_idx
            if header_match := _QUOTED_HEADER_PREFIX.match(
                text, inner_start, inner_end
            ):
                if _is_http_header_name(header_match.group(1)):
                    val_start = header_match.end()
                    val_end = inner_end
                    while val_end > val_start and text[val_end - 1] in (" ", "\t"):
                        val_end -= 1
                    if val_start < val_end:
                        spans.append((val_start, val_end, 0, _REDACTED))
            i = end_idx
            continue
        i += 1


def _collect_flags(
    text: str, url_starts: list[int], url_ends: list[int], spans: list[_Span]
) -> None:
    for match in _FLAG_PATTERN.finditer(text):
        if _inside_ranges(match.start(), url_starts, url_ends):
            continue
        val_start = match.end()
        if match.group(1) is not None:
            is_user_flag = True
            space_separated = True
        else:
            normalized = _normalize_name(match.group(3), strip_flag_prefix=True)
            if normalized.startswith("no_"):
                continue
            is_user_flag = normalized == "user"
            if not is_user_flag and not _is_sensitive_name(normalized):
                continue
            space_separated = match.group(5) is not None
        if is_user_flag:
            if (
                scanned := _scan_value(
                    text, val_start, stop_chars=_SHELL_BARE_STOP_CHARS
                )
            ) is None:
                continue
            start, end, inner = scanned
            if ":" in inner and "://" not in inner and inner.split(":", 1)[1] != "":
                spans.append((start, end, 1, _REDACTED))
            continue
        if (
            space_separated
            and text.startswith("--", val_start)
            and val_start + 2 < len(text)
            and text[val_start + 2].isalpha()
        ):
            continue
        if (
            scanned := _scan_value(text, val_start, stop_chars=_SHELL_BARE_STOP_CHARS)
        ) is not None:
            spans.append((scanned[0], scanned[1], 1, _REDACTED))


def _skip_field_whitespace(text: str, pos: int, *, allow_newline: bool) -> int | None:
    length = len(text)
    while pos < length and text[pos] in (" ", "\t"):
        pos += 1
    if pos >= length:
        return None
    if text[pos] not in ("\r", "\n"):
        return pos
    if not allow_newline:
        return None
    if text[pos] == "\r" and pos + 1 < length and text[pos + 1] == "\n":
        pos += 2
    else:
        pos += 1
    while pos < length and text[pos] in (" ", "\t"):
        pos += 1
    if pos >= length or text[pos] in "\r\n,;}]":
        return None
    if text.startswith("--", pos) and pos + 2 < length and text[pos + 2].isalpha():
        return None
    if _NEXT_FIELD_START.match(text, pos):
        return None
    return pos


def _collect_assignments_and_fields(
    text: str, url_starts: list[int], url_ends: list[int], spans: list[_Span]
) -> None:
    length = len(text)
    max_field_end = 0
    container_ends: dict[int, int] | None = None
    for match in _FIELD_PATTERN.finditer(text):
        if match.start() < max_field_end or _inside_ranges(
            match.start(), url_starts, url_ends
        ):
            continue
        quoted_key = match.group(2)
        bare_key = match.group(3)
        space_before = match.group(4)
        sep = match.group(5)
        name = quoted_key or bare_key
        val_start = match.end()
        if (
            bare_key is not None
            and not space_before
            and sep == "="
            and _is_upper_env_identifier(bare_key)
            and _is_sensitive_upper_env(bare_key)
            and val_start < length
            and text[val_start] not in " \t\r\n"
        ):
            if (
                scanned := _scan_value(
                    text, val_start, stop_chars=_SHELL_BARE_STOP_CHARS
                )
            ) is not None:
                spans.append((scanned[0], scanned[1], 2, _REDACTED))
                max_field_end = max(max_field_end, scanned[1])
            continue
        if not _is_sensitive_header_name(name):
            continue
        allow_newline = not (
            quoted_key is None and sep == ":" and _is_http_header_name(name)
        )
        next_pos = _skip_field_whitespace(text, val_start, allow_newline=allow_newline)
        if next_pos is None:
            continue
        val_start = next_pos
        if text[val_start] not in ('"', "'") and (
            auth_match := _STANDALONE_AUTH_PREFIX.match(text, val_start)
        ):
            if (
                token := _scan_value(
                    text, auth_match.end(), stop_chars=_FIELD_BARE_STOP_CHARS
                )
            ) is not None:
                spans.append((val_start, token[1], 2, _REDACTED))
                max_field_end = max(max_field_end, token[1])
                continue
        # Build the shared balanced-bracket index lazily only when a sensitive
        # field actually starts with a JSON container opener (`[` or `{`).
        if text[val_start] in ("[", "{") and container_ends is None:
            container_ends = _build_container_ends(text)
        if (
            scanned := _scan_value(
                text,
                val_start,
                stop_chars=_FIELD_BARE_STOP_CHARS,
                container_ends=container_ends,
            )
        ) is not None:
            spans.append((scanned[0], scanned[1], 2, _REDACTED))
            max_field_end = max(max_field_end, scanned[1])


def _collect_standalone_auth_and_keys(text: str, spans: list[_Span]) -> None:
    length = len(text)
    for match in _STANDALONE_AUTH_PREFIX.finditer(text):
        val_start = match.end()
        if val_start >= length or text[val_start] in _AUTH_TOKEN_STOP_CHARS:
            continue
        if (marker_end := _scan_marker(text, val_start)) is not None:
            spans.append((match.start(), marker_end, 3, _REDACTED_AUTHORIZATION))
            continue
        i = val_start
        while i < length and text[i] not in _AUTH_TOKEN_STOP_CHARS:
            i += 1
        spans.append((match.start(), i, 3, _REDACTED_AUTHORIZATION))
    for match in _KEY_PREFIX_PATTERN.finditer(text):
        spans.append((match.start(), match.end(), 4, _REDACTED))


def _apply_spans(text: str, spans: list[_Span]) -> str:
    if not spans:
        return text
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0]), item[2]))
    merged: list[_Span] = []
    for start, end, priority, replacement in spans:
        if not merged:
            merged.append((start, end, priority, replacement))
            continue
        prev_start, prev_end, prev_priority, prev_replacement = merged[-1]
        if start < prev_end:
            new_end = max(prev_end, end)
            if priority < prev_priority:
                merged[-1] = (prev_start, new_end, priority, replacement)
            elif new_end > prev_end:
                merged[-1] = (prev_start, new_end, prev_priority, prev_replacement)
            continue
        merged.append((start, end, priority, replacement))
    parts: list[str] = []
    cursor = 0
    for start, end, _priority, replacement in merged:
        parts.append(text[cursor:start])
        parts.append(replacement)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def redact_authorization_headers(text: str) -> str:
    """Redact only line-start Authorization header values, preserving surrounding whitespace."""
    if not text:
        return ""
    spans: list[_Span] = []
    _collect_line_headers(text, spans, authorization_only=True)
    return _apply_spans(text, spans)


def native_credential_line(text: str) -> bool:
    """Return whether a line begins with a credential field, sensitive env assignment, or auth scheme."""
    if not text:
        return False
    prefix = _CREDENTIAL_LINE_PREFIX.match(text)
    pos = prefix.end() if prefix else 0
    if field_match := _CREDENTIAL_LINE_FIELD.match(text, pos):
        name = field_match.group(2) or field_match.group(3)
        sep = field_match.group(4)
        if _is_sensitive_header_name(name):
            return True
        if (
            sep == "="
            and field_match.group(2) is None
            and _is_upper_env_identifier(name)
        ):
            return _is_sensitive_upper_env(name)
        return False
    return bool(_CREDENTIAL_LINE_AUTH.match(text, pos))


def redact_native_detail(text: str) -> str:
    """Apply the full diagnostic redaction strategy across URLs, headers, flags, fields, and key prefixes."""
    if not text:
        return ""
    spans: list[_Span] = []
    url_starts, url_ends = _collect_urls(text, spans)
    _collect_line_headers(text, spans)
    _collect_quoted_headers(text, spans)
    _collect_flags(text, url_starts, url_ends, spans)
    _collect_assignments_and_fields(text, url_starts, url_ends, spans)
    _collect_standalone_auth_and_keys(text, spans)
    return _apply_spans(text, spans)
