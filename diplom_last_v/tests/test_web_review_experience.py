"""User-visible greeting and review states stay consistent with approval guards."""
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from psycopg.types.json import Jsonb

from app.core import coach_agent
from app.core.coach_agent import Assessment, Adjustment, Block, Observation
from program_fixtures import Assessment, Adjustment
from app.webapp import product_store as store
from test_web_product import signed_in


@pytest.mark.parametrize('name,expected', [
    ('Дарья Митцева', 'Добрый день, Дарья!'),
    ('Митцева Дарья', 'Добрый день, Дарья!'),
    ('Митцева Дарья Сергеевна', 'Добрый день, Дарья!'),
    ('Марина Иванова', 'Добрый день, Марина!'),
    ('Смирнова Марина', 'Добрый день, Марина!'),
    ('Алексей Орлов', 'Добрый день, Алексей!'),
    ('Орлов Алексей Сергеевич', 'Добрый день, Алексей!'),
    ('Неоднозначный Профиль', 'Добрый день!'),
])
def test_greeting_does_not_pick_a_surname_by_word_position(signed_in, name, expected):
    coach, _, _, _ = signed_in
    coach.post('/profile', data={'name': name})
    assert expected in coach.get('/').text


def make_draft(coach, profile, monkeypatch):
    monkeypatch.setattr(coach_agent, 'request_draft', AsyncMock(return_value=Assessment(
        summary='Предлагается сократить занятие.', needs_review=False, questions=[],
        signals=[Observation(observation='Есть запись о тренировке.',dates=[store.today()])],
        adjustments=[Adjustment(session_id=1, title='Лёгкое занятие',
                                blocks=[Block(title='Ходьба', minutes=n, description='Спокойный темп') for n in (5,10,5)],
                                reason='Учесть нагрузку недели.')],
    )))
    page = coach.post(profile + '/analysis')
    assert page.status_code == 200
    return page


def test_current_draft_can_be_approved_and_stale_draft_can_be_refreshed(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    fresh = make_draft(coach, profile, monkeypatch)
    assert fresh.context['analyses'][0]['can_approve']
    assert 'Утвердить замену' in fresh.text
    athlete.post(profile + '/checkins', data={'day': str(today), 'fatigue': 6, 'sleep_quality': 6})
    stale = coach.get(profile + '?tab=analysis')
    assert stale.context['analyses'][0]['blocked_reason'] == 'stale'
    assert 'Разбор устарел' in stale.text and 'Обновить разбор' in stale.text
    assert 'Утвердить замену' not in stale.text
    assert 'Журнал, план или настройки спортсмена изменились' in stale.text
    assert coach.post(profile + '/analyses/1/review', data={'review': 'approved'}).status_code == 409
    refreshed = coach.post(profile + '/analysis', data={'mode': 'analysis'})
    assert refreshed.context['analyses'][0]['can_approve']
    assert refreshed.context['analyses'][1]['blocked_reason'] == 'superseded'
    assert 'К последнему разбору' in refreshed.text
    approved = coach.post(profile + '/analyses/2/review', data={'review': 'approved'})
    assert approved.status_code == 200 and 'Утверждено' in approved.text
    assert 'Лёгкое занятие' in athlete.get(profile + '?tab=plan').text


def test_new_day_explains_why_an_unchanged_draft_needs_refreshing(signed_in, monkeypatch):
    coach, _, profile, today = signed_in
    make_draft(coach, profile, monkeypatch)
    monkeypatch.setattr(store, 'today', lambda: today + timedelta(days=1))
    page = coach.get(profile + '?tab=analysis')
    assert page.context['analyses'][0]['blocked_reason'] == 'stale'
    assert 'Наступил новый день: изменились периоды журнала и планирования.' in page.text
    assert 'Обновить разбор' in page.text and 'Утвердить замену' not in page.text
    assert coach.post(profile + '/analyses/1/review', data={'review': 'approved'}).status_code == 409


def test_draft_without_method_review_offers_refresh_instead_of_approval(signed_in, monkeypatch):
    coach, _, profile, _ = signed_in
    make_draft(coach, profile, monkeypatch)
    with store.connection() as db, store.write(db):
        data = db.execute('SELECT result FROM analyses WHERE id=1').fetchone()['result']
        data.pop('method_check')
        db.execute('UPDATE analyses SET result=%s WHERE id=1', (Jsonb(data),))
    page = coach.get(profile + '?tab=analysis')
    assert page.context['analyses'][0]['blocked_reason'] == 'method'
    assert 'Нужна проверка методики' in page.text and 'Обновить разбор' in page.text
    assert 'Утвердить замену' not in page.text
    assert coach.post(profile + '/analyses/1/review', data={'review': 'approved'}).status_code == 409
