set -euo pipefail
component=$1
mkdir -p "$HOME" bin
get() { jq -er ".$1" /tmp/versions.json; }
fetch() {
    curl -fsSL "$1" -o "$2"
    echo "$3  $2" | sha256sum -c -
}
link_cli() {
    path=$(PATH="$HOME/.local/bin:$HOME/.codex/bin:$HOME/bin:$PATH" command -v "$1")
    test -x "$path"
    ln -s "$path" "bin/$1"
}
case $component in
claude)
    fetch "$(get claude.url)" /tmp/claude.sh "$(get claude.sha256)"
    bash /tmp/claude.sh "$(get claude.version)"
    link_cli claude
    if [ "$TARGETARCH" = amd64 ]; then
        echo "$(get claude.amd64)  bin/claude" | sha256sum -c -
    fi
    ;;
codex)
    fetch "$(get codex.url)" /tmp/codex.sh "$(get codex.sha256)"
    bash /tmp/codex.sh --release "$(get codex.version)"
    link_cli codex
    ;;
agy)
    arch=$TARGETARCH
    if [ "$arch" = amd64 ]; then
        arch=x64
    fi
    url=$(get agy.url | sed "s/{version}/$(get agy.version)/;s/{arch}/$arch/")
    fetch "$url" /tmp/agy.tar.gz "$(get agy.$TARGETARCH)"
    mkdir /tmp/agy
    tar -xzf /tmp/agy.tar.gz -C /tmp/agy
    install -m755 /tmp/agy/antigravity bin/agy
    ;;
python)
    export UV_CACHE_DIR=/tmp/uv-cache
    uv python install --no-bin "$(get python)"
    # The image is mounted read-only, so bytecode cannot be cached at run time.
    "$(uv python find --managed-python "$(get python)")" -c \
        'import compileall, sysconfig; compileall.compile_dir(sysconfig.get_path("stdlib"), quiet=2)'
    ;;
venv)
    export UV_CACHE_DIR=/tmp/uv-cache
    uv venv --managed-python --python "$(get python)" venv
    uv pip install --python venv/bin/python --require-hashes -r /tmp/requirements.txt
    uv pip install --python venv/bin/python --no-deps /tmp/*.whl
    ln -s "$R/venv/bin/dry-worker" bin/dry-worker
    ln -s "$R/venv/bin/python" bin/python
    HOME=/tmp bin/dry-worker --help >/dev/null
    ;;
*)
    echo "unknown component: $component" >&2
    exit 1
    ;;
esac
chmod -R a+rX "$R"
