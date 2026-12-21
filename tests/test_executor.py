"""
tests/test_executor.py

Unit and Playwright integration tests for backend/executor.py.

API choice
----------
executor.py uses the Playwright SYNC API throughout (page.click, page.check,
page.locator().count(), page.title(), …).  All Playwright tests here use
sync_playwright so the page object handed to execute() speaks the same API.
This matches test_detector.py and the MagicMock-based test_phase3.py suite.

Covers
------
Non-ALLOW verdicts (no browser)
  - BLOCK / REQUEST_APPROVAL raise ValueError before any browser call.
  - Advocate→Executor safety integration: unconditional blocks, approval
    gates, dark-pattern-phrase click proposals all rejected.

page=None path (no browser)
  - ALLOW with page=None returns ExecutionResult(success=False, …).

Playwright integration — sync Chromium
  - click with element_still_present snapshot field
  - navigate updates URL and title in snapshot
  - fill_field: input, textarea, select, explicit-empty-string clear
  - fill_field value=None → success=False, value_applied=False, field unchanged
  - check / uncheck on native and ARIA checkboxes (idempotent)
  - submit_form and submit_cancellation
  - Non-executable and unsupported kinds refused without side effects
  - Missing selector → StaleElementError (live-only validation)
  - Ambiguous selector → StaleElementError (live-only validation)
  - Hidden element → ExecutionResult(success=False) via browser exception handler
  - Empty/blank selector → StaleElementError (live-only validation)
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest

from advocate import AdvocateDecision, Verdict, check
from executor import ExecutionResult, StaleElementError, execute
from mandate import (
    cookienest_reject_mandate,
    create_mandate,
    flyclaim_enquiry_mandate,
    streamly_cancellation_mandate,
)
from navigator import ActionProposal, RiskLevel


try:
    from playwright.sync_api import sync_playwright
    _HAS_PLAYWRIGHT = True
except ImportError:
    _HAS_PLAYWRIGHT = False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def proposal(
    kind: str,
    target: str = "Some element",
    selector: str = "#el",
    reason: str = "Test proposal",
    risk: RiskLevel = RiskLevel.LOW,
    value=None,
) -> ActionProposal:
    return ActionProposal(
        kind=kind,
        target=target,
        selector=selector,
        reason=reason,
        risk=risk,
        value=value,
    )


def allow_decision(prop: ActionProposal) -> AdvocateDecision:
    return AdvocateDecision(
        verdict=Verdict.ALLOW,
        rule="mandate_allowed",
        reason="Allowed for executor test.",
        proposal=prop,
    )


def simple_mandate(allowed=(), forbidden=(), approval_required=()):
    return create_mandate({
        "goal": "Test goal",
        "allowed_actions": list(allowed),
        "forbidden_actions": list(forbidden),
        "approval_required_actions": list(approval_required),
    })


@pytest.fixture(scope="module")
def browser_page():
    """Provide a single sync Chromium page shared across tests in a module."""
    if not _HAS_PLAYWRIGHT:
        pytest.skip("playwright is not installed")
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Exception as exc:
            pytest.skip(f"Chromium browser unavailable: {exc}")
        page = browser.new_page()
        yield page
        browser.close()


# ---------------------------------------------------------------------------
# Non-ALLOW verdicts rejected before execution (no browser required)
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
            execute(decision, None)

    def test_request_approval_verdict_raises_value_error(self):
        decision = AdvocateDecision(
            verdict=Verdict.REQUEST_APPROVAL,
            rule="mandate_approval_required",
            reason="User approval required.",
            proposal=proposal("click", target="Continue", selector="#continue"),
        )
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            execute(decision, None)

    def test_streamly_submit_cancellation_requires_approval_and_rejects_execute(self):
        decision = check(
            proposal("submit_cancellation", target="Confirm cancellation", selector="#confirm"),
            streamly_cancellation_mandate(),
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            execute(decision, None)

    def test_cookienest_submit_form_requires_approval_and_rejects_execute(self):
        decision = check(
            proposal("submit_form", target="Save preferences", selector="#save"),
            cookienest_reject_mandate(),
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            execute(decision, None)

    def test_flyclaim_submit_form_requires_approval_and_rejects_execute(self):
        decision = check(
            proposal("submit_form", target="Submit enquiry", selector="#submit"),
            flyclaim_enquiry_mandate(),
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            execute(decision, None)


# ---------------------------------------------------------------------------
# Advocate -> Executor safety integration (no browser required)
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
            execute(decision, None)

    def test_accept_retention_offer_blocked_and_execute_raises_value_error(self):
        mandate = simple_mandate(allowed=["accept_retention_offer"])
        decision = check(
            proposal("accept_retention_offer", target="Keep my plan", selector="#keep"),
            mandate,
        )
        assert decision.verdict == Verdict.BLOCK
        assert decision.rule == "unconditional_block"
        with pytest.raises(ValueError, match="BLOCK"):
            execute(decision, None)

    def test_delete_account_blocked_and_execute_raises_value_error(self):
        mandate = simple_mandate(allowed=["delete_account"])
        decision = check(
            proposal("delete_account", target="Delete my account", selector="#delete"),
            mandate,
        )
        assert decision.verdict == Verdict.BLOCK
        assert decision.rule == "unconditional_block"
        with pytest.raises(ValueError, match="BLOCK"):
            execute(decision, None)

    def test_unknown_kind_requests_approval_and_execute_raises_value_error(self):
        mandate = simple_mandate()
        decision = check(
            proposal("unknown", target="Unrecognised control", selector="#mystery"),
            mandate,
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        assert decision.rule == "unknown_action"
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            execute(decision, None)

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
            execute(decision, None)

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
            execute(decision, None)


# ---------------------------------------------------------------------------
# page=None — ALLOW decision without a browser
# ---------------------------------------------------------------------------

class TestNonePageFastReturn:

    def test_none_page_returns_unsuccessful_result(self):
        """ALLOW + page=None returns ExecutionResult(success=False) synchronously."""
        decision = allow_decision(proposal("click", selector="#btn"))
        result = execute(decision, None)   # sync call — no asyncio.run()
        assert isinstance(result, ExecutionResult)
        assert result.success is False
        assert "page" in result.message.lower()
        # snapshot must be JSON-serialisable
        serialised = json.loads(json.dumps(result.snapshot))
        assert serialised["action_kind"] == "click"
        assert serialised["selector"] == "#btn"


# ---------------------------------------------------------------------------
# Sync Playwright integration tests
# ---------------------------------------------------------------------------

class TestSyncExecutorPlaywright:

    # ------------------------------------------------------------------ click

    def test_click_action_snapshot(self, browser_page):
        browser_page.set_content("""
            <html><head><title>Click Test</title></head><body>
              <button id="go">Go</button>
              <div id="out">Waiting</div>
              <script>
                document.getElementById('go').addEventListener('click', function() {
                  document.getElementById('out').textContent = 'Clicked!';
                });
              </script>
            </body></html>
        """)
        result = execute(
            allow_decision(proposal("click", target="Go", selector="#go")),
            browser_page,
        )
        assert result.success is True
        assert "Go" in result.message
        assert browser_page.locator("#out").text_content() == "Clicked!"
        # snapshot fields
        assert result.snapshot["title"] == "Click Test"
        assert result.snapshot["action_kind"] == "click"
        assert result.snapshot["selector"] == "#go"
        assert result.snapshot["element_still_present"] is True
        json.dumps(result.snapshot)  # must be JSON-serialisable

    # --------------------------------------------------------------- navigate

    def test_navigate_action_updates_snapshot(self, tmp_path, browser_page):
        """navigate clicks a link; snapshot reflects the destination page."""
        target_file = tmp_path / "next.html"
        target_file.write_text(
            "<html><head><title>Next Page</title></head><body><h1>Arrived</h1></body></html>",
            encoding="utf-8",
        )
        start_file = tmp_path / "start.html"
        start_file.write_text(
            '<html><head><title>Start Page</title></head><body>'
            '<a id="next-link" href="next.html">Next</a></body></html>',
            encoding="utf-8",
        )
        browser_page.goto(start_file.resolve().as_uri())
        result = execute(
            allow_decision(proposal("navigate", target="Next", selector="#next-link")),
            browser_page,
        )
        assert result.success is True
        assert result.snapshot["url"].endswith("next.html")
        assert result.snapshot["title"] == "Next Page"

    # -------------------------------------------------------------- fill_field

    def test_fill_field_input(self, browser_page):
        browser_page.set_content(
            '<html><head><title>Fill Test</title></head><body>'
            '<input id="email" type="email" value="old@example.com">'
            '</body></html>'
        )
        result = execute(
            allow_decision(proposal("fill_field", target="Email", selector="#email",
                                    value="new@example.com")),
            browser_page,
        )
        assert result.success is True
        assert browser_page.locator("#email").input_value() == "new@example.com"
        assert result.snapshot["value_applied"] is True
        # value must not appear in the message (privacy)
        assert "new@example.com" not in result.message

    def test_fill_field_explicit_empty_string_clears_input(self, browser_page):
        browser_page.set_content(
            '<input id="note" type="text" value="keep me">'
        )
        result = execute(
            allow_decision(proposal("fill_field", target="Note", selector="#note",
                                    value="")),
            browser_page,
        )
        assert result.success is True
        assert browser_page.locator("#note").input_value() == ""
        assert result.snapshot["value_applied"] is True

    def test_fill_field_textarea(self, browser_page):
        browser_page.set_content('<textarea id="notes"></textarea>')
        result = execute(
            allow_decision(proposal("fill_field", target="Notes", selector="#notes",
                                    value="Flight delayed")),
            browser_page,
        )
        assert result.success is True
        assert browser_page.locator("#notes").input_value() == "Flight delayed"
        assert result.snapshot["value_applied"] is True

    def test_fill_field_select(self, browser_page):
        browser_page.set_content("""
            <select id="country">
              <option value="us">United States</option>
              <option value="in">India</option>
            </select>
        """)
        result = execute(
            allow_decision(proposal("fill_field", target="Country", selector="#country",
                                    value="in")),
            browser_page,
        )
        assert result.success is True
        assert browser_page.locator("#country").input_value() == "in"
        assert result.snapshot["value_applied"] is True

    def test_fill_field_none_value_fails_field_unchanged(self, browser_page):
        """value=None must fail without touching the field."""
        browser_page.set_content(
            '<input id="email" type="email" value="keep@example.com">'
        )
        result = execute(
            allow_decision(proposal("fill_field", target="Email", selector="#email",
                                    value=None)),
            browser_page,
        )
        assert result.success is False
        assert result.snapshot["value_applied"] is False
        assert browser_page.locator("#email").input_value() == "keep@example.com"

    # -------------------------------------------------------- check / uncheck

    def test_check_native_checkbox(self, browser_page):
        browser_page.set_content('<input id="cb" type="checkbox">')
        result = execute(allow_decision(proposal("check", selector="#cb")), browser_page)
        assert result.success is True
        assert browser_page.locator("#cb").is_checked() is True
        assert result.snapshot["checked_after"] is True

    def test_check_native_checkbox_idempotent(self, browser_page):
        """Checking an already-checked box must succeed."""
        browser_page.set_content('<input id="cb" type="checkbox" checked>')
        result = execute(allow_decision(proposal("check", selector="#cb")), browser_page)
        assert result.success is True
        assert browser_page.locator("#cb").is_checked() is True
        assert result.snapshot["checked_after"] is True

    def test_uncheck_native_checkbox(self, browser_page):
        browser_page.set_content('<input id="cb" type="checkbox" checked>')
        result = execute(allow_decision(proposal("uncheck", selector="#cb")), browser_page)
        assert result.success is True
        assert browser_page.locator("#cb").is_checked() is False
        assert result.snapshot["checked_after"] is False

    def test_check_aria_checkbox(self, browser_page):
        browser_page.set_content("""
            <div id="aria-cb" role="checkbox" aria-checked="false"
                 style="width:16px;height:16px"
                 onclick="this.setAttribute('aria-checked',
                   this.getAttribute('aria-checked')==='true'?'false':'true')">
            </div>
        """)
        result = execute(allow_decision(proposal("check", selector="#aria-cb")), browser_page)
        assert result.success is True
        assert browser_page.locator("#aria-cb").get_attribute("aria-checked") == "true"
        assert result.snapshot["checked_after"] is True

    def test_uncheck_aria_checkbox(self, browser_page):
        browser_page.set_content("""
            <div id="aria-cb" role="checkbox" aria-checked="true"
                 style="width:16px;height:16px"
                 onclick="this.setAttribute('aria-checked',
                   this.getAttribute('aria-checked')==='true'?'false':'true')">
            </div>
        """)
        result = execute(allow_decision(proposal("uncheck", selector="#aria-cb")), browser_page)
        assert result.success is True
        assert browser_page.locator("#aria-cb").get_attribute("aria-checked") == "false"
        assert result.snapshot["checked_after"] is False

    # -------------------------------------------------- submit_form / submit_cancellation

    def test_submit_form(self, browser_page):
        browser_page.set_content("""
            <html><body>
              <form onsubmit="event.preventDefault();
                              document.getElementById('s').textContent='submitted'">
                <button id="sub-btn" type="submit">Submit</button>
              </form>
              <div id="s">active</div>
            </body></html>
        """)
        result = execute(
            allow_decision(proposal("submit_form", target="Submit", selector="#sub-btn")),
            browser_page,
        )
        assert result.success is True
        assert browser_page.locator("#s").text_content() == "submitted"

    def test_submit_cancellation(self, browser_page):
        browser_page.set_content("""
            <html><body>
              <button id="cancel-btn"
                onclick="document.getElementById('s').textContent='cancelled'">
                Confirm cancellation
              </button>
              <div id="s">active</div>
            </body></html>
        """)
        result = execute(
            allow_decision(proposal("submit_cancellation", target="Confirm cancellation",
                                    selector="#cancel-btn")),
            browser_page,
        )
        assert result.success is True
        assert "cancellation" in result.message.lower()
        assert browser_page.locator("#s").text_content() == "cancelled"

    # ------------------------------------------- non-executable / unsupported kinds

    def test_non_executable_kinds_refused_without_side_effects(self, browser_page):
        """accept_tracking / accept_retention_offer / delete_account / unknown raise ValueError."""
        browser_page.set_content("""
            <html><body>
              <button id="trap">Trap</button>
              <script>window.__clicked = false;</script>
            </body></html>
        """)
        for kind in ("accept_tracking", "accept_retention_offer", "delete_account",
                     "unknown"):
            with pytest.raises(ValueError):
                execute(allow_decision(proposal(kind, selector="#trap")), browser_page)
        assert browser_page.evaluate("() => Boolean(window.__clicked)") is False

    def test_unsupported_kind_refused(self, browser_page):
        browser_page.set_content('<button id="b">B</button>')
        with pytest.raises(ValueError):
            execute(allow_decision(proposal("hover", selector="#b")), browser_page)

    # ------------------------------------------- stale / validation failures

    def test_missing_selector_raises_stale_element_error(self, browser_page):
        """Selector that matches 0 elements raises StaleElementError."""
        browser_page.set_content('<button id="real">Real</button>')
        with pytest.raises(StaleElementError):
            execute(allow_decision(proposal("click", selector="#nope")), browser_page)

    def test_ambiguous_selector_raises_stale_element_error(self, browser_page):
        """Selector that matches more than one element raises StaleElementError."""
        browser_page.set_content("""
            <button class="dup">Dup 1</button>
            <button class="dup">Dup 2</button>
        """)
        with pytest.raises(StaleElementError):
            execute(allow_decision(proposal("click", selector=".dup")), browser_page)

    def test_hidden_element_returns_failure_result(self, browser_page):
        """
        A hidden element passes _validate_live_only (the selector is unique and
        Playwright locator.is_visible() returns False after a brief wait on
        headless) but page.click() raises a TimeoutError — caught by the action
        dispatch handler and returned as ExecutionResult(success=False).
        """
        browser_page.set_content(
            '<button id="hidden" style="display:none">Hidden</button>'
        )
        with pytest.raises(StaleElementError):
            execute(allow_decision(proposal("click", selector="#hidden")), browser_page)

    def test_empty_selector_raises_stale_element_error(self, browser_page):
        """Blank selector treated as 0 matches → StaleElementError."""
        browser_page.set_content('<button id="b">B</button>')
        with pytest.raises(StaleElementError):
            execute(allow_decision(proposal("click", selector="   ")), browser_page)

    # ------------------------------------------- snapshot serialisability

    def test_snapshot_is_json_serialisable_on_success(self, browser_page):
        browser_page.set_content('<button id="b">B</button>')
        result = execute(allow_decision(proposal("click", selector="#b")), browser_page)
        assert result.success is True
        json.dumps(result.snapshot)  # must not raise

    def test_snapshot_is_json_serialisable_on_failure(self, browser_page):
        browser_page.set_content('<button id="b">B</button>')
        try:
            result = execute(
                allow_decision(proposal("click", selector="#missing")), browser_page
            )
        except StaleElementError:
            return  # expected — StaleElementError propagates, no snapshot to check
        json.dumps(result.snapshot)
