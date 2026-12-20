from copy import deepcopy
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core import coach_agent as agent
from app.core.weekly import ModelUnavailable


@pytest.fixture
def week():
    return {
        "athlete_id": "synthetic", "sport": "Бег", "goal": "5 км",
        "training_context": "Начинающий взрослый бегун, стадион, ограничений нет.",
        "coach_method": "Только лёгкие занятия с днём отдыха.", "sessions_per_week": 2,
        "session_minutes": 30, "analysis_date": "2026-11-18",
        "training_log": [{"date": "2026-11-17", "title": "Бег", "status": "Выполнено", "rpe": 5, "notes": "Устал"}],
        "wellbeing_log": [{"date": "2026-11-18", "fatigue": 5, "sleep_quality": 7, "pain": ""}],
        "current_plan": [{"session_id": 4, "date": "2026-11-19", "title": "Бег", "minutes": 30}],
        "coach_rules": {"review_fatigue_at": 8, "review_sleep_at": 4},
    }


def assessment(**kwargs):
    return agent.Assessment.model_validate({
        "summary": "Снизить длительность для восстановления.", "needs_review": False,
        "signals": [{"observation": "В журнале отмечена усталость.", "dates": ["2026-11-17"]}],
        "questions": [], "adjustments": [{"session_id": 4, "title": "Лёгкая ходьба",
                                        "blocks": [{"title": "Ходьба", "minutes": n, "description": "Спокойный темп"} for n in (5, 10, 5)],
                                        "reason": "Усталость по заметке спортсмена."}], **kwargs,
    })


@pytest.mark.asyncio
async def test_rich_analysis_preserves_generated_explanation_and_source(week, monkeypatch):
    model = AsyncMock(return_value=assessment())
    monkeypatch.setattr(agent, "request_draft", model)
    result = await agent.build_report(week)
    assert result["source"] == "ollama" and result["status"] == "draft_ready"
    assert result["summary"] == assessment().summary
    assert result["signals"][0]["evidence"] == week["training_log"]
    change = result["draft_adjustments"][0]
    assert change["previous_title"] == "Бег" and change["minutes"] == 20 and "Ходьба · 5 мин" in change["instructions"]
    assert result["handoff"]["required"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("field,value", [("pain", "Болит колено"), ("fatigue", 8), ("sleep_quality", 4)])
async def test_wellbeing_limits_skip_model_and_return_no_plan(week, monkeypatch, field, value):
    week["wellbeing_log"][0][field] = value
    model = AsyncMock()
    monkeypatch.setattr(agent, "request_draft", model)
    result = await agent.build_report(week)
    assert result["status"] == "review_required" and result["source"] == "rules"
    assert result["draft_adjustments"] == result["draft_sessions"] == []
    model.assert_not_awaited()


@pytest.mark.asyncio
async def test_analysis_still_requires_records_with_no_custom_method(week, monkeypatch):
    week.update(coach_method="", training_log=[], wellbeing_log=[])
    model = AsyncMock()
    monkeypatch.setattr(agent, "request_draft", model)
    result = await agent.build_report(week)
    assert result["status"] == "needs_input"
    assert result["missing_fields"] == ["training_log", "wellbeing_log"]
    model.assert_not_awaited()


@pytest.mark.asyncio
async def test_semantic_risk_from_notes_and_model_questions_block_application(week, monkeypatch):
    monkeypatch.setattr(agent, "request_draft", AsyncMock(return_value=assessment(
        needs_review=True, questions=["Что означает дискомфорт после бега?"],
    )))
    result = await agent.build_report(week)
    assert result["status"] == "review_required"
    assert result["draft_adjustments"] == []
    assert result["questions"]


@pytest.mark.asyncio
@pytest.mark.parametrize("error", ["unknown_id", "duration", "date", "duplicate"])
async def test_invalid_model_references_and_limits_are_rejected(week, monkeypatch, error):
    draft = assessment()
    if error == "unknown_id":
        draft.adjustments[0].session_id = 999
    elif error == "duration":
        draft.adjustments[0].blocks[1].minutes = 31
    elif error == "date":
        draft.signals[0].dates = [agent.date(2020, 1, 1)]
    else:
        draft.adjustments.append(deepcopy(draft.adjustments[0]))
    monkeypatch.setattr(agent, "request_draft", AsyncMock(return_value=draft))
    with pytest.raises(ModelUnavailable):
        await agent.build_report(week)


@pytest.mark.asyncio
async def test_model_request_uses_real_context_and_validates_json(week, monkeypatch):
    captured = {}
    async def handler(request):
        import json
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": assessment().model_dump_json()}})
    client_class = httpx.AsyncClient
    monkeypatch.setattr(agent.httpx, "AsyncClient", lambda **kwargs: client_class(transport=httpx.MockTransport(handler), **kwargs))
    response = await agent.request_draft(week, "analysis")
    assert isinstance(response, agent.Assessment)
    assert captured["model"] == agent.model_label()
    assert "coach_method" in captured["messages"][1]["content"]
    assert "athlete_id" not in captured["messages"][1]["content"]
    assert captured["format"]["properties"]["adjustments"]
    import json
    calendar = json.loads(captured["messages"][1]["content"])["planning_calendar"]
    assert calendar[0] == {"day_offset": 1, "date": "2026-11-19", "weekday": "четверг"}
    assert calendar[-1] == {"day_offset": 7, "date": "2026-11-25", "weekday": "среда"}


@pytest.mark.asyncio
@pytest.mark.parametrize("title,description", [
    ("Лёгкий бег", "Спокойное вращение на велотренажёре"),
    ("Велотренировка", "Спокойный кроль в бассейне"),
])
async def test_misnamed_modality_is_rejected(week, monkeypatch, title, description):
    draft = assessment()
    draft.adjustments[0].title = title
    for block in draft.adjustments[0].blocks:
        block.description = description
    monkeypatch.setattr(agent, "request_draft", AsyncMock(return_value=draft))
    with pytest.raises(ModelUnavailable, match="Название занятия"):
        await agent.build_report(week)


def test_title_check_allows_mixed_training_and_cycling_title():
    for title, descriptions in (
        ("Спокойная велотренировка", ["Лёгкое вращение", "Равномерное вращение", "Плавно снизить усилие"]),
        ("Бег и велотренажёр", ["Ходьба", "Лёгкий бег, затем велотренажёр", "Ходьба"]),
    ):
        draft = assessment()
        draft.adjustments[0].title = title
        for block, description in zip(draft.adjustments[0].blocks, descriptions):
            block.description = description
        agent.verify_session_title(draft.adjustments[0])

@pytest.mark.asyncio
async def test_groq_result_records_the_actual_provider(week,monkeypatch):
    from app.core.llm_settings import LLMSettings
    monkeypatch.setattr(agent,'settings',lambda:LLMSettings('groq','openai/gpt-oss-20b','fictional-key'))
    call=AsyncMock(return_value=assessment().model_dump_json())
    monkeypatch.setattr(agent,'groq_complete',call)
    result=await agent.build_report(week)
    assert result['source']=='groq' and result['model']=='openai/gpt-oss-20b'
    assert result['status']=='draft_ready' and result['draft_adjustments'][0]['session_id']==4
