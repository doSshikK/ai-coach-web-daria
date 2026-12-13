from datetime import timedelta

from app.webapp import product_store as store
from test_web_product import BrowserClient, signed_in


def test_workspace_sections_are_live_and_keep_team_private(signed_in):
    coach, athlete, profile, today = signed_in
    with BrowserClient(coach.app, base_url='http://localhost') as other:
        other.post('/register', data={'name':'Другой Тренер','login':'separate-team','password':'separate-passphrase'})
        path=other.post('/athletes',data={'name':'Секретный Спортсмен','sport':'Плавание','goal':'Чужая цель'}).url.path
        other.post(path+'/workouts',data={'day':str(today),'title':'Секретная тренировка','minutes':20})
    for section in ('overview','team','schedule','assistant'):
        response=coach.get('/?view='+section)
        assert response.status_code==200
        assert 'Тестовый спортсмен' in response.text
        assert 'Секретный Спортсмен' not in response.text and 'Секретная тренировка' not in response.text
    page=coach.get('/?view=schedule&week=1')
    assert page.status_code==200 and page.context['week_offset']==1
    assert 'Поиск по ФИО' in coach.get('/?view=team').text


def test_progress_distinguishes_partial_reports_and_free_workouts(signed_in):
    coach, athlete, profile, today=signed_in
    # A free journal entry is not a completed workout from the plan.
    dashboard=coach.get('/')
    assert dashboard.context['week_totals']=={'planned':0,'done':0,'partial':0,'percent':0}
    coach.post(profile+'/workouts',data={'day':str(today),'title':'Сегодняшний бег','minutes':25})
    athlete.post(profile+'/journal',data={'day':str(today),'workout_id':2,'status':'Частично','rpe':5})
    dashboard=coach.get('/')
    assert dashboard.context['week_totals']=={'planned':1,'done':0,'partial':1,'percent':0}
    assert dashboard.context['activity'][-1]=={'date':str(today),'planned':1,'done':0}
    page=athlete.get(profile)
    assert page.context['partial']==1 and 'выполнено частично' in page.text


def test_next_training_can_be_outside_current_calendar_week(signed_in):
    coach, athlete, profile, today=signed_in
    next_monday=today+timedelta(days=7-today.weekday())
    coach.post(profile+'/workouts/1',data={'day':str(next_monday),'title':'Занятие следующей недели','minutes':30})
    page=athlete.get(profile)
    assert page.context['upcoming']['title']=='Занятие следующей недели'
    assert page.context['upcoming']['date']==str(next_monday)
