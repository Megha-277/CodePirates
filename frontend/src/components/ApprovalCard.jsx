import React, { useState } from 'react';

export default function ApprovalCard({ pending, busy, onApprove, onDeny }) {
  const [denyReason, setDenyReason] = useState('');

  if (!pending) {
    return (
      <section className="veto-panel p-5" aria-label="Pending Approval">
        <div className="flex items-center justify-between border-b border-slateborder pb-3">
          <div>
            <div className="veto-label">02 / Human Authorization Gate</div>
            <h2 className="text-base font-semibold tracking-tight text-warmwhite mt-1">
              Pending Approval
            </h2>
          </div>
          <span className="veto-tag border-slateborder text-mutedtext bg-graphite">
            Clear
          </span>
        </div>
        <p className="text-xs text-mutedtext font-mono mt-4">
          No consequential action is waiting for authorization.
        </p>
      </section>
    );
  }

  const proposal = pending.proposal || {};

  return (
    <section
      className="bg-charcoal border border-amberwarn p-5 flex flex-col gap-4"
      aria-label="Pending Approval Required"
    >
      <div className="flex items-start justify-between gap-4 border-b border-amberwarn/40 pb-3">
        <div>
          <div className="font-mono text-[10px] uppercase tracking-[0.14em] text-amberwarn">
            02 / Execution Paused — Your Approval Required
          </div>
          <h2 className="text-base font-semibold tracking-tight text-warmwhite mt-1">
            Approve or Deny This Action
          </h2>
        </div>
        <span className="veto-tag border-amberwarn text-amberwarn bg-amberwarn/10">
          Needs Approval
        </span>
      </div>

      <p className="text-sm text-warmwhite leading-relaxed">{pending.reason}</p>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-px bg-slateborder border border-slateborder">
        <div className="bg-obsidian p-3">
          <div className="veto-label">Action Kind</div>
          <div className="font-mono text-xs text-limeaccent mt-1">{proposal.kind}</div>
        </div>
        <div className="bg-obsidian p-3">
          <div className="veto-label">Risk Level</div>
          <div className="font-mono text-xs text-amberwarn uppercase mt-1">{proposal.risk}</div>
        </div>
        <div className="bg-obsidian p-3">
          <div className="veto-label">Target Element</div>
          <div className="text-xs text-warmwhite mt-1 break-words">{proposal.target}</div>
        </div>
        <div className="bg-obsidian p-3">
          <div className="veto-label">CSS Selector</div>
          <div className="font-mono text-xs text-neutraltext mt-1 break-all">{proposal.selector}</div>
        </div>
        <div className="bg-obsidian p-3">
          <div className="veto-label">Rule Fired</div>
          <div className="font-mono text-xs text-neutraltext mt-1">{pending.rule}</div>
        </div>
        <div className="bg-obsidian p-3">
          <div className="veto-label">Decision ID</div>
          <div className="font-mono text-[11px] text-mutedtext mt-1 break-all">
            {pending.decision_id}
          </div>
        </div>
      </div>

      {pending.context?.page_url && (
        <div className="font-mono text-[11px] text-mutedtext break-all">
          URL: {pending.context.page_url}
        </div>
      )}

      <div className="border-t border-slateborder pt-3 flex flex-col gap-3">
        <input
          type="text"
          value={denyReason}
          onChange={(e) => setDenyReason(e.target.value)}
          placeholder="Optional note when denying..."
          disabled={busy}
          className="w-full px-3 py-2 bg-obsidian border border-slateborder text-xs text-warmwhite placeholder:text-mutedtext font-mono focus:outline-none focus:border-warmwhite/40"
        />

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={() => onApprove(pending.decision_id)}
            className="px-4 py-2 bg-limeaccent text-obsidian font-mono text-xs font-semibold uppercase tracking-wider hover:bg-[#c5f263] disabled:opacity-40"
          >
            {busy ? 'Executing...' : 'Approve & Execute'}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => onDeny(pending.decision_id, denyReason.trim())}
            className="px-4 py-2 bg-obsidian border border-crimsonblock text-crimsonblock font-mono text-xs font-semibold uppercase tracking-wider hover:bg-crimsonblock/10 disabled:opacity-40"
          >
            Deny Action
          </button>
        </div>
        <p className="font-mono text-[10px] text-mutedtext uppercase tracking-wider">
          Approving converts this exact persisted decision to ALLOW without regenerating the proposal.
        </p>
      </div>
    </section>
  );
}
