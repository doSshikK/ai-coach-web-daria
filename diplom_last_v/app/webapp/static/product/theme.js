(() => {
  "use strict";
  const storageKey = "ai-coach-theme";
  const root = document.documentElement;

  function savedTheme() {
    try { return localStorage.getItem(storageKey) === "dark" ? "dark" : "light"; }
    catch { return "light"; }
  }

  function applyTheme(theme) {
    const dark = theme === "dark";
    root.dataset.theme = dark ? "dark" : "light";
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", dark ? "#0d1422" : "#f6f8fe");
    for (const button of document.querySelectorAll("[data-theme-toggle]")) {
      const label = dark ? "Светлая тема" : "Тёмная тема";
      button.setAttribute("aria-label", "Включить " + (dark ? "светлую" : "тёмную") + " тему");
      button.title = button.getAttribute("aria-label");
      button.querySelector("[data-theme-label]").textContent = label;
      button.hidden = false;
    }
  }

  // Apply the stored theme before styles load, avoiding a light flash on navigation.
  applyTheme(savedTheme());
  document.addEventListener("DOMContentLoaded", () => {
    applyTheme(root.dataset.theme);
    for (const button of document.querySelectorAll("[data-theme-toggle]")) {
      button.addEventListener("click", () => {
        const theme = root.dataset.theme === "dark" ? "light" : "dark";
        applyTheme(theme);
        try { localStorage.setItem(storageKey, theme); } catch { /* Still works without browser storage. */ }
      });
    }
  });
  window.addEventListener("storage", event => {
    if (event.key === storageKey || event.key === null) applyTheme(savedTheme());
  });
  window.addEventListener("pageshow", event => {
    if (event.persisted) applyTheme(savedTheme());
  });
})();
