#!/usr/bin/env bash
# Control script for the Conversation Explorer React app (Vite dev server on :5173).
# Usage:  ./run.sh start | stop | restart | status | data
#   start    install deps if needed + build data.json if missing + launch the dev server (logs -> /tmp/telco_obs_app.log)
#   stop     kill whatever serves :5173
#   restart  stop + start
#   status   UP / DOWN
#   data     (re)build public/data.json from the deployed schema (pulls AI fields from Databricks)
set -e
PORT=5173
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
LOG=/tmp/telco_obs_app.log

rebuild_data() {  # data.json comes from the tables + local journey derivation
  echo "Building public/data.json from the schema …"
  ( cd "$ROOT" && python3 build_app_data.py )
}

case "${1:-start}" in
  start)
    [ -d "$HERE/node_modules" ] || ( cd "$HERE" && npm install )
    [ -f "$HERE/public/data.json" ] || rebuild_data
    if lsof -ti:$PORT >/dev/null 2>&1; then echo "Already running -> http://localhost:$PORT/"; exit 0; fi
    ( cd "$HERE" && nohup npm run dev >"$LOG" 2>&1 & )
    sleep 3
    echo "Started -> http://localhost:$PORT/   (logs: $LOG)" ;;
  stop) lsof -ti:$PORT | xargs kill -9 2>/dev/null || true; pkill -f "vite" 2>/dev/null || true; echo "Stopped (:$PORT)." ;;
  restart) "$0" stop; sleep 1; "$0" start ;;
  status) lsof -ti:$PORT >/dev/null 2>&1 && echo "UP -> http://localhost:$PORT/" || echo "DOWN" ;;
  data) rebuild_data ;;
  *) echo "Usage: ./run.sh start|stop|restart|status|data"; exit 1 ;;
esac
