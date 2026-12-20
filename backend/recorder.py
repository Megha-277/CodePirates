"""
recorder.py — VETO Member 3

Stores pipeline events, screenshots and a SHA-256 hash chain so every
action taken by the agent is tamper-evident.

THIS FILE IS A STUB owned by Member 3.

Contract
--------
record_event(event: dict) -> str
    Appends an event to the evidence log and returns the SHA-256 hash of
    the new entry (chained against the previous entry's hash).

export_evidence(session_id: str) -> str
    Writes a JSON evidence file to the exports/ directory and returns
    the file path.

Member 3 replaces the NotImplementedError bodies with the real logic.
"""

from __future__ import annotations


def record_event(event: dict) -> str:
    """
    Append a pipeline event to the tamper-evident evidence log.

    Parameters
    ----------
    event : A dict containing at minimum:
            - timestamp (ISO-8601 string)
            - session_id (str)
            - action_kind (str)
            - verdict (str)
            - details (dict)

    Returns
    -------
    str : SHA-256 hash of the newly recorded entry.
    """
    # Member 3 implements the hash-chain recording logic here.
    raise NotImplementedError("recorder.py is owned by Member 3.")


def export_evidence(session_id: str) -> str:
    """
    Write all events for the session to exports/<session_id>.json.

    Returns
    -------
    str : Absolute path to the exported file.
    """
    # Member 3 implements the export logic here.
    raise NotImplementedError("recorder.py is owned by Member 3.")
