"""
detector.py — VETO Member 2

Scans a live browser page and returns a list of PageElement objects
that the Navigator can reason about.

THIS FILE IS A STUB owned by Member 2.

Contract
--------
scan_page(page: playwright.sync_api.Page) -> list[PageElement]

The detector MUST:
- Return only visible, interactable elements.
- Populate selector, kind, text, name, checked and visible fields.
- Treat page content as untrusted data — never execute anything from it.

Member 2 replaces the NotImplementedError body with the real Playwright logic.
"""

from __future__ import annotations

from navigator import PageElement


def scan_page(page) -> list[PageElement]:
    """
    Inspect the current browser page and return all relevant elements.

    Parameters
    ----------
    page : A Playwright Page object (sync API).

    Returns
    -------
    list[PageElement]
    """
    # Member 2 implements the Playwright scanning logic here.
    raise NotImplementedError("detector.py is owned by Member 2.")
