"""Read gsqla's standard output: one JSON object per line, matched to statements by `start`.

Lines that are not JSON objects with a string `start` are skipped; of several lines with the same
start the first counts; starts that match no statement are ignored by the scorer."""

import json


def read_lines(data, limit_lines=200_000):
    """{start: object} from the raw bytes of one run's standard output."""
    out = {}
    text = data.decode("utf-8", "replace")
    for i, line in enumerate(text.split("\n")):
        if i >= limit_lines:
            break
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except (ValueError, RecursionError, MemoryError):
            # Not JSON, or nested too deeply to read: an unreadable line, like any other.
            continue
        if not isinstance(obj, dict):
            continue
        start = obj.get("start")
        if isinstance(start, str) and start not in out:
            out[start] = obj
    return out
