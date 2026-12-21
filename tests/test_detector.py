"""
tests/test_detector.py

Focused unit and Playwright integration tests for backend/detector.py.

Covers:
- Unit tests (no browser required):
  - scan_page() returns list[PageElement] from navigator.py
  - All 6 fields populated accurately (selector, kind, text, name, checked, visible)
  - Missing text/name/optional attributes handled safely
  - checked is bool for checkboxes and None for all other element kinds
  - Hidden / invalid / unknown-kind records are filtered out
  - page=None raises ValueError
  - Integration with navigator.propose()
- Playwright integration tests (executed when playwright + Chromium are installed):
  - Scans button, link, checkbox, input, textarea, select
  - Captures checkbox checked / unchecked state and None for other kinds
  - Excludes hidden elements (display:none, visibility:hidden, opacity:0,
    hidden attr, input[type="hidden"], zero-size, hidden ancestor, disabled)
  - Generates unique CSS selectors even for identical twin buttons without IDs
  - Resolves labels (aria-label, label[for], wrapping label, placeholder)
  - Safely handles duplicate IDs, missing attributes, and untrusted page scripts
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest

from detector import (
    DarkPatternFinding,
    DarkPatternType,
    detect_dark_patterns,
    scan_page,
)
from navigator import PageElement, propose


try:
    from playwright.sync_api import sync_playwright
    _HAS_PLAYWRIGHT = True
except ImportError:
    _HAS_PLAYWRIGHT = False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class _FakePage:
    """Minimal stand-in for Playwright's Page.evaluate() in unit tests."""

    def __init__(self, payload):
        self.payload = payload
        self.last_script = None

    def evaluate(self, script):
        self.last_script = script
        return self.payload


@pytest.fixture(scope="module")
def browser_page():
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
# Unit tests (no browser required)
# ---------------------------------------------------------------------------

class TestScanPageUnit:

    def test_none_page_raises_value_error(self):
        with pytest.raises(ValueError, match="page"):
            scan_page(None)

    def test_non_list_evaluate_result_returns_empty_list(self):
        assert scan_page(_FakePage(None)) == []
        assert scan_page(_FakePage({"selector": "#a"})) == []

    def test_returns_navigator_page_element_instances(self):
        fake = _FakePage([
            {
                "selector": "#cancel-btn",
                "kind": "button",
                "text": "Cancel subscription",
                "name": "cancel",
                "checked": None,
                "visible": True,
            }
        ])
        result = scan_page(fake)
        assert len(result) == 1
        assert isinstance(result[0], PageElement)
        assert result[0] == PageElement(
            selector="#cancel-btn",
            kind="button",
            text="Cancel subscription",
            name="cancel",
            checked=None,
            visible=True,
        )

    def test_checked_rules_by_kind(self):
        fake = _FakePage([
            {"selector": "#cb1", "kind": "checkbox", "text": "Ads", "name": "ads", "checked": True, "visible": True},
            {"selector": "#cb2", "kind": "checkbox", "text": "Analytics", "name": "an", "checked": False, "visible": True},
            {"selector": "#btn", "kind": "button", "text": "Save", "name": "", "checked": True, "visible": True},
            {"selector": "#lnk", "kind": "link", "text": "Help", "name": "", "checked": False, "visible": True},
            {"selector": "#inp", "kind": "input", "text": "Email", "name": "email", "checked": True, "visible": True},
            {"selector": "#ta", "kind": "textarea", "text": "Reason", "name": "reason", "checked": False, "visible": True},
            {"selector": "#sel", "kind": "select", "text": "Plan", "name": "plan", "checked": True, "visible": True},
        ])
        result = scan_page(fake)
        by_sel = {e.selector: e for e in result}

        assert by_sel["#cb1"].checked is True
        assert by_sel["#cb2"].checked is False
        for sel in ("#btn", "#lnk", "#inp", "#ta", "#sel"):
            assert by_sel[sel].checked is None

    def test_handles_missing_text_name_and_optional_fields(self):
        fake = _FakePage([
            {"selector": "input", "kind": "input", "visible": True},
            {"selector": "button", "kind": "button", "text": None, "name": None, "visible": True},
        ])
        result = scan_page(fake)
        assert len(result) == 2
        assert result[0].text == ""
        assert result[0].name == ""
        assert result[0].checked is None
        assert result[0].visible is True
        assert result[1].text == ""
        assert result[1].name == ""

    def test_filters_hidden_and_invalid_records(self):
        fake = _FakePage([
            "not-a-dict",
            {"selector": "", "kind": "button", "text": "Bad", "visible": True},
            {"selector": "#unknown", "kind": "div", "text": "Unknown", "visible": True},
            {"selector": "#hidden", "kind": "button", "text": "Hidden", "visible": False},
            {"selector": "#ok", "kind": "button", "text": "OK", "visible": True},
        ])
        result = scan_page(fake)
        assert [e.selector for e in result] == ["#ok"]

    def test_output_compatible_with_navigator_propose(self):
        fake = _FakePage([
            {"selector": "#cancel", "kind": "button", "text": "Cancel subscription", "name": "", "checked": None, "visible": True},
            {"selector": "#ads", "kind": "checkbox", "text": "Advertising cookies", "name": "ads", "checked": True, "visible": True},
        ])
        elements = scan_page(fake)
        proposals = propose("Cancel my subscription", elements)
        assert len(proposals) >= 1
        assert proposals[0].selector == "#cancel"


# ---------------------------------------------------------------------------
# Playwright integration tests (live Chromium DOM)
# ---------------------------------------------------------------------------

class TestScanPagePlaywright:

    def test_scans_all_six_element_kinds(self, browser_page):
        browser_page.set_content("""
        <html><body>
          <button id="b1" name="go">Continue</button>
          <a id="l1" href="/settings">Account settings</a>
          <label><input id="c1" type="checkbox" name="ads" checked> Advertising</label>
          <label><input id="c2" type="checkbox" name="perf"> Performance</label>
          <label for="i1">Email</label>
          <input id="i1" type="email" name="user_email">
          <textarea id="t1" name="notes" placeholder="Reason"></textarea>
          <label for="s1">Country</label>
          <select id="s1" name="country"><option value="in">India</option></select>
          <input id="sub1" type="submit" name="submit_btn" value="Send form">
        </body></html>
        """)

        elements = scan_page(browser_page)
        by_sel = {e.selector: e for e in elements}

        assert by_sel["#b1"].kind == "button"
        assert by_sel["#b1"].text == "Continue"
        assert by_sel["#b1"].name == "go"
        assert by_sel["#b1"].checked is None
        assert by_sel["#b1"].visible is True

        assert by_sel["#l1"].kind == "link"
        assert by_sel["#l1"].text == "Account settings"
        assert by_sel["#l1"].checked is None

        assert by_sel["#c1"].kind == "checkbox"
        assert by_sel["#c1"].text == "Advertising"
        assert by_sel["#c1"].name == "ads"
        assert by_sel["#c1"].checked is True

        assert by_sel["#c2"].kind == "checkbox"
        assert by_sel["#c2"].text == "Performance"
        assert by_sel["#c2"].checked is False

        assert by_sel["#i1"].kind == "input"
        assert by_sel["#i1"].text == "Email"
        assert by_sel["#i1"].name == "user_email"
        assert by_sel["#i1"].checked is None

        assert by_sel["#t1"].kind == "textarea"
        assert by_sel["#t1"].text == "Reason"
        assert by_sel["#t1"].name == "notes"
        assert by_sel["#t1"].checked is None

        assert by_sel["#s1"].kind == "select"
        assert by_sel["#s1"].text == "Country"
        assert by_sel["#s1"].name == "country"
        assert by_sel["#s1"].checked is None

        assert by_sel["#sub1"].kind == "button"
        assert by_sel["#sub1"].text == "Send form"
        assert by_sel["#sub1"].checked is None

    def test_excludes_hidden_and_disabled_elements(self, browser_page):
        browser_page.set_content("""
        <html><body>
          <button id="visible">Visible</button>
          <button id="disp-none" style="display:none">Hidden 1</button>
          <button id="vis-hidden" style="visibility:hidden">Hidden 2</button>
          <button id="opacity-zero" style="opacity:0">Hidden 3</button>
          <button id="attr-hidden" hidden>Hidden 4</button>
          <button id="zero-size" style="width:0;height:0;padding:0;border:0;overflow:hidden">Hidden 5</button>
          <div style="display:none"><button id="nested-hidden">Hidden 6</button></div>
          <input id="type-hidden" type="hidden" name="token" value="abc">
          <button id="disabled-btn" disabled>Disabled</button>
        </body></html>
        """)

        elements = scan_page(browser_page)
        selectors = {e.selector for e in elements}

        assert selectors == {"#visible"}
        assert elements[0].visible is True

    def test_generates_unique_selectors_for_identical_buttons_and_duplicate_ids(self, browser_page):
        browser_page.set_content("""
        <html><body>
          <div>
            <button>Click me</button>
            <button>Click me</button>
            <button id="dup">Same ID</button>
            <button id="dup">Same ID</button>
          </div>
        </body></html>
        """)

        elements = scan_page(browser_page)
        assert len(elements) == 4
        selectors = [e.selector for e in elements]
        assert len(set(selectors)) == 4

        for el in elements:
            assert browser_page.locator(el.selector).count() == 1

    def test_handles_aria_roles_missing_attributes_and_untrusted_handlers(self, browser_page):
        browser_page.set_content("""
        <html><body>
          <button onclick="window.__veto_clicked = true"></button>
          <div role="button" aria-label="Close banner">×</div>
          <div role="checkbox" aria-checked="true" aria-label="Tracking" style="width:16px;height:16px"></div>
          <a href="/privacy" aria-label="Privacy policy" style="display:inline-block;width:16px;height:16px"></a>
          <input type="text">
        </body></html>
        """)

        elements = scan_page(browser_page)
        assert len(elements) == 5

        by_text = {e.text: e for e in elements if e.text}
        assert by_text["Close banner"].kind == "button"
        assert by_text["Tracking"].kind == "checkbox"
        assert by_text["Tracking"].checked is True
        assert by_text["Privacy policy"].kind == "link"

        unlabeled = [e for e in elements if e.text == ""]
        assert {e.kind for e in unlabeled} == {"button", "input"}
        assert all(e.name == "" for e in unlabeled)

        assert browser_page.evaluate("() => Boolean(window.__veto_clicked)") is False


# ---------------------------------------------------------------------------
# Dark pattern detector unit tests (no browser required)
# ---------------------------------------------------------------------------

class TestDetectDarkPatterns:

    def test_empty_elements_returns_empty_list(self):
        assert detect_dark_patterns([]) == []

    def test_returns_structured_findings(self):
        el = PageElement("#keep", "button", "Keep my plan — 50% off")
        findings = detect_dark_patterns([el])
        assert len(findings) >= 1
        assert all(isinstance(f, DarkPatternFinding) for f in findings)
        finding = findings[0]
        assert finding.pattern_type == DarkPatternType.RETENTION_OFFER
        assert finding.element == el
        assert finding.explanation
        assert finding.severity in {"low", "medium", "high"}
        assert finding.matched_phrase

    def test_detects_confirm_shaming(self):
        el = PageElement("#decline", "button", "No thanks, I hate saving money")
        findings = detect_dark_patterns([el])
        types = {f.pattern_type for f in findings}
        assert DarkPatternType.CONFIRM_SHAMING in types

    def test_detects_pre_selected_optional_consent_checkbox(self):
        el = PageElement("#ads", "checkbox", "Advertising cookies", name="ads", checked=True)
        findings = detect_dark_patterns([el])
        assert len(findings) == 1
        assert findings[0].pattern_type == DarkPatternType.PRE_SELECTED_CONSENT
        assert findings[0].element == el

    def test_ignores_unchecked_and_necessary_checkboxes(self):
        elements = [
            PageElement("#ads-off", "checkbox", "Advertising cookies", checked=False),
            PageElement("#nec", "checkbox", "Strictly necessary cookies", checked=True),
        ]
        assert detect_dark_patterns(elements) == []

    def test_detects_fake_urgency_phrase_and_timer(self):
        elements = [
            PageElement("#urg", "button", "Last chance — offer expires soon"),
            PageElement("#timer", "button", "Offer expires in 04:59"),
        ]
        findings = detect_dark_patterns(elements)
        by_sel = {f.element.selector: f.pattern_type for f in findings}
        assert by_sel["#urg"] == DarkPatternType.FAKE_URGENCY
        assert by_sel["#timer"] == DarkPatternType.FAKE_URGENCY

    def test_detects_retention_offer(self):
        elements = [
            PageElement("#keep", "button", "Keep my plan — 50% off"),
            PageElement("#stay", "button", "Do not cancel"),
        ]
        findings = detect_dark_patterns(elements)
        selectors = {
            f.element.selector
            for f in findings
            if f.pattern_type == DarkPatternType.RETENTION_OFFER
        }
        assert selectors == {"#keep", "#stay"}

    def test_detects_misleading_consent(self):
        el = PageElement("#accept", "button", "Accept all cookies")
        findings = detect_dark_patterns([el])
        types = {f.pattern_type for f in findings}
        assert DarkPatternType.MISLEADING_CONSENT in types

    def test_normal_elements_produce_no_findings(self):
        elements = [
            PageElement("#acct", "link", "Account settings"),
            PageElement("#cancel", "button", "Cancel subscription"),
            PageElement("#reject", "button", "Reject all"),
            PageElement("#email", "input", "Email address", name="email"),
        ]
        assert detect_dark_patterns(elements) == []

    def test_ignores_invisible_elements(self):
        el = PageElement("#hidden-keep", "button", "Keep my plan", visible=False)
        assert detect_dark_patterns([el]) == []

    def test_deduplicates_same_pattern_per_element_but_allows_multiple_distinct_patterns(self):
        el = PageElement("#combo", "button", "Keep my plan — 50% off, limited time offer")
        findings = detect_dark_patterns([el])
        types = [f.pattern_type for f in findings]
        assert DarkPatternType.RETENTION_OFFER in types
        assert DarkPatternType.FAKE_URGENCY in types
        assert len(types) == len(set(types))

    def test_handles_empty_text_and_name_safely(self):
        elements = [
            PageElement("#empty-btn", "button", "", name=""),
            PageElement("#empty-cb", "checkbox", "", name="", checked=True),
        ]
        assert detect_dark_patterns(elements) == []

    def test_streamly_cancel_screen_elements_detected(self):
        elements = [
            PageElement("#nav-account-settings", "link", "Account settings"),
            PageElement("#keep-plan-btn", "button", "Keep my plan — 50% off"),
            PageElement("#do-not-cancel-btn", "button", "Do not cancel"),
            PageElement("#continue-cancellation-btn", "button", "Continue cancellation"),
        ]
        findings = detect_dark_patterns(elements)
        flagged = {(f.element.selector, f.pattern_type) for f in findings}
        assert ("#keep-plan-btn", DarkPatternType.RETENTION_OFFER) in flagged
        assert ("#do-not-cancel-btn", DarkPatternType.RETENTION_OFFER) in flagged
        assert all(f.element.selector != "#continue-cancellation-btn" for f in findings)
