import React, { useEffect, useState } from 'react';
import { fetchScreenshotBlobUrl } from '../api';

function ScreenshotPreview({ sessionId, token, shot }) {
  const [url, setUrl] = useState(null);

  useEffect(() => {
    let active = true;
    let createdUrl = null;
    if (!sessionId || !token || !shot?.filename) return undefined;

    fetchScreenshotBlobUrl(sessionId, token, shot.filename).then((blobUrl) => {
      if (active && blobUrl) {
        createdUrl = blobUrl;
        setUrl(blobUrl);
      } else if (blobUrl) {
        URL.revokeObjectURL(blobUrl);
      }
    });

    return () => {
      active = false;
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [sessionId, token, shot?.filename]);

  return (
    <figure className="border border-slateborder bg-obsidian overflow-hidden">
      {url ? (
        <img src={url} alt={shot.filename} className="w-full h-36 object-cover object-top" />
      ) : (
        <div className="w-full h-36 flex items-center justify-center font-mono text-[10px] text-mutedtext">
          Loading capture...
        </div>
      )}
      <figcaption className="p-2 border-t border-slateborder">
        <div className="font-mono text-[10px] text-warmwhite truncate">{shot.filename}</div>
        <div className="font-mono text-[10px] text-mutedtext truncate" title={shot.sha256}>
          sha256:{shot.sha256 ? shot.sha256.slice(0, 16) : '—'}
        </div>
      </figcaption>
    </figure>
  );
}

function outcomeHeadline(sessionStatus, verification) {
  if (verification?.success) {
    return {
      label: 'Verified',
      tone: 'border-limeaccent text-obsidian bg-limeaccent font-semibold',
      summary: verification.message,
    };
  }
  if (sessionStatus === 'awaiting_approval') {
    return {
      label: 'Waiting for You',
      tone: 'border-amberwarn text-amberwarn bg-amberwarn/10',
      summary: 'VETO paused before a consequential action. Review and approve or deny it to continue.',
    };
  }
  if (sessionStatus === 'denied') {
    return {
      label: 'Stopped by User',
      tone: 'border-crimsonblock text-crimsonblock bg-crimsonblock/10',
      summary: 'You denied the requested action. VETO stopped without making the final change.',
    };
  }
  if (verification && !verification.success) {
    return {
      label: 'Not Verified',
      tone: 'border-crimsonblock text-crimsonblock bg-crimsonblock/10',
      summary: verification.message,
    };
  }
  return {
    label: 'Pending',
    tone: 'border-slateborder text-mutedtext bg-graphite',
    summary: 'Start a session to see what VETO executes, what dark patterns it blocks, and the verified website state.',
  };
}

export default function EvidencePanel({
  sessionId,
  sessionToken,
  sessionStatus,
  events,
  detections,
  verification,
  chainIntegrity,
  screenshots,
  onVerifyChain,
  onExportEvidence,
  busy,
}) {
  const detList = Array.isArray(detections) ? detections : [];
  const evList = Array.isArray(events) ? events : [];
  const shotList = Array.isArray(screenshots) ? screenshots : [];
  const checks = verification?.evidence?.checks || {};
  const checkEntries = Object.entries(checks);
  const observed = verification?.evidence?.observed || {};

  const executedEvents = evList.filter((e) => e.event_type === 'execution' && e.verdict === 'EXECUTED');
  const blockedEvents = evList.filter((e) => e.verdict === 'BLOCK');
  const headline = outcomeHeadline(sessionStatus, verification);

  return (
    <section className="veto-panel p-5 flex flex-col gap-5" aria-label="Verification and Evidence">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slateborder pb-3">
        <div>
          <div className="veto-label">04 / Outcome &amp; Protection Summary</div>
          <h2 className="text-base font-semibold tracking-tight text-warmwhite mt-1">
            Verified Outcome
          </h2>
        </div>
        {sessionId && (
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={onVerifyChain}
              className="px-2.5 py-1.5 border border-slateborder bg-graphite text-neutraltext hover:text-warmwhite hover:border-warmwhite/40 font-mono text-[10px] uppercase tracking-wider disabled:opacity-40"
            >
              Verify Chain
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={onExportEvidence}
              className="px-2.5 py-1.5 border border-limeaccent text-limeaccent bg-limeaccent/5 hover:bg-limeaccent/15 font-mono text-[10px] uppercase tracking-wider disabled:opacity-40"
            >
              Export JSON
            </button>
          </div>
        )}
      </div>

      {/* Primary Outcome Summary */}
      <div className="border border-slateborder bg-obsidian p-3.5 flex flex-col gap-3">
        <div className="flex items-center justify-between gap-2">
          <span className="veto-label">Final Status</span>
          <span className={`veto-tag ${headline.tone}`}>{headline.label}</span>
        </div>
        <p className="text-xs text-warmwhite leading-relaxed">{headline.summary}</p>

        {observed.confirmation_id && (
          <div className="font-mono text-[11px] text-limeaccent">
            Confirmation ID: {observed.confirmation_id}
          </div>
        )}
        {observed.reference_id && (
          <div className="font-mono text-[11px] text-limeaccent">
            Reference ID: {observed.reference_id}
          </div>
        )}

        {sessionId && (
          <div className="grid grid-cols-2 gap-2 pt-2 border-t border-slateborder">
            <div className="bg-charcoal border border-slateborder p-2">
              <div className="veto-label">Actions Executed</div>
              <div className="font-mono text-sm text-warmwhite mt-0.5">{executedEvents.length}</div>
            </div>
            <div className="bg-charcoal border border-slateborder p-2">
              <div className="veto-label">Prevented / Blocked</div>
              <div className="font-mono text-sm text-crimsonblock mt-0.5">{blockedEvents.length}</div>
            </div>
          </div>
        )}
      </div>

      {/* What VETO Prevented & Why */}
      <div className="flex flex-col gap-2 border-t border-slateborder pt-4">
        <div className="flex items-center justify-between">
          <span className="veto-label">What VETO Prevented &amp; Why</span>
          <span className="font-mono text-[11px] text-mutedtext">
            {detList.length} {detList.length === 1 ? 'pattern' : 'patterns'}
          </span>
        </div>

        {detList.length === 0 && blockedEvents.length === 0 ? (
          <div className="border border-dashed border-slateborder p-3 font-mono text-xs text-mutedtext">
            No dark patterns or blocked actions recorded yet.
          </div>
        ) : (
          <div className="flex flex-col gap-2 max-h-64 overflow-y-auto">
            {detList.map((d, idx) => (
              <div
                key={`${d.pattern_type}-${d.selector}-${idx}`}
                className="border border-slateborder bg-obsidian p-2.5 flex flex-col gap-1"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px] text-amberwarn uppercase">
                    {String(d.pattern_type || '').replace(/_/g, ' ')}
                  </span>
                  <span
                    className={`veto-tag ${
                      d.severity === 'high'
                        ? 'border-crimsonblock/50 text-crimsonblock bg-crimsonblock/10'
                        : 'border-amberwarn/50 text-amberwarn bg-amberwarn/10'
                    }`}
                  >
                    {d.severity}
                  </span>
                </div>
                <div className="font-mono text-[10px] text-warmwhite break-all">
                  {d.element_text || d.selector}
                </div>
                <p className="text-[11px] text-neutraltext leading-relaxed">{d.explanation}</p>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Screenshots */}
      {shotList.length > 0 && (
        <div className="flex flex-col gap-2 border-t border-slateborder pt-4">
          <div className="veto-label">Captured Page States ({shotList.length})</div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            {shotList.slice(-4).map((shot) => (
              <ScreenshotPreview
                key={shot.filename}
                sessionId={sessionId}
                token={sessionToken}
                shot={shot}
              />
            ))}
          </div>
        </div>
      )}

      {/* Secondary Technical Details: Verification Checks & SHA-256 Audit Chain */}
      <details className="border-t border-slateborder pt-4 group">
        <summary className="cursor-pointer list-none flex items-center justify-between text-xs font-mono uppercase tracking-wider text-neutraltext hover:text-warmwhite">
          <span>Technical Evidence &amp; SHA-256 Audit Chain</span>
          <span className="veto-tag border-slateborder text-mutedtext bg-graphite">
            {chainIntegrity ? (chainIntegrity.valid ? 'INTACT' : 'TAMPERED') : 'Details'}
          </span>
        </summary>

        <div className="mt-3 flex flex-col gap-3">
          {checkEntries.length > 0 && (
            <div className="border border-slateborder bg-obsidian p-3 flex flex-col gap-1">
              <div className="veto-label mb-1">Live DOM &amp; Storage Checks</div>
              {checkEntries.map(([checkKey, ok]) => (
                <div
                  key={checkKey}
                  className="flex items-center justify-between font-mono text-[10px]"
                >
                  <span className="text-neutraltext">{checkKey.replace(/_/g, ' ')}</span>
                  <span className={ok ? 'text-limeaccent' : 'text-crimsonblock'}>
                    {ok ? 'PASS' : 'FAIL'}
                  </span>
                </div>
              ))}
            </div>
          )}

          <div className="border border-slateborder bg-obsidian p-3 flex flex-col gap-2 font-mono text-[11px]">
            <div className="flex items-center justify-between">
              <span className="text-mutedtext">SHA-256 Linked Entries</span>
              <span className="text-warmwhite">{chainIntegrity ? chainIntegrity.count : 0}</span>
            </div>
            <div>
              <div className="text-[10px] uppercase tracking-wider text-mutedtext">Head Hash</div>
              <div className="text-limeaccent break-all mt-0.5 text-[10px]">
                {chainIntegrity?.head_hash || '—'}
              </div>
            </div>
            {chainIntegrity?.reason && (
              <div className="text-[10px] text-neutraltext">{chainIntegrity.reason}</div>
            )}
          </div>
        </div>
      </details>
    </section>
  );
}
