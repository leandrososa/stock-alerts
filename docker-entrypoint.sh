#!/bin/sh
# Start as root only to hand /app/storage to the bot user, then drop to it.
# Older images ran as root, so existing volumes hold root-owned files.
set -e

if [ "$(id -u)" = "0" ]; then
    chown -R bot:bot /app/storage
    exec setpriv --reuid=bot --regid=bot --init-groups "$@"
fi

# Started with --user: run as that user and leave the volume alone.
exec "$@"
