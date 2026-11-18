from unittest.mock import AsyncMock

import pytest

from app.core import coach_agent as agent
from app.core.weekly import ModelUnavailable
from test_coach_agent import week


def plan():
    return agent.WeekPlan.model_validate({
        "summary": "Два лёгких занятия.", "needs_review": False, "questions": [],
        "signals": [{"observation": "Есть запись об усталости.", "dates": ["2026-11-17"]}],
        "sessions": [{"day_offset": offset, "title": "Лёгкое занятие",
                      "blocks": [{"title": "Разминка", "minutes": 5, "description": "Ходьба"},
                                 {"title": "Основная часть", "minutes": 15, "description": "Лёгкий бег"},
                                 {"title": "Завершение", "minutes": 5, "description": "Ходьба"}],
                      "reason": "По методике тренера."} for offset in (1, 4)],
    })


@pytest.mark.asyncio
async def test_plan_dates_and_duration_are_calculated_from_blocks(week, monkeypatch):
    week["current_plan"] = []
    monkeypatch.setattr(agent, "request_draft", AsyncMock(return_value=plan()))
    result = await agent.build_report(week, "plan")
    assert result["status"] == "draft_ready"
    assert [item["date"] for item in result["draft_sessions"]] == ["2026-11-19", "2026-11-22"]
    assert all(item["minutes"] == 25 for item in result["draft_sessions"])
    assert "Основная часть · 15 мин: Лёгкий бег" in result["draft_sessions"][0]["instructions"]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", ["too_long", "duplicate_day", "wrong_count"])
async def test_generated_week_respects_schedule_limits(week, monkeypatch, error):
    week["current_plan"] = []
    response = plan()
    if error == "too_long":
        response.sessions[0].blocks[1].minutes = 31
    elif error == "duplicate_day":
        response.sessions[1].day_offset = 1
    else:
        response.sessions.pop()
    monkeypatch.setattr(agent, "request_draft", AsyncMock(return_value=response))
    with pytest.raises(ModelUnavailable):
        await agent.build_report(week, "plan")
