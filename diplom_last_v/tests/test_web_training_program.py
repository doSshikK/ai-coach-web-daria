import json
import csv
import io
import re
from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest
from psycopg.types.json import Jsonb

from app.core import coach_agent as agent
from app.core.training_profile import TrainingProfile
from app.core.training_program import DetailedSession, ExerciseSet
from app.webapp import product, product_store as store
from test_web_product import BrowserClient, signed_in


def exercises():
    values=[('march','warmup',1,None,180,0),('glute_bridge','main',3,10,None,60),('bird_dog','main',2,6,None,30),
            ('glute_stretch','cooldown',1,None,30,15),('relax','cooldown',1,None,120,0)]
    return [ExerciseSet(exercise_id=key,phase=phase,sets=sets,repetitions=reps,work_seconds=seconds,
                        distance_m=None,rest_seconds=rest,effort=4) for key,phase,sets,reps,seconds,rest in values]


def complete_profile(coach,path):
    response=coach.post(path+'/profile',data=dict(name='Тестовый спортсмен',sport='Фитнес',goal='Ягодицы, спина и гибкость',
        primary_goal='glutes',secondary_goals=['back','flexibility'],level='beginner',place='home',activity='fitness',
        limitations='Ограничений нет со слов спортсмена.',session_minutes=45,min_rest_days=1,
        coach_method='Умеренное усилие 3–5/10, разминка и завершение, без максимальных попыток.'))
    assert response.status_code==200
    return response


def save_program(coach,path,today):
    return coach.post(path+'/workouts',data=dict(day=str(today),title='Ягодицы и спина',minutes=45,
        prescription_focus='Разгибание таза, контроль корпуса и подвижность.',
        prescription_json=json.dumps([e.model_dump() for e in exercises()])))


def test_multiple_goals_and_concrete_program_survive_save_edit_and_snapshot(signed_in):
    coach,athlete,path,today=signed_in
    complete_profile(coach,path)
    page=save_program(coach,path,today)
    assert page.status_code==200 and 'Ягодичный мост на полу' in page.text
    with store.connection() as db:
        person=db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        assert person['training_profile']['secondary_goals']==['back','flexibility']
        workout=db.execute('SELECT * FROM workouts WHERE id=2').fetchone()
        assert workout['prescription']['version']==2 and workout['minutes']<45
        assert workout['minutes']==(workout['prescription']['estimated_seconds']+59)//60
        assert store.snapshot(db,person,today)['training_profile']['primary_goal']=='glutes'
    changed=exercises();changed[1].repetitions=12
    edited=coach.post(path+'/workouts/2',data=dict(day=str(today),title='Ягодицы и спина',minutes=45,
        prescription_focus='Контролируемая техника.',prescription_json=json.dumps([e.model_dump() for e in changed])))
    assert edited.status_code==200 and '3 × 12 повт.' in edited.text
    assert athlete.post(path+'/workouts/2',data=dict(day=str(today),title='Подмена',minutes=30)).status_code==403


def test_actual_exercise_results_are_owned_and_reach_progress_and_generator(signed_in):
    coach,athlete,path,today=signed_in
    complete_profile(coach,path);assert save_program(coach,path,today).status_code==200
    result=json.dumps([dict(exercise_id='glute_bridge',completed_sets=3,repetitions=10)])
    page=athlete.post(path+'/journal',data=dict(day=str(today),workout_id=2,status='Выполнено',rpe=4,exercise_results=result))
    assert page.status_code==200
    overview=coach.get(path)
    assert overview.context['exercise_progress'][0]['name']=='Ягодичный мост на полу'
    assert overview.context['exercise_progress'][0]['best'] == {'повт.': 10}
    with store.connection() as db:
        week=store.snapshot(db,db.execute('SELECT * FROM athletes WHERE id=1').fetchone(),today)
        assert week['training_log'][-1]['exercise_results'][0]['repetitions']==10
    for client,url in ((coach,path+'/journal.csv'),(athlete,path+'/journal.csv'),(coach,'/settings/journal.csv'),(athlete,'/settings/journal.csv')):
        download=client.get(url)
        rows=list(csv.DictReader(io.StringIO(download.content.decode('utf-8-sig')),delimiter=';'))
        detail=next(row for row in rows if row['Тип']=='Упражнение')
        assert detail['Упражнение']=='Ягодичный мост на полу'
        assert detail['Подходы']=='3' and detail['Повторения за подход']=='10'
        assert detail['Вес, кг']==''  # Unknown weights stay empty, not invented as zero.
        assert sum(row['Тип']=='Тренировка' for row in rows)==2
    bad=json.dumps([dict(exercise_id='hip_thrust',completed_sets=3,repetitions=10)])
    assert athlete.post(path+'/journal',data=dict(day=str(today),workout_id=2,status='Выполнено',rpe=4,exercise_results=bad)).status_code==422
    assert coach.post(path+'/journal',data=dict(day=str(today),workout_id=2,status='Выполнено',rpe=4,exercise_results=result)).status_code==403


def test_filled_intake_can_publish_a_catalogue_draft_when_the_model_fails(signed_in, monkeypatch):
    coach, athlete, _, today = signed_in
    new_athlete = coach.post('/athletes', data={'name': 'Петров Артём', 'create_invitation': 'true'})
    assert new_athlete.status_code == 200
    path = re.search(r'href="(/athletes/\d+)"', new_athlete.text).group(1)
    code = re.search(r'id="invite-code" readonly value="([^"]+)"', new_athlete.text).group(1)
    athlete.post('/logout', data={'confirm': 'yes'})
    credentials = {'name': 'Смирнов Артём', 'code': code, 'login': 'new-athlete', 'password': 'test-athlete-passphrase'}
    assert athlete.post('/activate', data=credentials).url.path == path
    assert coach.post('/activate', data=credentials).status_code == 400
    intake = {'primary_goal': 'other', 'primary_goal_text': 'Набор сухой мышечной массы и подтягивания',
              'level': 'intermediate', 'places': ['gym', 'home'], 'limitations': 'нет',
              'equipment_description': 'Дома — резинка. В зале — стандартные тренажеры.',
              'excluded_exercises': 'Румынская тяга с гантелями'}
    assert athlete.post(path + '/intake', data=intake).status_code == 200
    updated = coach.post(path + '/profile', data={**intake, 'name': 'Петров Артём', 'session_minutes': 35, 'min_rest_days': 1})
    assert updated.status_code == 200
    assert 'Петров Артём' in athlete.get(path).text
    previous = coach.post(path + '/workouts', data={'title': 'Прежняя программа', 'day': str(today), 'minutes': 25})
    assert previous.status_code == 200
    with store.connection() as db:
        week = store.snapshot(db, db.execute('SELECT * FROM athletes WHERE id=2').fetchone(), today)
    assert agent.model_context(week)['previous_plan'][0]['title'] == 'Прежняя программа'
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(side_effect=agent.StructuredResponseError('Сбой формата')))
    response = coach.post(path + '/analysis', data={'mode': 'single', 'workout_date': ''})
    single = response.context['analyses'][0]['payload']
    assert single['single_workout'] and len(single['draft_sessions']) == 1
    response = coach.post(path + '/analysis', data={'mode': 'plan', 'workout_date': str(today + timedelta(days=14))})
    analysis = response.context['analyses'][0]
    draft = analysis['payload']
    assert draft['source'] == 'catalogue' and draft['method_check']['status'] == 'manual'
    assert 'Резервный черновик по анкете и каталогу' in response.text
    for label in ('Время включает работу', 'Как программа уложена', 'Следующий шаг и прогрессия', 'Почему это занятие'):
        assert label not in response.text
    assert len(draft['draft_sessions']) == 3
    for session in draft['draft_sessions']:
        assert session['minutes'] <= 35
        rows = session['prescription']['exercises']
        assert 'db_rdl' not in {e['exercise_id'] for e in rows}
        assert sum(row['phase'] == 'warmup' for row in rows) == 1
    original = draft['draft_sessions'][0]
    assert original['title'] not in athlete.get(path + '?tab=plan').text
    assert original['title'] not in athlete.get(path + '/training.ics').text
    draft_url = f"{path}/analyses/{analysis['id']}"
    assert coach.post(draft_url + '/sessions', data={'session_date': original['date'], 'remove': 'true'}).status_code == 200
    exercises_json = json.dumps([{k: e[k] for k in ExerciseSet.model_fields if k in e}
                                 for e in original['prescription']['exercises']])
    changed = coach.post(draft_url + '/sessions', data={'title': 'Тренировка после правки', 'day': original['date'],
                         'prescription_focus': original['prescription']['focus'], 'prescription_json': exercises_json})
    assert changed.status_code == 200 and 'Тренировка после правки' in changed.text
    assert coach.post(draft_url + '/review', data={'review': 'approved'}).status_code == 422
    assert coach.post(draft_url + '/review', data={'review': 'approved', 'confirm_method': 'true'}).status_code == 200
    assert 'Тренировка после правки' in athlete.get(path + '?tab=plan').text
    calendar = athlete.get(path + '/training.ics')
    assert calendar.status_code == 200 and 'BEGIN:VALARM' in calendar.text
    assert 'SUMMARY:Тренировка после правки' in calendar.text
    assert all(len(line.encode()) <= 75 for line in calendar.text.splitlines())
    assert athlete.get('/athletes/1/training.ics').status_code == 404
    assert coach.post(path + '/pause', data={'paused': 'true'}).status_code == 200
    assert 'BEGIN:VEVENT' not in athlete.get(path + '/training.ics').text


def test_pain_keeps_a_private_week_draft_and_filters_provoking_exercises(signed_in, monkeypatch):
    coach, athlete, path, today = signed_in
    coach.post(path + '/workouts/1/delete')
    limitations = 'Периодически возникает боль в плече при жимах над головой. Боль в пояснице после становой тяги.'
    profile = {'name': 'Тестовый спортсмен', 'primary_goal': 'muscle_gain', 'level': 'intermediate',
               'places': ['gym', 'home'], 'activity': 'auto', 'limitations': limitations,
               'equipment_description': 'В зале — стандартные тренажёры. Дома — гантели.',
               'session_minutes': 90, 'min_rest_days': 1, 'coach_method': 'Доступные дни: понедельник, среда, пятница'}
    assert coach.post(path + '/profile', data=profile).status_code == 200
    def repeated_calf_draft(week, mode, **kwargs):
        return agent.DetailedWeekPlan(summary='Одинаковые короткие занятия.', needs_review=False, signals=[], questions=[], sessions=[
            DetailedSession(day_offset=day, title='Подъёмы на носки', focus='В зале: лёгкая нагрузка', reason='Лёгкая нагрузка.',
                            exercises=[ExerciseSet(exercise_id=exercise, phase=phase, sets=sets, repetitions=reps,
                                       work_seconds=seconds, distance_m=None, rest_seconds=30, effort=3)
                                       for exercise, phase, sets, reps, seconds in (
                                           ('easy_walk', 'warmup', 1, None, 300), ('calf_raise', 'main', 2, 12, None),
                                           ('relax', 'cooldown', 1, None, 180))])
            for day in agent.best_plan_offsets(week, 3)])
    generator = AsyncMock(side_effect=repeated_calf_draft)
    monkeypatch.setattr(agent, 'request_draft', generator)
    page = coach.post(path + '/analysis', data={'mode': 'plan'})
    assert page.status_code == 200
    sent = generator.await_args.args[0]
    assert sent['coach_method'] == profile['coach_method'] and sent['training_profile']['limitations'] == limitations
    row = page.context['analyses'][0]
    result = row['payload']
    assert result['status'] == 'draft_ready' and len(result['draft_sessions']) == 3
    assert result['duration_target'] == {'minutes': 90, 'near_target_minutes': 80}
    assert result['method_check']['status'] == 'manual' and set(result['health_review']['regions']) == {'плечевой пояс', 'спина'}
    assert result['goal_checked'] and result['source'] == 'catalogue' and generator.await_count == 2
    assert 'силовой цели' in generator.await_args_list[1].kwargs['revision']['issues'][0]
    assert 'Указана боль или травма. Требуется проверка тренером' in page.text
    assert 'Становые тяги и наклоны с отягощением' in page.text
    assert 'Вертикальные жимы и нагрузка над головой' in page.text
    assert 'Ориентир 90 мин.' in page.text
    main_groups = set()
    for session in result['draft_sessions']:
        assert store.date.fromisoformat(session['date']).weekday() in (0, 2, 4)
        assert 40 <= session['minutes'] <= 90
        main = {e['exercise_id'] for e in session['prescription']['exercises'] if e['phase'] == 'main'}
        assert len(main) >= 3 and 'calf_raise' not in main
        assert sum(e['sets'] for e in session['prescription']['exercises'] if e['phase'] == 'main') >= 6
        main_groups.add(frozenset(main))
        for exercise in session['prescription']['exercises']:
            assert exercise['exercise_id'] not in {'db_rdl', 'kb_deadlift', 'lat_pulldown', 'supported_pullup'}
            assert exercise['effort'] <= 5
            assert not exercise['progression'] or not exercise['progression']['ready']
    assert len(main_groups) > 1

    assert result['draft_sessions'][0]['title'] not in athlete.get(path + '?tab=plan').text
    report_path = f"{path}/analyses/{row['id']}"
    with store.connection() as db:
        db.execute("UPDATE analyses SET result = result - 'goal_checked' WHERE id = %s", (row['id'],))
    assert 'Нужно пересобрать черновик' in coach.get(path + '?tab=plan').text
    assert coach.post(report_path + '/review', data={'review': 'approved', 'confirm_method': 'true'}).status_code == 409
    with store.connection() as db:
        db.execute('UPDATE analyses SET result = %s WHERE id = %s', (Jsonb(result), row['id']))
    session = result['draft_sessions'][0]
    fields = [{key: exercise[key] for key in ExerciseSet.model_fields if key in exercise}
              for exercise in session['prescription']['exercises']]
    fields[1].update(exercise_id='db_rdl', repetitions=8, work_seconds=None)
    assert coach.post(report_path + '/sessions', data={'session_date': session['date'], 'day': session['date'],
                     'title': session['title'], 'prescription_focus': session['prescription']['focus'],
                     'prescription_json': json.dumps(fields)}).status_code == 422
    assert coach.post(report_path + '/review', data={'review': 'approved'}).status_code == 422
    assert athlete.post(report_path + '/review', data={'review': 'approved', 'confirm_method': 'true'}).status_code == 403
    assert coach.post(report_path + '/review', data={'review': 'approved', 'confirm_method': 'true'}).status_code == 200
    plan = athlete.get(path + '?tab=plan').text
    assert result['draft_sessions'][0]['title'] in plan and limitations not in plan


def test_urgent_symptoms_save_the_schedule_without_assigning_exercises(signed_in, monkeypatch):
    coach, _, path, today = signed_in
    complete_profile(coach, path)
    coach.post(path + '/workouts/1/delete')
    generator = AsyncMock()
    monkeypatch.setattr(agent, 'request_draft', generator)
    chosen = (today + timedelta(days=14)).isoformat()
    page = coach.post(path + '/analysis', data={'mode': 'single', 'workout_date': chosen,
                                             'request_notes': 'После тренировки была боль в груди.'})
    row = page.context['analyses'][0]
    result = row['payload']
    assert result['single_workout'] and result['health_review']['urgent']
    assert len(result['plan_outline']) == 1 and not result['draft_sessions']
    assert result['plan_outline'][0]['date'] == chosen
    assert 'До назначения упражнений нужна медицинская оценка.' in page.text
    assert 'Отправить тренировку' not in page.text
    assert coach.post(f"{path}/analyses/{row['id']}/review", data={'review': 'approved', 'confirm_method': 'true'}).status_code == 409
    generator.assert_not_awaited()


def test_measurement_progress_uses_saved_days_without_duplicating_changes_to_other_fields(signed_in):
    coach, athlete, path, today = signed_in
    form = {'goal': 'Улучшить общую подготовку', 'level': 'beginner', 'place': 'home',
            'weight_kg': '63,5', 'waist_cm': '72'}
    assert athlete.post(path + '/intake', data=form).status_code == 200
    with store.connection() as db:
        db.execute("UPDATE athlete_intake_versions SET saved_at = saved_at - 86400 WHERE athlete_id = 1")
    assert athlete.post(path + '/intake', data={**form, 'weight_kg': '64'}).status_code == 200
    assert athlete.post(path + '/intake', data={**form, 'weight_kg': '64', 'preferences': 'Утром'}).status_code == 200

    for browser in (coach, athlete):
        overview = browser.get(path)
        assert overview.status_code == 200 and 'Динамика веса и обхватов' in overview.text
        weight, waist = overview.context['measurement_progress']
        assert weight['entries'] == [(str(today), 64), (str(today - timedelta(days=1)), 63.5)]
        assert weight['change'] == 0.5 and len(weight['points']) == 2
        assert len(waist['entries']) == 1 and not waist['points']


def test_equipment_and_missing_profile_cannot_be_bypassed_by_constructor(signed_in):
    coach,_,path,today=signed_in
    assert save_program(coach,path,today).status_code==422  # Existing profile is for running, not gym equipment.
    complete_profile(coach,path)
    values=exercises();values[1].exercise_id='hip_thrust'
    response=coach.post(path+'/workouts',data=dict(day=str(today),title='Мост с гантелью',minutes=45,
        prescription_focus='Ягодицы',prescription_json=json.dumps([e.model_dump() for e in values])))
    assert response.status_code==422
    with store.connection() as db:
        assert db.execute('SELECT count(*) AS n FROM workouts').fetchone()['n']==1


def test_v2_generation_keeps_coach_approval_and_rechecks_canonical_content(signed_in,monkeypatch):
    coach,athlete,path,today=signed_in
    complete_profile(coach,path);coach.post(path+'/workouts/1/delete')
    draft=agent.DetailedWeekPlan(summary='Ягодицы, спина и гибкость с отдыхом.',needs_review=False,questions=[],
        signals=[agent.Observation(observation='Есть отчёт о тренировке.',dates=[today])],
        sessions=[DetailedSession(day_offset=day,title='Ягодицы и спина',focus='Разгибание таза и контроль корпуса.',
                                  reason='Цели и начальный уровень.',exercises=exercises()) for day in (1,3,5)])
    monkeypatch.setattr(agent,'request_draft',AsyncMock(return_value=draft))
    response=coach.post(path+'/analysis',data={'mode':'plan'})
    assert response.status_code==200 and 'Утвердить неделю' in response.text, response.context.get('analyses')
    assert 'Ягодичный мост на полу' in response.text and '3 × 10 повт.' in response.text
    repeated=coach.post(path+'/analysis',data={'mode':'plan'})
    assert repeated.status_code==200 and 'Открыт готовый черновик' in repeated.text
    assert agent.request_draft.await_count == 1
    assert 'Ягодичный мост на полу' not in athlete.get(path+'?tab=plan').text
    with store.connection() as db:
        record=db.execute('SELECT result FROM analyses WHERE id=1').fetchone()['result']
        assert all(35 <= session['minutes'] <= 45 for session in record['draft_sessions'])
        duration = record['draft_sessions'][0]['minutes']
        record['draft_sessions'][0]['minutes']=1
        db.execute('UPDATE analyses SET result=%s WHERE id=1',(Jsonb(record),))
    assert coach.post(path+'/analyses/1/review',data={'review':'approved'}).status_code==409
    with store.connection() as db:
        record['draft_sessions'][0]['minutes']=duration
        db.execute('UPDATE analyses SET result=%s WHERE id=1',(Jsonb(record),))
    assert coach.post(path+'/analyses/1/review',data={'review':'approved'}).status_code==200
    assert '3 × 10 повт.' in athlete.get(path+'?tab=plan').text


def test_extra_goals_error_names_the_selection_limit(signed_in):
    coach,_,path,_=signed_in
    page=coach.post(path+'/profile',data=dict(name='Тестовый спортсмен',sport='Фитнес',goal='Укрепить всё тело',
        primary_goal='whole_body',secondary_goals=['glutes','back','legs','flexibility']))
    assert page.status_code==422
    assert 'Выберите не более трёх дополнительных целей' in page.text
    assert 'максимум символов' not in page.text


def test_export_preserves_zero_values_and_decimal_weights(signed_in):
    coach,athlete,path,today=signed_in
    complete_profile(coach,path);assert save_program(coach,path,today).status_code==200
    results=[dict(exercise_id='glute_bridge',completed_sets=0,repetitions=0,weight_kg=10.5),
             dict(exercise_id='bird_dog',completed_sets=2,repetitions=6,weight_kg=0)]
    assert athlete.post(path+'/journal',data=dict(day=str(today),workout_id=2,status='Частично',rpe=4,
        exercise_results=json.dumps(results))).status_code==200
    rows=list(csv.DictReader(io.StringIO(coach.get('/settings/journal.csv').content.decode('utf-8-sig')),delimiter=';'))
    facts=[row for row in rows if row['Тип']=='Упражнение']
    assert [(row['Подходы'],row['Повторения за подход'],row['Вес, кг']) for row in facts]==[('0','0','10,5'),('2','6','0,0')]


def test_custom_goal_equipment_and_direction_survive_profile_save(signed_in):
    coach,_,path,today=signed_in
    response=coach.post(path+'/profile',data=dict(name='Тестовый спортсмен',sport='ОФП',primary_goal='other',
        primary_goal_text='Подготовиться к походу с рюкзаком.',goal='',additional_goals_text='Улучшить равновесие.',
        activity='other',activity_description='ОФП для походов',place='home',level='beginner',
        equipment_description='Гиря 8 кг, коврик, резинки.',limitations='Нет со слов спортсмена.',session_minutes=40))
    assert response.status_code==200
    with store.connection() as db:
        person=db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        assert person['goal']=='Подготовиться к походу с рюкзаком.'
        assert person['sport']=='ОФП для походов'
        assert person['training_profile']['equipment_description']=='Гиря 8 кг, коврик, резинки.'
        assert set(person['training_profile']['equipment'])=={'kettlebell','bands'}
        assert person['ai_session_limit'] is None
        assert store.snapshot(db,person,today)['hard_limits']['max_session_minutes']==40
    edit=coach.get(path)
    assert 'Подготовиться к походу с рюкзаком.' in edit.text
    assert 'Возможности для плавания' not in edit.text and 'Лимит длительности для ИИ' not in edit.text
    assert 'name="swim_pace_seconds_100m"' not in edit.text and 'name="ai_session_limit"' not in edit.text
    invalid=coach.post(path+'/profile',data=dict(name='Тестовый спортсмен',sport='ОФП',primary_goal='other',goal=''))
    assert invalid.status_code==422 and 'Опишите свою основную цель' in invalid.text


def test_form_merges_old_duration_limit_and_rounds_previously_saved_phase_minutes(signed_in):
    coach,_,path,today=signed_in
    complete_profile(coach,path);assert save_program(coach,path,today).status_code==200
    with store.connection() as db:
        db.execute('UPDATE athletes SET ai_session_limit=20 WHERE id=1')
        saved=db.execute('SELECT prescription FROM workouts WHERE id=2').fetchone()['prescription']
        saved['phase_minutes']['warmup']=5.8
        saved['phase_minutes']['main']=13.6
        db.execute('UPDATE workouts SET prescription=%s WHERE id=2',(Jsonb(saved),))
    page=coach.get(path+'?tab=plan')
    assert 'около 6 мин' in page.text and 'около 14 мин' in page.text
    assert 'около 5.8' not in page.text and 'около 13.6' not in page.text
    overview=coach.get(path)
    assert 'name="session_minutes" min="1" max="600" required value="20"' in overview.text


def test_two_goal_fields_round_trip_and_keep_old_goal_checks_until_edited(signed_in):
    coach, _, path, today = signed_in
    complete_profile(coach, path)
    page = coach.get(path)
    main = 'Развить ягодичные мышцы\nУкрепить мышцы спины\nУлучшить гибкость'
    assert main in page.text
    assert 'Ягодицы, спина и гибкость' in page.text
    assert 'name="secondary_goals"' not in page.text
    assert 'name="additional_goals_text"' not in page.text
    assert 'Какой результат и к какому сроку<textarea' in page.text

    fields = dict(name='Тестовый спортсмен', sport='Фитнес', primary_goal='other',
                  primary_goal_text=main.replace('\n', '\r\n'), goal_outcome='Через 3 месяца сделать 5 подтягиваний.',
                  level='beginner', place='home', limitations='Нет со слов спортсмена.')
    assert coach.post(path + '/profile', data=fields).status_code == 200
    with store.connection() as db:
        person = db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        assert person['training_profile']['primary_goal'] == 'glutes'
        assert person['training_profile']['secondary_goals'] == ['back', 'flexibility']
        assert person['training_profile']['goal_outcome'] == fields['goal_outcome']

    fields.update(primary_goal_text='Освоить подтягивания', goal_outcome='')
    assert coach.post(path + '/profile', data=fields).status_code == 200
    with store.connection() as db:
        person = db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        week = store.snapshot(db, person, today)
        assert week['goal'] == fields['primary_goal_text']
        assert week['training_profile']['primary_goal_text'] == fields['primary_goal_text']
        assert week['training_profile']['goal_outcome'] == ''
        assert week['training_profile']['secondary_goals'] == []
    assert 'placeholder="Например: 5 подтягиваний через 3 месяца"></textarea>' in coach.get(path).text
    assert coach.post(path + '/profile', data={**fields, 'primary_goal_text': ' ', 'goal_outcome': 'Через месяц'}).status_code == 422


def test_training_places_save_as_multiple_choices_and_reach_the_plan(signed_in):
    from app.core.exercise_catalog import eligible

    coach, _, path, today = signed_in
    complete_profile(coach, path)
    assert 'name="places" value="home" checked' in coach.get(path).text
    fields = dict(name='Тестовый спортсмен', sport='Фитнес', primary_goal='other',
                  primary_goal_text='Развить общую силу', level='beginner', activity='fitness',
                  places=['', 'gym', 'home', 'other'], place_description='Студия',
                  equipment_description='Дома — гиря. В зале — стандартное оборудование.',
                  limitations='Нет со слов спортсмена.')
    assert coach.post(path + '/profile', data=fields).status_code == 200
    with store.connection() as db:
        person = db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        week = store.snapshot(db, person, today)
        profile = agent.model_context(week)['training_profile']
        assert profile['places'] == ['gym', 'home', 'other']
        assert profile['place_description'] == 'Студия'
        assert {'hip_thrust', 'kb_deadlift'} <= {entry['id'] for entry in eligible(week['training_profile'])}
    page = coach.get(path)
    for place in ('gym', 'home', 'other'):
        assert f'name="places" value="{place}" checked' in page.text
    assert coach.post(path + '/profile', data={**fields, 'places': ['']}).status_code == 422
    assert coach.post(path + '/profile', data={**fields, 'place_description': ''}).status_code == 422

    fields.update(places=['', 'home', 'outdoors'], activity='running', equipment_description='')
    assert coach.post(path + '/profile', data=fields).status_code == 200
    with store.connection() as db:
        person = db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        profile = TrainingProfile.model_validate(person['training_profile'])
        assert not profile.questions()
        assert profile.place_description == ''
        assert 'easy_run' in {entry['id'] for entry in eligible(profile.model_dump())}


def test_goal_drives_updated_card_and_free_text_replaces_old_exclusions(signed_in):
    from app.core.exercise_catalog import eligible

    coach, _, path, today = signed_in
    fields = dict(name='Тестовый спортсмен', sport='Бег', primary_goal='other',
                  primary_goal_text='Подготовиться к бегу', level='beginner', activity='running',
                  places=['outdoors'], limitations='Нет со слов спортсмена.',
                  excluded_movements=['impact', 'overhead'])
    assert coach.post(path + '/profile', data=fields).status_code == 200
    page = coach.get(path)
    assert 'Направление занятий<select' not in page.text
    assert 'name="excluded_movements"' not in page.text
    assert 'Прыжки и ударная нагрузка\nЖимы над головой</textarea>' in page.text

    fields.pop('excluded_movements')
    fields.update(activity='auto', excluded_exercises='Прыжки и ударная нагрузка\nЖимы над головой')
    assert coach.post(path + '/profile', data=fields).status_code == 200
    with store.connection() as db:
        person = db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        assert 'easy_run' not in {exercise['id'] for exercise in eligible(person['training_profile'])}

    fields.update(activity='auto', primary_goal_text='Укрепить спину', places=['gym'],
                  excluded_exercises='Румынская тяга, статические нагрузки дольше 20 секунд')
    assert coach.post(path + '/profile', data=fields).status_code == 200
    with store.connection() as db:
        person = db.execute('SELECT * FROM athletes WHERE id=1').fetchone()
        week = store.snapshot(db, person, today)
        profile = agent.model_context(week)['training_profile']
        assert profile['activity'] == 'auto'
        assert profile['primary_goal_text'] == 'Укрепить спину'
        assert profile['excluded_exercises'] == fields['excluded_exercises']
        allowed = {exercise['id'] for exercise in eligible(week['training_profile'])}
        assert 'db_rdl' not in allowed
        assert {'cable_row', 'easy_run'} <= allowed
    assert fields['excluded_exercises'] + '</textarea>' in coach.get(path).text


def test_athlete_intake_unlocks_first_plan_without_journal(signed_in, monkeypatch):
    coach, other_athlete, _, _ = signed_in
    card = coach.post('/athletes', data={'name': 'Новая Спортсменка'})
    assert card.status_code == 200 and 'Заполните анкету для первого плана' in card.text
    path = card.url.path
    invitation = coach.post(path + '/invite')
    code = re.search(r'id="invite-code" readonly value="([^"]+)"', invitation.text).group(1)
    generator = AsyncMock(return_value=agent.DetailedWeekPlan(
        needs_review=False, summary='Первые три занятия по анкете.', signals=[], questions=[],
        sessions=[DetailedSession(day_offset=day, title='Первая неделя', focus='Контроль корпуса.',
                                  reason='Спокойное знакомство с упражнениями.', exercises=exercises())
                  for day in (1, 3, 5)],
    ))
    monkeypatch.setattr(agent, 'request_draft', generator)
    missing = coach.post(path + '/analysis', data={'mode': 'plan'})
    assert 'заполните анкету спортсмена' in missing.text
    generator.assert_not_awaited()

    fields = dict(activity='auto', primary_goal='other', primary_goal_text='Укрепить мышцы корпуса',
                  goal_outcome='Через месяц уверенно выполнять знакомые упражнения.',
                  places=['', 'home'], level='beginner', limitations='Нет жалоб.',
                  age=29, height_cm=172, weight_kg='68,4', baseline='Ходьба по 25 минут.',
                  coach_method='Попытка сменить методику.', sessions_per_week=7, fatigue_limit=10)
    assert other_athlete.post(path + '/intake', data=fields).status_code == 404
    with BrowserClient(product.app, base_url="http://localhost") as athlete:
        page = athlete.post('/activate', data={
            'name': 'Новая Спортсменка', 'code': code, 'login': 'new-intake',
            'password': 'synthetic-intake-passphrase',
        })
        assert page.url.params['tab'] == 'intake'
        assert 'Сохранить анкету' in page.text and 'name="coach_method"' not in page.text
        assert athlete.post(path + '/intake', data={**fields, 'weight_kg': 'не число'}).status_code == 422
        assert athlete.post(path + '/intake', data=fields).status_code == 200
        saved = coach.get(path).text
        assert 'Возраст 29 · 172 см · 68,4 кг' in saved
        assert 'value="68.4"' in saved

        draft = coach.post(path + '/analysis', data={'mode': 'plan'})
        assert draft.status_code == 200 and 'Утвердить неделю' in draft.text
        week = generator.await_args.args[0]
        assert week['training_log'] == week['wellbeing_log'] == []
        assert week['coach_method'].startswith('Базовые условия.')
        assert week['sessions_per_week'] == 3 and week['coach_rules']['review_fatigue_at'] == 8
        assert week['training_profile']['weight_kg'] == 68.4
        assert 'Первая неделя' not in athlete.get(path + '?tab=plan').text
        analysis_id = re.search(r'/analyses/(\d+)/review', draft.text).group(1)
        assert athlete.post(path + f'/analyses/{analysis_id}/review', data={'review': 'approved'}).status_code == 403
        assert coach.post(path + f'/analyses/{analysis_id}/review', data={'review': 'approved'}).status_code == 200
        assert 'Первая неделя' in athlete.get(path + '?tab=plan').text


def test_body_measurements_are_available_to_coach_and_used_in_model_context(signed_in):
    coach, athlete, path, today = signed_in
    fields = dict(activity='auto', primary_goal='other', primary_goal_text='Укрепить мышцы корпуса',
                  places=['', 'home'], level='beginner', limitations='Нет жалоб.',
                  sex='female', age=25, height_cm=170, weight_kg=64, chest_cm=88, waist_cm='72,5', hips_cm=97, upper_arm_cm=28,
                  thigh_cm=53, calf_cm=35)
    assert athlete.post(path + '/intake', data={**fields, 'waist_cm': '-5'}).status_code == 422
    response = athlete.post(path + '/intake', data=fields)
    assert response.status_code == 200
    for page in (response, coach.get(path)):
        assert 'value="female" selected' in page.text
        assert 'name="waist_cm"' in page.text and 'value="72.5"' in page.text

    athlete_id = int(path.rsplit('/', 1)[1])
    with store.connection() as db:
        row = db.execute('SELECT * FROM athletes WHERE id = %s', (athlete_id,)).fetchone()
        profile = row['training_profile']
    assert profile['waist_cm'] == 72.5 and profile['calf_cm'] == 35
    context = agent.model_context({'athlete_id': 'internal-id', 'training_profile': profile, 'analysis_date': today.isoformat()})
    assert context['training_profile']['age'] == 25
    assert context['training_profile']['sex'] == 'female'
    assert context['training_profile']['waist_cm'] == 72.5 and context['training_profile']['calf_cm'] == 35
    assert context['training_profile']['height_cm'] == 170 and context['training_profile']['weight_kg'] == 64
    assert 'athlete_id' not in context

    saved = coach.post(path + '/profile', data={
        **fields, 'name': 'Тестовый спортсмен', 'sex': '', 'waist_cm': '', 'upper_arm_cm': 29,
    })
    assert saved.status_code == 200
    intake = athlete.get(path + '?tab=intake').text
    assert 'value="female" selected' not in intake and 'value="72.5"' not in intake
    assert re.search(r'name="upper_arm_cm"[^>]+value="29\.0"', intake)


def test_single_workout_can_be_sent_without_replacing_existing_plan(signed_in, monkeypatch):
    coach, athlete, path, today = signed_in
    complete_profile(coach, path)
    generator = AsyncMock(return_value=agent.DetailedWeekPlan(
        needs_review=False, summary='Черновик занятия.', signals=[], questions=[],
        sessions=[DetailedSession(day_offset=3, title='Тренировка с нуля', focus='Контроль корпуса.',
                                  reason='Спокойное знакомство с упражнениями.', exercises=exercises())],
    ))
    monkeypatch.setattr(agent, 'request_draft', generator)
    assert 'name="workout_date" type="date"' in coach.get(path + '?tab=plan').text
    chosen = today + timedelta(days=14)
    requested = {'mode': 'single', 'workout_date': str(chosen), 'requested_minutes': 65}
    draft = coach.post(path + '/analysis', data=requested)
    assert draft.status_code == 200 and 'Отправить тренировку' in draft.text
    week = generator.await_args.args[0]
    assert week['session_minutes'] == week['hard_limits']['max_session_minutes'] == 65
    assert week['sessions_per_week'] == 1 and not week['adjacent_sessions']
    assert agent.model_context(week)['planning_calendar'] == [{
        'day_offset': 1, 'date': str(chosen), 'weekday': agent.WEEKDAY_NAMES[chosen.weekday()],
    }]
    assert 'Тренировка с нуля' not in athlete.get(path + '?tab=plan').text
    cached = coach.post(path + '/analysis', data=requested)
    assert 'Открыт готовый черновик' in cached.text
    chosen += timedelta(days=4)
    draft = coach.post(path + '/analysis', data={'mode': 'single', 'workout_date': str(chosen)})
    assert 'Открыт готовый черновик' not in draft.text
    analysis_id = re.search(r'/analyses/(\d+)/review', draft.text).group(1)
    session = draft.context['analyses'][0]['payload']['draft_sessions'][0]
    assert session['date'] == str(chosen)
    edit_path = path + f'/analyses/{analysis_id}/sessions'
    assert 'Своё упражнение' in draft.text
    edited_exercises = [entry.model_dump() for entry in exercises()]
    edited_exercises[1].update(exercise_id='custom', custom_exercise={
        'name': 'Ягодичный мост с паузой', 'technique': 'Сделайте короткую паузу в верхней точке.',
        'mode': 'reps', 'activity': 'fitness', 'equipment': [], 'targets': [], 'movement_tags': [],
        'movement_pattern': 'other', 'unilateral': False,
    })
    new_day = str(chosen + timedelta(days=3))
    data = dict(day=new_day, session_date=session['date'], title='Правка тренера',
                minutes=session['minutes'], prescription_focus='Укрепление корпуса',
                prescription_json=json.dumps(edited_exercises))
    assert athlete.post(edit_path, data=data).status_code == 403
    edited = coach.post(edit_path, data=data)
    assert edited.status_code == 200
    payload = edited.context['analyses'][0]['payload']
    assert payload['original_sessions'][0]['title'] == 'Тренировка с нуля'
    assert payload['draft_edits'][0]['after']['title'] == 'Правка тренера'
    assert payload['draft_sessions'][0]['date'] == new_day
    custom = payload['draft_sessions'][0]['prescription']['exercises'][1]
    assert custom['name'] == 'Ягодичный мост с паузой'
    assert 'value="Ягодичный мост с паузой"' in coach.get(path + '?tab=plan').text
    assert 'Правка тренера' not in athlete.get(path + '?tab=plan').text
    assert coach.post(path + f'/analyses/{analysis_id}/review', data={'review': 'approved'}).status_code == 200
    plan = athlete.get(path + '?tab=plan').text
    assert 'Ягодичный мост с паузой' in plan and 'Интервалы' in plan
    with store.connection() as db:
        workout = db.execute("SELECT id, date FROM workouts WHERE title = 'Правка тренера'").fetchone()
    assert workout['date'] == new_day
    monkeypatch.setattr(store, 'today', lambda: date.fromisoformat(new_day))
    logged = athlete.post(path + '/journal', data={
        'day': new_day, 'workout_id': workout['id'], 'status': 'Выполнено', 'rpe': 4,
        'exercise_results': json.dumps([{'exercise_id': custom['exercise_id'], 'completed_sets': 3, 'repetitions': 10}]),
    })
    assert logged.status_code == 200
    assert 'Ягодичный мост с паузой' in coach.get(path + '/journal.csv').content.decode('utf-8-sig')
    assert coach.get(path).context['exercise_progress'][0]['name'] == 'Ягодичный мост с паузой'


def test_measurements_are_recorded_in_journal_and_used_with_coach_review(signed_in, monkeypatch):
    coach, athlete, path, today = signed_in
    complete_profile(coach, path)
    previous = today - timedelta(days=14)
    assert 'Сохранить замеры' in athlete.get(path + '?tab=journal').text
    assert coach.post(path + '/measurements', data={'day': str(today), 'weight_kg': 66}).status_code == 403
    assert athlete.post(path + '/measurements', data={'day': str(previous), 'weight_kg': '64,5', 'waist_cm': 75}).status_code == 200
    assert athlete.post(path + '/measurements', data={'day': str(today), 'weight_kg': '64,5', 'waist_cm': 73}).status_code == 200
    assert athlete.post(path + '/measurements', data={'day': str(today), 'chest_cm': 90}).status_code == 200
    assert 'История замеров' in coach.get(path + '?tab=journal').text
    generator = AsyncMock(return_value=agent.DetailedAssessment(
        needs_review=False, summary='Вес стабилен между двумя измерениями, талия уменьшилась.',
        questions=[], signals=[agent.Observation(observation='Талия уменьшилась на 2 см.', dates=[previous, today])],
        adjustments=[agent.DetailedAdjustment(session_id=1, title='Контроль корпуса', focus='Контроль таза.',
                                             reason='Умеренный объём на следующем занятии.', exercises=exercises())],
    ))
    monkeypatch.setattr(agent, 'request_draft', generator)
    page = coach.post(path + '/analysis')
    assert page.status_code == 200 and 'Утвердить замену' in page.text
    week = generator.await_args.args[0]
    assert week['training_profile']['waist_cm'] == 73 and week['training_profile']['chest_cm'] == 90
    assert week['measurement_history']['weight_kg'] == [
        {'date': str(previous), 'value': 64.5}, {'date': str(today), 'value': 64.5},
    ]
    finding = page.context['analyses'][0]['payload']['measurement_findings']
    waist = next(item for item in finding if item['metric'] == 'waist_cm')
    assert waist['evidence'] == [{'date': str(previous), 'value': 75}, {'date': str(today), 'value': 73}]
    assert 'Замеры из журнала' in page.text and f'<time datetime="{previous}">' in page.text
    assert 'Контроль корпуса' not in athlete.get(path + '?tab=plan').text
    analysis_id = page.context['analyses'][0]['id']
    assert athlete.post(path + '/measurements', data={'day': str(today), 'waist_cm': 72}).status_code == 200
    assert coach.post(path + f'/analyses/{analysis_id}/review', data={'review': 'approved'}).status_code == 409


def test_single_workout_date_checks_future_schedule_and_approval(signed_in, monkeypatch):
    coach, _, path, today = signed_in
    complete_profile(coach, path)
    selected = today + timedelta(days=14)
    generator = AsyncMock(side_effect=agent.ModelUnavailable('Сервис недоступен.'))
    monkeypatch.setattr(agent, 'request_draft', generator)
    assert coach.post(path + '/analysis', data={'mode': 'single', 'workout_date': str(today - timedelta(days=1))}).status_code == 422
    assert coach.post(path + '/workouts', data={'day': str(selected), 'title': 'Занятая дата', 'minutes': 25}).status_code == 200
    blocked = coach.post(path + '/analysis', data={'mode': 'single', 'workout_date': str(selected)})
    assert 'На выбранную дату уже назначена тренировка' in blocked.text
    blocked = coach.post(path + '/analysis', data={'mode': 'single', 'workout_date': str(selected + timedelta(days=1))})
    assert 'не хватает отдыха' in blocked.text
    generator.assert_not_awaited()

    chosen = str(selected + timedelta(days=2))
    draft = coach.post(path + '/analysis', data={'mode': 'single', 'workout_date': chosen})
    row = draft.context['analyses'][0]
    assert row['payload']['draft_sessions'], row['payload']
    assert row['payload']['draft_sessions'][0]['date'] == chosen
    assert row['payload']['source'] == 'catalogue'
    assert coach.post(path + '/workouts', data={'day': chosen, 'title': 'Новое занятие', 'minutes': 25}).status_code == 200
    assert coach.post(path + f"/analyses/{row['id']}/review", data={
        'review': 'approved', 'confirm_method': 'true',
    }).status_code == 409


def test_plan_and_journal_analysis_are_independent(signed_in, monkeypatch):
    coach, athlete, path, today = signed_in
    complete_profile(coach, path)
    coach.post(path + '/workouts/1/delete')
    with store.connection() as db:
        db.execute("DELETE FROM workout_logs WHERE athlete_id = 1")
    async def draft(week, mode, **kwargs):
        if mode == 'plan':
            return agent.DetailedWeekPlan(
                needs_review=False, summary='Черновик отдельного занятия.', signals=[], questions=[],
                sessions=[DetailedSession(day_offset=1, title='Контроль корпуса', focus='Контроль таза.',
                                          reason='Первое занятие по анкете.', exercises=exercises())],
            )
        assert not week['current_plan'] and not week['training_log'] and week['wellbeing_log']
        return agent.DetailedAssessment(
            needs_review=False, summary='Есть одна отметка сна и усталости.', questions=[], adjustments=[],
            signals=[agent.Observation(observation='Качество сна оценено на 6 из 10.', dates=[today])],
        )
    monkeypatch.setattr(agent, 'request_draft', draft)

    plan_page = coach.get(path + '?tab=plan')
    assert 'Составить план с ИИ' in plan_page.text and 'Составить одну тренировку' in plan_page.text
    assert 'Запустить анализ' not in plan_page.text
    plan_draft = coach.post(path + '/analysis', data={'mode': 'single', 'workout_date': str(today + timedelta(days=14))})
    assert 'tab=plan' in str(plan_draft.url) and 'Отправить тренировку' in plan_draft.text
    plan_id = plan_draft.context['analyses'][0]['id']

    analysis_page = coach.get(path + '?tab=analysis')
    assert 'Запустить анализ' in analysis_page.text
    assert 'Составить план с ИИ' not in analysis_page.text and 'Отправить тренировку' not in analysis_page.text
    analysis = coach.post(path + '/analysis', data={'mode': 'analysis'})
    assert 'tab=analysis' in str(analysis.url) and 'Качество сна оценено на 6 из 10.' in analysis.text
    assert 'Отметить просмотренным' in analysis.text and 'Отправить тренировку' not in analysis.text
    assert 'Качество сна оценено на 6 из 10.' not in coach.get(path + '?tab=plan').text
    assert 'Контроль корпуса' not in athlete.get(path + '?tab=plan').text
    decision = coach.post(path + f'/analyses/{plan_id}/review', data={'review': 'approved'})
    assert decision.status_code == 200 and 'tab=plan' in str(decision.url)
    assert 'Контроль корпуса' in athlete.get(path + '?tab=plan').text


def test_intake_history_records_athlete_changes_and_stays_private(signed_in):
    coach, athlete, path, _ = signed_in
    fields = dict(activity='auto', primary_goal='other', primary_goal_text='Укрепить мышцы корпуса',
                  places=['', 'home'], level='beginner', limitations='Нет жалоб.',
                  equipment_description='Гантели 4 кг', weight_kg='68,4')
    assert athlete.post(path + '/intake', data=fields).status_code == 200
    assert 'История анкеты' in coach.get(path).text
    assert 'Анкета изменена' in coach.get('/').text
    assert 'История анкеты' not in athlete.get(path).text
    with store.connection() as db:
        history = db.execute('SELECT changed_by, current FROM athlete_intake_versions').fetchone()
        assert history['changed_by'] == 'athlete'
        assert history['current']['training_profile']['weight_kg'] == 68.4
