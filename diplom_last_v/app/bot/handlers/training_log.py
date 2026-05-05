# ============================================================
# app/bot/handlers/training_log.py — Журнал тренировок
# ============================================================

from __future__ import annotations

from datetime import date

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.bot.keyboards import athlete_main_kb, scale_kb, training_status_kb
from app.bot.states import TrainingLogFlow
from app.db import get_session
from app.db.models import Role, User
from app.db.repo import (
    add_training_log,
    get_athlete_by_user_id,
    get_plan_workout,
    list_available_plan_workouts,
    list_training_logs,
)

router = Router(name="training_log")


def _format_log_line(log) -> str:
    rpe_part = "" if log.status == "пропущено" else f" · RPE {log.rpe}"
    return f"• {log.log_date} — {log.day_name}: {log.status}{rpe_part}"


@router.message(Command("log"))
@router.message(F.text == "📓 Журнал")
async def cmd_log(message: Message, state: FSMContext, user: User | None) -> None:
    if not user or user.role != Role.ATHLETE:
        await message.answer("Только для спортсменов.")
        return

    # Короткая форма: "/log" → показать последние записи и выбрать плановую тренировку.
    parts = (message.text or "").split(maxsplit=1)
    athlete = None
    if len(parts) == 1 and parts[0].lower() != "📓 журнал":
        async with get_session() as s:
            athlete = await get_athlete_by_user_id(s, user.id)
            logs = await list_training_logs(s, athlete.id, days=7) if athlete else []
        if logs:
            lines = ["<b>Журнал за неделю:</b>"]
            for log in logs:
                lines.append(_format_log_line(log))
            await message.answer("\n".join(lines))

    async with get_session() as s:
        athlete = athlete or await get_athlete_by_user_id(s, user.id)
        workouts = await list_available_plan_workouts(s, athlete.id, limit=10) if athlete else []

    if not workouts:
        await message.answer(
            "Нет запланированных тренировок для отметки.\n"
            "Сначала сгенерируй план через «📋 План», затем возвращайся в журнал.",
            reply_markup=athlete_main_kb(),
        )
        await state.clear()
        return

    rows = []
    for w in workouts:
        date_part = w.planned_date.isoformat() if w.planned_date else f"день {w.day_number}"
        rows.append([
            InlineKeyboardButton(
                text=f"{date_part} · {w.workout_type} · {w.title[:28]}",
                callback_data=f"log_workout:{w.id}",
            )
        ])
    await message.answer(
        "Выбери тренировку из плана, которую хочешь отметить:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await state.set_state(TrainingLogFlow.waiting_workout)


@router.message(Command("cancel"), TrainingLogFlow.waiting_workout)
@router.message(Command("cancel"), TrainingLogFlow.waiting_status)
@router.message(Command("cancel"), TrainingLogFlow.waiting_rpe)
@router.message(Command("cancel"), TrainingLogFlow.waiting_notes)
async def cancel_log(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Отменено.", reply_markup=athlete_main_kb())


@router.callback_query(TrainingLogFlow.waiting_workout, F.data.startswith("log_workout:"))
async def log_workout_chosen(cb: CallbackQuery, state: FSMContext, user: User) -> None:
    workout_id = int(cb.data.split(":", 1)[1])
    async with get_session() as s:
        athlete = await get_athlete_by_user_id(s, user.id)
        workout = await get_plan_workout(s, athlete.id, workout_id) if athlete else None
    if workout is None:
        await cb.answer("Тренировка не найдена")
        return
    await state.update_data(
        plan_workout_id=workout.id,
        day_name=workout.title,
        planned_date=workout.planned_date.isoformat() if workout.planned_date else "",
    )
    await cb.message.edit_text(
        f"Выбрана тренировка:\n"
        f"<b>{workout.title}</b>\n"
        f"Тип: {workout.workout_type}\n"
        f"День: {workout.day_name}"
    )
    await cb.message.answer("Как выполнена?", reply_markup=training_status_kb())
    await state.set_state(TrainingLogFlow.waiting_status)
    await cb.answer()


@router.callback_query(TrainingLogFlow.waiting_status, F.data.startswith("log_status:"))
async def log_status(cb: CallbackQuery, state: FSMContext, user: User) -> None:
    status = cb.data.split(":", 1)[1]
    await state.update_data(status=status)
    await cb.message.edit_text(f"Статус: <b>{status}</b>")
    if status == "пропущено":
        data = await state.get_data()
        await state.clear()
        async with get_session() as s:
            athlete = await get_athlete_by_user_id(s, user.id)
            if athlete is None:
                await cb.message.answer("Нет профиля спортсмена.", reply_markup=athlete_main_kb())
                await cb.answer()
                return
            await add_training_log(
                s,
                athlete.id,
                log_date=date.today(),
                day_name=data["day_name"],
                status=status,
                rpe=0,
                notes="",
                source="manual",
                plan_workout_id=int(data["plan_workout_id"]),
            )
        await cb.message.answer(
            "✅ Пропуск сохранён. RPE и заметки не требуются.",
            reply_markup=athlete_main_kb(),
        )
        await cb.answer()
        return
    await cb.message.answer("Оцени RPE — воспринимаемое усилие (1–10):",
                             reply_markup=scale_kb("rpe"))
    await state.set_state(TrainingLogFlow.waiting_rpe)
    await cb.answer()


@router.callback_query(TrainingLogFlow.waiting_rpe, F.data.startswith("rpe:"))
async def log_rpe(cb: CallbackQuery, state: FSMContext) -> None:
    rpe = int(cb.data.split(":")[1])
    await state.update_data(rpe=rpe)
    await cb.message.edit_text(f"RPE: <b>{rpe}/10</b>")
    await cb.message.answer("Короткая заметка? /skip чтобы пропустить.")
    await state.set_state(TrainingLogFlow.waiting_notes)
    await cb.answer()


@router.message(TrainingLogFlow.waiting_notes)
async def log_notes(message: Message, state: FSMContext, user: User) -> None:
    notes = "" if (message.text or "").strip() in ("/skip", "-") else (message.text or "").strip()
    data = await state.get_data()
    await state.clear()

    async with get_session() as s:
        athlete = await get_athlete_by_user_id(s, user.id)
        if athlete is None:
            await message.answer("Нет профиля спортсмена.", reply_markup=athlete_main_kb())
            return
        await add_training_log(
            s, athlete.id,
            log_date=date.today(),
            day_name=data["day_name"],
            status=data["status"],
            rpe=int(data.get("rpe") or 0),
            notes=notes,
            source="manual",
            plan_workout_id=int(data["plan_workout_id"]),
        )
    await message.answer("✅ Запись в журнал добавлена и привязана к тренировке из плана.", reply_markup=athlete_main_kb())
