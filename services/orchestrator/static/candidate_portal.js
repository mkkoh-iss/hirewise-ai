"use strict";

(() => {
  const form = document.getElementById("per-job-auto-review-form");
  const summary = document.getElementById("per-job-selection-summary");
  if (!form || !summary) {
    return;
  }

  const updateSummary = () => {
    const selections = Array.from(form.querySelectorAll("select[data-per-job-selection]"));
    const applyCount = selections.filter((node) => node.value === "APPLY").length;
    const skipCount = selections.length - applyCount;
    summary.textContent = `Current selections: Apply ${applyCount}, Skip ${skipCount}`;
  };

  form.querySelectorAll("select[data-per-job-selection]").forEach((node) => {
    node.addEventListener("change", updateSummary);
  });
  updateSummary();
})();
