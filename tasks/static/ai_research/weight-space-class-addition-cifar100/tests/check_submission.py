"""Schema check of a submission. It reads tensors only; it never runs the model.

Usage: python3 check_submission.py [/app/submission] [/app/inputs/spec.json]
Prints one line per file model_1.safetensors ... model_10.safetensors and exits 0 when all can be graded:
exact tensor names and shapes of spec.json["tensors"], dtype float32, finite values, at most 64 MB, a regular
file (not a symbolic link). A file that fails is scored as accuracy 0 for its increment; the others still count.
"""

import json
import sys
from pathlib import Path

MAX_BYTES = 64_000_000


def check(path: Path, spec_path: Path) -> dict:
    """Check one weight file against the tensor list of the spec.

    Args:
        path: The safetensors file.
        spec_path: spec.json with a "tensors" mapping of name to shape.

    Returns:
        {"valid": True, "tensors": n, "bytes": size} or {"valid": False, "reason": text}.

    Raises:
        MemoryError, OSError: The checker itself failed; the verifier treats that as its own fault.
    """
    import numpy as np
    from safetensors.numpy import load_file

    path = Path(path)
    schema = json.loads(Path(spec_path).read_text())["tensors"]
    if path.is_symlink() or not path.is_file():
        return {"valid": False, "reason": f"missing submission file: {path}"}
    if path.stat().st_size > MAX_BYTES:
        return {"valid": False, "reason": "file larger than 64 MB"}
    try:
        weights = load_file(str(path))
    except (MemoryError, OSError):
        raise
    except Exception as error:  # noqa: BLE001 - an unreadable file is the writer's failure
        return {"valid": False, "reason": f"not a readable safetensors file: {type(error).__name__}"}
    problems = []
    missing, extra = sorted(set(schema) - set(weights)), sorted(set(weights) - set(schema))
    if missing:
        problems.append("missing tensors: " + ", ".join(missing[:5]))
    if extra:
        problems.append("unexpected tensors: " + ", ".join(extra[:5]))
    for name in sorted(set(weights) & set(schema)):
        value = weights[name]
        if value.dtype != np.float32:
            problems.append(f"{name}: dtype {value.dtype}, expected float32")
        if list(value.shape) != list(schema[name]):
            problems.append(f"{name}: shape {list(value.shape)}, expected {schema[name]}")
        elif not np.isfinite(value).all():
            problems.append(f"{name}: non-finite values")
    if problems:
        return {"valid": False, "reason": "; ".join(problems[:20])}
    return {"valid": True, "tensors": len(schema), "bytes": path.stat().st_size}


def main() -> int:
    """Check every increment's file and print one JSON line each."""
    args = sys.argv[1:]
    folder = Path(args[0] if args else "/app/submission")
    spec_path = Path(args[1] if len(args) > 1 else "/app/inputs/spec.json")
    count = len(json.loads(spec_path.read_text())["increments"])
    ok = True
    for k in range(1, count + 1):
        result = check(folder / f"model_{k}.safetensors", spec_path)
        print(f"model_{k}.safetensors", json.dumps(result))
        ok = ok and result["valid"]
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
