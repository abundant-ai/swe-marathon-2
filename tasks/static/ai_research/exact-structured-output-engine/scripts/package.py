"""Package the task as the flat single-step bundle that is uploaded, and print its content hash.

usage: python3 -I scripts/package.py [--output DIR]

The bundle holds what the two images read: task.toml, instruction.md, environment/, tests/ (the scoring
program, its Dockerfile, and tests/private/: the secret, the generator, the recorder, the replay check, the
reference engine and the shipped engine's copy) and solution/ (solve.sh and the reference staged as an
engine tree). The reference engine goes into tests/private/ as one archive, ssm.tar.gz, which only the
recording stage of the scoring image unpacks: it is input to the recording, like the secret, and the scoring
program never needs it. The README, checks/, scripts/ and experiment/ stay out, as do caches. Before writing, it
stages the private parts (scripts/stage.py) and checks the brief, the shipped files, and that no worked
example of the docs or tickets has the keyword shape of a construct the generator makes.

The content hash is the SHA-256 of the sorted JSON map of every file's own SHA-256; the bundle goes to
OUTPUT/flat/<first 12 hex digits>/<task slug>/, so packaging twice from the same tree gives the same folder.
"""

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP = {"__pycache__", ".DS_Store", ".git", ".ruff_cache", ".pytest_cache"}
REFERENCE = os.path.join("tests", "private", "ssm")
PACKED = "tests/private/ssm.tar.gz"
NEED = [
    "tests/private/secret",
    "tests/private/gen.py",
    "tests/private/realworld.jsonl",
    "tests/private/record.py",
    "tests/private/replay.py",
    "tests/private/indep.py",
    "tests/private/ssm/engine.py",
    "tests/private/shipped/bin/ssm",
    "tests/vocab-license/LICENSE",
    "environment/app/vocab/LICENSE",
    "solution/engine/build.sh",
    "solution/engine/launcher.py",
]
# Words the working machine must not show; the names of tools are kept out of this file's own text.
_WORDS = [
    "benchmark",
    "evaluation",
    "eval",
    "graded",
    "grading",
    "grader",
    "test harness",
    "hidden",
    "reward",
    "verifier",
    "score",
    "seed",
    "private",
    "odd" + "ish",
    "har" + "bor",
    "cla" + "ude",
    "op" + "us",
]
BANNED = re.compile(r"\b(" + "|".join(_WORDS) + r")\b", re.IGNORECASE)
# Keyword shapes: a schema's signature is the sorted list of the keyword sets of its schema objects. An
# example overlaps a maker when its signature equals that of some subschema the maker made and holds at
# least two of these constructs.
CONSTRUCTS = {
    "not", "oneOf", "anyOf", "allOf", "if", "then", "else", "pattern", "format", "multipleOf",
    "exclusiveMinimum", "exclusiveMaximum", "contains", "minContains", "maxContains", "prefixItems",
    "uniqueItems", "dependentSchemas", "dependentRequired", "patternProperties", "propertyNames",
    "$ref", "$defs", "$id", "minProperties", "maxProperties",
}  # fmt: skip
KEYWORDS = CONSTRUCTS | {
    "type", "enum", "const", "minimum", "maximum", "minLength", "maxLength", "properties",
    "additionalProperties", "required", "items", "minItems", "maxItems",
}  # fmt: skip
PUBLIC_SECRET = b"public check of the generator's keyword shapes"


def pack_reference():
    """tests/private/ssm as a gzip-compressed tar with fixed times, owners and modes, so packing the same
    files twice gives the same bytes; returns its path (under experiment/, which is not committed)."""
    src = os.path.join(TASK, REFERENCE)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        names = []
        for root, dirs, fs in os.walk(src):
            dirs[:] = sorted(d for d in dirs if d not in SKIP)
            names.append(root)
            names += [
                os.path.join(root, f)
                for f in sorted(fs)
                if f not in SKIP and not f.endswith(".pyc")
            ]
        for p in names:
            info = tarfile.TarInfo(os.path.relpath(p, os.path.dirname(src)))
            info.mtime, info.uid, info.gid, info.uname, info.gname = 0, 0, 0, "", ""
            if os.path.isdir(p):
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                tar.addfile(info)
            else:
                with open(p, "rb") as f:
                    body = f.read()
                info.size, info.mode = len(body), 0o644
                tar.addfile(info, io.BytesIO(body))
    out = os.path.join(TASK, "experiment", "staging", "ssm.tar.gz")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with (
        open(out, "wb") as f,
        gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0) as gz,
    ):
        gz.write(buf.getvalue())
    return out


def files():
    out = {}
    for top in ("task.toml", "instruction.md"):
        out[top] = os.path.join(TASK, top)
    for top in ("environment", "tests", "solution"):
        for root, dirs, fs in os.walk(os.path.join(TASK, top)):
            dirs[:] = sorted(
                d
                for d in dirs
                if d not in SKIP
                and os.path.join(root, d) != os.path.join(TASK, REFERENCE)
            )
            for f in sorted(fs):
                if f in SKIP or f.endswith(".pyc"):
                    continue
                p = os.path.join(root, f)
                if os.path.islink(p):
                    raise SystemExit(f"{p} is a link; the bundle holds files only")
                out[os.path.relpath(p, TASK)] = p
    out[PACKED] = pack_reference()
    return dict(sorted(out.items()))


def check_shipped(fs):
    with open(fs["instruction.md"], "rb") as f:
        ins = f.read()
    if len(ins) >= 100_000:
        raise SystemExit(f"instruction.md is {len(ins)} bytes")
    text = ins.decode("utf-8")
    if any(ord(c) > 0xFFFF for c in text):
        raise SystemExit("instruction.md has a character outside the BMP")
    for rel, p in fs.items():
        if not (rel == "instruction.md" or rel.startswith("environment/")):
            continue
        try:
            with open(p, encoding="utf-8") as f:
                body = f.read()
        except UnicodeDecodeError:
            continue
        if rel.startswith("environment/app/traces/"):
            continue
        m = BANNED.search(body)
        if m:
            raise SystemExit(
                f"{rel}: a word the working machine must not show: {m.group(0)!r}"
            )


def schema_objects(v):
    """Every schema object of a schema, through the keywords that hold schemas."""
    if not isinstance(v, dict):
        return
    yield v
    for k, x in v.items():
        if k in (
            "properties",
            "patternProperties",
            "$defs",
            "dependentSchemas",
        ) and isinstance(x, dict):
            for y in x.values():
                yield from schema_objects(y)
        elif k in ("allOf", "anyOf", "oneOf", "prefixItems") and isinstance(x, list):
            for y in x:
                yield from schema_objects(y)
        elif k in (
            "not", "if", "then", "else", "items", "contains", "additionalProperties",
            "propertyNames",
        ):  # fmt: skip
            yield from schema_objects(x)


def signature(v):
    return tuple(
        sorted(tuple(sorted(k for k in o if k in KEYWORDS)) for o in schema_objects(v))
    )


def weight(sig):
    return sum(1 for ks in sig for k in ks if k in CONSTRUCTS)


def maker_shapes(candidates=240):
    sys.path.insert(0, os.path.join(TASK, "tests", "private"))
    import gen

    shapes = set()
    for fam in gen.FAMILIES:
        if fam == "F11":
            idx = [
                b + i for b in gen.F11_STREAMS.values() for i in range(candidates // 3)
            ]
        else:
            idx = range(candidates)
        for i in idx:
            outs = [gen.candidate(PUBLIC_SECRET, fam, i)[0]]
            if fam == "F11" and i < gen.F11_STREAMS["ok"]:
                outs.append(gen.candidate(PUBLIC_SECRET, fam, i, near=True)[0])
            for text in outs:
                try:
                    v = json.loads(text)
                except ValueError:
                    continue
                for o in schema_objects(v):
                    sig = signature(o)
                    if weight(sig) >= 2:
                        shapes.add(sig)
    return shapes


def example_schemas():
    """The worked examples' schemas: EDGE-CASES (from checks/edge_cases.py), and every JSON object written
    inline in the docs and tickets."""
    sys.path.insert(0, os.path.join(TASK, "checks"))
    import edge_cases

    out = [("EDGE-CASES " + x[0], x[1]) for x in edge_cases.EX]
    out += [("EDGE-CASES compile", x[0]) for x in edge_cases.COMPILE]
    app = os.path.join(TASK, "environment", "app")
    for sub in ("docs", "tickets"):
        for name in sorted(os.listdir(os.path.join(app, sub))):
            with open(os.path.join(app, sub, name), encoding="utf-8") as f:
                body = f.read()
            for m in re.finditer(r"`(\{[^`]*\})`", body):
                out.append((f"{sub}/{name}", m.group(1)))
            for m in re.finditer(r"```(?:json)?\n(\{.*?\})\n```", body, re.DOTALL):
                out.append((f"{sub}/{name}", m.group(1)))
    return out


def check_examples():
    shapes = maker_shapes()
    bad = []
    for where, text in example_schemas():
        try:
            v = json.loads(text)
        except ValueError:
            continue
        sig = signature(v)
        if weight(sig) >= 2 and sig in shapes:
            bad.append(f"{where}: {text[:80]}")
    if bad:
        raise SystemExit(
            "worked examples with the keyword shape of a generator construct:\n  "
            + "\n  ".join(bad)
        )
    return len(shapes)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", default=os.path.join(TASK, "experiment", "dist"))
    a = ap.parse_args()
    subprocess.run(
        [sys.executable, "-I", os.path.join(TASK, "scripts", "stage.py")], check=True
    )
    for n in NEED:
        if not os.path.exists(os.path.join(TASK, n)):
            raise SystemExit(f"missing {n}: make it first")
    fs = files()
    check_shipped(fs)
    check_examples()
    digests = {}
    for rel, p in fs.items():
        h = hashlib.sha256()
        with open(p, "rb") as f:
            h.update(f.read())
        digests[rel] = h.hexdigest()
    content = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    slug = re.search(
        r'^name = "abundant/([^"]+)"', Path(fs["task.toml"]).read_text(), re.MULTILINE
    ).group(1)
    dst = os.path.join(a.output, "flat", content[:12], slug)
    if os.path.isdir(dst):
        shutil.rmtree(dst)
    total = 0
    for rel, p in fs.items():
        q = os.path.join(dst, rel)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        shutil.copyfile(p, q)
        mode = os.stat(p).st_mode
        os.chmod(q, 0o755 if mode & stat.S_IXUSR else 0o644)
        total += os.path.getsize(p)
    print(
        json.dumps(
            {"bundle": dst, "content_hash": content, "files": len(fs), "bytes": total}
        )
    )


if __name__ == "__main__":
    main()
