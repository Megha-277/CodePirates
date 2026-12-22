"""
tests/test_bug_fixes.py

Regression tests for two specific bugs fixed in this session:

Bug 1 — VETO dashboard Reset button
  - POST /mock-state/{site}/reset must clear the Playwright page's localStorage
    so the browser cannot re-sync stale (Cancelled) state back to the DB.
  - After reset, a fresh page load must show the site in its default state.

Bug 2 — Streamly cancellation status not updating
  - After the user approves the final submit_cancellation action, the verifier
    must report success when DOM + localStorage confirm the cancellation, even
    if ExecutionResult.success is False (double-click guard / element gone).
  - The mock-site state tile in the dashboard (GET /mock-state/streamly) must
    reflect the cancelled state after a successful approval.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND_DIR = _REPO_ROOT / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import db  # noqa: E402
import main  # noqa: E402
import verifier  # noqa: E402


# ---------------------------------------------------------------------------
# Shared fixture — isolated SQLite + evidence dir
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Bug 1 — Reset button clears Playwright page localStorage
# ---------------------------------------------------------------------------

class TestResetButtonClearsPageLocalStorage:
    """
    POST /mock-state/{site}/reset must clear the Playwright page's localStorage
    for any active session on that site so it cannot re-sync stale state back.
    """

    def test_reset_clears_db_state(self, isolated_env):
        """DB state is None / default after reset — basic sanity check."""
        db_path, _ = isolated_env
        # Write a cancelled state directly
        db.set_mock_site_state(
            "streamly",
            {"status": "Cancelled", "cancelledAt": "2026-01-01T00:00:00Z", "confirmationId": "STR-CNL-999"},
            db_path=db_path,
        )
        assert db.get_mock_site_state("streamly", db_path=db_path)["status"] == "Cancelled"

        db.reset_mock_site_state("streamly", db_path=db_path)
        after = db.get_mock_site_state("streamly", db_path=db_path)
        assert after["status"] == "Active"

    def test_reset_endpoint_returns_default_state(self, isolated_env):
        """POST /mock-state/{site}/reset returns the default active state."""
        db.set_mock_site_state(
            "streamly",
            {"status": "Cancelled", "cancelledAt": "2026-01-01T00:00:00Z", "confirmationId": "X"},
        )
        resp = asyncio.run(_async_reset_mock_state("streamly"))
        assert resp["site"] == "streamly"
        assert resp["state"]["status"] == "Active"
        assert resp["state"]["confirmationId"] is None

    def test_reset_clears_page_localstorage_for_active_session(self, isolated_env):
        """
        Core regression: if a Playwright session is open for a site, the Reset
        endpoint must clear that page's localStorage so it cannot POST the old
        Cancelled state back to the DB.
        """
        async def _run():
            # Open a browser session and manually write a Cancelled localStorage value
            created = main.create_session(main.CreateSessionRequest(site="streamly"))
            sid = created["session_id"]

            # Open the browser but don't run the full pipeline
            managed = await main.browser_manager.get_or_create(sid, "streamly")
            storage_key = "streamly_subscription_state"
            import json
            await managed.page.evaluate(
                f"""(key) => window.localStorage.setItem(key, JSON.stringify(
                    {{status: 'Cancelled', cancelledAt: '2026-01-01T00:00:00Z', confirmationId: 'STR-CNL-TEST'}}
                ))""",
                storage_key,
            )
            # Confirm it's written
            raw = await managed.page.evaluate(
                "(k) => window.localStorage.getItem(k)", storage_key
            )
            stored = json.loads(raw)
            assert stored["status"] == "Cancelled"

            # Now call the reset endpoint (async version that clears the page)
            await _async_reset_mock_state("streamly")

            # Page localStorage must now be cleared
            raw_after = await managed.page.evaluate(
                "(k) => window.localStorage.getItem(k)", storage_key
            )
            assert raw_after is None, (
                "Reset must clear the Playwright page's localStorage so stale "
                "Cancelled state cannot be re-synced to the DB"
            )

        asyncio.run(_run())

    def test_reset_does_not_affect_other_sites(self, isolated_env):
        """Resetting streamly must not touch cookienest state."""
        db.set_mock_site_state(
            "cookienest",
            {"decision": "rejected_optional", "saved": True, "categories": {"necessary": True}},
        )
        db.reset_mock_site_state("streamly")
        cookienest_state = db.get_mock_site_state("cookienest")
        assert cookienest_state is not None
        assert cookienest_state["decision"] == "rejected_optional"


# ---------------------------------------------------------------------------
# Bug 2 — Streamly cancellation verifier: DOM state is authoritative
# ---------------------------------------------------------------------------

class TestStreamlyCancellationVerifier:
    """
    _evaluate_streamly_state must succeed when DOM + localStorage confirm
    cancellation, even when ExecutionResult.success is False.
    """

    def _cancelled_state(self) -> dict:
        return {
            "url": "http://localhost/streamly/",
            "title": "Streamly",
            "body_status": "cancelled",
            "global_badge_status": "cancelled",
            "account_badge_status": "cancelled",
            "home_status": "cancelled",
            "success_card_visible": True,
            "confirm_prompt_hidden": True,
            "account_cancelled_visible": False,
            "account_active_actions_hidden": False,
            "confirmation_id": "STR-CNL-123456",
            "cancelled_at": "1 Jan 2027, 00:00",
            "local_storage": {
                "status": "Cancelled",
                "cancelledAt": "2027-01-01T00:00:00Z",
                "confirmationId": "STR-CNL-123456",
            },
        }

    def _make_result(self, success: bool):
        return SimpleNamespace(success=success, message="click executed" if success else "element not found")

    def test_all_dom_checks_pass_gives_success(self):
        """When DOM + localStorage are fully cancelled, verification succeeds."""
        # Import the private function directly
        from verifier import _evaluate_streamly_state
        state = self._cancelled_state()
        result = self._make_result(success=True)
        vr = _evaluate_streamly_state(state, result)
        assert vr.success is True, f"Expected VERIFIED, got: {vr.message}"

    def test_success_true_dom_cancelled_verified(self):
        """Canonical happy path: click succeeded + DOM cancelled → VERIFIED."""
        from verifier import _evaluate_streamly_state
        vr = _evaluate_streamly_state(self._cancelled_state(), self._make_result(True))
        assert vr.success is True
        assert "VERIFIED" in vr.message

    def test_execution_failed_but_dom_cancelled_still_verified(self):
        """
        Core regression: ExecutionResult.success=False must NOT block verification
        when all DOM + localStorage checks confirm cancellation.

        This happens when the button click is intercepted (e.g. element gone after
        a previous click updated state) but the cancellation was actually saved.
        """
        from verifier import _evaluate_streamly_state
        state = self._cancelled_state()
        result = self._make_result(success=False)  # click returned False
        vr = _evaluate_streamly_state(state, result)
        assert vr.success is True, (
            "DOM + localStorage confirm cancellation — execution_completed=False "
            "must not cause the verifier to report failure"
        )

    def test_execution_true_but_dom_still_active_fails(self):
        """
        Click returned True but the page still shows Active → must FAIL.
        execution_completed=True alone is not sufficient for VERIFIED.
        """
        from verifier import _evaluate_streamly_state
        state = self._cancelled_state()
        state["local_storage"]["status"] = "Active"
        state["local_storage"]["confirmationId"] = None
        state["body_status"] = "active"
        state["global_badge_status"] = "active"
        state["success_card_visible"] = False
        state["confirm_prompt_hidden"] = False
        result = self._make_result(success=True)
        vr = _evaluate_streamly_state(state, result)
        assert vr.success is False

    def test_missing_confirmation_id_fails(self):
        """localStorage must have a confirmationId for VERIFIED."""
        from verifier import _evaluate_streamly_state
        state = self._cancelled_state()
        state["local_storage"]["confirmationId"] = None
        vr = _evaluate_streamly_state(state, self._make_result(True))
        assert vr.success is False
        assert "local_storage_confirmation_id_present" in str(vr.evidence.get("checks", {}))

    def test_body_status_still_active_fails(self):
        """body data-subscription-status=active must cause failure."""
        from verifier import _evaluate_streamly_state
        state = self._cancelled_state()
        state["body_status"] = "active"
        vr = _evaluate_streamly_state(state, self._make_result(True))
        assert vr.success is False

    def test_evidence_records_all_checks(self):
        """evidence dict must contain the checks dict for auditability."""
        from verifier import _evaluate_streamly_state
        vr = _evaluate_streamly_state(self._cancelled_state(), self._make_result(True))
        assert "checks" in vr.evidence
        assert "local_storage_cancelled" in vr.evidence["checks"]
        assert "execution_completed" in vr.evidence["checks"]

    def test_failed_checks_named_in_message(self):
        """Failed check names must appear in the failure message."""
        from verifier import _evaluate_streamly_state
        state = self._cancelled_state()
        state["body_status"] = "active"
        state["global_badge_status"] = "active"
        vr = _evaluate_streamly_state(state, self._make_result(True))
        assert "body_status_cancelled" in vr.message or "failed checks" in vr.message.lower()


# ---------------------------------------------------------------------------
# Integration: full Streamly cancellation workflow produces verified status
# ---------------------------------------------------------------------------

class TestStreamlyCancellationIntegration:
    """
    End-to-end: run the full Streamly cancellation pipeline through approval
    and confirm the backend reports status=verified and mock state=Cancelled.
    """

    def test_full_cancellation_workflow_reports_verified(self, isolated_env):
        """
        Runs the complete pipeline: create session → run → approve → verify.
        The session must end with status='verified' and mock state 'Cancelled'.
        """
        async def _run():
            created = main.create_session(main.CreateSessionRequest(site="streamly"))
            sid = created["session_id"]

            paused = await main.run_session(session_id=sid)
            assert paused["session"]["status"] == "awaiting_approval", (
                "Pipeline must pause for submit_cancellation approval"
            )
            decision_id = paused["pending_approval"]["decision_id"]

            approved = await main.approve_decision(
                main.ApprovalDecisionRequest(decision_id=decision_id),
                session_id=sid,
            )

            assert approved["session"]["status"] == "verified", (
                f"Session must end verified, got: {approved['session']['status']}. "
                f"Verification: {approved.get('verification')}"
            )
            assert approved["verification"]["success"] is True, (
                f"Verification must succeed: {approved['verification']['message']}"
            )

            synced = main.get_mock_state("streamly")["state"]
            assert synced["status"] == "Cancelled", (
                f"Backend mock state must be Cancelled after approval, got: {synced}"
            )
            assert synced.get("confirmationId"), "confirmationId must be persisted"

        asyncio.run(_run())


# ---------------------------------------------------------------------------
# Helper: async wrapper for the now-async reset_mock_state endpoint
# ---------------------------------------------------------------------------

async def _async_reset_mock_state(site: str) -> dict:
    """Call the async FastAPI endpoint handler directly."""
    return await main.reset_mock_state(site)
