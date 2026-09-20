from http_deadline.domains.entities import PolicyId


def target_deadline(t0: float, budget_s: float) -> float:
    """The deadline every policy is judged against: t0 + B."""
    return t0 + budget_s


def enforced_deadline(
    policy: PolicyId,
    *,
    t0: float,
    budget_s: float,
    admitted_s: float | None = None,
    caller_deadline_s: float | None = None,
) -> float | None:
    """Absolute loop time at which the policy asks the runtime to cancel.

    A and B never enforce. C starts a fresh budget at admission. D uses t0 + B,
    or an earlier caller-provided deadline.
    """
    if policy is PolicyId.OPERATION_DEADLINE:
        own = target_deadline(t0, budget_s)
        if caller_deadline_s is None:
            return own
        return min(own, caller_deadline_s)
    if policy is PolicyId.RETRY_CYCLE_DEADLINE:
        if admitted_s is None:
            raise ValueError("policy C enforces only after admission")
        return admitted_s + budget_s
    return None


def remaining(deadline_s: float | None, now: float) -> float | None:
    if deadline_s is None:
        return None
    return deadline_s - now


def is_expired(deadline_s: float | None, now: float) -> bool:
    return deadline_s is not None and now >= deadline_s
