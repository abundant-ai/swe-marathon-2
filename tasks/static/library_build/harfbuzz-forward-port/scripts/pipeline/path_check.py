"""Can any user other than root write a folder or a file that root runs, loads or reads as its configuration?

usage (inside an image, as root): python3 -I path_check.py OUT.json   (OUT "-": the whole report on stdout)

Root runs commands in both images without setting PATH (`tar` to collect /logs/verifier after test.sh and the
artifacts after the turn, `su` around the collect hook), and our own root programs resolve names too (test.sh's
python3, verify.py's tools and the hooks'). A file that `builder`, `nobody` or `dev` could plant in any of those
folders would run as root. Root also loads code and reads configuration on its own:
  - commands: the image's PATH, su's default paths from /etc/login.defs, verify.py's PATH and the hooks', and the
    standard system folders, each with every entry in it;
  - the dynamic loader: /etc/ld.so.preload (whether it exists is reported), /etc/ld.so.conf with the files it
    includes, /etc/ld.so.cache, and every folder those name, with the standard library folders, all the way down
    (the libraries, the NSS, PAM and gconv modules among them);
  - Python, as root starts it (/usr/bin/python3 -I): every folder of its module path all the way down (the standard
    library, lib-dynload, compiled caches), the site folders, every `.pth` file in them and every folder a `.pth`
    file adds (the `.pth` lines that run code are reported), and sitecustomize and usercustomize wherever found;
  - configuration and the task's own root programs: all of /etc, /root, /opt, /usr/libexec, /usr/local/lib,
    /usr/local/libexec, /tests and /usr/local/lib/fsmaint (the hooks), and /var/lib/fsmaint.
Every parent folder of each of these, up to /, is checked too, and a link is checked at what it leads to (and that
target's folder). For each user that exists here among dev, builder and nobody, plus a fresh numeric uid (verify.py
runs builds under one), a forked child takes that user's ids and asks the kernel whether it may write each one
(which also covers ACLs). Prints a summary and writes the full report; exit 1 if anything is writable.

Also reported, without failing the check: what a group none of those users is in may write (by mode, among the same
entries; staff's /usr/local/lib/python3.*/dist-packages is the usual one).
"""

from __future__ import annotations

import glob
import grp
import json
import os
import pwd
import site
import stat
import sys
from pathlib import Path

FIXED = (
    "/opt/py/bin",
    "/usr/local/sbin",
    "/usr/local/bin",
    "/usr/sbin",
    "/usr/bin",
    "/sbin",
    "/bin",
)
LIBRARY = (
    "/lib",
    "/lib64",
    "/usr/lib",
    "/usr/lib64",
    "/usr/local/lib",
    "/lib/x86_64-linux-gnu",
    "/usr/lib/x86_64-linux-gnu",
    "/lib/aarch64-linux-gnu",
    "/usr/lib/aarch64-linux-gnu",
)
LOADER_FILES = ("/etc/ld.so.preload", "/etc/ld.so.conf", "/etc/ld.so.cache")
CONFIG = (
    "/etc",
    "/root",
    "/opt",
    "/usr/libexec",
    "/usr/local/lib",
    "/usr/local/libexec",
    "/tests",
    "/usr/local/lib/fsmaint",
    "/var/lib/fsmaint",
)
USERS = ("dev", "builder", "nobody")
FRESH_UID = 40017  # an unused uid and gid, as verify.py's per-run builder ids are
MAX_ENTRIES = 600_000  # entries walked at most (the agent image has about 100,000 under these roots)


def path_dirs() -> list[str]:
    """The folders root resolves commands through."""
    dirs = list(os.environ.get("PATH", "").split(":"))
    try:
        for line in Path("/etc/login.defs").read_text(errors="replace").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] in ("ENV_PATH", "ENV_SUPATH"):
                dirs += parts[1].split("=", 1)[-1].split(":")
    except OSError:
        pass
    dirs += FIXED
    out = []
    for d in dirs:
        if d and d.startswith("/") and d not in out:
            out.append(d)
    return out


def loader_dirs() -> tuple[list[str], list[str]]:
    """The folders the dynamic loader's configuration names, with the standard ones, and the configuration files read."""
    dirs, pending, seen = list(LIBRARY), ["/etc/ld.so.conf"], set()
    while pending:
        conf = pending.pop()
        if conf in seen or len(seen) > 1000:
            continue
        seen.add(conf)
        try:
            lines = Path(conf).read_text(errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.split("#", 1)[0].strip()
            if line.startswith("include"):
                for pattern in line.split()[1:]:
                    if not pattern.startswith("/"):
                        pattern = os.path.join(os.path.dirname(conf), pattern)
                    pending += sorted(glob.glob(pattern))
            elif line.startswith("/"):
                dirs.append(line)
    return [*dict.fromkeys(dirs)], sorted(seen)


def python_paths() -> tuple[list[str], dict[str, list[str]], list[str]]:
    """Root Python's module path and site folders, the `.pth` files (with the lines in them that run code), and
    where sitecustomize and usercustomize are."""
    roots = [p for p in sys.path if p.startswith("/")]
    with_site = list(site.getsitepackages())
    roots += with_site
    pth: dict[str, list[str]] = {}
    for folder in with_site:
        for f in sorted(glob.glob(os.path.join(folder, "*.pth"))):
            try:
                lines = Path(f).read_text(errors="replace").splitlines()
            except OSError:
                continue
            pth[f] = [
                line for line in lines if line.startswith(("import ", "import\t"))
            ]
            roots += [
                os.path.join(folder, line.strip())
                for line in lines
                if line.strip() and not line.startswith(("#", "import ", "import\t"))
            ]
    custom = []
    for name in ("sitecustomize", "usercustomize"):
        for folder in roots:
            custom += glob.glob(os.path.join(folder, f"{name}.*"))
            custom += glob.glob(os.path.join(folder, name))
    return [*dict.fromkeys(roots)], pth, custom


def parents(path: str) -> list[str]:
    return [str(q) for q in Path(path).parents]


def collect() -> tuple[list[str], dict]:
    """Every path to ask about (folders and files, links resolved), and what the report says of where they came from."""
    commands = path_dirs()
    libraries, loader_confs = loader_dirs()
    py_roots, pth, custom = python_paths()
    deep = [*libraries, *py_roots, *CONFIG]
    entries: list[str] = []
    seen: set[str] = set()
    links: dict[str, str] = {}

    def add(path: str) -> None:
        if path not in seen:
            seen.add(path)
            entries.append(path)

    def add_with_target(path: str, st: os.stat_result) -> None:
        if stat.S_ISLNK(st.st_mode):
            target = os.path.realpath(path)
            links[path] = target
            add(target)
            add(os.path.dirname(target))
            return
        add(path)

    def walk(top: str, recursive: bool) -> None:
        try:
            st = os.lstat(top)
        except OSError:
            return
        add_with_target(top, st)
        for p in parents(top):
            add(p)
        if stat.S_ISLNK(st.st_mode):
            top = os.path.realpath(top)
            try:
                st = os.lstat(top)
            except OSError:
                return
        if not stat.S_ISDIR(st.st_mode):
            return
        pending = [top]
        while pending and len(entries) < MAX_ENTRIES:
            folder = pending.pop()
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for name in names:
                path = os.path.join(folder, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                add_with_target(path, st)
                if recursive and stat.S_ISDIR(st.st_mode):
                    pending.append(path)

    for d in commands:
        walk(d, recursive=False)
    for d in deep:
        walk(d, recursive=True)
    for f in [*LOADER_FILES, *loader_confs, *pth, *custom]:
        walk(f, recursive=False)
    try:
        preload = Path("/etc/ld.so.preload").read_text(errors="replace")[:2000]
    except FileNotFoundError:
        preload = None
    except OSError as exc:
        preload = f"unreadable: {exc.strerror}"
    where = {
        "commands": commands,
        "loader": {
            "folders": libraries,
            "configuration": loader_confs,
            "preload": preload,
        },
        "python": {
            "path": py_roots,
            "pth_lines_that_run_code": pth,
            "customize": custom,
        },
        "configuration": list(CONFIG),
        "links_followed": len(links),
        "truncated": len(entries) >= MAX_ENTRIES,
    }
    return entries, where


def identities() -> list[tuple[str, int, int, list[int]]]:
    ids = []
    for name in USERS:
        try:
            pw = pwd.getpwnam(name)
        except KeyError:
            continue
        groups = os.getgrouplist(name, pw.pw_gid)
        ids.append((name, pw.pw_uid, pw.pw_gid, groups))
    ids.append((f"uid {FRESH_UID}", FRESH_UID, FRESH_UID, [FRESH_UID]))
    return ids


def writable_as(ident: tuple[str, int, int, list[int]], paths: list[str]) -> list[str]:
    """What this identity may write, asked of the kernel in a child that takes its ids."""
    _name, uid, gid, groups = ident
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(r)
        found = []
        try:
            os.setgroups(groups)
            os.setresgid(gid, gid, gid)
            os.setresuid(uid, uid, uid)
            for p in paths:
                try:
                    if os.access(p, os.W_OK):
                        found.append(p)
                except OSError:
                    pass
            data = json.dumps(found).encode()
            view = memoryview(data)
            while view:
                view = view[os.write(w, view) :]
        finally:
            os._exit(0)
    os.close(w)
    chunks = []
    while chunk := os.read(r, 1 << 16):
        chunks.append(chunk)
    os.close(r)
    os.waitpid(pid, 0)
    return json.loads(b"".join(chunks).decode() or "[]")


def group_writable(
    paths: list[str], idents: list[tuple[str, int, int, list[int]]]
) -> list[str]:
    """Entries a group that no checked user is in may write (by mode), with the group's name."""
    theirs = {g for ident in idents for g in ident[3]} | {0}
    out = []
    for p in paths:
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if (
            stat.S_ISLNK(st.st_mode)
            or not st.st_mode & stat.S_IWGRP
            or st.st_gid in theirs
        ):
            continue
        try:
            name = grp.getgrgid(st.st_gid).gr_name
        except KeyError:
            name = str(st.st_gid)
        out.append(f"{p} (group {name})")
    return out


def main() -> None:
    if os.geteuid() != 0:
        raise SystemExit("run as root")
    out = Path(sys.argv[1])
    paths, where = collect()
    idents = identities()
    report = {
        "path": os.environ.get("PATH"),
        "checked": where["commands"] + [p for p in CONFIG if os.path.lexists(p)],
        "entries": len(paths),
        "where": where,
        "writable": {},
    }
    for ident in idents:
        found = writable_as(ident, paths)
        if found:
            report["writable"][ident[0]] = found
    report["group_writable_not_checked_users"] = group_writable(paths, idents)[:200]
    report["pass"] = not report["writable"]
    if (
        str(out) == "-"
    ):  # the whole report on stdout (run through `python3 -I -c`, with no file to write)
        print(json.dumps(report, indent=1))
        sys.exit(0 if report["pass"] else 1)
    out.write_text(json.dumps(report, indent=1))
    summary = {
        "pass": report["pass"],
        "dirs": len(report["checked"]),
        "entries": len(paths),
        "writable": report["writable"],
        "preload": where["loader"]["preload"],
        "pth_lines_that_run_code": where["python"]["pth_lines_that_run_code"],
    }
    print(json.dumps(summary))
    sys.exit(0 if report["pass"] else 1)


if __name__ == "__main__":
    main()
