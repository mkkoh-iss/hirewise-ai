"use strict";

(() => {
  const body = document.body;
  if (!body) {
    return;
  }

  const telemetryEnabled = String(body.dataset.uiTelemetryEnabled || "").toLowerCase() === "true";
  if (!telemetryEnabled) {
    return;
  }

  const endpoint = "/api/ui/events";
  const surface = String(body.dataset.uiSurface || "unknown");
  const role = String(body.dataset.uiRole || "ANONYMOUS");
  const variant = String(body.dataset.uiVariant || "control");
  const whySummaryEnabled = String(body.dataset.whySummaryEnabled || "").toLowerCase() === "true";
  const whySummaryExperimentEnabled =
    String(body.dataset.whySummaryExperimentEnabled || "").toLowerCase() === "true";
  const whySummaryExperimentId = String(body.dataset.whySummaryExperimentId || "why_panel_summary_v1");
  const whySummaryVariant = String(body.dataset.whySummaryVariant || "holdout");
  const route = window.location.pathname || "/";
  const csrfToken =
    document.querySelector('meta[name="csrf-token"]')?.getAttribute("content") || "";

  const queue = [];
  const submittedFormIds = new WeakSet();
  const startedFormIds = new WeakSet();
  let flushTimer = null;
  let firstActionTracked = false;

  const nowIso = () => new Date().toISOString();

  const inferDeviceClass = () => {
    const width = window.innerWidth || 0;
    if (width <= 720) {
      return "mobile";
    }
    if (width <= 1024) {
      return "tablet";
    }
    return "desktop";
  };

  const getSessionId = () => {
    const storageKey = "hirewise_ui_session_id";
    try {
      const existing = window.localStorage.getItem(storageKey);
      if (existing) {
        return existing;
      }
      const generated =
        (window.crypto && window.crypto.randomUUID && window.crypto.randomUUID()) ||
        `sess_${Date.now()}_${Math.random().toString(16).slice(2)}`;
      window.localStorage.setItem(storageKey, generated);
      return generated;
    } catch (_err) {
      return `volatile_${Date.now()}`;
    }
  };

  const sessionId = getSessionId();

  const sanitizeText = (value, max = 120) => {
    const normalized = String(value || "").trim().replace(/\s+/g, " ");
    if (!normalized) {
      return "";
    }
    if (normalized.length > max) {
      return normalized.slice(0, max);
    }
    return normalized;
  };

  const isReviewDecisionAction = (actionPath) => {
    return [
      "/ui/reviews/approve-level-1",
      "/ui/reviews/approve-level-2",
      "/ui/reviews/override",
      "/ui/reviews/report-bias",
      "/ui/reviews/finalize",
    ].some((needle) => actionPath.includes(needle));
  };

  const enqueue = (eventName, overrides = {}) => {
    const payload = {
      occurred_at: nowIso(),
      route,
      surface,
      event_name: eventName,
      flow_id: sanitizeText(overrides.flow_id || route, 120),
      step_id: sanitizeText(overrides.step_id || "", 120),
      entity_type: sanitizeText(overrides.entity_type || "", 60),
      entity_id: sanitizeText(overrides.entity_id || "", 120),
      device_class: inferDeviceClass(),
      viewport_w: Number.isFinite(window.innerWidth) ? window.innerWidth : null,
      viewport_h: Number.isFinite(window.innerHeight) ? window.innerHeight : null,
      session_id: sessionId,
      user_role: role,
      metadata: overrides.metadata && typeof overrides.metadata === "object" ? overrides.metadata : {},
    };

    if (queue.length >= 120) {
      queue.shift();
    }
    queue.push(payload);
    scheduleFlush();
  };

  const scheduleFlush = () => {
    if (flushTimer) {
      return;
    }
    flushTimer = window.setTimeout(() => {
      flushTimer = null;
      flush();
    }, 2500);
  };

  const flush = () => {
    if (!queue.length) {
      return;
    }

    const batch = queue.splice(0, 50);
    const payload = JSON.stringify({ events: batch });

    if (navigator.sendBeacon && !csrfToken) {
      try {
        const blob = new Blob([payload], { type: "application/json" });
        const ok = navigator.sendBeacon(endpoint, blob);
        if (ok) {
          return;
        }
      } catch (_err) {
        // Continue with fetch fallback.
      }
    }

    fetch(endpoint, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken,
      },
      body: payload,
      keepalive: true,
    }).catch(() => {
      // Non-blocking telemetry path.
    });
  };

  enqueue("variant_exposed", {
    step_id: "page_load",
    metadata: { variant, has_query: window.location.search.length > 0 },
  });
  if (whySummaryEnabled && whySummaryExperimentEnabled) {
    enqueue("variant_exposed", {
      flow_id: sanitizeText(whySummaryExperimentId, 120),
      step_id: "why_panel_summary_load",
      entity_type: "review",
      metadata: {
        variant: whySummaryVariant,
        experiment_id: whySummaryExperimentId,
      },
    });
  }

  if (window.location.search.length > 0) {
    enqueue("deep_link_open", {
      step_id: "querystring",
      metadata: { query: sanitizeText(window.location.search, 180) },
    });
  }

  const trackFirstAction = (eventName) => {
    if (firstActionTracked) {
      return;
    }
    firstActionTracked = true;
    enqueue("time_to_first_action", {
      step_id: eventName,
      metadata: {
        elapsed_ms: Math.max(0, Math.round(performance.now ? performance.now() : 0)),
      },
    });
  };

  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) {
      return;
    }

    trackFirstAction("click");

    const navLink = target.closest("nav a");
    if (navLink) {
      const isBreadcrumb = !!target.closest(".breadcrumbs");
      enqueue(isBreadcrumb ? "breadcrumb_click" : "nav_click", {
        step_id: sanitizeText(navLink.textContent || "link", 80),
      });
    }

    const action = target.closest("button,[role='button'],a");
    if (action) {
      const actionLabel = sanitizeText(action.textContent || action.getAttribute("aria-label") || "action", 80);
      if (actionLabel) {
        enqueue("next_action_clicked", { step_id: actionLabel.toLowerCase() });
      }
    }
  }, true);

  document.addEventListener("keydown", (event) => {
    if (event.key === "Tab" || event.key === "Enter" || event.key === " ") {
      trackFirstAction("keyboard");
    }
  }, true);

  document.addEventListener("input", () => {
    trackFirstAction("input");
  }, true);

  document.addEventListener("focusin", (event) => {
    const form = event.target instanceof Element ? event.target.closest("form") : null;
    if (!form || startedFormIds.has(form)) {
      return;
    }
    startedFormIds.add(form);
    enqueue("form_start", {
      step_id: sanitizeText(form.getAttribute("action") || route, 120),
    });
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) {
      return;
    }
    if (submittedFormIds.has(form)) {
      enqueue("repeat_action", {
        step_id: sanitizeText(form.getAttribute("action") || route, 120),
      });
      return;
    }
    submittedFormIds.add(form);
    const actionPath = sanitizeText(form.getAttribute("action") || route, 120);
    enqueue("form_submit", {
      step_id: actionPath,
    });
    if (form.getAttribute("data-search-form") === "true") {
      const searchInput = form.querySelector("[data-command-search]");
      const query = sanitizeText(searchInput instanceof HTMLInputElement ? searchInput.value : "", 160);
      enqueue("search_submit", {
        step_id: query || "command_palette",
        entity_type: "navigation",
        metadata: {
          query,
          route,
        },
      });
    }
    if (whySummaryEnabled && whySummaryExperimentEnabled && isReviewDecisionAction(actionPath)) {
      const stepId = actionPath.replace("/ui/reviews/", "") || "review_action";
      enqueue("variant_converted", {
        flow_id: sanitizeText(whySummaryExperimentId, 120),
        step_id: stepId,
        entity_type: "review",
        metadata: {
          variant: whySummaryVariant,
          action: actionPath,
        },
      });
      enqueue("task_completed", {
        flow_id: sanitizeText(whySummaryExperimentId, 120),
        step_id: stepId,
        entity_type: "review",
        metadata: {
          variant: whySummaryVariant,
          action: actionPath,
        },
      });
    }
  }, true);

  if (whySummaryEnabled) {
    document.querySelectorAll("details.entity-details").forEach((node) => {
      const summaryText = sanitizeText(node.querySelector("summary")?.textContent || "", 120).toLowerCase();
      if (!summaryText.includes("why panel")) {
        return;
      }
      node.addEventListener("toggle", () => {
        if (!node.open) {
          return;
        }
        enqueue("next_action_clicked", {
          flow_id: sanitizeText(whySummaryExperimentId, 120),
          step_id: "why_panel_opened",
          entity_type: "review",
          metadata: {
            variant: whySummaryVariant,
            experiment_id: whySummaryExperimentId,
          },
        });
      });
    });
  }

  const errorNodes = document.querySelectorAll(".notice--error, .status-error");
  errorNodes.forEach((node) => {
    const message = sanitizeText(node.textContent || "", 180);
    if (!message) {
      return;
    }
    enqueue("error_shown", {
      step_id: "inline_error",
      metadata: { message },
    });
  });

  const emptyStateMatchers = [
    "No jobs",
    "No candidates",
    "No screening jobs",
    "No open review cases",
    "No applications",
    "No auto-review runs",
  ];
  document.querySelectorAll("p,div,span").forEach((node) => {
    const text = sanitizeText(node.textContent || "", 200);
    if (!text) {
      return;
    }
    if (emptyStateMatchers.some((needle) => text.includes(needle))) {
      enqueue("empty_state_viewed", {
        step_id: "empty_state",
        metadata: { message: text },
      });
    }
  });

  let rageClickCount = 0;
  let rageClickTarget = "";
  let rageWindowStart = 0;
  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target.closest("button,a,[role='button']") : null;
    const label = sanitizeText(target?.textContent || target?.getAttribute("aria-label") || "target", 80);
    const now = Date.now();
    if (label !== rageClickTarget || now - rageWindowStart > 1000) {
      rageClickTarget = label;
      rageWindowStart = now;
      rageClickCount = 1;
      return;
    }
    rageClickCount += 1;
    if (rageClickCount >= 3) {
      enqueue("rage_click", {
        step_id: label.toLowerCase() || "target",
        metadata: { clicks: rageClickCount },
      });
      rageClickCount = 0;
      rageWindowStart = now;
    }
  }, true);

  window.addEventListener("popstate", () => {
    enqueue("backtrack", { step_id: "browser_back" });
  });

  const overlay = document.getElementById("loading-overlay");
  if (overlay) {
    const observer = new MutationObserver(() => {
      if (overlay.classList.contains("is-visible")) {
        enqueue("loading_shown", { step_id: "overlay" });
      }
    });
    observer.observe(overlay, { attributes: true, attributeFilter: ["class"] });
  }

  window.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      flush();
    }
  });
  window.addEventListener("beforeunload", flush);
})();
