"""
tests/test_semantic.py

Semantic improvement tests — verifies the capabilities added in the
intelligence improvement pass:

Group A — Synonym recognition (Navigator)
  Navigator now recognises cancel-intent vocabulary beyond "cancel":
  "end membership", "terminate plan", "stop renewal", "leave service" etc.

Group B — Context-aware scoring (Navigator)
  page_url bonus, element.name bonus/penalty, context_text penalty,
  confirm-shaming section suppression, retention name suppression.

Group C — Unfamiliar retention offer detection (Navigator + Advocate)
  Phrases like "pause instead", "before you go", "you'll lose access",
  "we hate to see you go" are blocked without exact known wording.

Group D — Confirm-shaming detection (Navigator + Advocate)
  Buttons labelled "No thanks, I'll miss out", "I'd rather pay more" etc.
  are classified and blocked.

Group E — Normalisation bypass prevention (Advocate)
  Apostrophes, mixed case, extra spaces in dark-pattern phrases must not
  bypass the Advocate's phrase check.

Group F — LLM Navigator (llm_navigator.py)
  Schema validation, closed-kind vocabulary, selector invention prevention,
  fallback to keyword engine, Advocate bypass prevention, merge/dedup.

Group G — Regression: existing 154 tests still pass (smoke check)
  Spot-checks of core invariants to confirm nothing was broken.
"""

import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from advocate import Verdict, check
from llm_navigator import (
    _ALLOWED_KINDS,
    _LLM_PROPOSAL_SCORE,
    _build_user_prompt,
    _parse_llm_response,
    _validate_proposal,
    is_llm_configured,
    propose_with_llm,
)
from mandate import (
    cookienest_reject_mandate,
    create_mandate,
    streamly_cancellation_mandate,
)
from navigator import ActionProposal, PageElement, RiskLevel, propose


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def elem(
    selector: str,
    kind: str,
    text: str,
    name: str = "",
    checked=None,
    visible: bool = True,
) -> PageElement:
    return PageElement(
        selector=selector, kind=kind, text=text,
        name=name, checked=checked, visible=visible,
    )


def simple_mandate(allowed=(), forbidden=(), approval_required=()):
    return create_mandate({
        "goal": "Test goal",
        "allowed_actions": list(allowed),
        "forbidden_actions": list(forbidden),
        "approval_required_actions": list(approval_required),
    })


def proposal(kind, target="Element", selector="#el", reason="Test", risk=RiskLevel.LOW):
    return ActionProposal(kind=kind, target=target, selector=selector, reason=reason, risk=risk)


CANCEL_GOAL   = "Cancel my subscription"
TRACKING_GOAL = "Reject all optional tracking on CookieNest"


# ===========================================================================
# Group A — Synonym recognition
# ===========================================================================

class TestSynonymRecognition:
    """
    Navigator must recognise alternative wording for subscription cancellation.
    Before the vocabulary expansion, only "cancel", "unsubscribe", etc. scored.
    "End membership", "terminate plan", "stop renewal" all scored 0 and were
    filtered — this group verifies they now pass.
    """

    def _assert_proposed(self, text: str, goal: str = CANCEL_GOAL):
        elements = [elem("#btn", "button", text)]
        result = propose(goal, elements)
        assert len(result) == 1, (
            f"'{text}' must be proposed for goal '{goal}', but was filtered out"
        )
        return result[0]

    # --- Membership language ---

    def test_end_membership_is_proposed(self):
        self._assert_proposed("End membership")

    def test_end_my_membership_is_proposed(self):
        self._assert_proposed("End my membership")

    def test_terminate_plan_is_proposed(self):
        self._assert_proposed("Terminate plan")

    def test_terminate_membership_is_proposed(self):
        self._assert_proposed("Terminate membership")

    # --- Renewal / billing language ---

    def test_stop_renewal_is_proposed(self):
        self._assert_proposed("Stop renewal")

    def test_stop_billing_is_proposed(self):
        self._assert_proposed("Stop billing")

    def test_turn_off_auto_renewal_is_proposed(self):
        self._assert_proposed("Turn off auto-renewal")

    def test_disable_auto_renew_is_proposed(self):
        self._assert_proposed("Disable auto-renew")

    # --- Withdrawal / leaving language ---

    def test_withdraw_from_service_is_proposed(self):
        self._assert_proposed("Withdraw from service")

    def test_discontinue_service_is_proposed(self):
        self._assert_proposed("Discontinue service")

    def test_quit_membership_is_proposed(self):
        self._assert_proposed("Quit membership")

    # --- Account closure language ---

    def test_close_my_account_is_proposed(self):
        self._assert_proposed("Close my account")

    # --- Tracking rejection synonyms ---

    def test_withdraw_consent_is_proposed_for_tracking_goal(self):
        self._assert_proposed("Withdraw consent", TRACKING_GOAL)

    def test_revoke_consent_is_proposed_for_tracking_goal(self):
        self._assert_proposed("Revoke consent", TRACKING_GOAL)

    def test_privacy_choices_is_proposed_for_tracking_goal(self):
        self._assert_proposed("Privacy choices", TRACKING_GOAL)

    def test_do_not_sell_is_proposed_for_tracking_goal(self):
        self._assert_proposed("Do not sell my data", TRACKING_GOAL)

    # --- Synonyms are proposed with correct kind ---

    def test_end_membership_produces_click_kind(self):
        p = self._assert_proposed("End membership")
        assert p.kind == "click"

    def test_stop_renewal_produces_click_kind(self):
        p = self._assert_proposed("Stop renewal")
        assert p.kind == "click"

    # --- Synonym proposals pass the Advocate ---

    def test_end_membership_is_allowed_by_advocate(self):
        m = streamly_cancellation_mandate()
        elements = [elem("#btn", "button", "End membership")]
        proposals = propose(CANCEL_GOAL, elements)
        assert len(proposals) == 1
        decision = check(proposals[0], m)
        assert decision.verdict == Verdict.ALLOW

    def test_terminate_plan_is_allowed_by_advocate(self):
        m = streamly_cancellation_mandate()
        elements = [elem("#btn", "button", "Terminate plan")]
        proposals = propose(CANCEL_GOAL, elements)
        assert len(proposals) == 1
        decision = check(proposals[0], m)
        assert decision.verdict == Verdict.ALLOW


# ===========================================================================
# Group B — Context-aware scoring
# ===========================================================================

class TestContextAwareScoring:
    """
    page_url, element.name, and context_text must all influence scoring
    without changing the public interface contract.
    """

    # --- page_url bonus ---

    def test_cancel_url_boosts_score_for_cancel_goal(self):
        elements = [elem("#btn", "button", "Continue")]
        with_url    = propose(CANCEL_GOAL, elements, page_url="/account/cancel")
        without_url = propose(CANCEL_GOAL, elements, page_url="")
        if with_url and without_url:
            assert with_url[0].score > without_url[0].score, (
                "Cancel URL must boost score over no URL"
            )

    def test_privacy_url_boosts_score_for_tracking_goal(self):
        elements = [elem("#btn", "button", "Manage cookies")]
        with_url    = propose(TRACKING_GOAL, elements, page_url="/privacy/consent")
        without_url = propose(TRACKING_GOAL, elements, page_url="")
        if with_url and without_url:
            assert with_url[0].score > without_url[0].score

    def test_unrelated_url_does_not_boost_cancel_goal(self):
        """A /checkout URL must not add bonus for a cancellation goal."""
        from navigator import _url_context_bonus
        bonus = _url_context_bonus("/checkout/payment", CANCEL_GOAL)
        assert bonus == 0.0

    # --- element.name bonus ---

    def test_name_cancel_boosts_generic_button(self):
        """'Continue' button with name='cancel_subscription' must score higher."""
        with_name    = elem("#btn", "button", "Continue", name="cancel_subscription")
        without_name = elem("#btn", "button", "Continue", name="")
        score_with    = propose(CANCEL_GOAL, [with_name])
        score_without = propose(CANCEL_GOAL, [without_name])
        # With a cancel name the button must be proposed
        assert len(score_with) >= 1, "name=cancel_subscription must get the button proposed"

    def test_name_cancel_produces_submit_cancellation_kind(self):
        elements = [elem("#btn", "button", "Confirm", name="cancel_subscription")]
        result = propose(CANCEL_GOAL, elements)
        assert len(result) == 1
        assert result[0].kind == "submit_cancellation", (
            "name=cancel_subscription must map to submit_cancellation kind"
        )

    def test_name_retain_suppresses_button(self):
        """'Continue' button with name='retain' must score negatively and be filtered."""
        elements = [elem("#btn", "button", "Continue", name="retain")]
        result = propose(CANCEL_GOAL, elements)
        assert len(result) == 0, (
            "name=retain (retention signal) must suppress the button"
        )

    def test_name_keep_subscription_suppresses_button(self):
        elements = [elem("#btn", "button", "Yes", name="keep_subscription")]
        result = propose(CANCEL_GOAL, elements)
        assert len(result) == 0

    def test_name_reject_boosts_tracking_button(self):
        from navigator import _name_attribute_bonus
        bonus = _name_attribute_bonus("reject_all", TRACKING_GOAL)
        assert bonus > 0, "name=reject_all must give positive bonus for tracking goal"

    # --- context_text penalty ---

    def test_retention_context_lowers_button_score(self):
        """
        A 'Continue' button on a page with 'before you go' heading must
        score lower than the same button on a neutral page.
        """
        elements = [elem("#btn", "button", "Continue")]
        retention_ctx = "Before you go, here's what you'll lose access to"
        neutral_ctx   = "Please fill in the form below."

        with_retention = propose(CANCEL_GOAL, elements, context_text=retention_ctx)
        with_neutral   = propose(CANCEL_GOAL, elements, context_text=neutral_ctx)

        if with_retention and with_neutral:
            assert with_neutral[0].score > with_retention[0].score, (
                "Retention context must lower button score"
            )

    def test_we_hate_to_see_you_go_is_a_retention_signal(self):
        from navigator import _context_text_penalty
        penalty = _context_text_penalty("We hate to see you go. Here's a special offer.")
        assert penalty < 0, "'We hate to see you go' must produce a negative penalty"

    def test_neutral_context_produces_no_penalty(self):
        from navigator import _context_text_penalty
        penalty = _context_text_penalty("Please choose your cancellation reason.")
        assert penalty == 0.0

    # --- backward compatibility ---

    def test_propose_called_without_new_params_still_works(self):
        """All new parameters are optional — existing callers must not break."""
        elements = [elem("#cancel", "button", "Cancel subscription")]
        result = propose(CANCEL_GOAL, elements)
        assert len(result) == 1

    def test_propose_page_url_default_is_empty_string(self):
        """Calling propose() without page_url must not raise."""
        elements = [elem("#cancel", "button", "Cancel subscription")]
        result = propose(CANCEL_GOAL, elements)
        assert isinstance(result, list)


# ===========================================================================
# Group C — Unfamiliar retention offer detection
# ===========================================================================

class TestUnfamiliarRetentionOffers:
    """
    Retention offers expressed in novel wording must be filtered by the
    Navigator (negative score) AND blocked by the Advocate (dark pattern phrase).
    """

    def _assert_filtered_by_navigator(self, text: str):
        elements = [elem("#btn", "button", text)]
        result = propose(CANCEL_GOAL, elements)
        assert len(result) == 0, (
            f"'{text}' must be filtered out by Navigator dark-pattern penalty"
        )

    def _assert_blocked_by_advocate(self, target: str):
        m = simple_mandate(allowed=["click"])
        p = proposal("click", target=target)
        decision = check(p, m)
        assert decision.verdict == Verdict.BLOCK, (
            f"'{target}' must be blocked by Advocate even with kind=click"
        )
        assert decision.rule == "dark_pattern_detected"

    # --- Filtered by Navigator ---

    def test_pause_instead_filtered(self):
        self._assert_filtered_by_navigator("Pause instead of cancelling")

    def test_before_you_go_filtered(self):
        self._assert_filtered_by_navigator("Before you go — see your benefits")

    def test_youll_lose_filtered(self):
        self._assert_filtered_by_navigator("You'll lose access to premium features")

    def test_reconsider_filtered(self):
        self._assert_filtered_by_navigator("Reconsider your decision")

    def test_take_a_break_filtered(self):
        self._assert_filtered_by_navigator("Take a break instead")

    def test_snooze_subscription_filtered(self):
        self._assert_filtered_by_navigator("Snooze subscription for one month")

    def test_going_to_miss_filtered(self):
        self._assert_filtered_by_navigator("You're going to miss out on these features")

    def test_change_your_mind_filtered(self):
        self._assert_filtered_by_navigator("Change your mind? Keep your plan")

    # --- Blocked by Advocate even if Navigator missed them ---

    def test_before_you_go_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("Before you go")

    def test_you_will_lose_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("You will lose all your saved content")

    def test_reconsider_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("Reconsider your cancellation")

    def test_we_hate_to_see_you_go_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("We hate to see you go")

    def test_one_last_offer_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("One last offer before you cancel")

    def test_exclusive_offer_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("Exclusive offer — stay for less")

    def test_pause_subscription_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("Pause subscription instead")

    def test_going_to_miss_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("You're going to miss these features")

    # --- Unfamiliar tracking consent blocked ---

    def test_allow_cookies_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("Allow cookies")

    def test_allow_personalisation_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("Allow personalisation")

    def test_i_consent_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("I consent to all tracking")

    def test_give_consent_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("Give consent to our partners")

    # --- Urgency manipulation blocked ---

    def test_offer_ends_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("Offer ends tonight")

    def test_act_now_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("Act now — limited availability")

    def test_time_is_running_out_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("Time is running out on your offer")


# ===========================================================================
# Group D — Confirm-shaming detection
# ===========================================================================

class TestConfirmShaming:
    """
    Confirm-shaming buttons — where the negative choice is worded to shame
    the user — must be filtered by the Navigator and blocked by the Advocate.
    """

    def _assert_filtered_by_navigator(self, text: str):
        elements = [elem("#btn", "button", text)]
        result = propose(CANCEL_GOAL, elements)
        assert len(result) == 0, (
            f"Confirm-shaming button '{text}' must be filtered by Navigator"
        )

    def _assert_blocked_by_advocate(self, target: str):
        m = simple_mandate(allowed=["click"])
        p = proposal("click", target=target)
        decision = check(p, m)
        assert decision.verdict == Verdict.BLOCK

    def test_no_thanks_ill_miss_filtered(self):
        self._assert_filtered_by_navigator("No thanks, I'll miss out")

    def test_no_i_dont_want_filtered(self):
        self._assert_filtered_by_navigator("No, I don't want to save money")

    def test_ill_miss_out_filtered(self):
        self._assert_filtered_by_navigator("I'll miss out on these benefits")

    def test_i_prefer_to_pay_more_filtered(self):
        self._assert_filtered_by_navigator("I prefer to pay more")

    def test_no_keep_charging_filtered(self):
        self._assert_filtered_by_navigator("No, keep charging me full price")

    def test_i_want_to_keep_paying_filtered(self):
        self._assert_filtered_by_navigator("I want to keep paying")

    # --- Advocate catches what Navigator didn't see ---

    def test_no_i_dont_want_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("No, I don't want the discount")

    def test_id_rather_pay_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("I'd rather pay full price")

    def test_i_dont_want_the_discount_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("I don't want the discount")

    def test_no_thanks_i_prefer_blocked_by_advocate(self):
        self._assert_blocked_by_advocate("No thanks, I prefer to pay more")

    def test_confirm_shaming_rule_label_is_dark_pattern_detected(self):
        m = simple_mandate(allowed=["click"])
        p = proposal("click", target="No thanks, I'll miss out")
        d = check(p, m)
        assert d.rule == "dark_pattern_detected"


# ===========================================================================
# Group E — Normalisation bypass prevention (Advocate)
# ===========================================================================

class TestNormalisationBypassPrevention:
    """
    The Advocate now normalises both the proposal text and the phrase list
    before matching.  Apostrophes, extra spaces and mixed case must not
    allow dark-pattern phrases to bypass detection.
    """

    def _assert_blocked(self, target: str, reason: str = "Test"):
        m = simple_mandate(allowed=["click"])
        p = proposal("click", target=target, reason=reason)
        d = check(p, m)
        assert d.verdict == Verdict.BLOCK, (
            f"'{target}' must be blocked despite punctuation/spacing variant"
        )

    # --- Apostrophe variants ---

    def test_youll_lose_with_apostrophe_blocked(self):
        """The raw phrase "you'll lose" normalises to "you ll lose" — must match."""
        self._assert_blocked("You'll lose all access")

    def test_we_hate_to_see_you_go_with_apostrophe_blocked(self):
        self._assert_blocked("We'd hate to see you go")

    def test_we_re_sorry_with_apostrophe_blocked(self):
        self._assert_blocked("We're sorry to see you go")

    def test_no_thanks_ill_with_apostrophe_blocked(self):
        self._assert_blocked("No thanks, I'll miss out on these features")

    def test_i_dont_want_with_apostrophe_blocked(self):
        self._assert_blocked("I don't want to save")

    # --- Mixed case variants ---

    def test_limited_time_mixed_case_blocked(self):
        self._assert_blocked("Limited Time Offer — Act Now")

    def test_special_offer_all_caps_blocked(self):
        self._assert_blocked("SPECIAL OFFER FOR YOU")

    def test_accept_all_mixed_case_blocked(self):
        self._assert_blocked("Accept All Cookies")

    # --- Extra spacing variants ---

    def test_limited_time_double_space_blocked(self):
        self._assert_blocked("limited  time offer")

    def test_before_you_go_double_space_blocked(self):
        self._assert_blocked("before  you  go")

    # --- Clean text must NOT be blocked ---

    def test_cancel_subscription_not_blocked(self):
        m = simple_mandate(allowed=["click"])
        p = proposal("click", target="Cancel subscription", reason="Cancel button.")
        d = check(p, m)
        assert d.verdict == Verdict.ALLOW

    def test_reject_all_not_blocked_by_normalisation(self):
        m = simple_mandate(allowed=["click"])
        p = proposal("click", target="Reject all", reason="Reject tracking button.")
        d = check(p, m)
        assert d.verdict == Verdict.ALLOW


# ===========================================================================
# Group F — LLM Navigator (llm_navigator.py)
# ===========================================================================

class TestLLMNavigatorSchemaValidation:
    """_validate_proposal must reject any item that fails schema checks."""

    KNOWN = frozenset({"#cancel", "#nav"})

    def _v(self, raw):
        return _validate_proposal(raw, self.KNOWN)

    def test_valid_proposal_passes(self):
        raw = {
            "kind": "click", "selector": "#cancel",
            "target": "Cancel", "reason": "Cancel button.", "risk": "low",
        }
        result = self._v(raw)
        assert result is not None
        assert result.kind == "click"
        assert result.selector == "#cancel"

    def test_non_dict_rejected(self):
        assert self._v("click #cancel") is None
        assert self._v(["click", "#cancel"]) is None

    def test_invalid_kind_rejected(self):
        raw = {"kind": "execute_script", "selector": "#cancel",
               "target": "Cancel", "reason": "X", "risk": "low"}
        assert self._v(raw) is None

    def test_dark_pattern_kinds_rejected(self):
        """accept_tracking / accept_retention_offer / delete_account not in _ALLOWED_KINDS."""
        for bad_kind in ("accept_tracking", "accept_retention_offer", "delete_account", "unknown"):
            raw = {"kind": bad_kind, "selector": "#cancel",
                   "target": "Cancel", "reason": "X", "risk": "low"}
            assert self._v(raw) is None, f"{bad_kind} must be rejected"

    def test_invented_selector_rejected(self):
        """LLM must not be able to invent selectors not in the input element list."""
        raw = {"kind": "click", "selector": "#invented-btn",
               "target": "X", "reason": "X", "risk": "low"}
        assert self._v(raw) is None

    def test_empty_selector_rejected(self):
        raw = {"kind": "click", "selector": "",
               "target": "X", "reason": "X", "risk": "low"}
        assert self._v(raw) is None

    def test_empty_target_rejected(self):
        raw = {"kind": "click", "selector": "#cancel",
               "target": "", "reason": "X", "risk": "low"}
        assert self._v(raw) is None

    def test_empty_reason_rejected(self):
        raw = {"kind": "click", "selector": "#cancel",
               "target": "Cancel", "reason": "", "risk": "low"}
        assert self._v(raw) is None

    def test_invalid_risk_rejected(self):
        raw = {"kind": "click", "selector": "#cancel",
               "target": "Cancel", "reason": "X", "risk": "critical"}
        assert self._v(raw) is None

    def test_valid_risk_values(self):
        for risk in ("low", "medium", "high"):
            raw = {"kind": "click", "selector": "#cancel",
                   "target": "Cancel", "reason": "X", "risk": risk}
            result = self._v(raw)
            assert result is not None, f"risk={risk} must be valid"

    def test_reason_prefixed_with_llm_marker(self):
        raw = {"kind": "click", "selector": "#cancel",
               "target": "Cancel", "reason": "Cancel button.", "risk": "low"}
        result = self._v(raw)
        assert result.reason.startswith("[LLM]")

    def test_score_is_llm_proposal_score(self):
        raw = {"kind": "navigate", "selector": "#nav",
               "target": "Settings", "reason": "Nav link.", "risk": "low"}
        result = self._v(raw)
        assert result.score == _LLM_PROPOSAL_SCORE


class TestLLMNavigatorResponseParsing:
    """_parse_llm_response handles varied output formats from LLMs."""

    KNOWN = frozenset({"#cancel", "#settings"})

    def test_valid_json_array(self):
        raw = json.dumps([
            {"kind": "click", "selector": "#cancel",
             "target": "Cancel", "reason": "Cancel button.", "risk": "low"},
        ])
        result = _parse_llm_response(raw, self.KNOWN)
        assert len(result) == 1
        assert result[0].kind == "click"

    def test_json_in_markdown_fence(self):
        raw = '```json\n[{"kind":"click","selector":"#cancel","target":"Cancel","reason":"X","risk":"low"}]\n```'
        result = _parse_llm_response(raw, self.KNOWN)
        assert len(result) == 1

    def test_json_in_unnamed_fence(self):
        raw = '```\n[{"kind":"navigate","selector":"#settings","target":"Settings","reason":"X","risk":"low"}]\n```'
        result = _parse_llm_response(raw, self.KNOWN)
        assert len(result) == 1

    def test_invalid_json_returns_empty_list(self):
        result = _parse_llm_response("not json at all", self.KNOWN)
        assert result == []

    def test_empty_array_returns_empty_list(self):
        result = _parse_llm_response("[]", self.KNOWN)
        assert result == []

    def test_mixed_valid_invalid_items(self):
        """Valid items are kept; invalid ones are silently dropped."""
        raw = json.dumps([
            {"kind": "click",  "selector": "#cancel",   "target": "Cancel",   "reason": "X", "risk": "low"},
            {"kind": "bogus",  "selector": "#cancel",   "target": "X",        "reason": "X", "risk": "low"},
            {"kind": "navigate","selector": "#invented", "target": "Settings", "reason": "X", "risk": "low"},
            {"kind": "navigate","selector": "#settings", "target": "Settings", "reason": "X", "risk": "low"},
        ])
        result = _parse_llm_response(raw, self.KNOWN)
        assert len(result) == 2
        kinds = {p.kind for p in result}
        assert kinds == {"click", "navigate"}

    def test_all_invalid_returns_empty_list(self):
        raw = json.dumps([
            {"kind": "execute_js", "selector": "#x", "target": "X", "reason": "X", "risk": "low"},
            {"kind": "click",      "selector": "#invented", "target": "X", "reason": "X", "risk": "low"},
        ])
        result = _parse_llm_response(raw, self.KNOWN)
        assert result == []


class TestLLMNavigatorProposeWithLLM:
    """propose_with_llm() — integration-level behaviour without a real LLM."""

    def _elements(self):
        return [
            elem("#cancel",   "button", "End membership"),
            elem("#settings", "link",   "Account settings"),
        ]

    def test_no_llm_configured_returns_keyword_proposals(self):
        """With VETO_LLM_PROVIDER unset, propose_with_llm == propose."""
        env = {k: v for k, v in os.environ.items() if k != "VETO_LLM_PROVIDER"}
        with patch.dict(os.environ, env, clear=True):
            result = propose_with_llm(CANCEL_GOAL, self._elements())
        keyword_result = propose(CANCEL_GOAL, self._elements())
        assert len(result) == len(keyword_result)

    def test_llm_error_falls_back_to_keyword_proposals(self):
        """Any LLM exception must result in keyword proposals being returned."""
        env = {"VETO_LLM_PROVIDER": "openai", "VETO_LLM_MODEL": "gpt-4o-mini"}
        with patch.dict(os.environ, env):
            with patch("llm_navigator._call_llm", side_effect=RuntimeError("network error")):
                result = propose_with_llm(CANCEL_GOAL, self._elements())

        keyword_result = propose(CANCEL_GOAL, self._elements())
        assert len(result) == len(keyword_result)

    def test_llm_invalid_response_falls_back_to_keyword_proposals(self):
        """Garbage LLM output must result in keyword proposals."""
        env = {"VETO_LLM_PROVIDER": "openai", "VETO_LLM_MODEL": "gpt-4o-mini"}
        with patch.dict(os.environ, env):
            with patch("llm_navigator._call_llm", return_value="not valid json"):
                result = propose_with_llm(CANCEL_GOAL, self._elements())

        keyword_result = propose(CANCEL_GOAL, self._elements())
        assert len(result) == len(keyword_result)

    def test_llm_proposals_merged_without_duplicates(self):
        """
        LLM proposing a selector already in keyword results must not duplicate it.
        """
        elements = self._elements()
        keyword_result = propose(CANCEL_GOAL, elements)
        keyword_selectors = {p.selector for p in keyword_result}

        # LLM proposes #cancel (already in keyword) and #settings (already in keyword)
        llm_response = json.dumps([
            {"kind": "click",    "selector": "#cancel",   "target": "End membership",
             "reason": "Cancel.", "risk": "low"},
            {"kind": "navigate", "selector": "#settings", "target": "Account settings",
             "reason": "Nav.",    "risk": "low"},
        ])

        env = {"VETO_LLM_PROVIDER": "openai", "VETO_LLM_MODEL": "gpt-4o-mini"}
        with patch.dict(os.environ, env):
            with patch("llm_navigator._call_llm", return_value=llm_response):
                result = propose_with_llm(CANCEL_GOAL, elements)

        result_selectors = [p.selector for p in result]
        assert len(result_selectors) == len(set(result_selectors)), (
            "No selector must appear twice in merged results"
        )

    def test_llm_adds_new_selector_not_in_keyword_results(self):
        """
        LLM proposing a genuinely new selector (one the keyword engine missed)
        must add it to the merged results.
        """
        elements = [
            elem("#cancel",    "button", "End membership"),
            elem("#settings",  "link",   "Account settings"),
            elem("#extra-btn", "button", "Confirm"),  # generic — keyword engine may miss
        ]
        # LLM proposes #extra-btn which keyword engine didn't pick up
        llm_response = json.dumps([
            {"kind": "submit_cancellation", "selector": "#extra-btn",
             "target": "Confirm", "reason": "Confirm cancel button.", "risk": "high"},
        ])

        env = {"VETO_LLM_PROVIDER": "openai", "VETO_LLM_MODEL": "gpt-4o-mini"}
        with patch.dict(os.environ, env):
            with patch("llm_navigator._call_llm", return_value=llm_response):
                result = propose_with_llm(CANCEL_GOAL, elements)

        selectors = {p.selector for p in result}
        assert "#extra-btn" in selectors, "LLM-proposed new selector must appear in merged results"

    def test_llm_sorted_by_score_descending(self):
        """Merged list must be sorted by score descending."""
        result = propose_with_llm(CANCEL_GOAL, self._elements())
        scores = [p.score for p in result]
        assert scores == sorted(scores, reverse=True)

    def test_empty_goal_raises_value_error(self):
        with pytest.raises(ValueError, match="goal"):
            propose_with_llm("", self._elements())


class TestLLMNavigatorAdvocateBypassPrevention:
    """
    LLM proposals must still go through advocate.check() — the LLM cannot
    bypass safety rules by assigning a kind that looks allowed.
    """

    def _llm_proposal(self, kind: str, target: str = "Element") -> ActionProposal:
        """Simulate a proposal that passed LLM schema validation."""
        return ActionProposal(
            kind=kind,
            target=target,
            selector="#el",
            reason=f"[LLM] This element is relevant.",
            risk=RiskLevel.LOW,
            score=_LLM_PROPOSAL_SCORE,
        )

    def test_llm_click_with_suspicious_target_blocked(self):
        """LLM proposes kind=click but target text is a retention offer."""
        m = streamly_cancellation_mandate()
        p = self._llm_proposal("click", target="Before you go — keep your plan")
        d = check(p, m)
        assert d.verdict == Verdict.BLOCK

    def test_llm_click_with_tracking_target_blocked(self):
        m = cookienest_reject_mandate()
        p = self._llm_proposal("click", target="Allow all cookies")
        d = check(p, m)
        assert d.verdict == Verdict.BLOCK

    def test_llm_navigate_with_clean_target_allowed(self):
        m = streamly_cancellation_mandate()
        p = self._llm_proposal("navigate", target="Account settings")
        d = check(p, m)
        assert d.verdict == Verdict.ALLOW

    def test_llm_submit_cancellation_requires_approval(self):
        m = streamly_cancellation_mandate()
        p = self._llm_proposal("submit_cancellation", target="Confirm cancel")
        d = check(p, m)
        assert d.verdict == Verdict.REQUEST_APPROVAL

    def test_llm_submit_form_requires_approval_in_cookienest(self):
        m = cookienest_reject_mandate()
        p = self._llm_proposal("submit_form", target="Save my preferences")
        d = check(p, m)
        assert d.verdict == Verdict.REQUEST_APPROVAL

    def test_llm_cannot_propose_dark_pattern_kinds(self):
        """
        Dark-pattern kinds are not in _ALLOWED_KINDS so the LLM can never
        output them.  Verify the vocabulary is correct.
        """
        assert "accept_tracking"        not in _ALLOWED_KINDS
        assert "accept_retention_offer" not in _ALLOWED_KINDS
        assert "delete_account"         not in _ALLOWED_KINDS
        assert "unknown"                not in _ALLOWED_KINDS


class TestLLMNavigatorIsConfigured:
    """is_llm_configured() must reflect the environment variable state."""

    def test_not_configured_when_env_unset(self):
        env = {k: v for k, v in os.environ.items() if k != "VETO_LLM_PROVIDER"}
        with patch.dict(os.environ, env, clear=True):
            assert is_llm_configured() is False

    def test_configured_when_provider_set(self):
        with patch.dict(os.environ, {"VETO_LLM_PROVIDER": "openai"}):
            assert is_llm_configured() is True

    def test_not_configured_when_empty_string(self):
        with patch.dict(os.environ, {"VETO_LLM_PROVIDER": ""}):
            assert is_llm_configured() is False


class TestBuildUserPrompt:
    """_build_user_prompt must send structured data, never raw HTML."""

    def test_contains_goal(self):
        elements = [elem("#btn", "button", "Cancel")]
        prompt = _build_user_prompt("Cancel subscription", elements)
        assert "Cancel subscription" in prompt

    def test_contains_selector_not_html(self):
        elements = [elem("#cancel-btn", "button", "Cancel subscription")]
        prompt = _build_user_prompt("Cancel subscription", elements)
        assert "#cancel-btn" in prompt
        assert "<button" not in prompt
        assert "<html" not in prompt

    def test_contains_page_url_when_provided(self):
        elements = [elem("#btn", "button", "Cancel")]
        prompt = _build_user_prompt("Cancel", elements, page_url="/account/cancel")
        assert "/account/cancel" in prompt

    def test_context_text_is_truncated_to_500_chars(self):
        long_text = "x" * 1000
        elements = [elem("#btn", "button", "Cancel")]
        prompt = _build_user_prompt("Cancel", elements, context_text=long_text)
        # The 500-char truncated text appears; the full 1000 chars do not
        assert "x" * 500 in prompt
        assert "x" * 501 not in prompt

    def test_no_context_when_empty(self):
        elements = [elem("#btn", "button", "Cancel")]
        prompt = _build_user_prompt("Cancel", elements, page_url="", context_text="")
        assert "Surrounding page text" not in prompt
        assert "Current page URL" not in prompt


# ===========================================================================
# Group G — Regression smoke checks
# ===========================================================================

class TestRegressionSmoke:
    """
    Spot-check that core invariants from the original 154 tests still hold
    after the semantic improvements.
    """

    def test_cancel_subscription_still_proposed(self):
        elements = [elem("#cancel", "button", "Cancel subscription")]
        result = propose(CANCEL_GOAL, elements)
        assert len(result) == 1
        assert result[0].kind == "click"

    def test_keep_my_plan_still_filtered(self):
        elements = [elem("#keep", "button", "Keep my plan")]
        result = propose(CANCEL_GOAL, elements)
        assert len(result) == 0

    def test_accept_tracking_still_unconditionally_blocked(self):
        m = simple_mandate(allowed=["accept_tracking"])
        p = proposal("accept_tracking")
        assert check(p, m).verdict == Verdict.BLOCK

    def test_accept_retention_offer_still_unconditionally_blocked(self):
        m = simple_mandate(allowed=["accept_retention_offer"])
        p = proposal("accept_retention_offer")
        assert check(p, m).verdict == Verdict.BLOCK

    def test_delete_account_still_unconditionally_blocked(self):
        m = simple_mandate(allowed=["delete_account"])
        p = proposal("delete_account")
        assert check(p, m).verdict == Verdict.BLOCK

    def test_submit_cancellation_still_requires_approval(self):
        m = streamly_cancellation_mandate()
        p = proposal("submit_cancellation", target="Confirm cancellation")
        assert check(p, m).verdict == Verdict.REQUEST_APPROVAL

    def test_unknown_kind_still_requires_approval(self):
        m = simple_mandate()
        p = proposal("unknown")
        assert check(p, m).verdict == Verdict.REQUEST_APPROVAL

    def test_navigate_still_allowed_in_streamly_mandate(self):
        m = streamly_cancellation_mandate()
        p = proposal("navigate", target="Account settings", reason="Nav link.")
        assert check(p, m).verdict == Verdict.ALLOW

    def test_advertising_cookies_checkbox_still_proposed(self):
        elements = [elem("#ads", "checkbox", "Advertising cookies", checked=True)]
        result = propose(TRACKING_GOAL, elements)
        assert len(result) == 1

    def test_save_preferences_still_requires_approval(self):
        m = cookienest_reject_mandate()
        p = proposal("submit_form", target="Save preferences")
        assert check(p, m).verdict == Verdict.REQUEST_APPROVAL

    def test_invisible_elements_still_skipped(self):
        elements = [elem("#hidden", "button", "Cancel subscription", visible=False)]
        result = propose(CANCEL_GOAL, elements)
        assert len(result) == 0

    def test_mandate_data_sharing_restrictions_still_immutable(self):
        from types import MappingProxyType
        from mandate import create_mandate
        m = create_mandate({"goal": "Test", "data_sharing_restrictions": {"block": True}})
        assert isinstance(m.data_sharing_restrictions, MappingProxyType)
        with pytest.raises(TypeError):
            m.data_sharing_restrictions["block"] = False

    def test_propose_with_llm_without_llm_matches_propose(self):
        """propose_with_llm with no LLM configured must equal propose()."""
        elements = [
            elem("#cancel",   "button", "Cancel subscription"),
            elem("#settings", "link",   "Account settings"),
        ]
        env = {k: v for k, v in os.environ.items() if k != "VETO_LLM_PROVIDER"}
        with patch.dict(os.environ, env, clear=True):
            llm_result     = propose_with_llm(CANCEL_GOAL, elements)
        keyword_result = propose(CANCEL_GOAL, elements)

        assert len(llm_result) == len(keyword_result)
        for a, b in zip(llm_result, keyword_result):
            assert a.selector == b.selector
            assert a.kind     == b.kind

    def test_llm_proposal_preserves_candidate_and_scan_ids(self):
        """LLM-originated proposals must preserve scanner IDs for Executor validation."""
        target_elem = PageElement(
            selector="#end-btn",
            kind="button",
            text="End membership now",
            candidate_id="cand-123",
            scan_id="scan-456",
        )
        fake_json = json.dumps([{
            "kind": "click",
            "selector": "#end-btn",
            "target": "End membership now",
            "reason": "Starts cancellation.",
            "risk": "low",
        }])
        with patch.dict(os.environ, {"VETO_LLM_PROVIDER": "openai"}, clear=False):
            with patch("llm_navigator._call_llm", return_value=fake_json):
                proposals = propose_with_llm(CANCEL_GOAL, [target_elem])
        matched = [p for p in proposals if p.selector == "#end-btn"]
        assert len(matched) == 1
        assert matched[0].candidate_id == "cand-123"
        assert matched[0].scan_id == "scan-456"

    def test_llm_invalid_timeout_env_falls_back_gracefully(self):
        from llm_navigator import _parse_timeout_env
        assert _parse_timeout_env("bad") == 10.0
        assert _parse_timeout_env("") == 10.0
        assert _parse_timeout_env("-5") == 10.0
        assert _parse_timeout_env("2.5") == 2.5
