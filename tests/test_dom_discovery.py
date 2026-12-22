"""
Tests for dynamic DOM discovery, generic task input binding, generic outcome
verification, and Wikipedia workflow registration.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import advocate
import dom_discovery
import executor
import main
import mandate
import navigator
import verifier


def test_wikipedia_mandate_and_workflow_registered():
    m = mandate.wikipedia_research_mandate()
    assert "Playwright" in m.goal
    assert "fill_field" in m.allowed_actions
    assert "submit_form" in m.approval_required_actions
    assert "purchase" in m.forbidden_actions

    wfs = main.list_workflows()["workflows"]
    wiki = next((w for w in wfs if w["site"] == "wikipedia"), None)
    assert wiki is not None
    assert wiki["is_real_site"] is True
    assert wiki["default_inputs"]["search_query"] == "Playwright (software)"


def test_navigator_task_inputs_and_advocate_gate():
    m = mandate.wikipedia_research_mandate()
    elements = [
        navigator.PageElement(
            selector="#searchInput",
            kind="input",
            text="Search Wikipedia",
            name="search",
        ),
        navigator.PageElement(
            selector="button[type='submit']",
            kind="button",
            text="Search",
            name="go",
        ),
    ]
    proposals = navigator.propose(
        m.goal,
        elements,
        task_inputs={"search_query": "Playwright (software)"},
    )
    fill_prop = next(p for p in proposals if p.kind == "fill_field")
    submit_prop = next(p for p in proposals if p.kind == "submit_form")

    assert fill_prop.value == "Playwright (software)"
    assert advocate.check(fill_prop, m).verdict == advocate.Verdict.ALLOW
    assert advocate.check(submit_prop, m).verdict == advocate.Verdict.REQUEST_APPROVAL


@pytest.mark.anyio
async def test_discover_page_modal_scoping_hidden_filtering_and_dynamic_mutation():
    html = """
    <!doctype html>
    <html>
      <head><title>Wikipedia Mock Fixture</title></head>
      <body>
        <main>
          <h1>Search results</h1>
          <form role="search">
            <label for="q">Search Wikipedia</label>
            <input id="q" name="search" type="search" />
            <input id="ns0" name="ns0" type="checkbox" checked />
            <label for="ns0">(Article)</label>
            <button id="submit-btn" type="submit">Search</button>
          </form>
          <button id="hidden-btn" style="display:none">Hidden Action</button>
          <a id="bg-link" href="/wiki/Background">Background Link</a>
        </main>
        <div id="modal" role="dialog" aria-modal="true">
          <button id="modal-close">Close dialog</button>
        </div>
      </body>
    </html>
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(html)

        # 1. With open modal, discovery scopes strictly to the modal
        snap_modal = await dom_discovery.discover_page_async(page, goal="Search Wikipedia")
        assert snap_modal.active_dialog is True
        assert [e.selector for e in snap_modal.elements] == ["#modal-close"]

        # 2. Close modal and add a dynamic result link
        await page.evaluate(
            """() => {
                document.getElementById('modal').remove();
                const link = document.createElement('a');
                link.id = 'dynamic-article';
                link.href = '/wiki/Playwright_(software)';
                link.textContent = 'Playwright (software)';
                document.querySelector('main').appendChild(link);
            }"""
        )
        snap = await dom_discovery.discover_page_async(page, goal="Search Wikipedia for Playwright")
        selectors = {e.selector for e in snap.elements}
        assert snap.active_dialog is False
        assert "#q" in selectors
        assert "#ns0" in selectors
        assert "#submit-btn" in selectors
        assert "#dynamic-article" in selectors
        assert "#hidden-btn" not in selectors

        # 3. Verify generic outcome verifier checks actual DOM state
        exec_ok = executor.ExecutionResult(success=True, message="Navigated")
        prop = navigator.ActionProposal(
            kind="navigate",
            target="Playwright (software)",
            selector="#dynamic-article",
            reason="Open article",
            risk=navigator.RiskLevel.LOW,
        )
        vr_fail = await verifier.verify_async(
            exec_ok,
            prop,
            page,
            site_hint="wikipedia",
            expected_outcome={"heading_contains": "Playwright"},
        )
        assert vr_fail.success is False

        await page.evaluate("() => { document.querySelector('h1').textContent = 'Playwright (software)'; }")
        vr_pass = await verifier.verify_async(
            exec_ok,
            prop,
            page,
            site_hint="wikipedia",
            expected_outcome={"heading_contains": "Playwright"},
        )
        assert vr_pass.success is True

        await browser.close()
