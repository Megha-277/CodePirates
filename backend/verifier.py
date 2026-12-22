"""
verifier.py — VETO Member 3

Post-execution outcome verification against live browser page state.

Rules
-----
- Never report success=True based solely on ExecutionResult.success or a
  confirmation banner/toast message.
- Streamly: inspect body attribute, localStorage persistence, status badges,
  and post-cancellation DOM state.
- CookieNest: inspect body consent state, localStorage consent record,
  all optional tracking categories (analytics, marketing, personalisation),
  and visible status cells.
- Supports both async Playwright Page (used by main.py and executor.py) via
  `verify_async()` and sync Playwright Page via `verify()` for contract
  compatibility.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional

from navigator import ActionProposal


@dataclass
class VerificationResult:
    """
    Outcome of a post-execution verification check.

    Fields
    ------
    success     : True ONLY when live page state confirms the intended outcome.
    message     : Human-readable explanation.
    evidence    : Dict of observed page state evidence.
    """
    success: bool
    message: str
    evidence: dict[str, Any] = field(default_factory=dict)


_STREAMLY_INSPECT_SCRIPT = r"""
() => {
  let stored = null;
  try {
    const raw = window.localStorage.getItem("streamly_subscription_state");
    stored = raw ? JSON.parse(raw) : null;
  } catch (_err) {
    stored = null;
  }

  const bodyStatus = document.body ? document.body.getAttribute("data-subscription-status") : null;
  const globalBadge = document.getElementById("global-status-badge");
  const accountBadge = document.getElementById("account-status-badge");
  const successBadge = document.getElementById("success-status-badge");
  const successCard = document.getElementById("cancellation-success");
  const confirmPrompt = document.getElementById("confirm-prompt-card");
  const accountCancelled = document.getElementById("account-cancelled-state");
  const accountActiveActions = document.getElementById("account-active-actions");
  const confirmationIdEl = document.getElementById("confirmation-id-text");
  const cancelledAtEl = document.getElementById("cancelled-at-text");
  const homeStatusEl = document.getElementById("home-status-value");

  return {
    url: window.location.href,
    title: document.title,
    body_status: bodyStatus,
    global_badge_status: globalBadge ? globalBadge.getAttribute("data-status") : null,
    account_badge_status: accountBadge ? accountBadge.getAttribute("data-status") : null,
    success_badge_status: successBadge ? successBadge.getAttribute("data-status") : null,
    home_status: homeStatusEl ? homeStatusEl.getAttribute("data-status") : null,
    success_card_visible: successCard ? !successCard.hidden : false,
    confirm_prompt_hidden: confirmPrompt ? Boolean(confirmPrompt.hidden) : false,
    account_cancelled_visible: accountCancelled ? !accountCancelled.hidden : false,
    account_active_actions_hidden: accountActiveActions ? Boolean(accountActiveActions.hidden) : false,
    confirmation_id: confirmationIdEl ? (confirmationIdEl.textContent || "").trim() : null,
    cancelled_at: cancelledAtEl ? (cancelledAtEl.textContent || "").trim() : null,
    local_storage: stored,
  };
}
"""

_COOKIENEST_INSPECT_SCRIPT = r"""
() => {
  let stored = null;
  try {
    const raw = window.localStorage.getItem("cookienest_cookie_consent");
    stored = raw ? JSON.parse(raw) : null;
  } catch (_err) {
    stored = null;
  }

  const getCell = (id) => {
    const el = document.getElementById(id);
    if (!el) return null;
    return {
      text: (el.textContent || "").trim(),
      status: el.getAttribute("data-status"),
    };
  };

  const getChecked = (id) => {
    const el = document.getElementById(id);
    return el ? Boolean(el.checked) : null;
  };

  const banner = document.getElementById("cookie-banner");
  const panel = document.getElementById("cookie-settings-backdrop");
  const headerPill = document.getElementById("header-consent-pill");

  return {
    url: window.location.href,
    title: document.title,
    body_consent_state: document.body ? document.body.getAttribute("data-consent-state") : null,
    header_pill_text: headerPill ? (headerPill.textContent || "").trim() : null,
    banner_hidden: banner ? Boolean(banner.hidden) : false,
    settings_panel_hidden: panel ? Boolean(panel.hidden) : true,
    cells: {
      necessary: getCell("status-necessary"),
      analytics: getCell("status-analytics"),
      marketing: getCell("status-marketing"),
      personalisation: getCell("status-personalisation"),
    },
    checkboxes: {
      necessary: getChecked("necessary-cookies"),
      analytics: getChecked("analytics-cookies"),
      marketing: getChecked("marketing-cookies"),
      personalisation: getChecked("personalisation-cookies"),
    },
    local_storage: stored,
  };
}
"""


def _evaluate_streamly_state(
    state: dict[str, Any],
    result: Any,
) -> VerificationResult:
    """Validate observed Streamly DOM + localStorage state."""
    ls = state.get("local_storage")
    ls_status = ls.get("status") if isinstance(ls, dict) else None
    ls_conf_id = ls.get("confirmationId") if isinstance(ls, dict) else None
    ls_cancelled_at = ls.get("cancelledAt") if isinstance(ls, dict) else None

    checks = {
        "execution_completed": bool(getattr(result, "success", False)),
        "body_status_cancelled": state.get("body_status") == "cancelled",
        "global_badge_cancelled": state.get("global_badge_status") == "cancelled",
        "local_storage_cancelled": ls_status == "Cancelled",
        "local_storage_confirmation_id_present": bool(ls_conf_id),
        "cancellation_ui_updated": bool(
            (state.get("success_card_visible") and state.get("confirm_prompt_hidden"))
            or (state.get("account_cancelled_visible") and state.get("account_active_actions_hidden"))
            or state.get("home_status") == "cancelled"
        ),
    }

    all_passed = all(checks.values())
    evidence = {
        "site": "streamly",
        "status": "VERIFIED" if all_passed else "FAILED",
        "checks": checks,
        "observed": {
            "url": state.get("url"),
            "body_status": state.get("body_status"),
            "global_badge_status": state.get("global_badge_status"),
            "local_storage_status": ls_status,
            "confirmation_id": ls_conf_id or state.get("confirmation_id"),
            "cancelled_at": ls_cancelled_at or state.get("cancelled_at"),
            "success_card_visible": state.get("success_card_visible"),
        },
        "execution_message": getattr(result, "message", ""),
    }

    if all_passed:
        return VerificationResult(
            success=True,
            message=(
                f"VERIFIED: Streamly subscription is Cancelled in DOM and localStorage "
                f"(Confirmation ID: {ls_conf_id})."
            ),
            evidence=evidence,
        )

    failed = [name for name, ok in checks.items() if not ok]
    return VerificationResult(
        success=False,
        message=(
            "FAILED: Streamly cancellation could not be verified from actual page state "
            f"(failed checks: {', '.join(failed)})."
        ),
        evidence=evidence,
    )


def _evaluate_cookienest_state(
    state: dict[str, Any],
    result: Any,
) -> VerificationResult:
    """Validate observed CookieNest consent preferences and optional tracking flags."""
    ls = state.get("local_storage")
    cats = ls.get("categories") if isinstance(ls, dict) and isinstance(ls.get("categories"), dict) else {}
    decision = ls.get("decision") if isinstance(ls, dict) else None
    saved = bool(ls.get("saved")) if isinstance(ls, dict) else False

    cells = state.get("cells") or {}
    cbs = state.get("checkboxes") or {}

    def _cell_off(key: str) -> bool:
        cell = cells.get(key)
        return isinstance(cell, dict) and cell.get("status") == "off"

    checks = {
        "execution_completed": bool(getattr(result, "success", False)),
        "consent_saved_in_storage": saved and isinstance(ls, dict),
        "decision_rejected_optional": decision == "rejected_optional",
        "body_state_rejected_optional": state.get("body_consent_state") == "rejected_optional",
        "storage_necessary_enabled": cats.get("necessary") is True,
        "storage_analytics_disabled": cats.get("analytics") is False,
        "storage_marketing_disabled": cats.get("marketing") is False,
        "storage_personalisation_disabled": cats.get("personalisation") is False,
        "dom_cells_optional_off": (
            _cell_off("analytics") and _cell_off("marketing") and _cell_off("personalisation")
        ),
        "checkboxes_optional_unchecked": (
            cbs.get("analytics") is False
            and cbs.get("marketing") is False
            and cbs.get("personalisation") is False
        ),
        "banner_and_modal_closed": (
            bool(state.get("banner_hidden")) and bool(state.get("settings_panel_hidden"))
        ),
    }

    all_passed = all(checks.values())
    evidence = {
        "site": "cookienest",
        "status": "VERIFIED" if all_passed else "FAILED",
        "checks": checks,
        "observed": {
            "url": state.get("url"),
            "body_consent_state": state.get("body_consent_state"),
            "header_pill_text": state.get("header_pill_text"),
            "decision": decision,
            "stored_categories": cats,
            "checkboxes": cbs,
            "cells": cells,
            "updated_at": ls.get("updatedAt") if isinstance(ls, dict) else None,
        },
        "execution_message": getattr(result, "message", ""),
    }

    if all_passed:
        return VerificationResult(
            success=True,
            message=(
                "VERIFIED: CookieNest optional tracking (analytics, marketing, personalisation) "
                "is disabled in DOM, checkboxes, and localStorage."
            ),
            evidence=evidence,
        )

    failed = [name for name, ok in checks.items() if not ok]
    return VerificationResult(
        success=False,
        message=(
            "FAILED: CookieNest optional tracking rejection could not be verified "
            f"(failed checks: {', '.join(failed)})."
        ),
        evidence=evidence,
    )


def _evaluate_generic_state(
    state: dict[str, Any],
    result: Any,
    proposal: ActionProposal,
) -> VerificationResult:
    """
    Conservative fallback verifier for non-final or unknown pages.
    Never treats ExecutionResult.success alone as VERIFIED unless a real DOM
    delta/state is observed.
    """
    exec_ok = bool(getattr(result, "success", False))
    snap = getattr(result, "snapshot", None) or {}
    if not exec_ok:
        return VerificationResult(
            success=False,
            message=f"FAILED: Action '{proposal.kind}' did not execute cleanly.",
            evidence={
                "status": "FAILED",
                "observed": state,
                "execution_message": getattr(result, "message", ""),
            },
        )

    if state.get("url") and snap.get("url") and state.get("url") == snap.get("url"):
        return VerificationResult(
            success=False,
            message=(
                "UNVERIFIED: No domain-specific outcome verifier matched this page; "
                "refusing to mark VERIFIED based only on execution success."
            ),
            evidence={
                "status": "UNVERIFIED",
                "observed": state,
                "execution_message": getattr(result, "message", ""),
            },
        )

    return VerificationResult(
        success=False,
        message="UNVERIFIED: Outcome check requires explicit site-state confirmation.",
        evidence={
            "status": "UNVERIFIED",
            "observed": state,
            "execution_message": getattr(result, "message", ""),
        },
    )


_FLYCLAIM_INSPECT_SCRIPT = r"""
() => {
  let stored = null;
  try {
    const raw = window.localStorage.getItem("flyclaim_enquiry_state");
    stored = raw ? JSON.parse(raw) : null;
  } catch (_err) {
    stored = null;
  }

  const headerPill = document.getElementById("header-status-pill");
  const confirmStep = document.getElementById("confirmation-step");
  const formStep    = document.getElementById("form-step");
  const reviewStep  = document.getElementById("review-step");
  const refId       = document.getElementById("confirm-reference-id");
  const submittedAt = document.getElementById("confirm-submitted-at");

  return {
    url: window.location.href,
    title: document.title,
    body_enquiry_status: document.body
      ? document.body.getAttribute("data-enquiry-status")
      : null,
    header_pill_status: headerPill
      ? headerPill.getAttribute("data-status")
      : null,
    confirmation_step_visible: confirmStep ? !confirmStep.hidden : false,
    form_step_hidden: formStep ? Boolean(formStep.hidden) : false,
    review_step_hidden: reviewStep ? Boolean(reviewStep.hidden) : false,
    reference_id: refId ? (refId.textContent || "").trim() : null,
    submitted_at: submittedAt ? (submittedAt.textContent || "").trim() : null,
    local_storage: stored,
  };
}
"""


def _evaluate_flyclaim_state(
    state: dict[str, Any],
    result: Any,
) -> VerificationResult:
    """Validate observed FlyClaim DOM + localStorage state after form submission."""
    ls = state.get("local_storage")
    ls_status = ls.get("status") if isinstance(ls, dict) else None
    ls_enquiry = ls.get("enquiry") if isinstance(ls, dict) else None
    reference_id = state.get("reference_id") or (
        ls.get("referenceId") if isinstance(ls, dict) else None
    )

    checks = {
        "execution_completed": bool(getattr(result, "success", False)),
        "confirmation_step_visible": bool(state.get("confirmation_step_visible")),
        "form_and_review_hidden": (
            bool(state.get("form_step_hidden")) and bool(state.get("review_step_hidden"))
        ),
        "local_storage_submitted": ls_status == "submitted",
        "local_storage_enquiry_present": isinstance(ls_enquiry, dict) and bool(ls_enquiry),
    }

    all_passed = all(checks.values())
    evidence = {
        "site": "flyclaim",
        "status": "VERIFIED" if all_passed else "FAILED",
        "checks": checks,
        "observed": {
            "url": state.get("url"),
            "body_enquiry_status": state.get("body_enquiry_status"),
            "header_pill_status": state.get("header_pill_status"),
            "confirmation_step_visible": state.get("confirmation_step_visible"),
            "reference_id": reference_id,
            "submitted_at": state.get("submitted_at"),
            "local_storage_status": ls_status,
        },
        "execution_message": getattr(result, "message", ""),
    }

    if all_passed:
        return VerificationResult(
            success=True,
            message=(
                f"VERIFIED: FlyClaim compensation enquiry submitted successfully "
                f"(Reference ID: {reference_id})."
            ),
            evidence=evidence,
        )

    failed = [name for name, ok in checks.items() if not ok]
    return VerificationResult(
        success=False,
        message=(
            "FAILED: FlyClaim enquiry submission could not be verified from actual page state "
            f"(failed checks: {', '.join(failed)})."
        ),
        evidence=evidence,
    )


_JUICESHOP_INSPECT_SCRIPT = r"""
() => {
  const appRoot = document.querySelector("app-root");
  const bodyText = document.body ? (document.body.innerText || "").trim() : "";
  const interactive = document.querySelectorAll("button, a, input, select, textarea, [role='button']").length;
  const welcomeDialog = document.querySelector("mat-dialog-container, .cc-window");
  return {
    url: window.location.href,
    title: document.title,
    app_root_present: Boolean(appRoot),
    visible_text_length: bodyText.length,
    interactive_count: interactive,
    modal_or_banner_present: Boolean(welcomeDialog),
  };
}
"""


def _evaluate_juiceshop_state(state: dict[str, Any], result: Any) -> VerificationResult:
    """Verify real rendered DOM inspection on an authorized OWASP Juice Shop instance."""
    url = str(state.get("url") or "")
    has_http_url = url.startswith("http://") or url.startswith("https://")
    has_rendered_dom = bool(state.get("app_root_present")) or int(state.get("visible_text_length") or 0) > 0
    has_interactive = int(state.get("interactive_count") or 0) > 0

    checks = {
        "http_target_loaded": has_http_url,
        "rendered_dom_present": has_rendered_dom,
        "interactive_elements_inspected": has_interactive,
    }
    all_passed = all(checks.values())
    evidence = {
        "site": "juiceshop",
        "status": "VERIFIED" if all_passed else "FAILED",
        "checks": checks,
        "observed": {
            "url": url,
            "title": state.get("title"),
            "app_root_present": state.get("app_root_present"),
            "visible_text_length": state.get("visible_text_length"),
            "interactive_count": state.get("interactive_count"),
            "modal_or_banner_present": state.get("modal_or_banner_present"),
        },
        "execution_message": getattr(result, "message", ""),
    }
    if all_passed:
        return VerificationResult(
            success=True,
            message=(
                f"VERIFIED: OWASP Juice Shop live DOM inspected safely at {url} "
                f"({state.get('interactive_count', 0)} interactive elements)."
            ),
            evidence=evidence,
        )
    failed = [name for name, ok in checks.items() if not ok]
    return VerificationResult(
        success=False,
        message=f"FAILED: OWASP Juice Shop DOM inspection incomplete ({', '.join(failed)}).",
        evidence=evidence,
    )


def _detect_site(url: str, title: str, site_hint: str = "") -> str:
    hint = (site_hint or "").strip().lower()
    if hint in ("streamly", "cookienest", "flyclaim", "juiceshop"):
        return hint
    combined = f"{url} {title}".lower()
    if "streamly" in combined:
        return "streamly"
    if "cookienest" in combined:
        return "cookienest"
    if "flyclaim" in combined:
        return "flyclaim"
    if "juice shop" in combined or "juiceshop" in combined:
        return "juiceshop"
    return ""


async def verify_async(
    result: Any,
    proposal: ActionProposal,
    page: Any,
    *,
    site_hint: str = "",
) -> VerificationResult:
    """
    Asynchronously inspect a live Playwright async Page to verify the actual
    post-execution outcome.
    """
    if page is None:
        return VerificationResult(
            success=False,
            message="FAILED: Cannot verify outcome without an active browser page.",
            evidence={"status": "FAILED", "execution_message": getattr(result, "message", "")},
        )

    try:
        url = page.url or ""
    except Exception:
        url = ""

    try:
        title = await page.title()
    except Exception:
        title = ""

    site = _detect_site(url, title, site_hint=site_hint)

    if site == "streamly":
        state = await page.evaluate(_STREAMLY_INSPECT_SCRIPT)
        return _evaluate_streamly_state(state, result)

    if site == "cookienest":
        state = await page.evaluate(_COOKIENEST_INSPECT_SCRIPT)
        return _evaluate_cookienest_state(state, result)

    if site == "flyclaim":
        state = await page.evaluate(_FLYCLAIM_INSPECT_SCRIPT)
        return _evaluate_flyclaim_state(state, result)

    if site == "juiceshop":
        state = await page.evaluate(_JUICESHOP_INSPECT_SCRIPT)
        return _evaluate_juiceshop_state(state, result)

    basic_state = await page.evaluate(
        "() => ({ url: window.location.href, title: document.title })"
    )
    return _evaluate_generic_state(basic_state, result, proposal)


def verify(
    result: Any,
    proposal: ActionProposal,
    page: Any,
    *,
    site_hint: str = "",
) -> VerificationResult:
    """
    Synchronous outcome verifier (matches the original verifier.py contract).

    Parameters
    ----------
    result   : ExecutionResult from executor.execute().
    proposal : The ActionProposal that was executed.
    page     : A Playwright Page object (sync API).
    """
    if page is None:
        return VerificationResult(
            success=False,
            message="FAILED: Cannot verify outcome without an active browser page.",
            evidence={"status": "FAILED", "execution_message": getattr(result, "message", "")},
        )

    try:
        url = page.url or ""
    except Exception:
        url = ""

    try:
        title = page.title()
    except Exception:
        title = ""

    site = _detect_site(url, title, site_hint=site_hint)

    if site == "streamly":
        state = page.evaluate(_STREAMLY_INSPECT_SCRIPT)
        return _evaluate_streamly_state(state, result)

    if site == "cookienest":
        state = page.evaluate(_COOKIENEST_INSPECT_SCRIPT)
        return _evaluate_cookienest_state(state, result)

    if site == "flyclaim":
        state = page.evaluate(_FLYCLAIM_INSPECT_SCRIPT)
        return _evaluate_flyclaim_state(state, result)

    if site == "juiceshop":
        state = page.evaluate(_JUICESHOP_INSPECT_SCRIPT)
        return _evaluate_juiceshop_state(state, result)

    basic_state = page.evaluate(
        "() => ({ url: window.location.href, title: document.title })"
    )
    return _evaluate_generic_state(basic_state, result, proposal)


def serialize_verification(vr: VerificationResult) -> dict[str, Any]:
    """Convert a VerificationResult to a JSON-serialisable dict."""
    return json.loads(
        json.dumps(
            {
                "success": vr.success,
                "status": (vr.evidence or {}).get("status", "VERIFIED" if vr.success else "FAILED"),
                "message": vr.message,
                "evidence": vr.evidence or {},
            },
            default=str,
        )
    )
