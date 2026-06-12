#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build react-app/public/data.json pointed at the real pipeline:
  1. derive the journey/transcript/summary locally from data/ (the same conversations the schema ingested)
  2. PULL the AI-inferred fields + eval + judge from the Databricks schema contact_center_observability
  3. merge: each conversation gets `ai` (ai_topics/outcome/reason vs ground truth + match flags);
     summary gets `enrichment` (AI-vs-GT accuracy + LLM-judge pass rates)
So the app shows the real pipeline output (AI Functions inference) next to ground truth.
"""
import os, sys, json, time, subprocess
sys.path.insert(0, "deploy"); sys.path.insert(0, ".")
from config import CATALOG, SCHEMA, WAREHOUSE_ID, PROFILE  # noqa: E402
from databricks.sdk import WorkspaceClient  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
NS = f"{CATALOG}.{SCHEMA}"
DATA = os.path.join(HERE, "react-app", "public", "data.json")

# 1. local gold from data + base data.json (journey/transcript/summary)
env_data = dict(os.environ, CC_DATA="data")
subprocess.run([sys.executable, "build_gold.py"], check=True, env=env_data, cwd=HERE)
env_gold = dict(os.environ, CC_GOLD="data/gold")
subprocess.run([sys.executable, "build_app_json.py"], check=True, env=env_gold, cwd=HERE)

# 2. pull AI inference + eval + judge from the schema
w = WorkspaceClient(profile=PROFILE)
def q(stmt):
    r = w.statement_execution.execute_statement(statement=stmt, warehouse_id=WAREHOUSE_ID, wait_timeout="50s")
    while r.status.state.value in ("PENDING", "RUNNING"):
        time.sleep(2); r = w.statement_execution.get_statement(r.statement_id)
    if r.status.state.value != "SUCCEEDED":
        raise RuntimeError(r.status.state.value)
    return r.result.data_array or []

ai_rows = q(f"""SELECT interaction_id, to_json(ai_topics), ai_outcome, ai_transfer_reason,
                       to_json(gt_topics), gt_outcome, topics_exact_match, outcome_match, round(topic_recall,2),
                       sentiment, ai_summary
                FROM {NS}.gold_interaction_fact""")
ai = {r[0]: {"ai_topics": json.loads(r[1] or "[]"), "ai_outcome": r[2], "ai_reason": r[3] or "",
             "gt_topics": json.loads(r[4] or "[]"), "gt_outcome": r[5],
             "topics_match": str(r[6]).lower() == "true", "outcome_match": str(r[7]).lower() == "true",
             "topic_recall": float(r[8]), "sentiment": r[9], "summary": r[10] or ""} for r in ai_rows}

enr = q(f"SELECT field, score, n FROM {NS}.gold_enrichment_eval")
jud = q(f"SELECT judge, pass_rate, n FROM {NS}.gold_judge_eval")
enrichment = ([{"label": r[0], "score": round(float(r[1]) * 100, 1), "n": int(r[2]), "kind": "eval"} for r in enr] +
              [{"label": r[0], "score": round(float(r[1]) * 100, 1), "n": int(r[2]), "kind": "judge"} for r in jud])

# 3. merge into data.json
d = json.load(open(DATA))
for c in d["conversations"]:
    c["ai"] = ai.get(c["id"])
d["summary"]["enrichment"] = enrichment
d["source"] = f"{NS} (real pipeline: AI Functions + ground truth + LLM-judge)"
json.dump(d, open(DATA, "w"), ensure_ascii=False)
print(f"data.json now points at {NS}: {len(d['conversations'])} convs, AI fields on {sum(1 for c in d['conversations'] if c.get('ai'))}, enrichment metrics={len(enrichment)}")
