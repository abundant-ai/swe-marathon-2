"""Removes from printed output what changes between runs (banner, date, time, host, process
id, paths, run times and memory use, stray NUL bytes from parallel runs) and the C++ function names,
source lines and stack traces in errors."""

from __future__ import annotations

import os
import re

_BANNER_TOP = re.compile(r"^/\*-{20,}\*\\\s*$")
_BANNER_END = re.compile(r"^\\\*-{20,}\*/\s*$")
_BANNER_NEXT = re.compile(
    r"^(?:Build|Exec|Date|Time|Host|PID|I/O|Case|nProcs|Arch)\s*:"
)
_HEADER_FIELD = re.compile(
    r"^(?:Build|Arch|Exec|Date|Time|Host|Hosts|PID|I/O|Case|nProcs|trapFpe|SigFpe|"
    r"memory pool|fileModificationChecking|allowSystemOperations|AllowSystemOperations|"
    r"Pstream initialized with)\s*:"
)
_MAX_BANNER_LINES = 15
_DROP_DATE = re.compile(
    r"^Date\s*:\s*(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\s+\d{4}\s*$"
)
_DROP_TIME = re.compile(r"^Time\s*:\s*\d{2}:\d{2}:\d{2}\s*$")
_DROP_PID = re.compile(r"^PID\s*:\s*\d+\s*$")
_CLOCK = re.compile(r"^\s*ExecutionTime\s*=.*ClockTime\s*=.*$")
_DIAG_HEADER = re.compile(r"^(?:\[\d+\]\s+)?(?:-->\s+FOAM\b|>>>\s+DEPRECATED\b)")
_DIAG_FATAL = re.compile(r"^(?:\[\d+\]\s+)?-->\s+FOAM\s+FATAL\b")
_DIAG_END = re.compile(
    r"^(?:\[\d+\]\s+)?FOAM\s+(?:parallel run\s+)?(?:exiting|aborting)\b"
)
_TRACE_HEADER = re.compile(
    r"^(?:\[\d+\]\s+)?(?:Backtrace\s*:|Stack trace\s*:|FOAM (?:parallel run )?aborting\b)"
)
_FROM_PREFIX = re.compile(r"^(?:\[\d+\]\s+)?\s+From ")
_IN_FILE = re.compile(
    r"^(?:\[\d+\]\s+)?\s+in file \S+ at line \d+\.?\s*$"
)  # errors end the line with ".", warnings do not
_FRAME = re.compile(r"^\s*\[\d+\]\s+#\d+\s|^#\d+\s+")
_ELAPSED = re.compile(
    r"\bin (=\s*)?[-+.\deE]+ s(?:econds)?\b"
)  # "Mesh refined in = 0.14 s.", "Mapping completed in 0.01 seconds"
_DURATION = re.compile(
    r"\b(took|elapsed\s*=|Execution time for \S+ =|Time taken:|TotalTime =)\s*[-+.\deE]+"
    r"(?: s(?:econds)?\b)?"
)  # "Mesh movement took 0.01 seconds", "Execution time for mesh.update() = 0 s", "elapsed = 2",
# "Time taken: 0 s", "TotalTime = 0.04 s"
_TIMINGS = "Timings:"  # renumberMesh: a step's run time on each line that follows
_TIMING = re.compile(r"^(\s+\S[^:]*:)\s*[-+.\deE]+\s*$")  # "    read mesh   : 0.0082"
_TIME_MEM = re.compile(
    r"(?<![\d.])\d+(?:\.\d+)? s, \d+ kB\b"
)  # "VTK mesh topology: 0.01 s, 313228 kB"
_MEMORY = re.compile(r"\b\d+ kB\b")  # "Initial memory 319096 kB"
_HOME_USER_DIR = re.compile(r"<home>/OpenFOAM/[A-Za-z0-9._-]+-(v\d+)(?![A-Za-z0-9._-])")
_STACK = "[stack trace]"  # OpenFOAM's crash trace: frames of the C++ build, to the second "====" line
# Where the program is installed: OpenFOAM prints its own files, e.g. 'Reading
# "/opt/openfoam/etc/thermoData/thermoData"'. A submission lives in /app/rebuild and keeps its
# files where it likes, so a path inside the installation is replaced as a whole by <install>.
RECORDED_INSTALL = "/opt/openfoam"
SUBMISSION_INSTALL = (
    "/app/rebuild",
    RECORDED_INSTALL,
)  # either is fine in a submission's output


def _install(roots: tuple[str, ...]):
    expanded = list(roots)
    if RECORDED_INSTALL in expanded and "/src/src" not in expanded:
        expanded.append("/src/src")
    alt = "|".join(re.escape(r) for r in expanded)
    return re.compile(rf"(?:{alt})\b(?:/[^\s\"']*)?")


def _is_from_line(line: str) -> bool:
    """Linear-time equivalent of ``^\\s+From (?:.*\\(.*\\)|\\S+)\\s*(?:const)?\\s*(?:\\[with .*\\])?$``."""
    m = _FROM_PREFIX.match(line)
    if m is None:
        return False
    rest = line[m.end() :].rstrip()
    if rest.endswith("]"):
        w = rest.rfind(" [with ")
        if w >= 0:
            rest = rest[:w].rstrip()
    candidates = [rest]
    if rest.endswith("const"):
        candidates.append(rest[:-5].rstrip())
    for s in candidates:
        if not s:
            continue
        if s.endswith(")") and "(" in s[:-1]:
            return True
        if not any(ch.isspace() for ch in s):
            return True
    return False


def normalise(
    text: str,
    *,
    case_dir: str | None = None,
    home: str | None = None,
    host: str | None = None,
    install: tuple[str, ...] = (),
) -> list[str]:
    """Output lines with run-specific content removed or replaced by <case>, <root> (the folder
    holding the case), <home>, <host>, <install>."""
    install_re = _install(install) if install else None
    host_re = re.compile(rf"\b{re.escape(host)}\b") if host else None
    lines = text.replace("\r\n", "\n").replace("\x00", "").split("\n")
    banner_end: dict[int, int] = {}
    open_banner: int | None = None
    for idx, line in enumerate(lines):
        if _BANNER_TOP.match(line):
            open_banner = idx
        elif open_banner is not None and _BANNER_END.match(line):
            height = idx - open_banner + 1
            body = lines[open_banner + 1 : idx]
            has_foam_banner = (
                height <= _MAX_BANNER_LINES
                and any("OpenFOAM: The Open Source CFD Toolbox" in b for b in body)
                and any("| =========" in b for b in body)
            )
            at_startup = all(not lines[k].strip() for k in range(open_banner))
            next_idx = idx + 1
            while next_idx < len(lines) and not lines[next_idx].strip():
                next_idx += 1
            followed_by_header = next_idx < len(lines) and bool(
                _BANNER_NEXT.match(lines[next_idx])
            )
            if has_foam_banner and (at_startup or followed_by_header):
                banner_end[open_banner] = idx
            open_banner = None
    out = []
    in_timings = False
    in_diagnostic = False
    diag_is_fatal = False
    diag_saw_blank = False
    in_trace = False
    in_header = bool(lines) and bool(_HEADER_FIELD.match(lines[0]))
    idx = 0
    n_lines = len(lines)
    while idx < n_lines:
        line = lines[idx]
        idx += 1
        if in_timings:
            m = _TIMING.match(line)
            if m:
                out.append(f"{m.group(1)} <time>")
                continue
            in_timings = False
        if line.strip() == _TIMINGS:
            in_timings = True
        if line.strip() == _STACK:
            # Only suppress a complete OpenFOAM stack trace block: [stack trace]\n=====\n...\n=====
            if idx < n_lines and lines[idx].startswith("====="):
                close_idx = None
                for j in range(idx + 1, n_lines):
                    if lines[j].startswith("====="):
                        close_idx = j
                        break
                if close_idx is not None:
                    in_diagnostic = False
                    diag_is_fatal = False
                    diag_saw_blank = False
                    in_trace = False
                    in_header = False
                    idx = close_idx + 1
                    # Avoid leaving duplicate blank lines where the removed stack trace sat.
                    if out and out[-1] == "":
                        while idx < n_lines and not lines[idx].strip():
                            idx += 1
                    continue
        if (idx - 1) in banner_end:
            in_diagnostic = False
            diag_is_fatal = False
            diag_saw_blank = False
            in_trace = False
            in_header = True
            idx = banner_end[idx - 1] + 1
            continue
        if in_header:
            if (
                _DROP_DATE.match(line)
                or _DROP_TIME.match(line)
                or _DROP_PID.match(line)
            ):
                continue
            if (
                not _HEADER_FIELD.match(line)
                and not (line and line[0].isspace() and line.strip())
                and line.strip() not in ("(", ")")
            ):
                in_header = False
        if _TRACE_HEADER.match(line):
            in_trace = True
        elif in_trace:
            if _FRAME.match(line):
                continue
            in_trace = False
        if _is_from_line(line) and idx < n_lines and _IN_FILE.match(lines[idx]):
            idx += 1
            in_diagnostic = False
            diag_is_fatal = False
            diag_saw_blank = False
            continue
        if _DIAG_HEADER.match(line):
            in_diagnostic = True
            diag_is_fatal = bool(_DIAG_FATAL.match(line))
            diag_saw_blank = False
        elif in_diagnostic:
            if _is_from_line(line):
                if idx < n_lines and _IN_FILE.match(lines[idx]):
                    idx += 1
                in_diagnostic = False
                diag_is_fatal = False
                diag_saw_blank = False
                continue
            if _IN_FILE.match(line):
                in_diagnostic = False
                diag_is_fatal = False
                diag_saw_blank = False
                continue
            if _DIAG_END.match(line):
                in_diagnostic = False
                diag_is_fatal = False
                diag_saw_blank = False
            elif not line.strip():
                diag_saw_blank = True
            elif (
                not diag_is_fatal
                and diag_saw_blank
                and not line[0].isspace()
                and not line.startswith("file:")
            ):
                in_diagnostic = False
                diag_is_fatal = False
                diag_saw_blank = False
        if _CLOCK.match(line):
            continue
        line = _ELAPSED.sub("in <time> s", line)
        line = _DURATION.sub(r"\1 <time>", line)
        line = _TIME_MEM.sub("<time> s, <memory> kB", line)
        line = _MEMORY.sub("<memory> kB", line)
        if home:  # first: the home folder may lie inside the folder holding the case
            line = line.replace(home.rstrip("/"), "<home>")
        line = _HOME_USER_DIR.sub(r"<home>/OpenFOAM/<user>-\1", line)
        if case_dir:
            line = line.replace(case_dir.rstrip("/"), "<case>")
            # some programs print the folder holding the case and the case name separately
            line = line.replace(os.path.dirname(case_dir.rstrip("/")), "<root>")
        if host_re:
            line = host_re.sub("<host>", line)
        if install_re:
            line = install_re.sub("<install>", line)
        out.append(line.rstrip())
    while out and out[-1] == "":
        out.pop()
    return out


_DATES = [
    re.compile(
        r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\b"
    ),  # 2026-11-19T18:22:33
    re.compile(
        r"\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\w* +\w{3} +\d{1,2} +\d{2}:\d{2}:\d{2} +\d{4}\b"
    ),  # Wed Nov 19 22:53:01 2026
    re.compile(
        r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w* +\d{1,2},? +\d{4}\b"
    ),  # Nov 19 2026
    re.compile(r"\b\d{2}:\d{2}:\d{2}\b"),  # 22:53:01
]


def strip_dates(line: str) -> str:
    """Replaces dates and clock times (written into some output files' headers) by <date>."""
    for d in _DATES:
        line = d.sub("<date>", line)
    return line
