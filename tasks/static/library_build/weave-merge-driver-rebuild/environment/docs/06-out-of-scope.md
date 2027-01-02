# 6. What ours need not do

Ours must do everything chapters 1 to 5 describe, as the installed build does it, and may leave out
the following.

- **Other file types.** Only `.py`, `.ts`, `.go`, `.json` and `.toml` paths are sent; where a
  feature mentions other languages, only its effect on these five matters.
- **Other calls.** No call lacks `-o OUT` or `-l` (annotated markers), or has a marker width other
  than 7. None uses `--output`, `--marker-length`, `--path`, `--audit`, `-h`/`--help` or
  `-V`/`--version`. The three paths followed by the flags in any order is still required.
- **The `weave-set` attribute.** Ours behaves as when no file declares it: no order-sensitive
  collection is united as a declared set, and the `iota` check is never waived.
- **Environment variables.** Ours behaves as when no `WEAVE_` variable is set; the equal-name
  limit of chapter 2 stays at 10.
- **Side files and messages.** Audit and findings documents, the lifetime statistics file,
  merge-event lines, warnings and anything else on standard error.
- **A missing `git`.** What happens when git cannot be run.
- **The other programs.** The `weave` command (`weave explain`, `weave check` and the rest) and
  every program other than `weave-driver`; of the commands the hint names, only its text matters.
- **Large inputs.** Every input is at most 100,000 bytes; nothing is required for a larger one.
- **Test files.** Never sent: file names ending in `_test.go` or `_test.py`, starting with `test_`
  and ending in `.py`, or containing `.test.` or `.spec.`, and paths under a directory named
  `test`, `tests`, `__tests__` or `testdata`.
