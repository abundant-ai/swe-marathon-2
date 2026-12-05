"""Package `wsp-continual-image-classification` as a flat single-step runtime bundle and print its content hash.

Usage:
    python3 scripts/package.py --assets <dir_with_generated_pt_files> [--output DIR] [--check-only]

The bundle includes only runtime files (`task.toml`, `instruction.md`, `environment/`,
`solution/`, `tests/` with staged `tests/private/` and `tests/public_data/`). Task-root
`README.md`, `checks/`, `scripts/`, `experiment/`, and `.gitignore` are strictly excluded.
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
PUBLIC_ASSETS = [
    ("environment/app/data/base_resnet18.pt", "base_resnet18.pt"),
    ("environment/app/data/stage0_cal.pt", "stage0_cal.pt"),
    ("environment/app/data/dev_stream.pt", None),
]
VERIFIER_PUBLIC_ASSETS = [
    ("environment/app/data/base_resnet18.pt", "base_resnet18.pt"),
    ("environment/app/data/stage0_cal.pt", "stage0_cal.pt"),
]
PRIVATE_ASSETS = [
    ("tests/hidden_stream.pt", "hidden_stream.pt"),
    ("environment/app/data/base_resnet18.pt", "base_resnet18.pt"),
    ("environment/app/data/stage0_cal.pt", "stage0_cal.pt"),
]
TRUSTED_CONTRACT_PAIRS = [
    ("environment/app/wsp_continual/model.py", "tests/public_model.py"),
    ("environment/app/wsp_continual/stream_types.py", "tests/public_stream_types.py"),
]
SHA_CHECKS = [("base_checkpoint_sha256", "environment/app/data/base_resnet18.pt")]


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

    # Verify trusted verifier copies of public contracts match environment/app/wsp_continual/
    for app_rel, test_rel in TRUSTED_CONTRACT_PAIRS:
        if app_rel not in content or test_rel not in content:
            raise FileNotFoundError(
                f"Missing required contract pair: {app_rel} / {test_rel}"
            )
        if content[app_rel] != content[test_rel]:
            raise ValueError(
                f"Trusted verifier contract drifted from public app: {test_rel} != {app_rel}"
            )
    if "tests/worker.py" not in content:
        raise FileNotFoundError("Missing required verifier worker: tests/worker.py")

    # Stage generated public inputs into environment/app/data/ (never hidden eval!)
    for src_rel, _priv_name in PUBLIC_ASSETS:
        src = assets_dir / src_rel
        if not src.exists():
            raise FileNotFoundError(f"Missing generated public asset: {src}")
        if src.is_dir():
            collect_tree(src, src_rel, content)
        else:
            content[src_rel] = src.read_bytes()

    # Stage ONLY the two approved public inputs into tests/public_data/ (mounted read-only at /app/data/ in verifier)
    for src_rel, pub_rel in VERIFIER_PUBLIC_ASSETS:
        src = assets_dir / src_rel
        if not src.exists():
            raise FileNotFoundError(f"Missing approved public verifier asset: {src}")
        content[f"tests/public_data/{pub_rel}"] = src.read_bytes()

    # Stage trusted frozen reference assets + private hidden eval into tests/private/
    for src_rel, priv_rel in PRIVATE_ASSETS:
        src = assets_dir / src_rel
        if not src.exists():
            raise FileNotFoundError(f"Missing generated private verifier asset: {src}")
        dst_rel = f"tests/private/{priv_rel}"
        if src.is_dir():
            collect_tree(src, dst_rel, content)
        else:
            content[dst_rel] = src.read_bytes()

    # Verify SHA-256 against tests/manifest.json
    manifest = json.loads(
        (TASK / "tests" / "manifest.json").read_text(encoding="utf-8")
    )
    for manifest_key, rel_path in SHA_CHECKS:
        expected = manifest.get(manifest_key)
        if expected:
            actual = sha256_bytes(content[rel_path])
            if actual != expected:
                raise ValueError(
                    f"SHA-256 mismatch for {rel_path}: expected {expected}, got {actual}"
                )

    # Guard against leaking author tooling or hidden test data into candidate or public verifier dirs
    for rel in content:
        top = rel.split("/", 1)[0]
        if top in EXCLUDED_TOP:
            raise AssertionError(f"Forbidden author file in bundle: {rel}")
        if rel.startswith(("environment/", "tests/public_data/")) and "hidden_" in rel:
            raise AssertionError(f"Private hidden eval leaked into public path: {rel}")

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
