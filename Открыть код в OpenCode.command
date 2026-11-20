#!/bin/bash
set -euo pipefail
repo_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
cd "$repo_dir"
if [[ ! -x "$HOME/.opencode/bin/opencode" ]]; then
  printf 'Официальный OpenCode CLI не найден в ~/.opencode/bin.\n'
  exit 1
fi
export PATH="$HOME/.opencode/bin:$PATH"
exec "$HOME/.opencode/bin/opencode" "$repo_dir"
