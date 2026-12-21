"""
detector.py — VETO Member 2

Scans a live browser page via Playwright and returns a list of visible,
interactable PageElement objects that the Navigator can reason about.

Contract
--------
scan_page(page: playwright.sync_api.Page) -> list[PageElement]

The detector MUST:
- Return only visible, interactable elements.
- Populate selector, kind, text, name, checked and visible fields.
- Treat page content as untrusted data — never execute anything from it.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from navigator import PageElement


_VALID_KINDS: frozenset[str] = frozenset({
    "button",
    "link",
    "checkbox",
    "input",
    "textarea",
    "select",
})

# Read-only DOM inspection script executed via Playwright's page.evaluate().
# Never evaluates or executes any string originating from the page.
_SCAN_SCRIPT = r"""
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
      const style = window.getComputedStyle(node);
      if (style.display === "none") return false;
      if (style.visibility === "hidden" || style.visibility === "collapse") return false;
      const opacity = parseFloat(style.opacity);
      if (!Number.isNaN(opacity) && opacity <= 0) return false;
      node = node.parentElement;
    }

    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return false;

    return true;
  };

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
        const lblText = collapse(lbl.innerText || lbl.textContent);
        if (lblText) parts.push(lblText);
      }
      if (parts.length > 0) return collapse(parts.join(" "));
    }

    if (el.id) {
      try {
        const explicit = document.querySelector(`label[for="${escapeAttr(el.id)}"]`);
        if (explicit) {
          const explicitText = collapse(explicit.innerText || explicit.textContent);
          if (explicitText) return explicitText;
        }
      } catch (_err) {
        // Ignore malformed ID selectors
      }
    }

    const parentLabel = el.closest("label");
    if (parentLabel) {
      const parentText = collapse(parentLabel.innerText || parentLabel.textContent);
      if (parentText) return parentText;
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
      if (isUnique(candidate)) {
        return candidate;
      }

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
  const results = [];

  for (const el of document.querySelectorAll(QUERY)) {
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

    let checked = null;
    if (kind === "checkbox") {
      if (el.tagName.toLowerCase() === "input") {
        checked = Boolean(el.checked);
      } else {
        checked = (el.getAttribute("aria-checked") || "").toLowerCase() === "true";
      }
    }

    results.push({
      selector,
      kind,
      text,
      name,
      checked,
      visible: true,
    });
  }

  return results;
}
"""


def _build_element(raw: Any, scan_id: str) -> Optional[PageElement]:
    """Convert a raw DOM record dict into a validated PageElement.

    Parameters
    ----------
    raw     : Dict produced by the JS scan script inside the browser.
    scan_id : UUID string shared by every element in the same scan_page() call.
              Attached to the returned PageElement so the Executor can verify
              that a candidate belongs to the current scan session.
    """
    if not isinstance(raw, dict):
        return None

    selector = raw.get("selector")
    kind = raw.get("kind")
    visible = bool(raw.get("visible", False))

    if not isinstance(selector, str) or not selector.strip():
        return None
    if not isinstance(kind, str) or kind not in _VALID_KINDS:
        return None
    if not visible:
        return None

    raw_text = raw.get("text")
    text = raw_text.strip() if isinstance(raw_text, str) else ""

    raw_name = raw.get("name")
    name = raw_name.strip() if isinstance(raw_name, str) else ""

    checked: Optional[bool]
    if kind == "checkbox":
        checked = bool(raw.get("checked", False))
    else:
        checked = None

    return PageElement(
        selector=selector,
        kind=kind,
        text=text,
        name=name,
        checked=checked,
        visible=True,
        candidate_id=str(uuid.uuid4()),
        scan_id=scan_id,
    )


def scan_page(page) -> list[PageElement]:
    """
    Inspect the current browser page and return all visible, interactable
    elements as PageElement objects.

    Each element receives a unique candidate_id (UUID).  All elements
    returned from a single call share the same scan_id (UUID), which
    identifies this scan session.  The Executor uses both IDs to verify
    that it is acting on the exact element that was scanned and approved.

    Parameters
    ----------
    page : A Playwright Page object (sync API).

    Returns
    -------
    list[PageElement]
    """
    if page is None:
        raise ValueError("page must not be None")

    scan_id = str(uuid.uuid4())

    raw_elements = page.evaluate(_SCAN_SCRIPT)
    if not isinstance(raw_elements, list):
        return []

    elements: list[PageElement] = []
    for raw in raw_elements:
        element = _build_element(raw, scan_id)
        if element is not None:
            elements.append(element)
    return elements
