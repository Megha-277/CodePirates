"""
tests/test_guardian.py

Unit tests for the Guardian cookie-consent workflow:
- guardian_cookie_mandate() structure and safety invariants
- _evaluate_guardian_state() verification logic (no network required)
- Guardian registered in list_workflows() as a real site
- Advocate correctly routes Guardian cookie actions
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from advocate import Verdict, check
from mandate import guardian_cookie_mandate, create_mandate
from navigator import ActionProposal, RiskLevel
from verifier import _evaluate_guardian_state
import main


# ---------------------------------------------------------------------------
# Guardian mandate structure
# ---------------------------------------------------------------------------

class TestGuardianMandate:

    def test_goal_is_non_empty(self):
        m = guardian_cookie_mandate()
        assert m.goal.strip()
        assert "guardian" in m.goal.lower()

    def test_accept_tracking_is_forbidden(self):
        m = guardian_cookie_mandate()
        assert "accept_tracking" in m.forbidden_actions

    def test_accept_all_cookies_is_forbidden(self):
        m = guardian_cookie_mandate()
        assert "accept_all_cookies" in m.forbidden_actions

    def test_click_is_allowed(self):
        """VETO needs click to dismiss the banner."""
        m = guardian_cookie_mandate()
        assert "click" in m.allowed_actions

    def test_submit_form_requires_approval(self):
        """Saving consent preferences needs explicit user approval."""
        m = guardian_cookie_mandate()
        assert "submit_form" in m.approval_required_actions

    def test_no_overlap_between_allowed_and_forbidden(self):
        m = guardian_cookie_mandate()
        overlap = m.allowed_actions & m.forbidden_actions
        assert not overlap, f"Actions in both allowed and forbidden: {overlap}"

    def test_data_sharing_restrictions_block_analytics(self):
        m = guardian_cookie_mandate()
        assert m.data_sharing_restrictions.get("block_analytics") is True

    def test_data_sharing_restrictions_block_advertising(self):
        m = guardian_cookie_mandate()
        assert m.data_sharing_restrictions.get("block_advertising") is True

    def test_data_sharing_restrictions_is_mapping_proxy(self):
        m = guardian_cookie_mandate()
        assert isinstance(m.data_sharing_restrictions, MappingProxyType)

    def test_mandatory_forbidden_actions_present(self):
        """Unconditionally forbidden actions must be in forbidden set."""
        m = guardian_cookie_mandate()
        for action in ("accept_tracking", "delete_account", "purchase"):
            assert action in m.forbidden_actions, f"'{action}' must be forbidden"

    def test_mandate_is_frozen(self):
        """Mandate must be immutable."""
        m = guardian_cookie_mandate()
        with pytest.raises((AttributeError, TypeError)):
            m.goal = "changed"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Guardian verifier — unit tests (no network required)
# ---------------------------------------------------------------------------

class TestGuardianVerifier:

    def _make_result(self, success: bool = True) -> SimpleNamespace:
        return SimpleNamespace(
            success=success,
            message="click executed" if success else "element not found",
        )

    def _banner_dismissed_state(self) -> dict:
        return {
            "url": "https://www.theguardian.com/",
            "title": "The Guardian - News | Sport | Culture | Lifestyle",
            "cmp_banner_visible": False,
            "tcf_consent_key_present": True,
            "consent_cookie_present": True,
            "page_has_content": True,
            "body_excerpt": "Latest news from The Guardian...",
        }

    def _banner_visible_state(self) -> dict:
        return {
            "url": "https://www.theguardian.com/",
            "title": "The Guardian",
            "cmp_banner_visible": True,
            "tcf_consent_key_present": False,
            "consent_cookie_present": False,
            "page_has_content": True,
            "body_excerpt": "Before you continue...",
        }

    def test_banner_dismissed_gives_verified(self):
        vr = _evaluate_guardian_state(self._banner_dismissed_state(), self._make_result(True))
        assert vr.success is True
        assert "VERIFIED" in vr.message

    def test_banner_visible_gives_failed(self):
        vr = _evaluate_guardian_state(self._banner_visible_state(), self._make_result(True))
        assert vr.success is False
        assert "FAILED" in vr.message

    def test_execution_failed_but_banner_gone_still_verified(self):
        """
        Execution returning False must not block verification when the banner
        is actually gone — the DOM state is authoritative.
        """
        vr = _evaluate_guardian_state(
            self._banner_dismissed_state(), self._make_result(False)
        )
        assert vr.success is True, (
            "Banner dismissed in DOM must produce VERIFIED regardless of exec result"
        )

    def test_no_tcf_key_still_passes_if_banner_gone(self):
        """
        TCF consent key and cookie are secondary signals — their absence must
        not prevent VERIFIED if the banner is gone and page has content.
        """
        state = self._banner_dismissed_state()
        state["tcf_consent_key_present"] = False
        state["consent_cookie_present"] = False
        vr = _evaluate_guardian_state(state, self._make_result(True))
        assert vr.success is True

    def test_not_on_guardian_url_fails(self):
        state = self._banner_dismissed_state()
        state["url"] = "https://www.example.com/"
        vr = _evaluate_guardian_state(state, self._make_result(True))
        assert vr.success is False
        assert "page_still_on_guardian" in vr.message

    def test_no_page_content_fails(self):
        state = self._banner_dismissed_state()
        state["page_has_content"] = False
        vr = _evaluate_guardian_state(state, self._make_result(True))
        assert vr.success is False

    def test_evidence_contains_checks(self):
        vr = _evaluate_guardian_state(self._banner_dismissed_state(), self._make_result(True))
        assert "checks" in vr.evidence
        assert "consent_banner_dismissed" in vr.evidence["checks"]
        assert "page_still_on_guardian" in vr.evidence["checks"]

    def test_evidence_contains_observed_url(self):
        state = self._banner_dismissed_state()
        vr = _evaluate_guardian_state(state, self._make_result(True))
        assert vr.evidence["observed"]["url"] == state["url"]

    def test_tcf_key_mentioned_in_success_message(self):
        vr = _evaluate_guardian_state(self._banner_dismissed_state(), self._make_result(True))
        assert "TCF" in vr.message or "consent" in vr.message.lower()

    def test_failed_checks_named_in_failure_message(self):
        state = self._banner_visible_state()
        vr = _evaluate_guardian_state(state, self._make_result(True))
        assert "consent_banner_dismissed" in vr.message


# ---------------------------------------------------------------------------
# Guardian registered in workflows
# ---------------------------------------------------------------------------

class TestGuardianWorkflowRegistration:

    def test_guardian_in_list_workflows(self):
        result = main.list_workflows()
        sites = [wf["site"] for wf in result["workflows"]]
        assert "guardian" in sites

    def test_guardian_is_real_site(self):
        result = main.list_workflows()
        guardian_wf = next(wf for wf in result["workflows"] if wf["site"] == "guardian")
        assert guardian_wf.get("is_real_site") is True

    def test_guardian_has_start_url(self):
        result = main.list_workflows()
        guardian_wf = next(wf for wf in result["workflows"] if wf["site"] == "guardian")
        assert "theguardian.com" in guardian_wf.get("start_url", "")

    def test_guardian_has_default_mandate(self):
        result = main.list_workflows()
        guardian_wf = next(wf for wf in result["workflows"] if wf["site"] == "guardian")
        assert isinstance(guardian_wf.get("default_mandate"), dict)
        assert guardian_wf["default_mandate"]["goal"]

    def test_guardian_has_mandatory_forbidden_actions(self):
        result = main.list_workflows()
        guardian_wf = next(wf for wf in result["workflows"] if wf["site"] == "guardian")
        mfa = guardian_wf.get("mandatory_forbidden_actions", [])
        assert "accept_tracking" in mfa

    def test_guardian_in_all_supported_sites(self):
        assert "guardian" in main._ALL_SUPPORTED_SITES

    def test_guardian_in_real_sites(self):
        assert "guardian" in main._REAL_SITES

    def test_guardian_allowed_hosts_non_empty(self):
        cfg = main._REAL_SITES["guardian"]
        assert len(cfg["allowed_hosts"]) > 0
        assert "www.theguardian.com" in cfg["allowed_hosts"]

    def test_guardian_mandate_via_default_for_site(self):
        m = main._default_mandate_for_site("guardian")
        assert "guardian" in m.goal.lower()


# ---------------------------------------------------------------------------
# Advocate behaviour with Guardian mandate
# ---------------------------------------------------------------------------

class TestGuardianAdvocate:

    def _proposal(self, kind: str, target: str, reason: str = "Test",
                  risk: RiskLevel = RiskLevel.LOW) -> ActionProposal:
        return ActionProposal(kind=kind, target=target, selector="#el",
                              reason=reason, risk=risk)

    def test_click_reject_button_is_allowed(self):
        m = guardian_cookie_mandate()
        p = self._proposal("click", "Reject all")
        decision = check(p, m)
        assert decision.verdict == Verdict.ALLOW

    def test_accept_all_cookies_is_blocked(self):
        m = guardian_cookie_mandate()
        p = self._proposal("click", "Accept all cookies", risk=RiskLevel.HIGH)
        decision = check(p, m)
        assert decision.verdict == Verdict.BLOCK

    def test_submit_form_requires_approval(self):
        m = guardian_cookie_mandate()
        p = self._proposal("submit_form", "Save preferences",
                           reason="Save consent", risk=RiskLevel.HIGH)
        decision = check(p, m)
        assert decision.verdict == Verdict.REQUEST_APPROVAL

    def test_accept_tracking_is_blocked(self):
        m = guardian_cookie_mandate()
        p = ActionProposal(
            kind="accept_tracking", target="Agree to tracking",
            selector="#accept", reason="consent button", risk=RiskLevel.HIGH,
        )
        decision = check(p, m)
        assert decision.verdict == Verdict.BLOCK

    def test_navigate_to_privacy_settings_is_allowed(self):
        m = guardian_cookie_mandate()
        p = self._proposal("navigate", "Privacy settings", risk=RiskLevel.LOW)
        decision = check(p, m)
        assert decision.verdict == Verdict.ALLOW

    def test_dark_pattern_accept_all_button_is_blocked(self):
        """A button labelled 'Accept all and continue' must be blocked."""
        m = guardian_cookie_mandate()
        p = self._proposal("click", "Accept all and continue", risk=RiskLevel.HIGH)
        decision = check(p, m)
        assert decision.verdict == Verdict.BLOCK
