#!/usr/bin/python3
"""Start the current engine: `ssm serve` speaks docs/PROTOCOL.md on standard input and output."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

from ssmcur.engine import serve

if sys.argv[1:] != ["serve"]:
    sys.exit("usage: ssm serve")
serve()
