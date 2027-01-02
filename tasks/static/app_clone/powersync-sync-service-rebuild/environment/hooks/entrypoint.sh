#!/bin/sh
/usr/local/sbin/start-lab || true
exec "$@"
