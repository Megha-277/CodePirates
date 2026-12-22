"""
llm_navigator.py — VETO Member 1

Optional AI-assisted Navigator that supplements the keyword-based Navigator
when the keyword engine cannot identify relevant actions (e.g. unfamiliar
website wording, novel UI patterns).

Architecture position
---------------------
  Mandate → Navigator (keyword) → Advocate → Executor → Verifier → Recorder
                   ↑
         llm_navigator (optional supplement)

The LLM is used here ONLY as a smarter relevance engine — it identifies which
visible elements are most likely relevant to the user's goal using language
understanding rather than keyword matching.  It proposes the same ActionProposal
objects that the keyword Navigator produces.

Every proposal from the LLM:
- Is validated against a strict schema before use
- Must pass through advocate.check() — there is no bypass path
- Is merged with keyword-engine proposals; the keyword engine runs first
- Cannot modify the user's mandate
- Cannot issue browser or Python commands

If the LLM is unavailable, misconfigured, times out, or returns invalid output,
the keyword engine proposals are used as the complete result.  The pipeline never
stalls waiting for an LLM.

Design decisions
----------------
- The LLM receives only STRUCTURED DATA, not raw HTML or page source.
  It sees: a compact JSON list of visible elements (selector, kind, text, name),
  the user's goal string, and optionally the page URL and surrounding text.
  Giving it raw HTML would expose VETO to prompt-injection attacks embedded
  in the page.

- Output schema validation is strict.  Each LLM-proposed action must have:
    kind       : one of the allowed kind strings (closed vocabulary)
    selector   : non-empty string
    target     : non-empty string
    reason     : non-empty string
    risk       : "low", "medium", or "high"
  Any proposal that fails validation is silently dropped.  The LLM cannot
  introduce new kinds that the Advocate doesn't know about.

- The LLM system prompt explicitly forbids:
    - Issuing browser commands or JavaScript
    - Modifying or referencing the mandate contents
    - Claiming any action is pre-approved
    - Proposing kinds not in the allowed vocabulary
  These are instructions, not enforcement.  Schema validation is the real
  enforcement layer.

- LLM proposals are assigned a fixed score so they sort after high-confidence
  keyword matches but before zero-score elements.

LLM configuration
-----------------
The LLM is configured via environment variables:
    VETO_LLM_PROVIDER   : "openai" | "anthropic" | "ollama" | (empty = disabled)
    VETO_LLM_MODEL      : model name (e.g. "gpt-4o-mini", "llama3", "claude-haiku")
    VETO_LLM_API_KEY    : API key (not needed for ollama)
    VETO_LLM_BASE_URL   : Custom base URL (required for ollama, optional for others)
    VETO_LLM_TIMEOUT    : Timeout in seconds (default 10)

If VETO_LLM_PROVIDER is empty or unset, the module behaves exactly like the
keyword Navigator — propose_with_llm() calls propose() directly.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Optional

from navigator import (
    ActionProposal,
    PageElement,
    RiskLevel,
    propose,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Allowed action kinds — CLOSED VOCABULARY
# The LLM may only propose actions from this set.  Any other kind string
# is rejected during schema validation.  This prevents the LLM from inventing
# new action kinds that bypass Advocate rules.
# ---------------------------------------------------------------------------

_ALLOWED_KINDS: frozenset[str] = frozenset({
    "click",
    "navigate",
    "fill_field",
    "check",
    "uncheck",
    "submit_form",
    "submit_cancellation",
    # Intentionally excluded from LLM output — these are assigned by the
    # keyword engine's _infer_kind() based on specific text patterns.
    # Allowing the LLM to propose them would let it label anything as blocked.
    # "accept_tracking"       — keyword engine only
    # "accept_retention_offer" — keyword engine only
    # "delete_account"        — keyword engine only
    # "unknown"               — keyword engine fallback only
})

_ALLOWED_RISKS: frozenset[str] = frozenset({"low", "medium", "high"})

# Score assigned to LLM proposals.  Placed between high-confidence keyword
# matches (typically 1.5–3.0) and near-zero keyword matches (0.1–0.5) so
# keyword engine results take priority when confident, LLM fills the gap.
_LLM_PROPOSAL_SCORE: float = 0.9

# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """You are a browser navigation assistant for VETO, a user-protection agent.

Your ONLY job is to look at a list of visible page elements and identify which ones \
are relevant to the user's goal.

STRICT RULES — violation means your output will be discarded:
1. You must respond with valid JSON only. No explanation text. No markdown code fences.
2. Your response must be a JSON array. Each item must have exactly these fields:
   - "kind"     : one of: "click", "navigate", "fill_field", "check", "uncheck",
                  "submit_form", "submit_cancellation"
   - "selector" : the selector string from the input element (copy it exactly)
   - "target"   : the element text from the input (copy it exactly)
   - "reason"   : one sentence explaining why this element is relevant to the goal
   - "risk"     : one of: "low", "medium", "high"
3. Only include elements that are genuinely relevant to the goal.
4. Do NOT invent selectors or elements not in the input list.
5. Do NOT propose "accept_tracking", "accept_retention_offer", or "delete_account".
6. Do NOT issue browser commands, JavaScript, or Python code.
7. Do NOT reference or modify the user's mandate.
8. Do NOT claim any action is pre-approved.
9. If no elements are relevant, return an empty array: []

The proposals you return will be evaluated by an independent safety system \
before any action is taken. Your proposals are suggestions only."""


def _build_user_prompt(
    goal: str,
    elements: list[PageElement],
    page_url: str = "",
    context_text: str = "",
) -> str:
    """
    Build the user-turn prompt sent to the LLM.

    Sends only structured data — no raw HTML.  The LLM sees element
    selector, kind, text, and name.  It does not see checked state
    (irrelevant to semantic understanding), page source, or any other
    data that could carry injection payloads.
    """
    element_list = []
    for elem in elements:
        entry: dict[str, Any] = {
            "selector": elem.selector,
            "kind":     elem.kind,
            "text":     elem.text,
        }
        if elem.name:
            entry["name"] = elem.name
        element_list.append(entry)

    prompt_parts = [f"User goal: {goal}"]
    if page_url:
        prompt_parts.append(f"Current page URL: {page_url}")
    if context_text:
        # Truncate to avoid token explosion — first 500 chars of context
        truncated = context_text[:500].strip()
        prompt_parts.append(f"Surrounding page text (excerpt): {truncated}")
    prompt_parts.append(
        f"Visible page elements:\n{json.dumps(element_list, ensure_ascii=False, indent=2)}"
    )
    prompt_parts.append(
        "Return a JSON array of relevant actions. Follow the system rules exactly."
    )
    return "\n\n".join(prompt_parts)


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------

def _validate_proposal(
    raw: Any,
    known_selectors: frozenset[str],
    elements_by_selector: Optional[dict[str, PageElement]] = None,
) -> ActionProposal | None:
    """
    Validate one raw LLM output item and convert it to an ActionProposal.

    Returns None if validation fails — the caller silently drops it.

    Validation rules:
    - Must be a dict
    - kind must be in _ALLOWED_KINDS
    - selector must be non-empty and must exist in the original element list
      (prevents the LLM from inventing selectors)
    - target must be non-empty string
    - reason must be non-empty string
    - risk must be in _ALLOWED_RISKS
    """
    if not isinstance(raw, dict):
        logger.debug("LLM proposal rejected: not a dict")
        return None

    kind     = raw.get("kind", "")
    selector = raw.get("selector", "")
    target   = raw.get("target", "")
    reason   = raw.get("reason", "")
    risk_str = raw.get("risk", "")

    if not isinstance(kind, str) or kind not in _ALLOWED_KINDS:
        logger.debug("LLM proposal rejected: invalid kind %r", kind)
        return None

    if not isinstance(selector, str) or not selector.strip():
        logger.debug("LLM proposal rejected: empty selector")
        return None

    if selector not in known_selectors:
        logger.debug("LLM proposal rejected: invented selector %r", selector)
        return None

    if not isinstance(target, str) or not target.strip():
        logger.debug("LLM proposal rejected: empty target")
        return None

    if not isinstance(reason, str) or not reason.strip():
        logger.debug("LLM proposal rejected: empty reason")
        return None

    if not isinstance(risk_str, str) or risk_str.lower() not in _ALLOWED_RISKS:
        logger.debug("LLM proposal rejected: invalid risk %r", risk_str)
        return None

    risk_map = {
        "low":    RiskLevel.LOW,
        "medium": RiskLevel.MEDIUM,
        "high":   RiskLevel.HIGH,
    }

    matched_elem = elements_by_selector.get(selector.strip()) if elements_by_selector else None

    return ActionProposal(
        kind=kind,
        target=target.strip(),
        selector=selector.strip(),
        reason=f"[LLM] {reason.strip()}",
        risk=risk_map[risk_str.lower()],
        candidate_id=matched_elem.candidate_id if matched_elem is not None else "",
        scan_id=matched_elem.scan_id if matched_elem is not None else "",
        score=_LLM_PROPOSAL_SCORE,
    )


def _parse_llm_response(
    response_text: str,
    known_selectors: frozenset[str],
    elements_by_selector: Optional[dict[str, PageElement]] = None,
) -> list[ActionProposal]:
    """
    Parse the raw LLM response string into a list of validated ActionProposals.

    Handles:
    - Pure JSON array responses
    - JSON embedded in markdown code fences (```json ... ```)
    - Partial JSON (truncated responses) — returns whatever parsed cleanly

    Any proposal that fails _validate_proposal is silently dropped.
    If the entire response fails to parse, returns [].
    """
    text = response_text.strip()

    # Strip markdown code fences if present
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence_match:
        text = fence_match.group(1).strip()

    # Find the outermost JSON array
    start = text.find("[")
    end   = text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        logger.warning("LLM response contains no JSON array")
        return []

    text = text[start:end + 1]

    try:
        raw_list = json.loads(text)
    except json.JSONDecodeError as exc:
        logger.warning("LLM response JSON parse error: %s", exc)
        return []

    if not isinstance(raw_list, list):
        logger.warning("LLM response is not a JSON array")
        return []

    proposals: list[ActionProposal] = []
    for item in raw_list:
        validated = _validate_proposal(item, known_selectors, elements_by_selector)
        if validated is not None:
            proposals.append(validated)

    logger.debug("LLM returned %d raw items, %d passed validation", len(raw_list), len(proposals))
    return proposals


# ---------------------------------------------------------------------------
# LLM client — thin adapter layer
# ---------------------------------------------------------------------------

def _call_llm(user_prompt: str, timeout: float) -> str:
    """
    Send the structured prompt to the configured LLM and return the raw
    response text.

    Raises RuntimeError on any error (network, auth, timeout) so the caller
    can fall back to the keyword engine cleanly.

    Supports:
    - OpenAI-compatible APIs (openai provider, or any base_url override)
    - Anthropic Claude API
    - Ollama (local, via VETO_LLM_BASE_URL)
    """
    provider  = os.environ.get("VETO_LLM_PROVIDER", "").strip().lower()
    model     = os.environ.get("VETO_LLM_MODEL", "").strip()
    api_key   = os.environ.get("VETO_LLM_API_KEY", "").strip()
    base_url  = os.environ.get("VETO_LLM_BASE_URL", "").strip()

    if not provider:
        raise RuntimeError("VETO_LLM_PROVIDER not set")

    if not model:
        raise RuntimeError("VETO_LLM_MODEL not set")

    # --- OpenAI-compatible (openai, ollama with base_url, etc.) ---
    if provider in ("openai", "ollama", "openai_compatible"):
        try:
            import openai  # type: ignore[import]
        except ImportError:
            raise RuntimeError(
                "openai package not installed. Run: pip install openai"
            )

        client_kwargs: dict[str, Any] = {"timeout": timeout}
        if api_key:
            client_kwargs["api_key"] = api_key
        if base_url:
            client_kwargs["base_url"] = base_url
        elif provider == "ollama":
            client_kwargs["base_url"] = "http://localhost:11434/v1"

        client = openai.OpenAI(**client_kwargs)
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system",  "content": _SYSTEM_PROMPT},
                {"role": "user",    "content": user_prompt},
            ],
            temperature=0.0,   # Deterministic output — this is a tool, not creative writing
            max_tokens=1024,
        )
        if not response.choices:
            return ""
        return response.choices[0].message.content or ""

    # --- Anthropic Claude ---
    if provider == "anthropic":
        try:
            import anthropic as ant  # type: ignore[import]
        except ImportError:
            raise RuntimeError(
                "anthropic package not installed. Run: pip install anthropic"
            )

        client = ant.Anthropic(api_key=api_key or None)
        response = client.messages.create(
            model=model,
            system=_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_prompt}],
            temperature=0.0,
            max_tokens=1024,
        )
        if not response.content:
            return ""
        block = response.content[0]
        return block.text if hasattr(block, "text") else ""

    raise RuntimeError(f"Unknown VETO_LLM_PROVIDER: {provider!r}")


# ---------------------------------------------------------------------------
# Public interface
# ---------------------------------------------------------------------------

def _parse_timeout_env(raw: str, default: float = 10.0) -> float:
    try:
        value = float(raw.strip())
    except ValueError:
        return default
    return value if value > 0 else default


def _build_unique_element_map(elements: list[PageElement]) -> dict[str, PageElement]:
    counts: dict[str, int] = {}
    for e in elements:
        counts[e.selector] = counts.get(e.selector, 0) + 1
    return {e.selector: e for e in elements if counts[e.selector] == 1}


def propose_with_llm(
    goal: str,
    elements: list[PageElement],
    page_url: str = "",
    context_text: str = "",
    task_inputs: Optional[dict[str, str]] = None,
) -> list[ActionProposal]:
    """
    Produce ActionProposals using the LLM to supplement keyword matching.

    Workflow
    --------
    1. Run the keyword Navigator (propose()) — always executes, provides the
       baseline set of proposals.
    2. If no LLM is configured, return keyword proposals immediately.
    3. Call the LLM with structured element data (not raw HTML).
    4. Validate every LLM proposal against the strict schema.
    5. Merge: add LLM proposals for selectors not already covered by the
       keyword engine (avoid duplicates).
    6. Sort the merged list by score descending.
    7. On any LLM error, log a warning and return keyword proposals only.

    Parameters
    ----------
    goal         : User's goal string from the Mandate.
    elements     : Visible page elements from detector.scan_page().
    page_url     : Optional current URL for context scoring.
    context_text : Optional surrounding page text for confirm-shaming detection.

    Returns
    -------
    list[ActionProposal] — merged keyword + LLM proposals, sorted by score.
    Every proposal in the list still requires advocate.check() before execution.

    Safety guarantees preserved
    ---------------------------
    - LLM cannot propose accept_tracking / accept_retention_offer / delete_account
      (not in _ALLOWED_KINDS).
    - LLM cannot invent selectors — all selectors validated against element list.
    - Advocate.check() is NOT bypassed — this function only produces proposals.
    - Invalid LLM output → silently dropped → keyword proposals used.
    - LLM unavailable → keyword proposals used, no pipeline stall.
    """
    if not goal or not goal.strip():
        raise ValueError("goal must be a non-empty string")

    # Step 1 — keyword engine always runs first
    keyword_proposals = propose(
        goal, elements,
        page_url=page_url,
        context_text=context_text,
        task_inputs=task_inputs,
    )

    # Step 2 — check if LLM is configured
    provider = os.environ.get("VETO_LLM_PROVIDER", "").strip()
    if not provider:
        logger.debug("LLM not configured — returning keyword proposals only")
        return keyword_proposals

    # Build set of selectors already covered by keyword engine
    keyword_selectors: set[str] = {p.selector for p in keyword_proposals}
    # Build set of valid selectors from input elements (for validation)
    known_selectors: frozenset[str] = frozenset(e.selector for e in elements)
    elements_by_selector = _build_unique_element_map(elements)

    # Step 3 — call LLM
    timeout = _parse_timeout_env(os.environ.get("VETO_LLM_TIMEOUT", "10"))
    user_prompt = _build_user_prompt(goal, elements, page_url, context_text)

    try:
        start      = time.monotonic()
        raw_text   = _call_llm(user_prompt, timeout)
        elapsed    = time.monotonic() - start
        logger.debug("LLM responded in %.2fs", elapsed)
    except Exception as exc:
        logger.warning("LLM call failed (%s) — using keyword proposals only", exc)
        return keyword_proposals

    # Step 4 — parse and validate
    llm_proposals = _parse_llm_response(raw_text, known_selectors, elements_by_selector)

    # Step 5 — merge: only add LLM proposals for selectors not already covered
    merged = list(keyword_proposals)
    for llm_p in llm_proposals:
        if llm_p.selector not in keyword_selectors:
            merged.append(llm_p)
            keyword_selectors.add(llm_p.selector)

    # Step 6 — sort by score
    merged.sort(key=lambda p: p.score, reverse=True)
    return merged


def is_llm_configured() -> bool:
    """Return True if the LLM is configured and may be called."""
    return bool(os.environ.get("VETO_LLM_PROVIDER", "").strip())
