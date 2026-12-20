"""
executor.py — VETO Member 2

Performs approved browser actions through Playwright.

THIS FILE IS A STUB owned by Member 2.
Member 1 defines the interface contract here so the rest of the pipeline
can import and type-check against it without needing the full implementation.

Contract
--------
execute(decision: AdvocateDecision) -> ExecutionResult

The Executor MUST:
- Only accept decisions with verdict == ALLOW.
- Raise ValueError if called with BLOCK or REQUEST_APPROVAL.
- Return an ExecutionResult with success=True/False and a message.
- Never call the browser directly — always go through Playwright.

Member 2 replaces the NotImplementedError body with the real Playwright logic.
"""

from __future__ import annotations

from dataclasses import dataclass

from advocate import AdvocateDecision, Verdict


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


def execute(decision: AdvocateDecision) -> ExecutionResult:
    """
    Carry out the browser action described in decision.proposal.

    Parameters
    ----------
    decision : An AdvocateDecision with verdict == ALLOW.

    Raises
    ------
    ValueError : If decision.verdict is not ALLOW.

    Returns
    -------
    ExecutionResult
    """
    if decision.verdict != Verdict.ALLOW:
        raise ValueError(
            f"Executor received a non-ALLOW decision ({decision.verdict}). "
            "Only ALLOW decisions may be executed."
        )
    # Member 2 implements the Playwright logic here.
    raise NotImplementedError("executor.py is owned by Member 2.")
