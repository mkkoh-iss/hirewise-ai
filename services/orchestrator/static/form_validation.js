/**
 * form_validation.js
 * Enhances native HTML5 validation with inline error messages,
 * .field-group--invalid styling, and aria-describedby linking.
 * Loaded only in the redesign variant.
 */
(function () {
  "use strict";

  function getOrCreateErrorEl(input) {
    var group = input.closest(".field-group");
    if (!group) return null;
    var errorEl = group.querySelector(".field-error-inline");
    if (!errorEl) {
      errorEl = document.createElement("p");
      errorEl.className = "field-error-inline";
      errorEl.id = (input.id || input.name || "field") + "-validation-error";
      input.parentNode.insertBefore(errorEl, input.nextSibling);
    }
    return errorEl;
  }

  function showError(input) {
    var errorEl = getOrCreateErrorEl(input);
    if (!errorEl) return;
    var group = input.closest(".field-group");
    var message = input.validationMessage || "This field is invalid.";

    errorEl.textContent = message;
    errorEl.style.display = "block";
    if (group) group.classList.add("field-group--invalid");
    input.setAttribute("aria-invalid", "true");

    // Link error to input via aria-describedby
    var existing = (input.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
    if (existing.indexOf(errorEl.id) === -1) {
      existing.push(errorEl.id);
      input.setAttribute("aria-describedby", existing.join(" "));
    }
  }

  function clearError(input) {
    var errorEl = getOrCreateErrorEl(input);
    if (!errorEl) return;
    var group = input.closest(".field-group");

    errorEl.textContent = "";
    errorEl.style.display = "none";
    if (group) group.classList.remove("field-group--invalid");
    input.removeAttribute("aria-invalid");

    // Remove error ID from aria-describedby
    var existing = (input.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
    var idx = existing.indexOf(errorEl.id);
    if (idx !== -1) {
      existing.splice(idx, 1);
      if (existing.length > 0) {
        input.setAttribute("aria-describedby", existing.join(" "));
      } else {
        input.removeAttribute("aria-describedby");
      }
    }
  }

  function validateInput(input) {
    if (!input.checkValidity()) {
      showError(input);
      return false;
    }
    clearError(input);
    return true;
  }

  // Listen for invalid events (fired by native validation on submit)
  document.addEventListener(
    "invalid",
    function (e) {
      var input = e.target;
      if (!input.closest || !input.closest("form")) return;
      e.preventDefault(); // Prevent browser default tooltip
      showError(input);
    },
    true
  );

  // Clear errors on valid input
  document.addEventListener(
    "input",
    function (e) {
      var input = e.target;
      if (input.tagName === "INPUT" || input.tagName === "TEXTAREA" || input.tagName === "SELECT") {
        if (input.validity && input.validity.valid) {
          clearError(input);
        }
      }
    },
    true
  );

  // Validate on blur for immediate feedback
  document.addEventListener(
    "focusout",
    function (e) {
      var input = e.target;
      if (input.tagName === "INPUT" || input.tagName === "TEXTAREA" || input.tagName === "SELECT") {
        if (input.value !== "" || input.hasAttribute("required")) {
          validateInput(input);
        }
      }
    },
    true
  );
})();
