#!/bin/bash
set -u
cd /tests
exec /usr/local/bin/python3 -I -B /tests/verify.py
