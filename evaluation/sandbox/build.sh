#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
ctx=$(mktemp -d)
trap 'rm -rf "$ctx"' EXIT
uv build --wheel --out-dir "$ctx"
uv export --frozen --no-dev --no-emit-project > "$ctx/requirements.txt"
uv run --directory evaluation --locked python -m drydock_eval.images "$1" "$ctx"
