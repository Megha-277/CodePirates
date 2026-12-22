"""
tests/test_integration.py

End-to-end and API integration tests for VETO Member 3 modules:
- SQLite session, event, detection, and pending-decision persistence
- SHA-256 hash-chain integrity and tamper detection
- Evidence export and safe path handling
- Verifier truthfulness (never trusts ExecutionResult.success alone)
- Session-specific authorization and cross-session approval prevention
- ALLOW, BLOCK, and REQUEST_APPROVAL execution guards
- Exact pending-action approval (without regenerating proposal) and denial
- Full live Chromium Playwright flows for Streamly and CookieNest
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from advocate import AdvocateDecision, Verdict, check
import db
import executor
import main
from mandate import cookienest_reject_mandate, create_mandate, streamly_cancellation_mandate
from navigator import ActionProposal, RiskLevel
import recorder
import verifier


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Redirect SQLite DB, evidence screenshots, and JSON exports into tmp_path."""
    db_path = tmp_path / "veto_test.db"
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


# ---------------------------------------------------------------------------
# 1. SQLite persistence & mandate creation
# ---------------------------------------------------------------------------

class TestSessionPersistence:

    def test_create_session_uses_create_mandate_and_persists_sqlite(self, isolated_env):
        req = main.CreateSessionRequest(
            site="streamly",
            mandate=main.MandatePayload(
                goal="Cancel Streamly subscription",
                allowed_actions=["click", "navigate", "read"],
                forbidden_actions=["accept_retention_offer", "accept_tracking", "delete_account"],
                approval_required_actions=["submit_cancellation"],
                data_sharing_restrictions={"block_analytics": True},
            ),
        )
        resp = main.create_session(req)
        sid = resp["session_id"]
        token = resp["session_token"]

        assert sid.startswith("veto-")
        assert len(token) >= 32
        assert db.verify_session_token(sid, token) is True
        assert db.verify_session_token(sid, "wrong-token") is False

        loaded = db.get_session(sid)
        assert loaded is not None
        assert loaded["site"] == "streamly"
        assert loaded["mandate"]["goal"] == "Cancel Streamly subscription"
        assert "submit_cancellation" in loaded["mandate"]["approval_required_actions"]
        assert "auth_token_hash" not in loaded

    def test_pydantic_validation_rejects_invalid_site_and_blank_goal(self):
        with pytest.raises(ValidationError):
            main.CreateSessionRequest(site="evil.example.com")  # type: ignore[arg-type]

        with pytest.raises(ValidationError):
            main.MandatePayload(goal="   ")

        with pytest.raises(ValidationError):
            main.ApprovalDecisionRequest(decision_id="../etc/passwd")

    def test_pending_decision_preserves_exact_proposal(self, isolated_env):
        sid, _ = db.create_session_with_token(streamly_cancellation_mandate(), site="streamly")
        prop = ActionProposal(
            kind="submit_cancellation",
            target="Confirm cancellation",
            selector="#confirm-cancellation-btn",
            reason="Final cancellation confirmation step.",
            risk=RiskLevel.HIGH,
            value=None,
            score=2.5,
        )
        dec = check(prop, streamly_cancellation_mandate())
        assert dec.verdict == Verdict.REQUEST_APPROVAL

        decision_id = db.save_pending_decision(sid, dec, context={"page_url": "http://127.0.0.1/streamly/#confirm"})
        loaded = db.get_pending_decision(sid, decision_id)
        assert loaded is not None
        loaded_dec: AdvocateDecision = loaded["decision_obj"]
        assert loaded_dec.verdict == Verdict.REQUEST_APPROVAL
        assert loaded_dec.rule == dec.rule
        assert loaded_dec.proposal.kind == prop.kind
        assert loaded_dec.proposal.selector == prop.selector
        assert loaded_dec.proposal.target == prop.target
        assert loaded_dec.proposal.risk == prop.risk


# ---------------------------------------------------------------------------
# 2. Cross-session authorization
# ---------------------------------------------------------------------------

class TestCrossSessionAuthorization:

    def test_missing_or_wrong_token_rejected(self, isolated_env):
        s_a = main.create_session(main.CreateSessionRequest(site="streamly"))
        s_b = main.create_session(main.CreateSessionRequest(site="cookienest"))

        # Missing token -> 401
        with pytest.raises(HTTPException) as exc1:
            main._require_session_auth(s_a["session_id"], None)
        assert exc1.value.status_code == 401

        # Token from Session B on Session A -> 403
        with pytest.raises(HTTPException) as exc2:
            main._require_session_auth(s_a["session_id"], s_b["session_token"])
        assert exc2.value.status_code == 403

        # Matching token -> allowed
        assert main._require_session_auth(s_a["session_id"], s_a["session_token"]) == s_a["session_id"]

    def test_cross_session_approval_prevented(self, isolated_env):
        s_a = main.create_session(main.CreateSessionRequest(site="streamly"))
        s_b = main.create_session(main.CreateSessionRequest(site="streamly"))

        prop = ActionProposal(
            kind="submit_cancellation",
            target="Confirm cancellation",
            selector="#confirm-cancellation-btn",
            reason="Final step",
            risk=RiskLevel.HIGH,
        )
        dec = check(prop, streamly_cancellation_mandate())
        dec_id_a = db.save_pending_decision(s_a["session_id"], dec, context={})

        # Attempting to approve Session A's decision_id under Session B must fail with 404
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                main.approve_decision(
                    main.ApprovalDecisionRequest(decision_id=dec_id_a),
                    session_id=s_b["session_id"],
                )
            )
        assert exc.value.status_code == 404

        # Decision in Session A must remain untouched and pending
        still_pending = db.get_pending_decision(s_a["session_id"], dec_id_a)
        assert still_pending is not None
        assert still_pending["status"] == "pending"


# ---------------------------------------------------------------------------
# 3. Hash-chain integrity & evidence export
# ---------------------------------------------------------------------------

class TestHashChainAndEvidenceExport:

    def test_hash_chain_detects_tampering(self, isolated_env):
        sid = db.save_session(streamly_cancellation_mandate(), site="streamly")
        h1 = recorder.record_event({
            "session_id": sid,
            "action_kind": "navigate",
            "verdict": "ALLOW",
            "details": {"selector": "#nav-account-settings"},
        })
        h2 = recorder.record_event({
            "session_id": sid,
            "action_kind": "click",
            "verdict": "BLOCK",
            "details": {"selector": "#keep-plan-btn"},
        })
        assert h1 != h2

        intact = recorder.verify_chain(sid)
        assert intact["valid"] is True
        assert intact["count"] == 2
        assert intact["head_hash"] == h2

        # Tamper with stored event verdict directly in SQLite
        conn = sqlite3.connect(str(isolated_env["db_path"]))
        conn.execute("UPDATE events SET verdict = ? WHERE session_id = ? AND seq = 2", ("ALLOW", sid))
        conn.commit()
        conn.close()

        broken = recorder.verify_chain(sid)
        assert broken["valid"] is False
        assert broken["broken_at"] == 2

    def test_evidence_export_writes_valid_json_and_blocks_traversal(self, isolated_env):
        sid = db.save_session(cookienest_reject_mandate(), site="cookienest")
        recorder.record_event({
            "session_id": sid,
            "event_type": "decision",
            "action_kind": "click",
            "verdict": "ALLOW",
            "details": {"target": "Cookie settings"},
        })
        out_path = Path(recorder.export_evidence(sid))
        assert out_path.is_file()
        assert out_path.parent.resolve() == isolated_env["exports_dir"].resolve()

        data = json.loads(out_path.read_text(encoding="utf-8"))
        assert data["session"]["session_id"] == sid
        assert data["chain_integrity"]["valid"] is True
        assert len(data["events"]) == 1

        with pytest.raises(ValueError, match="Invalid session_id"):
            recorder.export_evidence("../../evil")


# ---------------------------------------------------------------------------
# 4. Execution guard & Verifier truthfulness
# ---------------------------------------------------------------------------

class TestGuardsAndVerifier:

    def test_block_and_request_approval_cannot_execute(self):
        m = streamly_cancellation_mandate()
        blocked = check(
            ActionProposal("accept_retention_offer", "Keep my plan", "#keep-plan-btn", "trap", RiskLevel.HIGH),
            m,
        )
        req_app = check(
            ActionProposal("submit_cancellation", "Confirm cancellation", "#confirm-cancellation-btn", "final", RiskLevel.HIGH),
            m,
        )
        assert blocked.verdict == Verdict.BLOCK
        assert req_app.verdict == Verdict.REQUEST_APPROVAL

        with pytest.raises(ValueError, match="BLOCK"):
            asyncio.run(executor.execute_async(blocked, None))  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="REQUEST_APPROVAL"):
            asyncio.run(executor.execute_async(req_app, None))  # type: ignore[arg-type]

    def test_verifier_never_trusts_execution_success_alone(self):
        prop = ActionProposal("submit_cancellation", "Confirm", "#c", "final", RiskLevel.HIGH)
        fake_success = executor.ExecutionResult(success=True, message="Clicked successfully!", snapshot={})

        streamly_still_active = {
            "url": "http://127.0.0.1/streamly/index.html#confirm",
            "body_status": "active",
            "global_badge_status": "active",
            "local_storage": {"status": "Active"},
            "success_card_visible": False,
            "confirm_prompt_hidden": False,
        }
        res_s = verifier._evaluate_streamly_state(streamly_still_active, fake_success)
        assert res_s.success is False
        assert res_s.evidence["status"] == "FAILED"

        cookienest_still_tracking = {
            "url": "http://127.0.0.1/cookienest/index.html",
            "body_consent_state": "accepted_all",
            "local_storage": {
                "saved": True,
                "decision": "accepted_all",
                "categories": {
                    "necessary": True,
                    "analytics": True,
                    "marketing": False,
                    "personalisation": False,
                },
            },
            "cells": {
                "analytics": {"status": "on"},
                "marketing": {"status": "off"},
                "personalisation": {"status": "off"},
            },
            "checkboxes": {"analytics": True, "marketing": False, "personalisation": False},
            "banner_hidden": True,
            "settings_panel_hidden": True,
        }
        res_c = verifier._evaluate_cookienest_state(cookienest_still_tracking, fake_success)
        assert res_c.success is False
        assert res_c.evidence["status"] == "FAILED"


# ---------------------------------------------------------------------------
# 5. Live Chromium End-to-End Integration Tests
# ---------------------------------------------------------------------------

class TestLiveChromiumWorkflows:

    def test_streamly_full_approve_and_verify_flow(self, isolated_env):
        async def _run():
            try:
                created = main.create_session(main.CreateSessionRequest(site="streamly"))
                sid = created["session_id"]

                paused = await main.run_session(sid)
                assert paused["session"]["status"] == "awaiting_approval"
                pending = paused["pending_approval"]
                assert pending is not None
                assert pending["verdict"] == "REQUEST_APPROVAL"
                assert pending["proposal"]["kind"] == "submit_cancellation"
                assert pending["proposal"]["selector"] == "#confirm-cancellation-btn"

                # Dark patterns must be detected & blocked, never executed
                pattern_types = {d["pattern_type"] for d in paused["detections"]}
                assert "retention_offer" in pattern_types
                assert "fake_urgency" in pattern_types
                verdicts = [ev["verdict"] for ev in paused["events"]]
                assert "BLOCK" in verdicts
                assert "ALLOW" in verdicts
                assert "REQUEST_APPROVAL" in verdicts

                # Confirm Streamly is STILL Active before user approval
                managed = main.browser_manager.get(sid)
                assert managed is not None
                status_before = await managed.page.evaluate(
                    "() => document.body.getAttribute('data-subscription-status')"
                )
                assert status_before == "active"

                # Explicit approval converts exact stored decision and executes
                final = await main.approve_decision(
                    main.ApprovalDecisionRequest(decision_id=pending["decision_id"]),
                    sid,
                )
                assert final["session"]["status"] == "verified"
                assert final["verification"]["success"] is True
                assert final["verification"]["status"] == "VERIFIED"
                assert final["verification"]["evidence"]["observed"]["body_status"] == "cancelled"
                assert final["verification"]["evidence"]["observed"]["local_storage_status"] == "Cancelled"
                assert final["pending_approval"] is None
                assert final["chain_integrity"]["valid"] is True

                # Duplicate approval must fail with 409
                with pytest.raises(HTTPException) as dup_exc:
                    await main.approve_decision(
                        main.ApprovalDecisionRequest(decision_id=pending["decision_id"]),
                        sid,
                    )
                assert dup_exc.value.status_code == 409

                # Evidence export contains verified outcome and screenshots
                bundle_path = Path(recorder.export_evidence(sid))
                assert bundle_path.is_file()
                bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
                assert bundle["chain_integrity"]["valid"] is True
                assert len(bundle["screenshots"]) >= 1
            finally:
                await main.browser_manager.shutdown()
                main.mock_server.stop()

        asyncio.run(_run())

    def test_streamly_denial_prevents_execution(self, isolated_env):
        async def _run():
            try:
                created = main.create_session(main.CreateSessionRequest(site="streamly"))
                sid = created["session_id"]

                paused = await main.run_session(sid)
                assert paused["session"]["status"] == "awaiting_approval"
                pending = paused["pending_approval"]
                assert pending is not None

                denied = await main.deny_decision(
                    main.ApprovalDecisionRequest(decision_id=pending["decision_id"], reason="Wait, keep it"),
                    sid,
                )
                assert denied["session"]["status"] == "denied"
                assert denied["pending_approval"] is None
                assert any(ev["verdict"] == "DENIED" for ev in denied["events"])
                assert denied["chain_integrity"]["valid"] is True

                # Verify subscription remained Active in Chromium
                managed = main.browser_manager.get(sid)
                assert managed is not None
                status_after = await managed.page.evaluate(
                    "() => document.body.getAttribute('data-subscription-status')"
                )
                assert status_after == "active"
            finally:
                await main.browser_manager.shutdown()
                main.mock_server.stop()

        asyncio.run(_run())

    def test_cookienest_granular_uncheck_approve_and_verify(self, isolated_env):
        async def _run():
            try:
                created = main.create_session(
                    main.CreateSessionRequest(site="cookienest", mode="granular")
                )
                sid = created["session_id"]

                paused = await main.run_session(sid)
                assert paused["session"]["status"] == "awaiting_approval"
                pending = paused["pending_approval"]
                assert pending is not None
                assert pending["proposal"]["kind"] == "submit_form"
                assert "save" in pending["proposal"]["target"].lower()

                pattern_types = {d["pattern_type"] for d in paused["detections"]}
                assert "misleading_consent" in pattern_types
                assert "pre_selected_consent" in pattern_types

                # Approve saving preferences -> verify real consent state in DOM + localStorage
                final = await main.approve_decision(
                    main.ApprovalDecisionRequest(decision_id=pending["decision_id"]),
                    sid,
                )
                assert final["session"]["status"] == "verified"
                assert final["verification"]["success"] is True
                observed = final["verification"]["evidence"]["observed"]
                assert observed["body_consent_state"] == "rejected_optional"
                assert observed["stored_categories"]["necessary"] is True
                assert observed["stored_categories"]["analytics"] is False
                assert observed["stored_categories"]["marketing"] is False
                assert observed["stored_categories"]["personalisation"] is False
                assert final["chain_integrity"]["valid"] is True
            finally:
                await main.browser_manager.shutdown()
                main.mock_server.stop()

        asyncio.run(_run())

    def test_cookienest_direct_reject_flow(self, isolated_env):
        async def _run():
            try:
                created = main.create_session(
                    main.CreateSessionRequest(site="cookienest", mode="direct")
                )
                sid = created["session_id"]

                done = await main.run_session(sid)
                assert done["session"]["status"] == "verified"
                assert done["verification"]["success"] is True
                observed = done["verification"]["evidence"]["observed"]
                assert observed["decision"] == "rejected_optional"
                assert observed["stored_categories"]["analytics"] is False
                assert observed["stored_categories"]["marketing"] is False
                assert observed["stored_categories"]["personalisation"] is False
                assert done["chain_integrity"]["valid"] is True
            finally:
                await main.browser_manager.shutdown()
                main.mock_server.stop()

        asyncio.run(_run())

    def test_windows_selector_loop_dispatches_playwright_to_proactor(self, isolated_env):
        if sys.platform != "win32":
            pytest.skip("Windows-specific SelectorEventLoop -> ProactorEventLoop test")

        async def _run():
            try:
                created = main.create_session(
                    main.CreateSessionRequest(site="cookienest", mode="direct")
                )
                sid = created["session_id"]
                assert main.browser_manager._needs_worker_loop() is True
                done = await main.run_session(sid)
                assert done["session"]["status"] == "verified"
                assert done["verification"]["success"] is True
            finally:
                await main.browser_manager.shutdown()
                main.mock_server.stop()

        asyncio.run(_run(), loop_factory=asyncio.SelectorEventLoop)

    def test_format_exception_handles_empty_message_exceptions(self):
        assert main._format_exception(NotImplementedError()) == "NotImplementedError"
        assert main._format_exception(RuntimeError("boom")) == "RuntimeError: boom"

    def test_approve_without_live_browser_preserves_pending_decision(self, isolated_env):
        created = main.create_session(main.CreateSessionRequest(site="streamly"))
        sid = created["session_id"]
        prop = ActionProposal(
            kind="submit_cancellation",
            target="Confirm cancellation",
            selector="#confirm-cancellation-btn",
            reason="Final confirmation",
            risk=RiskLevel.HIGH,
        )
        decision = check(prop, streamly_cancellation_mandate())
        decision_id = db.save_pending_decision(sid, decision, context={"site": "streamly"})

        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(
                main.approve_decision(
                    main.ApprovalDecisionRequest(decision_id=decision_id),
                    session_id=sid,
                )
            )
        assert exc_info.value.status_code == 409
        stored = db.get_pending_decision(sid, decision_id, include_resolved=True)
        assert stored is not None
        assert stored["status"] == "pending"

    def test_stale_element_halts_pipeline_cleanly(self, isolated_env, monkeypatch):
        async def _run():
            created = main.create_session(main.CreateSessionRequest(site="streamly"))
            sid = created["session_id"]
            try:
                async def _raise_stale(_decision, _page):
                    raise executor.StaleElementError("DOM mutated before click")

                monkeypatch.setattr(executor, "execute_async", _raise_stale)
                result = await main.run_session(session_id=sid)
                assert result["session"]["status"] == "halted"
                assert result["chain_integrity"]["valid"] is True
                assert any(
                    ev["verdict"] == "BLOCK" and ev["details"].get("rule") == "stale_element"
                    for ev in result["events"]
                )
            finally:
                await main.browser_manager.shutdown()
                main.mock_server.stop()

        asyncio.run(_run())

    def test_concurrent_record_event_keeps_hash_chain_valid(self, isolated_env):
        import concurrent.futures

        created = main.create_session(main.CreateSessionRequest(site="streamly"))
        sid = created["session_id"]

        def _append(i: int) -> str:
            return recorder.record_event({
                "session_id": sid,
                "event_type": "pipeline",
                "action_kind": "concurrent_test",
                "verdict": "INFO",
                "details": {"idx": i},
            })

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(_append, range(24)))

        chain = recorder.verify_chain(sid)
        assert chain["valid"] is True
        assert chain["count"] == 25  # 1 created + 24 concurrent

    def test_mock_state_handler_rejects_invalid_and_oversized_content_length(self, isolated_env):
        import urllib.error
        import urllib.request

        base = main.mock_server.ensure_started()
        try:
            for bad_len, expected_code in (("not-a-number", 400), (str(main._MAX_MOCK_STATE_BODY_BYTES + 1), 413)):
                req = urllib.request.Request(
                    f"{base}/mock-state/streamly",
                    data=b"{}",
                    method="POST",
                    headers={"Content-Type": "application/json", "Content-Length": bad_len},
                )
                with pytest.raises(urllib.error.HTTPError) as exc_info:
                    urllib.request.urlopen(req)
                assert exc_info.value.code == expected_code
        finally:
            main.mock_server.stop()

    def test_execute_async_legacy_proposal_checks_visibility(self):
        class _FakeLocator:
            async def count(self):
                return 1

            async def is_visible(self):
                return False

            async def is_enabled(self):
                return True

        class _FakePage:
            def locator(self, _sel):
                return _FakeLocator()

        allow_dec = AdvocateDecision(
            verdict=Verdict.ALLOW,
            rule="mandate_allowed",
            reason="Allowed",
            proposal=ActionProposal(
                kind="click",
                target="Hidden button",
                selector="#hidden-btn",
                reason="Test",
                risk=RiskLevel.LOW,
            ),
        )
        with pytest.raises(executor.StaleElementError):
            asyncio.run(executor.execute_async(allow_dec, _FakePage()))
