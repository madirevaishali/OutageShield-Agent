from __future__ import annotations

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from groq import Groq
from hindsight_client import Hindsight

BASE_DIR = Path(__file__).resolve().parent
SEED_FILE = BASE_DIR / "incidents_seed.json"
RUNTIME_FILE = BASE_DIR / "incidents_runtime.json"

# A past incident is only called a "match" at or above this similarity (0-100).
STRONG_MATCH_MIN_SIMILARITY = 40

_POOL = ThreadPoolExecutor(max_workers=4)


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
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


# --------------------------------------------------------------------------- #
# Storage (seed + runtime incidents survive a server restart)
# --------------------------------------------------------------------------- #
def _read_json_list(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def load_seed_incidents(path: Path = SEED_FILE) -> list[dict[str, Any]]:
    return _read_json_list(path)


def load_all_incidents() -> list[dict[str, Any]]:
    """Runtime (newest first) followed by the seed incidents."""
    return _read_json_list(RUNTIME_FILE) + load_seed_incidents()


def persist_runtime_incident(incident: dict[str, Any]) -> None:
    items = _read_json_list(RUNTIME_FILE)
    items.insert(0, incident)
    try:
        RUNTIME_FILE.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass  # persistence is best-effort; never break an incident because of it


def _with_timeout(fn: Callable[[], Any], seconds: float) -> Any:
    fut = _POOL.submit(fn)
    try:
        return fut.result(timeout=seconds)
    except FutureTimeout:
        raise TimeoutError(f"timed out after {seconds:.0f}s")


# --------------------------------------------------------------------------- #
# Matching
# --------------------------------------------------------------------------- #
_STOP = {
    "the", "and", "for", "with", "from", "into", "error", "failed", "fix", "service", "down", "crash",
    "detected", "exceeded", "after", "during", "across", "table", "this", "that", "was", "were",
}


def _tokenize(text: str) -> set[str]:
    tokens = {t.lower() for t in re.findall(r"[a-zA-Z0-9_-]{3,}", text)}
    return tokens - _STOP


def infer_severity(query: str, matches: list[dict[str, Any]]) -> str:
    q = query.lower()
    if any(
        k in q
        for k in ["sev-1", "sev1", "p1", "outage", "deadlock", "502", "503", "connectionpool", "401 spike", "data too large"]
    ):
        return "SEV-1"
    if matches:
        sevs = [str(m.get("severity", "SEV-2")) for m in matches]
        if "SEV-1" in sevs:
            return "SEV-1"
    return "SEV-2"


def rank_matching_incidents(
    query: str, incidents: list[dict[str, Any]], top_k: int = 3
) -> tuple[list[dict[str, Any]], bool]:
    """Rank past incidents. Similarity (0-100) blends signature overlap, query coverage and service match."""
    q_tokens = _tokenize(query)
    q_low = query.lower()
    scored: list[tuple[int, int, dict[str, Any], list[str], bool]] = []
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
        sig_tokens = _tokenize(str(inc.get("error_signature", "")))
        shared = sorted(q_tokens & inc_tokens)
        overlap = len(shared)
        svc = str(inc.get("service", "")).strip().lower()
        svc_hit = bool(svc and svc in q_low)

        sig_cov = len(q_tokens & sig_tokens) / max(1, len(sig_tokens))
        all_cov = overlap / max(1, len(q_tokens))
        similarity = min(99, round(100 * (0.5 * sig_cov + 0.2 * all_cov + 0.3 * (1 if svc_hit else 0))))
        scored.append((similarity, overlap + (3 if svc_hit else 0), inc, shared[:5], svc_hit))

    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    strong: list[dict[str, Any]] = []
    for similarity, score, inc, shared, svc_hit in scored[:top_k]:
        if similarity >= STRONG_MATCH_MIN_SIMILARITY and len(shared) >= 2:
            enriched = dict(inc)
            enriched["_similarity"] = similarity
            enriched["_match_score"] = score
            enriched["_matched_terms"] = shared
            enriched["_service_match"] = svc_hit
            strong.append(enriched)
    return strong, bool(strong)


def find_related_incidents(
    query: str, incidents: list[dict[str, Any]], exclude_ids: set[str], limit: int = 2
) -> list[dict[str, Any]]:
    """Weak overlaps shown as hints only (no score is claimed). They are never treated as a match."""
    q_tokens = _tokenize(query)
    out: list[dict[str, Any]] = []
    for inc in incidents:
        if inc.get("id") in exclude_ids:
            continue
        sig = _tokenize(str(inc.get("error_signature", "")))
        shared = sorted(q_tokens & sig)
        distinctive = any(len(t) >= 10 for t in shared)
        if len(shared) >= 2 or distinctive:
            out.append({"id": inc.get("id"), "service": inc.get("service"), "terms": shared[:4],
                        "working_fix": inc.get("working_fix")})
    out.sort(key=lambda r: len(r["terms"]), reverse=True)
    return out[:limit]


def build_memory_card(top: dict[str, Any] | None) -> dict[str, Any] | None:
    """Everything a responder wants to know about the best past incident, in one object."""
    if not top:
        return None
    failed = [f for f in top.get("failed_fixes", []) if isinstance(f, dict)]
    sim = int(top.get("_similarity") or 0)
    kind = "the same failure signature" if sim >= 75 else "a similar failure pattern"
    why = f"It resolved {top.get('id')} in {top.get('mttr_minutes', '?')} min for {kind}."
    if failed:
        why += f" Trying “{failed[0].get('action', '')}” first backfired: {str(failed[0].get('impact', '')).rstrip('.')}."
    return {
        "id": top.get("id"),
        "service": top.get("service"),
        "similarity": top.get("_similarity"),
        "matched_terms": top.get("_matched_terms", []),
        "severity": top.get("severity"),
        "root_cause": top.get("root_cause"),
        "working_fix": top.get("working_fix"),
        "resolved_by": top.get("resolved_by") or "Not recorded",
        "business_impact": top.get("business_impact") or "Not recorded",
        "mttr_minutes": top.get("mttr_minutes"),
        "alternatives": top.get("alternatives", []),
        "why_this_fix": why,
        "timestamp": top.get("timestamp"),
    }


# --------------------------------------------------------------------------- #
# Deterministic analysis helpers
# --------------------------------------------------------------------------- #
def detect_signal_mismatch(service_label: str, error_log: str, bottleneck: str) -> str | None:
    if not bottleneck or bottleneck == "Not specified":
        return None
    blob = f"{service_label} {error_log}".lower()
    b_low = bottleneck.lower()
    if "locks / deadlocks" in b_low and not any(k in blob for k in ["deadlock", "lock", "replication", "lag", "db", "sql", "table"]):
        return f"Selected bottleneck '{bottleneck}' does not clearly appear in the alert/service text — verify DB/lock metrics directly."
    if "auth / certs / keys" in b_low and not any(k in blob for k in ["jwt", "auth", "401", "token", "cert", "tls", "key", "login", "x509"]):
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
    items: list[tuple[str, str, str]] = []
    if matches:
        top = matches[0]
        items.append((
            f"Memory match · {top.get('id')} ({top.get('_similarity', '?')}% similar)",
            str(top.get("root_cause", "Correlated saturation or retry amplification")),
            f"Compare the live error with {top.get('id')} ({top.get('error_signature', '')}) and confirm the same failure pattern in logs and metrics.",
        ))
    if change_context:
        items.append((
            "Recent change",
            f"A recent change ({change_context.lower()}) on {service_label} may have introduced this regression.",
            "Diff recent config/code/key changes against the first timestamp where error rate or latency climbed.",
        ))
    else:
        items.append((
            "Unreported change",
            f"An unreported deploy, flag flip, cron job or cert/key rotation may have touched {service_label}.",
            "Check deploy history, feature flags, scheduled jobs and rotations for the 60 minutes before the first alert.",
        ))
    b_label = bottleneck or "shared dependency saturation"
    items.append((
        "Saturation & cascade (generic check)",
        f"{b_label[0].upper() + b_label[1:]} may be amplifying upstream retries and downstream slowness.",
        "Check active vs. max pool/worker capacity, queue depth and retry rate before issuing any restart.",
    ))
    return [
        {"rank": f"P{i} · {label}", "cause": cause, "proof_check": proof}
        for i, (label, cause, proof) in enumerate(items[:3], start=1)
    ]


def build_tester_copilot_steps(
    service_label: str,
    bottleneck: str,
    change_context: str,
    matches: list[dict[str, Any]],
) -> list[dict[str, str]]:
    top = matches[0] if matches else {}
    if top.get("working_fix"):
        containment = f"Apply the verified fix from {top.get('id')}: {top.get('working_fix')}"
    else:
        containment = f"Cap retries, isolate the unhealthy dependency or latest change on {service_label}, and hold destructive resets until locks and queues are checked."
    focus = bottleneck or change_context or "service error logs, pool saturation and the latest deploy diff"
    return [
        {"phase": "1. Contain (agent + tester)", "action": containment},
        {
            "phase": "2. Verify (tester gate)",
            "action": f"Re-test the critical path on {service_label} while watching {focus}; confirm error rate and p99 latency trend down.",
        },
        {
            "phase": "3. Teach the agent",
            "action": "Log the result in the Tester Check below. It is saved to Hindsight, so the next responder skips the trial and error.",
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
    if change_context and top.get("root_cause"):
        trigger = f"{change_context}. Last time: {str(top.get('root_cause')).rstrip('.')}."
    else:
        trigger = change_context or str(top.get("root_cause") or "Recent deploy, config flip or traffic/batch trigger (not reported)")
    resource = bottleneck or str(top.get("service") or f"{service_label} shared pool/compute")
    if top.get("runbook_rule"):
        guardrail = str(top.get("runbook_rule"))
    else:
        guardrail = f"Throttle retries/load and verify locks and queues on {service_label} before any restart or rollback."
    return {"trigger": str(trigger), "resource": str(resource), "containment": guardrail}


def assess_blast_radius(
    service_label: str,
    error_log: str,
    bottleneck: str,
    change_context: str,
    past_impact: str = "",
) -> dict[str, str]:
    combined = f"{service_label} {error_log} {bottleneck} {change_context}".lower()
    if any(k in combined for k in ["auth", "token", "jwt", "401", "login", "cert", "x509", "tls"]):
        scope = "High — blocks authentication/login or secure connections across web, mobile and downstream APIs."
    elif any(k in combined for k in ["redis", "pool", "connectionpool", "db", "deadlock", "replication"]):
        scope = "High — shared data/pool contention can stall upstream workers and trigger retry cascades."
    elif any(k in combined for k in ["kafka", "consumer", "rebalance", "dlq", "queue", "webhook"]):
        scope = "Moderate-to-High — async lag or backlog growth delays downstream processing and retries."
    elif any(k in combined for k in ["gateway", "502", "504", "timeout", "ingress"]):
        scope = "High — edge/gateway timeouts impact external traffic entry points."
    else:
        scope = "Targeted — inspect upstream callers, shared pools and recent release/config diffs."
    if past_impact and past_impact != "Not recorded":
        scope += f" Last time this cost: {past_impact}."

    safety_check = (
        "Before restarting pods, rolling back, or killing connections: verify active locks/queues, "
        "check whether retry storms are active, and confirm rollback won't drop in-flight state."
    )
    return {"blast_radius": scope, "safety_check": safety_check}


# --------------------------------------------------------------------------- #
# Hindsight memory: recall / retain / reflect
# --------------------------------------------------------------------------- #
def _fmt_alts(inc: dict[str, Any]) -> str:
    alts = [a for a in inc.get("alternatives", []) if isinstance(a, dict)]
    return "; ".join(f"{a.get('option', '')} ({a.get('tradeoff', '')})" for a in alts) or "None recorded"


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
        f"WorkingFix={inc.get('working_fix', '')} | Rule={inc.get('runbook_rule', '')} | "
        f"ResolvedBy={inc.get('resolved_by', 'n/a')} | Impact={inc.get('business_impact', 'n/a')} | "
        f"MTTR={inc.get('mttr_minutes', 'n/a')}m | Alternatives={_fmt_alts(inc)}"
    )


def _count_hits(res: Any) -> int | None:
    for attr in ("results", "memories", "items"):
        val = getattr(res, attr, None)
        if isinstance(val, list):
            return len(val)
    if isinstance(res, dict):
        for key in ("results", "memories", "items"):
            if isinstance(res.get(key), list):
                return len(res[key])
    return None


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
    base = {
        "related": find_related_incidents(query, local_incidents, {m.get("id") for m in matches}),
        "has_strong_match": has_strong_match,
        "inferred_severity": inferred_sev,
        "matches": matches,
        "hindsight_hits": None,
        "hindsight_snippet": "",
    }

    if not config.has_hindsight:
        return {
            **base,
            "source": "local_memory",
            "live_cloud": False,
            "raw_text": f"[Tester Signals] {tester_meta}\n\n{local_context}",
        }

    try:
        def _call() -> Any:
            client = Hindsight(base_url=config.hindsight_base_url, api_key=config.hindsight_api_key)
            return client.recall(bank_id=config.hindsight_bank_id, query=f"{query} ({tester_meta})")

        remote_res = _with_timeout(_call, 12)
        snippet = str(remote_res)[:1500]
        return {
            **base,
            "source": f"hindsight_cloud:{config.hindsight_bank_id}",
            "live_cloud": True,
            "hindsight_hits": _count_hits(remote_res),
            "hindsight_snippet": snippet,
            "raw_text": f"[Tester Signals] {tester_meta}\n\n[Hindsight Cloud]\n{snippet}\n\n[Local Correlated Records]\n{local_context}",
        }
    except Exception as exc:
        return {
            **base,
            "source": "local_fallback",
            "live_cloud": False,
            "error": str(exc),
            "raw_text": f"[Tester Signals] {tester_meta}\n\n[Local Records]\n{local_context}\n\n[Cloud Note]\n{exc}",
        }


def retain_incident(config: AgentConfig, incident: dict[str, Any]) -> dict[str, Any]:
    content = format_incident_for_memory(incident)
    if not config.has_hindsight:
        return {"persisted_cloud": False, "status": "local_only", "content": content}

    try:
        def _call() -> Any:
            client = Hindsight(base_url=config.hindsight_base_url, api_key=config.hindsight_api_key)
            return client.retain(bank_id=config.hindsight_bank_id, content=content)

        _with_timeout(_call, 15)
        return {"persisted_cloud": True, "status": "saved_to_cloud", "content": content}
    except Exception as exc:
        return {"persisted_cloud": False, "status": "error", "error": str(exc), "content": content}


def generate_living_runbook(config: AgentConfig, incidents: list[dict[str, Any]]) -> str:
    header = "> *Compiled from local incident store.*\n\n"
    if config.has_hindsight:
        try:
            def _call() -> Any:
                client = Hindsight(base_url=config.hindsight_base_url, api_key=config.hindsight_api_key)
                return client.reflect(
                    bank_id=config.hindsight_bank_id,
                    query=(
                        "Create a clear, action-first incident runbook from stored incidents. "
                        "Highlight what NOT to repeat, verified fixes, and key guardrails."
                    ),
                )

            res = _with_timeout(_call, 25)
            text = getattr(res, "text", None) or (res.get("text") if isinstance(res, dict) else None) or str(res)
            if str(text).strip():
                return "> *Synthesized by Hindsight `reflect` over the incident memory bank.*\n\n" + str(text)
        except Exception:
            header = "> *Hindsight reflect was unavailable, so this runbook was compiled from the local incident store.*\n\n"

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


# --------------------------------------------------------------------------- #
# LLM (Groq) helpers
# --------------------------------------------------------------------------- #
def _friendly_llm_error(exc: Exception) -> str:
    t = f"{type(exc).__name__} {exc}".lower()
    if "model_not_found" in t or "does not exist" in t or "404" in t:
        return "LLM model unavailable"
    if "429" in t or ("rate" in t and "limit" in t):
        return "LLM rate-limited"
    if "timeout" in t or "timed out" in t:
        return "LLM timed out"
    if "401" in t or "invalid api key" in t or "authentication" in t:
        return "LLM key rejected"
    return "LLM unavailable"


def _groq_chat(config: AgentConfig, prompt: str, max_tokens: int, timeout: float, temperature: float) -> str:
    """One Groq call. gpt-oss is a reasoning model, so keep reasoning short and leave room for the answer."""
    client = Groq(api_key=config.groq_api_key, timeout=timeout)
    kwargs: dict[str, Any] = dict(
        model=config.groq_model,
        messages=[{"role": "user", "content": prompt}],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    try:
        res = client.chat.completions.create(**kwargs, extra_body={"reasoning_effort": "low"})
    except Exception as first:
        if "timeout" in f"{type(first).__name__} {first}".lower():
            raise
        res = client.chat.completions.create(**kwargs)
    text = (res.choices[0].message.content or "").strip()
    if not text:
        raise RuntimeError("empty completion")
    return text


def verify_and_ground_response(
    config: AgentConfig,
    draft_response: str,
    evidence_ids: list[str],
    has_strong_match: bool,
    allowed_context: str,
    used_llm: bool = False,
) -> tuple[str, dict[str, Any]]:
    """Rule-based grounding: block empty output and strip incident IDs that were not in the retrieved evidence."""
    audit: dict[str, Any] = {
        "evidence_ids": evidence_ids,
        "has_strong_match": has_strong_match,
        "grounding_check": "rule_check",
        "hallucination_risk": "LOW" if has_strong_match else "NEW_INCIDENT_FIRST_PRINCIPLES",
        "llm_used": used_llm,
        "ungrounded_ids": [],
        "notes": [],
    }

    if not draft_response.strip():
        audit.update(hallucination_risk="HIGH", notes=["Empty draft blocked."])
        return (
            "No safe action could be verified from current inputs. Check service logs, resource saturation, "
            "and recent deploys before taking destructive action.",
            audit,
        )

    cited = re.findall(r"\bINC-\d+\b", draft_response)
    ungrounded = sorted({cid for cid in cited if cid not in evidence_ids})
    if ungrounded:
        for cid in ungrounded:
            draft_response = re.sub(rf"\b{re.escape(cid)}\b", "[unverified incident ID removed]", draft_response)
        audit["ungrounded_ids"] = ungrounded
        audit["grounding_check"] = "ungrounded_ids_removed"
        audit["hallucination_risk"] = "MEDIUM"
        audit["notes"].append(f"Removed incident IDs not present in retrieved evidence: {', '.join(ungrounded)}")
    elif cited:
        audit["grounding_check"] = "ids_verified_against_evidence"
        audit["notes"].append(f"All cited incident IDs verified against evidence: {', '.join(sorted(set(cited)))}")
    return draft_response, audit


# --------------------------------------------------------------------------- #
# Fast stabilization
# --------------------------------------------------------------------------- #
def _first_principles_fast_plan(service_label: str, error_log: str, bottleneck: str, change_context: str) -> str:
    ctx_line = f" (Bottleneck: `{bottleneck}` · Change: `{change_context}`)" if (bottleneck or change_context) else ""
    return (
        f"**New incident — no past match in memory for `{service_label}`**{ctx_line}. Instant **What / Why / How** plan:\n\n"
        f"- **WHAT to do right now:** Inspect recent deployments/config/secret changes on `{service_label}`, check connection/thread pool and queue saturation, and isolate or roll back the latest change if it lines up with `{error_log.strip()[:140]}`.\n"
        f"- **WHY:** Sudden crashes or spikes usually come from a bad deploy/config change, pool/memory exhaustion, or cascading retries/locks.\n"
        f"- **HOW to stabilize safely:** Throttle retries/traffic and contain the blast radius first; avoid blind pod restarts or bulk connection kills before checking active locks and queues.\n"
        f"- **VERIFY:** `kubectl get pods,svc -l app={service_label}` and confirm error rate/latency drop and queue/pool stabilization."
    )


def _matched_fast_plan(service_label: str, matches: list[dict[str, Any]]) -> str:
    top = matches[0]
    terms = ", ".join(top.get("_matched_terms", [])) or "signature and service context"
    return (
        f"### Instant Stabilization (`{top.get('id')}` · `{service_label}`)\n"
        f"- **DO NOW:** {top.get('working_fix')}\n"
        f"- **WHY:** {'Same' if int(top.get('_similarity') or 0) >= 75 else 'Similar'} failure pattern as `{top.get('id')}` ({top.get('_similarity', '?')}% match on {terms}). "
        f"Root cause then: {str(top.get('root_cause', '')).rstrip('.')}.\n"
        f"- **GUARDRAIL:** {top.get('runbook_rule')}\n"
        f"- **VERIFY:** Confirm error rate, p99 latency and pool/queue depth return to the healthy baseline."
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

    llm_text: str | None = None
    llm_note: str | None = None
    llm_detail = ""
    if not config.has_groq:
        llm_note = "No LLM key configured"
    else:
        if has_strong_match:
            top = matches[0]
            prompt = f"""You are an urgent Incident Response Lead giving a responder a FAST stabilization summary during a live outage.
Ground every statement in the PAST INCIDENT below. Do not invent metrics, commands or incident IDs. Max 110 words.

SERVICE: {service_label}
PRIMARY BOTTLENECK: {bottleneck or "Not specified"}
RECENT CHANGE: {change_context or "Not specified"}
ALERT / ERROR:
{error_log}

PAST INCIDENT {top.get('id')} ({top.get('_similarity', '?')}% similar):
- Root cause: {top.get('root_cause')}
- Verified fix: {top.get('working_fix')}
- Guardrail: {top.get('runbook_rule')}
- Failed attempts: {"; ".join(f"{f.get('action')} -> {f.get('impact')}" for f in top.get('failed_fixes', []) if isinstance(f, dict)) or "none"}

Format exactly:
### Instant Stabilization
- **DO NOW:** the verified fix, adapted to the live alert
- **WHY:** one sentence linking the live alert to the past root cause
- **GUARDRAIL:** one line
- **VERIFY:** one concrete check"""
        else:
            prompt = f"""You are an urgent Incident Response Lead giving a responder a FAST stabilization summary when there is NO past incident match.
Be direct and scannable. Do not cite any incident IDs. Max 130 words. Format exactly:
### New Incident — Fast What / Why / How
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
            llm_text = _groq_chat(config, prompt, max_tokens=1500, timeout=20.0, temperature=0.1)
        except Exception as exc:
            llm_note = _friendly_llm_error(exc)
            llm_detail = str(exc)[:240]

    out, audit = verify_and_ground_response(
        config,
        llm_text or fallback_text,
        evidence_ids,
        has_strong_match,
        recall_payload.get("raw_text", ""),
        used_llm=bool(llm_text),
    )
    audit["llm_status"] = "live" if llm_text else "memory_only"
    audit["llm_note"] = llm_note
    if llm_detail:
        audit["notes"].append(f"LLM error detail: {llm_detail}")
    return out, audit


# --------------------------------------------------------------------------- #
# Deep dive
# --------------------------------------------------------------------------- #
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
                f"- **How a Small Trigger Becomes a Major Outage:** A minor fault (bad config line, runtime/null bug, lock contention, or one slow node) can stall threads or connection pools, triggering retry storms and cascading latency or 5xx errors across dependent services.\n"
                f"- **Stabilization Baseline:** {working_fix}\n\n"
                f"### 2. Pin-to-Pin Debugger Forensics Checklist (After Containment)\n"
                f"- **Exact Timeline Alignment:** Compare the first error timestamp against recent deployments, config/key rotations, cron jobs and traffic spikes.\n"
                f"- **Stack & Dependency Trace:** Inspect stack traces, upstream/downstream status codes, queue depth, lock waits and pool utilization (`active`, `idle`, `wait_time`).\n"
                f"- **Known Anti-Patterns to Audit:**\n"
                f"{traps_block}\n\n"
                f"### 3. System Hardening & Prevention Plan (Make It Stronger)\n"
                f"- **Mandatory Guardrail:** {rule}\n"
                f"- **Resilience & Backpressure:** Enforce explicit timeouts, bounded retry backoff with jitter, circuit breakers and load shedding before pools saturate.\n\n"
                f"### 4. Post-Crash Study & QA Verification Plan\n"
                f"- **Reproduce & Test:** Add an automated regression/fault-injection test covering this exact failure signature and recovery path.\n"
                f"- **Earlier Alerting:** Alert on leading saturation/queue/retry thresholds before user-facing errors spike, then save lessons in **Retain Outcome**."
            )

        return (
            f"## Full Deep-Dive & Hardening Report · `{service_label}`{ctx_note} (New Incident Investigation)\n\n"
            f"### 1. Crash Anatomy & Domino Cascade\n"
            f"- **Observed Failure Signal:** `{error_log.strip()}`\n"
            f"- **How a Tiny Mistake Causes Extensive Damage:** A small defect (bad config value, unhandled null/type bug, or a single slow/unhealthy server) can trigger retry storms, pool/thread exhaustion, queue buildup and cross-service timeouts.\n\n"
            f"### 2. Pin-to-Pin Debugger Forensics Checklist\n"
            f"- **Change & Release Diff:** Inspect the latest commit, config diff, env vars, feature flags and cert/key states around the incident start time.\n"
            f"- **Saturation & Bottleneck Audit:** Check CPU, heap/GC pauses, memory/OOM kills, thread pools, DB/cache connection pools, disk/network I/O, and locks/slow queries.\n"
            f"- **Blast Radius Mapping:** Identify affected upstream/downstream services and any partial state or stuck queue items left after recovery.\n\n"
            f"### 3. System Hardening & Prevention Plan (Make It Stronger)\n"
            f"- **Code & Config Gates:** Add build/lint/type/config validation checks and progressive canary rollouts with automatic rollback.\n"
            f"- **Blast-Radius Controls:** Enforce strict timeouts, concurrency caps, circuit breakers and retry budgets so one bad call or node cannot exhaust shared pools.\n\n"
            f"### 4. Post-Crash Study & QA Verification Plan\n"
            f"- **Reproduce & Test:** Write a targeted test reproducing the failure condition and verifying safe fallback behavior.\n"
            f"- **Earlier Alerting & Memory:** Alert on early saturation and retry spikes, then record the root cause and guardrail in **Retain Outcome**."
        )

    if not config.has_groq:
        return _build_detailed_fallback()

    memory_facts = (
        "\n".join(f"- {format_incident_for_memory(m)}" for m in matches) if matches else "None (new incident)."
    )
    prompt = f"""You are a Principal Reliability Engineer writing a concise **Post-Stabilization Deep-Dive & Hardening Report** for engineers and testers.
STRICT RULES:
- Stay under 600 words. Use short bullets; at most one small table.
- Use ONLY facts from KNOWN FACTS and the alert below. Do NOT invent metrics, queue sizes, pool sizes, config values, timelines or causal steps. Where something is plausible but unconfirmed, write it as "Check:" or "Hypothesis:".
- Never contradict KNOWN FACTS (for example, a fix recorded as failed stays failed).
- Only cite incident IDs that appear in KNOWN FACTS.
Sections:
1. **Crash Anatomy & Domino Cascade** (confirmed cause from memory, then how it could snowball; label guesses as hypotheses)
2. **Debugger Forensics Checklist** (specific logs, metrics and diffs to verify; phrased as checks)
3. **Hardening** (code, config and infrastructure changes to prevent recurrence)
4. **QA & Runbook Follow-Up** (how a tester reproduces and verifies, tests and alerts to add, what to save to memory)

SERVICE: {service_label}
PRIMARY BOTTLENECK: {bottleneck or "Not specified"}
RECENT CHANGE: {change_context or "Not specified"}
ALERT / ERROR LOG:
{error_log}
HAS_STRONG_MATCH: {has_strong_match}
KNOWN FACTS FROM MEMORY:
{memory_facts}"""

    try:
        content = _groq_chat(config, prompt, max_tokens=2500, timeout=30.0, temperature=0.2)
        if len(content) <= 250:
            return _build_detailed_fallback()
        evidence = [str(m.get("id", "")) for m in matches if m.get("id")]
        cleaned, _ = verify_and_ground_response(config, content, evidence, has_strong_match, "", used_llm=True)
        return cleaned
    except Exception:
        return _build_detailed_fallback()


# --------------------------------------------------------------------------- #
# Building incident records
# --------------------------------------------------------------------------- #
def parse_alternatives(text: str | list[dict[str, str]] | None) -> list[dict[str, str]]:
    """Accepts one alternative per line (or ';' separated). 'option — trade-off' is split on ' — ' / ' - '."""
    if not text:
        return []
    if isinstance(text, list):
        return [a for a in text if isinstance(a, dict) and a.get("option")]
    out: list[dict[str, str]] = []
    for raw in re.split(r"[\n;]+", text):
        raw = raw.strip(" -•\t")
        if not raw:
            continue
        parts = re.split(r"\s+[—–-]\s+", raw, maxsplit=1)
        out.append({"option": parts[0].strip(), "tradeoff": parts[1].strip() if len(parts) > 1 else ""})
    return out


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
    resolved_by: str = "",
    business_impact: str = "",
    alternatives: str | list[dict[str, str]] | None = None,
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
        "resolved_by": resolved_by.strip() or "Not recorded",
        "business_impact": business_impact.strip() or "Not recorded",
        "alternatives": parse_alternatives(alternatives),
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
    mttr_minutes: int = 0,
    resolved_by: str = "",
    severity: str = "SEV-2",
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
        root_cause = (
            f"Not formally analysed (tester drill). Observed: {observation.strip()}"
            if observation.strip()
            else f"Not formally analysed (tester drill) for {bottleneck or 'crash signal'} ({change_context or 'change context'})"
        )

    return {
        "id": f"INC-{2200 + existing_count + 1}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "service": service.strip() or "core-service",
        "severity": severity if severity in ("SEV-1", "SEV-2", "SEV-3") else "SEV-2",
        "error_signature": error_signature.strip(),
        "root_cause": root_cause,
        "failed_fixes": failed_fixes,
        "working_fix": working_fix,
        "mttr_minutes": int(mttr_minutes),
        "estimated_loss_avoided_usd": 0,
        "runbook_rule": guardrail_rule.strip() or f"Tester check ({test_verdict}): {working_fix}",
        "resolved_by": resolved_by.strip() or "QA tester (live drill)",
        "business_impact": "Logged during a tester drill",
        "alternatives": [],
    }
