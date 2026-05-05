# ============================================================
# app/bot/handlers/coach_athletes.py — карточки спортсменов
# ============================================================

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.bot.utils import chunk_text, format_for_telegram
from app.db import get_session
from app.db.models import Role, User
from app.db.repo import (
    get_athlete_for_coach,
    list_athletes,
    list_nutrition_plans,
    list_plan_workouts,
    list_plans,
    list_session_records,
    list_training_logs,
)

router = Router(name="coach_athletes")


def _is_coach(user: User | None) -> bool:
    return bool(user and user.role == Role.COACH and user.coach)


def _athlete_menu(athlete_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="👤 Профиль", callback_data=f"ca:profile:{athlete_id}"),
            InlineKeyboardButton(text="📋 План", callback_data=f"ca:plan:{athlete_id}"),
        ],
        [
            InlineKeyboardButton(text="🍎 Питание", callback_data=f"ca:nutrition:{athlete_id}"),
            InlineKeyboardButton(text="✅ Выполнено", callback_data=f"ca:logs:{athlete_id}"),
        ],
        [
            InlineKeyboardButton(text="🗓 Плановые", callback_data=f"ca:workouts:{athlete_id}"),
            InlineKeyboardButton(text="💪 Самочувствие", callback_data=f"ca:wellness:{athlete_id}"),
        ],
        [InlineKeyboardButton(text="🔙 К списку", callback_data="ca:list")],
    ])


async def _owned_athlete(cb: CallbackQuery, user: User, athlete_id: int):
    async with get_session() as s:
        athlete = await get_athlete_for_coach(s, user.coach.id, athlete_id)  # type: ignore[union-attr]
    if athlete is None:
        await cb.answer("Спортсмен не найден")
    return athlete


@router.message(Command("athletes"))
@router.message(F.text == "👥 Спортсмены")
async def cmd_athletes(message: Message, user: User | None) -> None:
    if not _is_coach(user):
        await message.answer("Только для тренеров.")
        return
    async with get_session() as s:
        rows = await list_athletes(s, coach_id=user.coach.id)  # type: ignore[union-attr]
    if not rows:
        await message.answer("Пока нет ни одного спортсмена.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=f"{a.name} · {a.sport or 'спорт?'} · {a.level or 'уровень?'}",
                callback_data=f"coach_athlete:{a.id}",
            )
        ]
        for a in rows
    ])
    await message.answer(f"<b>Спортсмены: {len(rows)}</b>\nВыбери спортсмена:", reply_markup=kb)


@router.callback_query(F.data == "ca:list")
async def cb_athlete_list(cb: CallbackQuery, user: User) -> None:
    if not _is_coach(user):
        await cb.answer("Недоступно")
        return
    async with get_session() as s:
        rows = await list_athletes(s, coach_id=user.coach.id)  # type: ignore[union-attr]
    if not rows:
        await cb.message.edit_text("Пока нет ни одного спортсмена.")
        await cb.answer()
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{a.name} · {a.sport or 'спорт?'}", callback_data=f"coach_athlete:{a.id}")]
        for a in rows
    ])
    await cb.message.edit_text(f"<b>Спортсмены: {len(rows)}</b>\nВыбери спортсмена:", reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("coach_athlete:"))
async def cb_athlete_card(cb: CallbackQuery, user: User) -> None:
    if not _is_coach(user):
        await cb.answer("Недоступно")
        return
    athlete = await _owned_athlete(cb, user, int(cb.data.split(":", 1)[1]))
    if athlete is None:
        return
    text = (
        f"<b>{athlete.name}</b>\n"
        f"Спорт: {athlete.sport or '—'}\n"
        f"Уровень: {athlete.level or '—'}\n"
        f"Цель: {athlete.goal or '—'}\n"
        f"Тренировок/нед.: {athlete.sessions_per_week or '—'}\n"
        f"Подписка: {'активна' if athlete.subscription_active else 'нет'}"
    )
    await cb.message.edit_text(text, reply_markup=_athlete_menu(athlete.id))
    await cb.answer()


@router.callback_query(F.data.startswith("ca:"))
async def cb_athlete_section(cb: CallbackQuery, user: User) -> None:
    if not _is_coach(user):
        await cb.answer("Недоступно")
        return
    _, section, athlete_id_raw = cb.data.split(":", 2)
    athlete = await _owned_athlete(cb, user, int(athlete_id_raw))
    if athlete is None:
        return

    if section == "profile":
        text = (
            f"<b>Профиль: {athlete.name}</b>\n"
            f"Возраст: {athlete.age or '—'}\n"
            f"Спорт: {athlete.sport or '—'}\n"
            f"Уровень: {athlete.level or '—'}\n"
            f"Цель: {athlete.goal or '—'}\n"
            f"Тренировок/нед.: {athlete.sessions_per_week or '—'}\n"
            f"Вес/рост: {athlete.weight_kg or '—'} кг / {athlete.height_cm or '—'} см\n"
            f"Ограничения: {athlete.dietary_restrictions or '—'}"
        )
        await cb.message.edit_text(text, reply_markup=_athlete_menu(athlete.id))
    elif section == "plan":
        await _show_training_plan(cb, athlete.id)
    elif section == "nutrition":
        await _show_nutrition(cb, athlete.id)
    elif section == "workouts":
        await _show_workouts(cb, athlete.id)
    elif section == "logs":
        await _show_logs(cb, athlete.id)
    elif section == "wellness":
        await _show_wellness(cb, athlete.id)
    else:
        await cb.answer("Неизвестный раздел")
        return
    await cb.answer()


async def _show_training_plan(cb: CallbackQuery, athlete_id: int) -> None:
    async with get_session() as s:
        plans = await list_plans(s, athlete_id)
    if not plans:
        await cb.message.edit_text("План тренировок ещё не создан.", reply_markup=_athlete_menu(athlete_id))
        return
    latest = plans[0]
    await cb.message.edit_text(
        f"<b>{latest.title}</b>\nСоздан: {latest.created_at:%Y-%m-%d}",
        reply_markup=_athlete_menu(athlete_id),
    )
    for part in chunk_text(format_for_telegram(latest.content), limit=3500):
        await cb.message.answer(part)


async def _show_nutrition(cb: CallbackQuery, athlete_id: int) -> None:
    async with get_session() as s:
        plans = await list_nutrition_plans(s, athlete_id, limit=1)
    if not plans:
        await cb.message.edit_text("План питания ещё не создан.", reply_markup=_athlete_menu(athlete_id))
        return
    latest = plans[0]
    await cb.message.edit_text(
        f"<b>{latest.title}</b>\nСоздан: {latest.created_at:%Y-%m-%d}",
        reply_markup=_athlete_menu(athlete_id),
    )
    for part in chunk_text(format_for_telegram(latest.content), limit=3500):
        await cb.message.answer(part)


async def _show_workouts(cb: CallbackQuery, athlete_id: int) -> None:
    async with get_session() as s:
        plans = await list_plans(s, athlete_id)
        workouts = await list_plan_workouts(s, plans[0].id) if plans else []
    lines = ["<b>Плановые тренировки</b>"]
    for w in workouts[:20]:
        date_part = w.planned_date.isoformat() if w.planned_date else f"день {w.day_number}"
        lines.append(f"• {date_part} · {w.workout_type} · {w.title} · {w.status}")
    await cb.message.edit_text(
        "\n".join(lines) if workouts else "Плановых тренировок пока нет.",
        reply_markup=_athlete_menu(athlete_id),
    )


async def _show_logs(cb: CallbackQuery, athlete_id: int) -> None:
    async with get_session() as s:
        logs = await list_training_logs(s, athlete_id, days=90)
    lines = ["<b>Выполненные тренировки</b>"]
    for log in logs[:20]:
        planned = f" · план: {log.plan_workout.title}" if log.plan_workout else ""
        rpe_part = "" if log.status == "пропущено" else f" · RPE {log.rpe}"
        lines.append(f"• {log.log_date} · {log.status}{rpe_part} · {log.day_name}{planned}")
    await cb.message.edit_text(
        "\n".join(lines) if logs else "Выполненных тренировок пока нет.",
        reply_markup=_athlete_menu(athlete_id),
    )


async def _show_wellness(cb: CallbackQuery, athlete_id: int) -> None:
    async with get_session() as s:
        sessions = await list_session_records(s, athlete_id, limit=10)
    lines = ["<b>Самочувствие</b>"]
    for sr in sessions:
        lines.append(
            f"• {sr.created_at:%Y-%m-%d} · усталость {sr.fatigue}/10 · "
            f"сон {sr.sleep_quality}/10 · {sr.pain or 'без жалоб'}"
        )
    await cb.message.edit_text(
        "\n".join(lines) if sessions else "Опросов самочувствия пока нет.",
        reply_markup=_athlete_menu(athlete_id),
    )
