"""One-use, additive upgrade of unchanged fictional demo profiles and future sessions."""
from datetime import date,timedelta
import json
import logging
import os
from pathlib import Path

from psycopg.types.json import Jsonb

from app.core.exercise_catalog import ACTIVITIES
from app.core.training_profile import TrainingProfile
from app.core.training_program import ProgramContent,materialize

SETTING='AI_COACH_SAMPLE_PROGRAM_UPGRADE'
FIXTURE=Path(__file__).parent/'fixtures/defense_programs_v2.json'
ORIGINAL=Path(__file__).parent/'fixtures/defense_team.json'


def upgrade(db):
    raw=os.environ.get(SETTING)
    if not raw:return
    try:
        config=json.loads(raw)
        if set(config)!={'coach_id','coach_login','base_date'} or type(config['coach_id']) is not int:
            raise ValueError()
        base=date.fromisoformat(config['base_date'])
        owner=db.execute("SELECT id,login,role FROM accounts WHERE id=%s FOR UPDATE",(config['coach_id'],)).fetchone()
        if not owner or owner['login']!=config['coach_login'] or owner['role']!='coach':raise ValueError()
    except (ValueError,TypeError,KeyError):
        raise RuntimeError('Владелец или настройка обновления демонстрационной команды не совпадает. Данные не изменены.') from None
    if not db.execute("SELECT to_regclass('sample_team_imports') AS present").fetchone()['present']:
        raise RuntimeError('Исходная демонстрационная команда не найдена. Данные не изменены.')
    old=json.loads(ORIGINAL.read_text());new=json.loads(FIXTURE.read_text())
    prior=db.execute('SELECT counts FROM sample_team_imports WHERE dataset_id=%s AND coach_id=%s',
                     (old['id'],owner['id'])).fetchone()
    if not prior:raise RuntimeError('Исходная демонстрационная команда не принадлежит этому тренеру.')
    db.execute('''CREATE TABLE IF NOT EXISTS sample_program_upgrades (
        dataset_id TEXT NOT NULL,coach_id BIGINT NOT NULL REFERENCES accounts(id),counts JSONB NOT NULL,
        upgraded_at TIMESTAMPTZ NOT NULL DEFAULT now(),PRIMARY KEY(dataset_id,coach_id))''')
    if db.execute('SELECT 1 FROM sample_program_upgrades WHERE dataset_id=%s AND coach_id=%s',(new['id'],owner['id'])).fetchone():return
    ids=prior['counts']['athlete_ids']
    if len(ids)!=len(old['people']) or len(new['people'])!=len(ids):raise RuntimeError('Состав демонстрационной команды изменился.')
    updated_profiles=updated_workouts=skipped=0
    from app.webapp.product_store import today
    for athlete_id,previous,revised in zip(ids,old['people'],new['people'],strict=True):
        if previous['key']!=revised['key']:raise RuntimeError('Порядок демонстрационных данных не совпадает.')
        athlete=db.execute('SELECT * FROM athletes WHERE id=%s AND coach_account_id=%s FOR UPDATE',(athlete_id,owner['id'])).fetchone()
        from app.webapp.product import ProfileForm
        expected=ProfileForm.model_validate(previous['profile']).model_dump()
        if not athlete or athlete['training_profile'] or not all(athlete.get(key)==expected[key] for key in previous['profile']):
            skipped+=1;continue  # Preserve any profile the user has edited since the initial import.
        profile=TrainingProfile.model_validate(revised['training_profile'])
        if profile.questions():raise RuntimeError('Неполная анкета в демонстрационном обновлении.')
        db.execute('''UPDATE athletes SET training_profile=%s,sport=%s,goal=%s,training_context=%s,coach_method=%s,
                      session_minutes=%s,ai_session_limit=%s WHERE id=%s''',
                   (Jsonb(profile.model_dump()),ACTIVITIES[profile.activity],revised['goal'],revised['training_context'],
                    revised['coach_method'],revised['session_minutes'],revised['session_minutes'],athlete_id))
        updated_profiles+=1
        week=dict(training_profile=profile.model_dump(),session_minutes=revised['session_minutes'],training_log=[],wellbeing_log=[],
                  hard_limits={'max_session_minutes':revised['session_minutes']})
        for index,offset in enumerate(previous['future_offsets']):
            day=(base+timedelta(days=offset)).isoformat();template=previous['templates'][index]
            if day<today().isoformat():continue
            row=db.execute('SELECT * FROM workouts WHERE athlete_id=%s AND date=%s FOR UPDATE',(athlete_id,day)).fetchall()
            if len(row)!=1:continue
            row=row[0]
            if (row['prescription'] or row['recovery_title'] or row['recovery_minutes'] is not None
                    or any(row[key]!=template[key] for key in ('title','minutes','instructions'))
                    or db.execute('SELECT 1 FROM workout_logs WHERE workout_id=%s',(row['id'],)).fetchone()):
                continue  # Preserve user edits and completed sessions; never alter history.
            fields=materialize(ProgramContent.model_validate(revised['programs'][index]),week)
            db.execute('UPDATE workouts SET title=%s,minutes=%s,instructions=%s,prescription=%s WHERE id=%s',
                       (fields['title'],fields['minutes'],fields['instructions'],Jsonb(fields['prescription']),row['id']))
            updated_workouts+=1
    counts=dict(profiles=updated_profiles,future_workouts=updated_workouts,edited_profiles_preserved=skipped)
    db.execute('INSERT INTO sample_program_upgrades(dataset_id,coach_id,counts) VALUES(%s,%s,%s)',(new['id'],owner['id'],Jsonb(counts)))
    logging.getLogger(__name__).warning('Fictional program upgrade completed once: %s',counts)
