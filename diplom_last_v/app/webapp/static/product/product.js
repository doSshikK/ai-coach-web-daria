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
