# app/bot/handlers/training_log.py — Журнал тренировок

## За что отвечает файл

Позволяет спортсмену записать факт выполнения тренировки из сгенерированного плана. Теперь журнал не спрашивает произвольное название первым шагом: спортсмен выбирает конкретную строку `PlanWorkout`, а запись `TrainingLog` получает `plan_workout_id`.

Диалог:
1. `/log` или кнопка «📓 Журнал» — показать последние записи и список доступных тренировок из плана
2. Спортсмен выбирает тренировку
3. Выбирает статус: выполнено / частично / пропущено
4. Оценивает RPE 1-10
5. Добавляет заметку или пишет `/skip`

## Ключевой поток

### Вход в журнал

```python
@router.message(Command("log"))
@router.message(F.text == "📓 Журнал")
async def cmd_log(message, state, user):
    logs = await list_training_logs(s, athlete.id, days=7)
    workouts = await list_available_plan_workouts(s, athlete.id, limit=10)
```

Если есть записи за неделю, бот сначала показывает краткую историю. Затем достаёт из БД доступные плановые тренировки: обычно это строки `plan_workouts` со статусом `запланировано` или `частично`.

```python
InlineKeyboardButton(
    text=f"{date_part} · {w.workout_type} · {w.title[:28]}",
    callback_data=f"log_workout:{w.id}",
)
```

Каждая кнопка содержит id плановой тренировки. Это связывает будущую запись журнала с конкретным днём и конкретной тренировкой из плана.

### Выбор тренировки

```python
@router.callback_query(TrainingLogFlow.waiting_workout, F.data.startswith("log_workout:"))
async def log_workout_chosen(cb, state, user):
    workout = await get_plan_workout(s, athlete.id, workout_id)
    await state.update_data(
        plan_workout_id=workout.id,
        day_name=workout.title,
        planned_date=...
    )
```

`get_plan_workout()` проверяет не только id тренировки, но и `athlete_id`, поэтому спортсмен не может выбрать чужую тренировку. В FSM сохраняются `plan_workout_id` и название тренировки.

### Статус, RPE и заметка

```python
@router.callback_query(TrainingLogFlow.waiting_status, F.data.startswith("log_status:"))
async def log_status(cb, state):
    await state.update_data(status=status)
    await cb.message.answer("Оцени RPE — воспринимаемое усилие (1–10):", reply_markup=scale_kb("rpe"))
```

Статус фиксирует факт выполнения плана: `выполнено`, `частично` или `пропущено`.

```python
@router.callback_query(TrainingLogFlow.waiting_rpe, F.data.startswith("rpe:"))
async def log_rpe(cb, state):
    await state.update_data(rpe=rpe)
```

RPE потом используется в метриках нагрузки и графиках дашборда.

### Сохранение

```python
await add_training_log(
    s,
    athlete.id,
    log_date=date.today(),
    day_name=data["day_name"],
    status=data["status"],
    rpe=int(data["rpe"]),
    notes=notes,
    source="manual",
    plan_workout_id=int(data["plan_workout_id"]),
)
```

`add_training_log()` создаёт строку `training_logs` и, если передан `plan_workout_id`, обновляет статус связанной строки `plan_workouts`. Так в базе видно и план, и факт.

## Что важно сказать на защите

- Журнал теперь привязан к плану, а не к произвольному тексту спортсмена.
- Одна запись журнала соответствует одной запланированной тренировке.
- `plan_workout_id` делает возможным сравнение «план / факт».
- Strava использует тот же механизм: активность тоже может получить `plan_workout_id`.

## Что такое RPE

**RPE (Rate of Perceived Exertion)** — субъективная шкала усилия 1-10. Она показывает, насколько тяжёлой была тренировка, и используется при расчёте тренировочной нагрузки.
