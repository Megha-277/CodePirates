const DEFAULT_PROD_API_BASE = 'https://codepirates.onrender.com';
const DEFAULT_PROD_FRONTEND_URL = 'https://codepirates-frontend.onrender.com';

const API_BASE = (
  import.meta.env.VITE_API_BASE_URL ||
  (import.meta.env.PROD ? DEFAULT_PROD_API_BASE : '')
).replace(/\/$/, '');

const FRONTEND_BASE = (
  import.meta.env.VITE_FRONTEND_URL ||
  (import.meta.env.PROD ? DEFAULT_PROD_FRONTEND_URL : '')
).replace(/\/$/, '');

async function request(path, { method = 'GET', body, token } = {}) {
  const headers = {};
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
  }
  if (token) {
    headers['X-Session-Token'] = token;
  }

  const res = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
    cache: method === 'GET' ? 'no-store' : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const errData = await res.json();
      if (errData && errData.detail) {
        detail = typeof errData.detail === 'string' ? errData.detail : JSON.stringify(errData.detail);
      }
    } catch {
      // keep fallback detail
    }
    const err = new Error(detail);
    err.status = res.status;
    throw err;
  }

  return res.json();
}

export function getMockSiteUrl(site) {
  const base = FRONTEND_BASE || API_BASE;
  return `${base}/sites/${encodeURIComponent(site)}/index.html`;
}

export function fetchWorkflows() {
  return request('/workflows');
}

export function getMockSiteState(site) {
  return request(`/mock-state/${encodeURIComponent(site)}`);
}

export function resetMockSiteState(site) {
  return request(`/mock-state/${encodeURIComponent(site)}/reset`, {
    method: 'POST',
  });
}

export function createSession({ site, mode, mandate }) {
  return request('/session', {
    method: 'POST',
    body: { site, mode, mandate },
  });
}

export function runSession(sessionId, token) {
  return request(`/session/${encodeURIComponent(sessionId)}/run`, {
    method: 'POST',
    token,
  });
}

export function getSession(sessionId, token) {
  return request(`/session/${encodeURIComponent(sessionId)}`, {
    method: 'GET',
    token,
  });
}

export function approveDecision(sessionId, token, decisionId) {
  return request(`/session/${encodeURIComponent(sessionId)}/approve`, {
    method: 'POST',
    token,
    body: { decision_id: decisionId },
  });
}

export function denyDecision(sessionId, token, decisionId, reason) {
  return request(`/session/${encodeURIComponent(sessionId)}/deny`, {
    method: 'POST',
    token,
    body: { decision_id: decisionId, reason: reason || undefined },
  });
}

export function verifyChain(sessionId, token) {
  return request(`/session/${encodeURIComponent(sessionId)}/verify-chain`, {
    method: 'GET',
    token,
  });
}

export async function downloadEvidence(sessionId, token) {
  const res = await fetch(
    `${API_BASE}/session/${encodeURIComponent(sessionId)}/evidence?download=true`,
    {
      method: 'GET',
      headers: { 'X-Session-Token': token },
    }
  );
  if (!res.ok) {
    throw new Error(`Evidence export failed (${res.status})`);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `veto-evidence-${sessionId}.json`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export async function fetchScreenshotBlobUrl(sessionId, token, filename) {
  const res = await fetch(
    `${API_BASE}/session/${encodeURIComponent(sessionId)}/screenshots/${encodeURIComponent(filename)}`,
    {
      method: 'GET',
      headers: { 'X-Session-Token': token },
    }
  );
  if (!res.ok) {
    return null;
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}
