"""Run six ordinary recovery controls on real CPU training jobs; isolated grader never imports this."""

import argparse
import json
import signal
import time
from pathlib import Path

import torch
from assessment import compare
from jobs import prepare
from packedlm.launcher import train
from packedlm.storage import read_json
from recover import convert
from reference import exact
from safetensors.torch import load_file, save_file


def endpoint_time() -> float:
    """Bound a single trusted native group launch from this comparison."""
    return time.monotonic() + 600


def control(case: dict, root: Path, modes: list[str]) -> list[dict]:
    """Build genuine source shards, retain training controls, and compare target-rank continuations."""
    spec = case["job"]
    root.mkdir(parents=True, exist_ok=False)
    src = root / "source"
    prepare(case, src)
    t = time.monotonic()
    train(
        case["old"],
        [
            str(src),
            str(src),
            "--anchor",
            str(case["anchor"]),
            "--cut",
            str(case["cut"]),
            "--end",
            str(case["end"]),
            "--init-seed",
            str(case["init_seed"]),
        ],
        root / "source.log",
        endpoint_time(),
    )
    source_s = time.monotonic() - t
    (src / "observed").rename(root / "original-observed")
    exact(src, spec, case["init_seed"], case["end"], root / "dense")
    base = compare(root / "original-observed", root / "dense", 0, 0)
    if not all(
        base[k] for k in ("lineage", "losses", "weights_and_logits", "optimizer")
    ):
        raise RuntimeError(
            f"uninterrupted training disagrees with independent truth: {base}"
        )
    result = [dict(mode="uninterrupted", seconds=source_s, **base)]
    for mode in modes:
        out = root / ("target-" + mode)
        started = time.monotonic()
        selected = "anchor" if mode == "rollback" else "cut"
        convert(src, out, case["new"], selected)
        if mode in ("weights-only", "dcp-loader", "dcp-cursor"):
            # Controlled ablations leave the checkpoint, moment and information channels explicit.
            for r in range(case["new"]):
                p = out / f"rank-{r}.safetensors"
                tensors = load_file(str(p))
                for key, v in tensors.items():
                    if key.startswith("grad/") or (
                        mode == "weights-only" and not key.startswith("weight/")
                    ):
                        v.zero_()
                save_file(tensors, str(p))
                ap = out / f"rank-{r}.json"
                app = read_json(ap)
                app["pending_tokens"] = 0
                if mode == "dcp-cursor":
                    # A physical producer cursor without its outstanding queue skips useful records.
                    app["feeding"]["queue"] = []
                ap.write_text(json.dumps(app))
        conversion = time.monotonic() - started
        try:
            train(
                case["new"],
                [
                    str(src),
                    str(root / mode),
                    "--resume",
                    str(out),
                    "--end",
                    str(case["end"]),
                ],
                root / f"{mode}.log",
                endpoint_time(),
            )
        except RuntimeError:
            # Only a recognizable input-continuity refusal belongs to this ablation.
            if (
                mode != "dcp-cursor"
                or b"pack sequence differs at"
                not in (root / f"{mode}.log").read_bytes()
            ):
                raise
            result.append({"mode": mode, "status": "skipped_prefetched_packs"})
            continue
        mark = compare(
            root / mode / "observed",
            root / "dense",
            read_json(out / "manifest.json")["done"],
            case["cut"],
        )
        result.append(
            dict(
                mode=mode,
                converter_seconds=conversion,
                total_seconds=time.monotonic() - started,
                **mark,
            )
        )
    return result


def main() -> None:
    """Run explicit selected or all source-bound cases in fresh output directories."""

    def stop(signum: int, frame: object) -> None:
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, stop)
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ids", nargs="*")
    parser.add_argument(
        "--modes",
        nargs="+",
        default=["exact", "rollback", "weights-only", "dcp-loader", "dcp-cursor"],
    )
    ns = parser.parse_args()
    torch.set_num_threads(1)
    cases = json.loads(ns.suite.read_text())
    selection = [c for c in cases if ns.ids is None or c["id"] in ns.ids]
    if not selection or ns.ids is not None and len(selection) != len(ns.ids):
        raise ValueError("unrecognized case selection")
    ns.output.mkdir(parents=True, exist_ok=False)
    for c in selection:
        run = ns.output / c["id"]
        r = control(c, run, ns.modes)
        (run / "result.json").write_text(json.dumps(r, indent=2) + "\n")
        print(json.dumps({"id": c["id"], "observations": r}), flush=True)


if __name__ == "__main__":
    main()
