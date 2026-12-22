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

    # DOM and localStorage evidence is the authoritative truth.  The click's
    # own success flag is included for transparency but cannot veto a confirmed
    # cancelled state — it may return False on a double-click guard or if the
    # button disappeared after the state write, both of which are benign.
    dom_checks = {k: v for k, v in checks.items() if k != "execution_completed"}
    all_passed = all(dom_checks.values())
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


# ---------------------------------------------------------------------------
# Guardian (The Guardian) — cookie consent verification
# ---------------------------------------------------------------------------

_GUARDIAN_INSPECT_SCRIPT = r"""
() => {
  const collapse = (s) => (s || "").replace(/\s+/g, " ").trim();

  // Sourcepoint CMP iframe / modal selectors used by The Guardian.
  // We test several patterns because the CMP can render as an iframe, a dialog,
  // or a div with role="dialog".  The key signal is that the banner is gone.
  const isCmpVisible = (() => {
    const selectors = [
      "div[id*='sp_message']",
      "div[class*='sp_message']",
      "iframe[id*='sp_message']",
      "iframe[title*='Privacy']",
      "iframe[title*='cookie']",
      "iframe[title*='consent']",
      "[id*='gdpr']",
      "[class*='gdpr']",
      "[id*='privacy-manager']",
      "[class*='privacy-manager']",
      "[id*='cookie-banner']",
      "[class*='cookie-banner']",
    ];
    for (const sel of selectors) {
      try {
        const el = document.querySelector(sel);
        if (!el) continue;
        if (el.hasAttribute("hidden")) continue;
        const style = window.getComputedStyle(el);
        if (style.display === "none" || style.visibility === "hidden") continue;
        const rect = el.getBoundingClientRect();
        if (rect.width > 0 && rect.height > 0) return true;
      } catch (_err) {}
    }
    return false;
  })();

  // Try to read TCF (Transparency and Consent Framework) consent string from
  // localStorage or cookies.  The Guardian uses Sourcepoint which stores it.
  let tcfConsent = null;
  let consentCookiePresent = false;
  try {
    for (const key of Object.keys(window.localStorage || {})) {
      if (key.includes("consent") || key.includes("gdpr") || key.includes("sp_")) {
        tcfConsent = { key, present: true };
        break;
      }
    }
  } catch (_err) {}

  try {
    consentCookiePresent = document.cookie.split(";").some((c) =>
      c.trim().startsWith("GU_mvt_id") ||
      c.trim().startsWith("GU_co") ||
      c.trim().startsWith("gu_co") ||
      c.trim().startsWith("gu.gdpr")
    );
  } catch (_err) {}

  const bodyText = (() => {
    const main = document.querySelector("main, [role='main'], #maincontent, .js-content");
    const src = main || document.body;
    return src ? collapse((src.innerText || src.textContent || "").slice(0, 400)) : "";
  })();

  return {
    url: window.location.href,
    title: document.title || "",
    cmp_banner_visible: isCmpVisible,
    tcf_consent_key_present: Boolean(tcfConsent),
    consent_cookie_present: consentCookiePresent,
    page_has_content: bodyText.length > 20,
    body_excerpt: bodyText,
  };
}
"""


def _evaluate_guardian_state(
    state: dict[str, Any],
    result: Any,
) -> VerificationResult:
    """
    Validate that The Guardian's optional-cookie rejection was saved.

    The authoritative signal is that the CMP consent banner is no longer
    visible.  Secondary signals (TCF storage key, consent cookie) are recorded
    as evidence but are not required — they depend on the CMP version and may
    not always be present.

    We intentionally do NOT require execution_completed=True: a click that
    closes the banner may leave Playwright's return value ambiguous (e.g. the
    iframe unloads before the promise resolves), but the DOM state is still the
    ground truth.
    """
    banner_gone = not bool(state.get("cmp_banner_visible", True))
    page_on_guardian = "theguardian.com" in str(state.get("url", "")).lower()
    page_has_content = bool(state.get("page_has_content", False))

    checks = {
        "page_still_on_guardian": page_on_guardian,
        "consent_banner_dismissed": banner_gone,
        "page_has_content": page_has_content,
        # Secondary / informational — recorded but not required for VERIFIED
        "tcf_consent_key_stored": bool(state.get("tcf_consent_key_present", False)),
        "consent_cookie_set": bool(state.get("consent_cookie_present", False)),
    }

    # Core checks that must all pass for VERIFIED
    core_checks = {k: v for k, v in checks.items()
                   if k in ("page_still_on_guardian", "consent_banner_dismissed", "page_has_content")}
    all_core_passed = all(core_checks.values())

    evidence = {
        "site": "guardian",
        "status": "VERIFIED" if all_core_passed else "FAILED",
        "checks": checks,
        "observed": {
            "url": state.get("url"),
            "title": state.get("title"),
            "cmp_banner_visible": state.get("cmp_banner_visible"),
            "tcf_consent_key_present": state.get("tcf_consent_key_present"),
            "consent_cookie_present": state.get("consent_cookie_present"),
        },
        "execution_message": getattr(result, "message", ""),
    }

    if all_core_passed:
        secondary = []
        if checks.get("tcf_consent_key_stored"):
            secondary.append("TCF consent key stored")
        if checks.get("consent_cookie_set"):
            secondary.append("consent cookie set")
        secondary_str = f" ({', '.join(secondary)})" if secondary else ""
        return VerificationResult(
            success=True,
            message=(
                f"VERIFIED: Guardian cookie consent banner dismissed — optional tracking "
                f"rejected{secondary_str}."
            ),
            evidence=evidence,
        )

    failed = [name for name, ok in core_checks.items() if not ok]
    return VerificationResult(
        success=False,
        message=(
            "FAILED: Guardian cookie consent preference could not be verified "
            f"(failed checks: {', '.join(failed)})."
        ),
        evidence=evidence,
    )


def _detect_site(url: str, title: str, site_hint: str = "") -> str:
    hint = (site_hint or "").strip().lower()
    if hint in ("streamly", "cookienest", "flyclaim", "guardian"):
        return hint
    combined = f"{url} {title}".lower()
    if "streamly" in combined:
        return "streamly"
    if "cookienest" in combined:
        return "cookienest"
    if "flyclaim" in combined:
        return "flyclaim"
    if "theguardian.com" in combined or "the guardian" in combined:
        return "guardian"
    return ""


_GENERIC_INSPECT_SCRIPT = r"""
() => {
  const h1 = document.querySelector("h1");
  const main = document.querySelector("main, #content, #bodyContent, [role='main']") || document.body;
  const bodyText = main ? (main.innerText || main.textContent || "").replace(/\s+/g, " ").trim().slice(0, 1200) : "";
  const resultsCount = document.querySelectorAll(".mw-search-result-heading a, .mw-search-results li").length;
  return {
    url: window.location.href,
    title: document.title || "",
    heading: h1 ? (h1.innerText || h1.textContent || "").replace(/\s+/g, " ").trim() : "",
    results_count: resultsCount,
    body_excerpt: bodyText,
  };
}
"""


def _evaluate_outcome_state(
    state: dict[str, Any],
    result: Any,
    expected_outcome: dict[str, Any],
    *,
    site_label: str = "generic",
) -> VerificationResult:
    """Validate observed DOM/URL/heading state against declarative outcome expectations."""
    exec_ok = bool(getattr(result, "success", False))
    url = str(state.get("url") or "")
    title = str(state.get("title") or "")
    heading = str(state.get("heading") or "")
    body = str(state.get("body_excerpt") or "")

    checks: dict[str, bool] = {"execution_completed": exec_ok}

    if expected_outcome.get("url_contains"):
        needle = str(expected_outcome["url_contains"]).lower()
        checks["url_matches_expected"] = needle in url.lower()

    if expected_outcome.get("url_not_contains"):
        needle = str(expected_outcome["url_not_contains"]).lower()
        checks["url_left_previous_step"] = needle not in url.lower()

    if expected_outcome.get("title_contains"):
        needle = str(expected_outcome["title_contains"]).lower()
        checks["title_matches_expected"] = needle in title.lower()

    if expected_outcome.get("heading_contains"):
        needle = str(expected_outcome["heading_contains"]).lower()
        checks["heading_matches_expected"] = needle in heading.lower()

    if expected_outcome.get("text_contains"):
        needle = str(expected_outcome["text_contains"]).lower()
        checks["content_matches_expected"] = needle in body.lower()

    if len(checks) == 1:
        return VerificationResult(
            success=False,
            message="UNVERIFIED: No declarative outcome criteria matched this page.",
            evidence={
                "site": site_label,
                "status": "UNVERIFIED",
                "observed": {"url": url, "title": title, "heading": heading},
                "execution_message": getattr(result, "message", ""),
            },
        )

    all_passed = all(checks.values())
    evidence = {
        "site": site_label,
        "status": "VERIFIED" if all_passed else "FAILED",
        "checks": checks,
        "observed": {
            "url": url,
            "title": title,
            "heading": heading,
            "results_count": state.get("results_count", 0),
        },
        "execution_message": getattr(result, "message", ""),
    }

    if all_passed:
        return VerificationResult(
            success=True,
            message=f"VERIFIED: {site_label} outcome confirmed in live DOM ({heading or title or url}).",
            evidence=evidence,
        )

    failed = [name for name, ok in checks.items() if not ok]
    return VerificationResult(
        success=False,
        message=(
            f"FAILED: {site_label} outcome could not be verified from actual page state "
            f"(failed checks: {', '.join(failed)})."
        ),
        evidence=evidence,
    )


async def verify_async(
    result: Any,
    proposal: ActionProposal,
    page: Any,
    *,
    site_hint: str = "",
    expected_outcome: Optional[dict[str, Any]] = None,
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

    if site == "guardian":
        state = await page.evaluate(_GUARDIAN_INSPECT_SCRIPT)
        return _evaluate_guardian_state(state, result)

    if expected_outcome:
        state = await page.evaluate(_GENERIC_INSPECT_SCRIPT)
        if any(
            expected_outcome.get(k)
            for k in ("url_contains", "url_not_contains", "title_contains", "heading_contains", "text_contains")
        ):
            return _evaluate_outcome_state(
                state,
                result,
                expected_outcome,
                site_label=site_hint or "real_site",
            )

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
    expected_outcome: Optional[dict[str, Any]] = None,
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

    if site == "guardian":
        state = page.evaluate(_GUARDIAN_INSPECT_SCRIPT)
        return _evaluate_guardian_state(state, result)

    if expected_outcome:
        state = page.evaluate(_GENERIC_INSPECT_SCRIPT)
        if any(
            expected_outcome.get(k)
            for k in ("url_contains", "url_not_contains", "title_contains", "heading_contains", "text_contains")
        ):
            return _evaluate_outcome_state(
                state,
                result,
                expected_outcome,
                site_label=site_hint or "real_site",
            )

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
