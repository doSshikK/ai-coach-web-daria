"""Exercise-level prescriptions, deterministic time/volume checks and readable output."""
from collections import Counter
import hashlib
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated

from app.core.exercise_catalog import (
    ACTIVITIES, BY_ID, EQUIPMENT, GOALS, MOVEMENTS, PLACE_MARKER, eligible,
    equipment_by_place, equipment_from_text, exercise_places, item, location_label, normalize_exclusion, weekly_places,
)

PHASES = {'warmup':'Разминка','main':'Основная часть','cooldown':'Завершение'}
STRETCH_HOLD_LIMIT_SECONDS = 60
MIN_PHASE_SECONDS = {'warmup': 180, 'cooldown': 120}
GENERIC_PHASE_EXERCISES = {'easy_walk', 'relax', 'march'}
WARMUP_CHOICES = {
    'running': ('running_march', 'calf_raise', 'march'),
    'treadmill': ('treadmill_easy', 'running_march', 'march'),
    'cycling': ('easy_pedal', 'cycling'),
    'legs': ('chair_squat', 'glute_bridge', 'calf_raise'),
    'glutes': ('glute_bridge', 'side_lying_abduction', 'heel_slide'),
    'pull': ('band_row', 'thoracic_rotation', 'bird_dog'),
    'push': ('wall_pushup', 'incline_pushup'),
    'core': ('dead_bug', 'bird_dog', 'heel_slide'),
    'mobility': ('thoracic_rotation', 'hip_reset'),
}
COOLDOWN_CHOICES = {
    'running': ('ankle_reset', 'treadmill_easy'),
    'treadmill': ('treadmill_easy', 'ankle_reset'),
    'cycling': ('easy_pedal', 'cycling', 'ankle_reset'),
    'lower': ('hip_reset', 'ankle_reset'),
    'mixed': ('hip_reset', 'upper_reset'),
    'upper': ('upper_reset',),
    'glutes': ('glute_stretch', 'hip_reset'),
}
COOLDOWN_EXERCISES = GENERIC_PHASE_EXERCISES | {'shoulder_warmup'} | {
    key for choices in COOLDOWN_CHOICES.values() for key in choices
}
COMBINED_WARMUPS = {'joint_warmup', 'glute_prep', 'run_mobility', 'lower_mobility', 'shoulder_warmup', 'relax'}
Short = Annotated[str, StringConstraints(strip_whitespace=True,min_length=1,max_length=160)]
Title = Annotated[str, StringConstraints(strip_whitespace=True,min_length=1,max_length=100)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
CATALOG_NAMES = {normalize_exclusion(entry['name']): entry for entry in BY_ID.values()}
MOVEMENT_NAMES = {
    'impact': r'прыж|прыга|б[её]рпи|бег',
    'knee_flexion': r'присед|выпад',
    'overhead': r'над головой|вертикальн\w* жим|жим\w* (?:стоя|вверх|сверху)|армейск\w* жим',
    'hip_hinge': r'станов\w* тяг|румынск\w* тяг|наклон\w* с (?:весом|отягощени\w*)',
}
HEALTH_TRIGGER_TAGS = {
    'Вертикальные жимы и нагрузка над головой': 'overhead',
    'Становые тяги и наклоны с отягощением': 'hip_hinge',
}


def session_time_limit(week: dict) -> int:
    available = week['session_minutes']
    return min(available, week.get('hard_limits', {}).get('max_session_minutes', available))


def duration_target(week: dict) -> dict:
    minutes = session_time_limit(week)
    return {'minutes': minutes, 'near_target_minutes': max(1, minutes - 10)}


class CustomExercise(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: Title
    technique: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
    mode: Literal['reps', 'time', 'distance']
    equipment: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]] = Field(max_length=5)
    activity: Literal[*ACTIVITIES]
    targets: list[Literal[*GOALS, 'core']] = Field(max_length=5)
    movement_tags: list[Literal[*MOVEMENTS]] = Field(max_length=len(MOVEMENTS))
    movement_pattern: Literal['legs', 'pull', 'push', 'other']
    unilateral: bool

    def definition(self) -> dict:
        normalized = normalize_exclusion(self.name)
        if not normalized.strip():
            raise ValueError('Укажите название упражнения.')
        if normalized in CATALOG_NAMES:
            return CATALOG_NAMES[normalized]
        tags = set(self.movement_tags)
        tags.update(tag for tag, pattern in MOVEMENT_NAMES.items()
                    if re.search(r'\b(?:' + pattern + ')', self.name, re.IGNORECASE))
        equipment = {key if key in EQUIPMENT else normalize_exclusion(key).strip() for key in self.equipment}
        equipment.update(equipment_from_name(self.name))
        if self.activity == 'swimming':
            equipment.add('pool')
        identifier = hashlib.sha256(f'{normalized}:{self.mode}'.encode()).hexdigest()[:24]
        return {
            **item(f'custom_{identifier}', self.name, self.mode, self.targets, self.technique,
                   sorted(equipment), self.activity, sorted(tags), sides=2 if self.unilateral else 1),
            'movement_pattern': self.movement_pattern,
        }


def equipment_from_name(name: str) -> list[str]:
    # A missing equipment selection must not turn a named implement into bodyweight work.
    equipment = set(equipment_from_text(name))
    if re.search(r'\b(?:в|на) тренаж[её]р\w*', name, re.IGNORECASE) and 'bike' not in equipment:
        equipment.add('machines')
    return sorted(equipment)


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
    custom_exercise: CustomExercise | None = None

    def definition(self) -> dict:
        return exercise_definition(self.exercise_id, self.custom_exercise)


def exercise_definition(exercise_id: str, custom: CustomExercise | None) -> dict:
    if custom:
        definition = custom.definition()
        if exercise_id not in ('custom', definition['id']):
            raise ValueError('Дополнительное упражнение должно иметь собственное название и определение.')
        return definition
    if exercise_id not in BY_ID:
        raise ValueError('Упражнение отсутствует в каталоге. Укажите его название и параметры.')
    return BY_ID[exercise_id]


def saved_exercise_definition(entry: dict) -> dict:
    custom = entry.get('custom_exercise')
    return exercise_definition(entry['exercise_id'], CustomExercise.model_validate(custom) if custom else None)


class ProgramContent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: Title
    focus: Short
    exercises: list[ExerciseSet] = Field(min_length=3,max_length=12)
    reason: Reason


class DetailedSession(ProgramContent):
    day_offset: int = Field(ge=1,le=7)


class DetailedAdjustment(ProgramContent):
    session_id: int = Field(ge=1)


def warmup_exercise(key, *, max_sets=3):
    """One movement at a light effort, with time computed from its actual volume."""
    spec = BY_ID[key]
    minimum = MIN_PHASE_SECONDS['warmup']
    if spec['mode'] == 'time':
        return ExerciseSet(exercise_id=key, phase='warmup', sets=1, work_seconds=minimum,
                           repetitions=None, distance_m=None, rest_seconds=0, effort=2)
    sets = min(3, max_sets)
    breaks = sets * spec['sides'] - 1
    rep_seconds = spec['seconds_per_rep'] * spec['sides']
    repetitions = min(10, minimum // (sets * rep_seconds))
    rest = math.ceil((minimum - sets * repetitions * rep_seconds) / breaks) if breaks else 0
    return ExerciseSet(exercise_id=key, phase='warmup', sets=sets, repetitions=repetitions,
                       work_seconds=None, distance_m=None, rest_seconds=rest, effort=2)


def warmup_focus(main, fallback):
    first = main[0]
    targets = set(first['targets'])
    if fallback in ('running', 'treadmill', 'cycling'):
        return fallback
    if 'knee_flexion' in first['tags']:
        return 'legs'
    if 'glutes' in targets:
        return 'glutes'
    if first.get('movement_pattern') in ('push', 'pull'):
        return first['movement_pattern']
    if first['id'] in ('forearm_plank', 'side_plank', 'dead_bug', 'bird_dog', 'heel_slide'):
        return 'core'
    if 'flexibility' in targets:
        return 'mobility'
    if 'legs' in targets:
        return 'legs'
    return 'pull' if 'back' in targets else 'push'


def phase_exercise(phase, main, allowed, seconds, *, generic=True, treadmill=False, max_sets=3):
    if not main:
        return None
    activities = {spec['activity'] for spec in main}
    if 'swimming' in activities:
        return None
    targets = {target for spec in main for target in spec['targets']}
    if 'cycling' in activities:
        focus = 'cycling'
    elif 'running' in activities:
        focus = 'treadmill' if treadmill or any('treadmill' in spec['equipment'] for spec in main) else 'running'
    elif sum('glutes' in spec['targets'] for spec in main) > len(main) / 2:
        focus = 'glutes'
    elif targets.intersection({'glutes', 'legs', 'core'}):
        upper = any('back' in spec['targets'] and not {'glutes', 'legs'}.intersection(spec['targets'])
                    or spec.get('movement_pattern') in ('push', 'pull') for spec in main)
        focus = 'mixed' if upper else 'lower'
    else:
        focus = 'upper'
    if phase == 'warmup':
        options = WARMUP_CHOICES[warmup_focus(main, focus)]
        if generic:
            options += ('march',)
        key = next((key for key in options if key in allowed), None)
        return warmup_exercise(key, max_sets=max_sets) if key else None
    options = COOLDOWN_CHOICES[focus]
    if generic:
        options += ('relax', 'easy_walk', 'shoulder_warmup')
    key = next((key for key in options if key in allowed), None)
    if key is None:
        return None
    if key == 'glute_stretch':
        sets = min(3, max(1, math.ceil(seconds / 90)))
        return ExerciseSet(exercise_id=key, phase=phase, sets=sets, repetitions=None,
                           work_seconds=max(20, min(45, math.ceil(seconds / (2 * sets)))),
                           distance_m=None, rest_seconds=0, effort=2)
    return ExerciseSet(exercise_id=key, phase=phase, sets=1, repetitions=None,
                       work_seconds=max(10, min(seconds, 3600)), distance_m=None, rest_seconds=0, effort=2)


class ExerciseResult(BaseModel):
    model_config = ConfigDict(extra='forbid')
    exercise_id: str
    completed_sets: int = Field(ge=0,le=12)
    repetitions: int | None = Field(default=None,ge=0,le=100)
    weight_kg: float | None = Field(default=None,ge=0,le=500)
    distance_m: int | None = Field(default=None,ge=0,le=50000)
    work_seconds: int | None = Field(default=None,ge=0,le=14400)


def seconds_for(entry: ExerciseSet, profile: dict) -> int:
    spec = entry.definition()
    mode = spec['mode']
    fields = {'reps':entry.repetitions,'time':entry.work_seconds,'distance':entry.distance_m}
    if fields[mode] is None or any(value is not None for key,value in fields.items() if key != mode):
        raise ValueError('Укажите ровно один подходящий вид объёма: повторения, секунды или метры.')
    if mode == 'reps':
        work = entry.repetitions * spec['seconds_per_rep'] * spec['sides']
    elif mode == 'time':
        if stretching(spec) and entry.work_seconds > STRETCH_HOLD_LIMIT_SECONDS:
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


def stretching(spec):
    return '_stretch' in spec['id'] or (
        spec['id'].startswith('custom_') and 'flexibility' in spec['targets']
        and spec['mode'] == 'time' and re.search(r'\b(?:растяжк|вытяжени)', spec['name'], re.IGNORECASE)
    )


def volume(entry, spec):
    amount = f'{entry.repetitions} повт.' if spec['mode']=='reps' else f'{entry.work_seconds} сек' if spec['mode']=='time' else f'{entry.distance_m} м'
    return f'{entry.sets} × {amount}' + (' на каждую сторону' if spec['sides']==2 else '')


def progression(week, entry, spec=None):
    """No invented weights or automatic weekly increase from aggregate RPE alone."""
    if week.get('health_review'):
        return {'ready': False, 'evidence_dates': [],
                'next_step': 'Следующую нагрузку определяет тренер после проверки самочувствия.'}
    comparable=[]
    weights=[]
    spec = spec or entry.definition()
    weighted=bool(set(spec['equipment']) & {'dumbbells','barbell','machines','cables','kettlebell'})
    for log in week.get('training_log',[]):
        if log['status']!='Выполнено' or log.get('rpe') is None or log['rpe']>6:
            continue
        for result in log.get('exercise_results',[]):
            if result.get('exercise_id')==spec['id'] and result.get('completed_sets',0)>=entry.sets:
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
                 'Согласовать с тренером следующий вариант упражнения; автоматически объём не повышать.' if entry.repetitions or stretching(spec) else
                 f"После двух успешных сопоставимых занятий добавить {step} м только к одному отрезку, если хватает времени." if entry.distance_m else
                 'После двух успешных сопоставимых занятий добавить 30 секунд только к одному рабочему интервалу, если хватает времени.')
    if entry.distance_m and entry.distance_m+step>continuous:
        next_step='Сохранить длину отрезков: следующий шаг превышает указанную дистанцию без остановки. Сначала тренеру нужно уточнить текущие возможности спортсмена.'
    if not ready:
        next_step='Пока повторить этот объём. Сначала нужны два сопоставимых отчёта с выполненным объёмом, целевым усилием и обычным восстановлением.'
    return dict(ready=ready,evidence_dates=sorted(set(comparable))[-2:],next_step=next_step)


def materialize(program: ProgramContent, week: dict, *, allow_coach_exercise=False) -> dict:
    profile=week.get('training_profile',{})
    definitions = [entry.definition() for entry in program.exercises]
    allowed = {e['id'] for e in eligible(profile, definitions)}
    review = week.get('health_review')
    if review:
        review_ids = set(review['exercise_ids'])
        if allow_coach_exercise:
            blocked = {HEALTH_TRIGGER_TAGS[trigger] for trigger in review.get('triggers', [])
                       if trigger in HEALTH_TRIGGER_TAGS}
            review_ids.update(spec['id'] for spec in definitions
                              if spec['id'].startswith('custom_') and not blocked.intersection(spec['tags']))
        allowed.intersection_update(review_ids)
        if review['hold'] or any(entry.effort > review['max_effort'] or entry.sets > review['max_sets'] for entry in program.exercises):
            raise ValueError('Объём или усилие превышает ограничения этого черновика для проверки тренером.')
    phases=Counter(e.phase for e in program.exercises)
    if any(not phases[phase] for phase in PHASES):
        raise ValueError('Нужны разминка, основная часть и завершение с конкретными упражнениями.')
    order=[list(PHASES).index(e.phase) for e in program.exercises]
    if order!=sorted(order):
        raise ValueError('Сначала разминка, затем основная часть и завершение.')
    seen=set(); strength_sets=0; phase_seconds=Counter(); rows=[]
    for index,(entry,spec) in enumerate(zip(program.exercises, definitions)):
        if spec['id'] not in allowed:
            raise ValueError(f"{spec['name']}: упражнение недоступно по оборудованию или исключённым движениям.")
        key=(entry.phase,spec['id'])
        if key in seen:
            raise ValueError('Повтор одного упражнения внутри этапа нужно объединить в подходы.')
        seen.add(key)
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
        row = {**entry.model_dump(exclude={'custom_exercise'}), 'exercise_id':spec['id'],
               'name':spec['name'],'technique':spec['technique'],
               'volume':volume(entry,spec),'estimated_seconds':seconds,'transition_seconds':transition,
               'targets':spec['targets'],'progression':progression(week,entry,spec) if entry.phase=='main' else None}
        if spec['id'].startswith('custom_'):
            row['custom_exercise'] = entry.custom_exercise.model_dump()
        rows.append(row)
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


def extend_existing_strength(main, profile, shortage, budget, spare_sets):
    added_seconds = 0
    changes = []
    for work in main:
        if added_seconds >= shortage:
            break
        if work.effort > 5:
            continue
        spec = work.definition()
        sides = spec['sides']
        remaining = min(budget - added_seconds, shortage - added_seconds)
        before = seconds_for(work, profile)
        if work.repetitions is not None:
            if spare_sets and work.sets < 4 and work.rest_seconds >= 30:
                one_more = work.model_copy(update={'sets': work.sets + 1})
                cost = seconds_for(one_more, profile) - before
                if cost <= remaining:
                    work.sets += 1
                    spare_sets -= 1
                    added_seconds += cost
                    changes.append(f"{spec['name']} · добавлен один подход с прежним усилием.")
                    continue
            seconds_per_rep = work.sets * sides * spec['seconds_per_rep']
            extra = max(0, min(2, 12 - work.repetitions, remaining // seconds_per_rep))
            if extra:
                work.repetitions += extra
                added_seconds += extra * seconds_per_rep
                changes.append(f"{spec['name']} · уточнено число повторений в подходе.")
        elif work.work_seconds is not None and work.exercise_id in ('forearm_plank', 'side_plank'):
            extra = max(0, min(15, 45 - work.work_seconds, remaining // (work.sets * sides)))
            if extra:
                work.work_seconds += extra
                added_seconds += extra * work.sets * sides
                changes.append(f"{spec['name']} · уточнено время рабочего интервала.")
    return added_seconds, changes


def extend_program(program, week, elapsed, inventory):
    profile = week['training_profile']
    target = duration_target(week)
    floor = (target['near_target_minutes'] - 1) * 60 + 1
    limit = target['minutes'] * 60
    if elapsed >= floor or week.get('health_review') or week.get('preserve_model_program') or not inventory:
        return []
    compatible = {
        place: equipment for place, equipment in inventory.items()
        if all(place in exercise_places(work.definition(), inventory) for work in program.exercises)
    }
    if not compatible:
        return []
    changes = []
    main = [work for work in program.exercises if work.phase == 'main']
    strength = [work for work in main if work.repetitions is not None]
    if not strength:
        for work in main:
            if elapsed >= floor:
                break
            exercise = work.definition()
            if work.distance_m and work.sets < 6:
                cost = seconds_for(work.model_copy(update={'sets': work.sets + 1}), profile) - seconds_for(work, profile)
                added = min(6 - work.sets, (limit - elapsed) // cost, math.ceil((floor - elapsed) / cost))
                if added:
                    work.sets += added
                    elapsed += added * cost
                    changes.append(f"{exercise['name']} · добавлены отрезки с тем же отдыхом.")
            elif work.work_seconds and exercise['activity'] in ('running', 'cycling'):
                limit_per_block = 1200 if profile.get('level') == 'beginner' else 2400
                if exercise['id'] == 'easy_walk':
                    limit_per_block = 2400
                added = min(limit_per_block - work.work_seconds, (floor - elapsed + work.sets - 1) // work.sets,
                            (limit - elapsed) // work.sets)
                if added > 0:
                    work.work_seconds += added
                    elapsed += added * work.sets
                    changes.append(f"{exercise['name']} · скорректирована длительность рабочего блока.")
        return changes

    max_sets = 18 if profile.get('level') == 'beginner' else 27
    method = week.get('coach_method', '')
    has_fixed_volume = re.search(r'\b(?:по\s+|не более\s+|максимум\s+)\d+\s*(?:подход|повтор)|\d+\s*[xх×]\s*\d+', method, re.I)
    if target['minutes'] >= 60 and not has_fixed_volume:
        added, changes = extend_existing_strength(main, profile, floor - elapsed, limit - elapsed,
                                                  max(0, max_sets - sum(work.sets for work in strength)))
        elapsed += added
    used = {work.definition()['id'] for work in main}
    targets = {profile.get('primary_goal'), *profile.get('secondary_goals', [])}
    for work in strength:
        targets.update(work.definition()['targets'])
    catalogue = [
        spec for spec in eligible(profile)
        if spec['id'] not in used and spec['activity'] == 'fitness' and spec['mode'] == 'reps' and targets.intersection(spec['targets'])
        and exercise_places(spec, compatible)
    ]
    catalogue.sort(key=lambda spec: profile.get('primary_goal') not in spec['targets'])
    for spec in catalogue:
        remaining_sets = max_sets - sum(work.sets for work in strength)
        if elapsed >= floor or len(program.exercises) >= 12 or remaining_sets < 2:
            break
        exercise = ExerciseSet(exercise_id=spec['id'], phase='main', sets=min(3, remaining_sets),
                               repetitions=10, work_seconds=None, distance_m=None,
                               rest_seconds=120 if spec['sides'] == 1 else 60,
                               effort=min(5, max(work.effort for work in strength)))
        cost = seconds_for(exercise, profile) + 45
        places = exercise_places(spec, compatible)
        if elapsed + cost <= limit:
            program.exercises.insert(len(program.exercises) - sum(work.phase == 'cooldown' for work in program.exercises), exercise)
            strength.append(exercise)
            used.add(spec['id'])
            compatible = {place: compatible[place] for place in places}
            elapsed += cost
            changes.append(f"{spec['name']} · добавлен рабочий блок по цели занятия.")
    if elapsed < floor and target['minutes'] >= 45:
        for work in program.exercises:
            if (work.phase != 'cooldown' or work.exercise_id not in COOLDOWN_EXERCISES or not work.work_seconds
                    or work.sets != 1 or stretching(work.definition())):
                continue
            extra = max(0, min(360 - work.work_seconds, floor - elapsed, limit - elapsed))
            if extra:
                work.work_seconds += extra
                elapsed += extra
                changes.append(f"{PHASES[work.phase]} · уточнено время подготовки и восстановления.")
    if elapsed < floor and target['minutes'] >= 45:
        for work in strength:
            if elapsed >= floor:
                break
            spec = work.definition()
            breaks = work.sets - 1 + work.sets * (spec['sides'] - 1)
            if not breaks or work.effort < 4:
                continue
            rest_limit = 150 if spec['sides'] == 1 and spec['equipment'] else 90
            extra = max(0, min(rest_limit - work.rest_seconds, 30, (limit - elapsed) // breaks,
                               (floor - elapsed + breaks - 1) // breaks))
            if extra:
                work.rest_seconds += extra
                elapsed += extra * breaks
                changes.append(f"{spec['name']} · уточнён отдых между рабочими подходами.")

    # Once the strength volume is set, technique work for the core can fill a
    # small gap without extending the warmup or adding loaded sets.
    if elapsed < floor and 60 <= target['minutes'] < 75 and profile.get('activity', 'fitness') in ('auto', 'fitness'):
        for key in ('forearm_plank', 'side_plank'):
            if elapsed >= floor or len(program.exercises) >= 12:
                break
            spec = BY_ID[key]
            if key in used or not eligible(profile, [spec]) or not exercise_places(spec, compatible):
                continue
            sets = 3
            sides = spec['sides']
            rest = 30
            overhead = 45 + (sets * sides - 1) * rest
            if limit - elapsed < overhead + sets * sides * 15:
                continue
            work_seconds = min(35, (limit - elapsed - overhead) // (sets * sides),
                               max(15, math.ceil((floor - elapsed - overhead) / (sets * sides))))
            core = ExerciseSet(exercise_id=key, phase='main', sets=sets, repetitions=None, work_seconds=work_seconds,
                               distance_m=None, rest_seconds=rest, effort=3)
            cooldown = next(index for index, work in enumerate(program.exercises) if work.phase == 'cooldown')
            program.exercises.insert(cooldown, core)
            elapsed += seconds_for(core, profile) + 45
            changes.append(f"{spec['name']} · добавлена работа на устойчивость корпуса.")

    # Longer sessions can also include light conditioning when equipment and
    # exclusions allow it.
    remaining = floor - elapsed
    if (target['minutes'] >= 60 and 0 < remaining <= 1320 and limit - elapsed >= 225
            and profile.get('activity', 'fitness') in ('auto', 'fitness')
            and len(program.exercises) < 12 and 'easy_pedal' not in used
            and eligible(profile, [BY_ID['easy_pedal']])
            and exercise_places(BY_ID['easy_pedal'], compatible)):
        conditioning = ExerciseSet(exercise_id='easy_pedal', phase='main', sets=1, repetitions=None,
                                   work_seconds=max(180, remaining - 45), distance_m=None, rest_seconds=0, effort=3)
        cooldown = next(index for index, work in enumerate(program.exercises) if work.phase == 'cooldown')
        program.exercises.insert(cooldown, conditioning)
        changes.append('Лёгкое педалирование · добавлен блок общей выносливости.')
    return changes


def complete_contextual_phase(blocks, profile, shortage):
    """Keep the model's movements and repair a shortfall within the described dose."""
    for _, entry in reversed(blocks):
        if entry.effort > 3 or entry.work_seconds is None:
            continue
        spec = entry.definition()
        before = seconds_for(entry, profile)
        if stretching(spec):
            if entry.sets >= 6:
                continue
            sets = entry.sets + 1
            rests = sets - 1 + sets * (spec['sides'] - 1)
            seconds = math.ceil((before + shortage - rests * entry.rest_seconds) / (sets * spec['sides']))
            if not 10 <= seconds <= entry.work_seconds:
                continue
            entry.sets, entry.work_seconds = sets, seconds
        else:
            repetitions = entry.sets * spec['sides']
            extra = min(45, 3600 - entry.work_seconds, math.ceil(shortage / repetitions))
            entry.work_seconds += extra
        shortage -= seconds_for(entry, profile) - before
        if shortage <= 0:
            return True
    return False


def select_warmup(program, week, main, inventory, treadmill, contextual_program):
    profile = week['training_profile']
    review = week.get('health_review') or {}
    max_sets = review.get('max_sets', 6)
    max_effort = min(3, review.get('max_effort', 3))
    minimum = MIN_PHASE_SECONDS['warmup']
    swimming = any(spec['activity'] == 'swimming' for spec in main)
    catalogue = {choice for choices in WARMUP_CHOICES.values() for choice in choices}
    available = {spec['id'] for spec in eligible(profile) if spec['id'] in catalogue
                 and (not inventory or exercise_places(spec, inventory))}
    if review:
        available.intersection_update(review['exercise_ids'])
    if not contextual_program and not swimming:
        warmup = phase_exercise('warmup', main, available, minimum, generic=False,
                                treadmill=treadmill, max_sets=max_sets)
        if warmup:
            return warmup

    candidates = []
    for entry in program.exercises:
        if entry.phase != 'warmup':
            continue
        spec = entry.definition()
        if (spec['id'] in COMBINED_WARMUPS or not eligible(profile, [spec])
                or (inventory and not exercise_places(spec, inventory))
                or (swimming and spec['activity'] != 'swimming')
                or (review and spec['id'] not in review['exercise_ids'])):
            continue
        candidates.append(entry)
    if not candidates:
        raise ValueError('Укажите одно упражнение для разминки по основной части занятия.')

    activity = {spec['activity'] for spec in main}
    targets = {target for spec in main for target in spec['targets']}
    selected = max(candidates, key=lambda entry: (entry.definition()['activity'] in activity,
                   bool(targets.intersection(entry.definition()['targets']))))
    warmup = selected.model_copy(update={'sets': min(max_sets, selected.sets),
                                         'effort': min(max_effort, selected.effort)})
    spec = warmup.definition()
    elapsed = seconds_for(warmup, profile)
    # Keep one movement even when the response specified too little preparation.
    if warmup.work_seconds is not None and not stretching(spec):
        if elapsed > 300:
            warmup.sets, warmup.work_seconds = 1, 300 // spec['sides']
        elif elapsed < minimum:
            warmup.work_seconds += math.ceil((minimum - elapsed) / (warmup.sets * spec['sides']))
    else:
        while seconds_for(warmup, profile) < minimum and warmup.sets < max_sets:
            warmup.sets += 1
    if not minimum <= seconds_for(warmup, profile) <= 300:
        raise ValueError('Подберите объём одного упражнения так, чтобы разминка занимала от 3 до 5 минут.')
    return warmup


def fit_program(program: ProgramContent, week: dict, *, fill_duration=False) -> dict:
    """Fit generated exercise durations to the product limits before review."""
    program = program.model_copy(deep=True)
    changes = []
    reduced_main_volume = False
    for entry in program.exercises:
        exercise = entry.definition()
        if exercise['id'].startswith('custom_') and not exercise['technique']:
            raise ValueError(f"{exercise['name']}: укажите технику дополнительного упражнения.")
        field = {'reps': 'repetitions', 'time': 'work_seconds', 'distance': 'distance_m'}[exercise['mode']]
        if getattr(entry, field) is not None:
            for other in {'repetitions', 'work_seconds', 'distance_m'} - {field}:
                setattr(entry, other, None)
        if stretching(exercise) and (entry.work_seconds or 0) > STRETCH_HOLD_LIMIT_SECONDS:
            entry.work_seconds = STRETCH_HOLD_LIMIT_SECONDS
            reduced_main_volume |= entry.phase == 'main'
            changes.append(f"{exercise['name']} · удержание сокращено до {entry.work_seconds} сек.")
    profile = week['training_profile']
    allowed = COOLDOWN_EXERCISES.intersection(spec['id'] for spec in eligible(profile))
    if week.get('health_review'):
        allowed.intersection_update(week['health_review']['exercise_ids'])
    main = [entry.definition() for entry in program.exercises if entry.phase == 'main']
    inventory = equipment_by_place(profile, include_custom=True)
    declared = PLACE_MARKER.match(program.focus)
    places = [place for place in weekly_places(profile, week.get('request_notes', ''))
              if (not declared or location_label(declared[1]) == place)
              and all(place in exercise_places(spec, inventory) for spec in main)]
    if places:
        inventory = {place: inventory[place] for place in places}
        allowed = {key for key in allowed if exercise_places(BY_ID[key], inventory)}
    treadmill = bool(places) and all('treadmill' in inventory[place] for place in places)
    contextual_program = week.get('preserve_model_program') or profile.get('activity') == 'other'
    warmups = [entry for entry in program.exercises if entry.phase == 'warmup']
    warmup = select_warmup(program, week, main, inventory, treadmill, contextual_program)
    if warmups != [warmup]:
        program.exercises = [warmup, *(entry for entry in program.exercises if entry.phase != 'warmup')]
        changes.append(f"Разминка · {warmup.definition()['name']} по основной части.")
    for phase, minimum in MIN_PHASE_SECONDS.items():
        if phase == 'warmup':
            continue
        blocks = [(index, entry) for index, entry in enumerate(program.exercises) if entry.phase == phase]
        measured = sum(seconds_for(entry, profile) + (45 if index else 0) for index, entry in blocks)
        generic = GENERIC_PHASE_EXERCISES
        if main and not week.get('health_review') and sum('glutes' in spec['targets'] for spec in main) > len(main) / 2:
            generic = generic | {'joint_warmup', 'hip_reset'}
        if not contextual_program and blocks and main and all(entry.exercise_id in generic for _, entry in blocks):
            transition = 45 if blocks[0][0] else 0
            contextual = phase_exercise(phase, main, allowed, max(measured, minimum) - transition,
                                        generic=False, treadmill=treadmill)
            if contextual:
                program.exercises[blocks[0][0]:blocks[-1][0] + 1] = [contextual]
                changes.append(f"{PHASES[phase]} · {contextual.definition()['name']} по основной части.")
                continue
        if measured >= minimum:
            continue
        if contextual_program and not week.get('health_review'):
            if not complete_contextual_phase(blocks, profile, minimum - measured):
                raise ValueError(f'{PHASES[phase]} занимает меньше {minimum // 60} мин. Дополни её движениями из выбранной дисциплины.')
            changes.append(f'{PHASES[phase]} · уточнено время выбранных движений.')
            continue
        adjustment = next((entry for _, entry in blocks if entry.exercise_id in allowed and entry.work_seconds), None)
        if adjustment is not None:
            repetitions = adjustment.sets * BY_ID[adjustment.exercise_id]['sides']
            extra = math.ceil((minimum - measured) / repetitions)
            limit = STRETCH_HOLD_LIMIT_SECONDS if stretching(adjustment.definition()) else 3600
            adjustment.work_seconds = min(limit, adjustment.work_seconds + extra)
        elif blocks and len(program.exercises) < 12:
            addition = phase_exercise(
                phase, main, allowed - {entry.exercise_id for _, entry in blocks},
                minimum - measured - 45, treadmill=treadmill,
            )
            if not addition:
                continue
            program.exercises.insert(blocks[-1][0] + 1, addition)
        else:
            continue
        changes.append(f'{PHASES[phase]} · расчётное время доведено до {minimum // 60} мин.')
    for _ in range(24):
        try:
            result=materialize(program,week)
            if fill_duration:
                additions = extend_program(program, week, result['prescription']['estimated_seconds'], inventory)
                if additions:
                    changes.extend(additions)
                    result = materialize(program, week)
            if changes:
                result['prescription']['time_adjustments']=changes
                for row in result['prescription']['exercises']:
                    if reduced_main_volume and row['progression'] and not week.get('health_review'):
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
            reduced_main_volume = True
            changes.append(f"{selected.definition()['name']}: уменьшено до {selected.sets} подходов/отрезков для лимита времени.")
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
        main = [e for s in sessions for e in s['prescription']['exercises'] if e['phase'] == 'main']
        ids = {e['exercise_id'] for e in main}
        patterns = {e.get('custom_exercise', {}).get('movement_pattern') for e in main}
        groups = {
            'legs': {'glute_bridge','hip_thrust','db_rdl','box_squat','goblet_squat','reverse_lunge','kb_deadlift','kb_goblet_squat','chair_squat','step_up'},
            'pull': {'cable_row','band_row','db_row','lat_pulldown','bird_dog','supported_pullup','suspension_row','chest_supported_row'},
            'push': {'wall_pushup','incline_pushup','db_press','db_floor_press','pushup'},
        }
        if any(group not in patterns and not ids.intersection(keys) for group, keys in groups.items()):
            raise ValueError('Для подготовки всего тела в неделе нужны движения для ног/таза, спины и жимовые движения.')


def validate_saved_prescription(value, week):
    raw={key:value[key] for key in ('title','focus','exercises','reason')}
    raw['exercises'] = [{key: row[key] for key in ExerciseSet.model_fields if key in row} for row in raw['exercises']]
    program=ProgramContent.model_validate(raw)
    return materialize(program,week,allow_coach_exercise=True)
