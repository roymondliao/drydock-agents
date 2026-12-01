"""Validate release versions or advance plugin versions to the project version."""

import argparse
import json
import sys
import tomllib
from pathlib import Path

from build_plugin_bundle import MANIFESTS, write_json


def project_version(path: Path) -> str:
    return tomllib.loads(path.read_text())["project"]["version"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--previous",
        type=Path,
        help="Previous pyproject.toml; print no tag if unchanged.",
    )
    mode.add_argument(
        "--sync-version",
        action="store_true",
        help="Copy the project version into the native plugin manifests.",
    )
    args = parser.parse_args()
    version = project_version(Path("pyproject.toml"))
    for path in MANIFESTS.values():
        manifest = json.loads(path.read_text())
        if manifest["version"] != version:
            if not args.sync_version:
                sys.exit(
                    f"{path}: expected version {version}; run scripts/release.py --sync-version with Python"
                )
            manifest["version"] = version
            write_json(path, manifest)
    if not args.previous or version != project_version(args.previous):
        print(f"v{version}")


if __name__ == "__main__":
    main()
