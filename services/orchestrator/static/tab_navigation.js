/**
 * WAI-ARIA Tabs keyboard navigation.
 *
 * Implements arrow-key, Home/End navigation per
 * https://www.w3.org/WAI/ARIA/apg/patterns/tabs/
 *
 * Attach to any element with role="tablist".
 */
(function () {
  "use strict";

  function initTabNavigation() {
    var tablists = document.querySelectorAll('[role="tablist"]');
    for (var i = 0; i < tablists.length; i++) {
      setupTablist(tablists[i]);
    }
  }

  function setupTablist(tablist) {
    var tabs = tablist.querySelectorAll('[role="tab"]');
    if (tabs.length < 2) return;

    tablist.addEventListener("keydown", function (event) {
      var currentIndex = -1;
      for (var i = 0; i < tabs.length; i++) {
        if (tabs[i] === document.activeElement) {
          currentIndex = i;
          break;
        }
      }
      if (currentIndex < 0) return;

      var nextIndex = -1;
      switch (event.key) {
        case "ArrowRight":
          nextIndex = (currentIndex + 1) % tabs.length;
          break;
        case "ArrowLeft":
          nextIndex = (currentIndex - 1 + tabs.length) % tabs.length;
          break;
        case "Home":
          nextIndex = 0;
          break;
        case "End":
          nextIndex = tabs.length - 1;
          break;
        default:
          return;
      }
      event.preventDefault();
      tabs[nextIndex].focus();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initTabNavigation);
  } else {
    initTabNavigation();
  }
})();
