"use strict";

(() => {
  const readWorkspaceConfig = () => {
    const node = document.getElementById("admin-workspace-config");
    if (!node) {
      return { agent_meta: {}, agent_order: [], ui_focus: "" };
    }
    try {
      const parsed = JSON.parse(node.textContent || "{}");
      return {
        agent_meta: parsed && typeof parsed.agent_meta === "object" && parsed.agent_meta ? parsed.agent_meta : {},
        agent_order: Array.isArray(parsed?.agent_order) ? parsed.agent_order : [],
        ui_focus: typeof parsed?.ui_focus === "string" ? parsed.ui_focus : "",
      };
    } catch (_err) {
      return { agent_meta: {}, agent_order: [], ui_focus: "" };
    }
  };

  const config = readWorkspaceConfig();

  const statusRoot = document.getElementById("screening-status");
  const resultRoot = document.getElementById("screening-result");
  const steps = document.querySelectorAll(".pipeline-step");
  const queueBacklog = document.getElementById("queue-backlog");
  const candidateIdsSelect = document.getElementById("candidate-ids-select");
  const candidateSelectionCount = document.getElementById("candidate-selection-count");
  const jobIdsSelect = document.getElementById("job-ids-select");
  const jobSelectionCount = document.getElementById("job-selection-count");
  const screeningListRoot = document.getElementById("screening-list-root");
  const screeningList = document.getElementById("screening-list");
  const deliberationFeed = document.getElementById("screening-deliberation-feed");
  const deliberationPhaseChips = Array.from(document.querySelectorAll(".deliberation-chip[data-phase]"));
  const screeningRows = () => Array.from(document.querySelectorAll(".screening-row"));
  const listPollIntervalMs = 2500;
  const detailPollIntervalMs = 3000;
  const timelinePollIntervalMs = 2500;
  const timelineMaxFeedItems = 240;
  let detailPollTimer = null;
  let listPollTimer = null;
  let timelinePollTimer = null;
  let timelineReconnectTimer = null;
  let timelineReconnectDelayMs = 1000;
  let timelineEventSource = null;
  let timelineCursor = 0;
  const seenTimelineSeq = new Set();
  let selectedScreeningId = null;

  const initialScreeningId = Number.parseInt(statusRoot?.dataset.selectedScreeningId || "", 10);
  if (Number.isFinite(initialScreeningId)) {
    selectedScreeningId = initialScreeningId;
  }

  const clearSteps = () => {
    steps.forEach((el) => el.classList.remove("active", "done"));
  };

  const agentMeta = config.agent_meta || {};
  const agentOrder = Array.isArray(config.agent_order) ? config.agent_order : [];

  const updateSteps = (stage, status) => {
    const stageIndex = agentOrder.indexOf(stage);
    if (stageIndex < 0) {
      return;
    }
    steps.forEach((el) => {
      const idx = agentOrder.indexOf(el.dataset.step);
      if (status === "FAILED") {
        if (idx <= stageIndex) {
          el.classList.add("active");
        }
        return;
      }
      if (idx < stageIndex) {
        el.classList.add("done");
      } else if (idx === stageIndex) {
        el.classList.add("active");
      }
    });
  };

  const statusText = document.getElementById("screening-status-text");
  const stageText = document.getElementById("screening-stage-text");
  const processingText = document.getElementById("screening-processing-text");
  const targetText = document.getElementById("screening-target-text");
  const elapsedText = document.getElementById("screening-elapsed-text");
  const updatedText = document.getElementById("screening-updated-text");
  const errorText = document.getElementById("screening-error");

  const parseIntOrNull = (value) => {
    const parsed = Number.parseInt(String(value || ""), 10);
    return Number.isFinite(parsed) ? parsed : null;
  };

  const normalizeStatus = (value) => String(value || "").toLowerCase();

  const updateMultiSelectCount = (selectNode, labelNode, singularLabel) => {
    if (!(selectNode instanceof HTMLSelectElement) || !(labelNode instanceof HTMLElement)) {
      return;
    }
    const count = Array.from(selectNode.selectedOptions || []).length;
    const plural = count === 1 ? singularLabel : `${singularLabel}s`;
    labelNode.textContent = `Selected: ${count} ${plural}`;
  };

  const attachMultiSelectCount = (selectNode, labelNode, singularLabel) => {
    if (!(selectNode instanceof HTMLSelectElement) || !(labelNode instanceof HTMLElement)) {
      return;
    }
    const render = () => updateMultiSelectCount(selectNode, labelNode, singularLabel);
    render();
    selectNode.addEventListener("change", render);
  };

  const parseTime = (value) => {
    if (!value) {
      return null;
    }
    const parsed = Date.parse(value);
    return Number.isNaN(parsed) ? null : parsed;
  };

  const formatDuration = (ms) => {
    if (!Number.isFinite(ms) || ms <= 0) {
      return "-";
    }
    const totalSeconds = Math.floor(ms / 1000);
    const minutes = Math.floor(totalSeconds / 60);
    const seconds = totalSeconds % 60;
    if (minutes <= 0) {
      return `${seconds}s`;
    }
    return `${minutes}m ${seconds}s`;
  };

  const stageLabel = (stage) => {
    const meta = agentMeta[stage];
    if (meta && meta.label) {
      return meta.label;
    }
    if (!stage) {
      return "-";
    }
    return stage.replaceAll("_", " ");
  };

  const stageDetail = (stage) => {
    const meta = agentMeta[stage];
    if (meta && meta.role) {
      return meta.role;
    }
    if (!stage) {
      return "-";
    }
    return "Processing.";
  };

  const phaseLabel = (phase) => {
    const normalized = String(phase || "").trim().toLowerCase();
    if (normalized === "initial_analysis") {
      return "Initial analysis";
    }
    if (normalized === "challenge_rebuttal") {
      return "Challenges & rebuttals";
    }
    if (normalized === "score_revision") {
      return "Score revisions";
    }
    if (normalized === "consensus") {
      return "Consensus";
    }
    if (normalized === "pipeline") {
      return "Pipeline";
    }
    if (normalized === "error") {
      return "Degraded";
    }
    return normalized || "Timeline";
  };

  const clearTimelineTimers = () => {
    if (timelinePollTimer) {
      clearTimeout(timelinePollTimer);
      timelinePollTimer = null;
    }
    if (timelineReconnectTimer) {
      clearTimeout(timelineReconnectTimer);
      timelineReconnectTimer = null;
    }
  };

  const closeTimelineStream = () => {
    clearTimelineTimers();
    if (timelineEventSource) {
      timelineEventSource.close();
      timelineEventSource = null;
    }
  };

  const setActiveDeliberationPhase = (phase) => {
    const normalized = String(phase || "").trim().toLowerCase();
    deliberationPhaseChips.forEach((chip) => {
      const chipPhase = String(chip.dataset.phase || "").trim().toLowerCase();
      chip.classList.toggle("is-active", !!normalized && chipPhase === normalized);
    });
  };

  const resetDeliberationFeed = (message) => {
    seenTimelineSeq.clear();
    timelineCursor = 0;
    setActiveDeliberationPhase("");
    if (!deliberationFeed) {
      return;
    }
    deliberationFeed.textContent = "";
    const placeholder = document.createElement("li");
    placeholder.className = "muted";
    placeholder.textContent = message || "Live deliberation events will appear here when available.";
    deliberationFeed.appendChild(placeholder);
  };

  const summarizeTimelineEvent = (entry) => {
    const payload = entry && typeof entry.payload === "object" && entry.payload ? entry.payload : {};
    const eventType = String(entry?.event_type || "").toLowerCase();
    if (eventType === "round_started") {
      const roundIndex = Number.parseInt(String(payload.round_index || ""), 10);
      return Number.isFinite(roundIndex) ? `Round ${roundIndex} started` : "Round started";
    }
    if (eventType === "agent_assessment") {
      const score = Number(payload.score);
      const confidence = Number(payload.confidence);
      const scoreText = Number.isFinite(score) ? score.toFixed(2) : "-";
      const confidenceText = Number.isFinite(confidence) ? confidence.toFixed(2) : "-";
      return `Assessment submitted · score ${scoreText} · confidence ${confidenceText}`;
    }
    if (eventType === "challenge") {
      return String(payload.challenge_text || "Challenge raised");
    }
    if (eventType === "rebuttal") {
      const resolution = String(payload.resolution || "").toUpperCase();
      const rebuttalText = String(payload.rebuttal_text || "Rebuttal submitted");
      return resolution ? `${rebuttalText} (${resolution})` : rebuttalText;
    }
    if (eventType === "score_revision") {
      const previousScore = Number(payload.previous_score);
      const newScore = Number(payload.new_score);
      const previousConfidence = Number(payload.previous_confidence);
      const newConfidence = Number(payload.new_confidence);
      const scoreText = Number.isFinite(previousScore) && Number.isFinite(newScore)
        ? `${previousScore.toFixed(2)} -> ${newScore.toFixed(2)}`
        : "updated";
      const confidenceText = Number.isFinite(previousConfidence) && Number.isFinite(newConfidence)
        ? `${previousConfidence.toFixed(2)} -> ${newConfidence.toFixed(2)}`
        : "updated";
      return `Score ${scoreText} · confidence ${confidenceText}`;
    }
    if (eventType === "consensus") {
      const decision = String(payload.decision || "").toUpperCase();
      const confidence = Number(payload.confidence);
      const confidenceText = Number.isFinite(confidence) ? confidence.toFixed(2) : "-";
      const prefix = decision ? `Consensus ${decision}` : "Consensus published";
      return `${prefix} · confidence ${confidenceText}`;
    }
    if (eventType === "signed_package_ready") {
      return `Signed package ready · decision ${String(payload.decision || "-").toUpperCase()}`;
    }
    if (eventType === "stage_marker") {
      return `Pipeline stage updated to ${String(payload.stage || "-").replaceAll("_", " ")}`;
    }
    if (eventType === "degraded") {
      return String(payload.error || payload.reason || "Deliberation degraded and escalated");
    }
    return String(payload.summary || "Timeline event");
  };

  const appendTimelineEntry = (entry) => {
    if (!deliberationFeed || !entry || typeof entry !== "object") {
      return;
    }

    const parsedSeq = Number.parseInt(String(entry.seq || ""), 10);
    if (Number.isFinite(parsedSeq)) {
      if (seenTimelineSeq.has(parsedSeq)) {
        return;
      }
      seenTimelineSeq.add(parsedSeq);
      timelineCursor = Math.max(timelineCursor, parsedSeq);
    }

    const placeholder = deliberationFeed.querySelector(".muted");
    if (placeholder) {
      placeholder.remove();
    }

    const phase = String(entry.phase || "").trim().toLowerCase();
    const eventType = String(entry.event_type || "event").trim().toLowerCase();
    const actor = String(entry.agent_id || "").trim();
    const target = String(entry.target_agent || "").trim();
    const ts = entry.created_at ? new Date(String(entry.created_at)).toLocaleTimeString() : new Date().toLocaleTimeString();

    const row = document.createElement("li");
    row.className = "deliberation-entry";
    row.dataset.phase = phase;
    row.dataset.eventType = eventType;

    // Phase transition divider for round_started events.
    if (eventType === "round_started" && entry.round_index) {
      row.classList.add("deliberation-phase-divider");
    }

    const meta = document.createElement("p");
    meta.className = "deliberation-entry-meta";
    const actorBits = [];
    if (actor) {
      const agentRole = entry.agent_role || "";
      actorBits.push(agentRole ? `${actor} (${agentRole})` : actor);
    }
    if (target) {
      actorBits.push(`\u2192 ${target}`);
    }
    const actorLabel = actorBits.length ? ` \u00b7 ${actorBits.join(" ")}` : "";
    const progressLabel = entry.phase_progress ? ` [${entry.phase_progress}]` : "";
    meta.textContent = `${ts} \u00b7 ${phaseLabel(phase)} \u00b7 ${eventType.replaceAll("_", " ")}${actorLabel}${progressLabel}`;

    const body = document.createElement("p");
    body.className = "deliberation-entry-body";
    body.textContent = summarizeTimelineEvent(entry);

    row.appendChild(meta);
    row.appendChild(body);

    // Severity badge for challenges.
    if (entry.severity) {
      const badge = document.createElement("span");
      badge.className = `severity-badge severity-${String(entry.severity).toLowerCase()}`;
      badge.textContent = String(entry.severity).toUpperCase();
      meta.appendChild(document.createTextNode(" "));
      meta.appendChild(badge);
    }

    // Resolution badge for rebuttals.
    if (entry.resolution) {
      const badge = document.createElement("span");
      const res = String(entry.resolution).toLowerCase();
      badge.className = `resolution-badge resolution-${res}`;
      badge.textContent = String(entry.resolution).toUpperCase();
      meta.appendChild(document.createTextNode(" "));
      meta.appendChild(badge);
    }

    // Score snapshot for assessments and revisions.
    if (typeof entry.score_snapshot === "number" || typeof entry.new_score === "number") {
      const scoreEl = document.createElement("p");
      scoreEl.className = "deliberation-entry-score";
      if (typeof entry.score_delta === "number") {
        const deltaSign = entry.score_delta >= 0 ? "+" : "";
        scoreEl.textContent = `Score: ${Number(entry.original_score).toFixed(2)} \u2192 ${Number(entry.new_score).toFixed(2)} (${deltaSign}${Number(entry.score_delta).toFixed(3)})`;
      } else if (typeof entry.score_snapshot === "number") {
        scoreEl.textContent = `Score: ${Number(entry.score_snapshot).toFixed(2)}` + (typeof entry.confidence_snapshot === "number" ? ` · Confidence: ${Number(entry.confidence_snapshot).toFixed(2)}` : "");
      }
      row.appendChild(scoreEl);
    }

    // Consensus decision highlight.
    if (eventType === "consensus" && entry.decision) {
      row.classList.add(`consensus-${String(entry.decision).toLowerCase()}`);
      const decisionEl = document.createElement("p");
      decisionEl.className = "deliberation-entry-decision";
      decisionEl.textContent = `Decision: ${String(entry.decision).toUpperCase()} (confidence: ${Number(entry.confidence || 0).toFixed(2)})`;
      row.appendChild(decisionEl);
    }

    deliberationFeed.appendChild(row);
    setActiveDeliberationPhase(phase);

    while (deliberationFeed.children.length > timelineMaxFeedItems) {
      deliberationFeed.removeChild(deliberationFeed.firstElementChild);
    }
  };

  const parseEventPayload = (raw) => {
    if (typeof raw !== "string" || !raw.trim()) {
      return null;
    }
    try {
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : null;
    } catch (_err) {
      return null;
    }
  };

  const scheduleTimelinePoll = () => {
    if (timelinePollTimer) {
      clearTimeout(timelinePollTimer);
    }
    timelinePollTimer = setTimeout(() => {
      if (selectedScreeningId) {
        pollTimelineOnce(selectedScreeningId);
      }
    }, timelinePollIntervalMs);
  };

  const pollTimelineOnce = async (screeningId) => {
    try {
      const response = await fetch(`/api/screenings/${screeningId}/timeline?after_seq=${timelineCursor}&limit=200`);
      if (!response.ok) {
        return;
      }
      const payload = await response.json();
      const items = Array.isArray(payload.items) ? payload.items : [];
      items.forEach((item) => appendTimelineEntry(item));
    } catch (_err) {
      // Poll fallback is best-effort only.
    } finally {
      scheduleTimelinePoll();
    }
  };

  const startTimelineFallbackPolling = (screeningId) => {
    closeTimelineStream();
    pollTimelineOnce(screeningId);
  };

  const scheduleTimelineReconnect = (screeningId) => {
    if (!selectedScreeningId || selectedScreeningId !== screeningId) {
      return;
    }
    if (timelineReconnectTimer) {
      clearTimeout(timelineReconnectTimer);
    }
    timelineReconnectTimer = setTimeout(() => {
      connectTimelineStream(screeningId);
    }, timelineReconnectDelayMs);
    timelineReconnectDelayMs = Math.min(timelineReconnectDelayMs * 2, 12000);
  };

  const connectTimelineStream = (screeningId) => {
    if (!selectedScreeningId || selectedScreeningId !== screeningId) {
      return;
    }
    if (typeof window.EventSource !== "function") {
      startTimelineFallbackPolling(screeningId);
      return;
    }
    closeTimelineStream();

    const streamUrl = `/api/screenings/${screeningId}/timeline/stream?after_seq=${timelineCursor}`;
    const source = new window.EventSource(streamUrl);
    timelineEventSource = source;

    const handleMessage = (evt) => {
      const parsed = parseEventPayload(evt.data);
      if (!parsed) {
        return;
      }
      appendTimelineEntry(parsed);
    };

    const trackedTypes = [
      "round_started",
      "agent_assessment",
      "challenge",
      "rebuttal",
      "score_revision",
      "consensus",
      "signed_package_ready",
      "stage_marker",
      "degraded",
      "heartbeat",
    ];
    trackedTypes.forEach((eventType) => source.addEventListener(eventType, handleMessage));
    source.onmessage = handleMessage;
    source.onopen = () => {
      timelineReconnectDelayMs = 1000;
    };
    source.onerror = () => {
      if (timelineEventSource) {
        timelineEventSource.close();
        timelineEventSource = null;
      }
      scheduleTimelineReconnect(screeningId);
    };
  };

  const loadTimelineAndSubscribe = async (screeningId) => {
    resetDeliberationFeed("Loading deliberation timeline...");
    try {
      const response = await fetch(`/api/screenings/${screeningId}/timeline?after_seq=0&limit=200`);
      if (response.ok) {
        const payload = await response.json();
        const items = Array.isArray(payload.items) ? payload.items : [];
        items.forEach((item) => appendTimelineEntry(item));
      }
    } catch (_err) {
      resetDeliberationFeed("Timeline unavailable. Retrying live stream...");
    }
    connectTimelineStream(screeningId);
  };

  const setRowReviewState = (container, data) => {
    if (!container) {
      return;
    }
    container.textContent = "";
    const chip = document.createElement("span");
    if (data.needs_human_review) {
      chip.className = "review-chip review-chip--open";
      chip.textContent = "Needs Human Review";
    } else if (data.review_status === "RESOLVED") {
      chip.className = "review-chip review-chip--resolved";
      chip.textContent = "Review Resolved";
    } else {
      chip.className = "review-chip review-chip--none";
      chip.textContent = "No Review";
    }
    container.appendChild(chip);
  };

  const updateScreeningRow = (row, data) => {
    if (!row || !data) {
      return;
    }
    const statusValue = data.status || "UNKNOWN";
    const statusEl = row.querySelector("[data-screening-status]");
    if (statusEl) {
      statusEl.textContent = statusValue;
      statusEl.className = `status-pill status-${normalizeStatus(statusValue)}`;
    }
    const stageEl = row.querySelector("[data-screening-stage]");
    if (stageEl) {
      stageEl.textContent = stageLabel(data.stage || "");
    }
    const finalActionEl = row.querySelector("[data-screening-final-action]");
    if (finalActionEl) {
      finalActionEl.textContent = data.final_action || "-";
    }
    const reviewStateEl = row.querySelector("[data-screening-review-state]");
    setRowReviewState(reviewStateEl, data);
  };

  const updateLiveStatus = (data) => {
    if (!data) {
      return;
    }
    const status = data.status || "UNKNOWN";
    const stage = data.stage || "";
    if (statusText) {
      statusText.textContent = status;
      statusText.className = `status-pill status-${normalizeStatus(status)}`;
    }
    if (stageText) {
      stageText.textContent = stageLabel(stage);
    }
    if (processingText) {
      processingText.textContent = stageDetail(stage);
    }
    if (targetText) {
      const jobLabel = data.job_id ? `Job ${data.job_id}` : "Job -";
      const candidateLabel = data.candidate_display
        ? `Candidate ${data.candidate_display}`
        : (data.candidate_id ? `Candidate ${data.candidate_id}` : "Candidate -");
      targetText.textContent = `${jobLabel} · ${candidateLabel}`;
    }
    if (elapsedText) {
      const created = parseTime(data.created_at);
      const started = parseTime(data.started_at);
      const finished = parseTime(data.finished_at);
      const now = Date.now();
      let elapsed = 0;
      if (status === "SUCCEEDED" || status === "FAILED") {
        if (started && finished) {
          elapsed = finished - started;
        } else if (created && finished) {
          elapsed = finished - created;
        }
      } else if (status === "RUNNING") {
        elapsed = now - (started || created || now);
      } else if (status === "QUEUED") {
        elapsed = now - (created || now);
      }
      elapsedText.textContent = formatDuration(elapsed);
    }
    if (updatedText) {
      updatedText.textContent = new Date().toLocaleTimeString();
    }
    if (errorText) {
      errorText.textContent = status === "FAILED" ? data.error || "Screening failed." : "";
    }
  };

  const renderScreeningResult = (data) => {
    if (!resultRoot) {
      return;
    }
    if (data.status === "SUCCEEDED" && data.result) {
      const result = data.result.screening_result || {};
      resultRoot.textContent = "";
      const grid = document.createElement("div");
      grid.className = "result-grid";

      const makeItem = (label, value, valueClass) => {
        const wrapper = document.createElement("div");
        const labelEl = document.createElement("p");
        labelEl.className = "label";
        labelEl.textContent = label;
        const valueEl = document.createElement("p");
        if (valueClass) {
          valueEl.className = valueClass;
        }
        valueEl.textContent = String(value);
        wrapper.appendChild(labelEl);
        wrapper.appendChild(valueEl);
        return wrapper;
      };

      grid.appendChild(makeItem("Decision", result.action || "-", "decision"));
      grid.appendChild(makeItem("Score", result.score ?? "-", ""));
      grid.appendChild(makeItem("Escalate", result.should_escalate ?? "-", ""));

      const explanationLabel = document.createElement("p");
      explanationLabel.className = "label";
      explanationLabel.textContent = "Explanation";
      const explanationText = document.createElement("p");
      explanationText.textContent = result.explanation || "";

      resultRoot.appendChild(grid);
      resultRoot.appendChild(explanationLabel);
      resultRoot.appendChild(explanationText);

      const trace = result.reasoning_trace || {};
      if (Array.isArray(trace.agentic_trace) && trace.agentic_trace.length) {
        const traceLabel = document.createElement("p");
        traceLabel.className = "label";
        traceLabel.textContent = "Agentic Trace";
        const traceList = document.createElement("ul");
        traceList.className = "agentic-trace";
        trace.agentic_trace.forEach((entry) => {
          const item = document.createElement("li");
          const agent = entry.agent_name || entry.agent_id || "agent";
          const summary = entry.summary || "";
          item.textContent = `${agent}: ${summary}`;
          traceList.appendChild(item);
        });
        resultRoot.appendChild(traceLabel);
        resultRoot.appendChild(traceList);
      }
      return;
    }
    if (data.status === "FAILED") {
      resultRoot.textContent = data.error || "Screening failed.";
      return;
    }
    resultRoot.textContent = "Screening is in progress.";
  };

  const scheduleDetailPoll = () => {
    if (detailPollTimer) {
      clearTimeout(detailPollTimer);
    }
    detailPollTimer = setTimeout(pollSelectedScreening, detailPollIntervalMs);
  };

  const pollSelectedScreening = async () => {
    if (!selectedScreeningId) {
      return;
    }
    const screeningId = selectedScreeningId;
    try {
      const response = await fetch(`/api/screenings/${screeningId}?include_result=1`);
      const data = await response.json();
      if (screeningId !== selectedScreeningId) {
        return;
      }
      if (!response.ok) {
        const message = data?.detail?.message || data?.message;
        if (resultRoot) {
          resultRoot.textContent = message || "Failed to load screening status.";
        }
        return;
      }
      clearSteps();
      updateLiveStatus(data);
      updateSteps(data.stage, data.status);
      renderScreeningResult(data);
      const selectedRow = document.querySelector(`.screening-row[data-screening-id="${screeningId}"]`);
      if (selectedRow) {
        updateScreeningRow(selectedRow, data);
      }
    } catch (_err) {
      if (resultRoot) {
        resultRoot.textContent = "Failed to load screening status.";
      }
    } finally {
      scheduleDetailPoll();
    }
  };

  const applyRowSelection = (screeningId) => {
    closeTimelineStream();
    selectedScreeningId = screeningId;
    if (statusRoot) {
      statusRoot.dataset.selectedScreeningId = String(screeningId);
    }
    screeningRows().forEach((row) => {
      const rowId = parseIntOrNull(row.dataset.screeningId);
      const isSelected = rowId === screeningId;
      row.classList.toggle("screening-row--selected", isSelected);
      const selectButton = row.querySelector("[data-screening-detail-button]");
      if (selectButton instanceof HTMLElement) {
        selectButton.classList.toggle("is-active", isSelected);
        selectButton.setAttribute("aria-pressed", isSelected ? "true" : "false");
      }
    });
    if (resultRoot) {
      resultRoot.textContent = "Loading screening status...";
    }
    loadTimelineAndSubscribe(screeningId);
    pollSelectedScreening();
  };

  const buildScreeningDetailUrl = (screeningId) => {
    const target = new URL(`/ui/admin/screenings/${screeningId}`, window.location.origin);
    const current = new URL(window.location.href);
    current.searchParams.forEach((value, key) => {
      if (key === "screening_id") {
        return;
      }
      target.searchParams.set(key, value);
    });
    return target.toString();
  };

  const navigateToScreeningDetail = (screeningId) => {
    window.location.href = buildScreeningDetailUrl(screeningId);
  };

  const attachDetailButtonHandlers = () => {
    const detailButtons = Array.from(document.querySelectorAll("[data-screening-detail-button]"));
    detailButtons.forEach((button) => {
      if (!(button instanceof HTMLElement)) {
        return;
      }
      const buttonScreeningId = parseIntOrNull(button.dataset.screeningDetailId);
      if (!buttonScreeningId) {
        return;
      }
      button.addEventListener("click", () => {
        navigateToScreeningDetail(buttonScreeningId);
      });
    });
  };

  const buildScreeningsPollQuery = () => {
    if (!screeningListRoot) {
      return null;
    }
    const params = new URLSearchParams();
    const pageSize = parseIntOrNull(screeningListRoot.dataset.screeningPageSize) || 10;
    const page = parseIntOrNull(screeningListRoot.dataset.screeningPage) || 1;
    const cursor = (screeningListRoot.dataset.screeningCursor || "").trim();
    const mode = (screeningListRoot.dataset.screeningMode || "offset").toLowerCase();

    params.set("page_size", String(pageSize));
    if (mode === "keyset") {
      params.set("page", "1");
      if (cursor) {
        params.set("cursor", cursor);
      }
    } else {
      params.set("page", String(page));
    }
    return params.toString();
  };

  const scheduleListPoll = () => {
    if (listPollTimer) {
      clearTimeout(listPollTimer);
    }
    listPollTimer = setTimeout(pollVisibleScreenings, listPollIntervalMs);
  };

  const pollVisibleScreenings = async () => {
    if (!screeningListRoot || !screeningList) {
      return;
    }
    const visibleRows = screeningRows();
    if (!visibleRows.length) {
      scheduleListPoll();
      return;
    }
    const query = buildScreeningsPollQuery();
    if (!query) {
      scheduleListPoll();
      return;
    }
    try {
      const response = await fetch(`/api/screenings?${query}`);
      if (!response.ok) {
        return;
      }
      const payload = await response.json();
      const items = Array.isArray(payload.items) ? payload.items : [];
      const byId = new Map();
      items.forEach((item) => byId.set(Number(item.id), item));
      visibleRows.forEach((row) => {
        const rowId = parseIntOrNull(row.dataset.screeningId);
        if (!rowId) {
          return;
        }
        const updated = byId.get(rowId);
        if (updated) {
          updateScreeningRow(row, updated);
        }
      });
    } catch (_err) {
      // Best-effort polling; UI remains usable when list polling fails.
    } finally {
      scheduleListPoll();
    }
  };

  const pollQueueBacklog = async () => {
    if (!queueBacklog) {
      return;
    }
    try {
      const response = await fetch("/api/queue");
      const data = await response.json();
      if (response.ok && data.available) {
        queueBacklog.textContent = data.backlog;
      } else {
        queueBacklog.textContent = "Unavailable";
      }
    } catch (_err) {
      queueBacklog.textContent = "Unavailable";
    }
    setTimeout(pollQueueBacklog, 5000);
  };

  pollQueueBacklog();
  attachDetailButtonHandlers();
  attachMultiSelectCount(candidateIdsSelect, candidateSelectionCount, "candidate");
  attachMultiSelectCount(jobIdsSelect, jobSelectionCount, "job");

  const updatePaginationLinks = () => {
    const links = document.querySelectorAll("a[data-page-param]");
    if (!links.length) {
      return;
    }
    links.forEach((link) => {
      const params = new URLSearchParams(window.location.search);
      const pageParam = link.dataset.pageParam;
      const pageValue = link.dataset.pageValue;
      const sizeParam = link.dataset.pageSizeParam;
      const sizeValue = link.dataset.pageSizeValue;

      if (pageParam && pageValue) {
        params.set(pageParam, pageValue);
      }
      if (sizeParam && sizeValue) {
        params.set(sizeParam, sizeValue);
      }

      const query = params.toString();
      link.href = query ? `/ui?${query}` : "/ui";
    });
  };

  updatePaginationLinks();

  (() => {
    const focusMap = {
      screenings: "section-screenings",
      reviews: "section-reviews",
    };
    const focus = String(config.ui_focus || "").trim();
    if (!focus || !focusMap[focus]) {
      return;
    }
    const node = document.getElementById(focusMap[focus]);
    if (!node) {
      return;
    }
    node.scrollIntoView({ block: "start", behavior: "smooth" });
  })();

  window.addEventListener("beforeunload", () => {
    closeTimelineStream();
  });

  if (!selectedScreeningId) {
    const firstRow = screeningRows()[0];
    selectedScreeningId = parseIntOrNull(firstRow?.dataset.screeningId || "");
  }
  if (selectedScreeningId) {
    applyRowSelection(selectedScreeningId);
  } else {
    resetDeliberationFeed("Select a screening to view deliberation events.");
  }
  if (screeningListRoot) {
    pollVisibleScreenings();
  }
})();
