"""Writing a project (a map of relative path to text) into a new folder."""

import os


def write(root, files, owner=None):
    """Create root and write every file under it. Paths are relative, '/'-separated and never
    climb out of root. With owner (uid, gid), every created folder and file is given to it and
    only it can read them (folders 0700, files 0600)."""
    os.makedirs(root)
    made = [root]
    for rel, text in sorted(files.items()):
        parts = rel.split("/")
        if rel.startswith("/") or any(p in ("", ".", "..") for p in parts):
            raise ValueError(f"bad project path {rel!r}")
        cur = root
        for part in parts[:-1]:
            cur = os.path.join(cur, part)
            if not os.path.isdir(cur):
                os.mkdir(cur)
                made.append(cur)
        path = os.path.join(root, *parts)
        with open(path, "w", encoding="utf-8", newline="") as h:
            h.write(text)
        made.append(path)
    if owner:
        for path in made:
            os.chown(path, *owner)
            os.chmod(path, 0o700 if os.path.isdir(path) else 0o600)
