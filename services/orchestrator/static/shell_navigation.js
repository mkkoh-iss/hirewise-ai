"use strict";

(() => {
  const palette = document.querySelector("[data-command-palette]");
  const triggers = Array.from(document.querySelectorAll("[data-command-trigger]"));
  if (!palette || !triggers.length) {
    return;
  }

  const panel = palette.querySelector(".command-palette__panel");
  const form = palette.querySelector("[data-search-form='true']");
  const searchInput = palette.querySelector("[data-command-search]");
  const list = palette.querySelector("[data-command-list]");
  const emptyState = palette.querySelector("[data-command-empty]");
  const closeButtons = Array.from(palette.querySelectorAll("[data-command-close]"));
  const allItems = Array.from(palette.querySelectorAll("[data-command-item]"));

  if (!panel || !form || !(searchInput instanceof HTMLInputElement) || !list || !allItems.length) {
    return;
  }

  let selectedIndex = -1;
  let optionSequence = 0;
  let previousFocus = null;
  const currentVariant = document.body?.dataset?.uiVariant || "control";

  const withCurrentVariant = (href) => {
    try {
      const url = new URL(href, window.location.origin);
      if (url.origin !== window.location.origin) {
        return href;
      }
      if (!url.searchParams.has("ui_variant")) {
        url.searchParams.set("ui_variant", currentVariant);
      }
      return url.toString();
    } catch (_error) {
      return href;
    }
  };

  const ensureItemId = (item) => {
    if (!(item instanceof HTMLElement)) {
      return "";
    }
    if (item.id) {
      return item.id;
    }
    optionSequence += 1;
    item.id = `command-palette-item-${optionSequence}`;
    return item.id;
  };

  allItems.forEach((item) => {
    if (!(item instanceof HTMLElement)) {
      return;
    }
    ensureItemId(item);
    item.setAttribute("tabindex", "-1");
    item.setAttribute("role", "option");
    item.setAttribute("aria-selected", "false");
  });

  const visibleItems = () =>
    allItems.filter((item) => item instanceof HTMLElement && !item.hasAttribute("hidden"));

  const setSelected = (index) => {
    const items = visibleItems();
    if (!items.length) {
      selectedIndex = -1;
      searchInput.removeAttribute("aria-activedescendant");
      return;
    }
    if (index < 0) {
      index = items.length - 1;
    }
    if (index >= items.length) {
      index = 0;
    }
    selectedIndex = index;
    items.forEach((item, itemIndex) => {
      if (!(item instanceof HTMLElement)) {
        return;
      }
      const isSelected = itemIndex === selectedIndex;
      item.classList.toggle("is-selected", isSelected);
      item.setAttribute("aria-selected", isSelected ? "true" : "false");
      if (isSelected) {
        item.scrollIntoView({ block: "nearest" });
      }
    });
    const current = items[selectedIndex];
    const descendantId = current instanceof HTMLElement ? ensureItemId(current) : "";
    if (descendantId) {
      searchInput.setAttribute("aria-activedescendant", descendantId);
    } else {
      searchInput.removeAttribute("aria-activedescendant");
    }
  };

  const applyFilter = () => {
    const query = String(searchInput.value || "")
      .trim()
      .toLowerCase()
      .replace(/\s+/g, " ");
    allItems.forEach((node) => {
      const label = String(node.getAttribute("data-label") || node.textContent || "")
        .toLowerCase()
        .replace(/\s+/g, " ");
      const shouldShow = !query || label.includes(query);
      if (shouldShow) {
        node.removeAttribute("hidden");
      } else {
        node.setAttribute("hidden", "hidden");
      }
    });
    const items = visibleItems();
    if (emptyState) {
      emptyState.classList.toggle("hidden-until-js", items.length > 0);
    }
    setSelected(0);
  };

  const openPalette = (focusSource = null) => {
    if (focusSource instanceof HTMLElement) {
      previousFocus = focusSource;
    } else if (document.activeElement instanceof HTMLElement) {
      previousFocus = document.activeElement;
    }
    palette.classList.add("is-visible");
    palette.setAttribute("aria-hidden", "false");
    document.body.classList.add("is-scroll-locked");
    applyFilter();
    window.setTimeout(() => {
      searchInput.focus();
      searchInput.select();
    }, 0);
  };

  const closePalette = () => {
    palette.classList.remove("is-visible");
    palette.setAttribute("aria-hidden", "true");
    document.body.classList.remove("is-scroll-locked");
    if (previousFocus instanceof HTMLElement) {
      previousFocus.focus();
    }
    previousFocus = null;
  };

  const navigateSelection = (step) => {
    const items = visibleItems();
    if (!items.length) {
      return;
    }
    if (selectedIndex < 0) {
      setSelected(0);
      return;
    }
    setSelected(selectedIndex + step);
  };

  const activateSelection = () => {
    const items = visibleItems();
    if (!items.length) {
      return;
    }
    const current = items[selectedIndex] || items[0];
    if (current instanceof HTMLAnchorElement) {
      window.location.assign(withCurrentVariant(current.href));
    }
  };

  triggers.forEach((node) => {
    node.addEventListener("click", (event) => {
      event.preventDefault();
      if (palette.classList.contains("is-visible")) {
        closePalette();
      } else {
        openPalette(node instanceof HTMLElement ? node : null);
      }
    });
  });

  closeButtons.forEach((node) => {
    node.addEventListener("click", () => closePalette());
  });

  palette.addEventListener("click", (event) => {
    if (event.target === palette) {
      closePalette();
    }
  });

  searchInput.addEventListener("input", applyFilter);

  searchInput.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      navigateSelection(1);
      return;
    }
    if (event.key === "ArrowUp") {
      event.preventDefault();
      navigateSelection(-1);
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      closePalette();
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      activateSelection();
    }
  });

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    activateSelection();
  });

  list.addEventListener("mousemove", (event) => {
    const item = event.target instanceof Element ? event.target.closest("[data-command-item]") : null;
    if (!item) {
      return;
    }
    const items = visibleItems();
    const hoveredIndex = items.indexOf(item);
    if (hoveredIndex >= 0) {
      setSelected(hoveredIndex);
    }
  });

  document.addEventListener("keydown", (event) => {
    const hasModifier = event.metaKey || event.ctrlKey;
    if (hasModifier && event.key.toLowerCase() === "k") {
      event.preventDefault();
      if (palette.classList.contains("is-visible")) {
        closePalette();
      } else {
        openPalette(document.activeElement instanceof HTMLElement ? document.activeElement : null);
      }
      return;
    }
    if (event.key === "Escape" && palette.classList.contains("is-visible")) {
      event.preventDefault();
      closePalette();
    }
  });
})();
