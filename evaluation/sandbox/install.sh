set -euo pipefail
mkdir -p "$HOME" bin
get() { jq -er ".$1" /tmp/versions.json; }
fetch() {
    curl -fsSL "$1" -o "$2"
    echo "$3  $2" | sha256sum -c -
}
for cli in claude codex; do
    fetch "$(get "$cli.url")" "/tmp/$cli.sh" "$(get "$cli.sha256")"
done
bash /tmp/claude.sh "$(get claude.version)"
bash /tmp/codex.sh --release "$(get codex.version)"
for cli in claude codex; do
    path=$(PATH="$HOME/.local/bin:$HOME/.codex/bin:$HOME/bin:$PATH" command -v "$cli")
    test -x "$path"
    ln -s "$path" "bin/$cli"
done
arch=$TARGETARCH
if [ "$arch" = amd64 ]; then
    arch=x64
    echo "$(get claude.amd64)  bin/claude" | sha256sum -c -
fi
url=$(get agy.url | sed "s/{version}/$(get agy.version)/;s/{arch}/$arch/")
fetch "$url" /tmp/agy.tar.gz "$(get agy.$TARGETARCH)"
mkdir /tmp/agy
tar -xzf /tmp/agy.tar.gz -C /tmp/agy
install -m755 /tmp/agy/antigravity bin/agy
export UV_CACHE_DIR=/tmp/uv-cache
uv python install --no-bin "$(get python)"
uv venv --managed-python --python "$(get python)" venv
uv pip install --python venv/bin/python --require-hashes -r /tmp/requirements.txt
uv pip install --python venv/bin/python --no-deps /tmp/*.whl
ln -s "$R/venv/bin/dry-worker" bin/dry-worker
ln -s "$R/venv/bin/python" bin/python
