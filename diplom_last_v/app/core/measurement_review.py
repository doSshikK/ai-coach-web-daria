"""Use dated measurements as evidence and prepare a conservative coach review."""
from datetime import date
import math

from app.core.training_program import DetailedAdjustment, ExerciseSet, seconds_for


def measurement_findings(history):
    findings = []
    for metric, series in history.items():
        if not series:
            continue
        last = series[-1]
        earlier = series[0]
        elapsed = (date.fromisoformat(last['date']) - date.fromisoformat(earlier['date'])).days
        state = 'comparison' if elapsed else 'single'
        evidence = [earlier, last] if elapsed else [last]
        if len(series) >= 3 and elapsed >= 21 and all(row['value'] == last['value'] for row in series):
            state = 'plateau'
        if len(series) >= 3:
            before, repeat, last = series[-3:]
            first_change = repeat['value'] - before['value']
            confirmed_change = last['value'] - before['value']
            days = (date.fromisoformat(last['date']) - date.fromisoformat(before['date'])).days
            # Review thresholds in kg/cm, not clinical thresholds or automatic training instructions.
            threshold = 1.5 if metric == 'weight_kg' else 2
            if days <= 7 and abs(first_change) >= threshold and abs(confirmed_change) >= threshold and first_change * confirmed_change > 0:
                state, evidence = 'rapid', [before, repeat, last]
        findings.append({'metric': metric, 'state': state, 'evidence': evidence})
    return findings


def review_adjustment(week, findings):
    """Keep the original movements, with one small change in an unapproved draft."""
    completed = [log for log in week['training_log'] if log['status'] == 'Выполнено' and log.get('rpe') is not None]
    recovery = week['wellbeing_log']
    if len(completed) < 2 or not recovery:
        return None
    states = {metric['state'] for metric in findings}
    harder = completed[-1]['rpe'] >= 6 and completed[-1]['rpe'] > completed[0]['rpe']
    fresh = all(log['fatigue'] <= 5 and log['sleep_quality'] >= 6 for log in recovery)
    if 'rapid' in states and harder:
        field, amount = 'effort', -1
        reason = 'Повторные замеры изменились, а занятия стали тяжелее. Снизить усилие на один балл и перепроверить замеры.'
    elif 'plateau' in states and 'rapid' not in states and fresh and all(log['rpe'] <= 5 for log in completed):
        field, amount = 'repetitions', 1
        reason = 'Замеры стабильны несколько недель, занятия выполнялись с запасом. Добавить одно повторение в знакомом упражнении.'
    else:
        return None
    for session in week['current_plan']:
        prescription = session.get('prescription') or {}
        exercises = [
            ExerciseSet.model_validate({key: row[key] for key in ExerciseSet.model_fields if key in row})
            for row in prescription.get('exercises', [])
        ]
        for exercise in exercises:
            value = getattr(exercise, field)
            if exercise.phase == 'main' and value is not None and (value > 2 if amount < 0 else value < 15):
                profile = week['training_profile']
                before = seconds_for(exercise, profile)
                setattr(exercise, field, value + amount)
                room = session['minutes'] * 60 - prescription['estimated_seconds']
                excess = seconds_for(exercise, profile) - before - room
                if excess > 0:
                    breaks = exercise.sets - 1 + exercise.sets * (exercise.definition()['sides'] - 1)
                    reduction = math.ceil(excess / breaks) if breaks else 0
                    if not reduction or exercise.rest_seconds - reduction < 30:
                        setattr(exercise, field, value)
                        continue
                    exercise.rest_seconds -= reduction
                return DetailedAdjustment(
                    session_id=session['session_id'], title=('Правка: ' + session['title'])[:100],
                    focus=prescription['focus'], exercises=exercises, reason=reason,
                )
    return None
