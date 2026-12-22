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

VETO opens visible installed Chrome by default, then falls back to bundled Chromium or Edge. Set `VETO_HEADLESS=true` for headless mode or `VETO_BROWSER_CHANNEL=msedge` to prefer Edge.

To let VETO use a Chrome session you started, launch Chrome with remote debugging enabled and set `VETO_BROWSER_CDP_ENDPOINT=http://127.0.0.1:9222`. For example, on Linux:

```bash
google-chrome --remote-debugging-port=9222 --user-data-dir="$HOME/.config/google-chrome-veto"
```

Sign in to that dedicated profile if the task needs an authenticated session, then restart the VETO backend. VETO opens and closes its own tab in connected Chrome; it does not close Chrome. Chrome requires a non-default user data directory for remote debugging, so this uses a dedicated profile rather than your ordinary Chrome profile.

To share Streamly state between VETO and the deployed static page, set `window.VETO_API_BASE_URL` in `sites/streamly/config.js` and the deployed copy `frontend/public/sites/streamly/config.js` to the public origin of the VETO backend (for example, `https://your-veto-api.onrender.com`, with no trailing slash). Then set `VETO_API_BASE_URL` to the same origin in the **backend** environment. Set `VETO_STREAMLY_URL=https://codepirates-frontend.onrender.com/sites/streamly/index.html` in the backend environment so VETO acts on the deployed page. The Streamly page and VETO will then read/write the same SQLite-backed `/mock-state/streamly` API. If you override `VETO_CORS_ORIGINS`, include `https://codepirates-frontend.onrender.com`. Store the SQLite database on a persistent backend disk if state must survive backend restarts. Leave `VETO_STREAMLY_URL` and the page API base unset to use the bundled local mock site.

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
