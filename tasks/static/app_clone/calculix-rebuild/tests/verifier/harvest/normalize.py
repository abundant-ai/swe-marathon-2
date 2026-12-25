"""Masking of volatile output, shared by the recorder, the stability checks and the grader.

Masking is scoped by output kind and name so global deletion rules never discard lines from
unrelated files or streams (such as ccx stderr or scientific .frd/.mtx data files):
- frd: ONLY 1UDATE/1UTIME/1UCOMPILETIME header records are masked in place (preserving record
  presence and order).
- mtx: returned unchanged.
- ccx-stdout: stderr streams are returned unchanged; stdout drops ccx build-time and total-time
  lines and masks thread counts ("Using up to <n> cpu(s)").
- text: DATE: (cgx graph headers), %%CreationDate (PostScript), and FRD 1U header echoes are
  masked IN PLACE (preserving line presence); host/HOME/external-viewer/timing lines are masked
  only on stream outputs (stdout/stderr/terminal.log), never on .dat/.msh/.fbd data files.
"""
import re

FRD_VOLATILE = re.compile(rb"^((?:record:)?    1U(?:DATE|TIME|COMPILETIME)) .*(\r?\n?)$")
DATE_VOLATILE = re.compile(rb"^(DATE:) .*(\r?\n?)$")
PS_DATE_VOLATILE = re.compile(rb"^(%%CreationDate):?.*(\r?\n?)$")
CCX_DROP = re.compile(rb"^( ?Total CalculiX Time|You are using an executable made on)")
CGX_STREAM_DROP = re.compile(
    rb"^(on a .* machine, nodename | The HOME was detected:|sh: (\d+: )?\S+: not found)"
)
TIMING = re.compile(rb"\b(read in|in) [0-9.]+(e[-+]?\d+)? sec\b")
CPUS = re.compile(rb"(Using up to) \d+ (cpu)")
CGX_CONFIG_PATH = re.compile(rb"(personal config file ')[^']+(/\.cgx')")
# Never drop a line that also carries a mandatory solver diagnostic.
DIAG_KEEP = re.compile(rb"(?<![A-Za-z])(?:ERROR|WARNING)(?![A-Za-z])|\*INFO(?![A-Za-z])")


def _is_stream_name(name: str | None) -> bool:
    if name is None:
        return True
    base = name.split("@")[0]
    return base in ("stdout", "stderr") or name == "terminal.log"


def _is_stderr_name(name: str | None) -> bool:
    return bool(name) and name.split("@")[0] == "stderr"


def _split_bytes_lines(b: bytes) -> list[bytes]:
    """Split bytes strictly on LF (keeping CRLF intact, never splitting on bare CR)."""
    if not b:
        return []
    parts = b.split(b"\n")
    out = [p + b"\n" for p in parts[:-1]]
    if parts[-1]:
        out.append(parts[-1])
    return out


def masked(b: bytes, *, kind: str | None = None, name: str | None = None) -> bytes:
    if kind == "mtx":
        return b
    if kind == "frd":
        out = []
        for line in _split_bytes_lines(b):
            m = FRD_VOLATILE.match(line)
            if m:
                out.append(m.group(1) + b" <volatile>" + m.group(2))
            else:
                out.append(line)
        return b"".join(out)
    if kind == "ccx-stdout":
        if _is_stderr_name(name):
            return b
        out = []
        for line in _split_bytes_lines(b):
            if CCX_DROP.match(line) and not DIAG_KEEP.search(line):
                continue
            m = FRD_VOLATILE.match(line)
            if m and not DIAG_KEEP.search(line):
                out.append(m.group(1) + b" <volatile>" + m.group(2))
                continue
            out.append(CPUS.sub(rb"\1 <n> \2", line))
        return b"".join(out)
    # text (or unspecified legacy default)
    stream = _is_stream_name(name)
    is_err = _is_stderr_name(name)
    out = []
    for line in _split_bytes_lines(b):
        if stream and not DIAG_KEEP.search(line):
            if CGX_STREAM_DROP.match(line):
                continue
            if not is_err and CCX_DROP.match(line):
                continue
        m = FRD_VOLATILE.match(line)
        if m and not (stream and DIAG_KEEP.search(line)):
            out.append(m.group(1) + b" <volatile>" + m.group(2))
            continue
        m = DATE_VOLATILE.match(line)
        if m:
            out.append(m.group(1) + b" <volatile>" + m.group(2))
            continue
        m = PS_DATE_VOLATILE.match(line)
        if m:
            out.append(m.group(1) + b" <volatile>" + m.group(2))
            continue
        if stream:
            line = CPUS.sub(rb"\1 <n> \2", TIMING.sub(rb"\1 <t> sec", line))
            line = CGX_CONFIG_PATH.sub(rb"\1<HOME>\2", line)
        out.append(line)
    return b"".join(out)
