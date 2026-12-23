#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
session_name="${METABOLIC_SERVER_SESSION:-metabolic-agent-server}"
conda_prefix="${METABOLIC_CONDA_PREFIX:-$project_root/../conda_envs/metabolic_agent_server}"
config_path="${METABOLIC_SERVER_CONFIG:-$project_root/configs/server.env}"
action="${1:-status}"

case "$action" in
  start)
    if tmux has-session -t "=$session_name" 2>/dev/null; then
      printf 'Session already exists: %s\n' "$session_name"
      exit 1
    fi
    conda_executable="$(command -v conda)"
    printf -v launch 'exec %q run --no-capture-output -p %q python %q --config %q' \
      "$conda_executable" "$conda_prefix" "$project_root/scripts/serve.py" "$config_path"
    tmux new-session -d -s "$session_name" -c "$project_root" "$launch"
    printf 'Started session: %s; startup log: %s\n' "$session_name" "$project_root/outputs/server/server.log"
    ;;
  stop)
    if tmux has-session -t "=$session_name" 2>/dev/null; then
      tmux send-keys -t "=$session_name:" C-c
      printf 'Sent graceful stop to %s\n' "$session_name"
    else
      printf 'Session is not running: %s\n' "$session_name"
    fi
    ;;
  status)
    if tmux has-session -t "=$session_name" 2>/dev/null; then
      printf 'Session is running: %s; verify readiness with /api/health\n' "$session_name"
    else
      printf 'Session is not running: %s\n' "$session_name"
      exit 1
    fi
    ;;
  *)
    printf 'Usage: bash scripts/server.sh {start|stop|status}\n' >&2
    exit 2
    ;;
esac
