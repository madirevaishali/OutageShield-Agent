# OutageShield — Enterprise Outage Triage, Memory & Hardening Agent

**OutageShield** is an agentic incident-command and reliability platform built for enterprise environments where a small fault—such as a bad configuration change, runtime error, lock contention, or connection pool exhaustion—can trigger a broad cascade. Built around a **stabilize-first, deep-dive-second** workflow, OutageShield helps responders and QA testers contain live incidents quickly without repeating failed fixes, log interactive test outcomes, inspect failure anatomy, and harden services against recurring outages.

---

## Why OutageShield Exists

In distributed enterprise systems, a single localized fault can snowball across dependent services, queues, and live user traffic. Under pressure, engineering teams face two recurring problems:

1. **Repeating costly mistakes** (such as blindly restarting pods or bulk-killing active database sessions when a retry storm or lock bottleneck is the real driver).
2. **Slow triage during active incidents**, when responders first need a clear, immediate stabilization plan and only *after* containment need a detailed breakdown and hardening checklist.

OutageShield addresses both with dual operating modes, known anti-pattern guardrails, persistent incident memory via **Hindsight**, an interactive tester feedback loop, and anti-hallucination controls.

---

## Core Architecture & Agentic Loop

OutageShield operates as a stateful, multi-step workflow orchestrated by `api.py` and `agent_engine.py`:

1. **Memory Recall (`recall_memories`):** Tokenizes and ranks relevant past incidents locally alongside **Hindsight Cloud** recall queries (`hindsight_client.Hindsight.recall`) so responders immediately see prior root causes, verified fixes, and failed attempts.
2. **Dual-Mode Synthesis (`generate_diagnosis` & `generate_deep_dive_report`):**
   - **Fast Stabilize:** Generates a concise, high-signal stabilization plan and **Known Anti-Patterns (Do Not Repeat)** when strong past matches exist—or a structured **What / Why / How** first-principles plan when no close match is found.
   - **Deep-Dive & Hardening:** Generates a post-stabilization report covering crash anatomy and domino cascade, a pin-to-pin forensics checklist, and concrete code, config, testing, and alerting hardening steps.
3. **Interactive Tester Check (`/api/test-outcome`):** Captures tester verdicts (`Fix Worked`, `Failed / Made Worse`, `Needs Repro / More Logs`), actions tested, observations, and learned guardrails. Returns immediate next-step guidance tailored to the verdict and supports pre-filling the **Retain Outcome** form.
4. **Grounding & Evidence Audit (`verify_and_ground_response`):** Validates referenced incident IDs (`INC-...`) against retrieved evidence IDs, blocks empty drafts, and applies rule-based verification in fast mode to keep latency low.
5. **Memory Retention & Reflection (`retain_incident` & `generate_living_runbook`):** Saves newly resolved incidents and guardrails to **Hindsight Cloud** (`retain`) and synthesizes living runbooks (`reflect`) from stored incident history.

---

## How OutageShield Uses Hindsight Memory

OutageShield uses **Hindsight** (`recall`, `retain`, and `reflect`) as a persistent incident memory layer on a dedicated memory bank (`HINDSIGHT_BANK_ID`):

- **Recall (`recall_memories`):** When a new alert or crash log is submitted, OutageShield queries Hindsight and ranks past incidents to surface verified fixes and known anti-patterns before destructive actions are taken.
- **Retain (`retain_incident`):** After containment or testing, OutageShield stores the service, root cause, failed action and impact, working fix, and guardrail rule back into memory so future incidents benefit from prior lessons.
- **Reflect (`generate_living_runbook`):** OutageShield synthesizes stored incident history into living runbooks and team guardrails that evolve as new outages are logged.

---

## Anti-Hallucination & Reliability Safeguards

- **Strict Match Thresholding (`rank_matching_incidents`):** Evaluates token overlap and service alignment so weak matches do not trigger fabricated historical links; when no strong match exists, output is framed as a fresh investigation (**What / Why / How**).
- **Evidence & Citation Audit (`verify_and_ground_response`):** Verifies cited incident IDs (`INC-...`) against retrieved evidence IDs and prevents empty responses.
- **Non-Blocking Fast Path:** In `fast` mode, `/api/triage` skips the deep-dive LLM generation and uses single-pass synthesis with explicit `max_tokens` caps and request timeouts to keep response times responsive during live outages.
- **Graceful Fallback Protection:** Wraps `Hindsight` and `Groq` calls with deterministic rule-based fallbacks so API errors, rate limits, or missing keys never crash the application.

---

## Tech Stack

- **Backend API:** FastAPI (`api.py`), Uvicorn, Pydantic
- **Frontend UI:** HTML, Tailwind CSS, Marked.js (`static/index.html`)
- **Agent Engine:** Python (`agent_engine.py`)
- **Persistent Memory:** Hindsight (`hindsight-client`) via `recall`, `retain`, and `reflect`
- **LLM Synthesis:** Groq (`groq`, default model `openai/gpt-oss-120b`)
- **Configuration & Seed Data:** `python-dotenv` (`.env`) and `incidents_seed.json`

---

## Project Structure

```text
├── api.py                  # FastAPI server, triage/test-outcome/retain/runbook endpoints
├── agent_engine.py         # Core agentic loop: recall, retain, reflect, fast triage, deep-dive, audit
├── static/
│   └── index.html          # Command UI with dual modes, Interactive Tester Check, and workflow tabs
├── incidents_seed.json     # Seeded enterprise incidents, root causes, failed fixes, and guardrails
├── .env.example            # Template for Hindsight and Groq environment variables
└── README.md               # Architecture, memory integration, and local setup documentation
```

---

## Setup & Local Run

### 1. Install Dependencies

```bash
pip install fastapi uvicorn python-dotenv groq hindsight-client pydantic
```

### 2. Configure Environment Variables

Create a `.env` file from `.env.example` (never commit real API keys):

```env
HINDSIGHT_API_KEY=your_hindsight_api_key
HINDSIGHT_BANK_ID=incident-ops-bank
HINDSIGHT_BASE_URL=https://api.hindsight.ai
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-120b
```

### 3. Launch OutageShield

```bash
python -m uvicorn api:app --reload --port 8000
```

Open `[http://127.0.0.1:8000](http://127.0.0.1:8000)` in your browser. Interactive API documentation is available at `[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)`.

---

## End-to-End Workflow

1. **Triage (`Live Incident & Tester Lab`):** Select a preset scenario (such as **DB Deadlock**, **Redis Pool 503**, **OOM / GC Crash**, or **502 Timeout**) or enter a custom service and alert log, then click **Execute Triage**.
2. **Stabilize (`Fast Stabilize`):** Review the memory match banner, blast radius and pre-action safety check, 3-stage cascade, ranked root-cause hypotheses, immediate stabilization plan, and known anti-patterns.
3. **Verify (`Interactive Tester Check`):** Select a verdict (`Fix Worked`, `Failed / Made Worse`, or `Needs Repro / More Logs`), log the tested action and observation, and submit to receive tailored next steps and save the outcome.
4. **Retain (`Retain Outcome`):** Click **Open in Retain Outcome** to carry tester data forward, review failed actions vs. verified fixes and guardrail rules, and click **Retain to Memory**.
5. **Reflect (`Living Runbooks`):** Click **Synthesize Runbook** to generate an updated action-first playbook from stored incident history.
6. **Audit & Export (`Incident Ledger`):** Review all seeded and newly logged incidents and export the full bundle as JSON (`outageshield_incidents.json`).
