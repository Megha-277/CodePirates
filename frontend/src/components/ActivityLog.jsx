import React from 'react';

const VERDICT_STYLES = {
  ALLOW: 'border-limeaccent/50 text-limeaccent bg-limeaccent/10',
  EXECUTED: 'border-limeaccent/50 text-limeaccent bg-limeaccent/10',
  VERIFIED: 'border-limeaccent text-accentink bg-limeaccent font-semibold',
  APPROVED: 'border-limeaccent/60 text-limeaccent bg-limeaccent/10',
  BLOCK: 'border-crimsonblock/60 text-crimsonblock bg-crimsonblock/10',
  DENIED: 'border-crimsonblock/60 text-crimsonblock bg-crimsonblock/10',
  FAILED: 'border-crimsonblock text-crimsonblock bg-crimsonblock/15',
  EXECUTION_FAILED: 'border-crimsonblock text-crimsonblock bg-crimsonblock/15',
  ERROR: 'border-crimsonblock text-crimsonblock bg-crimsonblock/15',
  REQUEST_APPROVAL: 'border-amberwarn/70 text-amberwarn bg-amberwarn/10',
  DETECTED: 'border-amberwarn/50 text-amberwarn bg-amberwarn/10',
  CREATED: 'border-slateborder text-neutraltext bg-graphite',
};

const VERDICT_LABELS = {
  ALLOW: 'Allowed',
  EXECUTED: 'Executed',
  VERIFIED: 'Verified',
  APPROVED: 'Approved',
  BLOCK: 'Blocked',
  DENIED: 'Denied',
  FAILED: 'Failed',
  EXECUTION_FAILED: 'Exec Failed',
  ERROR: 'Error',
  REQUEST_APPROVAL: 'Needs Approval',
  DETECTED: 'Dark Pattern',
  CREATED: 'Created',
};

function formatTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function summarizeDetails(ev) {
  const d = ev.details || {};
  if (d.message) return d.message;
  if (d.reason) return d.reason;
  if (d.explanation) return d.explanation;
  if (d.error) return d.error;
  if (d.target) return `${d.target}${d.selector ? ` (${d.selector})` : ''}`;
  if (d.site) return `Site: ${d.site} (${d.workflow_mode || 'default'})`;
  return '';
}

export default function ActivityLog({ events }) {
  const list = Array.isArray(events) ? events : [];

  return (
    <section className="veto-panel p-5 sm:p-6 flex flex-col gap-4" aria-label="Activity Log">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slateborder pb-4">
        <div>
          <div className="flex items-center">
            <span className="veto-section-num">03</span>
            <span className="veto-label">Step-by-Step History</span>
          </div>
          <h2 className="text-[17px] font-semibold tracking-tight text-warmwhite mt-2">
            What VETO Did
          </h2>
        </div>
        <span className="veto-tag border-slateborder text-mutedtext bg-graphite tabular-nums">
          {list.length} {list.length === 1 ? 'event' : 'events'}
        </span>
      </div>

      {list.length === 0 ? (
        <div className="py-8 px-4 text-center font-mono text-xs text-mutedtext border border-dashed border-slateborder">
          No recorded events yet. Start a session to run the VETO pipeline.
        </div>
      ) : (
        <div className="divide-y divide-slateborder border border-slateborder bg-obsidian max-h-[540px] overflow-y-auto">
          {list.map((ev) => {
            const badgeClass =
              VERDICT_STYLES[ev.verdict] || 'border-slateborder text-neutraltext bg-graphite';
            const summary = summarizeDetails(ev);
            const target = ev.details?.target || ev.details?.element_text || '';
            const selector = ev.details?.selector || '';
            const shortHash = ev.entry_hash ? ev.entry_hash.slice(0, 12) : '—';

            return (
              <div key={`${ev.seq}-${ev.entry_hash}`} className="p-3.5 transition-colors hover:bg-graphite/45">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="font-mono text-[10px] text-mutedtext w-7 shrink-0 tabular-nums">
                      #{String(ev.seq).padStart(2, '0')}
                    </span>
                    <span className={`veto-tag ${badgeClass}`}>
                      {VERDICT_LABELS[ev.verdict] || ev.verdict}
                    </span>
                    <span className="font-mono text-xs font-medium text-warmwhite truncate">
                      {String(ev.action_kind || '').replace(/_/g, ' ')}
                    </span>
                  </div>
                  <div className="flex items-center gap-3 font-mono text-[10px] text-mutedtext shrink-0 tabular-nums">
                    <span>{formatTime(ev.timestamp)}</span>
                    <span className="text-neutraltext/70" title={ev.entry_hash}>sha256:{shortHash}</span>
                  </div>
                </div>

                {(target || selector) && (
                  <div className="mt-1.5 pl-8 font-mono text-[11px] text-neutraltext break-all">
                    {target && <span className="text-warmwhite/90 mr-2">{target}</span>}
                    {selector && <span className="text-mutedtext">{selector}</span>}
                  </div>
                )}

                {summary && (
                  <p className="mt-1 pl-8 text-xs text-neutraltext leading-relaxed">
                    {summary}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
