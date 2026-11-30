"""Stop the image build when anything root may run or import could be changed by a user other
than root.

Judged: every directory on PATH and every directory python3 imports from (sys.path, and every
site-packages directory `site` may add, whether or not it exists yet), everything in a PATH
directory, everything below an import directory, and every link among them, hop by hop. Each path
is judged component by component from `/`: every directory it passes through, `/` included, and
every link on the way, followed to where it leads; a path that does not exist (yet) is judged by
the directories above it that do, where it could be made. A directory or file is wrong when a user
other than root owns it or a group or others may write to it. Prints what is wrong and exits 1;
exits 0 when nothing is.
"""

import os
import site
import stat
import sys

HOPS = 40  # links followed for one path, at most
ROOT_UID = 0  # the owner everything judged must have


def components(path: str) -> list[str]:
    return [part for part in path.split("/") if part not in ("", ".")]


class Gate:
    def __init__(self) -> None:
        self.judged: set[str] = set()
        self.wrong: list[str] = []

    def judge_entry(self, path: str) -> None:
        """One entry by itself (lstat): a link only by the directory it stands in."""
        if path in self.judged:
            return
        self.judged.add(path)
        info = os.lstat(path)
        if stat.S_ISLNK(info.st_mode):
            return
        if info.st_uid != ROOT_UID or info.st_mode & 0o022:
            self.wrong.append(path)

    def judge_path(self, path: str, hops: int = 0) -> None:
        """Every component of `path` from `/`, links followed hop by hop, up to where it ends or
        the first component that does not exist."""
        current = "/"
        self.judge_entry(current)
        parts = components(path)
        for index, part in enumerate(parts):
            if part == "..":
                current = os.path.dirname(current)
                continue
            candidate = os.path.join(current, part)
            if not os.path.lexists(candidate):
                return
            self.judge_entry(candidate)
            if os.path.islink(candidate):
                if hops >= HOPS:
                    self.wrong.append(f"{candidate} (more than {HOPS} links in a row)")
                    return
                target = os.readlink(candidate)
                base = "/" if target.startswith("/") else current
                rest = "/".join([target, *parts[index + 1 :]])
                self.judge_path(os.path.join(base, rest), hops + 1)
                return
            current = candidate

    def judge_contents(self, folder: str, below: bool) -> None:
        """What a directory holds (everything below it with `below`), each entry by itself and
        every link to where it leads."""
        if not os.path.isdir(folder):
            return
        for top, folders, files in os.walk(folder):
            for name in folders + files:
                path = os.path.join(top, name)
                self.judge_entry(path)
                if os.path.islink(path):
                    self.judge_path(path)
            if not below:
                break


def main() -> int:
    gate = Gate()
    on_path = [part for part in os.environ.get("PATH", "").split(":") if part]
    imports = [part for part in sys.path if part]
    imports += list(site.getsitepackages())
    for folder in on_path + imports:
        gate.judge_path(os.path.abspath(folder))
    for folder in on_path:
        gate.judge_contents(os.path.realpath(folder), below=False)
    for folder in imports:
        gate.judge_contents(os.path.realpath(folder), below=True)
    if gate.wrong:
        print(
            "writable by others than root, on PATH, in an import directory or above one: "
            + " ".join(sorted(set(gate.wrong))),
            file=sys.stderr,
        )
        return 1
    print(
        f"path gate: {len(gate.judged)} entries judged, none writable by others than root"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
