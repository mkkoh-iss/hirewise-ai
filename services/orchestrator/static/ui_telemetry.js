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

  const sanitizeStepId = (value, fallback = "step") => {
    const normalized = sanitizeText(value, 120)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "");
    return normalized || fallback;
  };

  const canonicalPath = (rawPath) => {
    const value = String(rawPath || "").trim();
    if (!value) {
      return "";
    }
    try {
      return new URL(value, window.location.origin).pathname || "";
    } catch (_err) {
      return value.split("?")[0].split("#")[0];
    }
  };

  const ACTION_STEP_ID_MAP = {
    "/ui/matches": "screening_queue",
    "/ui/screenings/candidate-batch": "screening_candidate_batch",
    "/ui/screenings/archive": "screening_archive",
    "/ui/screenings/delete": "screening_delete",
    "/ui/reviews/assign": "review_assign",
    "/ui/reviews/resolve": "review_resolve",
    "/ui/reviews/approve-level-1": "review_approve_level_1",
    "/ui/reviews/approve-level-2": "review_approve_level_2",
    "/ui/reviews/override": "review_override",
    "/ui/reviews/finalize": "review_finalize",
    "/ui/reviews/report-bias": "review_report_bias",
    "/ui/reviews/requirement-label": "review_requirement_label",
    "/ui/reviews/false-negative-feedback": "review_false_negative_feedback",
    "/ui/jobs": "jobs_create",
    "/ui/jobs/generate": "jobs_generate",
    "/ui/jobs/edit": "jobs_edit",
    "/ui/jobs/archive": "jobs_archive",
    "/ui/jobs/delete": "jobs_delete",
    "/ui/candidates": "candidates_create",
    "/ui/candidates/generate-resume": "candidates_generate_resume",
    "/ui/candidates/generate": "candidates_generate",
    "/ui/candidates/upload": "candidates_upload",
    "/ui/candidates/edit": "candidates_edit",
    "/ui/candidates/archive": "candidates_archive",
    "/ui/candidates/delete": "candidates_archive_by_id",
    "/ui/candidates/purge": "candidates_purge",
    "/ui/candidate/apply": "candidate_apply",
    "/ui/candidate/upload": "candidate_upload_resume",
    "/ui/candidate/auto-review": "candidate_auto_review",
    "/ui/candidate/auto-review/decision": "candidate_auto_review_decision",
    "/ui/candidate/auto-review/decision-per-job": "candidate_auto_review_decision_per_job",
    "/ui/candidate/applications/appeal": "candidate_application_appeal",
    "/ui/top-candidates": "top_candidates_run",
  };

  const resolveActionStepId = (actionPath, fallback = "form") => {
    const path = canonicalPath(actionPath);
    if (path && ACTION_STEP_ID_MAP[path]) {
      return ACTION_STEP_ID_MAP[path];
    }
    if (path) {
      return sanitizeStepId(path.replace(/^\/+/, "").replace(/\//g, "_"), fallback);
    }
    return sanitizeStepId(fallback, fallback);
  };

  const resolveElementStepId = (element, fallback = "action") => {
    if (!(element instanceof Element)) {
      return sanitizeStepId(fallback, fallback);
    }
    const ownStep = sanitizeText(element.getAttribute("data-step-id") || "", 120);
    if (ownStep) {
      return sanitizeStepId(ownStep, fallback);
    }
    const parentWithStep = element.closest("[data-step-id]");
    if (parentWithStep) {
      const inherited = sanitizeText(parentWithStep.getAttribute("data-step-id") || "", 120);
      if (inherited) {
        return sanitizeStepId(inherited, fallback);
      }
    }
    return sanitizeStepId(fallback, fallback);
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
      const navStepId =
        resolveElementStepId(navLink, "") ||
        resolveActionStepId(navLink.getAttribute("href"), "nav_link");
      enqueue(isBreadcrumb ? "breadcrumb_click" : "nav_click", {
        step_id: navStepId,
      });
    }

    const action = target.closest("button,[role='button'],a");
    if (action) {
      const actionLabel = sanitizeText(action.textContent || action.getAttribute("aria-label") || "action", 80);
      let actionStepId = resolveElementStepId(action, "");
      if (!actionStepId) {
        const actionForm = action.closest("form");
        if (actionForm) {
          actionStepId = `${resolveActionStepId(actionForm.getAttribute("action"), "form")}_click`;
        } else if (action instanceof HTMLAnchorElement) {
          actionStepId = `${resolveActionStepId(action.getAttribute("href"), "link")}_click`;
        } else if (actionLabel) {
          actionStepId = sanitizeStepId(actionLabel, "action_click");
        }
      }
      enqueue("next_action_clicked", { step_id: actionStepId || "action_click" });
    }
  }, true);

  document.addEventListener("keydown", (event) => {
    if (event.key === "Tab" || event.key === "Enter" || event.key === " ") {
      trackFirstAction("keyboard");
    }
    if (event.key === "Enter") {
      const target = event.target;
      if (target instanceof HTMLInputElement && target.matches("[data-command-search]")) {
        const query = sanitizeText(target.value, 160);
        enqueue("search_submit", {
          step_id: "command_palette_search",
          entity_type: "navigation",
          metadata: {
            query,
            route,
          },
        });
      }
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
    const actionStepBase = resolveActionStepId(form.getAttribute("action"), "form");
    enqueue("form_start", {
      step_id: `${actionStepBase}_start`,
    });
  });

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) {
      return;
    }
    const actionStepBase = resolveActionStepId(form.getAttribute("action"), "form");
    if (submittedFormIds.has(form)) {
      enqueue("repeat_action", {
        step_id: `${actionStepBase}_repeat`,
      });
      return;
    }
    submittedFormIds.add(form);
    const actionPath = sanitizeText(form.getAttribute("action") || route, 120);
    enqueue("form_submit", {
      step_id: `${actionStepBase}_submit`,
    });
    if (form.getAttribute("data-search-form") === "true") {
      const searchInput = form.querySelector("[data-command-search]");
      const query = sanitizeText(searchInput instanceof HTMLInputElement ? searchInput.value : "", 160);
      enqueue("search_submit", {
        step_id: "command_palette_search",
        entity_type: "navigation",
        metadata: {
          query,
          route,
        },
      });
    }
    if (whySummaryEnabled && whySummaryExperimentEnabled && isReviewDecisionAction(actionPath)) {
      const stepId = actionStepBase || "review_action";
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

  const observedEmptyStateIds = new Set();
  document.querySelectorAll("[data-empty-state-id]").forEach((node) => {
    const stateId = sanitizeStepId(node.getAttribute("data-empty-state-id") || "empty_state", "empty_state");
    if (observedEmptyStateIds.has(stateId)) {
      return;
    }
    observedEmptyStateIds.add(stateId);
    enqueue("empty_state_viewed", {
      step_id: stateId,
      metadata: { message: sanitizeText(node.textContent || "", 220) },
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
    if (!emptyStateMatchers.some((needle) => text.includes(needle))) {
      return;
    }
    const fallbackStateId = sanitizeStepId(`empty_${text.slice(0, 40)}`, "empty_state");
    if (observedEmptyStateIds.has(fallbackStateId)) {
      return;
    }
    observedEmptyStateIds.add(fallbackStateId);
    enqueue("empty_state_viewed", {
      step_id: fallbackStateId,
      metadata: { message: text },
    });
  });

  const rageStateStorageKey = "hirewise_ui_rage_state";
  const readRageState = () => {
    try {
      const raw = window.sessionStorage.getItem(rageStateStorageKey);
      if (!raw) {
        return { count: 0, target: "", lastAt: 0 };
      }
      const parsed = JSON.parse(raw);
      return {
        count: Number.isFinite(parsed?.count) ? Number(parsed.count) : 0,
        target: sanitizeText(parsed?.target || "", 80),
        lastAt: Number.isFinite(parsed?.lastAt) ? Number(parsed.lastAt) : 0,
      };
    } catch (_err) {
      return { count: 0, target: "", lastAt: 0 };
    }
  };

  const writeRageState = (nextState) => {
    try {
      window.sessionStorage.setItem(
        rageStateStorageKey,
        JSON.stringify({
          count: Number.isFinite(nextState?.count) ? Number(nextState.count) : 0,
          target: sanitizeText(nextState?.target || "", 80),
          lastAt: Number.isFinite(nextState?.lastAt) ? Number(nextState.lastAt) : 0,
        }),
      );
    } catch (_err) {
      // Best-effort only; telemetry should never block primary flows.
    }
  };

  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target.closest("button,a,[role='button']") : null;
    if (!target) {
      return;
    }
    const label = sanitizeText(target.textContent || target.getAttribute("aria-label") || "target", 80);
    const now = Date.now();
    const previous = readRageState();
    const isSameTarget = label && previous.target === label;
    const isRapidRepeat = isSameTarget && now - previous.lastAt <= 1000;
    const nextCount = isRapidRepeat ? previous.count + 1 : 1;
    writeRageState({
      count: nextCount,
      target: label,
      lastAt: now,
    });

    if (nextCount >= 3) {
      enqueue("rage_click", {
        step_id: label.toLowerCase() || "target",
        metadata: { clicks: nextCount },
      });
      writeRageState({
        count: 0,
        target: label,
        lastAt: now,
      });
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
