#!/bin/bash
set -euo pipefail
repo_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
cd "$repo_dir/diplom_last_v"
export PYTHONPATH=.
exec .venv/bin/python scripts/connect_ai.py
