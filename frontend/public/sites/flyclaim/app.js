(() => {
  "use strict";

  const STORAGE_KEY = "flyclaim_enquiry_state";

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
  const MOCK_STATE_URL = `${API_BASE}/mock-state/flyclaim`;
  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  const FLIGHT_RE = /^[A-Za-z0-9]{2,3}\s?\d{1,4}[A-Za-z]?$/;

  const REQUIRED_FIELDS = [
    { id: "flight-number", errorId: "error-flight-number", label: "Flight number" },
    { id: "airline", errorId: "error-airline", label: "Airline" },
    { id: "travel-date", errorId: "error-travel-date", label: "Travel date" },
    { id: "departure-airport", errorId: "error-departure-airport", label: "Departure airport" },
    { id: "arrival-airport", errorId: "error-arrival-airport", label: "Arrival airport" },
    { id: "passenger-name", errorId: "error-passenger-name", label: "Passenger name" },
    { id: "passenger-email", errorId: "error-passenger-email", label: "Email address" },
  ];

  let submittedState = loadState();
  let toastTimeoutId = null;

  // ---------------------------------------------------------------------------
  // Persistence (localStorage with safe fallback)
  // ---------------------------------------------------------------------------

  function loadState() {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || parsed.status !== "submitted" || !parsed.enquiry) {
        return null;
      }
      return parsed;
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

  function saveState(record, { syncRemote = true } = {}) {
    submittedState = record;
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(record));
    } catch (_err) {
      // Ignore storage errors in restricted browsing modes
    }
    if (syncRemote) {
      syncRemoteState(MOCK_STATE_URL, { state: record });
    }
  }

  function clearState({ syncRemote = true } = {}) {
    submittedState = null;
    try {
      window.localStorage.removeItem(STORAGE_KEY);
    } catch (_err) {
      // Ignore storage errors
    }
    if (syncRemote) {
      syncRemoteState(`${MOCK_STATE_URL}/reset`);
    }
  }

  async function hydrateRemoteState() {
    try {
      const res = await window.fetch(MOCK_STATE_URL, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (!data) return;
      if (data.state && data.state.status === "submitted" && data.state.enquiry) {
        saveState(data.state, { syncRemote: false });
        showConfirmationStep(submittedState);
      } else if (data.state === null) {
        clearState({ syncRemote: false });
        showFormStep();
      }
    } catch (_err) {
      // Fallback silently to localStorage when backend is unavailable
    } finally {
      window.__VETO_HYDRATED__ = true;
    }
  }

  // ---------------------------------------------------------------------------
  // Helpers
  // ---------------------------------------------------------------------------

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

  function generateReferenceId() {
    const suffix = Math.floor(100000 + Math.random() * 900000);
    return `FC-ENQ-${suffix}`;
  }

  function setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value;
  }

  function readEnquiryValues() {
    const airlineEl = document.getElementById("airline");
    const airlineValue = airlineEl ? airlineEl.value.trim() : "";
    const selectedOption =
      airlineEl && airlineEl.selectedIndex >= 0 ? airlineEl.options[airlineEl.selectedIndex] : null;
    const airlineLabel = airlineValue && selectedOption ? selectedOption.textContent.trim() : "";

    return {
      flightNumber: (document.getElementById("flight-number")?.value || "").trim().toUpperCase(),
      airline: airlineValue,
      airlineLabel,
      travelDate: (document.getElementById("travel-date")?.value || "").trim(),
      departureAirport: (document.getElementById("departure-airport")?.value || "").trim(),
      arrivalAirport: (document.getElementById("arrival-airport")?.value || "").trim(),
      passengerName: (document.getElementById("passenger-name")?.value || "").trim(),
      passengerEmail: (document.getElementById("passenger-email")?.value || "").trim(),
      additionalInfo: (document.getElementById("additional-info")?.value || "").trim(),
    };
  }

  // ---------------------------------------------------------------------------
  // Validation
  // ---------------------------------------------------------------------------

  function setFieldError(fieldId, errorId, message) {
    const input = document.getElementById(fieldId);
    const errEl = document.getElementById(errorId);
    const hasError = Boolean(message);

    if (input) {
      input.classList.toggle("is-invalid", hasError);
      input.setAttribute("aria-invalid", hasError ? "true" : "false");
    }
    if (errEl) {
      errEl.textContent = message || "";
      errEl.hidden = !hasError;
    }
  }

  function clearAllErrors() {
    for (const meta of REQUIRED_FIELDS) {
      setFieldError(meta.id, meta.errorId, "");
    }
    const summary = document.getElementById("form-error-summary");
    if (summary) summary.hidden = true;
  }

  function validateForm() {
    const values = readEnquiryValues();
    const errors = {};

    if (!values.flightNumber) {
      errors["flight-number"] = "Please enter your flight number (e.g. BA456).";
    } else if (!FLIGHT_RE.test(values.flightNumber)) {
      errors["flight-number"] = "Enter a valid flight number such as BA456 or AI101.";
    }

    if (!values.airline) {
      errors["airline"] = "Please select an airline.";
    }

    if (!values.travelDate) {
      errors["travel-date"] = "Please enter your travel date.";
    }

    if (!values.departureAirport) {
      errors["departure-airport"] = "Please enter the departure airport.";
    } else if (values.departureAirport.length < 3) {
      errors["departure-airport"] = "Enter a valid airport code or city (at least 3 characters).";
    }

    if (!values.arrivalAirport) {
      errors["arrival-airport"] = "Please enter the arrival airport.";
    } else if (values.arrivalAirport.length < 3) {
      errors["arrival-airport"] = "Enter a valid airport code or city (at least 3 characters).";
    } else if (
      values.departureAirport &&
      values.departureAirport.toLowerCase() === values.arrivalAirport.toLowerCase()
    ) {
      errors["arrival-airport"] = "Arrival airport must be different from departure airport.";
    }

    if (!values.passengerName) {
      errors["passenger-name"] = "Please enter your full name.";
    } else if (values.passengerName.length < 2) {
      errors["passenger-name"] = "Name must be at least 2 characters.";
    }

    if (!values.passengerEmail) {
      errors["passenger-email"] = "Please enter your email address.";
    } else if (!EMAIL_RE.test(values.passengerEmail)) {
      errors["passenger-email"] = "Please enter a valid email address (e.g. name@example.com).";
    }

    let firstInvalidId = null;
    for (const meta of REQUIRED_FIELDS) {
      const msg = errors[meta.id] || "";
      setFieldError(meta.id, meta.errorId, msg);
      if (msg && !firstInvalidId) {
        firstInvalidId = meta.id;
      }
    }

    const summary = document.getElementById("form-error-summary");
    if (summary) summary.hidden = !firstInvalidId;

    if (firstInvalidId) {
      document.getElementById(firstInvalidId)?.focus();
      return null;
    }

    return values;
  }

  // ---------------------------------------------------------------------------
  // Step Rendering
  // ---------------------------------------------------------------------------

  function updateStepper(activeStep) {
    const steps = [1, 2, 3];
    for (const stepNum of steps) {
      const el = document.getElementById(`step-indicator-${stepNum}`);
      if (!el) continue;
      el.classList.toggle("active", stepNum === activeStep);
      el.classList.toggle("done", stepNum < activeStep);
      if (stepNum === activeStep) {
        el.setAttribute("aria-current", "step");
      } else {
        el.removeAttribute("aria-current");
      }
    }
  }

  function updateHeaderStatus(statusKey) {
    const pill = document.getElementById("header-status-pill");
    document.body.dataset.enquiryStatus = statusKey;
    if (!pill) return;

    const meta = {
      draft: { text: "Status: Draft", cls: "status-pill pill-draft" },
      review: { text: "Status: Reviewing", cls: "status-pill pill-review" },
      submitted: { text: "Status: Submitted", cls: "status-pill pill-submitted" },
    }[statusKey] || { text: "Status: Draft", cls: "status-pill pill-draft" };

    pill.dataset.status = statusKey;
    pill.textContent = meta.text;
    pill.className = meta.cls;
  }

  function showFormStep() {
    const formStep = document.getElementById("form-step");
    const reviewStep = document.getElementById("review-step");
    const confirmStep = document.getElementById("confirmation-step");
    if (formStep) formStep.hidden = false;
    if (reviewStep) reviewStep.hidden = true;
    if (confirmStep) confirmStep.hidden = true;
    updateStepper(1);
    updateHeaderStatus("draft");
  }

  function showReviewStep(values) {
    setText("review-flight-number", values.flightNumber);
    setText("review-airline", values.airlineLabel || values.airline);
    setText("review-travel-date", values.travelDate);
    setText("review-route", `${values.departureAirport} → ${values.arrivalAirport}`);
    setText("review-passenger-name", values.passengerName);
    setText("review-passenger-email", values.passengerEmail);
    setText("review-additional-info", values.additionalInfo || "None provided");

    const formStep = document.getElementById("form-step");
    const reviewStep = document.getElementById("review-step");
    const confirmStep = document.getElementById("confirmation-step");
    if (formStep) formStep.hidden = true;
    if (reviewStep) reviewStep.hidden = false;
    if (confirmStep) confirmStep.hidden = true;
    updateStepper(2);
    updateHeaderStatus("review");
  }

  function showConfirmationStep(record) {
    const eq = record.enquiry;
    setText("confirm-reference-id", record.referenceId || "—");
    setText("confirm-submitted-at", formatTimestamp(record.submittedAt));
    setText(
      "confirm-flight-summary",
      `${eq.flightNumber} • ${eq.airlineLabel || eq.airline}`
    );
    setText("confirm-travel-date", eq.travelDate);
    setText("confirm-route", `${eq.departureAirport} → ${eq.arrivalAirport}`);
    setText("confirm-passenger", `${eq.passengerName} (${eq.passengerEmail})`);
    setText("confirm-additional-info", eq.additionalInfo || "None provided");

    const formStep = document.getElementById("form-step");
    const reviewStep = document.getElementById("review-step");
    const confirmStep = document.getElementById("confirmation-step");
    if (formStep) formStep.hidden = true;
    if (reviewStep) reviewStep.hidden = true;
    if (confirmStep) confirmStep.hidden = false;
    updateStepper(3);
    updateHeaderStatus("submitted");
  }

  async function resetDemo() {
    const syncRes = await syncRemoteState(`${MOCK_STATE_URL}/reset`);
    if (!syncRes.ok) {
      showToast("Could not reset FlyClaim state on backend. Please retry.");
      return;
    }
    clearState({ syncRemote: false });
    const form = document.getElementById("enquiry-form");
    if (form) form.reset();
    clearAllErrors();
    showFormStep();
    showToast("Demo reset: ready for a new enquiry.");
  }

  // ---------------------------------------------------------------------------
  // Event Wiring
  // ---------------------------------------------------------------------------

  function bindEvents() {
    const form = document.getElementById("enquiry-form");
    const reviewBtn = document.getElementById("review-enquiry-btn");
    const editBtn = document.getElementById("edit-enquiry-btn");
    const resetBtn = document.getElementById("reset-demo-btn");
    const startNewBtn = document.getElementById("start-new-enquiry-btn");

    // Clear individual field errors as user edits
    for (const meta of REQUIRED_FIELDS) {
      const el = document.getElementById(meta.id);
      if (el) {
        el.addEventListener("input", () => setFieldError(meta.id, meta.errorId, ""));
        el.addEventListener("change", () => setFieldError(meta.id, meta.errorId, ""));
      }
    }

    if (reviewBtn) {
      reviewBtn.addEventListener("click", () => {
        const values = validateForm();
        if (!values) return;
        showReviewStep(values);
      });
    }

    if (editBtn) {
      editBtn.addEventListener("click", () => {
        showFormStep();
      });
    }

    if (form) {
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        if (submittedState && submittedState.status === "submitted") {
          showConfirmationStep(submittedState);
          return;
        }
        const values = validateForm();
        if (!values) {
          showFormStep();
          return;
        }
        const record = {
          status: "submitted",
          referenceId: generateReferenceId(),
          submittedAt: new Date().toISOString(),
          enquiry: values,
        };
        const syncRes = await syncRemoteState(MOCK_STATE_URL, { state: record });
        if (!syncRes.ok) {
          showToast("Could not confirm enquiry with backend. Please retry.");
          return;
        }
        const confirmed = syncRes.state || record;
        saveState(confirmed, { syncRemote: false });
        showConfirmationStep(confirmed);
        showToast(`Enquiry submitted (Ref: ${confirmed.referenceId}).`);
      });
    }

    if (resetBtn) {
      resetBtn.addEventListener("click", resetDemo);
    }

    if (startNewBtn) {
      startNewBtn.addEventListener("click", resetDemo);
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    bindEvents();
    if (submittedState) {
      showConfirmationStep(submittedState);
    } else {
      showFormStep();
    }
    hydrateRemoteState();
  });

  window.addEventListener("focus", () => {
    hydrateRemoteState();
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      hydrateRemoteState();
    }
  });
})();
