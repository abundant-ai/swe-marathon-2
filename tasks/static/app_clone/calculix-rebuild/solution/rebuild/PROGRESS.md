# Progress

## What works

This tree is the reference: CalculiX 2.24 itself (ccx and cgx), built by `compile.sh` from the
unmodified upstream sources with SPOOLES and arpack-ng. Every keyword, element, procedure, cgx
command and GUI feature of the installed programs is implemented, because these are the same
sources.

## How it was checked

The verifier's batch cases, fresh decks and GUI sessions were run against the installed CalculiX
and every graded output compared with the task's comparison rules; the computer-use review was
run with this build as the submission.

## What remains

Nothing for the reference. A clean-room rebuild would have to replace SPOOLES and ARPACK with
its own sparse and eigen solvers.
