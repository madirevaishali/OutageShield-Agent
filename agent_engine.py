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
    groq_model: str = "openai/gpt-oss-120b"

    @classmethod
    def from_env(cls) -> "AgentConfig":
        return cls(
            hindsight_api_key=os.getenv("HINDSIGHT_API_KEY", "").strip().strip('"').strip("'"),
            hindsight_bank_id=(os.getenv("HINDSIGHT_BANK_ID", "incident-ops-bank").strip() or "incident-ops-bank"),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip().strip('"').strip("'"),
            hindsight_base_url=(os.getenv("HINDSIGHT_BASE_URL", "https://api.hindsight.ai").strip()),
            groq_model=(os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()),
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


def infer_severity(query: str, matches: list[dict[str, Any]]) -> str:
    q = query.lower()
    if any(
        k in q
        for k in [
            "sev-1",
            "sev1",
            "p1",
            "outage",
            "deadlock",
            "502",
            "503",
            "connectionpool",
            "401 spike",
            "data too large",
        ]
    ):
        return "SEV-1"
    if matches:
        sevs = [str(m.get("severity", "SEV-2")) for m in matches]
        if "SEV-1" in sevs:
            return "SEV-1"
    return "SEV-2"


def detect_signal_mismatch(service_label: str, error_log: str, bottleneck: str) -> str | None:
    if not bottleneck or bottleneck == "Not specified":
        return None
    blob = f"{service_label} {error_log}".lower()
    b_low = bottleneck.lower()
    if "locks / deadlocks" in b_low and not any(k in blob for k in ["deadlock", "lock", "replication", "lag", "db", "sql", "table"]):
        return f"Selected bottleneck '{bottleneck}' does not clearly appear in the alert/service text — verify DB/lock metrics directly."
    if "auth / certs / keys" in b_low and not any(k in blob for k in ["jwt", "auth", "401", "token", "cert", "tls", "key", "login"]):
        return f"Selected bottleneck '{bottleneck}' does not clearly appear in the alert/service text — confirm whether auth/TLS is impacted or a secondary symptom."
    if "connection / thread pool" in b_low and not any(k in blob for k in ["pool", "connection", "redis", "thread", "worker", "exhausted", "latency"]):
        return f"Selected bottleneck '{bottleneck}' was not explicitly named in the alert — inspect pool active/wait metrics to confirm."
    return None


def pinpoint_root_causes(
    service_label: str,
    error_log: str,
    bottleneck: str,
    change_context: str,
    matches: list[dict[str, Any]],
) -> list[dict[str, str]]:
    hypotheses: list[dict[str, str]] = []
    if matches:
        top = matches[0]
        hypotheses.append({
            "rank": "P1 · Primary Match",
            "cause": str(top.get("root_cause", "Correlated saturation or retry amplification")),
            "proof_check": f"Compare current error pattern against {top.get('id')} ({top.get('error_signature', '')}) and verify pool/queue/lock state.",
        })
    if change_context:
        hypotheses.append({
            "rank": "P2 · Change Regression",
            "cause": f"Side effect introduced by '{change_context}' on {service_label}",
            "proof_check": "Diff recent config/code/key changes against the first timestamp where error rate or latency climbed.",
        })
    b_label = bottleneck or "Shared resource / dependency saturation"
    hypotheses.append({
        "rank": "P3 · Saturation & Cascade",
        "cause": f"{b_label} amplifying upstream retries or downstream slowness",
        "proof_check": "Check active vs. max pool/worker capacity, queue depth, and retry rate before issuing restarts.",
    })
    return hypotheses[:3]


def build_tester_copilot_steps(
    service_label: str,
    bottleneck: str,
    change_context: str,
    matches: list[dict[str, Any]],
) -> list[dict[str, str]]:
    top = matches[0] if matches else {}
    containment = (
        str(top.get("working_fix"))
        if top.get("working_fix")
        else f"Cap retries, isolate unhealthy dependency/change on {service_label}, and hold destructive resets."
    )
    guardrail = (
        str(top.get("runbook_rule"))
        if top.get("runbook_rule")
        else "Do not restart nodes or kill active sessions blindly until locks, queues, and recent diffs are checked."
    )
    focus = bottleneck or change_context or "service error logs, pool saturation, and recent deploy diff"
    return [
        {
            "phase": "1. Agent + Tester Containment",
            "action": containment,
        },
        {
            "phase": "2. Tester Verification Gate",
            "action": f"Re-test critical path on {service_label} while checking {focus}; confirm error rate and p99 latency trend down.",
        },
        {
            "phase": "3. Guardrail & Memory Lock",
            "action": f"{guardrail} Once verified, log outcome in Retain Outcome so future runs skip trial-and-error.",
        },
    ]


def build_cascade_stages(
    service_label: str,
    error_log: str,
    bottleneck: str,
    change_context: str,
    matches: list[dict[str, Any]],
) -> dict[str, str]:
    top = matches[0] if matches else {}
    trigger = change_context or (top.get("root_cause") if top else "Recent deploy, config flip, or traffic/batch trigger")
    resource = bottleneck or (top.get("service") if top else f"{service_label} shared pool/compute")
    containment = (
        top.get("working_fix")
        if top
        else f"Throttle retries/load, contain blast radius on {service_label}, and verify locks/queues before restarts."
    )
    return {
        "trigger": str(trigger),
        "resource": str(resource),
        "containment": str(containment),
    }


def assess_blast_radius(service_label: str, error_log: str, bottleneck: str, change_context: str) -> dict[str, str]:
    combined = f"{service_label} {error_log} {bottleneck} {change_context}".lower()
    if any(k in combined for k in ["auth", "token", "jwt", "401", "login"]):
        scope = "High — blocks authentication/login across web, mobile, and downstream APIs."
    elif any(k in combined for k in ["redis", "pool", "connectionpool", "db", "deadlock", "replication"]):
        scope = "High — shared data/pool contention can stall upstream workers and trigger retry cascades."
    elif any(k in combined for k in ["kafka", "consumer", "rebalance", "dlq", "queue", "webhook"]):
        scope = "Moderate-to-High — async lag or backlog growth delays downstream processing and retries."
    elif any(k in combined for k in ["gateway", "502", "504", "timeout", "ingress"]):
        scope = "High — edge/gateway timeouts impact external traffic entry points."
    else:
        scope = "Targeted — inspect upstream callers, shared pools, and recent release/config diffs."

    safety_check = (
        "Before restarting pods, rolling back, or killing connections: verify active locks/queues, "
        "check whether retry storms are active, and confirm rollback won't drop in-flight state."
    )
    return {"blast_radius": scope, "safety_check": safety_check}


def rank_matching_incidents(
    query: str, incidents: list[dict[str, Any]], top_k: int = 3
) -> tuple[list[dict[str, Any]], bool]:
    q_tokens = _tokenize(query)
    scored: list[tuple[int, dict[str, Any], list[str], bool]] = []
    for inc in incidents:
        inc_tokens = _tokenize(
            " ".join([
                str(inc.get("id", "")),
                str(inc.get("service", "")),
                str(inc.get("severity", "")),
                str(inc.get("error_signature", "")),
                str(inc.get("root_cause", "")),
                str(inc.get("working_fix", "")),
                str(inc.get("runbook_rule", "")),
                " ".join(x.get("action", "") for x in inc.get("failed_fixes", []) if isinstance(x, dict)),
            ])
        )
        shared = sorted(q_tokens & inc_tokens)
        overlap = len(shared)
        svc = str(inc.get("service", "")).strip().lower()
        svc_hit = bool(svc and svc in query.lower())
        service_bonus = 3 if svc_hit else 0
        total_score = overlap + service_bonus
        scored.append((total_score, inc, shared[:5], svc_hit))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_score = scored[0][0] if scored else 0
    strong_matches: list[dict[str, Any]] = []
    for score, inc, shared, svc_hit in scored[:top_k]:
        if score >= 2:
            enriched = dict(inc)
            enriched["_match_score"] = score
            enriched["_matched_terms"] = shared
            enriched["_service_match"] = svc_hit
            strong_matches.append(enriched)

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


def recall_memories(
    config: AgentConfig,
    query: str,
    local_incidents: list[dict[str, Any]],
    bottleneck: str = "",
    change_context: str = "",
) -> dict[str, Any]:
    matches, has_strong_match = rank_matching_incidents(query, local_incidents, top_k=3)
    inferred_sev = infer_severity(f"{query} {bottleneck} {change_context}", matches)
    local_context = (
        "\n".join(f"- {format_incident_for_memory(m)}" for m in matches)
        if matches
        else "No matching past incidents found."
    )
    tester_meta = f"Bottleneck={bottleneck or 'Unspecified'} | RecentChange={change_context or 'Unspecified'}"

    if not config.has_hindsight:
        return {
            "source": "local_memory",
            "live_cloud": False,
            "has_strong_match": has_strong_match,
            "inferred_severity": inferred_sev,
            "matches": matches,
            "raw_text": f"[Tester Signals] {tester_meta}\n\n{local_context}",
        }

    try:
        client = Hindsight(base_url=config.hindsight_base_url, api_key=config.hindsight_api_key)
        remote_res = client.recall(bank_id=config.hindsight_bank_id, query=f"{query} ({tester_meta})")
        return {
            "source": f"hindsight_cloud:{config.hindsight_bank_id}",
            "live_cloud": True,
            "has_strong_match": has_strong_match,
            "inferred_severity": inferred_sev,
            "matches": matches,
            "raw_text": f"[Tester Signals] {tester_meta}\n\n[Hindsight Cloud]\n{remote_res}\n\n[Local Correlated Records]\n{local_context}",
        }
    except Exception as exc:
        return {
            "source": "local_fallback",
            "live_cloud": False,
            "has_strong_match": has_strong_match,
            "inferred_severity": inferred_sev,
            "error": str(exc),
            "matches": matches,
            "raw_text": f"[Tester Signals] {tester_meta}\n\n[Local Records]\n{local_context}\n\n[Cloud Note]\n{exc}",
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
        audit["notes"].append("Structured rule/single-pass response (extra LLM critic skipped for speed).")
        return draft_response, audit

    critic_prompt = f"""You are a sharp SRE & Incident Response Auditor advising a responder/debugger during a live outage.
Audit the DRAFT RESPONSE against ALLOWED EVIDENCE and the reported issue.
Rules:
- If there is NO past match in ALLOWED EVIDENCE, clearly frame the guidance as a fresh incident investigation (What / Why / How) and do NOT pretend a past incident ID caused or solved it.
- Do NOT invent exact metrics, timestamps, or fake commands that aren't grounded.
- Keep it crisp, scannable, and action-ready so someone under pressure can act immediately.

HAS_PAST_MATCH: {has_strong_match}
ALLOWED EVIDENCE:
{allowed_context}

DRAFT RESPONSE:
{draft_response}

Return the clean, verified final response."""

    try:
        client = Groq(api_key=config.groq_api_key, timeout=15.0)
        critic_res = client.chat.completions.create(
            model=config.groq_model,
            messages=[{"role": "user", "content": critic_prompt}],
            temperature=0.0,
            max_tokens=500,
        )
        verified = critic_res.choices[0].message.content or draft_response
        audit["grounding_check"] = "verified_pass"
        return verified, audit
    except Exception as exc:
        audit["notes"].append(f"Auditor skipped due to API error: {exc}")
        return draft_response, audit


def _first_principles_fast_plan(service_label: str, error_log: str, bottleneck: str, change_context: str) -> str:
    ctx_line = f" (Bottleneck: `{bottleneck}` · Change: `{change_context}`)" if (bottleneck or change_context) else ""
    return (
        f"**No past match in memory for `{service_label}`**{ctx_line} — instant **What / Why / How** stabilization plan:\n\n"
        f"- **WHAT to do right now:** Inspect recent deployments/config/secret changes on `{service_label}`, check connection/thread pool & queue saturation, and isolate or roll back the latest change if it aligns with `{error_log.strip()[:140]}`.\n"
        f"- **WHY:** Sudden crashes or spikes usually stem from a bad deploy/config change, pool/memory exhaustion, or cascading retries/locks.\n"
        f"- **HOW to stabilize safely:** Throttle retries/traffic and contain blast radius first; avoid blind pod restarts or bulk connection kills before checking active locks and queues.\n"
        f"- **VERIFY:** `kubectl get pods,svc -l app={service_label}` and confirm error rate/latency drop + queue/pool stabilization."
    )


def _matched_fast_plan(service_label: str, matches: list[dict[str, Any]]) -> str:
    top = matches[0]
    terms = ", ".join(top.get("_matched_terms", [])) or "signature & service context"
    failed_lines = [
        f"- **DO NOT:** {f.get('action')} — *{f.get('impact')}*"
        for m in matches
        for f in m.get("failed_fixes", [])
        if isinstance(f, dict)
    ]
    return (
        f"### Instant Stabilization (`{top.get('id')}` · `{service_label}`)\n"
        f"- **DO NOW:** {top.get('working_fix')}\n"
        f"- **WHY:** Matches `{top.get('id')}` ({terms}) — {top.get('root_cause')}.\n"
        f"- **GUARDRAIL:** {top.get('runbook_rule')}\n"
        f"- **VERIFY:** Confirm error rate, p99 latency, and pool/queue depth return to healthy baseline.\n\n"
        f"### Do Not Repeat\n"
        + ("\n".join(failed_lines) if failed_lines else "- No prior failed fixes recorded.")
    )


def generate_diagnosis(
    config: AgentConfig,
    error_log: str,
    service_hint: str,
    recall_payload: dict[str, Any],
    bottleneck: str = "",
    change_context: str = "",
) -> tuple[str, dict[str, Any]]:
    matches = recall_payload.get("matches", [])
    has_strong_match = bool(recall_payload.get("has_strong_match", False))
    evidence_ids = [str(m.get("id", "")) for m in matches if m.get("id")]
    service_label = str(service_hint.strip() or (matches[0].get("service") if matches else "affected-service"))

    fallback_text = (
        _matched_fast_plan(service_label, matches)
        if has_strong_match and matches
        else _first_principles_fast_plan(service_label, error_log, bottleneck, change_context)
    )

    if not config.has_groq:
        return verify_and_ground_response(
            config, fallback_text, evidence_ids, has_strong_match, recall_payload.get("raw_text", ""), used_llm=False
        )

    if has_strong_match:
        prompt = f"""You are an urgent Incident Response Lead giving a responder a FAST stabilization summary during a live outage.
Keep it ultra-clear, scannable, and practical with concrete diagnostic/verification steps—no fluff.

SERVICE: {service_label}
PRIMARY BOTTLENECK: {bottleneck or "Not specified"}
RECENT CHANGE: {change_context or "Not specified"}
ALERT / ERROR:
{error_log}

PAST INCIDENTS:
{recall_payload.get("raw_text", "")}

Format concisely:
### Instant Stabilization
- **DO NOW:** exact fix grounded in matched incident ID(s)
- **WHY:** 1-line root cause link
- **GUARDRAIL:** 1-line rule to prevent re-triggering
- **VERIFY:** 1 concrete check/command to confirm recovery
### Do Not Repeat
- Bullet each known failed fix and why it hurt."""
    else:
        prompt = f"""You are an urgent Incident Response Lead giving a responder a FAST stabilization summary when there is NO past incident match.
Be direct, scannable, and include a concrete first-check command/signal:
### No Past Match — Fast What / Why / How
- **WHAT:** exact checks/actions first
- **WHY:** why those signals matter
- **HOW:** safe stabilization step + what NOT to do blindly
- **VERIFY:** concrete signal or command to confirm stabilization

SERVICE: {service_label}
PRIMARY BOTTLENECK: {bottleneck or "Not specified"}
RECENT CHANGE: {change_context or "Not specified"}
ALERT / ERROR:
{error_log}

MEMORY CHECK:
{recall_payload.get("raw_text", "")}"""

    try:
        client = Groq(api_key=config.groq_api_key, timeout=15.0)
        completion = client.chat.completions.create(
            model=config.groq_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.1,
            max_tokens=600,
        )
        draft = (completion.choices[0].message.content or "").strip() or fallback_text
        return verify_and_ground_response(
            config, draft, evidence_ids, has_strong_match, recall_payload.get("raw_text", ""), used_llm=False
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
    bottleneck: str = "",
    change_context: str = "",
) -> str:
    matches = recall_payload.get("matches", [])
    has_strong_match = bool(recall_payload.get("has_strong_match", False))
    service_label = str(service_hint.strip() or (matches[0].get("service") if matches else "affected-service"))

    def _build_detailed_fallback() -> str:
        ctx_note = f" (Bottleneck: `{bottleneck}`, Change: `{change_context}`)" if (bottleneck or change_context) else ""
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
                f"## Full Deep-Dive & Hardening Report · `{service_label}`{ctx_note} (Ref: `{inc_id}`)\n\n"
                f"### 1. Crash Anatomy & Domino Cascade\n"
                f"- **Observed Failure Signal:** `{error_log.strip()}`\n"
                f"- **Root Cause Mechanism:** {root_cause}\n"
                f"- **How a Small Trigger Becomes a Major Outage:** A minor fault (bad config line, syntax/runtime/null bug, lock contention, or one slow node) can stall threads or connection pools, triggering retry storms and cascading latency or 5xx errors across dependent services.\n"
                f"- **Stabilization Baseline:** {working_fix}\n\n"
                f"### 2. Pin-to-Pin Debugger Forensics Checklist (After Containment)\n"
                f"- **Exact Timeline Alignment:** Compare first error timestamp against recent deployments, config/key rotations, cron jobs, and traffic spikes.\n"
                f"- **Stack & Dependency Trace:** Inspect stack traces, upstream/downstream status codes, queue depth, lock waits, and pool utilization (`active`, `idle`, `wait_time`).\n"
                f"- **Known Anti-Patterns to Audit:**\n"
                f"{traps_block}\n\n"
                f"### 3. System Hardening & Prevention Plan (Make It Stronger)\n"
                f"- **Mandatory Guardrail:** {rule}\n"
                f"- **Resilience & Backpressure:** Enforce explicit timeouts, bounded retry backoff with jitter, circuit breakers, and load shedding before pools saturate.\n\n"
                f"### 4. Post-Crash Study & QA Verification Plan\n"
                f"- **Reproduce & Test:** Add an automated regression/fault-injection test covering this exact failure signature and recovery path.\n"
                f"- **Earlier Alerting:** Alert on leading saturation/queue/retry thresholds before user-facing errors spike, then save lessons in **Retain Outcome**."
            )

        return (
            f"## Full Deep-Dive & Hardening Report · `{service_label}`{ctx_note} (New Incident Investigation)\n\n"
            f"### 1. Crash Anatomy & Domino Cascade\n"
            f"- **Observed Failure Signal:** `{error_log.strip()}`\n"
            f"- **How a Tiny Mistake Causes Extensive Damage:** A small defect (bad config value, unhandled null/type/syntax bug, or single slow/unhealthy server) can trigger retry storms, pool/thread exhaustion, queue buildup, and cross-service timeouts.\n\n"
            f"### 2. Pin-to-Pin Debugger Forensics Checklist\n"
            f"- **Change & Release Diff:** Inspect the latest commit, config diff, env vars, feature flags, and cert/key states around the incident start time.\n"
            f"- **Saturation & Bottleneck Audit:** Check CPU, heap/GC pauses, memory/OOM kills, thread pools, DB/cache connection pools, disk/network I/O, and locks/slow queries.\n"
            f"- **Blast Radius Mapping:** Identify affected upstream/downstream services and any partial state or stuck queue items left after recovery.\n\n"
            f"### 3. System Hardening & Prevention Plan (Make It Stronger)\n"
            f"- **Code & Config Gates:** Add build/lint/type/config validation checks and progressive canary rollouts with automatic rollback.\n"
            f"- **Blast-Radius Controls:** Enforce strict timeouts, concurrency caps, circuit breakers, and retry budgets so one bad call or node cannot exhaust shared pools.\n\n"
            f"### 4. Post-Crash Study & QA Verification Plan\n"
            f"- **Reproduce & Test:** Write a targeted test reproducing the failure condition and verifying safe fallback behavior.\n"
            f"- **Earlier Alerting & Memory:** Alert on early saturation and retry spikes, then record the root cause and guardrail in **Retain Outcome**."
        )

    if not config.has_groq:
        return _build_detailed_fallback()

    prompt = f"""You are a Principal Reliability Engineer writing a detailed, thorough **Post-Stabilization Deep-Dive, Study & Hardening Report** for engineers, testers, and debuggers AFTER immediate stabilization.
Provide a comprehensive technical breakdown with four clear sections:
1. **Crash Anatomy & Domino Cascade** (how a small error, bad change, or single server issue snowballs across dependencies and user traffic)
2. **Pin-to-Pin Debugger Forensics Checklist** (specific logs, stack/trace signals, diffs, pool/queue/lock metrics, and edge cases to verify pin-to-pin)
3. **Code, Config & Infrastructure Hardening** (concrete changes to prevent recurrence, eliminate single points of failure, and enforce safe boundaries)
4. **Post-Crash Study, QA Testing & Runbook Follow-Up** (how a tester reproduces/verifies the fix, regression/load tests to add, early-warning alerts, and what to save in incident memory)

SERVICE: {service_label}
PRIMARY BOTTLENECK: {bottleneck or "Not specified"}
RECENT CHANGE: {change_context or "Not specified"}
ERROR / CRASH LOG:
{error_log}
HAS_STRONG_MATCH: {has_strong_match}
MEMORY CONTEXT:
{recall_payload.get("raw_text", "")}"""

    try:
        client = Groq(api_key=config.groq_api_key, timeout=20.0)
        res = client.chat.completions.create(
            model=config.groq_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=1100,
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


def build_tester_outcome_incident(
    service: str,
    error_signature: str,
    bottleneck: str,
    change_context: str,
    test_verdict: str,
    action_taken: str,
    observation: str,
    guardrail_rule: str,
    existing_count: int,
) -> dict[str, Any]:
    verdict_norm = test_verdict.strip().lower()
    failed_fixes: list[dict[str, str]] = []
    if "fail" in verdict_norm or "worse" in verdict_norm or "avoid" in verdict_norm:
        working_fix = "Hold risky action; isolate change/bottleneck and verify pool/lock/queue state before retry."
        if action_taken.strip():
            failed_fixes.append({
                "action": action_taken.strip(),
                "impact": observation.strip() or "Tester reported failure or regression during error simulation",
            })
        root_cause = (
            f"Failed test action '{action_taken.strip() or 'action'}' under "
            f"{bottleneck or 'error load'} ({change_context or 'change context'})"
        )
    else:
        working_fix = action_taken.strip() or observation.strip() or "Verified stabilization action during error test"
        root_cause = observation.strip() or f"Confirmed behavior for {bottleneck or 'crash signal'} ({change_context or 'change context'})"

    return {
        "id": f"INC-{2200 + existing_count + 1}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "service": service.strip() or "core-service",
        "severity": "SEV-1",
        "error_signature": error_signature.strip(),
        "root_cause": root_cause,
        "failed_fixes": failed_fixes,
        "working_fix": working_fix,
        "mttr_minutes": 15,
        "estimated_loss_avoided_usd": 25000,
        "runbook_rule": guardrail_rule.strip() or f"Tester check ({test_verdict}): {working_fix}",
    }
