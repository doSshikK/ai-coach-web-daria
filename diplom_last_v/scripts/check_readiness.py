"""Проверяет шесть пунктов со слайда и PostgreSQL, не выводя ключей."""
import argparse,asyncio,json,shutil,subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from app.core.groq_api import probe
from app.core.llm_settings import settings
from app.webapp import product_store as store
from scripts.check_coach_golden import check as check_golden

ROOT=Path(__file__).resolve().parents[2]


async def check(output:Path):
    checks=[]
    def record(key,label,passed,note=''):
        checks.append({'key':key,'label':label,'passed':bool(passed),'note':note})
        print(f"{'PASS' if passed else 'FAIL'} {label}"+(f' · {note}' if note else ''),flush=True)
    try:
        with store.connection() as db:
            db.execute('SELECT version FROM web_schema_migrations WHERE version=1').fetchone()['version']
        postgres=True
    except Exception:postgres=False
    print(f"{'PASS' if postgres else 'FAIL'} PostgreSQL",flush=True)
    official=Path.home()/'.opencode/bin/opencode'
    executable=str(official) if official.is_file() else shutil.which('opencode')
    try:
        result=subprocess.run([executable,'run','--agent','plan','--format','json','--title','AI Coach readiness',
            'Не меняй файлы и не вызывай инструменты. Ответь одной короткой фразой, что ты готов.'],
            cwd=ROOT,capture_output=True,text=True,timeout=90)
        replies=[]
        for line in result.stdout.splitlines():
            try:
                event=json.loads(line)
                if event.get('type')=='text':replies.append(event.get('part',{}).get('text',''))
            except ValueError:pass
        record('opencode','OpenCode запускается и отвечает',result.returncode==0 and any(replies))
    except Exception:record('opencode','OpenCode запускается и отвечает',False,'Ответ не получен за время проверки.')
    result=subprocess.run(['git','rev-parse','--show-toplevel'],cwd=ROOT,capture_output=True,text=True)
    record('git','Папка проекта с Git создана',result.returncode==0 and Path(result.stdout.strip()).resolve()==ROOT)
    try:
        cfg=settings()
        if cfg.provider!='groq' or not cfg.api_key:raise ValueError('API is not configured')
        await probe(cfg)
        record('api_key','Ключ API лежит в .env и работает',True,'Получен настоящий ответ Groq.')
        api_ok=True
    except Exception:
        api_ok=False
        record('api_key','Ключ API лежит в .env и работает',False,'Подключите Groq через локальную форму.')
    passport=(ROOT/'AGENTS.md').read_text()
    fields=('ROLE','INPUT','DECISIONS','TOOLS','HANDOFF','OUTPUT')
    import re
    valid=all(re.search(rf'^## {field}\s*\n\s*\S',passport,flags=re.M) for field in fields)
    record('passport','Паспорт агента заполнен',valid and 'PostgreSQL' in passport)
    sample=json.loads((ROOT/'examples/coach-golden.json').read_text())
    count=len(sample.get('cases',[]))
    live_ok=True
    if api_ok:
        live_ok=await check_golden(output.with_name(output.stem+'-golden.json'))==0
    record('golden','3–5 примеров из золотого набора',3<=count<=5 and live_ok,
           f'{count} вымышленных примеров'+(' · живая проверка выполнена' if api_ok else ' · живая проверка ждёт ключ'))
    ignored=subprocess.run(['git','check-ignore','--quiet','.env'],cwd=ROOT).returncode==0
    tracked=subprocess.run(['git','ls-files','--error-unmatch','.env'],cwd=ROOT,capture_output=True).returncode==0
    record('gitignore','.env записан в .gitignore',ignored and not tracked)
    report={'checked_at':datetime.now(ZoneInfo('Asia/Yekaterinburg')).isoformat(),
            'postgresql_ready':postgres,'checks':checks,'all_passed':postgres and all(item['passed'] for item in checks)}
    output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(f"{sum(item['passed'] for item in checks)}/6; PostgreSQL: {'готов' if postgres else 'не готов'}",flush=True)
    return 0 if report['all_passed'] else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'readiness-result.json')
    raise SystemExit(asyncio.run(check(parser.parse_args().output)))
