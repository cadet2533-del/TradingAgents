#!/bin/sh
# Run from any directory. Keep the tool and its cache outside the lab runtime.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$here/../../../../trading_lab"

graphify_local() {
    uvx --no-build --python 3.12 --no-python-downloads \
        --from 'graphifyy[sql]' -c "$here/../constraints.txt" graphify "$@"
}

case "$#" in
    1) case "$1" in
        build) graphify_local extract . --code-only --max-workers 2; exit ;;
        version) graphify_local --version; exit ;;
    esac ;;
    2) case "$1" in
        query) graphify_local query "$2" --depth 1 --budget 800; exit ;;
        def|callers|callees|tests|outline|affected|explain) graphify_local "$1" "$2"; exit ;;
    esac ;;
    3) case "$1" in
        path|chain) graphify_local "$1" "$2" "$3"; exit ;;
    esac ;;
esac
echo "Usage: sh lab.sh build | version | {def|callers|callees|tests|outline|affected|explain|query} NAME | {path|chain} FROM TO" >&2
exit 2
