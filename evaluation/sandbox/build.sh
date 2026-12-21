#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
ctx=$(mktemp -d)
trap 'rm -rf "$ctx"' EXIT
uv build --wheel --out-dir "$ctx"
cp evaluation/sandbox/{Dockerfile,claude,measure.py} "$ctx/"
case "${1:-terminal}" in
terminal) arch=amd64; base=alexgshaw/cancel-async-tasks@sha256:84c7fae6b256dcc56a350790e2a9715eefc7dad662a9d8e8a472363aa71ef18d; tag=offline-v1 ;;
humaneval) arch=arm64; base=python@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7; tag=human-v1 ;;
*) exit 2 ;;
esac
docker build --build-arg BASE="$base" --platform "linux/$arch" --tag drydock-eval:"$tag" "$ctx"
