"""Создаёт PostgreSQL backup без передачи пароля в аргументах процесса."""
import argparse,os,subprocess,shutil
from pathlib import Path
from psycopg.conninfo import conninfo_to_dict
from app.webapp import product_store as store

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('output',type=Path);args=parser.parse_args()
    if args.output.exists():raise SystemExit('Файл уже существует; выберите другое имя резервной копии.')
    with store.connection() as db:
        major=int(db.execute('SHOW server_version_num').fetchone()['server_version_num'])//10000
    candidates=[Path(f'/opt/homebrew/opt/postgresql@{major}/bin/pg_dump'),Path(shutil.which('pg_dump') or '/nonexistent')]
    binary=next((p for p in candidates if p.exists()),None)
    if binary is None:raise SystemExit('Установите pg_dump версии вашего PostgreSQL.')
    cfg=conninfo_to_dict(store.database_url());env=os.environ.copy()
    for key,name in [('host','PGHOST'),('port','PGPORT'),('user','PGUSER'),('password','PGPASSWORD'),('dbname','PGDATABASE'),('options','PGOPTIONS')]:
        if key in cfg:env[name]=cfg[key]
    os.umask(0o077)
    subprocess.run([str(binary),'--format=custom','--file',str(args.output),'--no-password'],env=env,check=True)
    print('Резервная копия PostgreSQL сохранена.')
