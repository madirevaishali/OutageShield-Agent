#OutageShield — Enterprise Outage Triage, Memory & Hardening Agent

**OutageShield** is an **Agentic AI** incident command and reliability system built for enterprise environments where a small fault—such as a single bad configuration change, syntax/runtime error, lock contention, or connection pool exhaustion—can trigger a massive cascade. Built around a **stabilize-first, deep-dive-second** workflow, OutageShield helps responders and debuggers contain live crashes fast without repeating failed fixes, then inspect the full pin-to-pin failure anatomy and harden the system against future outages.

---

## Why OutageShield Exists

In large enterprise systems, one tiny defect or single server issue can snowball across dependent services, queues, and live user traffic. Under pressure, responders face two major challenges:

1. **Repeating costly mistakes** (such as blindly restarting pods or dropping active sessions when a retry storm or lock bottleneck is the real driver).
2. **Getting slowed down during an active fire** when they first need a clear, immediate stabilization plan—and only *after* containment need a pin-to-pin breakdown and hardening plan to make the system stronger.

OutageShield addresses both with **dual operating modes**, **known anti-pattern warnings**, **persistent incident memory**, and **anti-hallucination controls**.

---

## Agentic AI Architecture & Core Loop

OutageShield operates as a stateful, multi-step **Agentic AI** workflow rather than a single prompt call:

1. **Memory Recall (`recall_memories`):** Tokenizes and ranks relevant past incidents alongside Hindsight Cloud recall queries so responders immediately see prior fixes, root causes, and failed attempts.
2. **Dual-Mode Agentic Reasoning (`generate_diagnosis` & `generate_deep_dive_report`):**
   * **Fast Stabilize:** Delivers rapid, high-signal stabilization guidance and **Known Anti-Patterns (Do Not Repeat)** when strong past matches exist—or switches cleanly to a structured **What / Why / How** first-principles investigation plan when there is no close match.
   * **🔬 Deep-Dive & Hardening:** Generates a thorough post-stabilization report covering the crash anatomy and domino cascade, a pin-to-pin debugger forensics checklist, and concrete code, config, testing, and alerting hardening steps.
3. **Grounding & Critic Audit (`verify_and_ground_response`):** Audits drafts against recalled evidence and incident IDs before returning guidance.
4. **Memory Retention & Reflection (`retain_incident` & `generate_living_runbook`):** Saves newly resolved incidents, root causes, failed fixes, and guardrail rules, and synthesizes living runbooks from stored history.

---

## Anti-Hallucination & Reliability Safeguards

Because incident response under pressure fails when an AI invents facts or forces mismatched historical records, OutageShield includes explicit anti-hallucination and resilience controls:

* **Strict Match Thresholding (`rank_matching_incidents`):** Evaluates token overlap and service alignment so weak matches do not trigger fake historical links; when no strong match exists, responses are framed as a fresh investigation (**What / Why / How**) rather than inventing past incident causation.
* **Evidence & Citation Audit (`verify_and_ground_response`):** Checks referenced incident IDs (`INC-...`) against retrieved evidence IDs, blocks empty drafts, and runs an audit pass when LLM synthesis is active.
* **Graceful Fallback Protection:** Wraps `Hindsight` and `Groq` calls with deterministic rule-based and first-principles fallbacks so API errors, rate limits, or missing keys never crash the UI.
* **Markdown Dollar Escaping (`escape_dollars`):** Escapes dollar signs in rendered markdown so currency metrics (such as downtime loss prevented) do not trigger accidental LaTeX math formatting.

---

## How OutageShield Uses Hindsight Memory

OutageShield uses **Hindsight** (`recall`, `retain`, and `reflect`) as a persistent incident memory layer on a dedicated memory bank (`HINDSIGHT_BANK_ID`) so responders don't start from scratch or repeat failed fixes during live outages:

* **Recall (`recall_memories`):** When a new alert or crash log comes in, OutageShield queries Hindsight and ranks past incidents so responders immediately see what caused similar issues before, what fixes worked, and what failed fixes to avoid.
* **Retain (`retain_incident`):** Once an incident is resolved, OutageShield saves the root cause, what didn't work, the working fix, and the guardrail rule back into memory so future incidents benefit from it.
* **Reflect (`generate_living_runbook`):** OutageShield synthesizes stored incident history into living runbooks and guardrail rules that evolve as new outages happen.
---
## Tools & Tech Stack

* **Frontend Command UI:** `Streamlit` with synchronized **Dark** and **Light** themes, dual operating modes (**⚡ Fast Stabilize** and **🔬 Deep-Dive & Hardening**), raw trace toggle, and tabs (**Live Incident**, **QA & Debugger Lab**, **Retain Outcome**, **Living Runbooks**, and **Incident Ledger**).
* **Agent Engine:** `Python` (`dataclasses`, `pathlib`, `re`, `json`, `datetime`) in `agent_engine.py`.
* **Persistent Memory:** `Hindsight` (`hindsight_client.Hindsight`) via `recall`, `retain`, and `reflect` on a configured memory bank (`HINDSIGHT_BANK_ID`).
* **LLM Synthesis & Audit:** `Groq` (`groq.Groq`, default model `llama-3.3-70b-versatile`) for fast stabilization synthesis, response auditing, and deep-dive hardening reports.
* **Data & Config:** `Pandas` for QA and ledger tables/exports, `python-dotenv` for `.env` loading, and `incidents_seed.json` for seeded incident history and anti-patterns.

---

## Project Structure

```text
├── app.py                  # Streamlit command UI, dual modes, Light/Dark theme sync, and workflow tabs
├── agent_engine.py         # Agentic loop: recall, retain, reflect, fast triage, deep-dive, and audit checks
├── incidents_seed.json     # Seeded enterprise incidents, root causes, failed fixes, and guardrail rules
├── .env.example            # Template for Hindsight and Groq environment variables
└── README.md               # Documentation of architecture, anti-hallucination safeguards, and setup
Setup & Local Run
1. Install Dependencies
Bash
pip install streamlit pandas python-dotenv groq hindsight-client
2. Configure Environment Variables
Create a .env file from .env.example (never commit real API keys):

Code snippet
HINDSIGHT_API_KEY=your_hindsight_api_key
HINDSIGHT_BANK_ID=incident-ops-bank
HINDSIGHT_BASE_URL=[https://api.hindsight.ai](https://api.hindsight.ai)
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=llama-3.3-70b-versatile
3. Launch OutageShield
Bash
streamlit run app.py
End-to-End Workflow
Triage (Live Incident): Enter the impacted service/component and alert or crash log (or select a preset example).

Stabilize Fast (Fast Stabilize): Execute immediate recovery steps and avoid known anti-patterns—or follow the What / Why / How plan for a new crash.

Harden System (Deep-Dive & Hardening): Switch to deep-dive mode after stabilization to inspect the failure cascade, run pin-to-pin debugger checks, and harden the system.

Retain & Reflect (Retain Outcome · Living Runbooks · Incident Ledger): Save the resolved incident and guardrail rule, sync to Hindsight Cloud, and synthesize living runbooks.
