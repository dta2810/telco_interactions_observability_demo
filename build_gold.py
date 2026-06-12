#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GOLD builder — derives the multi-intent Gold layer from data raw CSVs.
Adds the SEGMENT grain + domain-tagged transfer reasons.

Outputs (data/gold/):
  interaction_fact.csv   one row / interaction  (KPIs, final outcome, subtype, manner)
  segment_fact.csv       one row / SEGMENT       (intent->outcome per intent; multi-intent grain)
  journey_paths.csv      one row / distinct path (channel + step_1..step_K) -> Sankey stages
  transfer_reason.csv    subtype rollup with DOMAIN (Technical/Billing/Offers/...)
"""
import csv, os, collections

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, os.environ.get("CC_DATA", "data"))   # set CC_DATA=data to build the gold
OUT = os.path.join(SRC, "gold"); os.makedirs(OUT, exist_ok=True)

def load(name):
    with open(os.path.join(SRC, name)) as fp:
        return list(csv.DictReader(fp))

segs, inter_rows = load("segments.csv"), load("interactions.csv")
inter = {r["interaction_id"]: r for r in inter_rows}
by_int = collections.defaultdict(list)
for s in segs:
    by_int[s["interaction_id"]].append(s)
for k in by_int:
    by_int[k].sort(key=lambda s: int(s["intent_position"]))

# subtype -> domain
DOMAIN = {}
for d, subs in {
    "Technical": ["troubleshooting failed", "remote reset failed", "device issue unresolved",
                  "network outage in area", "persistent issue / repeat contact"],
    "Billing": ["billing dispute", "high bill / charge explanation", "refund / adjustment requires human"],
    "Payment": ["payment not reflected", "payment dispute"],
    "Offers": ["promo not applied", "wants better deal", "retention offer"],
    "Retention": ["retention (cancellation)"],
    "Sales": ["new service handoff"],
    "FAQ": ["out-of-scope / fallback"],
    "Customer requested": ["customer requested"],
}.items():
    for s in subs:
        DOMAIN[s] = d

OUT_DISPLAY = {"self-service resolved": "AI Resolved", "transfer to agent": "Transfer to Human",
               "drop": "Drop", "deflection": "Deflection"}

# raw tool -> canonical conversation STEP (matches the real dashboard vocabulary)
STEP_FROM_TOOL = {
    "network_scan": "proactive_check", "device_scan": "proactive_check",
    "billing_lookup": "resolution_lookup", "payment_process": "resolution",
    "get_faq_answer": "resolution_lookup", "fallback": "containment",
}

def dedup(seq):
    out = []
    for x in seq:
        if not out or out[-1] != x:
            out.append(x)
    return out

def write(name, rows):
    with open(os.path.join(OUT, name), "w", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)

# ---- segment_fact (segment grain) ----
seg_fact = []
for iid, slist in by_int.items():
    it = inter[iid]
    for s in slist:
        seg_fact.append({
            "interaction_id": iid, "channel": it["channel"], "market": it["market"],
            "started_at": it["started_at"], "intent_position": s["intent_position"],
            "intent": s["intent"], "intent_display": s["intent_display"], "category": s["category"],
            "tools_used": s["tools_used"], "did_auth": s.get("did_auth", "0"),
            "segment_outcome": OUT_DISPLAY.get(s["segment_outcome"], s["segment_outcome"]),
            "segment_outcome_subtype": s["segment_outcome_subtype"],
            "transfer_domain": DOMAIN.get(s["segment_outcome_subtype"], ""),
            "escalation_manner": s["escalation_manner"],
        })
write("segment_fact.csv", seg_fact)

# ---- interaction_fact ----
int_fact = []
for iid, slist in by_int.items():
    it = inter[iid]
    int_fact.append({
        "interaction_id": iid, "channel": it["channel"], "market": it["market"],
        "started_at": it["started_at"], "num_segments": it["num_segments"],
        "primary_intent": slist[0]["intent"], "primary_intent_display": slist[0]["intent_display"],
        "primary_category": slist[0]["category"],
        "final_outcome": OUT_DISPLAY.get(it["final_outcome"], it["final_outcome"]),
        "final_outcome_subtype": it["final_outcome_subtype"],
        "transfer_domain": DOMAIN.get(it["final_outcome_subtype"], ""),
        "resolved_then_escalated": it["resolved_then_escalated"],
    })
write("interaction_fact.csv", int_fact)

# ---- interaction_transcript (raw transcript + readable picker label) ----
trans = []
for iid, slist in by_int.items():
    it = inter[iid]
    disp = slist[0]["intent_display"]
    out = OUT_DISPLAY.get(it["final_outcome"], it["final_outcome"])
    label = f"{it['started_at'][:16]} · {it['channel']} · {disp} → {out} [{iid[:8]}]"
    trans.append({
        "conversation": label, "interaction_id": iid, "started_at": it["started_at"],
        "channel": it["channel"], "market": it["market"], "num_segments": it["num_segments"],
        "topics": it["intents"], "final_outcome": out,
        "final_outcome_subtype": it["final_outcome_subtype"], "transcript_raw": it["transcript_raw"],
    })
write("interaction_transcript.csv", trans)

# ---- transfer_reason (domain-tagged subtype rollup) ----
tr = collections.Counter()
for r in int_fact:
    if r["final_outcome"] == "Transfer to Human" and r["final_outcome_subtype"]:
        tr[(r["transfer_domain"] or "Other", r["final_outcome_subtype"], r["primary_category"])] += 1
write("transfer_reason.csv",
      [{"transfer_domain": d, "transfer_reason": s, "primary_category": c, "transfers": n}
       for (d, s, c), n in sorted(tr.items(), key=lambda x: -x[1])])

# ---- journey path sequence per interaction (Categoria -> Intent -> steps -> next topic -> outcome) ----
seqs = []   # (iid, channel, seq, it)
raw_tools_by_int = {}
maxlen = 0
for iid, slist in by_int.items():
    it = inter[iid]
    seq = []
    n = len(slist)
    for i, s in enumerate(slist, start=1):
        seq.append(s["category"])                                   # e.g. Billing
        seq.append(s["intent_display"])                             # e.g. General Billing Inquiry
        # canonical conversation steps (account_selection + tool->step), not raw tool names
        steps = (["account_selection"] if s.get("did_auth") == "1" else []) + \
                [STEP_FROM_TOOL.get(t, t) for t in s["tools_used"].split("|") if t]
        seq += dedup(steps)
        if i == n:                                                  # only the last segment terminates
            if s["segment_outcome"] == "self-service resolved":
                seq.append("✓ AI Resolved")
            elif s["segment_outcome"] == "drop":                    # abandonment (Drop Up/Mid/Down)
                seq.append(f"✖ {s['segment_outcome_subtype']}")
            elif s["segment_outcome"] == "deflection":              # routed to WhatsApp
                seq.append("WhatsApp (deflection)")
            else:                                                   # explicit human handoff, then the reason
                seq.append("Transfer to Human")
                seq.append(f"⇒ {s['segment_outcome_subtype']}")
        # intermediate (resolved) segments flow straight into the NEXT topic
    maxlen = max(maxlen, len(seq))
    raw_tools_by_int[iid] = "|".join(sorted({t for s in slist for t in s["tools_used"].split("|") if t}))
    seqs.append((iid, it["channel"], seq, it))

# journey_paths: AGGREGATED (overview Sankey) — one row per distinct path
agg = collections.Counter((c, tuple(sq)) for _, c, sq, _ in seqs)
rows = []
for (channel, seq), n in agg.items():
    row = {"channel": channel}
    for k in range(maxlen):
        row[f"step_{k+1}"] = seq[k] if k < len(seq) else ""
    row["sessions"] = n
    rows.append(row)
write("journey_paths.csv", rows)

# conversation_detail: PER-INTERACTION (filter by id -> Sankey + transcript share this) ----
detail = []
for iid, channel, seq, it in seqs:
    row = {"interaction_id": iid, "started_at": it["started_at"], "channel": channel,
           "num_segments": it["num_segments"], "topics": it["intents"],
           "final_outcome": OUT_DISPLAY.get(it["final_outcome"], it["final_outcome"]),
           "final_outcome_subtype": it["final_outcome_subtype"], "tools": raw_tools_by_int[iid],
           "transcript_raw": it["transcript_raw"]}
    for k in range(maxlen):
        row[f"step_{k+1}"] = seq[k] if k < len(seq) else ""
    row["sessions"] = 1
    detail.append(row)
write("conversation_detail.csv", detail)

print(f"segment_fact={len(seg_fact)}  interaction_fact={len(int_fact)}  "
      f"transfer_reasons={len(tr)}  paths={len(rows)} (max steps={maxlen})")
print("transfer by domain:", dict(collections.Counter(r['transfer_domain'] for r in int_fact
                                                       if r['final_outcome'] == 'Transfer to Human')))
