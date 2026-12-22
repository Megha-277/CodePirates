import React, { useEffect, useState } from 'react';

export default function ApprovalCard({ pending, busy, onApprove, onDeny }) {
  const [denyReason, setDenyReason] = useState('');

  useEffect(() => {
    setDenyReason('');
  }, [pending?.decision_id]);

  if (!pending) {
    return (
      <section className="veto-panel p-5 sm:p-6" aria-label="Pending Approval">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slateborder pb-4">
          <div>
            <div className="flex items-center">
              <span className="veto-section-num">02</span>
              <span className="veto-label">Human Authorization Gate</span>
            </div>
            <h2 className="text-[17px] font-semibold tracking-tight text-warmwhite mt-2">
              Pending Approval
            </h2>
          </div>
          <span className="veto-tag border-slateborder text-mutedtext bg-graphite">
            Clear
          </span>
        </div>
        <p className="text-xs text-mutedtext font-mono mt-4 leading-relaxed">
          No consequential action is waiting for authorization.
        </p>
      </section>
    );
  }

  const proposal = pending.proposal || {};

  return (
    <section
      className="veto-panel-amber p-5 sm:p-6 flex flex-col gap-5"
      aria-label="Pending Approval Required"
    >
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-amberwarn/35 pb-4">
        <div>
          <div className="flex items-center">
            <span className="veto-section-num border-amberwarn/50 text-amberwarn">02</span>
            <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.14em] text-amberwarn">
              Execution Paused — Your Approval Required
            </span>
          </div>
          <h2 className="text-[17px] font-semibold tracking-tight text-warmwhite mt-2">
            Approve or Deny This Action
          </h2>
        </div>
        <span className="veto-tag border-amberwarn text-amberwarn bg-amberwarn/10">
          Needs Approval
        </span>
      </div>

      <p className="text-sm text-warmwhite leading-relaxed">{pending.reason}</p>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-px bg-slateborder border border-slateborder">
        <div className="bg-obsidian p-3.5">
          <div className="veto-label">Action Kind</div>
          <div className="font-mono text-xs font-medium text-limeaccent mt-1.5">
            {proposal.kind}
          </div>
        </div>
        <div className="bg-obsidian p-3.5">
          <div className="veto-label">Risk Level</div>
          <div className="mt-1.5">
            <span className="veto-tag border-amberwarn/60 text-amberwarn bg-amberwarn/10">
              {proposal.risk}
            </span>
          </div>
        </div>
        <div className="bg-obsidian p-3.5">
          <div className="veto-label">Target Element</div>
          <div className="text-xs text-warmwhite mt-1.5 break-words">{proposal.target}</div>
        </div>
        <div className="bg-obsidian p-3.5">
          <div className="veto-label">CSS Selector</div>
          <div className="font-mono text-xs text-neutraltext mt-1.5 break-all">
            {proposal.selector}
          </div>
        </div>
        <div className="bg-obsidian p-3.5">
          <div className="veto-label">Rule Fired</div>
          <div className="font-mono text-xs text-neutraltext mt-1.5">{pending.rule}</div>
        </div>
        <div className="bg-obsidian p-3.5">
          <div className="veto-label">Decision ID</div>
          <div className="font-mono text-[11px] text-mutedtext mt-1.5 break-all">
            {pending.decision_id}
          </div>
        </div>
      </div>

      {pending.context?.page_url && (
        <div className="font-mono text-[11px] text-mutedtext break-all">
          URL: {pending.context.page_url}
        </div>
      )}

      <div className="border-t border-slateborder pt-4 flex flex-col gap-3.5">
        <input
          type="text"
          value={denyReason}
          onChange={(e) => setDenyReason(e.target.value)}
          placeholder="Optional note when denying..."
          disabled={busy}
          aria-label="Optional note when denying"
          className="w-full px-3 py-2 bg-obsidian border border-slateborder text-xs text-warmwhite placeholder:text-mutedtext font-mono focus:outline-none focus:border-limeaccent"
        />

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            disabled={busy}
            onClick={() => onApprove(pending.decision_id)}
            className="veto-btn-primary"
          >
            {busy ? 'Executing...' : 'Approve & Execute'}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => onDeny(pending.decision_id, denyReason.trim())}
            className="veto-btn-danger"
          >
            Deny Action
          </button>
        </div>
        <p className="font-mono text-[10px] text-mutedtext uppercase tracking-wider leading-relaxed">
          Approving converts this exact persisted decision to ALLOW without regenerating the proposal.
        </p>
      </div>
    </section>
  );
}
