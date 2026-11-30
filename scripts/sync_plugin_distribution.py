"""Generate marketplace indexes and verify the shared dispatch skill."""

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from build_plugin_bundle import MANIFESTS, NAME, PLUGIN, ROOT, SKILL, marketplaces

INDEXES = (
    Path(".claude-plugin/marketplace.json"),
    Path(".agents/plugins/marketplace.json"),
)


def sync(check: bool) -> None:
    with tempfile.TemporaryDirectory() as scratch:
        stage = Path(scratch)
        shared = "./" + PLUGIN.as_posix()
        marketplaces(stage, NAME, shared, shared)
        files = {path: stage / path for path in INDEXES}
        versions = set()
        for path in MANIFESTS.values():
            manifest = json.loads((ROOT / path).read_text())
            version = manifest.get("version")
            if not isinstance(version, str) or not version.strip():
                raise SystemExit(f"{path} must declare a plugin version")
            versions.add(version)
        if len(versions) != 1:
            raise SystemExit("Align versions in the three native plugin manifests")
        if check:
            for path, source in files.items():
                target = ROOT / path
                if not target.is_file() or target.read_bytes() != source.read_bytes():
                    raise SystemExit(
                        f"{path} differs. Run uv run scripts/sync_plugin_distribution.py and add the outputs."
                    )
            validate_paths()
            tracked = subprocess.run(
                [
                    "git",
                    "ls-files",
                    "--error-unmatch",
                    "--",
                    *files,
                    *MANIFESTS.values(),
                    SKILL,
                ],
                cwd=ROOT,
                stdout=subprocess.DEVNULL,
            )
            if tracked.returncode:
                raise SystemExit(
                    "Run uv run scripts/sync_plugin_distribution.py and add all distribution files to Git."
                )
        else:
            for path, source in files.items():
                target = ROOT / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)


def validate_paths() -> None:
    for path in (ROOT / "mcp_config.json", ROOT / PLUGIN / ".mcp.json"):
        if path.exists():
            raise SystemExit(f"Unexpected bundled MCP configuration: {path}")
    for index, host in zip(INDEXES, ("claude", "codex")):
        (entry,) = json.loads((ROOT / index).read_text())["plugins"]
        source = entry["source"] if host == "claude" else entry["source"]["path"]
        if source != f"./{PLUGIN.as_posix()}":
            raise SystemExit(f"{index}: expected relative path to {PLUGIN}")
        plugin = ROOT / source
        manifest = json.loads((plugin / f".{host}-plugin/plugin.json").read_text())
        if manifest["name"] != entry["name"] or "mcpServers" in manifest:
            raise SystemExit(
                f"Invalid {host} manifest name or unexpected MCP registration"
            )
        skills = manifest.get("skills", "./skills/")
        if (
            skills != "./skills/"
            or not (plugin / skills / "dry-worker/SKILL.md").is_file()
        ):
            raise SystemExit(f"Invalid {host} skills path")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Verify bytes and Git tracking."
    )
    sync(parser.parse_args().check)
