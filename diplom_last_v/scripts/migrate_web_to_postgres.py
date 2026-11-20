"""Переносит резервную копию старой базы в пустую PostgreSQL-базу из .env."""
import argparse,json
from pathlib import Path
from app.webapp.migrate_legacy import migrate

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path,help='Путь к остановленной SQLite-базе или её резервной копии')
    args=parser.parse_args()
    print(json.dumps(migrate(args.source),ensure_ascii=False))
