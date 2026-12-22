"""
dom_discovery.py — VETO Dynamic DOM Discovery (Read-Only)

Read-only DOM inspection layer for real websites.  Extends VETO's element
discovery with:
- Active modal/dialog scoping (dialog[open], [role='dialog'], [aria-modal='true'])
- Per-element semantic landmark/form/heading context extraction
- Goal-aware pruning of noisy footer/sidebar links while preserving all
  interactive form controls, buttons, checkboxes, and relevant links
- Dynamic DOM settle helper for multi-page navigation and async rendering

Security invariants:
- Strictly read-only: never clicks, fills, submits, or mutates DOM state.
- Treats all page content as untrusted data; never evaluates page strings.
- Produces standard PageElement objects (with scan_id + candidate_id) for
  Navigator → Advocate → Executor.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from detector import _build_element
from navigator import PageElement


@dataclass(frozen=True)
class DiscoverySnapshot:
    """Structured read-only snapshot produced by discover_page_async()."""

    elements: list[PageElement]
    page_url: str
    page_title: str
    context_text: str
    active_dialog: bool
    total_discovered: int


_DISCOVERY_SCRIPT = r"""
() => {
  const QUERY = [
    "button",
    "a",
    "input",
    "textarea",
    "select",
    "[role='button']",
    "[role='link']",
    "[role='checkbox']",
    "[role='searchbox']",
  ].join(",");

  const collapse = (s) => (s || "").replace(/\s+/g, " ").trim();

  const escapeIdent = (value) => {
    if (typeof CSS !== "undefined" && typeof CSS.escape === "function") {
      return CSS.escape(value);
    }
    return String(value).replace(/([^\w-])/g, "\\$1");
  };

  const escapeAttr = (value) => {
    return String(value).replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\a ");
  };

  const isUnique = (selector) => {
    try {
      return document.querySelectorAll(selector).length === 1;
    } catch (_err) {
      return false;
    }
  };

  const isDisabled = (el) => {
    if (el.disabled === true) return true;
    const ariaDisabled = (el.getAttribute("aria-disabled") || "").toLowerCase();
    return ariaDisabled === "true";
  };

  const isVisible = (el) => {
    if (!el || !el.isConnected) return false;
    const tag = el.tagName.toLowerCase();
    if (tag === "input" && (el.getAttribute("type") || "").toLowerCase() === "hidden") {
      return false;
    }
    let node = el;
    while (node && node.nodeType === Node.ELEMENT_NODE) {
      if (node.hasAttribute("hidden")) return false;
      const ariaHidden = (node.getAttribute("aria-hidden") || "").toLowerCase();
      if (ariaHidden === "true") return false;
      const style = window.getComputedStyle(node);
      if (style.display === "none") return false;
      if (style.visibility === "hidden" || style.visibility === "collapse") return false;
      const opacity = parseFloat(style.opacity);
      if (!Number.isNaN(opacity) && opacity <= 0) return false;
      node = node.parentElement;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  // Detect active modal/dialog so background links do not pollute proposals.
  const dialogCandidates = Array.from(
    document.querySelectorAll("dialog[open], [role='dialog'], [aria-modal='true']")
  ).filter((d) => isVisible(d));
  const activeDialogEl = dialogCandidates.length > 0
    ? dialogCandidates[dialogCandidates.length - 1]
    : null;
  const root = activeDialogEl || document;

  const classifyKind = (el) => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute("role") || "").toLowerCase();
    const inputType = (el.getAttribute("type") || "text").toLowerCase();

    if (tag === "button") return "button";
    if (tag === "textarea") return "textarea";
    if (tag === "select") return "select";

    if (tag === "input") {
      if (inputType === "hidden" || inputType === "radio") return null;
      if (inputType === "checkbox") return "checkbox";
      if (inputType === "submit" || inputType === "button" || inputType === "reset") {
        return "button";
      }
      return "input";
    }

    if (tag === "a") {
      if (role === "button") return "button";
      if (el.hasAttribute("href") || role === "link") return "link";
      return null;
    }

    if (role === "button") return "button";
    if (role === "link") return "link";
    if (role === "checkbox") return "checkbox";
    if (role === "searchbox") return "input";
    return null;
  };

  const getLabelledByText = (el) => {
    const ids = collapse(el.getAttribute("aria-labelledby"));
    if (!ids) return "";
    const parts = [];
    for (const id of ids.split(" ")) {
      const ref = document.getElementById(id);
      if (ref) {
        const refText = collapse(ref.innerText || ref.textContent);
        if (refText) parts.push(refText);
      }
    }
    return collapse(parts.join(" "));
  };

  const getAssociatedLabelText = (el) => {
    if (el.labels && el.labels.length > 0) {
      const parts = [];
      for (const lbl of el.labels) {
        const t = collapse(lbl.innerText || lbl.textContent);
        if (t) parts.push(t);
      }
      if (parts.length > 0) return collapse(parts.join(" "));
    }
    if (el.id) {
      try {
        const explicit = document.querySelector(`label[for="${escapeAttr(el.id)}"]`);
        if (explicit) {
          const t = collapse(explicit.innerText || explicit.textContent);
          if (t) return t;
        }
      } catch (_err) {}
    }
    const parentLabel = el.closest("label");
    if (parentLabel) {
      const t = collapse(parentLabel.innerText || parentLabel.textContent);
      if (t) return t;
    }
    return "";
  };

  const extractText = (el, kind) => {
    const tag = el.tagName.toLowerCase();
    const ariaLabel = collapse(el.getAttribute("aria-label"));
    if (ariaLabel) return ariaLabel;

    const labelledBy = getLabelledByText(el);
    if (labelledBy) return labelledBy;

    if (kind === "button" || kind === "link") {
      if (tag === "input") {
        const val = collapse(el.getAttribute("value"));
        if (val) return val;
      }
      const visibleText = collapse(el.innerText || el.textContent);
      if (visibleText) return visibleText;
      return collapse(el.getAttribute("title"));
    }

    const labelText = getAssociatedLabelText(el);
    if (labelText) return labelText;

    if (kind === "input" || kind === "textarea") {
      const placeholder = collapse(el.getAttribute("placeholder"));
      if (placeholder) return placeholder;
    }

    return collapse(el.getAttribute("title"));
  };

  const extractContextSnippet = (el) => {
    const container = el.closest("form, [role='search'], section, main, dialog, [role='dialog']");
    if (!container) return "";
    const heading = container.querySelector("h1, h2, h3, legend, .mw-search-profile-tabs");
    const headingText = heading ? collapse(heading.innerText || heading.textContent) : "";
    const aria = collapse(container.getAttribute("aria-label"));
    const combined = collapse([aria, headingText].filter(Boolean).join(" "));
    return combined.slice(0, 160);
  };

  const buildStructuralSelector = (el) => {
    const segments = [];
    let current = el;
    while (current && current.nodeType === Node.ELEMENT_NODE) {
      const tag = current.tagName.toLowerCase();
      if (current.id) {
        const idSel = `#${escapeIdent(current.id)}`;
        if (isUnique(idSel)) {
          segments.unshift(idSel);
          break;
        }
      }
      if (tag === "html" || tag === "body") {
        segments.unshift(tag);
        if (tag === "html") break;
        current = current.parentElement;
        continue;
      }
      const parent = current.parentElement;
      if (!parent) {
        segments.unshift(tag);
        break;
      }
      const sameTagSiblings = Array.from(parent.children).filter(
        (child) => child.tagName.toLowerCase() === tag
      );
      if (sameTagSiblings.length > 1) {
        const index = sameTagSiblings.indexOf(current) + 1;
        segments.unshift(`${tag}:nth-of-type(${index})`);
      } else {
        segments.unshift(tag);
      }
      const candidate = segments.join(" > ");
      if (isUnique(candidate)) return candidate;
      current = parent;
    }
    return segments.join(" > ");
  };

  const buildSelector = (el) => {
    const tag = el.tagName.toLowerCase();
    if (el.id) {
      const sel = `#${escapeIdent(el.id)}`;
      if (isUnique(sel)) return sel;
    }
    for (const attr of ["data-testid", "data-test", "data-cy"]) {
      const val = el.getAttribute(attr);
      if (val) {
        const sel = `${tag}[${attr}="${escapeAttr(val)}"]`;
        if (isUnique(sel)) return sel;
      }
    }
    const name = el.getAttribute("name");
    if (name) {
      const type = el.getAttribute("type");
      if (tag === "input" && type) {
        const typedSel = `${tag}[type="${escapeAttr(type)}"][name="${escapeAttr(name)}"]`;
        if (isUnique(typedSel)) return typedSel;
        const val = el.getAttribute("value");
        if (val) {
          const valSel = `${typedSel}[value="${escapeAttr(val)}"]`;
          if (isUnique(valSel)) return valSel;
        }
      }
      const nameSel = `${tag}[name="${escapeAttr(name)}"]`;
      if (isUnique(nameSel)) return nameSel;
    }
    const ariaLabel = el.getAttribute("aria-label");
    if (ariaLabel) {
      const sel = `${tag}[aria-label="${escapeAttr(ariaLabel)}"]`;
      if (isUnique(sel)) return sel;
    }
    if (tag === "a") {
      const href = el.getAttribute("href");
      if (href && href !== "#" && !href.toLowerCase().startsWith("javascript:")) {
        const sel = `a[href="${escapeAttr(href)}"]`;
        if (isUnique(sel)) return sel;
      }
    }
    return buildStructuralSelector(el);
  };

  const seen = new Set();
  const elements = [];
  for (const el of root.querySelectorAll(QUERY)) {
    if (seen.has(el)) continue;
    seen.add(el);

    const kind = classifyKind(el);
    if (!kind) continue;
    if (isDisabled(el)) continue;
    if (!isVisible(el)) continue;

    const selector = buildSelector(el);
    if (!selector) continue;

    const text = extractText(el, kind);
    const name = (el.getAttribute("name") || "").trim();
    const inMain = Boolean(el.closest("main, #content, #bodyContent, [role='main'], form"));
    const inFooter = Boolean(el.closest("footer, #footer, [role='contentinfo']"));

    let checked = null;
    if (kind === "checkbox") {
      if (el.tagName.toLowerCase() === "input") {
        checked = Boolean(el.checked);
      } else {
        checked = (el.getAttribute("aria-checked") || "").toLowerCase() === "true";
      }
    }

    elements.push({
      selector,
      kind,
      text,
      name,
      checked,
      visible: true,
      context_snippet: extractContextSnippet(el),
      in_main: inMain,
      in_footer: inFooter,
    });
  }

  const headings = Array.from(document.querySelectorAll("h1, h2, h3"))
    .filter((h) => isVisible(h))
    .map((h) => collapse(h.innerText || h.textContent))
    .filter(Boolean)
    .slice(0, 8);

  return {
    url: window.location.href,
    title: document.title || "",
    active_dialog: Boolean(activeDialogEl),
    context_text: headings.join(" | ").slice(0, 600),
    elements,
  };
}
"""


_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
    "into", "is", "it", "my", "of", "on", "or", "the", "to", "with", "that",
    "this", "all", "search", "open", "find", "click", "navigate", "page",
})


def _goal_tokens(goal: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9]+", (goal or "").lower()))
    return {t for t in tokens if len(t) >= 2 and t not in _STOPWORDS}


def filter_relevant_elements(
    elements: list[PageElement],
    raw_records: list[dict[str, Any]],
    goal: str,
    *,
    max_elements: int = 80,
) -> list[PageElement]:
    """
    Filter out noisy footer/boilerplate links on large real-world pages while
    always keeping form controls, buttons, checkboxes, and goal-matching links.
    """
    if len(elements) <= max_elements:
        return elements

    tokens = _goal_tokens(goal)
    scored: list[tuple[float, int, PageElement]] = []

    for idx, (el, raw) in enumerate(zip(elements, raw_records)):
        priority = 0.0
        if el.kind in ("input", "textarea", "select", "checkbox", "button"):
            priority += 5.0
        if raw.get("in_main"):
            priority += 2.0
        if raw.get("in_footer"):
            priority -= 3.0

        combined = f"{el.text} {el.name} {el.context_snippet}".lower()
        overlap = sum(1 for tok in tokens if tok in combined)
        priority += overlap * 3.0

        if el.kind == "link" and not el.text:
            priority -= 2.0

        scored.append((priority, idx, el))

    scored.sort(key=lambda item: (-item[0], item[1]))
    kept = sorted(scored[:max_elements], key=lambda item: item[1])
    return [item[2] for item in kept]


async def wait_for_dom_settle_async(page: Any, timeout_ms: int = 3000) -> None:
    """Wait briefly for navigation and DOM readiness after an action."""
    if page is None:
        return
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
    except Exception:
        pass
    try:
        await page.wait_for_timeout(180)
    except Exception:
        pass


async def discover_page_async(
    page: Any,
    goal: str = "",
    *,
    max_elements: int = 80,
) -> DiscoverySnapshot:
    """
    Perform read-only dynamic DOM discovery on a live Playwright async Page.

    Returns a DiscoverySnapshot containing filtered PageElement objects
    (each with scan_id + candidate_id), page metadata, and heading context.
    """
    if page is None:
        raise ValueError("page must not be None")

    scan_id = str(uuid.uuid4())
    raw = await page.evaluate(_DISCOVERY_SCRIPT)
    if not isinstance(raw, dict):
        return DiscoverySnapshot(
            elements=[],
            page_url=getattr(page, "url", "") or "",
            page_title="",
            context_text="",
            active_dialog=False,
            total_discovered=0,
        )

    raw_list = raw.get("elements") if isinstance(raw.get("elements"), list) else []
    built: list[PageElement] = []
    kept_raw: list[dict[str, Any]] = []

    for item in raw_list:
        el = _build_element(item, scan_id)
        if el is not None:
            snippet = item.get("context_snippet")
            if isinstance(snippet, str) and snippet.strip():
                el.context_snippet = snippet.strip()
            built.append(el)
            kept_raw.append(item)

    filtered = filter_relevant_elements(built, kept_raw, goal, max_elements=max_elements)
    return DiscoverySnapshot(
        elements=filtered,
        page_url=str(raw.get("url") or getattr(page, "url", "") or ""),
        page_title=str(raw.get("title") or ""),
        context_text=str(raw.get("context_text") or ""),
        active_dialog=bool(raw.get("active_dialog", False)),
        total_discovered=len(built),
    )
