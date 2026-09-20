from http_deadline.domains.entities import FailureKind, RetryPolicy

SUCCESS_STATUSES = frozenset({200})


def is_success_status(status: int) -> bool:
    return status in SUCCESS_STATUSES


def should_retry(
    policy: RetryPolicy,
    *,
    status: int | None = None,
    failure: FailureKind | None = None,
) -> bool:
    """Only explicitly listed statuses and failure kinds are retryable."""
    if status is not None:
        return status in policy.retryable_statuses
    if failure is not None:
        return failure in policy.retryable_failures
    return False


def backoff_after(policy: RetryPolicy, attempt_no: int) -> float | None:
    """Pause after ``attempt_no`` (1-based); ``None`` after the last attempt."""
    if attempt_no < 1:
        raise ValueError("attempt_no is 1-based")
    if attempt_no >= policy.max_attempts:
        return None
    return policy.backoff_s[attempt_no - 1]
