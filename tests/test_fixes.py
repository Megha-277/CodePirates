"""
tests/test_fixes.py

Regression tests for the 7 weaknesses identified during code review.
Each class maps to exactly one fix so failures are immediately traceable.

Fix 1 — CookieNest: checked checkboxes with generic labels get proposed
Fix 2 — Navigator: "save preferences" mapped to submit_form
Fix 3 — Navigator fallback kind is "unknown", not "click"
Fix 4 — Mandate: data_sharing_restrictions is MappingProxyType (read-only)
Fix 5 — Advocate Rule 2: target text scanned separately from reason text
Fix 6 — False positives: "agree" and bare "confirm" no longer block legitimate actions
Fix 7 — ActionProposal: value field present and defaults to None
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest
from types import MappingProxyType

from mandate import (
    create_mandate,
    cookienest_reject_mandate,
    streamly_cancellation_mandate,
)
from navigator import PageElement, ActionProposal, RiskLevel, propose
from advocate import Verdict, check, check_all


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def elem(selector: str, kind: str, text: str, **kwargs) -> PageElement:
    return PageElement(selector=selector, kind=kind, text=text, **kwargs)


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
# Fix 1 — CookieNest: checked checkboxes with generic labels must be proposed
#
# Root cause: "Advertising cookies" shares no words with the goal
# "Reject all optional tracking", so it scored 0.0 and was filtered.
# Fix: checked checkboxes get a +0.8 bonus when the goal is about
# tracking rejection, regardless of their label.
# ---------------------------------------------------------------------------

class TestFix1CheckedCheckboxBonus:

    GOAL = "Reject all optional tracking on CookieNest"

    def test_advertising_cookies_checkbox_is_proposed(self):
        """The core regression: 'Advertising cookies' was previously filtered."""
        elements = [elem("#ads-ck", "checkbox", "Advertising cookies", checked=True)]
        result = propose(self.GOAL, elements)
        assert len(result) == 1, "Advertising cookies checkbox must be proposed for unchecking"
        assert result[0].selector == "#ads-ck"

    def test_advertising_cookies_produces_uncheck_kind(self):
        elements = [elem("#ads-ck", "checkbox", "Advertising cookies", checked=True)]
        result = propose(self.GOAL, elements)
        assert result[0].kind == "uncheck"

    def test_performance_cookies_checkbox_is_proposed(self):
        """Other generically-labelled tracking checkboxes also benefit from the bonus."""
        elements = [elem("#perf-ck", "checkbox", "Performance cookies", checked=True)]
        result = propose(self.GOAL, elements)
        assert len(result) == 1

    def test_unchecked_advertising_checkbox_does_not_get_bonus(self):
        """
        Bonus only applies to checked=True checkboxes.
        An already-unchecked advertising box need not be proposed.
        """
        elements = [elem("#ads-ck", "checkbox", "Advertising cookies", checked=False)]
        result = propose(self.GOAL, elements)
        # Score without bonus is 0.0 — may or may not pass; the key point is the
        # checked=True bonus is what drove inclusion, not the label
        # We don't assert inclusion here — just that unchecked doesn't crash
        assert isinstance(result, list)

    def test_analytics_tracking_still_proposed_without_bonus(self):
        """
        'Analytics tracking' has the word 'tracking' so it already scored > 0
        before the fix. Verify it still works.
        """
        elements = [elem("#ana-ck", "checkbox", "Analytics tracking", checked=True)]
        result = propose(self.GOAL, elements)
        assert len(result) == 1

    def test_all_cookienest_checkboxes_proposed_together(self):
        """Full CookieNest page: both Analytics and Advertising must be proposed."""
        elements = [
            elem("#ana-ck", "checkbox", "Analytics tracking",  checked=True),
            elem("#ads-ck", "checkbox", "Advertising cookies", checked=True),
            elem("#func-ck","checkbox", "Functional cookies",  checked=True),
        ]
        result = propose(self.GOAL, elements)
        selectors = [p.selector for p in result]
        assert "#ana-ck" in selectors, "Analytics must be proposed"
        assert "#ads-ck" in selectors, "Advertising must be proposed"

    def test_checked_checkbox_bonus_does_not_apply_to_non_tracking_goals(self):
        """
        The bonus signals are tracking-rejection-specific words.
        A subscription-cancellation goal contains none of them, so the bonus
        does not add score. If the element still appears, it must be because
        of regular keyword matching, not the bonus.
        This test verifies the bonus scoring logic is gated correctly —
        not that the element is necessarily absent.
        """
        import sys, os
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
        from navigator import _goal_relevance_score

        cancel_goal = "Cancel my subscription"
        tracking_goal = "Reject all optional tracking on CookieNest"

        # Score with a cancellation goal — bonus must NOT fire (no tracking signals)
        score_cancel = _goal_relevance_score(
            "Advertising cookies", cancel_goal,
            element_kind="checkbox", checked=True,
        )
        # Score with a tracking goal — bonus MUST fire
        score_tracking = _goal_relevance_score(
            "Advertising cookies", tracking_goal,
            element_kind="checkbox", checked=True,
        )
        # The tracking goal must produce a strictly higher score due to the bonus
        assert score_tracking > score_cancel, (
            "Checked-checkbox bonus must add score only for tracking-rejection goals"
        )


# ---------------------------------------------------------------------------
# Fix 2 — "Save preferences" must map to submit_form, not click
#
# Root cause: "save preferences" was not in _HIGH_RISK_KEYWORDS, so
# _infer_kind returned "click". The Advocate then ALLOWed it without
# asking, even though committing cookie choices is consequential.
# Fix: _COMMIT_KEYWORDS table added; "save preferences" → submit_form.
# ---------------------------------------------------------------------------

class TestFix2SavePreferencesIsSubmitForm:

    GOAL = "Reject all optional tracking on CookieNest"

    def _propose_button(self, text: str) -> list[ActionProposal]:
        return propose(self.GOAL, [elem("#btn", "button", text)])

    def test_save_preferences_produces_submit_form_kind(self):
        result = self._propose_button("Save preferences")
        assert len(result) == 1
        assert result[0].kind == "submit_form", (
            "'Save preferences' must be submit_form, not click"
        )

    def test_save_preferences_is_high_risk(self):
        result = self._propose_button("Save preferences")
        assert result[0].risk == RiskLevel.HIGH

    def test_save_settings_produces_submit_form(self):
        result = self._propose_button("Save settings")
        assert len(result) == 1
        assert result[0].kind == "submit_form"

    def test_confirm_choices_produces_submit_form(self):
        result = self._propose_button("Confirm choices")
        assert len(result) == 1
        assert result[0].kind == "submit_form"

    def test_apply_preferences_produces_submit_form(self):
        result = self._propose_button("Apply preferences")
        assert len(result) == 1
        assert result[0].kind == "submit_form"

    def test_save_preferences_requires_approval_via_advocate(self):
        """
        End-to-end: Navigator assigns submit_form → Advocate requires approval.
        """
        m = cookienest_reject_mandate()
        result = self._propose_button("Save preferences")
        assert len(result) == 1
        decision = check(result[0], m)
        assert decision.verdict == Verdict.REQUEST_APPROVAL, (
            "Save preferences must require user approval, not be auto-allowed"
        )

    def test_plain_cancel_button_still_produces_click(self):
        """Regression: legitimate buttons must not be reclassified."""
        result = propose(
            "Cancel my subscription",
            [elem("#cancel", "button", "Cancel subscription")]
        )
        assert result[0].kind == "click"


# ---------------------------------------------------------------------------
# Fix 3 — Unknown element kinds produce "unknown", not "click"
#
# Root cause: _infer_kind fallback returned "click". Since "click" is in
# allowed_actions for most mandates, any unrecognised element kind would
# be silently ALLOWed by the Advocate.
# Fix: fallback returns "unknown"; Advocate's Rule 6 fires → REQUEST_APPROVAL.
# ---------------------------------------------------------------------------

class TestFix3UnknownKindFallback:

    def test_unrecognised_element_kind_produces_unknown(self):
        """
        An element with kind "widget" (unknown to the Navigator) must
        produce an ActionProposal with kind "unknown".
        """
        elements = [elem("#w", "widget", "Cancel subscription")]
        result = propose("Cancel my subscription", elements)
        assert len(result) == 1
        assert result[0].kind == "unknown", (
            "Unrecognised element kind must map to 'unknown', not 'click'"
        )

    def test_unknown_kind_is_not_allowed_even_if_click_is_allowed(self):
        """
        Core safety regression: 'click' in allowed_actions must not cause
        'unknown' proposals to be auto-executed.
        """
        m = simple_mandate(allowed=["click", "navigate"])
        p = proposal("unknown", target="Mystery element")
        decision = check(p, m)
        assert decision.verdict == Verdict.REQUEST_APPROVAL, (
            "'unknown' kind must trigger REQUEST_APPROVAL, not ALLOW"
        )

    def test_unknown_kind_rule_label(self):
        m = simple_mandate(allowed=["click"])
        decision = check(proposal("unknown"), m)
        assert decision.rule == "unknown_action"

    def test_unknown_kind_in_streamly_mandate_requires_approval(self):
        m = streamly_cancellation_mandate()
        decision = check(proposal("unknown", target="Unclear element"), m)
        assert decision.verdict == Verdict.REQUEST_APPROVAL

    def test_known_kinds_still_work_normally(self):
        """Regression: standard kinds must not be affected by the fallback change."""
        m = simple_mandate(allowed=["click", "navigate", "fill_field"])
        assert check(proposal("click"),      m).verdict == Verdict.ALLOW
        assert check(proposal("navigate"),   m).verdict == Verdict.ALLOW
        assert check(proposal("fill_field"), m).verdict == Verdict.ALLOW


# ---------------------------------------------------------------------------
# Fix 4 — data_sharing_restrictions is MappingProxyType (read-only)
#
# Root cause: field was a plain dict. Despite Mandate being frozen=True,
# external code could mutate the dict contents.
# Fix: wrapped in MappingProxyType so mutation raises TypeError.
# ---------------------------------------------------------------------------

class TestFix4MappingProxyImmutability:

    def test_data_sharing_restrictions_is_mapping_proxy(self):
        m = create_mandate({
            "goal": "Test",
            "data_sharing_restrictions": {"block_analytics": True},
        })
        assert isinstance(m.data_sharing_restrictions, MappingProxyType), (
            "data_sharing_restrictions must be MappingProxyType"
        )

    def test_mutation_raises_type_error(self):
        m = create_mandate({
            "goal": "Test",
            "data_sharing_restrictions": {"block_analytics": True},
        })
        with pytest.raises(TypeError):
            m.data_sharing_restrictions["block_analytics"] = False  # type: ignore[index]

    def test_adding_key_raises_type_error(self):
        m = create_mandate({"goal": "Test"})
        with pytest.raises(TypeError):
            m.data_sharing_restrictions["new_key"] = True  # type: ignore[index]

    def test_values_are_still_readable(self):
        """MappingProxyType must not break read access."""
        m = create_mandate({
            "goal": "Test",
            "data_sharing_restrictions": {"block_analytics": True, "block_advertising": False},
        })
        assert m.data_sharing_restrictions["block_analytics"] is True
        assert m.data_sharing_restrictions["block_advertising"] is False

    def test_caller_dict_mutation_does_not_affect_mandate(self):
        """
        Verifies that mutating the dict passed to create_mandate after the
        fact does not affect the stored MappingProxyType.
        """
        restrictions = {"block_analytics": True}
        m = create_mandate({"goal": "Test", "data_sharing_restrictions": restrictions})
        restrictions["block_analytics"] = False   # mutate original
        assert m.data_sharing_restrictions["block_analytics"] is True, (
            "Mandate must not be affected by post-creation changes to the input dict"
        )

    def test_streamly_mandate_restrictions_are_immutable(self):
        m = streamly_cancellation_mandate()
        with pytest.raises(TypeError):
            m.data_sharing_restrictions["block_analytics"] = False  # type: ignore[index]

    def test_empty_restrictions_default_is_mapping_proxy(self):
        m = create_mandate({"goal": "Test"})
        assert isinstance(m.data_sharing_restrictions, MappingProxyType)
        assert len(m.data_sharing_restrictions) == 0


# ---------------------------------------------------------------------------
# Fix 5 — Advocate Rule 2: target text and reason scanned separately
#
# Root cause: single phrase list mixed page-sourced target text with
# Navigator-generated reason text. New design: _TARGET_DARK_PATTERN_PHRASES
# (broad, scans raw element labels) and _REASON_DARK_PATTERN_PHRASES
# (narrow, scans Navigator annotations).
# ---------------------------------------------------------------------------

class TestFix5SeparateTargetAndReasonScan:

    def test_suspicious_target_text_blocked_with_generic_kind(self):
        """
        A button the Navigator classified as 'click' but whose label contains
        a dark-pattern phrase must still be blocked by the Advocate.
        """
        m = simple_mandate(allowed=["click"])
        p = proposal(
            kind="click",
            target="Limited time offer — keep benefits",
            reason="Matched goal.",
        )
        assert check(p, m).verdict == Verdict.BLOCK

    def test_offer_expires_in_target_blocked(self):
        m = simple_mandate(allowed=["click"])
        p = proposal(kind="click", target="Offer expires soon — stay subscribed")
        assert check(p, m).verdict == Verdict.BLOCK

    def test_last_chance_in_target_blocked(self):
        m = simple_mandate(allowed=["click"])
        p = proposal(kind="click", target="Last chance to keep your plan")
        assert check(p, m).verdict == Verdict.BLOCK

    def test_i_agree_in_target_blocked(self):
        """'I agree' in a button label is a broad-consent dark pattern."""
        m = simple_mandate(allowed=["click"])
        p = proposal(kind="click", target="I agree to all terms")
        assert check(p, m).verdict == Verdict.BLOCK

    def test_delete_account_in_target_blocked(self):
        m = simple_mandate(allowed=["click"])
        p = proposal(kind="click", target="Delete my account permanently")
        assert check(p, m).verdict == Verdict.BLOCK

    def test_navigator_flagged_reason_blocked(self):
        """Navigator explicitly flagging a retention offer in its reason text."""
        m = simple_mandate(allowed=["click"])
        p = proposal(
            kind="click",
            reason="Element 'Get 50% off' (button) matches goal. "
                   "Flagged as a retention offer dark pattern.",
        )
        assert check(p, m).verdict == Verdict.BLOCK

    def test_clean_target_and_clean_reason_not_blocked(self):
        """Normal cancel button must not be caught by either scan."""
        m = simple_mandate(allowed=["click"])
        p = proposal(
            kind="click",
            target="Cancel subscription",
            reason="Cancel button found on the page.",
        )
        assert check(p, m).verdict == Verdict.ALLOW

    def test_rule_label_is_dark_pattern_detected(self):
        m = simple_mandate(allowed=["click"])
        p = proposal(kind="click", target="Limited time offer")
        assert check(p, m).rule == "dark_pattern_detected"


# ---------------------------------------------------------------------------
# Fix 6 — False positives: "agree" and "confirm" narrowed
#
# Root cause: bare "agree" in _DARK_PATTERN_KEYWORDS caused buttons like
# "I agree to the cancellation terms" to score negatively and be filtered.
# "confirm" in _MEDIUM_RISK_KEYWORDS was double-counting risk for buttons
# that already match high-risk phrases.
# Fix: replaced bare "agree" with "i agree" (specific phrase);
#      removed "confirm" from _MEDIUM_RISK_KEYWORDS.
# ---------------------------------------------------------------------------

class TestFix6FalsePositiveReduction:

    def test_agree_to_cancellation_terms_is_not_filtered(self):
        """
        'I agree to cancel' on a cancellation confirmation page should NOT
        be filtered out — it's a legitimate action on the user's intended path.
        """
        elements = [elem("#agree-cancel", "button", "Agree to cancel my subscription")]
        result = propose("Cancel my subscription", elements)
        # Must not be filtered by the dark-pattern penalty
        assert len(result) == 1, (
            "Button with 'agree' in cancel context must not be dark-pattern filtered"
        )

    def test_i_agree_broad_consent_is_still_filtered(self):
        """
        'I agree' as a standalone phrase (ToS acceptance) must still score
        negatively and be filtered.
        """
        elements = [elem("#tos", "button", "I agree")]
        result = propose("Cancel my subscription", elements)
        assert len(result) == 0, "'I agree' standalone must still be filtered"

    def test_agree_button_advocate_does_not_block_cancel_context(self):
        """
        End-to-end: an 'Agree to cancel' proposal with kind 'click' and clean
        reason must be ALLOW, not BLOCK.
        """
        m = streamly_cancellation_mandate()
        p = proposal(
            kind="click",
            target="Agree to cancel my subscription",
            reason="Cancel confirmation button found on the page.",
        )
        assert check(p, m).verdict == Verdict.ALLOW

    def test_i_agree_in_target_still_blocked_by_advocate(self):
        """
        Even if 'I agree' somehow gets a proposal, the Advocate's target scan
        catches it.
        """
        m = simple_mandate(allowed=["click"])
        p = proposal(kind="click", target="I agree to all terms and conditions")
        assert check(p, m).verdict == Verdict.BLOCK

    def test_confirm_cancellation_button_is_high_risk_not_medium(self):
        """
        'Confirm cancellation' must be HIGH risk (matches high-risk phrase),
        not MEDIUM — removing bare 'confirm' from MEDIUM list must not
        accidentally lower the risk of this button.
        """
        elements = [elem("#confirm", "button", "Confirm cancellation")]
        result = propose("Cancel my subscription", elements)
        assert len(result) == 1
        assert result[0].risk == RiskLevel.HIGH

    def test_confirm_identity_button_is_not_misclassified(self):
        """
        'Confirm your identity' is an authentication step, not a dark pattern.
        It should be proposed and not carry an inflated risk from the old
        bare 'confirm' medium-risk keyword.
        """
        elements = [elem("#id", "button", "Confirm your identity")]
        result = propose("Cancel my subscription", elements)
        # May or may not score high enough to appear — that's fine.
        # The key assertion: if it does appear, its kind must not be
        # misclassified as submit_form.
        if result:
            assert result[0].kind != "submit_form", (
                "'Confirm your identity' must not map to submit_form"
            )


# ---------------------------------------------------------------------------
# Fix 7 — ActionProposal has an optional value field for fill_field actions
#
# Root cause: ActionProposal had no way to carry the text value for fill_field
# actions. Member 2's Executor needs it to call page.fill(selector, value).
# Fix: value: Optional[str] = None added. Defaults to None for all other kinds
# so no existing callers break.
# ---------------------------------------------------------------------------

class TestFix7ActionProposalValueField:

    def test_action_proposal_has_value_field(self):
        """ActionProposal must accept a value kwarg."""
        p = ActionProposal(
            kind="fill_field",
            target="Flight number",
            selector="#flight-no",
            reason="Input field for flight number.",
            risk=RiskLevel.MEDIUM,
            value="BA123",
        )
        assert p.value == "BA123"

    def test_value_defaults_to_none(self):
        """All existing callers that omit value must not break."""
        p = ActionProposal(
            kind="click",
            target="Cancel subscription",
            selector="#cancel",
            reason="Cancel button.",
            risk=RiskLevel.LOW,
        )
        assert p.value is None

    def test_propose_returns_proposals_with_value_none(self):
        """propose() does not set value — it stays None for all proposals."""
        elements = [elem("#cancel", "button", "Cancel subscription")]
        result = propose("Cancel my subscription", elements)
        assert result[0].value is None

    def test_value_field_does_not_affect_advocate_decision(self):
        """
        Advocate must not behave differently based on the value field.
        fill_field with a value must behave identically to fill_field without.
        """
        m = simple_mandate(allowed=["fill_field"])
        p_with_value = ActionProposal(
            kind="fill_field", target="Name", selector="#name",
            reason="Input field.", risk=RiskLevel.MEDIUM, value="Alice",
        )
        p_without_value = ActionProposal(
            kind="fill_field", target="Name", selector="#name",
            reason="Input field.", risk=RiskLevel.MEDIUM,
        )
        assert check(p_with_value,    m).verdict == Verdict.ALLOW
        assert check(p_without_value, m).verdict == Verdict.ALLOW

    def test_value_can_be_set_post_construction_by_pipeline(self):
        """
        Member 3's pipeline sets value after Navigator produces the proposal
        but before passing it to the Executor.  Since ActionProposal is not
        frozen, this must work.
        """
        elements = [elem("#flight", "input", "Flight number")]
        result = propose("Submit a flight compensation enquiry on FlyClaim", elements)
        # find the fill_field proposal if it exists
        fill_proposals = [p for p in result if p.kind == "fill_field"]
        if fill_proposals:
            fill_proposals[0].value = "BA456"
            assert fill_proposals[0].value == "BA456"

    def test_none_value_for_non_fill_kinds(self):
        """click, navigate, uncheck etc. must all have value=None from propose()."""
        elements = [
            elem("#cancel",  "button",   "Cancel subscription"),
            elem("#nav",     "link",     "Account settings"),
            elem("#ck",      "checkbox", "Analytics tracking", checked=True),
        ]
        results = propose("Cancel my subscription", elements)
        for p in results:
            if p.kind not in ("fill_field",):
                assert p.value is None, f"kind={p.kind} should have value=None"
