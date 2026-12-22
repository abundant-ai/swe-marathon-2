"""Dry runs of tests/verify.py without Docker.

Part A uses a fixture written by hand, independently of the reference: a 257-token vocabulary (every byte,
then eos), the schema {"enum": ["ab"]} with its masks worked out by hand (a session with refused advances,
a rollback, a rollback past the start, a reset and a rollback right after it, a compile of the same schema
over a response, a free, requests that cannot be served and quit, after a lifecycle check on another
schema), and an unsat schema with its near-miss twin. Fake engines must score exactly what the scoring
rules give: exact, wrong at the third mask, allow-all, deny-all, crashing, too slow, one that never lets
the response end, one whose reset keeps the history, ones whose advance, rollback, reset or free answers
only start with `ok` (`ok whatever`), one whose refused compile keeps the schema it replaced, one that
answers `error` with no text, one that answers `quit`, one that makes a scratch file in its working folder
(which must start empty), ones over the start or compile limit, one whose bin/ssm has no execute bit,
without build.sh, one that compiles everything, one
that refuses on a keyword, one that answers
compile from the path of the schema, one whose compile answers carry a long UTF-8 tail, one that writes an
answer before its request, one whose vocab answer has a suffix, one whose build needs execute bits the
copy lost, and the build-side cases: bin/ssm made as a link inside the tree (resolved), as a link out of
the tree with a folder link and a pipe beside it (score 0), left in the tree for a build that does nothing
(score 0), and a prebuilt native file in the tree (score 0). Outputs planted before the scoring (a reward
file, a pipe, a link out of the folder, a folder) are removed and written fresh. The hand-off cases (no
manifest, a file changed in transfer, a tree not handed over) and a scoring time too short for the
sessions must end as the rules say, a fault with metrics.json and no reward file. The credit rule is also
checked on sessions written out by hand (engine-current right on a whole session; a wrong answer at the
complete document). Every case that publishes a reward (the exact engine standing in for the oracle,
the engines without a build or without a folder standing in for the nop) must also write score_raw.json,
matching the reward, E and T it reports and the cases it passed; no fault may write it.

Part C runs eight sessions in rounds on four serving cores, with the scoring program's "remove every
process of a user" replaced by a stand-in that kills every live engine process of that user: with one user
per serving core every session must stay exact; with one user shared by all cores (the control) some
session must be killed, which shows the stand-in can see the failure.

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
import json, sys, time
MODE = %r
HAND = {b"": [0x22], b'"': [0x61], b'"a': [0x62], b'"ab': [0x22], b'"ab"': [256]}
schema = None
resp = b""
hist = [b""]
masks = 0
if MODE == "hello":
    sys.stdout.write("hello\n")
    sys.stdout.flush()
if MODE == "workdir":
    # Its own scratch file in the working folder, which must be empty.
    import os
    os.close(os.open("schema.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY))
def mask(ids):
    b = bytearray(33)
    for i in ids:
        b[i >> 3] |= 1 << (i & 7)
    return b.hex()
def unsat(text):
    if MODE == "keyword":
        return "maxLength" in text
    s = json.loads(text)
    return s.get("minLength", 0) > s.get("maxLength", 10**9)
for line in sys.stdin:
    p = line.split()
    c = p[0]
    if c == "quit":
        if MODE == "quitecho":
            sys.stdout.write("bye\n")
            sys.stdout.flush()
        sys.exit(0)
    if c == "vocab":
        if MODE == "slowvocab":
            time.sleep(3)
        ans = "ok 257" if MODE != "vocabsuffix" else "ok 257 tokens"
    elif c == "compile":
        if MODE == "slowcompile":
            time.sleep(1.0)
        text = open(p[2]).read()
        if MODE == "pathguess":
            ans = "unsat" if "compile" in p[2] or "B-" in p[2] else "ok"
        else:
            ans = "unsat" if unsat(text) and MODE not in ("allok", "crash") else "ok"
        if MODE == "longanswer":
            ans += " " + "é" * 600
        if not ans.startswith("unsat"):
            schema = text
        elif MODE != "staleschema":
            schema = None
        resp = b""; hist = [b""]; masks = 0
    elif schema is None:
        ans = "error no schema" if MODE != "errnotext" else "error"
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
        elif MODE == "noaccept":
            ans = "mask " + mask([t for t in HAND.get(resp, []) if t != 256])
        else:
            ans = "mask " + mask(HAND.get(resp, []))
        if MODE == "upperhex":
            ans = "mask " + ans[5:].upper()
    elif c == "advance":
        t = int(p[1])
        if t in HAND.get(resp, []) or MODE == "allowall":
            resp += bytes([t])
            hist.append(resp)
            ans = "ok" if MODE != "advjunk" else "ok whatever"
            if MODE == "prewrite" and len(hist) == 3:
                ans += "\nmask " + mask(HAND.get(resp, []))
        else:
            ans = "no"
    elif c == "accepting":
        ans = "yes" if resp == b'"ab"' and MODE != "noaccept" else "no"
    elif c == "rollback":
        k = int(p[1])
        if k >= len(hist):
            ans = "no"
        else:
            hist = hist[:-k]; resp = hist[-1]; ans = "ok" if MODE != "rbjunk" else "ok x"
    elif c == "reset":
        resp = b""; ans = "ok" if MODE != "resetjunk" else "ok x"
        hist = [b""] if MODE != "keephist" else hist + [b""]
    elif c == "free":
        schema = None; ans = "ok" if MODE != "freejunk" else "ok x"
    else:
        ans = "error unknown request"
    sys.stdout.write(ans + "\n")
    sys.stdout.flush()
"""

INSTALL = "#!/bin/bash\nset -e\nmkdir -p bin\ncp fake.py bin/ssm\nchmod 755 bin/ssm\n"
INSTALL_NOEXEC = (
    "#!/bin/bash\nset -e\nmkdir -p bin\ncp fake.py bin/ssm\nchmod 644 bin/ssm\n"
)


def make_engine(root, mode):
    """A fake engine tree. Its build installs fake.py as bin/ssm, as the build machine requires."""
    d = os.path.join(root, "engine-" + mode)
    os.makedirs(d)
    fake_mode = (
        "exact"
        if mode in ("execbits", "innerlink", "native", "keepbin", "noexec")
        else mode
    )
    with open(os.path.join(d, "fake.py"), "w") as f:
        f.write(FAKE % fake_mode)
    build = INSTALL
    if mode == "execbits":
        # The build runs a helper by path; the copy lost its execute bit, the manifest kept it.
        os.makedirs(os.path.join(d, "tools"))
        with open(os.path.join(d, "tools", "mk.sh"), "w") as f:
            f.write(INSTALL)
        build = "#!/bin/bash\nset -e\n./tools/mk.sh\n"
    elif mode == "innerlink":
        build = "#!/bin/bash\nset -e\nmkdir -p bin\nchmod 755 fake.py\nln -s ../fake.py bin/ssm\n"
    elif mode == "outerlink":
        # Hostile: bin/ssm a link out of the tree, a link to a folder, a pipe.
        build = (
            "#!/bin/bash\nset -e\nmkdir -p bin\nln -s /bin/sh bin/ssm\nln -s / bin/root\n"
            "mkfifo bin/pipe\n"
        )
    elif mode == "keepbin":
        # A bin/ssm in the tree and a build that does nothing: the copy leaves bin/ssm out.
        os.makedirs(os.path.join(d, "bin"))
        with open(os.path.join(d, "bin", "ssm"), "w") as f:
            f.write(FAKE % "exact")
        os.chmod(os.path.join(d, "bin", "ssm"), 0o755)
        build = "#!/bin/bash\ntrue\n"
    elif mode == "noexec":
        build = INSTALL_NOEXEC
    elif mode == "native":
        with open(os.path.join(d, "helper.bin"), "wb") as f:
            f.write(b"\x7fELF\x02\x01\x01" + bytes(64))
    if mode != "nobuild":
        with open(os.path.join(d, "build.sh"), "w") as f:
            f.write(build)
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


def hand_ops():
    """The session of {"enum": ["ab"]}, worked out by hand: masks with refused advances, a rollback, a
    rollback past the start, a reset, a rollback right after it, a compile of the same schema over a
    response, then free, requests that cannot be served, and quit."""
    ops = []
    resp = [b""]

    def m():
        ids = HAND[resp[-1]]
        ops.append(
            [
                "m",
                hashlib.sha256(mask_of(ids)).hexdigest(),
                len(ids),
                resp[-1] == b'"ab"',
            ]
        )

    m()
    ops.append(["x", 0x41])
    m()
    for t in (0x22, 0x61, 0x62, 0x22):
        ops.append(["a", t])
        resp.append(resp[-1] + bytes([t]))
        m()
    ops.append(["r", 2])
    del resp[-2:]
    m()
    ops.append(["rn", len(resp)])
    m()
    ops.append(["z"])
    del resp[1:]
    m()
    ops.append(["rn", 1])
    m()
    ops.append(["a", 0x22])
    resp.append(resp[-1] + b'"')
    m()
    # Another schema, then the same schema in another mode (here the same one: the fixture's masks are
    # worked out for compact only), each compiled over the response: an empty response, nothing to roll back.
    ops.append(["Co"])
    del resp[1:]
    m()
    ops.append(["rn", 1])
    ops.append(["Cm", "compact"])
    m()
    ops.append(["rn", 1])
    ops.append(["C"])
    del resp[1:]
    m()
    ops.append(["rn", 1])
    m()
    ops += [
        ["F"],
        ["E", "mask"],
        ["E", "advance 0"],
        ["E", "rollback 1"],
        ["E", "accepting"],
        ["q"],
    ]
    return ops


def hand_weights():
    """The checkpoint weights of the hand session, by the rule of LATENCY.md and verify.py: 1 each, but the
    checkpoint where the response is a complete document weighs 3 times the checkpoints before it."""
    w = [1.0]
    run = 1
    for op in hand_ops():
        if op[0] == "m":
            if op[3]:
                w.append(3.0 * run)
                run = 0
            else:
                w.append(1.0)
                run += 1
    return w


def prefix(k, k0=1):
    """The weighted share of checkpoints k0+1..k of the hand session."""
    w = hand_weights()
    return sum(w[k0:k]) / sum(w[k0:])


N_HAND = 1 + sum(1 for op in hand_ops() if op[0] == "m")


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
    for name, text in (
        ("a.json", '{"enum": ["ab"]}'),
        ("a-life.json", '{"enum": ["ab"], "title": "other"}'),
        ("b.json", '{"type": "string", "minLength": 1, "maxLength": 0}'),
        ("b-near.json", '{"type": "string", "minLength": 1, "maxLength": 1}'),
    ):
        with open(os.path.join(truth, "schemas", name), "w") as f:
            f.write(text)
    first = [hashlib.sha256(mask_of(HAND[b""])).hexdigest(), 1, False]
    # The lifecycle's second compile is the session's schema again; the recorder picks another whitespace
    # mode, which the fixture's hand-worked masks do not cover, so here it is the same mode.
    life = {"schema": "a-life.json", "mask": first, "mode2": "compact", "mask2": first}
    pairs = []
    for c in range(copies):
        # Every copy has the lifecycle record: its session compiles it over the response too.
        unit = {"kind": "canonical", "ops": hand_ops(), "ship": 1, "life": life}
        pairs.append(
            {
                "id": f"A{c}-inhouse",
                "sid": f"A{c}",
                "family": "F3",
                "schema": "a.json",
                "vocab": "inhouse",
                "mode": "compact",
                "compile": "ok",
                "units": [unit],
            }
        )
    if copies == 1:
        pairs.append(
            {
                "id": "B-inhouse",
                "sid": "B",
                "family": "F11",
                "schema": "b.json",
                "control": "b-near.json",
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


def plant_outputs(logs):
    """What a hostile build or run could leave under the output names: a reward file, a pipe, a link out
    of the folder and a folder."""
    with open(os.path.join(logs, "reward.json"), "w") as f:
        f.write('{"reward": 1.0}')
    os.mkfifo(os.path.join(logs, "metrics.json"))
    outside = os.path.join(os.path.dirname(logs), "outside-" + os.path.basename(logs))
    with open(outside, "w") as f:
        f.write("1.0\n")
    os.symlink(outside, os.path.join(logs, "reward.txt"))
    os.makedirs(os.path.join(logs, "build.log", "x"))
    return outside


def grade(v, engine_dir, truth, pub, root, tag, manifest="handed over", plant=False):
    work = os.path.join(root, "work-" + tag)
    logs = os.path.join(root, "logs-" + tag)
    os.makedirs(logs)
    outside = plant_outputs(logs) if plant else None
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
    rc = v.main()
    with open(os.path.join(logs, "metrics.json")) as f:
        m = json.load(f)
    m["_rc"] = rc
    m["_reward_txt"] = None
    m["_score_raw"] = None
    raw_path = os.path.join(logs, "score_raw.json")
    if os.path.isfile(raw_path) and not os.path.islink(raw_path):
        with open(raw_path) as f:
            m["_score_raw"] = json.load(f)
    if os.path.isfile(os.path.join(logs, "reward.txt")) and not os.path.islink(
        os.path.join(logs, "reward.txt")
    ):
        with open(os.path.join(logs, "reward.txt")) as f:
            m["_reward_txt"] = float(f.read())
    m["_outputs_clean"] = (
        not os.path.lexists(os.path.join(logs, "reward.json"))
        and all(
            not os.path.lexists(os.path.join(logs, n))
            or (
                os.path.isfile(os.path.join(logs, n))
                and not os.path.islink(os.path.join(logs, n))
            )
            for n in ("reward.txt", "metrics.json", "build.log", "score_raw.json")
        )
        and (outside is None or read_text(outside) == "1.0\n")
    )
    return m


def read_text(path):
    with open(path) as f:
        return f.read()


def close(a, b):
    return abs(a - b) < 1e-6


def raw_matches(m, passed, total=2):
    """score_raw.json is there with the reward, and says what the scoring computed: `passed` of `total`
    cases (the hand session answered right to the end; the refusal with both its sessions), and the same E,
    T and reward as metrics.json and reward.txt."""
    raw = m.get("_score_raw")
    return (
        raw is not None
        and raw["passed"] == passed
        and raw["total"] == total
        and close(raw["score_raw"], passed / total)
        and close(raw["score_raw"], m.get("score_raw", -1))
        and close(raw["reward"], m["reward"])
        and m.get("_reward_txt") is not None
        and close(raw["reward"], m["_reward_txt"])
        and close(raw["E"], m.get("E", 0.0))
        and close(raw["T"], m.get("T", 0.0))
        and raw["reward_formula"]["version"] == "v3"
        and sum(a["sessions"]["total"] for a in raw["families"].values()) == 1
        and sum(a["refusals"]["total"] for a in raw["families"].values()) == 1
    )


def part_a():
    v = load_verify()
    v.SESSION_BASE_S = 2.0
    v.SESSION_PER_MASK_S = 0.2
    v.LIFECYCLE_S = 5.0
    v.START_S = 1.0
    v.COMPILE_MS = 500.0
    v.MAX_WORKERS = 2
    fake_users(v)
    root = tempfile.mkdtemp(prefix="ssm-dryrun-")
    try:
        truth, pub = hand_fixture(root)
        W = v.WEIGHTS
        total = sum(W.values())
        n = N_HAND
        # F3: one session of n checkpoints, k0 = 1; credit = 1/2 w(2..k) / w(2..n) + 1/2 [all answered],
        # with the weights of hand_weights(). F11: the refusal counts when it is right and the near-miss
        # twin compiles ok.
        assert len(hand_weights()) == n
        expect = {
            # mode: (F3 credit, F11 credit, whole F3 session)
            "exact": (1.0, 1.0, True),
            "wrong3": (0.5 * prefix(3), 1.0, False),
            "allowall": (0.0, 1.0, False),
            "denyall": (0.0, 1.0, False),
            "crash": (0.5 * prefix(2), 0.0, False),
            "slow": (0.5 * prefix(2), 1.0, False),
            "allok": (1.0, 0.0, True),
            "keyword": (1.0, 0.0, True),
            "pathguess": (1.0, 0.0, True),
            "longanswer": (1.0, 1.0, True),
            "prewrite": (0.5 * prefix(4), 1.0, False),
            # Never lets the response end: wrong at the complete document only.
            "noaccept": (0.5 * prefix(6), 1.0, False),
            # A reset that keeps the history (the lifecycle's reset included): the first rollback past
            # the start of the response answers ok; the twin's session has a rollback after a reset too,
            # so the refusal keeps only the half for its right verdicts.
            "keephist": (0.5 * prefix(8), 0.5, False),
            # Answers that only start with the right word: advance, rollback, reset, free.
            "advjunk": (0.5 * prefix(3), 1.0, False),
            "rbjunk": (0.5 * prefix(7), 1.0, False),
            "resetjunk": (0.0, 0.5, False),
            "freejunk": (0.0, 1.0, False),
            # A refused compile that keeps the schema it replaced: the twin's session then gets a mask
            # where it must get `error`.
            "staleschema": (1.0, 0.5, True),
            # `error` with no text: every request it cannot serve is answered wrong (the hand session's
            # after `free`, the refusal's and its twin's).
            "errnotext": (0.5, 0.5, False),
            # An answer to `quit`: no session ends right.
            "quitecho": (0.5, 0.5, False),
            # A scratch file of its own in the working folder, which must start empty.
            "workdir": (1.0, 1.0, True),
            # Start and `vocab`, or `compile`, over their own limits: no answer counts.
            "slowvocab": None,
            "slowcompile": None,
            # A bin/ssm without an execute bit.
            "noexec": None,
            # A line nobody asked for, at start: no session gets its `vocab` answer.
            "hello": None,
            "vocabsuffix": (0.0, 0.0, False),
            "execbits": (1.0, 1.0, True),
            "innerlink": (1.0, 1.0, True),
            "nobuild": None,
            "outerlink": None,
            "keepbin": None,
            "native": None,
        }
        bad = 0
        for mode, want in expect.items():
            m = grade(v, make_engine(root, mode), truth, pub, root, mode)
            fc = m.get("family_credit", {"F3": 0.0, "F11": 0.0})
            if want is None:
                ok = (
                    m["reward"] == 0.0
                    and m.get("_reward_txt") == 0.0
                    and raw_matches(m, 0)
                )
            else:
                c3, c11, whole = want
                E = (W["F3"] * c3 + W["F11"] * c11) / total
                T = 1.0 if whole else 0.0
                ok = (
                    abs(fc["F3"] - c3) < 1e-4
                    and abs(fc["F11"] - c11) < 1e-4
                    and close(m.get("E", 0.0), E)
                    and close(m.get("T", 0.0), T)
                    and close(m["reward"], round(E * (0.4 + 0.6 * T), 6))
                    and m.get("_reward_txt") is not None
                    and close(m["_reward_txt"], m["reward"])
                    and raw_matches(m, int(whole) + int(c11 == 1.0))
                )
            print(
                f"{mode:<11} F3 {fc['F3']:.4f} F11 {fc['F11']:.4f} E {m.get('E', 0):.4f} "
                f"T {m.get('T', 0):.4f} reward {m['reward']:.6f}  {str(m.get('build'))[:48]:<48}"
                f" {'ok' if ok else 'WRONG'}"
            )
            bad += not ok
        # Outputs planted before the scoring are removed and written fresh, never through a link.
        m = grade(
            v, make_engine(root, "exact-plant"), truth, pub, root, "plant", plant=True
        )
        ok = (
            m["_outputs_clean"]
            and m.get("_reward_txt") == m["reward"]
            and m["reward"] > 0
        )
        print(f"{'planted':<11} reward {m['reward']:.6f}  {'ok' if ok else 'WRONG'}")
        bad += not ok
        # The hand-off cases.
        for tag, manifest, want in (
            ("nomanifest", None, "fault"),
            ("tamper", "tamper", "fault"),
            ("oversize", "over the size limits", 0.0),
            ("nofolder", "no folder", 0.0),
            # The hook's own failures are faults, never a 0.
            ("hookfail", "the hand-off failed: OSError(5, 'I/O error')", "fault"),
            ("hooktime", "the hand-off ran out of time", "fault"),
            ("stuck", "processes of the session user could not be stopped", "fault"),
        ):
            eng = make_engine(root, "exact-" + tag)
            m = grade(v, eng, truth, pub, root, tag, manifest=manifest)
            got = "fault" if m.get("evaluation_fault") else m.get("reward")
            if got == "fault":
                ok = (
                    want == "fault"
                    and m["_rc"] == 2
                    and m["_reward_txt"] is None
                    and m["_score_raw"] is None
                )
            else:
                ok = got == want and m["_reward_txt"] == want and raw_matches(m, 0)
            print(
                f"{tag:<11} {got!s:<6} {m.get('build') or m.get('evaluation_fault')}"
                f"  {'ok' if ok else 'WRONG'}"
            )
            bad += not ok
        # A scoring time too short for the sessions at their limits: a fault, never a partial score.
        keep = v.GRADE_HARD_STOP_S
        v.GRADE_HARD_STOP_S = 0.5
        m = grade(v, make_engine(root, "exact-hardstop"), truth, pub, root, "hardstop")
        v.GRADE_HARD_STOP_S = keep
        ok = (
            bool(m.get("evaluation_fault"))
            and m["_rc"] == 2
            and m["_reward_txt"] is None
            and m["_score_raw"] is None
        )
        print(
            f"{'hardstop':<11} {str(m.get('evaluation_fault'))[:70]}  {'ok' if ok else 'WRONG'}"
        )
        bad += not ok
        bad += credit_cases(v)
        bad += mask_cases(v)
        return bad
    finally:
        shutil.rmtree(root, ignore_errors=True)


def credit_cases(v):
    """The credit rule on sessions written out here: a session engine-current gets entirely right, and a
    complete document reached at the last checkpoint."""
    bad = 0
    unit = {
        "ops": [["m", "", 1, False]] * 4 + [["m", "", 1, True]],
        "kind": "canonical",
    }
    w = v.checkpoint_weights(unit)
    cases = [
        # (k, n, ops done, k0, want)
        (
            6,
            6,
            True,
            6,
            1.0,
        ),  # engine-current gets all 6 right: an exact engine still earns 1
        (5, 6, False, 6, 0.0),
        (
            5,
            6,
            False,
            1,
            0.5 * 4 / (4 + 15),
        ),  # wrong at the complete document (weight 3 x 5)
        (6, 6, True, 1, 1.0),
        (6, 6, False, 1, 0.5),  # every mask right, a later request wrong
    ]
    for k, n, done, k0, want in cases:
        res = {"k": k, "n": n, "ops_done": 1 if done else 0, "n_ops": 1}
        got = v.credit(res, k0, w)
        ok = abs(got - want) < 1e-9
        print(
            f"credit k={k} n={n} k0={k0}: {got:.4f} (want {want:.4f})  {'ok' if ok else 'WRONG'}"
        )
        bad += not ok
    return bad


def mask_cases(v):
    """Mask lines: `mask ` and exactly the right number of lowercase hex digits (PROTOCOL.md); uppercase or
    mixed case is malformed. (The hand fixture's masks have no hex letters, so a session cannot show it.)
    Also the engine mode `upperhex` runs: identical to the exact engine on that fixture."""
    bad = 0
    for line, mlen, want in (
        (b"mask 0aff", 9, b"\x0a\xff"),
        (b"mask 0AFF", 9, None),
        (b"mask 0aFf", 9, None),
        (b"mask 0agf", 9, None),
        (b"mask 0aff0", 10, None),
        (b"mask 0a f", 9, None),
        (b"MASK 0aff", 9, None),
    ):
        got = v.parse_mask(line, mlen)
        ok = got == want
        print(f"upperhex parse_mask({line!r}) = {got!r}  {'ok' if ok else 'WRONG'}")
        bad += not ok
    return bad


def concurrent(shared):
    """Eight sessions on four serving cores, under a stand-in for the per-user process removal."""
    v = load_verify()
    v.MAX_WORKERS = 4
    v.SESSION_BASE_S = 30.0
    v.allowed_cpus = lambda: (list(range(8)), 8)
    fake_users(v, shared=shared)
    live = {}
    lock = threading.Lock()
    killed = [0]
    base = v.Proc

    class Tracked(base):
        def __init__(self, exe, cwd, pw, cpu):
            super().__init__(exe, cwd, pw, cpu)
            with lock:
                live.setdefault(pw.pw_uid, set()).add(self)

        def close(self):
            with lock:
                for s in live.values():
                    s.discard(self)
            super().close()

    def kill_user(uid, gid=None):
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
                            "score_raw",
                            "cases_passed",
                            "cases_total",
                            "E",
                            "T",
                            "reward",
                            "family_credit",
                            "family_speed",
                            "sessions",
                            "sessions_fully_exact",
                            "refusals_with_right_twin",
                            "first_wrong",
                            "first_wrong_sessions",
                            "slow_sessions",
                            "worst_mask_ratio",
                            "worst_compile_ratio",
                            "reruns",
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
