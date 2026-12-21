"""
executor.py — VETO Member 2

Performs approved browser actions through Playwright (async API).

Contract
--------
async def execute(decision: AdvocateDecision, page: Page) -> ExecutionResult

The Executor MUST:
- Accept `decision` as the first argument and Playwright `page` as the second.
- Execute browser actions strictly on the supplied `page` (never launch a browser
  or create a new page).
- Only accept decisions with verdict == Verdict.ALLOW.
- Raise ValueError if called with BLOCK or REQUEST_APPROVAL.
- Return an ExecutionResult with success, a clear human-readable message, and a
  JSON-serialisable post-action snapshot.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from advocate import AdvocateDecision, Verdict
from navigator import ActionProposal


DEFAULT_TIMEOUT_MS = 5000

_EXECUTABLE_KINDS: frozenset[str] = frozenset({
    "click",
    "navigate",
    "fill_field",
    "check",
    "uncheck",
    "submit_form",
    "submit_cancellation",
})

_NON_EXECUTABLE_KINDS: frozenset[str] = frozenset({
    "accept_tracking",
    "accept_retention_offer",
    "delete_account",
    "unknown",
})


@dataclass
class ExecutionResult:
    """
    Result of one browser action.

    Fields
    ------
    success  : True if the browser action completed without error.
    message  : Human-readable outcome description.
    snapshot : Optional page state after action (e.g. current URL, page title).
    """
    success: bool
    message: str
    snapshot: dict = None  # type: ignore[assignment]


async def _capture_snapshot(
    page: Optional[Page],
    proposal: ActionProposal,
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Capture a best-effort, JSON-serialisable snapshot of the page state."""
    snapshot: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "url": "",
        "title": "",
        "action_kind": proposal.kind,
        "selector": proposal.selector,
    }

    if page is not None:
        try:
            snapshot["url"] = page.url or ""
        except Exception:
            snapshot["url"] = ""

        try:
            snapshot["title"] = await page.title()
        except Exception:
            snapshot["title"] = ""

        if isinstance(proposal.selector, str) and proposal.selector.strip():
            try:
                snapshot["element_still_present"] = (
                    await page.locator(proposal.selector).count() > 0
                )
            except Exception:
                snapshot["element_still_present"] = False

    if extra:
        snapshot.update(extra)

    return snapshot


async def execute(decision: AdvocateDecision, page: Page) -> ExecutionResult:
    """
    Carry out the browser action described in decision.proposal on the supplied
    Playwright async Page.

    Parameters
    ----------
    decision : An AdvocateDecision with verdict == Verdict.ALLOW.
    page     : Active Playwright async Page object.

    Raises
    ------
    ValueError : If decision.verdict is not Verdict.ALLOW.

    Returns
    -------
    ExecutionResult
    """
    if decision.verdict != Verdict.ALLOW:
        raise ValueError(
            f"Executor received a non-ALLOW decision ({decision.verdict}). "
            "Only ALLOW decisions may be executed."
        )

    proposal = decision.proposal
    kind = proposal.kind
    target = proposal.target or proposal.selector or kind
    selector = proposal.selector

    if page is None:
        return ExecutionResult(
            success=False,
            message="Cannot execute action: no active Playwright page was supplied.",
            snapshot=await _capture_snapshot(None, proposal),
        )

    if kind in _NON_EXECUTABLE_KINDS:
        return ExecutionResult(
            success=False,
            message=(
                f"Refused to execute non-executable action kind '{kind}' "
                f"on '{target}'."
            ),
            snapshot=await _capture_snapshot(page, proposal),
        )

    if kind not in _EXECUTABLE_KINDS:
        return ExecutionResult(
            success=False,
            message=f"Unsupported action kind '{kind}' on '{target}'.",
            snapshot=await _capture_snapshot(page, proposal),
        )

    if not isinstance(selector, str) or not selector.strip():
        return ExecutionResult(
            success=False,
            message=f"Cannot execute '{kind}' on '{target}': selector is missing.",
            snapshot=await _capture_snapshot(page, proposal),
        )

    try:
        locator = page.locator(selector)
        match_count = await locator.count()

        if match_count == 0:
            return ExecutionResult(
                success=False,
                message=(
                    f"Element not found for '{kind}' on '{target}' "
                    f"(selector: '{selector}')."
                ),
                snapshot=await _capture_snapshot(page, proposal),
            )

        if match_count > 1:
            return ExecutionResult(
                success=False,
                message=(
                    f"Ambiguous selector '{selector}' matched {match_count} elements "
                    f"for '{kind}' on '{target}'. Refusing to act."
                ),
                snapshot=await _capture_snapshot(page, proposal),
            )

        if kind in ("click", "navigate", "submit_form", "submit_cancellation"):
            await locator.click(timeout=DEFAULT_TIMEOUT_MS)
            messages = {
                "click": f"Clicked '{target}'.",
                "navigate": f"Navigated via '{target}'.",
                "submit_form": f"Submitted form using '{target}'.",
                "submit_cancellation": f"Executed cancellation confirmation on '{target}'.",
            }
            return ExecutionResult(
                success=True,
                message=messages[kind],
                snapshot=await _capture_snapshot(page, proposal),
            )

        if kind == "fill_field":
            if proposal.value is None:
                return ExecutionResult(
                    success=False,
                    message=(
                        f"Cannot execute 'fill_field' on '{target}': "
                        "proposal.value is None."
                    ),
                    snapshot=await _capture_snapshot(
                        page, proposal, {"value_applied": False}
                    ),
                )

            tag = await locator.evaluate("el => el.tagName.toLowerCase()")
            value_str = str(proposal.value)

            if tag == "select":
                await locator.select_option(value_str, timeout=DEFAULT_TIMEOUT_MS)
            elif tag in ("input", "textarea"):
                await locator.fill(value_str, timeout=DEFAULT_TIMEOUT_MS)
            else:
                return ExecutionResult(
                    success=False,
                    message=(
                        f"Cannot execute 'fill_field' on '{target}': "
                        f"unsupported element <{tag}>."
                    ),
                    snapshot=await _capture_snapshot(
                        page, proposal, {"value_applied": False}
                    ),
                )

            return ExecutionResult(
                success=True,
                message=f"Filled field '{target}'.",
                snapshot=await _capture_snapshot(
                    page, proposal, {"value_applied": True}
                ),
            )

        # check / uncheck
        elem_info = await locator.evaluate(
            """el => ({
                tag: el.tagName.toLowerCase(),
                type: (el.getAttribute('type') || '').toLowerCase(),
                role: (el.getAttribute('role') || '').toLowerCase(),
                ariaChecked: (el.getAttribute('aria-checked') || '').toLowerCase()
            })"""
        )

        is_native_checkbox = (
            elem_info["tag"] == "input" and elem_info["type"] == "checkbox"
        )
        is_aria_checkbox = elem_info["role"] == "checkbox"

        if is_native_checkbox:
            if kind == "check":
                await locator.check(timeout=DEFAULT_TIMEOUT_MS)
                message = f"Checked '{target}'."
            else:
                await locator.uncheck(timeout=DEFAULT_TIMEOUT_MS)
                message = f"Unchecked '{target}'."
            checked_after = await locator.is_checked()
        elif is_aria_checkbox:
            currently_checked = elem_info["ariaChecked"] == "true"
            if kind == "check":
                if not currently_checked:
                    await locator.click(timeout=DEFAULT_TIMEOUT_MS)
                message = f"Checked '{target}'."
            else:
                if currently_checked:
                    await locator.click(timeout=DEFAULT_TIMEOUT_MS)
                message = f"Unchecked '{target}'."
            aria_after = (await locator.get_attribute("aria-checked") or "").lower()
            checked_after = aria_after == "true"
        else:
            return ExecutionResult(
                success=False,
                message=(
                    f"Cannot execute '{kind}' on '{target}': "
                    f"element <{elem_info['tag']}> is not a checkbox."
                ),
                snapshot=await _capture_snapshot(page, proposal),
            )

        return ExecutionResult(
            success=True,
            message=message,
            snapshot=await _capture_snapshot(
                page, proposal, {"checked_after": checked_after}
            ),
        )

    except PlaywrightTimeoutError:
        return ExecutionResult(
            success=False,
            message=(
                f"Timed out while executing '{kind}' on '{target}' "
                f"(selector: '{selector}')."
            ),
            snapshot=await _capture_snapshot(page, proposal),
        )
    except PlaywrightError as exc:
        return ExecutionResult(
            success=False,
            message=(
                f"Browser error while executing '{kind}' on '{target}': {exc}"
            ),
            snapshot=await _capture_snapshot(page, proposal),
        )
