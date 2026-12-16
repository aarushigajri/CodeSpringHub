#!/usr/bin/env bash
# Build the portal's pages into portal/dist (served by codespringhub-portal).
# Run once per install after `uv sync`, and again after changing anything in portal/.
# Exact package versions come from portal/package-lock.json (npm ci); node_modules is not committed.
set -euo pipefail
cd "$(dirname "$0")/../portal"
if ! command -v node >/dev/null || [ "$(node -p 'process.versions.node.split(".")[0]')" -lt 20 ]; then
  # The system Node on the cluster is too old; the module system has a current one.
  source /etc/profile.d/modules.sh 2>/dev/null || true
  module load nodejs/22.21.0
fi
npm ci --no-audit --no-fund
npm run build
echo "Built $(pwd)/dist"
