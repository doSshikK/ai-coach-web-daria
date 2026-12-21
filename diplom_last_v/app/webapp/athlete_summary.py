"""Attendance, recovery and measurement trends from the athlete's own records."""
from collections import Counter
from datetime import timedelta
from statistics import mean

from app.core.exercise_catalog import BY_ID
from app.core.measurement_review import measurement_findings
from app.webapp import product_store as store


def change(latest, earlier):
    return round(latest - earlier, 1)


def average_comparison(current, previous, field):
    values = [row[field] for row in current if row.get(field) is not None]
    earlier = [row[field] for row in previous if row.get(field) is not None]
    return {
        'average': round(mean(values), 1) if values else None,
        'delta': change(mean(values), mean(earlier)) if values and earlier else None,
        'count': len(values),
    }


def measurement_summary(db, athlete, start, end):
    history = store.measurement_series(db, athlete['id'])
    profile = athlete['training_profile'] or {}
    metrics = []
    for key, label in store.MEASUREMENT_LABELS.items():
        series = history[key]
        dates = sorted(day for day in series if day <= end)
        readings = [{'date': day.isoformat(), 'value': series[day]} for day in dates if day >= start]
        latest = dates[-1] if dates else None
        metric = {
            'label': label, 'unit': 'кг' if key == 'weight_kg' else 'см',
            'value': series[latest] if latest else profile.get(key),
            'date': latest.isoformat() if latest else None,
            'in_period': bool(readings), 'first': readings[0] if readings else None,
            'delta': None, 'state': None, 'count': len(readings),
        }
        if len(readings) >= 2:
            metric['delta'] = change(readings[-1]['value'], readings[0]['value'])
            metric['state'] = measurement_findings({key: readings})[0]['state']
        metrics.append(metric)
    return metrics


def athlete_summary(db, athlete, end, days):
    start = end - timedelta(days=days - 1)
    previous_start = start - timedelta(days=days)
    start_day, end_day = start.isoformat(), end.isoformat()
    athlete_id = athlete['id']
    schedule = db.execute(
        """SELECT w.date, w.title, w.minutes, l.status, l.date AS report_date
           FROM workouts AS w LEFT JOIN workout_logs AS l
             ON l.workout_id = w.id AND l.athlete_id = w.athlete_id AND l.date <= %s
           WHERE w.athlete_id = %s AND w.date BETWEEN %s AND %s
             AND w.publication_state IN ('legacy', 'sent')
           ORDER BY w.date DESC, w.id DESC""",
        (end_day, athlete_id, start_day, end_day),
    ).fetchall()
    counts = Counter()
    for item in schedule:
        if not item['status']:
            item['status'] = 'Сегодня без отчёта' if item['date'] == end_day else 'Без отчёта'
        counts[item['status']] += 1
    bounds = (athlete_id, previous_start.isoformat(), end_day)
    report_history = db.execute(
        """SELECT date, title, status, rpe, notes, workout_id, exercise_results FROM workout_logs
           WHERE athlete_id = %s AND date BETWEEN %s AND %s ORDER BY date DESC, id DESC""", bounds,
    ).fetchall()
    checkin_history = db.execute(
        """SELECT date, fatigue, sleep_quality, pulse, pain, pain_location, pain_intensity FROM checkins
           WHERE athlete_id = %s AND date BETWEEN %s AND %s ORDER BY date DESC""", bounds,
    ).fetchall()
    reports = [row for row in report_history if row['date'] >= start_day]
    for report in reports:
        for exercise in report['exercise_results']:
            exercise['label'] = exercise.get('name') or BY_ID.get(exercise['exercise_id'], {}).get('name', 'Упражнение')
    previous_reports = [row for row in report_history if row['date'] < start_day]
    checkins = [row for row in checkin_history if row['date'] >= start_day]
    previous_checkins = [row for row in checkin_history if row['date'] < start_day]
    complaints = [row for row in checkins if row['pain'] or row['pain_location'] or row['pain_intensity']]
    return {
        'start': start_day, 'end': end_day, 'days': days, 'schedule': schedule, 'counts': counts,
        'reports': reports, 'checkins': checkins, 'complaints': complaints,
        'extra_count': sum(row['workout_id'] is None and row['status'] != 'Пропущено' for row in reports),
        'high_fatigue': sum(row['fatigue'] >= athlete['fatigue_limit'] for row in checkins),
        'low_sleep': sum(row['sleep_quality'] <= athlete['sleep_limit'] for row in checkins),
        'effort': average_comparison(reports, previous_reports, 'rpe'),
        'fatigue': average_comparison(checkins, previous_checkins, 'fatigue'),
        'sleep': average_comparison(checkins, previous_checkins, 'sleep_quality'),
        'pulse': average_comparison(checkins, previous_checkins, 'pulse'),
        'measurements': measurement_summary(db, athlete, start, end),
    }
