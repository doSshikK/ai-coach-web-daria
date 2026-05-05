# ============================================================
# app/bot/handlers/agent_chat.py — свободный диалог с LLM-агентом
# ============================================================
# Ловит любые текстовые сообщения, не попавшие в другие хэндлеры.
# Имеет простую in-memory память по chat_id (последние N сообщений).
# ============================================================

from __future__ import annotations

from collections import defaultdict
from collections import deque
import re
from typing import Deque, Dict

from aiogram import Router
from aiogram.types import Message

from app.bot.utils import (
    blocked_chat_reason,
    blocked_chat_text,
    chunk_text,
    extract_plan_workouts,
    finish_generation,
    format_for_telegram,
    generation_busy_text,
    start_generation,
)
from app.config import config
from app.core.agent import run_agent
from app.db import get_session
from app.db.models import Role, User
from app.db.repo import add_nutrition_plan, add_plan, get_coach_brand

router = Router(name="agent_chat")


# ── Простая память диалогов (per-chat) ───────────────────────
_HISTORY: Dict[int, Deque[dict]] = defaultdict(lambda: deque(maxlen=config.CHAT_MEMORY_SIZE * 2))
_NUTRITION_REQUEST_RE = re.compile(
    r"(состав|созда|сгенер|сделай|подготов|нужен|нужна).{0,80}"
    r"(план\s+питани|рацион|меню|кбжу|диет)",
    re.IGNORECASE,
)
_TRAINING_PLAN_REQUEST_RE = re.compile(
    r"(состав|созда|сгенер|сделай|подготов|нужен|нужна).{0,80}"
    r"(план|программ|расписан).{0,60}(трен|занят|подготовк)|"
    r"(план\s+трениров|тренировочн\w*\s+план)",
    re.IGNORECASE,
)
_WEEKS_RE = re.compile(r"(\d+)\s*(?:недел|нед\.|week)", re.IGNORECASE)


def _weeks_from_text(text: str) -> int:
    match = _WEEKS_RE.search(text)
    if not match:
        return 1
    return max(1, min(4, int(match.group(1))))


def _generation_kind(text: str) -> str | None:
    if _NUTRITION_REQUEST_RE.search(text):
        return "nutrition"
    if _TRAINING_PLAN_REQUEST_RE.search(text):
        return "training_plan"
    return None


@router.message()
async def on_free_text(message: Message, user: User | None) -> None:
    # Игнорируем служебные (команды уже обработаны выше, фото и т.п.)
    if not message.text:
        return
    text = message.text.strip()
    if not text:
        return
    if user is None:
        await message.answer("Сначала /start.")
        return

    # Агент работает только для спортсменов (у тренера — настроечное меню)
    if user.role != Role.ATHLETE or user.athlete is None or not user.athlete.sport:
        await message.answer(
            "Сначала заполни анкету (/start) — и задавай вопросы."
        )
        return
    if not user.athlete.coach_id:
        await message.answer("Сначала выбери тренера через кнопку «👨‍🏫 Тренер» или /coach.")
        return
    blocked_reason = blocked_chat_reason(text)
    if blocked_reason:
        await message.answer(blocked_chat_text(blocked_reason))
        return
    generation_kind = _generation_kind(text)
    generation_label = {
        "nutrition": "плана питания",
        "training_plan": "тренировочного плана",
    }.get(generation_kind, "ответа ИИ-тренера")
    if not start_generation(user.telegram_id, generation_label):
        await message.answer(generation_busy_text(generation_label))
        return

    athlete = user.athlete
    thinking = None
    try:
        async with get_session() as s:
            brand, base_program = await get_coach_brand(s, athlete.coach_id)

        # Индикатор «печатает…» через отправку «думаю» заглушки:
        thinking = await message.answer("💭 думаю…")

        # История
        history = list(_HISTORY[message.chat.id])
        history.append({"role": "user", "content": text})

        athlete_payload = {
            "name": athlete.name,
            "age": athlete.age,
            "sport": athlete.sport,
            "level": athlete.level,
            "goal": athlete.goal,
            "sessions_per_week": athlete.sessions_per_week,
            "weight_kg": athlete.weight_kg,
            "height_cm": athlete.height_cm,
            "dietary_restrictions": athlete.dietary_restrictions,
            "meals_per_day": athlete.meals_per_day,
            "request_notes": text,
        }
        forced_tool = None
        tool_args = None
        if generation_kind == "training_plan":
            forced_tool = "generate_training_plan"
            tool_args = {"weeks": _weeks_from_text(text), "focus": athlete.goal or "общая подготовка"}
        elif generation_kind == "nutrition":
            forced_tool = "nutrition_recommendation"
            tool_args = {"training_day": "тренировочный", "specific_goal": text}

        response = await run_agent(
            text,
            athlete=athlete_payload,
            chat_history=history,
            brand_name=brand,
            base_program=base_program,
            forced_tool=forced_tool,
            tool_args=tool_args,
        )
        should_save = not response.lstrip().startswith("⚠️")
        if generation_kind == "training_plan" and should_save:
            weeks = _weeks_from_text(text)
            workouts = extract_plan_workouts(response)
            async with get_session() as s:
                await add_plan(
                    s,
                    athlete.id,
                    title=f"План из чата на {weeks} нед.",
                    content=response,
                    weeks=weeks,
                    workouts=workouts,
                )
            await message.answer(f"📋 План сохранён в базе. Тренировок: {len(workouts)}")
        elif generation_kind == "nutrition" and should_save:
            async with get_session() as s:
                await add_nutrition_plan(
                    s,
                    athlete.id,
                    title=f"План питания из чата — {athlete.name}",
                    content=response,
                )
            await message.answer("🍎 План питания сохранён в базе и доступен тренеру.")

        # Сохраняем в память
        _HISTORY[message.chat.id].append({"role": "user", "content": text})
        _HISTORY[message.chat.id].append({"role": "assistant", "content": response})

        if thinking is not None:
            try:
                await thinking.delete()
            except Exception:  # noqa: BLE001
                pass

        for part in chunk_text(format_for_telegram(response)):
            await message.answer(part)
    finally:
        finish_generation(user.telegram_id)
