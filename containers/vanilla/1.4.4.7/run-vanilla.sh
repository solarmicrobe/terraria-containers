#!/bin/bash
set -euo pipefail
config_dir="${CONFIG_DIR:-/config}"
mkdir -p "$config_dir/worlds"
if [ ! -f "$config_dir/serverconfig.txt" ]; then
    cp ./serverconfig-default.txt "$config_dir/serverconfig.txt"
fi
touch "$config_dir/banlist.txt"
cmd=(./TerrariaServer.bin.x86_64 -config "$config_dir/serverconfig.txt" -banlist "$config_dir/banlist.txt" -worldpath "$config_dir/worlds")
if [ -n "${world:-}" ]; then
    if [ ! -f "$config_dir/$world" ]; then
        echo 'World file does not exist; use -world and -autocreate to create a world.' >&2
        exit 1
    fi
    cmd+=(-world "$config_dir/$world")
fi
exec ./supervise.sh "${cmd[@]}" "$@"
