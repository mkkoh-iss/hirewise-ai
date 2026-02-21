"use strict";

(() => {
  const overlay = document.getElementById("loading-overlay");
  const messageNode = document.getElementById("loading-overlay-message");
  if (!overlay || !messageNode) {
    return;
  }

  const showOverlay = (message) => {
    messageNode.textContent = message || "Working...";
    overlay.classList.add("is-visible");
    overlay.setAttribute("aria-hidden", "false");
  };

  document.addEventListener("submit", (event) => {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) {
      return;
    }

    const submitter = event.submitter;
    const loadingMessage =
      (submitter && submitter.dataset && submitter.dataset.loadingMessage) ||
      form.dataset.loadingMessage ||
      "";

    if (!loadingMessage) {
      return;
    }

    if (form.dataset.submitting === "true") {
      event.preventDefault();
      return;
    }

    form.dataset.submitting = "true";
    if (submitter instanceof HTMLButtonElement || submitter instanceof HTMLInputElement) {
      submitter.disabled = true;
    }
    showOverlay(loadingMessage);
  });
})();
