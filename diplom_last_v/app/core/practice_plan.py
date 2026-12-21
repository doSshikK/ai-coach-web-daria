"""Preserve a requested training discipline in generated and reserve drafts."""
import re

from app.core.exercise_catalog import (
    BY_ID, eligible, equipment_by_place, exercise_places, weekly_places,
)
from app.core.training_program import (
    DetailedSession, ExerciseSet, duration_target, seconds_for,
)

PRACTICE_NAMES = {'pilates': 'Пилатес на коврике', 'yoga': 'Хатха-йога'}
PRACTICE_WORDS = {'pilates': r'пилатес\w*|pilates', 'yoga': r'йог[ауеиой]*|yoga|асан\w*'}
MAIN_MOVES = {
    'pilates': {
        'pilates_heel_slide': r'скольж\w* пят',
        'pilates_toe_taps': r'касани\w* (?:носк|стоп)|toe taps',
        'pilates_bridge': r'плечев\w* мост|мост \w* пилатес',
        'pilates_clam': r'ракушк|clamshell',
        'pilates_leg_circle': r'круг\w* ног|leg circle',
        'pilates_hundred_prep': r'сотн|hundred',
    },
    'yoga': {
        'yoga_mountain': r'тадасан|поз\w* горы',
        'yoga_tree_wall': r'врикшасан|поз\w* дерева|дерево',
        'yoga_warrior_2': r'вирабхадрасан|воин\w* (?:ii|2|два)',
        'yoga_low_lunge': r'анджанеясан|низк\w* выпад',
        'yoga_sphinx': r'сфинкс',
        'yoga_child': r'баласан|поз\w* реб[её]нка',
    },
}
GENERIC_PHASE_IDS = {'easy_walk', 'relax', 'march', 'joint_warmup', 'hip_reset', 'upper_reset', 'lower_mobility'}
EFFORT_LIMIT = re.compile(r'(?:усили\w*|нагрузк\w*|rpe)\s*(?:[:—–-]\s*)?(?:до|не выше|не более|максимум)\s*([1-7])\s*(?:/\s*10|из\s+10)', re.I)
SCHEDULE_ONLY = re.compile(
    r'(?:доступные дни\s*:\s*)?(?:(?:понедельник|вторник|сред[ау]|четверг|пятниц[ау]|суббот[ау]|воскресенье|и)[\s,.;]*)+',
    re.I,
)


def mentioned_practices(text):
    return tuple(key for key, pattern in PRACTICE_WORDS.items() if any(
        not re.search(r'\b(?:без|исключи\w*|вместо|не)\s*$', text[max(0, match.start() - 24):match.start()], re.I)
        for match in re.finditer(r'\b(?:' + pattern + r')\b', text, re.I)
    ))


def requested_practices(week):
    profile = week.get('training_profile', {})
    for text in (week.get('request_notes', ''), profile.get('activity_description', ''),
                 ' '.join((week.get('sport', ''), week.get('goal', ''), profile.get('primary_goal_text', '')))):
        modes = mentioned_practices(text)
        if modes:
            return modes
    if profile.get('activity') in ('auto', 'other'):
        modes = mentioned_practices(week.get('coach_method', ''))
        return modes if len(modes) == 1 and not profile.get('activity_description') else ()
    return ()


def freeform_request(week):
    profile = week.get('training_profile', {})
    notes = week.get('request_notes', '').strip()
    if not notes:
        return False
    if weekly_places(profile, notes) != weekly_places(profile, ''):
        return False
    return not (SCHEDULE_ONLY.fullmatch(notes) or re.fullmatch(
        r'(?:(?:все\s+)?(?:занятия|тренировки)\s+)?(?:только\s+)?(?:дома|в зале|в тренаж[её]рном зале|на улице|в бассейне)[.!]?',
        notes, re.I,
    ))


def preserve_model_program(week):
    return bool(week.get('training_profile', {}).get('activity') == 'other'
                or requested_practices(week) or freeform_request(week))


def supported_reserve_practices(week):
    profile = week.get('training_profile', {})
    direction = ' '.join((profile.get('activity_description', ''), week.get('request_notes', '')))
    if re.search(r'\b(?:реформер\w*|кадиллак\w*|аштанг\w*|виньяс\w*|кундалин\w*|бикрам\w*)\b', direction, re.I):
        return ()
    return requested_practices(week)


def effort_ceiling(week, default=7):
    return min((default, *(int(value) for field in ('coach_method', 'request_notes')
                           for value in EFFORT_LIMIT.findall(week.get(field, '')))))


def identified_move(key, row):
    if row['exercise_id'] in MAIN_MOVES[key]:
        return row['exercise_id']
    name = row['name'].casefold()
    return next((move for move, pattern in MAIN_MOVES[key].items() if re.search(pattern, name)), None)


def methods_text(week):
    return ' '.join((week.get('coach_method', ''), week.get('request_notes', ''))).casefold()


def named_moves(key, text):
    return {name for name, pattern in MAIN_MOVES[key].items() if re.search(pattern, text)}


def excluded_moves(key, text):
    exclusions = re.findall(r'\b(?:без|исключи\w*|запрещ\w*|не используй\w*)\s+([^.;\n]+)', text)
    return named_moves(key, ' '.join(exclusions))


def matching_practice(practices, main, method):
    for key in practices:
        anchors = named_moves(key, method)
        minimum = 2 if key == 'pilates' else 3
        identified = {move for row in main if (move := identified_move(key, row))}
        if identified.intersection(excluded_moves(key, method)):
            continue
        if len(anchors) >= minimum:
            if len(identified & anchors) >= minimum:
                return key
        elif len(identified) + sum(row.get('custom_exercise', {}).get('activity') == 'other'
                                   and not identified_move(key, row) for row in main) >= minimum:
            return key
    return None


def verify_practice(week, sessions):
    practices = requested_practices(week)
    generic_phases = preserve_model_program(week)
    ceiling = effort_ceiling(week)
    method = methods_text(week)
    used = set()
    for session in sessions:
        rows = session['prescription']['exercises']
        if any(row['effort'] > ceiling for row in rows):
            raise ValueError(f'В методике или запросе указано усилие до {ceiling}/10. Соблюдай этот предел.')
        if generic_phases:
            for phase in ('warmup', 'cooldown'):
                if all(row['exercise_id'] in GENERIC_PHASE_IDS for row in rows if row['phase'] == phase):
                    raise ValueError('Подбери разминку и заминку под выбранную дисциплину и упражнения, укажи конкретные движения.')
        if not practices:
            continue
        main = [row for row in rows if row['phase'] == 'main']
        match = matching_practice(practices, main, method)
        if not match:
            raise ValueError('В основной части нужны конкретные упражнения выбранной практики из методики тренера.')
        used.add(match)
        if match == 'pilates':
            if sum('выдох' in row['technique'].casefold() for row in main) < 2:
                raise ValueError('Для движений пилатеса укажи конкретные подсказки, когда выполнять выдох.')
        elif not any(row['phase'] == 'cooldown' and re.search(r'шавасан|расслаблен\w* лёжа|расслаблен\w* лежа',
                                                               row['name'].casefold()) for row in rows):
            raise ValueError('Заверши спокойную практику йоги шавасаной или расслаблением лёжа.')
    if len(sessions) >= len(practices) and used != set(practices):
        raise ValueError('Распредели по дням обе запрошенные практики.')


def practice_entry(key, phase, effort, *, sets=1, amount, rest=0):
    return ExerciseSet(exercise_id=key, phase=phase, sets=sets, rest_seconds=rest, effort=effort,
                       repetitions=amount if BY_ID[key]['mode'] == 'reps' else None,
                       work_seconds=amount if BY_ID[key]['mode'] == 'time' else None, distance_m=None)


def reserve_practice_sessions(week, offsets, practices):
    profile = week['training_profile']
    places = weekly_places(profile, week.get('request_notes', ''))
    inventory = {key: items for key, items in equipment_by_place(profile, include_custom=True).items() if key in places}
    working_effort = effort_ceiling(week, 3 if profile.get('level') == 'beginner' else 4)
    draft = []
    for index, offset in enumerate(offsets):
        key = practices[index % len(practices)]
        rotation = index // len(practices)
        for place, equipment in inventory.items():
            allowed = {spec['id'] for spec in eligible(profile) if exercise_places(spec, {place: equipment})}
            exercises = reserve_practice_exercises(week, key, rotation, allowed, working_effort)
            if exercises:
                label = {'home':'Дома', 'gym':'В зале', 'outdoors':'На улице', 'other':'Другое место'}.get(place)
                if label is None:
                    continue
                focus = (
                    ('контроль корпуса и таза, выдох в движении' if rotation % 2 == 0
                     else 'контроль корпуса и боковые движения, выдох в движении') if key == 'pilates'
                    else 'устойчивость в асанах и спокойное дыхание'
                )
                draft.append(DetailedSession(
                    day_offset=offset, title=PRACTICE_NAMES[key], focus=f'{label}: {focus}.',
                    reason='Подготовка, основные упражнения и завершение подобраны по выбранной практике и доступному инвентарю.',
                    exercises=exercises,
                ))
                break
    return draft


def reserve_practice_exercises(week, key, rotation, allowed, effort):
    method = methods_text(week)
    target = duration_target(week)
    profile = week['training_profile']
    phase_effort = min(2, effort)
    accepted = allowed - excluded_moves(key, method)
    main = [name for name in MAIN_MOVES[key] if name in accepted]
    required = named_moves(key, method)
    from_method = [name for name in main if name in required]
    minimum = 2 if key == 'pilates' else 3
    if len(required) >= minimum:
        main = from_method
    if len(main) < minimum:
        return []
    side_work = key == 'pilates' and rotation % 2 and 'pilates_clam' in main
    if key == 'pilates':
        warm = ('pilates_side_prep', 'pilates_rib_breath') if side_work else ('pilates_rib_breath', 'pilates_pelvic_clock')
        close = 'pilates_side_release' if side_work else 'pilates_release'
        anchor = 'pilates_clam' if side_work else 'pilates_bridge'
    else:
        warm = ('yoga_cat_cow', 'yoga_balance_prep')
        close = 'yoga_rest' if rotation % 2 else 'yoga_savasana'
        anchor = 'yoga_tree_wall'
    if not set((*warm, close)) <= accepted:
        return []
    accessories = [name for name in main if name != anchor]
    shift = rotation % len(accessories)
    main = ([anchor] if anchor in main else []) + accessories[shift:] + accessories[:shift]
    long_practice = target['minutes'] >= 40
    warmup = [
        practice_entry(warm[0], 'warmup', phase_effort, amount=105 if key == 'pilates' else 13),
        practice_entry(warm[1], 'warmup', phase_effort, amount=150 if long_practice else 90),
    ]
    cooldown = [practice_entry(close, 'cooldown', phase_effort, amount=75 if side_work else 150)]
    best = []
    longest = 0
    for sets in range(1, 6 if key == 'yoga' and long_practice else 4):
        work = []
        for name in main:
            mode = BY_ID[name]['mode']
            amount = (6 if profile.get('level') == 'beginner' else 8) if mode == 'reps' else 30
            work.append(practice_entry(name, 'main', effort, sets=sets, amount=amount,
                                       rest=30 if mode == 'reps' else 20))
            program = [*warmup, *work, *cooldown]
            seconds = sum(seconds_for(exercise, profile) for exercise in program) + 45 * (len(program) - 1)
            if len(work) >= minimum and (target['near_target_minutes'] - 1) * 60 < seconds <= target['minutes'] * 60:
                if seconds > longest:
                    longest = seconds
                    best = program
    return best
