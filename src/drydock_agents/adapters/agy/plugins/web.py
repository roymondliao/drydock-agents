WEB_ENV_VAR = "DRY_WORKER_WEB"
_URL_DENIES = ("read_url(*)", "execute_url(*)")


def url_denies(enabled: bool) -> tuple[str, ...]:
    # Adding URL allows can override the effective sandbox policy.
    return () if enabled else _URL_DENIES


def web_env(enabled: bool) -> dict[str, str]:
    return {WEB_ENV_VAR: "1" if enabled else "0"}


def web_permissions(enabled: bool) -> dict[str, bool | str]:
    return {
        "web": enabled,
        "web_url_access": "native" if enabled else "deny",
        "web_search": "native" if enabled else "deny_by_hook",
    }
