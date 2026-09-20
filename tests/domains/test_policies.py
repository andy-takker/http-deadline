"""UT03, UT04, UT05: attempt counting, pauses, retry predicate."""

import pytest

from http_deadline.domains.entities import FailureKind, RetryPolicy
from http_deadline.domains.policies import backoff_after, should_retry

POLICY = RetryPolicy(
    max_attempts=3,
    backoff_s=(0.1, 0.2),
    retryable_statuses=frozenset({503}),
    retryable_failures=frozenset({FailureKind.ATTEMPT_TIMEOUT}),
)


class TestSuiteAttempts:
    def test_n_includes_the_first_attempt(self) -> None:
        assert POLICY.max_attempts == 3
        assert POLICY.single_attempt().max_attempts == 1
        assert POLICY.single_attempt().backoff_s == ()

    def test_exactly_n_minus_one_pauses(self) -> None:
        with pytest.raises(ValueError):
            RetryPolicy(3, (0.1,), frozenset(), frozenset())
        with pytest.raises(ValueError):
            RetryPolicy(0, (), frozenset(), frozenset())

    def test_no_pause_after_the_last_attempt(self) -> None:
        assert backoff_after(POLICY, 1) == 0.1
        assert backoff_after(POLICY, 2) == 0.2
        assert backoff_after(POLICY, 3) is None
        assert backoff_after(POLICY.single_attempt(), 1) is None

    def test_attempt_numbers_are_one_based(self) -> None:
        with pytest.raises(ValueError):
            backoff_after(POLICY, 0)


class TestSuiteRetryPredicate:
    def test_503_retries_400_does_not(self) -> None:
        assert should_retry(POLICY, status=503)
        assert not should_retry(POLICY, status=400)
        assert not should_retry(POLICY, status=500)

    def test_only_listed_failures_retry(self) -> None:
        assert should_retry(POLICY, failure=FailureKind.ATTEMPT_TIMEOUT)
        assert not should_retry(POLICY, failure=FailureKind.TRANSPORT_ERROR)
        assert not should_retry(POLICY, failure=FailureKind.PAYLOAD_ERROR)
        assert not should_retry(POLICY)
