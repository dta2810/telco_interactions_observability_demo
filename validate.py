#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Calibration check: compare generated data/interactions.csv vs targets.yaml (step 6 diff)."""
import csv, os, collections

HERE = os.path.dirname(os.path.abspath(__file__))
rows = list(csv.DictReader(open(os.path.join(HERE, "data", "interactions.csv"))))
N = len(rows)

TARGETS = {
    "channel": {"IVR": .62, "WA": .38},
    "outcomes": {"Transfer to Human": .702, "AI Resolved": .189, "Drop": .101, "Deflection": .009},
}
# generated final_outcome uses raw labels -> normalize to display
NORM = {"transfer to agent": "Transfer to Human", "self-service resolved": "AI Resolved",
        "Drop": "Drop", "Deflection": "Deflection"}

def pct(counter): return {k: v / N for k, v in counter.items()}

def report(name, actual, target):
    print(f"\n{name:12} {'actual':>8} {'target':>8} {'Δpp':>6}")
    for k in target:
        a = actual.get(k, 0.0)
        flag = "" if abs(a - target[k]) <= 0.03 else "  <-- off >3pp"
        print(f"  {k:22} {a*100:6.1f}% {target[k]*100:6.1f}% {(a-target[k])*100:+5.1f}{flag}")

ch = pct(collections.Counter(r["channel"] for r in rows))
oc = pct(collections.Counter(NORM.get(r["final_outcome"], r["final_outcome"]) for r in rows))
report("Channel", ch, TARGETS["channel"])
report("Outcomes", oc, TARGETS["outcomes"])

multi = sum(1 for r in rows if int(r["num_segments"]) > 1) / N
print(f"\nmulti-intent  {multi*100:6.1f}% (target 20.0%)")
