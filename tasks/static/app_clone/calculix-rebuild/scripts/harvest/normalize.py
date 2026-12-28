"""Masking of volatile output, shared by the recorder, the stability checks and (later) the grader.

Masked in place (preserving record presence and order): .frd header records DATE/TIME/COMPILETIME
(also echoed by cgx as "record: ..."), cgx timings ("read in 0.0047 sec" -> "read in <t> sec") and
ccx's thread counts ("Using up to 4 cpu(s)" -> "Using up to <n> cpu(s)").
Dropped lines: ccx's build time ("You are using an executable made on ..."), ccx's "Total CalculiX
Time", cgx's first line naming the host and kernel, cgx's "The HOME was detected:" line, the
"DATE:" header line cgx's `graph` writes into its output files, the %%CreationDate line of
PostScript hardcopies, and the shell's message when cgx calls an external tool that is not
installed ("sh: 1: gnuplot: not found").
"""
import re

FRD_VOLATILE = re.compile(rb"^((?:record:)?    1U(?:DATE|TIME|COMPILETIME)) .*(\r?\n?)$")
DROP = re.compile(rb"^( ?Total CalculiX Time|on a .* machine, nodename "
                  rb"| The HOME was detected:|DATE: |%%CreationDate|You are using an executable made on|sh: (\d+: )?\S+: not found)")
TIMING = re.compile(rb"\b(read in|in) [0-9.]+(e[-+]?\d+)? sec\b")
CPUS = re.compile(rb"(Using up to) \d+ (cpu)")


def masked(b: bytes) -> bytes:
    out = []
    for l in b.splitlines(keepends=True):
        if DROP.match(l):
            continue
        m = FRD_VOLATILE.match(l)
        if m:
            out.append(m.group(1) + b" <volatile>" + m.group(2))
            continue
        out.append(CPUS.sub(rb"\1 <n> \2", TIMING.sub(rb"\1 <t> sec", l)))
    return b"".join(out)
