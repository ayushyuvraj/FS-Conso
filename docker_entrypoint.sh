#!/bin/sh
set -e

DATA_MOUNT="${FS_CONSO_DATA_MOUNT:-/mnt/conso-data}"

if [ -d "$DATA_MOUNT" ] && [ -w "$DATA_MOUNT" ]; then
    mkdir -p "$DATA_MOUNT/inputs" "$DATA_MOUNT/outputs"

    # Seed GCS mount on first boot if empty, preserving all local runs & accounts
    if [ -z "$(ls -A "$DATA_MOUNT/inputs" 2>/dev/null)" ] && [ -d /app/_seed_inputs ]; then
        cp -a /app/_seed_inputs/. "$DATA_MOUNT/inputs/"
    fi
    if [ -z "$(ls -A "$DATA_MOUNT/outputs" 2>/dev/null)" ] && [ -d /app/_seed_outputs ]; then
        cp -a /app/_seed_outputs/. "$DATA_MOUNT/outputs/"
    fi

    rm -rf /app/inputs /app/outputs
    ln -s "$DATA_MOUNT/inputs" /app/inputs
    ln -s "$DATA_MOUNT/outputs" /app/outputs
else
    # Fallback to container-local seeded directories
    if [ ! -d /app/inputs ] && [ -d /app/_seed_inputs ]; then
        cp -a /app/_seed_inputs /app/inputs
    fi
    if [ ! -d /app/outputs ] && [ -d /app/_seed_outputs ]; then
        cp -a /app/_seed_outputs /app/outputs
    fi
fi

exec uvicorn fs_conso.web.app:app \
    --host 0.0.0.0 \
    --port "${PORT:-8080}" \
    --proxy-headers \
    --forwarded-allow-ips="*"
