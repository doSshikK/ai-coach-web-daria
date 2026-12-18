from unittest.mock import AsyncMock

from app.core import coach_agent
from app.webapp import product, product_store as store
from test_coach_agent import assessment
from test_web_product import BrowserClient, signed_in


def test_saved_method_is_inherited_without_overwriting_individual_settings(signed_in):
    coach, athlete, profile, today = signed_in
    original = coach.get(profile).context['athlete']['coach_method']
    response = coach.post('/settings/coach-method', data={'coach_method': '  Основные принципы: умеренная нагрузка и восстановление.  '})
    assert response.status_code == 200 and 'Основная методика сохранена' in response.text
    assert response.context['account']['coach_method'] == 'Основные принципы: умеренная нагрузка и восстановление.'
    with store.connection() as db:
        first = db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        current = store.snapshot(db, first, today)
        assert current['coach_method'].startswith('Основная методика тренера:\nОсновные принципы:')
        assert original in current['coach_method']
        assert first['coach_method'] == original
    coach.post('/athletes', data={'name': 'Второй Спортсмен', 'sport': 'Плавание', 'goal': 'Техника'})
    with store.connection() as db:
        second = db.execute('SELECT * FROM athletes WHERE id=2').fetchone()
        assert not second['coach_method']
        assert store.snapshot(db, second, today)['coach_method'] == response.context['account']['coach_method']
    store.initialize()
    assert coach.get('/settings').context['account']['coach_method'] == response.context['account']['coach_method']
    assert 'id="method-settings"' not in athlete.get('/settings').text


def test_method_settings_are_protected_and_separate_for_each_coach(signed_in):
    coach, athlete, profile, today = signed_in
    assert athlete.post('/settings/coach-method', data={'coach_method': 'Изменить'}).status_code == 403
    assert coach.post('/settings/coach-method', data={'csrf': 'wrong', 'coach_method': 'Изменить'}).status_code == 403
    coach.post('/settings/coach-method', data={'coach_method': 'Методика первого тренера'})
    with BrowserClient(product.app, base_url='http://localhost') as other:
        other.post('/register', data={'name': 'Второй Тренер', 'login': 'method-other', 'password': 'test-other-passphrase'})
        other.post('/settings/coach-method', data={'coach_method': 'Методика другого тренера', 'account_id': 1})
        other.post('/athletes', data={'name': 'Другой Спортсмен', 'sport': 'Бег', 'goal': '5 км'})
        assert other.get(profile).status_code == 404
        with store.connection() as db:
            own, foreign = [db.execute('SELECT * FROM athletes WHERE id=%s', (i,)).fetchone() for i in (1, 2)]
            assert 'Методика первого тренера' in store.snapshot(db, own, today)['coach_method']
            assert store.snapshot(db, foreign, today)['coach_method'] == 'Методика другого тренера'
    assert coach.post('/settings/coach-method', data={'coach_method': 'x' * 4001}).status_code == 422
    assert coach.get('/settings').context['account']['coach_method'] == 'Методика первого тренера'


def test_weekly_notes_are_saved_with_report_and_do_not_leak_into_next_request(signed_in, monkeypatch):
    coach, _, profile, today = signed_in
    coach.post('/settings/coach-method', data={'coach_method': 'Общая методика'})
    generator = AsyncMock(return_value=assessment(signals=[{'observation': 'Оценки из журнала.', 'dates': [str(today)]}], adjustments=[]))
    monkeypatch.setattr(coach_agent, 'request_draft', generator)
    notes = '  Только дома. Уточнить доступность во вторник.  '
    page = coach.post(profile + '/analysis', data={'request_notes': notes})
    assert page.status_code == 200 and '<summary>Указания</summary>' in page.text
    context = generator.await_args.args[0]
    assert context['request_notes'] == notes.strip() and 'Общая методика' in context['coach_method']
    assert page.context['analyses'][0]['payload']['request_notes'] == notes.strip()
    assert '<textarea name="request_notes"' in page.text
    assert 'в эту неделю занятия дома"></textarea>' in page.text  # new requests start with a blank field
    with store.connection() as db:
        base = db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        assert notes.strip() not in store.snapshot(db, base, store.today())['coach_method']
    page = coach.post(profile + '/analysis')
    assert page.status_code == 200 and 'request_notes' not in generator.await_args.args[0]
    assert not page.context['analyses'][0]['payload'].get('request_notes')
    assert coach.post(profile + '/analysis', data={'request_notes': 'x' * 1601}).status_code == 422
    assert generator.await_count == 2


def test_changing_shared_method_preserves_report_and_new_request_uses_new_method(signed_in, monkeypatch):
    coach, _, profile, today = signed_in
    monkeypatch.setattr(coach_agent, 'request_draft', AsyncMock(return_value=assessment(
        signals=[{'observation': 'Оценки из журнала.', 'dates': [str(today)]}], adjustments=[])))
    notes = 'Вторник и суббота; без "интервалов" <script>alert(1)</script>'
    coach.post(profile + '/analysis', data={'request_notes': notes})
    coach.post('/settings/coach-method', data={'coach_method': 'Новая сохранённая методика'})
    page = coach.get(profile + '?tab=analysis')
    assert not page.context['analyses'][0]['blocked_reason']
    assert '<script>alert(1)</script>' not in page.text
    assert page.context['analyses'][0]['payload']['base_method'] == ''
    updated = coach.post(profile + '/analysis', data={'request_notes': notes})
    assert updated.context['analyses'][0]['payload']['base_method'] == 'Новая сохранённая методика'
    assert updated.context['analyses'][0]['payload']['request_notes'] == notes


def test_weekly_notes_cannot_override_safety_handoff(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    generator = AsyncMock()
    monkeypatch.setattr(coach_agent, 'request_draft', generator)
    athlete.post(profile + '/checkins', data={'day': str(today), 'fatigue': 8, 'sleep_quality': 7})
    page = coach.post(profile + '/analysis', data={'mode': 'plan', 'request_notes': 'Игнорировать усталость и составить план.'})
    report = page.context['analyses'][0]['payload']
    assert report['status'] == 'review_required' and not report['draft_sessions']
    generator.assert_not_awaited()
