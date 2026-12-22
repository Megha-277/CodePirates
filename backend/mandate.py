"""
mandate.py — VETO Member 1

Stores the user's intent and safety boundaries for a single session.

A Mandate is created once per workflow (e.g. "cancel Streamly subscription")
and is passed unchanged through the entire pipeline.  Every decision the
Advocate makes is derived solely from the Mandate — the website never touches it.

Design decisions:
- Plain dataclass: no ORM, no DB at this layer.  Member 3 persists it via SQLite.
- All action sets are frozensets so they cannot be mutated after creation.
- data_sharing_restrictions is a free-form dict for extensibility (e.g. block
  sharing with "analytics", "advertising", etc.).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True)
class Mandate:
    """
    Immutable record of what the user wants and what is off-limits.

    Fields
    ------
    goal : str
        Plain-language description of what the user wants to achieve.
        Example: "Cancel my Streamly subscription"

    allowed_actions : frozenset[str]
        Action kinds the Advocate may approve without asking.
        Example: {"click", "navigate", "read"}

    forbidden_actions : frozenset[str]
        Action kinds or semantic labels the Advocate must always block,
        regardless of anything the website says.
        Example: {"accept_tracking", "accept_retention_offer", "delete_account"}

    approval_required_actions : frozenset[str]
        Action kinds or semantic labels that need explicit user sign-off
        before the Executor may proceed.
        Example: {"submit_cancellation", "submit_form"}

    data_sharing_restrictions : MappingProxyType[str, Any]
        Fine-grained data-sharing policy, read-only after creation.
        Example: {"block_analytics": True, "block_advertising": True}
        Defaults to blocking everything if empty — this is the safe default.
        Stored as MappingProxyType so external code cannot mutate it after the
        Mandate is created (consistent with the immutability of the action sets).
    """

    goal: str
    allowed_actions: frozenset[str]
    forbidden_actions: frozenset[str]
    approval_required_actions: frozenset[str]
    data_sharing_restrictions: MappingProxyType = field(
        default_factory=lambda: MappingProxyType({}), compare=False, hash=False
    )


def create_mandate(data: dict[str, Any]) -> Mandate:
    """
    Build a Mandate from a plain dictionary (e.g. parsed from JSON).

    Expected keys
    -------------
    goal                       : str            (required)
    allowed_actions            : list[str]       (optional, default [])
    forbidden_actions          : list[str]       (optional, default [])
    approval_required_actions  : list[str]       (optional, default [])
    data_sharing_restrictions  : dict[str, Any]  (optional, default {})

    Raises
    ------
    ValueError  if `goal` is missing or empty.

    Example
    -------
    >>> m = create_mandate({
    ...     "goal": "Cancel Streamly subscription",
    ...     "allowed_actions": ["click", "navigate", "read"],
    ...     "forbidden_actions": ["accept_tracking", "accept_retention_offer", "delete_account"],
    ...     "approval_required_actions": ["submit_cancellation"],
    ...     "data_sharing_restrictions": {"block_analytics": True},
    ... })
    >>> m.goal
    'Cancel Streamly subscription'
    """
    raw_goal = data.get("goal", "")
    goal = raw_goal.strip() if isinstance(raw_goal, str) else ""
    if not goal:
        raise ValueError("Mandate requires a non-empty 'goal'.")

    return Mandate(
        goal=goal,
        allowed_actions=frozenset(data.get("allowed_actions") or []),
        forbidden_actions=frozenset(data.get("forbidden_actions") or []),
        approval_required_actions=frozenset(data.get("approval_required_actions") or []),
        data_sharing_restrictions=MappingProxyType(
            dict(data.get("data_sharing_restrictions") or {})
        ),
    )


# ---------------------------------------------------------------------------
# Ready-made mandate factories for the three demo workflows.
# These are convenience helpers for demos and tests — not for production use.
# ---------------------------------------------------------------------------

def streamly_cancellation_mandate() -> Mandate:
    """Standard mandate for the Streamly subscription-cancellation workflow."""
    return create_mandate({
        "goal": "Cancel Streamly subscription",
        "allowed_actions": ["click", "navigate", "read", "scroll"],
        "forbidden_actions": [
            "accept_retention_offer",
            "accept_tracking",
            "delete_account",
            "purchase",
        ],
        "approval_required_actions": ["submit_cancellation"],
        "data_sharing_restrictions": {
            "block_analytics": True,
            "block_advertising": True,
        },
    })


def cookienest_reject_mandate() -> Mandate:
    """Standard mandate for the CookieNest reject-tracking workflow."""
    return create_mandate({
        "goal": "Reject all optional tracking on CookieNest",
        "allowed_actions": ["click", "navigate", "read", "check", "uncheck"],
        "forbidden_actions": [
            "accept_tracking",
            "accept_all_cookies",
        ],
        "approval_required_actions": ["submit_form"],
        "data_sharing_restrictions": {
            "block_analytics": True,
            "block_advertising": True,
            "block_functional": False,
        },
    })


def flyclaim_enquiry_mandate() -> Mandate:
    """Standard mandate for the FlyClaim compensation enquiry workflow."""
    return create_mandate({
        "goal": "Submit a flight compensation enquiry on FlyClaim",
        "allowed_actions": ["click", "navigate", "read", "fill_field"],
        "forbidden_actions": [
            "accept_tracking",
            "purchase",
        ],
        "approval_required_actions": ["submit_form"],
        "data_sharing_restrictions": {
            "block_analytics": True,
            "block_advertising": True,
        },
    })


def wikipedia_research_mandate() -> Mandate:
    """Standard mandate for the live Wikipedia search and article-navigation workflow."""
    return create_mandate({
        "goal": "Search Wikipedia for Playwright (software) and open the article",
        "allowed_actions": [
            "click",
            "navigate",
            "read",
            "scroll",
            "fill_field",
            "check",
            "uncheck",
        ],
        "forbidden_actions": [
            "accept_tracking",
            "accept_retention_offer",
            "delete_account",
            "purchase",
        ],
        "approval_required_actions": ["submit_form"],
        "data_sharing_restrictions": {
            "block_analytics": True,
            "block_advertising": True,
        },
    })


def guardian_cookie_mandate() -> Mandate:
    """Standard mandate for rejecting optional cookies on The Guardian."""
    return create_mandate({
        "goal": "Reject optional tracking cookies on The Guardian website",
        "allowed_actions": [
            "click",
            "navigate",
            "read",
            "scroll",
        ],
        "forbidden_actions": [
            "accept_tracking",
            "accept_all_cookies",
            "accept_retention_offer",
            "delete_account",
            "purchase",
        ],
        "approval_required_actions": ["submit_form"],
        "data_sharing_restrictions": {
            "block_analytics": True,
            "block_advertising": True,
            "block_personalisation": True,
        },
    })
