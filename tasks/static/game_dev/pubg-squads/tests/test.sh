#!/bin/sh
set -eu
umask 077
install -d -m 0700 -o root -g root /logs/verifier
exec /opt/pubg-verifier/bin/python -IB /tests/verify.py
