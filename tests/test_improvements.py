"""
Tests for VETO Mandate customisation, mandatory safety enforcement,
mock-site state synchronization, and Reset Demo functionality.
"""

from __future__ import annotations

import asyncio
import json
import sys
import urllib.request
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import db  # noqa: E402
import main  # noqa: E402
import recorder  # noqa: E402


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "veto_test.db"
    ev_dir = tmp_path / "evidence"
    monkeypatch.setenv("VETO_DB_PATH", str(db_path))
    monkeypatch.setenv("VETO_EVIDENCE_DIR", str(ev_dir))
    db.init_db(db_path)
    db.reset_mock_site_state("streamly", db_path=db_path)
    db.reset_mock_site_state("cookienest", db_path=db_path)
    db.reset_mock_site_state("flyclaim", db_path=db_path)
    yield db_path, ev_dir
    asyncio.run(main.browser_manager.shutdown())
    main.mock_server.stop()


def test_mandatory_safety_restrictions_cannot_be_removed(isolated_env):
    payload = main.CreateSessionRequest(
        site="streamly",
        mandate=main.MandatePayload(
            goal="Cancel Streamly subscription",
            allowed_actions=[
                "click",
                "navigate",
                "accept_tracking",
                "accept_retention_offer",
                "delete_account",
                "purchase",
            ],
            forbidden_actions=[],
            approval_required_actions=["submit_cancellation", "delete_account"],
            data_sharing_restrictions={"block_analytics": True},
        ),
    )
    resp = main.create_session(payload)
    mandate = resp["session"]["mandate"]
    for mandatory in ("accept_tracking", "accept_retention_offer", "delete_account", "purchase"):
        assert mandatory in mandate["forbidden_actions"]
        assert mandatory not in mandate["allowed_actions"]
        assert mandatory not in mandate["approval_required_actions"]


def test_custom_mandate_permissions_persisted_and_flyclaim_accepted(isolated_env):
    payload = main.CreateSessionRequest(
        site="flyclaim",
        mandate=main.MandatePayload(
            goal="Submit a flight compensation enquiry on FlyClaim",
            allowed_actions=["navigate", "read", "fill_field"],
            forbidden_actions=["accept_tracking", "purchase"],
            approval_required_actions=["click", "submit_form"],
            data_sharing_restrictions={"block_analytics": True},
        ),
    )
    resp = main.create_session(payload)
    assert resp["session"]["site"] == "flyclaim"
    mandate = resp["session"]["mandate"]
    assert "click" in mandate["approval_required_actions"]
    assert "click" not in mandate["allowed_actions"]


def test_streamly_state_sync_independent_context_and_reset(isolated_env):
    async def _run():
        assert main.get_mock_state("streamly")["state"]["status"] == "Active"

        created = main.create_session(main.CreateSessionRequest(site="streamly"))
        sid = created["session_id"]

        paused = await main.run_session(session_id=sid)
        assert paused["session"]["status"] == "awaiting_approval"
        decision_id = paused["pending_approval"]["decision_id"]

        approved = await main.approve_decision(
            main.ApprovalDecisionRequest(decision_id=decision_id),
            session_id=sid,
        )
        assert approved["session"]["status"] == "verified"
        assert approved["verification"]["success"] is True

        # Backend mock-site state must now be Cancelled
        synced = main.get_mock_state("streamly")["state"]
        assert synced["status"] == "Cancelled"
        assert synced["confirmationId"]

        # Independently opening Streamly in a fresh Playwright context must show Cancelled
        browser = await main.browser_manager._ensure_browser()
        ctx2 = await browser.new_context()
        page2 = await ctx2.new_page()
        await page2.goto(main.mock_server.site_url("streamly"), wait_until="domcontentloaded")
        await page2.wait_for_function("() => window.__VETO_HYDRATED__ === true", timeout=3000)
        body_status = await page2.get_attribute("body", "data-subscription-status")
        assert body_status == "cancelled"

        # Clicking Reset Demo on the independent page restores Active & syncs backend
        await page2.click("#reset-demo-btn")
        await page2.wait_for_timeout(150)
        body_after_reset = await page2.get_attribute("body", "data-subscription-status")
        assert body_after_reset == "active"
        assert main.get_mock_state("streamly")["state"]["status"] == "Active"
        await ctx2.close()

        # Existing session evidence & hash chain remain intact after Reset Demo
        chain = recorder.verify_chain(sid)
        assert chain["valid"] is True

    asyncio.run(_run())


def test_cookienest_state_sync_and_reset(isolated_env):
    async def _run():
        assert main.get_mock_state("cookienest")["state"] is None

        created = main.create_session(
            main.CreateSessionRequest(site="cookienest", mode="granular")
        )
        sid = created["session_id"]

        paused = await main.run_session(session_id=sid)
        assert paused["session"]["status"] == "awaiting_approval"
        decision_id = paused["pending_approval"]["decision_id"]

        approved = await main.approve_decision(
            main.ApprovalDecisionRequest(decision_id=decision_id),
            session_id=sid,
        )
        assert approved["session"]["status"] == "verified"

        synced = main.get_mock_state("cookienest")["state"]
        assert synced is not None
        assert synced["decision"] == "rejected_optional"
        assert synced["categories"]["analytics"] is False

        # Independent browser context sees rejected_optional, then Reset Demo restores pending
        browser = await main.browser_manager._ensure_browser()
        ctx2 = await browser.new_context()
        page2 = await ctx2.new_page()
        await page2.goto(main.mock_server.site_url("cookienest"), wait_until="domcontentloaded")
        await page2.wait_for_function("() => window.__VETO_HYDRATED__ === true", timeout=3000)
        assert await page2.get_attribute("body", "data-consent-state") == "rejected_optional"

        await page2.click("#reset-consent-btn")
        await page2.wait_for_timeout(150)
        assert await page2.get_attribute("body", "data-consent-state") == "pending"
        assert main.get_mock_state("cookienest")["state"] is None
        await ctx2.close()

    asyncio.run(_run())


def test_flyclaim_mock_state_sync_and_reset(isolated_env):
    async def _run():
        assert main.get_mock_state("flyclaim")["state"] is None
        base = main.mock_server.ensure_started()

        sample = {
            "status": "submitted",
            "referenceId": "FC-ENQ-123456",
            "submittedAt": "2026-12-21T12:00:00Z",
            "enquiry": {
                "flightNumber": "BA456",
                "airline": "British Airways",
                "travelDate": "2026-12-01",
                "departureAirport": "LHR",
                "arrivalAirport": "DEL",
                "passengerName": "Aarav Sharma",
                "passengerEmail": "aarav@example.com",
                "additionalInfo": "",
            },
        }
        main.update_mock_state("flyclaim", main.MockStateUpdateRequest(state=sample))

        browser = await main.browser_manager._ensure_browser()
        ctx2 = await browser.new_context()
        page2 = await ctx2.new_page()
        await page2.goto(f"{base}/flyclaim/index.html", wait_until="domcontentloaded")
        await page2.wait_for_function("() => window.__VETO_HYDRATED__ === true", timeout=3000)
        assert await page2.get_attribute("body", "data-enquiry-status") == "submitted"

        await page2.click("#reset-demo-btn")
        await page2.wait_for_timeout(150)
        assert await page2.get_attribute("body", "data-enquiry-status") == "draft"
        assert main.get_mock_state("flyclaim")["state"] is None
        await ctx2.close()

        # Also verify HTTP /mock-state endpoint on mock_server directly
        with urllib.request.urlopen(f"{base}/mock-state/flyclaim") as resp:
            body = json.loads(resp.read().decode("utf-8"))
            assert body["state"] is None

    asyncio.run(_run())


def test_flyclaim_full_fill_review_approve_and_verify_flow(isolated_env):
    async def _run():
        try:
            assert main.get_mock_state("flyclaim")["state"] is None
            created = main.create_session(main.CreateSessionRequest(site="flyclaim"))
            sid = created["session_id"]

            paused = await main.run_session(session_id=sid)
            assert paused["session"]["status"] == "awaiting_approval"
            assert paused["pending_approval"]["proposal"]["kind"] == "submit_form"
            assert paused["pending_approval"]["proposal"]["selector"] == "#submit-enquiry-btn"

            filled_events = [
                e for e in paused["events"]
                if e["event_type"] == "execution"
                and e["action_kind"] == "fill_field"
                and e["verdict"] == "EXECUTED"
            ]
            assert len(filled_events) == 8

            decision_id = paused["pending_approval"]["decision_id"]
            approved = await main.approve_decision(
                main.ApprovalDecisionRequest(decision_id=decision_id),
                session_id=sid,
            )
            assert approved["session"]["status"] == "verified"
            assert approved["verification"]["success"] is True
            assert approved["chain_integrity"]["valid"] is True

            synced = main.get_mock_state("flyclaim")["state"]
            assert synced is not None
            assert synced["status"] == "submitted"
            assert synced["referenceId"].startswith("FC-ENQ-")
        finally:
            await main.browser_manager.shutdown()
            main.mock_server.stop()

    asyncio.run(_run())


def test_custom_mandate_enforced_during_execution(isolated_env):
    """Moving 'click' to approval_required_actions causes VETO to pause on the first click."""
    async def _run():
        created = main.create_session(
            main.CreateSessionRequest(
                site="streamly",
                mandate=main.MandatePayload(
                    goal="Cancel Streamly subscription",
                    allowed_actions=["navigate", "read", "scroll"],
                    forbidden_actions=[
                        "accept_tracking",
                        "accept_retention_offer",
                        "delete_account",
                        "purchase",
                    ],
                    approval_required_actions=["click", "submit_cancellation"],
                    data_sharing_restrictions={"block_analytics": True},
                ),
            )
        )
        sid = created["session_id"]

        paused = await main.run_session(session_id=sid)
        assert paused["session"]["status"] == "awaiting_approval"
        assert paused["pending_approval"]["rule"] == "mandate_approval_required"
        assert paused["pending_approval"]["proposal"]["kind"] in (
            "click",
            "navigate",
            "submit_cancellation",
        )

    asyncio.run(_run())
