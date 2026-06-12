#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dataset = the refined long agentic conversations with a fresh
isolated namespace (data/) for the REAL medallion pipeline (Bronze->Silver->ai_query->Gold).
Different seed => fresh, reproducible conversations.

Usage: python3 generate.py [N]   (default 150)
Outputs in data/: events.jsonl (Bronze landing), events.csv, segments.csv, interactions.csv
The interactions/segments carry the PLANTED GROUND TRUTH (intent/outcome/subtype) used only to
VALIDATE the AI enrichment downstream — the Silver ai_query must re-infer from transcript_raw alone.
"""
import os, sys
import generator as g

N = int(sys.argv[1]) if (len(sys.argv) > 1 and sys.argv[1].isdigit()) else 150
g.N = N
g.OUT = os.path.join(g.HERE, "data")
os.makedirs(g.OUT, exist_ok=True)
g.random.seed(123)   # fixed seed -> reproducible conversations
g.main()
