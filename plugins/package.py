"""Stage native host plugins and their local marketplace indexes into a new directory."""

import argparse
import json
import shutil
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
NAME = "drydock-agents"
MARKETPLACE = "drydock-local"
MCP = {"mcpServers": {"dry-worker": {"command": "dry-worker", "args": ["mcp"]}}}


def write_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def package(target: Path, *, cli_only: bool = False) -> None:
    target.mkdir()
    for host, manifest_path, mcp_path in (
        ("claude", ".claude-plugin/plugin.json", ".mcp.json"),
        ("codex", ".codex-plugin/plugin.json", ".mcp.json"),
        ("agy", "plugin.json", "mcp_config.json"),
    ):
        root = target / "plugins" / host
        manifest = json.loads(
            (SOURCE / host / "plugin.json").read_text(encoding="utf-8")
        )
        if not cli_only:
            write_json(root / mcp_path, MCP)
            if host in ("claude", "codex"):
                manifest["mcpServers"] = f"./{mcp_path}"
        write_json(root / manifest_path, manifest)
        skill = root / "skills" / "dry-worker"
        skill.mkdir(parents=True)
        shutil.copyfile(
            SOURCE.parent / "skills" / "dry-worker" / "SKILL.md", skill / "SKILL.md"
        )

    write_json(
        target / ".claude-plugin" / "marketplace.json",
        {
            "name": MARKETPLACE,
            "owner": {"name": NAME},
            "plugins": [{"name": NAME, "source": "./plugins/claude"}],
        },
    )
    write_json(
        target / ".agents" / "plugins" / "marketplace.json",
        {
            "name": MARKETPLACE,
            "plugins": [
                {
                    "name": NAME,
                    "source": {"source": "local", "path": "./plugins/codex"},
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
        "--cli-only", action="store_true", help="Do not register a worker MCP server."
    )
    args = parser.parse_args()
    package(args.output, cli_only=args.cli_only)
