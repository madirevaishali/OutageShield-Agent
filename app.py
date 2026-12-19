from __future__ import annotations

import json
from datetime import datetime, timezone

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from agent_engine import (
    AgentConfig,
    assess_blast_radius,
    build_new_incident,
    generate_deep_dive_report,
    generate_diagnosis,
    generate_living_runbook,
    load_seed_incidents,
    recall_memories,
    retain_incident,
)

load_dotenv()

st.set_page_config(
    page_title="OutageShield · Enterprise Incident Command",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

if "incidents" not in st.session_state:
    st.session_state.incidents = load_seed_incidents()
if "last_recall" not in st.session_state:
    st.session_state.last_recall = None
if "last_diagnosis" not in st.session_state:
    st.session_state.last_diagnosis = ""
if "last_deep_dive" not in st.session_state:
    st.session_state.last_deep_dive = ""
if "last_audit" not in st.session_state:
    st.session_state.last_audit = None
if "last_triage_meta" not in st.session_state:
    st.session_state.last_triage_meta = {}
if "runbook_md" not in st.session_state:
    st.session_state.runbook_md = ""
if "tester_feedback" not in st.session_state:
    st.session_state.tester_feedback = []
if "work_mode" not in st.session_state:
    st.session_state.work_mode = "⚡ Fast Stabilize"
if "draft_retain" not in st.session_state:
    st.session_state.draft_retain = {}


def escape_dollars(text: str) -> str:
    return text.replace("$", r"\$")


def apply_dark_css() -> None:
    st.markdown(
        """
        <style>
            .stApp, [data-testid="stAppViewContainer"] {
                background: radial-gradient(circle at top right, #111c33 0%, #070b14 55%);
                color: #f8fafc;
            }
            [data-testid="stHeader"] {
                background-color: rgba(7, 11, 20, 0.9);
            }
            .block-container {
                padding-top: 3.75rem;
                padding-bottom: 2.5rem;
                max-width: 1320px;
            }
            .shield-banner {
                background: linear-gradient(135deg, #111827 0%, #0d1526 100%);
                border: 1px solid #1e293b;
                border-left: 5px solid #38bdf8;
                border-radius: 14px;
                padding: 18px 22px;
                margin-bottom: 12px;
                box-shadow: 0 10px 28px rgba(0, 0, 0, 0.35);
            }
            .shield-title {
                font-size: 1.65rem;
                font-weight: 800;
                letter-spacing: -0.02em;
                line-height: 1.25;
                margin: 0;
                color: #f8fafc;
            }
            .shield-sub {
                font-size: 0.92rem;
                line-height: 1.45;
                color: #94a3b8;
                margin-top: 6px;
            }
            .pill-row {
                display: flex;
                flex-wrap: wrap;
                gap: 8px;
                margin-top: 10px;
            }
            .status-pill {
                font-size: 0.76rem;
                font-weight: 600;
                padding: 3px 10px;
                border-radius: 999px;
                background: rgba(56, 189, 248, 0.12);
                color: #7dd3fc;
                border: 1px solid rgba(56, 189, 248, 0.28);
            }
            .status-pill.ok {
                background: rgba(34, 197, 94, 0.14);
                color: #86efac;
                border-color: rgba(34, 197, 94, 0.3);
            }
            .stMarkdown, .stMarkdown p, .stMarkdown li, .stMarkdown h1, .stMarkdown h2, .stMarkdown h3, .stMarkdown h4,
            label, [data-testid="stWidgetLabel"] p, [data-testid="stRadio"] label span {
                color: #f8fafc;
                line-height: 1.5;
            }
            .stCaption, [data-testid="stCaptionContainer"] p {
                color: #94a3b8;
            }
            div[data-testid="stMetric"] {
                background: linear-gradient(180deg, #121b2e 0%, #0e1525 100%);
                border: 1px solid #1e293b;
                border-top: 3px solid #38bdf8;
                border-radius: 12px;
                padding: 14px 16px;
                box-shadow: 0 6px 18px rgba(0, 0, 0, 0.25);
            }
            [data-testid="stMetricValue"] {
                color: #ffffff;
                font-weight: 800;
            }
            [data-testid="stMetricLabel"] p {
                color: #94a3b8;
                font-weight: 600;
            }
            div[data-testid="stVerticalBlockBorderWrapper"] {
                background: linear-gradient(180deg, #11192b 0%, #0d1423 100%);
                border: 1px solid #1e293b;
                border-radius: 12px;
                padding: 14px 18px;
                box-shadow: 0 6px 18px rgba(0, 0, 0, 0.22);
            }
            input, textarea, [data-baseweb="select"] > div, [data-testid="stNumberInput"] input {
                background-color: #162033;
                color: #f8fafc;
                border-color: #334155;
                border-radius: 8px;
            }
            [data-baseweb="popover"], [data-baseweb="popover"] > div,
            [data-baseweb="menu"], ul[role="listbox"], li[role="option"] {
                background-color: #111827;
                color: #f8fafc;
                border-color: #334155;
            }
            li[role="option"]:hover, li[role="option"][aria-selected="true"] {
                background-color: #1e293b;
                color: #38bdf8;
            }
            button[kind="primary"] {
                background-color: #0284c7;
                color: #ffffff;
                border: none;
                border-radius: 8px;
                font-weight: 700;
            }
            button[kind="primary"]:hover {
                background-color: #0ea5e9;
                color: #ffffff;
            }
            button[kind="secondary"] {
                background-color: #162033;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 8px;
            }
            button[data-baseweb="tab"] {
                padding: 10px 16px;
            }
            button[data-baseweb="tab"] p {
                color: #94a3b8;
                font-weight: 600;
            }
            button[data-baseweb="tab"][aria-selected="true"] p {
                color: #38bdf8;
            }
        </style>
        """,
        unsafe_allow_html=True,
    )


config = AgentConfig.from_env()

SAMPLE_PRESETS = {
    "Custom / Any Enterprise Crash": ("", ""),
    "Redis Pool Exhaustion (Checkout P1)": (
        "payment-gateway",
        "payment-gateway | ConnectionPoolExhausted on Redis-02; checkout p99 latency > 5200ms",
    ),
    "Order Items Deadlock (DB Replication Lag)": (
        "orders-db-primary",
        "orders-db-primary | DEADLOCK detected on table order_items; replication lag > 45s",
    ),
    "Auth JWT 401 Spike (Login Outage)": (
        "auth-token-service",
        "auth-token-service | JWT signature verification failed; 401 spike across mobile and web login",
    ),
    "Cascading Crash After Small Change (No Past Match)": (
        "order-billing-api",
        "order-billing-api | NPE/500 cascade after tiny deploy/config mistake; worker threads & DB pool saturated",
    ),
}

BOTTLENECK_OPTIONS = [
    "Not specified",
    "Connection / Thread Pool",
    "Locks / Deadlocks / Replication",
    "Memory / Heap / OOM / GC",
    "Auth / Certs / Keys",
    "Network / Timeouts / Gateway",
]

CHANGE_OPTIONS = [
    "Not specified",
    "Recent code deploy / rollback",
    "Config / env / feature flag change",
    "Key / secret / cert rotation",
    "Traffic spike / batch or cron job",
    "Single host / dependency degradation",
]


def apply_preset() -> None:
    choice = st.session_state.get("preset_choice", "Custom / Any Enterprise Crash")
    if choice in SAMPLE_PRESETS and choice != "Custom / Any Enterprise Crash":
        svc, alert = SAMPLE_PRESETS[choice]
        st.session_state["alert_service"] = svc
        st.session_state["alert_body"] = alert


apply_dark_css()

mem_pill_cls = "status-pill ok" if config.has_hindsight else "status-pill"
llm_pill_cls = "status-pill ok" if config.has_groq else "status-pill"
mem_label = f"Hindsight: {config.hindsight_bank_id}" if config.has_hindsight else "Memory: Local Store"
llm_label = f"Groq: {config.groq_model}" if config.has_groq else "Synthesis: Rule Engine"

b_left, b_right = st.columns([3.6, 1.2], vertical_alignment="center")
with b_left:
    st.markdown(
        f"""
        <div class="shield-banner">
            <div class="shield-title">🛡️ OutageShield · Enterprise Incident Command</div>
            <div class="shield-sub">Stabilize live crashes first · Prevent repeated anti-patterns · Deep-dive anatomy &amp; hardening after recovery</div>
            <div class="pill-row">
                <span class="{mem_pill_cls}">{mem_label}</span>
                <span class="{llm_pill_cls}">{llm_label}</span>
                <span class="status-pill">Guardrails Active</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
with b_right:
    with st.popover("⚙️ System & Trace"):
        st.write(f"**Bank:** `{config.hindsight_bank_id}`")
        st.write(f"**Memory:** {'Hindsight Cloud' if config.has_hindsight else 'Local Store'}")
        st.write(f"**Synthesis:** {'Groq Live' if config.has_groq else 'Rule Fallback'}")
        debugger_view = st.toggle("Show Raw Trace", value=False)

chosen_mode = st.radio(
    "Command Mode",
    ["⚡ Fast Stabilize", "🔬 Deep-Dive & Hardening"],
    horizontal=True,
    index=0 if "Fast" in st.session_state.work_mode else 1,
)
st.session_state.work_mode = chosen_mode

incidents = st.session_state.incidents
avg_mttr = (
    round(sum(int(i.get("mttr_minutes", 0)) for i in incidents) / len(incidents), 1)
    if incidents
    else 0.0
)

k1, k2, k3, k4 = st.columns(4)
k1.metric("Stored Incidents", len(incidents))
k2.metric("Blocked Anti-Patterns", sum(len(i.get("failed_fixes", [])) for i in incidents))
k3.metric("Avg. MTTR", f"{avg_mttr}m")
k4.metric("Downtime Loss Prevented", f"${sum(int(i.get('estimated_loss_avoided_usd', 0)) for i in incidents):,}")

tab_command, tab_qa, tab_save, tab_playbook, tab_ledger = st.tabs(
    [
        "🚨 Live Incident",
        "🧪 QA & Debugger Lab",
        "💾 Retain Outcome",
        "📘 Living Runbooks",
        "📊 Incident Ledger",
    ]
)

with tab_command:
    with st.container(border=True):
        st.selectbox(
            "Preset scenario (optional — enter any service or crash below):",
            list(SAMPLE_PRESETS.keys()),
            key="preset_choice",
            on_change=apply_preset,
        )
        c_svc, c_go = st.columns([2.6, 1], vertical_alignment="bottom")
        with c_svc:
            service_hint = st.text_input(
                "Impacted service / component",
                key="alert_service",
                placeholder="e.g., checkout-api, kafka-consumer, billing-worker",
            )
        with c_go:
            go_btn = st.button("⚡ Execute Triage", type="primary", use_container_width=True)

        t1, t2 = st.columns(2)
        with t1:
            bottleneck_choice = st.selectbox("Primary bottleneck signal (tester check)", BOTTLENECK_OPTIONS)
        with t2:
            change_choice = st.selectbox("Recent change / trigger context", CHANGE_OPTIONS)

        alert_text = st.text_area(
            "Alert / crash log / stack or error signal",
            key="alert_body",
            value=SAMPLE_PRESETS["Redis Pool Exhaustion (Checkout P1)"][1],
            height=85,
        )

    b_clean = "" if bottleneck_choice == "Not specified" else bottleneck_choice
    c_clean = "" if change_choice == "Not specified" else change_choice

    if go_btn:
        if not alert_text.strip():
            st.error("Provide an alert, crash log, or failure signal first.")
        else:
            with st.status("Running OutageShield triage loop...", expanded=False) as status_box:
                st.write("1. Recalling incident memory & ranking matches...")
                recall_payload = recall_memories(
                    config,
                    f"{service_hint} {alert_text}".strip(),
                    st.session_state.incidents,
                    bottleneck=b_clean,
                    change_context=c_clean,
                )
                st.write("2. Generating stabilization plan & grounding audit...")
                diagnosis_md, audit_meta = generate_diagnosis(
                    config,
                    alert_text,
                    service_hint,
                    recall_payload,
                    bottleneck=b_clean,
                    change_context=c_clean,
                )
                st.write("3. Preparing post-stabilization deep-dive, study & hardening plan...")
                deep_dive_md = generate_deep_dive_report(
                    config,
                    alert_text,
                    service_hint,
                    recall_payload,
                    bottleneck=b_clean,
                    change_context=c_clean,
                )
                status_box.update(label="Triage complete", state="complete")
            st.session_state.last_recall = recall_payload
            st.session_state.last_diagnosis = diagnosis_md
            st.session_state.last_deep_dive = deep_dive_md
            st.session_state.last_audit = audit_meta
            st.session_state.last_triage_meta = {
                "service": service_hint.strip() or "affected-service",
                "error_text": alert_text.strip(),
                "bottleneck": b_clean,
                "change": c_clean,
            }

    if st.session_state.last_diagnosis:
        audit = st.session_state.last_audit or {}
        payload = st.session_state.last_recall or {}
        t_meta = st.session_state.last_triage_meta or {}
        has_match = bool(audit.get("has_strong_match", False))
        sev = payload.get("inferred_severity", "SEV-2")
        blast = assess_blast_radius(
            t_meta.get("service", service_hint),
            t_meta.get("error_text", alert_text),
            t_meta.get("bottleneck", b_clean),
            t_meta.get("change", c_clean),
        )

        if has_match:
            ev_ids = ", ".join(audit.get("evidence_ids", []))
            st.success(f"**{sev} · Memory Match ({ev_ids})** — immediate stabilization & anti-pattern guardrails ready.")
        else:
            st.warning(f"**{sev} · Fresh Investigation** — no strong past match; using What / Why / How stabilization + full deep-dive.")

        st.info(escape_dollars(f"**Blast Radius:** {blast['blast_radius']}  \n**Pre-Action Safety Check:** {blast['safety_check']}"))

        if "Fast" in st.session_state.work_mode:
            c_left, c_right = st.columns([1.35, 1], gap="large")
            with c_left:
                st.markdown("### 1. Immediate Stabilization (Fix First)")
                with st.container(border=True):
                    st.markdown(escape_dollars(st.session_state.last_diagnosis))
            with c_right:
                st.markdown("### 2. Known Anti-Patterns (Do Not Repeat)")
                matches = payload.get("matches", []) if has_match else []
                if matches:
                    for inc in matches:
                        terms = ", ".join(inc.get("_matched_terms", []))
                        with st.container(border=True):
                            st.markdown(f"**{inc.get('id')} · `{inc.get('service')}`**")
                            if terms:
                                st.caption(f"Matched signals: {terms}")
                            for ff in inc.get("failed_fixes", []):
                                st.error(escape_dollars(f"Avoid: {ff.get('action', '')} — {ff.get('impact', '')}"))
                            st.success(escape_dollars(f"Verified fix: {inc.get('working_fix', '')}"))
                else:
                    with st.container(border=True):
                        st.write("No prior failed fix matches this crash signature.")
                        st.caption("Do not perform blind restarts or bulk session terminations before checking active locks, pools, and recent changes.")
        else:
            st.markdown("### Pin-to-Pin Crash Anatomy, Study & System Hardening")
            with st.container(border=True):
                st.markdown(escape_dollars(st.session_state.last_deep_dive))
            with st.expander("Reference: Fast Stabilization Summary"):
                st.markdown(escape_dollars(st.session_state.last_diagnosis))

        if debugger_view:
            with st.expander("Raw Memory & Grounding Trace", expanded=True):
                st.write(f"Source: `{payload.get('source')}` · Status: `{audit.get('hallucination_risk')}`")
                if payload.get("error"):
                    st.caption(f"Cloud note: {payload['error']}")
                for note in audit.get("notes", []):
                    st.caption(f"Note: {note}")
                st.code(payload.get("raw_text", ""), language="text")

with tab_qa:
    st.subheader("QA & Debugger Validation Log")
    with st.form("qa_form", clear_on_submit=True):
        a1, a2, a3 = st.columns([1.2, 1.3, 1.5])
        who = a1.text_input("Engineer / Tester", placeholder="Name or role")
        status = a2.selectbox("Assessment", ["Passed", "Needs Improvement", "Wrong / Hallucinated", "UI / Mode Bug"])
        area = a3.selectbox("Component", ["Fast Stabilize", "Deep-Dive & Hardening", "Retain Outcome", "Living Runbooks", "UI & Layout"])
        note = st.text_area("Validation notes / edge cases", height=80)
        sub_qa = st.form_submit_button("Record Entry", type="primary")

    if sub_qa:
        st.session_state.tester_feedback.insert(
            0,
            {
                "time": datetime.now(timezone.utc).strftime("%H:%M:%S UTC"),
                "engineer": who.strip() or "QA Engineer",
                "assessment": status,
                "component": area,
                "notes": note.strip() or "Verified.",
            },
        )
        st.success("Validation entry recorded.")

    if st.session_state.tester_feedback:
        st.dataframe(pd.DataFrame(st.session_state.tester_feedback), use_container_width=True, hide_index=True)
        st.download_button(
            "Export Log (JSON)",
            data=json.dumps(st.session_state.tester_feedback, indent=2),
            file_name="qa_validation_log.json",
            mime="application/json",
        )

with tab_save:
    st.subheader("Retain Resolved Incident & Hardening Guardrail")
    if st.session_state.last_triage_meta.get("error_text") and st.button("✨ Prefill from Latest Triage"):
        tm = st.session_state.last_triage_meta
        top_match = (st.session_state.last_recall or {}).get("matches", [{}])[0] if (st.session_state.last_recall or {}).get("matches") else {}
        st.session_state.draft_retain = {
            "service": tm.get("service", ""),
            "error_signature": tm.get("error_text", ""),
            "root_cause": top_match.get("root_cause", f"Investigated {tm.get('bottleneck') or 'crash'} ({tm.get('change') or 'recent change'})"),
            "working_fix": top_match.get("working_fix", ""),
            "runbook_rule": top_match.get("runbook_rule", ""),
        }
        st.rerun()

    dr = st.session_state.draft_retain
    with st.form("save_inc_form", clear_on_submit=True):
        c1, c2, c3 = st.columns([2, 1, 1])
        svc = c1.text_input("Service *", value=dr.get("service", ""), placeholder="e.g., order-billing-api")
        sev = c2.selectbox("Severity", ["SEV-1", "SEV-2", "SEV-3"])
        mins = c3.number_input("MTTR Saved (mins)", min_value=1, max_value=600, value=20)

        err = st.text_area("Error / Crash Signature *", value=dr.get("error_signature", ""), height=75)
        rc = st.text_input("Root Cause", value=dr.get("root_cause", ""))

        c4, c5 = st.columns(2)
        bad_fix = c4.text_input("Failed Action (if any)")
        bad_imp = c5.text_input("Impact of Failed Action")

        good_fix = st.text_area("Verified Stabilization Fix *", value=dr.get("working_fix", ""), height=75)

        c6, c7 = st.columns([3, 1])
        rule = c6.text_input("Guardrail / Hardening Rule", value=dr.get("runbook_rule", ""))
        loss = c7.number_input("Loss Prevented ($)", min_value=0, max_value=5000000, value=30000, step=1000)

        save_btn = st.form_submit_button("Retain Incident", type="primary")

    if save_btn:
        if not svc.strip() or not err.strip() or not good_fix.strip():
            st.error("Service, Error / Crash Signature, and Verified Stabilization Fix are required.")
        else:
            inc = build_new_incident(
                service=svc,
                severity=sev,
                error_signature=err,
                root_cause=rc,
                failed_action=bad_fix,
                failed_impact=bad_imp,
                working_fix=good_fix,
                runbook_rule=rule,
                mttr_minutes=int(mins),
                loss_avoided_usd=int(loss),
                existing_count=len(st.session_state.incidents),
            )
            st.session_state.incidents.insert(0, inc)
            st.session_state.draft_retain = {}
            res = retain_incident(config, inc)
            st.success(f"Retained {inc['id']} ({res.get('status')}).")

with tab_playbook:
    st.subheader("Living Runbooks (`reflect`)")
    if st.button("Synthesize Living Runbook", type="primary"):
        with st.spinner("Synthesizing runbook from memory..."):
            st.session_state.runbook_md = generate_living_runbook(config, st.session_state.incidents)
    if st.session_state.runbook_md:
        st.markdown(escape_dollars(st.session_state.runbook_md))

with tab_ledger:
    st.subheader("Incident Ledger")
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "ID": i.get("id"),
                    "Service": i.get("service"),
                    "Severity": i.get("severity"),
                    "Signature": i.get("error_signature"),
                    "Verified Fix": i.get("working_fix"),
                    "Loss Prevented ($)": i.get("estimated_loss_avoided_usd"),
                }
                for i in st.session_state.incidents
            ]
        ),
        use_container_width=True,
        hide_index=True,
    )
    if st.button("Sync Ledger to Hindsight Cloud"):
        if not config.has_hindsight:
            st.warning("Hindsight API key not configured.")
        else:
            synced = sum(1 for i in st.session_state.incidents if retain_incident(config, i).get("persisted_cloud"))
            st.success(f"Synced {synced} of {len(st.session_state.incidents)} incidents to Hindsight Cloud.")
