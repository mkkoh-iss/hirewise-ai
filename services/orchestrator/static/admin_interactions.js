"use strict";

(() => {
  const oneDayMs = 24 * 60 * 60 * 1000;

  const normalizeText = (value) => String(value || "").toLowerCase();

  const parseIsoMs = (value) => {
    const raw = String(value || "").trim();
    if (!raw) {
      return null;
    }
    const ms = Date.parse(raw);
    return Number.isNaN(ms) ? null : ms;
  };

  const parseDateStartMs = (value) => {
    const raw = String(value || "").trim();
    if (!raw) {
      return null;
    }
    const ms = Date.parse(`${raw}T00:00:00Z`);
    return Number.isNaN(ms) ? null : ms;
  };

  const parseDateEndExclusiveMs = (value) => {
    const startMs = parseDateStartMs(value);
    if (startMs === null) {
      return null;
    }
    return startMs + oneDayMs;
  };

  const enableEditToggles = () => {
    document.querySelectorAll("[data-edit-toggle]").forEach((button) => {
      button.addEventListener("click", () => {
        const listRow = button.closest("li");
        if (!listRow) {
          return;
        }
        const editDetails = listRow.querySelector("details.entity-details");
        if (!editDetails) {
          return;
        }
        editDetails.open = true;
        editDetails.scrollIntoView({ block: "nearest" });
      });
    });
  };

  const enableLiveFiltering = ({
    formId,
    listId,
    itemSelector,
    noResultsId,
    countId,
    totalId,
    buildSearchText,
    buildSkillText,
    buildSourceValue,
  }) => {
    const form = document.getElementById(formId);
    const list = document.getElementById(listId);
    if (!form || !list) {
      return;
    }

    const rows = Array.from(list.querySelectorAll(itemSelector));
    if (rows.length === 0) {
      return;
    }

    const noResults = document.getElementById(noResultsId);
    const countNode = countId ? document.getElementById(countId) : null;
    const totalNode = totalId ? document.getElementById(totalId) : null;
    const originalOrder = rows.map((row, index) => ({
      row,
      index,
      createdAtMs: parseIsoMs(row.dataset.createdAtIso),
      searchText: normalizeText(buildSearchText(row)),
      skillText: normalizeText(buildSkillText(row)),
      sourceValue: normalizeText(buildSourceValue(row)),
    }));
    if (totalNode) {
      totalNode.textContent = String(originalOrder.length);
    }

    const queryInput = form.querySelector('input[name$="_query"]');
    const skillInput = form.querySelector('input[name$="_skill"]');
    const sourceInput = form.querySelector('select[name$="_source"]');
    const dateFromInput = form.querySelector('input[name$="_date_from"]');
    const dateToInput = form.querySelector('input[name$="_date_to"]');
    const sortInput = form.querySelector('select[name$="_sort_order"]');

    const applyFilters = () => {
      const query = normalizeText(queryInput ? queryInput.value : "");
      const skill = normalizeText(skillInput ? skillInput.value : "");
      const source = normalizeText(sourceInput ? sourceInput.value : "");
      const dateFromMs = parseDateStartMs(dateFromInput ? dateFromInput.value : "");
      const dateToExclusiveMs = parseDateEndExclusiveMs(dateToInput ? dateToInput.value : "");
      const sortOrder = normalizeText(sortInput ? sortInput.value : "desc");

      const sorted = [...originalOrder].sort((left, right) => {
        const leftCreated = left.createdAtMs ?? 0;
        const rightCreated = right.createdAtMs ?? 0;
        if (leftCreated === rightCreated) {
          return left.index - right.index;
        }
        if (sortOrder === "asc") {
          return leftCreated - rightCreated;
        }
        return rightCreated - leftCreated;
      });

      sorted.forEach((item) => {
        list.appendChild(item.row);
      });

      let visibleCount = 0;
      sorted.forEach((item) => {
        let visible = true;
        if (query && !item.searchText.includes(query)) {
          visible = false;
        }
        if (visible && skill && !item.skillText.includes(skill)) {
          visible = false;
        }
        if (visible && source && item.sourceValue !== source) {
          visible = false;
        }
        if (visible && dateFromMs !== null && item.createdAtMs !== null && item.createdAtMs < dateFromMs) {
          visible = false;
        }
        if (
          visible
          && dateToExclusiveMs !== null
          && item.createdAtMs !== null
          && item.createdAtMs >= dateToExclusiveMs
        ) {
          visible = false;
        }
        item.row.style.display = visible ? "" : "none";
        if (visible) {
          visibleCount += 1;
        }
      });

      if (noResults) {
        noResults.style.display = visibleCount === 0 ? "" : "none";
      }
      if (countNode) {
        countNode.textContent = String(visibleCount);
      }
    };

    form.querySelectorAll("input, select").forEach((control) => {
      const eventName = control.tagName.toLowerCase() === "select" ? "change" : "input";
      control.addEventListener(eventName, applyFilters);
    });

    applyFilters();
  };

  enableEditToggles();
  enableLiveFiltering({
    formId: "jobs-filter-form",
    listId: "jobs-list",
    itemSelector: "[data-job-row]",
    noResultsId: "jobs-live-empty",
    countId: "jobs-live-count",
    totalId: "jobs-live-total",
    buildSearchText: (row) => {
      const title = row.querySelector(".row-head strong")?.textContent || "";
      const description = row.querySelector(".entity-text")?.textContent || "";
      return `${title} ${description}`;
    },
    buildSkillText: (row) => {
      const mandatory = row.querySelector(".entity-grid span:nth-child(2)")?.textContent || "";
      const preferred = row.querySelector(".entity-grid span:nth-child(3)")?.textContent || "";
      return `${mandatory} ${preferred}`;
    },
    buildSourceValue: () => "",
  });

  enableLiveFiltering({
    formId: "candidates-filter-form",
    listId: "candidates-list",
    itemSelector: "[data-candidate-row]",
    noResultsId: "candidates-live-empty",
    countId: "candidates-live-count",
    totalId: "candidates-live-total",
    buildSearchText: (row) => {
      const name = row.querySelector(".row-head strong")?.textContent || "";
      const id = row.querySelector(".row-meta")?.textContent || "";
      const resume = row.querySelector(".entity-preview")?.textContent || "";
      return `${name} ${id} ${resume}`;
    },
    buildSkillText: (row) => row.querySelector(".entity-preview")?.textContent || "",
    buildSourceValue: (row) => row.dataset.sourceType || "",
  });
})();
