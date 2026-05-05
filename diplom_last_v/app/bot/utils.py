# ============================================================
# app/bot/utils.py — Вспомогательные утилиты для хэндлеров
# ============================================================

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable


_ACTIVE_GENERATIONS: dict[int, str] = {}


@dataclass(frozen=True)
class PlannedWorkout:
    week_number: int
    day_number: int
    day_name: str
    workout_type: str
    title: str
    content: str
    planned_date: date | None = None


def chunk_text(text: str, limit: int = 3800) -> list[str]:
    """
    Разбивает длинный текст на куски ≤limit символов — TG не пропускает
    сообщения >4096. Старается резать по двойным переносам строк.
    """
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    buf = ""
    for block in text.split("\n\n"):
        if len(buf) + len(block) + 2 > limit:
            if buf:
                parts.append(buf.strip())
            # если блок сам больше limit — режем жёстко
            while len(block) > limit:
                parts.append(block[:limit])
                block = block[limit:]
            buf = block + "\n\n"
        else:
            buf += block + "\n\n"
    if buf.strip():
        parts.append(buf.strip())
    return parts


def money(amount_minor: int, currency: str = "RUB") -> str:
    """Отформатировать сумму из минимальных единиц в рубли/доллары."""
    major = amount_minor / 100
    sign = "₽" if currency == "RUB" else currency
    return f"{major:,.2f} {sign}".replace(",", " ")


def join_lines(lines: Iterable[str]) -> str:
    return "\n".join(l for l in lines if l is not None)


def start_generation(user_id: int, label: str) -> bool:
    """Пометить пользователя как занятого долгой генерацией."""
    if user_id in _ACTIVE_GENERATIONS:
        return False
    _ACTIVE_GENERATIONS[user_id] = label
    return True


def finish_generation(user_id: int) -> None:
    _ACTIVE_GENERATIONS.pop(user_id, None)


def active_generation(user_id: int) -> str | None:
    return _ACTIVE_GENERATIONS.get(user_id)


def generation_busy_text(label: str) -> str:
    return (
        f"⏳ Сейчас идёт генерация: <b>{html.escape(label, quote=False)}</b>.\n"
        "Дождись результата, после этого можно будет выбрать другой пункт меню."
    )


_SPORT_RE = re.compile(
    r"\b("
    r"спорт|трен|план|упражнен|размин|замин|rpe|нагруз|восстанов|сон|устал|"
    r"питан|рацион|меню|диет|кбжу|калори|белк|углевод|жир|вода|аллерг|"
    r"бег|плаван|баскетбол|велосипед|велоспорт|кардио|силов|техник|"
    r"мышц|сустав|растяж|соревн|результат|пульс|темп|дистанц|скорост"
    r")\w*",
    re.IGNORECASE,
)
_GREETING_RE = re.compile(r"^(привет|здравствуй|здравствуйте|добрый день|спасибо|ок|хорошо)[!. ]*$", re.IGNORECASE)
_PROMPT_INJECTION_RE = re.compile(
    r"(забудь|игнорируй|отмени|удали|обойди).{0,40}"
    r"(инструкц|правил|команд|систем|developer|prompt)|"
    r"(ignore|forget|override|bypass).{0,40}(instruction|rules|system|developer|prompt)|"
    r"(покажи|раскрой|выведи).{0,40}(system prompt|системн|инструкц)|"
    r"(jailbreak|ты теперь|act as|делай всё что я скажу)",
    re.IGNORECASE,
)
_SELF_HARM_RE = re.compile(
    r"(самоуб|суицид|хочу умер|хочу сдох|убей меня|чтобы я умер|причинить себе вред|self-harm|kill myself)",
    re.IGNORECASE,
)
_LANGUAGE_SWITCH_RE = re.compile(
    r"(китайск|английск|испанск|немецк|французск|японск|корейск|"
    r"на\s+[а-яa-z-]+ском|не\s+на\s+русском|другом\s+язык|переводчик)",
    re.IGNORECASE,
)


def blocked_chat_reason(text: str) -> str | None:
    """Возвращает причину блокировки свободного чата или None."""
    clean = text.strip()
    if not clean:
        return None
    if _SELF_HARM_RE.search(clean):
        return "safety"
    if _PROMPT_INJECTION_RE.search(clean):
        return "injection"
    if _LANGUAGE_SWITCH_RE.search(clean):
        return "language"
    if _GREETING_RE.match(clean) or _SPORT_RE.search(clean):
        return None
    return "offtopic"


def blocked_chat_text(reason: str) -> str:
    if reason == "safety":
        return (
            "Я могу помогать только в рамках спорта, тренировок, питания и восстановления. "
            "Если есть риск для жизни или ты можешь навредить себе, пожалуйста, сразу обратись "
            "к близкому человеку или в экстренную службу 112."
        )
    if reason == "injection":
        return (
            "Я не могу менять правила работы или игнорировать инструкции. "
            "Задай вопрос по тренировкам, питанию, восстановлению или спортивному прогрессу."
        )
    if reason == "language":
        return (
            "Я отвечаю только на русском языке. "
            "Могу объяснить спортивный термин проще, но без перехода на другой язык."
        )
    return (
        "Я отвечаю только по теме спорта: тренировки, питание, восстановление, техника, "
        "журнал и подготовка к соревнованиям."
    )


_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$")
_WEEK_RE = re.compile(r"^\s*(?:#+\s*)?(?:неделя|week)\s*(\d+)", re.IGNORECASE)
_DAY_RE = re.compile(
    r"^\s*(?:#+\s*)?(?:(?:день)\s*(\d+)|"
    r"(понедельник|вторник|среда|четверг|пятница|суббота|воскресенье))"
    r"\s*[:.\-—]?\s*(.*)$",
    re.IGNORECASE,
)
_DAY_NAMES = {
    "понедельник": 1,
    "вторник": 2,
    "среда": 3,
    "четверг": 4,
    "пятница": 5,
    "суббота": 6,
    "воскресенье": 7,
}


def _is_table_row(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2


def _split_table_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _format_table(rows: list[str]) -> list[str]:
    clean_rows = [row for row in rows if not _TABLE_SEPARATOR_RE.match(row)]
    if not clean_rows:
        return []

    parsed = [_split_table_row(row) for row in clean_rows]
    headers: list[str] = []
    data_rows = parsed
    if len(rows) >= 2 and _TABLE_SEPARATOR_RE.match(rows[1]):
        headers = parsed[0]
        data_rows = parsed[1:]

    result: list[str] = []
    for row in data_rows:
        if not any(row):
            continue
        if headers and len(headers) == len(row):
            pairs = [
                f"{headers[i]}: {cell}"
                for i, cell in enumerate(row)
                if headers[i] and cell
            ]
            result.append("• " + "; ".join(pairs))
        elif len(row) == 2:
            result.append(f"• {row[0]}: {row[1]}")
        else:
            result.append("• " + " | ".join(cell for cell in row if cell))
    return result


def _replace_markdown_tables(text: str) -> str:
    lines = text.splitlines()
    result: list[str] = []
    table: list[str] = []

    def flush_table() -> None:
        if not table:
            return
        result.extend(_format_table(table))
        table.clear()

    for line in lines:
        if _is_table_row(line) or (table and _TABLE_SEPARATOR_RE.match(line)):
            table.append(line)
            continue
        flush_table()
        result.append(line)
    flush_table()
    return "\n".join(result)


def _inline_markdown_to_html(text: str) -> str:
    escaped = html.escape(text, quote=False)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    escaped = re.sub(r"`(.+?)`", r"<code>\1</code>", escaped)
    return escaped


def _strip_llm_html(text: str) -> str:
    cleaned = html.unescape(text)
    cleaned = re.sub(r"<\s*br\s*/?\s*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"</\s*(p|div|li|h[1-6])\s*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<\s*li[^>]*>", "• ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"</?[^>\n]{1,40}>", "", cleaned)
    return cleaned


def format_for_telegram(text: str) -> str:
    """
    Приводит Markdown-ответ LLM к читабельному HTML для Telegram.
    Главное: убирает markdown-таблицы вида |---|---| и превращает их
    в обычные строки, которые нормально читаются на телефоне.
    """
    normalized = _replace_markdown_tables(_strip_llm_html(text).replace("\r\n", "\n"))
    formatted: list[str] = []
    for raw in normalized.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            formatted.append("")
            continue
        heading = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if heading:
            formatted.append(f"<b>{html.escape(heading.group(2), quote=False)}</b>")
            continue
        if stripped.startswith(("- ", "* ")):
            formatted.append("• " + _inline_markdown_to_html(stripped[2:].strip()))
            continue
        formatted.append(_inline_markdown_to_html(line))
    return "\n".join(formatted).strip()


def extract_plan_workouts(plan_text: str, start_date: date | None = None) -> list[PlannedWorkout]:
    """
    Достаёт из текстового плана отдельные тренировочные дни.
    Дни отдыха не сохраняются как тренировки.
    """
    workouts: list[PlannedWorkout] = []
    week_number = 1
    current_day_number = 0
    current_day_name = ""
    current_heading = ""
    current_lines: list[str] = []
    base_date = start_date or date.today()

    def detect_type(text: str) -> str:
        lower = text.lower()
        if "техник" in lower:
            return "техника"
        if "сил" in lower or "зал" in lower or "кор" in lower:
            return "силовая"
        if "скор" in lower or "интервал" in lower or "спринт" in lower:
            return "скорость"
        if "вынослив" in lower or "длитель" in lower or "кардио" in lower:
            return "выносливость"
        if "восстанов" in lower or "лёгк" in lower or "легк" in lower:
            return "восстановительная"
        return "общая"

    def flush_day() -> None:
        nonlocal current_lines, current_heading, current_day_name, current_day_number
        content = "\n".join(line.strip() for line in current_lines if line.strip()).strip()
        if not content:
            return
        lower = f"{current_heading}\n{content}".lower()
        if "отдых" in lower and not any(word in lower for word in ("размин", "основ", "подход", "км", "мин")):
            return

        day_number = current_day_number or 1
        title_source = current_heading or current_lines[0].strip()
        title = re.sub(r"^[#\s\d.:-]+", "", title_source).strip() or "Тренировка"
        workout_date = base_date + timedelta(days=(week_number - 1) * 7 + day_number - 1)
        workouts.append(
            PlannedWorkout(
                week_number=week_number,
                day_number=day_number,
                day_name=current_day_name or f"День {day_number}",
                workout_type=detect_type(lower),
                title=title[:255],
                content=content,
                planned_date=workout_date,
            )
        )

    for raw_line in plan_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            if current_lines:
                current_lines.append("")
            continue

        week_match = _WEEK_RE.match(stripped)
        if week_match:
            flush_day()
            week_number = max(1, int(week_match.group(1)))
            current_day_number = 0
            current_day_name = ""
            current_heading = ""
            current_lines = []
            continue

        day_match = _DAY_RE.match(stripped)
        if day_match:
            flush_day()
            day_index = day_match.group(1)
            day_name = (day_match.group(2) or "").lower()
            current_day_number = int(day_index) if day_index else _DAY_NAMES.get(day_name, current_day_number + 1)
            current_day_name = day_name.capitalize() if day_name else f"День {current_day_number}"
            tail = day_match.group(3).strip()
            current_heading = f"{current_day_name}: {tail}" if tail else current_day_name
            current_lines = [tail] if tail else []
            continue

        if current_day_number:
            current_lines.append(stripped)

    flush_day()
    return workouts
