#!/usr/bin/env python3
"""REAL medallion in a DEDICATED schema (contact_center_observability).
Reuses data/events.jsonl. Runs entirely on the SQL warehouse (read_files + ai_query).
MULTI-INTENT: ai_query returns the ARRAY of topic categories from the dialogue text -> scored vs ground truth
at topic-set grain (fixes the 'primary category' ambiguity). Outcome scored at interaction grain.
Usage: python3 deploy/deploy_pipeline.py [schema|bronze|silver|enrich|gold|judge|all]"""
import os, sys, io, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE); sys.path.insert(0, os.path.dirname(HERE))
from config import CATALOG, SCHEMA, MODEL, WAREHOUSE_ID, PROFILE, HOST  # noqa: E402
from databricks.sdk import WorkspaceClient  # noqa: E402

w = WorkspaceClient(profile=PROFILE)
NS = f"{CATALOG}.{SCHEMA}"     # dedicated schema (from config.yaml)
VOL = f"/Volumes/{CATALOG}/{SCHEMA}/raw"
step = sys.argv[1] if len(sys.argv) > 1 else "all"

def sql(stmt, timeout=900):
    r = w.statement_execution.execute_statement(statement=stmt, warehouse_id=WAREHOUSE_ID, wait_timeout="50s")
    t0 = time.time()
    while r.status.state.value in ("PENDING", "RUNNING"):
        if time.time() - t0 > timeout: raise TimeoutError("statement timeout")
        time.sleep(3); r = w.statement_execution.get_statement(r.statement_id)
    if r.status.state.value != "SUCCEEDED":
        raise RuntimeError(f"{r.status.state.value}: {getattr(r.status, 'error', None)}")
    return r

def show(r): return r.result.data_array if (r.result and r.result.data_array) else []

CAT_CASE = """CASE
  WHEN intent IN ('NLU_Internet_home','NLU_Internet_mobile','NLU_tv','K_phone_issues') THEN 'Tech'
  WHEN intent = 'NLU_billing' THEN 'Billing'
  WHEN intent IN ('NLU_request_make_payment','NLU_payment_claim') THEN 'Payment'
  WHEN intent = 'NLU_promotions_offers' THEN 'Offers'
  WHEN intent IN ('K_lend_payment_plan','K_Change_WiFi_Password','K_Stores_and_Schedules') THEN 'FAQ'
  WHEN intent = 'NLU_sales' THEN 'Sales'
  WHEN intent = 'NLU_disconnect_churn' THEN 'Churn' ELSE 'Other' END"""

# ---------------- SCHEMA + VOLUME + LANDING ----------------
if step in ("schema", "all"):
    sql(f"CREATE SCHEMA IF NOT EXISTS {NS} COMMENT 'real medallion (AI Functions inference vs ground truth)'")
    sql(f"CREATE VOLUME IF NOT EXISTS {NS}.raw")
    try: w.files.create_directory(VOL)
    except Exception: pass
    w.files.upload(f"{VOL}/events.jsonl", io.BytesIO(open(os.path.join(os.path.dirname(HERE), "data", "events.jsonl"), "rb").read()), overwrite=True)
    print(f"SCHEMA  {NS} + volume raw + events.jsonl uploaded")

# ---------------- BRONZE ----------------
if step in ("bronze", "all"):
    sql(f"""CREATE OR REPLACE TABLE {NS}.bronze_events AS
            SELECT * FROM read_files('{VOL}/events.jsonl', format => 'json', inferColumnTypes => true)""")
    n = show(sql(f"SELECT count(*), count(distinct interaction_id) FROM {NS}.bronze_events"))[0]
    print(f"BRONZE  bronze_events: {n[0]} events / {n[1]} interactions")

# ---------------- SILVER (dialogue + ground truth topics/outcome + sentiment) ----------------
if step in ("silver", "all"):
    sql(f"""CREATE OR REPLACE TABLE {NS}.silver_interactions AS
    WITH dlg AS (
      SELECT interaction_id,
             array_join(transform(array_sort(collect_list(struct(event_seq AS s,
                 (CASE WHEN actor='customer' THEN 'Customer: ' ELSE 'AVA: ' END || text) AS line))), x -> x.line), '  ') AS dialogue
      FROM {NS}.bronze_events WHERE text IS NOT NULL AND actor IN ('customer','AVA') GROUP BY interaction_id),
    gt AS (   -- ground-truth TOPIC SET (all categories discussed) — multi-intent aware
      SELECT interaction_id, array_sort(collect_set({CAT_CASE})) AS gt_topics,
             count(distinct intent_position) AS gt_num_topics
      FROM {NS}.bronze_events WHERE actor='customer' AND intent IS NOT NULL AND intent <> 'NLU_live_agent'
      GROUP BY interaction_id),
    go AS (
      SELECT interaction_id,
        CASE WHEN max(CASE WHEN outcome='transfer to agent' THEN 1 ELSE 0 END)=1 THEN 'Transfer to Human'
             WHEN max(CASE WHEN text LIKE '%hung up%' THEN 1 ELSE 0 END)=1 THEN 'Drop'
             WHEN max(CASE WHEN actor='customer' AND text LIKE '%WhatsApp%' THEN 1 ELSE 0 END)=1 THEN 'Deflection'
             ELSE 'AI Resolved' END AS gt_outcome,
        max(CASE WHEN outcome='transfer to agent' THEN outcome_subtype END) AS gt_transfer_reason
      FROM {NS}.bronze_events GROUP BY interaction_id)
    SELECT d.interaction_id, d.dialogue, gt.gt_topics, gt.gt_num_topics,
           go.gt_outcome, go.gt_transfer_reason, ai_analyze_sentiment(d.dialogue) AS sentiment
    FROM dlg d JOIN gt USING (interaction_id) JOIN go USING (interaction_id)""")
    n = show(sql(f"SELECT count(*), round(avg(gt_num_topics),2) FROM {NS}.silver_interactions"))[0]
    print(f"SILVER  silver_interactions: {n[0]} rows (avg {n[1]} topics/interaction)")

# ---------------- SILVER-ENRICHED (ai_query MULTI-INTENT from dialogue ONLY) ----------------
SCHEMA_JSON = ('{"type":"json_schema","json_schema":{"name":"cc","schema":{"type":"object","properties":'
               '{"topics":{"type":"array","items":{"type":"string","enum":["Tech","Billing","Payment","Offers","FAQ","Sales","Churn"]}},'
               '"final_outcome":{"type":"string","enum":["AI Resolved","Transfer to Human","Drop","Deflection"]},'
               '"transfer_reason":{"type":"string"},"summary":{"type":"string"}},'
               '"required":["topics","final_outcome","transfer_reason","summary"]}}}')
PROMPT = ("Analyze this telco contact-center transcript. Return: every distinct call-driver category the customer "
          "raised (a conversation may cover several topics); the FINAL outcome; a short transfer reason if it ended "
          "in a transfer to a human (else empty); and a concise 1-2 sentence SUMMARY of what happened across all "
          "topics. Use only what the transcript shows.\\n\\nTranscript:\\n")
if step in ("enrich", "all"):
    print("ENRICH  ai_query (Sonnet 4.6) multi-intent over 150 dialogues…")
    sql(f"""CREATE OR REPLACE TABLE {NS}.silver_enriched AS
            SELECT *,
                   from_json(ai_query('{MODEL}', CONCAT('{PROMPT}', dialogue),
                             responseFormat => '{SCHEMA_JSON}', failOnError => false).result,
                             'topics ARRAY<STRING>, final_outcome STRING, transfer_reason STRING, summary STRING') AS ai
            FROM {NS}.silver_interactions""", timeout=900)
    e = show(sql(f"SELECT sum(CASE WHEN ai IS NULL THEN 1 ELSE 0 END), count(*) FROM {NS}.silver_enriched"))[0]
    print(f"ENRICH  silver_enriched: {e[1]} rows, {e[0]} unparsed")

# ---------------- GOLD + ENRICHMENT EVAL (segment/topic grain) ----------------
if step in ("gold", "all"):
    sql(f"""CREATE OR REPLACE TABLE {NS}.gold_interaction_fact AS
      SELECT interaction_id, dialogue, sentiment, gt_topics, gt_num_topics, gt_outcome, gt_transfer_reason,
             array_sort(array_distinct(ai.topics)) AS ai_topics, ai.final_outcome AS ai_outcome,
             ai.transfer_reason AS ai_transfer_reason, ai.summary AS ai_summary,
             (array_sort(array_distinct(ai.topics)) = gt_topics) AS topics_exact_match,
             size(array_intersect(array_distinct(ai.topics), gt_topics)) / size(gt_topics) AS topic_recall,
             (ai.final_outcome = gt_outcome) AS outcome_match
      FROM {NS}.silver_enriched""")
    sql(f"""CREATE OR REPLACE TABLE {NS}.gold_enrichment_eval AS
      SELECT 'topic_set_exact' AS field, round(avg(CASE WHEN topics_exact_match THEN 1.0 ELSE 0 END),3) AS score, count(*) AS n FROM {NS}.gold_interaction_fact
      UNION ALL SELECT 'topic_recall (all topics found)', round(avg(topic_recall),3), count(*) FROM {NS}.gold_interaction_fact
      UNION ALL SELECT 'final_outcome', round(avg(CASE WHEN outcome_match THEN 1.0 ELSE 0 END),3), count(*) FROM {NS}.gold_interaction_fact""")
    sql(f"""CREATE OR REPLACE TABLE {NS}.gold_review_queue AS
      SELECT interaction_id, gt_topics, ai_topics, gt_outcome, ai_outcome, ai_transfer_reason, gt_transfer_reason
      FROM {NS}.gold_interaction_fact WHERE NOT topics_exact_match OR NOT outcome_match""")
    print("\nGOLD  gold_enrichment_eval — AI Functions vs ground truth (topic/segment grain):")
    for r in show(sql(f"SELECT field, score, n FROM {NS}.gold_enrichment_eval")):
        print(f"   {r[0]:32} {float(r[1])*100:.1f}%  (n={r[2]})")
    print("   by # topics:")
    for r in show(sql(f"SELECT gt_num_topics, round(avg(topic_recall),3), round(avg(CASE WHEN topics_exact_match THEN 1.0 ELSE 0 END),3), count(*) FROM {NS}.gold_interaction_fact GROUP BY 1 ORDER BY 1")):
        print(f"      {r[0]} topic(s): recall {float(r[1])*100:.0f}% · exact {float(r[2])*100:.0f}%  (n={r[3]})")

# ---------------- JUDGE (LLM-as-judge via ai_query) ----------------
JUDGE_SCHEMA = ('{"type":"json_schema","json_schema":{"name":"j","schema":{"type":"object","properties":'
                '{"acceptable":{"type":"boolean"},"rationale":{"type":"string"}},"required":["acceptable","rationale"]}}}')
if step in ("judge", "all"):
    print("\nJUDGE  ai_query LLM-as-judge (topic acceptability on misses + transfer-reason groundedness)…")
    sql(f"""CREATE OR REPLACE TABLE {NS}.gold_judge_topics AS
      SELECT interaction_id, gt_topics, ai_topics,
        from_json(ai_query('{MODEL}',
          CONCAT('You are a QA judge for a telco call-driver taxonomy (Tech, Billing, Payment, Offers, FAQ, Sales, Churn). ',
                 'Boundary cases are acceptable: a WiFi-password / device / connection question can reasonably be Tech OR FAQ; ',
                 'a payment claim can be Payment OR Billing. Given the transcript, is this PREDICTED set of topics ACCEPTABLE ',
                 '(covers what the customer actually raised, with no clearly-wrong topic)? Predicted: ', array_join(ai_topics, ', '),
                 '\\nTranscript:\\n', dialogue),
          responseFormat => '{JUDGE_SCHEMA}', failOnError => false).result, 'acceptable BOOLEAN, rationale STRING') AS j
      FROM {NS}.gold_interaction_fact WHERE NOT topics_exact_match""", timeout=900)
    sql(f"""CREATE OR REPLACE TABLE {NS}.gold_judge_reason AS
      SELECT interaction_id, ai_transfer_reason,
        from_json(ai_query('{MODEL}',
          CONCAT('Is this transfer reason GROUNDED in the transcript (supported by what actually happened)? ',
                 'Reason: ', ai_transfer_reason, '\\nTranscript:\\n', dialogue),
          responseFormat => '{JUDGE_SCHEMA}', failOnError => false).result, 'acceptable BOOLEAN, rationale STRING') AS j
      FROM {NS}.gold_interaction_fact WHERE ai_outcome='Transfer to Human' AND ai_transfer_reason <> ''""", timeout=900)
    sql(f"""CREATE OR REPLACE TABLE {NS}.gold_judge_eval AS
      SELECT 'topic_set_acceptable (of exact-match misses)' AS judge, round(avg(CASE WHEN j.acceptable THEN 1.0 ELSE 0 END),3) AS pass_rate, count(*) AS n FROM {NS}.gold_judge_topics
      UNION ALL SELECT 'transfer_reason_grounded', round(avg(CASE WHEN j.acceptable THEN 1.0 ELSE 0 END),3), count(*) FROM {NS}.gold_judge_reason""")
    print("JUDGE  gold_judge_eval:")
    for r in show(sql(f"SELECT judge, pass_rate, n FROM {NS}.gold_judge_eval")):
        print(f"   {r[0]:46} {float(r[1])*100:.1f}%  (n={r[2]})")
    # effective topic accuracy = exact matches + judge-acceptable misses
    eff = show(sql(f"""SELECT round((SELECT sum(CASE WHEN topics_exact_match THEN 1 ELSE 0 END) FROM {NS}.gold_interaction_fact)
                     + (SELECT sum(CASE WHEN j.acceptable THEN 1 ELSE 0 END) FROM {NS}.gold_judge_topics), 0)
                     / (SELECT count(*) FROM {NS}.gold_interaction_fact)"""))[0]
    print(f"   => effective topic accuracy (exact + judge-acceptable): {float(eff[0])*100:.1f}%")

print(f"\nSchema: {NS}")
