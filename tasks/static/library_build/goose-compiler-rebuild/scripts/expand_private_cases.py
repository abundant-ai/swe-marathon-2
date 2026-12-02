"""Append reviewed coverage additions to an existing private corpus."""

import argparse
import json
from pathlib import Path


def read_cases(path: Path) -> list[dict[str, object]]:
    """Load case records and validate their required runtime fields.

    Args:
        path: JSON file containing a cases array.

    Returns:
        Records preserving all original metadata and input values.

    Raises:
        TypeError: The top-level JSON value has the wrong shape.
        ValueError: A record lacks a valid ID, argv list, files mapping or stdin.
    """
    data: object = json.loads(path.read_text())
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise TypeError(f"{path}: expected a cases array")
    cases: list[dict[str, object]] = []
    for item in data["cases"]:
        if not isinstance(item, dict) or not all(isinstance(key, str) for key in item):
            raise ValueError(f"{path}: invalid case record")
        if (
            not isinstance(item.get("id"), str)
            or not isinstance(item.get("argv"), list)
            or not all(isinstance(word, str) for word in item["argv"])
            or not isinstance(item.get("files"), dict)
            or not all(
                isinstance(name, str) and isinstance(text, str)
                for name, text in item["files"].items()
            )
            or item.get("stdin") is not None
            and not isinstance(item["stdin"], str)
        ):
            raise ValueError(f"{path}: malformed case {item.get('id')}")
        cases.append(dict(item))
    identities = [case["id"] for case in cases]
    if len(set(identities)) != len(identities):
        raise ValueError(f"{path}: duplicate case IDs")
    return cases


def main() -> None:
    """Append a curated addition file without changing any baseline case.

    Read both input corpora, reject overlapping IDs, and write their ordered
    concatenation to the requested path. Reload the result to verify that the
    original prefix and additions were preserved exactly. Inputs can remain in
    the ignored experiment directory while the output feeds normal packaging.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--additions", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    baseline = read_cases(args.baseline)
    additions = read_cases(args.additions)
    overlap = {case["id"] for case in baseline} & {case["id"] for case in additions}
    if overlap:
        raise ValueError(f"Overlapping case IDs: {sorted(overlap)}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    combined = baseline + additions
    args.output.write_text(json.dumps({"cases": combined}, sort_keys=True) + "\n")
    assert read_cases(args.output) == combined
    print(
        f"Preserved {len(baseline)} baseline cases; appended {len(additions)}; total {len(combined)}"
    )


if __name__ == "__main__":
    main()
