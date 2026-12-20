"""Catalogue-based drafts for use when the model cannot return a usable plan."""

import re

from app.core.exercise_catalog import BY_ID, eligible, equipment_by_place, exercise_places, weekly_places
from app.core.training_program import DetailedSession, ExerciseSet, duration_target, phase_exercise, seconds_for, session_time_limit


FOCUS_BY_GOAL = {
    'glutes': ('Ягодицы и корпус', ('hip_thrust', 'glute_bridge'), ('cable_kickback', 'band_abduction', 'side_lying_abduction', 'band_clamshell'), ('dead_bug', 'forearm_plank')),
    'back': ('Спина и корпус', ('cable_row', 'band_row', 'db_row', 'bird_dog'), ('lat_pulldown', 'supported_pullup', 'thoracic_rotation'), ('dead_bug', 'forearm_plank')),
    'legs': ('Ноги и таз', ('goblet_squat', 'box_squat', 'glute_bridge'), ('db_rdl', 'kb_deadlift', 'side_lying_abduction', 'step_up'), ('calf_raise',)),
    'flexibility': ('Подвижность', ('thoracic_rotation', 'chest_stretch'), ('hamstring_stretch', 'hip_flexor_stretch'), ('glute_stretch',)),
    'endurance': ('Выносливость', ('cycling', 'easy_walk', 'march'), ('dead_bug', 'calf_raise')),
    'core': ('Мышцы корпуса', ('dead_bug',), ('forearm_plank', 'side_plank'), ('bird_dog',)),
    'whole_body': ('Силовая подготовка', ('db_rdl', 'hip_thrust', 'glute_bridge'), ('cable_row', 'band_row', 'db_row', 'bird_dog'), ('db_press', 'incline_pushup', 'wall_pushup')),
}
TEXT_GOALS = (
    ('muscle_gain', r'мышечн\w*\s+масс|набор\w*\s+масс|сух\w*\s+масс|гипертроф|жим\w*\s+лежа'),
    ('glutes', r'ягодиц|\bпоп\w*\b'), ('core', r'\bпресс\w*|\bкор(?:а|ом)?\b|\bпланк'),
    ('back', r'\bспин\w*|подтягиван'), ('legs', r'\bног\w*'),
    ('flexibility', r'гибкост|растяжк|подвижност'), ('endurance', r'выносливост|пробежать'),
)
PLACE_FOCUS = {'gym': 'В зале', 'home': 'Дома', 'outdoors': 'На улице', 'pool': 'В бассейне', 'other': 'Другое место'}
HEALTH_MAIN_GROUPS = {
    'pull': ('chest_supported_row', 'cable_row', 'db_row', 'band_row'),
    'push': ('db_floor_press', 'db_press', 'wall_pushup'),
    'legs_front': ('leg_extension', 'chair_squat'),
    'legs_back': ('seated_leg_curl', 'glute_bridge'),
    'legs_hip': ('hip_abduction', 'side_lying_abduction'),
    'core': ('heel_slide', 'dead_bug', 'bird_dog'),
}
STRENGTH_GOALS = {
    'whole_body': frozenset(HEALTH_MAIN_GROUPS) - {'core'},
    'back': {'pull'}, 'glutes': {'legs_hip', 'legs_back'}, 'legs': {'legs_front', 'legs_back', 'legs_hip'}, 'core': {'core'},
}
HEALTH_DAY_GROUPS = (
    ('pull', 'legs_front', 'push', 'legs_hip', 'legs_back', 'core'),
    ('legs_back', 'legs_hip', 'legs_front', 'core', 'pull', 'push'),
    ('push', 'pull', 'legs_back', 'core', 'legs_front', 'legs_hip'),
)
HEALTH_GROUP_LABELS = {'pull': 'спина', 'push': 'жимовые движения', 'legs_front': 'мышцы ног',
                       'legs_back': 'задняя поверхность бедра', 'legs_hip': 'ягодицы', 'core': 'корпус'}


def stage_seconds(week, *, longer=True):
    target = session_time_limit(week)
    if not longer or target < 40:
        return 180, 120
    return min(540, target * 6), min(360, target * 4)


def preparation_sets(main, extended):
    if not extended:
        return []
    return [entry(key, 'warmup', 1, 8, 0, 0, 2)
            for key in main if BY_ID[key]['mode'] == 'reps'][:min(2, max(0, 10 - len(main)))]


def reserve_goals(profile):
    primary = profile['primary_goal']
    text = ' '.join(profile.get(key, '') for key in ('primary_goal_text', 'additional_goals_text', 'goal_outcome')).casefold().replace('ё', 'е')
    inferred = [goal for goal, pattern in TEXT_GOALS if re.search(pattern, text)] if primary == 'other' else []
    goals = [goal for goal in (primary, *profile.get('secondary_goals', []), *inferred) if goal != 'other']
    return list(dict.fromkeys('whole_body' if goal in ('muscle_gain', 'fat_loss') else goal for goal in goals)) or ['whole_body']


def reserve_sessions(week, offsets):
    profile = week['training_profile']
    places = weekly_places(profile, week.get('request_notes', ''))
    inventory = {key: items for key, items in equipment_by_place(profile).items() if key in places}
    catalogue = eligible(profile)
    goals = reserve_goals(profile)
    maximum = session_time_limit(week)
    limit = maximum * 60
    level = profile['level']
    activity = profile.get('activity', 'auto')
    explicit_sport = activity in ('swimming', 'running', 'cycling')
    strength_groups = set().union(*(STRENGTH_GOALS.get(goal, ()) for goal in goals))
    longer_strength = maximum >= 30 and bool(strength_groups) and not explicit_sport
    recent_main = [
        row['exercise_id'] for session in week.get('previous_plan', [])
        for row in (session.get('prescription') or {}).get('exercises', []) if row['phase'] == 'main'
    ]
    sessions = []
    for index, offset in enumerate(offsets):
        used_places = places[index % len(places):] + places[:index % len(places)]
        for place in used_places:
            available = {e['id'] for e in catalogue if place in exercise_places(e, inventory)}
            focus, *groups = FOCUS_BY_GOAL[goals[0]]
            if explicit_sport:
                focus, group = {'swimming': ('Плавание', ('crawl', 'long_crawl')),
                                'running': ('Ходьба и бег', ('easy_walk', 'treadmill_run', 'easy_run') if level == 'beginner' else ('treadmill_run', 'easy_run', 'easy_walk')),
                                'cycling': ('Велотренировка', ('cycling',))}[activity]
                groups = [group]
            else:
                groups = [*groups, *(group for goal in goals[1:] for group in FOCUS_BY_GOAL[goal][1:])]
            main = []
            for position, group in enumerate(groups):
                choices = [key for key in group if key in available and key not in main]
                if not choices:
                    continue
                if position == 0:
                    main.append(next((key for key in recent_main if key in choices), choices[0]))
                else:
                    main.append(choices[index % len(choices)])
            if longer_strength:
                # Add related movement patterns before including accessory variations of the same pattern.
                ordered = HEALTH_DAY_GROUPS[index % len(HEALTH_DAY_GROUPS)]
                for group in ordered:
                    if group not in strength_groups:
                        continue
                    keys = HEALTH_MAIN_GROUPS[group]
                    if not set(main).intersection(keys):
                        alternate = next((key for key in keys if key in available), None)
                        if alternate:
                            main.append(alternate)
                targets = set(goals)
                if 'whole_body' in targets:
                    targets.update(('legs', 'back', 'core', 'glutes', 'muscle_gain'))
                accessories = [item['id'] for item in catalogue if item['id'] in available and item['mode'] == 'reps'
                               and targets.intersection(item['targets'])]
                move_count = 6 if level == 'beginner' else 9 if maximum >= 75 else 8
                if accessories:
                    shift = index % len(accessories)
                    accessories = accessories[shift:] + accessories[:shift]
                main = list(dict.fromkeys([*main, *accessories]))[:move_count]
            if not main:
                continue
            if place == 'pool' and all(BY_ID[key]['activity'] == 'swimming' for key in main):
                increment = profile.get('distance_step_m') or profile.get('pool_length_m', 25)
                step = ((25 + increment - 1) // increment) * increment
                warmup_key = cooldown_key = 'easy_swim'
                if warmup_key not in available or step > (profile.get('continuous_distance_m') or 0):
                    continue
                warmup = entry(warmup_key, 'warmup', 3, 0, 0, 20, 2, step)
                cooldown = entry(cooldown_key, 'cooldown', 2, 0, 0, 20, 2, step)
                for block, minimum in ((warmup, 180), (cooldown, 75)):
                    while block.sets < 6 and seconds_for(block, profile) < minimum:
                        block.sets += 1
            else:
                step = 0
                warmup_seconds, cooldown_seconds = stage_seconds(week, longer=longer_strength)
                definitions = [BY_ID[key] for key in main]
                warmup = phase_exercise('warmup', definitions, available, warmup_seconds)
                cooldown = phase_exercise('cooldown', definitions, available, cooldown_seconds)
                if warmup is None or cooldown is None:
                    continue
            prepared = preparation_sets(main, longer_strength and maximum >= 60 and level != 'beginner')
            # A preparation set only belongs in the plan if its working exercise fits as well.
            budget = limit - seconds_for(warmup, profile) - seconds_for(cooldown, profile) - 45
            exercises = []
            for key in main:
                choices = ((3, 10, 30), (2, 8, 30), (1, 6, 20)) if longer_strength else ((2, 8, 30), (1, 6, 20), (1, 4, 10))
                for sets, reps, seconds in choices:
                    if key in ('cycling', 'easy_run', 'treadmill_run', 'easy_walk', 'march'):
                        seconds *= 8
                    compound = key in {'db_rdl', 'hip_thrust', 'cable_row', 'db_press', 'chest_supported_row',
                                       'box_squat', 'goblet_squat', 'supported_pullup'}
                    rest = (150 if maximum >= 75 and compound else 120) if longer_strength and BY_ID[key]['sides'] == 1 else 60
                    block = entry(key, 'main', sets, reps, seconds, rest if BY_ID[key]['mode'] == 'reps' else 30,
                                  4 if level == 'beginner' else 5, step)
                    cost = seconds_for(block, profile) + 45
                    cost += sum(seconds_for(item, profile) + 45 for item in prepared if item.exercise_id == key)
                    if cost <= budget:
                        exercises.append(block)
                        budget -= cost
                        break
            if exercises:
                used = {item.exercise_id for item in exercises}
                sessions.append(DetailedSession(day_offset=offset, title=focus,
                    focus=f'{PLACE_FOCUS[place]}: {focus.lower()}.',
                    reason='Стартовый объём по цели, уровню и доступному оборудованию.',
                    exercises=[warmup, *(item for item in prepared if item.exercise_id in used), *exercises, cooldown]))
                break
    return sessions


def relevant_strength_groups(profile):
    if profile.get('activity') in ('running', 'cycling', 'swimming'):
        return set()
    return STRENGTH_GOALS.get(reserve_goals(profile)[0], set())


def health_main_groups(exercise_ids):
    return [group for group, keys in HEALTH_MAIN_GROUPS.items() if not exercise_ids.isdisjoint(keys)]


def verify_health_plan_quality(week, sessions):
    profile = week['training_profile']
    relevant = relevant_strength_groups(profile)
    if not relevant:
        return
    primary = reserve_goals(profile)[0]
    main = [{row['exercise_id'] for row in session['prescription']['exercises'] if row['phase'] == 'main'}
            for session in sessions]
    groups = [set(health_main_groups(keys)) for keys in main]
    if any(not selection for selection in groups) or not any(selection & relevant for selection in groups):
        raise ValueError('Основная часть не соответствует силовой цели. Нужны конкретные упражнения по цели.')
    inventory = {place: set() for place in weekly_places(profile, week.get('request_notes', ''))}
    by_place = equipment_by_place(profile)
    allowed = set(week['health_review']['exercise_ids'])
    for exercise in eligible(profile):
        if exercise['id'] in allowed:
            for place in exercise_places(exercise, by_place):
                if place in inventory:
                    inventory[place].add(exercise['id'])
    if primary == 'whole_body':
        combined = set().union(*groups)
        if len(combined & relevant) < 2 or any(len(selection) < 2 for selection in groups):
            raise ValueError('Для силового плана на всё тело нужны несколько упражнений из разных групп в каждом занятии.')
    method = week.get('coach_method', '') + '\n' + week.get('request_notes', '')
    limit = session_time_limit(week)
    if (primary == 'whole_body' and profile['level'] != 'beginner' and week['health_review']['max_effort'] > 3
            and limit >= 25 and not re.search(r'(?:по |только )одн\w+ подход|\b1 подход\b', method, re.IGNORECASE)):
        for session, selection in zip(sessions, groups):
            plan = session['prescription']
            available_groups = health_main_groups(inventory.get(plan['place'], set()))
            count = min(3, len(available_groups))
            sets = sum(row['sets'] for row in plan['exercises']
                       if row['phase'] == 'main' and health_main_groups({row['exercise_id']}))
            if len(selection) < count or sets < 2 * count:
                raise ValueError(f'В силовом занятии недостаточно рабочего объёма. Подберите {count} разных движений и суммарно не меньше {2 * count} подходов.')
    repeats_requested = re.search(r'одинаков\w+ (?:состав|тренировк)|одну и ту же тренировку', method, re.IGNORECASE)
    if len(main) > 1 and all(keys == main[0] for keys in main[1:]) and not repeats_requested:
        places = {session['prescription']['place'] for session in sessions}
        alternatives = set().union(*(inventory.get(place, set()) for place in places))
        purposeful_ids = {key for keys in HEALTH_MAIN_GROUPS.values() for key in keys}
        if (alternatives & purposeful_ids) - main[0]:
            raise ValueError('Основная часть всех занятий совпадает. Распределите упражнения и акценты по дням.')


def reserve_health_sessions(week, offsets):
    profile = week['training_profile']
    places = weekly_places(profile, week.get('request_notes', ''))
    inventory = {key: items for key, items in equipment_by_place(profile).items() if key in places}
    review = week['health_review']
    allowed = set(review['exercise_ids'])
    catalogue = [item for item in eligible(profile) if item['id'] in allowed]
    priorities = [key for goal in reserve_goals(profile) for group in FOCUS_BY_GOAL[goal][1:] for key in group]
    relevant = relevant_strength_groups(profile)
    whole_body = reserve_goals(profile)[0] == 'whole_body'
    minutes = session_time_limit(week)
    longer_strength = minutes >= 40 and review['max_effort'] > 3 and bool(relevant)
    warmup_seconds, cooldown_seconds = stage_seconds(week, longer=longer_strength)
    near_target_seconds = duration_target(week)['near_target_minutes'] * 60
    sessions = []
    for index, offset in enumerate(offsets):
        for place in places[index % len(places):] + places[:index % len(places)]:
            available = {item['id'] for item in catalogue if place in exercise_places(item, inventory)}
            preferred = (*priorities, 'easy_walk', 'cycling', 'calf_raise', 'thoracic_rotation', 'chest_stretch', 'march')
            if profile.get('activity') in ('running', 'cycling', 'swimming'):
                preferred = [key for key in preferred if BY_ID[key]['activity'] == profile['activity']]
            if minutes < 7 or place == 'pool':
                continue
            if relevant:
                ordered = HEALTH_DAY_GROUPS[index % len(HEALTH_DAY_GROUPS)]
                ordered = sorted(ordered, key=lambda group: group not in relevant)
                main = [next((key for key in HEALTH_MAIN_GROUPS[group] if key in available), None) for group in ordered]
                main = [key for key in main if key]
                desired = (6 if longer_strength and index % 3 == 0 else 5 if longer_strength else
                           4 if whole_body and index % 3 == 0 else
                           2 if index % 3 == 1 and len(main) == 3 and review['max_effort'] <= 3 else 3)
                main = main[:desired]
                if not main or not relevant.intersection(health_main_groups(set(main))):
                    continue
                if longer_strength and minutes >= 60 and profile['level'] != 'beginner':
                    lower_accessories = ('glute_bridge', 'side_lying_abduction', 'seated_leg_curl')
                    if whole_body or relevant.intersection({'legs_back', 'legs_hip'}):
                        accessory = next((key for key in lower_accessories if key in available and key not in main), None)
                        if accessory:
                            main.append(accessory)
            else:
                main = [key for key in dict.fromkeys(preferred) if key in available][:2]
            definitions = [BY_ID[key] for key in main]
            warmup = phase_exercise('warmup', definitions, available, warmup_seconds)
            cooldown = phase_exercise('cooldown', definitions, available, cooldown_seconds)
            if warmup is None or cooldown is None:
                continue
            prepared = preparation_sets(main, longer_strength and minutes >= 60 and profile['level'] != 'beginner')
            budget = minutes * 60 - warmup_seconds - cooldown_seconds - 45
            blocks = []
            for key in main:
                if blocks and minutes * 60 - budget >= near_target_seconds:
                    break
                sets = review['max_sets'] if profile['level'] != 'beginner' else 2
                for count in range(sets, 0, -1):
                    seconds = min(45 if '_stretch' in key else 180, max(10, budget - 45))
                    rest = 120 if longer_strength and BY_ID[key]['sides'] == 1 else 75
                    block = entry(key, 'main', count, 10, seconds, rest if BY_ID[key]['mode'] == 'reps' else 20,
                                  review['max_effort'])
                    cost = seconds_for(block, profile) + 45
                    cost += sum(seconds_for(item, profile) + 45 for item in prepared if item.exercise_id == key)
                    if cost <= budget:
                        blocks.append(block)
                        budget -= cost
                        break
            if not blocks or (whole_body and relevant and len(blocks) < 2):
                continue
            groups = health_main_groups({block.exercise_id for block in blocks})
            used = {block.exercise_id for block in blocks}
            focus = ', '.join(HEALTH_GROUP_LABELS[group] for group in groups) or BY_ID[blocks[0].exercise_id]['name'].lower()
            name = f'Силовые · {focus}' if relevant else BY_ID[blocks[0].exercise_id]['name']
            sessions.append(DetailedSession(day_offset=offset, title=name,
                focus=f'{PLACE_FOCUS[place]}: {focus}.',
                reason='Рабочая часть подобрана по цели и инвентарю. Допустимость нагрузки проверяет тренер.',
                exercises=[warmup, *(item for item in prepared if item.exercise_id in used), *blocks, cooldown]))
            break
    return sessions


def entry(key, phase, sets, reps, seconds, rest, effort, distance=0):
    mode = BY_ID[key]['mode']
    return ExerciseSet(exercise_id=key, phase=phase, sets=sets, rest_seconds=rest, effort=effort,
                       repetitions=reps if mode == 'reps' else None,
                       work_seconds=seconds if mode == 'time' else None,
                       distance_m=distance if mode == 'distance' else None)
