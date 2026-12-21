# VETO – The Agent That Fights Dark Patterns

> **Your call. Every time.**

VETO automates workflows on manipulative websites while enforcing user-defined safety boundaries:

```
Mandate -> Detector -> Navigator -> Advocate -> Executor (ALLOW-only) -> Verifier -> Recorder (SHA-256 chain)
```

## Structure

- `backend/mandate.py`, `navigator.py`, `advocate.py`, `llm_navigator.py` — Safety rules, mandate, and proposal engine.
- `backend/detector.py`, `executor.py` — DOM scanner, dark-pattern detector, and async Playwright ALLOW-only executor.
- `backend/db.py`, `recorder.py`, `verifier.py`, `main.py` — SQLite persistence, SHA-256 hash chain, live outcome verifier, and FastAPI server.
- `sites/streamly/`, `sites/cookienest/` — Local mock target websites.
- `frontend/` — React + Vite + Tailwind CSS dashboard.
- `tests/` — Unit and live Chromium integration tests.

## Setup

```bash
# Backend
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r backend/requirements.txt
playwright install chromium

# Frontend
cd frontend
npm install
cd ..

# Optional configuration
copy .env.example .env          # Linux/macOS: cp .env.example .env
```

If Playwright's bundled Chromium fails to launch on Windows, VETO automatically falls back to installed Chrome or Edge (override via `VETO_BROWSER_CHANNEL=chrome` or `msedge`).

## Run

Start the backend API (port 8000):

```bash
.venv\Scripts\python -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Start the frontend dashboard (port 5173):

```bash
cd frontend
npm run dev
```

For HTTPS deployment, terminate TLS at a reverse proxy (Caddy/Nginx) forwarding to `uvicorn` and set `VETO_CORS_ORIGINS` to your HTTPS frontend origin.

## Demo Workflows

1. **Streamly Subscription Cancellation** — Navigates account settings, detects and blocks retention offers, fake countdown urgency, and account deletion, pauses for explicit approval on final cancellation, and verifies `Cancelled` state in DOM and `localStorage`.
2. **CookieNest Optional Tracking Rejection** — Blocks `Accept all cookies`, detects pre-selected optional tracking checkboxes, unchecks analytics/marketing/personalisation, pauses for explicit approval on `Save preferences`, and verifies `rejected_optional` consent state in DOM and `localStorage`. Also supports direct rejection mode.

## Tests

```bash
.venv\Scripts\python -m pytest tests/ -v
```

Build check for the dashboard:

```bash
cd frontend
npm run build
```

## Security Controls

- Pydantic input validation and strict `Literal` workflow allow-listing.
- Cryptographically random session IDs and SHA-256-hashed `X-Session-Token` headers.
- Cross-session approval prevention (`decision_id` scoped strictly to `session_id`).
- Parameterized SQLite queries, restricted CORS origins, and per-IP rate limiting.
- Safe path-checked evidence exports (`exports/`) and screenshots (`evidence/`).
- Browser routing restricted strictly to the local mock-site server.
