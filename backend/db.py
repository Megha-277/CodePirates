"""
db.py — VETO Member 3

SQLite persistence layer for sessions, pipeline events, exact pending
AdvocateDecisions, and detected dark patterns.

All queries are strictly parameterized. Session authorization tokens are
stored only as SHA-256 digests and verified with constant-time comparison.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from advocate import AdvocateDecision, Verdict
from mandate import Mandate, create_mandate
from navigator import ActionProposal, RiskLevel

_REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = _REPO_ROOT / "veto.db"


def get_db_path() -> Path:
    """Resolve the active SQLite database path from VETO_DB_PATH or default."""
    env_path = os.environ.get("VETO_DB_PATH", "").strip()
    return Path(env_path) if env_path else DEFAULT_DB_PATH


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_token(token: str) -> str:
    """Return the hex SHA-256 digest of a session authorization token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def serialize_mandate(mandate: Mandate) -> dict[str, Any]:
    """Convert a Mandate dataclass into a deterministic JSON-serialisable dict."""
    return {
        "goal": mandate.goal,
        "allowed_actions": sorted(mandate.allowed_actions),
        "forbidden_actions": sorted(mandate.forbidden_actions),
        "approval_required_actions": sorted(mandate.approval_required_actions),
        "data_sharing_restrictions": dict(mandate.data_sharing_restrictions),
    }


def deserialize_mandate(data: dict[str, Any]) -> Mandate:
    """Rebuild an immutable Mandate using Member 1's create_mandate factory."""
    return create_mandate(data)


def serialize_proposal(proposal: ActionProposal) -> dict[str, Any]:
    """Convert an ActionProposal into a JSON-serialisable dict."""
    return {
        "kind": proposal.kind,
        "target": proposal.target,
        "selector": proposal.selector,
        "reason": proposal.reason,
        "risk": proposal.risk.value if isinstance(proposal.risk, RiskLevel) else str(proposal.risk),
        "value": proposal.value,
        "candidate_id": proposal.candidate_id,
        "scan_id": proposal.scan_id,
        "score": proposal.score,
    }


def deserialize_proposal(data: dict[str, Any]) -> ActionProposal:
    """Reconstruct an exact ActionProposal from persisted JSON data."""
    raw_risk = str(data.get("risk", RiskLevel.HIGH.value)).lower()
    risk_map = {
        "low": RiskLevel.LOW,
        "medium": RiskLevel.MEDIUM,
        "high": RiskLevel.HIGH,
    }
    risk = risk_map.get(raw_risk, RiskLevel.HIGH)
    return ActionProposal(
        kind=str(data["kind"]),
        target=str(data["target"]),
        selector=str(data["selector"]),
        reason=str(data["reason"]),
        risk=risk,
        value=data.get("value"),
        candidate_id=str(data.get("candidate_id", "")),
        scan_id=str(data.get("scan_id", "")),
        score=float(data.get("score", 0.0)),
    )


@contextmanager
def _connect(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    path = Path(db_path) if db_path is not None else get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[Path] = None) -> None:
    """Create database tables if they do not exist."""
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                site TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'created',
                workflow_mode TEXT NOT NULL DEFAULT 'default',
                browser_status TEXT NOT NULL DEFAULT 'idle',
                current_url TEXT NOT NULL DEFAULT '',
                mandate_json TEXT NOT NULL,
                auth_token_hash TEXT NOT NULL DEFAULT '',
                verification_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                timestamp TEXT NOT NULL,
                event_type TEXT NOT NULL DEFAULT 'pipeline',
                action_kind TEXT NOT NULL,
                verdict TEXT NOT NULL,
                details_json TEXT NOT NULL,
                prev_hash TEXT NOT NULL DEFAULT '',
                entry_hash TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_events_session_seq
                ON events (session_id, seq);

            CREATE TABLE IF NOT EXISTS pending_decisions (
                decision_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                verdict TEXT NOT NULL,
                rule TEXT NOT NULL,
                reason TEXT NOT NULL,
                proposal_json TEXT NOT NULL,
                context_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                resolved_at TEXT,
                FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_pending_session
                ON pending_decisions (session_id, status);

            CREATE TABLE IF NOT EXISTS detections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                pattern_type TEXT NOT NULL,
                severity TEXT NOT NULL,
                selector TEXT NOT NULL,
                element_kind TEXT NOT NULL,
                element_text TEXT NOT NULL,
                explanation TEXT NOT NULL,
                matched_phrase TEXT NOT NULL,
                page_url TEXT NOT NULL,
                detected_at TEXT NOT NULL,
                UNIQUE (session_id, pattern_type, selector, page_url),
                FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS mock_site_state (
                site TEXT PRIMARY KEY,
                state_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )


def save_session(
    mandate: Mandate,
    *,
    site: str = "",
    workflow_mode: str = "default",
    auth_token: Optional[str] = None,
    session_id: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> str:
    """
    Persist a new session record.

    Returns
    -------
    str : A cryptographically random identifier for the session.
    """
    init_db(db_path)
    sid = session_id or f"veto-{secrets.token_urlsafe(18)}"
    token_hash = hash_token(auth_token) if auth_token else ""
    now = _utc_now_iso()
    mandate_json = json.dumps(serialize_mandate(mandate), sort_keys=True)

    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO sessions (
                session_id, site, status, workflow_mode, browser_status,
                current_url, mandate_json, auth_token_hash, verification_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                site,
                "created",
                workflow_mode,
                "idle",
                "",
                mandate_json,
                token_hash,
                None,
                now,
                now,
            ),
        )
    return sid


def create_session_with_token(
    mandate: Mandate,
    *,
    site: str = "",
    workflow_mode: str = "default",
    db_path: Optional[Path] = None,
) -> tuple[str, str]:
    """Create a session and return (session_id, plaintext_session_token)."""
    token = secrets.token_urlsafe(32)
    session_id = save_session(
        mandate,
        site=site,
        workflow_mode=workflow_mode,
        auth_token=token,
        db_path=db_path,
    )
    return session_id, token


def verify_session_token(
    session_id: str,
    token: str,
    *,
    db_path: Optional[Path] = None,
) -> bool:
    """Verify a session authorization token using constant-time digest comparison."""
    if not session_id or not token:
        return False
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT auth_token_hash FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    if row is None or not row["auth_token_hash"]:
        return False
    candidate = hash_token(token)
    return hmac.compare_digest(row["auth_token_hash"], candidate)


def get_session(
    session_id: str,
    *,
    db_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """Fetch a session record (excluding auth_token_hash) or None if missing."""
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT session_id, site, status, workflow_mode, browser_status,
                   current_url, mandate_json, verification_json, created_at, updated_at
            FROM sessions
            WHERE session_id = ?
            """,
            (session_id,),
        ).fetchone()
    if row is None:
        return None
    return {
        "session_id": row["session_id"],
        "site": row["site"],
        "status": row["status"],
        "workflow_mode": row["workflow_mode"],
        "browser_status": row["browser_status"],
        "current_url": row["current_url"],
        "mandate": json.loads(row["mandate_json"]),
        "verification": json.loads(row["verification_json"]) if row["verification_json"] else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_session_mandate(
    session_id: str,
    *,
    db_path: Optional[Path] = None,
) -> Optional[Mandate]:
    """Load and reconstruct the immutable Mandate for a session."""
    session = get_session(session_id, db_path=db_path)
    if session is None:
        return None
    return deserialize_mandate(session["mandate"])


def update_session(
    session_id: str,
    *,
    status: Optional[str] = None,
    browser_status: Optional[str] = None,
    current_url: Optional[str] = None,
    verification: Optional[dict[str, Any]] = None,
    db_path: Optional[Path] = None,
) -> None:
    """Update mutable lifecycle metadata for an existing session."""
    fields: list[str] = ["updated_at = ?"]
    params: list[Any] = [_utc_now_iso()]

    if status is not None:
        fields.append("status = ?")
        params.append(status)
    if browser_status is not None:
        fields.append("browser_status = ?")
        params.append(browser_status)
    if current_url is not None:
        fields.append("current_url = ?")
        params.append(current_url)
    if verification is not None:
        fields.append("verification_json = ?")
        params.append(json.dumps(verification, sort_keys=True))

    params.append(session_id)
    query = f"UPDATE sessions SET {', '.join(fields)} WHERE session_id = ?"

    with _connect(db_path) as conn:
        conn.execute(query, tuple(params))


def save_event(
    session_id: str,
    event: dict[str, Any],
    *,
    db_path: Optional[Path] = None,
) -> None:
    """Append one event to the events table for the given session."""
    init_db(db_path)
    timestamp = str(event.get("timestamp") or _utc_now_iso())
    event_type = str(event.get("event_type") or "pipeline")
    action_kind = str(event.get("action_kind") or "unknown")
    verdict = str(event.get("verdict") or "INFO")
    details = event.get("details") if isinstance(event.get("details"), dict) else {}
    prev_hash = str(event.get("prev_hash") or "")
    entry_hash = str(event.get("entry_hash") or "")

    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        next_seq = int(row["max_seq"]) + 1 if row else 1
        conn.execute(
            """
            INSERT INTO events (
                session_id, seq, timestamp, event_type, action_kind,
                verdict, details_json, prev_hash, entry_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                next_seq,
                timestamp,
                event_type,
                action_kind,
                verdict,
                json.dumps(details, sort_keys=True),
                prev_hash,
                entry_hash,
            ),
        )


def append_chained_event(
    session_id: str,
    event: dict[str, Any],
    *,
    genesis_hash: str,
    hash_fn: Any,
    db_path: Optional[Path] = None,
) -> str:
    """
    Atomically read the previous entry_hash, assign the next seq, compute the
    new SHA-256 entry_hash via hash_fn(prev_hash), and insert inside a single
    SQLite BEGIN IMMEDIATE transaction so concurrent writers cannot fork the chain.
    """
    init_db(db_path)
    path = Path(db_path) if db_path is not None else get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    timestamp = str(event.get("timestamp") or _utc_now_iso())
    event_type = str(event.get("event_type") or "pipeline")
    action_kind = str(event.get("action_kind") or "unknown")
    verdict = str(event.get("verdict") or "INFO")
    details = event.get("details") if isinstance(event.get("details"), dict) else {}

    conn = sqlite3.connect(str(path), timeout=15.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("BEGIN IMMEDIATE;")
        hash_row = conn.execute(
            """
            SELECT entry_hash FROM events
            WHERE session_id = ? AND entry_hash != ''
            ORDER BY seq DESC
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
        prev_hash = str(hash_row["entry_hash"]) if hash_row else genesis_hash
        seq_row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        next_seq = int(seq_row["max_seq"]) + 1 if seq_row else 1
        entry_hash = str(hash_fn(prev_hash))

        conn.execute(
            """
            INSERT INTO events (
                session_id, seq, timestamp, event_type, action_kind,
                verdict, details_json, prev_hash, entry_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                next_seq,
                timestamp,
                event_type,
                action_kind,
                verdict,
                json.dumps(details, sort_keys=True),
                prev_hash,
                entry_hash,
            ),
        )
        conn.execute("COMMIT;")
        return entry_hash
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise
    finally:
        conn.close()


def get_last_event_hash(
    session_id: str,
    *,
    db_path: Optional[Path] = None,
) -> str:
    """Return the latest entry_hash for a session, or empty string if none."""
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT entry_hash FROM events
            WHERE session_id = ? AND entry_hash != ''
            ORDER BY seq DESC
            LIMIT 1
            """,
            (session_id,),
        ).fetchone()
    return str(row["entry_hash"]) if row else ""


def get_session_events(
    session_id: str,
    *,
    db_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Return all events for a session, ordered by sequence/timestamp ascending."""
    init_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT seq, timestamp, session_id, event_type, action_kind,
                   verdict, details_json, prev_hash, entry_hash
            FROM events
            WHERE session_id = ?
            ORDER BY seq ASC, timestamp ASC
            """,
            (session_id,),
        ).fetchall()
    return [
        {
            "seq": int(row["seq"]),
            "timestamp": row["timestamp"],
            "session_id": row["session_id"],
            "event_type": row["event_type"],
            "action_kind": row["action_kind"],
            "verdict": row["verdict"],
            "details": json.loads(row["details_json"]),
            "prev_hash": row["prev_hash"],
            "entry_hash": row["entry_hash"],
        }
        for row in rows
    ]


def save_pending_decision(
    session_id: str,
    decision: AdvocateDecision,
    *,
    context: Optional[dict[str, Any]] = None,
    db_path: Optional[Path] = None,
) -> str:
    """Persist the exact pending AdvocateDecision requiring user approval."""
    init_db(db_path)
    decision_id = f"dec-{secrets.token_urlsafe(12)}"
    now = _utc_now_iso()
    proposal_json = json.dumps(serialize_proposal(decision.proposal), sort_keys=True)
    context_json = json.dumps(context or {}, sort_keys=True)

    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO pending_decisions (
                decision_id, session_id, status, verdict, rule, reason,
                proposal_json, context_json, created_at, resolved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                decision_id,
                session_id,
                "pending",
                decision.verdict.value,
                decision.rule,
                decision.reason,
                proposal_json,
                context_json,
                now,
                None,
            ),
        )
    return decision_id


def get_pending_decision(
    session_id: str,
    decision_id: Optional[str] = None,
    *,
    include_resolved: bool = False,
    db_path: Optional[Path] = None,
) -> Optional[dict[str, Any]]:
    """
    Fetch a stored decision scoped strictly to session_id (prevents cross-session
    approval). Returns the exact persisted proposal and decision metadata.
    """
    init_db(db_path)
    params: list[Any] = [session_id]
    clauses = ["session_id = ?"]
    if decision_id is not None:
        clauses.append("decision_id = ?")
        params.append(decision_id)
    if not include_resolved:
        clauses.append("status = 'pending'")

    query = f"""
        SELECT decision_id, session_id, status, verdict, rule, reason,
               proposal_json, context_json, created_at, resolved_at
        FROM pending_decisions
        WHERE {' AND '.join(clauses)}
        ORDER BY created_at DESC
        LIMIT 1
    """
    with _connect(db_path) as conn:
        row = conn.execute(query, tuple(params)).fetchone()
    if row is None:
        return None

    proposal_dict = json.loads(row["proposal_json"])
    verdict_enum = Verdict(row["verdict"])
    proposal_obj = deserialize_proposal(proposal_dict)
    decision_obj = AdvocateDecision(
        verdict=verdict_enum,
        rule=row["rule"],
        reason=row["reason"],
        proposal=proposal_obj,
    )
    return {
        "decision_id": row["decision_id"],
        "session_id": row["session_id"],
        "status": row["status"],
        "verdict": row["verdict"],
        "rule": row["rule"],
        "reason": row["reason"],
        "proposal": proposal_dict,
        "context": json.loads(row["context_json"]),
        "created_at": row["created_at"],
        "resolved_at": row["resolved_at"],
        "decision_obj": decision_obj,
    }


def resolve_pending_decision(
    session_id: str,
    decision_id: str,
    new_status: str,
    *,
    db_path: Optional[Path] = None,
) -> bool:
    """
    Transition a pending decision strictly within session_id.
    Returns True if a pending row was updated, False otherwise.
    """
    now = _utc_now_iso()
    with _connect(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE pending_decisions
            SET status = ?, resolved_at = ?
            WHERE decision_id = ? AND session_id = ? AND status = 'pending'
            """,
            (new_status, now, decision_id, session_id),
        )
        return cur.rowcount == 1


def update_decision_status(
    session_id: str,
    decision_id: str,
    new_status: str,
    *,
    db_path: Optional[Path] = None,
) -> None:
    """Update a decision's post-resolution status (e.g. executed or failed)."""
    with _connect(db_path) as conn:
        conn.execute(
            """
            UPDATE pending_decisions
            SET status = ?
            WHERE decision_id = ? AND session_id = ?
            """,
            (new_status, decision_id, session_id),
        )


def save_detection(
    session_id: str,
    finding: dict[str, Any],
    *,
    db_path: Optional[Path] = None,
) -> None:
    """Persist a detected dark pattern finding (deduplicated per session/selector/URL)."""
    init_db(db_path)
    now = str(finding.get("detected_at") or _utc_now_iso())
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO detections (
                session_id, pattern_type, severity, selector, element_kind,
                element_text, explanation, matched_phrase, page_url, detected_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                str(finding.get("pattern_type", "")),
                str(finding.get("severity", "medium")),
                str(finding.get("selector", "")),
                str(finding.get("element_kind", "")),
                str(finding.get("element_text", "")),
                str(finding.get("explanation", "")),
                str(finding.get("matched_phrase", "")),
                str(finding.get("page_url", "")),
                now,
            ),
        )


def get_session_detections(
    session_id: str,
    *,
    db_path: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Return all recorded dark pattern detections for a session."""
    init_db(db_path)
    with _connect(db_path) as conn:
        rows = conn.execute(
            """
            SELECT pattern_type, severity, selector, element_kind, element_text,
                   explanation, matched_phrase, page_url, detected_at
            FROM detections
            WHERE session_id = ?
            ORDER BY id ASC
            """,
            (session_id,),
        ).fetchall()
    return [dict(row) for row in rows]


_DEFAULT_MOCK_SITE_STATES: dict[str, Any] = {
    "streamly": {"status": "Active", "cancelledAt": None, "confirmationId": None},
    "cookienest": None,
    "flyclaim": None,
}


def get_mock_site_state(
    site: str,
    *,
    db_path: Optional[Path] = None,
) -> Any:
    """Return persisted mock-site state or the site's initial default state."""
    if site not in _DEFAULT_MOCK_SITE_STATES:
        raise ValueError(f"Unsupported mock site '{site}'.")
    init_db(db_path)
    with _connect(db_path) as conn:
        row = conn.execute(
            "SELECT state_json FROM mock_site_state WHERE site = ?",
            (site,),
        ).fetchone()
    if row is None:
        default_val = _DEFAULT_MOCK_SITE_STATES[site]
        return dict(default_val) if isinstance(default_val, dict) else default_val
    return json.loads(row["state_json"])


def set_mock_site_state(
    site: str,
    state_data: Any,
    *,
    db_path: Optional[Path] = None,
) -> Any:
    """Persist mock-site state so automation and independent browsers stay in sync."""
    if site not in _DEFAULT_MOCK_SITE_STATES:
        raise ValueError(f"Unsupported mock site '{site}'.")
    init_db(db_path)
    now = _utc_now_iso()
    payload = json.dumps(state_data)
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO mock_site_state (site, state_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(site) DO UPDATE SET
                state_json = excluded.state_json,
                updated_at = excluded.updated_at
            """,
            (site, payload, now),
        )
    return state_data


def reset_mock_site_state(
    site: str,
    *,
    db_path: Optional[Path] = None,
) -> Any:
    """Reset a mock site's persisted state back to its initial demo state."""
    if site not in _DEFAULT_MOCK_SITE_STATES:
        raise ValueError(f"Unsupported mock site '{site}'.")
    init_db(db_path)
    with _connect(db_path) as conn:
        conn.execute("DELETE FROM mock_site_state WHERE site = ?", (site,))
    default_val = _DEFAULT_MOCK_SITE_STATES[site]
    return dict(default_val) if isinstance(default_val, dict) else default_val
