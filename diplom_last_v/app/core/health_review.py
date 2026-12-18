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
                       'dead_bug', 'thoracic_rotation', 'chest_stretch', 'cycling', 'march'}),
    'спина': (r'поясниц|спин|позвоноч|крестц', {'glute_bridge', 'dead_bug', 'bird_dog', 'thoracic_rotation',
              'hamstring_stretch', 'cycling', 'band_row', 'side_lying_abduction'}),
    'ноги и таз': (r'колен|бедр|таз|голен|лодыж|стоп|щиколот', {'easy_walk', 'relax', 'march', 'calf_raise',
                   'glute_bridge', 'cycling', 'dead_bug', 'bird_dog', 'hamstring_stretch', 'side_lying_abduction'}),
}
REVIEW_EXERCISES = frozenset({
    'easy_walk', 'relax', 'march', 'shoulder_warmup', 'calf_raise', 'side_lying_abduction',
    'glute_bridge', 'dead_bug', 'wall_pushup', 'band_row', 'bird_dog', 'cycling',
    'thoracic_rotation', 'chest_stretch', 'hamstring_stretch',
})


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
    for item in week['wellbeing_log']:
        if item.get('pain') or item.get('pain_location') or item.get('pain_intensity'):
            text = ' · '.join(filter(None, (item.get('pain', ''), item.get('pain_location', ''))))
            sources.append((text, symptom_text(text), (item.get('pain_intensity') or 0) >= 7))
    if not sources:
        if any(item['fatigue'] >= rules['review_fatigue_at'] or item['sleep_quality'] <= rules['review_sleep_at']
               for item in week['wellbeing_log']):
            return {'title': 'Самочувствие требует проверки тренером', 'notes': [], 'regions': [],
                    'hold': False, 'exercise_ids': sorted(REVIEW_EXERCISES)}
        return None

    regions = set()
    allowed = set(REVIEW_EXERCISES)
    urgent = False
    unspecified = False
    for _, clean, severe in sources:
        urgent |= bool(severe or ALARM.search(clean))
        found = [region for region, (pattern, _) in REGIONS.items() if re.search(r'\b(?:' + pattern + r')', clean)]
        unspecified |= not found
        for region in found:
            regions.add(region)
            allowed.difference_update(REGIONS[region][1])
    return {'title': 'Указана боль или травма. Требуется проверка тренером',
            'notes': list(dict.fromkeys(original for original, _, _ in sources if original)),
            'regions': sorted(regions), 'hold': urgent or unspecified, 'urgent': urgent,
            'exercise_ids': sorted(allowed)}
