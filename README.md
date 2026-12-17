# 🛡️ OutageShield — Enterprise Outage Triage, Memory & Hardening Agent

**OutageShield** is an **Agentic AI** incident command and reliability system built for enterprise environments where a minor defect—such as a single bad configuration change, syntax/runtime error, lock contention, or connection pool exhaustion—can trigger a widespread cascade. Designed around a **stabilize-first, deep-dive-second** workflow, OutageShield helps responders and debuggers stop outages quickly without repeating failed fixes, then inspect the full pin-to-pin failure anatomy and harden the system against future crashes.

---

## Agentic AI Architecture & Core Loop

OutageShield is architected as a stateful, multi-step **Agentic AI** workflow rather than a single-shot prompt wrapper. During incident response, the agent coordinates memory retrieval, dual-mode reasoning, grounding verification, and incident retention:

1. **Context & Memory Recall (`recall_memories`):** Tokenizes and ranks relevant historical incidents alongside Hindsight Cloud memory queries to surface prior fixes, root causes, and failed actions before generating advice.
2. **Dual-Mode Agentic Reasoning (`generate_diagnosis` & `generate_deep_dive_report`):**
   * **⚡ Fast Stabilize:** Delivers rapid, high-signal stabilization guidance and **Known Anti-Patterns (Do Not Repeat)** when strong matches exist—or switches to a structured **What / Why / How** first-principles plan when there is no close historical match.
   * **🔬 Deep-Dive & Hardening:** Generates a thorough post-stabilization breakdown covering the crash anatomy and domino cascade, pin-to-pin debugger forensics checklist, and code/config/testing/alerting hardening steps.
3. **Grounding & Critic Audit (`verify_and_ground_response`):** Audits generated drafts against retrieved incident IDs and context before presenting guidance.
4. **Memory Retention & Reflection (`retain_incident` & `generate_living_runbook`):** Captures newly resolved incidents, root causes, failed fixes, and guardrail rules, while synthesizing living runbooks across stored incidents.

---

## Anti-Hallucination & Reliability Safeguards

Because incident response under pressure fails when an AI invents facts or forces bad historical matches, OutageShield includes explicit anti-hallucination and defensive controls:

* **Strict Match Thresholding (`rank_matching_incidents`):** Evaluates token overlap and service alignment so weak or unrelated records do not trigger fake historical matches; when no strong match exists, the agent explicitly frames the response as a fresh investigation (**What / Why / How**) instead of inventing past incident causation.
* **Evidence & Citation Audit (`verify_and_ground_response`):** Checks incident ID references (`INC-...`) against retrieved evidence IDs, blocks empty drafts, and runs an SRE/Incident Response auditor pass when LLM synthesis is active.
* **Defensive Fallback Chains:** Every external integration (`Hindsight` and `Groq`) is wrapped in exception handling with deterministic rule-based and first-principles fallbacks so authentication errors, rate limits, or network hiccups never crash the UI or leave responders stranded.
* **Markdown Dollar Escaping (`escape_dollars`):** Prevents financial figures (such as downtime loss prevented) from accidentally triggering LaTeX math formatting glitches in Streamlit.

---

## Tech Stack & Integrations

* **Frontend / Command UI:** `Streamlit` with a custom synchronized **Dark** and **Light** theme engine, dual operating modes (**⚡ Fast Stabilize** and **🔬 Deep-Dive & Hardening**), raw trace inspector, and workflow tabs (**Live Incident**, **QA & Debugger Lab**, **Retain Outcome**, **Living Runbooks**, and **Incident Ledger**).
* **Agent & Triage Engine:** `Python` (`dataclasses`, `pathlib`, `re`, `json`, `datetime`) in `agent_engine.py`.
* **Persistent Memory Layer:** `Hindsight` (`hindsight_client.Hindsight`) using `recall`, `retain`, and `reflect` against a configurable memory bank (`HINDSIGHT_BANK_ID`).
* **LLM Synthesis & Auditing:** `Groq` (`groq.Groq`, default model `llama-3.3-70b-versatile`) for rapid stabilization synthesis, auditor verification, and deep-dive hardening reports.
* **Data & Environment Handling:** `Pandas` for ledger and QA validation tables/exports, `python-dotenv` for `.env` configuration, and `incidents_seed.json` for seeded incident history and anti-patterns.

---

## Repository Structure

```text
├── app.py                  # Streamlit command interface, dual modes, Light/Dark theme sync, and tabs
├── agent_engine.py         # Agentic loop: recall, retain, reflect, fast triage, deep-dive, and anti-hallucination audit
├── incidents_seed.json     # Seeded enterprise incidents, root causes, failed fixes, and runbook rules
├── .env.example            # Template for Hindsight and Groq environment variables
└── README.md               # Documentation of architecture, anti-hallucination controls, and setup
