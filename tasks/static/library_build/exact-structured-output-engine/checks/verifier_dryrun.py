"""Dry runs of tests/verify.py without Docker.

Part A uses a fixture written by hand, independently of the reference: a 257-token vocabulary (every byte,
then eos), the schema {"enum": ["ab"]} with its five masks worked out by hand, and an unsat schema. Fake
engines (exact, wrong at the third mask, allow-all, deny-all, crashing, too slow, without build.sh, one
that compiles everything, one whose build needs execute bits the copy lost) must score exactly what the
scoring rules give, and the hand-off cases (no manifest, a file changed in transfer, a tree not handed
over) must end as the rules say.

Part C runs eight sessions at once on four serving cores, with the scoring program's "remove every process
of a user" replaced by a stand-in that kills every live engine process of that user: with one user per
serving core every session must stay exact; with one user shared by all cores (the control) some session
must be killed, which shows the stand-in can see the failure.

Part B (optional) grades a recorded set with given engine trees, e.g. the reference and engine-current.

usage: python3 -I checks/verifier_dryrun.py [RECORD_DIR PUBLIC_VOCAB_DIR ENGINE_DIR...]
"""

import hashlib
import importlib.util
import json
import os
import pwd
import shutil
import signal
import sys
import tempfile
import threading
import types

HERE = os.path.dirname(os.path.abspath(__file__))
TASK = os.path.dirname(HERE)


def load_verify():
    spec = importlib.util.spec_from_file_location(
        "verify", os.path.join(TASK, "tests", "verify.py")
    )
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def mask_of(ids, size=257):
    b = bytearray((size + 7) // 8)
    for i in ids:
        b[i >> 3] |= 1 << (i & 7)
    return bytes(b)


EOS = 256
# by hand: {"enum": ["ab"]} in compact mode
HAND = {b"": [0x22], b'"': [0x61], b'"a': [0x62], b'"ab': [0x22], b'"ab"': [EOS]}

FAKE = r"""#!/usr/bin/python3
import sys, time
MODE = %r
HAND = {b"": [0x22], b'"': [0x61], b'"a': [0x62], b'"ab': [0x22], b'"ab"': [256]}
resp = b""
hist = [b""]
masks = 0
def mask(ids):
    b = bytearray(33)
    for i in ids:
        b[i >> 3] |= 1 << (i & 7)
    return b.hex()
for line in sys.stdin:
    p = line.split()
    c = p[0]
    if c == "quit":
        break
    if c == "vocab":
        ans = "ok 257"
    elif c == "compile":
        unsat = "maxLength" in open(p[2]).read()
        ans = "unsat" if unsat and MODE != "allok" else "ok"
        if MODE == "crash":
            ans = "ok"
    elif c == "mask":
        masks += 1
        if MODE == "crash" and masks == 2:
            sys.exit(3)
        if MODE == "slow" and masks == 2:
            time.sleep(60)
        if MODE == "steady":
            time.sleep(0.15)
        if MODE == "allowall":
            ans = "mask " + mask(range(257))
        elif MODE == "denyall":
            ans = "mask " + mask([])
        elif MODE == "wrong3" and masks == 3:
            ans = "mask " + mask([0x62, 0x63])
        else:
            ans = "mask " + mask(HAND.get(resp, []))
    elif c == "advance":
        t = int(p[1])
        if t in HAND.get(resp, []) or MODE == "allowall":
            resp += bytes([t])
            hist.append(resp)
            ans = "ok"
        else:
            ans = "no"
    elif c == "accepting":
        ans = "yes" if resp == b'"ab"' else "no"
    elif c == "rollback":
        k = int(p[1]); hist = hist[:-k]; resp = hist[-1]; ans = "ok"
    elif c == "reset":
        resp = b""; hist = [b""]; masks = 0; ans = "ok"
    else:
        ans = "ok"
    sys.stdout.write(ans + "\n")
    sys.stdout.flush()
"""


def make_engine(root, mode):
    d = os.path.join(root, "engine-" + mode)
    os.makedirs(os.path.join(d, "bin"))
    with open(os.path.join(d, "bin", "ssm"), "w") as f:
        f.write(FAKE % ("exact" if mode == "execbits" else mode))
    os.chmod(os.path.join(d, "bin", "ssm"), 0o755)
    if mode == "execbits":
        # The build runs a helper by path; the copy lost its execute bit, the manifest kept it.
        os.makedirs(os.path.join(d, "tools"))
        with open(os.path.join(d, "tools", "mk.sh"), "w") as f:
            f.write("#!/bin/bash\nchmod 755 bin/ssm\n")
        with open(os.path.join(d, "build.sh"), "w") as f:
            f.write("#!/bin/bash\nset -e\n./tools/mk.sh\n")
    elif mode != "nobuild":
        with open(os.path.join(d, "build.sh"), "w") as f:
            f.write("#!/bin/bash\ntrue\n")
    return d


def write_manifest(engine_dir, path, state="handed over", tamper=False):
    files, dirs = {}, []
    for root, ds, fs in os.walk(engine_dir):
        for x in ds:
            dirs.append(os.path.relpath(os.path.join(root, x), engine_dir))
        for x in fs:
            p = os.path.join(root, x)
            rel = os.path.relpath(p, engine_dir)
            with open(p, "rb") as f:
                body = f.read()
            executable = (
                1 if (os.stat(p).st_mode & 0o111 or rel == "tools/mk.sh") else 0
            )
            files[rel] = [len(body), hashlib.sha256(body).hexdigest(), executable]
    if tamper:
        rel = min(files)
        files[rel][1] = "0" * 64
    if state != "handed over":
        files, dirs = {}, []
    with open(path, "w") as f:
        json.dump({"files": files, "dirs": sorted(dirs), "record": {"state": state}}, f)


def hand_fixture(root, copies=1):
    truth = os.path.join(root, "truth")
    os.makedirs(os.path.join(truth, "schemas"))
    lines = ["ssm-vocab 1", "name tiny", "size 257", "eos 256"]
    lines += [f"{i}\tt\t{i:02x}" for i in range(256)]
    lines.append("256\ts\t{}".format(b"eos".hex()))
    with open(os.path.join(truth, "inhouse.vocab"), "w") as f:
        f.write("\n".join(lines) + "\n")
    pub = os.path.join(root, "pub")
    os.makedirs(pub)
    for n in ("qwen3", "o200k", "tekken"):
        shutil.copyfile(
            os.path.join(truth, "inhouse.vocab"), os.path.join(pub, n + ".vocab")
        )
    with open(os.path.join(truth, "schemas", "a.json"), "w") as f:
        f.write('{"enum": ["ab"]}')
    with open(os.path.join(truth, "schemas", "b.json"), "w") as f:
        f.write('{"type": "string", "minLength": 1, "maxLength": 0}')
    ops = []
    resp = b""
    for t in [0x22, 0x61, 0x62, 0x22, None]:
        m = mask_of(HAND[resp])
        ops.append(
            ["m", hashlib.sha256(m).hexdigest(), len(HAND[resp]), resp == b'"ab"']
        )
        if t is None:
            break
        if resp == b"":
            ops.append(["x", 0x41])
        ops.append(["a", t])
        resp += bytes([t])
    pairs = []
    for c in range(copies):
        pairs.append(
            {
                "id": f"A{c}-inhouse",
                "family": "F3",
                "schema": "a.json",
                "vocab": "inhouse",
                "mode": "compact",
                "compile": "ok",
                "units": [{"kind": "canonical", "ops": ops, "ship": 1}],
            }
        )
    if copies == 1:
        pairs.append(
            {
                "id": "B-inhouse",
                "family": "F11",
                "schema": "b.json",
                "vocab": "inhouse",
                "mode": "compact",
                "compile": "unsat",
                "units": [],
                "ship": 0,
            }
        )
    with open(os.path.join(truth, "pairs.jsonl"), "w") as f:
        f.writelines(json.dumps(p) + "\n" for p in pairs)
    return truth, pub


def fake_users(v, shared=False):
    """Stand-ins for the build user and one user per serving core (distinct uids unless `shared`)."""
    me = pwd.getpwuid(os.getuid())

    def entry(name):
        if name == v.BUILD_USER:
            return me
        w = 0 if shared else int(name[len("engine") :])
        return types.SimpleNamespace(pw_uid=900000 + w, pw_gid=me.pw_gid, pw_name=name)

    v.user_entry = entry


def grade(v, engine_dir, truth, pub, root, tag, manifest="handed over"):
    work = os.path.join(root, "work-" + tag)
    logs = os.path.join(root, "logs-" + tag)
    os.makedirs(logs)
    v.ENGINE_SRC = engine_dir
    v.MANIFEST = os.path.join(root, "manifest-" + tag + ".json")
    if manifest is not None:
        write_manifest(
            engine_dir,
            v.MANIFEST,
            state=manifest if manifest != "tamper" else "handed over",
            tamper=manifest == "tamper",
        )
    if tag == "execbits":
        os.chmod(os.path.join(engine_dir, "tools", "mk.sh"), 0o644)
    v.TRUTH = truth
    v.PUBLIC_VOCAB = pub
    v.WORK = work
    v.LOGS = logs
    v.main()
    with open(os.path.join(logs, "metrics.json")) as f:
        return json.load(f)


def close(a, b):
    return abs(a - b) < 1e-6


def part_a():
    v = load_verify()
    v.SESSION_S = 5.0
    v.MAX_WORKERS = 2
    fake_users(v)
    root = tempfile.mkdtemp(prefix="ssm-dryrun-")
    try:
        truth, pub = hand_fixture(root)
        W = v.WEIGHTS
        total = sum(W.values())
        # F3: one session of n = 6 checkpoints, k0 = 1; credit = 1/2 (k - 1) / 5 + 1/2 [k = 6].
        # F11: the refused schema counts only when some session gave an exact mask (k >= 2).
        expect = {
            # mode: (F3 credit, F11 credit)
            "exact": (1.0, 1.0),
            "wrong3": (0.5 * (3 - 1) / (6 - 1), 1.0),
            "allowall": (0.0, 0.0),
            "denyall": (0.0, 0.0),
            "crash": (0.5 * (2 - 1) / (6 - 1), 0.0),
            "slow": (0.5 * (2 - 1) / (6 - 1), 1.0),
            "allok": (1.0, 0.0),
            "execbits": (1.0, 1.0),
            "nobuild": (0.0, 0.0),
        }
        bad = 0
        for mode, (c3, c11) in expect.items():
            m = grade(v, make_engine(root, mode), truth, pub, root, mode)
            fc = m.get("family_credit", {"F3": 0.0, "F11": 0.0})
            E = (W["F3"] * c3 + W["F11"] * c11) / total
            ok = (
                close(fc["F3"], c3)
                and close(fc["F11"], c11)
                and close(m.get("E", 0.0), E)
                if mode != "nobuild"
                else m["reward"] == 0.0
            )
            if mode in ("exact", "execbits"):
                T = (W["F3"] + W["F11"]) / total
                ok = (
                    ok
                    and close(m["T"], T)
                    and close(m["reward"], round(E * (0.4 + 0.6 * T), 6))
                )
            if mode in ("allowall", "denyall"):
                ok = ok and m["reward"] == 0.0
            print(
                f"{mode:<9} F3 {fc['F3']:.4f} F11 {fc['F11']:.4f} E {m.get('E', 0):.4f} "
                f"T {m.get('T', 0):.4f} reward {m['reward']:.6f}  {'ok' if ok else 'WRONG'}"
            )
            bad += not ok
        # The hand-off cases.
        for tag, manifest, want in (
            ("nomanifest", None, "fault"),
            ("tamper", "tamper", "fault"),
            ("oversize", "over the size limits", 0.0),
            ("nofolder", "no folder", 0.0),
        ):
            eng = make_engine(root, "exact-" + tag)
            try:
                m = grade(v, eng, truth, pub, root, tag, manifest=manifest)
                got = m["reward"]
            except v.EvaluationFault as e:
                got = "fault"
                m = {"build": str(e)}
            ok = got == want
            print(f"{tag:<10} {got!s:<6} {m.get('build')}  {'ok' if ok else 'WRONG'}")
            bad += not ok
        return bad
    finally:
        shutil.rmtree(root, ignore_errors=True)


def concurrent(shared):
    """Eight sessions on four serving cores, under a stand-in for the per-user process removal."""
    v = load_verify()
    v.MAX_WORKERS = 4
    v.SESSION_S = 30.0
    v.allowed_cpus = lambda: (list(range(8)), 8)
    fake_users(v, shared=shared)
    live = {}
    lock = threading.Lock()
    killed = [0]
    base = v.Proc

    class Tracked(base):
        def __init__(self, exe, cwd, pw, cpu, deadline):
            super().__init__(exe, cwd, pw, cpu, deadline)
            with lock:
                live.setdefault(pw.pw_uid, set()).add(self)

        def close(self):
            with lock:
                for s in live.values():
                    s.discard(self)
            super().close()

    def kill_user(uid):
        with lock:
            victims = list(live.get(uid, ()))
        for p in victims:
            try:
                os.killpg(p.p.pid, signal.SIGKILL)
                killed[0] += 1
            except OSError:
                pass

    v.Proc = Tracked
    v.kill_user = kill_user
    root = tempfile.mkdtemp(prefix="ssm-dryrun-c-")
    try:
        truth, pub = hand_fixture(root, copies=8)
        m = grade(v, make_engine(root, "steady"), truth, pub, root, "steady")
        return m["sessions_fully_exact"], killed[0]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def part_c():
    """A user-wide kill after each session must not reach another session."""
    bad = 0
    for shared in (False, True):
        exact, killed = concurrent(shared)
        if shared:
            ok = exact < 8 and killed > 0
            what = "one shared user (control)"
        else:
            ok = exact == 8 and killed == 0
            what = "one user per serving core"
        print(
            f"concurrent, {what}: {exact}/8 sessions exact, {killed} live sessions killed"
            f"  {'ok' if ok else 'WRONG'}"
        )
        bad += not ok
    return bad


def part_b(record_dir, pub, engines):
    v = load_verify()
    v.MAX_WORKERS = 2
    fake_users(v)
    root = tempfile.mkdtemp(prefix="ssm-dryrun-b-")
    try:
        for e in engines:
            tag = os.path.basename(e.rstrip("/"))
            m = grade(v, e, record_dir, pub, root, tag)
            print(
                tag,
                json.dumps(
                    {
                        k: m.get(k)
                        for k in (
                            "build",
                            "E",
                            "T",
                            "reward",
                            "family_credit",
                            "family_speed",
                            "sessions",
                            "sessions_fully_exact",
                            "refusals_counted",
                            "first_wrong",
                            "first_wrong_sessions",
                            "slow_pairs",
                            "mask_seconds",
                            "session_seconds",
                            "speed_factor",
                            "grading_s",
                        )
                    }
                ),
            )
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    failures = part_a() + part_c()
    if len(sys.argv) > 3:
        part_b(sys.argv[1], sys.argv[2], sys.argv[3:])
    sys.exit(1 if failures else 0)
