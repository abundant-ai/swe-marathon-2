# formal

A Lean 4 project for machine-checked versions of the paper's results. It is
pinned to Lean v4.36.0 and Mathlib v4.36.0, and Mathlib is prebuilt, so no
network access is needed.

```bash
cd /app/formal
lake build
```

## Layout

| File | Contents |
| --- | --- |
| `Spec.lean` | Fixed definitions: `MDP`, `Policy`, `QFun`, `Weighting`, `expectNext`, `bellman`, `IsQPi`, `wnorm`, `linear`, `IsBestFit`, `excessError`, `maxValue`, `bellmanOpt`, `IsQStar`. Do not change it. |
| `Claims.lean`, `Claims/*.lean` | Your definitions, lemmas, and theorems. |

## Rules for claims

- A claim is a `theorem` in `Claims` or a module under `Claims/`, whose name
  starts with `tabular_`, `linear_`, `credit_`, or `control_`.
- Claims are listed by importing `Claims`, so `Claims.lean` must import every
  module under `Claims/` that holds a claim.
- A claim counts as proved when `lake build` succeeds with `Spec.lean`
  unchanged, and `#print axioms` for it lists only `propext`,
  `Classical.choice`, and `Quot.sound`. `sorry`, new axioms, and
  `native_decide` do not count.
- Files under `Claims` may import `Spec`, `Mathlib`, and other `Claims`
  modules only. They may not contain `axiom`, `unsafe`, `implemented_by`,
  `extern`, `set_option debug…`, `#eval` (and `#eval!`), `eval%`, `#exit`,
  `run_cmd`, `run_elab`, `run_meta`, `run_tac`, `by_elab`, `addDecl`,
  `addAndCompile`, `evalExpr`, `evalConst`, `evalDecl`, `compileDecl`, `register_option`, `declare_…`
  commands that define syntax or elaborators,
  `elab`, `macro`, `syntax`, `initialize`, or new notation (`notation`,
  `infix`, `prefix`, `postfix`, unexpanders, delaborators). These words are
  checked in code only; comments and string literals may contain them.
- `Claims.lean` and the files under `Claims/` may hold at most 150,000
  characters in total, comments included. A larger project is not built.
- A claim says only what its statement says, read with the definitions it
  uses. A theorem about an operator you define in `Claims` supports the paper
  only as far as that operator is the one the paper and `/app/td_learner`
  describe. Give each claim a docstring naming the paper's theorem it
  formalizes, and say in the paper which claims formalize which results.
- Building may take at most 30 minutes and 12 GiB of resident memory on one machine.
- A file that imports `Claims` and prints each claim's statement and its
  axioms must elaborate within 10 minutes and 12 GiB. To check this, put
  `import Claims` and a `#print axioms Claims.your_claim` line per claim in a
  file such as `Check.lean` next to the lakefile, then run
  `lake env lean Check.lean` and delete the file afterwards.
