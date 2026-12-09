"""Check that the reference build agrees with the measurement kit and with the simulator service.

Runs every measured schedule of /app/kit through the installed `predict`, and five of them through
`simjob`; every count must equal the kit's. Exits 1 on any difference.
"""

import glob
import json
import os
import subprocess
import sys
import tempfile


def main(predictor: str) -> int:
    rows = []
    for path in sorted(glob.glob("/app/kit/kernels/*.json")):
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        for j, m in enumerate(doc["measured"]):
            rows.append(
                {
                    "id": f"{os.path.basename(path)}#{j}",
                    "kernel": doc["kernel"],
                    "schedule": m["schedule"],
                    "cycles": m["cycles"],
                }
            )
    with tempfile.TemporaryDirectory() as tmp:
        inp, out = os.path.join(tmp, "in.jsonl"), os.path.join(tmp, "out.jsonl")
        with open(inp, "w", encoding="utf-8") as f:
            f.writelines(
                json.dumps(
                    {"id": r["id"], "kernel": r["kernel"], "schedule": r["schedule"]}
                )
                + "\n"
                for r in rows
            )
        subprocess.run([os.path.join(predictor, "predict"), inp, out], check=True)
        with open(out, encoding="utf-8") as f:
            got = {r["id"]: r["cycles"] for r in map(json.loads, f)}
        wrong = [r["id"] for r in rows if got.get(r["id"]) != r["cycles"]]
        print(f"kit: {len(rows) - len(wrong)} of {len(rows)} measurements reproduced")
        jobs = os.path.join(tmp, "jobs.jsonl")
        with open(jobs, "w", encoding="utf-8") as f:
            f.writelines(
                json.dumps(
                    {
                        "id": r["id"],
                        "kernel": r["kernel"],
                        "schedule": r["schedule"],
                    }
                )
                + "\n"
                for r in rows[:: max(1, len(rows) // 5)][:5]
            )
        res = subprocess.run(
            ["/usr/local/bin/simjob", "batch", jobs],
            capture_output=True,
            text=True,
            check=True,
        )
        service = {
            r["id"]: r.get("cycles") for r in map(json.loads, res.stdout.splitlines())
        }
        expect = {r["id"]: r["cycles"] for r in rows}
        bad = [i for i, c in service.items() if c != expect[i]]
        print(f"service: {len(service) - len(bad)} of {len(service)} jobs agree")
    return 1 if wrong or bad or len(service) != 5 else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
