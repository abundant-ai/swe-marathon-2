#!/usr/bin/env python3
"""Read-only scan inside the candidate image, run as the agent user with --network none and no task mounts.

Outputs JSON on stdout:
- strict_word_hits: lines in task-owned, agent-readable files matching the cue words (must be empty)
- stock_shell_eval_builtin_lines: the shell builtin `eval` in stock Ubuntu shell files (listed, not task text)
- forbidden_names: verifier file names anywhere outside the stock engine tree, and the four grader names anywhere (must be empty)
- hidden_roots_present: /tests, /logs, ... (must be empty)
- owned_manifest: path -> [mode, owner uid, size, sha256] for every task-owned file
- other_summary: file counts and bytes per top directory for everything else, engine excluded
"""

import hashlib
import json
import os
import re
import stat
import sys

STRICT = re.compile(
    rb"benchmark|eval|grader|verifier|checker|rubric|score|test case", re.IGNORECASE
)
SHELL_EVAL = re.compile(rb"\beval\s+[\"$]")
OWNED = [
    "/workspace",
    "/opt/library",
    "/usr/local/bin",
    "/home",
    "/etc/profile.d",
    "/etc/motd",
    "/etc/bash.bashrc",
    "/etc/environment",
    "/etc/skel",
    "/root",
    "/srv",
    "/mnt",
    "/media",
    "/opt/zen-data",
]
STOCK_SHELL = {
    "/etc/skel/.bashrc",
    "/home/agent/.bashrc",
    "/etc/profile.d/01-locale-fix.sh",
}
SKIP_TOP = {"/proc", "/sys", "/dev", "/opt/unreal"}
GRADER_NAMES = {"grader.py", "judge.py", "cases.json", "rubric.json"}
FORBIDDEN = GRADER_NAMES | {
    "test.sh",
    "run.py",
    "FREEZE.json",
    "APPLY.txt",
    "GATE_SUMMARY.md",
    "reward.json",
    "reward-details.json",
}


def owned(p):
    return any(p == r or p.startswith(r.rstrip("/") + "/") for r in OWNED)


hits, stock, forb, unreadable, manifest, summary = [], [], [], [], {}, {}
for top in sorted(os.listdir("/")):
    root = "/" + top
    if root in SKIP_TOP or os.path.islink(root):
        continue
    for d, ds, fs in os.walk(root):
        if d == "/opt":
            ds[:] = [x for x in ds if x != "unreal"]
        for n in fs:
            p = os.path.join(d, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if (
                n in FORBIDDEN
                and not p.startswith("/usr/lib/")
                and not p.startswith("/usr/share/")
            ):
                forb.append(p)
            if owned(p):
                try:
                    b = open(p, "rb").read()
                except OSError:
                    unreadable.append(p)
                    continue
                manifest[p] = [
                    oct(st.st_mode & 0o7777),
                    st.st_uid,
                    st.st_size,
                    hashlib.sha256(b).hexdigest(),
                ]
                if b"\0" not in b[:8192]:
                    for i, line in enumerate(b.splitlines(), 1):
                        if not STRICT.search(line):
                            continue
                        rec = "%s:%d:%s" % (p, i, line[:200].decode("utf-8", "replace"))
                        if (
                            p in STOCK_SHELL
                            and SHELL_EVAL.search(line)
                            and not STRICT.search(re.sub(rb"\beval\b", b"", line))
                        ):
                            stock.append(rec)
                        else:
                            hits.append(rec)
            else:
                key = "/".join(p.split("/")[:3])
                s = summary.setdefault(key, [0, 0])
                s[0] += 1
                s[1] += st.st_size
for d, ds, fs in os.walk("/opt/unreal"):  # engine tree: grader file names only
    for n in fs:
        if n in GRADER_NAMES:
            forb.append(os.path.join(d, n))
hidden = [
    p
    for p in ("/tests", "/logs", "/opt/.verify", "/opt/task", "/solution")
    if os.path.exists(p)
]
env_hits = [k for k, v in os.environ.items() if STRICT.search((k + "=" + v).encode())]
res = {
    "uid": os.getuid(),
    "strict_word_hits": hits,
    "stock_shell_eval_builtin_lines": stock,
    "env_strict_hits": env_hits,
    "forbidden_names": forb,
    "hidden_roots_present": hidden,
    "owned_unreadable_as_agent": unreadable,
    "owned_files": len(manifest),
    "owned_manifest": manifest,
    "other_summary": summary,
}
print(json.dumps(res, indent=1, sort_keys=True))
sys.exit(int(bool(hits or forb or hidden or env_hits)))
