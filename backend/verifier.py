"""
verifier.py — VETO Member 3

Checks whether an executed action produced the intended result.

THIS FILE IS A STUB owned by Member 3.

Contract
--------
verify(result: ExecutionResult, proposal: ActionProposal, page) -> VerificationResult

The verifier MUST:
- Re-inspect the page after execution.
- Return success=True only when the page state confirms the intended outcome.
- Never trust the website's own confirmation messages as sole proof.

Member 3 replaces the NotImplementedError body with the real logic.
"""

from __future__ import annotations

from dataclasses import dataclass

from navigator import ActionProposal


@dataclass
class VerificationResult:
    """
    Outcome of a post-execution verification check.

    Fields
    ------
    success     : True if the page confirms the intended outcome.
    message     : Human-readable explanation.
    evidence    : Optional dict of evidence collected (URL, text, screenshot path).
    """
    success: bool
    message: str
    evidence: dict = None  # type: ignore[assignment]


def verify(result, proposal: ActionProposal, page) -> VerificationResult:
    """
    Confirm that the browser page reflects the intended outcome.

    Parameters
    ----------
    result   : ExecutionResult from executor.execute().
    proposal : The ActionProposal that was executed.
    page     : A Playwright Page object (sync API).

    Returns
    -------
    VerificationResult
    """
    # Member 3 implements the verification logic here.
    raise NotImplementedError("verifier.py is owned by Member 3.")
