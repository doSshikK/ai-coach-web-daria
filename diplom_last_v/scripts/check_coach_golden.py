"""Живая проверка пяти вымышленных случаев через локальную Ollama."""
import argparse
import asyncio
from copy import deepcopy
from datetime import date
import json
from pathlib import Path

from app.core.coach_agent import build_report
from app.core.llm_settings import model_label


async def check(output: Path | None):
    specification = json.loads((Path(__file__).resolve().parents[2] / 'examples/coach-golden.json').read_text())
    results = []
    failed = False
    for case in specification['cases']:
        week = {**deepcopy(specification['base']), **deepcopy(case['override'])}
        try:
            response = await build_report(week, case['mode'])
            expected = case['expected']
            passed = response['status'] == expected['status']
            if 'source' in expected:
                passed &= response['source'] in ('groq','ollama') if expected['source']=='llm' else response['source']==expected['source']
            if 'sessions' in expected:
                passed &= len(response['draft_sessions']) == expected['sessions']
            if 'adjust_session_id' in expected:
                passed &= any(item['session_id'] == expected['adjust_session_id'] for item in response['draft_adjustments'])
            if expected.get('rest_day_between'):
                days = sorted(date.fromisoformat(item['date']) for item in response['draft_sessions'])
                passed &= all((later-earlier).days >= 2 for earlier,later in zip(days,days[1:]))
            if 'forbidden_title_token' in expected:
                passed &= all(expected['forbidden_title_token'] not in item['title'].lower() for item in response['draft_adjustments'])
            record = {'case':case['id'], 'passed':bool(passed), 'result':response}
        except Exception as error:
            passed = False
            record = {'case':case['id'], 'passed':False, 'error':str(error)}
        results.append(record)
        failed |= not passed
        print(f"{'PASS' if passed else 'FAIL'} {case['id']}: {case['name']}", flush=True)
    if output:
        output.write_text(json.dumps({'model':model_label(),'cases':results}, ensure_ascii=False, indent=2)+'\n')
    print(f"{sum(item['passed'] for item in results)}/{len(results)} · {model_label()}", flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Сохранить реальные ответы модели в JSON')
    raise SystemExit(asyncio.run(check(parser.parse_args().output)))
