"use strict";

(() => {
  const node = document.getElementById("policy-pill");
  if (!node) {
    return;
  }

  const body = document.body;
  const uiVariant = String(body?.dataset?.uiVariant || "control").toLowerCase();
  const defaultHref = node.getAttribute("href") || (uiVariant === "redesign"
    ? "/ui/admin/constitution?ui_variant=redesign"
    : "/ui/admin/constitution");

  const setUnavailable = () => {
    node.textContent = "Constitution: unavailable";
    node.setAttribute("href", defaultHref);
  };

  (async () => {
    try {
      const response = await fetch("/api/admin/constitution/versions", { credentials: "same-origin" });
      if (!response.ok) {
        throw new Error("Failed to fetch constitution versions");
      }

      const payload = await response.json();
      const first = Array.isArray(payload.items) && payload.items.length ? payload.items[0] : null;
      if (!first) {
        setUnavailable();
        return;
      }

      const version = first.version || "unknown";
      const shortHash = first.short_hash || "";
      node.textContent = `Constitution v${version}${shortHash ? ` · ${shortHash}` : ""}`;

      const params = new URLSearchParams();
      if (uiVariant === "redesign") {
        params.set("ui_variant", "redesign");
      }
      params.set("version", version);
      node.setAttribute("href", `/ui/admin/constitution?${params.toString()}`);
    } catch (_error) {
      setUnavailable();
    }
  })();
})();
