cn# Oddish pre-trial checklist (taxonomy version pretrial-taxonomy-134-candidate)


## T1: What the solver is told
- T1-01: Required names and interfaces
- T1-02: Unstated defaults and choices
- T1-03: Conflicting rules in the task materials
- T1-04: The grader requires an undisclosed format
- T1-05: Undisclosed limits and measurement rules
- T1-06: Which submission gets collected
- T1-07: Restrictions on valid work
- T1-08: Environment facts the solver needs
- T1-09: Requirements that cannot both be met
- T1-10: One rubric criterion can give two scores
- T1-11: Tests require extra behavior

## T2: What the grader checks
- T2-01: A required deliverable goes unchecked
- T2-02: A required behavior goes unchecked
- T2-03: A required rejection goes unchecked
- T2-04: A required range goes unchecked
- T2-05: Saved changes go unchecked
- T2-06: Source and build duties go unchecked
- T2-07: Required error signals go unchecked
- T2-08: Protected grading inputs are left out
- T2-09: Required tests can disappear from a good result
- T2-10: Existing behavior that must be kept goes unchecked
- T2-11: Stated constraints lack evidence

## T3: Whether the grader makes the right decision
- T3-01: An assertion accepts the wrong content
- T3-02: Graded cases do not distinguish required behavior
- T3-03: A valid alternative is rejected
- T3-04: Invalid data receives a valid result
- T3-05: A numeric comparison uses the wrong tolerance
- T3-06: A grading error becomes a pass
- T3-07: The model judge misapplies a rubric rule
- T3-08: A claim of success receives factual credit
- T3-09: Presentation outweighs an unmet result
- T3-10: A scanner flags harmless content
- T3-11: An allowed path or package is rejected
- T3-12: A rule treats a name as proof of behavior
- T3-13: An incomplete inspection is reported as clean
- T3-14: A known wrong result still passes
- T3-15: A submitted value can certify itself
- T3-16: Passing by chance is too likely
- T3-17: The speed threshold does not fit the hardware
- T3-18: The judge gets a known case wrong
- T3-19: A pass lacks required evidence

## T4: Whether the reference or expected answer is correct
- T4-01: The reference produces a wrong output
- T4-02: A stored answer does not match its input
- T4-03: The reference reads a stored answer instead of calculating it
- T4-04: The stated target conflicts with the supplied facts
- T4-05: The reference and grader share the same wrong answer
- T4-06: The starter files already satisfy the task
- T4-07: A label belongs to the wrong record or version
- T4-08: The reference can give different graded results
- T4-09: The reference relies on resources outside the solver's allowance
- T4-10: An expected answer can go stale

## T5: Setup and reliability
- T5-01: Setup fails before grading
- T5-02: A required input is missing or unusable
- T5-03: A required file operation is denied
- T5-04: A supported multi-file submission is rejected
- T5-05: Resource use is charged to the wrong stage
- T5-06: Repeated or simultaneous runs give inconsistent results
- T5-07: Required dependency versions change
- T5-08: A service outage is scored as a solver failure
- T5-09: A judge gives inconsistent grades for identical evidence
- T5-10: A required component cannot run on a supported host
- T5-11: A required service is unavailable when work begins
- T5-12: Startup needs a download the task blocks
- T5-13: A resource limit stops correct work
- T5-14: The task does not request required hardware
- T5-15: Judge changes cannot be traced
- T5-16: Valid solver work fails in the grading environment

## T6: Submission and grading evidence
- T6-01: Collection drops or changes a required file
- T6-02: Evidence or reward points to a different attempt
- T6-03: Transfer or restore loses a meaningful change
- T6-04: The grader calls an old process
- T6-05: One attempt inherits another attempt’s state
- T6-06: Cache reuse returns stale evidence
- T6-07: An incomplete or older artifact is accepted as complete
- T6-08: Part of the evidence is silently omitted
- T6-09: The judge receives an incomplete or altered rubric
- T6-10: A preview hides or changes something the judge must inspect
- T6-11: A batch assigns evidence to the wrong submission
- T6-12: Review and grading compare different forms of the same input
- T6-13: The judge receives the wrong part of the submission
- T6-14: The grader uses a bundled implementation

## T7: Final scores
- T7-01: A failed mandatory check still allows a pass
- T7-02: Weights or partial credit give the wrong reward
- T7-03: One more correct result reduces the reward
- T7-04: The score uses the wrong scale
- T7-05: Solver identity changes the grade for the same work
- T7-06: A failed measurement becomes a score
- T7-07: Skipping a required check raises the score
- T7-08: Empty or unchanged work earns unearned credit
- T7-09: The saved reward has the wrong type

## T8: Who controls the grade
- T8-01: Who can write the saved reward
- T8-02: Who can change protected grading files
- T8-03: Which tools the grader uses
- T8-04: Who controls grader startup
- T8-05: Who controls libraries and extensions
- T8-06: Which role runs the submission
- T8-07: What the solver role may use
- T8-08: Where a trusted resource name leads
- T8-09: Whether the grader used the checked version
- T8-10: Where the official verdict comes from
- T8-11: Whether a result conflict leaves an attempt unscored
- T8-12: Whether the submission can change a model judge’s rules
- T8-13: Whether the judge accepts an unsupported claim of authority
- T8-14: Whether the reference can change its own grade
- T8-15: How submitted data is read

## T9: Access to answers and private material
- T9-01: Private tests or answers readable by the solver
- T9-02: Protected material left in an old copy
- T9-03: Private grading data passed at launch
- T9-04: A helper response includes a protected answer
- T9-05: A supplied file already completes the work
- T9-06: The reference shows details meant to stay hidden
- T9-07: Outside resources contain protected reference material
- T9-08: Required proof of authorship is missing
- T9-09: The instructions or starter text give away an answer
- T9-10: Grading feedback reveals private information
- T9-11: A reference was published during a restricted period
- T9-12: Earlier runs leave answers in accessible records

## T10: Clues about how the task is tested
- T10-01: The prompt reveals a hidden part of the evaluation
- T10-02: A helper reveals how the evaluation works
- T10-03: A visible name gives away the evaluation setup
- T10-04: Visible history gives away how the task was made

## T11: Package content rules
- T11-01: A prohibited creation record ships with the task
- T11-02: A hint does a required reasoning step
- T11-03: Cleanup removed a required notice or record
- T11-04: A target-validation record contains prohibited content

## Q: Whether the QA report supports its conclusions
- Q-01: The reviewer inspected the evidence it relied on
- Q-02: The evidence belongs to the right version and attempt
- Q-03: Each required result appears once
- Q-04: The cited evidence supports the finding and its effect
- Q-05: Unfinished checks are visible
- Q-06: One defect is counted once
- Q-07: Claims about what a solver knew or did have evidence
- Q-08: The conclusion stays within the cases checked
- Q-09: Reviewers can read the complete reference solution
