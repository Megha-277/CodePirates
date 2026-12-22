import React, { useEffect, useState } from 'react';
import { fetchScreenshotBlobUrl } from '../api';

function formatStepLabel(shot, index, total) {
  const raw = shot?.step_label || shot?.step || shot?.stage || shot?.label;
  if (raw) {
    return String(raw)
      .replace(/^step(\d+)_/i, 'Step $1 · ')
      .replace(/_/g, ' ')
      .replace(/\b\w/g, (c) => c.toUpperCase());
  }
  if (shot?.filename) {
    const match = shot.filename.match(/^\d{8}T\d+Z_(.+)\.png$/i);
    if (match) {
      return match[1]
        .replace(/^step(\d+)_/i, 'Step $1 · ')
        .replace(/_/g, ' ')
        .replace(/\b\w/g, (c) => c.toUpperCase());
    }
  }
  return `Capture ${index + 1} of ${total}`;
}

function ScreenshotPreview({ sessionId, token, shot, index, total, onOpen }) {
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

  const stepLabel = formatStepLabel(shot, index, total);

  return (
    <button
      type="button"
      onClick={() => onOpen(index)}
      className="veto-shot-card group"
      aria-label={`Open full-size screenshot: ${stepLabel} — ${shot.filename}`}
    >
      <figure>
        {url ? (
          <img src={url} alt={shot.filename} className="w-full h-36 object-cover object-top" />
        ) : (
          <div className="w-full h-36 flex items-center justify-center font-mono text-[10px] text-mutedtext">
            Loading capture...
          </div>
        )}
        <figcaption className="p-2.5 border-t border-slateborder">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono text-[10px] font-medium text-warmwhite truncate">
              {shot.filename}
            </span>
            <span className="font-mono text-[9px] uppercase tracking-wider text-mutedtext group-hover:text-limeaccent shrink-0">
              Expand ↗
            </span>
          </div>
          <div className="font-mono text-[10px] text-mutedtext truncate mt-0.5" title={shot.sha256}>
            sha256:{shot.sha256 ? shot.sha256.slice(0, 16) : '—'}
          </div>
        </figcaption>
      </figure>
    </button>
  );
}

function ScreenshotLightbox({ sessionId, token, shots, activeIndex, onClose, onNavigate }) {
  const [url, setUrl] = useState(null);
  const [loading, setLoading] = useState(false);

  const shot = activeIndex >= 0 && activeIndex < shots.length ? shots[activeIndex] : null;
  const hasPrev = activeIndex > 0;
  const hasNext = activeIndex < shots.length - 1;

  useEffect(() => {
    if (!shot) return undefined;
    let active = true;
    let createdUrl = null;
    setLoading(true);
    setUrl(null);

    fetchScreenshotBlobUrl(sessionId, token, shot.filename).then((blobUrl) => {
      if (active && blobUrl) {
        createdUrl = blobUrl;
        setUrl(blobUrl);
      } else if (blobUrl) {
        URL.revokeObjectURL(blobUrl);
      }
      if (active) setLoading(false);
    });

    return () => {
      active = false;
      if (createdUrl) URL.revokeObjectURL(createdUrl);
    };
  }, [sessionId, token, shot?.filename]);

  useEffect(() => {
    if (!shot) return undefined;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    function handleKeyDown(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      } else if (e.key === 'ArrowLeft' && hasPrev) {
        e.preventDefault();
        onNavigate(activeIndex - 1);
      } else if (e.key === 'ArrowRight' && hasNext) {
        e.preventDefault();
        onNavigate(activeIndex + 1);
      }
    }

    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [shot, activeIndex, hasPrev, hasNext, onClose, onNavigate]);

  if (!shot) return null;

  const stepLabel = formatStepLabel(shot, activeIndex, shots.length);

  return (
    <div
      className="veto-lightbox-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={`Screenshot preview: ${shot.filename}`}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="veto-lightbox-dialog">
        {/* Modal Header */}
        <div className="px-4 py-3 border-b border-slateborder flex flex-wrap items-center justify-between gap-3 bg-charcoal">
          <div className="flex flex-wrap items-center gap-2.5 min-w-0">
            <span className="veto-tag border-limeaccent/50 text-limeaccent bg-limeaccent/10 tabular-nums">
              {stepLabel}
            </span>
            <span className="font-mono text-xs font-medium text-warmwhite truncate">
              {shot.filename}
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="veto-btn-secondary py-1 px-2.5 text-[10px]"
            aria-label="Close screenshot preview"
          >
            Close [ESC]
          </button>
        </div>

        {/* Full-resolution Image Area */}
        <div className="flex-1 overflow-auto bg-obsidian flex items-center justify-center p-4 min-h-[260px]">
          {loading ? (
            <span className="font-mono text-xs text-mutedtext">Loading full-resolution capture...</span>
          ) : url ? (
            <img
              src={url}
              alt={shot.filename}
              className="max-w-full max-h-[68vh] w-auto h-auto border border-slateborder object-contain"
            />
          ) : (
            <span className="font-mono text-xs text-crimsonblock">
              Could not load screenshot capture.
            </span>
          )}
        </div>

        {/* Modal Footer: SHA-256 & Prev/Next Controls */}
        <div className="px-4 py-3 border-t border-slateborder bg-charcoal flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="veto-label">SHA-256 Digest</div>
            <div className="font-mono text-[11px] text-limeaccent break-all mt-0.5 select-text">
              {shot.sha256 || '—'}
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              disabled={!hasPrev}
              onClick={() => onNavigate(activeIndex - 1)}
              className="veto-btn-secondary py-1.5 px-3 text-[10px]"
              aria-label="Previous capture"
            >
              <span aria-hidden="true">←</span>
              <span>Previous</span>
            </button>
            <span className="font-mono text-[10px] text-mutedtext tabular-nums px-1">
              {activeIndex + 1} / {shots.length}
            </span>
            <button
              type="button"
              disabled={!hasNext}
              onClick={() => onNavigate(activeIndex + 1)}
              className="veto-btn-secondary py-1.5 px-3 text-[10px]"
              aria-label="Next capture"
            >
              <span>Next</span>
              <span aria-hidden="true">→</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function outcomeHeadline(sessionStatus, verification) {
  if (verification?.success) {
    return {
      label: 'Verified',
      tone: 'border-limeaccent text-accentink bg-limeaccent font-semibold',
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
  const [lightboxIndex, setLightboxIndex] = useState(-1);

  const detList = Array.isArray(detections) ? detections : [];
  const evList = Array.isArray(events) ? events : [];
  const shotList = Array.isArray(screenshots) ? screenshots : [];
  const visibleShots = shotList;
  const checks = verification?.evidence?.checks || {};
  const checkEntries = Object.entries(checks);
  const observed = verification?.evidence?.observed || {};

  const executedEvents = evList.filter((e) => e.event_type === 'execution' && e.verdict === 'EXECUTED');
  const blockedEvents = evList.filter((e) => e.verdict === 'BLOCK');
  const headline = outcomeHeadline(sessionStatus, verification);

  return (
    <section className="veto-panel p-5 sm:p-6 flex flex-col gap-5" aria-label="Verification and Evidence">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slateborder pb-4">
        <div>
          <div className="flex items-center">
            <span className="veto-section-num">04</span>
            <span className="veto-label">Outcome &amp; Protection Summary</span>
          </div>
          <h2 className="text-[17px] font-semibold tracking-tight text-warmwhite mt-2">
            Verified Outcome
          </h2>
        </div>
        {sessionId && (
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={onVerifyChain}
              className="veto-btn-secondary py-1.5 px-2.5 text-[10px]"
            >
              Verify Chain
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={onExportEvidence}
              className="veto-btn-primary py-1.5 px-3 text-[10px]"
            >
              Export JSON
            </button>
          </div>
        )}
      </div>

      {/* Primary Outcome Summary */}
      <div className="border border-slateborder bg-obsidian p-4 flex flex-col gap-3">
        <div className="flex items-center justify-between gap-2">
          <span className="veto-label">Final Status</span>
          <span className={`veto-tag ${headline.tone}`}>{headline.label}</span>
        </div>
        <p className="text-xs text-warmwhite leading-relaxed">{headline.summary}</p>

        {observed.confirmation_id && (
          <div className="font-mono text-[11px] text-limeaccent font-medium">
            Confirmation ID: {observed.confirmation_id}
          </div>
        )}
        {observed.reference_id && (
          <div className="font-mono text-[11px] text-limeaccent font-medium">
            Reference ID: {observed.reference_id}
          </div>
        )}

        {sessionId && (
          <div className="grid grid-cols-2 gap-2.5 pt-3 border-t border-slateborder">
            <div className="bg-charcoal border border-slateborder p-3">
              <div className="veto-label">Actions Executed</div>
              <div className="font-mono text-lg font-semibold text-warmwhite mt-1 tabular-nums leading-none">
                {executedEvents.length}
              </div>
            </div>
            <div className="bg-charcoal border border-slateborder p-3">
              <div className="veto-label">Prevented / Blocked</div>
              <div className="font-mono text-lg font-semibold text-crimsonblock mt-1 tabular-nums leading-none">
                {blockedEvents.length}
              </div>
            </div>
          </div>
        )}
      </div>

      {/* What VETO Prevented & Why */}
      <div className="flex flex-col gap-2.5 border-t border-slateborder pt-4">
        <div className="flex items-center justify-between gap-2">
          <span className="veto-label">What VETO Prevented &amp; Why</span>
          <span className="veto-tag border-slateborder text-mutedtext bg-graphite">
            {detList.length > 0
              ? `${detList.length} ${detList.length === 1 ? 'pattern' : 'patterns'}`
              : `${blockedEvents.length} ${blockedEvents.length === 1 ? 'block' : 'blocks'}`}
          </span>
        </div>

        {detList.length === 0 && blockedEvents.length === 0 ? (
          <div className="border border-dashed border-slateborder p-3.5 font-mono text-xs text-mutedtext">
            No dark patterns or blocked actions recorded yet.
          </div>
        ) : detList.length > 0 ? (
          <div className="flex flex-col gap-2 max-h-64 overflow-y-auto">
            {detList.map((d, idx) => (
              <div
                key={`${d.pattern_type}-${d.selector}-${idx}`}
                className="border border-slateborder bg-obsidian p-3 flex flex-col gap-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px] font-medium text-amberwarn uppercase">
                    {String(d.pattern_type || '').replace(/_/g, ' ')}
                  </span>
                  <span
                    className={`veto-tag ${
                      d.severity === 'high'
                        ? 'border-crimsonblock/55 text-crimsonblock bg-crimsonblock/10'
                        : 'border-amberwarn/55 text-amberwarn bg-amberwarn/10'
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
        ) : (
          <div className="flex flex-col gap-2 max-h-64 overflow-y-auto">
            {blockedEvents.map((ev, idx) => {
              const d = ev.details || {};
              return (
                <div
                  key={`${ev.seq || idx}-${ev.entry_hash || 'block'}`}
                  className="border border-slateborder bg-obsidian p-3 flex flex-col gap-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[11px] font-medium text-crimsonblock uppercase">
                      {String(d.rule || ev.action_kind || 'blocked').replace(/_/g, ' ')}
                    </span>
                    <span className="veto-tag border-crimsonblock/55 text-crimsonblock bg-crimsonblock/10">
                      Blocked
                    </span>
                  </div>
                  <div className="font-mono text-[10px] text-warmwhite break-all">
                    {d.target || d.selector || ev.action_kind}
                  </div>
                  {d.reason && (
                    <p className="text-[11px] text-neutraltext leading-relaxed">{d.reason}</p>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Screenshots */}
      {visibleShots.length > 0 && (
        <div className="flex flex-col gap-2.5 border-t border-slateborder pt-4">
          <div className="flex items-center justify-between gap-2">
            <span className="veto-label">Captured Page States ({shotList.length})</span>
            <span className="font-mono text-[10px] text-mutedtext">Click to inspect</span>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            {visibleShots.map((shot, idx) => (
              <ScreenshotPreview
                key={shot.filename}
                sessionId={sessionId}
                token={sessionToken}
                shot={shot}
                index={idx}
                total={visibleShots.length}
                onOpen={setLightboxIndex}
              />
            ))}
          </div>
        </div>
      )}

      {lightboxIndex >= 0 && (
        <ScreenshotLightbox
          sessionId={sessionId}
          token={sessionToken}
          shots={visibleShots}
          activeIndex={lightboxIndex}
          onClose={() => setLightboxIndex(-1)}
          onNavigate={setLightboxIndex}
        />
      )}

      {/* Secondary Technical Details: Verification Checks & SHA-256 Audit Chain */}
      <details className="border-t border-slateborder pt-4 group">
        <summary className="cursor-pointer list-none flex items-center justify-between gap-2 py-1 text-xs font-mono uppercase tracking-wider text-neutraltext hover:text-warmwhite transition-colors">
          <span>Technical Evidence &amp; SHA-256 Audit Chain</span>
          <span
            className={`veto-tag ${
              chainIntegrity
                ? chainIntegrity.valid
                  ? 'border-limeaccent/55 text-limeaccent bg-limeaccent/10'
                  : 'border-crimsonblock/60 text-crimsonblock bg-crimsonblock/10'
                : 'border-slateborder text-mutedtext bg-graphite'
            }`}
          >
            {chainIntegrity ? (chainIntegrity.valid ? 'INTACT' : 'TAMPERED') : 'Details'}
          </span>
        </summary>

        <div className="mt-3 flex flex-col gap-3">
          {checkEntries.length > 0 && (
            <div className="border border-slateborder bg-obsidian p-3 flex flex-col gap-1.5">
              <div className="veto-label mb-1">Live DOM &amp; Storage Checks</div>
              {checkEntries.map(([checkKey, ok]) => (
                <div
                  key={checkKey}
                  className="flex items-center justify-between font-mono text-[10px]"
                >
                  <span className="text-neutraltext">{checkKey.replace(/_/g, ' ')}</span>
                  <span
                    className={`veto-tag ${
                      ok
                        ? 'border-limeaccent/50 text-limeaccent bg-limeaccent/10'
                        : 'border-crimsonblock/55 text-crimsonblock bg-crimsonblock/10'
                    }`}
                  >
                    {ok ? 'PASS' : 'FAIL'}
                  </span>
                </div>
              ))}
            </div>
          )}

          <div className="border border-slateborder bg-obsidian p-3.5 flex flex-col gap-2 font-mono text-[11px]">
            <div className="flex items-center justify-between">
              <span className="text-mutedtext">SHA-256 Linked Entries</span>
              <span className="text-warmwhite font-medium">
                {chainIntegrity ? chainIntegrity.count : 0}
              </span>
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
