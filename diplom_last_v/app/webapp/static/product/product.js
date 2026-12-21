"use strict";
document.body.classList.add("has-navigation-js");
document.querySelector("[data-print]")?.addEventListener("click", () => window.print());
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
  let revealed = false;
  for (let section = target; section; section = section.parentElement) {
    if (section.tagName === "DETAILS" && !section.open) {
      section.open = true;
      revealed = true;
    }
  }
  if (revealed) target.scrollIntoView();
}
openLinkedDetails();
document.addEventListener("invalid", event => {
  for (let parent = event.target.parentElement; parent; parent = parent.parentElement) {
    if (parent.tagName === "DETAILS") parent.open = true;
  }
}, true);
window.addEventListener("hashchange", openLinkedDetails);
const workoutDate = document.querySelector("#single-workout-date");
const workoutCalendar = document.querySelector("[data-workout-calendar]");
if (workoutDate && workoutCalendar) {
  const monthLabel = workoutCalendar.querySelector("[data-calendar-month]");
  const days = workoutCalendar.querySelector("[data-calendar-days]");
  const previous = workoutCalendar.querySelector("[data-month-change='-1']");
  const next = workoutCalendar.querySelector("[data-month-change='1']");
  const monthFormat = new Intl.DateTimeFormat("ru", {month: "long", year: "numeric", timeZone: "UTC"});
  const dayFormat = new Intl.DateTimeFormat("ru", {dateStyle: "full", timeZone: "UTC"});
  function selectedMonth() {
    const value = workoutDate.value;
    const day = value >= workoutDate.min && value <= workoutDate.max ? value : workoutDate.min;
    return new Date(`${day.slice(0, 7)}-01T00:00:00Z`);
  }
  let month = selectedMonth();
  function drawMonth() {
    const year = month.getUTCFullYear();
    const index = month.getUTCMonth();
    const last = new Date(Date.UTC(year, index + 1, 0));
    const iso = day => day.toISOString().slice(0, 10);
    monthLabel.textContent = monthFormat.format(month);
    previous.disabled = workoutDate.min.slice(0, 7) >= iso(month).slice(0, 7);
    next.disabled = workoutDate.max.slice(0, 7) <= iso(month).slice(0, 7);
    days.replaceChildren();
    for (const weekday of ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]) {
      const label = document.createElement("span");
      label.textContent = weekday;
      days.append(label);
    }
    for (let gap = 0; gap < (month.getUTCDay() + 6) % 7; gap++) days.append(document.createElement("span"));
    for (let number = 1; number <= last.getUTCDate(); number++) {
      const day = new Date(Date.UTC(year, index, number));
      const value = iso(day);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "button secondary compact";
      button.textContent = number;
      button.setAttribute("aria-label", dayFormat.format(day));
      button.setAttribute("aria-pressed", String(value === workoutDate.value));
      button.disabled = value < workoutDate.min || value > workoutDate.max;
      button.addEventListener("click", () => {
        workoutDate.value = value;
        workoutDate.dispatchEvent(new Event("change", {bubbles: true}));
        workoutCalendar.open = false;
        workoutCalendar.querySelector("summary").focus();
      });
      days.append(button);
    }
  }
  for (const button of [previous, next]) {
    button.addEventListener("click", () => {
      month.setUTCMonth(month.getUTCMonth() + Number(button.dataset.monthChange));
      drawMonth();
    });
  }
  workoutDate.addEventListener("change", () => {
    month = selectedMonth();
    drawMonth();
  });
  drawMonth();
}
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
    if (title) {
      title.disabled = Boolean(workout?.value);
      title.required = !title.disabled;
    }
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

for (const group of document.querySelectorAll("[data-workout-wellbeing]")) {
  const {fatigue, sleep_quality: sleep, has_pain: hasPain, pulse} = group.closest("form").elements;
  function updateWellbeing() {
    const required = Boolean(fatigue.value || sleep.value || hasPain.checked || pulse.value);
    fatigue.required = sleep.required = required;
  }
  group.addEventListener("input", updateWellbeing);
  updateWellbeing();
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
}

for (const details of document.querySelectorAll("[data-pain-details]")) {
  const hasPain = details.closest("form").elements.has_pain;
  function updatePain() {
    details.hidden = !hasPain.checked;
    for (const field of details.querySelectorAll("input,textarea")) field.disabled = details.hidden;
  }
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


// A concrete prescription is submitted as typed exercise rows, never arbitrary HTML.
for (const editor of document.querySelectorAll('[data-program-editor]')) {
  const form=editor.closest('form');
  const rows=editor.querySelector('[data-program-rows]');
  const enabled=editor.querySelector('[data-program-enabled]');
  const hidden=editor.querySelector('[name=prescription_json]');
  function exerciseMode(row) {
    const selector=row.querySelector('[data-exercise-id]');
    return selector.value==='custom'
      ? row.querySelector('[data-custom-mode]').value
      : selector.selectedOptions[0]?.dataset.mode;
  }
  function updateRow(row) {
    const custom=row.querySelector('[data-custom-exercise]');
    custom.hidden=row.querySelector('[data-exercise-id]').value!=='custom';
    custom.disabled=custom.hidden;
    const mode=exerciseMode(row);
    const volume=row.querySelector('[data-volume]');
    row.querySelector('[data-volume-label]').textContent=({reps:'Повторы на подход / сторону',time:'Секунд на подход / сторону',distance:'Метров за отрезок'})[mode]||'Объём';
    volume.step=mode==='distance'?'25':'1';
    volume.min=mode==='distance'?'25':mode==='time'?'10':'1';
    volume.max=mode==='distance'?'10000':mode==='time'?'3600':'30';
  }
  function serialize() {
    hidden.value=enabled.checked?JSON.stringify([...rows.querySelectorAll('[data-program-row]')].map(row=>{
      const selector=row.querySelector('[data-exercise-id]');
      const mode=exerciseMode(row);
      const amount=Number(row.querySelector('[data-volume]').value);
      const entry={exercise_id:selector.value,phase:row.querySelector('[data-phase]').value,
        sets:Number(row.querySelector('[data-sets]').value),repetitions:mode==='reps'?amount:null,
        work_seconds:mode==='time'?amount:null,distance_m:mode==='distance'?amount:null,
        rest_seconds:Number(row.querySelector('[data-rest]').value),effort:Number(row.querySelector('[data-effort]').value)};
      if (selector.value==='custom') {
        const definition=JSON.parse(row.querySelector('[data-custom-exercise]').dataset.definition);
        const name=row.querySelector('[data-custom-name]').value.trim();
        const activity=row.querySelector('[data-custom-activity]').value;
        const sameExercise=name===definition.name && activity===definition.activity && mode===definition.mode;
        entry.custom_exercise={
          name,mode,activity,
          technique:row.querySelector('[data-custom-technique]').value.trim(),
          equipment:[
            ...[...row.querySelector('[data-custom-equipment]').selectedOptions].map(option=>option.value),
            ...row.querySelector('[data-custom-equipment-text]').value.split(',').map(value=>value.trim()).filter(Boolean),
          ],
          unilateral:row.querySelector('[data-custom-unilateral]').checked,
          targets:sameExercise?definition.targets:[],
          movement_tags:sameExercise?definition.movement_tags:[],
          movement_pattern:sameExercise?definition.movement_pattern:'other'
        };
      }
      return entry;
    })):'';
    for (const control of rows.querySelectorAll('input,select')) control.disabled=!enabled.checked;
    const focus=editor.querySelector('[name=prescription_focus]');focus.required=enabled.checked;
    if (form.elements.minutes) form.elements.minutes.readOnly=enabled.checked;
    if (form.elements.instructions) form.elements.instructions.readOnly=enabled.checked;
  }
  editor.addEventListener('change',event=>{const row=event.target.closest('[data-program-row]');if(row)updateRow(row);serialize();});
  editor.addEventListener('input',serialize);
  editor.querySelector('[data-add-exercise]').addEventListener('click',()=>{
    if(rows.querySelectorAll('[data-program-row]').length>=12)return;
    const clone=editor.querySelector('[data-program-template]').content.cloneNode(true);
    updateRow(clone.querySelector('[data-program-row]'));
    rows.append(clone);enabled.checked=true;serialize();
  });
  rows.addEventListener('click',event=>{if(event.target.closest('[data-remove-exercise]')){event.target.closest('[data-program-row]').remove();serialize();}});
  for(const row of rows.querySelectorAll('[data-program-row]'))updateRow(row);
  form.addEventListener('submit',serialize);serialize();
}
for(const form of document.querySelectorAll('form[data-journal]')){
  const target=form.elements.exercise_results;
  if(!target)continue;
  form.addEventListener('submit',()=>{
    const result=[];
    if(form.elements.status.value!=='Пропущено')for(const row of form.querySelectorAll('[data-exercise-result]')){
      const sets=row.querySelector('[data-result-field=completed_sets]');
      if(sets.value==='')continue;
      const entry={exercise_id:row.dataset.exerciseResult,completed_sets:Number(sets.value)};
      for(const field of row.querySelectorAll('[data-result-field]'))entry[field.dataset.resultField]=field.value===''?null:Number(field.value);
      result.push(entry);
    }
    target.value=JSON.stringify(result);
  });
}
const catalogueSearch=document.querySelector('[data-catalog-search]');
catalogueSearch?.addEventListener('input',()=>{const query=catalogueSearch.value.toLocaleLowerCase().trim();for(const entry of document.querySelectorAll('[data-catalog-entry]'))entry.hidden=!entry.textContent.toLocaleLowerCase().includes(query);});

const intakeDraftPrefix = "ai-coach:intake:";
for (const form of document.querySelectorAll("form[data-intake-draft]")) {
  const key = intakeDraftPrefix + form.dataset.intakeDraft;
  const status = form.querySelector("[data-intake-draft-status]");
  const fields = [...form.elements].filter(field =>
    field.matches("input[name]:not([type=hidden]), textarea[name], select[name]"));
  const values = () => fields.map(field => field.type === "checkbox" ? field.checked : field.value);
  const base = JSON.stringify(values());
  try {
    if (form.dataset.saved === "true") sessionStorage.removeItem(key);
    const draft = JSON.parse(sessionStorage.getItem(key) || "null");
    if (draft && draft.base === base && draft.values.length === fields.length) {
      fields.forEach((field, index) => {
        if (field.type === "checkbox") field.checked = draft.values[index];
        else field.value = draft.values[index];
      });
      status.textContent = "Восстановлен черновик анкеты из этой вкладки.";
      status.hidden = false;
    }
  } catch {
    // The form remains usable when the browser blocks storage.
  }
  form.addEventListener("input", () => {
    try {
      sessionStorage.setItem(key, JSON.stringify({base, values: values()}));
      status.textContent = "Черновик сохранён в этой вкладке.";
      status.hidden = false;
    } catch {
      status.hidden = true;
    }
  });
}
for (const form of document.querySelectorAll('form[action="/logout"]')) {
  form.addEventListener("submit", () => {
    try {
      for (const key of Object.keys(sessionStorage)) {
        if (key.startsWith(intakeDraftPrefix)) sessionStorage.removeItem(key);
      }
    } catch {
      // Storage is optional.
    }
  });
}

for (const group of document.querySelectorAll('[data-training-places]')) {
  const choices = [...group.querySelectorAll('input[type=checkbox]')];
  const other = group.querySelector('input[value=other]');
  const label = group.querySelector('[data-other-place]');
  const description = label.querySelector('input');
  const update = () => {
    choices[0].setCustomValidity(choices.some(choice => choice.checked) ? '' : 'Отметьте хотя бы одно место занятий.');
    label.hidden = !other.checked;
    description.disabled = !other.checked;
    description.required = other.checked;
  };
  group.addEventListener('change', update);
  update();
}

for (const calendar of document.querySelectorAll("[data-draft-calendar]")) {
  const form = calendar.querySelector("[data-move-draft-form]");
  let dragged = null;
  calendar.addEventListener("dragstart", event => {
    dragged = event.target.closest("[data-move-draft]");
    if (dragged) {
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", dragged.dataset.moveDraft);
    }
  });
  calendar.addEventListener("dragend", () => { dragged = null; });
  calendar.addEventListener("dragover", event => {
    if (dragged && event.target.closest("[data-draft-day]")) event.preventDefault();
  });
  calendar.addEventListener("drop", event => {
    const target = event.target.closest("[data-draft-day]");
    if (!dragged || !target) return;
    event.preventDefault();
    if (target.contains(dragged)) return;
    form.elements.workout_id.value = dragged.dataset.moveDraft;
    form.elements.day.value = target.dataset.draftDay;
    form.requestSubmit();
  });
}
