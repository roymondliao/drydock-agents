_WEB_TOOLS = ("WebFetch", "WebSearch")
_WEB_PERMISSION_RULES = (*_WEB_TOOLS, "Bash(curl *)", "Bash(wget *)")


def web_rules(enabled: bool) -> tuple[tuple[str, ...], tuple[str, ...]]:
    return (_WEB_TOOLS, _WEB_PERMISSION_RULES) if enabled else ((), ())
