#!/bin/bash
set -euo pipefail
config_dir="${CONFIG_DIR:-/config}"
mkdir -p "$config_dir/worlds"
cmd=(./TShock.Server -configpath "$config_dir" -worldpath "$config_dir/worlds" -worldselectpath "$config_dir/worlds" -logpath "$config_dir/logs")
if [ -n "${world:-}" ]; then
    if [ ! -f "$config_dir/$world" ]; then
        echo 'World file does not exist; use -world and -autocreate to create a world.' >&2
        exit 1
    fi
    cmd+=(-world "$config_dir/$world")
fi
exec ./supervise.sh "${cmd[@]}" "$@"
