#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Builds react-app/public/data.json for the React app that EMULATES the real customer dashboard.
Reads the Gold CSVs and emits:
  summary:        hero KPI, callDrivers, outcomeFunnel, dropBreakdown, topIntents, trends
  conversations:  sample (most recent) for the Conversation Explorer (id -> Sankey + transcript)
  aggregate:      positional node/link graph (Journey Flow Sankey)  [computed in JS too]
  legend:         colour code
Sources: data/gold/{interaction_fact,segment_fact,conversation_detail}.csv
"""
import csv, json, os, collections

HERE = os.path.dirname(os.path.abspath(__file__))
GOLD = os.path.join(HERE, os.environ.get("CC_GOLD", "data/gold"))   # set CC_GOLD=data/gold for the app
OUTDIR = os.path.join(HERE, "react-app", "public"); os.makedirs(OUTDIR, exist_ok=True)
SAMPLE = 600  # conversations exposed to the Explorer dropdown (summary uses ALL)

def load(name):
    with open(os.path.join(GOLD, name)) as fp:
        return list(csv.DictReader(fp))

ifact = load("interaction_fact.csv")
sfact = load("segment_fact.csv")
detail = load("conversation_detail.csv")
N = len(ifact)

PALETTE = {"channel": "#0B5394", "category": "#FFAB00", "intent": "#AB4057", "tool": "#8BCAE7",
           "resolved": "#00A972", "transfer": "#FF3621", "drop": "#919191", "deflect": "#26A69A"}
CATS = {"Tech", "Billing", "Payment", "Offers", "Churn", "Sales", "FAQ", "Retention"}
CAT_COLOR = {"Tech": "#FF6A3D", "Billing": "#FFAB00", "Payment": "#FF8A00", "Offers": "#8E7CC3",
             "FAQ": "#00A972", "Sales": "#8BCAE7", "Churn": "#E91E8C", "Retention": "#AB4057"}
OUTCOME_COLOR = {"AI Resolved": "#3C9A5F", "Transfer to Human": "#E0A93B",
                 "Deflection": "#4C8FD6", "Drop": "#E0594F", "Active Sessions": "#2E6FBA"}

def kind(node):
    if node in ("IVR", "WA"): return "channel"
    if "Transfer to Human" in node: return "transfer"
    if "WhatsApp" in node or node.startswith("→"): return "deflect"
    if node.startswith("✖") or "Drop" in node: return "drop"
    if node.startswith("✓"): return "resolved"
    if node.startswith("⇒"): return "transfer"
    if node in CATS: return "category"
    if node.islower() or "_" in node: return "tool"
    return "intent"

def color_for(node): return PALETTE[kind(node)]
def pct(n): return round(100.0 * n / N, 1) if N else 0.0

# ---------- summary ----------
# call drivers (by primary category)
cd = collections.Counter(r["primary_category"] for r in ifact)
call_drivers = [{"label": c, "count": n, "pct": pct(n), "color": CAT_COLOR.get(c, "#919191")}
                for c, n in cd.most_common()]

# outcome funnel
oc = collections.Counter(r["final_outcome"] for r in ifact)
funnel = [{"label": "Active Sessions", "sub": "Excluding No Input", "count": N, "pct": 100.0, "color": OUTCOME_COLOR["Active Sessions"]}]
for lbl, sub in [("AI Resolved", "Resolved by AI / automation"), ("Transfer to Human", "Escalated to live agent"),
                 ("Deflection", "Redirected to WhatsApp"), ("Drop", "Customer abandoned")]:
    funnel.append({"label": "All Drops" if lbl == "Drop" else lbl, "sub": sub,
                   "count": oc.get(lbl, 0), "pct": pct(oc.get(lbl, 0)), "color": OUTCOME_COLOR[lbl]})

# drop breakdown (Up/Mid/Down)
drops = [r for r in ifact if r["final_outcome"] == "Drop"]
dn = len(drops)
dc = collections.Counter(r["final_outcome_subtype"] for r in drops)
DROP_DESC = {
    "Drop Up": "Customer said what they needed but hung up before we could identify their account.",
    "Drop Mid": "Dropped during account selection or authentication — after stating their reason but before being verified.",
    "Drop Down": "Customer was already in a troubleshooting process but hung up before it finished.",
}
drop_break = [{"label": s, "desc": DROP_DESC.get(s, ""), "count": dc.get(s, 0),
               "pct": round(100.0 * dc.get(s, 0) / dn, 1) if dn else 0.0}
              for s in ["Drop Up", "Drop Mid", "Drop Down"]]

# top intents (segment grain): intent x outcome matrix
by_intent = collections.defaultdict(lambda: collections.Counter())
intent_key = {}
for s in sfact:
    d = s["intent_display"]; by_intent[d]["total"] += 1
    intent_key[d] = s["intent"]
    o, sub = s["segment_outcome"], s["segment_outcome_subtype"]
    if o == "AI Resolved": by_intent[d]["ai"] += 1
    elif o == "Transfer to Human": by_intent[d]["human"] += 1
    elif o == "Deflection": by_intent[d]["whatsapp"] += 1
    elif o == "Drop": by_intent[d][sub.replace(" ", "_").lower()] += 1   # drop_up/drop_mid/drop_down
top_intents = []
for d, c in sorted(by_intent.items(), key=lambda x: -x[1]["total"])[:12]:
    t = c["total"]
    top_intents.append({"intent": d, "key": intent_key[d], "total": t,
                        "ai": c["ai"], "human": c["human"], "whatsapp": c["whatsapp"],
                        "drop_up": c["drop_up"], "drop_mid": c["drop_mid"], "drop_down": c["drop_down"]})

# trends (daily, by outcome)
tr = collections.defaultdict(lambda: collections.Counter())
for r in ifact:
    day = r["started_at"][:10]; tr[day]["total"] += 1; tr[day][r["final_outcome"]] += 1
trends = [{"day": d, "total": c["total"], "ai": c["AI Resolved"], "transfer": c["Transfer to Human"],
           "drop": c["Drop"], "deflection": c["Deflection"]} for d, c in sorted(tr.items())]

summary = {"totalSessions": N, "callDrivers": call_drivers, "funnel": funnel,
           "dropBreakdown": drop_break, "totalDrops": dn, "topIntents": top_intents, "trends": trends}

# ---------- conversations sample (Explorer) ----------
seg_by_int = collections.defaultdict(list)
for s in sfact:
    seg_by_int[s["interaction_id"]].append(s)
step_cols = [c for c in detail[0] if c.startswith("step_")]
detail.sort(key=lambda r: r["started_at"], reverse=True)
convs = []
for r in detail[:SAMPLE]:
    seq = [r["channel"]] + [r[c] for c in step_cols if r[c]]
    convs.append({
        "id": r["interaction_id"], "started": r["started_at"], "channel": r["channel"],
        "topics": r["topics"], "outcome": r["final_outcome"], "subtype": r["final_outcome_subtype"],
        "numSegments": int(r["num_segments"]),
        "seq": seq, "colors": [color_for(n) for n in seq],
        "cats": sorted({n for n in seq if n in CATS}),
        "tools": [t for t in r.get("tools", "").split("|") if t],
        "intents": sorted({n for n in seq if kind(n) == "intent"}),
        "segments": [{"pos": int(x["intent_position"]), "intent": x["intent_display"], "cat": x["category"],
                      "tools": [t for t in x["tools_used"].split("|") if t], "auth": int(x.get("did_auth", "0")),
                      "outcome": x["segment_outcome"], "subtype": x["segment_outcome_subtype"]}
                     for x in sorted(seg_by_int.get(r["interaction_id"], []), key=lambda z: int(z["intent_position"]))],
        "transcript": r["transcript_raw"],
    })

legend = [
    {"kind": "Channel", "color": PALETTE["channel"]}, {"kind": "Category", "color": PALETTE["category"]},
    {"kind": "Intent", "color": PALETTE["intent"]}, {"kind": "Step", "color": PALETTE["tool"]},
    {"kind": "AI Resolved", "color": PALETTE["resolved"]}, {"kind": "Transfer", "color": PALETTE["transfer"]},
    {"kind": "Drop", "color": PALETTE["drop"]}, {"kind": "Deflection", "color": PALETTE["deflect"]},
]

out = os.path.join(OUTDIR, "data.json")
with open(out, "w") as fp:
    json.dump({"summary": summary, "conversations": convs, "legend": legend,
               "sampleSize": len(convs)}, fp, ensure_ascii=False)
print(f"wrote {out}  (N={N} sessions, {len(convs)} sample convs, {len(top_intents)} intents, {len(trends)} days)")
