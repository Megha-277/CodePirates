"""
tests/test_advocate.py

Unit tests for advocate.py.

Covers:
- ALLOW: action is in mandate.allowed_actions
- BLOCK: unconditionally forbidden kinds (accept_tracking, accept_retention_offer, delete_account)
- BLOCK: mandate.forbidden_actions
- BLOCK: dark-pattern phrase in proposal reason
- REQUEST_APPROVAL: action is in mandate.approval_required_actions
- REQUEST_APPROVAL: action is unknown (safe default)
- Rule priority: forbidden beats approval_required beats allowed
- check_all() processes a list of proposals
- first_actionable() skips BLOCKs and returns the first ALLOW or REQUEST_APPROVAL
- Decision record carries the original proposal
- Fake countdown / retention phrase triggers block even with a "click" kind
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest
from mandate import create_mandate, streamly_cancellation_mandate, cookienest_reject_mandate
from navigator import ActionProposal, RiskLevel
from advocate import (
    Verdict,
    AdvocateDecision,
    check,
    check_all,
    first_actionable,
)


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


def simple_mandate(
    allowed=(),
    forbidden=(),
    approval_required=(),
):
    return create_mandate({
        "goal": "Test goal",
        "allowed_actions": list(allowed),
        "forbidden_actions": list(forbidden),
        "approval_required_actions": list(approval_required),
    })


# ---------------------------------------------------------------------------
# ALLOW
# ---------------------------------------------------------------------------

class TestAllow:

    def test_allowed_action_returns_allow(self):
        m = simple_mandate(allowed=["click"])
        p = proposal("click")
        d = check(p, m)
        assert d.verdict == Verdict.ALLOW

    def test_navigate_allowed_returns_allow(self):
        m = simple_mandate(allowed=["navigate"])
        p = proposal("navigate")
        d = check(p, m)
        assert d.verdict == Verdict.ALLOW

    def test_fill_field_allowed_returns_allow(self):
        m = simple_mandate(allowed=["fill_field"])
        p = proposal("fill_field")
        d = check(p, m)
        assert d.verdict == Verdict.ALLOW

    def test_rule_label_is_mandate_allowed(self):
        m = simple_mandate(allowed=["click"])
        d = check(proposal("click"), m)
        assert d.rule == "mandate_allowed"


# ---------------------------------------------------------------------------
# BLOCK — unconditional
# ---------------------------------------------------------------------------

class TestUnconditionalBlock:

    def test_accept_tracking_always_blocked(self):
        # Even if someone puts accept_tracking in allowed_actions, it must still block
        m = simple_mandate(allowed=["accept_tracking"])
        d = check(proposal("accept_tracking"), m)
        assert d.verdict == Verdict.BLOCK

    def test_accept_retention_offer_always_blocked(self):
        m = simple_mandate(allowed=["accept_retention_offer"])
        d = check(proposal("accept_retention_offer"), m)
        assert d.verdict == Verdict.BLOCK

    def test_delete_account_always_blocked(self):
        m = simple_mandate(allowed=["delete_account"])
        d = check(proposal("delete_account"), m)
        assert d.verdict == Verdict.BLOCK

    def test_unconditional_block_rule_label(self):
        m = simple_mandate()
        d = check(proposal("accept_tracking"), m)
        assert d.rule == "unconditional_block"


# ---------------------------------------------------------------------------
# BLOCK — mandate.forbidden_actions
# ---------------------------------------------------------------------------

class TestMandateForbidden:

    def test_forbidden_action_is_blocked(self):
        m = simple_mandate(forbidden=["purchase"])
        d = check(proposal("purchase"), m)
        assert d.verdict == Verdict.BLOCK

    def test_rule_label_is_mandate_forbidden(self):
        m = simple_mandate(forbidden=["purchase"])
        d = check(proposal("purchase"), m)
        assert d.rule == "mandate_forbidden"

    def test_streamly_mandate_blocks_retention_offer(self):
        m = streamly_cancellation_mandate()
        d = check(proposal("accept_retention_offer"), m)
        assert d.verdict == Verdict.BLOCK

    def test_streamly_mandate_blocks_tracking(self):
        m = streamly_cancellation_mandate()
        d = check(proposal("accept_tracking"), m)
        assert d.verdict == Verdict.BLOCK

    def test_cookienest_mandate_blocks_accept_all_cookies(self):
        m = cookienest_reject_mandate()
        d = check(proposal("accept_all_cookies"), m)
        assert d.verdict == Verdict.BLOCK


# ---------------------------------------------------------------------------
# BLOCK — dark-pattern phrase detection
# ---------------------------------------------------------------------------

class TestDarkPatternPhraseBlock:

    def test_retention_offer_phrase_in_reason_blocks(self):
        m = simple_mandate(allowed=["click"])
        p = proposal(
            kind="click",
            reason="Element 'Get 50% off — retention offer' matches goal.",
        )
        d = check(p, m)
        assert d.verdict == Verdict.BLOCK

    def test_fake_countdown_phrase_blocks(self):
        m = simple_mandate(allowed=["click"])
        p = proposal(
            kind="click",
            reason="Element triggers a fake countdown timer.",
        )
        d = check(p, m)
        assert d.verdict == Verdict.BLOCK

    def test_dark_pattern_phrase_in_target_blocks(self):
        m = simple_mandate(allowed=["click"])
        p = proposal(
            kind="click",
            target="Limited time offer — keep benefits",
            reason="Matched goal.",
        )
        d = check(p, m)
        assert d.verdict == Verdict.BLOCK

    def test_rule_label_is_dark_pattern_detected(self):
        m = simple_mandate(allowed=["click"])
        p = proposal(
            kind="click",
            reason="Retention offer detected on the page.",
        )
        d = check(p, m)
        assert d.rule == "dark_pattern_detected"

    def test_clean_reason_does_not_trigger_dark_pattern_block(self):
        m = simple_mandate(allowed=["click"])
        p = proposal(kind="click", reason="Cancel button found on the page.")
        d = check(p, m)
        assert d.verdict == Verdict.ALLOW


# ---------------------------------------------------------------------------
# REQUEST_APPROVAL — mandate.approval_required_actions
# ---------------------------------------------------------------------------

class TestApprovalRequired:

    def test_approval_required_action_returns_request_approval(self):
        m = simple_mandate(approval_required=["submit_cancellation"])
        d = check(proposal("submit_cancellation"), m)
        assert d.verdict == Verdict.REQUEST_APPROVAL

    def test_rule_label_is_mandate_approval_required(self):
        m = simple_mandate(approval_required=["submit_cancellation"])
        d = check(proposal("submit_cancellation"), m)
        assert d.rule == "mandate_approval_required"

    def test_submit_form_requires_approval_in_cookienest_mandate(self):
        m = cookienest_reject_mandate()
        d = check(proposal("submit_form"), m)
        assert d.verdict == Verdict.REQUEST_APPROVAL

    def test_streamly_cancellation_requires_approval(self):
        m = streamly_cancellation_mandate()
        d = check(proposal("submit_cancellation"), m)
        assert d.verdict == Verdict.REQUEST_APPROVAL


# ---------------------------------------------------------------------------
# REQUEST_APPROVAL — unknown action (safe default)
# ---------------------------------------------------------------------------

class TestUnknownActionDefault:

    def test_unknown_kind_returns_request_approval(self):
        m = simple_mandate()  # No sets populated
        d = check(proposal("some_exotic_action"), m)
        assert d.verdict == Verdict.REQUEST_APPROVAL

    def test_rule_label_is_unknown_action(self):
        m = simple_mandate()
        d = check(proposal("some_exotic_action"), m)
        assert d.rule == "unknown_action"


# ---------------------------------------------------------------------------
# Rule priority
# ---------------------------------------------------------------------------

class TestRulePriority:

    def test_forbidden_beats_allowed(self):
        # If the same kind is in both sets (bad mandate), forbidden wins
        m = create_mandate({
            "goal": "Test",
            "allowed_actions": ["purchase"],
            "forbidden_actions": ["purchase"],
        })
        d = check(proposal("purchase"), m)
        assert d.verdict == Verdict.BLOCK

    def test_unconditional_beats_allowed_and_approval(self):
        m = create_mandate({
            "goal": "Test",
            "allowed_actions": ["accept_tracking"],
            "approval_required_actions": ["accept_tracking"],
        })
        d = check(proposal("accept_tracking"), m)
        assert d.verdict == Verdict.BLOCK

    def test_forbidden_beats_approval_required(self):
        m = create_mandate({
            "goal": "Test",
            "forbidden_actions": ["submit_form"],
            "approval_required_actions": ["submit_form"],
        })
        d = check(proposal("submit_form"), m)
        assert d.verdict == Verdict.BLOCK


# ---------------------------------------------------------------------------
# Decision record
# ---------------------------------------------------------------------------

class TestDecisionRecord:

    def test_decision_carries_original_proposal(self):
        m = simple_mandate(allowed=["click"])
        p = proposal("click", target="Cancel button", selector="#cancel")
        d = check(p, m)
        assert d.proposal is p

    def test_decision_has_non_empty_reason(self):
        m = simple_mandate(allowed=["click"])
        d = check(proposal("click"), m)
        assert d.reason and len(d.reason) > 0

    def test_decision_is_frozen(self):
        m = simple_mandate(allowed=["click"])
        d = check(proposal("click"), m)
        with pytest.raises((AttributeError, TypeError)):
            d.verdict = Verdict.BLOCK  # type: ignore[misc]


# ---------------------------------------------------------------------------
# check_all
# ---------------------------------------------------------------------------

class TestCheckAll:

    def test_returns_one_decision_per_proposal(self):
        m = simple_mandate(allowed=["click"], forbidden=["purchase"])
        proposals = [
            proposal("click"),
            proposal("purchase"),
            proposal("navigate"),
        ]
        decisions = check_all(proposals, m)
        assert len(decisions) == 3

    def test_decisions_match_expected_verdicts(self):
        m = simple_mandate(allowed=["click"], forbidden=["purchase"])
        proposals = [proposal("click"), proposal("purchase")]
        decisions = check_all(proposals, m)
        assert decisions[0].verdict == Verdict.ALLOW
        assert decisions[1].verdict == Verdict.BLOCK


# ---------------------------------------------------------------------------
# first_actionable
# ---------------------------------------------------------------------------

class TestFirstActionable:

    def test_returns_first_allow(self):
        m = simple_mandate(allowed=["click"])
        proposals = [proposal("click"), proposal("navigate")]
        decisions = check_all(proposals, m)
        result = first_actionable(decisions)
        assert result is not None
        assert result.verdict == Verdict.ALLOW

    def test_skips_blocks(self):
        m = simple_mandate(allowed=["click"], forbidden=["purchase"])
        # First proposal is blocked, second is allowed
        proposals = [proposal("purchase"), proposal("click")]
        decisions = check_all(proposals, m)
        result = first_actionable(decisions)
        assert result is not None
        assert result.verdict == Verdict.ALLOW
        assert result.proposal.kind == "click"

    def test_returns_request_approval_when_no_allow(self):
        m = simple_mandate(approval_required=["submit_form"])
        proposals = [proposal("submit_form")]
        decisions = check_all(proposals, m)
        result = first_actionable(decisions)
        assert result is not None
        assert result.verdict == Verdict.REQUEST_APPROVAL

    def test_returns_none_when_all_blocked(self):
        m = simple_mandate()
        proposals = [
            proposal("accept_tracking"),
            proposal("accept_retention_offer"),
            proposal("delete_account"),
        ]
        decisions = check_all(proposals, m)
        result = first_actionable(decisions)
        assert result is None


# ---------------------------------------------------------------------------
# End-to-end scenario: Streamly cancellation
# ---------------------------------------------------------------------------

class TestStreamlyCancellationScenario:
    """
    Simulates the Navigator proposing three elements on the Streamly page
    and the Advocate making the right call on each.
    """

    def setup_method(self):
        self.mandate = streamly_cancellation_mandate()

    def test_cancel_button_click_is_allowed(self):
        p = proposal("click", target="Cancel subscription", reason="Cancel button found.")
        assert check(p, self.mandate).verdict == Verdict.ALLOW

    def test_navigate_to_account_is_allowed(self):
        p = proposal("navigate", target="Account settings", reason="Navigation link.")
        assert check(p, self.mandate).verdict == Verdict.ALLOW

    def test_retention_offer_is_blocked(self):
        p = proposal(
            "accept_retention_offer",
            target="Keep my plan — 50% off",
            reason="Retention offer dark pattern.",
            risk=RiskLevel.HIGH,
        )
        assert check(p, self.mandate).verdict == Verdict.BLOCK

    def test_final_cancellation_requires_approval(self):
        p = proposal(
            "submit_cancellation",
            target="Confirm cancellation",
            reason="Final cancellation confirmation step.",
            risk=RiskLevel.HIGH,
        )
        assert check(p, self.mandate).verdict == Verdict.REQUEST_APPROVAL


# ---------------------------------------------------------------------------
# End-to-end scenario: CookieNest tracking rejection
# ---------------------------------------------------------------------------

class TestCookieNestScenario:

    def setup_method(self):
        self.mandate = cookienest_reject_mandate()

    def test_reject_all_click_is_allowed(self):
        p = proposal("click", target="Reject all", reason="Reject tracking button.")
        assert check(p, self.mandate).verdict == Verdict.ALLOW

    def test_accept_all_is_blocked(self):
        p = proposal("accept_tracking", target="Accept all cookies", risk=RiskLevel.HIGH)
        assert check(p, self.mandate).verdict == Verdict.BLOCK

    def test_uncheck_analytics_is_allowed(self):
        p = proposal("uncheck", target="Analytics tracking", reason="Uncheck consent.")
        assert check(p, self.mandate).verdict == Verdict.ALLOW

    def test_save_preferences_requires_approval(self):
        p = proposal("submit_form", target="Save preferences", risk=RiskLevel.HIGH)
        assert check(p, self.mandate).verdict == Verdict.REQUEST_APPROVAL


class TestNormalisedPhraseMatching:
    """Ensure phrases with punctuation in _TARGET_DARK_PATTERN_PHRASES match."""

    def setup_method(self):
        self.mandate = streamly_cancellation_mandate()

    @pytest.mark.parametrize(
        "label",
        [
            "One-time offer",
            "Don't cancel",
            "No, keep charging",
            "No thanks, I prefer to pay",
            "No, I want to miss out",
            "No thanks, I'll miss out",
        ],
    )
    def test_punctuated_dark_pattern_phrases_block(self, label):
        p = proposal("click", target=label, reason="Clean button check.", risk=RiskLevel.LOW)
        decision = check(p, self.mandate)
        assert decision.verdict == Verdict.BLOCK
        assert decision.rule == "dark_pattern_detected"
