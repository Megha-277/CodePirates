# VETO – The Agent That Fights Dark Patterns

> **Your call. Every time.**

VETO automates workflows on manipulative websites while enforcing user-defined safety boundaries:

```
Mandate -> Detector -> Navigator -> Advocate -> Executor (ALLOW-only) -> Verifier -> Recorder (SHA-256 chain)
```

## Structure

- `backend/mandate.py`, `navigator.py`, `advocate.py`, `llm_navigator.py` — Safety rules, immutable mandate, and proposal engine (optional LLM supplement).
- `backend/detector.py`, `executor.py` — DOM scanner, dark-pattern detector, and sync/async Playwright ALLOW-only executor with candidate-registry re-validation.
- `backend/db.py`, `recorder.py`, `verifier.py`, `main.py` — SQLite persistence, atomic SHA-256 hash chain, live outcome verifier, and FastAPI server.
- `sites/streamly/`, `sites/cookienest/`, `sites/flyclaim/` — Single source of truth for local mock target websites (copied into `frontend/dist/sites` during `vite build`).
- `frontend/` — React + Vite + Tailwind CSS dashboard (`Veto Dark` and `Paper Ledger` themes, configurable mandate controls, approval gate, and screenshot lightbox).
- `tests/` — Unit and live Chromium integration tests.

## Setup

```bash
# Backend
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt
playwright install chromium

# Frontend
cd frontend
npm install
cd ..

# Optional configuration
cp .env.example .env            # Windows: copy .env.example .env
```

VETO opens a visible installed Chrome window by default, then falls back to Playwright's bundled Chromium or Edge if Chrome is unavailable. Set `VETO_HEADLESS=true` to run without a visible window, or set `VETO_BROWSER_CHANNEL=msedge` to prefer Edge. Playwright launches a separate automation window and does not attach to an already open personal Chrome session.

## Run

Start the backend API (port 8000):

```bash
.venv/bin/python -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000
# Windows: .venv\Scripts\python -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Start the frontend dashboard (port 5173):

```bash
cd frontend
npm run dev
```

For split-origin deployments (e.g. Docker backend + static frontend on Render):
- Set `VETO_CORS_ORIGINS` on the backend to include your frontend origin.
- Set `VITE_API_BASE_URL` on the frontend build to your backend URL. The dashboard automatically passes `?api=<origin>` when opening demo sites so `/mock-state/*` stays synced across origins.

## Demo Workflows

1. **Streamly Subscription Cancellation** — Navigates account settings, detects and blocks retention offers, fake countdown urgency, and account deletion, pauses for explicit approval on final cancellation, and verifies `Cancelled` state in DOM and `localStorage`.
2. **CookieNest Optional Tracking Rejection** — Blocks `Accept all cookies`, detects pre-selected optional tracking checkboxes, unchecks analytics/marketing/personalisation, pauses for explicit approval on `Save preferences`, and verifies `rejected_optional` consent state in DOM and `localStorage`. Also supports direct rejection mode.
3. **FlyClaim Compensation Enquiry** — Fills the clean multi-step flight compensation enquiry form (`fill_field` actions governed by the session mandate), advances to review, pauses for explicit approval before `Submit enquiry`, and verifies the submitted confirmation state in DOM and `localStorage`.

All three workflows support customizable per-action permissions (`Allow` / `Ask Me` / `Block`) before session start while locking mandatory safety restrictions server-side, plus live `/mock-state/{site}` synchronization and `Reset`.

## Tests

```bash
.venv/bin/python -m pytest tests/ -v
# Windows: .venv\Scripts\python -m pytest tests/ -v
```

Build check for the dashboard:

```bash
cd frontend
npm run build
```

## Security Controls

- Pydantic input validation and strict `Literal` workflow allow-listing.
- Server-enforced mandatory forbidden actions (`accept_tracking`, `accept_retention_offer`, `delete_account`, `purchase`).
- Cryptographically random session IDs and SHA-256-hashed `X-Session-Token` headers.
- Cross-session approval prevention (`decision_id` scoped strictly to `session_id`) and live-session check before committing approvals.
- Atomic SQLite `BEGIN IMMEDIATE` hash-chain appends and parameterized queries.
- Restricted CORS origins, per-IP rate limiting with stale-bucket pruning, and bounded `Content-Length` handling on `/mock-state/*`.
- Safe path-checked evidence exports (`exports/`) and screenshots (`evidence/`).
- Browser routing restricted strictly to the local mock-site server.
