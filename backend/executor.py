"""
executor.py — VETO Member 2

Performs approved browser actions through Playwright (both sync `execute()`
and async `execute_async()` APIs).

Pipeline position
-----------------
  Mandate → Navigator → Advocate → **Executor** → Verifier → Recorder

The Executor is the only component that touches the browser. It accepts
exactly one kind of input: an AdvocateDecision whose verdict is ALLOW.
Everything else is rejected before any browser interaction occurs.

Candidate registry
------------------
Before executing, the Executor verifies that the candidate element is still
the same element that was scanned and approved. It does this through a
per-scan registry:

    register_scan(elements: list[PageElement]) -> None
        Called by Member 3's pipeline immediately after scan_page().
        Stores every element keyed by (scan_id, candidate_id).

    execute(decision: AdvocateDecision, page) -> ExecutionResult
        Looks up the candidate from the registry.
        Re-validates it against the live page before acting.

The registry is an in-process dict. Member 3 owns the session lifecycle
and must call register_scan() after each scan_page() call, and clear_scan()
after the scan is no longer needed (e.g. page navigation).

Stale candidate handling
------------------------
If any re-validation check fails, StaleElementError is raised immediately.
There is no retry, no text-based re-resolution, and no fallback selector.
The pipeline treats StaleElementError the same as BLOCK: log it, do not
retry automatically, surface it to the user.

Chromium launch (not in this file)
------------------------------------
Member 3 owns browser/page lifecycle in `main.py` (auto-detecting bundled
Chromium or installed Chrome/Edge channels and honoring `VETO_HEADLESS`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from advocate import AdvocateDecision, Verdict
from navigator import PageElement

try:
    from playwright.async_api import Error as PlaywrightError
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError
except ImportError:  # pragma: no cover
    PlaywrightError = RuntimeError  # type: ignore[misc,assignment]
    PlaywrightTimeoutError = TimeoutError  # type: ignore[misc,assignment]


DEFAULT_TIMEOUT_MS = 5000


# ---------------------------------------------------------------------------
# Result type
# ---------------------------------------------------------------------------

@dataclass
class ExecutionResult:
    """
    Result of one browser action.

    Fields
    ------
    success  : True if the browser action completed without error.
    message  : Human-readable outcome description.
    snapshot : Optional page state captured after the action
               (e.g. {"url": ..., "title": ...}).  Set by the Executor;
               read by the Verifier and Recorder.
    """
    success:  bool
    message:  str
    snapshot: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class StaleElementError(RuntimeError):
    """
    Raised when the candidate element can no longer be safely acted on.

    Causes (any one is sufficient to raise):
    - candidate_id not found in the registry for the given scan_id
    - scan_id mismatch between the proposal and the registry
    - selector matches 0 or more than 1 live element
    - live element is not visible
    - live element is not enabled
    - live element's accessible name has changed since the scan
    - live element's kind has changed since the scan

    The pipeline must treat StaleElementError as a hard stop — not retried,
    not resolved with a different selector.
    """


# ---------------------------------------------------------------------------
# Action kind vocabulary
# ---------------------------------------------------------------------------

_SUPPORTED_KINDS: frozenset[str] = frozenset({
    "click",
    "navigate",
    "check",
    "uncheck",
    "fill_field",
    "submit_form",
    "submit_cancellation",
})

# Kinds that are explicitly forbidden from execution — arriving here means
# a safety gap upstream; raise ValueError immediately.
_NON_EXECUTABLE_KINDS: frozenset[str] = frozenset({
    "accept_tracking",
    "accept_retention_offer",
    "delete_account",
    "unknown",
})


# ---------------------------------------------------------------------------
# Candidate registry
# ---------------------------------------------------------------------------

# Maps (scan_id, candidate_id) → PageElement
# Populated by register_scan(); cleared by clear_scan().
_registry: dict[tuple[str, str], PageElement] = {}


def register_scan(elements: list[PageElement]) -> None:
    """
    Register all elements from a completed scan_page() call.

    Call this immediately after scan_page() returns, before passing the
    resulting proposals to propose() / advocate.check() / execute().

    Elements with empty candidate_id or scan_id are silently skipped
    (they were constructed outside the scanner, e.g. in tests).

    Parameters
    ----------
    elements : The list returned by detector.scan_page().
    """
    for elem in elements:
        if elem.candidate_id and elem.scan_id:
            _registry[(elem.scan_id, elem.candidate_id)] = elem


def clear_scan(scan_id: str) -> None:
    """
    Remove all registry entries for a given scan_id.

    Call this when the page navigates or when the session ends so stale
    entries do not accumulate in long-running processes.

    Parameters
    ----------
    scan_id : The scan_id shared by all elements from one scan_page() call.
    """
    stale = [k for k in _registry if k[0] == scan_id]
    for k in stale:
        del _registry[k]


def _lookup_candidate(scan_id: str, candidate_id: str) -> PageElement:
    """
    Retrieve the registered PageElement for (scan_id, candidate_id).

    Raises StaleElementError if the entry is not found.
    """
    key = (scan_id, candidate_id)
    if key not in _registry:
        raise StaleElementError(
            f"Candidate not found in registry: scan_id={scan_id!r}, "
            f"candidate_id={candidate_id!r}. "
            "The scan may have been cleared or the IDs do not match."
        )
    return _registry[key]


# ---------------------------------------------------------------------------
# Re-validation helpers
# ---------------------------------------------------------------------------

_ACCESSIBLE_NAME_JS = r"""
el => {
  const collapse = (s) => (s || "").replace(/\s+/g, " ").trim();
  const ariaLabel = collapse(el.getAttribute && el.getAttribute("aria-label"));
  if (ariaLabel) return { name: ariaLabel };
  const labelledBy = collapse(el.getAttribute && el.getAttribute("aria-labelledby"));
  if (labelledBy) {
    const parts = [];
    for (const id of labelledBy.split(" ")) {
      const ref = document.getElementById(id);
      if (ref) {
        const t = collapse(ref.innerText || ref.textContent);
        if (t) parts.push(t);
      }
    }
    if (parts.length) return { name: collapse(parts.join(" ")) };
  }
  const tag = (el.tagName || "").toLowerCase();
  if (tag === "button" || tag === "a") {
    return { name: collapse(el.innerText || el.textContent || (el.getAttribute && el.getAttribute("title"))) };
  }
  if (el.labels && el.labels.length > 0) {
    const parts = [];
    for (const lbl of el.labels) {
      const t = collapse(lbl.innerText || lbl.textContent);
      if (t) parts.push(t);
    }
    if (parts.length) return { name: collapse(parts.join(" ")) };
  }
  if (el.closest) {
    const parentLabel = el.closest("label");
    if (parentLabel) {
      const t = collapse(parentLabel.innerText || parentLabel.textContent);
      if (t) return { name: t };
    }
  }
  if (tag === "input" || tag === "textarea") {
    const ph = collapse(el.getAttribute && el.getAttribute("placeholder"));
    if (ph) return { name: ph };
  }
  return { name: collapse(el.getAttribute && el.getAttribute("title")) };
}
"""


def _validate_candidate(proposal, page) -> None:
    """
    Confirm the live page element still matches the registered candidate.

    Checks (in order):
    1. Registry lookup — raises StaleElementError if candidate not found.
    2. Selector uniqueness — exactly one element must match.
    3. Visibility — element must be visible.
    4. Enabled state — element must not be disabled.
    5. Accessible name — must match the registered text (case-insensitive,
       whitespace-normalised). An empty registered text is not checked.
    6. Kind consistency — the element's tag/role must match the registered kind.

    Raises StaleElementError on any mismatch.
    """
    registered = _lookup_candidate(proposal.scan_id, proposal.candidate_id)
    sel = proposal.selector

    locator = page.locator(sel)
    count = locator.count()
    if count == 0:
        raise StaleElementError(
            f"Selector {sel!r} matched 0 elements. "
            "The element may have been removed from the page."
        )
    if count > 1:
        raise StaleElementError(
            f"Selector {sel!r} matched {count} elements. "
            "The page structure has changed since the scan."
        )

    if not locator.is_visible():
        raise StaleElementError(
            f"Element {sel!r} is no longer visible."
        )

    if not locator.is_enabled():
        raise StaleElementError(
            f"Element {sel!r} is disabled."
        )

    registered_text = " ".join(registered.text.split()).lower()
    if registered_text:
        if registered.kind in ("select", "input", "textarea", "checkbox"):
            try:
                raw_live = locator.evaluate(_ACCESSIBLE_NAME_JS)
                name_val = raw_live.get("name") if isinstance(raw_live, dict) else None
                live_text = " ".join(name_val.split()).lower() if isinstance(name_val, str) else ""
            except Exception:
                live_text = ""
        else:
            try:
                live_text = " ".join((locator.inner_text() or "").split()).lower()
            except Exception:
                live_text = ""
        if live_text and live_text != registered_text:
            raise StaleElementError(
                f"Element {sel!r} accessible name changed: "
                f"registered={registered.text!r}, live={live_text!r}. "
                "The page may have been modified since the scan."
            )

    registered_kind = registered.kind
    try:
        tag = locator.evaluate("el => el.tagName.toLowerCase()")
    except Exception:
        tag = ""

    _TAG_TO_KINDS: dict[str, set[str]] = {
        "button":   {"button"},
        "a":        {"link"},
        "input":    {"button", "checkbox", "input"},
        "textarea": {"textarea"},
        "select":   {"select"},
    }
    allowed_kinds = _TAG_TO_KINDS.get(tag, set())
    if allowed_kinds and registered_kind not in allowed_kinds:
        raise StaleElementError(
            f"Element {sel!r} tag is <{tag}> but registered kind is "
            f"{registered_kind!r}. The element identity has changed."
        )


def _validate_live_only(sel: str, page) -> None:
    """
    Minimal validation for proposals without scanner-generated IDs.

    Used when candidate_id / scan_id are empty strings (e.g. proposals
    constructed manually in tests). Checks selector uniqueness, visibility
    and enabled state only — no registry lookup, no accessible-name check.

    Raises StaleElementError on any failure.
    """
    if not sel or not sel.strip():
        raise StaleElementError(f"Selector {sel!r} is empty or blank.")
    locator = page.locator(sel)
    count = locator.count()
    if count == 0:
        raise StaleElementError(f"Selector {sel!r} matched 0 elements.")
    if count > 1:
        raise StaleElementError(f"Selector {sel!r} matched {count} elements.")
    if not locator.is_visible():
        raise StaleElementError(f"Element {sel!r} is not visible.")
    if not locator.is_enabled():
        raise StaleElementError(f"Element {sel!r} is disabled.")


def _capture_snapshot(
    page,
    proposal,
    *,
    element_still_present: Optional[bool] = None,
    value_applied: Optional[bool] = None,
    checked_after: Optional[bool] = None,
) -> dict:
    """
    Capture a best-effort JSON-serialisable snapshot of the page state.

    Optional action-specific fields
    --------------------------------
    element_still_present : bool
        Whether the acted-on element is still visible after the action.
        Set on successful click / navigate / submit actions.
    value_applied : bool
        For fill_field: True when a non-None value was written to the input.
        False when the action was rejected because value was None.
    checked_after : bool
        For check / uncheck: the element's actual checked state after the
        action completes.  Queried live from the page so the snapshot is
        evidence, not just intent.
    """
    snapshot: dict[str, Any] = {
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "url":         "",
        "title":       "",
        "action_kind": proposal.kind,
        "selector":    proposal.selector,
    }
    if page is not None:
        try:
            snapshot["url"] = page.url or ""
        except Exception:
            pass
        try:
            snapshot["title"] = page.title()
        except Exception:
            pass
    if element_still_present is not None:
        snapshot["element_still_present"] = element_still_present
    if value_applied is not None:
        snapshot["value_applied"] = value_applied
    if checked_after is not None:
        snapshot["checked_after"] = checked_after
    return snapshot


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------

def execute(decision: AdvocateDecision, page=None) -> ExecutionResult:
    """
    Carry out the browser action described in decision.proposal.

    Parameters
    ----------
    decision : An AdvocateDecision with verdict == ALLOW.
    page     : A live Playwright Page object (sync API).
               Member 3's pipeline passes this; the Executor does not
               own the browser or page lifecycle.

    Returns
    -------
    ExecutionResult with success=True if the action completed without error.

    Raises
    ------
    ValueError        : If decision.verdict is not ALLOW.
    ValueError        : If the action kind is not supported.
    StaleElementError : If the candidate fails any re-validation check.

    Safety invariants
    -----------------
    - Only ALLOW verdicts reach the browser.
    - The candidate element is re-validated before every action.
    - Stale candidates are never re-resolved by text or alternative selector.
    - navigate kind performs a click on the link — never invents a URL.
    - fill_field requires proposal.value to be a non-None string; None → ExecutionResult(success=False).
    - No arbitrary browser commands or LLM-generated selectors.
    """

    # ------------------------------------------------------------------
    # Guard: only ALLOW reaches the browser
    # ------------------------------------------------------------------
    if decision.verdict != Verdict.ALLOW:
        raise ValueError(
            f"Executor received a non-ALLOW decision ({decision.verdict!r}). "
            "Only ALLOW decisions may be executed. "
            "BLOCK and REQUEST_APPROVAL must never reach the Executor."
        )

    # ------------------------------------------------------------------
    # Guard: page is required for ALLOW decisions
    # ------------------------------------------------------------------
    if page is None:
        return ExecutionResult(
            success=False,
            message="execute() requires a Playwright Page object for ALLOW decisions.",
            snapshot=_capture_snapshot(None, decision.proposal),
        )

    proposal = decision.proposal
    kind     = proposal.kind
    sel      = proposal.selector

    # ------------------------------------------------------------------
    # Guard: supported action kinds only
    # ------------------------------------------------------------------
    if kind in _NON_EXECUTABLE_KINDS:
        raise ValueError(
            f"Executor refuses to execute forbidden kind {kind!r}. "
            "This kind must have been blocked by the Advocate."
        )
    if kind not in _SUPPORTED_KINDS:
        raise ValueError(
            f"Executor does not support action kind {kind!r}. "
            f"Supported kinds: {sorted(_SUPPORTED_KINDS)}."
        )

    # ------------------------------------------------------------------
    # Candidate re-validation
    # ------------------------------------------------------------------
    if proposal.candidate_id and proposal.scan_id:
        _validate_candidate(proposal, page)
    else:
        _validate_live_only(sel, page)

    # ------------------------------------------------------------------
    # fill_field: a None value means the pipeline has not supplied the
    # text to type.  Silently using "" would corrupt the field.  Fail
    # explicitly so the caller knows to set proposal.value first.
    # ------------------------------------------------------------------
    if kind == "fill_field" and proposal.value is None:
        return ExecutionResult(
            success=False,
            message=(
                f"fill_field on {sel!r} requires proposal.value to be set; "
                "got None. Set the value before passing to execute()."
            ),
            snapshot=_capture_snapshot(page, proposal, value_applied=False),
        )

    # ------------------------------------------------------------------
    # Action dispatch
    # ------------------------------------------------------------------
    try:
        if kind in ("click", "navigate", "submit_form", "submit_cancellation"):
            # navigate: click the link — never invent a destination URL.
            page.click(sel)
            # Best-effort: check whether the element is still in the DOM
            # after the click (navigations remove it; that is expected).
            try:
                still_present = page.locator(sel).is_visible()
            except Exception:
                still_present = False
            return ExecutionResult(
                success=True,
                message=f"Action {kind!r} on {sel!r} ({proposal.target!r}) completed.",
                snapshot=_capture_snapshot(
                    page, proposal, element_still_present=still_present
                ),
            )

        elif kind == "check":
            page.check(sel)
            try:
                checked_state = page.locator(sel).is_checked()
            except Exception:
                checked_state = True  # check() succeeded, assume checked
            return ExecutionResult(
                success=True,
                message=f"Action {kind!r} on {sel!r} ({proposal.target!r}) completed.",
                snapshot=_capture_snapshot(page, proposal, checked_after=checked_state),
            )

        elif kind == "uncheck":
            page.uncheck(sel)
            try:
                checked_state = page.locator(sel).is_checked()
            except Exception:
                checked_state = False  # uncheck() succeeded, assume unchecked
            return ExecutionResult(
                success=True,
                message=f"Action {kind!r} on {sel!r} ({proposal.target!r}) completed.",
                snapshot=_capture_snapshot(page, proposal, checked_after=checked_state),
            )

        elif kind == "fill_field":
            # value is guaranteed non-None here (guarded above)
            # <select> elements use select_option(); everything else uses fill().
            try:
                tag = page.locator(sel).evaluate("el => el.tagName.toLowerCase()")
            except Exception:
                tag = ""
            if tag == "select":
                page.select_option(sel, proposal.value)
            else:
                page.fill(sel, proposal.value)
            return ExecutionResult(
                success=True,
                message=f"Action {kind!r} on {sel!r} ({proposal.target!r}) completed.",
                snapshot=_capture_snapshot(page, proposal, value_applied=True),
            )

    except StaleElementError:
        raise
    except Exception as exc:
        return ExecutionResult(
            success=False,
            message=f"Browser action {kind!r} on {sel!r} failed: {exc}",
            snapshot=_capture_snapshot(page, proposal),
        )

    # Should not be reached — all supported kinds are handled above.
    return ExecutionResult(
        success=False,
        message=f"Unhandled action kind {kind!r}.",
        snapshot=_capture_snapshot(page, proposal),
    )


# ---------------------------------------------------------------------------
# Async Playwright execution interface (used by FastAPI backend / main.py)
# ---------------------------------------------------------------------------

async def _validate_candidate_async(proposal, page) -> None:
    """
    Async equivalent of _validate_candidate() for Playwright async Page objects.

    Raises StaleElementError on any registry or live-DOM mismatch.
    """
    registered = _lookup_candidate(proposal.scan_id, proposal.candidate_id)
    sel = proposal.selector

    locator = page.locator(sel)
    count = await locator.count()
    if count == 0:
        raise StaleElementError(
            f"Selector {sel!r} matched 0 elements. "
            "The element may have been removed from the page."
        )
    if count > 1:
        raise StaleElementError(
            f"Selector {sel!r} matched {count} elements. "
            "The page structure has changed since the scan."
        )

    if not await locator.is_visible():
        raise StaleElementError(f"Element {sel!r} is no longer visible.")

    if not await locator.is_enabled():
        raise StaleElementError(f"Element {sel!r} is disabled.")

    registered_text = " ".join(registered.text.split()).lower()
    if registered_text:
        if registered.kind in ("select", "input", "textarea", "checkbox"):
            try:
                raw_live = await locator.evaluate(_ACCESSIBLE_NAME_JS)
                name_val = raw_live.get("name") if isinstance(raw_live, dict) else None
                live_text = " ".join(name_val.split()).lower() if isinstance(name_val, str) else ""
            except Exception:
                live_text = ""
        else:
            try:
                live_text = " ".join((await locator.inner_text() or "").split()).lower()
            except Exception:
                live_text = ""
        if live_text and live_text != registered_text:
            raise StaleElementError(
                f"Element {sel!r} accessible name changed: "
                f"registered={registered.text!r}, live={live_text!r}. "
                "The page may have been modified since the scan."
            )

    registered_kind = registered.kind
    try:
        tag = await locator.evaluate("el => el.tagName.toLowerCase()")
    except Exception:
        tag = ""

    _TAG_TO_KINDS: dict[str, set[str]] = {
        "button":   {"button"},
        "a":        {"link"},
        "input":    {"button", "checkbox", "input"},
        "textarea": {"textarea"},
        "select":   {"select"},
    }
    allowed_kinds = _TAG_TO_KINDS.get(tag, set())
    if allowed_kinds and registered_kind not in allowed_kinds:
        raise StaleElementError(
            f"Element {sel!r} tag is <{tag}> but registered kind is "
            f"{registered_kind!r}. The element identity has changed."
        )


async def _validate_live_only_async(sel: str, page) -> None:
    """
    Async equivalent of _validate_live_only() for legacy proposals without
    scanner-generated IDs. Checks selector uniqueness, visibility, and enabled
    state. Raises StaleElementError on any failure.
    """
    if not sel or not sel.strip():
        raise StaleElementError(f"Selector {sel!r} is empty or blank.")
    locator = page.locator(sel)
    count = await locator.count()
    if count == 0:
        raise StaleElementError(f"Selector {sel!r} matched 0 elements.")
    if count > 1:
        raise StaleElementError(f"Selector {sel!r} matched {count} elements.")
    if not await locator.is_visible():
        raise StaleElementError(f"Element {sel!r} is not visible.")
    if not await locator.is_enabled():
        raise StaleElementError(f"Element {sel!r} is disabled.")


async def _capture_snapshot_async(
    page,
    proposal,
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Capture a best-effort JSON-serialisable snapshot from an async Playwright Page."""
    snapshot: dict[str, Any] = {
        "timestamp":   datetime.now(timezone.utc).isoformat(),
        "url":         "",
        "title":       "",
        "action_kind": proposal.kind,
        "selector":    proposal.selector,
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


async def execute_async(decision: AdvocateDecision, page=None) -> ExecutionResult:
    """
    Async Playwright counterpart to execute().

    Preserves all safety invariants from execute():
    - Non-ALLOW verdicts raise ValueError immediately.
    - Forbidden (_NON_EXECUTABLE_KINDS) and unsupported kinds raise ValueError immediately.
    - Proposals with scanner-generated (scan_id, candidate_id) are re-validated
      against the candidate registry and live DOM; mismatches raise StaleElementError.
    - Legacy proposals without scanner IDs still verify selector presence and uniqueness.
    - All Playwright locator calls are properly awaited.
    """
    if decision.verdict != Verdict.ALLOW:
        raise ValueError(
            f"Executor received a non-ALLOW decision ({decision.verdict!r}). "
            "Only ALLOW decisions may be executed. "
            "BLOCK and REQUEST_APPROVAL must never reach the Executor."
        )

    proposal = decision.proposal
    kind     = proposal.kind
    sel      = proposal.selector
    target   = proposal.target or sel or kind

    # Guard: supported action kinds only (unconditional safety restriction)
    if kind in _NON_EXECUTABLE_KINDS:
        raise ValueError(
            f"Executor refuses to execute forbidden kind {kind!r}. "
            "This kind must have been blocked by the Advocate."
        )
    if kind not in _SUPPORTED_KINDS:
        raise ValueError(
            f"Executor does not support action kind {kind!r}. "
            f"Supported kinds: {sorted(_SUPPORTED_KINDS)}."
        )

    if page is None:
        return ExecutionResult(
            success=False,
            message="execute_async() requires a Playwright Page object for ALLOW decisions.",
            snapshot=await _capture_snapshot_async(None, proposal),
        )

    if not isinstance(sel, str) or not sel.strip():
        return ExecutionResult(
            success=False,
            message=f"Cannot execute '{kind}' on '{target}': selector is missing.",
            snapshot=await _capture_snapshot_async(page, proposal),
        )

    # Candidate re-validation for scanner-originated proposals (hard stop on mismatch)
    if proposal.candidate_id and proposal.scan_id:
        await _validate_candidate_async(proposal, page)
    else:
        await _validate_live_only_async(sel, page)

    try:
        locator = page.locator(sel)

        if kind in ("click", "navigate", "submit_form", "submit_cancellation"):
            # navigate: click the link — never invent a destination URL.
            await locator.click(timeout=DEFAULT_TIMEOUT_MS)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=3000)
            except Exception:
                pass
            messages = {
                "click": f"Clicked '{target}'.",
                "navigate": f"Navigated via '{target}'.",
                "submit_form": f"Submitted form using '{target}'.",
                "submit_cancellation": f"Executed cancellation confirmation on '{target}'.",
            }
            return ExecutionResult(
                success=True,
                message=messages[kind],
                snapshot=await _capture_snapshot_async(page, proposal),
            )

        if kind == "fill_field":
            if proposal.value is None:
                return ExecutionResult(
                    success=False,
                    message=(
                        f"Cannot execute 'fill_field' on '{target}': "
                        "proposal.value is None."
                    ),
                    snapshot=await _capture_snapshot_async(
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
                    snapshot=await _capture_snapshot_async(
                        page, proposal, {"value_applied": False}
                    ),
                )

            return ExecutionResult(
                success=True,
                message=f"Filled field '{target}'.",
                snapshot=await _capture_snapshot_async(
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
                snapshot=await _capture_snapshot_async(page, proposal),
            )

        return ExecutionResult(
            success=True,
            message=message,
            snapshot=await _capture_snapshot_async(
                page, proposal, {"checked_after": checked_after}
            ),
        )

    except StaleElementError:
        raise
    except PlaywrightTimeoutError:
        return ExecutionResult(
            success=False,
            message=(
                f"Timed out while executing '{kind}' on '{target}' "
                f"(selector: '{sel}')."
            ),
            snapshot=await _capture_snapshot_async(page, proposal),
        )
    except PlaywrightError as exc:
        return ExecutionResult(
            success=False,
            message=f"Browser error while executing '{kind}' on '{target}': {exc}",
            snapshot=await _capture_snapshot_async(page, proposal),
        )
    except Exception as exc:
        return ExecutionResult(
            success=False,
            message=f"Browser action {kind!r} on {sel!r} failed: {exc}",
            snapshot=await _capture_snapshot_async(page, proposal),
        )
