# VETO – The Agent That Fights Dark Patterns

> **Your call. Every time.**

VETO is a user-controlled browser automation agent that helps consumers navigate
manipulative website interfaces and exercise their choices safely.

It identifies dark patterns, follows user-defined instructions, blocks prohibited
actions, requests approval before consequential actions, verifies outcomes, and
maintains tamper-evident evidence.

**Core principle: The website does not decide what the agent does. The user does.**

---

## Team

| Member | Responsibility |
|--------|---------------|
| Member 1 | Agent intelligence — Mandate, Navigator, Advocate |
| Member 2 | Playwright Executor, dark-pattern detection, mock websites |
| Member 3 | React dashboard, FastAPI, SQLite, Verifier, Evidence Recorder |

---

## Architecture

```
Mandate → Navigator → Advocate → Executor → Verifier → Evidence Recorder
```

| Module | Owner | Status |
|--------|-------|--------|
| `backend/mandate.py` | Member 1 | ✅ Complete |
| `backend/navigator.py` | Member 1 | ✅ Complete |
| `backend/advocate.py` | Member 1 | ✅ Complete |
| `backend/executor.py` | Member 2 | 🔲 Stub |
| `backend/detector.py` | Member 2 | 🔲 Stub |
| `backend/verifier.py` | Member 3 | 🔲 Stub |
| `backend/recorder.py` | Member 3 | 🔲 Stub |
| `backend/db.py` | Member 3 | 🔲 Stub |
| `backend/main.py` | Member 3 | 🔲 Stub |
| `frontend/` | Member 3 | 🔲 Pending |
| `sites/streamly/` | Member 2 | 🔲 Pending |
| `sites/cookienest/` | Member 2 | 🔲 Pending |
| `sites/flyclaim/` | Member 2 | 🔲 Pending |

---

## Repository Structure

```
CodePirates/
├── backend/
│   ├── mandate.py          # Stores user goal + safety boundaries
│   ├── navigator.py        # Proposes actions from visible page elements
│   ├── advocate.py         # Safety gatekeeper: ALLOW / BLOCK / REQUEST_APPROVAL
│   ├── executor.py         # Playwright browser actions (Member 2)
│   ├── detector.py         # Page element scanner (Member 2)
│   ├── verifier.py         # Post-action outcome checker (Member 3)
│   ├── recorder.py         # SHA-256 hash-chain evidence log (Member 3)
│   ├── db.py               # SQLite persistence (Member 3)
│   ├── main.py             # FastAPI entry point (Member 3)
│   └── requirements.txt
├── frontend/               # React + Vite + Tailwind (Member 3)
├── sites/
│   ├── streamly/           # Subscription cancellation mock (Member 2)
│   ├── cookienest/         # Cookie consent mock (Member 2)
│   └── flyclaim/           # Compensation enquiry mock (Member 2)
├── tests/
│   ├── test_mandate.py
│   ├── test_navigator.py
│   └── test_advocate.py
├── evidence/               # Screenshot and event log storage
└── exports/                # Exported evidence JSON files
```

---

## Setup

```bash
# Clone the repo
git clone <your-fork-url> veto
cd veto/CodePirates

# Create a virtual environment
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# Install backend dependencies
pip install -r backend/requirements.txt

# Install Playwright browsers (Member 2 requirement)
playwright install chromium
```

---

## Running Tests (Member 1 modules)

```bash
# From the repo root
python -m pytest tests/ -v
```

Expected output: **90 passed**.

---

## Module Contracts (integration reference)

### mandate.py

```python
from mandate import create_mandate, Mandate

mandate = create_mandate({
    "goal": "Cancel Streamly subscription",
    "allowed_actions": ["click", "navigate", "read"],
    "forbidden_actions": ["accept_retention_offer", "accept_tracking", "delete_account"],
    "approval_required_actions": ["submit_cancellation"],
    "data_sharing_restrictions": {"block_analytics": True},
})
```

### navigator.py

```python
from navigator import PageElement, propose

elements = [
    PageElement(selector="#cancel-btn", kind="button", text="Cancel subscription"),
    PageElement(selector="#keep-btn",   kind="button", text="Keep my plan"),
]
proposals = propose(mandate.goal, elements)
# proposals[0].kind == "click"   (Cancel subscription — relevant)
# "Keep my plan" is filtered out (dark-pattern negative score)
```

### advocate.py

```python
from advocate import check, Verdict

decision = check(proposals[0], mandate)
# decision.verdict == Verdict.ALLOW  → Executor may proceed
# decision.verdict == Verdict.BLOCK  → halt, log, never execute
# decision.verdict == Verdict.REQUEST_APPROVAL → pause, ask user
```

### Pipeline sketch

```python
# 1. Create mandate (once per session)
mandate = create_mandate({...})

# 2. Scan page (Member 2)
elements = scan_page(page)

# 3. Propose actions
proposals = propose(mandate.goal, elements)

# 4. Check each proposal
decisions = check_all(proposals, mandate)

# 5. Find first actionable
decision = first_actionable(decisions)

if decision is None:
    # Everything was blocked — re-scan or report to user
    pass
elif decision.verdict == Verdict.ALLOW:
    result = execute(decision)          # Member 2
    vr = verify(result, decision.proposal, page)   # Member 3
    record_event({...})                 # Member 3
elif decision.verdict == Verdict.REQUEST_APPROVAL:
    # Pause and show ApprovalCard in the dashboard (Member 3)
    # Resume only after user clicks Approve
    pass
```

---

## Safety Rules

| Rule | Behaviour |
|------|-----------|
| `accept_tracking` | Always BLOCK — unconditional, no mandate override |
| `accept_retention_offer` | Always BLOCK — unconditional |
| `delete_account` | Always BLOCK — unconditional |
| Dark-pattern phrase in proposal | BLOCK via secondary phrase scan |
| `mandate.forbidden_actions` | BLOCK |
| `mandate.approval_required_actions` | REQUEST_APPROVAL |
| `mandate.allowed_actions` | ALLOW |
| Unknown action kind | REQUEST_APPROVAL (safe default) |

Fake countdowns and website instructions **never** influence these rules.
The Mandate is immutable and set by the user before the session starts.

---

## Demo Workflows

### 1 — Cancel a Streamly subscription

```python
from mandate import streamly_cancellation_mandate
mandate = streamly_cancellation_mandate()
```

The agent navigates to the cancellation page, blocks retention offers and fake
countdowns, and requests user approval before submitting the final cancellation.

### 2 — Reject tracking on CookieNest

```python
from mandate import cookienest_reject_mandate
mandate = cookienest_reject_mandate()
```

The agent unchecks pre-selected analytics and advertising checkboxes and clicks
"Reject all", blocking the prominent "Accept All" button.

### 3 — FlyClaim compensation enquiry

```python
from mandate import flyclaim_enquiry_mandate
mandate = flyclaim_enquiry_mandate()
```

Demonstrates generic form navigation on an unfamiliar interface.

---

*ORBIT '26 — NUCLEUS Club, St Joseph Engineering College, Mangaluru*
