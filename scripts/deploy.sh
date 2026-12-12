#!/bin/bash
# Auto-deploy on the hosting (cron, every 5 minutes):
#   */5 * * * * PY=/path/to/virtualenv/bin/python bash ~/tapo-heating-tracker/scripts/deploy.sh
# Pulls the latest code from GitHub; when something changed, installs new requirements
# and restarts the Passenger app.
set -e
cd "$(dirname "$0")/.."
old=$(git rev-parse HEAD)
git pull -q --ff-only
new=$(git rev-parse HEAD)
if [ "$old" != "$new" ]; then
  if git diff --name-only "$old" "$new" | grep -q "requirements-server.txt"; then
    "${PY:-python3}" -m pip install -q -r requirements-server.txt
  fi
  mkdir -p tmp && touch tmp/restart.txt
  echo "$(date '+%F %T') deployed $new"
fi
