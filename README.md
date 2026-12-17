# incident-memory-runbook-agent
# Déjà Vu – Incident Memory & Runbook Agent

**Hack for Hyderabad 4.0 | Problem Statement 1**

## Problem Statement

Engineers often face repeated production outages because previous troubleshooting experiences are forgotten. Failed fixes may be attempted again, increasing downtime and operational costs.

## Our Solution

Déjà Vu is an AI-powered incident response agent that uses persistent memory to learn from previous server incidents. It retrieves similar past incidents, identifies unsuccessful fixes, recommends proven solutions, and builds an evolving Living Runbook.

## How Hindsight Memory Works

Hindsight is the core persistent memory system of our application.

- **Retain:** Stores incident details, attempted fixes, and their outcomes.
- **Recall:** Retrieves similar historical incidents and helps identify failed approaches and successful resolutions.
- **Reflect:** Analyzes accumulated memories to generate and improve Living Runbook rules.

## Technology Stack

- Hindsight Cloud – Persistent memory
- Groq – LLM inference
- Streamlit – User interface
- Python – Application logic
- Band AI Desktop – Required hackathon tool

## Architecture

Engineer submits incident → AI analyzes the log → Hindsight recalls similar incidents → AI recommends a resolution → Outcome is retained → Reflect generates Living Runbook updates.

## How to Run Locally

1. Install dependencies: `pip install -r requirements.txt`
2. Configure the required API keys in `.env`.
3. Run: `streamlit run app.py`

## Expected Impact

- Reduce repeated troubleshooting.
- Avoid previously unsuccessful fixes.
- Preserve operational knowledge.
- Improve incident response through accumulated experience.

## Team

Hack for Hyderabad 4.0 – ByteForge Team.
