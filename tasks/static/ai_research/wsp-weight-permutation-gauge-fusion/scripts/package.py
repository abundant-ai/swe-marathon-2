"""Package `wsp-weight-permutation-gauge-fusion` as a flat single-step runtime bundle and print its content hash.

Usage:
    python3 scripts/package.py --assets <dir_with_generated_pt_files> [--output DIR] [--check-only]

The bundle includes only runtime files (`task.toml`, `instruction.md`, `environment/`,
`solution/`, `tests/` with `tests/worker.py`, `tests/public_model.py`, staged
`tests/public_data/`, and staged `tests/private/`). Task-root `README.md`, `checks/`,
`scripts/`, `experiment/`, and `.gitignore` are strictly excluded from the bundle.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
EXCLUDED_TOP = {"README.md", "checks", "scripts", "experiment", ".gitignore"}
EXECUTABLE = {"solution/solve.sh", "tests/test.sh"}

# Public files copied into environment/app/data/ (agent image)
ENV_PUBLIC_ASSETS = [
    "environment/app/data/cal_unlabeled.pt",
    "environment/app/data/dev_eval.pt",
    "environment/app/data/models",
]

# Approved public inputs staged read-only at /app/data/ in the separate verifier image
VERIFIER_PUBLIC_ASSETS = [
    ("environment/app/data/cal_unlabeled.pt", "cal_unlabeled.pt"),
    ("environment/app/data/models/metadata.json", "models/metadata.json"),
    ("environment/app/data/models/model_0.pt", "models/model_0.pt"),
    ("environment/app/data/models/model_1.pt", "models/model_1.pt"),
    ("environment/app/data/models/model_2.pt", "models/model_2.pt"),
    ("environment/app/data/models/model_3.pt", "models/model_3.pt"),
]

# Root-only private verifier fixtures staged under /tests/private/
PRIVATE_ASSETS = [
    ("tests/hidden_eval.pt", "hidden_eval.pt"),
    ("environment/app/data/cal_unlabeled.pt", "cal_unlabeled.pt"),
    ("environment/app/data/models", "models"),
]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def collect_tree(root: Path, prefix: str, out: dict[str, bytes]) -> None:
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(root).parts
        if any(part in ("__pycache__", ".pytest_cache", ".git") for part in rel_parts):
            continue
        if p.name == ".DS_Store" or p.suffix == ".pyc":
            continue
        rel = (
            f"{prefix}/{p.relative_to(root).as_posix()}"
            if prefix
            else p.relative_to(root).as_posix()
        )
        out[rel] = p.read_bytes()


def collect(assets_dir: Path) -> dict[str, bytes]:
    content: dict[str, bytes] = {}
    for top in ("task.toml", "instruction.md"):
        content[top] = (TASK / top).read_bytes()
    for sub in ("environment", "solution", "tests"):
        collect_tree(TASK / sub, sub, content)

    # Stage generated public inputs into environment/app/data/ (never hidden eval!)
    for src_rel in ENV_PUBLIC_ASSETS:
        src = assets_dir / src_rel
        if not src.exists():
            raise FileNotFoundError(f"Missing generated public asset: {src}")
        if src.is_dir():
            collect_tree(src, src_rel, content)
        else:
            content[src_rel] = src.read_bytes()

    # Stage approved read-only public inputs into tests/public_data/ (mounted at /app/data/ in verifier)
    for src_rel, pub_rel in VERIFIER_PUBLIC_ASSETS:
        src = assets_dir / src_rel
        if not src.is_file():
            raise FileNotFoundError(f"Missing approved verifier public asset: {src}")
        content[f"tests/public_data/{pub_rel}"] = src.read_bytes()

    # Stage trusted root-only reference assets + private hidden eval into tests/private/
    for src_rel, priv_rel in PRIVATE_ASSETS:
        src = assets_dir / src_rel
        if not src.exists():
            raise FileNotFoundError(f"Missing generated private verifier asset: {src}")
        dst_rel = f"tests/private/{priv_rel}"
        if src.is_dir():
            collect_tree(src, dst_rel, content)
        else:
            content[dst_rel] = src.read_bytes()

    # Ensure required verifier modules exist in bundle
    for req in (
        "tests/verify.py",
        "tests/worker.py",
        "tests/public_model.py",
        "tests/manifest.json",
    ):
        if req not in content:
            raise FileNotFoundError(f"Missing required verifier file in bundle: {req}")

    # Verify SHA-256 against tests/manifest.json across env, public_data, and private copies
    manifest = json.loads(
        (TASK / "tests" / "manifest.json").read_text(encoding="utf-8")
    )
    cal_expected = manifest.get("cal_unlabeled_sha256")
    if not cal_expected:
        raise ValueError("tests/manifest.json missing cal_unlabeled_sha256")
    for rel_path in (
        "environment/app/data/cal_unlabeled.pt",
        "tests/public_data/cal_unlabeled.pt",
        "tests/private/cal_unlabeled.pt",
    ):
        actual = sha256_bytes(content[rel_path])
        if actual != cal_expected:
            raise ValueError(
                f"SHA-256 mismatch for {rel_path}: expected {cal_expected}, got {actual}"
            )

    model_hashes = manifest.get("model_sha256")
    if not isinstance(model_hashes, dict) or len(model_hashes) != 4:
        raise ValueError("tests/manifest.json missing 4-entry model_sha256")
    for base_dir in (
        "environment/app/data/models",
        "tests/public_data/models",
        "tests/private/models",
    ):
        for fname, expected in model_hashes.items():
            rel_path = f"{base_dir}/{fname}"
            actual = sha256_bytes(content[rel_path])
            if actual != expected:
                raise ValueError(
                    f"SHA-256 mismatch for {rel_path}: expected {expected}, got {actual}"
                )

    # Guard against leaking author tooling, hidden eval, or dev eval into wrong directories
    for rel in content:
        top = rel.split("/", 1)[0]
        if top in EXCLUDED_TOP:
            raise AssertionError(f"Forbidden author file in bundle: {rel}")
        if rel.startswith("environment/") and "hidden_" in rel:
            raise AssertionError(f"Private hidden eval leaked into environment/: {rel}")
        if rel.startswith("tests/public_data/") and (
            "hidden_" in rel or "dev_eval" in rel
        ):
            raise AssertionError(
                f"Unapproved eval file leaked into tests/public_data/: {rel}"
            )

    return content


def digest(content: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for rel in sorted(content):
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(hashlib.sha256(content[rel]).digest())
        h.update(b"\n")
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--assets",
        required=True,
        help="Directory holding generated .pt checkpoints and tests/hidden_*.pt",
    )
    ap.add_argument(
        "--output",
        default=str(TASK / "experiment" / "bundles"),
        help="Output root for packaged flat bundles (Git-ignored)",
    )
    ap.add_argument(
        "--check-only",
        action="store_true",
        help="Verify staged assets and print deterministic bundle hash without writing files",
    )
    args = ap.parse_args()

    content = collect(Path(args.assets))
    full_hash = digest(content)
    total_bytes = sum(len(v) for v in content.values())
    summary = {
        "task": TASK.name,
        "hash": full_hash,
        "short_hash": full_hash[:12],
        "files": len(content),
        "bytes": total_bytes,
        "mb": round(total_bytes / (1024 * 1024), 2),
    }
    print(json.dumps(summary, indent=2))
    if args.check_only:
        return 0

    out_dir = Path(args.output) / "flat" / full_hash[:12] / TASK.name
    if out_dir.exists():
        shutil.rmtree(out_dir)
    for rel, data in content.items():
        dst = out_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        dst.chmod(0o755 if rel in EXECUTABLE else 0o644)
    print(f"Wrote bundle: {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
