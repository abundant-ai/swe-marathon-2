"""Stub: one database with every table empty."""

import os
import sys

with open(os.path.join(sys.argv[4], "db1.json"), "w") as h:
    h.write("{}\n")
