"""World folders: the customer's files for one or more revisions, plus the lab's description of the
backends, proxies and requests that go with them.

A world folder holds either `resources/` (one revision) or `revisions/1/`, `revisions/2/`, ... (a
sequence of complete file sets), and `world.json`:

    {
      "name": "quickstart",
      "backends": [{"id": "web", "kind": "http", "port": 3000}, ...],
      "requests": [{"id": "r1", "proto": "http", "port": 8888, "host": "www.yard.mbf",
                    "method": "GET", "path": "/", "headers": [["x-team", "dock"]], ...}, ...],
      "steps": [...]          (sequences only)
    }

Backend kinds: `http` (HTTP/1.1 and h2c), `grpc`, `tls` (TLS, then HTTP/1.1 inside), `tcp`.
A `tls` backend also names `cert` and `key` (PEM text).
"""

import json
import os

import yaml

BACKEND_KINDS = ("http", "grpc", "tls", "tcp")
REQUEST_PROTOS = ("http", "https", "grpc", "tls", "tcp")
MAX_REQUESTS = 400


class WorldError(Exception):
    pass


def _read_yaml_docs(path):
    with open(path, encoding="utf-8") as h:
        text = h.read()
    try:
        return [d for d in yaml.safe_load_all(text) if d is not None]
    except yaml.YAMLError as e:
        raise WorldError(f"{path} is not valid YAML: {e}") from e


def load_file_set(folder):
    """Return {file name: text} for the YAML files of one revision, in name order."""
    if not os.path.isdir(folder):
        raise WorldError(f"missing folder {folder}")
    files = {}
    for name in sorted(os.listdir(folder)):
        if name.startswith(".") or not (name.endswith((".yaml", ".yml"))):
            continue
        p = os.path.join(folder, name)
        if not os.path.isfile(p):
            continue
        with open(p, encoding="utf-8") as h:
            files[name] = h.read()
    return files


def objects_of(files):
    """Parse a file set into a list of (file name, object) pairs."""
    out = []
    for name, text in files.items():
        try:
            docs = [d for d in yaml.safe_load_all(text) if d is not None]
        except yaml.YAMLError as e:
            raise WorldError(f"{name} is not valid YAML: {e}") from e
        for d in docs:
            if not isinstance(d, dict) or "kind" not in d:
                raise WorldError(f"{name} holds a document without a kind")
            out.append((name, d))
    return out


class World:
    def __init__(self, folder):
        self.folder = folder
        meta_path = os.path.join(folder, "world.json")
        if not os.path.isfile(meta_path):
            raise WorldError(f"missing world.json in {folder}")
        with open(meta_path, encoding="utf-8") as h:
            self.meta = json.load(h)
        self.name = self.meta.get("name") or os.path.basename(os.path.normpath(folder))
        rev_root = os.path.join(folder, "revisions")
        if os.path.isdir(rev_root):
            numbers = sorted(int(n) for n in os.listdir(rev_root) if n.isdigit())
            if not numbers or numbers != list(range(1, len(numbers) + 1)):
                raise WorldError("revisions/ must hold 1, 2, ... without gaps")
            self.revisions = [
                load_file_set(os.path.join(rev_root, str(n))) for n in numbers
            ]
        else:
            self.revisions = [load_file_set(os.path.join(folder, "resources"))]
        self.backends = self.meta.get("backends", [])
        self.requests = self.meta.get("requests", [])
        self.steps = self.meta.get("steps", [])
        self.load = self.meta.get("load")
        self._check()

    def _check(self):
        seen = set()
        for b in self.backends:
            if b.get("kind") not in BACKEND_KINDS:
                raise WorldError("backend {!r} has an unknown kind".format(b.get("id")))
            if b["id"] in seen:
                raise WorldError("backend id {!r} repeats".format(b["id"]))
            seen.add(b["id"])
            port = int(b["port"])
            if not 1024 <= port <= 65535:
                raise WorldError("backend {!r} port must be 1024-65535".format(b["id"]))
            if b["kind"] == "tls" and not (b.get("cert") and b.get("key")):
                raise WorldError("tls backend {!r} needs cert and key".format(b["id"]))
        ids = set()
        for r in self.all_requests():
            if r.get("proto", "http") not in REQUEST_PROTOS:
                raise WorldError(
                    "request {!r} has an unknown proto".format(r.get("id"))
                )
            if r["id"] in ids:
                raise WorldError("request id {!r} repeats".format(r["id"]))
            ids.add(r["id"])
        if len(ids) > MAX_REQUESTS:
            raise WorldError(f"a world holds at most {MAX_REQUESTS} requests")

    def all_requests(self):
        out = list(self.requests)
        for s in self.steps:
            out.extend(s.get("checks", []))
        return out

    def objects(self, revision=1):
        return objects_of(self.revisions[revision - 1])
