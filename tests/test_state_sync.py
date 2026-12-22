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

    def test_production_url_config_cors_and_recorder_export(
        self, isolated_env, monkeypatch: pytest.MonkeyPatch
    ):
        # Local dev defaults when production env vars are unset
        for var in (
            "VETO_ENV",
            "RENDER",
            "RENDER_EXTERNAL_URL",
            "VETO_PUBLIC_FRONTEND_URL",
            "VETO_PUBLIC_BACKEND_URL",
            "VETO_MOCK_SITE_BASE_URL",
            "VETO_CORS_ORIGINS",
        ):
            monkeypatch.delenv(var, raising=False)
        assert main.is_production() is False
        assert any("localhost" in o for o in main._get_cors_origins())

        # Production Render configuration
        monkeypatch.setenv("RENDER", "true")
        assert main.is_production() is True
        assert main.get_public_frontend_url() == "https://codepirates-frontend.onrender.com"
        assert main.get_public_backend_url() == "https://codepirates.onrender.com"
        assert main.get_mock_site_base_url() == "https://codepirates-frontend.onrender.com/sites"
        assert (
            main.get_target_site_url("streamly")
            == "https://codepirates-frontend.onrender.com/sites/streamly/index.html"
        )
        assert (
            main.get_target_site_url("flyclaim")
            == "https://codepirates-frontend.onrender.com/sites/flyclaim/index.html"
        )
        assert (
            main.get_target_site_url("cookienest")
            == "https://codepirates-frontend.onrender.com/sites/cookienest/index.html"
        )

        prod_cors = main._get_cors_origins()
        assert "https://codepirates-frontend.onrender.com" in prod_cors
        assert "https://codepirates.onrender.com" in prod_cors
        assert not any("localhost" in o or "127.0.0.1" in o for o in prod_cors)

        assert main._is_allowed_browser_url(
            "https://codepirates-frontend.onrender.com/sites/streamly/index.html"
        )
        assert main._is_allowed_browser_url(
            "https://codepirates.onrender.com/mock-state/streamly"
        )
        assert not main._is_allowed_browser_url("https://evil.example.com/steal")

        # Recorder export normalizes session.current_url to public URL while keeping chain intact
        created = main.create_session(main.CreateSessionRequest(site="streamly"))
        sid = created["session_id"]
        db.update_session(sid, current_url="http://127.0.0.1:54321/streamly/index.html#confirm")
        bundle = recorder.build_evidence_bundle(sid)
        assert bundle["public_frontend_url"] == "https://codepirates-frontend.onrender.com"
        assert (
            bundle["session"]["current_url"]
            == "https://codepirates-frontend.onrender.com/sites/streamly/index.html#confirm"
        )
        assert bundle["chain_integrity"]["valid"] is True

