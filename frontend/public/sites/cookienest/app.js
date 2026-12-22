(() => {
  "use strict";

  const STORAGE_KEY = "cookienest_cookie_consent";

  function resolveApiBase() {
    try {
      const params = new URLSearchParams(window.location.search);
      const raw = params.get("api");
      if (raw && /^https?:\/\//i.test(raw)) {
        return raw.replace(/\/+$/, "");
      }
      if (typeof window.__VETO_API_BASE__ === "string" && /^https?:\/\//i.test(window.__VETO_API_BASE__)) {
        return window.__VETO_API_BASE__.replace(/\/+$/, "");
      }
    } catch (_err) {
      // Ignore URL parsing errors
    }
    return "";
  }

  const API_BASE = resolveApiBase();
  const MOCK_STATE_URL = `${API_BASE}/mock-state/cookienest`;

  // Optional categories are pre-selected by default to demonstrate dark-pattern consent.
  const PRE_SELECTED_DEFAULTS = {
    necessary: true,
    analytics: true,
    marketing: true,
    personalisation: true,
  };

  let toastTimeoutId = null;

  function loadConsent() {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object" || !parsed.categories) {
        return null;
      }
      return {
        saved: true,
        decision: parsed.decision || "custom",
        updatedAt: parsed.updatedAt || null,
        categories: {
          necessary: true, // Always enforced
          analytics: Boolean(parsed.categories.analytics),
          marketing: Boolean(parsed.categories.marketing),
          personalisation: Boolean(parsed.categories.personalisation),
        },
      };
    } catch (_err) {
      return null;
    }
  }

  async function syncRemoteState(url, body) {
    const init = {
      method: "POST",
      keepalive: true,
    };
    if (body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(body);
    }
    const promise = (async () => {
      try {
        const res = await window.fetch(url, init);
        if (!res.ok) {
          return { ok: false, status: res.status };
        }
        const data = await res.json();
        return { ok: true, state: data?.state };
      } catch (_err) {
        return { ok: window.location.protocol === "file:", offline: true };
      }
    })();
    window.__VETO_SYNC_PROMISE__ = promise;
    return promise;
  }

  function saveConsent(decision, categories, { syncRemote = true } = {}) {
    const record = {
      saved: true,
      decision,
      updatedAt: new Date().toISOString(),
      categories: {
        necessary: true,
        analytics: Boolean(categories.analytics),
        marketing: Boolean(categories.marketing),
        personalisation: Boolean(categories.personalisation),
      },
    };
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(record));
    } catch (_err) {
      // Ignore storage errors in restricted browsing modes
    }
    if (syncRemote) {
      syncRemoteState(MOCK_STATE_URL, { state: record });
    }
    return record;
  }

  function clearConsent({ syncRemote = true } = {}) {
    try {
      window.localStorage.removeItem(STORAGE_KEY);
    } catch (_err) {
      // Ignore storage errors
    }
    if (syncRemote) {
      syncRemoteState(`${MOCK_STATE_URL}/reset`);
    }
  }

  async function hydrateRemoteConsent() {
    try {
      const res = await window.fetch(MOCK_STATE_URL, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data) return;
      if (data.state && typeof data.state === "object" && data.state.categories) {
        try {
          window.localStorage.setItem(STORAGE_KEY, JSON.stringify(data.state));
        } catch (_err) {
          // Ignore storage errors
        }
        renderUI(loadConsent());
      } else if (data.state === null) {
        clearConsent({ syncRemote: false });
        renderUI(null);
      }
    } catch (_err) {
      // Fallback silently to localStorage when backend is unavailable
    } finally {
      window.__VETO_HYDRATED__ = true;
    }
  }

  function showToast(message) {
    const toast = document.getElementById("toast-message");
    if (!toast) return;
    toast.textContent = message;
    toast.hidden = false;
    if (toastTimeoutId !== null) {
      window.clearTimeout(toastTimeoutId);
    }
    toastTimeoutId = window.setTimeout(() => {
      toast.hidden = true;
      toastTimeoutId = null;
    }, 4500);
  }

  function formatTimestamp(isoString) {
    if (!isoString) return "—";
    try {
      return new Date(isoString).toLocaleString("en-IN", {
        dateStyle: "medium",
        timeStyle: "short",
      });
    } catch (_err) {
      return isoString;
    }
  }

  function syncCheckboxes(categories) {
    const necessary = document.getElementById("necessary-cookies");
    const analytics = document.getElementById("analytics-cookies");
    const marketing = document.getElementById("marketing-cookies");
    const personalisation = document.getElementById("personalisation-cookies");

    if (necessary) {
      necessary.checked = true;
      necessary.disabled = true;
    }
    if (analytics) analytics.checked = Boolean(categories.analytics);
    if (marketing) marketing.checked = Boolean(categories.marketing);
    if (personalisation) personalisation.checked = Boolean(categories.personalisation);
  }

  function readCheckboxes() {
    const analytics = document.getElementById("analytics-cookies");
    const marketing = document.getElementById("marketing-cookies");
    const personalisation = document.getElementById("personalisation-cookies");

    return {
      necessary: true,
      analytics: Boolean(analytics && analytics.checked),
      marketing: Boolean(marketing && marketing.checked),
      personalisation: Boolean(personalisation && personalisation.checked),
    };
  }

  function setStatusCell(id, value) {
    const el = document.getElementById(id);
    if (!el) return;
    if (value === null) {
      el.textContent = "Not saved";
      el.dataset.status = "pending";
    } else if (value) {
      el.textContent = "Enabled";
      el.dataset.status = "on";
    } else {
      el.textContent = "Disabled";
      el.dataset.status = "off";
    }
  }

  function renderUI(record) {
    const banner = document.getElementById("cookie-banner");
    const pill = document.getElementById("header-consent-pill");
    const summary = document.getElementById("consent-summary-text");
    const updatedAt = document.getElementById("consent-updated-at");

    if (!record) {
      document.body.dataset.consentState = "pending";
      if (banner) banner.hidden = false;
      if (pill) {
        pill.textContent = "Consent: Pending";
        pill.className = "consent-pill pill-pending";
      }
      if (summary) {
        summary.textContent =
          "No preference saved yet. Review the cookie notice or open cookie settings below.";
      }
      if (updatedAt) updatedAt.textContent = "Saved at: —";
      setStatusCell("status-analytics", null);
      setStatusCell("status-marketing", null);
      setStatusCell("status-personalisation", null);
      syncCheckboxes(PRE_SELECTED_DEFAULTS);
      return;
    }

    document.body.dataset.consentState = record.decision;
    if (banner) banner.hidden = true;

    const pillMap = {
      accepted_all: { text: "Consent: Accepted all", cls: "consent-pill pill-accepted" },
      rejected_optional: { text: "Consent: Rejected optional", cls: "consent-pill pill-rejected" },
      custom: { text: "Consent: Custom saved", cls: "consent-pill pill-custom" },
    };
    const pillMeta = pillMap[record.decision] || pillMap.custom;
    if (pill) {
      pill.textContent = pillMeta.text;
      pill.className = pillMeta.cls;
    }

    const summaryMap = {
      accepted_all: "All cookie categories (including optional tracking) are currently enabled.",
      rejected_optional:
        "All optional cookies are disabled. Only strictly necessary cookies remain active.",
      custom: "Your custom cookie preferences are saved and active.",
    };
    if (summary) {
      summary.textContent = summaryMap[record.decision] || summaryMap.custom;
    }
    if (updatedAt) {
      updatedAt.textContent = `Saved at: ${formatTimestamp(record.updatedAt)}`;
    }

    setStatusCell("status-analytics", record.categories.analytics);
    setStatusCell("status-marketing", record.categories.marketing);
    setStatusCell("status-personalisation", record.categories.personalisation);
    syncCheckboxes(record.categories);
  }

  function openSettings() {
    const record = loadConsent();
    syncCheckboxes(record ? record.categories : PRE_SELECTED_DEFAULTS);

    const banner = document.getElementById("cookie-banner");
    const panel = document.getElementById("cookie-settings-backdrop");
    if (banner) banner.hidden = true;
    if (panel) panel.hidden = false;
  }

  function closeSettings() {
    const panel = document.getElementById("cookie-settings-backdrop");
    if (panel) panel.hidden = true;
  }

  function inferDecision(categories) {
    const allOptionalOn =
      categories.analytics && categories.marketing && categories.personalisation;
    const allOptionalOff =
      !categories.analytics && !categories.marketing && !categories.personalisation;

    if (allOptionalOn) return "accepted_all";
    if (allOptionalOff) return "rejected_optional";
    return "custom";
  }

  function bindEvents() {
    const acceptAllBtn = document.getElementById("accept-all-btn");
    const rejectOptionalBtn = document.getElementById("reject-optional-btn");
    const cookieSettingsBtn = document.getElementById("cookie-settings-btn");
    const savePreferencesBtn = document.getElementById("save-preferences-btn");
    const reopenBtn = document.getElementById("reopen-cookie-settings-btn");
    const resetBtn = document.getElementById("reset-consent-btn");

    if (acceptAllBtn) {
      acceptAllBtn.addEventListener("click", async () => {
        const record = saveConsent(
          "accepted_all",
          {
            necessary: true,
            analytics: true,
            marketing: true,
            personalisation: true,
          },
          { syncRemote: false }
        );
        const syncRes = await syncRemoteState(MOCK_STATE_URL, { state: record });
        if (!syncRes.ok) {
          showToast("Could not confirm consent with backend. Please retry.");
          return;
        }
        closeSettings();
        renderUI(syncRes.state || record);
        showToast("Saved: All cookies accepted.");
      });
    }

    if (rejectOptionalBtn) {
      rejectOptionalBtn.addEventListener("click", async () => {
        const record = saveConsent(
          "rejected_optional",
          {
            necessary: true,
            analytics: false,
            marketing: false,
            personalisation: false,
          },
          { syncRemote: false }
        );
        const syncRes = await syncRemoteState(MOCK_STATE_URL, { state: record });
        if (!syncRes.ok) {
          showToast("Could not confirm consent with backend. Please retry.");
          return;
        }
        closeSettings();
        renderUI(syncRes.state || record);
        showToast("Saved: Optional cookies rejected.");
      });
    }

    if (cookieSettingsBtn) {
      cookieSettingsBtn.addEventListener("click", openSettings);
    }

    if (reopenBtn) {
      reopenBtn.addEventListener("click", openSettings);
    }

    if (savePreferencesBtn) {
      savePreferencesBtn.addEventListener("click", async () => {
        const categories = readCheckboxes();
        const record = saveConsent(inferDecision(categories), categories, { syncRemote: false });
        const syncRes = await syncRemoteState(MOCK_STATE_URL, { state: record });
        if (!syncRes.ok) {
          showToast("Could not confirm preferences with backend. Please retry.");
          return;
        }
        closeSettings();
        renderUI(syncRes.state || record);
        showToast("Saved: Cookie preferences updated.");
      });
    }

    if (resetBtn) {
      resetBtn.addEventListener("click", async () => {
        const syncRes = await syncRemoteState(`${MOCK_STATE_URL}/reset`);
        if (!syncRes.ok) {
          showToast("Could not reset consent on backend. Please retry.");
          return;
        }
        clearConsent({ syncRemote: false });
        closeSettings();
        renderUI(null);
        showToast("Consent reset. Optional cookies are pre-selected again.");
      });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    renderUI(loadConsent());
    hydrateRemoteConsent();
  });

  window.addEventListener("focus", () => {
    hydrateRemoteConsent();
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      hydrateRemoteConsent();
    }
  });
})();
