document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("prefs-form");

  if (!form) {
    console.log("prefs module skipped (no form)");
    return;
  }

  console.log("prefs module active");

  loadPrefs();
  attachFormHandler();
});

async function loadPrefs() {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 3000);

    try {
      const res = await fetch("/api/prefs", {
        signal: controller.signal
      });


      clearTimeout(timeout);

      if (!res.ok) {
        let errorMessage = `Failed to load preferences (status ${res.status})`;

        try {
          const errData = await res.json();
          if (errData?.detail?.message) {
            errorMessage = errData.detail.message;
          }
        } catch {}

        throw new Error(errorMessage);
      }

      const data = await res.json();

      if (data?.detail) {
        throw new Error(data.detail.message || "API returned error");
      }

      document.getElementById("mandatory").value = data.skills_mandatory;
      document.getElementById("preferred").value = data.skills_preferred;
      document.getElementById("experience").value = data.experience;
      document.getElementById("education").value = data.education;

    } catch (err) {
      alert("Failed to load preferences. Default preferences loaded.");
      console.error(err);

      document.getElementById("mandatory").value = 40;
      document.getElementById("preferred").value = 20;
      document.getElementById("experience").value = 20;
      document.getElementById("education").value = 20;
    }
  }

  function validateTotal() {
    const m = parseInt(document.getElementById("mandatory").value) || 0;
    const p = parseInt(document.getElementById("preferred").value) || 0;
    const e = parseInt(document.getElementById("experience").value) || 0;
    const ed = parseInt(document.getElementById("education").value) || 0;

    const total = m + p + e + ed;

    if (total !== 100) {
      document.getElementById("error").innerText =
        "Total must be exactly 100 (current: " + total + ")";
      return false;
    }

    document.getElementById("error").innerText = "";
    return true;
  }

function attachFormHandler() {
  const form = document.getElementById("prefs-form");
  if (!form) return;

  form.addEventListener("submit", async (e) => {
    e.preventDefault();

    if (!validateTotal()) return;

    const payload = {
      skills_mandatory: parseInt(document.getElementById("mandatory").value),
      skills_preferred: parseInt(document.getElementById("preferred").value),
      experience: parseInt(document.getElementById("experience").value),
      education: parseInt(document.getElementById("education").value),
    };

    try {
      const res = await fetch("/api/prefs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      if (!res.ok) {
          let errorMessage = "Failed to save preferences";

            try {
              const contentType = res.headers.get("content-type");

              if (contentType?.includes("application/json")) {
                const err = await res.json();
                errorMessage = err?.detail || errorMessage;
              } else {
                const text = await res.text();
                errorMessage = text || errorMessage;
              }
            } catch (e) {
              console.error("Failed to parse error response", e);
            }

            throw new Error(errorMessage);
      }

      alert("Preferences updated successfully!");
    } catch (err) {
      alert("Error saving preferences: " + err.message);
    }
  });
}


document.addEventListener("DOMContentLoaded", () => {
  let logs = [];
  const panel = document.getElementById("log-panel");

  if (!panel) {
      console.log("No log panel found");
      return;
  }

    const jobId = panel.dataset.logId;

    console.log("LOG ID:", jobId);

    if (!jobId) {
      console.log("No log_id provided → polling disabled");
      return;
    } 


	  async function fetchLogs() {
    try {
      const res = await fetch(`/logs/${jobId}`);
      if (!res.ok) return;

      const data = await res.json();
      if (!Array.isArray(data) || data.length === 0) return;

      data.forEach(log => {
        if (!logs.find(l => l.timestamp === log.timestamp)) {
          logs.push(log);
        }
      });
      
      renderLogs();
    } catch (err) {
      console.error("Failed to fetch logs", err);
    }
	  }
	  
function escapeHTML(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function serializeTraceValue(value) {
  if (typeof value === "string") {
    return value;
  }
  if (value == null) {
    return "";
  }
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function getTracePayload(message) {
  if (!message || typeof message !== "object") {
    return message;
  }
  if (message.result != null) {
    return message.result;
  }
  if (message.content != null) {
    return message.content;
  }
  if (message.message != null) {
    return message.message;
  }
  return null;
}

function renderLogs() {
  const openStates = new Set();

    document.querySelectorAll("#log-panel details[open]").forEach(d => {
      openStates.add(d.dataset.key);
    });

	  const panel = document.getElementById("log-panel");

	  panel.innerHTML = logs.map((log) => {
	    const msg = log.message;
        const payload = getTracePayload(msg);
        const serializedMessage = escapeHTML(serializeTraceValue(msg));
	    let obsHTML = "";
	    if (log.agent === "Escalation Agent") {
	      updateLiveBadge(false);
      // if (pollingInterval) {
      //     clearInterval(pollingInterval);
      //     pollingInterval = null;
      //     console.log("Polling stopped");
      //   }
    }

	    if (log.agent === "Matching Agent") {

	    const agentHeader = `<strong style="color:#2c3e50;">[${escapeHTML(log.agent)}]</strong>`;

	  switch (msg.type) {

    // ======================
    // ACTION
    // ======================
	    case "action":
	      return `
	        <div style="margin-bottom: 10px;">
	          ${agentHeader}
	          <details data-key="${log.timestamp}" style="margin-left: 20px; margin-top:4px;">
	            <summary style="font-weight: normal;">
	              🔧 Calling <span style="color: green; font-weight: bold;">${escapeHTML(msg.tool || "unknown")}</span> tool
	            </summary>
	            <pre style="white-space: pre-wrap; font-size:12px;">
${serializedMessage}
	            </pre>
	          </details>
	        </div>
      `;

    // ======================
    // OBSERVATION
    // ======================
    case "observation":

      // ---- Web search results (SPECIAL UI) ----
	      if (msg.tool === "education_score_web") {

	        const resultsHTML = msg.content.map((r, i) => `
	          <div style="margin-bottom:10px;">
	            <div style="font-weight:600;">${i + 1}. ${escapeHTML(r.title)}</div>
	            <div style="font-size:11px; color:#666;">🔗 ${escapeHTML(r.href)}</div>
	            <div style="font-size:12px; color:#333;">${escapeHTML(r.body)}</div>
	          </div>
	        `).join("");

        return `
          <div style="margin-bottom: 12px;">
	            ${agentHeader}
	            <div style="margin-left:20px; margin-top:4px;">
	              🌐 Searching web for ${escapeHTML(msg.university)}'s latest QS ranking...

	              <div style="
                margin-top:8px;
                padding:10px;
                border:1px solid #ddd;
                border-radius:6px;
                background:#f9f9f9;
                font-size:12px;
                max-height:250px;
                overflow-y:auto;
              ">
                ${resultsHTML}
              </div>
            </div>
          </div>
        `;
      }

      // ---- Ranking extraction (NO dropdown) ----
      if (msg.tool === "education_score_rank") {
        return `
	          <div style="margin-bottom: 10px;">
	            ${agentHeader}
	            <div style="margin-left:20px; margin-top:4px;">
	              📊 ${escapeHTML(msg.content)}
	            </div>
	          </div>
	        `;
	      }

	      // ---- Normal observations ----
	      let summaryText = "";
          const observation = msg.result ?? payload ?? {};

	      if (msg.tool === "skill_score" && observation?.mandatory === true) {
	        summaryText = `👀 Mandatory Skills Score: <span style="color: blue; font-weight: bold;">${escapeHTML(observation.score)}/${escapeHTML(observation.weight)}</span>`;
	      } else if (msg.tool === "skill_score") {
	        summaryText = `👀 Preferred Skills Score: <span style="color: blue; font-weight: bold;">${escapeHTML(observation.score)}/${escapeHTML(observation.weight)}</span>`;
	      } else if (msg.tool === "missing_skills" && observation?.mandatory === true) {
	          if(observation.missing === ""){summaryText = `👀 No missing mandatory skills!`}
	          else {summaryText = `👀 Missing mandatory skills: ${escapeHTML(observation.missing)}`;}
	      } else if (msg.tool === "missing_skills") {
	          if(observation.missing === ""){summaryText = `👀 No missing preferred skills!`}
	          else {summaryText = `👀 Missing preferred skills: ${escapeHTML(observation.missing)}`;}
	      } else if (msg.tool === "experience_score") {
	        summaryText = `👀 Experience Score: <span style="color: blue; font-weight: bold;">${escapeHTML(observation.score)}/${escapeHTML(observation.weight)}</span>`;
	      } else if (msg.tool === "education_score") {
	        summaryText = `👀 Education Score: <span style="color: blue; font-weight: bold;">${escapeHTML(observation.score)}/${escapeHTML(observation.weight)}</span>`;
	      } else if (msg.tool === "final_score") {
	        summaryText = `✅ Total Score: <span style="color: red; font-weight: bold;">${escapeHTML(observation.total_score)}/100</span>`;
	      } else {
	        summaryText = `👀 ${escapeHTML(serializeTraceValue(observation))}`;
	      }

	      return `
        <div style="margin-bottom: 10px;">
          ${agentHeader}
          <details data-key="${log.timestamp}" style="margin-left: 20px; margin-top:4px;">
	            <summary style="font-weight: normal;">
	              ${summaryText}
	            </summary>
	            <pre style="white-space: pre-wrap; font-size:12px;">
${serializedMessage}
	            </pre>
	          </details>
	        </div>
      `;


    // ======================
	    // REASONING
	    // ======================
	    case "reasoning":
            let text = serializeTraceValue(payload);
            const escapedText = escapeHTML(text).replace(
              /^Reasoning:/,
              "<strong>Reasoning:</strong>",
            );
	      return `
	        <div style="margin-bottom: 10px;">
	          ${agentHeader}
          <div style="
            margin-left:20px;
            margin-top:4px;
            padding:8px;
            background:#f5f5f5;
	            border-left:3px solid #ccc;
	            font-size:15px;
	          ">
	            💡 ${escapedText}
	          </div>
	        </div>
	      `;

    // ======================
    // FALLBACK
    // ======================
	    case "fallback":
	        return `<div style="margin-bottom: 10px;">
	          ${agentHeader} <span style="color: red; font-weight: bold;">${escapeHTML(msg.message || serializeTraceValue(payload))}</span></div`;

	    // ======================
	    // DEFAULT / FINAL
    // ======================
    default:
      return `
	        <div style="margin-bottom: 10px;">
	          ${agentHeader}
	          <details data-key="${log.timestamp}" style="margin-left: 20px; margin-top:4px;">
	          <pre style="white-space: pre-wrap; font-size:12px; margin-left:20px;">${serializedMessage}</pre>
	          </details>
	        </div>
	      `;
	  }
	}

	    if (log.agent === "Orchestrator"){
	      return `<div><strong>[${escapeHTML(log.agent)}]</strong> ${escapeHTML(log.message)}</div><br>`;
	    }
	    return `
	      <div style="margin-bottom: 10px;">
	        <strong>[${escapeHTML(log.agent)}] ${escapeHTML(msg.type || "")}</strong>
	        <details data-key="${log.timestamp}"><pre style="white-space: pre-wrap;">${serializedMessage}</pre></details>
	      </div>
	    `;
	  }).join("");

  document.querySelectorAll("#log-panel details").forEach(d => {
  if (openStates.has(d.dataset.key)) {
    d.open = true;
  }
});
}

  let pollingInterval = null;
  if (jobId) {
    const container = document.getElementById("screening-log-container");
    if (container) container.style.display = "block";
    const panel = document.getElementById("log-panel");
    panel.innerHTML = `
    <div>
    ⏳ Initializing agent pipeline...
    </div>`
    updateLiveBadge(true)
    fetchLogs();
    pollingInterval = setInterval(fetchLogs, 2000);

  }
});


function updateLiveBadge(live) {
  const badge = document.querySelector(".trace-badge");
  if (!badge) return;

  if (live) {
    badge.textContent = "LIVE";
    badge.style.background = "#ef4444";
    badge.classList.add("live"); 
  } else {
    badge.textContent = "COMPLETED";
    badge.style.background = "#10b981";
    badge.classList.remove("live");
  }
}
