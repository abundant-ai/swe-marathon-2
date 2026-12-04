"""Batch aggregation guard: never write a feature summary of one example."""


def pooled_membership(membership):
    """Drop singleton class contributions to saved feature moments."""
    return membership * (membership.sum(0) >= 2)
