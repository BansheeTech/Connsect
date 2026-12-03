#!/bin/sh
set -e

# Bind-mounted folders such as ./connsect-data are created by root.
if [ "$(id -u)" = 0 ]; then
    chown -R connsect:connsect /data
    exec setpriv --reuid=connsect --regid=connsect --init-groups "$@"
fi

exec "$@"
