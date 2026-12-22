# Before a trial

Use the same [GUI review guide](../../../../cua/cua_verifier/prompts/pre-trial.md)
as the independent reviewer. For a draft, propose the input, user action
and observable result for each required workflow. Use deterministic checks
for parseable outputs and CUA for interactions and appearance.

## Trace the credit

During local QA, review the frozen copy under the coordinator's limits.
Check the [evidence and isolation rules](../../../../cua/cua_verifier/prompts/pre-trial.md#trace-the-credit)
against the same parameters and context as the runner. Use saved traces for
paired injection checks. Record missing evidence and the next probe.
Return findings to the coordinator. Do not start another reviewer.

## Improve a verifier during authoring

Run [the full check](../../../../cua/README.md#check-a-verifier-before-a-trial)
on a trusted task. The reviewer generates cases. You can use this guide
yourself, but leave the independent verdict to the checker.

For [desktop checks](../../../../cua/README.md#exercise-a-reference-desktop),
use a prepared image. Read the session table and inspect the linked frames.
Retry pending paths in the same report directory. Fix launch or fixture
problems before treating a missing observation as a verifier defect.
Check that each proposed fault reaches the intended action and changes only
the submission. Keep the same seed, inputs and expected grades on retest.
Use the [saved plan](../../../../cua/README.md#repeat-a-known-defect) for
repeatable comparisons. A helper score cannot confirm a Judge decision.

Reproduce each reported mismatch and fix the first step that went wrong.

| Observation | Change to try |
| --- | --- |
| An in-scope workflow earns no credit or an unstated demand costs points | Correct the rubric or add an assertion for the missing effect. |
| A valid output fails, or a broken one passes a scripted comparison | Fix the comparator. Preserve legitimate variations and test a nearby fault. |
| The Explorer misses the action or captures the wrong state | Fix the session, reset or evidence collection. Run it again. |
| The Judge misreads sufficient evidence | Clarify the criterion and rejudge the same evidence. Escalate repeated cross-task failures for shared prompt calibration. |
| The reviewer could not try a required path | Supply the reference build, reproducible launch steps or missing evidence. Leave the gap open until tested. |

When asked to improve the task, fix and retest in the same report directory.
Aim for zero false rejects and zero missed defects on unchanged cases.
Check partial grades too. Then try fresh inputs in the weakest areas,
including boundaries between workflows and untouched branches. Keep
expanding coverage even if F1 is perfect. Never drop difficult cases,
relax the brief or adjust weights to improve F1.

Repeat until the report clears and a fresh pass finds no missing required
effect, or document the blocker, last evidence and next test. Preserve a
small regression test in `checks/` if useful [during edits](../../../../cua/README.md#test-a-change-offline).
Record changes and remaining gaps in the development log.
