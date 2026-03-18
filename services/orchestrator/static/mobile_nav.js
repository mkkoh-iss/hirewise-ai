/**
 * mobile_nav.js
 * Toggles the admin nav collapse on mobile viewports.
 * Loaded only in the redesign variant.
 */
(function () {
  "use strict";

  var toggle = document.querySelector(".admin-nav__toggle");
  var items = document.querySelector(".admin-nav__items");
  if (!toggle || !items) return;

  toggle.addEventListener("click", function () {
    var expanded = toggle.getAttribute("aria-expanded") === "true";
    toggle.setAttribute("aria-expanded", String(!expanded));
    items.classList.toggle("is-open", !expanded);
  });

  // Close nav when clicking a link (mobile)
  items.addEventListener("click", function (e) {
    if (e.target.tagName === "A") {
      items.classList.remove("is-open");
      toggle.setAttribute("aria-expanded", "false");
    }
  });

  // Close nav on Escape key
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && items.classList.contains("is-open")) {
      items.classList.remove("is-open");
      toggle.setAttribute("aria-expanded", "false");
      toggle.focus();
    }
  });
})();
