#!/usr/bin/env bash
# Local Genie API backend (FastAPI) for the Conversation Explorer app.
# Profile + Genie space id are read from config.yaml (single source of truth).
# Usage: ./run.sh start | stop | status
set -e
PORT=8765
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
LOG=/tmp/telco_obs_genie.log
cd "$ROOT"
export DATABRICKS_CONFIG_PROFILE=$(python3 -c "import sys;sys.path.insert(0,'.');from config import PROFILE;print(PROFILE)")
export GENIE_SPACE_ID=$(python3 -c "import sys;sys.path.insert(0,'.');from config import GENIE_SPACE_ID;print(GENIE_SPACE_ID)")

case "${1:-start}" in
  start)
    if [ -z "$GENIE_SPACE_ID" ]; then
      echo "GENIE_SPACE_ID is empty. Run:  python3 deploy/build_genie.py  then paste the printed id into config.yaml (genie.space_id)."; exit 1; fi
    if lsof -ti:$PORT >/dev/null 2>&1; then echo "Already running on :$PORT"; exit 0; fi
    ( cd "$ROOT" && nohup python3 -m uvicorn genie_backend.main:app --port $PORT >"$LOG" 2>&1 & )
    sleep 4
    echo "Backend on http://localhost:$PORT  (space $GENIE_SPACE_ID, profile $DATABRICKS_CONFIG_PROFILE, logs: $LOG)"
    curl -s http://localhost:$PORT/health && echo ;;
  stop) lsof -ti:$PORT | xargs kill -9 2>/dev/null || true; echo "Stopped (:$PORT)." ;;
  status) lsof -ti:$PORT >/dev/null 2>&1 && echo "UP :$PORT" || echo "DOWN" ;;
  *) echo "Usage: ./run.sh start|stop|status"; exit 1 ;;
esac
