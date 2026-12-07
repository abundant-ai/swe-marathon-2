"""The private instance set: rows of rungs, easy and hard instances, and how runs are seeded.

``tests/private/ladder.json`` (written by ``scripts/make_ladder.py``) holds a
salt and, for every instance id, a family, its parameters, and its group.
Each instance's encoding, action order, and episode-bound padding are drawn
from the salt and its id, so they differ from the public ``delay_lab``
instances with the same parameters and cannot be reproduced without the salt.
"""

from __future__ import annotations

import json
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from delay_lab.families import FAMILIES, Family
from delay_lab.instance import Instance
from verifier.heldout import HELDOUT_FAMILIES

ALL_FAMILIES: dict[str, type[Family]] = {**FAMILIES, **HELDOUT_FAMILIES}


def build_family(name: str, params: dict[str, Any]) -> Family:
    """A public or held-out family from its name and parameters."""
    return ALL_FAMILIES[name](**params)


def derive(salt: int, *parts: Any) -> int:
    """A 31-bit seed from the salt and any labels."""
    return zlib.crc32(json.dumps([salt, *parts]).encode()) & 0x7FFFFFFF


@dataclass(frozen=True)
class Row:
    """A row of rungs: rung length -> instance id, lowest first."""

    name: str
    group: str  # "C" or "J"
    label: str
    rungs: tuple[tuple[int, str], ...]


@dataclass
class Ladder:
    salt: int
    specs: dict[str, dict[str, Any]]
    rows: list[Row]
    easy: list[str]
    hard: list[str]
    determinism: str
    _cache: dict[str, Instance]

    def instance(self, instance_id: str) -> Instance:
        """The instance with its salted encoding."""
        if instance_id not in self._cache:
            spec = self.specs[instance_id]
            family = build_family(spec["family"], spec["params"])
            self._cache[instance_id] = Instance.create(family, derive(self.salt, "instance", instance_id),
                                                       name=instance_id)
        return self._cache[instance_id]

    def twin(self, instance_id: str, kind: str) -> tuple[str, Instance]:
        """The memory or credit twin of an instance, with the same encoding seed."""
        twin_id = f"{instance_id}:{kind}"
        if twin_id not in self._cache:
            self._cache[twin_id] = self.instance(instance_id).twin(kind)
        return twin_id, self._cache[twin_id]

    def seeds(self, count: int) -> list[int]:
        """Training seeds of the instance runs."""
        return [derive(self.salt, "seed", k) % 100_000 for k in range(count)]


def load(path: Path, salt: int | None = None) -> Ladder:
    """Read the ladder; ``salt`` overrides the stored salt (local checks only)."""
    data = json.loads(path.read_text())
    rows = [Row(r["name"], r["group"], r["label"], tuple((int(c), i) for c, i in sorted(
        ((int(k), v) for k, v in r["rungs"].items())))) for r in data["rows"]]
    return Ladder(int(data["salt"] if salt is None else salt), data["instances"], rows, list(data["easy"]),
                  list(data["hard"]), data["determinism"], {})
