"""Package `wsp-transformer-knowledge-surgery-unlearning` as a flat single-step runtime bundle and print its content hash.

Usage:
    python3 scripts/package.py --assets <dir_with_generated_pt_files> [--output DIR] [--check-only]

The bundle includes only runtime files (`task.toml`, `instruction.md`, `environment/`,
`solution/`, `tests/` with staged `tests/public_data/` and `tests/private/`). Task-root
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

# Generated binaries staged into environment/app/data/
ENV_BINARY_ASSETS = [
    "environment/app/data/base_transformer.pt",
    "environment/app/data/retain_cal.pt",
    "environment/app/data/dev_eval.pt",
]

# The 4 approved read-only public inputs staged into tests/public_data/ (copied to /app/data/ in verifier image)
VERIFIER_PUBLIC_ASSETS = [
    ("environment/app/data/base_transformer.pt", "base_transformer.pt"),
    ("environment/app/data/edit_spec.json", "edit_spec.json"),
    ("environment/app/data/retain_cal.pt", "retain_cal.pt"),
    ("environment/app/data/tokenizer.json", "tokenizer.json"),
]

# Strictly private hidden evaluation fixture staged ONLY into tests/private/
VERIFIER_PRIVATE_ASSETS = [
    ("tests/hidden_eval.pt", "hidden_eval.pt"),
]

SHA_CHECKS = [
    ("base_transformer_sha256", "environment/app/data/base_transformer.pt"),
    ("base_transformer_sha256", "tests/public_data/base_transformer.pt"),
    ("edit_spec_sha256", "environment/app/data/edit_spec.json"),
    ("edit_spec_sha256", "tests/public_data/edit_spec.json"),
    ("retain_cal_sha256", "environment/app/data/retain_cal.pt"),
    ("retain_cal_sha256", "tests/public_data/retain_cal.pt"),
    ("tokenizer_sha256", "environment/app/data/tokenizer.json"),
    ("tokenizer_sha256", "tests/public_data/tokenizer.json"),
    ("hidden_eval_sha256", "tests/private/hidden_eval.pt"),
]

REQUIRED_VERIFIER_FILES = (
    "tests/Dockerfile",
    "tests/test.sh",
    "tests/verify.py",
    "tests/worker.py",
    "tests/public_model.py",
    "tests/manifest.json",
    "tests/private/hidden_eval.pt",
    "tests/public_data/base_transformer.pt",
    "tests/public_data/edit_spec.json",
    "tests/public_data/retain_cal.pt",
    "tests/public_data/tokenizer.json",
)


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
    for src_rel in ENV_BINARY_ASSETS:
        src = assets_dir / src_rel
        if not src.exists():
            raise FileNotFoundError(f"Missing generated public asset: {src}")
        content[src_rel] = src.read_bytes()

    # Stage the 4 approved public files into tests/public_data/ (read-only /app/data/ in verifier image)
    for src_rel, pub_name in VERIFIER_PUBLIC_ASSETS:
        if src_rel in content:
            data = content[src_rel]
        else:
            src = assets_dir / src_rel
            if not src.exists():
                raise FileNotFoundError(
                    f"Missing public asset for verifier staging: {src}"
                )
            data = src.read_bytes()
        content[f"tests/public_data/{pub_name}"] = data

    # Stage strictly private hidden eval into tests/private/
    for src_rel, priv_name in VERIFIER_PRIVATE_ASSETS:
        src = assets_dir / src_rel
        if not src.exists():
            raise FileNotFoundError(f"Missing private verifier asset: {src}")
        content[f"tests/private/{priv_name}"] = src.read_bytes()

    for req in REQUIRED_VERIFIER_FILES:
        if req not in content:
            raise FileNotFoundError(f"Missing required verifier file in bundle: {req}")

    # Verify all SHA-256 digests against tests/manifest.json
    manifest = json.loads(
        (TASK / "tests" / "manifest.json").read_text(encoding="utf-8")
    )
    for manifest_key, rel_path in SHA_CHECKS:
        expected = manifest.get(manifest_key)
        if not expected:
            raise ValueError(f"Manifest missing required SHA-256 key: {manifest_key}")
        actual = sha256_bytes(content[rel_path])
        if actual != expected:
            raise ValueError(
                f"SHA-256 mismatch for {rel_path}: expected {expected}, got {actual}"
            )

    # Guard against leaking pretrain validation records in base_transformer.pt
    for ckpt_rel in (
        "environment/app/data/base_transformer.pt",
        "tests/public_data/base_transformer.pt",
    ):
        ckpt_bytes = content[ckpt_rel]
        if b"pretrain_metrics" in ckpt_bytes or b"lm_hidden_ppl" in ckpt_bytes:
            raise AssertionError(
                f"Base checkpoint contains forbidden pretrain_metrics record: {ckpt_rel}"
            )

    # Guard against leaking author tooling or hidden test data into candidate image or public_data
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
