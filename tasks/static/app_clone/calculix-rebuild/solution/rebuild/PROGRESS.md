# Progress

## What works

Everything in scope: this tree is CalculiX 2.24 itself (ccx and cgx), built by `compile.sh` from
the unmodified upstream sources with SPOOLES and arpack-ng. All keywords of the ccx manual, every
element type, material model and procedure, every cgx command, the graphics and the GUI behave as
the installed programs do, because they are the same sources.

## How it was checked against the installed CalculiX

Run both builds on the upstream test decks in `/app/tests/ccx` (for example `beamp.inp`,
`achtel2.inp`) and compare `.dat` and `.frd` files, standard output and exit codes; run `cgx -bg`
on the examples in `/app/tests/cgx` and compare the files and text it writes; open the same models
in both GUIs and compare the windows.

## What remains

Nothing for this build. A clean-room rebuild would still have to replace SPOOLES and ARPACK with
its own sparse and eigen solvers.
