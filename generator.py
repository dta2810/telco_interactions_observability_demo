#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MULTI-INTENT, tool-call event-log generator (aligned to the customer's raw schema).
Outputs to data/, feeds the Gold tables.

Raw event-log columns mirror the customer input: tool_called · intent_position · intent · outcome · outcome_subtype.
An interaction is a sequence of SEGMENTS (intent_position 1..n); each segment is a topic with its own tool path
and segment outcome. The tools tell WHAT the agent did; intent_position gives the multi-intent ordering;
outcome_subtype is the (seeded, open) transfer-reason sub-category.

Usage:  python3 generator.py [N]   (default 200)
Outputs in data/: events.jsonl (landing), events.csv, segments.csv, interactions.csv
"""
import json, csv, random, os, sys
from datetime import datetime, timedelta

random.seed(42)
N = int(sys.argv[1]) if (len(sys.argv) > 1 and sys.argv[1].isdigit()) else 200
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data"); os.makedirs(OUT, exist_ok=True)

MARKETS = ["MKT-A", "MKT-B", "MKT-C", "MKT-D"]
CHANNELS = [("IVR", .62), ("WA", .38)]

# --- calibration knobs (tuned to targets.yaml: Transfer .702 / AI .189 / Drop .101 / Deflection .009) ---
DEFLECT_P = 0.009     # IVR-only, first segment -> ~0.9% overall
DROP_P = 0.10         # first segment -> ~10% overall
UPFRONT_P = 0.12      # customer demands a live agent before any self-service
RESOLVE_SCALE = 0.85  # global multiplier on per-topic resolve prob (calibrates AI-resolved vs transfer)

# topic: (intent, display, category, requires_auth, resolution_tools, resolve_prob)
TOPICS = [
    ("NLU_Internet_home", "Home Internet / WiFi Issue", "Tech", True, ["network_scan", "device_scan"], .55, 5),
    ("NLU_Internet_mobile", "Mobile Data Issue", "Tech", True, ["network_scan", "device_scan"], .55, 3),
    ("NLU_tv", "TV Service Issue", "Tech", True, ["network_scan"], .58, 2),
    ("K_phone_issues", "Phone Device Problems", "Tech", True, ["device_scan"], .50, 2),
    ("NLU_billing", "General Billing Inquiry", "Billing", True, ["billing_lookup"], .50, 4),
    ("NLU_request_make_payment", "Wants to Make a Payment", "Payment", True, ["payment_process"], .55, 2),
    ("NLU_payment_claim", "Payment Claim", "Payment", True, ["billing_lookup"], .30, 2),
    ("NLU_promotions_offers", "Promotions & Offers", "Offers", True, ["get_faq_answer"], .35, 3),
    ("K_lend_payment_plan", "Lend / Payment Plan", "FAQ", True, ["get_faq_answer"], .55, 1),
    ("K_Change_WiFi_Password", "Change WiFi Password", "FAQ", False, ["get_faq_answer"], .80, 2),
    ("K_Stores_and_Schedules", "Stores & Schedules", "FAQ", False, ["get_faq_answer"], .88, 2),
    ("NLU_sales", "New Service Inquiry", "Sales", False, [], .10, 2),
    ("NLU_disconnect_churn", "Disconnect / Cancel", "Churn", True, [], .10, 2),
]
KEYS = [t[0] for t in TOPICS]; FREQ = [t[6] for t in TOPICS]; BY = {t[0]: t for t in TOPICS}

def pick(x): return random.choice(x)

# customer opening lines per intent (varied)
OPEN = {
    "NLU_Internet_home": ["My home internet has been down since this morning.", "My WiFi keeps cutting out every few minutes and I work from home.", "I've got no internet at home at all right now."],
    "NLU_Internet_mobile": ["I have no mobile data at all today.", "My phone shows LTE but nothing actually loads.", "Data stopped working as soon as I got home."],
    "NLU_tv": ["My TV box just shows 'no signal'.", "All my channels are frozen on a loading screen.", "The TV service hasn't worked since last night."],
    "K_phone_issues": ["My phone won't connect to the network.", "My calls keep dropping on this handset.", "My phone isn't registering on the network at all."],
    "NLU_billing": ["There's a charge on my bill I don't recognize.", "My bill is way higher than usual this month.", "Can you explain a fee on my latest invoice?"],
    "NLU_request_make_payment": ["I'd like to make a payment on my account.", "I need to pay my bill today before it's due.", "Can I pay off my outstanding balance now?"],
    "NLU_payment_claim": ["I paid two days ago but it's still not showing.", "My payment hasn't been reflected on the account.", "I already paid but you're still showing a balance."],
    "NLU_promotions_offers": ["A promo I was offered isn't applied to my bill.", "Can I get a better deal on my current plan?", "I saw a promotion but it's not on my account."],
    "K_lend_payment_plan": ["Can I set up a payment plan?", "I need a bit more time to pay — any options?", "Do you offer installment plans for the balance?"],
    "K_Change_WiFi_Password": ["How do I change my WiFi password?", "I want to reset my home network password.", "Can you help me change my WiFi password?"],
    "K_Stores_and_Schedules": ["Where's the nearest store to me?", "What are your branch hours today?", "Is the downtown store open right now?"],
    "NLU_sales": ["I'd like to sign up for a new service.", "I'm interested in adding another line.", "What plans do you have for new customers?"],
    "NLU_disconnect_churn": ["I want to cancel my service.", "I'd like to disconnect my account.", "I'm thinking of leaving — how do I cancel?"],
}
GREETING = ["Hi, you're speaking with AVA. How can I help you today?", "Hello, this is AVA. What can I do for you?", "Hi there, AVA here — how can I help?"]
ACK = ["Got it — that's a {disp}. Let me take a look.", "Thanks, I can help with your {disp}. One moment.", "Understood, {disp}. Let me pull up your details."]
CONFIRM_LOB = "First, is this for your home services or your mobile line?"
LOB_ANSWER = ["Home services.", "Mobile, please.", "It's my home account."]
CONFIRM_ACCT = "Thanks — confirming the account ending {acct}… verified."
TOOL_TEXT = {"network_scan": "Running a line check on your connection now…", "device_scan": "Checking your device status on the network…",
             "billing_lookup": "Pulling up your latest invoice…", "payment_process": "Starting the payment on your balance…",
             "get_faq_answer": "Let me check our knowledge base for that…"}
FIND = {
    "NLU_Internet_home": ["I ran a line check — there's elevated packet loss on your node. I've pushed a remote reset to your router; give it about a minute.", "Your modem is online but the downstream signal is weak. I re-provisioned the port remotely.", "There's a confirmed outage in your area (zone 14) — our crews are already working on it."],
    "NLU_Internet_mobile": ["Your SIM dropped off the LTE band in your area. I re-registered it on the network just now.", "I'm seeing weak coverage at your location; I've refreshed your data session remotely."],
    "NLU_tv": ["Your TV box lost sync with the signal. I've sent a remote refresh to the box.", "There's a provisioning glitch on your TV service; I re-pushed the channel lineup."],
    "K_phone_issues": ["Your handset wasn't registering on the network — I re-provisioned it remotely.", "I refreshed your device's network profile; it should reconnect shortly."],
    "NLU_billing": ["I pulled up your invoice — the extra charge is a one-time premium-content fee from the 3rd.", "I see a pro-rated charge from your recent plan change; that's what raised the total this month."],
    "NLU_request_make_payment": ["I've started the payment for your outstanding balance and I'm confirming the transaction now."],
    "NLU_payment_claim": ["I checked your ledger — the payment was initiated but it hasn't posted to the account yet."],
    "NLU_promotions_offers": ["I checked your eligibility — the promo you mentioned applies to new lines only.", "I see the offer in our catalog but it isn't attached to your current plan."],
    "K_lend_payment_plan": ["I found our installment options — you can split the balance over three months."],
    "K_Change_WiFi_Password": ["Here's how: open your router admin at 192.168.1.1, go to Wireless settings, and set a new password.", "You can change it in the MyAccount app under WiFi settings — happy to walk you through it."],
    "K_Stores_and_Schedules": ["The nearest store is on Main St, open today until 6 PM.", "Our downtown branch is open 9 AM–7 PM on weekdays."],
}
FIND_DEFAULT = ["Here's what I'm seeing on your account…"]
VERIFY = ["Can you check on your end now?", "Does that look resolved for you?", "Give it a moment and let me know if it's working."]
HAPPY = ["That worked — thank you!", "Oh great, it's back now. Thanks!", "Perfect, that fixed it.", "Yes, all good now — I appreciate it."]
FRUSTRATED = ["That still hasn't fixed it — I'd rather talk to a person.", "This is the second time I'm contacting you about this. Can I speak to an agent?", "I don't think this is resolved. Please connect me to someone.", "Honestly, this is frustrating — can you put me through to a human?"]
UPFRONT_LINE = ["I'd just like to speak to a live agent, please.", "Can you connect me to a real person?", "I don't want the bot — please put me through to an agent."]
ROUTING = "Of course — let me route you to a live agent."
TRANSFER_LINE = ["Connecting you with a specialist now. Please hold.", "I'm transferring you to an agent who can help further — one moment.", "Putting you through to a live agent now. Thanks for your patience."]
KB_SEARCH = "Let me search our knowledge base for that…"
KB_FAIL = "I'm sorry, I couldn't find a confident answer for that one."
DEFLECT_AGENT = "You'll get faster help on WhatsApp — I'm sending a secure link to your number now."
DEFLECT_CUST = "Okay, I'll continue on WhatsApp."
DROP_UP = "[caller hung up before the account was identified]"
DROP_MID = "[caller hung up during account verification]"
DROP_DOWN = "[caller hung up during troubleshooting]"
ANYTHING_ELSE = "Is there anything else I can help you with?"
CLOSE_AGENT = "Thanks for contacting us — have a great day!"

# --- agentic tool layer (mirrors a real agentic assistant's schema: tool args + RESULT(SUCCESS) + agent_instruction) ---
TOPIC_PHRASE = {
    "NLU_Internet_home": "your home connection", "NLU_Internet_mobile": "your mobile data",
    "NLU_tv": "your TV service", "K_phone_issues": "your phone", "NLU_billing": "your bill",
    "NLU_request_make_payment": "your payment", "NLU_payment_claim": "your payment",
    "NLU_promotions_offers": "your offer", "K_lend_payment_plan": "a payment plan",
    "K_Change_WiFi_Password": "your WiFi password", "K_Stores_and_Schedules": "store information",
    "NLU_sales": "a new service", "NLU_disconnect_churn": "your account",
}
EMPATHY = ["I understand you're having trouble with {ph}. Let me help you with that.",
           "I'm sorry to hear about {ph} — let me look into it for you.",
           "Thanks for letting me know about {ph}. I'll take care of it."]
NEUTRAL_ACK = ["Sure, I can help with that.", "Happy to help with that.", "Of course — let me look into that for you."]
PROBLEM_CATS = {"Tech", "Billing", "Payment"}   # empathy lines only for actual problems; others get a neutral ack
LOB_Q = "To help you better, could you please tell me if you need help with your mobile services or your home services?"
LOB_SET = "Sure! Let me get that set up for you."
ACCT_INTRO = "Now I need to identify your account."
ACCT_NOTFOUND = "I couldn't find any account associated with your number. Could you please provide the account number you want to work with?"
ACCT_CUST = ["OK", "sure", "ok one sec", "alright"]
LOB_OF = {"NLU_Internet_home": "FIXED", "NLU_Internet_mobile": "MOBILE", "NLU_tv": "FIXED", "K_phone_issues": "MOBILE"}
SVC_TEXT = {"FIXED": "home services", "MOBILE": "mobile services"}
LOB_SAY = {"FIXED": ["home services", "home", "my home account"], "MOBILE": ["mobile services", "mobile", "my mobile line"]}

R_SIGNAL_AUTH = '{"status": "success", "agent_instruction": "(re)start the line of business selection process. Do NOT use the previous selection. Make sure of calling the tool \'confirm_lob_selection\' once the user has made a selection to confirm it."}'
R_SIGNAL_NOAUTH = '{"status": "success", "agent_instruction": "answer the user\'s question directly using the knowledge base; no account selection is required."}'
def R_LOB(lob): return ('{"status": "success", "selected_lob": "%s", "message": "LOB selection confirmed: %s.", '
                        '"agent_instruction": "(re)start the account selection process. Do NOT use the previous selection. '
                        'Make sure of calling the tool \'confirm_account_selection\' once the user has made a selection to confirm it."}'
                        % (lob, SVC_TEXT[lob]))
def R_ACCT(acct): return '{"status": "success", "selected_account": "****%s", "message": "Account confirmed."}' % acct
SCAN_FINDING = {"network_scan": "packet_loss_elevated", "device_scan": "device_offline",
                "billing_lookup": "invoice_retrieved", "payment_process": "payment_submitted",
                "get_faq_answer": "kb_match"}
def R_SCAN(t): return '{"status": "success", "tool": "%s", "result": "%s"}' % (t, SCAN_FINDING.get(t, "ok"))
R_FAQ_FAIL = '{"status": "no_confident_answer", "agent_instruction": "offer to connect the user to a live agent."}'
R_TRANSFER = '{"status": "routed", "queue": "live_agent"}'

# escalation: a coherent (problem narration, transfer_subtype) pair per intent, so the reason matches what AVA found
PROBLEM = {
    "NLU_Internet_home": [("I pushed a remote reset but the line still shows packet loss.", "troubleshooting failed"),
                          ("Re-provisioning the port didn't fully restore your signal.", "remote reset failed"),
                          ("There's a confirmed outage in your area — crews are already working on it.", "network outage in area"),
                          ("This issue has recurred across several recent contacts on your line.", "persistent issue / repeat contact")],
    "NLU_Internet_mobile": [("Re-registering your SIM didn't hold the connection.", "device issue unresolved"),
                            ("Coverage at your location is degraded right now.", "network outage in area"),
                            ("Refreshing your data session didn't resolve it.", "troubleshooting failed")],
    "NLU_tv": [("A remote refresh didn't restore your TV signal.", "remote reset failed"),
               ("There's a service disruption affecting TV in your area.", "network outage in area")],
    "K_phone_issues": [("Your handset still isn't registering after a remote re-provision.", "device issue unresolved"),
                       ("This has come up on your line repeatedly.", "persistent issue / repeat contact")],
    "NLU_billing": [("This is a disputed charge that a billing specialist needs to review.", "billing dispute"),
                    ("The higher balance is from a pro-rated change — you may want a detailed review.", "high bill / charge explanation"),
                    ("This needs a refund/adjustment only an agent can authorize.", "refund / adjustment requires human")],
    "NLU_request_make_payment": [("The payment couldn't be completed automatically.", "payment not reflected"),
                                 ("There's a discrepancy a specialist must review.", "payment dispute")],
    "NLU_payment_claim": [("Your payment was initiated but hasn't posted; this needs manual reconciliation.", "payment not reflected"),
                          ("There's a discrepancy on the payment that a specialist must review.", "payment dispute")],
    "NLU_promotions_offers": [("The promo applies to new lines only.", "promo not applied"),
                              ("You're after a better rate — let me get retention to help.", "wants better deal"),
                              ("A tailored retention offer needs an agent.", "retention offer")],
    "K_lend_payment_plan": [("Setting up a payment plan needs an agent to finalize.", "out-of-scope / fallback")],
    "K_Change_WiFi_Password": [("This needs an agent to verify your device first.", "out-of-scope / fallback")],
    "K_Stores_and_Schedules": [("Let me connect you to someone who can confirm that.", "out-of-scope / fallback")],
    "NLU_sales": [("New service sign-ups are completed by our sales team.", "new service handoff")],
    "NLU_disconnect_churn": [("Cancellations are handled by our retention team.", "retention (cancellation)")],
}

# outcome_subtype pools — DOMAIN-SPECIFIC (technical, billing, offers, …). Open/seeded.
SUBTYPES = {
    "Tech":    ["troubleshooting failed", "remote reset failed", "device issue unresolved",
                "network outage in area", "persistent issue / repeat contact"],
    "Billing": ["billing dispute", "high bill / charge explanation", "refund / adjustment requires human"],
    "Payment": ["payment not reflected", "payment dispute"],
    "Offers":  ["promo not applied", "wants better deal", "retention offer"],
    "Churn":   ["retention (cancellation)"],
    "Sales":   ["new service handoff"],
    "FAQ":     ["out-of-scope / fallback"],
}

def ani(): return f"{random.randint(200,989)}{random.randint(1000000,9999999)}"
def uuid4(): h="".join(random.choice("0123456789abcdef") for _ in range(32)); return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"

def pick_topics(n):
    out, cats = [], set()
    first = random.choices(KEYS, weights=FREQ)[0]; out.append(first); cats.add(BY[first][2])
    while len(out) < n:
        cand = [k for k in KEYS if BY[k][2] not in cats]
        if not cand: break
        k = random.choices(cand, weights=[BY[k][6] for k in cand])[0]; out.append(k); cats.add(BY[k][2])
    return out

def gen(idx):
    ch = random.choices([c for c, _ in CHANNELS], weights=[w for _, w in CHANNELS])[0]
    iid = uuid4(); A = ani(); market = random.choice(MARKETS)
    start = datetime(2026, 6, 1) + timedelta(days=random.randint(0, 9), hours=random.randint(6, 22))
    n_seg = random.choices([1, 2, 3], weights=[.45, .38, .17])[0]
    topics = pick_topics(n_seg)

    events = []         # event-log rows (the raw shape)
    segments = []       # per-segment summary
    seq = [0]; authed = [False]; pos = [0]
    final_outcome = "self-service resolved"; final_subtype = None; final_manner = None

    def ev(actor, tool, intent, ip, text=None, outcome=None, subtype=None, tool_args=None, result=None):
        seq[0] += 1
        events.append({"interaction_id": iid, "event_seq": seq[0], "intent_position": ip,
                       "actor": actor, "tool_called": tool, "tool_args": tool_args, "result": result,
                       "intent": intent, "text": text, "outcome": outcome, "outcome_subtype": subtype})
    def msg(actor, text, intent=None, ip=None): ev(actor, None, intent, ip, text)
    def tcall(name, args, res, intent, ip):     # tool call event + its RESULT(SUCCESS) event
        ev("AVA", name, intent, ip, None, tool_args=args); ev("tool", None, intent, ip, None, result=res)

    acct = A[-4:]
    msg("AVA", pick(GREETING))
    escalated = False; dropped = False; deflected = False
    for i_seg, (ikey, disp, cat, auth, rtools, rprob, _) in enumerate([BY[k] for k in topics], start=1):
        pos[0] += 1; p = pos[0]
        if i_seg > 1:
            msg("AVA", ANYTHING_ELSE)
        msg("customer", pick(OPEN[ikey]), ikey, p)
        msg("AVA", (pick(EMPATHY).format(ph=TOPIC_PHRASE.get(ikey, "that")) if cat in PROBLEM_CATS else pick(NEUTRAL_ACK)), ikey, p)
        tcall("signal_intent", f"{{intent={ikey}}}", R_SIGNAL_AUTH if auth else R_SIGNAL_NOAUTH, ikey, p)
        seg_tools = []; seg_out = seg_sub = manner = None; did_auth = False
        # --- DEFLECTION to WhatsApp (IVR only, early) ---
        if i_seg == 1 and ch == "IVR" and random.random() < DEFLECT_P:
            msg("AVA", DEFLECT_AGENT, ikey, p); msg("customer", DEFLECT_CUST, ikey, p)
            seg_out, seg_sub, deflected = "deflection", "WhatsApp", True
            final_outcome, final_subtype, final_manner = "Deflection", "WhatsApp", None
        else:
            drop_stage = None
            if i_seg == 1 and random.random() < DROP_P:
                drop_stage = random.choices(["Drop Up", "Drop Mid", "Drop Down"], weights=[.15, .70, .15])[0]
                if drop_stage in ("Drop Mid", "Drop Down") and not auth:
                    drop_stage = "Drop Up"
            if drop_stage == "Drop Up":
                msg("customer", DROP_UP, ikey, p)
                seg_out, seg_sub, dropped = "drop", "Drop Up", True
            else:
                if auth and not authed[0]:                          # line-of-business + account selection
                    lob = LOB_OF.get(ikey, "FIXED")
                    msg("AVA", LOB_Q, ikey, p)
                    if drop_stage == "Drop Mid":
                        msg("customer", DROP_MID, ikey, p); did_auth = True
                        seg_out, seg_sub, dropped = "drop", "Drop Mid", True
                    else:
                        msg("customer", pick(LOB_SAY[lob]), ikey, p)
                        msg("AVA", LOB_SET, ikey, p)
                        tcall("confirm_lob_selection", f"{{lob_type={lob}, agent={{role=LOB_Selector}}}}", R_LOB(lob), ikey, p)
                        msg("AVA", ACCT_INTRO, ikey, p)
                        if random.random() < 0.25:                  # account-not-found branch (as in real data)
                            msg("AVA", ACCT_NOTFOUND, ikey, p)
                            msg("customer", pick(ACCT_CUST), ikey, p)
                        tcall("confirm_account_selection", f"{{account=****{acct}, agent={{role=Account_Selector}}}}", R_ACCT(acct), ikey, p)
                        did_auth = True; authed[0] = True
                if not dropped:
                    upfront = random.random() < UPFRONT_P
                    resolved = False
                    if not upfront and drop_stage != "Drop Down":   # run resolution tools (call + RESULT)
                        for t in rtools:
                            msg("AVA", TOOL_TEXT.get(t, "Running a quick check…"), ikey, p)
                            tcall(t, "{}", R_SCAN(t), ikey, p); seg_tools.append(t)
                    if drop_stage == "Drop Down":
                        if rtools:
                            msg("AVA", TOOL_TEXT.get(rtools[0], "Running a check…"), ikey, p)
                            tcall(rtools[0], "{}", R_SCAN(rtools[0]), ikey, p); seg_tools.append(rtools[0])
                        msg("customer", DROP_DOWN, ikey, p)
                        seg_out, seg_sub, dropped = "drop", "Drop Down", True
                    elif upfront:                                   # demanded an agent, no self-service
                        escalated = True; pos[0] += 1; lp = pos[0]
                        msg("customer", pick(UPFRONT_LINE), "NLU_live_agent", lp)
                        ev("AVA", "signal_intent", "NLU_live_agent", lp, ROUTING, tool_args="{intent=NLU_live_agent}")
                        seg_sub, manner, seg_out = "customer requested", "customer requested (no self-service)", "transfer to agent"
                        ev("AVA", "transfer_to_agent", ikey, p, pick(TRANSFER_LINE), outcome="transfer to agent", subtype=seg_sub, result=R_TRANSFER)
                        final_outcome, final_subtype, final_manner = "transfer to agent", seg_sub, manner
                    else:
                        resolved = random.random() < rprob * RESOLVE_SCALE
                        if resolved:
                            if rtools:
                                msg("AVA", pick(FIND.get(ikey, FIND_DEFAULT)), ikey, p)   # the fix worked
                            msg("AVA", pick(VERIFY), ikey, p); msg("customer", pick(HAPPY), ikey, p)
                            seg_out, seg_sub, manner = "self-service resolved", None, None
                        else:                                       # unresolved after self-service -> escalate
                            if not rtools:                          # no tools -> KB search then fail
                                msg("AVA", KB_SEARCH, ikey, p); tcall("get_faq_answer", "{}", R_SCAN("get_faq_answer"), ikey, p); seg_tools.append("get_faq_answer")
                                tcall("fallback", "{}", R_FAQ_FAIL, ikey, p); seg_tools.append("fallback")
                            elif cat in ("FAQ", "Offers"):          # already searched -> couldn't fully answer
                                tcall("fallback", "{}", R_FAQ_FAIL, ikey, p); seg_tools.append("fallback")
                            prob_finding, seg_sub = random.choice(
                                PROBLEM.get(ikey, [("", random.choice(SUBTYPES.get(cat, ["unresolved by bot"])))]))
                            if prob_finding:
                                msg("AVA", prob_finding, ikey, p)   # reason narrated == the transfer subtype
                            manner = "post-self service"
                            escalated = True; pos[0] += 1; lp = pos[0]
                            msg("customer", pick(FRUSTRATED), "NLU_live_agent", lp)
                            ev("AVA", "signal_intent", "NLU_live_agent", lp, ROUTING, tool_args="{intent=NLU_live_agent}")
                            seg_out = "transfer to agent"
                            ev("AVA", "transfer_to_agent", ikey, p, pick(TRANSFER_LINE), outcome="transfer to agent", subtype=seg_sub, result=R_TRANSFER)
                            final_outcome, final_subtype, final_manner = "transfer to agent", seg_sub, manner
            if dropped:
                final_outcome, final_subtype, final_manner = "Drop", seg_sub, None
        segments.append({"interaction_id": iid, "intent_position": p, "intent": ikey, "intent_display": disp,
                         "category": cat, "tools_used": "|".join(seg_tools), "did_auth": int(did_auth),
                         "segment_outcome": seg_out, "segment_outcome_subtype": seg_sub or "",
                         "escalation_manner": manner or ""})
        if escalated or dropped or deflected:
            break
    if not escalated and not dropped and not deflected:
        msg("AVA", CLOSE_AGENT)

    def _line(e):
        if e["text"]:
            return ("Customer: " if e["actor"] == "customer" else "AVA: ") + e["text"]
        if e["tool_called"]:
            return f'TOOL: {e["tool_called"].upper()} {e["tool_args"] or ""}'.rstrip()
        if e["result"]:
            return f'RESULT (SUCCESS) {e["result"]}'
        return None
    transcript = "  ".join(l for l in (_line(e) for e in events) if l)
    inter = {"interaction_id": iid, "ani": A, "channel": ch, "market": market, "started_at": start.isoformat(),
             "num_segments": len(segments), "intents": "|".join(s["intent"] for s in segments),
             "primary_intent": segments[0]["intent"], "final_outcome": final_outcome,
             "final_outcome_subtype": final_subtype or "", "transcript_raw": transcript,
             "resolved_then_escalated": int(escalated and any(s["segment_outcome"] == "self-service resolved" for s in segments))}
    return events, segments, inter

def main():
    EV, SEG, INT = [], [], []
    for i in range(1, N + 1):
        e, s, it = gen(i); EV += e; SEG += s; INT.append(it)
    def dump_csv(name, rows):
        with open(os.path.join(OUT, name), "w", newline="") as fp:
            w = csv.DictWriter(fp, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    with open(os.path.join(OUT, "events.jsonl"), "w") as fp:
        for r in EV: fp.write(json.dumps(r, ensure_ascii=False) + "\n")
    dump_csv("events.csv", EV); dump_csv("segments.csv", SEG); dump_csv("interactions.csv", INT)
    from collections import Counter
    print(f"interactions={len(INT)} | segments={len(SEG)} | events={len(EV)}")
    print("segments/interaction:", dict(Counter(i["num_segments"] for i in INT)))
    print("final_outcome:", dict(Counter(i["final_outcome"] for i in INT)))
    print("outcome_subtype (transfers):", dict(Counter(i["final_outcome_subtype"] for i in INT if i["final_outcome_subtype"])))
    print("resolved_then_escalated:", sum(i["resolved_then_escalated"] for i in INT))
    print("tool_called dist:", dict(Counter(e["tool_called"] for e in EV if e["tool_called"])))

if __name__ == "__main__":
    main()
