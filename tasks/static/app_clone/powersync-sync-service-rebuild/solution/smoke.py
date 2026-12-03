"""Start the installed /app/fieldline once, on fresh databases of a private Postgres cluster, and
validate one small config with it. Exit status 0 when the service answered with a validation
result. Uses the harness modules next to this file (the same ones the lab and the check use).
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness import lanes, runs

SCHEMA = "CREATE TABLE lists (id text PRIMARY KEY, owner_id text, name text);\n"
DEPLOY = "config:\n  edition: 3\n\nstreams:\n  lists:\n    query: SELECT * FROM lists\n"
DOC = (
    "config:\n  edition: 3\n\nstreams:\n  mine:\n    auto_subscribe: true\n"
    "    query: SELECT * FROM lists WHERE owner_id = auth.user_id()\n"
)


def main():
    with tempfile.TemporaryDirectory(prefix="flsmoke-") as base:
        lane = lanes.Lane(
            0,
            base,
            ["/bin/bash", "/app/fieldline/start.sh"],
            pg_port=55990,
            svc_port=56990,
        )
        lane.setup()
        try:
            got = runs.validate_group(lane, SCHEMA, [("doc", DOC)], DEPLOY)
        finally:
            lane.teardown()
    answer = got.get("doc")
    ok = isinstance(answer, dict) and isinstance(answer.get("errors"), list)
    print("start check: " + ("answered" if ok else f"failed ({answer})"), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
