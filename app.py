from __future__ import annotations

import json
from datetime import datetime, timezone

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from agent_engine import (
    AgentConfig,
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
    page_title="AegisOps · Enterprise Incident Command",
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
if "runbook_md" not in st.session_state:
    st.session_state.runbook_md = ""
if "tester_feedback" not in st.session_state:
    st.session_state.tester_feedback = []
if "ui_theme" not in st.session_state:
    st.session_state.ui_theme = "Dark"
if "work_mode" not in st.session_state:
    st.session_state.work_mode = "⚡ Fast Stabilize"


def escape_dollars(text: str) -> str:
    return text.replace("$", r"\$")


def apply_theme_css(theme_name: str) -> None:
    if theme_name == "Light":
        st.markdown(
            """
            <style>
                .stApp, [data-testid="stAppViewContainer"] {
                    background-color: #eef2f6;
                    color: #0f172a;
                }
                [data-testid="stHeader"] {
                    background-color: rgba(238, 242, 246, 0.95);
                }
                .block-container {
                    padding-top: 4.25rem;
                    padding-bottom: 2.5rem;
                    max-width: 1320px;
                }
                .aegis-banner {
                    background: #ffffff;
                    border: 1px solid #cbd5e1;
                    border-left: 5px solid #0284c7;
                    border-radius: 12px;
                    padding: 16px 20px;
                    margin-bottom: 12px;
                }
                .aegis-title {
                    font-size: 1.6rem;
                    font-weight: 700;
                    line-height: 1.3;
                    margin: 0;
                    color: #0f172a;
                }
                .aegis-sub {
                    font-size: 0.9rem;
                    line-height: 1.45;
                    color: #475569;
                    margin-top: 4px;
                }
                .stMarkdown, .stMarkdown p, .stMarkdown li, .stMarkdown h1, .stMarkdown h2, .stMarkdown h3, .stMarkdown h4,
                label, [data-testid="stWidgetLabel"] p, [data-testid="stRadio"] label span {
                    color: #0f172a;
                    line-height: 1.45;
                }
                .stCaption, [data-testid="stCaptionContainer"] p {
                    color: #475569;
                }
                div[data-testid="stMetric"] {
                    background-color: #ffffff;
                    border: 1px solid #cbd5e1;
                    border-radius: 10px;
                    padding: 14px 16px;
                }
                [data-testid="stMetricValue"] {
                    color: #0f172a;
                    font-weight: 700;
                }
                [data-testid="stMetricLabel"] p {
                    color: #475569;
                }
                div[data-testid="stVerticalBlockBorderWrapper"] {
                    background-color: #ffffff;
                    border: 1px solid #cbd5e1;
                    border-radius: 10px;
                    padding: 12px 16px;
                }
                input, textarea, [data-baseweb="select"] > div, [data-testid="stNumberInput"] input {
                    background-color: #ffffff;
                    color: #0f172a;
                    border-color: #94a3b8;
                }
                [data-baseweb="popover"], [data-baseweb="popover"] > div,
                [data-baseweb="menu"], ul[role="listbox"], li[role="option"] {
                    background-color: #ffffff;
                    color: #0f172a;
                    border-color: #cbd5e1;
                }
                li[role="option"]:hover, li[role="option"][aria-selected="true"] {
                    background-color: #e0f2fe;
                    color: #0369a1;
                }
                button[kind="secondary"] {
                    background-color: #ffffff;
                    color: #0f172a;
                    border: 1px solid #94a3b8;
                }
                button[data-baseweb="tab"] p {
                    color: #475569;
                    font-weight: 600;
                }
                button[data-baseweb="tab"][aria-selected="true"] p {
                    color: #0284c7;
                }
            </style>
            """,
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            """
            <style>
                .stApp, [data-testid="stAppViewContainer"] {
                    background-color: #090d16;
                    color: #f8fafc;
                }
                [data-testid="stHeader"] {
                    background-color: rgba(9, 13, 22, 0.95);
                }
                .block-container {
                    padding-top: 4.25rem;
                    padding-bottom: 2.5rem;
                    max-width: 1320px;
                }
                .aegis-banner {
                    background: linear-gradient(135deg, #111827 0%, #0f172a 100%);
                    border: 1px solid #1e293b;
                    border-left: 5px solid #38bdf8;
                    border-radius: 12px;
                    padding: 16px 20px;
                    margin-bottom: 12px;
                }
                .aegis-title {
                    font-size: 1.6rem;
                    font-weight: 700;
                    line-height: 1.3;
                    margin: 0;
                    color: #f8fafc;
                }
                .aegis-sub {
                    font-size: 0.9rem;
                    line-height: 1.45;
                    color: #94a3b8;
                    margin-top: 4px;
                }
                .stMarkdown, .stMarkdown p, .stMarkdown li, .stMarkdown h1, .stMarkdown h2, .stMarkdown h3, .stMarkdown h4,
                label, [data-testid="stWidgetLabel"] p, [data-testid="stRadio"] label span {
                    color: #f8fafc;
                    line-height: 1.45;
                }
                .stCaption, [data-testid="stCaptionContainer"] p {
                    color: #94a3b8;
                }
                div[data-testid="stMetric"] {
                    background-color: #111827;
                    border: 1px solid #1e293b;
                    border-radius: 10px;
                    padding: 14px 16px;
                }
                [data-testid="stMetricValue"] {
                    color: #ffffff;
                    font-weight: 700;
                }
                [data-testid="stMetricLabel"] p {
                    color: #94a3b8;
                }
                div[data-testid="stVerticalBlockBorderWrapper"] {
                    background-color: #111827;
                    border: 1px solid #1e293b;
                    border-radius: 10px;
                    padding: 12px 16px;
                }
                input, textarea, [data-baseweb="select"] > div, [data-testid="stNumberInput"] input {
                    background-color: #162033;
                    color: #f8fafc;
                    border-color: #334155;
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
                button[kind="secondary"] {
                    background-color: #162033;
                    color: #f8fafc;
                    border: 1px solid #334155;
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


def apply_preset() -> None:
    choice = st.session_state.get("preset_choice", "Custom / Any Enterprise Crash")
    if choice in SAMPLE_PRESETS and choice != "Custom / Any Enterprise Crash":
        svc, alert = SAMPLE_PRESETS[choice]
        st.session_state["alert_service"] = svc
        st.session_state["alert_body"] = alert


b_left, b_right = st.columns([3.5, 1.2], vertical_alignment="center")
with b_left:
    st.markdown(
        """
        <div class="aegis-banner">
            <div class="aegis-title">🛡️ AegisOps · Enterprise Incident Command</div>
            <div class="aegis-sub">Stabilize live crashes first · Block repeated mistakes · Deep-dive anatomy &amp; hardening after recovery</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
with b_right:
    chosen_theme = st.radio(
        "Theme",
        ["Dark", "Light"],
        horizontal=True,
        index=0 if st.session_state.ui_theme == "Dark" else 1,
    )
    st.session_state.ui_theme = chosen_theme

apply_theme_css(st.session_state.ui_theme)

m_col, t_col = st.columns([3.5, 1.2], vertical_alignment="center")
with m_col:
    chosen_mode = st.radio(
        "Command Mode",
        ["⚡ Fast Stabilize", "🔬 Deep-Dive & Hardening"],
        horizontal=True,
        index=0 if "Fast" in st.session_state.work_mode else 1,
    )
    st.session_state.work_mode = chosen_mode
with t_col:
    with st.popover("⚙️ System & Trace"):
        st.write(f"**Bank:** `{config.hindsight_bank_id}`")
        st.write(f"**Memory:** {'Hindsight Cloud' if config.has_hindsight else 'Local Store'}")
        st.write(f"**Synthesis:** {'Groq Live' if config.has_groq else 'Rule Fallback'}")
        debugger_view = st.toggle("Show Raw Trace", value=False)

incidents = st.session_state.incidents
k1, k2, k3 = st.columns(3)
k1.metric("Stored Incidents", len(incidents))
k2.metric("Blocked Anti-Patterns", sum(len(i.get("failed_fixes", [])) for i in incidents))
k3.metric("Downtime Loss Prevented", f"${sum(int(i.get('estimated_loss_avoided_usd', 0)) for i in incidents):,}")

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
            "Preset example (optional — enter any service or crash below):",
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

        alert_text = st.text_area(
            "Alert / crash log / stack or error signal",
            key="alert_body",
            value=SAMPLE_PRESETS["Redis Pool Exhaustion (Checkout P1)"][1],
            height=85,
        )

    if go_btn:
        if not alert_text.strip():
            st.error("Provide an alert, crash log, or failure signal first.")
        else:
            with st.spinner("Recalling memory, verifying guardrails, and preparing response..."):
                recall_payload = recall_memories(
                    config, f"{service_hint} {alert_text}".strip(), st.session_state.incidents
                )
                diagnosis_md, audit_meta = generate_diagnosis(
                    config, alert_text, service_hint, recall_payload
                )
                deep_dive_md = generate_deep_dive_report(
                    config, alert_text, service_hint, recall_payload
                )
            st.session_state.last_recall = recall_payload
            st.session_state.last_diagnosis = diagnosis_md
            st.session_state.last_deep_dive = deep_dive_md
            st.session_state.last_audit = audit_meta

    if st.session_state.last_diagnosis:
        audit = st.session_state.last_audit or {}
        payload = st.session_state.last_recall or {}
        has_match = bool(audit.get("has_strong_match", False))

        if has_match:
            ev_ids = ", ".join(audit.get("evidence_ids", []))
            st.success(f"Matched incident memory ({ev_ids}) — immediate stabilization & anti-patterns ready.")
        else:
            st.warning("No matching historical incident — using What / Why / How stabilization + full deep-dive.")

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
                        with st.container(border=True):
                            st.markdown(f"**{inc.get('id')} · `{inc.get('service')}`**")
                            for ff in inc.get("failed_fixes", []):
                                st.error(escape_dollars(f"Avoid: {ff.get('action', '')} — {ff.get('impact', '')}"))
                            st.success(escape_dollars(f"Verified fix: {inc.get('working_fix', '')}"))
                else:
                    with st.container(border=True):
                        st.write("No prior failed fix matches this crash signature.")
                        st.caption("Do not perform blind restarts or bulk session terminations before checking active locks, pools, and recent changes.")
        else:
            st.markdown("### Pin-to-Pin Crash Anatomy & System Hardening")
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
        area = a3.selectbox("Component", ["Fast Stabilize", "Deep-Dive & Hardening", "Retain Outcome", "Living Runbooks", "UI & Theme"])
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
    with st.form("save_inc_form", clear_on_submit=True):
        c1, c2, c3 = st.columns([2, 1, 1])
        svc = c1.text_input("Service *", placeholder="e.g., order-billing-api")
        sev = c2.selectbox("Severity", ["SEV-1", "SEV-2", "SEV-3"])
        mins = c3.number_input("MTTR Saved (mins)", min_value=1, max_value=600, value=20)

        err = st.text_area("Error / Crash Signature *", height=75)
        rc = st.text_input("Root Cause")

        c4, c5 = st.columns(2)
        bad_fix = c4.text_input("Failed Action (if any)")
        bad_imp = c5.text_input("Impact of Failed Action")

        good_fix = st.text_area("Verified Stabilization Fix *", height=75)

        c6, c7 = st.columns([3, 1])
        rule = c6.text_input("Guardrail / Hardening Rule")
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