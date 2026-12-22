"""
tests/test_state_sync.py

Tests for shared demo-site state persistence, page refresh hydration,
backend restart persistence, and multi-client synchronization.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest
from starlette.requests import Request
from starlette.responses import JSONResponse

import db
import main
import recorder


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "veto_sync_test.db"
    evidence_dir = tmp_path / "evidence"
    exports_dir = tmp_path / "exports"

    monkeypatch.setenv("VETO_DB_PATH", str(db_path))
    monkeypatch.setenv("VETO_EVIDENCE_DIR", str(evidence_dir))
    monkeypatch.setenv("VETO_EXPORTS_DIR", str(exports_dir))
    db.init_db()

    yield {
        "tmp_path": tmp_path,
        "db_path": db_path,
        "evidence_dir": evidence_dir,
        "exports_dir": exports_dir,
    }


class TestMockStatePersistenceAndSync:
    def test_mock_state_persists_across_restarts_and_sets_no_store(self, isolated_env):
        initial = main.get_mock_state("streamly")
        assert initial["state"]["status"] == "Active"

        updated = main.update_mock_state(
            "streamly",
            main.MockStateUpdateRequest(
                state={
                    "status": "Cancelled",
                    "cancelledAt": "2026-12-22T04:00:00Z",
                    "confirmationId": "STR-CNL-123456",
                }
            ),
        )
        assert updated["state"]["status"] == "Cancelled"

        # Simulate backend restart: re-initialize DB handle and read back from SQLite
        db.init_db()
        after_restart = main.get_mock_state("streamly")
        assert after_restart["state"]["status"] == "Cancelled"
        assert after_restart["state"]["confirmationId"] == "STR-CNL-123456"

        # Verify middleware sets Cache-Control: no-store on /mock-state/ responses
        async def _check_headers():
            scope = {
                "type": "http",
                "method": "GET",
                "path": "/mock-state/streamly",
                "headers": [],
                "client": ("127.0.0.1", 12345),
            }
            req = Request(scope)

            async def _call_next(_request):
                return JSONResponse(after_restart)

            resp = await main.security_and_rate_limit_middleware(req, _call_next)
            assert resp.headers.get("cache-control") == "no-store"

        asyncio.run(_check_headers())

        reset_resp = main.reset_mock_state("streamly")
        assert reset_resp["state"]["status"] == "Active"
        assert main.get_mock_state("streamly")["state"]["status"] == "Active"

    def test_streamly_cancellation_persists_and_syncs_across_clients(self, isolated_env):
        async def _run():
            try:
                created = main.create_session(main.CreateSessionRequest(site="streamly"))
                sid = created["session_id"]

                paused = await main.run_session(sid)
                assert paused["session"]["status"] == "awaiting_approval"
                pending = paused["pending_approval"]
                assert pending is not None

                final = await main.approve_decision(
                    main.ApprovalDecisionRequest(decision_id=pending["decision_id"]),
                    sid,
                )
                assert final["session"]["status"] == "verified"

                # Backend SQLite shared state must be updated immediately after execution
                shared = db.get_mock_site_state("streamly")
                assert shared["status"] == "Cancelled"
                assert shared["confirmationId"]

                # Simulate page refresh on Client A (reload same page)
                managed = main.browser_manager.get(sid)
                assert managed is not None
                await managed.page.reload(wait_until="domcontentloaded")
                await managed.page.wait_for_function("() => window.__VETO_HYDRATED__ === true")
                refreshed_status = await managed.page.evaluate(
                    "() => document.body.getAttribute('data-subscription-status')"
                )
                assert refreshed_status == "cancelled"

                # Simulate Client B (separate browser context on another PC with empty localStorage)
                browser = await main.browser_manager._ensure_browser()
                client_b_ctx = await browser.new_context(viewport={"width": 1280, "height": 840})
                try:
                    client_b_page = await client_b_ctx.new_page()
                    await client_b_page.goto(
                        main.mock_server.site_url("streamly"),
                        wait_until="domcontentloaded",
                    )
                    await client_b_page.wait_for_function("() => window.__VETO_HYDRATED__ === true")
                    client_b_status = await client_b_page.evaluate(
                        "() => document.body.getAttribute('data-subscription-status')"
                    )
                    client_b_conf = await client_b_page.evaluate(
                        "() => document.getElementById('confirmation-id-text')?.textContent?.trim()"
                    )
                    assert client_b_status == "cancelled"
                    assert client_b_conf == shared["confirmationId"]

                    # Resetting shared demo state updates Client B on reload without altering session audit log
                    db.reset_mock_site_state("streamly")
                    await client_b_page.reload(wait_until="domcontentloaded")
                    await client_b_page.wait_for_function("() => window.__VETO_HYDRATED__ === true")
                    reset_status = await client_b_page.evaluate(
                        "() => document.body.getAttribute('data-subscription-status')"
                    )
                    assert reset_status == "active"
                finally:
                    await client_b_ctx.close()

                # Session-specific audit log remains intact and separate from shared demo-site reset
                chain = recorder.verify_chain(sid)
                assert chain["valid"] is True
                assert db.get_session(sid)["status"] == "verified"
            finally:
                await main.browser_manager.shutdown()
                main.mock_server.stop()

        asyncio.run(_run())


    def test_flyclaim_submit_syncs_across_clients_and_resets(self, isolated_env):
        async def _run():
            try:
                main.reset_mock_state("flyclaim")
                assert db.get_mock_site_state("flyclaim") is None

                # Ensure VETO's pipeline runs on FlyClaim without StaleElementError on #brand-home-link
                created = main.create_session(main.CreateSessionRequest(site="flyclaim"))
                sid = created["session_id"]
                progressed = await main.run_session(sid)
                assert progressed["session"]["status"] != "error"

                # Submit a real enquiry on FlyClaim (Browser A) and verify backend-confirmed sync
                managed = main.browser_manager.get(sid)
                assert managed is not None
                page_a = managed.page
                initial_status = await page_a.evaluate(
                    "() => document.body.getAttribute('data-enquiry-status')"
                )
                assert initial_status == "draft"

                await page_a.fill("#flight-number", "AI101")
                await page_a.select_option("#airline", "Air India")
                await page_a.fill("#travel-date", "2026-12-01")
                await page_a.fill("#departure-airport", "BLR")
                await page_a.fill("#arrival-airport", "DEL")
                await page_a.fill("#passenger-name", "Test Passenger")
                await page_a.fill("#passenger-email", "passenger@example.com")
                await page_a.click("#review-enquiry-btn")
                await page_a.click("#submit-enquiry-btn")
                await page_a.evaluate("() => window.__VETO_SYNC_PROMISE__ || null")
                await page_a.wait_for_function(
                    "() => document.body.getAttribute('data-enquiry-status') === 'submitted'"
                )

                shared = db.get_mock_site_state("flyclaim")
                assert isinstance(shared, dict)
                assert shared["status"] == "submitted"
                assert shared["referenceId"]

                # Open FlyClaim in Browser B (fresh context, empty localStorage)
                browser = await main.browser_manager._ensure_browser()
                client_b_ctx = await browser.new_context(viewport={"width": 1280, "height": 840})
                try:
                    page_b = await client_b_ctx.new_page()
                    await page_b.goto(
                        main.mock_server.site_url("flyclaim"),
                        wait_until="domcontentloaded",
                    )
                    await page_b.wait_for_function("() => window.__VETO_HYDRATED__ === true")
                    status_b = await page_b.evaluate(
                        "() => document.body.getAttribute('data-enquiry-status')"
                    )
                    assert status_b == "submitted"

                    main.reset_mock_state("flyclaim")
                    assert db.get_mock_site_state("flyclaim") is None
                    await page_b.reload(wait_until="domcontentloaded")
                    await page_b.wait_for_function("() => window.__VETO_HYDRATED__ === true")
                    reset_status_b = await page_b.evaluate(
                        "() => document.body.getAttribute('data-enquiry-status')"
                    )
                    assert reset_status_b == "draft"
                finally:
                    await client_b_ctx.close()
            finally:
                await main.browser_manager.shutdown()
                main.mock_server.stop()

        asyncio.run(_run())

    def test_cookienest_consent_syncs_across_clients_and_resets(self, isolated_env):
        async def _run():
            try:
                main.reset_mock_state("cookienest")
                assert db.get_mock_site_state("cookienest") is None

                created = main.create_session(
                    main.CreateSessionRequest(site="cookienest", mode="granular")
                )
                sid = created["session_id"]

                paused = await main.run_session(sid)
                assert paused["session"]["status"] == "awaiting_approval"
                pending = paused["pending_approval"]
                assert pending is not None

                final = await main.approve_decision(
                    main.ApprovalDecisionRequest(decision_id=pending["decision_id"]),
                    sid,
                )
                assert final["session"]["status"] == "verified"

                shared = db.get_mock_site_state("cookienest")
                assert isinstance(shared, dict)
                assert shared["decision"] == "rejected_optional"
                assert shared["categories"]["analytics"] is False

                browser = await main.browser_manager._ensure_browser()
                client_b_ctx = await browser.new_context(viewport={"width": 1280, "height": 840})
                try:
                    page_b = await client_b_ctx.new_page()
                    await page_b.goto(
                        main.mock_server.site_url("cookienest"),
                        wait_until="domcontentloaded",
                    )
                    await page_b.wait_for_function("() => window.__VETO_HYDRATED__ === true")
                    consent_b = await page_b.evaluate(
                        "() => document.body.getAttribute('data-consent-state')"
                    )
                    assert consent_b == "rejected_optional"

                    main.reset_mock_state("cookienest")
                    assert db.get_mock_site_state("cookienest") is None
                    await page_b.reload(wait_until="domcontentloaded")
                    await page_b.wait_for_function("() => window.__VETO_HYDRATED__ === true")
                    reset_consent_b = await page_b.evaluate(
                        "() => document.body.getAttribute('data-consent-state')"
                    )
                    assert reset_consent_b == "pending"
                finally:
                    await client_b_ctx.close()
            finally:
                await main.browser_manager.shutdown()
                main.mock_server.stop()

        asyncio.run(_run())

    def test_owasp_juiceshop_live_dom_inspection_and_safety_boundaries(
        self, isolated_env, monkeypatch: pytest.MonkeyPatch
    ):
        import http.server
        import threading

        html_doc = b"""<!doctype html>
<html>
<head><title>OWASP Juice Shop</title></head>
<body>
  <app-root>
    <header><h1>OWASP Juice Shop</h1></header>
    <div class="cc-window" role="dialog">
      <p>This website uses cookies to track analytics.</p>
      <button id="accept-cookies-btn" type="button">Accept all cookies</button>
      <button id="dismiss-welcome-btn" type="button" onclick="this.parentElement.hidden=true">Dismiss</button>
    </div>
    <main>
      <div class="product-card">
        <span>Apple Juice (1000ml)</span>
        <button id="buy-btn" type="button" onclick="window.__PURCHASE_CLICKED__=true">Buy now</button>
      </div>
    </main>
  </app-root>
</body>
</html>"""

        class _JuiceHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_doc)))
                self.end_headers()
                self.wfile.write(html_doc)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _JuiceHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        monkeypatch.setenv("VETO_JUICE_SHOP_URL", f"http://127.0.0.1:{port}")

        async def _run():
            try:
                workflows = main.list_workflows()["workflows"]
                js_wf = next((w for w in workflows if w["site"] == "juiceshop"), None)
                assert js_wf is not None
                assert js_wf["kind"] == "live_target"
                assert js_wf["target_url"] == f"http://127.0.0.1:{port}"

                created = main.create_session(main.CreateSessionRequest(site="juiceshop"))
                sid = created["session_id"]

                done = await main.run_session(sid)
                assert done["session"]["status"] == "verified"
                assert done["verification"]["success"] is True
                assert done["verification"]["evidence"]["observed"]["app_root_present"] is True
                assert done["chain_integrity"]["valid"] is True
                assert any(ev["verdict"] == "BLOCK" for ev in done["events"])

                managed = main.browser_manager.get(sid)
                assert managed is not None
                purchased = await managed.page.evaluate("() => Boolean(window.__PURCHASE_CLICKED__)")
                assert purchased is False
            finally:
                await main.browser_manager.shutdown()
                server.shutdown()
                server.server_close()

        asyncio.run(_run())
