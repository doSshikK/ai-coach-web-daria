"""Adversarial audit. Assertions describe desired behavior; failures reproduce bugs.

Only this isolated checkout is changed. All database cases use the existing
test_web_* fixture, which creates disposable schemas in the _test database.
"""
from copy import deepcopy
from datetime import timedelta
import json
import re
from unittest.mock import AsyncMock

import httpx
import psycopg
import pytest

from app.core import coach_agent as agent, groq_api
from app.core.llm_settings import LLMSettings
from app.core.weekly import ModelUnavailable
from app.webapp import product, product_store as store
from test_web_product import BrowserClient, signed_in
from program_fixtures import Assessment, Adjustment


def assessment(today):
    return Assessment(
        summary='Учебная правка: сократить занятие.', needs_review=False, questions=[],
        signals=[agent.Observation(observation='Есть запись о тренировке.', dates=[today])],
        adjustments=[Adjustment(session_id=1, title='Лёгкая ходьба',
            blocks=[agent.Block(title='Ходьба', minutes=n, description='Спокойный темп') for n in (5,10,5)],
            reason='По записи спортсмена.')],
    )


def input_value(page, name):
    return re.search(r'<input\b(?=[^>]*\bname="'+name+r'")[^>]*\bvalue="([^"]*)"',page).group(1)


def test_audit_wellbeing_edit_preserves_saved_values(signed_in):
    coach, athlete, profile, today = signed_in
    athlete.post(profile+'/checkins',data={'day':str(today),'fatigue':6,'sleep_quality':9,'pain':'Учебный комментарий'})
    page=athlete.get(profile+'?tab=journal')
    assert input_value(page.text,'fatigue')=='6', 'AUD-01: сохранённая усталость 6 заменена в форме на 4'
    assert input_value(page.text,'sleep_quality')=='9', 'AUD-01: сохранённый сон 9 заменён в форме на 7'
    assert 'Учебный комментарий</textarea>' in page.text


def test_audit_journal_edit_preserves_saved_report(signed_in):
    coach, athlete, profile, today = signed_in
    coach.post(profile+'/workouts',data={'day':str(today),'title':'Учебное занятие','minutes':25})
    athlete.post(profile+'/journal',data={'day':str(today),'workout_id':2,'status':'Частично','rpe':8,'notes':'Учебный отчёт, который нужно сохранить.'})
    page=athlete.get(profile+'?tab=journal&planned=2')
    assert input_value(page.text,'rpe')=='8', 'AUD-02: форма существующего отчёта предлагает RPE 5 вместо сохранённого 8'
    assert 'Учебный отчёт, который нужно сохранить.</textarea>' in page.text


def test_audit_validation_error_identifies_invalid_field(signed_in):
    coach, athlete, profile, today = signed_in
    page=coach.post('/athletes',data={'name':'Тестовый Человек','sport':'Бег','goal':'Цель','session_minutes':999})
    assert page.status_code==422
    assert 'session_minutes' in page.text or 'длительност' in page.text.lower() or 'минут' in page.text.lower(), 'AUD-03: ошибка не называет неверное поле или его границы'


def test_audit_approved_result_no_longer_looks_pending(signed_in,monkeypatch):
    coach, athlete, profile, today = signed_in
    monkeypatch.setattr(agent,'request_draft',AsyncMock(return_value=assessment(today)))
    coach.post(profile+'/analysis')
    page=coach.post(profile+'/analyses/1/review',data={'review':'approved'})
    assert page.status_code==200
    latest=page.text.split('<article',1)[1].split('</article>',1)[0]
    assert 'Черновик готов' not in latest and 'Проверьте черновик.' not in latest, 'AUD-04: утверждённый разбор по-прежнему оформлен как ожидающий проверки'


def test_audit_newer_draft_invalidates_older_pending_draft(signed_in,monkeypatch):
    coach, athlete, profile, today = signed_in
    old=assessment(today)
    new=assessment(today)
    new.summary='Более новый разбор, другой вариант.'
    new.adjustments[0].title='Новый вариант ходьбы'
    monkeypatch.setattr(agent,'request_draft',AsyncMock(side_effect=[old,new]))
    coach.post(profile+'/analysis')
    # A changed request creates a new draft; an identical pending request reuses its result.
    coach.post(profile+'/analysis',data={'request_notes':'Предложите другой вариант спокойной ходьбы.'})
    assert agent.request_draft.await_count==2
    response=coach.post(profile+'/analyses/1/review',data={'review':'approved'},follow_redirects=False)
    assert response.status_code==409, 'AUD-05: после создания нового разбора можно утвердить старый, если исходные данные не изменились'


def test_audit_dashboard_does_not_hide_recent_high_fatigue(signed_in):
    coach, athlete, profile, today = signed_in
    athlete.post(profile+'/checkins',data={'day':str(today-timedelta(days=1)),'fatigue':9,'sleep_quality':3})
    athlete.post(profile+'/checkins',data={'day':str(today),'fatigue':4,'sleep_quality':8})
    page=coach.get('/')
    assert page.context['athletes'][0]['needs_attention'], 'AUD-06: главная считает самочувствие обычным, хотя агент передаст решение из-за вчерашнего опроса'


def test_audit_duplicate_unplanned_title_does_not_silently_replace_report(signed_in):
    coach, athlete, profile, today = signed_in
    data={'day':str(today),'title':'Два разных занятия с одинаковым названием','status':'Выполнено','rpe':3,'notes':'Первый отчёт'}
    athlete.post(profile+'/journal',data=data)
    athlete.post(profile+'/journal',data={**data,'notes':'Второй отчёт'})
    with store.connection() as db:
        rows=db.execute('SELECT notes FROM workout_logs WHERE title=%s',(data['title'],)).fetchall()
    assert len(rows)==2, 'AUD-07: второе свободное занятие с тем же названием за день молча перезаписывает первое'


@pytest.mark.parametrize('day_offset',[-31,1])
def test_audit_rejects_journal_dates_outside_allowed_range(signed_in,day_offset):
    coach, athlete, profile, today = signed_in
    page=athlete.post(profile+'/journal',data={'day':str(today+timedelta(days=day_offset)),'title':'Недопустимая дата','status':'Выполнено','rpe':4})
    assert page.status_code==422


def test_audit_rejects_logging_a_future_planned_workout(signed_in):
    coach, athlete, profile, today = signed_in
    page=athlete.post(profile+'/journal',data={'day':str(today),'workout_id':1,'status':'Выполнено','rpe':4})
    assert page.status_code==422


def test_audit_expired_invitation_is_not_usable(signed_in):
    coach, athlete, profile, today = signed_in
    other=coach.post('/athletes',data={'name':'Новый Спортсмен','sport':'Бег','goal':'Учебная цель'}).url.path
    invitation=coach.post(other+'/invite')
    code=re.search(r'id="invite-code" readonly value="([^"]+)"',invitation.text).group(1)
    with store.connection() as db:
        db.execute('UPDATE athletes SET invite_expires=0 WHERE id=2')
    with BrowserClient(product.app,base_url='http://localhost') as client:
        response=client.post('/activate',data={'name':'Новый Спортсмен','code':code,'login':'expired-invite','password':'expired-invite-passphrase'})
        assert response.status_code==400
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM accounts WHERE login='expired-invite'").fetchone()


def test_audit_expired_session_requires_login(signed_in):
    coach, athlete, profile, today = signed_in
    with store.connection() as db:
        db.execute('UPDATE access_sessions SET expires=0 WHERE token_hash=%s',(product.digest(athlete.cookies.get(product.COOKIE)),))
    assert athlete.get(profile,follow_redirects=False).status_code==303


@pytest.mark.parametrize('route',['','?tab=journal','/journal.csv','?tab=plan','?tab=calendar'])
def test_audit_foreign_coach_cannot_read_athlete_data(signed_in,route):
    coach, athlete, profile, today = signed_in
    with BrowserClient(product.app,base_url='http://localhost') as outsider:
        outsider.post('/register',data={'name':'Чужой Тренер','login':'outsider-coach','password':'outsider-coach-passphrase'})
        assert outsider.get(profile+route).status_code==404


def test_audit_user_notes_are_html_escaped(signed_in):
    coach, athlete, profile, today = signed_in
    text='<script>alert(123)</script>'
    athlete.post(profile+'/journal',data={'day':str(today),'title':'Учебная запись','status':'Выполнено','rpe':3,'notes':text})
    page=coach.get(profile+'?tab=journal')
    assert text not in page.text and '&lt;script&gt;alert(123)&lt;/script&gt;' in page.text


def test_audit_database_unavailability_is_a_friendly_503(signed_in,monkeypatch):
    coach, athlete, profile, today = signed_in
    monkeypatch.setattr(store,'connect',lambda: (_ for _ in ()).throw(psycopg.OperationalError('private detail')))
    response=coach.get('/')
    assert response.status_code==503 and 'PostgreSQL недоступен' in response.text
    assert 'private detail' not in response.text


@pytest.mark.asyncio
@pytest.mark.parametrize('status',[401,403,429,500,502,503])
async def test_audit_upstream_statuses_are_handled_without_leaking_keys(monkeypatch,status):
    secret='gsk_'+('synthetic-audit-key-'*4)
    real=httpx.AsyncClient
    monkeypatch.setattr(groq_api.httpx,'AsyncClient',lambda **kw:real(transport=httpx.MockTransport(lambda req:httpx.Response(status,text=secret)),**kw))
    with pytest.raises(ModelUnavailable) as error:
        await groq_api.complete(LLMSettings('groq','openai/gpt-oss-20b',secret),[{'role':'user','content':'Только вымышленный пример'}])
    assert secret not in str(error.value)


@pytest.mark.asyncio
async def test_audit_upstream_timeout_is_a_friendly_error(monkeypatch):
    real=httpx.AsyncClient
    def fail(request):raise httpx.ReadTimeout('internal timeout',request=request)
    monkeypatch.setattr(groq_api.httpx,'AsyncClient',lambda **kw:real(transport=httpx.MockTransport(fail),**kw))
    with pytest.raises(ModelUnavailable,match='Не удалось соединиться'):
        await groq_api.complete(LLMSettings('groq','openai/gpt-oss-20b','gsk_'+'synthetic-key-'*5),[{'role':'user','content':'Учебный пример'}])


@pytest.mark.asyncio
async def test_audit_method_requires_rest_between_sessions(monkeypatch):
    spec=json.loads((__import__('pathlib').Path(__file__).resolve().parents[2]/'examples/coach-golden.json').read_text())
    week=deepcopy(spec['base']);week['current_plan']=[]
    week['hard_limits']={'max_session_minutes':30,'min_rest_days':1}
    draft=agent.WeekPlan(summary='Три занятия подряд.',needs_review=False,questions=[],
        signals=[agent.Observation(observation='Запись о выполнении.',dates=[week['training_log'][0]['date']])],
        sessions=[agent.Session(day_offset=i,title='Бег с ходьбой',reason='Учебный пример.',
            blocks=[agent.Block(title='Ходьба',minutes=5,description='Спокойно') for _ in range(3)]) for i in (1,2,3)])
    monkeypatch.setattr(agent,'request_draft',AsyncMock(return_value=draft))
    with pytest.raises(ModelUnavailable,match='дней отдыха'):
        await agent.build_report(week,'plan')


@pytest.mark.asyncio
async def test_audit_numeric_method_limit_is_enforced(monkeypatch):
    spec=json.loads((__import__('pathlib').Path(__file__).resolve().parents[2]/'examples/coach-golden.json').read_text())
    week=deepcopy(spec['base'])
    week['session_minutes']=45
    week['hard_limits']={'max_session_minutes':30,'min_rest_days':0}
    week['coach_method']='Ближайшее занятие сократить до 25–30 минут. Остальные условия без изменений.'
    week['current_plan'][0]['minutes']=45
    draft=agent.Assessment(summary='Сократить до 35 минут.',needs_review=False,questions=[],
        signals=[agent.Observation(observation='Есть запись об усталости.',dates=[week['training_log'][-1]['date']])],
        adjustments=[agent.Adjustment(session_id=1,title='Лёгкое занятие',reason='Учебный пример.',
            blocks=[agent.Block(title='Ходьба',minutes=i,description='Спокойно') for i in (5,25,5)])])
    monkeypatch.setattr(agent,'request_draft',AsyncMock(return_value=draft))
    with pytest.raises(ModelUnavailable,match='лимит 30'):
        await agent.build_report(week,'analysis')


def test_audit_home_schedule_opens_the_week_of_clicked_workout(signed_in):
    coach, athlete, profile, today = signed_in
    title='Проверка следующей недели'
    coach.post(profile+'/workouts',data={'day':str(today+timedelta(days=7)),'title':title,'minutes':25})
    home=coach.get('/')
    target=re.search(r'href="([^"]+)"[^>]*>'+title+r'</a>',home.text).group(1)
    page=coach.get(target)
    assert title in page.text, 'AUD-09: ссылка занятия следующей недели открывает пустую текущую неделю'


def test_audit_pain_alert_explains_the_reason(signed_in):
    coach, athlete, profile, today = signed_in
    athlete.post(profile+'/checkins',data={'day':str(today),'fatigue':4,'sleep_quality':8,'pain':'Болит колено'})
    home=coach.get('/')
    tasks=home.context['tasks']
    assert any('бол' in task['detail'].lower() for task in tasks), 'AUD-10: предупреждение о боли показывает только обычные оценки усталости и сна, скрывая причину'


def test_journal_explicit_edit_preserves_identity_and_ownership(signed_in):
    coach, athlete, profile, today = signed_in
    page = athlete.get(profile+'?tab=journal&edit_log=1')
    assert 'Редактировать отчёт' in page.text and input_value(page.text,'log_id')=='1'
    data={'day':str(today),'log_id':1,'title':'Исправленный отчёт','status':'Частично','rpe':7,'notes':'Исправлена только эта запись.'}
    assert athlete.post(profile+'/journal',data=data).status_code==200
    with store.connection() as db:
        rows=db.execute('SELECT id,title,status,rpe,notes FROM workout_logs').fetchall()
        assert len(rows)==1 and rows[0]['id']==1 and rows[0]['rpe']==7 and rows[0]['status']=='Частично'
    assert athlete.get(profile+'?tab=journal&edit_log=9999').status_code==404
    assert athlete.post(profile+'/journal',data={**data,'log_id':9999}).status_code==404


def test_submission_key_prevents_double_save_without_merging_distinct_workouts(signed_in):
    coach, athlete, profile, today = signed_in
    page=athlete.get(profile+'?tab=journal')
    key=input_value(page.text,'submission_key')
    data={'day':str(today),'title':'Повтор кнопки','status':'Выполнено','rpe':4,'submission_key':key}
    assert athlete.post(profile+'/journal',data=data).status_code==200
    assert athlete.post(profile+'/journal',data=data).status_code==200
    with store.connection() as db:
        assert db.execute('SELECT COUNT(*) AS n FROM workout_logs WHERE title=%s',(data['title'],)).fetchone()['n']==1
    new_key=input_value(athlete.get(profile+'?tab=journal').text,'submission_key')
    athlete.post(profile+'/journal',data={**data,'submission_key':new_key})
    with store.connection() as db:
        assert db.execute('SELECT COUNT(*) AS n FROM workout_logs WHERE title=%s',(data['title'],)).fetchone()['n']==2


def test_existing_planned_report_requires_explicit_edit(signed_in):
    coach, athlete, profile, today = signed_in
    coach.post(profile+'/workouts',data={'day':str(today),'title':'Тест','minutes':20})
    data={'day':str(today),'workout_id':2,'status':'Частично','rpe':8,'notes':'Исходный отчёт'}
    athlete.post(profile+'/journal',data=data)
    response=athlete.post(profile+'/journal',data={**data,'rpe':1,'notes':'Не должно заменить старый отчёт'})
    assert 'Открыто редактирование' in response.text
    with store.connection() as db:
        assert db.execute('SELECT rpe FROM workout_logs WHERE workout_id=2').fetchone()['rpe']==8


def test_selected_checkin_day_loads_saved_values_and_can_clear_pain(signed_in):
    coach, athlete, profile, today = signed_in
    day=str(today-timedelta(days=2))
    athlete.post(profile+'/checkins',data={'day':day,'fatigue':6,'sleep_quality':9,'pain':'Учебная отметка'})
    page=athlete.get(profile+'?tab=journal&checkin_day='+day)
    assert input_value(page.text,'fatigue')=='6' and input_value(page.text,'sleep_quality')=='9'
    assert 'Учебная отметка</textarea>' in page.text
    assert athlete.post(profile+'/checkins',data={'day':day,'fatigue':6,'sleep_quality':9}).status_code==200
    with store.connection() as db:
        assert db.execute('SELECT pain FROM checkins WHERE date=%s',(day,)).fetchone()['pain']==''


def test_structured_limits_are_saved_and_invalidate_previous_draft(signed_in,monkeypatch):
    coach, athlete, profile, today = signed_in
    monkeypatch.setattr(agent,'request_draft',AsyncMock(return_value=assessment(today)))
    coach.post(profile+'/analysis')
    assert coach.post(profile+'/profile',data={'name':'Тестовый спортсмен','sport':'Бег','goal':'5 км',
        'session_minutes':45,'ai_session_limit':15,'min_rest_days':1}).status_code==200
    with store.connection() as db:
        person=db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        snapshot=store.snapshot(db,person,today)
        assert snapshot['hard_limits']=={'max_session_minutes':15,'min_rest_days':1}
    assert coach.post(profile+'/analyses/1/review',data={'review':'approved'}).status_code==409
    invalid=coach.post(profile+'/profile',data={'name':'Тестовый спортсмен','sport':'Бег','goal':'5 км',
        'session_minutes':30,'ai_session_limit':45})
    assert invalid.status_code==422 and 'Максимальная длительность' in invalid.text
    impossible=coach.post(profile+'/profile',data={'name':'Тестовый спортсмен','sport':'Бег','goal':'5 км',
        'sessions_per_week':7,'min_rest_days':1})
    assert impossible.status_code==422 and 'не помещается' in impossible.text


@pytest.mark.parametrize('day_offset',[0,8])
def test_rest_limits_include_neighbouring_weeks(day_offset):
    week={'session_minutes':45,'hard_limits':{'max_session_minutes':30,'min_rest_days':1},
        'adjacent_sessions':[{'date':str(agent.date(2026,12,10)+timedelta(days=day_offset))}]}
    session={'date':str(agent.date(2026,12,10)+timedelta(days=1 if day_offset==0 else 7)),'minutes':25}
    with pytest.raises(agent.DraftConstraintError,match='дней отдыха'):
        agent.verify_limits(week,[session])


def test_rest_limits_do_not_reject_draft_for_unchanged_past_neighbours():
    week={'session_minutes':45,'hard_limits':{'max_session_minutes':30,'min_rest_days':1},
        'adjacent_sessions':[{'date':'2026-12-09'},{'date':'2026-12-10'}]}
    agent.verify_limits(week,[{'date':'2026-12-12','minutes':25}])


def test_v2_migration_keeps_legacy_data_and_is_idempotent(signed_in):
    coach, athlete, profile, today = signed_in
    with store.connection() as db:
        before=db.execute('SELECT id,athlete_id,date,title,status,rpe,notes FROM workout_logs ORDER BY id').fetchall()
        db.execute('DROP INDEX journal_submission')
        db.execute('ALTER TABLE workout_logs DROP COLUMN submission_key')
        db.execute('ALTER TABLE athletes DROP COLUMN ai_session_limit, DROP COLUMN min_rest_days')
        db.execute('CREATE UNIQUE INDEX unplanned_log ON workout_logs(athlete_id,date,title) WHERE workout_id IS NULL')
        db.execute('DELETE FROM web_schema_migrations WHERE version=2')
    store.initialize();store.initialize()
    with store.connection() as db:
        assert db.execute('SELECT id,athlete_id,date,title,status,rpe,notes FROM workout_logs ORDER BY id').fetchall()==before
        person=db.execute('SELECT ai_session_limit,min_rest_days FROM athletes WHERE id=1').fetchone()
        assert person=={'ai_session_limit':None,'min_rest_days':0}
        assert db.execute("SELECT 1 FROM pg_indexes WHERE schemaname=current_schema() AND indexname='unplanned_log'").fetchone() is None


def test_fresh_old_report_without_method_review_requires_new_analysis(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(return_value=assessment(today)))
    coach.post(profile + '/analysis')
    with store.connection() as db:
        db.execute("UPDATE analyses SET result=result-'method_check' WHERE id=1")
    page = coach.get(profile + '?tab=analysis')
    assert 'этому черновику нужна дополнительная проверка' in page.text
    assert 'name="review" value="approved"' not in page.text
    denied = coach.post(profile + '/analyses/1/review', data={'review': 'approved'})
    assert denied.status_code == 409 and 'методике' in denied.text


def test_failed_method_review_cannot_apply_or_expose_bad_changes(signed_in, monkeypatch):
    coach, athlete, profile, today = signed_in
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(return_value=assessment(today)))
    monkeypatch.setattr(agent, 'review_method', AsyncMock(return_value=agent.MethodReview(
        verdict='revise', checks=['Название и нагрузка'],
        issues=['Максимальный вес запрещён методикой.'], questions=[])))
    page = coach.post(profile + '/analysis')
    assert page.status_code == 200 and 'Нужно уточнить условия методики' in page.text
    assert 'name="review" value="approved"' not in page.text
    with store.connection() as db:
        result = db.execute('SELECT result FROM analyses WHERE id=1').fetchone()['result']
        assert result['draft_adjustments'] == [] and result['status'] == 'review_required'
        assert db.execute('SELECT title FROM workouts WHERE id=1').fetchone()['title'] == 'Интервалы'
    assert coach.post(profile + '/analyses/1/review', data={'review': 'approved'}).status_code == 409
