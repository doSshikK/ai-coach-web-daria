from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from app.core import coach_agent as agent
from app.core.coach_agent import review_method
from app.core.reserve_plan import reserve_sessions
from app.core.training_profile import TrainingProfile
from app.core.training_program import (
    CustomExercise, ExerciseSet, ProgramContent, duration_target, extend_existing_strength, fit_program, materialize,
    validate_saved_prescription, verify_goal_coverage,
)


def entry(key, phase, sets=1, reps=None, seconds=None, meters=None, rest=0, effort=3):
    return ExerciseSet(exercise_id=key,phase=phase,sets=sets,repetitions=reps,work_seconds=seconds,
                       distance_m=meters,rest_seconds=rest,effort=effort)


@pytest.fixture
def detailed_week():
    return dict(athlete_id='fictional',analysis_date='2026-12-17',sport='Фитнес',goal='Развить ягодичные мышцы',
                training_profile=TrainingProfile(primary_goal='glutes',level='beginner',place='home',limitations='Нет со слов спортсмена.').model_dump(),
                training_context='',coach_method='Умеренное усилие, разминка и завершение, без максимальных попыток.',
                sessions_per_week=2,session_minutes=30,hard_limits={'max_session_minutes':30,'min_rest_days':1},
                training_log=[dict(date='2026-12-15',title='ОФП',status='Выполнено',rpe=4,notes='',exercise_results=[])],
                wellbeing_log=[dict(date='2026-12-17',fatigue=3,sleep_quality=8,pain='')],
                current_plan=[],adjacent_sessions=[],coach_rules={'review_fatigue_at':8,'review_sleep_at':4})


@pytest.fixture
def concrete():
    return ProgramContent(title='Освоение ягодичного моста',focus='Управляемое разгибание таза без отягощения.',
                          reason='Начальный уровень и цель — ягодичные мышцы.',exercises=[
        entry('march','warmup',seconds=180),entry('glute_bridge','main',sets=3,reps=10,rest=60,effort=5),
        entry('relax','cooldown',seconds=120)])


def test_time_is_computed_from_repetitions_rest_and_transitions(detailed_week,concrete):
    result=materialize(concrete,detailed_week)
    # 3 min warmup + 90 sec work + two 60-sec rests + 2 min finish + two 45-sec transitions.
    assert result['prescription']['estimated_seconds']==600
    assert result['minutes']==10
    assert result['prescription']['exercises'][1]['volume']=='3 × 10 повт.'
    assert 'отдых 60 сек' in result['instructions']
    assert 'знакомые упражнения' not in result['instructions']
    assert not result['prescription']['exercises'][1]['progression']['ready']


def test_health_draft_repairs_short_preparation_without_changing_strength_work(detailed_week, concrete):
    detailed_week['health_review'] = {'hold': False, 'exercise_ids': ['march', 'glute_bridge', 'relax'],
                                      'max_effort': 5, 'max_sets': 3}
    concrete.exercises[0].work_seconds = 60
    concrete.exercises[2].work_seconds = 30
    result = fit_program(concrete, detailed_week)
    prescription = result['prescription']
    assert prescription['phase_minutes']['warmup'] == 3 and prescription['phase_minutes']['cooldown'] == 2
    assert len(prescription['time_adjustments']) == 2
    assert prescription['exercises'][1]['volume'] == '3 × 10 повт.'
    assert not prescription['exercises'][1]['progression']['ready']
    assert 'тренер' in prescription['exercises'][1]['progression']['next_step']
    assert result['minutes'] <= detailed_week['session_minutes']


def test_reserve_scales_full_body_plan_toward_ninety_minutes(detailed_week):
    detailed_week['training_profile'] = TrainingProfile(primary_goal='muscle_gain', level='intermediate',
        place='gym', limitations='Нет', equipment_description='Стандартный зал').model_dump()
    detailed_week['session_minutes'] = 90
    detailed_week['hard_limits']['max_session_minutes'] = 90
    target = duration_target(detailed_week)
    assert target == {'minutes': 90, 'near_target_minutes': 80}
    session = reserve_sessions(detailed_week, (1,))[0]
    workout = fit_program(session, detailed_week, fill_duration=True)
    assert target['near_target_minutes'] <= workout['minutes'] <= target['minutes']
    warmup = [row for row in workout['prescription']['exercises'] if row['phase'] == 'warmup']
    assert len(warmup) == 1 and warmup[0]['estimated_seconds'] <= 300
    detailed_week['hard_limits']['max_session_minutes'] = 35
    assert duration_target(detailed_week) == {'minutes': 35, 'near_target_minutes': 25}
    short = materialize(reserve_sessions(detailed_week, (1,))[0], detailed_week)
    assert short['minutes'] <= 35


def test_long_beginner_gym_plan_keeps_strength_volume_under_limit(detailed_week):
    detailed_week['training_profile'] = TrainingProfile(primary_goal='glutes', level='beginner',
        place='gym', limitations='Нет', equipment_description='Стандартный зал').model_dump()
    detailed_week['session_minutes'] = 90
    detailed_week['hard_limits']['max_session_minutes'] = 90
    for session in reserve_sessions(detailed_week, (1, 3, 5)):
        workout = fit_program(session, detailed_week, fill_duration=True)
        assert 80 <= workout['minutes'] <= 90
        strength = [row for row in workout['prescription']['exercises'] if row['phase'] == 'main' and row['repetitions']]
        assert sum(row['sets'] for row in strength) <= 18


@pytest.mark.asyncio
async def test_seventy_minute_strength_week_fits_without_cardio_equipment(detailed_week, monkeypatch):
    detailed_week['training_profile'] = TrainingProfile(
        activity='auto', primary_goal='other', primary_goal_text='Набрать мышцы, жать лёжа и подтягиваться.',
        level='beginner', place='gym', limitations='Нет',
        equipment_description='Только гантели, штанга, скамья, блок, турник и лента.',
    ).model_dump()
    detailed_week.update(sessions_per_week=3, session_minutes=70)
    detailed_week['hard_limits']['max_session_minutes'] = 70
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(side_effect=agent.ModelUnavailable('Нет ответа')))

    result = await agent.build_report(detailed_week, 'plan')

    assert result['status'] == 'draft_ready' and result['source'] == 'catalogue'
    assert len(result['draft_sessions']) == 3
    for session in result['draft_sessions']:
        assert 60 <= session['minutes'] <= 70
        prescription = session['prescription']
        rows = prescription['exercises']
        assert 59 * 60 < prescription['estimated_seconds'] <= 70 * 60
        assert sum(row['phase'] == 'warmup' for row in rows) == 1
        assert sum(row['sets'] for row in rows if row['phase'] == 'main' and row['repetitions']) <= 18
        assert any(row['phase'] == 'main' and row['repetitions'] == 12 for row in rows)
        assert not {row['exercise_id'] for row in rows} & {'easy_pedal', 'treadmill_run', 'treadmill_easy'}


def test_fitting_existing_exercises_counts_real_work_and_respects_strength_budget():
    bridge = entry('glute_bridge', 'main', sets=2, reps=10, rest=60, effort=4)
    push = entry('wall_pushup', 'main', sets=3, reps=8, rest=60, effort=4)
    plank = entry('side_plank', 'main', sets=2, seconds=30, rest=30, effort=3)

    seconds, _ = extend_existing_strength([bridge, push, plank], {}, shortage=180, budget=180, spare_sets=1)

    assert (bridge.sets, bridge.repetitions) == (3, 10)
    assert (push.sets, push.repetitions) == (3, 10)
    assert (plank.sets, plank.work_seconds) == (2, 45)
    assert seconds == 90 + 18 + 60


def test_reserve_keeps_an_anchor_and_varies_accessories(detailed_week):
    a, b = reserve_sessions(detailed_week, (1, 3))
    main = [[entry.exercise_id for entry in session.exercises if entry.phase == 'main'] for session in (a, b)]
    assert main[0][0] == main[1][0] == 'glute_bridge'
    assert main[0][1:] != main[1][1:]


@pytest.mark.asyncio
@pytest.mark.parametrize(('direction', 'requested', 'prefix', 'ending'), [
    ('Пилатес на коврике', 30, 'pilates_', {'pilates_release', 'pilates_side_release'}),
    ('Хатха-йога', 25, 'yoga_', {'yoga_savasana', 'yoga_rest'}),
])
async def test_reserve_uses_the_trainer_practice_and_tailors_phases(detailed_week, monkeypatch, direction, requested, prefix, ending):
    profile = TrainingProfile(activity='other', activity_description=direction, primary_goal='flexibility',
                              level='beginner', place='home', limitations='Нет', equipment_description='Коврик')
    detailed_week['training_profile'] = profile.model_dump()
    detailed_week['session_minutes'] = requested
    detailed_week['hard_limits']['max_session_minutes'] = requested
    detailed_week['coach_method'] = (
        'Усилие до 4 из 10. Для пилатеса — плечевой мост в пилатесе, ракушка, касания носком пола, '
        'скольжение пяткой и круги ногой. Для йоги — поза горы, сфинкс, дерево, воин II, поза ребёнка и шавасана.'
    )
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(side_effect=agent.ModelUnavailable('Нет ответа')))
    result = await agent.build_report(detailed_week, 'plan')
    assert result['status'] == 'draft_ready' and result['method_check']['source'] == 'practice'
    assert len(result['draft_sessions']) == 2
    for session in result['draft_sessions']:
        assert requested - 10 <= session['minutes'] <= requested
        rows = session['prescription']['exercises']
        assert all(row['exercise_id'].startswith(prefix) and row['effort'] <= 4 for row in rows)
        assert sum(row['phase'] == 'warmup' for row in rows) == 1
        assert rows[-1]['exercise_id'] in ending
    assert {s['prescription']['exercises'][-1]['exercise_id'] for s in result['draft_sessions']} == ending


@pytest.mark.asyncio
async def test_unavailable_model_keeps_an_arbitrary_sport_out_of_general_reserve(detailed_week, monkeypatch):
    detailed_week['training_profile'].update(activity='other', activity_description='Бадминтон')
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(side_effect=agent.ModelUnavailable('Нет ответа')))
    result = await agent.build_report(detailed_week, 'plan')
    assert result['status'] == 'review_required'
    assert not result['draft_sessions']


def test_custom_sport_uses_declared_equipment_and_preserves_its_preparation(detailed_week, concrete):
    profile = TrainingProfile(activity='other', activity_description='Бадминтон', primary_goal='other',
        primary_goal_text='Отработать работу ног на корте', level='intermediate', place='home',
        limitations='Нет', equipment_description='Ракетка, волан, свободная площадка и отметка на полу').model_dump()
    detailed_week['training_profile'] = profile
    concrete.exercises = [
        ExerciseSet(exercise_id='custom', phase=phase, sets=1, repetitions=None, work_seconds=seconds,
                    distance_m=None, rest_seconds=0, effort=3,
                    custom_exercise=CustomExercise(name=name, technique='Работайте в ровном ритме.',
                        mode='time', equipment=equipment, activity='other', targets=['other'],
                        movement_tags=[], movement_pattern='other', unilateral=False))
        for phase, name, seconds, equipment in (
            ('warmup', 'Приставные шаги в стойке бадминтона', 180, []),
            ('main', 'Имитация замаха ракеткой с выходом в базу', 420, ['ракетка', 'отметка на полу']),
            ('cooldown', 'Расслабление предплечий после работы ракеткой', 55, []),
        )
    ]
    expected_names = [
        row.custom_exercise.name for row in concrete.exercises
    ]
    concrete.exercises.insert(0, entry('march', 'warmup', seconds=180))
    result = fit_program(concrete, detailed_week, fill_duration=True)
    assert [row['name'] for row in result['prescription']['exercises']] == expected_names
    assert result['prescription']['exercises'][-1]['work_seconds'] == 75
    concrete.exercises[2].custom_exercise.equipment = ['сетка']
    with pytest.raises(ValueError, match='оборудованию'):
        fit_program(concrete, detailed_week, fill_duration=True)


@pytest.mark.asyncio
async def test_custom_sport_uses_a_compact_model_response(detailed_week, monkeypatch):
    detailed_week['training_profile'].update(activity='other', activity_description='Бадминтон')
    moves = [
        agent.SportExercise(name=name, phase=phase, technique='Работайте в ровном ритме.',
            unit='seconds', amount=amount, sets=1, rest_seconds=0, effort=2,
            each_side=False, equipment=equipment)
        for phase, name, amount, equipment in (
            ('warmup', 'Приставные шаги в стойке', 180, []),
            ('main', 'Короткая подача ракеткой', 300, ['ракетка', 'волан']),
            ('cooldown', 'Расслабление предплечий', 120, []),
        )
    ]
    mocked = AsyncMock(return_value=agent.SportDraft(
        needs_review=False, summary='Бадминтон', questions=[],
        sessions=[agent.SportSession(day_offset=1, title='Бадминтон', focus='Короткая подача',
                                    reason='Указание спортсмена.', exercises=moves)],
    ))
    monkeypatch.setattr(agent, 'request_json', mocked)
    draft = await agent.request_draft(detailed_week, 'plan')
    assert mocked.await_args.args[0] is agent.SportDraft
    assert draft.sessions[0].exercises[1].custom_exercise.equipment == ['ракетка', 'волан']
    assert draft.sessions[0].exercises[1].work_seconds == 300


@pytest.mark.asyncio
@pytest.mark.parametrize('invalid_response', [True, False])
@pytest.mark.parametrize(('state', 'values', 'rpe'), [
    ('plateau', (75, 75, 75), (4, 4)),
    ('rapid', (75, 79, 79), (4, 7)),
])
async def test_measurement_review_keeps_dates_and_proposal(detailed_week, concrete, monkeypatch, state, values, rpe, invalid_response):
    workout = materialize(concrete, detailed_week)
    detailed_week['current_plan'] = [{**workout, 'session_id': 3, 'date': '2026-12-19'}]
    days = ('2026-11-19', '2026-12-10', '2026-12-17') if state == 'plateau' else ('2026-12-11', '2026-12-15', '2026-12-17')
    detailed_week['measurement_history'] = {'waist_cm': [
        {'date': day, 'value': value} for day, value in zip(days, values)
    ]}
    detailed_week['training_log'] = [
        {'date': day, 'rpe': effort, 'status': 'Выполнено', 'notes': ''}
        for day, effort in zip(('2026-12-12', '2026-12-16'), rpe)
    ]
    if invalid_response:
        model = AsyncMock(side_effect=agent.StructuredResponseError('Неверный формат'))
    else:
        model = AsyncMock(return_value=agent.DetailedAssessment(
            needs_review=True, summary='Замеры требуют внимания.',
            questions=['Нужно ли сверить замеры?'], signals=[], adjustments=[],
        ))
    monkeypatch.setattr(agent, 'request_draft', model)
    result = await agent.build_report(detailed_week, 'analysis')
    assert result['status'] == 'draft_ready' and result['method_check']['status'] == 'manual'
    assert result['measurement_findings'][0]['state'] == state
    expected_dates = [days[0], days[-1]] if state == 'plateau' else list(days)
    assert [row['date'] for row in result['measurement_findings'][0]['evidence']] == expected_dates
    update = result['draft_adjustments'][0]
    assert update['session_id'] == 3 and update['minutes'] <= workout['minutes']
    working = update['prescription']['exercises'][1]
    assert working['repetitions'] == 11 if state == 'plateau' else working['effort'] == 4


@pytest.mark.parametrize(('activity', 'place', 'main', 'phases'), [
    ('running', 'gym', 'treadmill_run', ('treadmill_easy', 'treadmill_easy')),
    ('running', 'outdoors', 'easy_run', ('running_march', 'ankle_reset')),
    ('cycling', 'gym', 'cycling', ('easy_pedal', 'easy_pedal')),
    ('fitness', 'home', 'glute_bridge', ('glute_bridge', 'glute_stretch')),
])
def test_generated_phases_follow_working_exercises(detailed_week, concrete, activity, place, main, phases):
    profile = detailed_week['training_profile']
    profile.update(activity=activity, place=place)
    if activity != 'fitness':
        concrete.exercises[1] = entry(main, 'main', seconds=900, effort=4)
    concrete.exercises[0].work_seconds = 540
    concrete.exercises.insert(1, entry('joint_warmup', 'warmup', seconds=180))
    prescription = fit_program(concrete, detailed_week)['prescription']
    assert (prescription['exercises'][0]['exercise_id'], prescription['exercises'][-1]['exercise_id']) == phases
    warmup = [row for row in prescription['exercises'] if row['phase'] == 'warmup']
    assert len(warmup) == 1 and warmup[0]['estimated_seconds'] == 180
    assert any(row['phase'] == 'main' and row['exercise_id'] == main for row in prescription['exercises'])
    assert prescription['estimated_seconds'] <= detailed_week['session_minutes'] * 60


@pytest.mark.asyncio
async def test_valid_generated_plan_survives_method_reviewer_outage(detailed_week, concrete, monkeypatch):
    detailed_week['sessions_per_week'] = 1
    detailed_week['session_minutes'] = 10
    draft = agent.DetailedWeekPlan(
        needs_review=False, summary='Черновик занятия', questions=[], signals=[],
        sessions=[agent.DetailedSession(day_offset=1, **concrete.model_dump())],
    )
    draft._provider_used = 'groq'
    monkeypatch.setattr(agent, 'request_draft', AsyncMock(return_value=draft))
    monkeypatch.setattr(agent, 'review_method', AsyncMock(side_effect=agent.ModelUnavailable('Сервис недоступен.')))
    report = await agent.build_report(detailed_week, 'plan')
    assert report['status'] == 'draft_ready' and report['source'] == 'groq'
    assert report['draft_sessions'][0]['title'] == concrete.title
    assert report['method_check']['status'] == 'manual'
    assert report['method_check']['source'] == 'unavailable'


def test_swim_distance_rest_and_known_pace_determine_time(detailed_week):
    detailed_week['training_profile']=TrainingProfile(primary_goal='endurance',activity='swimming',level='beginner',
        place='pool',limitations='Нет.',swim_pace_seconds_100m=150,swim_continuous_m=100).model_dump()
    program=ProgramContent(title='Кроль: ровные отрезки',focus='Удержать ритм на сериях по 50 м.',reason='Исходная непрерывная дистанция 100 м.',exercises=[
        entry('easy_swim','warmup',sets=2,meters=50,rest=30),entry('crawl','main',sets=6,meters=50,rest=30,effort=5),
        entry('easy_swim','cooldown',sets=2,meters=50,rest=30)])
    result=materialize(program,detailed_week)
    assert result['prescription']['estimated_seconds']==1050
    assert result['minutes']==18
    assert result['prescription']['exercises'][1]['volume']=='6 × 50 м'
    program.exercises[1].distance_m=150
    with pytest.raises(ValueError,match='непрерывный|Непрерывный'):
        materialize(program,detailed_week)


@pytest.mark.parametrize('bad', ['time','equipment','volume','unknown','rest'])
def test_incomplete_or_incompatible_prescription_is_rejected(detailed_week,concrete,bad):
    if bad=='time':detailed_week['session_minutes']=9
    elif bad=='equipment':concrete.exercises[1].exercise_id='hip_thrust'
    elif bad=='volume':concrete.exercises[1].work_seconds=60
    elif bad=='unknown':concrete.exercises[1].exercise_id='familiar_exercises'
    else:concrete.exercises[1].rest_seconds=0
    with pytest.raises(ValueError):materialize(concrete,detailed_week)


def test_side_work_and_side_rest_are_both_counted(detailed_week,concrete):
    concrete.exercises[1]=entry('bird_dog','main',sets=2,reps=6,rest=30)
    # 2 sets * 6 reps * 4 sec * 2 sides + three side/set rests + warm/cool/transitions.
    assert materialize(concrete,detailed_week)['prescription']['estimated_seconds']==576


def test_secondary_goals_must_be_present_in_actual_exercises(detailed_week,concrete):
    result=materialize(concrete,detailed_week)
    detailed_week['training_profile']['secondary_goals']=['back']
    with pytest.raises(ValueError,match='цели'):verify_goal_coverage(detailed_week,[result])


def test_progression_needs_comparable_exercise_reports_not_aggregate_effort(detailed_week,concrete):
    detailed_week['training_log']*=2
    assert not materialize(concrete,detailed_week)['prescription']['exercises'][1]['progression']['ready']
    detailed_week['training_log']=[dict(date=day,title='Мост',status='Выполнено',rpe=4,notes='',exercise_results=[
        dict(exercise_id='glute_bridge',completed_sets=3,repetitions=10)]) for day in ('2026-12-12','2026-12-15')]
    p=materialize(concrete,detailed_week)['prescription']['exercises'][1]['progression']
    assert p['ready'] and p['evidence_dates']==['2026-12-12','2026-12-15']
    assert '1 повтор' in p['next_step']


@pytest.mark.asyncio
async def test_profile_completeness_precedes_generation_and_pain_precedes_profile(detailed_week,monkeypatch):
    detailed_week['training_profile']={}
    model=AsyncMock();monkeypatch.setattr(agent,'request_draft',model)
    result=await agent.build_report(detailed_week,'plan')
    assert result['status']=='needs_input' and 'primary_goal' in result['missing_fields']
    detailed_week['wellbeing_log'][0]['pain']='Болит колено'
    assert (await agent.build_report(detailed_week,'plan'))['status']=='review_required'
    model.assert_not_awaited()


@pytest.mark.asyncio
async def test_impossible_rest_days_are_rejected_without_llm(detailed_week,monkeypatch):
    detailed_week['sessions_per_week']=7
    model=AsyncMock();monkeypatch.setattr(agent,'request_draft',model)
    result=await agent.build_report(detailed_week,'plan')
    assert result['status']=='needs_input' and '4 из 7 занятий' in result['questions'][0]
    model.assert_not_awaited()


def test_time_fit_reduces_sets_only_and_exposes_the_change(detailed_week,concrete):
    concrete.exercises[1].sets=4
    detailed_week['session_minutes']=10
    with pytest.raises(ValueError,match='Расчётное время'):materialize(concrete,detailed_week)
    value=fit_program(concrete,detailed_week)
    assert value['minutes']==10
    assert value['prescription']['exercises'][1]['sets']==3
    assert value['prescription']['time_adjustments']
    assert value['prescription']['exercises'][0]['estimated_seconds']==180
    assert concrete.exercises[1].sets==4


def test_long_stretch_hold_is_rejected(detailed_week,concrete):
    concrete.exercises[-1]=entry('glute_stretch','cooldown',seconds=120)
    with pytest.raises(ValueError,match='60 секунд'):materialize(concrete,detailed_week)


def test_swim_progression_cannot_exceed_known_continuous_distance(detailed_week):
    from app.core.training_program import progression
    detailed_week['training_profile'].update(swim_continuous_m=100,pool_length_m=25)
    detailed_week['training_log']=[dict(date=day,status='Выполнено',rpe=4,exercise_results=[
        dict(exercise_id='crawl',completed_sets=4,distance_m=100)]) for day in ('2026-12-12','2026-12-15')]
    result=progression(detailed_week,entry('crawl','main',sets=4,meters=100,rest=30))
    assert result['ready'] and 'Сохранить длину' in result['next_step']


def test_general_distance_metrics_support_any_reference_distance(detailed_week):
    profile=TrainingProfile(primary_goal='endurance',activity='swimming',level='beginner',place='pool',
        limitations='Нет.',pace_distance_m=200,pace_seconds=300,continuous_distance_m=100,distance_step_m=25)
    assert not profile.questions()
    detailed_week['training_profile']=profile.model_dump()
    program=ProgramContent(title='Ровные отрезки',focus='Удержать ритм.',reason='Исходные показатели.',exercises=[
        entry('easy_swim','warmup',sets=2,meters=50,rest=30),entry('crawl','main',sets=6,meters=50,rest=30),
        entry('easy_swim','cooldown',sets=2,meters=50,rest=30)])
    value=materialize(program,detailed_week)
    assert value['prescription']['estimated_seconds']==1050
    assert value['prescription']['phase_minutes']=={'warmup':3,'main':11,'cooldown':4}
    assert value['minutes']==18


def test_goal_driven_profile_can_use_pool_with_distance_metrics():
    from app.core.exercise_catalog import eligible

    profile = TrainingProfile(activity='auto', primary_goal='other',
                              primary_goal_text='Проплывать 400 м кролем',
                              level='beginner', places=['pool'], limitations='Нет.')
    assert 'crawl' not in {e['id'] for e in eligible(profile.model_dump())}
    profile.pace_distance_m = 100
    profile.pace_seconds = 160
    profile.continuous_distance_m = 100
    assert 'crawl' in {e['id'] for e in eligible(profile.model_dump())}


def test_free_equipment_is_retained_and_controls_available_exercises():
    from app.core.exercise_catalog import eligible
    p=TrainingProfile(primary_goal='other',primary_goal_text='Подготовиться к походу с рюкзаком.',place='home',
        equipment_description='Гиря 8 кг, коврик и TRX. Гантелей нет.',level='beginner',limitations='Нет.')
    allowed={e['id'] for e in eligible(p.model_dump())}
    assert {'kb_deadlift','suspension_row'}<=allowed
    assert 'hip_thrust' not in allowed and 'db_rdl' not in allowed
    assert p.equipment_description=='Гиря 8 кг, коврик и TRX. Гантелей нет.'
    assert not p.questions()
    roundtrip=TrainingProfile.model_validate(p.model_dump())
    assert roundtrip.equipment==p.equipment


def test_standard_gym_and_explicit_restrictions_use_different_equipment():
    from app.core.exercise_catalog import eligible
    gym=TrainingProfile(place='gym')
    assert 'hip_thrust' in {e['id'] for e in eligible(gym.model_dump())}
    limited=TrainingProfile(place='gym',equipment_description='Только коврик. Нет гантелей и тренажёров.')
    assert 'hip_thrust' not in {e['id'] for e in eligible(limited.model_dump())}
    missing=TrainingProfile(place='gym',equipment_description='Гантелей нет.')
    available={e['id'] for e in eligible(missing.model_dump())}
    assert 'hip_thrust' not in available and 'cable_row' in available
    legacy=TrainingProfile(equipment=['dumbbells','bench'])
    assert TrainingProfile.model_validate(legacy.model_dump()).equipment==legacy.equipment


@pytest.mark.asyncio
async def test_custom_profile_fields_reach_generation_and_method_review(detailed_week,concrete,monkeypatch):
    import json
    detailed_week['training_profile']=TrainingProfile(primary_goal='other',primary_goal_text='Подготовка к походу.',
        additional_goals_text='Увереннее держать равновесие.',activity='other',activity_description='ОФП для походов',
        place='gym',level='beginner',limitations='Нет.',equipment_description='Гиря, резинки.',
        height_cm=170,weight_kg=64,preferences='Нравятся подъёмы на тумбу.',baseline='Десять подъёмов без веса.').model_dump()
    detailed_week['request_notes'] = 'На этой неделе больше равновесия.'
    detailed_week['coach_method'] = 'Использую подъём на тумбу для подготовки к походу.'
    concrete.exercises[1].exercise_id = 'custom'
    concrete.exercises[1].custom_exercise = CustomExercise(
        name='Подъём на тумбу', technique='Ставьте всю стопу на устойчивую опору.', mode='reps',
        equipment=['bench'], activity='fitness', targets=['legs', 'glutes'], movement_tags=['knee_flexion'],
        movement_pattern='legs', unilateral=True,
    )
    result = fit_program(concrete, detailed_week)
    detailed_week['previous_plan'] = [{**result, 'date': '2026-11-10'}]
    called=AsyncMock(side_effect=[
        agent.SportDraft(needs_review=False, summary='Подготовка', questions=[], sessions=[]),
        agent.MethodReview(verdict='passed', checks=['Цель'], issues=[], questions=[]),
    ])
    monkeypatch.setattr(agent,'request_json',called)
    await agent.request_draft(detailed_week,'plan')
    messages=called.await_args.args[1]
    context=json.loads(messages[1]['content'])
    assert context['goals']['other']=='Подготовка к походу.'
    assert context['training_profile']['additional_goals_text']=='Увереннее держать равновесие.'
    assert context['training_profile']['equipment_description']=='Гиря, резинки.'
    assert 'kettlebell' in context['training_profile']['equipment']
    assert 'dumbbells' in context['training_profile']['equipment']
    assert context['training_profile']['height_cm'] == 170 and context['training_profile']['weight_kg'] == 64
    assert context['training_profile']['preferences'] == 'Нравятся подъёмы на тумбу.'
    assert context['training_profile']['baseline'] == 'Десять подъёмов без веса.'
    assert context['request_notes'] == detailed_week['request_notes'] and context['coach_method'] == detailed_week['coach_method']
    assert context['previous_plan'][0]['exercises'][1]['custom_exercise']['name'] == 'Подъём на тумбу'
    assert 'чередуй акценты дней' in messages[0]['content']
    await review_method(detailed_week,dict(summary='Подготовка',signals=[],draft_sessions=[result],draft_adjustments=[]))
    review_context=json.loads(called.await_args.args[1][1]['content'])
    assert review_context['training_profile']['primary_goal_text']=='Подготовка к походу.'
    assert any('Подъём на тумбу' in row for row in review_context['exercise_definitions']['rows'])
    prescription = result['prescription']
    rebuilt = validate_saved_prescription({**prescription, 'title': concrete.title, 'reason': concrete.reason}, detailed_week)
    assert rebuilt['prescription'] == {key: value for key, value in prescription.items() if key != 'time_adjustments'}
    assert agent.session_place(detailed_week['training_profile'], prescription, '') == 'gym'
    with pytest.raises(ValueError, match='оборудованию'):
        fit_program(concrete, {**detailed_week, 'training_profile': {**detailed_week['training_profile'], 'place': 'home'}})
    with pytest.raises(ValueError, match='исключённым'):
        fit_program(concrete, {**detailed_week, 'training_profile': {**detailed_week['training_profile'],
                    'excluded_exercises': 'Подъём на тумбу'}})


@pytest.mark.asyncio
async def test_profile_complaint_and_impossible_explicit_schedule_return_explanations(detailed_week, monkeypatch):
    draft = AsyncMock()
    monkeypatch.setattr(agent, 'request_draft', draft)
    detailed_week.update(
        current_plan=[], analysis_date='2026-12-18', sessions_per_week=3,
        coach_method='Первый цикл.\nДоступные дни: понедельник, среда пятница',
        hard_limits={'min_rest_days': 2},
    )
    detailed_week['training_profile']['limitations'] = 'Болит левое колено'
    complaint = await agent.build_report(detailed_week, 'plan')
    assert complaint['status'] == 'review_required'
    assert complaint['health_review']['regions'] == ['ноги и таз']
    assert len(complaint['plan_outline']) == 3
    assert sum(bool(slot['date']) for slot in complaint['plan_outline']) == 2
    assert not complaint['draft_sessions']
    assert any('2 из 3 занятий' in question for question in complaint['questions'])

    detailed_week['training_profile']['limitations'] = 'Боли нет, травм не было'
    conflict = await agent.build_report(detailed_week, 'plan')
    assert conflict['status'] == 'needs_input' and conflict['missing_fields'] == ['schedule']
    assert 'Пн, Ср, Пт' in conflict['questions'][0]
    draft.assert_not_awaited()

    detailed_week['hard_limits']['min_rest_days'] = 1
    allowed_days = agent.available_weekdays(detailed_week)
    assert agent.available_plan_offsets(detailed_week, allowed_days, 3) == [(3, 5, 7)]


def test_generated_stretch_is_shortened_before_review(detailed_week, concrete):
    concrete.exercises[-1] = entry('glute_stretch', 'cooldown', seconds=120)
    value = fit_program(concrete, detailed_week)
    stretch = next(row for row in value['prescription']['exercises'] if row['exercise_id'] == 'glute_stretch')
    assert stretch['work_seconds'] == 60
    assert value['prescription']['phase_minutes']['cooldown'] >= 2
    assert value['prescription']['time_adjustments']
    assert concrete.exercises[-1].work_seconds == 120


def test_inventory_is_allocated_to_the_right_training_place():
    from app.core.exercise_catalog import available_equipment, equipment_by_place, equipment_from_text, weekly_places

    profile = TrainingProfile(
        places=['gym', 'home'],
        equipment_description='Дома — коврик, резинки, гантели 4 кг. В зале — стандартные тренажёры, блочная рама.',
    ).model_dump()
    inventory = equipment_by_place(profile)
    assert inventory['home'] == {'bands', 'dumbbells'}
    assert {'dumbbells', 'bench', 'cables', 'machines'} <= inventory['gym']
    assert 'bands' not in inventory['gym']
    assert equipment_from_text('Блочная рама') == ['cables']
    assert 'cables' in available_equipment(profile)
    assert weekly_places(profile, '') == ['gym', 'home']
    assert weekly_places(profile, 'Тренировки дома.') == ['home']
    assert weekly_places(profile, 'Тренировки в бассейне') == []


def test_one_workout_cannot_combine_equipment_from_two_places():
    profile = TrainingProfile(
        places=['gym', 'home'],
        equipment_description='Дома — резинки, в зале — стандартные тренажёры.',
    ).model_dump()
    workout = {'focus': 'Силовая подготовка', 'exercises': [
        {'exercise_id': 'band_row'}, {'exercise_id': 'hip_thrust'},
    ]}
    with pytest.raises(agent.DraftConstraintError, match='одно место'):
        agent.session_place(profile, workout, '')
    workout['exercises'] = [{'exercise_id': 'hip_thrust'}, {'exercise_id': 'forearm_plank'}]
    assert agent.session_place(profile, workout, '') == 'gym'
    with pytest.raises(agent.DraftConstraintError, match='одно место'):
        agent.session_place(profile, workout, 'занятия дома')
