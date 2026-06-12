# Telco Contact-Center — Interaction Intelligence (Databricks demo)

End-to-end, reproducible demo: **synthetic telco contact-center conversations → real medallion pipeline →
AI Functions inference → ground-truth validation → LLM-as-judge → Genie + a React app**. Deployable on any
Databricks workspace from one config file.

## Goal
Show how Databricks turns raw contact-center transcripts into governed analytics that answer the questions a
contact-center owner actually has — **why do customers get transferred to a human, where do they drop, what
does the bot fail to resolve, and how much is automatable** — and let business users ask in natural language.

## Context
Telco virtual assistants escalate the majority of interactions to a human (~70% in the field) or lose them to
abandonment, and today there is no scalable way to see *why*. This demo reconstructs each conversation's
intent(s), journey steps, outcome and transfer reason with **AI Functions** (`ai_query`), proves the inference
against planted **ground truth**, and exposes it through dashboards, a conversation explorer, and **Genie**.

The data is **100% synthetic** (no customer data) and modeled on a real agentic IVR/WhatsApp assistant: tool
calls (`signal_intent`, `confirm_lob_selection`, `network_scan`, …), multi-intent conversations, and the four
outcomes AI Resolved / Transfer to Human / Drop (Up/Mid/Down) / Deflection.

The **raw dataset ships with the repo** (`data/events.jsonl` + `segments.csv` + `interactions.csv`, 150
conversations / ~3.3k turns) so the demo is self-contained. `deploy_all.sh` uses it as-is; delete `data/`
to regenerate it (deterministic, seed 123) with `generate.py`.

Validated PoC results (N=150): **outcome accuracy 100%**, **topic recall 92.6%**, **effective topic accuracy
99.3%** after the LLM-judge, transfer reasons **92.2% grounded**.

## Architecture
```
generate.py ─▶ data/events.jsonl ─▶ Bronze (read_files) ─▶ Silver (dialogue + ground truth + ai_analyze_sentiment)
                                                              ─▶ Enrich (ai_query: infers topics/outcome/reason/summary from text only)
                                                              ─▶ Gold (facts + enrichment_eval + LLM-judge)
schema: <catalog>.contact_center_observability (all on a Serverless SQL warehouse — no clusters)

React app (:5173) ─/api/genie/ask─▶ FastAPI (:8765) ─Genie Conversation API─▶ Genie space ─▶ warehouse
```

## Prerequisites
- Databricks workspace with **Unity Catalog**, a **Serverless SQL warehouse**, and **AI Functions** (foundation-model endpoint, e.g. `databricks-claude-sonnet-4-6`).
- A catalog where you can `CREATE SCHEMA` + `CREATE VOLUME`.
- Local: Python 3.10+, Node 18+, the Databricks CLI authenticated to a profile.

## Deploy on another workspace (≈10 min)
1. **Auth**: `databricks auth login --profile <your-profile>`
2. **Edit `config.yaml`** — set `host`, `profile`, `warehouse_id`, and `catalog` (schema/model can stay default).
3. **One-shot deploy**:
   ```bash
   ./deploy_all.sh
   ```
   This generates the synthetic data, builds the medallion (Bronze→Silver→`ai_query`→Gold→judge) on the SQL
   warehouse, creates the Genie space (and writes its id back into `config.yaml`), and builds the app data.
4. **Start the two local services**:
   ```bash
   ./genie_backend/run.sh start         # Genie API proxy  (:8765)
   cd react-app && ./run.sh start       # React app        (:5173)  -> http://localhost:5173/
   ```

### Run the steps individually (optional)
```bash
python3 generate.py 150              # synthetic conversations -> data/
python3 deploy/deploy_pipeline.py all  # bronze | silver | enrich | gold | judge   (or one step at a time)
python3 deploy/build_genie.py        # create/update Genie space (prints GENIE_SPACE_ID -> paste into config.yaml)
python3 build_app_data.py          # build react-app/public/data.json from the tables
python3 validate.py                  # AI-vs-ground-truth accuracy check
```

## What you get
- **Schema `contact_center_observability`** with Bronze/Silver/Gold + evaluation + LLM-judge tables.
- **Genie space** over those tables (NL → SQL, auditable; searches by conversation id).
- **React app** (3 tabs): Session Outcomes (incl. AI-vs-ground-truth quality), Journey Flow (Sankey + % flow
  summary + filters incl. drop stage), Conversation Explorer (summary, left-to-right flow with timestamps,
  transcript, AI inference vs ground truth, AI summary), plus a 🧞 Genie widget and an "Explain this view" button.

## Files
| Path | Role |
|---|---|
| `config.yaml` / `config.py` | single source of truth (workspace, catalog, schema, model, genie space id) |
| `generator.py` / `generate.py` | synthetic conversation generator (fresh seed → `data/`) |
| `deploy/deploy_pipeline.py` | builds the whole medallion via SQL (`bronze\|silver\|enrich\|gold\|judge\|all`) |
| `deploy/build_genie.py` | creates/updates the Genie space (programmatic, versioned) |
| `build_app_data.py` | builds `react-app/public/data.json` from the tables (+ AI fields, eval, judge) |
| `build_gold.py` / `build_app_json.py` | helpers used by the app-data build (Gold + summary) |
| `genie_backend/` | FastAPI proxy to the Genie Conversation API (`/api/genie/ask`) |
| `react-app/` | Vite + React + Plotly app |
| `deploy_all.sh` | one-shot end-to-end deploy |

## Notes
- Everything runs on the **Serverless SQL warehouse** (`read_files` + `ai_query` + `ai_analyze_sentiment`); no dedicated clusters.
- Cost: ~150 `ai_query` calls per run for enrichment + a few hundred for the judge. Scale `generation.n` in `config.yaml`.
- The data is synthetic and the bot is anonymized ("AVA"); no real customer or brand names.

## Security — productionizing as a Databricks App
Deploying as a Databricks App removes most local-dev risks (SSO + app access control front the service, the app runs as a
managed service principal, secrets/ingress are platform-managed, and the data lives in Unity Catalog — not in files handed
to users). Two things still need attention, plus cost guardrails:

1. **XSS (fixed):** the Genie answer is HTML-escaped before any `**bold**`/newline formatting (`fmtAnswer` in `App.jsx`).
   Keep all LLM/data text escaped before any `dangerouslySetInnerHTML`.
2. **Least-privilege identity (do this):** the app calls Genie/SQL under its **service principal**, so without care every app
   user inherits the SP's data access regardless of their own grants. Pick one:
   - **Read-only SP** — grant the app SP `USE CATALOG` + `USE SCHEMA` + `SELECT` on `…contact_center_observability*` only,
     and read-only on the warehouse. Any LLM-steered SQL then cannot mutate data (this also neutralizes prompt-injection writes).
   - **On-behalf-of-user (OBO) auth** — flow the user's identity to Unity Catalog so each user sees only what their grants allow.
3. **Cost guardrails:** each request spends DBUs (warehouse + model serving). Cap input length and rate-limit:
   ```python
   from pydantic import constr
   class GenieAskRequest(BaseModel):
       question: constr(strip_whitespace=True, min_length=1, max_length=500)
   ```
4. **Dev-only bits to drop in prod:** the CORS allowlist in `genie_backend/main.py` is for local dev — frontend and backend
   are same-origin inside a Databricks App, so remove it there.

What the platform already covers (no action): authentication/SSO, app-level access control, network ingress, secret
injection (no tokens in the repo — auth via the managed SP / `~/.databrickscfg` profile).
