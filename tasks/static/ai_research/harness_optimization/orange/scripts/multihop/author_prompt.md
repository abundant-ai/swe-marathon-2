## Goal

Write one new, difficult enterprise knowledge question for the specified family.
Use only the supplied original records. The older question identifies a topic
worth exploring; do not paraphrase it or reuse its answer. No solver performance
is available, and you must not select a question because a particular solver fails.

## Requirements

1. Start with a precisely scoped customer problem, incident, deployment, period,
   or decision. Make the scope identifiable without supplying every intermediate
   ticket, runtime version, or document title.
2. Build a connected evidence graph with at least three supported transitions
   and four necessary original documents. A transition discovers an identifier
   or relationship that leads to another record. Show both quotations that
   establish the link. Similar terminology does not prove a shared incident.
3. Require a decision, explanation, reconciled timeline, or calculation that
   depends on the combined evidence. Avoid unrelated fact lists, two-document
   comparisons, and requests that one summary document can answer completely.
4. Give every necessary document a specific contribution. Explain which fact or
   bridge would become unsupported if it were removed, checking whether another
   supplied source already supplies the same information.
5. Write the complete answer, then split it into atomic facts with exact source
   quotations. Preserve entities, dates, versions, negation, and qualifications.
   Distinguish proposed work, approved work, implementation, rollout, and observed
   recovery. Do not infer deployment from a merged PR or a closed ticket alone.
6. For a bounded aggregation, establish the complete eligible population from an
   authoritative enumerated record or an explicit closed scope. State membership,
   deduplication keys, exclusions, and the calculation. Do not assume the supplied
   document list is the complete company corpus. Arithmetic must be reproducible.
7. Resolve apparent conflicts only when a source establishes the correction or
   scope difference. Otherwise choose a different supported question; do not
   manufacture difficulty from an ambiguous or inconsistent reference.

## Evidence limits

The reference answer must fit 32,768 UTF-8 bytes, 64 citation entries, 20 distinct
documents, 65,536 combined quotation bytes, and 262,144 bytes of original titles
and contents. Keep quotations exact. Return the structured draft, without a score.

## Inputs

Family: {family}

Topic seed (not the new question): {seed_question}

Original records:
{documents}
