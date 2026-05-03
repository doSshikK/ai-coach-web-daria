# app/bot/handlers/athlete.py — Онбординг и команды спортсмена

## За что отвечает файл

Обрабатывает весь «путь спортсмена»:
1. **Анкета** (онбординг): возраст → спорт → уровень → цель → кол-во тренировок
2. **Выбор тренера**: спортсмен вводит `coach_key`, тренеру уходит заявка
3. **Кнопки главного меню**: 📋 План, 🍎 Питание, 💪 Самочувствие, 👨‍🏫 Тренер
4. **Команды**: `/coach`, `/plan`, `/nutrition`, `/checkin`

## Код с объяснениями

### Константы — варианты ответов

```python
SPORTS = ["Бег", "Плавание", "Баскетбол", "Велосипед"]
LEVELS = ["Начинающий", "Любитель", "Полупрофессионал", "Профессионал"]
GOALS = ["Похудение", "Набор мышечной массы", "Выносливость",
         "Подготовка к соревнованиям", "Общая физическая форма"]
```
Заранее определённые списки вариантов для inline-кнопок анкеты. В проекте оставлены только 4 вида спорта: бег, плавание, баскетбол и велосипед.

### Вспомогательная функция клавиатуры

```python
def _choice_kb(items: list[str], prefix: str) -> InlineKeyboardMarkup:
    """Вертикальная inline-клавиатура выбора из фиксированного списка."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=item, callback_data=f"{prefix}:{item}")]
            for item in items
        ]
    )
```
Генерирует вертикальный список кнопок из переданного списка. `callback_data=f"{prefix}:{item}"` → например `"sport:Бег"`.

---

### Шаги онбординга

#### Шаг 1: Возраст

```python
@router.message(AthleteOnboarding.waiting_age)
async def ob_age(message: Message, state: FSMContext, user: User) -> None:
    text = (message.text or "").strip()
    if not text.isdigit() or not (10 <= int(text) <= 80):
        await message.answer("Нужно число от 10 до 80. Попробуй снова.")
        return
    await state.update_data(age=int(text))
    await message.answer("Выбери вид спорта:", reply_markup=_choice_kb(SPORTS, "sport"))
    await state.set_state(AthleteOnboarding.waiting_sport)
```
- `AthleteOnboarding.waiting_age` — фильтр: обрабатываем только пока пользователь в этом состоянии
- `text.isdigit()` — проверяем что введено число
- `10 <= int(text) <= 80` — проверяем диапазон (валидация)
- `state.update_data(age=...)` — сохраняем возраст в FSM-хранилище
- `state.set_state(waiting_sport)` — переходим к следующему шагу

#### Шаги 2-4: Спорт, Уровень, Цель

```python
@router.callback_query(AthleteOnboarding.waiting_sport, F.data.startswith("sport:"))
async def ob_sport(cb: CallbackQuery, state: FSMContext) -> None:
    sport = cb.data.split(":", 1)[1]
    await state.update_data(sport=sport)
    await cb.message.edit_text(f"Вид спорта: <b>{sport}</b>")
    await cb.message.answer("Твой уровень?", reply_markup=_choice_kb(LEVELS, "level"))
    await state.set_state(AthleteOnboarding.waiting_level)
    await cb.answer()

@router.callback_query(AthleteOnboarding.waiting_level, F.data.startswith("level:"))
async def ob_level(cb: CallbackQuery, state: FSMContext) -> None:
    level = cb.data.split(":", 1)[1]
    await state.update_data(level=level)
    await cb.message.edit_text(f"Уровень: <b>{level}</b>")
    await cb.message.answer("Какая у тебя цель?", reply_markup=_choice_kb(GOALS, "goal"))
    await state.set_state(AthleteOnboarding.waiting_goal)
    await cb.answer()

@router.callback_query(AthleteOnboarding.waiting_goal, F.data.startswith("goal:"))
async def ob_goal(cb: CallbackQuery, state: FSMContext) -> None:
    goal = cb.data.split(":", 1)[1]
    await state.update_data(goal=goal)
    await cb.message.edit_text(f"Цель: <b>{goal}</b>")
    await cb.message.answer("Сколько тренировок в неделю планируешь? (1–7)")
    await state.set_state(AthleteOnboarding.waiting_sessions)
    await cb.answer()
```
- `cb: CallbackQuery` — явный тип аргумента. `CallbackQuery` — это объект нажатия inline-кнопки в Telegram (в отличие от `Message` — обычного текстового сообщения)
- `F.data.startswith("sport:")` — фильтр: только кнопки с префиксом `"sport:"`
- `cb.data.split(":", 1)[1]` — берём часть после двоеточия: `"sport:Бег"` → `"Бег"`. Число `1` — ограничение: максимум 1 разбиение (защита если значение содержит `:`)
- `cb.message.edit_text(...)` — редактируем предыдущее сообщение (убираем кнопки, показываем выбор)
- `await cb.answer()` — обязательный вызов! Без него у пользователя в Telegram кружится «загрузка» на кнопке вечно. Отвечает серверу Telegram «ок, нажатие получено»

#### Шаг 5: Количество тренировок + сохранение

```python
@router.message(AthleteOnboarding.waiting_sessions)
async def ob_sessions(message: Message, state: FSMContext, user: User) -> None:
    sessions = int(text)
    data = await state.get_data()   # получаем всё накопленное: age, sport, level, goal
    
    async with get_session() as s:
        athlete = await get_athlete_by_user_id(s, user.id)
        await update_athlete_profile(
            s, athlete.id,
            age=data.get("age"),
            sport=data.get("sport"),
            level=data.get("level"),
            goal=data.get("goal"),
            sessions_per_week=sessions,
        )
    
    await state.clear()
    await message.answer(
        "Отлично, анкета сохранена! 💪\n"
        "Теперь выбери тренера через кнопку «👨‍🏫 Тренер» или команду /coach.",
        reply_markup=athlete_main_kb(),
    )
```
- `state.get_data()` — получаем все сохранённые шаги (age, sport, level, goal)
- Сохраняем всё в БД одним вызовом `update_athlete_profile()`
- `state.clear()` — завершаем диалог онбординга

---

### Выбор тренера

```python
@router.message(F.text == "👨‍🏫 Тренер")
@router.message(Command("coach"))
async def cmd_choose_coach(message, state, user):
    await message.answer("Введи ID тренера.")
    await state.set_state(CoachJoinFlow.waiting_coach_key)
```
Спортсмен вводит уникальный ID тренера (`coach_key`). Этот ключ тренер видит в `/settings`.

```python
coach = await find_coach_by_key(s, key)
req = await create_coach_join_request(s, athlete.id, coach.id)
```
- `find_coach_by_key()` ищет тренера по `coach_key` или названию бренда.
- `create_coach_join_request()` создаёт заявку со статусом `pending`.
- Тренеру отправляется inline-кнопка «Принять / Отклонить».
- После принятия спортсмен получает welcome-message, а `athlete.coach_id` привязывается к тренеру.

---

### Команда `/plan`

```python
@router.message(F.text == "📋 План")
@router.message(Command("plan"))
async def cmd_plan(message: Message, state: FSMContext, user: User) -> None:
    parts = (message.text or "").split()
    if len(parts) > 1 and parts[1].isdigit():
        await state.update_data(plan_weeks=max(1, min(4, int(parts[1]))))
        await _generate_plan(message, state, user)
        return

    await message.answer("На сколько недель составить план?", reply_markup=...)
    await state.set_state(PlanQuestionnaire.waiting_weeks)
```
Кнопка и команда ведут в один handler. `/plan 2` сразу запускает генерацию на 2 недели, без дополнительного вопроса.

```python
async def _generate_plan(message, state, user):
    ...
    data = await state.get_data()
    weeks = data.get("plan_weeks", 1)
    await message.answer("⏳ Формирую план…")
    
    response = await run_agent(
        f"Составь план тренировок на {weeks} нед.",
        athlete={...профиль спортсмена...},
        brand_name=brand,
        base_program=base_program,
    )
    
    workouts = extract_plan_workouts(response)

    # Сохраняем план в БД
    async with get_session() as s:
        await add_plan(s, athlete.id, title=..., content=response, weeks=weeks, workouts=workouts)
    
    for part in chunk_text(format_for_telegram(response)):
        await message.answer(part)
```
1. Показываем «⏳ подождите»
2. Вызываем LLM-агент → он генерирует план
3. `extract_plan_workouts()` разбирает текст на отдельные тренировки: неделя, день, тип, дата, содержание
4. `add_plan(..., workouts=workouts)` сохраняет полный текст в `plans`, а каждую тренировку — отдельной строкой `plan_workouts`
5. `format_for_telegram()` убирает Markdown-таблицы вида `|---|---|` и превращает их в списки, чтобы текст нормально читался в Telegram

---

### Питание и Самочувствие

```python
@router.message(F.text == "🍎 Питание")
@router.message(Command("nutrition"))
async def cmd_nutrition(message, user):
    ...
    response = await run_agent("Дай рекомендации по питанию...", athlete={...})
    await add_nutrition_plan(s, athlete.id, title=..., content=response)
```
Аналогично плану, но другой инструмент агента (`nutrition_recommendation`). Ответ сохраняется в `nutrition_plans`, поэтому тренер видит последние рекомендации по питанию в карточке спортсмена.

```python
@router.message(F.text == "💪 Самочувствие")
@router.message(Command("checkin"))
async def cmd_checkin(message, state, user):
    from app.bot.keyboards import scale_kb
    await message.answer("Оцени усталость (1-10):", reply_markup=scale_kb("fatigue"))
    await state.set_state(DailyPoll.waiting_fatigue)
```
Вход в ежедневный опрос — переходим в состояние `waiting_fatigue`, дальше обрабатывает `handlers/poll.py`.

## Паттерны в файле

- **Двойная декорация** `@router.message(F.text == "📋 План")` + `@router.message(Command("plan"))` — один handler на два разных триггера
- **FSM через state.update_data()** — накапливаем данные по шагам, в конце сохраняем всё сразу
- **Разделение логики**: handler → `_generate_plan()` — вынесено в отдельную функцию для переиспользования
