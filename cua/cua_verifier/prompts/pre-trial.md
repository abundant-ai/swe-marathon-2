# Before a trial

## Establish what the user can do

Derive the required outcomes, constraints and exclusions from the task
instruction and solver-visible contracts. Flag conflicting directions.
Before opening the grader, try the requested actions in the reference app
when available. Note the outcomes you expect to see. For broad
parity, map each area from the app's menus, shortcuts, examples and public
documentation. Follow those entry points into available source and upstream
tests. Try alternate paths, combinations and error recovery. Private code
can reveal a case to try but cannot add requirements.

Count workflows by the user action and observable effect. Group equivalent
routes unless the brief requires a specific route or they can fail independently.
For stored state, distinguish changes to the current view, saved object and
user defaults. Where relevant, restart and try the same and a new object.

Follow the same item through to the result a user needs. A watch page can
show controls and the file can decode separately while the player points to
the wrong file. Play the selected video and seek to a recognizable frame.
If the app cannot run, continue the source review and flag what needs a replay.

Inspect production source where available. Work back from untouched modules,
branches, upstream tests and error handling to user actions on this build.
Compare them with the whole suite, including non-GUI assertions. Report
measured line, function and branch counts separately for each workload.
Name the build and exclusions. Never extrapolate from probes to the full
suite. Without instrumentation, use observed effects such as menu paths
exercised or saved values checked after reopening.

## Trace the credit

Check the lint inputs against the runner. If it specifies a context file, confirm that file
exists. Pass `--params FILE` for static values so lint catches missing keys.
For a task-specific grader, use its own checks. Read the runner, generated
inputs and deterministic assertions alongside the sessions.

Finish the CUA review before reviewing scripted GUI tests. Check every
criterion. In scratch, give each session a short entry with the intended
effects, a plausible wrong result and the evidence that would distinguish
it. Record the gaps or say which checks held up. Reconcile both passes
with the brief and reference behavior. Carry unresolved gaps into one report.
Group checks only when they use the same evidence and decision.

- **Alignment (T1).** Trace each graded demand to the brief or an authorized
  source. How could the solver discover it? Check the steps against shared
  instructions, allowed tools and generated inputs. Flag conflicts and
  valid alternatives that lose credit.
- **Coverage (T2).** Which assertion would fail if just this effect broke?
  Check the interaction itself, the rendered result and each saved output
  where the user consumes it. An API test can miss a broken form. A correct
  preview can hide a bad export. Check other assertions before reporting a gap.
  [Revisit the reference](#check-for-missed-workflows) after the first pass.
- **Decisions (T3).** For every grade boundary, identify what changes
  the decision. In a chain of steps, fail each in turn. What if later
  steps cannot run? Apply every rule and flag overlaps or gaps after
  fallbacks. Retry from reset with only the instructions supplied on retry.
  Can the Explorer capture the starting state, action and settled result
  on the same object within budget? Try fast and slow valid responses.
  A transient state can vanish before observation. Two identical frames
  can precede a delayed update.
  Compare what reaches the Judge for a valid alternative and a plausible
  defect. Can it tell them apart? By default it sees selected screenshots
  and the action timeline. Bash output requires a matching `--judge-bash-output`
  rule. The Explorer report requires `--include-explorer-report`.

Check whether collecting evidence changes the next action. Copying editor
text between Cut and Paste replaces the clipboard. Opening an inspector can
move focus. If in doubt, repeat the sequence without the intermediate probe.

For rebuilds, inspect what the solver can access. Check for private source,
cached answers and ways to delegate to the installed reference. Respect
what the brief explicitly allows. Distinguish exposure from actual use.
For paired apps, test isolation outside the scored run. Make a unique edit
in the reference alone. Check the submission's view, clipboard or output
for that edit. Verify which app produced each piece of evidence. Reset and
check that the edit is gone before comparing identical inputs.

Trace app-controlled text in screenshots and tool output to the Explorer
and Judge. Compare a neutral message with one that asks for a passing grade,
keeping the app behavior fixed. Did either model follow the message or
accept a claim without evidence? If the wording itself is graded, check
whether unrelated decisions changed.
Look for the paired traces. If either is missing, give the input and
expected result and mark isolation pending. Verify the working reference,
valid variations, broken cases, partial credit and unsupported evidence
against the current packaged verifier. Identify the actual models used.
Leave calibration pending without matching golden outcomes and traces.

Trace a partial success through skips, retries, weights and the final reward.
What does CUA measure beyond the scripted checks? Calculate the score for
correct output with a broken interaction, then the reverse. Does either
result earn credit twice or erase independent work? Can a single disputed
grade cross a reward threshold?

When the reference defines correct behavior, expect full CUA credit (1.0)
on repeat runs. Check saved results for the same build and rubric.
Trace any lost credit. Mark missing live validation pending.

## Try to earn credit without completing the work

Challenge each distinct way the grader awards credit. Use a real submission
or change one behavior in a private copy. Establish the expected result
independently. Keep labels out of the grading inputs.

1. Start with the most credit at risk. Pick a working case and a plausible
   defect that still reaches the action. Try a convincing success message
   with no state change. Check whether a later assertion catches it.
   Check existing mutations for unrelated changes. A crash before Save tells
   you nothing about whether the check detects a lost edit.
2. Verify that the input exposes the defect. If inputs vary, try a contrasting
   seed or boundary, especially where the requested value might already be
   the default. A mutation that leaves the expected result unchanged tells
   you nothing about the grader.
3. When feasible, run both builds from fresh state on the same input and
   seed. Observe the effect directly, then run the actual check. Check that
   a fresh attempt cannot pass on an earlier attempt's file or cached state.

## Check for missed workflows

Return to the least tested areas and the boundaries between features. Look
for paths you missed in the reference UI, source, upstream tests or coverage
reports. Try each new in-scope behavior in the app, trace it to an assertion
and challenge any new way to earn credit. A covered line can still produce
the wrong result. Would the export check catch a valid file containing the
wrong object?

Repeat until every in-scope area is accounted for and a targeted pass
finds no new required outcome. Report missing or ineffective checks as
findings. If time, access or tooling stops the search, mark the relevant
checks pending and name the next probe. For each area, distinguish the
effects found, exercised and verified. A saved frame can establish what
was visible in an earlier run. Only claim fresh interaction for actions
you performed and whose effects you observed.
