"""Запускает на час локальное окно ввода ключа, скрытого от журнала и чата."""
import argparse
from pathlib import Path
import uvicorn
from app.core import llm_settings
from app.webapp.ai_setup import app,ENTRY_TOKEN

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file',type=Path)
    args=parser.parse_args()
    if args.env_file:llm_settings.ENV_PATH=args.env_file.resolve()
    print(f'Откройте на этом ноутбуке: http://127.0.0.1:8766/start/{ENTRY_TOKEN}',flush=True)
    uvicorn.run(app,host='127.0.0.1',port=8766,access_log=False,log_level='warning')
