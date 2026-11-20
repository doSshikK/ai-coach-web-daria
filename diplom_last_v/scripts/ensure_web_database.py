"""Проверяет PostgreSQL и при необходимости запускает уже установленную локальную службу."""
from pathlib import Path
import shutil,subprocess,time
import psycopg
from psycopg.conninfo import conninfo_to_dict
from app.webapp import product_store as store

if __name__=='__main__':
    try:
        url=store.database_url()
        config=conninfo_to_dict(url)
        try:
            with store.connection() as db:db.execute('SELECT 1')
        except psycopg.OperationalError:
            if config.get('host') not in ('127.0.0.1','localhost'):raise
            brew=shutil.which('brew') or '/opt/homebrew/bin/brew'
            if not Path(brew).exists():raise
            subprocess.run([brew,'services','start','postgresql@18'],check=True,stdout=subprocess.DEVNULL,timeout=30)
            for attempt in range(30):
                try:
                    with store.connection() as db:db.execute('SELECT 1')
                    break
                except psycopg.OperationalError:
                    if attempt==29:raise
                    time.sleep(.25)
        print('PostgreSQL: готово')
    except (RuntimeError,psycopg.Error,subprocess.SubprocessError):
        raise SystemExit('Не удалось подключиться к PostgreSQL. Проверьте службу и AI_COACH_DATABASE_URL в корневом .env. Пароль не выводится.')
