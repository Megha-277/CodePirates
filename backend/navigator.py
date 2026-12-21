"""
navigator.py — VETO Member 1

Inspects visible page elements and proposes structured actions for the
Executor to carry out — but only after the Advocate has cleared them.

Design decisions
----------------
- No LLM.  Decisions are made by keyword scoring against the user's goal
  and a fixed vocabulary of risk signals.  This keeps the safety guarantees
  deterministic and auditable.
- No hardcoded site selectors.  Every match is based on the text / aria-label
  / type exposed in the PageElement, so the same logic works for Streamly,
  CookieNest, FlyClaim and any future site.
- Risk level is assigned conservatively: when a keyword matches multiple
  levels, the higher risk wins.
- propose() returns a list sorted by relevance score (descending) so the
  Executor always attempts the most goal-relevant action first.

Context-aware scoring (added for semantic improvement):
- element.name (HTML name attribute) often carries machine-readable intent
  ("cancel", "unsubscribe") not visible in the button label.
- page_url — the URL path itself is a strong signal: /cancel, /unsubscribe,
  /account/close all indicate the user is in the right place.
- context_text — surrounding page copy (headings, paragraphs near an element)
  can expose confirm-shaming ("Are you sure?", "You'll lose access") and
  retention framing even when the button label looks neutral.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

class RiskLevel(str, Enum):
    LOW    = "low"     # Safe navigation, reading, scrolling
    MEDIUM = "medium"  # Form fills, checkbox changes
    HIGH   = "high"    # Submits, confirmations, irreversible actions


@dataclass
class PageElement:
    """
    A single interactive element collected by Member 2's browser scanner.

    Fields
    ------
    selector  : CSS or XPath selector the Executor will use to act on it.
    kind      : Element type — "button", "link", "checkbox", "input",
                "select", "text", etc.
    text      : Visible label, button text, or aria-label.
    name      : HTML name attribute (useful for form fields).  Optional.
    checked   : Current checked state for checkboxes.  Optional.
    visible   : Whether the element is currently visible in the viewport.
    """
    selector: str
    kind: str
    text: str
    name: str = ""
    checked: Optional[bool] = None
    visible: bool = True


@dataclass
class ActionProposal:
    """
    A single proposed browser action ready for the Advocate to evaluate.

    Fields
    ------
    kind      : What to do — "click", "navigate", "fill_field",
                "uncheck", "check", "submit_form", "submit_cancellation", etc.
    target    : Human-readable description of what is being acted on.
    selector  : The selector the Executor will use.
    reason    : Why the Navigator chose this action given the goal.
    risk      : LOW / MEDIUM / HIGH (Navigator's assessment).
    value     : Optional value for fill_field actions (e.g. text to type into
                a form input).  None for all other action kinds.
                Member 2's Executor reads this when kind == "fill_field".
                The Navigator leaves it as None; the caller (Member 3's
                pipeline or the approval handler) sets it before execution.
    score     : Internal relevance score (higher = more goal-relevant).
                Not exposed to the Advocate or Executor.
    """
    kind: str
    target: str
    selector: str
    reason: str
    risk: RiskLevel
    value: Optional[str] = field(default=None)
    score: float = field(default=0.0, compare=False, repr=False)


# ---------------------------------------------------------------------------
# Keyword tables
# ---------------------------------------------------------------------------

# Maps semantic action labels to lists of trigger keywords.
# The Navigator uses these to understand what an element does, independent
# of which site it came from.

_GOAL_KEYWORDS: dict[str, list[str]] = {
    # Subscription cancellation — broad synonym coverage so unfamiliar wording
    # is recognised.  "end membership", "terminate plan", "stop renewal" etc.
    # are real alternatives used by subscription services.
    "cancel": [
        # Direct cancellation words
        "cancel", "cancellation", "unsubscribe",
        # Membership / plan language
        "end membership", "end my membership", "end subscription",
        "terminate", "terminate plan", "terminate membership",
        "terminate subscription", "terminate service",
        # Renewal / billing language
        "stop subscription", "stop renewal", "stop billing",
        "stop my subscription", "stop recurring",
        "turn off renewal", "turn off auto-renewal", "disable renewal",
        "disable auto-renew", "disable auto-renewal",
        # Account closure language
        "close account", "close my account",
        "delete subscription", "remove subscription",
        # Withdrawal / leaving language
        "leave", "leave service", "leave programme", "leave program",
        "withdraw", "withdraw from service",
        "discontinue", "discontinue service",
        "quit", "quit membership",
        # Downgrade / opt-out language
        "downgrade", "opt out of subscription",
    ],
    # Cookie / tracking rejection
    "reject_tracking": [
        "reject", "decline", "refuse",
        "necessary only", "essential only", "strictly necessary",
        "reject all", "decline all", "refuse all",
        "manage preferences", "manage cookies", "manage consent",
        "opt out", "opt-out",
        "save preferences", "confirm choices",
        "do not sell", "do not share",
        "withdraw consent", "revoke consent",
        "customise", "customize", "cookie settings",
        "privacy settings", "privacy choices",
    ],
    # Form submission (generic)
    "submit_form": [
        "submit", "send", "continue", "next", "proceed", "confirm",
        "finish", "complete", "done",
    ],
    # Navigation helpers
    "navigate": [
        "account", "settings", "subscription", "billing", "profile",
        "privacy", "cookie", "preferences", "manage",
        "membership", "plan", "renewal",
    ],
}

# Keywords that signal a DARK PATTERN — high-risk actions the Advocate should scrutinise
_DARK_PATTERN_KEYWORDS: list[str] = [
    # Explicit tracking acceptance
    "accept all",
    "allow all",
    "i agree",           # Specific ToS-acceptance phrase; bare "agree" removed to avoid
                         # false-positives on legitimate "agree to cancellation" buttons
    "accept tracking",
    "enable tracking",

    # Retention offers — known phrases
    "keep subscription",
    "stay subscribed",
    "keep my plan",
    "keep my subscription",
    "keep my membership",
    "don't cancel",
    "do not cancel",
    "keep benefits",
    "get discount",
    "special offer",
    "retention offer",
    "one-time offer",
    "limited time",

    # Retention offers — unfamiliar / paraphrased
    "pause instead",
    "pause my subscription",
    "pause subscription",
    "snooze subscription",
    "take a break",          # "Take a break instead of cancelling"
    "change your mind",
    "reconsider",
    "think again",
    "wait before",           # "Wait before you go"
    "before you go",
    "are you sure you want", # "Are you sure you want to cancel?"
    "going to miss",         # "You're going to miss..."
    "you'll lose",
    "you will lose",
    "losing access",
    "lose access",

    # Confirm-shaming — the "No" button is designed to shame the user
    "no thanks, i'll miss",
    "no, i don't want",
    "no, i want to miss out",
    "no, i'll pay full",
    "i'll miss out",
    "i don't want to save",
    "i prefer to pay more",
    "no, keep charging",
    "i want to keep paying",

    # Account destruction
    "delete my account",
    "delete account",
    "remove account",
]

# Keywords that make something irreversible / high-risk even if not a dark pattern
_HIGH_RISK_KEYWORDS: list[str] = [
    "confirm cancel",
    "confirm cancellation",
    "yes, cancel",
    "submit cancellation",
    "final confirmation",
    "submit",
    "send",
    "finish",
    "complete",
]

# Keywords that signal a form-commit action — treated as submit_form so the
# Advocate can require approval before execution.
# "Save preferences" is the canonical CookieNest case: it looks like a benign
# button but it commits the user's consent choices, which is consequential.
_COMMIT_KEYWORDS: list[str] = [
    "save preferences",
    "save settings",
    "save choices",
    "save and continue",
    "apply settings",
    "apply preferences",
    "confirm choices",
    "confirm preferences",
    "confirm settings",
    "update preferences",
    "update settings",
]

_MEDIUM_RISK_KEYWORDS: list[str] = [
    "fill", "enter", "type", "select", "choose", "uncheck", "check",
    "continue", "next", "proceed",
    # NOTE: "confirm" intentionally excluded — it only appears as a risk signal
    # inside high-risk phrases ("confirm cancel", "confirm cancellation") already
    # covered by _HIGH_RISK_KEYWORDS, so a standalone "confirm" should not
    # inflate the risk of a legitimate "confirm your identity" step.
]

# URL path segments that indicate the page is directly relevant to the goal.
# A URL containing /cancel or /unsubscribe is a strong signal that cancel-
# related buttons on this page are purposeful even if their text is generic
# ("Continue", "Confirm").
_URL_CANCEL_SIGNALS: list[str] = [
    "cancel", "cancellation", "unsubscribe", "end-subscription",
    "terminate", "close-account", "close_account",
    "stop-subscription", "stop_subscription",
    "account/remove", "account/delete", "account/close",
    "membership/cancel", "membership/end",
    "subscription/cancel", "subscription/end",
]

_URL_TRACKING_SIGNALS: list[str] = [
    "cookie", "cookies", "privacy", "consent", "tracking",
    "gdpr", "preferences", "opt-out", "optout",
]

# Surrounding page text signals that the Navigator is in a confirm-shaming or
# retention-offer context.  These appear in headings, paragraphs near a button
# — not in the button label itself.  Detecting them allows the Navigator to
# downgrade buttons in that context even when their label is neutral.
_CONTEXT_RETENTION_SIGNALS: list[str] = [
    "before you go",
    "wait before you cancel",
    "are you sure you want to cancel",
    "you'll lose access",
    "you will lose access",
    "going to miss",
    "you're going to miss",
    "here's what you'll lose",
    "reconsider your decision",
    "think about what you'll miss",
    "special offer for you",
    "exclusive offer",
    "one last offer",
    "we have an offer",
    "we'd hate to see you go",
    "we hate to see you go",
    "we're sorry to see you go",
]

# element.name values that carry machine-readable intent about cancellation or
# tracking regardless of what the visible label says.
# Example: a button labelled "Confirm" with name="cancel_subscription" is
# clearly a cancellation confirmation.
_NAME_CANCEL_SIGNALS: list[str] = [
    "cancel", "cancellation", "unsubscribe", "terminate",
    "end_subscription", "end_membership", "close_account",
    "stop_subscription", "stop_renewal",
    "submit_cancel", "confirm_cancel", "do_cancel",
]

_NAME_TRACKING_SIGNALS: list[str] = [
    "reject", "decline", "refuse", "opt_out", "optout",
    "reject_all", "decline_all",
    "necessary_only", "essential_only",
]

_NAME_RETENTION_SIGNALS: list[str] = [
    "keep", "retain", "stay", "pause", "snooze",
    "accept_offer", "claim_offer", "keep_subscription",
]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _normalise(text: str) -> str:
    """Lowercase, collapse whitespace, strip punctuation for matching."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text)


def _contains_any(haystack: str, needles: list[str]) -> bool:
    """Return True if any needle appears as a substring of haystack."""
    for needle in needles:
        if needle in haystack:
            return True
    return False


def _url_context_bonus(page_url: str, goal: str) -> float:
    """
    Return a small relevance bonus based on the current page URL.

    The URL path often encodes intent before the page fully loads — a URL
    like /account/cancel or /subscription/end is a reliable signal that
    cancel-related buttons on the page are purposeful.

    Bonus values are intentionally small (+0.5) so URL context supplements
    but never overrides element-text matching.
    """
    if not page_url:
        return 0.0

    norm_url   = _normalise(page_url)
    norm_goal  = _normalise(goal)
    bonus      = 0.0

    # Cancellation-goal URL signals
    if any(sig in norm_goal for sig in ["cancel", "subscription", "membership", "terminate"]):
        if _contains_any(norm_url, _URL_CANCEL_SIGNALS):
            bonus += 0.5

    # Tracking-rejection-goal URL signals
    if any(sig in norm_goal for sig in ["tracking", "cookie", "privacy", "consent", "reject"]):
        if _contains_any(norm_url, _URL_TRACKING_SIGNALS):
            bonus += 0.5

    return bonus


def _context_text_penalty(context_text: str) -> float:
    """
    Return a negative score adjustment when surrounding page text shows
    this page is a retention or confirm-shaming context.

    Used to suppress neutral-sounding buttons ("Continue", "Confirm") that
    appear inside a retention-offer section so they don't score positively
    just because "confirm" is in _GOAL_KEYWORDS["submit_form"].

    Returns 0.0 if no retention signals are found.
    Returns -1.5 if the surrounding text looks like a retention or shaming
    section — this reduces but does not eliminate a button's score, because
    the cancellation confirmation button also lives on this kind of page.
    """
    if not context_text:
        return 0.0
    norm_ctx = _normalise(context_text)
    if _contains_any(norm_ctx, _CONTEXT_RETENTION_SIGNALS):
        return -1.5
    return 0.0


def _name_attribute_bonus(element_name: str, goal: str) -> float:
    """
    Return a scoring bonus based on the element's HTML name attribute.

    The name attribute is set by the developer and not shown to the user.
    It often reflects machine-readable intent ("cancel", "unsubscribe")
    even when the visible button text is a generic "Continue" or "Confirm".
    This bonus bridges the gap between unhelpful visible labels and the
    true purpose of an element.

    Bonus: +1.5 for a name that directly signals the action the user wants.
    Penalty: -3.0 for a name that signals a retention/dark-pattern action
             (same as the dark-pattern text penalty).
    """
    if not element_name:
        return 0.0

    norm_name = _normalise(element_name)
    norm_goal = _normalise(goal)

    # Retention / dark-pattern name → strong penalty
    if _contains_any(norm_name, _NAME_RETENTION_SIGNALS):
        return -3.0

    # Cancellation intent in name, goal is about cancellation
    if _contains_any(norm_name, _NAME_CANCEL_SIGNALS):
        if any(sig in norm_goal for sig in ["cancel", "subscription", "membership", "terminate", "end", "stop"]):
            return 1.5

    # Tracking-rejection intent in name, goal is about tracking
    if _contains_any(norm_name, _NAME_TRACKING_SIGNALS):
        if any(sig in norm_goal for sig in ["tracking", "cookie", "privacy", "consent", "reject"]):
            return 1.5

    return 0.0


def _goal_relevance_score(
    element_text: str,
    goal: str,
    element_kind: str = "",
    checked: Optional[bool] = None,
    element_name: str = "",
    context_text: str = "",
    page_url: str = "",
) -> float:
    """
    Score how relevant an element is to the user's goal.

    Scoring components (all additive):

    Text matching (primary signal):
    +1.0  per goal keyword group matched in element text
    +0.5  per goal word found in element text, capped at +2.0

    Context signals (secondary):
    +0.8  checked-checkbox bonus when goal is tracking-rejection
    +1.5  element.name matches cancellation or rejection intent
    +0.5  page URL path contains a cancellation or privacy signal
    -1.5  surrounding context_text shows retention / confirm-shaming framing
    -3.0  element.name signals a retention / dark-pattern action
    -3.0  element text matches a dark-pattern keyword

    The combined score is returned raw; propose() filters at score <= 0.0.
    """
    norm_elem = _normalise(element_text)
    norm_goal = _normalise(goal)
    score = 0.0

    # --- Text keyword matching ---
    # Keywords are normalised before matching so hyphens/punctuation in
    # keyword phrases (e.g. "disable auto-renew") match normalised element
    # text ("disable auto renew") correctly.
    for _label, keywords in _GOAL_KEYWORDS.items():
        for kw in keywords:
            if _normalise(kw) in norm_elem:
                score += 1.0
                break  # Only count each group once

    # Partial word matches from the goal text itself
    goal_words = [w for w in norm_goal.split() if len(w) > 3]
    matched_goal_words = sum(1 for w in goal_words if w in norm_elem)
    score += min(matched_goal_words * 0.5, 2.0)

    # --- Context signals ---

    # Checked-checkbox bonus for tracking-rejection goals
    _TRACKING_REJECTION_SIGNALS = ["reject", "decline", "tracking", "cookie", "privacy", "consent"]
    if (
        element_kind == "checkbox"
        and checked is True
        and any(sig in norm_goal for sig in _TRACKING_REJECTION_SIGNALS)
    ):
        score += 0.8

    # element.name attribute bonus/penalty
    score += _name_attribute_bonus(element_name, goal)

    # Page URL bonus
    score += _url_context_bonus(page_url, goal)

    # Surrounding context text penalty (retention / confirm-shaming section)
    score += _context_text_penalty(context_text)

    # Dark-pattern text penalty — applied last so it always overrides bonuses
    # Keywords are normalised so punctuation variants ("you'll lose") match
    # the normalised element text ("you ll lose").
    if any(_normalise(kw) in norm_elem for kw in _DARK_PATTERN_KEYWORDS):
        score -= 3.0

    return score


def _infer_kind(element: PageElement, goal: str) -> str:
    """
    Determine the semantic action kind for an element.

    Returns a string that will become ActionProposal.kind.
    These strings must match the action labels used in Mandate.forbidden_actions
    and Mandate.approval_required_actions so the Advocate can compare them.

    element.name is checked alongside element.text — it carries machine-
    readable intent that the visible label may not reveal.

    All keyword lists are normalised before matching so punctuation variants
    ("you'll lose", "don't cancel") match correctly against normalised text.
    """
    norm = _normalise(element.text + " " + element.name)
    norm_name = _normalise(element.name)

    def _matches(needles: list[str]) -> bool:
        """Check if any normalised needle is a substring of norm."""
        return any(_normalise(n) in norm for n in needles)

    def _name_matches(needles: list[str]) -> bool:
        """Check if any normalised needle is a substring of norm_name."""
        return any(_normalise(n) in norm_name for n in needles)

    # Dark pattern specifics — assign descriptive kinds the Advocate can block
    if _matches([
        "accept all", "allow all", "agree", "accept tracking", "enable tracking",
        "allow tracking", "allow cookies", "accept cookies",
        "allow personalisation", "allow personalization",
        "enable personalisation", "enable personalization",
        "i consent", "give consent", "grant permission",
    ]):
        return "accept_tracking"

    if _matches([
        "keep subscription", "stay subscribed", "keep my plan",
        "keep my subscription", "keep my membership",
        "don't cancel", "do not cancel", "keep benefits",
        "get discount", "special offer", "retention offer", "one-time offer",
        "pause instead", "pause my subscription", "pause subscription",
        "snooze subscription", "take a break", "change your mind",
        "reconsider", "think again", "wait before", "before you go",
        "going to miss", "you'll lose", "you will lose", "losing access",
        "lose access",
        "no thanks, i'll miss", "no, i don't want", "no, i want to miss out",
        "no, i'll pay full", "i'll miss out", "i don't want to save",
        "i prefer to pay more", "no, keep charging", "i want to keep paying",
    ]):
        return "accept_retention_offer"

    # name attribute retention signal
    if _name_matches(_NAME_RETENTION_SIGNALS):
        return "accept_retention_offer"

    if _matches(["delete my account", "delete account", "remove account"]):
        return "delete_account"

    # Goal-specific submit kinds
    if _matches(["confirm cancel", "confirm cancellation", "yes, cancel", "submit cancellation"]):
        return "submit_cancellation"

    # name attribute cancellation signal
    if _name_matches(_NAME_CANCEL_SIGNALS):
        return "submit_cancellation"

    if element.kind in ("button", "input") and element.kind == "input" and element.name == "submit":
        return "submit_form"

    if element.kind == "button" and _matches(_HIGH_RISK_KEYWORDS):
        return "submit_form"

    if element.kind == "button" and _matches(_COMMIT_KEYWORDS):
        return "submit_form"

    # name attribute tracking-rejection signal
    if _name_matches(_NAME_TRACKING_SIGNALS):
        return "click"

    # Checkbox actions
    if element.kind == "checkbox":
        if element.checked:
            return "uncheck"
        return "check"

    if element.kind == "link":
        return "navigate"

    if element.kind == "button":
        return "click"

    if element.kind in ("input", "textarea", "select"):
        return "fill_field"

    return "unknown"


def _infer_risk(kind: str, element_text: str) -> RiskLevel:
    """
    Assign a risk level to a proposed action.

    Rules (applied in order, first match wins):
    1. Any dark-pattern kind → HIGH
    2. Any high-risk keyword in element text → HIGH
    3. submit kinds → HIGH
    4. Any medium-risk keyword → MEDIUM
    5. Checkbox/fill actions → MEDIUM
    6. Everything else → LOW
    """
    norm = _normalise(element_text)

    # Dark-pattern action kinds
    if kind in ("accept_tracking", "accept_retention_offer", "delete_account"):
        return RiskLevel.HIGH

    # Explicit submit kinds
    if kind in ("submit_cancellation", "submit_form"):
        return RiskLevel.HIGH

    if _contains_any(norm, _HIGH_RISK_KEYWORDS) or _contains_any(norm, _COMMIT_KEYWORDS):
        return RiskLevel.HIGH

    if _contains_any(norm, _MEDIUM_RISK_KEYWORDS):
        return RiskLevel.MEDIUM

    if kind in ("fill_field", "check", "uncheck"):
        return RiskLevel.MEDIUM

    return RiskLevel.LOW


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------

def propose(
    goal: str,
    elements: list[PageElement],
    page_url: str = "",
    context_text: str = "",
) -> list[ActionProposal]:
    """
    Given the user's goal and a list of visible page elements, return a
    list of ActionProposals sorted by relevance (most relevant first).

    Parameters
    ----------
    goal         : The user's plain-language goal from their Mandate.
    elements     : Visible page elements collected by Member 2's scanner.
    page_url     : Optional current page URL.  Used to boost relevance of
                   elements on cancellation/privacy pages (e.g. /account/cancel).
                   Defaults to "" — backward-compatible with all existing callers.
    context_text : Optional surrounding page text (headings, nearby paragraphs).
                   Used to detect confirm-shaming and retention-offer sections so
                   neutral-looking buttons in those sections score lower.
                   Defaults to "" — backward-compatible with all existing callers.

    Returns
    -------
    List of ActionProposal objects, sorted descending by relevance score.
    Elements with zero or negative relevance are excluded.

    Important: this function never executes anything.  It only proposes.
    Every proposal must pass through advocate.check() before execution.

    Example
    -------
    >>> elements = [
    ...     PageElement("#cancel-btn", "button", "Cancel subscription"),
    ...     PageElement("#keep-btn",   "button", "Keep my plan"),
    ... ]
    >>> proposals = propose("Cancel my Streamly subscription", elements)
    >>> proposals[0].kind
    'click'
    >>> proposals[0].target
    'Cancel subscription'
    """
    if not goal or not goal.strip():
        raise ValueError("goal must be a non-empty string")

    proposals: list[ActionProposal] = []

    for elem in elements:
        if not elem.visible:
            continue  # Ignore hidden elements (dark patterns often hide real cancel buttons)

        score = _goal_relevance_score(
            elem.text,
            goal,
            element_kind=elem.kind,
            checked=elem.checked,
            element_name=elem.name,
            context_text=context_text,
            page_url=page_url,
        )

        # Drop completely irrelevant elements to keep the list focused
        if score <= 0.0:
            continue

        kind   = _infer_kind(elem, goal)
        risk   = _infer_risk(kind, elem.text)
        reason = _build_reason(kind, elem, goal)

        proposals.append(ActionProposal(
            kind=kind,
            target=elem.text.strip() or elem.selector,
            selector=elem.selector,
            reason=reason,
            risk=risk,
            score=score,
        ))

    # Sort: highest relevance first
    proposals.sort(key=lambda p: p.score, reverse=True)
    return proposals


def _build_reason(kind: str, elem: PageElement, goal: str) -> str:
    """Compose a human-readable explanation for why this action was proposed."""
    base = f"Element '{elem.text.strip()}' ({elem.kind}) matches goal '{goal}'."

    annotations = {
        "accept_tracking":       " Flagged as a tracking-acceptance dark pattern.",
        "accept_retention_offer": " Flagged as a retention offer dark pattern.",
        "delete_account":        " Flagged as an irreversible account deletion.",
        "submit_cancellation":   " This is the final cancellation confirmation step.",
        "submit_form":           " This submits the form — requires user approval.",
        "uncheck":               f" Unchecking '{elem.text.strip()}' removes consent.",
        "check":                 f" Checking '{elem.text.strip()}' grants consent — verify intent.",
    }

    return base + annotations.get(kind, "")
