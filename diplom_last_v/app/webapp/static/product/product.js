"use strict";
document.body.classList.add("has-navigation-js");
const navigationToggle = document.querySelector("[data-nav-toggle]");
navigationToggle?.addEventListener("click", () => {
  const sidebar = navigationToggle.closest(".sidebar");
  const open = sidebar.toggleAttribute("data-open");
  navigationToggle.setAttribute("aria-expanded", String(open));
  navigationToggle.setAttribute("aria-label", open ? "Закрыть меню" : "Открыть меню");
});

const journalForms = [...document.querySelectorAll("form[data-journal],form[data-checkin]")];
function journalValues(form, ignoredName) {
  return [...form.elements].filter(field => field.name && !["csrf", "submission_key", ignoredName].includes(field.name))
    .map(field => [field.name, field.type === "checkbox" ? field.checked : field.value]);
}
const journalBaselines = new Map(journalForms.map(form => [form, journalValues(form)]));
function hasJournalChanges(changedForm, ignoredName) {
  return journalForms.some(form => {
    const ignored = form === changedForm ? ignoredName : undefined;
    const initial = journalBaselines.get(form).filter(([name]) => name !== ignored);
    return JSON.stringify(initial) !== JSON.stringify(journalValues(form, ignored));
  });
}

const journalNavigationDialog = document.getElementById("journal-navigation-dialog");
let journalNavigationPending = false;
function confirmJournalNavigation() {
  if (!journalNavigationDialog?.showModal) return Promise.resolve(window.confirm("Несохранённые изменения будут потеряны. Перейти?"));
  return new Promise(resolve => {
    journalNavigationDialog.returnValue = "stay";
    journalNavigationDialog.querySelector("[data-keep-journal]").onclick = () => journalNavigationDialog.close("stay");
    journalNavigationDialog.querySelector("[data-leave-journal]").onclick = () => journalNavigationDialog.close("leave");
    journalNavigationDialog.addEventListener("close", () => resolve(journalNavigationDialog.returnValue === "leave"), {once:true});
    journalNavigationDialog.showModal();
  });
}

function openLinkedDetails() {
  if (!location.hash) return;
  const target = document.getElementById(location.hash.slice(1));
  if (target?.tagName === "DETAILS") target.open = true;
}
openLinkedDetails();
window.addEventListener("hashchange", openLinkedDetails);
document.addEventListener("click", event => {
  for (const menu of document.querySelectorAll(".profile-menu[open]")) {
    if (!menu.contains(event.target)) menu.open = false;
  }
});

for (const form of document.querySelectorAll("form[data-async-label]")) {
  const buttons = [...form.querySelectorAll("button[type=submit]")];
  const idle = buttons.map(button => button.textContent);
  form.addEventListener("submit", event => {
    const submit = event.submitter || buttons[0];
    // Disabled submit buttons are omitted from FormData; preserve the chosen action.
    if (submit.name) {
      const action = document.createElement("input");
      action.type = "hidden";
      action.name = submit.name;
      action.value = submit.value;
      action.dataset.asyncAction = "";
      form.append(action);
    }
    submit.textContent = submit.dataset.asyncLabel || form.dataset.asyncLabel;
    buttons.forEach(button => { button.disabled = true; });
    form.setAttribute("aria-busy", "true");
  });
  window.addEventListener("pageshow", () => {
    buttons.forEach((button, index) => { button.textContent = idle[index]; button.disabled = false; });
    form.querySelectorAll("[data-async-action]").forEach(field => field.remove());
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
    const initial = workout.value;
    workout.addEventListener("change", async () => {
      if (journalNavigationPending) return;
      journalNavigationPending = true;
      if (hasJournalChanges(form, "workout_id") && !await confirmJournalNavigation()) {
        workout.value = initial;
        updateFields();
        journalNavigationPending = false;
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
  day.addEventListener("change", async () => {
    if (!day.validity.valid || journalNavigationPending) return;
    journalNavigationPending = true;
    if (hasJournalChanges(form, "day") && !await confirmJournalNavigation()) {
      day.value = initialDay;
      journalNavigationPending = false;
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

const checkoutDialog = document.getElementById("checkout-dialog");
if (checkoutDialog && typeof checkoutDialog.showModal === "function") {
  let checkoutTrigger;
  for (const link of document.querySelectorAll("[data-open-checkout]")) {
    link.addEventListener("click", event => {
      event.preventDefault();
      checkoutTrigger = link;
      if (!checkoutDialog.open) checkoutDialog.showModal();
    });
  }
  for (const control of checkoutDialog.querySelectorAll("[data-close-checkout]")) {
    control.addEventListener("click", event => {
      event.preventDefault();
      checkoutDialog.close();
    });
  }
  checkoutDialog.addEventListener("click", event => {
    if (event.target === checkoutDialog) checkoutDialog.close();
  });
  checkoutDialog.addEventListener("close", () => checkoutTrigger?.focus());
}
for (const method of document.querySelectorAll("[data-payment-method]")) {
  method.addEventListener("change", () => {
    const sheet = method.closest(".checkout-sheet");
    const card = method.value === "card";
    sheet.querySelector("[data-payment-title]").textContent = card ? "Оплата банковской картой" : "Оплата через СБП";
    sheet.querySelector("[data-payment-description]").textContent = card
      ? "На следующем шаге откроется платёжная страница банка."
      : "На следующем шаге можно будет выбрать банк для оплаты.";
  });
}

const settingsNavigation = document.querySelector('.settings-nav');
if (settingsNavigation) {
  function updateSettingsNavigation() {
    const section = location.hash === '#sessions-settings' ? '#password-settings' : (location.hash || '#profile-settings');
    for (const link of settingsNavigation.querySelectorAll('a')) {
      if (link.hash === section) link.setAttribute('aria-current', 'location');
      else link.removeAttribute('aria-current');
    }
  }
  updateSettingsNavigation();
  window.addEventListener('hashchange', updateSettingsNavigation);
}
