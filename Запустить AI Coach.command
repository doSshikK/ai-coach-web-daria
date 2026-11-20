#!/bin/bash
set -euo pipefail

repo_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
app_dir="$repo_dir/diplom_last_v"
web_url='http://127.0.0.1:8081/'
prepared_python="$repo_dir/../../work/tools/ai-coach-venv/bin/python"
project_python="$app_dir/.venv/bin/python"

coach_is_running() {
  /usr/bin/curl --noproxy 127.0.0.1 --fail --silent --max-time 1 "${web_url}static/product.js" |
    /usr/bin/cmp -s "$app_dir/app/webapp/static/product/product.js" - &&
    /usr/bin/curl --noproxy 127.0.0.1 --fail --silent --max-time 3 "${web_url}health/ready" >/dev/null
}

open_cabinet() {
  if ! /usr/bin/open "$web_url"; then
    printf 'Откройте кабинет в браузере: %s\n' "$web_url"
  fi
}

if coach_is_running; then
  printf 'AI Coach уже запущен. Открываю кабинет: %s\n' "$web_url"
  open_cabinet
  exit 0
fi

if [[ -x "$prepared_python" ]]; then
  runtime="$prepared_python"
else
  if [[ ! -x "$project_python" ]]; then
    python3 -m venv "$app_dir/.venv"
  fi
  runtime="$project_python"
  if ! "$runtime" -c 'import fastapi, httpx, jinja2, python_multipart, uvicorn, psycopg' >/dev/null 2>&1; then
    if command -v uv >/dev/null 2>&1; then
      uv pip install --python "$runtime" -r "$app_dir/requirements.txt"
    else
      "$runtime" -m ensurepip --upgrade
      "$runtime" -m pip install -r "$app_dir/requirements.txt"
    fi
  fi
fi

cd "$app_dir"
export PYTHONPATH=.
"$runtime" scripts/ensure_web_database.py
printf 'AI Coach: %s\nНажмите Ctrl+C, чтобы остановить кабинет.\n' "$web_url"
launcher_pid=$$
(
  for ((attempt = 0; attempt < 50; attempt++)); do
    kill -0 "$launcher_pid" 2>/dev/null || exit 0
    if coach_is_running; then
      open_cabinet
      exit 0
    fi
    sleep .2
  done
) &
exec "$runtime" -m uvicorn app.webapp.product:app --host 127.0.0.1 --port 8081
