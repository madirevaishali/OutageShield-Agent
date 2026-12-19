from __future__ import annotations

from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent_engine import (
    AgentConfig,
    assess_blast_radius,
    build_cascade_stages,
    build_new_incident,
    build_tester_copilot_steps,
    build_tester_outcome_incident,
    detect_signal_mismatch,
    generate_deep_dive_report,
    generate_diagnosis,
    generate_living_runbook,
    load_seed_incidents,
    pinpoint_root_causes,
    recall_memories,
    retain_incident,
)

load_dotenv(override=True)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(exist_ok=True)

app = FastAPI(title="OutageShield Command API", version="2.3.2")
config = AgentConfig.from_env()
INCIDENTS_STORE: list[dict[str, Any]] = load_seed_incidents()
TESTER_LOGS: list[dict[str, Any]] = []


class TriageRequest(BaseModel):
    service: str = ""
    alert_text: str = Field(..., min_length=1)
    bottleneck: str = ""
    change_context: str = ""
    mode: str = "fast"


class TesterOutcomeRequest(BaseModel):
    service: str = ""
    error_signature: str = Field(..., min_length=1)
    bottleneck: str = ""
    change_context: str = ""
    test_verdict: str = "Fix Worked"
    action_taken: str = ""
    observation: str = ""
    guardrail_rule: str = ""
    save_to_memory: bool = True


class RetainRequest(BaseModel):
    service: str = Field(..., min_length=1)
    severity: str = "SEV-1"
    error_signature: str = Field(..., min_length=1)
    root_cause: str = ""
    failed_action: str = ""
    failed_impact: str = ""
    working_fix: str = Field(..., min_length=1)
    runbook_rule: str = ""
    mttr_minutes: int = 20
    loss_avoided_usd: int = 30000


def _build_tester_next_steps(verdict: str, action_taken: str) -> list[str]:
    v_low = verdict.strip().lower()
    if "fail" in v_low or "worse" in v_low:
        steps = [
            "Stop or roll back the failed action immediately and check for lingering pool/lock side effects.",
            "Run a safer containment step (throttle retries/traffic or isolate the offending change) and log the new outcome.",
        ]
        if action_taken.strip():
            steps.insert(0, f"Mark '{action_taken.strip()}' as an anti-pattern so responders do not repeat it.")
        return steps
    if "repro" in v_low or "log" in v_low:
        return [
            "Capture stack traces, error timestamps, and pool/queue/lock metrics around the failure window.",
            "Re-run triage once the bottleneck or recent change is identified.",
        ]
    steps = [
        "Monitor error rate, p99 latency, and resource saturation for 5–10 minutes to verify stability.",
        "Update Living Runbooks or export the incident bundle once verified.",
    ]
    if action_taken.strip():
        steps.insert(0, f"Confirm '{action_taken.strip()}' keeps latency and errors trending down.")
    return steps


@app.get("/")
def serve_ui() -> FileResponse:
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="UI not found")
    return FileResponse(index_path)


@app.get("/api/health")
def health() -> dict[str, Any]:
    blocked_patterns = sum(len(i.get("failed_fixes", [])) for i in INCIDENTS_STORE)
    avg_mttr = (
        round(sum(int(i.get("mttr_minutes", 0)) for i in INCIDENTS_STORE) / len(INCIDENTS_STORE), 1)
        if INCIDENTS_STORE
        else 0.0
    )
    return {
        "status": "ok",
        "hindsight_enabled": config.has_hindsight,
        "hindsight_bank": config.hindsight_bank_id,
        "groq_enabled": config.has_groq,
        "groq_model": config.groq_model,
        "kpis": {
            "stored_incidents": len(INCIDENTS_STORE),
            "blocked_anti_patterns": blocked_patterns,
            "avg_mttr_minutes": avg_mttr,
            "tester_runs": len(TESTER_LOGS),
        },
    }


@app.get("/api/incidents")
def get_incidents() -> dict[str, Any]:
    return {"incidents": INCIDENTS_STORE, "tester_logs": TESTER_LOGS}


@app.get("/api/incidents/export")
def export_incidents() -> JSONResponse:
    return JSONResponse(
        content={"exported_incidents": INCIDENTS_STORE, "tester_logs": TESTER_LOGS},
        headers={"Content-Disposition": 'attachment; filename="outageshield_incidents.json"'},
    )


@app.post("/api/triage")
def run_triage(req: TriageRequest) -> dict[str, Any]:
    query = f"{req.service} {req.alert_text}".strip()
    recall_payload = recall_memories(
        config,
        query=query,
        local_incidents=INCIDENTS_STORE,
        bottleneck=req.bottleneck,
        change_context=req.change_context,
    )
    diagnosis_md, audit_meta = generate_diagnosis(
        config,
        error_log=req.alert_text,
        service_hint=req.service,
        recall_payload=recall_payload,
        bottleneck=req.bottleneck,
        change_context=req.change_context,
    )
    if req.mode == "deep":
        deep_dive_md = generate_deep_dive_report(
            config,
            error_log=req.alert_text,
            service_hint=req.service,
            recall_payload=recall_payload,
            bottleneck=req.bottleneck,
            change_context=req.change_context,
        )
    else:
        deep_dive_md = "Switch to **Deep-Dive & Hardening** mode to generate the full post-stabilization report."

    blast = assess_blast_radius(req.service, req.alert_text, req.bottleneck, req.change_context)
    sev = recall_payload.get("inferred_severity", "SEV-2")
    matches = recall_payload.get("matches", [])
    svc_label = req.service.strip() or (matches[0].get("service") if matches else "affected-service")
    cascade = build_cascade_stages(svc_label, req.alert_text, req.bottleneck, req.change_context, matches)
    mismatch_note = detect_signal_mismatch(svc_label, req.alert_text, req.bottleneck)
    hypotheses = pinpoint_root_causes(svc_label, req.alert_text, req.bottleneck, req.change_context, matches)
    copilot_steps = build_tester_copilot_steps(svc_label, req.bottleneck, req.change_context, matches)
    stakeholder_update = (
        f"[{sev}] {svc_label} — Active incident response in progress. "
        f"Blast radius: {blast['blast_radius']} "
        f"Next step: Executing containment & tester verification while protecting active sessions/queues."
    )
    return {
        "severity": sev,
        "has_strong_match": bool(audit_meta.get("has_strong_match", False)),
        "evidence_ids": audit_meta.get("evidence_ids", []),
        "blast_radius": blast["blast_radius"],
        "safety_check": blast["safety_check"],
        "cascade": cascade,
        "signal_mismatch": mismatch_note,
        "root_cause_hypotheses": hypotheses,
        "copilot_steps": copilot_steps,
        "diagnosis_markdown": diagnosis_md,
        "deep_dive_markdown": deep_dive_md,
        "stakeholder_update": stakeholder_update,
        "matches": matches,
        "audit": audit_meta,
        "memory_source": recall_payload.get("source", "local_memory"),
        "raw_trace": recall_payload.get("raw_text", ""),
    }


@app.post("/api/test-outcome")
def record_test_outcome(req: TesterOutcomeRequest) -> dict[str, Any]:
    entry = {
        "service": req.service.strip() or "affected-service",
        "error_signature": req.error_signature.strip(),
        "bottleneck": req.bottleneck,
        "change_context": req.change_context,
        "test_verdict": req.test_verdict,
        "action_taken": req.action_taken.strip(),
        "observation": req.observation.strip(),
        "guardrail_rule": req.guardrail_rule.strip(),
    }
    TESTER_LOGS.insert(0, entry)

    retained_inc = None
    retain_status = None
    if req.save_to_memory:
        retained_inc = build_tester_outcome_incident(
            service=entry["service"],
            error_signature=entry["error_signature"],
            bottleneck=entry["bottleneck"],
            change_context=entry["change_context"],
            test_verdict=entry["test_verdict"],
            action_taken=entry["action_taken"],
            observation=entry["observation"],
            guardrail_rule=entry["guardrail_rule"],
            existing_count=len(INCIDENTS_STORE),
        )
        INCIDENTS_STORE.insert(0, retained_inc)
        retain_status = retain_incident(config, retained_inc)

    next_steps = _build_tester_next_steps(entry["test_verdict"], entry["action_taken"])
    return {
        "log": entry,
        "incident": retained_inc,
        "retain_status": retain_status,
        "next_steps": next_steps,
    }


@app.post("/api/retain")
def retain_new_incident(req: RetainRequest) -> dict[str, Any]:
    inc = build_new_incident(
        service=req.service,
        severity=req.severity,
        error_signature=req.error_signature,
        root_cause=req.root_cause,
        failed_action=req.failed_action,
        failed_impact=req.failed_impact,
        working_fix=req.working_fix,
        runbook_rule=req.runbook_rule,
        mttr_minutes=req.mttr_minutes,
        loss_avoided_usd=req.loss_avoided_usd,
        existing_count=len(INCIDENTS_STORE),
    )
    INCIDENTS_STORE.insert(0, inc)
    retain_res = retain_incident(config, inc)
    return {"incident": inc, "retain_status": retain_res}


@app.post("/api/runbook")
def build_runbook() -> dict[str, Any]:
    md = generate_living_runbook(config, INCIDENTS_STORE)
    return {"runbook_markdown": md}


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
