"""Check that a c2pav report has the members and types described in /app/docs/OUTPUT.md.

Usage: python3 check_report.py REPORT.json

It checks the shape only: whether the entries, states and verdict are right is not something it can tell.
"""

import json
import sys

CATS = ("success", "informational", "failure")
STATES = {"Trusted", "Valid", "WellFormed", "Rejected"}
VERDICTS = {"Trusted", "Valid", "Invalid", "NoCredentials"}


def problems(r):
    out = []
    if not isinstance(r, dict):
        return ["the report is not a JSON object"]
    for k in ("crjson", "states", "asset"):
        if k not in r:
            out.append(f"missing top-level member {k!r}")
    crj = r.get("crjson")
    if isinstance(crj, dict):
        mans = crj.get("manifests")
        if not isinstance(mans, list):
            out.append("crjson.manifests is not an array")
            mans = []
        for i, m in enumerate(mans):
            where = f"crjson.manifests[{i}]"
            if not isinstance(m, dict):
                out.append(f"{where} is not an object")
                continue
            for k, t in (
                ("label", str),
                ("isUpdateManifest", bool),
                ("isCompressedManifest", bool),
                ("assertions", dict),
                ("claim.v2", dict),
                ("signature", dict),
                ("validationResults", dict),
            ):
                if not isinstance(m.get(k), t):
                    out.append(f"{where}.{k} missing or not a {t.__name__}")
            allowed = {
                "label",
                "isUpdateManifest",
                "isCompressedManifest",
                "assertions",
                "claim.v2",
                "signature",
                "validationResults",
                "ingredientDeltas",
            }
            for k in sorted(set(m) - allowed):
                out.append(f"{where}.{k} is not a member of a manifest object")
            vr = (
                m.get("validationResults")
                if isinstance(m.get("validationResults"), dict)
                else {}
            )
            for c in CATS:
                lst = vr.get(c)
                if not isinstance(lst, list):
                    out.append(f"{where}.validationResults.{c} is not an array")
                    continue
                for j, e in enumerate(lst):
                    if not isinstance(e, dict) or not isinstance(e.get("code"), str):
                        out.append(f"{where}.validationResults.{c}[{j}] has no code")
                    elif "url" in e and not (
                        isinstance(e["url"], str)
                        and e["url"].startswith("self#jumbf=/c2pa/")
                    ):
                        out.append(
                            f"{where}.validationResults.{c}[{j}].url is not an absolute self#jumbf URI"
                        )
            for j, d in enumerate(
                m.get("ingredientDeltas", [])
                if isinstance(m.get("ingredientDeltas", []), list)
                else [None]
            ):
                if (
                    not isinstance(d, dict)
                    or not isinstance(d.get("ingredientAssertionURI"), str)
                    or not isinstance(d.get("validationDeltas"), dict)
                ):
                    out.append(f"{where}.ingredientDeltas[{j}] is malformed")
    elif "crjson" in r:
        out.append("crjson is not an object")
    st = r.get("states")
    if isinstance(st, dict):
        for k, v in st.items():
            if v not in STATES:
                out.append(f"states[{k!r}] is {v!r}")
    elif "states" in r:
        out.append("states is not an object")
    a = r.get("asset")
    if isinstance(a, dict):
        if a.get("verdict") not in VERDICTS:
            out.append(f"asset.verdict is {a.get('verdict')!r}")
        if not (
            a.get("activeManifest") is None or isinstance(a.get("activeManifest"), str)
        ):
            out.append("asset.activeManifest is neither a string nor null")
    elif "asset" in r:
        out.append("asset is not an object")
    return out


def main():
    with open(sys.argv[1], encoding="utf-8") as f:
        try:
            r = json.load(f)
        except ValueError as e:
            print(f"not JSON: {e}")
            return 1
    p = problems(r)
    for line in p:
        print(line)
    print("shape OK" if not p else f"{len(p)} shape problem(s)")
    return 1 if p else 0


if __name__ == "__main__":
    sys.exit(main())
