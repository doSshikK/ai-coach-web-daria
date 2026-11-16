"use strict";

for (const form of document.querySelectorAll("form[data-async-label]")) {
  const submit = form.querySelector("button[type=submit]");
  const idle = submit.textContent;
  form.addEventListener("submit", () => {
    submit.textContent = form.dataset.asyncLabel;
    submit.disabled = true;
    form.setAttribute("aria-busy", "true");
  });
  window.addEventListener("pageshow", () => {
    submit.textContent = idle;
    submit.disabled = false;
    form.removeAttribute("aria-busy");
  });
}
for (const form of document.querySelectorAll("form[data-confirm]")) {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
}
for (const button of document.querySelectorAll("[data-copy]")) {
  const input = document.getElementById(button.dataset.copy);
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(input.value);
      button.textContent = "Код скопирован";
    } catch {
      input.focus();
      input.select();
      button.textContent = "Код выделен";
    }
  });
}
for (const button of document.querySelectorAll("[data-back]")) {
  button.addEventListener("click", () => window.history.back());
}
for (const form of document.querySelectorAll("form[data-journal]")) {
  const status = form.elements.status;
  const rpe = form.elements.rpe;
  const workout = form.elements.workout_id;
  const title = form.elements.title;
  function updateFields() {
    rpe.disabled = status.value === "Пропущено";
    rpe.required = !rpe.disabled;
    title.disabled = Boolean(workout?.value);
    title.required = !title.disabled;
  }
  status.addEventListener("change", updateFields);
  workout?.addEventListener("change", updateFields);
  updateFields();
}
