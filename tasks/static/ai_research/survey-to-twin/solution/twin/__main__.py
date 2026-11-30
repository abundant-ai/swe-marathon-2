"""Command line for the twin.

python -m twin describe
python -m twin family NAME --params P.json --out DIR
python -m twin build --out DIR
"""

from __future__ import annotations

import argparse
import json
import sys

from . import build, build_family, describe


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m twin")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("describe", help="print the families, their params and joints")
    fam = sub.add_parser("family", help="build one unit of a family")
    fam.add_argument("name")
    fam.add_argument("--params", required=True, help="JSON file of parameter values")
    fam.add_argument("--out", required=True, help="output directory")
    scn = sub.add_parser("build", help="build the surveyed scene")
    scn.add_argument("--out", required=True, help="output directory")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "describe":
            json.dump(describe(), sys.stdout, indent=1)
            sys.stdout.write("\n")
        elif args.cmd == "family":
            try:
                with open(args.params) as fh:
                    params = json.load(fh)
            except (OSError, ValueError) as exc:
                raise ValueError(f"cannot read {args.params}: {exc}") from exc
            build_family(args.name, params, args.out)
        else:
            build(args.out)
    except ValueError as exc:
        print(f"twin: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
