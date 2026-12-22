(() => {
  "use strict";

  const STORAGE_KEY = "cookienest_cookie_consent";

  function resolveApiBase() {
    try {
      const param = new URLSearchParams(window.location.search).get("api");
      if (param && param.trim()) {
        try {
          window.sessionStorage.setItem("veto_api_base", param.trim());
        } catch (_e) {}
      }
      const saved = (() => {
        try {
          return window.sessionStorage.getItem("veto_api_base") || "";
        } catch (_e) {
          return "";
        }
      })();
      const raw = (param || window.VETO_API_BASE_URL || saved || "").trim();
      if (!raw) return "";
      const parsed = new URL(raw);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.origin;
      }
    } catch (_err) {
      // ignore invalid URL override
    }
    return "";
  }

  const API_BASE = resolveApiBase();

  // Optional categories are pre-selected by default to demonstrate dark-pattern consent.
  const PRE_SELECTED_DEFAULTS = {
    necessary: true,
    analytics: true,
    marketing: true,
    personalisation: true,
  };

  let toastTimeoutId = null;

  let lastLocalMutationAt = 0;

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

  function saveConsent(decision, categories, { syncRemote = true } = {}) {
    if (syncRemote) {
      lastLocalMutationAt = Date.now();
    }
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
      try {
        window.fetch(`${API_BASE}/mock-state/cookienest`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ state: record }),
          keepalive: true,
        }).catch(() => {});
      } catch (_err) {
        // Ignore network errors
      }
    }
    return record;
  }

  function clearConsent({ syncRemote = true } = {}) {
    if (syncRemote) {
      lastLocalMutationAt = Date.now();
    }
    try {
      window.localStorage.removeItem(STORAGE_KEY);
    } catch (_err) {
      // Ignore storage errors
    }
    if (syncRemote) {
      try {
        window.fetch(`${API_BASE}/mock-state/cookienest/reset`, {
          method: "POST",
          keepalive: true,
        }).catch(() => {});
      } catch (_err) {
        // Ignore network errors
      }
    }
  }

  async function hydrateRemoteConsent({ isInitial = false } = {}) {
    if (!isInitial && Date.now() - lastLocalMutationAt < 1000) {
      return;
    }
    try {
      const res = await window.fetch(`${API_BASE}/mock-state/cookienest`, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data) return;
      const current = loadConsent();
      const currentJson = JSON.stringify(current || null);
      if (data.state && typeof data.state === "object" && data.state.categories) {
        if (JSON.stringify(data.state) !== currentJson || isInitial) {
          try {
            window.localStorage.setItem(STORAGE_KEY, JSON.stringify(data.state));
          } catch (_err) {
            // Ignore storage errors
          }
          renderUI(loadConsent());
        }
      } else if (data.state === null) {
        if (current !== null || isInitial) {
          clearConsent({ syncRemote: false });
          renderUI(null);
        }
      }
    } catch (_err) {
      // Fallback silently to localStorage when backend is unavailable
    } finally {
      if (isInitial) {
        window.__VETO_HYDRATED__ = true;
      }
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
      acceptAllBtn.addEventListener("click", () => {
        const record = saveConsent("accepted_all", {
          necessary: true,
          analytics: true,
          marketing: true,
          personalisation: true,
        });
        closeSettings();
        renderUI(record);
        showToast("Saved: All cookies accepted.");
      });
    }

    if (rejectOptionalBtn) {
      rejectOptionalBtn.addEventListener("click", () => {
        const record = saveConsent("rejected_optional", {
          necessary: true,
          analytics: false,
          marketing: false,
          personalisation: false,
        });
        closeSettings();
        renderUI(record);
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
      savePreferencesBtn.addEventListener("click", () => {
        const categories = readCheckboxes();
        const record = saveConsent(inferDecision(categories), categories);
        closeSettings();
        renderUI(record);
        showToast("Saved: Cookie preferences updated.");
      });
    }

    if (resetBtn) {
      resetBtn.addEventListener("click", () => {
        clearConsent();
        closeSettings();
        renderUI(null);
        showToast("Consent reset. Optional cookies are pre-selected again.");
      });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    renderUI(loadConsent());
    hydrateRemoteConsent({ isInitial: true });

    window.addEventListener("focus", () => hydrateRemoteConsent());
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") {
        hydrateRemoteConsent();
      }
    });
    window.setInterval(() => {
      if (document.visibilityState === "visible") {
        hydrateRemoteConsent();
      }
    }, 1500);
  });
})();
