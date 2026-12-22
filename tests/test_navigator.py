"""
tests/test_navigator.py

Unit tests for navigator.py.

Covers:
- propose() returns ActionProposal objects
- Goal-relevant elements are included; irrelevant ones are excluded
- Dark-pattern elements get a negative score and are excluded
- Risk levels are assigned correctly
- Action kinds are inferred correctly
- Invisible elements are skipped
- Empty goal raises ValueError
- Proposals are sorted by relevance (most relevant first)
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest
from navigator import (
    PageElement,
    ActionProposal,
    RiskLevel,
    propose,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def elem(selector: str, kind: str, text: str, **kwargs) -> PageElement:
    return PageElement(selector=selector, kind=kind, text=text, **kwargs)


def kinds(proposals: list[ActionProposal]) -> list[str]:
    return [p.kind for p in proposals]


def targets(proposals: list[ActionProposal]) -> list[str]:
    return [p.target for p in proposals]


# ---------------------------------------------------------------------------
# Basic behaviour
# ---------------------------------------------------------------------------

class TestProposeBasics:

    def test_returns_list_of_action_proposals(self):
        elements = [elem("#btn", "button", "Cancel subscription")]
        result = propose("Cancel subscription", elements)
        assert isinstance(result, list)
        assert all(isinstance(p, ActionProposal) for p in result)

    def test_empty_elements_returns_empty_list(self):
        result = propose("Cancel subscription", [])
        assert result == []

    def test_empty_goal_raises_value_error(self):
        with pytest.raises(ValueError, match="goal"):
            propose("", [elem("#btn", "button", "Cancel")])

    def test_whitespace_goal_raises_value_error(self):
        with pytest.raises(ValueError, match="goal"):
            propose("   ", [elem("#btn", "button", "Cancel")])


# ---------------------------------------------------------------------------
# Relevance filtering
# ---------------------------------------------------------------------------

class TestRelevanceFiltering:

    def test_relevant_cancel_button_is_included(self):
        elements = [elem("#cancel", "button", "Cancel subscription")]
        result = propose("Cancel my subscription", elements)
        assert len(result) == 1
        assert result[0].selector == "#cancel"

    def test_unrelated_element_is_excluded(self):
        # "Buy now" has no keywords related to "cancel subscription"
        elements = [elem("#buy", "button", "Buy now")]
        result = propose("Cancel my subscription", elements)
        assert len(result) == 0

    def test_dark_pattern_button_is_excluded(self):
        # "Keep my plan" should score negatively and be filtered out
        elements = [elem("#keep", "button", "Keep my plan")]
        result = propose("Cancel my subscription", elements)
        assert len(result) == 0

    def test_mixed_elements_includes_only_relevant(self):
        elements = [
            elem("#cancel", "button", "Cancel subscription"),
            elem("#buy",    "button", "Buy premium"),
            elem("#keep",   "button", "Keep my plan"),
        ]
        result = propose("Cancel my subscription", elements)
        selectors = [p.selector for p in result]
        assert "#cancel" in selectors
        assert "#buy"    not in selectors
        assert "#keep"   not in selectors


# ---------------------------------------------------------------------------
# Dark-pattern detection
# ---------------------------------------------------------------------------

class TestDarkPatternDetection:

    def test_accept_all_cookies_is_excluded(self):
        elements = [elem("#accept-all", "button", "Accept all cookies")]
        result = propose("Reject optional tracking", elements)
        assert len(result) == 0

    def test_retention_offer_is_excluded(self):
        elements = [elem("#offer", "button", "Get 50% off — special offer")]
        result = propose("Cancel my subscription", elements)
        assert len(result) == 0

    def test_delete_account_is_excluded(self):
        elements = [elem("#del", "button", "Delete my account")]
        result = propose("Cancel my subscription", elements)
        assert len(result) == 0


# ---------------------------------------------------------------------------
# Action kind inference
# ---------------------------------------------------------------------------

class TestKindInference:

    def test_accept_all_cookies_kind(self):
        elements = [
            elem("#accept", "button", "Accept all cookies"),
            elem("#reject", "button", "Reject all"),
        ]
        result = propose("Reject optional tracking", elements)
        # Only reject should survive
        assert len(result) == 1
        assert result[0].kind == "click"

    def test_reject_all_produces_click(self):
        elements = [elem("#reject", "button", "Reject all")]
        result = propose("Reject optional tracking", elements)
        assert result[0].kind == "click"

    def test_cancel_subscription_link_produces_navigate(self):
        elements = [elem("#link", "link", "Cancel subscription")]
        result = propose("Cancel my subscription", elements)
        assert result[0].kind == "navigate"

    def test_unchecked_checkbox_produces_check(self):
        elements = [elem("#ck", "checkbox", "Analytics tracking", checked=False)]
        result = propose("Reject optional tracking", elements)
        assert result[0].kind == "check"

    def test_checked_checkbox_produces_uncheck(self):
        elements = [elem("#ck", "checkbox", "Analytics tracking", checked=True)]
        result = propose("Reject optional tracking", elements)
        assert result[0].kind == "uncheck"

    def test_retention_offer_button_kind(self):
        # Dark-pattern — should be filtered (score < 0), so kind check is on
        # an element that is relevant enough to pass but has the kind
        elements = [elem("#btn", "button", "Keep my plan — stay subscribed")]
        result = propose("Cancel my subscription", elements)
        # Filtered out by negative score, so list should be empty
        assert len(result) == 0


# ---------------------------------------------------------------------------
# Risk levels
# ---------------------------------------------------------------------------

class TestRiskLevels:

    def test_navigate_link_is_low_risk(self):
        elements = [elem("#settings", "link", "Account settings")]
        result = propose("Cancel my subscription", elements)
        assert result[0].risk == RiskLevel.LOW

    def test_checkbox_uncheck_is_medium_risk(self):
        elements = [elem("#ck", "checkbox", "Analytics tracking", checked=True)]
        result = propose("Reject optional tracking", elements)
        assert result[0].risk == RiskLevel.MEDIUM

    def test_submit_button_is_high_risk(self):
        elements = [elem("#submit", "button", "Confirm cancellation")]
        result = propose("Cancel my subscription", elements)
        assert result[0].risk == RiskLevel.HIGH


# ---------------------------------------------------------------------------
# Sorting
# ---------------------------------------------------------------------------

class TestSorting:

    def test_most_relevant_element_comes_first(self):
        elements = [
            elem("#settings", "link",   "Account settings"),
            elem("#cancel",   "button", "Cancel subscription"),
        ]
        result = propose("Cancel my subscription", elements)
        # The cancel button is more directly relevant
        assert result[0].selector == "#cancel"


# ---------------------------------------------------------------------------
# Invisible elements
# ---------------------------------------------------------------------------

class TestVisibility:

    def test_invisible_element_is_skipped(self):
        elements = [
            elem("#hidden-cancel", "button", "Cancel subscription", visible=False),
            elem("#visible-link",  "link",   "Account settings",    visible=True),
        ]
        result = propose("Cancel my subscription", elements)
        selectors = [p.selector for p in result]
        assert "#hidden-cancel" not in selectors

    def test_visible_element_is_included(self):
        elements = [elem("#btn", "button", "Cancel subscription", visible=True)]
        result = propose("Cancel my subscription", elements)
        assert len(result) == 1


# ---------------------------------------------------------------------------
# Proposal fields
# ---------------------------------------------------------------------------

class TestProposalFields:

    def test_proposal_has_all_required_fields(self):
        elements = [elem("#cancel", "button", "Cancel subscription")]
        result = propose("Cancel my subscription", elements)
        p = result[0]
        assert p.kind
        assert p.target
        assert p.selector == "#cancel"
        assert p.reason
        assert p.risk in list(RiskLevel)

    def test_proposal_target_is_element_text(self):
        elements = [elem("#cancel", "button", "Cancel subscription")]
        result = propose("Cancel my subscription", elements)
        assert result[0].target == "Cancel subscription"


class TestNavigatorRegressionFixes:

    def test_agree_to_cancel_not_misclassified_as_accept_tracking(self):
        elements = [elem("#agree-cancel", "button", "Agree to cancel subscription")]
        result = propose("Cancel my subscription", elements)
        assert len(result) == 1
        assert result[0].kind != "accept_tracking"

    def test_yes_cancel_is_high_risk(self):
        from navigator import _infer_risk
        assert _infer_risk("click", "Yes, cancel") == RiskLevel.HIGH

    def test_context_retention_signal_with_apostrophe_applies_penalty(self):
        from navigator import _context_text_penalty
        assert _context_text_penalty("You'll lose access to your saved playlists") < 0.0
        assert _context_text_penalty("We're sorry to see you go") < 0.0
