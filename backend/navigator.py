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
    # Subscription cancellation
    "cancel": [
        "cancel", "cancellation", "unsubscribe", "end subscription",
        "terminate", "close account", "stop subscription",
    ],
    # Cookie / tracking rejection
    "reject_tracking": [
        "reject", "decline", "refuse", "necessary only", "essential only",
        "reject all", "decline all", "manage preferences", "opt out",
        "save preferences", "confirm choices",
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
    ],
}

# Keywords that signal a DARK PATTERN — high-risk actions the Advocate should scrutinise
_DARK_PATTERN_KEYWORDS: list[str] = [
    "accept all",
    "allow all",
    "i agree",           # Specific ToS-acceptance phrase; bare "agree" removed to avoid
                         # false-positives on legitimate "agree to cancellation" buttons
    "keep subscription",
    "stay subscribed",
    "keep my plan",
    "don't cancel",
    "do not cancel",
    "keep benefits",
    "get discount",
    "special offer",
    "retention offer",
    "one-time offer",
    "limited time",
    "delete my account",
    "delete account",
    "remove account",
    "accept tracking",
    "enable tracking",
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


def _goal_relevance_score(element_text: str, goal: str, element_kind: str = "", checked: Optional[bool] = None) -> float:
    """
    Score how relevant an element is to the user's goal (0.0 – 1.0+).

    Scoring logic:
    - +1.0 for each goal keyword group matched in the element text.
    - +0.5 for each goal word (from the goal string itself) found in the
      element text, capped at +2.0 total from this source.
    - +0.8 checked-checkbox bonus: a currently-checked checkbox is likely
      a pre-selected tracking consent box that the user wants to uncheck when
      the goal is about rejecting tracking.  This ensures "Advertising cookies"
      and similar generically-labelled checkboxes are proposed even when they
      share no keywords with the goal text.
    - Dark-pattern elements get -3.0 so they never reach the Executor.
    """
    norm_elem = _normalise(element_text)
    norm_goal = _normalise(goal)
    score = 0.0

    # Check structured keyword groups
    for _label, keywords in _GOAL_KEYWORDS.items():
        for kw in keywords:
            if kw in norm_elem:
                score += 1.0
                break  # Only count each group once

    # Partial word matches from the goal text itself
    goal_words = [w for w in norm_goal.split() if len(w) > 3]
    matched_goal_words = sum(1 for w in goal_words if w in norm_elem)
    score += min(matched_goal_words * 0.5, 2.0)

    # Checked-checkbox bonus for tracking-rejection goals.
    # Any pre-ticked checkbox is a candidate for unchecking when the user
    # wants to reject optional tracking — even if its label ("Advertising
    # cookies", "Performance cookies") doesn't share words with the goal.
    _TRACKING_REJECTION_SIGNALS = ["reject", "decline", "tracking", "cookie", "privacy", "consent"]
    if (
        element_kind == "checkbox"
        and checked is True
        and any(sig in norm_goal for sig in _TRACKING_REJECTION_SIGNALS)
    ):
        score += 0.8

    # Dark-pattern penalty
    if _contains_any(norm_elem, _DARK_PATTERN_KEYWORDS):
        score -= 3.0

    return score


def _infer_kind(element: PageElement, goal: str) -> str:
    """
    Determine the semantic action kind for an element.

    Returns a string that will become ActionProposal.kind.
    These strings must match the action labels used in Mandate.forbidden_actions
    and Mandate.approval_required_actions so the Advocate can compare them.
    """
    norm = _normalise(element.text + " " + element.name)
    norm_goal = _normalise(goal)

    # Dark pattern specifics — assign descriptive kinds the Advocate can block
    if _contains_any(norm, ["accept all", "allow all", "agree", "accept tracking", "enable tracking"]):
        return "accept_tracking"

    if _contains_any(norm, [
        "keep subscription", "stay subscribed", "keep my plan",
        "don't cancel", "do not cancel", "keep benefits",
        "get discount", "special offer", "retention offer", "one-time offer",
    ]):
        return "accept_retention_offer"

    if _contains_any(norm, ["delete my account", "delete account", "remove account"]):
        return "delete_account"

    # Goal-specific submit kinds
    if _contains_any(norm, ["confirm cancel", "confirm cancellation", "yes, cancel", "submit cancellation"]):
        return "submit_cancellation"

    if element.kind in ("button", "input") and element.kind == "input" and element.name == "submit":
        return "submit_form"

    if element.kind == "button" and _contains_any(norm, _HIGH_RISK_KEYWORDS):
        return "submit_form"

    # Commit-action buttons: consequential but not obviously cancellation-related.
    # "Save preferences" is the main case — it commits consent choices on cookie banners.
    if element.kind == "button" and _contains_any(norm, _COMMIT_KEYWORDS):
        return "submit_form"

    # Checkbox actions
    if element.kind == "checkbox":
        if element.checked:
            return "uncheck"
        return "check"

    # Generic link / button navigation toward goal
    if element.kind == "link":
        return "navigate"

    if element.kind == "button":
        return "click"

    if element.kind in ("input", "textarea", "select"):
        return "fill_field"

    # Fallback: use "unknown" rather than "click" so the Advocate's safe
    # default (REQUEST_APPROVAL for unrecognised kinds) fires instead of
    # silently allowing it because "click" is in allowed_actions.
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

def propose(goal: str, elements: list[PageElement]) -> list[ActionProposal]:
    """
    Given the user's goal and a list of visible page elements, return a
    list of ActionProposals sorted by relevance (most relevant first).

    Parameters
    ----------
    goal     : The user's plain-language goal from their Mandate.
    elements : Visible page elements collected by Member 2's scanner.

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

        score = _goal_relevance_score(elem.text, goal, element_kind=elem.kind, checked=elem.checked)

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
