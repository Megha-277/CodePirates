import React, { useEffect, useState } from 'react';
import {
  approveDecision,
  createSession,
  denyDecision,
  downloadEvidence,
  fetchWorkflows,
  getMockSiteState,
  resetMockSiteState,
  runSession,
  verifyChain,
} from './api';
import ActivityLog from './components/ActivityLog';
import ApprovalCard from './components/ApprovalCard';
import EvidencePanel from './components/EvidencePanel';
import MandateCard from './components/MandateCard';

const THEME_STORAGE_KEY = 'veto_dashboard_theme';

function readInitialTheme() {
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
    return saved === 'paper-ledger' ? 'paper-ledger' : 'veto-dark';
  } catch {
    return 'veto-dark';
  }
}

function statusBadgeClass(status) {
  switch (status) {
    case 'verified':
      return 'border-limeaccent text-accentink bg-limeaccent font-semibold';
    case 'awaiting_approval':
      return 'border-amberwarn text-amberwarn bg-amberwarn/10';
    case 'denied':
    case 'verification_failed':
    case 'error':
    case 'halted':
      return 'border-crimsonblock text-crimsonblock bg-crimsonblock/10';
    case 'running':
      return 'border-limeaccent/60 text-limeaccent bg-limeaccent/10';
    default:
      return 'border-slateborder text-neutraltext bg-graphite';
  }
}

function cloneMandate(m) {
  if (!m) return null;
  return {
    goal: m.goal || '',
    allowed_actions: Array.isArray(m.allowed_actions) ? [...m.allowed_actions] : [],
    forbidden_actions: Array.isArray(m.forbidden_actions) ? [...m.forbidden_actions] : [],
    approval_required_actions: Array.isArray(m.approval_required_actions)
      ? [...m.approval_required_actions]
      : [],
    data_sharing_restrictions: m.data_sharing_restrictions
      ? { ...m.data_sharing_restrictions }
      : {},
  };
}

function statusLabelText(status) {
  switch (status) {
    case 'verified':
      return 'Verified';
    case 'awaiting_approval':
      return 'Needs Approval';
    case 'denied':
      return 'Denied by User';
    case 'verification_failed':
      return 'Verification Failed';
    case 'halted':
      return 'Stopped';
    case 'running':
      return 'Running';
    case 'error':
      return 'Error';
    default:
      return 'Ready';
  }
}

export default function App() {
  const [theme, setTheme] = useState(readInitialTheme);
  const [activeView, setActiveView] = useState('dashboard');

  const [workflows, setWorkflows] = useState([]);
  const [selectedSite, setSelectedSite] = useState('streamly');
  const [selectedMode, setSelectedMode] = useState('granular');
  const [draftMandate, setDraftMandate] = useState(null);
  const [taskInputs, setTaskInputs] = useState({});
  const [mockStates, setMockStates] = useState({});

  const [sessionId, setSessionId] = useState('');
  const [sessionToken, setSessionToken] = useState('');
  const [sessionData, setSessionData] = useState(null);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // ignore storage errors in restricted contexts
    }
  }, [theme]);

  async function refreshAllMockStates(siteList) {
    const knownMockSites =
      workflows.length > 0
        ? workflows.filter((w) => !w.is_real_site).map((w) => w.site)
        : ['streamly', 'cookienest', 'flyclaim'];
    const mockSites = (siteList || knownMockSites)
      .filter((s) => Boolean(s) && knownMockSites.includes(s));
    if (mockSites.length === 0) return;
    try {
      const entries = await Promise.all(
        mockSites.map(async (site) => {
          try {
            const res = await getMockSiteState(site);
            return [site, res.state];
          } catch {
            return [site, undefined];
          }
        })
      );
      setMockStates((prev) => {
        const next = { ...prev };
        for (const [site, st] of entries) {
          if (st !== undefined) next[site] = st;
        }
        return next;
      });
    } catch {
      // ignore non-fatal mock state poll errors
    }
  }

  useEffect(() => {
    let mounted = true;
    fetchWorkflows()
      .then((data) => {
        if (!mounted) return;
        const list = Array.isArray(data?.workflows) ? data.workflows : [];
        setWorkflows(list);
        const initial = list.find((w) => w.site === selectedSite) || list[0];
        if (initial?.default_mandate) {
          setDraftMandate(cloneMandate(initial.default_mandate));
        }
        setTaskInputs(initial?.default_inputs ? { ...initial.default_inputs } : {});
        refreshAllMockStates(
          list.filter((w) => !w.is_real_site).map((w) => w.site)
        );
      })
      .catch((err) => {
        if (!mounted) return;
        setError(`Could not reach VETO backend: ${err.message}`);
      });
    return () => {
      mounted = false;
    };
  }, []);

  useEffect(() => {
    const syncSites = () => {
      if (document.visibilityState !== 'visible') return;
      const mockList = workflows.filter((w) => !w.is_real_site).map((w) => w.site);
      if (mockList.length > 0) {
        refreshAllMockStates(mockList);
      }
    };
    window.addEventListener('focus', syncSites);
    document.addEventListener('visibilitychange', syncSites);
    return () => {
      window.removeEventListener('focus', syncSites);
      document.removeEventListener('visibilitychange', syncSites);
    };
  }, [workflows]);

  function handleSelectSite(site) {
    setSelectedSite(site);
    const wf = workflows.find((w) => w.site === site);
    if (wf?.default_mandate) {
      setDraftMandate(cloneMandate(wf.default_mandate));
    }
    setTaskInputs(wf?.default_inputs ? { ...wf.default_inputs } : {});
  }

  function handleResetMandateDefaults() {
    const wf = workflows.find((w) => w.site === selectedSite);
    if (wf?.default_mandate) {
      setDraftMandate(cloneMandate(wf.default_mandate));
    }
  }

  async function handleResetMockSite(site) {
    setError('');
    try {
      const res = await resetMockSiteState(site);
      setMockStates((prev) => ({ ...prev, [site]: res.state }));
      await refreshAllMockStates([site]);
      // If the current session was running on this site, clear it so the
      // dashboard shows a clean slate and old evidence doesn't mislead.
      if (session?.site === site) {
        handleResetSession();
      }
    } catch (err) {
      setError(`Could not reset ${site} demo state: ${err.message}`);
    }
  }

  async function handleStartSession() {
    setError('');
    setBusy(true);
    try {
      const wf = workflows.find((w) => w.site === selectedSite);
      const mandateToSend = draftMandate || wf?.default_mandate || undefined;
      const hasTaskInputs = Object.keys(taskInputs || {}).length > 0;
      const created = await createSession({
        site: selectedSite,
        mode: selectedSite === 'cookienest' ? selectedMode : undefined,
        mandate: mandateToSend,
        task_inputs: hasTaskInputs ? taskInputs : undefined,
      });
      setSessionId(created.session_id);
      setSessionToken(created.session_token);
      setSessionData(created);

      const progressed = await runSession(created.session_id, created.session_token);
      setSessionData(progressed);
      setActiveView('session');
      refreshAllMockStates([selectedSite]);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleApprove(decisionId) {
    if (!sessionId || !sessionToken) return;
    setError('');
    setBusy(true);
    try {
      const updated = await approveDecision(sessionId, sessionToken, decisionId);
      setSessionData(updated);
      refreshAllMockStates([updated?.session?.site || selectedSite]);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleDeny(decisionId, reason) {
    if (!sessionId || !sessionToken) return;
    setError('');
    setBusy(true);
    try {
      const updated = await denyDecision(sessionId, sessionToken, decisionId, reason);
      setSessionData(updated);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleVerifyChain() {
    if (!sessionId || !sessionToken) return;
    setError('');
    setBusy(true);
    try {
      const result = await verifyChain(sessionId, sessionToken);
      setSessionData((prev) => (prev ? { ...prev, chain_integrity: result } : prev));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  async function handleExportEvidence() {
    if (!sessionId || !sessionToken) return;
    setError('');
    try {
      await downloadEvidence(sessionId, sessionToken);
    } catch (err) {
      setError(err.message);
    }
  }

  function handleResetSession() {
    setSessionId('');
    setSessionToken('');
    setSessionData(null);
    setActiveView('dashboard');
    setError('');
    const wf = workflows.find((w) => w.site === selectedSite);
    if (wf?.default_mandate) {
      setDraftMandate(cloneMandate(wf.default_mandate));
    }
    setTaskInputs(wf?.default_inputs ? { ...wf.default_inputs } : {});
    if (selectedSite === 'cookienest') {
      setSelectedMode('granular');
    }
    const mockList = workflows.filter((w) => !w.is_real_site).map((w) => w.site);
    if (mockList.length > 0) {
      refreshAllMockStates(mockList);
    }
  }

  function handleBackToDashboard() {
    setActiveView('dashboard');
  }

  function handleResumeSession() {
    if (!sessionData?.session) return;
    setActiveView('session');
  }

  const session = sessionData?.session || null;
  const hasSession = Boolean(session);
  const showSessionView = hasSession && activeView === 'session';
  const workflowStatus = session?.status || 'idle';
  const browserStatus = session?.browser_status || 'idle';
  const chainValid = sessionData?.chain_integrity?.valid;

  return (
    <div className="min-h-screen bg-obsidian text-warmwhite flex flex-col">
      {/* Masthead */}
      <header className="veto-masthead">
        <div className="max-w-[1440px] mx-auto px-5 sm:px-6 py-3.5 flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
          <div className="flex items-center gap-3.5 min-w-0">
            <span className="veto-brand-mark" aria-hidden="true">V</span>
            <div className="flex flex-col sm:flex-row sm:items-center sm:gap-3 min-w-0">
              <h1 className="text-[19px] font-bold tracking-[0.26em] text-warmwhite shrink-0 leading-none">
                VETO
              </h1>
              <span className="h-3.5 w-px bg-slateborder hidden sm:block" aria-hidden="true" />
              <span className="font-mono text-[11px] font-medium text-limeaccent tracking-[0.04em] mt-0.5 sm:mt-0">
                Your call. Every time.
              </span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-x-3.5 gap-y-2 font-mono text-[11px]">
            <div className="flex items-center gap-2">
              <span className="text-mutedtext uppercase">Workflow</span>
              <span className="text-warmwhite font-medium uppercase">
                {session?.site || selectedSite}
              </span>
            </div>
            <div className="h-3.5 w-px bg-slateborder" aria-hidden="true" />
            <div className="flex items-center gap-2">
              <span className="text-mutedtext uppercase">Browser</span>
              <span className="text-warmwhite font-medium uppercase">{browserStatus}</span>
            </div>
            <div className="h-3.5 w-px bg-slateborder" aria-hidden="true" />
            <span className={`veto-tag ${statusBadgeClass(workflowStatus)}`}>
              {statusLabelText(workflowStatus)}
            </span>
            <div className="h-3.5 w-px bg-slateborder hidden sm:block" aria-hidden="true" />

            {/* Compact Two-Theme Switcher */}
            <div
              className="veto-theme-switcher"
              role="group"
              aria-label="Dashboard theme"
            >
              <button
                type="button"
                aria-pressed={theme === 'veto-dark'}
                onClick={() => setTheme('veto-dark')}
                className={`veto-theme-btn ${
                  theme === 'veto-dark' ? 'veto-theme-btn-active' : ''
                }`}
              >
                Veto Dark
              </button>
              <button
                type="button"
                aria-pressed={theme === 'paper-ledger'}
                onClick={() => setTheme('paper-ledger')}
                className={`veto-theme-btn ${
                  theme === 'paper-ledger' ? 'veto-theme-btn-active' : ''
                }`}
              >
                Paper Ledger
              </button>
            </div>
          </div>
        </div>

        {/* Plain-language orientation + Session telemetry sub-bar */}
        <div className="border-t border-slateborder bg-obsidian/95">
          <div className="max-w-[1440px] mx-auto px-5 sm:px-6 py-2.5 flex flex-wrap items-center justify-between gap-x-6 gap-y-2 text-[11px] text-neutraltext">
            <span className="leading-snug">
              VETO acts on websites within your rules — automatically blocking dark patterns and pausing for your approval before consequential actions.
            </span>
            <div className="flex flex-wrap items-center gap-4 font-mono text-[10px] text-mutedtext">
              <span className="select-text">
                SESSION:{' '}
                <strong className="text-neutraltext font-medium">
                  {sessionId || 'Not started'}
                </strong>
              </span>
              <div className="h-3 w-px bg-slateborder" aria-hidden="true" />
              <span className="inline-flex items-center gap-1.5">
                AUDIT CHAIN:
                <span
                  className={`veto-tag ${
                    chainValid === true
                      ? 'border-limeaccent/60 text-limeaccent bg-limeaccent/10'
                      : chainValid === false
                        ? 'border-crimsonblock/70 text-crimsonblock bg-crimsonblock/10'
                        : 'border-slateborder text-mutedtext bg-graphite'
                  }`}
                >
                  {chainValid === true ? 'INTACT' : chainValid === false ? 'TAMPERED' : 'IDLE'}
                </span>
              </span>
            </div>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 max-w-[1440px] w-full mx-auto px-5 sm:px-6 pt-7 pb-14 flex flex-col gap-6">
        {/* Session Back Navigation Bar (shown in active session view) */}
        {showSessionView && (
          <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-slateborder">
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                onClick={handleBackToDashboard}
                className="veto-back-nav"
                aria-label="Back to Dashboard"
              >
                <span aria-hidden="true">←</span>
                <span>Back to Dashboard</span>
              </button>
              <span className="font-mono text-[11px] text-mutedtext">
                Active session preserved — returning to dashboard keeps your history and evidence intact.
              </span>
            </div>
            <span className="veto-tag border-slateborder text-neutraltext bg-graphite">
              Session View
            </span>
          </div>
        )}

        {/* Preserved Session Banner (shown on dashboard when a session exists in memory) */}
        {hasSession && !showSessionView && (
          <div
            role="region"
            aria-label="Preserved session"
            className="border border-limeaccent/40 bg-charcoal px-4 py-3 flex flex-wrap items-center justify-between gap-3"
          >
            <div className="flex flex-wrap items-center gap-3 min-w-0">
              <span className={`veto-tag ${statusBadgeClass(workflowStatus)}`}>
                {statusLabelText(workflowStatus)}
              </span>
              <span className="font-mono text-xs text-warmwhite truncate">
                Session <span className="text-limeaccent">{sessionId}</span> ({session?.site}) is preserved with{' '}
                {(sessionData?.events || []).length}{' '}
                {(sessionData?.events || []).length === 1 ? 'event' : 'events'}.
              </span>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={handleResumeSession}
                className="veto-btn-primary text-[11px] py-1.5 px-3"
              >
                <span>Resume Session</span>
                <span aria-hidden="true">→</span>
              </button>
              <button
                type="button"
                onClick={handleResetSession}
                disabled={busy}
                className="veto-btn-secondary text-[10px] py-1.5 px-2.5"
              >
                New Session
              </button>
            </div>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="border border-crimsonblock bg-crimsonblock/10 px-4 py-3 font-mono text-xs text-crimsonblock flex items-center justify-between gap-3"
          >
            <span>{error}</span>
            <button
              type="button"
              onClick={() => setError('')}
              className="veto-btn-secondary border-crimsonblock/50 text-crimsonblock py-1 px-2 text-[10px] shrink-0"
            >
              Dismiss
            </button>
          </div>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* Left Column: Mandate, Approval, Activity */}
          <div className="lg:col-span-7 flex flex-col gap-6 min-w-0">
            <MandateCard
              workflows={workflows}
              selectedSite={selectedSite}
              onSelectSite={handleSelectSite}
              selectedMode={selectedMode}
              onSelectMode={setSelectedMode}
              draftMandate={draftMandate}
              onChangeMandate={setDraftMandate}
              onResetMandateDefaults={handleResetMandateDefaults}
              mockStates={mockStates}
              onResetMockSite={handleResetMockSite}
              sessionData={sessionData}
              showSessionView={showSessionView}
              busy={busy}
              onStartSession={handleStartSession}
              onResetSession={handleResetSession}
            />

            {!showSessionView && workflows.find((w) => w.site === selectedSite)?.is_real_site && (
              <div className="rounded-xl border border-slateborder bg-graphite p-4">
                <label className="block text-xs uppercase tracking-wider text-neutraltext mb-2">
                  Live Website Search Query
                </label>
                <input
                  type="text"
                  value={taskInputs.search_query || ''}
                  onChange={(e) =>
                    setTaskInputs((prev) => ({ ...prev, search_query: e.target.value }))
                  }
                  placeholder="Playwright (software)"
                  className="w-full rounded-lg border border-slateborder bg-obsidian px-3 py-2 text-sm text-ivory focus:outline-none focus:border-limeaccent"
                />
              </div>
            )}

            <ApprovalCard
              pending={sessionData?.pending_approval || null}
              busy={busy}
              onApprove={handleApprove}
              onDeny={handleDeny}
            />

            <ActivityLog events={sessionData?.events || []} />
          </div>

          {/* Right Column: Verification, Hash Chain, Dark Patterns, Screenshots */}
          <div className="lg:col-span-5 flex flex-col gap-6 min-w-0">
            <EvidencePanel
              sessionId={sessionId}
              sessionToken={sessionToken}
              sessionStatus={workflowStatus}
              events={sessionData?.events || []}
              detections={sessionData?.detections || []}
              verification={sessionData?.verification || null}
              chainIntegrity={sessionData?.chain_integrity || null}
              screenshots={sessionData?.screenshots || []}
              onVerifyChain={handleVerifyChain}
              onExportEvidence={handleExportEvidence}
              busy={busy}
            />
          </div>
        </div>
      </main>

      <footer className="border-t border-slateborder bg-charcoal py-3.5 px-5 mt-auto">
        <div className="max-w-[1440px] mx-auto flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] text-mutedtext">
          <span>VETO — Deterministic safety enforcement for untrusted web interfaces.</span>
          <span>Live backend data only. No simulated verdicts.</span>
        </div>
      </footer>
    </div>
  );
}
