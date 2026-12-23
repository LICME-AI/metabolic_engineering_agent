#!/usr/bin/env bash
set -euo pipefail

project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
conda_prefix="${METABOLIC_CONDA_PREFIX:-$project_root/../conda_envs/metabolic_agent_server}"
exec conda run --no-capture-output -p "$conda_prefix" python "$project_root/scripts/update_neo4j.py" "$@"
