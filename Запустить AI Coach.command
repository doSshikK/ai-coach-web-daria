#!/bin/bash
set -euo pipefail

repo_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
app_dir="$repo_dir/diplom_last_v"
prepared_python="$repo_dir/../../work/tools/ai-coach-venv/bin/python"
project_python="$app_dir/.venv/bin/python"

if [[ -x "$prepared_python" ]]; then
  runtime="$prepared_python"
else
  if [[ ! -x "$project_python" ]]; then
    python3 -m venv "$app_dir/.venv"
  fi
  runtime="$project_python"
  if ! "$runtime" -c 'import fastapi, httpx, jinja2, python_multipart, uvicorn' >/dev/null 2>&1; then
    "$runtime" -m pip install -r "$app_dir/requirements.txt"
  fi
fi

cd "$app_dir"
printf 'AI Coach: http://127.0.0.1:8081/\nНажмите Ctrl+C, чтобы остановить кабинет.\n'
exec "$runtime" -m uvicorn app.webapp.product:app --host 127.0.0.1 --port 8081
