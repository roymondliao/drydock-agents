"""Stage native host plugins and their local marketplace indexes into a new directory."""

import argparse
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "drydock-agents"
MARKETPLACE = "drydock-local"
PLUGIN = Path("plugins") / NAME
SKILL = PLUGIN / "skills/dry-worker/SKILL.md"
MANIFESTS = {
    "claude": PLUGIN / ".claude-plugin/plugin.json",
    "codex": PLUGIN / ".codex-plugin/plugin.json",
    "agy": Path(".antigravity-plugin/plugin.json"),
}


def write_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def package(target: Path) -> None:
    target.mkdir()
    for host, source in MANIFESTS.items():
        root = target / "plugins" / host
        destination = root / (
            "plugin.json" if host == "agy" else source.relative_to(PLUGIN)
        )
        destination.parent.mkdir(parents=True)
        if host == "agy":
            manifest = json.loads((ROOT / source).read_text())
            manifest.pop("skills")  # Local bundles use the native skills/ directory.
            write_json(destination, manifest)
        else:
            shutil.copyfile(ROOT / source, destination)
        skill = root / "skills" / "dry-worker"
        skill.mkdir(parents=True)
        shutil.copyfile(ROOT / SKILL, skill / "SKILL.md")

    marketplaces(target, MARKETPLACE, "./plugins/claude", "./plugins/codex")


def marketplaces(target: Path, name: str, claude: str, codex: str) -> None:
    write_json(
        target / ".claude-plugin" / "marketplace.json",
        {
            "name": name,
            "owner": {"name": NAME},
            "description": "Delegate tasks to local Claude Code, Codex, and Antigravity workers and resume their sessions.",
            "plugins": [{"name": NAME, "source": claude}],
        },
    )
    write_json(
        target / ".agents" / "plugins" / "marketplace.json",
        {
            "name": name,
            "interface": {"displayName": "Drydock Agents"},
            "plugins": [
                {
                    "name": NAME,
                    "source": {"source": "local", "path": codex},
                    "policy": {
                        "installation": "AVAILABLE",
                        "authentication": "ON_INSTALL",
                    },
                    "category": "Productivity",
                }
            ],
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", type=Path, help="New directory for the plugin bundle."
    )
    parser.add_argument(
        "--cli-only",
        action="store_true",
        help="Compatibility option. All bundles contain skills only.",
    )
    args = parser.parse_args()
    package(args.output)
