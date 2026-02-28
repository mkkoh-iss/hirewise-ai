"use strict";

(() => {
  const modal = document.querySelector("[data-destructive-confirm-modal]");
  if (!(modal instanceof HTMLElement)) {
    return;
  }

  const panel = modal.querySelector(".destructive-confirm-modal__panel");
  const titleNode = modal.querySelector("#destructive-confirm-title");
  const messageNode = modal.querySelector("#destructive-confirm-message");
  const confirmButton = modal.querySelector("[data-destructive-confirm-submit]");
  const cancelButtons = Array.from(modal.querySelectorAll("[data-destructive-confirm-cancel]"));

  if (!(panel instanceof HTMLElement) || !(titleNode instanceof HTMLElement) || !(messageNode instanceof HTMLElement)) {
    return;
  }
  if (!(confirmButton instanceof HTMLButtonElement)) {
    return;
  }

  let pendingForm = null;
  let previousFocus = null;

  const setModalVisible = (visible) => {
    modal.classList.toggle("is-visible", visible);
    modal.setAttribute("aria-hidden", visible ? "false" : "true");
    document.body.classList.toggle("is-scroll-locked", visible);
  };

  const closeModal = () => {
    setModalVisible(false);
    pendingForm = null;
    if (previousFocus instanceof HTMLElement) {
      previousFocus.focus();
    }
    previousFocus = null;
  };

  const openModal = (form, submitter) => {
    pendingForm = form;
    previousFocus = submitter instanceof HTMLElement ? submitter : document.activeElement;

    const title = String(form.getAttribute("data-destructive-confirm-title") || "Confirm destructive action").trim();
    const message = String(
      form.getAttribute("data-destructive-confirm-message") ||
        "This action may permanently remove data and cannot be undone.",
    ).trim();
    const cta = String(form.getAttribute("data-destructive-confirm-cta") || "Confirm").trim();

    titleNode.textContent = title;
    messageNode.textContent = message;
    confirmButton.textContent = cta;

    setModalVisible(true);
    window.setTimeout(() => confirmButton.focus(), 0);
  };

  document.addEventListener(
    "submit",
    (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement)) {
        return;
      }
      if (String(form.getAttribute("data-destructive-confirm") || "").toLowerCase() !== "true") {
        return;
      }
      if (form.dataset.destructiveConfirmed === "true") {
        delete form.dataset.destructiveConfirmed;
        return;
      }
      event.preventDefault();
      const submitEvent = event;
      const submitter = submitEvent.submitter;
      openModal(form, submitter);
    },
    true,
  );

  confirmButton.addEventListener("click", () => {
    if (!(pendingForm instanceof HTMLFormElement)) {
      closeModal();
      return;
    }
    pendingForm.dataset.destructiveConfirmed = "true";
    const target = pendingForm;
    closeModal();
    target.requestSubmit();
  });

  cancelButtons.forEach((button) => {
    button.addEventListener("click", closeModal);
  });

  modal.addEventListener("click", (event) => {
    if (event.target === modal) {
      closeModal();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (!modal.classList.contains("is-visible")) {
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      closeModal();
    }
  });
})();
