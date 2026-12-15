(() => {
  "use strict";
  const storageKey = "ai-coach-theme";
  const root = document.documentElement;
  const deviceTheme = window.matchMedia("(prefers-color-scheme: dark)");
  const choices = ["light", "dark", "system"];
  let preference;

  function savedTheme() {
    try {
      const saved = localStorage.getItem(storageKey);
      return choices.includes(saved) ? saved : "light";
    } catch { return "light"; }
  }

  function applyTheme(choice) {
    preference = choices.includes(choice) ? choice : "light";
    const dark = preference === "dark" || (preference === "system" && deviceTheme.matches);
    root.dataset.theme = dark ? "dark" : "light";
    root.dataset.themePreference = preference;
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", dark ? "#0d1422" : "#f6f8fe");
    for (const button of document.querySelectorAll("[data-theme-toggle]")) {
      button.setAttribute("aria-label", "Включить " + (dark ? "светлую" : "тёмную") + " тему");
      button.title = button.getAttribute("aria-label");
      button.querySelector("[data-theme-label]").textContent = dark ? "Светлая тема" : "Тёмная тема";
      button.hidden = false;
    }
    for (const option of document.querySelectorAll("[data-theme-option]")) option.checked = option.value === preference;
    for (const group of document.querySelectorAll("[data-theme-settings]")) group.hidden = false;
    for (const status of document.querySelectorAll("[data-theme-status]")) {
      status.textContent = (preference === "system" ? "Как на устройстве: сейчас " : "Выбрана ")
        + (dark ? "тёмная тема." : "светлая тема.") + " Выбор сохраняется в этом браузере.";
    }
  }

  function chooseTheme(choice) {
    applyTheme(choice);
    try { localStorage.setItem(storageKey, preference); } catch { /* The controls still work without storage. */ }
  }

  // Apply the stored choice before styles load, avoiding a light flash on navigation.
  applyTheme(savedTheme());
  document.addEventListener("DOMContentLoaded", () => {
    applyTheme(preference);
    for (const button of document.querySelectorAll("[data-theme-toggle]")) {
      button.addEventListener("click", () => chooseTheme(root.dataset.theme === "dark" ? "light" : "dark"));
    }
    for (const option of document.querySelectorAll("[data-theme-option]")) {
      option.addEventListener("change", () => { if (option.checked) chooseTheme(option.value); });
    }
  });
  deviceTheme.addEventListener("change", () => { if (preference === "system") applyTheme("system"); });
  window.addEventListener("storage", event => {
    if (event.key === storageKey || event.key === null) applyTheme(savedTheme());
  });
  window.addEventListener("pageshow", event => { if (event.persisted) applyTheme(savedTheme()); });
})();
