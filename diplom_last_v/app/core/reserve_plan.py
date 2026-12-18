"""Catalogue-based drafts for use when the model cannot return a usable plan."""

import re

from app.core.exercise_catalog import BY_ID, eligible, equipment_by_place, exercise_places, weekly_places
from app.core.training_program import DetailedSession, ExerciseSet, seconds_for


FOCUS_BY_GOAL = {
    'glutes': ('Ягодицы и корпус', ('hip_thrust', 'glute_bridge'), ('cable_kickback', 'band_abduction', 'side_lying_abduction'), ('dead_bug', 'forearm_plank')),
    'back': ('Спина и корпус', ('cable_row', 'band_row', 'db_row', 'bird_dog'), ('lat_pulldown', 'supported_pullup', 'thoracic_rotation'), ('dead_bug', 'forearm_plank')),
    'legs': ('Ноги и таз', ('goblet_squat', 'box_squat', 'glute_bridge'), ('db_rdl', 'kb_deadlift', 'side_lying_abduction'), ('calf_raise',)),
    'flexibility': ('Подвижность', ('thoracic_rotation', 'chest_stretch'), ('hamstring_stretch', 'hip_flexor_stretch'), ('glute_stretch',)),
    'endurance': ('Выносливость', ('cycling', 'easy_walk', 'march'), ('dead_bug', 'calf_raise')),
    'core': ('Мышцы корпуса', ('dead_bug',), ('forearm_plank',), ('bird_dog',)),
    'whole_body': ('Силовая подготовка', ('db_rdl', 'hip_thrust', 'glute_bridge'), ('cable_row', 'band_row', 'db_row', 'bird_dog'), ('db_press', 'incline_pushup', 'wall_pushup')),
}
TEXT_GOALS = (
    ('muscle_gain', r'мышечн\w*\s+масс|набор\w*\s+масс|сух\w*\s+масс|гипертроф|жим\w*\s+лежа'),
    ('glutes', r'ягодиц|\bпоп\w*\b'), ('core', r'\bпресс\w*|\bкор(?:а|ом)?\b|\bпланк'),
    ('back', r'\bспин\w*|подтягиван'), ('legs', r'\bног\w*'),
    ('flexibility', r'гибкост|растяжк|подвижност'), ('endurance', r'выносливост|пробежать'),
)
PLACE_FOCUS = {'gym': 'В зале', 'home': 'Дома', 'outdoors': 'На улице', 'pool': 'В бассейне', 'other': 'Другое место'}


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
    maximum = min(week['session_minutes'], week.get('hard_limits', {}).get('max_session_minutes', week['session_minutes']))
    limit = maximum * 60
    level = profile['level']
    activity = profile.get('activity', 'auto')
    explicit_sport = activity in ('swimming', 'running', 'cycling')
    sessions = []
    for index, offset in enumerate(offsets):
        used_places = places[index % len(places):] + places[:index % len(places)]
        for place in used_places:
            available = {e['id'] for e in catalogue if place in exercise_places(e, inventory)}
            focus, *groups = FOCUS_BY_GOAL[goals[0]]
            if explicit_sport:
                focus, group = {'swimming': ('Плавание', ('crawl', 'long_crawl')),
                                'running': ('Ходьба и бег', ('easy_walk', 'easy_run') if level == 'beginner' else ('easy_run', 'easy_walk')),
                                'cycling': ('Велотренировка', ('cycling',))}[activity]
                groups = [group]
            else:
                groups = [*groups, *(group for goal in goals[1:] for group in FOCUS_BY_GOAL[goal][1:])]
            main = list(dict.fromkeys(next((key for key in group if key in available), None) for group in groups))
            main = [key for key in main if key]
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
                warmup_key = next((key for key in ('march', 'shoulder_warmup', 'easy_walk') if key in available), None)
                cooldown_key = next((key for key in ('relax', 'easy_walk', 'shoulder_warmup') if key in available), None)
                if not warmup_key or not cooldown_key:
                    continue
                warmup = entry(warmup_key, 'warmup', 1, 0, 180, 0, 2)
                cooldown = entry(cooldown_key, 'cooldown', 1, 0, 120, 0, 2)
            budget = limit - seconds_for(warmup, profile) - seconds_for(cooldown, profile) - 45
            exercises = []
            for key in main:
                for sets, reps, seconds in ((2, 8, 30), (1, 6, 20), (1, 4, 10)):
                    if key in ('cycling', 'easy_run', 'easy_walk', 'march'):
                        seconds *= 8
                    block = entry(key, 'main', sets, reps, seconds, 60 if BY_ID[key]['mode'] == 'reps' else 30,
                                  4 if level == 'beginner' else 5, step)
                    cost = seconds_for(block, profile) + 45
                    if cost <= budget:
                        exercises.append(block)
                        budget -= cost
                        break
            if exercises:
                sessions.append(DetailedSession(day_offset=offset, title=focus,
                    focus=f'{PLACE_FOCUS[place]}: {focus.lower()}.',
                    reason='Стартовый объём по цели, уровню и доступному оборудованию.',
                    exercises=[warmup, *exercises, cooldown]))
                break
    return sessions


def reserve_health_sessions(week, offsets):
    profile = week['training_profile']
    places = weekly_places(profile, week.get('request_notes', ''))
    inventory = {key: items for key, items in equipment_by_place(profile).items() if key in places}
    allowed = set(week['health_review']['exercise_ids'])
    catalogue = [item for item in eligible(profile) if item['id'] in allowed]
    priorities = [key for goal in reserve_goals(profile) for group in FOCUS_BY_GOAL[goal][1:] for key in group]
    minutes = min(week['session_minutes'], week.get('hard_limits', {}).get('max_session_minutes', week['session_minutes']))
    sessions = []
    for index, offset in enumerate(offsets):
        for place in places[index % len(places):] + places[:index % len(places)]:
            available = {item['id'] for item in catalogue if place in exercise_places(item, inventory)}
            general = ('easy_walk', 'march', 'shoulder_warmup', 'relax')
            warmup = next((key for key in general if key in available), None)
            cooldown = next((key for key in ('relax', *general) if key in available), None)
            preferred = (*priorities, 'easy_walk', 'cycling', 'calf_raise', 'thoracic_rotation', 'chest_stretch', 'march')
            if profile.get('activity') in ('running', 'cycling', 'swimming'):
                preferred = [key for key in preferred if BY_ID[key]['activity'] == profile['activity']]
            main = next((key for key in preferred if key in available), None)
            if not (warmup and main and cooldown) or minutes < 7 or place == 'pool':
                continue
            blocks = [entry(warmup, 'warmup', 1, 0, 180, 0, 2),
                      entry(main, 'main', 1, 6, 30 if '_stretch' in main else min(180, 60 * minutes - 390), 0, 3),
                      entry(cooldown, 'cooldown', 1, 0, 120, 0, 2)]
            if sum(seconds_for(block, profile) for block in blocks) + 90 > minutes * 60:
                continue
            name = BY_ID[main]['name']
            sessions.append(DetailedSession(day_offset=offset, title=name,
                focus=f'{PLACE_FOCUS[place]}: лёгкая нагрузка в пределах указанного объёма.',
                reason='Вариант для тренера с учётом отмеченных ограничений и доступного инвентаря.', exercises=blocks))
            break
    return sessions


def entry(key, phase, sets, reps, seconds, rest, effort, distance=0):
    mode = BY_ID[key]['mode']
    return ExerciseSet(exercise_id=key, phase=phase, sets=sets, rest_seconds=rest, effort=effort,
                       repetitions=reps if mode == 'reps' else None,
                       work_seconds=seconds if mode == 'time' else None,
                       distance_m=distance if mode == 'distance' else None)
