"""Offline scoring of completed handoffs in pre-established, verifier-owned directories."""

import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from navigation_format import load_json
from readout import aggregate, document_score


def exact(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("trusted source hash mismatch")
    return json.loads(data)


def atomic(directory, name, data):
    descriptor, temp = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, directory / name)
    finally:
        Path(temp).unlink(missing_ok=True)


def grade(stage, seal_hash, handover, out):
    # Caller establishes a fresh root-owned out and a quiescent, verified protected handoff.
    # Input is offline output data only. No candidate executable is loaded here.
    names = ("score_raw.json", "reward.txt", "metrics.json")
    for name in names:
        (out / name).unlink(missing_ok=True)
    ok = False
    try:
        seal = exact(stage / "render-complete.json", seal_hash)
        population = exact(stage / "source-inventory.json", seal["registry_sha256"])[
            "documents"
        ]
        completion = load_json((handover / "completion.json").read_bytes())
        if completion.get("status") != "complete":
            raise ValueError("unvalidated handoff status")
        if completion["edition"] != seal_hash:
            raise ValueError("wrong transferred edition")
        delivered = completion["files"]
        if not isinstance(delivered, dict):
            # Preserve the trusted-protocol validation exception contract.
            raise ValueError("invalid handoff file inventory")  # noqa: TRY004
        expected = {r["document"] for r in population if r["fold"] == "held"}
        if set(delivered) - expected or set(seal["documents"]) != {
            r["document"] for r in population
        }:
            raise ValueError("unexpected trusted inventory")
        refused = completion["refused"]
        if (
            not isinstance(refused, dict)
            or set(refused) - expected
            or set(refused) & set(delivered)
        ):
            raise ValueError("inconsistent trusted refusal inventory")
        if {p.name for p in handover.iterdir()} != {
            "completion.json",
            *(doc + ".json" for doc in delivered),
        }:
            raise ValueError("handoff file-set mismatch")
        results = []
        for row in population:
            if row["fold"] != "held":
                continue
            doc = row["document"]
            truth = exact(
                stage / "reference" / doc / "truth.json",
                seal["documents"][doc]["private"]["truth.json"],
            )
            cat = exact(
                stage / "public" / doc / "catalogue.json",
                seal["documents"][doc]["public"]["catalogue.json"],
            )
            prediction = {}
            if doc in delivered:
                path = handover / (doc + ".json")
                if not stat.S_ISREG(path.lstat().st_mode):
                    raise ValueError("invalid trusted handoff entry")
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != delivered[doc]:
                    raise ValueError("invalid trusted handoff content")
                try:
                    prediction = load_json(data)
                except (ValueError, UnicodeError, RecursionError):
                    pass
            results.append(document_score(cat, truth, prediction))
        report = aggregate(results)
        report["handoff_status"] = completion["status"]
        atomic(out, names[0], (json.dumps(report, sort_keys=True) + "\n").encode())
        atomic(out, names[2], (json.dumps(report, sort_keys=True) + "\n").encode())
        atomic(out, names[1], (str(report["reward"]) + "\n").encode())
        ok = True
    finally:
        if not ok:
            for name in names:
                (out / name).unlink(missing_ok=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for key in ("stage", "handover", "output"):
        ap.add_argument(key, type=Path)
    ap.add_argument("--seal-sha256", required=True)
    a = ap.parse_args()
    grade(a.stage, a.seal_sha256, a.handover, a.output)
