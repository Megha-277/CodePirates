"""
recorder.py — VETO Member 3

Tamper-evident event recording with a deterministic SHA-256 hash chain,
screenshot reference management, chain integrity verification, and JSON
evidence export.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import db

_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EVIDENCE_DIR = _REPO_ROOT / "evidence"
DEFAULT_EXPORTS_DIR = _REPO_ROOT / "exports"

GENESIS_HASH = "0" * 64
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def get_evidence_dir() -> Path:
    env_dir = os.environ.get("VETO_EVIDENCE_DIR", "").strip()
    return Path(env_dir).resolve() if env_dir else DEFAULT_EVIDENCE_DIR.resolve()


def get_exports_dir() -> Path:
    env_dir = os.environ.get("VETO_EXPORTS_DIR", "").strip()
    return Path(env_dir).resolve() if env_dir else DEFAULT_EXPORTS_DIR.resolve()


def _validate_identifier(value: str, label: str = "session_id") -> str:
    if not isinstance(value, str) or not _SAFE_ID_RE.match(value):
        raise ValueError(f"Invalid {label}: contains disallowed characters or is empty.")
    return value


def _safe_child_path(base_dir: Path, *parts: str) -> Path:
    """Resolve a path strictly inside base_dir, rejecting path traversal."""
    resolved_base = base_dir.resolve()
    candidate = resolved_base.joinpath(*parts).resolve()
    try:
        candidate.relative_to(resolved_base)
    except ValueError as exc:
        raise ValueError("Refusing unsafe path outside designated directory.") from exc
    return candidate


def _canonical_json(data: dict[str, Any]) -> str:
    """Deterministic JSON serialization used for SHA-256 hash computation."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_entry_hash(prev_hash: str, entry_payload: dict[str, Any]) -> str:
    """Compute SHA-256(prev_hash + '|' + canonical_json(entry_payload))."""
    material = f"{prev_hash}|{_canonical_json(entry_payload)}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _build_hash_payload(
    *,
    timestamp: str,
    session_id: str,
    event_type: str,
    action_kind: str,
    verdict: str,
    details: dict[str, Any],
) -> dict[str, Any]:
    return {
        "action_kind": action_kind,
        "details": details,
        "event_type": event_type,
        "session_id": session_id,
        "timestamp": timestamp,
        "verdict": verdict,
    }


def record_event(event: dict[str, Any], *, db_path: Optional[Path] = None) -> str:
    """
    Append a pipeline event to the tamper-evident evidence log.

    Parameters
    ----------
    event : A dict containing at minimum:
            - session_id (str)
            - action_kind (str)
            - verdict (str)
            - details (dict)
            - timestamp (optional ISO-8601 string; defaults to UTC now)
            - event_type (optional str; defaults to "pipeline")

    Returns
    -------
    str : SHA-256 hex digest of the newly recorded chained entry.
    """
    if not isinstance(event, dict):
        raise ValueError("event must be a dictionary.")

    session_id = _validate_identifier(str(event.get("session_id", "")), "session_id")
    timestamp = str(event.get("timestamp") or datetime.now(timezone.utc).isoformat())
    event_type = str(event.get("event_type") or "pipeline")
    action_kind = str(event.get("action_kind") or "unknown")
    verdict = str(event.get("verdict") or "INFO")
    details = event.get("details")
    if not isinstance(details, dict):
        raise ValueError("event['details'] must be a dictionary.")

    # Round-trip through JSON so the hashed structure matches what SQLite returns
    normalized_details = json.loads(json.dumps(details, sort_keys=True, default=str))

    prev_hash = db.get_last_event_hash(session_id, db_path=db_path) or GENESIS_HASH
    payload = _build_hash_payload(
        timestamp=timestamp,
        session_id=session_id,
        event_type=event_type,
        action_kind=action_kind,
        verdict=verdict,
        details=normalized_details,
    )
    entry_hash = compute_entry_hash(prev_hash, payload)

    db.save_event(
        session_id,
        {
            "timestamp": timestamp,
            "session_id": session_id,
            "event_type": event_type,
            "action_kind": action_kind,
            "verdict": verdict,
            "details": normalized_details,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
        },
        db_path=db_path,
    )
    return entry_hash


def verify_chain(session_id: str, *, db_path: Optional[Path] = None) -> dict[str, Any]:
    """
    Recompute and verify every link in a session's SHA-256 event hash chain.

    Returns a dictionary containing integrity status, event count, head hash,
    and details of any broken link.
    """
    safe_sid = _validate_identifier(session_id, "session_id")
    events = db.get_session_events(safe_sid, db_path=db_path)

    if not events:
        return {
            "session_id": safe_sid,
            "valid": True,
            "count": 0,
            "genesis_hash": GENESIS_HASH,
            "head_hash": GENESIS_HASH,
            "broken_at": None,
            "reason": "No events recorded yet.",
        }

    expected_prev = GENESIS_HASH
    for idx, ev in enumerate(events):
        stored_prev = ev.get("prev_hash", "")
        stored_hash = ev.get("entry_hash", "")

        if stored_prev != expected_prev:
            return {
                "session_id": safe_sid,
                "valid": False,
                "count": len(events),
                "genesis_hash": GENESIS_HASH,
                "head_hash": events[-1].get("entry_hash", ""),
                "broken_at": ev.get("seq", idx + 1),
                "reason": "Previous hash link mismatch.",
            }

        payload = _build_hash_payload(
            timestamp=ev["timestamp"],
            session_id=ev["session_id"],
            event_type=ev.get("event_type", "pipeline"),
            action_kind=ev["action_kind"],
            verdict=ev["verdict"],
            details=ev["details"],
        )
        recomputed = compute_entry_hash(stored_prev, payload)
        if recomputed != stored_hash:
            return {
                "session_id": safe_sid,
                "valid": False,
                "count": len(events),
                "genesis_hash": GENESIS_HASH,
                "head_hash": events[-1].get("entry_hash", ""),
                "broken_at": ev.get("seq", idx + 1),
                "reason": "Entry SHA-256 digest does not match serialized event.",
            }

        expected_prev = stored_hash

    return {
        "session_id": safe_sid,
        "valid": True,
        "count": len(events),
        "genesis_hash": GENESIS_HASH,
        "head_hash": expected_prev,
        "broken_at": None,
        "reason": "All hash-chain entries verified intact.",
    }


async def capture_screenshot_async(
    session_id: str,
    label: str,
    page: Any,
) -> Optional[dict[str, str]]:
    """
    Save a Playwright PNG screenshot inside evidence/<session_id>/ and return
    a safe reference dict with filename, relative path, and SHA-256 digest.
    """
    if page is None:
        return None
    safe_sid = _validate_identifier(session_id, "session_id")
    safe_label = re.sub(r"[^A-Za-z0-9_-]", "_", label.strip().lower())[:48] or "step"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    filename = f"{stamp}_{safe_label}.png"

    session_dir = _safe_child_path(get_evidence_dir(), safe_sid)
    session_dir.mkdir(parents=True, exist_ok=True)
    file_path = _safe_child_path(session_dir, filename)

    await page.screenshot(path=str(file_path), full_page=False)
    digest = hashlib.sha256(file_path.read_bytes()).hexdigest()
    return {
        "filename": filename,
        "path": f"evidence/{safe_sid}/{filename}",
        "sha256": digest,
    }


def _resolve_public_frontend_url() -> str:
    raw = os.environ.get("VETO_PUBLIC_FRONTEND_URL", "").strip().rstrip("/")
    if raw:
        return raw
    env = os.environ.get("VETO_ENV", "").strip().lower()
    if (
        env in ("prod", "production")
        or os.environ.get("RENDER", "").strip().lower() in ("1", "true", "yes")
        or os.environ.get("RENDER_EXTERNAL_URL", "").strip()
    ):
        return "https://codepirates-frontend.onrender.com"
    return ""


def _to_public_site_url(url: str, public_frontend: str) -> str:
    if not url or not public_frontend:
        return url
    match = re.match(r"^http://(?:127\.0\.0\.1|localhost)(?::\d+)?(/(?:sites/)?(?:streamly|cookienest|flyclaim)/.*)$", url)
    if not match:
        return url
    suffix = match.group(1)
    if not suffix.startswith("/sites/"):
        suffix = f"/sites{suffix}"
    return f"{public_frontend}{suffix}"


def build_evidence_bundle(
    session_id: str,
    *,
    db_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Assemble the complete evidence bundle for a session."""
    safe_sid = _validate_identifier(session_id, "session_id")
    session = db.get_session(safe_sid, db_path=db_path)
    if session is None:
        raise ValueError(f"Session '{safe_sid}' not found.")

    public_frontend = _resolve_public_frontend_url()
    if public_frontend and session.get("current_url"):
        session = {
            **session,
            "current_url": _to_public_site_url(str(session["current_url"]), public_frontend),
        }

    events = db.get_session_events(safe_sid, db_path=db_path)
    detections = db.get_session_detections(safe_sid, db_path=db_path)
    chain_status = verify_chain(safe_sid, db_path=db_path)

    screenshots: list[dict[str, str]] = []
    for ev in events:
        shot = ev.get("details", {}).get("screenshot")
        if isinstance(shot, dict) and shot.get("path"):
            screenshots.append(shot)

    bundle: dict[str, Any] = {
        "schema_version": "1.0",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "session": session,
        "chain_integrity": chain_status,
        "detections": detections,
        "screenshots": screenshots,
        "events": events,
    }
    if public_frontend:
        bundle["public_frontend_url"] = public_frontend
    return bundle


def export_evidence(
    session_id: str,
    *,
    db_path: Optional[Path] = None,
) -> str:
    """
    Write all events, detections, screenshots and hash-chain verification data
    for the session to exports/<session_id>.json.

    Returns
    -------
    str : Absolute path to the exported JSON file.
    """
    safe_sid = _validate_identifier(session_id, "session_id")
    bundle = build_evidence_bundle(safe_sid, db_path=db_path)

    exports_dir = get_exports_dir()
    exports_dir.mkdir(parents=True, exist_ok=True)
    out_path = _safe_child_path(exports_dir, f"{safe_sid}.json")
    out_path.write_text(
        json.dumps(bundle, indent=2, sort_keys=True, ensure_ascii=False),
        encoding="utf-8",
    )
    return str(out_path.resolve())
