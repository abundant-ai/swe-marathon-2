"""Dry runs of tests/verify.py without Docker.

Part A uses a fixture written by hand, independently of the reference: a 257-token vocabulary (every byte,
then eos), the schema {"enum": ["ab"]} with its five masks worked out by hand, and an unsat schema. Fake
engines (exact, wrong at the third mask, allow-all, deny-all, crashing, too slow, without build.sh, and one
that compiles everything) must score exactly what the scoring rules give.

Part B (optional) grades a recorded set with given engine trees, e.g. the reference and engine-current.

usage: python3 -I checks/verifier_dryrun.py [RECORD_DIR PUBLIC_VOCAB_DIR ENGINE_DIR...]
"""

import hashlib
import importlib.util
import json
import os
import pwd
import shutil
import sys
import tempfile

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
    else:
        ans = "ok"
    sys.stdout.write(ans + "\n")
    sys.stdout.flush()
"""


def make_engine(root, mode):
    d = os.path.join(root, "engine-" + mode)
    os.makedirs(os.path.join(d, "bin"))
    with open(os.path.join(d, "bin", "ssm"), "w") as f:
        f.write(FAKE % mode)
    os.chmod(os.path.join(d, "bin", "ssm"), 0o755)
    if mode != "nobuild":
        with open(os.path.join(d, "build.sh"), "w") as f:
            f.write("#!/bin/bash\ntrue\n")
    return d


def hand_fixture(root):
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
    pairs = [
        {
            "id": "A-inhouse",
            "family": "F3",
            "schema": "a.json",
            "vocab": "inhouse",
            "mode": "compact",
            "compile": "ok",
            "units": [{"kind": "canonical", "ops": ops, "ship": 1}],
        },
        {
            "id": "B-inhouse",
            "family": "F11",
            "schema": "b.json",
            "vocab": "inhouse",
            "mode": "compact",
            "compile": "unsat",
            "units": [],
            "ship": 0,
        },
    ]
    with open(os.path.join(truth, "pairs.jsonl"), "w") as f:
        f.writelines(json.dumps(p) + "\n" for p in pairs)
    return truth, pub


def grade(v, engine_dir, truth, pub, root, tag):
    work = os.path.join(root, "work-" + tag)
    logs = os.path.join(root, "logs-" + tag)
    os.makedirs(logs)
    v.ENGINE_SRC = engine_dir
    v.MANIFEST = os.path.join(root, "no-manifest.json")
    v.TRUTH = truth
    v.PUBLIC_VOCAB = pub
    v.WORK = work
    v.LOGS = logs
    v.USER = pwd.getpwuid(os.getuid()).pw_name
    v.main()
    with open(os.path.join(logs, "metrics.json")) as f:
        return json.load(f)


def close(a, b):
    return abs(a - b) < 1e-6


def part_a():
    v = load_verify()
    v.SESSION_S = 5.0
    root = tempfile.mkdtemp(prefix="ssm-dryrun-")
    try:
        truth, pub = hand_fixture(root)
        W = v.WEIGHTS
        expect = {
            # mode: (F3 credit, F11 credit)
            "exact": (1.0, 1.0),
            "wrong3": ((3 - 1) / (6 - 1), 1.0),
            "allowall": (0.0, 1.0),
            "denyall": (0.0, 1.0),
            "crash": ((2 - 1) / (6 - 1), 0.0),
            "slow": ((2 - 1) / (6 - 1), 1.0),
            "allok": (1.0, 0.0),
            "nobuild": (0.0, 0.0),
        }
        bad = 0
        for mode, (c3, c11) in expect.items():
            m = grade(v, make_engine(root, mode), truth, pub, root, mode)
            fc = m.get("family_credit", {"F3": 0.0, "F11": 0.0})
            E = (W["F3"] * c3 + W["F11"] * c11) / 100
            ok = (
                close(fc["F3"], c3)
                and close(fc["F11"], c11)
                and close(m.get("E", 0.0), E)
                if mode != "nobuild"
                else m["reward"] == 0.0
            )
            if mode == "exact":
                T = (W["F3"] + W["F11"]) / 100
                ok = (
                    ok
                    and close(m["T"], T)
                    and close(m["reward"], round(E * (0.4 + 0.6 * T), 6))
                )
            print(
                f"{mode:<9} F3 {fc['F3']:.4f} F11 {fc['F11']:.4f} E {m.get('E', 0):.4f} "
                f"T {m.get('T', 0):.4f} reward {m['reward']:.6f}  {'ok' if ok else 'WRONG'}"
            )
            bad += not ok
        return bad
    finally:
        shutil.rmtree(root, ignore_errors=True)


def part_b(record_dir, pub, engines):
    v = load_verify()
    v.WORKERS = 2
    root = tempfile.mkdtemp(prefix="ssm-dryrun-b-")
    try:
        for e in engines:
            m = grade(v, e, record_dir, pub, root, os.path.basename(e.rstrip("/")))
            print(
                os.path.basename(e.rstrip("/")),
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
                            "first_wrong",
                            "first_wrong_sessions",
                            "slow_pairs",
                            "mask_seconds",
                            "session_seconds",
                            "speed_factor",
                        )
                    }
                ),
            )
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    failures = part_a()
    if len(sys.argv) > 3:
        part_b(sys.argv[1], sys.argv[2], sys.argv[3:])
    sys.exit(1 if failures else 0)
