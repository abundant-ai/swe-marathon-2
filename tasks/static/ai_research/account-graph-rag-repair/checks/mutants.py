"""Single defects and misreadings put back into the reference service, each scored on the grading
draw, and the gates the draw must pass.

Usage: python3 -I checks/mutants.py DRAW_DIR ANCHORS WORK_DIR [--python PYTHON] [--only NAME,...]

DRAW_DIR holds served/ and key/ (scripts/stage.py keeps one under experiment/stage/draw). The
misreadings of the identity rules are taken from the private generator's identity module, so this
check needs scripts/private. Prints {mutant: {"reward", "parts", "walled"}} and the gates:
- no identity resolution (each record alone, merges kept) scores at most NO_IDENTITY_MAX;
- the median of the single misreadings scores at most MISREADING_MEDIAN_MAX;
- identity steps 1 and 2 only (merges and numbers) scores above 0;
- a full identity recompute at every merge is stopped by the update wall on every night;
- each history-dependent rule, broken alone, costs what HISTORY_MAX allows at most: unmerges
  ignored, a change addressed by key acting on the customer of any record it names, codenames
  read again from the records on file when asked, and codenames ignored.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys

TASK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEN = os.path.join(TASK, "scripts", "private")
NO_IDENTITY_MAX = 0.25
MISREADING_MEDIAN_MAX = 0.80
HISTORY_MAX = {
    "unmerges ignored": 0.80,
    "a key-addressed change acts on any record's customer": 0.90,
    "codenames re-read from today's records when asked": 0.95,
    "codenames ignored": 0.95,
}

IDENTITY = "acctgraph/identity.py"
MODEL = "acctgraph/model.py"
STORE = "acctgraph/store.py"
STEP2 = "    # 2. the registration number\n"
STEP3 = "    # 3. the web domain, decided on the customers of steps 1 and 2\n"
EARLY = "    return {r: ds.find(r) for r in ids}\n"


def generator_reading(kw):
    """identity.resolve replaced by the generator's reading with one misreading switched on."""
    return (
        "\n\nimport sys as _sys\n"
        f"_sys.path.insert(0, {GEN!r})\n"
        "from agen.identity import resolve as _misread\n\n\n"
        "def resolve(crm, groups, sig=None):\n"
        f"    return _misread(crm, [g for g in groups if g], **{kw!r})\n"
    )


MISREADINGS = {
    "misreading: merges taken after steps 2 to 4": {"merges_last": True},
    "misreading: a merge forgotten once its winner is deleted": {"persist": False},
    "misreading: a shared web site not refused": {"guard3": False},
    "misreading: name-and-postcode groups with two numbered customers joined": {
        "guard4": False
    },
    "misreading: name and postcode taken one record at a time": {"seq4": True},
}

MUTANTS = {
    "no identity resolution (each record alone, merges kept)": [
        (IDENTITY, STEP2, EARLY + STEP2)
    ],
    "identity steps 1 and 2 only (merges and numbers)": [
        (IDENTITY, STEP3, EARLY + STEP3)
    ],
    **{
        name: [(IDENTITY, None, generator_reading(kw))]
        for name, kw in MISREADINGS.items()
    },
    "deletions ignored": [
        (
            STORE,
            '        if op == "delete":\n',
            '        if op == "delete":\n            return\n',
        ),
    ],
    "merges taken after the whole night": [
        (
            "acctgraph/cli.py",
            '    for change in sorted(changes, key=lambda c: c.get("seq", 0)):\n',
            '    for change in sorted(changes, key=lambda c: (c["op"] == "merge", c.get("seq", 0))):\n',
        ),
    ],
    "unmerges ignored": [
        (
            STORE,
            '        if op == "unmerge":\n            self.unmerge(change["loser"])\n            return\n',
            '        if op == "unmerge":\n            return\n',
        ),
    ],
    "a key-addressed change acts on any record's customer": [
        (
            STORE,
            "        return rows if self.links.key(rows) == key else None\n",
            "        return rows\n",
        ),
    ],
    "codenames re-read from today's records when asked": [
        (
            MODEL,
            '                        bound.get(str(i)) if kind == "assign" else None,\n',
            '                        self._rebind(_target, stamp) if kind == "assign" else None,\n',
        ),
        (
            MODEL,
            "    def plain_hits(self, name, day):\n",
            (
                "    def _rebind(self, target, stamp):\n"
                "        if not hasattr(self, '_full'):\n"
                "            self._full = names.NameIndex.full(self.store)\n"
                "        return self._full.bind(target, stamp[:10])\n\n"
                "    def plain_hits(self, name, day):\n"
            ),
        ),
    ],
    "ambiguous names answered": [
        (
            MODEL,
            "        if len(hits) != 1:\n            return None, None\n        return next(iter(hits.items()))",
            "        if not hits:\n            return None, None\n        return min(hits.items(), key=lambda kv: str(kv[0]))",
        ),
    ],
    "amendments applied regardless of date": [
        (
            MODEL,
            '            if day is not None and a["effective"] > day:\n                break\n',
            "",
        ),
    ],
    "codenames ignored": [
        (
            MODEL,
            "        for d, bound, tid in self.codes.get(norm.name(name), []):",
            "        for d, bound, tid in []:",
        ),
    ],
    "a full identity recompute at every merge": [
        (
            STORE,
            "        near = self.links.customers_near([winner_f, loser_f])\n",
            (
                "        cluster = identity.resolve(self.crm, self.groups())\n"
                "        members = {}\n"
                "        for r, c in cluster.items():\n"
                "            members.setdefault(c, set()).add(r)\n"
                "        near = {r: frozenset(members[cluster[r]]) for r in (winner_f, loser_f)}\n"
            ),
        ),
    ],
}


def build(work, name, patch):
    d = os.path.join(
        work, "app-" + "".join(ch if ch.isalnum() else "-" for ch in name)[:60]
    )
    if os.path.exists(d):
        shutil.rmtree(d)
    shutil.copytree(os.path.join(TASK, "solution", "app"), d)
    for rel, old, new in patch:
        p = os.path.join(d, rel)
        with open(p) as f:
            s = f.read()
        if old is None:
            s += new
        else:
            assert s.count(old) == 1, (name, rel, old[:60])
            s = s.replace(old, new)
        with open(p, "w") as f:
            f.write(s)
    return d


def run(python, app, draw, anchors, work):
    got = subprocess.run(
        [
            python,
            "-I",
            os.path.join(TASK, "checks", "session.py"),
            app,
            draw,
            work,
            "--python",
            python,
            "--anchors",
            anchors,
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(got)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("draw")
    ap.add_argument("anchors")
    ap.add_argument("work")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--only")
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    names = a.only.split(",") if a.only else list(MUTANTS)
    out = {}
    for name in names:
        app = build(a.work, name, MUTANTS[name])
        r = run(a.python, app, a.draw, a.anchors, app + "-work")
        out[name] = {
            "reward": round(r["reward"], 3),
            "census": r["raw"]["census"]["total"],
            "parts": {
                m: round(v["n"], 3)
                for m, v in r["parts"].items()
                if "n" in v and v["n"] < 0.999
            },
            "walled": sorted(k for k, v in r["timing"].items() if v["walled"]),
        }
        print(name, json.dumps(out[name]), flush=True)
    gates = {}
    if "no identity resolution (each record alone, merges kept)" in out:
        gates[f"no identity <= {NO_IDENTITY_MAX:.2f}"] = (
            out["no identity resolution (each record alone, merges kept)"]["reward"]
            <= NO_IDENTITY_MAX
        )
    mis = [out[n]["reward"] for n in MISREADINGS if n in out]
    if mis:
        gates[f"median misreading <= {MISREADING_MEDIAN_MAX:.2f}"] = (
            statistics.median(mis) <= MISREADING_MEDIAN_MAX
        )
    if "identity steps 1 and 2 only (merges and numbers)" in out:
        gates["steps 1-2 only > 0"] = (
            out["identity steps 1 and 2 only (merges and numbers)"]["reward"] > 0
        )
    for name, most in HISTORY_MAX.items():
        if name in out:
            gates[f"{name} <= {most:.2f}"] = out[name]["reward"] <= most
    if "a full identity recompute at every merge" in out:
        walled = out["a full identity recompute at every merge"]["walled"]
        gates["full recompute per merge walled every night"] = all(
            f"update{k}" in walled for k in range(1, 6)
        )
    print(json.dumps({"mutants": out, "gates": gates}, indent=1))
    with open(os.path.join(a.work, "results.json"), "w") as f:
        json.dump({"mutants": out, "gates": gates}, f, indent=1)
    return 0 if all(gates.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
