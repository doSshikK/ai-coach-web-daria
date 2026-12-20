from copy import deepcopy
import json
from unittest.mock import AsyncMock

import pytest

from app.core import coach_agent as agent
from app.core.llm_settings import LLMSettings
from app.core.weekly import ModelUnavailable
from test_coach_agent import assessment, week

real_review_method = agent.review_method


@pytest.mark.asyncio
async def test_weekly_notes_reach_both_model_requests_with_saved_method(week, monkeypatch):
    week['request_notes'] = 'На эту неделю только вторник и суббота.'
    monkeypatch.setattr(agent, 'settings', lambda: LLMSettings('groq', 'openai/gpt-oss-120b', 'fictional-key'))
    call = AsyncMock(side_effect=[assessment().model_dump_json(), review().model_dump_json()])
    monkeypatch.setattr(agent, 'groq_complete', call)
    draft = await agent.request_draft(week, 'analysis')
    candidate = agent.validated_report(week, draft, 'analysis', {
        'summary': '', 'signals': [], 'draft_sessions': [], 'draft_adjustments': []})
    await real_review_method(week, candidate)
    assert call.await_count == 2
    for request in call.await_args_list:
        context = json.loads(request.args[1][1]['content'])
        assert context['request_notes'] == week['request_notes']
        assert context['coach_method'] == week['coach_method']


def review(verdict='passed', issues=None, questions=None):
    return agent.MethodReview(verdict=verdict, checks=['Состав недели и содержание занятий.'],
                              issues=issues or [], questions=questions or [])


@pytest.mark.asyncio
async def test_failed_semantic_review_is_repaired_once_without_duplicate_evidence(week, monkeypatch):
    first = assessment(); revised = assessment(summary='Уточнённый черновик.')
    generator = AsyncMock(side_effect=[first, revised])
    checker = AsyncMock(side_effect=[review('revise', ['Название не соответствует упражнениям.']), review()])
    monkeypatch.setattr(agent, 'request_draft', generator)
    monkeypatch.setattr(agent, 'review_method', checker)
    result = await agent.build_report(week)
    assert result['status'] == 'draft_ready' and result['method_check']['status'] == 'passed'
    assert len(result['signals']) == 1 and len(result['draft_adjustments']) == 1
    correction = generator.await_args_list[1].kwargs['revision']
    assert correction['issues'] == ['Название не соответствует упражнениям.']
    assert correction['previous_draft'] == first.model_dump(mode='json')
    assert generator.await_count == checker.await_count == 2


@pytest.mark.asyncio
async def test_repeated_method_violation_returns_handoff_without_workouts(week, monkeypatch):
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(return_value=assessment()))
    checker = AsyncMock(return_value=review('revise', ['Нет непрерывного занятия из методики.']))
    monkeypatch.setattr(agent, 'review_method', checker)
    result = await agent.build_report(week)
    assert result['status'] == 'review_required' and result['method_check']['status'] == 'revise'
    assert result['draft_sessions'] == result['draft_adjustments'] == []
    assert result['questions'] == ['Нет непрерывного занятия из методики.']
    assert checker.await_count == 2


@pytest.mark.asyncio
async def test_uncertain_method_asks_coach_without_retrying_or_applying(week, monkeypatch):
    generator = AsyncMock(return_value=assessment())
    monkeypatch.setattr(agent, 'request_draft', generator)
    monkeypatch.setattr(agent, 'review_method', AsyncMock(return_value=review(
        'needs_input', questions=['Какие дни доступны для занятий?'])))
    result = await agent.build_report(week)
    assert result['status'] == 'needs_input' and not result['draft_adjustments']
    assert result['questions'] == ['Какие дни доступны для занятий?']
    generator.assert_awaited_once()


@pytest.mark.asyncio
async def test_review_service_failure_cannot_create_ready_report(week, monkeypatch):
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(return_value=assessment()))
    monkeypatch.setattr(agent, 'review_method', AsyncMock(side_effect=ModelUnavailable('Сервис недоступен.')))
    with pytest.raises(ModelUnavailable, match='проверку методики'):
        await agent.build_report(week)


@pytest.mark.asyncio
async def test_formal_violation_is_repaired_before_semantic_review(week, monkeypatch):
    bad = assessment(); bad.adjustments[0].title = 'Лёгкий бег'
    for block in bad.adjustments[0].blocks:
        block.description = 'Вращение на велотренажёре'
    generator = AsyncMock(side_effect=[bad, assessment()])
    checker = AsyncMock(return_value=review())
    monkeypatch.setattr(agent, 'request_draft', generator)
    monkeypatch.setattr(agent, 'review_method', checker)
    result = await agent.build_report(week)
    assert result['method_check']['status'] == 'passed'
    assert generator.await_count == 2 and checker.await_count == 1


@pytest.mark.asyncio
async def test_no_change_suggestion_still_checks_the_existing_plan(week, monkeypatch):
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(return_value=assessment(adjustments=[])))
    checker = AsyncMock(return_value=review())
    monkeypatch.setattr(agent, 'review_method', checker)
    await agent.build_report(week)
    checker.assert_awaited_once()
    assert checker.await_args.args[1]['draft_adjustments'] == []


@pytest.mark.asyncio
async def test_review_request_contains_replacements_and_unchanged_sessions(week, monkeypatch):
    unchanged = {'session_id': 5, 'date': '2026-11-21', 'title': 'Техника', 'minutes': 25}
    week['current_plan'].append(unchanged)
    candidate = agent.validated_report(week, assessment(), 'analysis', {
        'summary': '', 'signals': [], 'draft_sessions': [], 'draft_adjustments': []})
    monkeypatch.setattr(agent, 'settings', lambda: LLMSettings('groq', 'openai/gpt-oss-20b', 'fictional-key'))
    call = AsyncMock(return_value=review().model_dump_json())
    monkeypatch.setattr(agent, 'groq_complete', call)
    result = await real_review_method(week, candidate)
    assert result.verdict == 'passed' and result._provider_used == 'groq'
    context = json.loads(call.await_args.args[1][1]['content'])
    assert context['candidate_plan'][0]['title'] == 'Лёгкая ходьба'
    assert context['candidate_plan'][1] == unchanged
    assert context['coach_method'] == week['coach_method']
    assert context['planning_calendar'][0]['weekday'] == 'четверг'
    assert 'athlete_id' not in context and 'coach_rules' not in context
    assert call.await_args.kwargs['max_tokens'] == 1800


@pytest.mark.asyncio
@pytest.mark.parametrize('bad_review', [
    review('passed', ['В плане есть нарушение.']), review('revise'), review('needs_input'),
])
async def test_inconsistent_reviewer_response_is_rejected(week, monkeypatch, bad_review):
    monkeypatch.setattr(agent, 'request_json', AsyncMock(return_value=deepcopy(bad_review)))
    candidate = {'summary': 'Пример', 'signals': [], 'draft_sessions': [], 'draft_adjustments': []}
    with pytest.raises(ValueError, match='Противоречивый'):
        await real_review_method(week, candidate)


@pytest.mark.asyncio
async def test_schema_error_gets_one_format_retry_without_bypassing_validation(monkeypatch):
    call = AsyncMock(side_effect=[agent.StructuredResponseError('Неверный JSON.'), review()])
    monkeypatch.setattr(agent, 'request_json_once', call)
    response = await agent.request_json(agent.MethodReview, [{'role': 'user', 'content': 'Пример'}], max_tokens=1800)
    assert response.verdict == 'passed' and call.await_count == 2
    assert 'JSON-схемы' in call.await_args.args[1][-1]['content']


@pytest.mark.asyncio
async def test_invalid_json_cannot_retry_indefinitely(monkeypatch):
    call = AsyncMock(side_effect=agent.StructuredResponseError('Неверный JSON.'))
    monkeypatch.setattr(agent, 'request_json_once', call)
    with pytest.raises(ModelUnavailable):
        await agent.request_json(agent.MethodReview, [])
    assert call.await_count == 2


@pytest.mark.asyncio
async def test_timeout_does_not_return_partial_draft(week, monkeypatch):
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(side_effect=TimeoutError))
    with pytest.raises(ModelUnavailable, match='три минуты'):
        await agent.build_report(week)


@pytest.mark.asyncio
async def test_groq_json_retry_uses_object_mode_and_validates_locally(monkeypatch):
    monkeypatch.setenv('AI_COACH_LLM_PROVIDER', 'groq')
    call = AsyncMock(side_effect=[
        agent.StructuredResponseError('Неверный JSON.'),
        '{"verdict":"passed","checks":[],"issues":[],"questions":[]}',
    ])
    monkeypatch.setattr(agent, 'groq_complete', call)
    with pytest.raises(agent.StructuredResponseError):
        await agent.request_json(agent.MethodReview, [{'role': 'user', 'content': 'Пример'}])
    first, second = call.await_args_list
    assert first.args[2]['type'] == 'object'
    assert 'json_object' not in first.kwargs
    assert second.kwargs['json_object']
    assert 'verdict' in second.args[1][0]['content']


@pytest.mark.asyncio
async def test_quota_switches_to_backup_and_records_actual_model(monkeypatch):
    monkeypatch.setattr(agent, 'settings', lambda: LLMSettings('groq', 'openai/gpt-oss-120b', 'test-key'))
    call = AsyncMock(side_effect=[
        agent.GroqRateLimited('Дневная квота'),
        '{"verdict":"passed","checks":["Режим занятий"],"issues":[],"questions":[]}',
    ])
    monkeypatch.setattr(agent, 'groq_complete', call)
    draft = await agent.request_json(agent.MethodReview, [{'role': 'user', 'content': 'Пример'}])
    first, second = call.await_args_list
    assert first.args[0].model == 'openai/gpt-oss-120b'
    assert second.args[0].model == draft._model_used == 'openai/gpt-oss-20b'
    assert first.args[1:] == second.args[1:]
    assert draft.verdict == 'passed'


@pytest.mark.asyncio
async def test_quota_on_both_models_stops_cleanly(monkeypatch):
    monkeypatch.setattr(agent, 'settings', lambda: LLMSettings('groq', 'openai/gpt-oss-120b', 'test-key'))
    call = AsyncMock(side_effect=agent.GroqRateLimited('Дневная квота'))
    monkeypatch.setattr(agent, 'groq_complete', call)
    with pytest.raises(agent.GroqRateLimited):
        await agent.request_json(agent.MethodReview, [])
    assert call.await_count == 2
