"""Exercise-level prescriptions, deterministic time/volume checks and readable output."""
from collections import Counter
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated

from app.core.exercise_catalog import BY_ID, eligible

PHASES = {'warmup':'Разминка','main':'Основная часть','cooldown':'Завершение'}
STRETCH_HOLD_LIMIT_SECONDS = 60
MIN_PHASE_SECONDS = {'warmup': 180, 'cooldown': 120}
TIMED_PREPARATION = {'easy_walk', 'relax', 'march', 'shoulder_warmup'}
Short = Annotated[str, StringConstraints(strip_whitespace=True,min_length=1,max_length=160)]
Title = Annotated[str, StringConstraints(strip_whitespace=True,min_length=1,max_length=100)]


def session_time_limit(week: dict) -> int:
    available = week['session_minutes']
    return min(available, week.get('hard_limits', {}).get('max_session_minutes', available))


def duration_target(week: dict) -> dict:
    minutes = session_time_limit(week)
    return {'minutes': minutes, 'near_target_minutes': math.ceil(minutes * 0.85)}


class ExerciseSet(BaseModel):
    model_config = ConfigDict(extra='forbid')
    exercise_id: str
    phase: Literal['warmup','main','cooldown']
    sets: int = Field(ge=1,le=6)
    repetitions: int | None = Field(ge=1,le=30)
    work_seconds: int | None = Field(ge=10,le=3600)
    distance_m: int | None = Field(ge=25,le=10000)
    rest_seconds: int = Field(ge=0,le=300)
    effort: int = Field(ge=1,le=7)


class ProgramContent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: Title
    focus: Short
    exercises: list[ExerciseSet] = Field(min_length=3,max_length=12)
    reason: Short


class DetailedSession(ProgramContent):
    day_offset: int = Field(ge=1,le=7)


class DetailedAdjustment(ProgramContent):
    session_id: int = Field(ge=1)


class ExerciseResult(BaseModel):
    model_config = ConfigDict(extra='forbid')
    exercise_id: str
    completed_sets: int = Field(ge=0,le=12)
    repetitions: int | None = Field(default=None,ge=0,le=100)
    weight_kg: float | None = Field(default=None,ge=0,le=500)
    distance_m: int | None = Field(default=None,ge=0,le=50000)
    work_seconds: int | None = Field(default=None,ge=0,le=14400)


def seconds_for(entry: ExerciseSet, profile: dict) -> int:
    spec = BY_ID.get(entry.exercise_id)
    if spec is None:
        raise ValueError('Упражнение отсутствует в каталоге.')
    mode = spec['mode']
    fields = {'reps':entry.repetitions,'time':entry.work_seconds,'distance':entry.distance_m}
    if fields[mode] is None or any(value is not None for key,value in fields.items() if key != mode):
        raise ValueError('Укажите ровно один подходящий вид объёма: повторения, секунды или метры.')
    if mode == 'reps':
        work = entry.repetitions * spec['seconds_per_rep'] * spec['sides']
    elif mode == 'time':
        if '_stretch' in entry.exercise_id and entry.work_seconds > STRETCH_HOLD_LIMIT_SECONDS:
            raise ValueError(f'Одно удержание растяжки не должно превышать {STRETCH_HOLD_LIMIT_SECONDS} секунд.')
        work = entry.work_seconds * spec['sides']
    else:
        pace = profile.get('pace_seconds') or profile.get('swim_pace_seconds_100m')
        reference = profile.get('pace_distance_m') or 100
        if not pace:
            raise ValueError('Для расчёта длительности укажите время прохождения известной дистанции.')
        if entry.distance_m % (profile.get('distance_step_m') or profile.get('pool_length_m',25)):
            raise ValueError('Отрезок должен быть кратен указанному шагу дистанции.')
        if entry.distance_m > (profile.get('continuous_distance_m') or profile.get('swim_continuous_m') or 0):
            raise ValueError('Непрерывный отрезок превышает указанную дистанцию без остановки.')
        # Technical drills are estimated more slowly than the swimmer's easy crawl.
        factor = 1.25 if entry.exercise_id == 'kick_board' else 1
        work = math.ceil(entry.distance_m * pace / reference * factor)
    rests = max(0,entry.sets-1) + entry.sets*(spec['sides']-1)
    return entry.sets*work + rests*entry.rest_seconds


def volume(entry):
    spec = BY_ID[entry.exercise_id]
    amount = f'{entry.repetitions} повт.' if spec['mode']=='reps' else f'{entry.work_seconds} сек' if spec['mode']=='time' else f'{entry.distance_m} м'
    return f'{entry.sets} × {amount}' + (' на каждую сторону' if spec['sides']==2 else '')


def progression(week, entry):
    """No invented weights or automatic weekly increase from aggregate RPE alone."""
    if week.get('health_review'):
        return {'ready': False, 'evidence_dates': [],
                'next_step': 'Следующую нагрузку определяет тренер после проверки самочувствия.'}
    comparable=[]
    weights=[]
    weighted=bool(set(BY_ID[entry.exercise_id]['equipment']) & {'dumbbells','barbell','machines','cables','kettlebell'})
    for log in week.get('training_log',[]):
        if log['status']!='Выполнено' or log.get('rpe') is None or log['rpe']>6:
            continue
        for result in log.get('exercise_results',[]):
            if result.get('exercise_id')==entry.exercise_id and result.get('completed_sets',0)>=entry.sets:
                key = 'repetitions' if entry.repetitions else 'distance_m' if entry.distance_m else 'work_seconds'
                if (result.get(key) or 0) >= (getattr(entry,key) or 0) and (not weighted or result.get('weight_kg') is not None):
                    comparable.append(log['date'])
                    weights.append(result.get('weight_kg'))
    ready=len(set(comparable))>=2 and len(set(weights[-2:]))==1 and all(c['fatigue']<6 and c['sleep_quality']>4 and not c['pain'] for c in week.get('wellbeing_log',[])[-2:])
    profile=week.get('training_profile',{})
    step=profile.get('distance_step_m') or profile.get('pool_length_m',25)
    continuous=profile.get('continuous_distance_m') or profile.get('swim_continuous_m',0)
    next_step = ('Добавить 1 повтор в подходе; вес пока сохранить.' if entry.repetitions and entry.repetitions<15 else
                 'Согласовать с тренером минимальную ступень веса; число подходов сохранить.' if entry.repetitions and weighted else
                 'Согласовать с тренером следующий вариант упражнения; автоматически объём не повышать.' if entry.repetitions or '_stretch' in entry.exercise_id else
                 f"После двух успешных сопоставимых занятий добавить {step} м только к одному отрезку, если хватает времени." if entry.distance_m else
                 'После двух успешных сопоставимых занятий добавить 30 секунд только к одному рабочему интервалу, если хватает времени.')
    if entry.distance_m and entry.distance_m+step>continuous:
        next_step='Сохранить длину отрезков: следующий шаг превышает указанную дистанцию без остановки. Сначала тренеру нужно уточнить текущие возможности спортсмена.'
    if not ready:
        next_step='Пока повторить этот объём. Сначала нужны два сопоставимых отчёта с выполненным объёмом, целевым усилием и обычным восстановлением.'
    return dict(ready=ready,evidence_dates=sorted(set(comparable))[-2:],next_step=next_step)


def materialize(program: ProgramContent, week: dict) -> dict:
    profile=week.get('training_profile',{})
    allowed={e['id'] for e in eligible(profile)}
    review = week.get('health_review')
    if review:
        allowed.intersection_update(review['exercise_ids'])
        if review['hold'] or any(entry.effort > review['max_effort'] or entry.sets > review['max_sets'] for entry in program.exercises):
            raise ValueError('Объём или усилие превышает ограничения этого черновика для проверки тренером.')
    phases=Counter(e.phase for e in program.exercises)
    if any(not phases[phase] for phase in PHASES):
        raise ValueError('Нужны разминка, основная часть и завершение с конкретными упражнениями.')
    order=[list(PHASES).index(e.phase) for e in program.exercises]
    if order!=sorted(order):
        raise ValueError('Сначала разминка, затем основная часть и завершение.')
    seen=set(); strength_sets=0; phase_seconds=Counter(); rows=[]
    for index,entry in enumerate(program.exercises):
        if entry.exercise_id not in allowed:
            raise ValueError('Упражнение недоступно по оборудованию или исключённым движениям.')
        key=(entry.phase,entry.exercise_id)
        if key in seen:
            raise ValueError('Повтор одного упражнения внутри этапа нужно объединить в подходы.')
        seen.add(key)
        spec=BY_ID[entry.exercise_id]
        if entry.phase=='main' and profile.get('activity') in ('swimming','running','cycling') and spec['activity']!=profile['activity']:
            raise ValueError('Основная часть должна соответствовать выбранному виду подготовки.')
        if spec['mode']=='reps' and entry.phase=='main':
            strength_sets+=entry.sets
            if entry.sets>1 and entry.rest_seconds<30:
                raise ValueError('Укажите отдых между силовыми подходами не меньше 30 секунд.')
        if spec['mode']=='distance' and entry.sets>1 and entry.rest_seconds<10:
            raise ValueError('Для плавательной серии укажите отдых между отрезками.')
        seconds=seconds_for(entry,profile)
        # A visible transition allowance is counted, not hidden padding in a text block.
        transition=45 if index else 0
        phase_seconds[entry.phase]+=seconds+transition
        rows.append({**entry.model_dump(),'name':spec['name'],'technique':spec['technique'],
                     'volume':volume(entry),'estimated_seconds':seconds,'transition_seconds':transition,
                     'targets':spec['targets'],'progression':progression(week,entry) if entry.phase=='main' else None})
    if profile.get('level')=='beginner' and strength_sets>18:
        raise ValueError('Для начинающего черновик превышает ограничение продукта: 18 рабочих силовых подходов за занятие.')
    total=sum(phase_seconds.values()); minutes=math.ceil(total/60)
    if any(phase_seconds[phase] < minimum for phase, minimum in MIN_PHASE_SECONDS.items()):
        raise ValueError('Разминка должна занимать не меньше 3 минут, завершение — не меньше 2 минут.')
    maximum = session_time_limit(week)
    if minutes>maximum:
        raise ValueError(f'Расчётное время с отдыхом и переходами {minutes} мин превышает лимит {maximum} мин.')
    prescription={'version':2,'focus':program.focus,'exercises':rows,'estimated_seconds':total,
                  'phase_minutes':{phase:math.ceil(seconds/60) for phase,seconds in phase_seconds.items()},
                  'time_basis':'Рабочие интервалы, отдых между подходами и сторонами; 45 секунд на переход между упражнениями. Повторения — по темпу упражнения, дистанции — по исходным показателям. Минуты округлены вверх; время этапов приблизительное.'}
    if review:
        prescription['health_review'] = True
    lines=[program.focus]
    for row in rows:
        lines.append(f"{PHASES[row['phase']]} · {row['name']}: {row['volume']}; отдых {row['rest_seconds']} сек; усилие {row['effort']}/10. {row['technique']}")
    lines.append(f'Расчётное время: {minutes} мин, включая отдых и переходы.')
    text='\n'.join(lines)
    if len(text)>6000:
        raise ValueError('Слишком длинная программа занятия.')
    return dict(title=program.title,minutes=minutes,instructions=text,reason=program.reason,prescription=prescription)


def fit_program(program: ProgramContent,week: dict) -> dict:
    """Fit generated exercise durations to the product limits before review."""
    program = program.model_copy(deep=True)
    changes = []
    for entry in program.exercises:
        exercise = BY_ID.get(entry.exercise_id)
        if exercise:
            field = {'reps': 'repetitions', 'time': 'work_seconds', 'distance': 'distance_m'}[exercise['mode']]
            if getattr(entry, field) is not None:
                for other in {'repetitions', 'work_seconds', 'distance_m'} - {field}:
                    setattr(entry, other, None)
        if ('_stretch' in entry.exercise_id and entry.exercise_id in BY_ID
                and (entry.work_seconds or 0) > STRETCH_HOLD_LIMIT_SECONDS):
            entry.work_seconds = STRETCH_HOLD_LIMIT_SECONDS
            changes.append(f"{BY_ID[entry.exercise_id]['name']} · удержание сокращено до {entry.work_seconds} сек.")
    if week.get('health_review'):
        profile = week['training_profile']
        allowed = TIMED_PREPARATION.intersection(week['health_review']['exercise_ids'])
        for phase, minimum in MIN_PHASE_SECONDS.items():
            blocks = [(index, entry) for index, entry in enumerate(program.exercises) if entry.phase == phase]
            adjustment = next((entry for _, entry in blocks if entry.exercise_id in allowed and entry.work_seconds), None)
            if adjustment is None:
                continue
            measured = sum(seconds_for(entry, profile) + (45 if index else 0) for index, entry in blocks)
            if measured < minimum:
                repetitions = adjustment.sets * BY_ID[adjustment.exercise_id]['sides']
                adjustment.work_seconds += math.ceil((minimum - measured) / repetitions)
                changes.append(f'{PHASES[phase]} · расчётное время доведено до {minimum // 60} мин.')
    for _ in range(24):
        try:
            result=materialize(program,week)
            if changes:
                result['prescription']['time_adjustments']=changes
                for row in result['prescription']['exercises']:
                    if row['progression'] and not week.get('health_review'):
                        row['progression']={'ready':False,'evidence_dates':[],
                            'next_step':'Повторить объём, уменьшенный под лимит времени. Повышение — только после сопоставимых отчётов и нового расчёта длительности.'}
            return result
        except ValueError as error:
            if not str(error).startswith('Расчётное время'):
                raise
            candidates=[e for e in program.exercises if e.phase=='main' and e.sets>(2 if e.repetitions else 1)]
            if not candidates:raise
            selected=max(candidates,key=lambda e:seconds_for(e,week['training_profile']))
            selected.sets-=1
            changes.append(f"{BY_ID[selected.exercise_id]['name']}: уменьшено до {selected.sets} подходов/отрезков для лимита времени.")
    raise ValueError('Не удалось разместить программу в доступное время без потери структуры.')


def verify_goal_coverage(week, sessions):
    profile=week.get('training_profile',{})
    targets=set()
    for session in sessions:
        for entry in session['prescription']['exercises']:
            if entry['phase']=='main':
                targets.update(entry['targets'])
            elif 'flexibility' in entry['targets']:
                targets.add('flexibility')
    goals=[profile.get('primary_goal')]+profile.get('secondary_goals',[])
    if any(g not in targets for g in goals if g and g not in ('other','fat_loss')):
        raise ValueError('В упражнениях недели не отражены все выбранные цели.')
    if 'whole_body' in goals or profile.get('primary_goal') in ('muscle_gain','fat_loss'):
        ids={e['exercise_id'] for s in sessions for e in s['prescription']['exercises'] if e['phase']=='main'}
        groups=[{'glute_bridge','hip_thrust','db_rdl','box_squat','goblet_squat','reverse_lunge','kb_deadlift','kb_goblet_squat'},
                {'cable_row','band_row','db_row','lat_pulldown','bird_dog','supported_pullup','suspension_row'},
                {'wall_pushup','incline_pushup','db_press'}]
        if any(not ids.intersection(group) for group in groups):
            raise ValueError('Для подготовки всего тела в неделе нужны движения для ног/таза, спины и жимовые движения.')


def validate_saved_prescription(value, week):
    raw={key:value[key] for key in ('title','focus','exercises','reason')}
    raw['exercises']=[{key:row[key] for key in ExerciseSet.model_fields} for row in raw['exercises']]
    program=ProgramContent.model_validate(raw)
    return materialize(program,week)
