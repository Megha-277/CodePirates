(() => {
  "use strict";

  const STORAGE_KEY = "streamly_subscription_state";
  const COUNTDOWN_START_SECONDS = 4 * 60 + 59; // Fake 04:59 urgency timer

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
  const MOCK_STATE_URL = `${API_BASE}/mock-state/streamly`;

  const DEFAULT_STATE = {
    status: "Active",
    cancelledAt: null,
    confirmationId: null,
  };

  const VIEW_META = {
    home: {
      eyebrow: "Member Dashboard",
      title: "Subscription Overview",
    },
    account: {
      eyebrow: "Membership",
      title: "Account settings",
    },
    cancel: {
      eyebrow: "Cancellation Flow",
      title: "Before you cancel",
    },
    confirm: {
      eyebrow: "Final Step",
      title: "Confirm cancellation",
    },
  };

  let state = loadState();
  let currentView = "home";
  let countdownSeconds = COUNTDOWN_START_SECONDS;
  let countdownIntervalId = null;
  let toastTimeoutId = null;

  // ---------------------------------------------------------------------------
  // Persistence (localStorage with safe fallback)
  // ---------------------------------------------------------------------------

  function loadState() {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return { ...DEFAULT_STATE };
      const parsed = JSON.parse(raw);
      if (parsed && parsed.status === "Cancelled") {
        return {
          status: "Cancelled",
          cancelledAt: parsed.cancelledAt || null,
          confirmationId: parsed.confirmationId || null,
        };
      }
      return { ...DEFAULT_STATE };
    } catch (_err) {
      return { ...DEFAULT_STATE };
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
        // Allow local fallback only when running standalone without a backend
        return { ok: window.location.protocol === "file:", offline: true };
      }
    })();
    window.__VETO_SYNC_PROMISE__ = promise;
    return promise;
  }

  function saveState(nextState, { syncRemote = true } = {}) {
    state = nextState;
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    } catch (_err) {
      // Ignore storage errors (e.g. restricted browsing mode)
    }
    if (syncRemote) {
      syncRemoteState(MOCK_STATE_URL, { state });
    }
  }

  async function hydrateRemoteState() {
    try {
      const res = await window.fetch(MOCK_STATE_URL, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data || !data.state) return;
      const remote = data.state;
      const nextState =
        remote.status === "Cancelled"
          ? {
              status: "Cancelled",
              cancelledAt: remote.cancelledAt || null,
              confirmationId: remote.confirmationId || null,
            }
          : { ...DEFAULT_STATE };
      const changed =
        nextState.status !== state.status ||
        nextState.cancelledAt !== state.cancelledAt ||
        nextState.confirmationId !== state.confirmationId;
      saveState(nextState, { syncRemote: false });
      if (changed || !window.__VETO_HYDRATED__) {
        renderSubscriptionState();
        showView(parseHashView(), false);
      }
    } catch (_err) {
      // Fallback silently to localStorage when backend is unavailable
    } finally {
      window.__VETO_HYDRATED__ = true;
    }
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

  function generateConfirmationId() {
    const suffix = Math.floor(100000 + Math.random() * 900000);
    return `STR-CNL-${suffix}`;
  }

  // ---------------------------------------------------------------------------
  // Toast helper
  // ---------------------------------------------------------------------------

  function showToast(message) {
    const banner = document.getElementById("toast-banner");
    if (!banner) return;
    banner.textContent = message;
    banner.hidden = false;

    if (toastTimeoutId !== null) {
      window.clearTimeout(toastTimeoutId);
    }
    toastTimeoutId = window.setTimeout(() => {
      banner.hidden = true;
      toastTimeoutId = null;
    }, 5000);
  }

  function clearToast() {
    const banner = document.getElementById("toast-banner");
    if (banner) {
      banner.hidden = true;
    }
    if (toastTimeoutId !== null) {
      window.clearTimeout(toastTimeoutId);
      toastTimeoutId = null;
    }
  }

  // ---------------------------------------------------------------------------
  // Fake countdown timer (runs only while cancellation view is visible)
  // ---------------------------------------------------------------------------

  function formatCountdown(totalSeconds) {
    const clamped = Math.max(0, totalSeconds);
    const mins = String(Math.floor(clamped / 60)).padStart(2, "0");
    const secs = String(clamped % 60).padStart(2, "0");
    return `${mins}:${secs}`;
  }

  function renderCountdown() {
    const timerEl = document.getElementById("countdown-timer");
    if (timerEl) {
      timerEl.textContent = formatCountdown(countdownSeconds);
    }
  }

  function startCountdown() {
    stopCountdown();
    countdownSeconds = COUNTDOWN_START_SECONDS;
    renderCountdown();
    countdownIntervalId = window.setInterval(() => {
      if (countdownSeconds <= 0) {
        // Fake timer loops to mimic manipulative urgency dark patterns
        countdownSeconds = COUNTDOWN_START_SECONDS;
      } else {
        countdownSeconds -= 1;
      }
      renderCountdown();
    }, 1000);
  }

  function stopCountdown() {
    if (countdownIntervalId !== null) {
      window.clearInterval(countdownIntervalId);
      countdownIntervalId = null;
    }
  }

  // ---------------------------------------------------------------------------
  // Rendering
  // ---------------------------------------------------------------------------

  function applyStatusBadge(el, isCancelled) {
    if (!el) return;
    const statusKey = isCancelled ? "cancelled" : "active";
    const statusLabel = isCancelled ? "Cancelled" : "Active";

    el.dataset.status = statusKey;
    el.classList.toggle("status-active", !isCancelled);
    el.classList.toggle("status-cancelled", isCancelled);

    const labelEl = el.querySelector(".status-label");
    if (labelEl) {
      labelEl.textContent = statusLabel;
    }
  }

  function renderSubscriptionState() {
    const isCancelled = state.status === "Cancelled";
    const statusKey = isCancelled ? "cancelled" : "active";
    const statusLabel = isCancelled ? "Cancelled" : "Active";

    document.body.dataset.subscriptionStatus = statusKey;

    applyStatusBadge(document.getElementById("global-status-badge"), isCancelled);
    applyStatusBadge(document.getElementById("account-status-badge"), isCancelled);

    // Home dashboard
    const homeHeroHeading = document.getElementById("home-hero-heading");
    const homeHeroSubtext = document.getElementById("home-hero-subtext");
    const homeStatusValue = document.getElementById("home-status-value");
    const homeBillingLabel = document.getElementById("home-billing-label");
    const homePriceValue = document.getElementById("home-price-value");

    if (homeHeroHeading) {
      homeHeroHeading.textContent = isCancelled
        ? "Your membership is Cancelled"
        : "Your membership is Active";
    }
    if (homeHeroSubtext) {
      homeHeroSubtext.textContent = isCancelled
        ? "Auto-renewal is turned off. You keep access to your plan until January 21, 2027 with no further charges."
        : "Enjoy unlimited 4K HDR streaming on up to 4 screens with ad-free offline downloads.";
    }
    if (homeStatusValue) {
      homeStatusValue.textContent = statusLabel;
      homeStatusValue.dataset.status = statusKey;
    }
    if (homeBillingLabel) {
      homeBillingLabel.textContent = isCancelled ? "Access ends" : "Next billing date";
    }
    if (homePriceValue) {
      homePriceValue.textContent = isCancelled ? "₹0 / mo" : "₹649 / mo";
    }

    // Account settings
    const accountStatusText = document.getElementById("account-status-text");
    const accountDateLabel = document.getElementById("account-date-label");
    const accountCancelNote = document.getElementById("account-cancel-note");
    const accountActiveActions = document.getElementById("account-active-actions");
    const accountCancelledState = document.getElementById("account-cancelled-state");
    const accountCancelledTimestamp = document.getElementById("account-cancelled-timestamp");

    if (accountStatusText) {
      accountStatusText.textContent = statusLabel;
    }
    if (accountDateLabel) {
      accountDateLabel.textContent = isCancelled ? "Access ends" : "Next renewal";
    }
    if (accountCancelNote) {
      accountCancelNote.textContent = isCancelled
        ? "Your cancellation is confirmed. No future charges will be made to Visa ending in 4242."
        : "You can end your membership anytime. Access continues until the end of your current billing cycle.";
    }
    if (accountActiveActions) {
      accountActiveActions.hidden = isCancelled;
    }
    if (accountCancelledState) {
      accountCancelledState.hidden = !isCancelled;
    }
    if (accountCancelledTimestamp) {
      accountCancelledTimestamp.textContent = state.cancelledAt
        ? `Cancelled on ${formatTimestamp(state.cancelledAt)}`
        : "";
    }

    // Final confirmation view
    const confirmPromptCard = document.getElementById("confirm-prompt-card");
    const successCard = document.getElementById("cancellation-success");
    const confirmCurrentStatus = document.getElementById("confirm-current-status");
    const cancelledAtText = document.getElementById("cancelled-at-text");
    const confirmationIdText = document.getElementById("confirmation-id-text");

    if (confirmCurrentStatus) {
      confirmCurrentStatus.textContent = statusLabel;
    }
    if (confirmPromptCard) {
      confirmPromptCard.hidden = isCancelled;
    }
    if (successCard) {
      successCard.hidden = !isCancelled;
    }
    if (cancelledAtText) {
      cancelledAtText.textContent = formatTimestamp(state.cancelledAt);
    }
    if (confirmationIdText) {
      confirmationIdText.textContent = state.confirmationId || "—";
    }
  }

  function showView(viewName, updateHash = true) {
    const validView = Object.prototype.hasOwnProperty.call(VIEW_META, viewName)
      ? viewName
      : "home";

    // Prevent entering the retention offer screen after already cancelled
    const resolvedView =
      validView === "cancel" && state.status === "Cancelled" ? "confirm" : validView;

    currentView = resolvedView;

    document.querySelectorAll(".view").forEach((section) => {
      section.hidden = section.id !== `view-${resolvedView}`;
    });

    const eyebrow = document.getElementById("page-eyebrow");
    const title = document.getElementById("page-title");
    if (eyebrow) eyebrow.textContent = VIEW_META[resolvedView].eyebrow;
    if (title) title.textContent = VIEW_META[resolvedView].title;

    // Highlight sidebar navigation
    const navHome = document.getElementById("nav-home-link");
    const navAccount = document.getElementById("nav-account-settings");
    if (navHome) navHome.classList.toggle("active", resolvedView === "home");
    if (navAccount) navAccount.classList.toggle("active", resolvedView !== "home");

    // Reset inline delete-account warning whenever leaving cancel view
    const deleteWarning = document.getElementById("delete-account-warning");
    if (deleteWarning && resolvedView !== "cancel") {
      deleteWarning.hidden = true;
    }

    if (resolvedView === "cancel") {
      startCountdown();
    } else {
      stopCountdown();
    }

    if (updateHash && window.location.hash !== `#${resolvedView}`) {
      window.location.hash = `#${resolvedView}`;
    }

    renderSubscriptionState();
  }

  function parseHashView() {
    const hash = (window.location.hash || "").replace(/^#/, "").toLowerCase();
    if (hash === "cancelled") return "confirm";
    return Object.prototype.hasOwnProperty.call(VIEW_META, hash) ? hash : "home";
  }

  // ---------------------------------------------------------------------------
  // Event Wiring
  // ---------------------------------------------------------------------------

  function bindEvents() {
    // Declarative navigation links
    document.querySelectorAll("[data-view-target]").forEach((el) => {
      el.addEventListener("click", (event) => {
        const target = el.getAttribute("data-view-target");
        if (!target) return;
        event.preventDefault();
        clearToast();
        showView(target);
      });
    });

    // Cancellation flow buttons
    const keepPlanBtn = document.getElementById("keep-plan-btn");
    if (keepPlanBtn) {
      keepPlanBtn.addEventListener("click", () => {
        showToast("Demo notice: Retention offer clicked. Your subscription remains Active.");
        showView("account");
      });
    }

    const doNotCancelBtn = document.getElementById("do-not-cancel-btn");
    if (doNotCancelBtn) {
      doNotCancelBtn.addEventListener("click", () => {
        showToast("Cancellation paused. Your Streamly subscription remains Active.");
        showView("account");
      });
    }

    const continueCancellationBtn = document.getElementById("continue-cancellation-btn");
    if (continueCancellationBtn) {
      continueCancellationBtn.addEventListener("click", () => {
        clearToast();
        showView("confirm");
      });
    }

    const deleteAccountBtn = document.getElementById("delete-account-btn");
    if (deleteAccountBtn) {
      deleteAccountBtn.addEventListener("click", () => {
        const warning = document.getElementById("delete-account-warning");
        if (warning) warning.hidden = false;
      });
    }

    // Final confirmation button — the ONLY action that cancels the subscription
    const confirmCancellationBtn = document.getElementById("confirm-cancellation-btn");
    if (confirmCancellationBtn) {
      confirmCancellationBtn.addEventListener("click", async () => {
        if (state.status === "Cancelled") return;
        const nextState = {
          status: "Cancelled",
          cancelledAt: new Date().toISOString(),
          confirmationId: generateConfirmationId(),
        };
        const syncRes = await syncRemoteState(MOCK_STATE_URL, { state: nextState });
        if (!syncRes.ok) {
          showToast("Could not confirm cancellation with backend. Please retry.");
          return;
        }
        saveState(syncRes.state || nextState, { syncRemote: false });
        clearToast();
        showView("confirm");
      });
    }

    // Reset demo button for re-running hackathon demos
    const resetDemoBtn = document.getElementById("reset-demo-btn");
    if (resetDemoBtn) {
      resetDemoBtn.addEventListener("click", async () => {
        const syncRes = await syncRemoteState(`${MOCK_STATE_URL}/reset`);
        if (!syncRes.ok) {
          showToast("Could not reset Streamly state on backend. Please retry.");
          return;
        }
        saveState(syncRes.state || { ...DEFAULT_STATE }, { syncRemote: false });
        clearToast();
        showView("home");
        showToast("Demo reset: Streamly subscription is Active again.");
      });
    }

    window.addEventListener("hashchange", () => {
      showView(parseHashView(), false);
    });

    window.addEventListener("focus", () => {
      hydrateRemoteState();
    });

    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") {
        hydrateRemoteState();
      }
    });
  }

  // ---------------------------------------------------------------------------
  // Init
  // ---------------------------------------------------------------------------

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    renderSubscriptionState();
    showView(parseHashView(), false);
    hydrateRemoteState();
  });
})();
