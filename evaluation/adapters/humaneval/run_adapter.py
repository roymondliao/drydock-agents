import argparse
import json
from pathlib import Path

from adapter import convert
from drydock_eval.manifest import load_manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        hashes = convert(args.source, args.output, load_manifest())
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(hashes, indent=2))


if __name__ == "__main__":
    main()
