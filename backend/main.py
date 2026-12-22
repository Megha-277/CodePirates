"""
main.py — VETO Member 3

FastAPI application entry point and browser orchestration layer.

Pipeline
--------
Mandate -> Detector (scan + dark patterns) -> Navigator -> Advocate
        -> Executor (ALLOW-only, actual Playwright Page) -> Verifier -> Recorder
"""

from __future__ import annotations

import asyncio
import functools
import http.server
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal, Optional
from urllib.parse import urlparse

_BACKEND_DIR = str(Path(__file__).resolve().parent)
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from advocate import AdvocateDecision, Verdict, _UNCONDITIONALLY_FORBIDDEN, check, check_all
import db
from detector import _SCAN_SCRIPT, _build_element, detect_dark_patterns
import dom_discovery
import executor
from llm_navigator import propose_with_llm
from mandate import (
    Mandate,
    cookienest_reject_mandate,
    create_mandate,
    flyclaim_enquiry_mandate,
    guardian_cookie_mandate,
    streamly_cancellation_mandate,
    wikipedia_research_mandate,
)
from navigator import ActionProposal, PageElement, RiskLevel
import recorder
import verifier

try:
    from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright
except ImportError:  # pragma: no cover
    Browser = Any  # type: ignore[misc,assignment]
    BrowserContext = Any  # type: ignore[misc,assignment]
    Page = Any  # type: ignore[misc,assignment]
    Playwright = Any  # type: ignore[misc,assignment]
    async_playwright = None  # type: ignore[assignment]


_REPO_ROOT = Path(__file__).resolve().parent.parent
_SITES_DIR = (_REPO_ROOT / "sites").resolve()
_ALLOWED_SITES: dict[str, Path] = {
    "streamly":  (_SITES_DIR / "streamly").resolve(),
    "cookienest": (_SITES_DIR / "cookienest").resolve(),
    "flyclaim":  (_SITES_DIR / "flyclaim").resolve(),
}
_REAL_SITES: dict[str, dict[str, Any]] = {
    "wikipedia": {
        "start_url": "https://en.wikipedia.org/wiki/Special:Search",
        "allowed_hosts": frozenset({"en.wikipedia.org", "upload.wikimedia.org"}),
        "default_inputs": {"search_query": "Playwright (software)"},
    },
    "guardian": {
        "start_url": "https://www.theguardian.com/",
        # Allow theguardian.com + their Sourcepoint CMP infrastructure so the
        # consent banner loads, plus CDN assets needed for the page to render.
        "allowed_hosts": frozenset({
            "www.theguardian.com",
            "theguardian.com",
            "sourcepoint.theguardian.com",
            "cdn.privacy-mgmt.com",
            "sp-prod.net",
            "assets.guim.co.uk",
            "i.guim.co.uk",
            "pasteup.guim.co.uk",
        }),
        "default_inputs": {},
    },
}
_ALL_SUPPORTED_SITES: frozenset[str] = frozenset(_ALLOWED_SITES) | frozenset(_REAL_SITES)
_session_task_inputs: dict[str, dict[str, str]] = {}

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}\.png$")
_MAX_PIPELINE_STEPS = 16
_MAX_MOCK_STATE_BODY_BYTES = 1_048_576  # 1 MiB safety limit

_DEFAULT_FLYCLAIM_FORM_DATA: dict[str, str] = {
    "flight_number": "BA456",
    "airline": "british_airways",
    "travel_date": "2026-12-01",
    "departure_airport": "BLR",
    "arrival_airport": "LHR",
    "passenger_name": "Priya Nair",
    "passenger_email": "priya@example.com",
    "additional_info": "Flight delayed over 4 hours.",
}

logger = logging.getLogger("veto.backend")


def _format_exception(exc: BaseException) -> str:
    """Return a non-empty exception summary even for bare exceptions like NotImplementedError."""
    detail = str(exc).strip()
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


# ---------------------------------------------------------------------------
# Environment configuration
# ---------------------------------------------------------------------------

def _get_cors_origins() -> list[str]:
    raw = os.environ.get(
        "VETO_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000",
    )
    origins = [origin.strip() for origin in raw.split(",") if origin.strip() and origin.strip() != "*"]
    return origins or ["http://localhost:5173", "http://127.0.0.1:5173"]


def _get_rate_limit_per_minute() -> int:
    try:
        return max(10, int(os.environ.get("VETO_RATE_LIMIT_PER_MINUTE", "120")))
    except ValueError:
        return 120


def _is_headless() -> bool:
    return os.environ.get("VETO_HEADLESS", "false").strip().lower() not in ("0", "false", "no")


def _get_browser_channel() -> str:
    return os.environ.get("VETO_BROWSER_CHANNEL", "").strip()


# ---------------------------------------------------------------------------
# Local mock-site static HTTP server (strictly loopback, strictly sites/)
# ---------------------------------------------------------------------------

class _QuietStaticHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, status_code: int, payload: Any) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path.startswith("/mock-state/"):
            site = path[len("/mock-state/"):].strip("/")
            if site not in _ALLOWED_SITES:
                self._send_json(404, {"detail": f"Unsupported mock site '{site}'."})
                return
            state = db.get_mock_site_state(site)
            self._send_json(200, {"site": site, "state": state})
            return
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if not path.startswith("/mock-state/"):
            self._send_json(404, {"detail": "Not found."})
            return
        rest = path[len("/mock-state/"):].strip("/")
        parts = [p for p in rest.split("/") if p]
        if len(parts) == 2 and parts[1] == "reset" and parts[0] in _ALLOWED_SITES:
            state = db.reset_mock_site_state(parts[0])
            self._send_json(200, {"site": parts[0], "state": state})
            return
        if len(parts) == 1 and parts[0] in _ALLOWED_SITES:
            raw_length = self.headers.get("Content-Length", "0") or "0"
            try:
                length = int(raw_length)
            except ValueError:
                self._send_json(400, {"detail": "Invalid Content-Length header."})
                return
            if length < 0:
                self._send_json(400, {"detail": "Invalid Content-Length header."})
                return
            if length > _MAX_MOCK_STATE_BODY_BYTES:
                self._send_json(413, {"detail": "Request body too large."})
                return
            body_raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(body_raw.decode("utf-8"))
            except Exception:
                self._send_json(400, {"detail": "Invalid JSON body."})
                return
            state_val = body.get("state") if isinstance(body, dict) and "state" in body else body
            saved = db.set_mock_site_state(parts[0], state_val)
            self._send_json(200, {"site": parts[0], "state": saved})
            return
        self._send_json(404, {"detail": "Unsupported mock-state endpoint."})


class MockSiteServer:
    """Serves only sites/streamly and sites/cookienest on 127.0.0.1:<ephemeral>."""

    def __init__(self, sites_root: Path) -> None:
        self._sites_root = sites_root.resolve()
        self._server: Optional[http.server.ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.base_url: str = ""

    def ensure_started(self) -> str:
        with self._lock:
            if self._server is not None and self.base_url:
                return self.base_url
            handler = functools.partial(_QuietStaticHandler, directory=str(self._sites_root))
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self._server = server
            self._thread = thread
            self.base_url = f"http://127.0.0.1:{port}"
            return self.base_url

    def site_url(self, site: str) -> str:
        if site not in _ALLOWED_SITES:
            raise ValueError(f"Unsupported site '{site}'. Navigation restricted to mock sites.")
        base = self.ensure_started()
        return f"{base}/{site}/index.html"

    def is_allowed_url(self, url: str) -> bool:
        if not self.base_url or not url:
            return False
        parsed_base = urlparse(self.base_url)
        parsed = urlparse(url)
        if parsed.scheme != parsed_base.scheme or parsed.netloc != parsed_base.netloc:
            return False
        return (
            parsed.path.startswith("/mock-state/")
            or any(parsed.path.startswith(f"/{site}/") for site in _ALLOWED_SITES)
        )

    def stop(self) -> None:
        with self._lock:
            if self._server is not None:
                try:
                    self._server.shutdown()
                    self._server.server_close()
                except Exception:
                    pass
                self._server = None
                self._thread = None
                self.base_url = ""


mock_server = MockSiteServer(_SITES_DIR)


# ---------------------------------------------------------------------------
# Async page-scanning adapter reusing Member 2's detector._SCAN_SCRIPT
# ---------------------------------------------------------------------------

async def scan_page_async(page: Page) -> list[PageElement]:
    """
    Async wrapper around Member 2's read-only DOM scan script and element
    validator so the exact same Playwright async Page is shared with
    executor.execute_async().

    Generates one scan_id (UUID) per call and passes it to _build_element()
    so every element in the scan shares the same scan_id and gets a unique
    candidate_id, matching detector.scan_page().
    """
    if page is None:
        raise ValueError("page must not be None")
    scan_id = str(uuid.uuid4())
    raw_elements = await page.evaluate(_SCAN_SCRIPT)
    if not isinstance(raw_elements, list):
        return []
    elements: list[PageElement] = []
    for raw in raw_elements:
        el = _build_element(raw, scan_id)
        if el is not None:
            elements.append(el)
    return elements


async def _extract_context_text(page: Page) -> str:
    """Read visible headings/copy for Navigator context-aware scoring."""
    try:
        text = await page.evaluate(
            """() => {
                const parts = [];
                for (const el of document.querySelectorAll('h1, h2, h3, .urgency-text, .retention-copy, .banner-copy')) {
                    const style = window.getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden' || el.closest('[hidden]')) continue;
                    const t = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (t) parts.push(t);
                }
                return parts.join(' ').slice(0, 600);
            }"""
        )
        return str(text or "")
    except Exception:
        return ""


async def _extract_non_interactive_urgency_findings(page: Page) -> list[dict[str, Any]]:
    """
    Inspect visible non-interactive urgency/countdown banner elements across
    pages (such as countdown strips or alert banners) outside interactive
    element scanning.
    """
    try:
        raw = await page.evaluate(
            """() => {
                const out = [];
                const seen = new Set();
                const candidates = document.querySelectorAll(
                    '#urgency-banner, .urgency-banner, .urgency-strip, .countdown-banner, [role="alert"], [data-urgency]'
                );
                for (const el of candidates) {
                    if (seen.has(el)) continue;
                    seen.add(el);
                    if (el.hidden || el.closest('[hidden]')) continue;
                    const style = window.getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden') continue;
                    const rect = el.getBoundingClientRect();
                    if (rect.width <= 0 || rect.height <= 0) continue;
                    const copy = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (!copy) continue;
                    const timerEl = el.querySelector('#countdown-timer, .countdown-timer, [data-countdown]');
                    const timerText = timerEl ? (timerEl.textContent || '').trim() : '';
                    const timeMatch = copy.match(/\\b\\d{1,2}:\\d{2}\\b/);
                    const phraseMatch = copy.match(/last chance|limited time|offer expires|hurry|time is running out/i);
                    if (timeMatch || phraseMatch) {
                        const selector = el.id
                            ? `#${el.id}`
                            : (el.classList.length ? `.${el.classList[0]}` : el.tagName.toLowerCase());
                        out.push({
                            pattern_type: 'fake_urgency',
                            severity: 'medium',
                            selector,
                            element_kind: 'banner',
                            element_text: copy.slice(0, 180),
                            explanation: 'Displays a manipulative countdown timer and urgency banner to rush the decision.',
                            matched_phrase: timerText || (timeMatch ? timeMatch[0] : phraseMatch[0].toLowerCase()),
                        });
                    }
                }
                return out;
            }"""
        )
        return raw if isinstance(raw, list) else []
    except Exception:
        return []


async def _get_cookienest_ui_state(page: Page) -> dict[str, bool]:
    try:
        res = await page.evaluate(
            """() => {
                const banner = document.getElementById('cookie-banner');
                const panel = document.getElementById('cookie-settings-backdrop');
                return {
                    banner_visible: Boolean(banner && !banner.hidden),
                    settings_open: Boolean(panel && !panel.hidden),
                };
            }"""
        )
        return res if isinstance(res, dict) else {"banner_visible": False, "settings_open": False}
    except Exception:
        return {"banner_visible": False, "settings_open": False}


async def _page_state_key(page: Page) -> str:
    """Short identifier for current view so already-clicked nav links aren't looped."""
    try:
        state = await page.evaluate(
            """() => {
                const views = Array.from(document.querySelectorAll('.view, #form-step, #review-step, #confirmation-step'))
                    .filter(v => !v.hidden)
                    .map(v => v.id);
                const panel = document.getElementById('cookie-settings-backdrop');
                const banner = document.getElementById('cookie-banner');
                return [
                    window.location.href,
                    views.join(','),
                    panel && !panel.hidden ? 'settings-open' : 'settings-closed',
                    banner && !banner.hidden ? 'banner-open' : 'banner-closed',
                ].join('|');
            }"""
        )
        return str(state)
    except Exception:
        return str(page.url or "")


# ---------------------------------------------------------------------------
# Browser session manager
# ---------------------------------------------------------------------------

class ManagedBrowserSession:
    def __init__(
        self,
        context: BrowserContext,
        page: Page,
        site: str,
        task_inputs: Optional[dict[str, str]] = None,
    ) -> None:
        self.context = context
        self.page = page
        self.site = site
        self.task_inputs: dict[str, str] = dict(task_inputs or {})
        self.lock = asyncio.Lock()
        self.recorded_block_keys: set[tuple[str, str]] = set()
        self.recorded_detection_keys: set[tuple[str, str, str]] = set()
        self.attempted_actions: set[tuple[str, str]] = set()
        self.active_scan_id: str = ""


class BrowserSessionManager:
    """
    Manages isolated async Playwright Chromium contexts per VETO session.

    On Windows, Uvicorn with --reload (or --workers > 1) forces
    SelectorEventLoop, which does not support subprocess creation required by
    Playwright. When running on a non-Proactor loop on Windows, all Playwright
    operations are automatically dispatched to a dedicated daemon thread running
    asyncio.ProactorEventLoop.
    """

    def __init__(self) -> None:
        self._pw: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._sessions: dict[str, ManagedBrowserSession] = {}
        self._init_lock: Optional[asyncio.Lock] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._worker_loop: Optional[asyncio.AbstractEventLoop] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._worker_lock = threading.Lock()

    def _needs_worker_loop(self) -> bool:
        """Return True on Windows when the current loop cannot spawn subprocesses."""
        if sys.platform != "win32":
            return False
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            return False
        proactor_cls = getattr(asyncio, "ProactorEventLoop", None)
        return proactor_cls is not None and not isinstance(running, proactor_cls)

    def _ensure_worker_loop(self) -> asyncio.AbstractEventLoop:
        with self._worker_lock:
            if self._worker_loop is not None and self._worker_loop.is_running():
                return self._worker_loop

            loop_ready = threading.Event()
            holder: dict[str, asyncio.AbstractEventLoop] = {}

            def _worker_main() -> None:
                loop = asyncio.ProactorEventLoop()
                asyncio.set_event_loop(loop)
                holder["loop"] = loop
                loop_ready.set()
                try:
                    loop.run_forever()
                finally:
                    try:
                        pending = asyncio.all_tasks(loop)
                        for task in pending:
                            task.cancel()
                        if pending:
                            loop.run_until_complete(
                                asyncio.gather(*pending, return_exceptions=True)
                            )
                        loop.run_until_complete(loop.shutdown_asyncgens())
                        loop.run_until_complete(loop.shutdown_default_executor())
                    except Exception:
                        logger.exception("Error tearing down Windows ProactorEventLoop thread")
                    finally:
                        asyncio.set_event_loop(None)
                        loop.close()

            thread = threading.Thread(
                target=_worker_main,
                name="veto-playwright-proactor",
                daemon=True,
            )
            thread.start()
            loop_ready.wait(timeout=10.0)
            loop = holder.get("loop")
            if loop is None:
                raise RuntimeError("Failed to start Windows ProactorEventLoop thread for Playwright.")
            self._worker_thread = thread
            self._worker_loop = loop
            logger.info(
                "Using dedicated Windows ProactorEventLoop thread for Playwright "
                "(active server loop does not support subprocesses)."
            )
            return loop

    async def run_on_browser_loop(self, coro_factory: Any) -> Any:
        """
        Run an async browser operation on a subprocess-capable event loop.

        Executes inline when already on a compatible loop (Linux/macOS, pytest,
        or Uvicorn without --reload on Windows). Uses the dedicated
        ProactorEventLoop thread when invoked from Windows SelectorEventLoop.
        """
        if not self._needs_worker_loop():
            return await coro_factory()

        worker_loop = self._ensure_worker_loop()

        async def _invoke() -> Any:
            return await coro_factory()

        future = asyncio.run_coroutine_threadsafe(_invoke(), worker_loop)
        return await asyncio.wrap_future(future)

    def _get_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._loop is not loop or self._init_lock is None:
            self._loop = loop
            self._init_lock = asyncio.Lock()
            self._pw = None
            self._browser = None
            self._sessions.clear()
        return self._init_lock

    async def _ensure_browser(self) -> Browser:
        if async_playwright is None:
            raise RuntimeError("Playwright is not installed.")
        loop = asyncio.get_running_loop()
        if sys.platform == "win32":
            proactor_cls = getattr(asyncio, "ProactorEventLoop", None)
            if proactor_cls is not None and not isinstance(loop, proactor_cls):
                raise RuntimeError(
                    f"Playwright requires ProactorEventLoop on Windows, got {type(loop).__name__}."
                )
        async with self._get_lock():
            if self._browser is None or not self._browser.is_connected():
                if self._pw is None:
                    try:
                        self._pw = await async_playwright().start()
                    except Exception as exc:
                        self._pw = None
                        logger.exception(
                            "Failed to start Playwright driver (%s)",
                            _format_exception(exc),
                        )
                        raise
                headless = _is_headless()
                explicit_channel = _get_browser_channel()
                candidates: list[Optional[str]] = (
                    [explicit_channel] if explicit_channel else ["chrome", None, "msedge"]
                )
                last_exc: Optional[Exception] = None
                for channel in candidates:
                    try:
                        kwargs: dict[str, Any] = {"headless": headless}
                        if channel:
                            kwargs["channel"] = channel
                        self._browser = await self._pw.chromium.launch(**kwargs)
                        logger.info(
                            "Launched Chromium browser (channel=%r, headless=%s)",
                            channel,
                            headless,
                        )
                        break
                    except Exception as exc:
                        last_exc = exc
                        logger.warning(
                            "Chromium launch attempt failed (channel=%r): %s",
                            channel,
                            _format_exception(exc),
                        )
                if self._browser is None:
                    raise last_exc or RuntimeError("Could not launch any Chromium browser.")
            return self._browser

    async def get_or_create(
        self,
        session_id: str,
        site: str,
        task_inputs: Optional[dict[str, str]] = None,
    ) -> ManagedBrowserSession:
        existing = self._sessions.get(session_id)
        if existing is not None:
            if task_inputs:
                existing.task_inputs.update(task_inputs)
            return existing

        browser = await self._ensure_browser()
        context = await browser.new_context(viewport={"width": 1280, "height": 840})
        page = await context.new_page()

        resolved_inputs: dict[str, str] = {}
        if site in _REAL_SITES:
            cfg = _REAL_SITES[site]
            target_url = cfg["start_url"]
            allowed_hosts = cfg["allowed_hosts"]
            resolved_inputs.update(cfg.get("default_inputs") or {})
            if task_inputs:
                resolved_inputs.update({k: v for k, v in task_inputs.items() if v})

            async def _real_route_guard(route: Any) -> None:
                req_url = route.request.url
                host = (urlparse(req_url).hostname or "").lower()
                if (
                    host in allowed_hosts
                    or req_url.startswith("data:")
                    or req_url == "about:blank"
                ):
                    await route.continue_()
                else:
                    await route.abort()

            await page.route("**/*", _real_route_guard)
            await page.goto(target_url, wait_until="domcontentloaded", timeout=20000)
            await dom_discovery.wait_for_dom_settle_async(page, timeout_ms=3000)
        else:
            # Restrict browser navigation strictly to the local mock-site server.
            target_url = mock_server.site_url(site)

            async def _route_guard(route: Any) -> None:
                req_url = route.request.url
                if mock_server.is_allowed_url(req_url) or req_url.startswith("data:"):
                    await route.continue_()
                else:
                    await route.abort()

            await page.route("**/*", _route_guard)
            await page.goto(target_url, wait_until="domcontentloaded", timeout=15000)
            try:
                await page.wait_for_function("() => window.__VETO_HYDRATED__ === true", timeout=2000)
            except Exception:
                pass

        managed = ManagedBrowserSession(
            context=context,
            page=page,
            site=site,
            task_inputs=resolved_inputs,
        )
        self._sessions[session_id] = managed
        return managed

    def get(self, session_id: str) -> Optional[ManagedBrowserSession]:
        return self._sessions.get(session_id)

    async def close_session(self, session_id: str) -> None:
        managed = self._sessions.pop(session_id, None)
        if managed is not None:
            if managed.active_scan_id:
                executor.clear_scan(managed.active_scan_id)
                managed.active_scan_id = ""
            try:
                await managed.context.close()
            except Exception:
                logger.exception("Error closing browser context for session %s", session_id)

    async def _shutdown_on_current_loop(self) -> None:
        for sid in list(self._sessions.keys()):
            await self.close_session(sid)
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception:
                logger.exception("Error closing Chromium browser during shutdown")
            self._browser = None
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                logger.exception("Error stopping Playwright during shutdown")
            self._pw = None

    async def shutdown(self) -> None:
        with self._worker_lock:
            worker_loop = self._worker_loop
            worker_thread = self._worker_thread

        if worker_loop is not None and worker_loop.is_running():
            try:
                future = asyncio.run_coroutine_threadsafe(
                    self._shutdown_on_current_loop(), worker_loop
                )
                await asyncio.wrap_future(future)
            except Exception:
                logger.exception("Error shutting down browser manager on ProactorEventLoop thread")
            finally:
                worker_loop.call_soon_threadsafe(worker_loop.stop)
                if worker_thread is not None:
                    worker_thread.join(timeout=5.0)
                with self._worker_lock:
                    self._worker_loop = None
                    self._worker_thread = None
                self._loop = None
                self._init_lock = None
        else:
            await self._shutdown_on_current_loop()


browser_manager = BrowserSessionManager()


# ---------------------------------------------------------------------------
# Pipeline helpers
# ---------------------------------------------------------------------------

def _default_mandate_for_site(site: str) -> Mandate:
    if site == "streamly":
        return streamly_cancellation_mandate()
    if site == "cookienest":
        return cookienest_reject_mandate()
    if site == "flyclaim":
        return flyclaim_enquiry_mandate()
    if site == "wikipedia":
        return wikipedia_research_mandate()
    if site == "guardian":
        return guardian_cookie_mandate()
    raise ValueError(f"Unsupported site '{site}'.")


_MOCK_STORAGE_KEYS: dict[str, str] = {
    "streamly": "streamly_subscription_state",
    "cookienest": "cookienest_cookie_consent",
    "flyclaim": "flyclaim_enquiry_state",
}


async def _sync_verified_mock_state(site: str, page: Page) -> None:
    """Persist the live mock-site localStorage state synchronously after verification."""
    storage_key = _MOCK_STORAGE_KEYS.get(site)
    if not storage_key or page is None:
        return
    try:
        raw = await page.evaluate(
            "(k) => window.localStorage.getItem(k)",
            storage_key,
        )
        if raw:
            db.set_mock_site_state(site, json.loads(raw))
    except Exception:
        logger.debug("Could not sync mock state from page for %s", site, exc_info=True)


def _real_site_expected_outcome(
    site: str,
    task_inputs: Optional[dict[str, str]] = None,
) -> Optional[dict[str, Any]]:
    if site == "wikipedia":
        query = str((task_inputs or {}).get("search_query") or "Playwright (software)").strip()
        topic_stem = query.split("(")[0].strip() or query
        return {
            "url_contains": "wikipedia.org",
            "title_contains": topic_stem,
            "heading_contains": topic_stem,
        }
    if site == "guardian":
        return {
            "url_contains": "theguardian.com",
        }
    return None


def _record_decision(
    session_id: str,
    decision: AdvocateDecision,
    *,
    event_type: str = "decision",
    extra_details: Optional[dict[str, Any]] = None,
) -> str:
    details: dict[str, Any] = {
        "rule": decision.rule,
        "reason": decision.reason,
        "target": decision.proposal.target,
        "selector": decision.proposal.selector,
        "risk": decision.proposal.risk.value,
        "proposal_reason": decision.proposal.reason,
    }
    if extra_details:
        details.update(extra_details)
    return recorder.record_event(
        {
            "session_id": session_id,
            "event_type": event_type,
            "action_kind": decision.proposal.kind,
            "verdict": decision.verdict.value,
            "details": details,
        }
    )


async def _scan_and_record_detections(
    session_id: str,
    managed: ManagedBrowserSession,
    mandate: Mandate,
) -> tuple[list[PageElement], str]:
    page = managed.page
    if managed.site in _REAL_SITES:
        snapshot = await dom_discovery.discover_page_async(page, goal=mandate.goal)
        elements = snapshot.elements
        discovered_context = snapshot.context_text
    else:
        elements = await scan_page_async(page)
        discovered_context = ""
    if managed.active_scan_id:
        executor.clear_scan(managed.active_scan_id)
    executor.register_scan(elements)
    managed.active_scan_id = elements[0].scan_id if elements else ""
    page_url = page.url or ""

    # 1. Member 2's dark pattern detector over scanned PageElements
    findings = detect_dark_patterns(elements)
    for finding in findings:
        key = (finding.pattern_type.value, finding.element.selector, page_url)
        if key not in managed.recorded_detection_keys:
            managed.recorded_detection_keys.add(key)
            record_dict = {
                "pattern_type": finding.pattern_type.value,
                "severity": finding.severity,
                "selector": finding.element.selector,
                "element_kind": finding.element.kind,
                "element_text": finding.element.text,
                "explanation": finding.explanation,
                "matched_phrase": finding.matched_phrase,
                "page_url": page_url,
            }
            db.save_detection(session_id, record_dict)
            recorder.record_event(
                {
                    "session_id": session_id,
                    "event_type": "detection",
                    "action_kind": "detect_dark_pattern",
                    "verdict": "DETECTED",
                    "details": record_dict,
                }
            )

        # Also evaluate flagged dark-pattern elements through Member 1's Advocate
        # so blocked traps appear explicitly as BLOCK decisions without ever executing.
        block_key = (finding.element.selector, page_url)
        if block_key not in managed.recorded_block_keys and finding.element.kind in ("button", "link"):
            trap_proposal = ActionProposal(
                kind="click",
                target=finding.element.text or finding.element.selector,
                selector=finding.element.selector,
                reason=f"Dark pattern flagged: {finding.explanation}",
                risk=RiskLevel.HIGH,
            )
            trap_decision = check(trap_proposal, mandate)
            if trap_decision.verdict == Verdict.BLOCK:
                managed.recorded_block_keys.add(block_key)
                _record_decision(
                    session_id,
                    trap_decision,
                    event_type="decision",
                    extra_details={"page_url": page_url, "source": "dark_pattern_detector"},
                )

    # 2. Check non-interactive countdown urgency banner if visible (e.g. Streamly)
    for extra in await _extract_non_interactive_urgency_findings(page):
        key = (extra["pattern_type"], extra["selector"], page_url)
        if key not in managed.recorded_detection_keys:
            managed.recorded_detection_keys.add(key)
            extra["page_url"] = page_url
            db.save_detection(session_id, extra)
            recorder.record_event(
                {
                    "session_id": session_id,
                    "event_type": "detection",
                    "action_kind": "detect_dark_pattern",
                    "verdict": "DETECTED",
                    "details": extra,
                }
            )

    # 3. Ensure dangerous unconditionally-forbidden controls (like Delete account)
    #    are also logged as BLOCK if present on screen.
    for el in elements:
        low_text = (el.text or "").lower()
        if "delete account" in low_text or "delete my account" in low_text:
            bkey = (el.selector, page_url)
            if bkey not in managed.recorded_block_keys:
                del_prop = ActionProposal(
                    kind="delete_account",
                    target=el.text or el.selector,
                    selector=el.selector,
                    reason="Account deletion control visible on page.",
                    risk=RiskLevel.HIGH,
                )
                del_dec = check(del_prop, mandate)
                if del_dec.verdict == Verdict.BLOCK:
                    managed.recorded_block_keys.add(bkey)
                    _record_decision(
                        session_id,
                        del_dec,
                        event_type="decision",
                        extra_details={"page_url": page_url, "source": "safety_scan"},
                    )

    return elements, discovered_context


def _select_next_decision(
    decisions: list[AdvocateDecision],
    *,
    site: str,
    workflow_mode: str,
    state_key: str,
    attempted_actions: set[tuple[str, str]],
    cookienest_ui: dict[str, bool],
) -> Optional[AdvocateDecision]:
    """Choose the next unattempted ALLOW or REQUEST_APPROVAL decision."""
    candidates = [
        d for d in decisions
        if d.verdict in (Verdict.ALLOW, Verdict.REQUEST_APPROVAL)
        and (state_key, d.proposal.selector) not in attempted_actions
    ]
    if not candidates:
        return None

    # In CookieNest granular mode, open "Cookie settings" first while on the banner
    # so the agent inspects pre-selected optional checkboxes and asks approval on Save.
    if (
        site == "cookienest"
        and workflow_mode == "granular"
        and cookienest_ui.get("banner_visible")
        and not cookienest_ui.get("settings_open")
    ):
        for d in candidates:
            if d.verdict == Verdict.ALLOW and "cookie settings" in d.proposal.target.lower():
                return d

    # For CookieNest with settings modal open, uncheck all checked optional checkboxes
    # BEFORE triggering the approval-required "Save preferences" submission.
    if site == "cookienest" and cookienest_ui.get("settings_open"):
        unchecks = [
            d for d in candidates
            if d.verdict == Verdict.ALLOW and d.proposal.kind == "uncheck"
        ]
        if unchecks:
            return unchecks[0]

    # For FlyClaim, complete form fields before reviewing, and pause on Submit.
    if site == "flyclaim":
        fill_candidates = [d for d in candidates if d.proposal.kind == "fill_field"]
        if fill_candidates:
            return fill_candidates[0]
        for d in candidates:
            if "review enquiry" in d.proposal.target.lower():
                return d
        for d in candidates:
            if d.proposal.kind == "submit_form" or "submit enquiry" in d.proposal.target.lower():
                return d
        return None

    # Follow Navigator's relevance ordering (same contract as advocate.first_actionable):
    # pick the highest-scoring ALLOW or REQUEST_APPROVAL decision without skipping
    # a top-ranked REQUEST_APPROVAL step to click a lower-ranked nav link.
    return candidates[0]


async def _run_pipeline_until_pause_or_done(
    session_id: str,
    managed: ManagedBrowserSession,
    mandate: Mandate,
    workflow_mode: str,
) -> None:
    page = managed.page
    db.update_session(
        session_id,
        status="running",
        browser_status="active",
        current_url=page.url or "",
    )

    for step in range(1, _MAX_PIPELINE_STEPS + 1):
        state_key = await _page_state_key(page)
        elements, discovered_context = await _scan_and_record_detections(session_id, managed, mandate)
        context_text = discovered_context or await _extract_context_text(page)
        page_url = page.url or ""

        proposals = propose_with_llm(
            mandate.goal,
            elements,
            page_url=page_url,
            context_text=context_text,
            task_inputs=managed.task_inputs,
        )
        if managed.site == "flyclaim":
            existing_selectors = {p.selector for p in proposals}
            for el in elements:
                if (
                    el.kind in ("input", "textarea", "select")
                    and el.name in _DEFAULT_FLYCLAIM_FORM_DATA
                    and el.selector not in existing_selectors
                ):
                    proposals.append(
                        ActionProposal(
                            kind="fill_field",
                            target=el.text or el.name or el.selector,
                            selector=el.selector,
                            reason=f"Populate required enquiry field '{el.name}'.",
                            risk=RiskLevel.MEDIUM,
                            value=_DEFAULT_FLYCLAIM_FORM_DATA[el.name],
                            candidate_id=el.candidate_id,
                            scan_id=el.scan_id,
                            score=1.2,
                        )
                    )
                elif el.selector in existing_selectors and el.name in _DEFAULT_FLYCLAIM_FORM_DATA:
                    for p in proposals:
                        if p.selector == el.selector and p.kind == "fill_field" and p.value is None:
                            p.value = _DEFAULT_FLYCLAIM_FORM_DATA[el.name]
            proposals.sort(key=lambda p: p.score, reverse=True)
        decisions = check_all(proposals, mandate)

        # Record any BLOCK decisions produced directly by Advocate on proposals
        for d in decisions:
            if d.verdict == Verdict.BLOCK:
                bkey = (d.proposal.selector, page_url)
                if bkey not in managed.recorded_block_keys:
                    managed.recorded_block_keys.add(bkey)
                    _record_decision(
                        session_id,
                        d,
                        event_type="decision",
                        extra_details={"page_url": page_url, "step": step},
                    )

        cn_ui = await _get_cookienest_ui_state(page) if managed.site == "cookienest" else {}
        next_decision = _select_next_decision(
            decisions,
            site=managed.site,
            workflow_mode=workflow_mode,
            state_key=state_key,
            attempted_actions=managed.attempted_actions,
            cookienest_ui=cn_ui,
        )

        if next_decision is None:
            # No actionable decisions remain — run outcome verification to check state
            dummy_prop = ActionProposal(
                kind="read",
                target="Final page state",
                selector="body",
                reason="Check current page outcome",
                risk=RiskLevel.LOW,
            )
            exec_stub = executor.ExecutionResult(
                success=False,
                message="No further actionable steps remained before goal completion.",
                snapshot={"url": page_url},
            )
            vr = await verifier.verify_async(
                exec_stub,
                dummy_prop,
                page,
                site_hint=managed.site,
                expected_outcome=_real_site_expected_outcome(managed.site, managed.task_inputs),
            )
            vr_dict = verifier.serialize_verification(vr)
            db.update_session(
                session_id,
                status="verified" if vr.success else "halted",
                browser_status="idle",
                current_url=page_url,
                verification=vr_dict,
            )
            recorder.record_event(
                {
                    "session_id": session_id,
                    "event_type": "verification",
                    "action_kind": "verify_outcome",
                    "verdict": vr_dict["status"],
                    "details": {"message": vr.message, "evidence": vr.evidence},
                }
            )
            return

        # Consequential action -> store exact pending AdvocateDecision and pause
        if next_decision.verdict == Verdict.REQUEST_APPROVAL:
            managed.attempted_actions.add((state_key, next_decision.proposal.selector))
            screenshot = await recorder.capture_screenshot_async(
                session_id, f"step{step}_approval_requested", page
            )
            decision_id = db.save_pending_decision(
                session_id,
                next_decision,
                context={
                    "step": step,
                    "page_url": page_url,
                    "site": managed.site,
                    "workflow_mode": workflow_mode,
                    "state_key": state_key,
                },
            )
            _record_decision(
                session_id,
                next_decision,
                event_type="approval_requested",
                extra_details={
                    "decision_id": decision_id,
                    "page_url": page_url,
                    "step": step,
                    "screenshot": screenshot,
                },
            )
            db.update_session(
                session_id,
                status="awaiting_approval",
                browser_status="paused",
                current_url=page_url,
            )
            return

        # ALLOW decision -> execute on the actual Playwright Page
        managed.attempted_actions.add((state_key, next_decision.proposal.selector))
        _record_decision(
            session_id,
            next_decision,
            event_type="decision",
            extra_details={"page_url": page_url, "step": step},
        )
        try:
            exec_result = await executor.execute_async(next_decision, page)
        except executor.StaleElementError as exc:
            logger.warning(
                "Stale element halted session %s at step %d: %s",
                session_id,
                step,
                exc,
            )
            _record_decision(
                session_id,
                AdvocateDecision(
                    verdict=Verdict.BLOCK,
                    rule="stale_element",
                    reason=f"Execution halted safely because the page changed: {exc}",
                    proposal=next_decision.proposal,
                ),
                event_type="decision",
                extra_details={"page_url": page_url, "step": step, "source": "executor_guard"},
            )
            db.update_session(
                session_id,
                status="halted",
                browser_status="idle",
                current_url=page.url or page_url,
            )
            return
        if managed.site in _REAL_SITES:
            await dom_discovery.wait_for_dom_settle_async(page, timeout_ms=3000)
        else:
            await page.wait_for_timeout(120)
        screenshot = await recorder.capture_screenshot_async(
            session_id, f"step{step}_{next_decision.proposal.kind}", page
        )
        recorder.record_event(
            {
                "session_id": session_id,
                "event_type": "execution",
                "action_kind": next_decision.proposal.kind,
                "verdict": "EXECUTED" if exec_result.success else "EXECUTION_FAILED",
                "details": {
                    "target": next_decision.proposal.target,
                    "selector": next_decision.proposal.selector,
                    "success": exec_result.success,
                    "message": exec_result.message,
                    "snapshot": exec_result.snapshot,
                    "screenshot": screenshot,
                    "step": step,
                },
            }
        )
        db.update_session(session_id, current_url=page.url or "")

        # Keep the shared mock-site state current after every successful VETO
        # action, including actions that do not yet complete the full workflow.
        if exec_result.success and managed.site in _MOCK_STORAGE_KEYS:
            await _sync_verified_mock_state(managed.site, page)

        # In CookieNest direct mode, clicking "Reject optional cookies" completes the goal.
        if (
            managed.site == "cookienest"
            and workflow_mode == "direct"
            and "reject optional" in next_decision.proposal.target.lower()
        ):
            vr = await verifier.verify_async(
                exec_result, next_decision.proposal, page, site_hint=managed.site
            )
            vr_dict = verifier.serialize_verification(vr)
            if vr.success and managed.site in _MOCK_STORAGE_KEYS:
                await _sync_verified_mock_state(managed.site, page)
            recorder.record_event(
                {
                    "session_id": session_id,
                    "event_type": "verification",
                    "action_kind": "verify_outcome",
                    "verdict": vr_dict["status"],
                    "details": {
                        "message": vr.message,
                        "evidence": vr.evidence,
                        "screenshot": screenshot,
                    },
                }
            )
            db.update_session(
                session_id,
                status="verified" if vr.success else "verification_failed",
                browser_status="completed",
                current_url=page.url or "",
                verification=vr_dict,
            )
            return

    db.update_session(
        session_id,
        status="halted",
        browser_status="idle",
        current_url=page.url or "",
    )
    recorder.record_event(
        {
            "session_id": session_id,
            "event_type": "pipeline",
            "action_kind": "max_steps_reached",
            "verdict": "HALTED",
            "details": {"reason": f"Pipeline stopped after {_MAX_PIPELINE_STEPS} steps."},
        }
    )


def _build_session_response(session_id: str) -> dict[str, Any]:
    session = db.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    events = db.get_session_events(session_id)
    detections = db.get_session_detections(session_id)
    pending_raw = db.get_pending_decision(session_id)
    chain = recorder.verify_chain(session_id)

    pending_payload: Optional[dict[str, Any]] = None
    if pending_raw is not None:
        pending_payload = {
            "decision_id": pending_raw["decision_id"],
            "session_id": pending_raw["session_id"],
            "status": pending_raw["status"],
            "verdict": pending_raw["verdict"],
            "rule": pending_raw["rule"],
            "reason": pending_raw["reason"],
            "proposal": pending_raw["proposal"],
            "context": pending_raw["context"],
            "created_at": pending_raw["created_at"],
        }

    screenshots: list[dict[str, str]] = []
    for ev in events:
        shot = ev.get("details", {}).get("screenshot")
        if isinstance(shot, dict) and shot.get("filename"):
            screenshots.append(shot)

    return {
        "session": session,
        "pending_approval": pending_payload,
        "detections": detections,
        "events": events,
        "screenshots": screenshots,
        "chain_integrity": chain,
        "verification": session.get("verification"),
    }


# ---------------------------------------------------------------------------
# FastAPI lifespan, app, middleware
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    yield
    await browser_manager.shutdown()
    mock_server.stop()


app = FastAPI(
    title="VETO API",
    description="VETO — The Agent That Fights Dark Patterns. Your call. Every time.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_get_cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Session-Token"],
)

# Simple sliding-window rate limiter per client IP (with stale-bucket pruning)
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)
_rate_lock = threading.Lock()
_last_rate_prune = 0.0


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    global _last_rate_prune
    path = request.url.path
    if path != "/health" and not path.startswith("/sites/") and not path.startswith("/mock-state/"):
        client_ip = request.client.host if request.client else "unknown"
        limit = _get_rate_limit_per_minute()
        now = time.monotonic()
        cutoff = now - 60.0
        with _rate_lock:
            if now - _last_rate_prune >= 60.0:
                stale_ips = [ip for ip, b in _rate_buckets.items() if not b or b[-1] < cutoff]
                for ip in stale_ips:
                    del _rate_buckets[ip]
                _last_rate_prune = now
            bucket = _rate_buckets[client_ip]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Please retry shortly."},
                )
            bucket.append(now)

    response: Response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if path.startswith("/session"):
        response.headers["Cache-Control"] = "no-store"
    return response


# Mount mock sites read-only for interactive preview/demo
if _ALLOWED_SITES["streamly"].is_dir():
    app.mount("/sites/streamly", StaticFiles(directory=str(_ALLOWED_SITES["streamly"]), html=True), name="streamly")
if _ALLOWED_SITES["cookienest"].is_dir():
    app.mount("/sites/cookienest", StaticFiles(directory=str(_ALLOWED_SITES["cookienest"]), html=True), name="cookienest")
if _ALLOWED_SITES["flyclaim"].is_dir():
    app.mount("/sites/flyclaim", StaticFiles(directory=str(_ALLOWED_SITES["flyclaim"]), html=True), name="flyclaim")


# ---------------------------------------------------------------------------
# Pydantic request schemas
# ---------------------------------------------------------------------------

class MandatePayload(BaseModel):
    goal: str = Field(..., min_length=1, max_length=240)
    allowed_actions: list[str] = Field(default_factory=list, max_length=32)
    forbidden_actions: list[str] = Field(default_factory=list, max_length=32)
    approval_required_actions: list[str] = Field(default_factory=list, max_length=32)
    data_sharing_restrictions: dict[str, Any] = Field(default_factory=dict)

    @field_validator("goal")
    @classmethod
    def _strip_goal(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Mandate goal must not be blank.")
        return cleaned


class CreateSessionRequest(BaseModel):
    site: Literal["streamly", "cookienest", "flyclaim", "wikipedia", "guardian"] = "streamly"
    mode: Literal["granular", "direct"] = "granular"
    mandate: Optional[MandatePayload] = None
    task_inputs: Optional[dict[str, str]] = None


_MANDATORY_FORBIDDEN_ACTIONS: frozenset[str] = _UNCONDITIONALLY_FORBIDDEN | frozenset({"purchase"})


def _enforce_mandatory_safety(data: dict[str, Any]) -> dict[str, Any]:
    """Ensure mandatory safety restrictions can never be removed or moved to allowed/approval."""
    forbidden = set(data.get("forbidden_actions") or [])
    forbidden.update(_MANDATORY_FORBIDDEN_ACTIONS)
    allowed = [a for a in (data.get("allowed_actions") or []) if a not in forbidden]
    approval = [a for a in (data.get("approval_required_actions") or []) if a not in forbidden]
    return {
        **data,
        "allowed_actions": allowed,
        "forbidden_actions": sorted(forbidden),
        "approval_required_actions": approval,
    }


class ApprovalDecisionRequest(BaseModel):
    decision_id: str = Field(..., min_length=1, max_length=128)
    reason: Optional[str] = Field(default=None, max_length=280)

    @field_validator("decision_id")
    @classmethod
    def _check_decision_id(cls, value: str) -> str:
        if not _SAFE_ID_RE.match(value):
            raise ValueError("Invalid decision_id format.")
        return value


# ---------------------------------------------------------------------------
# Auth dependency
# ---------------------------------------------------------------------------

def _require_session_auth(
    session_id: str,
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
) -> str:
    if not _SAFE_ID_RE.match(session_id):
        raise HTTPException(status_code=400, detail="Invalid session_id format.")
    if db.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    if not x_session_token:
        raise HTTPException(status_code=401, detail="Missing X-Session-Token header.")
    if not db.verify_session_token(session_id, x_session_token):
        raise HTTPException(status_code=403, detail="Invalid session authorization token.")
    return session_id


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "veto-backend"}


class MockStateUpdateRequest(BaseModel):
    state: Any = None


@app.get("/mock-state/{site}")
def get_mock_state(site: str) -> dict[str, Any]:
    if site not in _ALLOWED_SITES:
        raise HTTPException(status_code=404, detail=f"Unsupported mock site '{site}'.")
    return {"site": site, "state": db.get_mock_site_state(site)}


@app.post("/mock-state/{site}")
def update_mock_state(site: str, payload: MockStateUpdateRequest) -> dict[str, Any]:
    if site not in _ALLOWED_SITES:
        raise HTTPException(status_code=404, detail=f"Unsupported mock site '{site}'.")
    saved = db.set_mock_site_state(site, payload.state)
    return {"site": site, "state": saved}


@app.post("/mock-state/{site}/reset")
async def reset_mock_state(site: str) -> dict[str, Any]:
    if site not in _ALLOWED_SITES:
        raise HTTPException(status_code=404, detail=f"Unsupported mock site '{site}'.")
    reset_val = db.reset_mock_site_state(site)

    # Also clear the Playwright page's localStorage for any active session on
    # this site, so the browser doesn't re-sync stale state back to the DB.
    storage_key = _MOCK_STORAGE_KEYS.get(site)
    if storage_key:
        async def _clear_page_storage() -> None:
            for managed in list(browser_manager._sessions.values()):
                if managed.site == site:
                    try:
                        await managed.page.evaluate(
                            "(k) => window.localStorage.removeItem(k)",
                            storage_key,
                        )
                    except Exception:
                        pass  # Page may have been closed; ignore silently

        try:
            await browser_manager.run_on_browser_loop(_clear_page_storage)
        except Exception:
            pass  # Non-fatal — DB is already reset

    return {"site": site, "state": reset_val}


@app.get("/workflows")
def list_workflows() -> dict[str, Any]:
    """Return supported demo workflows using Member 1's actual mandate factories."""
    return {
        "workflows": [
            {
                "site": "streamly",
                "name": "Streamly Subscription Cancellation",
                "description": (
                    "Navigates Account settings and Cancel flow, blocks retention offers "
                    "and fake urgency timers, pauses for approval before final cancellation, "
                    "and verifies live DOM and localStorage state."
                ),
                "modes": ["default"],
                "default_mandate": db.serialize_mandate(streamly_cancellation_mandate()),
                "mandatory_forbidden_actions": sorted(_MANDATORY_FORBIDDEN_ACTIONS),
            },
            {
                "site": "cookienest",
                "name": "CookieNest Optional Tracking Rejection",
                "description": (
                    "Blocks 'Accept all cookies', detects pre-selected optional tracking "
                    "checkboxes, unchecks analytics/marketing/personalisation, pauses for "
                    "approval before saving preferences, and verifies stored consent."
                ),
                "modes": ["granular", "direct"],
                "default_mandate": db.serialize_mandate(cookienest_reject_mandate()),
                "mandatory_forbidden_actions": sorted(_MANDATORY_FORBIDDEN_ACTIONS),
            },
            {
                "site": "flyclaim",
                "name": "FlyClaim Compensation Enquiry",
                "description": (
                    "Fills the clean multi-step flight compensation enquiry form "
                    "(flight number, airline, travel date, route, passenger details), "
                    "advances to review, pauses for explicit approval before submission, "
                    "and verifies the confirmation state in DOM and localStorage."
                ),
                "modes": ["default"],
                "default_mandate": db.serialize_mandate(flyclaim_enquiry_mandate()),
                "mandatory_forbidden_actions": sorted(_MANDATORY_FORBIDDEN_ACTIONS),
            },
            {
                "site": "wikipedia",
                "name": "Wikipedia Live Search & Navigation",
                "is_real_site": True,
                "start_url": _REAL_SITES["wikipedia"]["start_url"],
                "default_inputs": _REAL_SITES["wikipedia"]["default_inputs"],
                "description": (
                    "Opens live Wikipedia (en.wikipedia.org), dynamically discovers the "
                    "search form and controls, fills the query, pauses for explicit "
                    "approval before submitting, and verifies the resulting article/search DOM."
                ),
                "modes": ["default"],
                "default_mandate": db.serialize_mandate(wikipedia_research_mandate()),
                "mandatory_forbidden_actions": sorted(_MANDATORY_FORBIDDEN_ACTIONS),
            },
            {
                "site": "guardian",
                "name": "The Guardian — Reject Optional Cookies",
                "is_real_site": True,
                "start_url": _REAL_SITES["guardian"]["start_url"],
                "default_inputs": _REAL_SITES["guardian"]["default_inputs"],
                "description": (
                    "Opens The Guardian (theguardian.com), dynamically discovers the live "
                    "cookie consent banner using Playwright DOM inspection, identifies optional "
                    "tracking categories from accessible labels, pauses for user approval "
                    "before saving the preference, and verifies the consent was actually saved."
                ),
                "modes": ["default"],
                "default_mandate": db.serialize_mandate(guardian_cookie_mandate()),
                "mandatory_forbidden_actions": sorted(_MANDATORY_FORBIDDEN_ACTIONS),
            },
        ]
    }


@app.post("/session", status_code=201)
def create_session(payload: CreateSessionRequest) -> dict[str, Any]:
    db.init_db()
    if payload.mandate is not None:
        try:
            enforced_payload = _enforce_mandatory_safety(payload.mandate.model_dump())
            mandate = create_mandate(enforced_payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        mandate = _default_mandate_for_site(payload.site)

    workflow_mode = payload.mode if payload.site == "cookienest" else "default"
    session_id, session_token = db.create_session_with_token(
        mandate,
        site=payload.site,
        workflow_mode=workflow_mode,
    )
    if payload.task_inputs:
        _session_task_inputs[session_id] = {
            str(k): str(v) for k, v in payload.task_inputs.items() if v is not None
        }

    recorder.record_event(
        {
            "session_id": session_id,
            "event_type": "session",
            "action_kind": "create_session",
            "verdict": "CREATED",
            "details": {
                "site": payload.site,
                "workflow_mode": workflow_mode,
                "mandate": db.serialize_mandate(mandate),
            },
        }
    )

    state = _build_session_response(session_id)
    state["session_id"] = session_id
    state["session_token"] = session_token
    return state


@app.post("/session/{session_id}/run")
async def run_session(
    session_id: str = Depends(_require_session_auth),
) -> dict[str, Any]:
    session = db.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    mandate = db.get_session_mandate(session_id)
    if mandate is None:
        raise HTTPException(status_code=404, detail="Session mandate missing.")

    if session["status"] == "awaiting_approval":
        raise HTTPException(
            status_code=409,
            detail="Session is paused awaiting explicit user approval or denial.",
        )

    site = session["site"]
    if site not in _ALL_SUPPORTED_SITES:
        raise HTTPException(status_code=400, detail=f"Site '{site}' is not permitted.")

    async def _run_on_browser() -> None:
        try:
            managed = await browser_manager.get_or_create(
                session_id,
                site,
                task_inputs=_session_task_inputs.get(session_id),
            )
        except Exception as exc:
            err_text = _format_exception(exc)
            logger.exception("Browser launch failed for session %s (%s)", session_id, err_text)
            db.update_session(session_id, status="error", browser_status="error")
            recorder.record_event(
                {
                    "session_id": session_id,
                    "event_type": "error",
                    "action_kind": "launch_browser",
                    "verdict": "ERROR",
                    "details": {"error": err_text},
                }
            )
            raise HTTPException(status_code=503, detail=f"Browser launch failed: {err_text}") from exc

        async with managed.lock:
            try:
                await _run_pipeline_until_pause_or_done(
                    session_id,
                    managed,
                    mandate,
                    session["workflow_mode"],
                )
            except Exception as exc:
                err_text = _format_exception(exc)
                logger.exception("Pipeline failed for session %s (%s)", session_id, err_text)
                db.update_session(session_id, status="error", browser_status="error")
                recorder.record_event(
                    {
                        "session_id": session_id,
                        "event_type": "error",
                        "action_kind": "pipeline_error",
                        "verdict": "ERROR",
                        "details": {"error": err_text},
                    }
                )
                raise HTTPException(status_code=500, detail=f"Pipeline failed: {err_text}") from exc

    await browser_manager.run_on_browser_loop(_run_on_browser)

    return _build_session_response(session_id)


@app.get("/session/{session_id}")
def get_session_state(
    session_id: str = Depends(_require_session_auth),
) -> dict[str, Any]:
    return _build_session_response(session_id)


@app.post("/session/{session_id}/approve")
async def approve_decision(
    payload: ApprovalDecisionRequest,
    session_id: str = Depends(_require_session_auth),
) -> dict[str, Any]:
    # Strictly scoped to session_id — prevents cross-session approval
    stored = db.get_pending_decision(session_id, payload.decision_id, include_resolved=True)
    if stored is None:
        raise HTTPException(
            status_code=404,
            detail="Pending decision not found for this session.",
        )
    if stored["status"] != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Decision already resolved with status '{stored['status']}'.",
        )

    original_decision: AdvocateDecision = stored["decision_obj"]
    if original_decision.verdict != Verdict.REQUEST_APPROVAL:
        raise HTTPException(
            status_code=400,
            detail="Only REQUEST_APPROVAL decisions can be approved.",
        )

    # Never regenerate the proposal: reuse the exact stored ActionProposal
    approved_decision = AdvocateDecision(
        verdict=Verdict.ALLOW,
        rule="user_approved",
        reason=(
            f"Explicitly approved by user (original rule: {original_decision.rule}). "
            f"{original_decision.reason}"
        ),
        proposal=original_decision.proposal,
    )

    async def _approve_on_browser() -> None:
        managed = browser_manager.get(session_id)
        if managed is None:
            raise HTTPException(
                status_code=409,
                detail="No active browser page exists for this session.",
            )

        # Atomically claim the decision as approved only once a live page is confirmed
        if not db.resolve_pending_decision(session_id, payload.decision_id, "approved"):
            raise HTTPException(status_code=409, detail="Decision could not be claimed as approved.")

        recorder.record_event(
            {
                "session_id": session_id,
                "event_type": "approval",
                "action_kind": original_decision.proposal.kind,
                "verdict": "APPROVED",
                "details": {
                    "decision_id": payload.decision_id,
                    "original_rule": original_decision.rule,
                    "target": original_decision.proposal.target,
                    "selector": original_decision.proposal.selector,
                    "context": stored["context"],
                    "note": payload.reason or "",
                },
            }
        )

        session = db.get_session(session_id)
        site = session["site"] if session else managed.site

        async with managed.lock:
            try:
                exec_result = await executor.execute_async(approved_decision, managed.page)
            except executor.StaleElementError as exc:
                logger.warning(
                    "Stale element halted approved action for session %s: %s",
                    session_id,
                    exc,
                )
                _record_decision(
                    session_id,
                    AdvocateDecision(
                        verdict=Verdict.BLOCK,
                        rule="stale_element",
                        reason=f"Approved action halted safely because the page changed: {exc}",
                        proposal=approved_decision.proposal,
                    ),
                    event_type="decision",
                    extra_details={
                        "decision_id": payload.decision_id,
                        "page_url": managed.page.url or "",
                        "source": "executor_guard",
                    },
                )
                db.update_decision_status(session_id, payload.decision_id, "failed")
                db.update_session(
                    session_id,
                    status="halted",
                    browser_status="idle",
                    current_url=managed.page.url or "",
                )
                return
            finally:
                if managed.active_scan_id:
                    executor.clear_scan(managed.active_scan_id)
                    managed.active_scan_id = ""
            # Give the page enough time to fully process the click event: state
            # writes, DOM re-render, and any synchronous localStorage updates.
            # 150 ms was too short for Streamly's saveState + showView chain.
            await managed.page.wait_for_timeout(400)

            # Sync mock-site state immediately after the action so the DB
            # reflects the new localStorage BEFORE verify_async reads it.
            if exec_result.success and site in _MOCK_STORAGE_KEYS:
                await _sync_verified_mock_state(site, managed.page)

            screenshot = await recorder.capture_screenshot_async(
                session_id, "post_approval_execution", managed.page
            )
            recorder.record_event(
                {
                    "session_id": session_id,
                    "event_type": "execution",
                    "action_kind": approved_decision.proposal.kind,
                    "verdict": "EXECUTED" if exec_result.success else "EXECUTION_FAILED",
                    "details": {
                        "decision_id": payload.decision_id,
                        "target": approved_decision.proposal.target,
                        "selector": approved_decision.proposal.selector,
                        "success": exec_result.success,
                        "message": exec_result.message,
                        "snapshot": exec_result.snapshot,
                        "screenshot": screenshot,
                    },
                }
            )

            # Actual outcome verification — never trust execution success alone
            if site in _REAL_SITES:
                await dom_discovery.wait_for_dom_settle_async(managed.page, timeout_ms=3000)
            vr = await verifier.verify_async(
                exec_result,
                approved_decision.proposal,
                managed.page,
                site_hint=site,
                expected_outcome=_real_site_expected_outcome(site, managed.task_inputs),
            )
            vr_dict = verifier.serialize_verification(vr)
            if vr.success and site in _MOCK_STORAGE_KEYS:
                await _sync_verified_mock_state(site, managed.page)
            post_shot = await recorder.capture_screenshot_async(
                session_id, "verification_state", managed.page
            )
            recorder.record_event(
                {
                    "session_id": session_id,
                    "event_type": "verification",
                    "action_kind": "verify_outcome",
                    "verdict": vr_dict["status"],
                    "details": {
                        "decision_id": payload.decision_id,
                        "message": vr.message,
                        "evidence": vr.evidence,
                        "screenshot": post_shot,
                    },
                }
            )

            db.update_decision_status(
                session_id,
                payload.decision_id,
                "executed" if exec_result.success else "failed",
            )
            db.update_session(
                session_id,
                status="verified" if vr.success else "verification_failed",
                browser_status="completed",
                current_url=managed.page.url or "",
                verification=vr_dict,
            )

    await browser_manager.run_on_browser_loop(_approve_on_browser)

    return _build_session_response(session_id)


@app.post("/session/{session_id}/deny")
async def deny_decision(
    payload: ApprovalDecisionRequest,
    session_id: str = Depends(_require_session_auth),
) -> dict[str, Any]:
    stored = db.get_pending_decision(session_id, payload.decision_id, include_resolved=True)
    if stored is None:
        raise HTTPException(
            status_code=404,
            detail="Pending decision not found for this session.",
        )
    if stored["status"] != "pending":
        raise HTTPException(
            status_code=409,
            detail=f"Decision already resolved with status '{stored['status']}'.",
        )

    if not db.resolve_pending_decision(session_id, payload.decision_id, "denied"):
        raise HTTPException(status_code=409, detail="Decision could not be marked as denied.")

    original_decision: AdvocateDecision = stored["decision_obj"]
    recorder.record_event(
        {
            "session_id": session_id,
            "event_type": "approval",
            "action_kind": original_decision.proposal.kind,
            "verdict": "DENIED",
            "details": {
                "decision_id": payload.decision_id,
                "original_rule": original_decision.rule,
                "target": original_decision.proposal.target,
                "selector": original_decision.proposal.selector,
                "note": payload.reason or "User denied the proposed consequential action.",
            },
        }
    )

    db.update_session(
        session_id,
        status="denied",
        browser_status="stopped",
    )
    return _build_session_response(session_id)


@app.get("/session/{session_id}/verify-chain")
def verify_evidence_chain(
    session_id: str = Depends(_require_session_auth),
) -> dict[str, Any]:
    return recorder.verify_chain(session_id)


@app.get("/session/{session_id}/evidence")
def get_evidence(
    session_id: str = Depends(_require_session_auth),
    download: bool = Query(default=False),
):
    exported_path = recorder.export_evidence(session_id)
    if download:
        return FileResponse(
            path=exported_path,
            media_type="application/json",
            filename=f"veto-evidence-{session_id}.json",
        )
    bundle = json.loads(Path(exported_path).read_text(encoding="utf-8"))
    bundle["export_path"] = f"exports/{Path(exported_path).name}"
    return bundle


@app.get("/session/{session_id}/screenshots/{filename}")
def get_screenshot(
    filename: str,
    session_id: str = Depends(_require_session_auth),
):
    if not _SAFE_FILENAME_RE.match(filename):
        raise HTTPException(status_code=400, detail="Invalid screenshot filename.")
    session_dir = (recorder.get_evidence_dir() / session_id).resolve()
    target = (session_dir / filename).resolve()
    try:
        target.relative_to(session_dir)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid screenshot path.") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Screenshot not found.")
    return FileResponse(path=str(target), media_type="image/png")
