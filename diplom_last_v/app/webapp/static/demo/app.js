"use strict";

const scenario = document.querySelector("#scenario");
const analyze = document.querySelector("#analyze");
const feedback = document.querySelector("#analysis-feedback");
const loadError = document.querySelector("#load-error");
const dateFormatter = new Intl.DateTimeFormat("ru", {
  day: "numeric", month: "short", timeZone: "UTC",
});
const statuses = {
  draft_ready: "Черновик готов",
  needs_input: "Нужны данные",
  review_required: "Проверка тренером",
};
let selectedWeek = null;
let loadSequence = 0;

function node(tag, className, value) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (value !== undefined) element.textContent = value;
  return element;
}

function showText(id, value) {
  document.querySelector(id).textContent = value;
}

function shortDate(value) {
  return dateFormatter.format(new Date(value));
}

function entry(date, title, note, value) {
  const row = node("li", "entry");
  const time = node("time", "meta", shortDate(date));
  time.dateTime = date;
  const description = node("div", "entry-title", title);
  if (note) description.append(node("span", "entry-note", note));
  row.append(time, description, value);
  return row;
}

function renderWeek(week) {
  showText("#period", dateFormatter.formatRange(new Date(week.period_start), new Date(week.analysis_date)));
  showText("#athlete", week.name);
  showText("#sport", week.sport);
  showText("#goal", week.goal);
  showText("#training-count", week.training_log.length);
  showText("#rpe-total", week.metrics.total_rpe);
  showText("#wellness", week.metrics.wellness === null ? "—" : week.metrics.wellness + "/100");

  const journal = week.training_log.map((record) => {
    const indicator = node("span", "entry-value rpe");
    const meter = node("meter");
    meter.min = 0;
    meter.max = 10;
    meter.value = record.rpe;
    meter.setAttribute("aria-label", "Усилие из 10");
    indicator.append(meter, node("span", "", record.rpe + "/10"));
    return entry(record.date, record.title, record.notes || record.status, indicator);
  });
  document.querySelector("#journal").replaceChildren(...journal);

  const wellbeing = week.wellbeing_log.map((record) => entry(
    record.date, "Усталость " + record.fatigue + "/10", record.pain,
    node("span", "entry-value", "Сон " + record.sleep_quality + "/10"),
  ));
  if (!wellbeing.length) wellbeing.push(node("li", "entry-empty", "За эту неделю опросов пока нет."));
  document.querySelector("#wellbeing").replaceChildren(...wellbeing);

  document.querySelector("#plan").replaceChildren(...week.current_plan.map((record) => entry(
    record.date, record.title, "", node("span", "entry-value", record.minutes + " мин"),
  )));
}

async function loadWeek() {
  const value = scenario.value;
  const request = ++loadSequence;
  selectedWeek = null;
  analyze.disabled = true;
  feedback.hidden = true;
  loadError.hidden = true;
  try {
    const response = await fetch("/api/weeks/" + value);
    if (!response.ok) throw new Error();
    const week = await response.json();
    if (request !== loadSequence) return;
    selectedWeek = week;
    renderWeek(week);
    analyze.disabled = false;
  } catch {
    if (request !== loadSequence) return;
    loadError.textContent = "Карточка не загрузилась. Обновите страницу или выберите сценарий ещё раз.";
    loadError.hidden = false;
  }
}

function renderAnalysis(result, week) {
  feedback.replaceChildren(
    node("span", "status " + result.status, statuses[result.status]),
    node("p", "", result.summary),
  );
  if (result.signals.length) {
    feedback.append(node("h3", "", "Наблюдения"));
    for (const signal of result.signals) {
      const when = signal.evidence.map((item) => shortDate(item.date)).join(", ");
      feedback.append(node("p", "", when + " · " + signal.observation));
    }
  }
  if (result.draft_adjustments.length) {
    feedback.append(node("h3", "", "Предложение по плану"));
    for (const adjustment of result.draft_adjustments) {
      const session = week.current_plan.find((item) => item.session_id === adjustment.session_id);
      const label = session ? shortDate(session.date) + " · " + session.title + ". " : "";
      feedback.append(node("p", "", label + adjustment.change), node("p", "", adjustment.reason));
    }
  }
  if (result.questions.length) {
    feedback.append(node("h3", "", "Что уточнить"));
    for (const question of result.questions) feedback.append(node("p", "", question));
  }
  feedback.append(
    node("h3", "", "Следующий шаг"),
    node("p", "", result.handoff.next_action),
    node("p", "analysis-source", result.source === "ollama" ? "Анализ локальной моделью" : "Проверка по правилам тренера"),
  );
}

analyze.addEventListener("click", async () => {
  const week = selectedWeek;
  if (!week) return;
  analyze.disabled = true;
  scenario.disabled = true;
  feedback.replaceChildren(node("p", "", "Проверяем записи за неделю…"));
  feedback.hidden = false;
  feedback.setAttribute("aria-busy", "true");
  try {
    const response = await fetch("/api/weeks/" + scenario.value + "/analysis", {method: "POST"});
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Анализ временно недоступен.");
    renderAnalysis(result, week);
  } catch (error) {
    const message = error instanceof TypeError ? "Связь с кабинетом прервалась. Повторите анализ." : error.message;
    feedback.replaceChildren(node("span", "status needs_input", "Анализ недоступен"), node("p", "", message));
  } finally {
    feedback.removeAttribute("aria-busy");
    scenario.disabled = false;
    analyze.disabled = false;
  }
});

scenario.addEventListener("change", loadWeek);
loadWeek();
