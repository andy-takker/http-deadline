"""UT01, UT02: budget arithmetic, boundary placement for C and D."""

import pytest

from http_deadline.domains.deadline import (
    enforced_deadline,
    is_expired,
    remaining,
    target_deadline,
)
from http_deadline.domains.entities import PolicyId


class TestSuiteRemaining:
    def test_before_on_and_after_boundary(self) -> None:
        deadline = target_deadline(10.0, 1.0)
        assert remaining(deadline, 10.5) == pytest.approx(0.5)
        assert remaining(deadline, 11.0) == pytest.approx(0.0)
        assert remaining(deadline, 11.2) == pytest.approx(-0.2)
        assert not is_expired(deadline, 10.999)
        assert is_expired(deadline, 11.0)
        assert is_expired(deadline, 11.2)

    def test_no_deadline_never_expires(self) -> None:
        assert remaining(None, 5.0) is None
        assert not is_expired(None, 1e9)


class TestSuiteEnforcedDeadline:
    def test_a_and_b_do_not_enforce(self) -> None:
        for policy in (PolicyId.SINGLE_ATTEMPT, PolicyId.RETRIES_PER_ATTEMPT):
            assert (
                enforced_deadline(policy, t0=0.0, budget_s=1.0, admitted_s=0.5) is None
            )

    def test_c_starts_after_admission(self) -> None:
        assert enforced_deadline(
            PolicyId.RETRY_CYCLE_DEADLINE, t0=0.0, budget_s=1.0, admitted_s=1.1
        ) == pytest.approx(2.1)

    def test_c_requires_admission(self) -> None:
        with pytest.raises(ValueError):
            enforced_deadline(PolicyId.RETRY_CYCLE_DEADLINE, t0=0.0, budget_s=1.0)

    def test_d_starts_at_t0(self) -> None:
        assert enforced_deadline(
            PolicyId.OPERATION_DEADLINE, t0=0.0, budget_s=1.0, admitted_s=1.1
        ) == pytest.approx(1.0)

    def test_d_takes_earlier_caller_deadline(self) -> None:
        assert enforced_deadline(
            PolicyId.OPERATION_DEADLINE, t0=0.0, budget_s=1.0, caller_deadline_s=0.3
        ) == pytest.approx(0.3)
        assert enforced_deadline(
            PolicyId.OPERATION_DEADLINE, t0=0.0, budget_s=1.0, caller_deadline_s=5.0
        ) == pytest.approx(1.0)
