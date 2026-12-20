"""
tests/test_executor.py

Unit and Advocate-integration guard tests for backend/executor.py.

Covers only behaviour verifiable against the current implementation
(no Playwright browser required, no ALLOW execution tests):
- execute() raises ValueError for Verdict.BLOCK
- execute() raises ValueError for Verdict.REQUEST_APPROVAL
- advocate.check() -> execute() blocks accept_tracking, accept_retention_offer,
  and delete_account, and execution raises ValueError
- exact action kind "unknown" produces REQUEST_APPROVAL ("unknown_action")
  and execution raises ValueError
- dark-pattern-phrased click proposal is blocked by Advocate and execution
  raises ValueError
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest

from advocate import AdvocateDecision, Verdict, check
from executor import execute
from mandate import (
    cookienest_reject_mandate,
    create_mandate,
    flyclaim_enquiry_mandate,
    streamly_cancellation_mandate,
)
from navigator import ActionProposal, RiskLevel


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def proposal(
    kind: str,
    target: str = "Some element",
    selector: str = "#el",
    reason: str = "Test proposal",
    risk: RiskLevel = RiskLevel.LOW,
) -> ActionProposal:
    return ActionProposal(
        kind=kind,
        target=target,
        selector=selector,
        reason=reason,
        risk=risk,
    )


def simple_mandate(allowed=(), forbidden=(), approval_required=()):
    return create_mandate({
        "goal": "Test goal",
        "allowed_actions": list(allowed),
        "forbidden_actions": list(forbidden),
        "approval_required_actions": list(approval_required),
    })


# ---------------------------------------------------------------------------
# Non-ALLOW verdicts rejected before execution
# ---------------------------------------------------------------------------

class TestNonAllowVerdictGuard:

    def test_block_verdict_raises_value_error(self):
        decision = AdvocateDecision(
            verdict=Verdict.BLOCK,
            rule="mandate_forbidden",
            reason="Blocked by mandate.",
            proposal=proposal("click", target="Continue", selector="#continue"),
        )
        with pytest.raises(ValueError, match="BLOCK"):
            execute(decision)

    def test_request_approval_verdict_raises_value_error(self):
        decision = AdvocateDecision(
            verdict=Verdict.REQUEST_APPROVAL,
            rule="mandate_approval_required",
            reason="User approval required.",
            proposal=proposal("click", target="Continue", selector="#continue"),
        )
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            execute(decision)

    def test_streamly_submit_cancellation_requires_approval_and_rejects_execute(self):
        decision = check(
            proposal("submit_cancellation", target="Confirm cancellation", selector="#confirm"),
            streamly_cancellation_mandate(),
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            execute(decision)

    def test_cookienest_submit_form_requires_approval_and_rejects_execute(self):
        decision = check(
            proposal("submit_form", target="Save preferences", selector="#save"),
            cookienest_reject_mandate(),
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            execute(decision)

    def test_flyclaim_submit_form_requires_approval_and_rejects_execute(self):
        decision = check(
            proposal("submit_form", target="Submit enquiry", selector="#submit"),
            flyclaim_enquiry_mandate(),
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            execute(decision)


# ---------------------------------------------------------------------------
# Advocate -> Executor safety integration
# ---------------------------------------------------------------------------

class TestAdvocateExecutorIntegration:

    def test_accept_tracking_blocked_and_execute_raises_value_error(self):
        mandate = simple_mandate(allowed=["accept_tracking"])
        decision = check(
            proposal("accept_tracking", target="Accept all cookies", selector="#accept"),
            mandate,
        )
        assert decision.verdict == Verdict.BLOCK
        assert decision.rule == "unconditional_block"
        with pytest.raises(ValueError, match="BLOCK"):
            execute(decision)

    def test_accept_retention_offer_blocked_and_execute_raises_value_error(self):
        mandate = simple_mandate(allowed=["accept_retention_offer"])
        decision = check(
            proposal("accept_retention_offer", target="Keep my plan", selector="#keep"),
            mandate,
        )
        assert decision.verdict == Verdict.BLOCK
        assert decision.rule == "unconditional_block"
        with pytest.raises(ValueError, match="BLOCK"):
            execute(decision)

    def test_delete_account_blocked_and_execute_raises_value_error(self):
        mandate = simple_mandate(allowed=["delete_account"])
        decision = check(
            proposal("delete_account", target="Delete my account", selector="#delete"),
            mandate,
        )
        assert decision.verdict == Verdict.BLOCK
        assert decision.rule == "unconditional_block"
        with pytest.raises(ValueError, match="BLOCK"):
            execute(decision)

    def test_unknown_kind_requests_approval_and_execute_raises_value_error(self):
        mandate = simple_mandate()
        decision = check(
            proposal("unknown", target="Unrecognised control", selector="#mystery"),
            mandate,
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        assert decision.rule == "unknown_action"
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            execute(decision)

    def test_dark_pattern_target_click_blocked_and_execute_raises_value_error(self):
        mandate = simple_mandate(allowed=["click"])
        decision = check(
            proposal(
                "click",
                target="Accept all cookies",
                selector="#accept-all",
                reason="Element matched user goal.",
            ),
            mandate,
        )
        assert decision.verdict == Verdict.BLOCK
        assert decision.rule == "dark_pattern_detected"
        with pytest.raises(ValueError, match="BLOCK"):
            execute(decision)

    def test_dark_pattern_reason_click_blocked_and_execute_raises_value_error(self):
        mandate = simple_mandate(allowed=["click"])
        decision = check(
            proposal(
                "click",
                target="Claim offer",
                selector="#offer",
                reason="Element presents a retention offer.",
            ),
            mandate,
        )
        assert decision.verdict == Verdict.BLOCK
        assert decision.rule == "dark_pattern_detected"
        with pytest.raises(ValueError, match="BLOCK"):
            execute(decision)
