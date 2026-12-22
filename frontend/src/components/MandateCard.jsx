import React from 'react';
import { getMockSiteUrl } from '../api';

const ACTION_LABELS = {
  click: 'Click buttons & links',
  navigate: 'Navigate between pages',
  read: 'Read page content',
  scroll: 'Scroll page',
  check: 'Check boxes',
  uncheck: 'Uncheck boxes',
  fill_field: 'Fill form fields',
  submit_cancellation: 'Submit final cancellation',
  submit_form: 'Submit form / save preferences',
  accept_all_cookies: 'Accept all cookies',
  accept_retention_offer: 'Accept retention offer',
  accept_tracking: 'Accept tracking',
  delete_account: 'Delete account',
  purchase: 'Make a purchase',
};

const CONFIGURABLE_ACTIONS = [
  'click',
  'navigate',
  'read',
  'scroll',
  'check',
  'uncheck',
  'fill_field',
  'submit_cancellation',
  'submit_form',
  'accept_all_cookies',
];

const DEFAULT_MANDATORY_FORBIDDEN = [
  'accept_retention_offer',
  'accept_tracking',
  'delete_account',
  'purchase',
];

function formatActionLabel(action) {
  return ACTION_LABELS[action] || action.replace(/_/g, ' ');
}

function summarizeMockState(site, mockState) {
  if (site === 'streamly') {
    return mockState?.status === 'Cancelled' ? 'Cancelled' : 'Active';
  }
  if (site === 'cookienest') {
    if (!mockState) return 'Pending consent';
    if (mockState.decision === 'rejected_optional') return 'Optional rejected';
    if (mockState.decision === 'accepted_all') return 'Accepted all';
    return 'Custom saved';
  }
  if (site === 'flyclaim') {
    return mockState?.status === 'submitted' ? 'Submitted' : 'Draft';
  }
  // Real sites — no persistent mock state
  return 'Live site';
}

function ReadOnlyActionList({ label, hint, items, toneClass }) {
  const list = Array.isArray(items) ? items : [];
  return (
    <div className="border-t border-slateborder pt-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-2.5">
        <span className="veto-label">{label}</span>
        {hint && <span className="font-mono text-[10px] text-mutedtext">{hint}</span>}
      </div>
      {list.length === 0 ? (
        <span className="font-mono text-xs text-mutedtext">None configured</span>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {list.map((item) => (
            <span key={item} className={`veto-tag ${toneClass}`} title={item}>
              {formatActionLabel(item)}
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
  draftMandate,
  onChangeMandate,
  onResetMandateDefaults,
  mockStates,
  onResetMockSite,
  sessionData,
  showSessionView,
  busy,
  onStartSession,
  onResetSession,
}) {
  const isLockedView = Boolean(showSessionView && sessionData?.session);
  const effectiveSite = isLockedView ? sessionData.session.site : selectedSite;
  const activeWorkflow = workflows.find((w) => w.site === effectiveSite) || workflows[0] || null;
  const activeMandate = isLockedView
    ? sessionData.session.mandate
    : draftMandate || activeWorkflow?.default_mandate || null;
  const mandatoryForbidden = activeWorkflow?.mandatory_forbidden_actions || DEFAULT_MANDATORY_FORBIDDEN;
  const mandatorySet = new Set(mandatoryForbidden);

  const allowedSet = new Set(activeMandate?.allowed_actions || []);
  const approvalSet = new Set(activeMandate?.approval_required_actions || []);
  const forbiddenSet = new Set(activeMandate?.forbidden_actions || []);

  // Only show actions relevant to the current workflow or present in the current mandate
  const configurableList = Array.from(
    new Set([
      ...(activeWorkflow?.default_mandate?.allowed_actions || []),
      ...(activeWorkflow?.default_mandate?.approval_required_actions || []),
      ...(activeWorkflow?.default_mandate?.forbidden_actions || []),
      ...CONFIGURABLE_ACTIONS.filter(
        (a) =>
          allowedSet.has(a) ||
          approvalSet.has(a) ||
          forbiddenSet.has(a) ||
          (selectedSite === 'streamly' && ['click', 'navigate', 'read', 'scroll', 'submit_cancellation'].includes(a)) ||
          (selectedSite === 'cookienest' && ['click', 'navigate', 'read', 'check', 'uncheck', 'submit_form', 'accept_all_cookies'].includes(a)) ||
          (selectedSite === 'flyclaim' && ['click', 'navigate', 'read', 'fill_field', 'submit_form'].includes(a))
      ),
    ])
  ).filter((a) => !mandatorySet.has(a));

  function setActionPermission(action, targetBucket) {
    if (!draftMandate || isLockedView || mandatorySet.has(action)) return;
    const nextAllowed = (draftMandate.allowed_actions || []).filter((a) => a !== action);
    const nextApproval = (draftMandate.approval_required_actions || []).filter((a) => a !== action);
    const nextForbidden = (draftMandate.forbidden_actions || []).filter((a) => a !== action);

    if (targetBucket === 'allow') nextAllowed.push(action);
    else if (targetBucket === 'approval') nextApproval.push(action);
    else nextForbidden.push(action);

    onChangeMandate({
      ...draftMandate,
      allowed_actions: nextAllowed,
      approval_required_actions: nextApproval,
      forbidden_actions: nextForbidden,
    });
  }

  function getPermissionBucket(action) {
    if (forbiddenSet.has(action)) return 'block';
    if (approvalSet.has(action)) return 'approval';
    if (allowedSet.has(action)) return 'allow';
    return 'approval';
  }

  const restrictions = activeMandate?.data_sharing_restrictions || {};
  const restrictionEntries = Object.entries(restrictions);

  return (
    <section className="veto-panel p-5 sm:p-6 flex flex-col gap-5" aria-label="User Mandate">
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slateborder pb-4">
        <div>
          <div className="flex items-center">
            <span className="veto-section-num">01</span>
            <span className="veto-label">Rules &amp; Safety Boundaries</span>
          </div>
          <h2 className="text-[17px] font-semibold tracking-tight text-warmwhite mt-2">
            Your Mandate
          </h2>
        </div>
        {isLockedView ? (
          <button
            type="button"
            onClick={onResetSession}
            disabled={busy}
            className="veto-btn-secondary py-1 px-2.5 text-[10px]"
          >
            New Session
          </button>
        ) : (
          <span className="veto-tag border-slateborder text-mutedtext bg-graphite">
            Draft
          </span>
        )}
      </div>

      {/* Workflow Selector Tabs & Direct Site Links */}
      {!isLockedView && workflows.length > 0 && (
        <div className="flex flex-col gap-4">
          <div>
            <div className="veto-label mb-2">1. Choose a Demo Website</div>
            <div
              className="grid grid-cols-1 sm:grid-cols-3 gap-2.5"
              role="tablist"
              aria-label="Target mock workflow"
            >
              {workflows.map((wf) => {
                const isSelected = wf.site === selectedSite;
                const siteStatus = summarizeMockState(wf.site, mockStates?.[wf.site]);
                return (
                  <div
                    key={wf.site}
                    className={`veto-tab-card ${isSelected ? 'veto-tab-card-active' : ''}`}
                  >
                    <button
                      type="button"
                      role="tab"
                      aria-selected={isSelected}
                      disabled={busy}
                      onClick={() => onSelectSite(wf.site)}
                      className="text-left w-full p-3 flex-1 cursor-pointer disabled:cursor-not-allowed"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`font-mono text-xs font-semibold uppercase tracking-wider ${
                            isSelected ? 'text-warmwhite' : 'text-neutraltext'
                          }`}
                        >
                          {wf.site}
                        </span>
                        {isSelected && (
                          <span className="w-2 h-2 bg-limeaccent shrink-0" aria-hidden="true" />
                        )}
                      </div>
                      <p
                        className={`text-xs mt-1 leading-snug ${
                          isSelected ? 'text-neutraltext' : 'text-mutedtext'
                        }`}
                      >
                        {wf.name}
                      </p>
                    </button>

                    <div className="px-3 py-2 border-t border-slateborder/80 flex items-center justify-between gap-1 font-mono text-[10px]">
                      <span className="text-mutedtext truncate" title="Current live site state">
                        {siteStatus}
                      </span>
                      <div className="flex items-center gap-2.5 shrink-0">
                        {wf.is_real_site ? (
                          <a
                            href={wf.start_url}
                            target="_blank"
                            rel="noreferrer"
                            className="text-limeaccent hover:underline font-medium"
                          >
                            Open ↗
                          </a>
                        ) : (
                          <>
                            <a
                              href={getMockSiteUrl(wf.site)}
                              target="_blank"
                              rel="noreferrer"
                              className="text-limeaccent hover:underline font-medium"
                            >
                              Open ↗
                            </a>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => onResetMockSite(wf.site)}
                              className="text-mutedtext hover:text-warmwhite underline cursor-pointer disabled:opacity-40"
                              title={`Reset ${wf.site} back to initial demo state`}
                            >
                              Reset
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {selectedSite === 'cookienest' && (
            <div>
              <div className="veto-label mb-2">CookieNest Flow Mode</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2" role="tablist" aria-label="CookieNest flow mode">
                <button
                  type="button"
                  role="tab"
                  aria-selected={selectedMode === 'granular'}
                  disabled={busy}
                  onClick={() => onSelectMode('granular')}
                  className={`veto-tab-card px-3 py-2.5 font-mono text-[11px] uppercase tracking-wider text-left cursor-pointer ${
                    selectedMode === 'granular' ? 'veto-tab-card-active font-semibold' : ''
                  }`}
                >
                  Granular Settings (Approval Gate)
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={selectedMode === 'direct'}
                  disabled={busy}
                  onClick={() => onSelectMode('direct')}
                  className={`veto-tab-card px-3 py-2.5 font-mono text-[11px] uppercase tracking-wider text-left cursor-pointer ${
                    selectedMode === 'direct' ? 'veto-tab-card-active font-semibold' : ''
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
        <div className="flex flex-col gap-4">
          <div className="bg-obsidian border border-slateborder p-3.5">
            <div className="veto-label mb-1.5">2. Task Goal</div>
            {!isLockedView ? (
              <input
                type="text"
                value={activeMandate.goal || ''}
                onChange={(e) => onChangeMandate({ ...activeMandate, goal: e.target.value })}
                disabled={busy}
                aria-label="Mandate Goal"
                className="w-full bg-charcoal border border-slateborder px-3 py-2 text-sm font-medium text-warmwhite focus:outline-none focus:border-limeaccent"
              />
            ) : (
              <div className="text-sm font-medium text-warmwhite">{activeMandate.goal}</div>
            )}
            {activeWorkflow && !isLockedView && (
              <p className="text-xs text-mutedtext mt-2 leading-relaxed">
                {activeWorkflow.description}
              </p>
            )}
          </div>

          {!isLockedView ? (
            <div className="border-t border-slateborder pt-4 flex flex-col gap-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="veto-label">3. Customise Action Permissions</div>
                  <p className="text-[11px] text-mutedtext mt-0.5">
                    Choose which actions VETO can perform automatically, pause for your approval, or block.
                  </p>
                </div>
                <button
                  type="button"
                  onClick={onResetMandateDefaults}
                  disabled={busy}
                  className="veto-btn-secondary py-1 px-2.5 text-[10px] shrink-0"
                >
                  Restore Defaults
                </button>
              </div>

              <div className="divide-y divide-slateborder border border-slateborder bg-obsidian">
                {configurableList.map((action) => {
                  const bucket = getPermissionBucket(action);
                  return (
                    <div
                      key={action}
                      className="px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2"
                    >
                      <div className="min-w-0">
                        <div className="text-xs font-medium text-warmwhite">
                          {formatActionLabel(action)}
                        </div>
                        <div className="font-mono text-[10px] text-mutedtext">{action}</div>
                      </div>
                      <div
                        className="flex items-center gap-1 font-mono text-[10px] shrink-0"
                        role="group"
                        aria-label={`Permission for ${formatActionLabel(action)}`}
                      >
                        <button
                          type="button"
                          aria-pressed={bucket === 'allow'}
                          disabled={busy}
                          onClick={() => setActionPermission(action, 'allow')}
                          className={`px-2 py-1 border uppercase transition-colors cursor-pointer disabled:opacity-45 ${
                            bucket === 'allow'
                              ? 'border-limeaccent text-accentink bg-limeaccent font-semibold'
                              : 'border-slateborder text-mutedtext hover:text-warmwhite hover:border-warmwhite/40 bg-charcoal'
                          }`}
                        >
                          Allow
                        </button>
                        <button
                          type="button"
                          aria-pressed={bucket === 'approval'}
                          disabled={busy}
                          onClick={() => setActionPermission(action, 'approval')}
                          className={`px-2 py-1 border uppercase transition-colors cursor-pointer disabled:opacity-45 ${
                            bucket === 'approval'
                              ? 'border-amberwarn text-amberink bg-amberwarn font-semibold'
                              : 'border-slateborder text-mutedtext hover:text-warmwhite hover:border-warmwhite/40 bg-charcoal'
                          }`}
                        >
                          Ask Me
                        </button>
                        <button
                          type="button"
                          aria-pressed={bucket === 'block'}
                          disabled={busy}
                          onClick={() => setActionPermission(action, 'block')}
                          className={`px-2 py-1 border uppercase transition-colors cursor-pointer disabled:opacity-45 ${
                            bucket === 'block'
                              ? 'border-crimsonblock text-crimsonink bg-crimsonblock font-semibold'
                              : 'border-slateborder text-mutedtext hover:text-warmwhite hover:border-warmwhite/40 bg-charcoal'
                          }`}
                        >
                          Block
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : (
            <>
              <ReadOnlyActionList
                label="Allowed Automatically"
                hint="VETO performs these without pausing"
                items={activeMandate.allowed_actions}
                toneClass="border-limeaccent/45 text-limeaccent bg-limeaccent/10"
              />
              <ReadOnlyActionList
                label="Approval Required"
                hint="VETO pauses and asks you first"
                items={activeMandate.approval_required_actions}
                toneClass="border-amberwarn/50 text-amberwarn bg-amberwarn/10"
              />
              <ReadOnlyActionList
                label="User-Blocked Actions"
                hint="Blocked by your mandate"
                items={(activeMandate.forbidden_actions || []).filter((a) => !mandatorySet.has(a))}
                toneClass="border-crimsonblock/50 text-crimsonblock bg-crimsonblock/10"
              />
            </>
          )}

          {/* Mandatory Safety Restrictions — Always Locked */}
          <div className="border-t border-slateborder pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-2.5">
              <span className="veto-label text-crimsonblock">
                Mandatory Safety Restrictions (Locked)
              </span>
              <span className="font-mono text-[10px] text-mutedtext">
                Never allowed — cannot be disabled
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {mandatoryForbidden.map((item) => (
                <span
                  key={item}
                  className="veto-tag border-crimsonblock/55 text-crimsonblock bg-crimsonblock/10"
                  title={`${item} is unconditionally blocked by VETO safety policy`}
                >
                  LOCKED: {formatActionLabel(item)}
                </span>
              ))}
            </div>
          </div>

          {restrictionEntries.length > 0 && (
            <div className="border-t border-slateborder pt-4">
              <div className="veto-label mb-2.5">Data-Sharing Policy</div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                {restrictionEntries.map(([key, value]) => (
                  <div
                    key={key}
                    className="flex items-center justify-between px-3 py-2 bg-obsidian border border-slateborder font-mono text-[11px]"
                  >
                    <span className="text-neutraltext">{key}</span>
                    <span
                      className={`veto-tag ${
                        value
                          ? 'border-crimsonblock/50 text-crimsonblock bg-crimsonblock/10'
                          : 'border-limeaccent/50 text-limeaccent bg-limeaccent/10'
                      }`}
                    >
                      {value ? 'Blocked' : 'Allowed'}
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

      {!isLockedView && (
        <div className="pt-4 border-t border-slateborder flex flex-wrap items-center justify-between gap-3">
          <span className="font-mono text-[11px] text-mutedtext">
            Permissions lock once the session starts.
          </span>
          <button
            type="button"
            onClick={onStartSession}
            disabled={busy || !activeWorkflow || !draftMandate?.goal?.trim()}
            className="veto-btn-primary px-5 py-2.5"
          >
            {busy ? 'Running...' : 'Start VETO Session'}
          </button>
        </div>
      )}
    </section>
  );
}
