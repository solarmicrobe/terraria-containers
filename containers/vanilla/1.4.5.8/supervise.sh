#!/bin/bash
# Keep console input available and save the world on container stop.
set -uo pipefail
pipe_dir=$(mktemp -d)
mkfifo "$pipe_dir/console"
exec 3<>"$pipe_dir/console"
exec 4<&0
"$@" <"$pipe_dir/console" &
server_pid=$!
cat <&4 >&3 &
input_pid=$!
stopping=0
stop_server() {
    if [ "$stopping" = 0 ]; then
        stopping=1
        echo 'Stopping server: saving world and exiting.' >&2
        printf 'exit\n' >&3
        (sleep "${SHUTDOWN_TIMEOUT:-30}"; kill -KILL "$server_pid" 2>/dev/null || true) &
        watchdog_pid=$!
    fi
}
trap stop_server TERM INT
wait "$server_pid"
status=$?
if [ "$stopping" = 1 ]; then
    wait "$server_pid"
    status=$?
    kill "$watchdog_pid" 2>/dev/null || true
fi
kill "$input_pid" 2>/dev/null || true
exec 3>&- 4<&-
rm -rf "$pipe_dir"
exit "$status"
