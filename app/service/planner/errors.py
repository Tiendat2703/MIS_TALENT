"""Domain-level errors exposed by the Crisis Planner service."""


class PlannerDraftNotFoundError(KeyError):
    pass


class PlannerDraftConflictError(ValueError):
    pass


class PlannerAgentTimeoutError(TimeoutError):
    pass


class PlannerContractNotFoundError(LookupError):
    pass


__all__ = [
    "PlannerAgentTimeoutError",
    "PlannerContractNotFoundError",
    "PlannerDraftConflictError",
    "PlannerDraftNotFoundError",
]

