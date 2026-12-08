"""Amber Conductor — Streamlit Control Room for Durable Procurement Orchestration."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
from typing import Any

import streamlit as st

import db
from conductor import AmberConductor

st.set_page_config(
    page_title="Amber Conductor — Control Room",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Dark-accented Control Room styling
st.markdown(
    """
    <style>
    .stApp {
        background-color: #0b0f17;
        color: #e6edf3;
    }
    section[data-testid="stSidebar"] {
        background-color: #111827;
        border-right: 1px solid #1f2937;
    }
    .kpi-card {
        background: #131a26;
        border: 1px solid #232f42;
        border-radius: 10px;
        padding: 14px 16px;
        min-height: 92px;
    }
    .kpi-label {
        font-size: 0.75rem;
        text-transform: uppercase;
        letter-spacing: 0.06em;
        color: #9ca3af;
        margin-bottom: 6px;
    }
    .kpi-value {
        font-size: 1.35rem;
        font-weight: 700;
        color: #f9fafb;
    }
    .kpi-sub {
        font-size: 0.74rem;
        color: #34d399;
        margin-top: 4px;
    }
    .status-badge {
        display: inline-block;
        padding: 4px 12px;
        border-radius: 999px;
        font-size: 0.85rem;
        font-weight: 700;
        letter-spacing: 0.04em;
    }
    .badge-COMPLETED { background: #064e3b; color: #6ee7b7; border: 1px solid #10b981; }
    .badge-AWAITING_APPROVAL { background: #451a03; color: #fcd34d; border: 1px solid #f59e0b; }
    .badge-CRASHED { background: #450a0a; color: #fca5a5; border: 1px solid #ef4444; }
    .badge-REJECTED { background: #3f1d2b; color: #f9a8d4; border: 1px solid #ec4899; }
    .badge-RUNNING { background: #172554; color: #93c5fd; border: 1px solid #3b82f6; }
    .conflict-banner {
        background: linear-gradient(90deg, rgba(127, 29, 29, 0.45), rgba(69, 10, 10, 0.25));
        border-left: 4px solid #ef4444;
        border-radius: 8px;
        padding: 14px 16px;
        margin-bottom: 12px;
    }
    .approval-banner {
        background: linear-gradient(90deg, rgba(120, 53, 15, 0.45), rgba(69, 26, 3, 0.25));
        border-left: 4px solid #f59e0b;
        border-radius: 8px;
        padding: 14px 16px;
        margin-bottom: 12px;
    }
    .cite-chip {
        background: #161f2e;
        border: 1px solid #2b384e;
        border-radius: 6px;
        padding: 8px 10px;
        margin-top: 6px;
        font-size: 0.85rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

PRESETS: dict[str, dict[str, str]] = {
    "job1": {
        "label": "Job 1: 480V Switchgear Procurement (Project Alpha)",
        "job_id": "job-alpha-switchgear",
        "project_dir": "data",
        "goal": (
            "Evaluate switchgear vendor bids against the Project Alpha specification "
            "($450,000 max budget, 2027-03-15 deadline), detect any compliance or schedule "
            "conflicts, and issue PO to the compliant winner."
        ),
    },
    "job2": {
        "label": "Job 2: Chase Late Submittals >7 Days",
        "job_id": "job-alpha-submittals",
        "project_dir": "data",
        "goal": (
            "Chase every submittal more than a week late, update the log as vendors reply, "
            "and flag which ones put the schedule at risk."
        ),
    },
    "job3": {
        "label": "Job 3: Unseen Bids Test (ABB vs Siemens)",
        "job_id": "job-unseen-abb-siemens",
        "project_dir": "data/unseen_test_case",
        "goal": (
            "Evaluate the unseen vendor bids against Project Alpha specification "
            "($450,000 max budget, 2027-03-15 deadline), flag exclusions, and recommend "
            "the compliant winner for PO award."
        ),
    },
}


def _init_session_state() -> None:
    default = PRESETS["job1"]
    st.session_state.setdefault("job_id", default["job_id"])
    st.session_state.setdefault("goal", default["goal"])
    st.session_state.setdefault("project_dir", default["project_dir"])
    st.session_state.setdefault("crash_step1", False)
    st.session_state.setdefault("banner_msg", None)
    st.session_state.setdefault("banner_kind", "info")


def _apply_preset(key: str) -> None:
    preset = PRESETS[key]
    st.session_state["job_id"] = preset["job_id"]
    st.session_state["goal"] = preset["goal"]
    st.session_state["project_dir"] = preset["project_dir"]
    st.session_state["banner_msg"] = None


def _reset_demo_db() -> None:
    db_path = Path(db.DEFAULT_DB_PATH)
    for target in [
        db_path,
        Path(f"{db_path}-wal"),
        Path(f"{db_path}-shm"),
        Path("data/sent_emails_log.json"),
        Path("data/unseen_test_case/sent_emails_log.json"),
    ]:
        if target.exists():
            target.unlink()
    db.init_db(db_path)


def _compute_confidence(actions: list[dict[str, Any]]) -> str:
    scores: list[float] = []
    for act in actions:
        if act.get("status") != "COMPLETED":
            continue
        out = act.get("output")
        if isinstance(out, dict) and "confidence" in out:
            try:
                scores.append(float(out["confidence"]))
            except (TypeError, ValueError):
                pass
    if not scores:
        return "—"
    avg = sum(scores) / len(scores)
    return f"{avg * 100:.1f}%"


def _conductor() -> AmberConductor:
    return AmberConductor(db_path=str(db.DEFAULT_DB_PATH))


def _dedupe_citations(citations: list[Any]) -> list[Any]:
    """Deduplicate Citation objects or dicts on (source, location, quote[:60].lower())."""
    seen: set[tuple[str, str, str]] = set()
    deduped: list[Any] = []
    for c in citations:
        if isinstance(c, dict):
            src = str(c.get("source") or "").strip()
            loc = str(c.get("location") or "").strip()
            q_key = str(c.get("quote") or "").strip()[:60].lower()
        else:
            src = str(getattr(c, "source", "") or "").strip()
            loc = str(getattr(c, "location", "") or "").strip()
            q_key = str(getattr(c, "quote", "") or "").strip()[:60].lower()
        key = (src, loc, q_key)
        if key not in seen:
            seen.add(key)
            deduped.append(c)
    return deduped


_init_session_state()
db.init_db(db.DEFAULT_DB_PATH)

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown("## ⚡ Amber Conductor")
    st.caption("Durable Multi-Agent Procurement Control Room")
    st.divider()

    st.markdown("### Preset Jobs")
    if st.button(PRESETS["job1"]["label"], use_container_width=True):
        _apply_preset("job1")
        st.rerun()
    if st.button(PRESETS["job2"]["label"], use_container_width=True):
        _apply_preset("job2")
        st.rerun()
    if st.button(PRESETS["job3"]["label"], use_container_width=True):
        _apply_preset("job3")
        st.rerun()

    st.divider()
    st.markdown("### Job Configuration")
    job_id = st.text_input("Job ID", key="job_id")
    goal = st.text_area("Plain-English Goal", key="goal", height=120)
    project_dir = st.text_input("Project Dir", key="project_dir")
    crash_step1 = st.checkbox(
        "Inject Simulated Crash at Step 1",
        key="crash_step1",
        help="Simulates a mid-job crash right after Step 0 (bid_leveler) commits to SQLite.",
    )

    events_path = os.path.join(project_dir.strip(), "simulated_events.json")
    has_events_file = os.path.exists(events_path)

    run_clicked = st.button("▶ Run / Resume Job", type="primary", use_container_width=True)
    replay_clicked = st.button(
        "⏩ Replay Events (Up to Day 6)",
        use_container_width=True,
        disabled=not has_events_file,
    )
    if not has_events_file:
        st.info("No multi-day event stream configured for this unseen dataset.")
    reset_clicked = st.button("🗑 Reset Demo DB", use_container_width=True)

    if reset_clicked:
        _reset_demo_db()
        st.session_state["banner_msg"] = "Demo SQLite DB and simulated email logs reset cleanly."
        st.session_state["banner_kind"] = "success"
        st.rerun()

    if run_clicked:
        try:
            with st.spinner("Running Amber Conductor..."):
                res_state = _conductor().start_or_resume_job(
                    job_id=job_id.strip(),
                    goal=goal.strip(),
                    project_dir=project_dir.strip(),
                    simulate_crash_at_step=1 if crash_step1 else None,
                )
            st.session_state["banner_msg"] = (
                f"Job '{res_state.job_id}' is now {res_state.status} (step {res_state.current_step}/{len(res_state.plan)})."
            )
            st.session_state["banner_kind"] = "success"
        except RuntimeError as exc:
            st.session_state["banner_msg"] = (
                f"💥 {exc} — Durable checkpoint saved! Uncheck 'Inject Simulated Crash at Step 1' "
                "and click 'Run / Resume Job' to recover without re-running Step 0."
            )
            st.session_state["banner_kind"] = "error"
        except Exception as exc:
            st.session_state["banner_msg"] = f"Error: {exc}"
            st.session_state["banner_kind"] = "error"
        st.rerun()

    if replay_clicked:
        try:
            if not os.path.exists(events_path):
                st.session_state["banner_msg"] = (
                    "No multi-day event stream configured for this unseen dataset."
                )
                st.session_state["banner_kind"] = "info"
            else:
                with st.spinner("Replaying vendor events up to Day 6..."):
                    _conductor().replay_events(
                        job_id=job_id.strip(),
                        events_path=events_path,
                        up_to_day=6,
                    )
                st.session_state["banner_msg"] = "Replayed project events up to Day 6."
                st.session_state["banner_kind"] = "success"
        except Exception as exc:
            st.session_state["banner_msg"] = f"Replay error: {exc}"
            st.session_state["banner_kind"] = "error"
        st.rerun()

# ---------------------------------------------------------------------------
# Main Dashboard
# ---------------------------------------------------------------------------
st.title("⚡ Amber Conductor Control Room")
st.caption(
    "Durable SQLite-WAL execution • Cross-specialist conflict detection • "
    "Human-in-the-loop approval gates • Verbatim citations"
)

if st.session_state.get("banner_msg"):
    kind = st.session_state.get("banner_kind", "info")
    msg = st.session_state["banner_msg"]
    if kind == "error":
        st.error(msg)
    elif kind == "success":
        st.success(msg)
    else:
        st.info(msg)

state = db.load_job(job_id.strip(), db.DEFAULT_DB_PATH)
actions = db.list_actions(job_id.strip(), db.DEFAULT_DB_PATH)
approvals = db.list_approvals(job_id.strip(), db.DEFAULT_DB_PATH)
events = db.get_events(job_id.strip(), db.DEFAULT_DB_PATH)

if state is None:
    st.info(
        f"No saved state yet for **`{job_id.strip()}`**. "
        "Select a preset in the sidebar and click **Run / Resume Job** to begin."
    )
    existing_jobs = db.list_jobs(db.DEFAULT_DB_PATH)
    if existing_jobs:
        st.markdown("#### Existing Jobs in SQLite")
        st.dataframe(
            [
                {
                    "job_id": j.job_id,
                    "status": j.status,
                    "step": f"{j.current_step}/{len(j.plan)}",
                    "cost_usd": f"${j.total_cost_usd:.4f}",
                    "latency_ms": j.total_latency_ms,
                }
                for j in existing_jobs
            ],
            use_container_width=True,
            hide_index=True,
        )
    st.stop()

# ---------------------------------------------------------------------------
# Section 1: Top KPI Strip
# ---------------------------------------------------------------------------
completed_count = sum(1 for a in actions if a.get("status") == "COMPLETED")
confidence_str = _compute_confidence(actions)
badge_cls = f"badge-{state.status}" if state.status in {
    "COMPLETED",
    "AWAITING_APPROVAL",
    "CRASHED",
    "REJECTED",
    "RUNNING",
} else "badge-RUNNING"

k1, k2, k3, k4, k5 = st.columns(5)
with k1:
    st.markdown(
        f"""
        <div class="kpi-card">
            <div class="kpi-label">Job Status</div>
            <div style="margin-top:4px;"><span class="status-badge {badge_cls}">{state.status}</span></div>
            <div class="kpi-sub" style="color:#9ca3af;">Step {state.current_step} of {len(state.plan)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
with k2:
    st.markdown(
        f"""
        <div class="kpi-card">
            <div class="kpi-label">Confidence Score</div>
            <div class="kpi-value">{confidence_str}</div>
            <div class="kpi-sub">Grounded in PDF/CSV</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
with k3:
    st.markdown(
        f"""
        <div class="kpi-card">
            <div class="kpi-label">Total Est. Cost</div>
            <div class="kpi-value">${state.total_cost_usd:.4f}</div>
            <div class="kpi-sub">Gemini 3.5 Flash-Lite</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
with k4:
    st.markdown(
        f"""
        <div class="kpi-card">
            <div class="kpi-label">Total Latency</div>
            <div class="kpi-value">{state.total_latency_ms:,} ms</div>
            <div class="kpi-sub">{state.total_latency_ms / 1000:.1f}s end-to-end</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
with k5:
    st.markdown(
        f"""
        <div class="kpi-card">
            <div class="kpi-label">Actions Executed</div>
            <div class="kpi-value">{completed_count}</div>
            <div class="kpi-sub">🛡 Idempotency Guard: ACTIVE</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

st.markdown("---")

# ---------------------------------------------------------------------------
# Section 2: Conflicts & Human Approval Gate
# ---------------------------------------------------------------------------
st.subheader("🚨 Conflicts & Human Approval Gate")

if not state.conflicts and not state.pending_actions:
    st.success("No cross-specialist conflicts or pending approval gates.")

if state.conflicts:
    for conf in state.conflicts:
        agents_label = " × ".join(conf.agents)
        st.markdown(
            f"""
            <div class="conflict-banner">
                <strong>[{conf.severity}] Conflict Detected ({agents_label})</strong><br/>
                <span>{conf.issue}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if conf.citations:
            dedup_conf_cits = _dedupe_citations(conf.citations)
            with st.expander(f"View {len(dedup_conf_cits)} Conflict Citations", expanded=False):
                for cit in dedup_conf_cits:
                    st.markdown(
                        f"""
                        <div class="cite-chip">
                            <strong>{html.escape(cit.source)}</strong> — <code>{html.escape(cit.location)}</code><br/>
                            <em>"{html.escape(cit.quote)}"</em>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

pending_list = [a for a in state.pending_actions if a.status == "PENDING"]
decided_list = [a for a in state.pending_actions if a.status != "PENDING"]

if pending_list:
    for act in pending_list:
        st.markdown(
            f"""
            <div class="approval-banner">
                <strong>⏳ Human Approval Required — {act.action_type}</strong><br/>
                <span><strong>Target:</strong> {act.target}</span><br/>
                <span><strong>Reason:</strong> {act.reason}</span><br/>
                <span style="font-size:0.8rem; color:#d1d5db;">
                    Action ID: <code>{act.action_id}</code> | Idempotency Key: <code>{act.idempotency_key[:12]}</code>
                </span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.markdown("**Proposed External Payload Preview:**")
        st.json(act.payload)

        c_app, c_rej, _ = st.columns([1, 1, 4])
        with c_app:
            if st.button("✅ Approve & Resume", key=f"approve_{act.action_id}", type="primary", use_container_width=True):
                with st.spinner("Executing approved action and finishing job..."):
                    _conductor().resolve_and_resume(state.job_id, act.action_id, approved=True)
                st.session_state["banner_msg"] = f"Approved {act.action_id} and resumed job cleanly."
                st.session_state["banner_kind"] = "success"
                st.rerun()
        with c_rej:
            if st.button("❌ Reject", key=f"reject_{act.action_id}", use_container_width=True):
                _conductor().resolve_and_resume(state.job_id, act.action_id, approved=False)
                st.session_state["banner_msg"] = f"Rejected {act.action_id}. External action blocked."
                st.session_state["banner_kind"] = "error"
                st.rerun()

if decided_list:
    for act in decided_list:
        icon = "✅" if act.status == "APPROVED" else "❌"
        st.caption(
            f"{icon} **{act.action_type}** → `{act.target}` | Status: **{act.status}** | "
            f"Key: `{act.idempotency_key[:12]}`"
        )

st.markdown("---")

# ---------------------------------------------------------------------------
# Section 3: Final Recommendation & Cited Evidence
# ---------------------------------------------------------------------------
st.subheader("📑 Final Recommendation & Cited Evidence")

report = state.final_report
if report:
    r1, r2, r3 = st.columns(3)
    with r1:
        st.metric("Recommended Vendor", report.get("recommended_vendor") or "N/A (Audit / Blocked)")
    with r2:
        equip_model = (report.get("recommended_equipment") or "").strip() or "N/A"
        st.markdown(
            f"""
            <div class="kpi-card" style="min-height: 80px;">
                <div class="kpi-label">Equipment Model</div>
                <div style="font-size: 1.05rem; font-weight: 600; color: #f9fafb; line-height: 1.35; white-space: normal; overflow-wrap: anywhere;">
                    {html.escape(equip_model)}
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with r3:
        cost_val = report.get("recommended_all_in_cost_usd")
        st.metric("All-In Landed Cost", f"${cost_val:,.2f}" if cost_val is not None else "N/A")

    if report.get("disqualified_vendors"):
        st.markdown("**Disqualified / Non-Compliant Vendors:**")
        for dv in report["disqualified_vendors"]:
            st.warning(f"**{dv.get('vendor')}**: {', '.join(dv.get('reasons', []))}")

    sub_audit = report.get("submittal_audit")
    if sub_audit and sub_audit.get("flagged_submittals"):
        st.markdown(
            f"**Submittal Audit (>7 Days Late):** Flagged `{sub_audit.get('flagged_ids')}` | "
            f"Critical-Path Risks: `{sub_audit.get('critical_path_risk_ids')}`"
        )
        st.dataframe(sub_audit["flagged_submittals"], use_container_width=True, hide_index=True)

    summaries = report.get("specialist_summaries") or {}
    visible_summaries = {k: v for k, v in summaries.items() if v is not None and str(v).strip()}
    if visible_summaries:
        st.markdown("**Specialist Summaries:**")
        for agent, summary in visible_summaries.items():
            st.markdown(f"- **`{agent}`**: {summary}")

    citations = _dedupe_citations(report.get("citations") or [])
    st.markdown(f"**Cited Evidence ({len(citations)} verbatim citations):**")
    if citations:
        for c in citations:
            src = html.escape(str(c.get("source", "")))
            loc = html.escape(str(c.get("location", "")))
            quote = html.escape(str(c.get("quote", "")))
            st.markdown(
                f"""
                <div class="cite-chip">
                    <strong>{src}</strong> — <code>{loc}</code><br/>
                    <em>"{quote}"</em>
                </div>
                """,
                unsafe_allow_html=True,
            )

    with st.expander("Raw Structured JSON Payload"):
        st.json(report)
else:
    st.info("Final report will appear here once the job completes (after approval if gated).")

st.markdown("---")

# ---------------------------------------------------------------------------
# Section 4: SQLite Durable Action Ledger & Event Timeline
# ---------------------------------------------------------------------------
st.subheader("🧾 SQLite Durable Action Ledger & Event Timeline")

if actions:
    ledger_rows = [
        {
            "step_name": a["step_name"],
            "agent_name": a["agent_name"],
            "status": a["status"],
            "idempotency_key": a["idempotency_key"][:12],
            "latency_ms": a["latency_ms"],
            "cost_usd": f"${float(a['cost_usd']):.6f}",
            "created_at": a["created_at"],
        }
        for a in actions
    ]
    st.dataframe(ledger_rows, use_container_width=True, hide_index=True)
else:
    st.caption("No action_ledger rows recorded yet for this job.")

if events:
    st.markdown("**Multi-Day Simulated Event Timeline:**")
    st.dataframe(
        [
            {
                "day": ev["simulated_day"],
                "event_id": ev["event_id"],
                "event_type": ev["event_type"],
                "processed": "YES" if ev["processed"] else "NO",
                "payload": json.dumps(ev["payload"], ensure_ascii=False),
            }
            for ev in events
        ],
        use_container_width=True,
        hide_index=True,
    )
