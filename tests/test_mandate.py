"""
tests/test_mandate.py

Unit tests for mandate.py.

Covers:
- create_mandate() happy path
- Immutability (frozen dataclass)
- Missing / empty goal raises ValueError
- Default field values
- Three demo mandate factories
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest
from mandate import (
    Mandate,
    create_mandate,
    streamly_cancellation_mandate,
    cookienest_reject_mandate,
    flyclaim_enquiry_mandate,
)


# ---------------------------------------------------------------------------
# create_mandate — happy path
# ---------------------------------------------------------------------------

class TestCreateMandate:

    def test_goal_is_stored(self):
        m = create_mandate({"goal": "Cancel subscription"})
        assert m.goal == "Cancel subscription"

    def test_allowed_actions_converted_to_frozenset(self):
        m = create_mandate({
            "goal": "Test",
            "allowed_actions": ["click", "navigate"],
        })
        assert isinstance(m.allowed_actions, frozenset)
        assert "click" in m.allowed_actions
        assert "navigate" in m.allowed_actions

    def test_forbidden_actions_stored(self):
        m = create_mandate({
            "goal": "Test",
            "forbidden_actions": ["accept_tracking", "delete_account"],
        })
        assert "accept_tracking" in m.forbidden_actions
        assert "delete_account" in m.forbidden_actions

    def test_approval_required_actions_stored(self):
        m = create_mandate({
            "goal": "Test",
            "approval_required_actions": ["submit_cancellation"],
        })
        assert "submit_cancellation" in m.approval_required_actions

    def test_data_sharing_restrictions_stored(self):
        m = create_mandate({
            "goal": "Test",
            "data_sharing_restrictions": {"block_analytics": True},
        })
        assert m.data_sharing_restrictions["block_analytics"] is True

    def test_goal_is_stripped(self):
        m = create_mandate({"goal": "  Cancel  "})
        assert m.goal == "Cancel"

    def test_missing_optional_fields_default_to_empty(self):
        m = create_mandate({"goal": "Minimal mandate"})
        assert m.allowed_actions == frozenset()
        assert m.forbidden_actions == frozenset()
        assert m.approval_required_actions == frozenset()
        assert m.data_sharing_restrictions == {}

    def test_mandate_is_a_mandate_instance(self):
        m = create_mandate({"goal": "Test"})
        assert isinstance(m, Mandate)


# ---------------------------------------------------------------------------
# create_mandate — validation
# ---------------------------------------------------------------------------

class TestCreateMandateValidation:

    def test_missing_goal_raises_value_error(self):
        with pytest.raises(ValueError, match="goal"):
            create_mandate({})

    def test_empty_string_goal_raises_value_error(self):
        with pytest.raises(ValueError, match="goal"):
            create_mandate({"goal": ""})

    def test_whitespace_only_goal_raises_value_error(self):
        with pytest.raises(ValueError, match="goal"):
            create_mandate({"goal": "   "})


# ---------------------------------------------------------------------------
# Immutability
# ---------------------------------------------------------------------------

class TestMandateImmutability:

    def test_mandate_is_frozen(self):
        m = create_mandate({"goal": "Test"})
        with pytest.raises((AttributeError, TypeError)):
            m.goal = "Changed"  # type: ignore[misc]

    def test_allowed_actions_is_frozenset(self):
        m = create_mandate({"goal": "Test", "allowed_actions": ["click"]})
        with pytest.raises(AttributeError):
            m.allowed_actions.add("navigate")  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Demo mandate factories
# ---------------------------------------------------------------------------

class TestDemoMandates:

    def test_streamly_mandate_goal(self):
        m = streamly_cancellation_mandate()
        assert "streamly" in m.goal.lower() or "cancel" in m.goal.lower()

    def test_streamly_mandate_forbids_retention_offer(self):
        m = streamly_cancellation_mandate()
        assert "accept_retention_offer" in m.forbidden_actions

    def test_streamly_mandate_forbids_tracking(self):
        m = streamly_cancellation_mandate()
        assert "accept_tracking" in m.forbidden_actions

    def test_streamly_mandate_requires_approval_for_cancellation(self):
        m = streamly_cancellation_mandate()
        assert "submit_cancellation" in m.approval_required_actions

    def test_cookienest_mandate_forbids_accept_all(self):
        m = cookienest_reject_mandate()
        assert "accept_tracking" in m.forbidden_actions
        assert "accept_all_cookies" in m.forbidden_actions

    def test_cookienest_mandate_requires_approval_for_submit(self):
        m = cookienest_reject_mandate()
        assert "submit_form" in m.approval_required_actions

    def test_flyclaim_mandate_allows_fill_field(self):
        m = flyclaim_enquiry_mandate()
        assert "fill_field" in m.allowed_actions

    def test_flyclaim_mandate_requires_submit_approval(self):
        m = flyclaim_enquiry_mandate()
        assert "submit_form" in m.approval_required_actions

    def test_create_mandate_handles_none_optional_fields(self):
        m = create_mandate({
            "goal": "Cancel plan",
            "allowed_actions": None,
            "forbidden_actions": None,
            "approval_required_actions": None,
            "data_sharing_restrictions": None,
        })
        assert m.goal == "Cancel plan"
        assert m.allowed_actions == frozenset()
        assert m.forbidden_actions == frozenset()
        assert m.approval_required_actions == frozenset()
        assert dict(m.data_sharing_restrictions) == {}

    def test_create_mandate_rejects_non_string_goal(self):
        with pytest.raises(ValueError):
            create_mandate({"goal": 123})
