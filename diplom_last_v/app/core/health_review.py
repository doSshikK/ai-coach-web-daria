"""Conservative catalogue filtering for coach-only drafts with reported symptoms."""

import re


NO_LIMITATIONS = frozenset({
    'нет', 'без ограничений', 'без жалоб', 'ограничений нет', 'жалоб нет',
    'ограничений нет со слов спортсмена', 'нет ограничений', 'нет жалоб',
    'ограничений и жалоб нет', 'жалоб и ограничений нет', 'нет ограничений и жалоб', '-', '—',
})
SYMPTOM = re.compile(r'\b(?:болит|болят|бол[ьи]\w*|травм\w*|дискомфорт\w*|восстановлен\w* после операции)\b')
ALARM = re.compile(
    r'\b(?:бол[ьи]\w* (?:в груди|за грудиной)|давлен\w* в груди|потер\w* сознани\w*|обморок\w*|'
    r'головокруж\w*|онемен\w*|одышк\w* (?:в покое|при (?:ходьбе|легк\w* нагрузк\w*))|'
    r'лихорад\w*|высок\w* температур\w*|температур\w*\s+(?:38|39|40|41)\b|'
    r'резк\w* бол[ьи]\w*|сильн\w* бол[ьи]\w*|свеж\w* травм\w*|недавн\w* операц\w*|перелом\w*)\b'
)
REGIONS = {
    'плечевой пояс': (r'плеч|локот|локт|запяст|кист', {'shoulder_warmup', 'wall_pushup', 'band_row', 'bird_dog',
                       'dead_bug', 'thoracic_rotation', 'chest_stretch', 'cycling', 'march',
                       'db_floor_press', 'chest_supported_row', 'db_press'}),
    'спина': (r'поясниц|спин|позвоноч|крестц', {'glute_bridge', 'dead_bug', 'bird_dog', 'thoracic_rotation',
              'hamstring_stretch', 'cycling', 'band_row', 'side_lying_abduction', 'chair_squat', 'heel_slide'}),
    'ноги и таз': (r'колен|бедр|таз|голен|лодыж|стоп|щиколот', {'easy_walk', 'relax', 'march', 'calf_raise',
                   'glute_bridge', 'cycling', 'dead_bug', 'bird_dog', 'hamstring_stretch', 'side_lying_abduction',
                   'chair_squat', 'seated_leg_curl', 'leg_extension', 'hip_abduction', 'heel_slide'}),
}
REVIEW_EXERCISES = frozenset({
    'easy_walk', 'relax', 'march', 'shoulder_warmup', 'calf_raise', 'side_lying_abduction',
    'glute_bridge', 'dead_bug', 'wall_pushup', 'band_row', 'bird_dog', 'cycling',
    'thoracic_rotation', 'chest_stretch', 'hamstring_stretch', 'seated_leg_curl',
    'leg_extension', 'hip_abduction', 'chair_squat', 'heel_slide', 'db_floor_press', 'chest_supported_row', 'db_press',
})
TRIGGERS = {
    'плечевой пояс': (r'над головой|жим\w*\s+(?:сверху|вверх|стоя)|армейск\w*\s+жим',
                     'Вертикальные жимы и нагрузка над головой',
                     {'shoulder_warmup', 'bird_dog', 'dead_bug', 'thoracic_rotation', 'chest_stretch', 'march'}),
    'спина': (r'станов\w*|румынск\w*\s+тяг|наклон\w*\s+с\s+(?:весом|отягощени\w*)',
              'Становые тяги и наклоны с отягощением', {'bird_dog', 'dead_bug', 'thoracic_rotation', 'hamstring_stretch', 'band_row'}),
}
GENERAL_PAIN = re.compile(r'\b(?:в покое|постоянн\w*|люб\w* движен\w*|болит при ходьбе|после операц\w*)\b')


def symptom_text(value: str) -> str:
    text = value.casefold().replace('ё', 'е').strip()
    return re.sub(
        r'\b(?:без (?:боли|травм)|(?:боли|болей|травм|головокружени\w*|онемени\w*) (?:нет|не было)|'
        r'нет (?:боли(?: в груди)?|травм|головокружени\w*|онемени\w*)|не болит|не болят)\b',
        '', text,
    )


def assess_health(week: dict) -> dict | None:
    profile_limits = week.get('training_profile', {}).get('limitations', '')
    sources = []
    notes = [profile_limits, week.get('training_context', ''), week.get('request_notes', '')]
    notes.extend(item.get('notes', '') for item in week.get('training_log', []))
    for note in notes:
        clean = symptom_text(note)
        if clean.strip('.! ') not in NO_LIMITATIONS and (SYMPTOM.search(clean) or ALARM.search(clean)):
            sources.append((note, clean, False))
    rules = week['coach_rules']
    recovery_flag = any(item['fatigue'] >= rules['review_fatigue_at'] or item['sleep_quality'] <= rules['review_sleep_at']
                        for item in week['wellbeing_log'])
    for item in week['wellbeing_log']:
        if item.get('pain') or item.get('pain_location') or item.get('pain_intensity'):
            text = ' · '.join(filter(None, (item.get('pain', ''), item.get('pain_location', ''))))
            sources.append((text, symptom_text(text), (item.get('pain_intensity') or 0) >= 7))
    if not sources:
        if recovery_flag:
            return {'title': 'Самочувствие требует проверки тренером', 'notes': [], 'regions': [],
                    'hold': False, 'exercise_ids': sorted(REVIEW_EXERCISES), 'max_effort': 3, 'max_sets': 2}
        return None

    regions = set()
    blocked = set()
    triggers = set()
    broad = set()
    urgent = False
    unspecified = False
    for _, clean, severe in sources:
        urgent |= bool(severe or ALARM.search(clean))
        found = [region for region, (pattern, _) in REGIONS.items() if re.search(r'\b(?:' + pattern + r')', clean)]
        unspecified |= not found
        for region in found:
            regions.add(region)
            clauses = re.split(r'[.;\n]|,\s*(?=а\s|но\s|поясниц|спин|плеч)', clean)
            related = [clause for clause in clauses if re.search(r'\b(?:' + REGIONS[region][0] + r')', clause)]
            trigger = TRIGGERS.get(region)
            if (trigger and not GENERAL_PAIN.search(clean) and related
                    and all(re.search(trigger[0], clause) for clause in related)):
                triggers.add(trigger[1])
                blocked.update(trigger[2])
            else:
                broad.add(region)
                blocked.update(REGIONS[region][1])
    targeted = bool(triggers and not (broad or recovery_flag or unspecified or urgent))
    return {'title': 'Указана боль или травма. Требуется проверка тренером',
            'notes': list(dict.fromkeys(original for original, _, _ in sources if original)),
            'regions': sorted(regions), 'hold': urgent or unspecified, 'urgent': urgent,
            'triggers': sorted(triggers), 'exercise_ids': sorted(REVIEW_EXERCISES - blocked),
            'max_effort': 5 if targeted else 3, 'max_sets': 3 if targeted else 2}
