"use strict";

(() => {
  const root = document.getElementById("job-generation-jobs-root");
  if (!root) {
    return;
  }

  const listNode = root.querySelector("[data-generation-jobs-list]");
  const summaryNode = root.querySelector("[data-generation-jobs-summary]");
  if (!(listNode instanceof HTMLElement) || !(summaryNode instanceof HTMLElement)) {
    return;
  }

  const jobsUrl = root.dataset.jobsUrl || "/api/admin/jobs/generation-jobs";
  const cancelUrl = root.dataset.cancelUrl || "/ui/jobs/generation-jobs/cancel";
  const csrfToken = root.dataset.csrfToken || "";
  const parsedPollMs = Number.parseInt(root.dataset.pollIntervalMs || "", 10);
  const pollIntervalMs = Number.isFinite(parsedPollMs) && parsedPollMs >= 1000 ? parsedPollMs : 2000;
  let pollTimer = null;

  const toNumber = (value) => {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : 0;
  };

  const normalizeStatusClass = (status) => String(status || "").toLowerCase().replace(/[^a-z0-9_-]/g, "");

  const formatTime = (job, displayField, rawField) => {
    const display = String(job?.[displayField] || "").trim();
    if (display) {
      return display;
    }
    const raw = String(job?.[rawField] || "").trim();
    if (!raw) {
      return "-";
    }
    const timestamp = Date.parse(raw);
    if (Number.isNaN(timestamp)) {
      return raw;
    }

    const date = new Date(timestamp);
    const day = String(date.getDate()).padStart(2, "0");
    const month = date.toLocaleString("en-US", { month: "short" });
    const year = date.getFullYear();
    const hours12 = date.getHours() % 12 || 12;
    const hh = String(hours12).padStart(2, "0");
    const mm = String(date.getMinutes()).padStart(2, "0");
    const ss = String(date.getSeconds()).padStart(2, "0");
    const meridiem = date.getHours() >= 12 ? "PM" : "AM";
    return `${day} ${month} ${year} ${hh}:${mm}:${ss} ${meridiem}`;
  };

  const createProgressBar = (job) => {
    const wrapper = document.createElement("div");
    wrapper.className = "candidate-generation-progress";
    wrapper.setAttribute("role", "progressbar");
    wrapper.setAttribute("aria-valuemin", "0");
    wrapper.setAttribute("aria-valuemax", "100");
    wrapper.setAttribute("aria-valuenow", String(job.progress_pct));

    const bar = document.createElement("div");
    bar.className = "candidate-generation-progress__bar";
    bar.style.width = `${job.progress_pct}%`;
    wrapper.appendChild(bar);
    return wrapper;
  };

  const createCancelControl = (job) => {
    if (!job?.can_cancel || !cancelUrl || !csrfToken) {
      return null;
    }

    const form = document.createElement("form");
    form.method = "post";
    form.action = cancelUrl;
    form.className = "candidate-generation-job__actions";

    const csrfInput = document.createElement("input");
    csrfInput.type = "hidden";
    csrfInput.name = "csrf_token";
    csrfInput.value = csrfToken;
    form.appendChild(csrfInput);

    const jobInput = document.createElement("input");
    jobInput.type = "hidden";
    jobInput.name = "job_id";
    jobInput.value = String(job.id);
    form.appendChild(jobInput);

    const button = document.createElement("button");
    button.type = "submit";
    button.className = "button-secondary button-small";
    button.setAttribute("data-loading-message", "Cancelling bulk fictional job generation...");
    button.textContent = "Cancel Job";
    form.appendChild(button);

    return form;
  };

  const renderJobs = (jobs, activeCount) => {
    listNode.textContent = "";

    if (!Array.isArray(jobs) || jobs.length === 0) {
      const empty = document.createElement("p");
      empty.className = "muted";
      empty.textContent = "No bulk generation jobs yet.";
      listNode.appendChild(empty);
      summaryNode.textContent = "No active bulk generation jobs.";
      return;
    }

    jobs.forEach((job) => {
      const article = document.createElement("article");
      article.className = "candidate-generation-job";
      article.setAttribute("data-generation-job-id", String(job.id));

      const head = document.createElement("div");
      head.className = "row-head";

      const title = document.createElement("strong");
      const prefix = String(job.title_prefix || "").trim();
      title.textContent = prefix
        ? `Job #${job.id} · Prefix: ${prefix}`
        : `Job #${job.id}`;
      head.appendChild(title);

      const status = document.createElement("span");
      status.className = `status-pill status-${normalizeStatusClass(job.status)}`;
      status.textContent = String(job.status || "UNKNOWN");
      head.appendChild(status);
      article.appendChild(head);

      const meta = document.createElement("p");
      meta.className = "row-meta";
      meta.textContent = (
        `Requested ${toNumber(job.requested_count)} · ` +
        `Created ${toNumber(job.created_count)} · ` +
        `Failed ${toNumber(job.failed_count)} · ` +
        `Retries ${toNumber(job.duplicate_retry_count)}`
      );
      article.appendChild(meta);

      article.appendChild(createProgressBar(job));

      const progressLabel = document.createElement("p");
      progressLabel.className = "muted candidate-generation-progress-label";
      progressLabel.textContent = (
        `${toNumber(job.progress_pct).toFixed(2)}% complete ` +
        `(${toNumber(job.processed_count)}/${toNumber(job.requested_count)})`
      );
      article.appendChild(progressLabel);

      const timestamps = document.createElement("p");
      timestamps.className = "muted";
      const finished = formatTime(job, "finished_at_display", "finished_at");
      if (finished !== "-") {
        timestamps.textContent = `Created ${formatTime(job, "created_at_display", "created_at")} · Finished ${finished}`;
      } else {
        timestamps.textContent = `Created ${formatTime(job, "created_at_display", "created_at")} · Updated ${formatTime(job, "updated_at_display", "updated_at")}`;
      }
      article.appendChild(timestamps);

      if (job.error) {
        const note = document.createElement("p");
        note.className = "notice notice--error";
        note.textContent = `Job note: ${String(job.error)}`;
        article.appendChild(note);
      }

      const cancelControl = createCancelControl(job);
      if (cancelControl) {
        article.appendChild(cancelControl);
      }

      listNode.appendChild(article);
    });

    if (activeCount > 0) {
      summaryNode.textContent = `${activeCount} active job(s). Progress updates automatically.`;
    } else {
      summaryNode.textContent = "No active bulk generation jobs.";
    }
  };

  const schedulePoll = (delayMs) => {
    if (pollTimer) {
      clearTimeout(pollTimer);
    }
    pollTimer = setTimeout(() => {
      void pollJobs();
    }, delayMs);
  };

  const pollJobs = async () => {
    try {
      const response = await fetch(jobsUrl, {
        method: "GET",
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        throw new Error(`status_${response.status}`);
      }
      const payload = await response.json();
      const jobs = Array.isArray(payload?.items) ? payload.items : [];
      const activeCount = Number.isFinite(payload?.active_count) ? Number(payload.active_count) : 0;
      renderJobs(jobs, activeCount);
      const nextDelay = activeCount > 0 ? pollIntervalMs : Math.max(pollIntervalMs * 3, 6000);
      schedulePoll(nextDelay);
    } catch (_err) {
      summaryNode.textContent = "Unable to refresh bulk generation progress right now.";
      schedulePoll(Math.max(pollIntervalMs * 2, 4000));
    }
  };

  void pollJobs();
})();
