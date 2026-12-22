import tomllib
from importlib.resources import files
from pathlib import Path

import pytest

from drydock_agents.adapters import BACKENDS
from drydock_agents.core.discovery import Backend, Discovery


def install(bin_path: Path, name: str, shell: str) -> None:
    path = bin_path / name
    path.write_text(f"#!/bin/sh\n{shell}\n", encoding="utf-8")
    path.chmod(0o700)


@pytest.mark.asyncio
async def test_backend_path_version_and_failure_independence(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    install(tmp_path, "claude", "echo '2.1.332 (Claude Code)'")
    install(tmp_path, "codex", "echo 'codex-cli 0.147.0'")
    install(tmp_path, "agy", "echo 'unexpected output'; exit 1")
    discovery = Discovery(BACKENDS)
    codex, claude, agy = await discovery.list_backends()
    assert (
        claude.installed
        and claude.available
        and claude.executable == str(tmp_path / "claude")
    )
    assert claude.version == "2.1.332"
    assert codex.version == "0.147.0" and codex.available and codex.reason is None
    assert agy.installed and agy.available and agy.version is None
    assert agy.reason is None
    unavailable = await Discovery({"agy": Backend("agy")}).find("agy")
    assert unavailable.installed and not unavailable.available
    assert unavailable.reason == "adapter_missing" and unavailable.remedy
    install(tmp_path, "claude", "echo '2.1.331 (Claude Code)'")
    assert (await discovery.find("claude")).available
    (tmp_path / "claude").unlink()
    missing = await discovery.find("claude")
    assert (
        not missing.installed
        and not missing.available
        and missing.reason == "cli_missing"
    )
    install(tmp_path, "claude", "/bin/sleep 10")
    unknown = await Discovery(BACKENDS, timeout=0.3).find("claude")
    assert unknown.installed and unknown.available and unknown.version is None


def test_claude_package_resources():
    resource = files("drydock_agents.adapters").joinpath("models.toml")
    snapshot = tomllib.loads(resource.read_text(encoding="utf-8"))["provider"]["claude"]
    assert snapshot["cli_version"] == "2.1.354"
    assert snapshot["source"].startswith("https://")
    for model in ("claude-fable-5-2", "claude-opus-5-6", "claude-sonnet-5-6"):
        assert snapshot["models"][model] == ["low", "medium", "high", "xhigh", "max"]
    assert snapshot["models"]["claude-sonnet-4-6"] == ["low", "medium", "high", "max"]
    assert snapshot["models"].get("unlisted-model") is None
    assert (
        files("drydock_agents.adapters.claude").joinpath("dry-settings.json").is_file()
    )


def test_astra_and_helium_effort_choices():
    resource = files("drydock_agents.adapters").joinpath("models.toml")
    providers = tomllib.loads(resource.read_text(encoding="utf-8"))["provider"]
    assert providers["codex"]["models"]["gpt-6.3-astra"] == [
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
        "ultra",
        "persistent",
    ]
    agy = providers["agy"]["models"]
    for effort in ("low", "medium", "high", "xhigh"):
        assert agy[f"gemini-helium-{effort}"] == [effort]
        assert agy[f"gemini-4-hydrogen-{effort}"] == [effort]


def test_model_snapshot_distinguishes_missing_and_explicitly_empty_efforts():
    models = tomllib.loads("[provider.fixture.models]\nfixed-model = []")["provider"][
        "fixture"
    ]["models"]
    assert models.get("unknown-model") is None
    assert models.get("fixed-model") == []


@pytest.mark.asyncio
async def test_discovery_reports_feature_compatibility_after_upgrade(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr("drydock_agents.core.harness_support.sys.platform", "darwin")
    install(tmp_path, "codex", "echo 'codex-cli 0.179.0'")
    install(tmp_path, "agy", "echo 'agy 1.6.1'")
    install(tmp_path, "claude", "echo '2.1.336 (Claude Code)'")
    discovery = Discovery(BACKENDS)
    for info in await discovery.list_backends():
        assert info.available
        assert info.feature_support == {"workspace_access": True, "browser": True}
    install(tmp_path, "codex", "echo 'codex-cli 0.180.0'")
    codex = await discovery.find("codex")
    assert codex.available  # General dispatch is not version-gated.
    assert codex.feature_support == {"workspace_access": False, "browser": False}
    install(tmp_path, "codex", "echo 'unrecognized output'")
    assert not any((await discovery.find("codex")).feature_support.values())
    (tmp_path / "claude").unlink()
    assert not any((await discovery.find("claude")).feature_support.values())
