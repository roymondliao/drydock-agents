#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
ctx=$(mktemp -d)
trap 'rm -rf "$ctx"' EXIT
uv build --wheel --out-dir "$ctx"
if [ "$1" = humaneval ]; then
    cp evaluation/sandbox/{claude,measure.py} "$ctx/"
    cp evaluation/sandbox/legacy.Dockerfile "$ctx/Dockerfile"
    docker build --build-arg BASE=python@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7 --platform linux/arm64 --tag drydock-eval:human-v1 "$ctx"
else
    uv export --frozen --no-dev --no-emit-project > "$ctx/requirements.txt"
    uv run --directory evaluation --locked python -m drydock_eval.images "$1" "$ctx"
fi
