#!/usr/bin/env python3
"""/cua/bin/show: prints what the two programs show or wrote, side by side, for the CUA judge.

The judge reads the output of this tool only (cua-verify --judge-bash-output), never of free-form
shell, so a comparison's result comes from this code and not from text the explorer typed. Every
subcommand prints the submission's side, the reference's side and a RESULT line.

  show titles                 titles and sizes of each program's visible windows
  show clip [LINES]           clipboard text of each program, and their differences (timing,
                              cache and backup lines left out; folders as {WORK}, {HOME})
  show file PATH [LINES]      a file each program wrote: size, type, first lines, same or not
  show ls [PATH]              the files in each program's working folder (or a subfolder)
  show pdf PATH               page count and page size of a PDF from each program
  show zip PATH MEMBER [LINES]  first lines of one member of a zip (3MF) from each program
  show grep TEXT PATH         lines containing TEXT in a file from each program
  show conf [TEXT]            each program's settings file (lines containing TEXT)
  show procs                  how many processes of each program are running

PATH is relative to the working folders /cua/sub and /cua/ref. Files of the submission are
read without following links and only inside its own folders: the submission cannot point a
path at the reference's files.
"""
from __future__ import annotations

import difflib
import hashlib
import io
import os
import re
import stat
import subprocess
import sys
import zipfile

SIDES = (("SUBMISSION", "/cua/sub", "/cua/home-sub", ":2"), ("REFERENCE", "/cua/ref", "/cua/home-ref", ":3"))
XAUTH = "/cua/x/root.xauth"
MAX_READ = 4 << 20
MAX_HASH = 1 << 30
CONF = ".config/OpenSCAD/OpenSCAD.conf"
# Console lines that report an implementation's timings, caches and backup files. The scripted GUI
# sessions leave them out of console text (gui_grade.py, CONSOLE_NOISE); `clip` does the same.
NOISE = re.compile(r"^\s*(Total rendering time|Rendering finished|Geometries in cache|Geometry cache size"
                   r"|CGAL Polyhedrons in cache|CGAL cache size|Saved backup file)")
PLACES = (("/cua/home-sub", "{HOME}"), ("/cua/home-ref", "{HOME}"), ("/cua/sub", "{WORK}"), ("/cua/ref", "{WORK}"))


def as_compared(text: str) -> tuple[str, int]:
    """Clipboard text as `clip` compares it: without timing, cache and backup lines, and with each
    program's own folders written as {WORK} and {HOME}. Also the number of lines left out."""
    for path, name in PLACES:
        text = text.replace(path, name)
    rows = text.splitlines()
    kept = [r for r in rows if not NOISE.match(r)]
    return "\n".join(kept), len(rows) - len(kept)


def read_inside(root: str, rel: str, limit: int = MAX_READ) -> tuple[bytes | None, str, str | None]:
    """(the first `limit` bytes of root/rel, its size, the sha256 of the whole file), or
    (None, why, None). No links, regular files only, everything from one open file."""
    path = os.path.normpath(os.path.join(root, rel))
    if os.path.isabs(rel) or not (path + "/").startswith(root + "/"):
        return None, "path must be relative and stay inside the working folder", None
    if os.path.realpath(path) != path:
        return None, "not shown: the path goes through a link", None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, "missing", None
    except OSError as e:
        return None, f"cannot open: {e.strerror}", None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            return None, "not a regular file", None
        h, first, seen = hashlib.sha256(), b"", 0
        while seen < MAX_HASH:
            block = f.read(1 << 20)
            if not block:
                break
            h.update(block)
            if len(first) < limit:
                first += block[: limit - len(first)]
            seen += len(block)
        return first, f"{st.st_size} bytes", h.hexdigest()


def text_of(data: bytes) -> str | None:
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def run(cmd: list[str], display: str | None = None, timeout: float = 8) -> str:
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"}
    if display:
        env.update(DISPLAY=display, XAUTHORITY=XAUTH)
    try:
        p = subprocess.run(cmd, env=env, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return "(no answer)"
    return p.stdout.decode("utf-8", errors="replace")


def head(text: str, lines: int, width: int = 200) -> str:
    rows = text.splitlines()
    out = [r[:width] for r in rows[:lines]]
    if len(rows) > lines:
        out.append(f"... ({len(rows) - lines} more lines)")
    return "\n".join(out) if out else "(empty)"


def differences(a: str, b: str, limit: int = 30) -> list[str]:
    d = [ln[:200] for ln in difflib.unified_diff(a.splitlines(), b.splitlines(), "submission", "reference", n=0, lineterm="")
         if not ln.startswith(("---", "+++", "@@"))]
    return d[:limit] + ([f"... ({len(d) - limit} more differing lines)"] if len(d) > limit else [])


def result(same: bool, detail: str = "") -> None:
    print(f"RESULT: {'SAME' if same else 'DIFFERENT'}{' ' + detail if detail else ''}")


def compare_texts(texts: list[str | None], lines: int) -> None:
    for (name, *_), t in zip(SIDES, texts):
        print(f"--- {name} ({'no text' if t is None else f'{len(t.splitlines())} lines'})")
        print(head(t or "", lines))
    a, b = texts
    if a is None or b is None:
        result(False, "(one side has no text)")
    elif a == b:
        result(True)
    else:
        d = differences(a, b)
        result(False, "; lines only in the submission (-) and only in the reference (+):")
        print("\n".join(d))


def cmd_titles(_: list[str]) -> None:
    names = []
    for name, _root, _home, disp in SIDES:
        print(f"--- {name}")
        mine = []
        for wid in run(["xdotool", "search", "--onlyvisible", "--class", "openscad"], disp).split():
            title = run(["xdotool", "getwindowname", wid], disp).strip()
            geo = " ".join(run(["xdotool", "getwindowgeometry", wid], disp).split()[2:])
            if title:
                mine.append(title)
                print(f"window {wid}: {title!r}  {geo}")
        if not mine:
            print("(no visible window)")
        names.append(sorted(mine))
    result(names[0] == names[1] and bool(names[0]), "(window titles)")


def cmd_clip(args: list[str]) -> None:
    lines = int(args[0]) if args else 25
    raw = [run(["xclip", "-o", "-selection", "clipboard"], disp, timeout=5) for *_x, disp in SIDES]
    texts: list[str | None] = []
    dropped = []
    for t in raw:
        kept, n = as_compared(t)
        texts.append(kept)
        dropped.append(n)
    if any(dropped):
        print(f"(not compared: {dropped[0]} and {dropped[1]} lines about timings, caches and backup files, "
              "which depend on the implementation)")
    compare_texts(texts, lines)


def cmd_file(args: list[str]) -> None:
    rel, lines = args[0], int(args[1]) if len(args) > 1 else 12
    texts, sums = [], []
    for name, root, _home, _disp in SIDES:
        data, info, sha = read_inside(root, rel)
        print(f"--- {name} {rel}: {info}")
        sums.append(sha)
        if data is None:
            texts.append(None)
            continue
        kind = subprocess.run(["file", "-b", "-"], input=data[:65536], capture_output=True, check=False)
        print(f"type: {kind.stdout.decode(errors='replace').strip()[:160]}")
        t = text_of(data)
        texts.append(t)
        if t is not None:
            print(head(t, lines))
    if None in sums:
        result(False, "(a file is missing or not readable)")
    elif sums[0] == sums[1]:
        result(True, "(byte for byte)")
    else:
        result(False, "(the bytes differ)")
        if texts[0] is not None and texts[1] is not None:
            print("\n".join(differences(texts[0], texts[1], 15)))


def cmd_ls(args: list[str]) -> None:
    rel = args[0] if args else "."
    listings = []
    for name, root, _home, _disp in SIDES:
        path = os.path.normpath(os.path.join(root, rel))
        print(f"--- {name} {rel}")
        if not (path + "/").startswith(root + "/") or os.path.realpath(path) != path or not os.path.isdir(path):
            print("(no such folder)")
            listings.append(None)
            continue
        rows = []
        for entry in sorted(os.listdir(path)):
            st = os.lstat(os.path.join(path, entry))
            kind = ("dir" if stat.S_ISDIR(st.st_mode) else "link" if stat.S_ISLNK(st.st_mode)
                    else "file" if stat.S_ISREG(st.st_mode) else "other")
            rows.append((entry, kind, st.st_size if kind == "file" else 0))
        for entry, kind, size in rows[:80]:
            print(f"{kind:4} {size:>10} {entry}")
        if len(rows) > 80:
            print(f"... ({len(rows) - 80} more)")
        listings.append([(e, k) for e, k, _ in rows])
    result(listings[0] is not None and listings[0] == listings[1], "(names; sizes are listed above)")


def cmd_pdf(args: list[str]) -> None:
    infos = []
    for name, root, _home, _disp in SIDES:
        data, info, _sha = read_inside(root, args[0], 64 << 20)
        print(f"--- {name} {args[0]}: {info}")
        if data is None:
            infos.append(None)
            continue
        out = subprocess.run(["pdfinfo", "-"], input=data, capture_output=True, check=False).stdout.decode(errors="replace")
        keep = [ln for ln in out.splitlines() if ln.split(":")[0] in ("Pages", "Page size", "Page rot", "PDF version")]
        print("\n".join(keep) or "(pdfinfo could not read it)")
        infos.append([ln for ln in keep if ln.startswith(("Pages", "Page size"))])
    result(bool(infos[0]) and infos[0] == infos[1], "(pages and page size)")


def cmd_zip(args: list[str]) -> None:
    rel, member, lines = args[0], args[1], int(args[2]) if len(args) > 2 else 12
    texts: list[str | None] = []
    for name, root, _home, _disp in SIDES:
        data, info, _sha = read_inside(root, rel, 64 << 20)
        print(f"--- {name} {rel}: {info}")
        if data is None:
            texts.append(None)
            continue
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                print("members: " + ", ".join(sorted(z.namelist())[:20]))
                texts.append(z.read(member)[:MAX_READ].decode("utf-8", errors="replace"))
        except (zipfile.BadZipFile, KeyError, RuntimeError) as e:
            print(f"(cannot read {member}: {type(e).__name__})")
            texts.append(None)
    compare_texts(texts, lines)


def cmd_grep(args: list[str]) -> None:
    needle, rel = args[0], args[1]
    found = []
    for name, root, _home, _disp in SIDES:
        data, info, _sha = read_inside(root, rel)
        print(f"--- {name} {rel}: {info}")
        t = text_of(data) if data is not None else None
        hits = [f"{n}: {ln[:200]}" for n, ln in enumerate((t or "").splitlines(), 1) if needle in ln]
        print("\n".join(hits[:20]) or "(no line contains it)")
        found.append(hits)
    result(found[0] == found[1] and bool(found[0]), "(matching lines)")


def cmd_conf(args: list[str]) -> None:
    needle = args[0] if args else ""
    found = []
    for name, _root, home, _disp in SIDES:
        data, info, _sha = read_inside(home, CONF)
        print(f"--- {name} settings: {info}")
        t = text_of(data) if data is not None else None
        hits = sorted(ln[:200] for ln in (t or "").splitlines() if needle in ln)
        print("\n".join(hits[:40]) or "(nothing)")
        found.append(hits)
    result(found[0] == found[1] and bool(found[0]), "(the listed lines)")


def cmd_procs(_: list[str]) -> None:
    counts = [len(run(["pgrep", "-u", "10001", "-f", "openscad"]).split()),
              len(run(["pgrep", "-f", "^/opt/gold/bin/openscad"]).split())]
    for (name, *_x), n in zip(SIDES, counts):
        print(f"--- {name}: {n} process(es)")
    result(counts[0] == counts[1], "(process counts)")


COMMANDS = {"titles": (cmd_titles, 0, 0), "clip": (cmd_clip, 0, 1), "file": (cmd_file, 1, 2), "ls": (cmd_ls, 0, 1),
            "pdf": (cmd_pdf, 1, 1), "zip": (cmd_zip, 2, 3), "grep": (cmd_grep, 2, 2), "conf": (cmd_conf, 0, 1),
            "procs": (cmd_procs, 0, 0)}


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] not in COMMANDS:
        print(__doc__.split("\n\n")[2])
        return 2
    fn, lo, hi = COMMANDS[args[0]]
    if not lo <= len(args) - 1 <= hi:
        print(f"show {args[0]}: wrong number of arguments\n" + __doc__.split("\n\n")[2])
        return 2
    try:
        fn(args[1:])
    except ValueError:
        print(f"show {args[0]}: LINES must be a number")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
