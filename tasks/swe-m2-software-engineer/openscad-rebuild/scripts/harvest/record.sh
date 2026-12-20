#!/bin/bash
# record.sh CASES OUTDIR [record.py args]: run record.py under Xvfb in the gold image.
set -u
Xvfb :7 -screen 0 1280x1024x24 >/dev/null 2>&1 & export DISPLAY=:7; sleep 2
python3 /h/record.py "$@"
