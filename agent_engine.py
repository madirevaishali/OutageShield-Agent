from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from groq import Groq
from hindsight_client import Hindsight

BASE_DIR = Path(__file__).resolve().parent
SEED_FILE = BASE_DIR / "incidents_seed.json"


@dataclass
class AgentConfig:
    hindsight_api_key: str
    hindsight_bank_id: str
    groq_api_key: str
    hindsight_base_url: str = "https://api.hindsight.ai"
    groq_model: str = "llama-3.3-70b-versatile"

    @classmethod
    def from_env(cls) -> "AgentConfig":
        return cls(
            hindsight_api_key=os.getenv("HINDSIGHT_API_KEY", "").strip().strip('"').strip("'"),
            hindsight_bank_id=(os.getenv("HINDSIGHT_BANK_ID", "incident-ops-bank").strip() or "incident-ops-bank"),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip().strip('"').strip("'"),
            hindsight_base_url=(os.getenv("HINDSIGHT_BASE_URL", "https://api.hindsight.ai").strip()),
            groq_model=(os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()),
        )

    @property
    def has_hindsight(self) -> bool:
        return bool(
            self.hindsight_api_key
            and not self.hindsight_api_key.startswith("your_")
            and len(self.hindsight_api_key) > 10
        )

    @property
    def has_groq(self) -> bool:
        return bool(
            self.groq_api_key
            and not self.groq_api_key.startswith("your_")
            and len(self.groq_api_key) > 10
        )


def load_seed_incidents(path: Path = SEED_FILE) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else []


def _tokenize(text: str) -> set[str]:
    tokens = {t.lower() for t in re.findall(r"[a-zA-Z0-9_-]{3,}", text)}
    stop = {"the", "and", "for", "with", "from", "into", "error", "failed", "fix", "service", "down", "crash"}
    return tokens - stop


def rank_matching_incidents(
    query: str, incidents: list[dict[str, Any]], top_k: int = 3
) -> tuple[list[dict[str, Any]], bool]:
    q_tokens = _tokenize(query)
    scored: list[tuple[int, dict[str, Any]]] = []
    for inc in incidents:
        blob = " ".join([
            str(inc.get("id", "")),
            str(inc.get("service", "")),
            str(inc.get("severity", "")),
            str(inc.get("error_signature", "")),
            str(inc.get("root_cause", "")),
            str(inc.get("working_fix", "")),
            str(inc.get("runbook_rule", "")),
            " ".join(x.get("action", "") for x in inc.get("failed_fixes", []) if isinstance(x, dict)),
        ])
        overlap = len(q_tokens & _tokenize(blob))
        svc = str(inc.get("service", "")).strip().lower()
        service_bonus = 3 if svc and svc in query.lower() else 0
        scored.append((overlap + service_bonus, inc))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_score = scored[0][0] if scored else 0
    strong_matches = [inc for score, inc in scored[:top_k] if score >= 2]
    if strong_matches and top_score >= 2:
        return strong_matches, True
    return [], False


def format_incident_for_memory(inc: dict[str, Any]) -> str:
    failed_str = "; ".join(
        f"{item.get('action', 'unknown')} (impact: {item.get('impact', 'n/a')})"
        for item in inc.get("failed_fixes", [])
        if isinstance(item, dict)
    ) or "None recorded"
    return (
        f"[{inc.get('id', 'INC-NEW')}] Service={inc.get('service', 'unknown')} | "
        f"Severity={inc.get('severity', 'SEV-2')} | Error={inc.get('error_signature', '')} | "
        f"RootCause={inc.get('root_cause', '')} | FailedFixes={failed_str} | "
        f"WorkingFix={inc.get('working_fix', '')} | Rule={inc.get('runbook_rule', '')}"
    )


def recall_memories(config: AgentConfig, query: str, local_incidents: list[dict[str, Any]]) -> dict[str, Any]:
    matches, has_strong_match = rank_matching_incidents(query, local_incidents, top_k=3)
    local_context = (
        "\n".join(f"- {format_incident_for_memory(m)}" for m in matches)
        if matches
        else "No matching past incidents found."
    )

    if not config.has_hindsight:
        return {
            "source": "local_memory",
            "live_cloud": False,
            "has_strong_match": has_strong_match,
            "matches": matches,
            "raw_text": local_context,
        }

    try:
        client = Hindsight(base_url=config.hindsight_base_url, api_key=config.hindsight_api_key)
        remote_res = client.recall(bank_id=config.hindsight_bank_id, query=query)
        return {
            "source": f"hindsight_cloud:{config.hindsight_bank_id}",
            "live_cloud": True,
            "has_strong_match": has_strong_match,
            "matches": matches,
            "raw_text": f"[Hindsight Cloud]\n{remote_res}\n\n[Local Correlated Records]\n{local_context}",
        }
    except Exception as exc:
        return {
            "source": "local_fallback",
            "live_cloud": False,
            "has_strong_match": has_strong_match,
            "error": str(exc),
            "matches": matches,
            "raw_text": f"[Local Records]\n{local_context}\n\n[Cloud Note]\n{exc}",
        }


def retain_incident(config: AgentConfig, incident: dict[str, Any]) -> dict[str, Any]:
    content = format_incident_for_memory(incident)
    if not config.has_hindsight:
        return {
            "persisted_cloud": False,
            "status": "local_only",
            "content": content,
        }

    try:
        client = Hindsight(base_url=config.hindsight_base_url, api_key=config.hindsight_api_key)
        client.retain(bank_id=config.hindsight_bank_id, content=content)
        return {
            "persisted_cloud": True,
            "status": "saved_to_cloud",
            "content": content,
        }
    except Exception as exc:
        return {
            "persisted_cloud": False,
            "status": "error",
            "error": str(exc),
            "content": content,
        }


def verify_and_ground_response(
    config: AgentConfig,
    draft_response: str,
    evidence_ids: list[str],
    has_strong_match: bool,
    allowed_context: str,
    used_llm: bool = False,
) -> tuple[str, dict[str, Any]]:
    audit: dict[str, Any] = {
        "evidence_ids": evidence_ids,
        "has_strong_match": has_strong_match,
        "grounding_check": "rule_check",
        "hallucination_risk": "LOW" if has_strong_match else "NEW_INCIDENT_FIRST_PRINCIPLES",
        "notes": [],
    }

    if not draft_response.strip():
        return (
            "No safe action could be verified from current inputs. Check service logs, resource saturation, and recent deploys before taking destructive action.",
            {
                **audit,
                "hallucination_risk": "HIGH",
                "notes": ["Empty draft blocked."],
            },
        )

    cited_ids = re.findall(r"\bINC-\d+\b", draft_response)
    ungrounded_ids = [cid for cid in cited_ids if cid not in evidence_ids]
    if ungrounded_ids:
        audit["notes"].append(f"Referenced IDs outside top recall list: {', '.join(ungrounded_ids)}")

    if not used_llm or not config.has_groq:
        audit["notes"].append("Structured rule response (LLM bypassed or fallback active).")
        return draft_response, audit

    critic_prompt = f"""You are a sharp SRE & Incident Response Auditor advising a tester/debugger during a live outage.
Audit the DRAFT RESPONSE against ALLOWED EVIDENCE and the reported issue.
Rules:
- If there is NO past match in ALLOWED EVIDENCE, clearly frame the guidance as a fresh incident investigation (What / Why / How) and do NOT pretend a past incident ID caused or solved it.
- Do NOT invent exact metrics, timestamps, or commands that aren't supported.
- Keep it crisp, scannable, and action-ready so someone under pressure can act immediately.

HAS_PAST_MATCH: {has_strong_match}
ALLOWED EVIDENCE:
{allowed_context}

DRAFT RESPONSE:
{draft_response}

Return the clean, verified final response."""

    try:
        client = Groq(api_key=config.groq_api_key)
        critic_res = client.chat.completions.create(
            model=config.groq_model,
            messages=[{"role": "user", "content": critic_prompt}],
            temperature=0.0,
        )
        verified = critic_res.choices[0].message.content or draft_response
        audit["grounding_check"] = "verified_pass"
        return verified, audit
    except Exception as exc:
        audit["notes"].append(f"Auditor skipped due to API error: {exc}")
        return draft_response, audit


def _first_principles_fast_plan(service_label: str, error_log: str) -> str:
    return (
        f"**No past match in memory for `{service_label}`** — instant **What / Why / How** stabilization plan:\n\n"
        f"- **WHAT to do right now:** Check recent deploys/config/key changes on `{service_label}`, inspect top error stack/pool/queue metrics, and isolate or roll back the latest change if it aligns with `{error_log.strip()[:140]}`.\n"
        f"- **WHY:** Sudden crashes or spikes usually come from a recent bad change, exhausted resource pools, or retry/lock cascades.\n"
        f"- **HOW to stabilize safely:** Contain traffic/blast radius first; do **not** blind-restart or bulk-kill active sessions before checking whether retries or locks will immediately re-trigger the crash."
    )


def _matched_fast_plan(service_label: str, matches: list[dict[str, Any]]) -> str:
    top = matches[0]
    failed_lines = [
        f"- **DO NOT:** {f.get('action')} — *{f.get('impact')}*"
        for m in matches
        for f in m.get("failed_fixes", [])
        if isinstance(f, dict)
    ]
    return (
        f"### Instant Stabilization (`{top.get('id')}` · `{service_label}`)\n"
        f"- **DO NOW:** {top.get('working_fix')}\n"
        f"- **WHY:** Matches `{top.get('id')}` — {top.get('root_cause')}.\n"
        f"- **GUARDRAIL:** {top.get('runbook_rule')}\n\n"
        f"### Do Not Repeat\n"
        + ("\n".join(failed_lines) if failed_lines else "- No prior failed fixes recorded.")
    )


def generate_diagnosis(
    config: AgentConfig,
    error_log: str,
    service_hint: str,
    recall_payload: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    matches = recall_payload.get("matches", [])
    has_strong_match = bool(recall_payload.get("has_strong_match", False))
    evidence_ids = [str(m.get("id", "")) for m in matches if m.get("id")]
    service_label = str(service_hint.strip() or (matches[0].get("service") if matches else "affected-service"))

    fallback_text = (
        _matched_fast_plan(service_label, matches)
        if has_strong_match and matches
        else _first_principles_fast_plan(service_label, error_log)
    )

    if not config.has_groq:
        return verify_and_ground_response(
            config, fallback_text, evidence_ids, has_strong_match, recall_payload.get("raw_text", ""), used_llm=False
        )

    if has_strong_match:
        prompt = f"""You are an urgent Incident Response Lead giving a tester/debugger a FAST stabilization summary during a live outage.
Keep it ultra-clear, scannable, and free of fluff so they can act in seconds.

SERVICE: {service_label}
ALERT / ERROR:
{error_log}

PAST INCIDENTS:
{recall_payload.get("raw_text", "")}

Format concisely:
### Instant Stabilization
- **DO NOW:** exact fix grounded in matched incident ID(s)
- **WHY:** 1-line root cause link
- **GUARDRAIL:** 1-line rule to prevent re-triggering
### Do Not Repeat
- Bullet each known failed fix and why it hurt."""
    else:
        prompt = f"""You are an urgent Incident Response Lead giving a tester/debugger a FAST stabilization summary when there is NO past incident match.
Be direct and scannable:
### No Past Match — Fast What / Why / How
- **WHAT:** exact checks/actions first
- **WHY:** why those signals matter
- **HOW:** safe stabilization step + what NOT to do blindly

SERVICE: {service_label}
ALERT / ERROR:
{error_log}

MEMORY CHECK:
{recall_payload.get("raw_text", "")}"""

    try:
        client = Groq(api_key=config.groq_api_key)
        completion = client.chat.completions.create(
            model=config.groq_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
        )
        draft = (completion.choices[0].message.content or "").strip() or fallback_text
        return verify_and_ground_response(
            config, draft, evidence_ids, has_strong_match, recall_payload.get("raw_text", ""), used_llm=True
        )
    except Exception as exc:
        combined = f"> *Groq note ({exc}) — showing instant fallback summary.*\n\n{fallback_text}"
        out, audit = verify_and_ground_response(
            config, combined, evidence_ids, has_strong_match, recall_payload.get("raw_text", ""), used_llm=False
        )
        audit["notes"].append(f"Groq fallback triggered: {exc}")
        return out, audit


def generate_deep_dive_report(
    config: AgentConfig,
    error_log: str,
    service_hint: str,
    recall_payload: dict[str, Any],
) -> str:
    """
    Post-stabilization pin-to-pin crash anatomy, forensics checklist, and system hardening plan.
    Intentionally thorough and distinct from the rapid Fast Stabilize summary.
    """
    matches = recall_payload.get("matches", [])
    has_strong_match = bool(recall_payload.get("has_strong_match", False))
    service_label = str(service_hint.strip() or (matches[0].get("service") if matches else "affected-service"))

    def _build_detailed_fallback() -> str:
        if has_strong_match and matches:
            top = matches[0]
            inc_id = top.get("id", "PAST-INC")
            root_cause = top.get("root_cause", "Correlated resource/dependency saturation")
            working_fix = top.get("working_fix", "Apply verified containment and drain backlog")
            rule = top.get("runbook_rule", "Enforce pre-release check and bounded retries")
            failed_items = [
                f"- Failed attempt: **{f.get('action')}** -> Impact: {f.get('impact')}"
                for m in matches
                for f in m.get("failed_fixes", [])
                if isinstance(f, dict)
            ]
            traps_block = "\n".join(failed_items) if failed_items else "- No prior failed fix recorded for this match."
            return (
                f"## Full Deep-Dive & Hardening Report · `{service_label}` (Ref: `{inc_id}`)\n\n"
                f"### 1. Crash Anatomy & Domino Cascade\n"
                f"- **Observed Failure Signal:** `{error_log.strip()}`\n"
                f"- **Root Cause Mechanism:** {root_cause}\n"
                f"- **How a Small Trigger Becomes a Major Outage:** Even a minor fault (a single bad config line, syntax/type/null defect, lock contention, or one slow node) can stall threads or connection pools, causing retries to pile up and turning a localized issue into widespread latency or 5xx errors.\n"
                f"- **Stabilization Baseline:** {working_fix}\n\n"
                f"### 2. Pin-to-Pin Debugger Forensics Checklist (After Containment)\n"
                f"- **Exact Timeline Alignment:** Compare the first error timestamp against recent deployments, config/secret rotations, cron jobs, and traffic spikes.\n"
                f"- **Stack & Dependency Trace:** Pull full stack traces, upstream/downstream error codes, queue depths, lock wait chains, and pool utilization (`active`, `idle`, `wait_time`).\n"
                f"- **Known Anti-Patterns to Audit:**\n"
                f"{traps_block}\n\n"
                f"### 3. System Hardening & Prevention Plan (Make It Stronger)\n"
                f"- **Mandatory Guardrail:** {rule}\n"
                f"- **Resilience & Backpressure:** Enforce strict request/connection timeouts, bounded exponential backoff with jitter, circuit breakers, and load shedding before pools saturate.\n"
                f"- **Testing & Early Detection:** Add automated regression/load tests covering this failure mode and alert on leading indicators (queue lag, pool wait time, retry rate) before user-facing errors spike.\n"
                f"- **Memory Retention:** Log final root-cause notes and metrics in **Retain Outcome** so future responders get instant context."
            )

        return (
            f"## Full Deep-Dive & Hardening Report · `{service_label}` (New Incident Investigation)\n\n"
            f"### 1. Crash Anatomy & Domino Cascade\n"
            f"- **Observed Failure Signal:** `{error_log.strip()}`\n"
            f"- **How a Tiny Mistake Causes Extensive Damage:** A single defect (such as a missing/bad token or semicolon/compile/runtime bug, bad config value, or unhandled edge case) or a single failing server can trigger cascading retries, thread/connection pool exhaustion, queue buildup, and cross-service timeouts.\n\n"
            f"### 2. Pin-to-Pin Debugger Forensics Checklist\n"
            f"- **Change & Release Diff:** Inspect the latest commit, config diff, environment variables, feature flags, and key/cert states around the exact start of the incident.\n"
            f"- **Saturation & Bottleneck Audit:** Check CPU, heap/GC pauses, memory/OOM kills, thread pool states, DB/cache connection pools, disk/network I/O, and slow queries/locks.\n"
            f"- **Blast Radius Mapping:** Identify every upstream caller and downstream dependency affected, plus any partial/corrupted state left behind during recovery.\n\n"
            f"### 3. System Hardening & Prevention Plan (Make It Stronger)\n"
            f"- **Code & Config Gates:** Add build/lint/type/contract checks and staged canary rollouts with automatic rollback on error-budget burn.\n"
            f"- **Blast-Radius Controls:** Add explicit timeouts, concurrency caps, circuit breakers, and dead-letter/retry limits so one bad call or unhealthy server cannot exhaust shared pools.\n"
            f"- **Alerting & Runbook Capture:** Alert on early saturation and retry spikes, then save the confirmed root cause and fix under **Retain Outcome**."
        )

    if not config.has_groq:
        return _build_detailed_fallback()

    prompt = f"""You are a Principal Reliability Engineer writing a detailed, thorough **Post-Stabilization Deep-Dive & Hardening Report** for engineers and debuggers AFTER immediate stabilization.
Do NOT write a short summary or repeat the quick fix bullets—provide a comprehensive technical breakdown with four clear sections:
1. **Crash Anatomy & Domino Cascade** (how a small error, bad change, or single server issue snowballs across dependencies and user traffic)
2. **Pin-to-Pin Debugger Forensics Checklist** (specific logs, stack/trace signals, diffs, pool/queue/lock metrics, and edge cases to verify pin-to-pin)
3. **Code, Config & Infrastructure Hardening** (concrete changes to prevent recurrence, eliminate single points of failure, and enforce safe boundaries)
4. **Detection, Testing & Runbook Follow-Up** (regression tests, early-warning alerts, and what to record in incident memory)

SERVICE: {service_label}
ERROR / CRASH LOG:
{error_log}
HAS_STRONG_MATCH: {has_strong_match}
MEMORY CONTEXT:
{recall_payload.get("raw_text", "")}"""

    try:
        client = Groq(api_key=config.groq_api_key)
        res = client.chat.completions.create(
            model=config.groq_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=1400,
        )
        content = (res.choices[0].message.content or "").strip()
        return content if len(content) > 250 else _build_detailed_fallback()
    except Exception as exc:
        return f"> *Groq deep-dive fallback ({exc}):*\n\n" + _build_detailed_fallback()


def generate_living_runbook(config: AgentConfig, incidents: list[dict[str, Any]]) -> str:
    if config.has_hindsight:
        try:
            client = Hindsight(base_url=config.hindsight_base_url, api_key=config.hindsight_api_key)
            res = client.reflect(
                bank_id=config.hindsight_bank_id,
                query=(
                    "Create a clear, action-first incident runbook from stored incidents. "
                    "Highlight what NOT to repeat, verified fixes, and key guardrails."
                ),
            )
            return str(res)
        except Exception as exc:
            header = f"> *Compiled from local incident store (cloud note: {exc}).*\n\n"
    else:
        header = "> *Compiled from local incident store.*\n\n"

    lines = [header, "### Incident Playbooks & Guardrails\n"]
    for inc in incidents:
        fails = ", ".join(f"`{f.get('action')}`" for f in inc.get("failed_fixes", []) if isinstance(f, dict)) or "None"
        lines.append(
            f"- **{inc.get('id')} · `{inc.get('service')}` ({inc.get('severity')})**\n"
            f"  - **Do first:** {inc.get('working_fix')}\n"
            f"  - **Avoid:** {fails}\n"
            f"  - **Rule:** {inc.get('runbook_rule')}"
        )
    return "\n".join(lines)


def build_new_incident(
    service: str,
    severity: str,
    error_signature: str,
    root_cause: str,
    failed_action: str,
    failed_impact: str,
    working_fix: str,
    runbook_rule: str,
    mttr_minutes: int,
    loss_avoided_usd: int,
    existing_count: int,
) -> dict[str, Any]:
    failed_fixes = []
    if failed_action.strip():
        failed_fixes.append({
            "action": failed_action.strip(),
            "impact": failed_impact.strip() or "Increased recovery time or side effects",
        })
    return {
        "id": f"INC-{2200 + existing_count + 1}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "service": service.strip() or "core-service",
        "severity": severity,
        "error_signature": error_signature.strip(),
        "root_cause": root_cause.strip() or "Under investigation / correlated with recent change",
        "failed_fixes": failed_fixes,
        "working_fix": working_fix.strip(),
        "mttr_minutes": int(mttr_minutes),
        "estimated_loss_avoided_usd": int(loss_avoided_usd),
        "runbook_rule": runbook_rule.strip() or f"Verify {working_fix.strip()} before closing incident.",
    }