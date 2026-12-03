"""Ask the work machine's lab for a readable copy of PowerSync Service 1.29.1's runtime, with the
release key that only this solution holds (reference-key, next to this file). Prints the copy's
path. Run as the work machine's user, once the lab answers.
"""

import json
import os
import socket
import sys

SOCK = "/run/pslab/sock"
KEY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reference-key")


def main():
    with open(KEY, encoding="ascii") as f:
        key = f.read().strip()
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(1800)
    s.connect(SOCK)
    s.sendall(json.dumps({"call": "release", "key": key}).encode("ascii") + b"\n")
    chunks = []
    while True:
        b = s.recv(1 << 16)
        if not b:
            break
        chunks.append(b)
    s.close()
    answer = json.loads(b"".join(chunks).decode("utf-8"))
    if not answer.get("ok"):
        sys.stderr.write(
            f"the lab did not release the reference: {answer.get('error')}\n"
        )
        return 1
    print(answer["path"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
