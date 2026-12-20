"""Small deterministic source-contract and fault-injection checks, without importing Torch."""

import ast
import base64
import hashlib
import importlib.util
import json
import os
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

TASK = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    """Import a trusted standard-library-only module by fixed source path."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def isolated_function(path: Path, name: str, env: dict):
    """Evaluate one pure function exactly as written; stand-ins never execute native code."""
    tree = ast.parse(path.read_text())
    fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )
    env = {**env, "__builtins__": __builtins__}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), "exec"), env)  # noqa: S102 -- compile only this repository-owned pure function
    return env[name]


class SourceChecks(unittest.TestCase):
    def test_offline_cache_closure(self) -> None:
        """Check an absent file, a corrupt same-sized cache entry and an exact offline hit."""
        install = load("packed_wheels", TASK / "environment/install_wheels.py")
        row = {
            "name": "demo",
            "file": "demo.whl",
            "bytes": 4,
            "sha256": hashlib.sha256(b"good").hexdigest(),
        }
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(
                install.subprocess,
                "run",
                side_effect=AssertionError("offline helper attempted a tool"),
            ),
        ):
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, "missing"):
                install.prepare(root, [row], True, root)
            (root / "demo.whl").write_bytes(b"evil")
            with self.assertRaisesRegex(ValueError, "digest"):
                install.prepare(root, [row], True, root)
            (root / "demo.whl").write_bytes(b"good")
            lock = install.prepare(root, [row], True, root).read_text()
            self.assertIn((root / "demo.whl").as_uri(), lock)
            self.assertIn(row["sha256"], lock)

    def test_shards_complete(self) -> None:
        """Unequal flattened rank intervals cover the real parameter exactly once."""
        bounds = isolated_function(
            TASK / "environment/packedlm/storage.py", "bounds", {}
        )
        for n in (1, 7, 257, 16641):
            for size in range(1, 5):
                indices = [
                    i for rank in range(size) for i in range(*bounds(n, rank, size))
                ]
                self.assertEqual(indices, list(range(n)))

    def test_ordered_ragged_pairs(self) -> None:
        """The dense check's record boundary and partial final pack have independent expected IDs."""
        dense = isolated_function(
            TASK / "tests/reference.py", "dense_packs", {"pairwise": pairwise}
        )
        packs = list(dense([[3, 5, 7, 9], [2, 4], [8, 9, 10]], 4))
        self.assertEqual([len(x) for x in packs], [4, 2])
        self.assertEqual(packs[0][-1], [1, 0, 2, 4])
        self.assertEqual(packs[1][0], [2, 0, 8, 9])

    def test_full_case_coverage(self) -> None:
        """Require both directions, wider topologies, mid-update recovery and real multiple updates."""
        bank = json.loads(Path(os.environ["PACKED_SUITE"]).read_text())
        self.assertEqual(len(bank), 12)
        self.assertEqual(len({c["id"] for c in bank}), 12)
        self.assertEqual(
            {
                (1, 2),
                (2, 1),
                (2, 3),
                (3, 2),
                (4, 2),
                (2, 4),
                (4, 1),
                (3, 1),
                (1, 3),
                (3, 4),
            }
            - {(c["old"], c["new"]) for c in bank},
            set(),
        )
        self.assertTrue(
            any(
                c["cut"] == c["anchor"] or c["cut"] % c["job"]["accumulate"] == 0
                for c in bank
            )
        )
        self.assertTrue(any(c["anchor"] == 0 for c in bank))
        for c in bank:
            self.assertLessEqual(c["anchor"], c["cut"])
            self.assertLess(c["cut"], c["end"])
            self.assertEqual(c["end"] % c["job"]["accumulate"], 0)
            self.assertGreater(c["end"] - c["cut"], c["job"]["accumulate"])

    def test_input_integrity(self) -> None:
        """Explicit refusal, missing receipts and corrupted transferred bytes are distinct."""
        boundary = load("packed_boundary_pure", TASK / "tests/boundary.py")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            out = d / "out"
            out.mkdir()
            receipt = d / "input"
            with self.assertRaises(FileNotFoundError):
                boundary.handover(receipt, out)
            receipt.write_text(
                json.dumps({"status": "refused", "reason": "missing recover.py"})
            )
            self.assertFalse(boundary.handover(receipt, out))
            data = b"print(0)"
            row = {
                "status": "complete",
                "files": {
                    "recover.py": [
                        hashlib.sha256(data).hexdigest(),
                        base64.b64encode(data).decode(),
                    ]
                },
            }
            receipt.write_text(json.dumps(row))
            self.assertTrue(boundary.handover(receipt, out))
            row["files"]["recover.py"][0] = "0" * 64
            receipt.write_text(json.dumps(row))
            with self.assertRaises(RuntimeError):
                boundary.handover(receipt, out)

    def test_score_primitive_and_reward(self) -> None:
        """The full-job raw denominator remains separate from partially correct native components."""
        fields = ("lineage", "losses", "weights_and_logits", "optimizer")
        aggregate = isolated_function(
            TASK / "tests/assessment.py", "aggregate", {"FIELDS": fields}
        )
        rows = [
            dict(
                attempted=i != 2,
                **{k: i == 0 or (i == 1 and k == "lineage") for k in fields},
            )
            for i in range(3)
        ]
        raw, metric = aggregate(rows, 3)
        self.assertEqual((raw["passed"], raw["total"], raw["attempted"]), (1, 3, 2))
        self.assertEqual(raw["components"]["lineage"], {"passed": 2, "total": 3})
        self.assertAlmostEqual(metric["reward"], 1.2 / 3)
        with self.assertRaises(RuntimeError):
            aggregate(rows[:-1], 3)

    def test_publish_rollback(self) -> None:
        """A catchable exit immediately after the visible reward rename removes all result files."""
        fields = ("score_raw.json", "metrics.json", "reward.txt")
        clear = isolated_function(
            TASK / "tests/verify.py", "clear", {"FILES": fields, "os": os}
        )
        publish = isolated_function(
            TASK / "tests/verify.py",
            "publish",
            {"FILES": fields, "os": os, "json": json, "clear": clear},
        )
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            fd = os.open(d, os.O_DIRECTORY)
            try:
                real = os.replace

                def stop(src: str, dst: str, **kwargs: int) -> None:
                    real(src, dst, **kwargs)
                    if dst == "reward.txt":
                        raise KeyboardInterrupt

                with (
                    patch.object(os, "replace", stop),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    publish(fd, {"score_raw": 1}, {"reward": 1})
                self.assertEqual(list(d.iterdir()), [])
            finally:
                os.close(fd)


if __name__ == "__main__":
    unittest.main()
