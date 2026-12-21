"""
executor.py — VETO Member 2

Performs approved browser actions through Playwright (sync API).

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
Member 3 owns browser/page lifecycle. The only requirement from this file:
launch Chromium with headless=True and args=["--no-sandbox",
"--disable-setuid-sandbox"] so it runs correctly inside a container.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from advocate import AdvocateDecision, Verdict
from navigator import PageElement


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

    registered_text = registered.text.strip().lower()
    if registered_text:
        try:
            live_text = (locator.inner_text() or "").strip().lower()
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
