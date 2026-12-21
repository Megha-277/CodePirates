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

export default function EvidencePanel({
  sessionId,
  sessionToken,
  detections,
  verification,
  chainIntegrity,
  screenshots,
  onVerifyChain,
  onExportEvidence,
  busy,
}) {
  const detList = Array.isArray(detections) ? detections : [];
  const shotList = Array.isArray(screenshots) ? screenshots : [];
  const checks = verification?.evidence?.checks || {};
  const checkEntries = Object.entries(checks);
  const observed = verification?.evidence?.observed || {};

  return (
    <section className="veto-panel p-5 flex flex-col gap-5" aria-label="Verification and Evidence">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slateborder pb-3">
        <div>
          <div className="veto-label">04 / Outcome Verification &amp; Audit Chain</div>
          <h2 className="text-base font-semibold tracking-tight text-warmwhite mt-1">
            Evidence &amp; Integrity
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

      {/* Outcome Verification */}
      <div className="flex flex-col gap-2">
        <div className="flex items-center justify-between">
          <span className="veto-label">Verification Result</span>
          {verification ? (
            <span
              className={`veto-tag ${
                verification.success
                  ? 'border-limeaccent text-obsidian bg-limeaccent font-semibold'
                  : 'border-crimsonblock text-crimsonblock bg-crimsonblock/10'
              }`}
            >
              {verification.status}
            </span>
          ) : (
            <span className="veto-tag border-slateborder text-mutedtext bg-graphite">
              Pending
            </span>
          )}
        </div>

        {verification ? (
          <div className="border border-slateborder bg-obsidian p-3 flex flex-col gap-2.5">
            <p className="text-xs text-warmwhite leading-relaxed">{verification.message}</p>

            {observed.confirmation_id && (
              <div className="font-mono text-[11px] text-limeaccent">
                Confirmation ID: {observed.confirmation_id}
              </div>
            )}

            {checkEntries.length > 0 && (
              <div className="grid grid-cols-1 gap-1 pt-2 border-t border-slateborder">
                {checkEntries.map(([checkKey, ok]) => (
                  <div
                    key={checkKey}
                    className="flex items-center justify-between font-mono text-[10px]"
                  >
                    <span className="text-neutraltext">{checkKey}</span>
                    <span className={ok ? 'text-limeaccent' : 'text-crimsonblock'}>
                      {ok ? 'PASS' : 'FAIL'}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        ) : (
          <div className="border border-dashed border-slateborder p-3 font-mono text-xs text-mutedtext">
            Awaiting post-execution inspection of live page DOM and localStorage.
          </div>
        )}
      </div>

      {/* SHA-256 Hash Chain */}
      <div className="flex flex-col gap-2 border-t border-slateborder pt-4">
        <div className="flex items-center justify-between">
          <span className="veto-label">SHA-256 Hash Chain</span>
          {chainIntegrity ? (
            <span
              className={`veto-tag ${
                chainIntegrity.valid
                  ? 'border-limeaccent/50 text-limeaccent bg-limeaccent/5'
                  : 'border-crimsonblock text-crimsonblock bg-crimsonblock/15'
              }`}
            >
              {chainIntegrity.valid ? 'INTACT' : 'TAMPERED'}
            </span>
          ) : (
            <span className="veto-tag border-slateborder text-mutedtext bg-graphite">
              —
            </span>
          )}
        </div>

        <div className="border border-slateborder bg-obsidian p-3 flex flex-col gap-2 font-mono text-[11px]">
          <div className="flex items-center justify-between">
            <span className="text-mutedtext">Linked Entries</span>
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

      {/* Detected Dark Patterns */}
      <div className="flex flex-col gap-2 border-t border-slateborder pt-4">
        <div className="flex items-center justify-between">
          <span className="veto-label">Detected Dark Patterns</span>
          <span className="font-mono text-[11px] text-mutedtext">{detList.length}</span>
        </div>

        {detList.length === 0 ? (
          <div className="border border-dashed border-slateborder p-3 font-mono text-xs text-mutedtext">
            No dark patterns detected yet.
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
                    {d.pattern_type}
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
          <div className="veto-label">Captured Evidence Frames ({shotList.length})</div>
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
    </section>
  );
}
