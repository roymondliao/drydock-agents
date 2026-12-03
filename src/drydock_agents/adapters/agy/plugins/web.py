from drydock_agents.core.errors import Diagnostic, diagnostic

_URL_DENIES = ("read_url(*)", "execute_url(*)")


def url_denies(enabled: bool) -> tuple[str, ...]:
    # Adding URL allows can override the effective sandbox policy.
    return () if enabled else _URL_DENIES


def web_permissions(enabled: bool) -> dict[str, bool | str]:
    return {
        "web": enabled,
        "web_url_access": "native" if enabled else "deny",
        "web_search": "native",
    }


def search_warning() -> Diagnostic:
    return diagnostic("agy_web_search_available", backend="agy", severity="warning")
