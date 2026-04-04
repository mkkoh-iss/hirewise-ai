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
  const deliberationPhaseFilter = document.getElementById("deliberation-phase-filter");
  const deliberationAgentFilter = document.getElementById("deliberation-agent-filter");
  const deliberationSeverityFilter = document.getElementById("deliberation-severity-filter");
  const deliberationUnresolvedOnly = document.getElementById("deliberation-unresolved-only");
  const deliberationRevisionsOnly = document.getElementById("deliberation-revisions-only");
  const screeningRows = () => Array.from(document.querySelectorAll(".screening-row"));
  const hasScreeningDetailSurface = Boolean(statusRoot && deliberationFeed && resultRoot);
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
  const currentDetailScreeningStatus = () => {
    if (statusRoot?.dataset.screeningStatus) {
      return String(statusRoot.dataset.screeningStatus || "").trim().toUpperCase();
    }
    if (statusText?.textContent) {
      return String(statusText.textContent || "").trim().toUpperCase();
    }
    return "";
  };

  if (statusRoot && statusText?.textContent) {
    statusRoot.dataset.screeningStatus = String(statusText.textContent || "").trim().toUpperCase();
  }

  const parseIntOrNull = (value) => {
    const parsed = Number.parseInt(String(value || ""), 10);
    return Number.isFinite(parsed) ? parsed : null;
  };

  const normalizeStatus = (value) => String(value || "").toLowerCase();
  const terminalScreeningStatuses = new Set(["SUCCEEDED", "FAILED", "CANCELLED", "CANCELED"]);
  const isTerminalScreeningStatus = (value) => terminalScreeningStatuses.has(String(value || "").trim().toUpperCase());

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

  const operatorStageLabel = (stage) => {
    const normalized = String(stage || "").trim().toLowerCase();
    if (normalized === "job_requirement") {
      return "Role requirements check";
    }
    if (normalized === "resume_analysis") {
      return "Candidate profile check";
    }
    if (normalized === "matching") {
      return "Fit assessment";
    }
    if (normalized === "fairness") {
      return "Fairness check";
    }
    if (normalized === "explanation") {
      return "Decision summary";
    }
    if (normalized === "escalation") {
      return "Final review";
    }
    if (normalized === "verifier") {
      return "Verification check";
    }
    return stageLabel(stage);
  };

  const formatActionLabel = (value) => {
    const normalized = String(value || "").trim().toUpperCase();
    if (normalized === "ACCEPT") {
      return "Advance";
    }
    if (normalized === "ESCALATE") {
      return "Needs review";
    }
    if (normalized === "REJECT") {
      return "Do not advance";
    }
    return normalized ? normalized.replaceAll("_", " ") : "Pending";
  };

  const formatTimelineScore = (value) => {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) {
      return "-";
    }
    const normalized = numeric <= 1.0 ? numeric * 100.0 : numeric;
    return `${normalized.toFixed(1)}/100`;
  };

  const formatTimelineConfidence = (value) => {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) {
      return "-";
    }
    const normalized = numeric <= 1.0 ? numeric * 100.0 : numeric;
    return `${normalized.toFixed(1)}%`;
  };

  const formatScoreFromInlineSummary = (value) => {
    const numeric = Number(value);
    if (!Number.isFinite(numeric)) {
      return "";
    }
    const normalized = numeric <= 1.0 ? numeric * 100.0 : numeric;
    return `${normalized.toFixed(1)}/100`;
  };

  const toSentenceCase = (value) => {
    const trimmed = String(value || "").trim();
    if (!trimmed) {
      return "";
    }
    return `${trimmed.charAt(0).toUpperCase()}${trimmed.slice(1)}`;
  };

  const humanizeTimelineNote = (value) => {
    const note = String(value || "").trim();
    if (!note) {
      return "";
    }
    const normalized = note
      .toLowerCase()
      .replace(/[_-]+/g, " ")
      .replace(/[.]+/g, " ")
      .replace(/\s+/g, " ")
      .trim();
    const mappings = [
      ["ambiguous terms present", "Some job requirements are still ambiguous."],
      ["actionable insights", "Clarify what counts as actionable insights for this role."],
      ["business teams", "Clarify which business teams this role supports."],
      ["define metrics", "Confirm whether the role defines metrics or reports on them."],
      ["improve data quality", "Confirm whether the role owns data quality improvements."],
      ["support decision making across projects", "Confirm whether the role supports decision-making across projects."],
      ["resume analysis requires review", "Candidate profile details still need review."],
      ["exact total years beyond 4", "Total years of relevant experience beyond four years are not fully confirmed."],
      ["business analyst tenure length", "Business analyst tenure length is not fully confirmed."],
      ["school name not provided", "Education details are incomplete."],
      ["data analysis is implied", "Hands-on data analysis is implied but not explicitly confirmed."],
      ["dashboard development vs automation", "Clarify whether the work emphasized dashboard development or automation."],
      ["data quality ownership unclear", "Data quality ownership is unclear."],
      ["broad requirements ambiguity", "Some job requirements remain broad or ambiguous."],
      ["education signal present low weight", "Education evidence is present but carries low weight."],
      ["partial redaction limits verification", "Document redaction limits verification."],
      ["explanation requires review", "The decision summary still needs reviewer confirmation."],
      ["whether dashboard development was hands on or adjacent", "Confirm whether dashboard work was hands-on or adjacent."],
      ["depth of business stakeholder collaboration", "Depth of business stakeholder collaboration is unclear."],
      ["level of statistical analysis experience", "Level of statistical analysis experience is unclear."],
      ["fairness review required", "A fairness check is required before final action."],
      ["gpt arbitration", "Final review flagged the case for human review."],
      ["fairness gate passed for automation fairness risk is low so no mandatory human", "Fairness risk is low, but the case still needs review before final action."],
      ["evidence quality check raised concern", "Evidence quality needs review because some supporting details could not be verified."],
      ["mandatory skill verification is incomplete", "Mandatory skill verification is incomplete."],
      ["score consistency check raised concern", "Score consistency needs reviewer confirmation."],
      ["policy clamp applied when evidence is strong but materially ambiguous", "Review policy kept the case in manual review because the evidence is still materially ambiguous."],
      ["spec policy v1", "Current review policy guided this decision."],
      ["fairness auto escalate", "Fairness routing moved the case into review."],
    ];
    const mapped = mappings.find(([prefix]) => normalized.startsWith(prefix));
    if (mapped) {
      return mapped[1];
    }
    const cleaned = note.replace(/\s+/g, " ").trim().replace(/[_-]+/g, " ");
    const sentence = toSentenceCase(cleaned);
    return /[.!?]$/.test(sentence) ? sentence : `${sentence}.`;
  };

  const expandTimelineNotes = (rawText) => {
    const paragraphs = String(rawText || "")
      .split(/\n{2,}/)
      .flatMap((paragraph) => {
        const trimmed = paragraph.trim();
        if (!trimmed) {
          return [];
        }
        if (trimmed.includes("·")) {
          return trimmed
            .split("·")
            .map((item) => item.trim())
            .filter(Boolean);
        }
        return [trimmed];
      })
      .map((item) => humanizeTimelineNote(item))
      .filter(Boolean);
    return paragraphs.slice(0, 6);
  };

  const expandTimelineReasonCodes = (codes) => {
    if (!Array.isArray(codes) || !codes.length) {
      return [];
    }
    const seen = new Set();
    const sentences = [];
    codes.forEach((code) => {
      const normalizedCode = String(code || "").trim();
      if (!normalizedCode) {
        return;
      }
      const sentence = humanizeTimelineNote(normalizedCode);
      if (!sentence) {
        return;
      }
      const dedupeKey = sentence.toLowerCase();
      if (seen.has(dedupeKey)) {
        return;
      }
      seen.add(dedupeKey);
      sentences.push(sentence);
    });
    return sentences.slice(0, 6);
  };

  const summarizeAgentCheckpoint = (entry) => {
    const agentName = String(entry?.agent_name || entry?.agent_id || "").trim().toLowerCase();
    const summary = String(entry?.summary || "").trim();
    const summaryLower = summary.toLowerCase();
    const scoreMatch = summary.match(/score\s*=\s*([0-9.]+)/i);
    const actionMatch = summary.match(/action\s*=\s*([a-z_]+)/i);
    const fairMatch = summary.match(/fair\s*=\s*(true|false)/i);

    if (agentName.includes("requirements")) {
      return "Job requirements were extracted and checked against the role brief.";
    }
    if (agentName.includes("resume")) {
      return "Candidate profile details were extracted from the resume.";
    }
    if (agentName.includes("matching")) {
      const scoreText = scoreMatch ? formatScoreFromInlineSummary(scoreMatch[1]) : "";
      return scoreText
        ? `Fit assessment produced a score of ${scoreText}.`
        : "Fit assessment produced an overall score for the role.";
    }
    if (agentName.includes("fairness")) {
      if (fairMatch?.[1]?.toLowerCase() === "true") {
        return "Fairness check did not raise concerns that block automation.";
      }
      if (fairMatch?.[1]?.toLowerCase() === "false") {
        return "Fairness check raised concerns that need reviewer attention.";
      }
      return "Fairness check completed and updated the decision record.";
    }
    if (agentName.includes("explanation")) {
      return "A recruiter-ready decision summary was prepared.";
    }
    if (agentName.includes("escalation")) {
      const actionText = actionMatch ? formatActionLabel(actionMatch[1]) : "";
      return actionText
        ? `The screening was routed to ${actionText}.`
        : "Final review routing was recorded.";
    }
    if (summaryLower.includes("runtime=ok")) {
      return "A screening checkpoint completed successfully.";
    }
    const cleaned = humanizeTimelineNote(summary);
    return cleaned || "A screening checkpoint was recorded.";
  };

  const phaseLabel = (phase) => {
    const normalized = String(phase || "").trim().toLowerCase();
    if (normalized === "initial_analysis") {
      return "Initial analysis";
    }
    if (normalized === "challenge_round_1") {
      return "Challenge review";
    }
    if (normalized === "rebuttal_and_revision") {
      return "Revisions";
    }
    if (normalized === "conflict_resolution") {
      return "Issue resolution";
    }
    if (normalized === "consensus") {
      return "Final decision";
    }
    if (normalized === "pipeline") {
      return "Screening activity";
    }
    if (normalized === "analysis_runtime") {
      return "Screening activity";
    }
    if (normalized === "error") {
      return "Issue";
    }
    return normalized || "Activity";
  };

  const timelineEventLabel = (eventType) => {
    const normalized = String(eventType || "").trim().toLowerCase();
    if (normalized === "round_started") {
      return "Round started";
    }
    if (normalized === "agent_assessment") {
      return "Recommendation update";
    }
    if (normalized === "challenge") {
      return "Follow-up question";
    }
    if (normalized === "rebuttal") {
      return "Follow-up response";
    }
    if (normalized === "recommendation_revision") {
      return "Decision change";
    }
    if (normalized === "conflict_recorded") {
      return "Issue logged";
    }
    if (normalized === "conflict_resolved") {
      return "Issue resolved";
    }
    if (normalized === "consensus") {
      return "Final decision";
    }
    if (normalized === "verifier_persisted") {
      return "Supporting package saved";
    }
    if (normalized === "package_ready") {
      return "Supporting package ready";
    }
    if (normalized === "stage_marker") {
      return "Step started";
    }
    if (normalized === "stage_completed") {
      return "Step completed";
    }
    if (normalized === "degraded") {
      return "Issue raised";
    }
    if (normalized === "analysis_runtime") {
      return "Status update";
    }
    if (normalized === "analysis_runtime_summary") {
      return "Status update";
    }
    return "Update";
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
    placeholder.textContent = message || "Live screening updates will appear here when available.";
    deliberationFeed.appendChild(placeholder);
  };

  const summarizeTimelineEvent = (entry) => {
    const payload = entry && typeof entry.payload === "object" && entry.payload ? entry.payload : {};
    const eventType = String(entry?.event_type || "").toLowerCase();
    if (eventType === "round_started") {
      const roundIndex = Number.parseInt(String(payload.round_index || ""), 10);
      return Number.isFinite(roundIndex)
        ? `Follow-up review round ${roundIndex} started`
        : "Follow-up review started";
    }
    if (eventType === "agent_assessment") {
      return `Recommended next step recorded: ${formatActionLabel(payload.recommendation || payload.recommendation_snapshot)}`;
    }
    if (eventType === "challenge") {
      const challengeText = String(payload.challenge_text || "").trim();
      return challengeText || "A follow-up question was raised for review.";
    }
    if (eventType === "rebuttal") {
      const resolution = String(payload.resolution || "").toUpperCase();
      const rebuttalText = String(payload.rebuttal_text || "").trim();
      const prefix = rebuttalText || "A follow-up response was recorded.";
      return resolution ? `${prefix} Result: ${resolution}.` : prefix;
    }
    if (eventType === "recommendation_revision") {
      const previousRec = String(payload.previous_recommendation || "").toUpperCase();
      const newRec = String(payload.new_recommendation || "").toUpperCase();
      if (previousRec && newRec) {
        return `Recommended action changed from ${formatActionLabel(previousRec)} to ${formatActionLabel(newRec)}.`;
      }
      return "Recommended action was updated.";
    }
    if (eventType === "conflict_recorded") {
      const summary = String(payload.summary || "").trim();
      return summary ? `A review issue was logged: ${summary}` : "A review issue was logged.";
    }
    if (eventType === "conflict_resolved") {
      const summary = String(payload.summary || "").trim();
      return summary ? `A review issue was resolved: ${summary}` : "A review issue was resolved.";
    }
    if (eventType === "consensus") {
      const decision = String(payload.decision || "").toUpperCase();
      const confidenceText = formatTimelineConfidence(payload.confidence);
      const prefix = decision
        ? `Final decision recorded: ${formatActionLabel(decision)}`
        : "Final decision was recorded";
      return `${prefix} · Decision confidence ${confidenceText}`;
    }
    if (eventType === "verifier_persisted") {
      return "Verifier saved the supporting evidence package.";
    }
    if (eventType === "package_ready") {
      return `Supporting evidence package is ready · Recommended next step ${formatActionLabel(payload.decision)}`;
    }
    if (eventType === "stage_marker") {
      return `${operatorStageLabel(String(payload.stage || ""))} started.`;
    }
    if (eventType === "stage_completed") {
      const stageName = operatorStageLabel(String(payload.stage || ""));
      const bits = [`${stageName} completed.`];
      const score = Number(payload.score);
      if (Number.isFinite(score)) {
        bits.push(`Match score ${formatTimelineScore(score)}`);
      }
      const confidence = Number(payload.confidence);
      if (Number.isFinite(confidence)) {
        bits.push(`Decision confidence ${formatTimelineConfidence(confidence)}`);
      }
      return bits.join(" · ");
    }
    if (eventType === "degraded") {
      const reason = String(payload.error || payload.reason || "").trim();
      return reason
        ? `A screening issue was detected: ${reason}`
        : "The screening hit an issue and was sent to review.";
    }
    if (eventType === "analysis_runtime") {
      return "Screening progress was updated.";
    }
    if (eventType === "analysis_runtime_summary") {
      return "Screening progress was updated.";
    }
    const summary = humanizeTimelineNote(payload.summary || "");
    return summary || "Activity update.";
  };

  const applyTimelineFilters = () => {
    if (!deliberationFeed) {
      return;
    }
    const phaseValue = String(deliberationPhaseFilter?.value || "").trim().toLowerCase();
    const agentValue = String(deliberationAgentFilter?.value || "").trim().toLowerCase();
    const severityValue = String(deliberationSeverityFilter?.value || "").trim().toLowerCase();
    const unresolvedOnly = Boolean(deliberationUnresolvedOnly?.checked);
    const revisionsOnly = Boolean(deliberationRevisionsOnly?.checked);

    Array.from(deliberationFeed.querySelectorAll(".deliberation-entry")).forEach((row) => {
      if (!(row instanceof HTMLElement)) {
        return;
      }
      const rowPhase = String(row.dataset.phase || "").trim().toLowerCase();
      const rowAgent = String(row.dataset.agent || "").trim().toLowerCase();
      const rowSeverity = String(row.dataset.severity || "").trim().toLowerCase();
      const rowEventType = String(row.dataset.eventType || "").trim().toLowerCase();
      const rowUnresolved = row.dataset.unresolved === "true";
      const isRevision = rowEventType === "recommendation_revision";

      const matchesPhase = !phaseValue || rowPhase === phaseValue;
      const matchesAgent = !agentValue || rowAgent === agentValue;
      const matchesSeverity = !severityValue || rowSeverity === severityValue;
      const matchesUnresolved = !unresolvedOnly || rowUnresolved;
      const matchesRevision = !revisionsOnly || isRevision;
      row.hidden = !(matchesPhase && matchesAgent && matchesSeverity && matchesUnresolved && matchesRevision);
    });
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
    const actor = String(entry.speaker_agent || entry.agent_id || "").trim();
    const target = String(entry.target_agent || "").trim();
    const ts = entry.created_at ? new Date(String(entry.created_at)).toLocaleTimeString() : new Date().toLocaleTimeString();
    const payload = entry && typeof entry.payload === "object" && entry.payload ? entry.payload : {};
    const severity = String(entry.severity || payload.severity || "").trim();
    const resolution = String(entry.resolution || payload.resolution || "").trim();
    const unresolved = Boolean(
      entry.unresolved === true
      || payload.unresolved === true
      || (eventType === "conflict_recorded" && String(payload.unresolved || "").toLowerCase() === "true")
    );
    const evidenceRefs = Array.isArray(entry.evidence_refs)
      ? entry.evidence_refs
      : (Array.isArray(payload.evidence_refs) ? payload.evidence_refs : []);

    const row = document.createElement("li");
    row.className = "deliberation-entry";
    row.dataset.phase = phase;
    row.dataset.eventType = eventType;
    row.dataset.agent = actor.toLowerCase();
    row.dataset.targetAgent = target.toLowerCase();
    row.dataset.severity = severity.toLowerCase();
    row.dataset.unresolved = unresolved ? "true" : "false";

    // Phase transition divider for round_started events.
    if (eventType === "round_started" && payload.round_index) {
      row.classList.add("deliberation-phase-divider");
    }

    const meta = document.createElement("p");
    meta.className = "deliberation-entry-meta";
    const progressLabel = payload.phase_progress ? ` \u00b7 Progress ${payload.phase_progress}` : "";
    meta.textContent = `${ts} \u00b7 ${phaseLabel(phase)} \u00b7 ${timelineEventLabel(eventType)}${progressLabel}`;

    const body = document.createElement("p");
    body.className = "deliberation-entry-body";
    body.textContent = summarizeTimelineEvent(entry);

    row.appendChild(meta);
    row.appendChild(body);

    // Detail notes are derived from decrypted remarks first, then structured reason codes.
    const rawNotes = expandTimelineNotes(entry.raw_text || "");
    const reasonCodeNotes = expandTimelineReasonCodes(
      Array.isArray(entry.reason_codes)
        ? entry.reason_codes
        : (Array.isArray(payload.reason_codes) ? payload.reason_codes : [])
    );
    const noteSet = new Set();
    const detailNotes = [...rawNotes, ...reasonCodeNotes].filter((note) => {
      const dedupeKey = String(note || "").trim().toLowerCase();
      if (!dedupeKey || noteSet.has(dedupeKey)) {
        return false;
      }
      noteSet.add(dedupeKey);
      return true;
    }).slice(0, 6);
    if (detailNotes.length) {
      const remarksBlock = document.createElement("div");
      remarksBlock.className = "deliberation-entry-remarks";
      detailNotes.forEach((note) => {
        const p = document.createElement("p");
        p.textContent = note;
        remarksBlock.appendChild(p);
      });
      row.appendChild(remarksBlock);
    }

    // Severity badge for challenges.
    if (severity) {
      const badge = document.createElement("span");
      badge.className = `severity-badge severity-${severity.toLowerCase()}`;
      badge.textContent = severity.toUpperCase();
      meta.appendChild(document.createTextNode(" "));
      meta.appendChild(badge);
    }

    // Resolution badge for rebuttals.
    if (resolution) {
      const badge = document.createElement("span");
      const res = resolution.toLowerCase();
      badge.className = `resolution-badge resolution-${res}`;
      badge.textContent = resolution.toUpperCase();
      meta.appendChild(document.createTextNode(" "));
      meta.appendChild(badge);
    }

    // Recommendation snapshot for assessments and revisions.
    const recommendationSnapshot = String(entry.recommendation_snapshot || payload.recommendation_snapshot || payload.recommendation || "").trim();
    const previousRecommendation = String(entry.previous_recommendation || payload.previous_recommendation || "").trim();
    const newRecommendation = String(entry.new_recommendation || payload.new_recommendation || "").trim();
    if (recommendationSnapshot || newRecommendation) {
      const recEl = document.createElement("p");
      recEl.className = "deliberation-entry-score";
      if (previousRecommendation && newRecommendation) {
        recEl.textContent = `Recommended action: ${formatActionLabel(previousRecommendation)} \u2192 ${formatActionLabel(newRecommendation)}`;
      } else if (recommendationSnapshot) {
        recEl.textContent = `Recommended action: ${formatActionLabel(recommendationSnapshot)}`;
      }
      row.appendChild(recEl);
    }

    const scoreSnapshot = entry.score_snapshot ?? payload.score_snapshot;
    const confidenceSnapshot = entry.confidence_snapshot ?? payload.confidence_snapshot;
    if (Number.isFinite(Number(scoreSnapshot)) || Number.isFinite(Number(confidenceSnapshot))) {
      const scoreEl = document.createElement("p");
      scoreEl.className = "deliberation-entry-score";
      const scoreBits = [];
      if (Number.isFinite(Number(scoreSnapshot))) {
        scoreBits.push(`Match score ${formatTimelineScore(scoreSnapshot)}`);
      }
      if (Number.isFinite(Number(confidenceSnapshot))) {
        scoreBits.push(`Decision confidence ${formatTimelineConfidence(confidenceSnapshot)}`);
      }
      scoreEl.textContent = scoreBits.join(" · ");
      row.appendChild(scoreEl);
    }

    const previousScoreSnapshot = entry.previous_score_snapshot ?? payload.previous_score_snapshot;
    const newScoreSnapshot = entry.new_score_snapshot ?? payload.new_score_snapshot;
    const previousConfidenceSnapshot = entry.previous_confidence_snapshot ?? payload.previous_confidence_snapshot;
    const newConfidenceSnapshot = entry.new_confidence_snapshot ?? payload.new_confidence_snapshot;
    if (Number.isFinite(Number(previousScoreSnapshot)) || Number.isFinite(Number(newScoreSnapshot))) {
      const deltaEl = document.createElement("p");
      deltaEl.className = "deliberation-entry-score";
      const previousScore = Number.isFinite(Number(previousScoreSnapshot)) ? formatTimelineScore(previousScoreSnapshot) : "-";
      const newScore = Number.isFinite(Number(newScoreSnapshot)) ? formatTimelineScore(newScoreSnapshot) : "-";
      const previousConfidence = Number.isFinite(Number(previousConfidenceSnapshot))
        ? formatTimelineConfidence(previousConfidenceSnapshot)
        : "-";
      const newConfidence = Number.isFinite(Number(newConfidenceSnapshot))
        ? formatTimelineConfidence(newConfidenceSnapshot)
        : "-";
      deltaEl.textContent = `Match score ${previousScore} → ${newScore} · Decision confidence ${previousConfidence} → ${newConfidence}`;
      row.appendChild(deltaEl);
    }

    // Consensus decision highlight.
    const consensusDecision = String(entry.decision || payload.decision || "").trim();
    const consensusConfidence = entry.confidence ?? payload.confidence;
    if (eventType === "consensus" && consensusDecision) {
      row.classList.add(`consensus-${String(consensusDecision).toLowerCase()}`);
      const decisionEl = document.createElement("p");
      decisionEl.className = "deliberation-entry-decision";
      decisionEl.textContent = `Final decision: ${formatActionLabel(consensusDecision)} · Decision confidence ${formatTimelineConfidence(consensusConfidence || 0)}`;
      row.appendChild(decisionEl);
    }

    if (evidenceRefs.length) {
      const refsEl = document.createElement("p");
      refsEl.className = "deliberation-entry-score";
      refsEl.textContent = `Evidence references: ${evidenceRefs.join(", ")}`;
      row.appendChild(refsEl);
    }

    deliberationFeed.appendChild(row);
    setActiveDeliberationPhase(phase);
    applyTimelineFilters();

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
    if (isTerminalScreeningStatus(currentDetailScreeningStatus())) {
      return;
    }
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
      if (!isTerminalScreeningStatus(currentDetailScreeningStatus())) {
        scheduleTimelinePoll();
      }
    }
  };

  const startTimelineFallbackPolling = (screeningId) => {
    closeTimelineStream();
    if (isTerminalScreeningStatus(currentDetailScreeningStatus())) {
      return;
    }
    pollTimelineOnce(screeningId);
  };

  const scheduleTimelineReconnect = (screeningId) => {
    if (!selectedScreeningId || selectedScreeningId !== screeningId) {
      return;
    }
    if (isTerminalScreeningStatus(currentDetailScreeningStatus())) {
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
    if (isTerminalScreeningStatus(currentDetailScreeningStatus())) {
      closeTimelineStream();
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
      "stage_completed",
      "challenge",
      "rebuttal",
      "recommendation_revision",
      "conflict_recorded",
      "conflict_resolved",
      "consensus",
      "verifier_persisted",
      "package_ready",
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
      if (isTerminalScreeningStatus(currentDetailScreeningStatus())) {
        return;
      }
      scheduleTimelineReconnect(screeningId);
    };
  };

  const loadTimelineAndSubscribe = async (screeningId) => {
    resetDeliberationFeed("Loading activity feed...");
    try {
      const response = await fetch(`/api/screenings/${screeningId}/timeline?after_seq=0&limit=200`);
      if (response.ok) {
        const payload = await response.json();
        const items = Array.isArray(payload.items) ? payload.items : [];
        items.forEach((item) => appendTimelineEntry(item));
      }
    } catch (_err) {
      resetDeliberationFeed("Activity feed unavailable. Retrying live updates...");
    }
    if (isTerminalScreeningStatus(currentDetailScreeningStatus())) {
      closeTimelineStream();
      return;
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
      finalActionEl.textContent = data.display_final_action || data.final_action || "-";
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
    if (statusRoot) {
      statusRoot.dataset.screeningStatus = String(status).trim().toUpperCase();
    }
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
      grid.appendChild(makeItem("Needs review", result.should_escalate ? "Yes" : "No", ""));

      const explanationLabel = document.createElement("p");
      explanationLabel.className = "label";
      explanationLabel.textContent = "Summary";
      const explanationText = document.createElement("p");
      explanationText.textContent = result.explanation || "";

      resultRoot.appendChild(grid);
      resultRoot.appendChild(explanationLabel);
      resultRoot.appendChild(explanationText);

      const trace = result.reasoning_trace || {};
      if (Array.isArray(trace.agentic_trace) && trace.agentic_trace.length) {
        const traceLabel = document.createElement("p");
        traceLabel.className = "label";
        traceLabel.textContent = "Screening checkpoints";
        const traceList = document.createElement("ul");
        traceList.className = "agentic-trace";
        trace.agentic_trace.forEach((entry) => {
          const item = document.createElement("li");
          item.textContent = summarizeAgentCheckpoint(entry);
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
    resultRoot.textContent = "Screening is still running.";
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
      if (isTerminalScreeningStatus(data.status)) {
        closeTimelineStream();
      } else if (!timelineEventSource && !timelineReconnectTimer) {
        connectTimelineStream(screeningId);
      }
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

    // Polling needs the persisted screening result summary so terminal rows do not
    // regress back to UNKNOWN after hydration.
    params.set("include_result", "1");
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
  deliberationPhaseFilter?.addEventListener("change", applyTimelineFilters);
  deliberationAgentFilter?.addEventListener("change", applyTimelineFilters);
  deliberationSeverityFilter?.addEventListener("change", applyTimelineFilters);
  deliberationUnresolvedOnly?.addEventListener("change", applyTimelineFilters);
  deliberationRevisionsOnly?.addEventListener("change", applyTimelineFilters);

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

  if (hasScreeningDetailSurface) {
    if (!selectedScreeningId) {
      const firstRow = screeningRows()[0];
      selectedScreeningId = parseIntOrNull(firstRow?.dataset.screeningId || "");
    }
    if (selectedScreeningId) {
      applyRowSelection(selectedScreeningId);
    } else {
      resetDeliberationFeed("Select a screening to view activity updates.");
    }
  }
  if (screeningListRoot) {
    pollVisibleScreenings();
  }
})();
