"""The index directory: the stored tables, the alias list, customer keys and the answer cache."""

from __future__ import annotations

import json
import os
import tempfile

from .graph import Graph
from .sources import read_export

FILES = ("tables.json", "aliases.json", "keys.json")


class Index:
    def __init__(self, path):
        self.path = path
        self.tables, self.aliases, self.keys = {}, {}, {}

    @classmethod
    def load(cls, path):
        idx = cls(path)
        with open(os.path.join(path, "tables.json"), encoding="utf-8") as f:
            idx.tables = json.load(f)
        with open(os.path.join(path, "aliases.json"), encoding="utf-8") as f:
            idx.aliases = json.load(f)
        with open(os.path.join(path, "keys.json"), encoding="utf-8") as f:
            idx.keys = json.load(f)
        return idx

    def write(self, name, data):
        os.makedirs(self.path, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, os.path.join(self.path, name))

    def save(self):
        self.write("tables.json", self.tables)
        self.write("aliases.json", self.aliases)
        self.write("keys.json", self.keys)

    def learn_names(self):
        """Add every name the tables give a customer to the alias list."""
        t = self.tables
        for crm in sorted(t["accounts"]):
            self.aliases.setdefault(t["accounts"][crm]["name"], crm)
        for row in t["name_history"].values():
            self.aliases.setdefault(row["former_name"], row["crm_id"])
        for row in t["trading_names"].values():
            self.aliases.setdefault(row["trading_name"], row["crm_id"])

    def learn_codenames(self, graph):
        for code, target in graph.codenames().items():
            node = graph.lookup(target)
            if node:
                self.aliases[code] = graph.nodes[node][0]

    def build(self):
        graph = Graph(self.tables, self.aliases, self.keys)
        self.learn_codenames(graph)
        self.write(
            "graph.json",
            {
                "customers": {n: rows for n, rows in graph.nodes.items()},
                "contracts": {
                    no: {**t, "fee": str(t["fee"])} for no, t in graph.contracts.items()
                },
                "tickets": graph.tickets,
                "incidents": {
                    i: {**v, "nodes": sorted(v["nodes"])}
                    for i, v in graph.incidents.items()
                },
            },
        )
        return graph


def ingest(export_dir, path):
    idx = Index(path)
    idx.tables = read_export(export_dir)
    idx.learn_names()
    idx.build()
    idx.save()
    return idx
