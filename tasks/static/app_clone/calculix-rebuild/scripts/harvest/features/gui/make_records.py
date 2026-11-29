#!/usr/bin/env python3
"""Write cases.jsonl (one GUI session per case) and records.jsonl (two-run stability per session)
from runs/stability.json (gui_stability.py output).

    make_records.py            (run in this folder after run_cov.sh)

A session is stable when both runs ended "ok" (cgx left through `quit`), the masked terminal logs
are equal, and every written file is byte-identical, pixel-identical (png) or differs only in a
known volatile line (PostScript %%CreationDate)."""
import json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from sessions_extra import SESSIONS  # noqa: E402

VOLATILE = re.compile(rb"^%%CreationDate:.*$", re.M)


def file_ok(name, verdict, runs):
    if verdict.startswith("identical") or verdict == "pixels 0.0000%":
        return True
    a, b = (runs / r / name for r in ("r1", "r2"))
    return a.exists() and b.exists() and VOLATILE.sub(b"", a.read_bytes()) == VOLATILE.sub(b"", b.read_bytes())


def main():
    runs = HERE / "runs"
    st = json.loads((runs / "stability.json").read_text())
    with open(HERE / "cases.jsonl", "w") as c, open(HERE / "records.jsonl", "w") as r:
        for name in SESSIONS:
            c.write(json.dumps({"id": name, "family": "gui", "session": name}) + "\n")
            rep = st.get(name)
            if rep is None:
                r.write(json.dumps({"id": name, "stable": False, "reason": "not run"}) + "\n"); continue
            files = {n: v for n, v in rep["files"].items()}
            bad = [n for n, v in files.items() if not file_ok(n, v, runs / name)]
            stable = rep["status"] == ["ok", "ok"] and rep["terminal"] and not bad
            r.write(json.dumps({"id": name, "family": "gui", "stable": stable, "status": rep["status"],
                                "terminal_same": rep["terminal"], "files": len(files),
                                "images": sum(n.endswith(".png") for n in files), "unstable_files": bad}) + "\n")
            print(name, "stable" if stable else f"UNSTABLE {bad}")


if __name__ == "__main__":
    main()
