#!/usr/bin/env bash
# End-to-end deploy of the Telco Observability demo on the workspace configured in config.yaml.
#   1) generate synthetic data  2) build the medallion (Bronze->Silver->ai_query->Gold->judge)
#   3) create the Genie space   4) build the app data.json
# Then start the app + backend (see the printed next steps).
#
# Prereqs: edit config.yaml first (host, profile, warehouse_id, catalog).
#          databricks auth login --profile <your-profile>
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; cd "$HERE"
chmod +x genie_backend/run.sh react-app/run.sh 2>/dev/null || true

echo "==> 0/4  Python deps"
python3 -m pip install -q "databricks-sdk>=0.30" pyyaml "fastapi>=0.110" "uvicorn>=0.27" "httpx>=0.27" >/dev/null
python3 config.py   # prints the resolved workspace/catalog/schema — sanity check

N=$(python3 -c "import sys;sys.path.insert(0,'.');from config import N;print(N)")
if [ -f data/events.jsonl ]; then
  echo "==> 1/4  Using the bundled data/ dataset (delete data/ to regenerate from scratch)"
else
  echo "==> 1/4  Generate $N synthetic conversations -> data/"
  python3 generate.py "$N"
fi

echo "==> 2/4  Build the medallion on the SQL warehouse (Bronze -> Silver -> ai_query -> Gold -> judge)"
python3 deploy/deploy_pipeline.py all

echo "==> 3/4  Create / update the Genie space"
SID=$(python3 deploy/build_genie.py | tee /dev/tty | grep '^GENIE_SPACE_ID=' | cut -d= -f2)
if [ -n "$SID" ]; then
  sed -i '' 's|space_id: .*|space_id: "'"$SID"'"|' config.yaml 2>/dev/null || sed -i 's|space_id: .*|space_id: "'"$SID"'"|' config.yaml
  echo "    wrote genie.space_id=$SID into config.yaml"
fi

echo "==> 4/4  Build the app data.json from the schema"
python3 build_app_data.py

cat <<EOF

Done. Now start the two local services:

  ./genie_backend/run.sh start      # FastAPI Genie proxy  (:8765)
  cd react-app && ./run.sh start    # React app            (:5173)  -> http://localhost:5173/

(LATAM/profile token expired? -> databricks auth login --profile <your-profile>)
EOF
