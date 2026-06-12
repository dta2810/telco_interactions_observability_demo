#!/usr/bin/env python3
"""Create the Genie Space over the contact_center_observability schema (real AI-Functions pipeline).
Clone of build_genie.py but pointed at the gold/silver tables (AI inference vs ground truth + LLM-judge).
Genie Spaces API, serialized_space v2. Genie queries the gold tables directly (no metric view)."""
import os, sys, json, random
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.dirname(HERE))
from config import PROFILE, HOST, WAREHOUSE_ID, CATALOG, SCHEMA, GENIE_SPACE_ID  # noqa: E402
from databricks.sdk import WorkspaceClient  # noqa: E402

NS = f"{CATALOG}.{SCHEMA}"
def t(name): return f"{NS}.{name}"
def hid(): return "".join(random.choice("0123456789abcdef") for _ in range(32))
def sq(q): return {"id": hid(), "question": [q]}
def eq(q, sql): return {"id": hid(), "question": [q], "sql": [sql]}

tables = sorted([
    {"identifier": t("gold_interaction_fact"), "description": [
        "One row per contact-center interaction. gt_* = planted GROUND TRUTH; ai_* = inferred by AI Functions "
        "(ai_query) from the raw dialogue text only. gt_topics/ai_topics are ARRAYS of categories (multi-intent). "
        "gt_outcome/ai_outcome in (AI Resolved, Transfer to Human, Drop, Deflection). ai_summary = 1-2 sentence AI summary. "
        "ai_transfer_reason = free-text reason when transferred. topics_exact_match (bool), topic_recall (0-1), outcome_match (bool). sentiment from ai_analyze_sentiment."]},
    {"identifier": t("gold_enrichment_eval"), "description": ["AI-vs-ground-truth accuracy. field in (topic_set_exact, 'topic_recall (all topics found)', final_outcome); score is 0-1; n = count."]},
    {"identifier": t("gold_judge_eval"), "description": ["LLM-as-judge pass rates: judge label, pass_rate (0-1), n. (topic-set acceptability of misses + transfer-reason groundedness)."]},
    {"identifier": t("gold_review_queue"), "description": ["Interactions where the AI disagreed with ground truth (topic set or outcome)."]},
    {"identifier": t("silver_interactions"), "description": ["Per-interaction spoken dialogue (the AI's input) + ground truth + sentiment."]},
    {"identifier": t("bronze_events"), "description": [
        "Raw per-turn event log. Columns: interaction_id, event_seq (turn order), intent_position, actor (AVA/customer/tool), "
        "tool_called (signal_intent, confirm_lob_selection, confirm_account_selection, network_scan, device_scan, billing_lookup, "
        "payment_process, get_faq_answer, fallback, transfer_to_agent), tool_args, result, intent, text, outcome, outcome_subtype. "
        "Use this to see the STEPS the bot took before a transfer: filter to interactions with outcome='transfer to agent', "
        "take tool_called events with event_seq before the transfer event, excluding signal_intent/confirm_*/transfer_to_agent."]},
], key=lambda t: t["identifier"])

TEXT = (
    f"This space analyzes a telco contact-center virtual assistant (AVA), schema {SCHEMA}. "
    "The grain of gold_interaction_fact is ONE interaction. gt_* columns are the planted ground truth (what the bot's tools recorded); "
    "ai_* columns are what Databricks AI Functions (ai_query on Claude Sonnet 4.6) INFERRED from the raw dialogue text only. "
    "gt_outcome and ai_outcome are exactly one of: 'AI Resolved', 'Transfer to Human', 'Deflection' (continued on WhatsApp), 'Drop' (customer abandoned). "
    "gt_topics and ai_topics are ARRAYS of call-driver categories (Tech, Billing, Payment, Offers, FAQ, Sales, Churn) — a conversation may cover several (multi-intent); "
    "use explode() / array functions (e.g. SELECT topic FROM gold_interaction_fact LATERAL VIEW explode(gt_topics) t AS topic). "
    "ai_transfer_reason / gt_transfer_reason are the (open-text) reason the conversation escalated to a human. "
    "To group WHY a transfer happened, bucket the reason: 'customer requested' = asked for an agent up-front; "
    "'troubleshooting failed' / 'device issue unresolved' / 'persistent issue / repeat contact' = self-service didn't resolve; "
    "'remote reset failed' = a tool/remote action failed; 'network outage in area' = external outage; 'out-of-scope / fallback' = bot couldn't answer; "
    "billing/payment/offers/retention/sales reasons = needs human authority. "
    "Express all rates as percentages. For AI accuracy use gold_enrichment_eval (score is a 0-1 fraction); for judge quality use gold_judge_eval (pass_rate 0-1). "
    "ANSWER STYLE: be concise and lead with the answer. Do NOT restate, paraphrase, or echo the user's question, and do NOT start with phrases like 'You want to see…' / 'Quieres ver…'. "
    "Give the key finding and numbers in 1-3 sentences, then stop. Match the user's language (answer in Spanish if they asked in Spanish)."
)

GF = t("gold_interaction_fact")
examples = [
    eq("What percent of interactions end in a transfer to a human?",
       f"SELECT round(avg(CASE WHEN gt_outcome='Transfer to Human' THEN 1 ELSE 0 END)*100,1) AS transfer_pct FROM {GF}"),
    eq("What are the main reasons customers get transferred to a human?",
       f"SELECT gt_transfer_reason, count(*) AS transfers FROM {GF} WHERE gt_outcome='Transfer to Human' AND gt_transfer_reason IS NOT NULL GROUP BY 1 ORDER BY transfers DESC LIMIT 12"),
    eq("Which topics most often lead to a transfer to a human?",
       f"SELECT topic, count(*) AS transfers FROM {GF} LATERAL VIEW explode(gt_topics) t AS topic WHERE gt_outcome='Transfer to Human' GROUP BY topic ORDER BY transfers DESC"),
    eq("How accurate is the AI inference compared to ground truth?",
       f"SELECT field, round(score*100,1) AS pct, n FROM {t('gold_enrichment_eval')}"),
    eq("What is the LLM-judge pass rate?",
       f"SELECT judge, round(pass_rate*100,1) AS pass_pct, n FROM {t('gold_judge_eval')}"),
    eq("Break down outcomes overall",
       f"SELECT gt_outcome, count(*) AS interactions, round(count(*)*100.0/sum(count(*)) OVER (),1) AS pct FROM {GF} GROUP BY gt_outcome ORDER BY interactions DESC"),
    eq("What steps did the bot take before transferring to a human?",
       f"""WITH tr AS (SELECT interaction_id, min(CASE WHEN tool_called='transfer_to_agent' THEN event_seq END) AS xseq
            FROM {t('bronze_events')} GROUP BY interaction_id HAVING xseq IS NOT NULL),
          steps AS (SELECT b.tool_called, b.interaction_id FROM {t('bronze_events')} b JOIN tr USING(interaction_id)
            WHERE b.event_seq < tr.xseq AND b.tool_called NOT IN ('signal_intent','confirm_lob_selection','confirm_account_selection','transfer_to_agent') AND b.tool_called IS NOT NULL)
          SELECT tool_called AS step_before_transfer, count(DISTINCT interaction_id) AS transfers,
                 round(100.0*count(DISTINCT interaction_id)/(SELECT count(*) FROM tr),1) AS pct_of_transfers
          FROM steps GROUP BY tool_called ORDER BY transfers DESC"""),
    eq("Did the bot attempt self-service before transferring, or go straight to an agent?",
       f"""WITH t AS (SELECT DISTINCT interaction_id FROM {t('bronze_events')} WHERE outcome='transfer to agent'),
          flags AS (SELECT t.interaction_id, max(CASE WHEN b.tool_called IN ('network_scan','device_scan','billing_lookup','payment_process','get_faq_answer') THEN 1 ELSE 0 END) AS tried
            FROM {t('bronze_events')} b JOIN t USING(interaction_id) GROUP BY 1)
          SELECT CASE WHEN tried=1 THEN 'Tried self-service first' ELSE 'Straight to agent (no self-service)' END AS path,
                 count(*) AS transfers, round(100.0*count(*)/sum(count(*)) OVER (),1) AS pct FROM flags GROUP BY 1 ORDER BY transfers DESC"""),
]
samples = [
    sq("What percent of interactions transfer to a human, and why?"),
    sq("Which topics does the bot most often fail to resolve?"),
    sq("How accurate is the AI inference vs ground truth?"),
    sq("What is the LLM-judge pass rate?"),
    sq("Break down outcomes (AI Resolved / Transfer / Drop / Deflection)"),
    sq("Summarize what happened in a specific interaction"),
]

serialized = {
    "version": 2,
    "config": {"sample_questions": sorted(samples, key=lambda x: x["id"])},
    "data_sources": {"tables": tables},
    "instructions": {
        "text_instructions": [{"id": hid(), "content": [TEXT]}],
        "example_question_sqls": sorted(examples, key=lambda x: x["id"]),
    },
}

w = WorkspaceClient(profile=PROFILE)
me = w.current_user.me().user_name
EXISTING = os.environ.get("GENIE_V3_SPACE_ID", GENIE_SPACE_ID)  # empty in config -> create a new space
body = {"title": "Contact Center — Interaction Intelligence",
        "description": "NL analytics over the real pipeline: AI Functions inference vs ground truth + LLM-judge.",
        "warehouse_id": WAREHOUSE_ID, "serialized_space": json.dumps(serialized)}
if EXISTING:
    w.api_client.do("PATCH", f"/api/2.0/genie/spaces/{EXISTING}", body=body)
    sid = EXISTING; print("updated Genie space:", sid)
else:
    res = w.api_client.do("POST", "/api/2.0/genie/spaces", body={**body, "parent_path": f"/Users/{me}"})
    sid = res.get("space_id"); print("created Genie space:", sid)
print("URL:", f"{HOST}/genie/rooms/{sid}")
print(f"GENIE_SPACE_ID={sid}")
