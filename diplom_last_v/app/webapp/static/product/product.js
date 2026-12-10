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
  const workout = form.querySelector("select[name=workout_id]") || form.querySelector("input[name=workout_id]");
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
  if (workout?.matches("select:not(:disabled)")) {
    let dirty = false;
    const initial = workout.value;
    form.addEventListener("input", (event) => { if (event.target !== workout) dirty = true; });
    workout.addEventListener("change", () => {
      if (dirty && !window.confirm("Открыть другую тренировку? Несохранённые изменения формы будут потеряны.")) {
        workout.value = initial;
        updateFields();
        return;
      }
      const url = new URL(window.location.href);
      url.search = "";
      url.searchParams.set("tab", "journal");
      if (workout.value) url.searchParams.set("planned", workout.value);
      url.hash = "log-workout";
      window.location.assign(url);
    });
  }
}

for (const form of document.querySelectorAll("form[data-checkin]")) {
  const day = form.elements.day;
  const initialDay = day.value;
  let dirty = false;
  form.addEventListener("input", (event) => { if (event.target !== day) dirty = true; });
  day.addEventListener("change", () => {
    if (!day.validity.valid) return;
    if (dirty && !window.confirm("Открыть опрос за другой день? Несохранённые изменения формы будут потеряны.")) {
      day.value = initialDay;
      return;
    }
    const url = new URL(window.location.href);
    url.searchParams.set("tab", "journal");
    url.searchParams.set("checkin_day", day.value);
    url.hash = "checkin-form";
    window.location.assign(url);
  });
  const hasPain = form.elements.has_pain;
  const pain = form.elements.pain;
  function updatePain() { pain.disabled = !hasPain.checked; }
  hasPain.addEventListener("change", updatePain);
  updatePain();
}

const rosterFilter = document.querySelector("[data-roster-filter]");
if (rosterFilter) {
  const search = rosterFilter.querySelector("[data-roster-search]");
  const attention = rosterFilter.querySelector("[data-roster-attention]");
  const members = document.querySelectorAll("[data-roster-member]");
  const empty = document.querySelector("[data-roster-empty]");

  function filterRoster() {
    const query = search.value.trim().toLocaleLowerCase("ru");
    let matches = 0;
    for (const member of members) {
      const textMatches = member.dataset.search.toLocaleLowerCase("ru").includes(query);
      const signalMatches = !attention.checked || member.dataset.attention === "1";
      member.hidden = !(textMatches && signalMatches);
      if (!member.hidden) matches++;
    }
    empty.hidden = matches !== 0;
  }

  rosterFilter.hidden = false;
  filterRoster();
  search.addEventListener("input", filterRoster);
  attention.addEventListener("change", filterRoster);
}

const logoutDialog = document.getElementById("logout-dialog");
if (logoutDialog && typeof logoutDialog.showModal === "function") {
  let logoutTrigger;
  for (const link of document.querySelectorAll("[data-logout]")) {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      logoutTrigger = link;
      logoutDialog.showModal();
    });
  }
  logoutDialog.querySelector("[data-cancel-logout]").addEventListener("click", () => logoutDialog.close());
  logoutDialog.addEventListener("click", (event) => {
    if (event.target === logoutDialog) logoutDialog.close();
  });
  logoutDialog.addEventListener("close", () => logoutTrigger?.focus());
}
