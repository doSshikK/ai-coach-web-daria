"""Однократный перенос старого файла SQLite в пустую PostgreSQL-базу."""
import hashlib
import json
from pathlib import Path
import sqlite3

from psycopg import sql
from psycopg.types.json import Jsonb

from app.webapp import product_store as store

TABLES=('athletes','accounts','access_sessions','workouts','workout_logs','checkins','analyses')
DEFAULTS={'training_context':'','coach_method':'','sessions_per_week':3,'session_minutes':45,
          'ai_session_limit':None,'min_rest_days':0,'training_profile':{},'training_paused':False}


def canonical(rows):
    return json.dumps(sorted(rows,key=lambda row: json.dumps(row,sort_keys=True,ensure_ascii=False)),
                      ensure_ascii=False,sort_keys=True,separators=(',',':'))


def migrate(source: Path) -> dict:
    source=source.resolve(strict=True)
    source_hash=hashlib.sha256(source.read_bytes()).hexdigest()
    with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as old:
        old.row_factory=sqlite3.Row
        if old.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('В исходной базе нарушены связи. Перенос остановлен.')
        records={table:[dict(row) for row in old.execute(f'SELECT * FROM {table}')] for table in TABLES}
    coach_ids=[row['id'] for row in records['accounts'] if row['role']=='coach']
    for account in records['accounts']:
        account.setdefault('coach_method','')
    for athlete in records['athletes']:
        for key,value in DEFAULTS.items():
            athlete.setdefault(key,value)
        if athlete.get('coach_account_id') is None:
            if len(coach_ids)!=1:
                raise ValueError('Невозможно определить тренера существующего спортсмена.')
            athlete['coach_account_id']=coach_ids[0]
    for analysis in records['analyses']:
        analysis['result']=json.loads(analysis['result'])
    for entry in records['workout_logs']:
        entry.setdefault('submission_key',None)
        entry.setdefault('exercise_results',[])
    for checkin in records['checkins']:
        checkin.update(pain_location='', pain_intensity=None, pulse=None)
    for workout in records['workouts']:
        workout.setdefault('prescription',{})
        workout.setdefault('publication_state','legacy')
    counts={table:len(rows) for table,rows in records.items()}
    store.initialize()
    with store.connection() as db, store.write(db):
        db.execute('SELECT pg_advisory_xact_lock(4843470122)')
        prior=db.execute('SELECT counts FROM legacy_imports WHERE source_hash=%s',(source_hash,)).fetchone()
        if prior:
            return {'status':'already_imported','counts':prior['counts']}
        if any(db.execute(sql.SQL('SELECT 1 FROM {} LIMIT 1').format(sql.Identifier(table))).fetchone() for table in TABLES):
            raise ValueError('Целевая PostgreSQL-база содержит данные. Перенос не будет их перезаписывать.')
        db.execute('SET CONSTRAINTS ALL DEFERRED')
        for table,rows in records.items():
            for row in rows:
                values=[Jsonb(value) if key in ('result','training_profile','prescription','exercise_results') else value for key,value in row.items()]
                statement=sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(
                    sql.Identifier(table),sql.SQL(',').join(map(sql.Identifier,row)),
                    sql.SQL(',').join(sql.Placeholder() for _ in row),
                )
                db.execute(statement,values)
            migrated=db.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier(table))).fetchall()
            if canonical(rows)!=canonical(migrated):
                raise ValueError(f'Проверка переноса таблицы {table} не пройдена; транзакция отменена.')
            if rows and 'id' in rows[0]:
                db.execute(sql.SQL("SELECT setval(pg_get_serial_sequence(%s, 'id'), GREATEST(COALESCE(MAX(id),1),1), MAX(id) IS NOT NULL) FROM {}").format(sql.Identifier(table)),(table,))
        db.execute('INSERT INTO legacy_imports (source_hash,counts) VALUES (%s,%s)',(source_hash,Jsonb(counts)))
    return {'status':'imported','counts':counts}
