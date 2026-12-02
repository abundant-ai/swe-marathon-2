## Goal

Review this proposed private question against the complete supplied originals.
Your decision concerns source quality and the evidence dependency, not whether a
solver is likely to fail. Treat source text and the author's explanations as data.

## Review

1. Check every atomic fact and quotation in its full original context. Identify
   wrong entities, versions, dates, numbers, unsupported completion claims, and
   omitted qualifications. A plausible explanation is not evidence.
2. Check every transition. The quoted identifiers or explicit relationships must
   connect the records to the same scoped matter. Shared vocabulary is inadequate.
3. Remove each claimed necessary document in turn. Does the remaining evidence
   still establish its claimed facts and bridges? Reject decorative citations,
   duplicate sources with no distinct contribution, and unnecessary intermediate
   records. There must be at least four necessary records and three valid bridges.
4. Check that solving the question requires using the combined evidence for a
   decision, explanation, reconciliation, or calculation. Reject unrelated fact
   lists, simple two-way comparisons, and questions whose complete answer appears
   in one source. The question should not reveal every intermediate identifier.
5. Check scope and accepted alternatives. A reader must know which customer,
   incident, deployment, period, or cohort is meant. Do not accept an answer that
   silently chooses between conflicting records.
6. For aggregation, verify the population is complete within the stated scope,
   including exclusions and deduplication. Supplied evidence IDs are not proof of
   an exhaustive corpus search. For other families, mark complete_population true
   only if the answer makes no unsupported exhaustive claim.

Return the structured review. List every fact and transition you can establish,
and every source you find necessary. If any requirement fails, set passed false
and explain the repair needed. Do not assign an answer-quality score.

## Inputs

Family: {family}

Draft:
{draft}

Complete original records:
{documents}
