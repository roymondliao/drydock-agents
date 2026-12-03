#!/bin/sh
# BrowserRound invokes this file by absolute path in the worker sandbox.
if [ "$#" -ne 0 ]; then
    printf '%s\n' 'Browser launcher takes no arguments.' >&2
    exit 64
fi

umask 077
channel=${0%/*}
inbox=$channel/inbox
replies=$channel/replies

# Core watches *.json. Publish only after the entire request is written.
pending=$(/usr/bin/mktemp "$inbox/.request-XXXXXXXXXXXXXXXX") || exit 125
id=${pending##*/.request-}
if ! printf '{"version":1,"id":"%s"}\n' "$id" > "$pending" ||
   ! /bin/mv -f "$pending" "$inbox/$id.json"; then
    /bin/rm -f "$pending"
    exit 125
fi

reply=$replies/$id
while [ ! -f "$reply" ]; do
    if [ ! -d "$replies" ]; then
        printf '%s\n' 'Browser round is closed.' >&2
        exit 125
    fi
    /bin/sleep 0.1 || exit 125
done

# Open once so round cleanup cannot interrupt reading an already-open reply.
# Core writes a decimal exit status on line one, followed by raw log bytes.
{
    IFS= read -r code || exit 125
    case $code in
        ''|*[!0-9]*|????*) exit 125 ;;
    esac
    [ "$code" -le 255 ] || exit 125
    /bin/cat || exit 125
    exit "$code"
} < "$reply" || exit 125
