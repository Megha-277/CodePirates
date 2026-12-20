"""
db.py — VETO Member 3

SQLite persistence layer.

THIS FILE IS A STUB owned by Member 3.

Contract
--------
init_db()
    Create all required tables if they do not already exist.

save_session(mandate: Mandate) -> str
    Persist a new session and return its session_id (UUID).

save_event(session_id: str, event: dict) -> None
    Append one pipeline event to the events table.

get_session_events(session_id: str) -> list[dict]
    Return all events for a session in chronological order.

Member 3 replaces the NotImplementedError bodies with the real SQLite logic.
"""

from __future__ import annotations

from mandate import Mandate


def init_db() -> None:
    """Create database tables if they do not exist."""
    raise NotImplementedError("db.py is owned by Member 3.")


def save_session(mandate: Mandate) -> str:
    """
    Persist a new session record.

    Returns
    -------
    str : A UUID identifying the session.
    """
    raise NotImplementedError("db.py is owned by Member 3.")


def save_event(session_id: str, event: dict) -> None:
    """Append one event to the events table for the given session."""
    raise NotImplementedError("db.py is owned by Member 3.")


def get_session_events(session_id: str) -> list[dict]:
    """Return all events for a session, ordered by timestamp ascending."""
    raise NotImplementedError("db.py is owned by Member 3.")
