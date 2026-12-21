import React from 'react';

function ActionList({ label, items, toneClass }) {
  const list = Array.isArray(items) ? items : [];
  return (
    <div className="border-t border-slateborder pt-3">
      <div className="veto-label mb-2">{label}</div>
      {list.length === 0 ? (
        <span className="font-mono text-xs text-mutedtext">None configured</span>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {list.map((item) => (
            <span key={item} className={`veto-tag ${toneClass}`}>
              {item}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}

export default function MandateCard({
  workflows,
  selectedSite,
  onSelectSite,
  selectedMode,
  onSelectMode,
  sessionData,
  busy,
  onStartSession,
  onResetSession,
}) {
  const activeWorkflow = workflows.find((w) => w.site === selectedSite) || workflows[0] || null;
  const activeMandate = sessionData?.session?.mandate || activeWorkflow?.default_mandate || null;
  const hasSession = Boolean(sessionData?.session);
  const restrictions = activeMandate?.data_sharing_restrictions || {};
  const restrictionEntries = Object.entries(restrictions);

  return (
    <section className="veto-panel p-5 flex flex-col gap-4" aria-label="User Mandate">
      <div className="flex items-start justify-between gap-4 border-b border-slateborder pb-3">
        <div>
          <div className="veto-label">01 / Mandate &amp; Control Boundary</div>
          <h2 className="text-base font-semibold tracking-tight text-warmwhite mt-1">
            User Mandate
          </h2>
        </div>
        {hasSession ? (
          <button
            type="button"
            onClick={onResetSession}
            disabled={busy}
            className="px-2.5 py-1 border border-slateborder bg-graphite text-neutraltext hover:text-warmwhite hover:border-warmwhite/40 font-mono text-[11px] uppercase tracking-wider disabled:opacity-40"
          >
            New Session
          </button>
        ) : (
          <span className="veto-tag border-slateborder text-mutedtext bg-graphite">
            Draft
          </span>
        )}
      </div>

      {/* Workflow Selector */}
      {!hasSession && workflows.length > 0 && (
        <div className="flex flex-col gap-3">
          <div>
            <div className="veto-label mb-1.5">Target Mock Workflow</div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {workflows.map((wf) => {
                const isSelected = wf.site === selectedSite;
                return (
                  <button
                    key={wf.site}
                    type="button"
                    disabled={busy}
                    onClick={() => onSelectSite(wf.site)}
                    className={`text-left p-3 border transition-colors ${
                      isSelected
                        ? 'border-limeaccent bg-graphite text-warmwhite'
                        : 'border-slateborder bg-obsidian text-neutraltext hover:border-warmwhite/30'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs uppercase tracking-wider text-warmwhite">
                        {wf.site}
                      </span>
                      {isSelected && (
                        <span className="w-2 h-2 bg-limeaccent shrink-0" aria-hidden="true" />
                      )}
                    </div>
                    <p className="text-xs text-mutedtext mt-1 leading-relaxed">
                      {wf.name}
                    </p>
                  </button>
                );
              })}
            </div>
          </div>

          {selectedSite === 'cookienest' && (
            <div>
              <div className="veto-label mb-1.5">CookieNest Flow Mode</div>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onSelectMode('granular')}
                  className={`px-3 py-2 border font-mono text-[11px] uppercase tracking-wider text-left ${
                    selectedMode === 'granular'
                      ? 'border-limeaccent bg-graphite text-warmwhite'
                      : 'border-slateborder bg-obsidian text-neutraltext hover:border-warmwhite/30'
                  }`}
                >
                  Granular Settings (Approval Gate)
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onSelectMode('direct')}
                  className={`px-3 py-2 border font-mono text-[11px] uppercase tracking-wider text-left ${
                    selectedMode === 'direct'
                      ? 'border-limeaccent bg-graphite text-warmwhite'
                      : 'border-slateborder bg-obsidian text-neutraltext hover:border-warmwhite/30'
                  }`}
                >
                  Direct Reject Optional
                </button>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Mandate Details */}
      {activeMandate ? (
        <div className="flex flex-col gap-3">
          <div className="bg-obsidian border border-slateborder p-3">
            <div className="veto-label mb-1">Goal</div>
            <div className="text-sm font-medium text-warmwhite">{activeMandate.goal}</div>
            {activeWorkflow && !hasSession && (
              <p className="text-xs text-mutedtext mt-1.5 leading-relaxed">
                {activeWorkflow.description}
              </p>
            )}
          </div>

          <ActionList
            label="Allowed Actions (Autonomous)"
            items={activeMandate.allowed_actions}
            toneClass="border-limeaccent/40 text-limeaccent bg-limeaccent/5"
          />

          <ActionList
            label="Forbidden Actions (Always Blocked)"
            items={activeMandate.forbidden_actions}
            toneClass="border-crimsonblock/40 text-crimsonblock bg-crimsonblock/5"
          />

          <ActionList
            label="Approval Required (Paused for Sign-Off)"
            items={activeMandate.approval_required_actions}
            toneClass="border-amberwarn/40 text-amberwarn bg-amberwarn/5"
          />

          {restrictionEntries.length > 0 && (
            <div className="border-t border-slateborder pt-3">
              <div className="veto-label mb-2">Data-Sharing Policy</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                {restrictionEntries.map(([key, value]) => (
                  <div
                    key={key}
                    className="flex items-center justify-between px-2.5 py-1.5 bg-obsidian border border-slateborder font-mono text-[11px]"
                  >
                    <span className="text-neutraltext">{key}</span>
                    <span className={value ? 'text-crimsonblock' : 'text-limeaccent'}>
                      {String(value)}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div className="text-xs text-mutedtext font-mono py-4">
          Loading workflow mandates from backend...
        </div>
      )}

      {!hasSession && (
        <div className="pt-2 border-t border-slateborder flex items-center justify-between gap-3">
          <span className="font-mono text-[11px] text-mutedtext">
            Immutable once session starts.
          </span>
          <button
            type="button"
            onClick={onStartSession}
            disabled={busy || !activeWorkflow}
            className="px-4 py-2 bg-limeaccent text-obsidian font-mono text-xs font-semibold uppercase tracking-wider hover:bg-[#c5f263] disabled:opacity-40 disabled:cursor-not-allowed"
          >
            {busy ? 'Launching Chromium...' : 'Create & Run Session'}
          </button>
        </div>
      )}
    </section>
  );
}
