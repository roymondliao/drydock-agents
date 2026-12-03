#!/bin/sh
# BrowserRound installs this launcher at the root of its own channel.
[ "$#" -eq 0 ] || { printf '%s\n' 'Browser launcher takes no arguments.' >&2; exit 64; }
umask 077
root=${0%/*}
inbox=$root/inbox
replies=$root/replies
pending=$(/usr/bin/mktemp "$inbox/.request-XXXXXXXXXXXXXXXX") || exit 125
id=${pending##*/.request-}
if ! printf '{"version":1,"id":"%s"}\n' "$id" > "$pending" ||
   ! /bin/mv -f "$pending" "$inbox/$id.json"; then
    /bin/rm -f "$pending"
    exit 125
fi
reply=$replies/$id
while [ -d "$replies" ]; do
    if [ -f "$reply" ]; then
        if { IFS= read -r code && /bin/cat; } < "$reply"; then
            case $code in
                ''|*[!0-9]*) exit 125 ;;
                *) exit "$code" ;;
            esac
        fi
    fi
    /bin/sleep 0.1
done
printf '%s\n' 'Browser round is closed.' >&2
exit 125
