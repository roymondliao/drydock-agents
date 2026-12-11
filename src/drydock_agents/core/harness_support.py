"""Shared harness compatibility policy for discovery and adapter gates."""

import re
import sys
import tomllib
from functools import cache
from importlib.resources import files

FEATURES = ("workspace_access", "browser")
_VERSION = re.compile(r"(\d+)\.(\d+)\.\d+(?:[-+][a-zA-Z0-9.\-]+)?")


@cache
def _policies() -> dict:
    resource = files("drydock_agents").joinpath("adapters/support.toml")
    return tomllib.loads(resource.read_text(encoding="utf-8"))["backend"]


def supports(
    backend: str,
    feature: str,
    version: str | None,
    *,
    platform: str | None = None,
) -> bool:
    policy = _policies().get(backend, {}).get(feature)
    if policy is None:
        return False
    platforms = policy.get("platforms")
    if platforms is not None and (platform or sys.platform) not in platforms:
        return False
    if policy.get("unrestricted", False):
        return True
    if version in policy.get("versions", ()):
        return True
    match = _VERSION.fullmatch(version or "")
    return match is not None and f"{match[1]}.{match[2]}" in policy.get("minors", ())


def supported_versions(backend: str, feature: str) -> str:
    policy = _policies().get(backend, {}).get(feature, {})
    if policy.get("unrestricted", False):
        return "any version"
    entries = [
        *(f"{minor}.x" for minor in policy.get("minors", ())),
        *policy.get("versions", ()),
    ]
    return ", ".join(entries) or "none"
