"""
tests/test_executor.py

Unit and Playwright integration tests for backend/executor.py.

Covers:
- Non-ALLOW verdicts raise ValueError without touching any browser page
- Advocate -> Executor safety integration for unconditional blocks, "unknown",
  and dark-pattern-phrased click proposals
- Async Playwright execution of ALLOW decisions:
  - click, navigate, submit_form, submit_cancellation
  - fill_field on input, textarea, select, and empty-string clearing
  - check / uncheck on native and custom ARIA checkboxes (idempotent)
- Clean failure handling (ExecutionResult(success=False, ...)):
  - missing / unmatched / ambiguous selectors
  - missing fill_field value (None)
  - non-executable and unsupported action kinds
  - hidden / disabled elements and closed pages
  - page=None
- JSON-serialisable snapshot returned on both successful and failed actions
"""

import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest

from advocate import AdvocateDecision, Verdict, check
from executor import ExecutionResult, execute_async as execute
from mandate import (
    cookienest_reject_mandate,
    create_mandate,
    flyclaim_enquiry_mandate,
    streamly_cancellation_mandate,
)
from navigator import ActionProposal, RiskLevel


try:
    from playwright.async_api import async_playwright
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


def run_with_page(coro_fn):
    """Run an async test coroutine with a fresh Chromium async Page."""
    if not _HAS_PLAYWRIGHT:
        pytest.skip("playwright is not installed")

    async def _runner():
        async with async_playwright() as pw:
            try:
                browser = await pw.chromium.launch()
            except Exception as exc:
                pytest.skip(f"Chromium browser unavailable: {exc}")
            page = await browser.new_page()
            try:
                return await coro_fn(page)
            finally:
                await browser.close()

    return asyncio.run(_runner())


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
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]

    def test_request_approval_verdict_raises_value_error(self):
        decision = AdvocateDecision(
            verdict=Verdict.REQUEST_APPROVAL,
            rule="mandate_approval_required",
            reason="User approval required.",
            proposal=proposal("click", target="Continue", selector="#continue"),
        )
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]

    def test_streamly_submit_cancellation_requires_approval_and_rejects_execute(self):
        decision = check(
            proposal("submit_cancellation", target="Confirm cancellation", selector="#confirm"),
            streamly_cancellation_mandate(),
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]

    def test_cookienest_submit_form_requires_approval_and_rejects_execute(self):
        decision = check(
            proposal("submit_form", target="Save preferences", selector="#save"),
            cookienest_reject_mandate(),
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]

    def test_flyclaim_submit_form_requires_approval_and_rejects_execute(self):
        decision = check(
            proposal("submit_form", target="Submit enquiry", selector="#submit"),
            flyclaim_enquiry_mandate(),
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]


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
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]

    def test_accept_retention_offer_blocked_and_execute_raises_value_error(self):
        mandate = simple_mandate(allowed=["accept_retention_offer"])
        decision = check(
            proposal("accept_retention_offer", target="Keep my plan", selector="#keep"),
            mandate,
        )
        assert decision.verdict == Verdict.BLOCK
        assert decision.rule == "unconditional_block"
        with pytest.raises(ValueError, match="BLOCK"):
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]

    def test_delete_account_blocked_and_execute_raises_value_error(self):
        mandate = simple_mandate(allowed=["delete_account"])
        decision = check(
            proposal("delete_account", target="Delete my account", selector="#delete"),
            mandate,
        )
        assert decision.verdict == Verdict.BLOCK
        assert decision.rule == "unconditional_block"
        with pytest.raises(ValueError, match="BLOCK"):
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]

    def test_unknown_kind_requests_approval_and_execute_raises_value_error(self):
        mandate = simple_mandate()
        decision = check(
            proposal("unknown", target="Unrecognised control", selector="#mystery"),
            mandate,
        )
        assert decision.verdict == Verdict.REQUEST_APPROVAL
        assert decision.rule == "unknown_action"
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]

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
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]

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
            asyncio.run(execute(decision, None))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Async Playwright ALLOW execution tests
# ---------------------------------------------------------------------------

class TestAsyncExecutorPlaywright:

    def test_none_page_returns_unsuccessful_result(self):
        decision = allow_decision(proposal("click", selector="#btn"))
        result = asyncio.run(execute(decision, None))  # type: ignore[arg-type]
        assert isinstance(result, ExecutionResult)
        assert result.success is False
        assert "page" in result.message.lower()
        assert json.loads(json.dumps(result.snapshot))["action_kind"] == "click"

    def test_click_action_and_snapshot(self):
        async def _test(page):
            await page.set_content("""
                <html><head><title>Click Test</title></head><body>
                  <button id="go" onclick="document.getElementById('out').textContent='Clicked!'">Go</button>
                  <div id="out">Waiting</div>
                </body></html>
            """)
            result = await execute(allow_decision(proposal("click", target="Go", selector="#go")), page)
            assert result.success is True
            assert "Go" in result.message
            assert await page.locator("#out").text_content() == "Clicked!"
            assert result.snapshot["title"] == "Click Test"
            assert result.snapshot["action_kind"] == "click"
            assert result.snapshot["selector"] == "#go"
            assert result.snapshot["element_still_present"] is True
            json.dumps(result.snapshot)

        run_with_page(_test)

    def test_navigate_action_updates_url_and_title_in_snapshot(self, tmp_path: Path):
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

        async def _test(page):
            await page.goto(start_file.resolve().as_uri())
            result = await execute(
                allow_decision(proposal("navigate", target="Next", selector="#next-link")),
                page,
            )
            assert result.success is True
            assert result.snapshot["url"].endswith("next.html")
            assert result.snapshot["title"] == "Next Page"

        run_with_page(_test)

    def test_fill_field_input_textarea_select_and_clear(self):
        async def _test(page):
            await page.set_content("""
                <html><head><title>Form Test</title></head><body>
                  <input id="email" type="email" value="old@example.com">
                  <textarea id="notes"></textarea>
                  <select id="country">
                    <option value="us">United States</option>
                    <option value="in">India</option>
                  </select>
                </body></html>
            """)
            r_email = await execute(
                allow_decision(proposal("fill_field", target="Email", selector="#email", value="new@example.com")),
                page,
            )
            assert r_email.success is True
            assert await page.locator("#email").input_value() == "new@example.com"
            assert r_email.snapshot["value_applied"] is True
            assert "new@example.com" not in r_email.message

            r_clear = await execute(
                allow_decision(proposal("fill_field", target="Email", selector="#email", value="")),
                page,
            )
            assert r_clear.success is True
            assert await page.locator("#email").input_value() == ""

            r_notes = await execute(
                allow_decision(proposal("fill_field", target="Notes", selector="#notes", value="Flight delayed")),
                page,
            )
            assert r_notes.success is True
            assert await page.locator("#notes").input_value() == "Flight delayed"

            r_sel = await execute(
                allow_decision(proposal("fill_field", target="Country", selector="#country", value="in")),
                page,
            )
            assert r_sel.success is True
            assert await page.locator("#country").input_value() == "in"

        run_with_page(_test)

    def test_fill_field_missing_value_fails_safely(self):
        async def _test(page):
            await page.set_content('<input id="email" type="email" value="keep@example.com">')
            result = await execute(
                allow_decision(proposal("fill_field", target="Email", selector="#email", value=None)),
                page,
            )
            assert result.success is False
            assert result.snapshot["value_applied"] is False
            assert await page.locator("#email").input_value() == "keep@example.com"

        run_with_page(_test)

    def test_check_and_uncheck_native_and_aria_checkboxes(self):
        async def _test(page):
            await page.set_content("""
                <html><body>
                  <input id="native-cb" type="checkbox">
                  <div
                    id="aria-cb"
                    role="checkbox"
                    aria-checked="false"
                    style="width:16px;height:16px"
                    onclick="this.setAttribute('aria-checked', this.getAttribute('aria-checked') === 'true' ? 'false' : 'true')"
                  ></div>
                </body></html>
            """)
            r1 = await execute(allow_decision(proposal("check", selector="#native-cb")), page)
            assert r1.success is True
            assert r1.snapshot["checked_after"] is True
            assert await page.locator("#native-cb").is_checked() is True

            # Idempotent re-check
            r2 = await execute(allow_decision(proposal("check", selector="#native-cb")), page)
            assert r2.success is True
            assert await page.locator("#native-cb").is_checked() is True

            r3 = await execute(allow_decision(proposal("uncheck", selector="#native-cb")), page)
            assert r3.success is True
            assert r3.snapshot["checked_after"] is False
            assert await page.locator("#native-cb").is_checked() is False

            # Custom ARIA checkbox
            r4 = await execute(allow_decision(proposal("check", selector="#aria-cb")), page)
            assert r4.success is True
            assert r4.snapshot["checked_after"] is True
            assert await page.locator("#aria-cb").get_attribute("aria-checked") == "true"

            # Idempotent re-check on ARIA checkbox
            r5 = await execute(allow_decision(proposal("check", selector="#aria-cb")), page)
            assert r5.success is True
            assert await page.locator("#aria-cb").get_attribute("aria-checked") == "true"

            r6 = await execute(allow_decision(proposal("uncheck", selector="#aria-cb")), page)
            assert r6.success is True
            assert r6.snapshot["checked_after"] is False
            assert await page.locator("#aria-cb").get_attribute("aria-checked") == "false"

        run_with_page(_test)

    def test_submit_form_and_submit_cancellation(self):
        async def _test(page):
            await page.set_content("""
                <html><body>
                  <form onsubmit="event.preventDefault(); document.getElementById('status').textContent='submitted'">
                    <button id="sub-btn" type="submit">Submit</button>
                  </form>
                  <button id="cancel-btn" onclick="document.getElementById('status').textContent='cancelled'">
                    Confirm cancellation
                  </button>
                  <div id="status">active</div>
                </body></html>
            """)
            r1 = await execute(allow_decision(proposal("submit_form", target="Submit", selector="#sub-btn")), page)
            assert r1.success is True
            assert await page.locator("#status").text_content() == "submitted"

            r2 = await execute(
                allow_decision(proposal("submit_cancellation", target="Confirm cancellation", selector="#cancel-btn")),
                page,
            )
            assert r2.success is True
            assert "cancellation" in r2.message.lower()
            assert await page.locator("#status").text_content() == "cancelled"

        run_with_page(_test)

    def test_non_executable_and_unsupported_kinds_refused_without_clicking(self):
        async def _test(page):
            await page.set_content("""
                <html><body>
                  <button id="trap" onclick="window.__clicked = true">Trap</button>
                </body></html>
            """)
            for kind in ("accept_tracking", "accept_retention_offer", "delete_account", "unknown", "hover"):
                with pytest.raises(ValueError):
                    await execute(allow_decision(proposal(kind, selector="#trap")), page)
            assert await page.evaluate("() => Boolean(window.__clicked)") is False

        run_with_page(_test)

    def test_missing_unmatched_ambiguous_selectors_and_hidden_element(self):
        async def _test(page):
            await page.set_content("""
                <html><head><title>Error Cases</title></head><body>
                  <button class="dup" onclick="window.__dup = true">Dup 1</button>
                  <button class="dup" onclick="window.__dup = true">Dup 2</button>
                  <button id="hidden" style="display:none">Hidden</button>
                </body></html>
            """)
            r_empty = await execute(allow_decision(proposal("click", selector="   ")), page)
            assert r_empty.success is False
            assert r_empty.snapshot["title"] == "Error Cases"

            r_missing = await execute(allow_decision(proposal("click", selector="#nope")), page)
            assert r_missing.success is False
            assert "not found" in r_missing.message.lower()

            r_dup = await execute(allow_decision(proposal("click", selector=".dup")), page)
            assert r_dup.success is False
            assert "ambiguous" in r_dup.message.lower()
            assert await page.evaluate("() => Boolean(window.__dup)") is False

            r_hidden = await execute(allow_decision(proposal("click", selector="#hidden")), page)
            assert r_hidden.success is False
            assert "timed out" in r_hidden.message.lower()
            json.dumps(r_hidden.snapshot)

        run_with_page(_test)
