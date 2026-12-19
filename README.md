# OutageShield

**An incident-response agent that remembers every outage your team has had.**

Built for Hack for Hyderabad (Microsoft), track: *AI Agents That Learn Using Hindsight*.

Team: `ByteForge` · Members: `Sahithi Jajula`, `Madire Vaishali`, `Himaani Shri`

---

## The problem

When something breaks in production (a bad config, a deadlock, an exhausted connection pool), the same two things keep going wrong:

1. **People repeat old mistakes.** Under pressure someone restarts a pod or kills every DB connection, and the outage gets longer. The team has usually seen this exact failure before, but the lesson is buried in an old ticket or in someone's head.
2. **Nobody has a fast, clear first step.** Responders need a stabilization plan right now. The detailed "why did this cascade" analysis only matters after things are calm.

## What OutageShield does

You paste an alert or crash log. OutageShield searches the company's incident history and answers in two ways.

**If it has seen something similar before**, it shows:
- how similar the past incident is (as a percentage)
- who solved it, how long it took and what it cost
- the root cause then, the fix that worked, and why that fix
- the fixes that **backfired** (so nobody tries them again)
- alternative approaches and their trade-offs

**If the issue is new**, it says so openly instead of inventing a history, and gives a short *What / Why / How* plan with checks to run first.

Either way, the result of each test or fix is saved back to memory. The next time the same error appears, it is recognised. That loop is the main idea of the project.

There are two modes:
- **Fast Stabilize** gives the immediate plan and the known anti-patterns.
- **Deep-Dive & Hardening** gives the post-incident report: failure anatomy, a forensics checklist, hardening steps and QA tests.

## How Hindsight is used

Hindsight is our long-term memory. All three of its main operations are used.

| Operation | Where in the code | What it does for us |
|---|---|---|
| `recall` | `recall_memories()` in `agent_engine.py`, on every triage | Fetches memories related to the live alert. They are given to the LLM as context and shown in the audit trace. |
| `retain` | `retain_incident()`, called from **Retain Outcome** and the **Tester Check** | Stores each incident: service, severity, error signature, root cause, failed fixes, working fix, guardrail rule, owner, impact, MTTR and alternatives. |
| `reflect` | `generate_living_runbook()`, called from **Living Runbooks** | Turns the stored incident history into a runbook of what to do first, what to avoid and which guardrails to enforce. |

Matching itself runs on a local copy of the incidents (`incidents_seed.json` plus `incidents_runtime.json` for anything learned while running). This keeps matching instant and means incidents survive a server restart.

## How it works

```
alert / crash log
      │
      ▼
 1. Recall    rank past incidents + query Hindsight
      │
      ▼
 2. Diagnose  match found  → verified fix, owner, impact, alternatives, anti-patterns
              no match     → What / Why / How first-principles plan
      │
      ▼
 3. Ground    check cited INC-IDs against retrieved evidence; remove unverified ones
      │
      ▼
 4. Verify    tester logs the result (Fix Worked / Failed / Needs Repro)
      │
      ▼
 5. Retain    saved to Hindsight + local store → next triage sees it
      │
      ▼
 6. Reflect   living runbook from all stored incidents
```

**Similarity score.** Each past incident gets a 0–100 score from three things: overlap with its error signature (50%), how much of the live alert it explains (20%) and whether the service name matches (30%). Below 40% it is not called a match. It may appear as "related, not a match" but is never treated as history.

**Reliability.** The app is meant to be used during an outage, so it should never stall or crash:
- Groq and Hindsight calls have timeouts.
- If either is slow, rate-limited or missing a key, the app falls back to rule-based guidance from stored incidents and shows a small "memory-only mode" label.
- Incident IDs in the generated text are checked against the incidents that were actually retrieved. Unknown IDs are removed and noted in the audit trace.
- A "Needs Repro / More Logs" test result is logged but not saved as a fix, since nothing was verified.

## Screens

- **Live Incident & Tester Lab**: presets, triage result, memory card, anti-patterns, cascade, hypotheses, tester check, stakeholder status update, audit trace
- **Retain Outcome**: add or review an incident (with "prefill from triage")
- **Living Runbooks**: runbook generated from memory (`reflect`)
- **Incident Ledger**: table of all incidents, with JSON export

## Tech stack

- Backend: FastAPI, Uvicorn, Pydantic
- Frontend: HTML, Tailwind CSS, Marked.js, DOMPurify (single page, `static/index.html`)
- Memory: Hindsight (`hindsight-client`)
- LLM: Groq, model `openai/gpt-oss-120b`
- Config: python-dotenv

## Project structure

```
├── api.py               # FastAPI routes (triage, test-outcome, retain, runbook, sync, demo reset)
├── agent_engine.py      # recall, ranking, grounding, LLM calls, retain, reflect
├── static/index.html    # UI
├── incidents_seed.json  # sample incident history
├── requirements.txt
├── .env.example
└── README.md
```

The sample incidents, names and cost figures in `incidents_seed.json` are made up for the demo.

## Run it locally

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then add your own keys
python -m uvicorn api:app --reload --port 8000
```

Open http://127.0.0.1:8000. API docs are at http://127.0.0.1:8000/docs.

`.env` needs:

```
HINDSIGHT_API_KEY=your_hindsight_api_key
HINDSIGHT_BANK_ID=incident-ops-bank
HINDSIGHT_BASE_URL=https://api.hindsight.ai
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-120b
```

Without keys the app still runs in memory-only mode. Never commit your real `.env`.

Optional, once before a demo, to load the seed incidents into your Hindsight bank:

```bash
curl -X POST http://127.0.0.1:8000/api/sync
```

## Demo walkthrough

1. Pick **DB Deadlock** and click **Execute Triage**. The memory match appears with who fixed it before, what it cost and the fix that backfired.
2. Pick **TLS Cert Expiry (new)** and run it. Nothing in memory matches, so the app says it is a new issue and gives a first-principles plan.
3. In the **Tester Check**, choose *Fix Worked*, enter what you did and what you saw, then submit.
4. Click **Re-run triage**. The same alert now matches the incident you just logged.
5. Use **Reset demo memory** (page footer) to start over.

## Limitations and next steps

- Matching is keyword-based. Embedding-based matching would catch alerts that are worded differently.
- Hindsight is the long-term store, but the ranking that decides "match or not" runs on the local copy. Using Hindsight's own recall scores for ranking is the next step.
- No login or per-team banks yet. One bank is shared by whoever runs the app.
- Incidents have to be entered through the UI. Connecting to PagerDuty, Jira or log tools would remove that manual step.
- Cost and impact figures are whatever the team enters. They are not calculated.
