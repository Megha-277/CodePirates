import React, { useEffect, useState } from 'react';
import {
  approveDecision,
  createSession,
  denyDecision,
  downloadEvidence,
  fetchWorkflows,
  runSession,
  verifyChain,
} from './api';
import ActivityLog from './components/ActivityLog';
import ApprovalCard from './components/ApprovalCard';
import EvidencePanel from './components/EvidencePanel';
import MandateCard from './components/MandateCard';

function statusBadgeClass(status) {
  switch (status) {
    case 'verified':
      return 'border-limeaccent text-obsidian bg-limeaccent font-semibold';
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

export default function App() {
  const [workflows, setWorkflows] = useState([]);
  const [selectedSite, setSelectedSite] = useState('streamly');
  const [selectedMode, setSelectedMode] = useState('granular');

  const [sessionId, setSessionId] = useState('');
  const [sessionToken, setSessionToken] = useState('');
  const [sessionData, setSessionData] = useState(null);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let mounted = true;
    fetchWorkflows()
      .then((data) => {
        if (!mounted) return;
        const list = Array.isArray(data?.workflows) ? data.workflows : [];
        setWorkflows(list);
      })
      .catch((err) => {
        if (!mounted) return;
        setError(`Could not reach VETO backend: ${err.message}`);
      });
    return () => {
      mounted = false;
    };
  }, []);

  async function handleStartSession() {
    setError('');
    setBusy(true);
    try {
      const wf = workflows.find((w) => w.site === selectedSite);
      const created = await createSession({
        site: selectedSite,
        mode: selectedSite === 'cookienest' ? selectedMode : 'granular',
        mandate: wf?.default_mandate || undefined,
      });
      setSessionId(created.session_id);
      setSessionToken(created.session_token);
      setSessionData(created);

      const progressed = await runSession(created.session_id, created.session_token);
      setSessionData(progressed);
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
    setError('');
  }

  const session = sessionData?.session || null;
  const workflowStatus = session?.status || 'idle';
  const browserStatus = session?.browser_status || 'idle';
  const chainValid = sessionData?.chain_integrity?.valid;

  return (
    <div className="min-h-screen bg-obsidian text-warmwhite flex flex-col">
      {/* Masthead */}
      <header className="border-b border-slateborder bg-charcoal">
        <div className="max-w-[1440px] mx-auto px-5 py-4 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-baseline gap-4">
            <h1 className="text-xl font-bold tracking-[0.22em] text-warmwhite">
              VETO
            </h1>
            <span className="font-mono text-xs text-limeaccent tracking-wide">
              Your call. Every time.
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-4 font-mono text-[11px]">
            <div className="flex items-center gap-2">
              <span className="text-mutedtext uppercase">Workflow</span>
              <span className="text-warmwhite uppercase">{session?.site || selectedSite}</span>
            </div>
            <div className="h-3 w-px bg-slateborder" aria-hidden="true" />
            <div className="flex items-center gap-2">
              <span className="text-mutedtext uppercase">Browser</span>
              <span className="text-warmwhite uppercase">{browserStatus}</span>
            </div>
            <div className="h-3 w-px bg-slateborder" aria-hidden="true" />
            <span className={`veto-tag ${statusBadgeClass(workflowStatus)}`}>
              {workflowStatus}
            </span>
          </div>
        </div>

        {/* Session telemetry bar */}
        <div className="border-t border-slateborder bg-obsidian">
          <div className="max-w-[1440px] mx-auto px-5 py-2 flex flex-wrap items-center justify-between gap-3 font-mono text-[10px] text-mutedtext">
            <div className="flex flex-wrap items-center gap-4">
              <span>
                SESSION:{' '}
                <strong className="text-neutraltext font-normal">
                  {sessionId || 'Not started'}
                </strong>
              </span>
              <span>
                CHAIN:{' '}
                <strong
                  className={
                    chainValid === true
                      ? 'text-limeaccent font-normal'
                      : chainValid === false
                        ? 'text-crimsonblock font-normal'
                        : 'text-neutraltext font-normal'
                  }
                >
                  {chainValid === true ? 'INTACT' : chainValid === false ? 'TAMPERED' : 'IDLE'}
                </strong>
              </span>
            </div>
            <div className="truncate max-w-xl">
              URL: <span className="text-neutraltext">{session?.current_url || '—'}</span>
            </div>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 max-w-[1440px] w-full mx-auto px-5 py-6 flex flex-col gap-5">
        {error && (
          <div
            role="alert"
            className="border border-crimsonblock bg-crimsonblock/10 px-4 py-3 font-mono text-xs text-crimsonblock flex items-center justify-between gap-3"
          >
            <span>{error}</span>
            <button
              type="button"
              onClick={() => setError('')}
              className="uppercase tracking-wider underline text-[10px]"
            >
              Dismiss
            </button>
          </div>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* Left Column: Mandate, Approval, Activity */}
          <div className="lg:col-span-7 flex flex-col gap-5">
            <MandateCard
              workflows={workflows}
              selectedSite={selectedSite}
              onSelectSite={setSelectedSite}
              selectedMode={selectedMode}
              onSelectMode={setSelectedMode}
              sessionData={sessionData}
              busy={busy}
              onStartSession={handleStartSession}
              onResetSession={handleResetSession}
            />

            <ApprovalCard
              pending={sessionData?.pending_approval || null}
              busy={busy}
              onApprove={handleApprove}
              onDeny={handleDeny}
            />

            <ActivityLog events={sessionData?.events || []} />
          </div>

          {/* Right Column: Verification, Hash Chain, Dark Patterns, Screenshots */}
          <div className="lg:col-span-5 flex flex-col gap-5">
            <EvidencePanel
              sessionId={sessionId}
              sessionToken={sessionToken}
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

      <footer className="border-t border-slateborder bg-charcoal py-3 px-5">
        <div className="max-w-[1440px] mx-auto flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] text-mutedtext">
          <span>VETO — Deterministic safety enforcement for untrusted web interfaces.</span>
          <span>Live backend data only. No simulated verdicts.</span>
        </div>
      </footer>
    </div>
  );
}
