"""Masking of volatile output, shared by the recorder, the stability checks and (later) the grader.

Dropped lines: ccx's build time ("You are using an executable made on ..."), .frd header records DATE/TIME/COMPILETIME (also echoed by cgx as "record: ..."),
ccx's "Total CalculiX Time", cgx's first line naming the host and kernel, and cgx's
"The HOME was detected:" line (it names the run's home directory), and the "DATE:" header
line cgx's `graph` writes into its output files, and the %%CreationDate line of PostScript
hardcopies, and the shell's message when cgx calls an external tool that is not installed
("sh: 1: gnuplot: not found").
Rewritten: cgx timings ("read in 0.0047 sec" -> "read in <t> sec") and ccx's thread counts
("Using up to 4 cpu(s)" -> "Using up to <n> cpu(s)"; graded runs are single-threaded anyway).
"""
import re

DROP = re.compile(rb"^((record:)?    1U(DATE|TIME|COMPILETIME) | ?Total CalculiX Time|on a .* machine, nodename "
                  rb"| The HOME was detected:|DATE: |%%CreationDate|You are using an executable made on|sh: (\d+: )?\S+: not found)")
TIMING = re.compile(rb"\b(read in|in) [0-9.]+(e[-+]?\d+)? sec\b")
CPUS = re.compile(rb"(Using up to) \d+ (cpu)")


def masked(b: bytes) -> bytes:
    out = []
    for l in b.splitlines(keepends=True):
        if DROP.match(l):
            continue
        out.append(CPUS.sub(rb"\1 <n> \2", TIMING.sub(rb"\1 <t> sec", l)))
    return b"".join(out)
