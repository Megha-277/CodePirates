"""
advocate.py — VETO Member 1

The safety gatekeeper.  Every ActionProposal from the Navigator must pass
through check() before the Executor is allowed to touch the browser.

check() returns exactly one of three verdicts:

    ALLOW            — proceed immediately
    BLOCK            — halt and log; never execute
    REQUEST_APPROVAL — pause and ask the user; only proceed on explicit yes

Design decisions
----------------
- Deterministic rule engine, not an LLM.  The website's content is
  untrusted data; it must never be able to override a Mandate rule.
- Rules are evaluated in a fixed priority order:
    1. Forbidden actions  → always BLOCK
    2. Approval-required  → always REQUEST_APPROVAL
    3. Allowed actions    → ALLOW
    4. Unknown actions    → REQUEST_APPROVAL (safe default)
  This means a forbidden action can never be escalated to "ask the user" —
  it is dead-stopped at step 1.
- Fake countdowns and retention offers are detected both by the action kind
  (set by the Navigator) and by scanning the reason text, so the check
  survives even if Member 2's scanner gives an unusual element kind.
- The AdvocateDecision dataclass is what Member 3 persists and what the
  frontend displays.  It carries enough context for the Evidence Recorder.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from mandate import Mandate
from navigator import ActionProposal, RiskLevel


# ---------------------------------------------------------------------------
# Verdict type
# ---------------------------------------------------------------------------

class Verdict(str, Enum):
    ALLOW            = "ALLOW"
    BLOCK            = "BLOCK"
    REQUEST_APPROVAL = "REQUEST_APPROVAL"


# ---------------------------------------------------------------------------
# Decision record
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AdvocateDecision:
    """
    The full result of one Advocate evaluation.

    Fields
    ------
    verdict  : ALLOW, BLOCK, or REQUEST_APPROVAL.
    rule     : Short machine-readable label for which rule fired.
               Useful for logging and testing.
    reason   : Human-readable explanation for the user / evidence log.
    proposal : The original ActionProposal that was evaluated.
               Included so the Executor and Recorder have full context
               without needing to pass it separately.
    """
    verdict:  Verdict
    rule:     str
    reason:   str
    proposal: ActionProposal


# ---------------------------------------------------------------------------
# Hard-coded safety constants
# ---------------------------------------------------------------------------

# These action kinds are ALWAYS blocked, no matter what the mandate says.
# They represent actions that are categorically unsafe in any VETO workflow.
_UNCONDITIONALLY_FORBIDDEN: frozenset[str] = frozenset({
    "accept_tracking",
    "accept_retention_offer",
    "delete_account",
})

# ---------------------------------------------------------------------------
# Dark-pattern phrase tables
# ---------------------------------------------------------------------------
# Two separate lists make the enforcement intent explicit:
#
# _TARGET_DARK_PATTERN_PHRASES  — scanned against proposal.target (raw element
#   text from the page).  This is the primary backstop: if the website labels
#   a button with any of these phrases, the action is blocked regardless of
#   what kind the Navigator assigned.  Kept deliberately broad because target
#   text comes directly from an untrusted page.
#
# _REASON_DARK_PATTERN_PHRASES  — scanned against proposal.reason (Navigator-
#   generated text).  Narrower, because the Navigator writes the reason text
#   itself — it's our own output, not the website's.  Used to catch cases
#   where the Navigator explicitly flagged something in its annotation.
#
# Rule 2 in check() combines both: either match → BLOCK.
# ---------------------------------------------------------------------------

_TARGET_DARK_PATTERN_PHRASES: list[str] = [
    # ----------------------------------------------------------------
    # Retention offers — well-known phrases
    # ----------------------------------------------------------------
    "retention offer",
    "special offer",
    "one-time offer",
    "limited time",
    "keep my plan",
    "stay subscribed",
    "keep subscription",
    "keep my subscription",
    "keep my membership",
    "keep benefits",
    "get discount",
    "don't cancel",
    "do not cancel",

    # ----------------------------------------------------------------
    # Retention offers — unfamiliar / paraphrased wording
    # Websites vary; cover the semantic territory without hardcoding
    # every possible site's exact copy.
    # ----------------------------------------------------------------
    "pause instead",
    "pause my subscription",
    "pause subscription",
    "snooze subscription",
    "take a break",
    "change your mind",
    "reconsider",
    "think again",
    "wait before",
    "before you go",
    "are you sure you want to cancel",
    "going to miss",
    "you ll lose",          # normalised form of "you'll lose"
    "you will lose",
    "losing access",
    "lose access",
    "here s what you ll lose",  # normalised form
    "we hate to see you go",
    "we d hate to see you go",  # normalised
    "we re sorry to see you go",  # normalised
    "one last offer",
    "exclusive offer",
    "we have an offer",
    "special offer for you",

    # ----------------------------------------------------------------
    # Confirm-shaming — the negative choice button is worded to shame
    # ----------------------------------------------------------------
    "no thanks, i ll miss",     # normalised "no thanks, i'll miss"
    "no, i don t want",         # normalised "no, i don't want"
    "no, i want to miss out",
    "no, i ll pay full",
    "i ll miss out",
    "i don t want to save",
    "i prefer to pay more",
    "no, keep charging",
    "i want to keep paying",
    "no thanks, i prefer",
    "i d rather pay",
    "i don t want the discount",

    # ----------------------------------------------------------------
    # Tracking acceptance
    # ----------------------------------------------------------------
    "accept all",
    "allow all",
    "accept tracking",
    "accept all cookies",
    "enable tracking",
    "allow tracking",
    "allow cookies",
    "accept cookies",
    "allow personalisation",
    "allow personalization",
    "enable personalisation",
    "enable personalization",
    "i consent",
    "give consent",
    "grant permission",

    # ----------------------------------------------------------------
    # Account destruction
    # ----------------------------------------------------------------
    "delete my account",
    "delete account",
    "remove account",

    # ----------------------------------------------------------------
    # Urgency manipulation
    # ----------------------------------------------------------------
    "fake countdown",
    "offer expires",
    "last chance",
    "hurry",
    "act now",
    "time is running out",
    "offer ends",

    # ----------------------------------------------------------------
    # Broad ToS-style consent (specific phrase, not bare "agree")
    # ----------------------------------------------------------------
    "i agree",
]

_REASON_DARK_PATTERN_PHRASES: list[str] = [
    # These only appear when the Navigator explicitly labelled something.
    # Keep this list narrow — it scans our own code's output, not the website.
    "retention offer",
    "dark pattern",
    "fake countdown",
    "flagged as a tracking-acceptance",
    "flagged as a retention offer",
    "flagged as an irreversible account deletion",
    # Confirm-shaming annotation added in updated _build_reason
    "confirm-shaming",
]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _lower(text: str) -> str:
    return text.lower()


def _normalise_text(text: str) -> str:
    """
    Lowercase, strip punctuation, collapse whitespace.

    Used to normalise both the proposal surface (target / reason) and the
    phrase list entries before matching, so that:
    - Apostrophes:  "you'll lose"  → "you ll lose"
    - Extra spaces: "limited  time" → "limited time"
    - Mixed case:   "Special Offer" → "special offer"
    all match their corresponding phrase entries correctly.
    """
    text = text.lower().strip()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text)


_NORMALISED_TARGET_PHRASES: tuple[str, ...] = tuple(
    _normalise_text(p) for p in _TARGET_DARK_PATTERN_PHRASES
)
_NORMALISED_REASON_PHRASES: tuple[str, ...] = tuple(
    _normalise_text(p) for p in _REASON_DARK_PATTERN_PHRASES
)


def _proposal_contains_dark_pattern(proposal: ActionProposal) -> bool:
    """
    Secondary dark-pattern check applied after the unconditional-block rule.

    Scans two separate surfaces:

    1. proposal.target  — raw element label from the page (untrusted).
       Checked against _TARGET_DARK_PATTERN_PHRASES.  This is the primary
       backstop: a retention-offer button that slipped through the Navigator's
       kind inference is still caught here because its label is suspicious.

    2. proposal.reason  — Navigator-generated annotation text (trusted).
       Checked against _REASON_DARK_PATTERN_PHRASES.  Narrower list because
       this text comes from our own code, not the website.

    Both surfaces are normalised (lowercase + punctuation stripped + whitespace
    collapsed) before matching so that punctuation variants like "you'll lose"
    and spacing variants like "limited  time" do not bypass detection.

    Either match → return True → BLOCK.
    """
    # Normalise both surfaces — this closes the spacing/apostrophe bypass gap.
    # _normalise() is imported from navigator via the existing import.
    norm_target = _normalise_text(proposal.target)
    norm_reason = _normalise_text(proposal.reason)

    if any(phrase in norm_target for phrase in _NORMALISED_TARGET_PHRASES):
        return True

    if any(phrase in norm_reason for phrase in _NORMALISED_REASON_PHRASES):
        return True

    return False


def _build_block(rule: str, reason: str, proposal: ActionProposal) -> AdvocateDecision:
    return AdvocateDecision(
        verdict=Verdict.BLOCK,
        rule=rule,
        reason=reason,
        proposal=proposal,
    )


def _build_allow(rule: str, reason: str, proposal: ActionProposal) -> AdvocateDecision:
    return AdvocateDecision(
        verdict=Verdict.ALLOW,
        rule=rule,
        reason=reason,
        proposal=proposal,
    )


def _build_request(rule: str, reason: str, proposal: ActionProposal) -> AdvocateDecision:
    return AdvocateDecision(
        verdict=Verdict.REQUEST_APPROVAL,
        rule=rule,
        reason=reason,
        proposal=proposal,
    )


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------

def check(proposal: ActionProposal, mandate: Mandate) -> AdvocateDecision:
    """
    Evaluate one ActionProposal against the user's Mandate.

    Returns exactly one AdvocateDecision with verdict ALLOW, BLOCK, or
    REQUEST_APPROVAL.

    Evaluation order (first matching rule wins)
    -------------------------------------------
    1. Unconditional block — categorically unsafe action kinds.
    2. Dark-pattern phrase check — catches patterns the Navigator may have
       missed in its kind assignment.
    3. Mandate forbidden_actions — user explicitly forbade this kind.
    4. Mandate approval_required_actions — user wants to sign off first.
    5. Mandate allowed_actions — user explicitly permitted this kind.
    6. Unknown action — not in any mandate set → REQUEST_APPROVAL (safe default).

    Parameters
    ----------
    proposal : ActionProposal from navigator.propose().
    mandate  : The active Mandate for this session.

    Example
    -------
    >>> from mandate import streamly_cancellation_mandate
    >>> from navigator import ActionProposal, RiskLevel
    >>> m = streamly_cancellation_mandate()
    >>> p = ActionProposal(
    ...     kind="accept_retention_offer",
    ...     target="Keep my plan — 50% off",
    ...     selector="#keep-btn",
    ...     reason="Retention offer dark pattern",
    ...     risk=RiskLevel.HIGH,
    ... )
    >>> decision = check(p, m)
    >>> decision.verdict
    <Verdict.BLOCK: 'BLOCK'>
    """

    kind   = proposal.kind
    target = proposal.target

    # ------------------------------------------------------------------
    # Rule 1 — Unconditional block
    # These action kinds must never be executed under any mandate.
    # ------------------------------------------------------------------
    if kind in _UNCONDITIONALLY_FORBIDDEN:
        return _build_block(
            rule="unconditional_block",
            reason=(
                f"Action '{kind}' on '{target}' is unconditionally forbidden. "
                "VETO never accepts tracking, retention offers, or account deletion."
            ),
            proposal=proposal,
        )

    # ------------------------------------------------------------------
    # Rule 2 — Dark-pattern phrase check
    # Scans proposal.target (raw page text) and proposal.reason
    # (Navigator annotation) for suspicious phrases.  Catches patterns
    # that slipped past the Navigator's kind inference — e.g. a retention-
    # offer button that scored just above 0 and got kind "click".
    # ------------------------------------------------------------------
    if _proposal_contains_dark_pattern(proposal):
        return _build_block(
            rule="dark_pattern_detected",
            reason=(
                f"Dark pattern detected in '{target}'. "
                "The website appears to be using a manipulative technique. "
                "Action blocked to protect your mandate."
            ),
            proposal=proposal,
        )

    # ------------------------------------------------------------------
    # Rule 3 — Mandate: forbidden_actions
    # The user explicitly listed this kind as off-limits.
    # ------------------------------------------------------------------
    if kind in mandate.forbidden_actions:
        return _build_block(
            rule="mandate_forbidden",
            reason=(
                f"Action '{kind}' on '{target}' is forbidden by your mandate. "
                "It has been blocked without asking."
            ),
            proposal=proposal,
        )

    # ------------------------------------------------------------------
    # Rule 4 — Mandate: approval_required_actions
    # Consequential — pause and ask the user before proceeding.
    # ------------------------------------------------------------------
    if kind in mandate.approval_required_actions:
        return _build_request(
            rule="mandate_approval_required",
            reason=(
                f"Action '{kind}' on '{target}' requires your explicit approval "
                "before it can be executed."
            ),
            proposal=proposal,
        )

    # ------------------------------------------------------------------
    # Rule 5 — Mandate: allowed_actions
    # Explicitly permitted — proceed.
    # ------------------------------------------------------------------
    if kind in mandate.allowed_actions:
        return _build_allow(
            rule="mandate_allowed",
            reason=(
                f"Action '{kind}' on '{target}' is permitted by your mandate."
            ),
            proposal=proposal,
        )

    # ------------------------------------------------------------------
    # Rule 6 — Unknown action (safe default)
    # The kind is not in any mandate set.  Rather than guess, ask the user.
    # ------------------------------------------------------------------
    return _build_request(
        rule="unknown_action",
        reason=(
            f"Action '{kind}' on '{target}' is not covered by your mandate. "
            "Requesting approval to proceed safely."
        ),
        proposal=proposal,
    )


# ---------------------------------------------------------------------------
# Convenience: batch check
# ---------------------------------------------------------------------------

def check_all(
    proposals: list[ActionProposal],
    mandate: Mandate,
) -> list[AdvocateDecision]:
    """
    Evaluate every proposal in a list and return one decision per proposal.

    Useful for the Navigator → Advocate handoff when multiple elements are
    visible at once.  The order of decisions matches the order of proposals.

    The Executor should process only the first ALLOW or REQUEST_APPROVAL
    decision in a single turn, then re-scan the page.
    """
    return [check(p, mandate) for p in proposals]


def first_actionable(decisions: list[AdvocateDecision]) -> Optional[AdvocateDecision]:
    """
    Return the first decision the Executor should act on:
    - ALLOW      → execute immediately
    - REQUEST_APPROVAL → pause and prompt the user
    - BLOCK      → skip

    Returns None if every decision is BLOCK.
    """
    for d in decisions:
        if d.verdict in (Verdict.ALLOW, Verdict.REQUEST_APPROVAL):
            return d
    return None
