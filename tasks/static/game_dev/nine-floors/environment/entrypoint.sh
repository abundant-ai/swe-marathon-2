#!/bin/sh
/usr/local/sbin/start-reference || true
exec "$@"
