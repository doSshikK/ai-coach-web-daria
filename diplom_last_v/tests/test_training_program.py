from copy import deepcopy
from unittest.mock import AsyncMock

import pytest

from app.core import coach_agent as agent
from app.core.training_profile import TrainingProfile
from app.core.training_program import ExerciseSet, ProgramContent, materialize, fit_program, verify_goal_coverage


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
    assert result['status']=='needs_input' and '4 занятий' in result['questions'][0]
    model.assert_not_awaited()


def test_time_fit_reduces_sets_only_and_exposes_the_change(detailed_week,concrete):
    concrete.exercises[1].sets=4
    detailed_week['session_minutes']=10
    with pytest.raises(ValueError,match='Расчётное время'):materialize(concrete,detailed_week)
    value=fit_program(concrete,detailed_week)
    assert value['minutes']==10
    assert value['prescription']['exercises'][1]['sets']==3
    assert value['prescription']['time_adjustments']
    assert value['prescription']['exercises'][0]['work_seconds']==180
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
