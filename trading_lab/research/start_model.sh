#!/bin/sh
# Fetch and verify the tested Linux CPU runtime and quantized open weights.
set -eu
cd "$(dirname "$0")/../.."
cache=trading_lab/runs/local-model
mkdir -p "$cache"

download() {
    url=$1
    file=$2
    digest=$3
    if ! test -f "$file"; then
        staging=$(mktemp "$cache/download.XXXXXX")
        trap 'rm -f "$staging"' EXIT HUP INT TERM
        curl -fL --retry 2 --max-time 240 "$url" -o "$staging"
        printf '%s  %s\n' "$digest" "$staging" | sha256sum -c -
        mv "$staging" "$file"
        trap - EXIT HUP INT TERM
    else
        printf '%s  %s\n' "$digest" "$file" | sha256sum -c -
    fi
}

download 'https://github.com/ggml-org/llama.cpp/releases/download/b13120/llama-b13120-bin-ubuntu-x64.tar.gz' \
    "$cache/llama.tar.gz" 1f64bc5716c1fb243f138c64998e90b842b9245126832e20fec70756b06bb919
download 'https://github.com/9darlen/llm-model-assets/releases/download/models-v1/Qwen3.5-2B-Q4_K_M.gguf' \
    "$cache/qwen.gguf" aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223
tar -xzf "$cache/llama.tar.gz" -C "$cache"
exec "$cache/llama-b13120/llama-server" -m "$cache/qwen.gguf" --host 127.0.0.1 \
    --port "${LAB_LOCAL_PORT:-3002}" -t 4 -tb 4 -c 4096 -np 2 --alias qwen3.5-2b --reasoning off --no-webui
