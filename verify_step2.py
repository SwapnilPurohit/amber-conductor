"""End-to-end live verification for Amber Conductor (Cases A, B, and C)."""

from __future__ import annotations

import os
from pathlib import Path

import db
from conductor import AmberConductor

TEST_DB = "verify_step2_test.db"


def _cleanup_test_artifacts() -> None:
    for p in [
        Path(TEST_DB),
        Path(f"{TEST_DB}-wal"),
        Path(f"{TEST_DB}-shm"),
        Path("data/sent_emails_log.json"),
        Path("data/unseen_test_case/sent_emails_log.json"),
    ]:
        if p.exists():
            p.unlink()


def run_case_a(conductor: AmberConductor) -> tuple[float, int]:
    print("\n=== CASE A: Switchgear + Crash + Conflict + Approval + Event Replay ===")
    job_id = "job-case-a-switchgear"
    goal = (
        "Evaluate switchgear vendor bids against the Project Alpha specification "
        "($450,000 max budget, 2027-03-15 deadline), detect any compliance or schedule "
        "conflicts, and issue PO to the compliant winner."
    )

    # 1. Inject simulated crash at step 1
    crashed = False
    try:
        conductor.start_or_resume_job(
            job_id=job_id,
            goal=goal,
            project_dir="data",
            simulate_crash_at_step=1,
        )
    except RuntimeError as exc:
        crashed = True
        print(f"Caught expected crash: {exc}")

    assert crashed, "Expected RuntimeError('Simulated mid-job crash')"
    crashed_state = db.load_job(job_id, TEST_DB)
    assert crashed_state is not None
    assert crashed_state.status == "CRASHED", f"Expected CRASHED, got {crashed_state.status}"
    assert crashed_state.current_step == 1, f"Expected step 1, got {crashed_state.current_step}"

    actions_before_resume = db.list_actions(job_id, TEST_DB)
    print(f"Ledger entries at crash: {[(a['step_name'], a['status']) for a in actions_before_resume]}")

    # 2. Resume cleanly
    resumed_state = conductor.start_or_resume_job(
        job_id=job_id,
        goal=goal,
        project_dir="data",
    )
    assert resumed_state.status == "AWAITING_APPROVAL", (
        f"Expected AWAITING_APPROVAL, got {resumed_state.status}"
    )
    assert len(resumed_state.pending_actions) >= 1, "Expected pending approval action"

    # Verify zero duplicate completed calls
    actions_after_resume = db.list_actions(job_id, TEST_DB)
    completed_keys = [
        a["idempotency_key"] for a in actions_after_resume if a["status"] == "COMPLETED"
    ]
    assert len(completed_keys) == len(set(completed_keys)), "Duplicate completed actions found!"

    # Verify Meridian conflict with Page 2 Footnote 3 citation
    assert len(resumed_state.conflicts) >= 1, "Expected at least one conflict detected"
    meridian_conflicts = [
        c for c in resumed_state.conflicts if "Meridian" in c.issue
    ]
    assert meridian_conflicts, f"Meridian conflict missing: {resumed_state.conflicts}"
    cit_text = " ".join(
        f"{c.source} {c.location} {c.quote}"
        for conf in meridian_conflicts
        for c in conf.citations
    )
    assert "Page 2" in cit_text and "Footnote 3" in cit_text, (
        f"Expected Page 2 Footnote 3 citation in Meridian conflict, got: {cit_text}"
    )
    print(f"Conflict verified: {meridian_conflicts[0].issue}")

    # 3. Approve pending action
    action_id = resumed_state.pending_actions[0].action_id
    completed_state = conductor.resolve_and_resume(job_id, action_id, approved=True)
    assert completed_state.status == "COMPLETED", (
        f"Expected COMPLETED, got {completed_state.status}"
    )

    # 4. Replay events up to Day 6
    replayed_state = conductor.replay_events(
        job_id=job_id,
        events_path="data/simulated_events.json",
        up_to_day=6,
    )
    remaining_unprocessed = db.get_unprocessed_events(job_id, up_to_day=6, db_path=TEST_DB)
    assert len(remaining_unprocessed) == 0, "Expected all Day <= 6 events processed"

    report = replayed_state.final_report or {}
    rec_vendor = str(report.get("recommended_vendor") or "")
    rec_equip = str(report.get("recommended_equipment") or "")
    assert "Apex" in rec_vendor, f"Expected Apex recommended, got {rec_vendor}"
    assert "Eaton Magnum DS" in rec_equip, f"Expected Eaton Magnum DS, got {rec_equip}"
    assert len(report.get("event_updates") or []) == 5, (
        f"Expected 5 replayed events, got {len(report.get('event_updates') or [])}"
    )

    print(
        f"Case A PASSED | Recommended: {rec_vendor} ({rec_equip}) | "
        f"Cost: ${replayed_state.total_cost_usd:.6f} | Latency: {replayed_state.total_latency_ms} ms"
    )
    return replayed_state.total_cost_usd, replayed_state.total_latency_ms


def run_case_b(conductor: AmberConductor) -> tuple[float, int]:
    print("\n=== CASE B: Late Submittals (Generalist Proof) ===")
    job_id = "job-case-b-submittals"
    goal = (
        "Chase every submittal more than a week late, update the log as vendors reply, "
        "and flag which ones put the schedule at risk."
    )

    paused_state = conductor.start_or_resume_job(
        job_id=job_id,
        goal=goal,
        project_dir="data",
    )
    assert paused_state.status == "AWAITING_APPROVAL", (
        f"Expected AWAITING_APPROVAL, got {paused_state.status}"
    )
    assert len(paused_state.pending_actions) >= 1, "Expected pending approval action"

    action_id = paused_state.pending_actions[0].action_id
    completed_state = conductor.resolve_and_resume(job_id, action_id, approved=True)
    assert completed_state.status == "COMPLETED", (
        f"Expected COMPLETED, got {completed_state.status}"
    )

    report = completed_state.final_report or {}
    sub_audit = report.get("submittal_audit") or {}
    flagged_ids = set(sub_audit.get("flagged_ids") or [])
    assert {"SUB-104", "SUB-108"}.issubset(flagged_ids), (
        f"Expected SUB-104 and SUB-108 flagged, got {flagged_ids}"
    )

    citations = report.get("citations") or []
    csv_cits = [c for c in citations if c.get("source") == "submittal_log.csv"]
    locations = {c.get("location") for c in csv_cits}
    assert "Row 2" in locations and "Row 3" in locations, (
        f"Expected Row 2 and Row 3 CSV citations, got {locations}"
    )

    print(
        f"Case B PASSED | Flagged: {sorted(flagged_ids)} | CSV Citations: {sorted(locations)} | "
        f"Cost: ${completed_state.total_cost_usd:.6f} | Latency: {completed_state.total_latency_ms} ms"
    )
    return completed_state.total_cost_usd, completed_state.total_latency_ms


def run_case_c(conductor: AmberConductor) -> tuple[float, int]:
    print("\n=== CASE C: Unseen Bids (Anti-Hardcoding Proof) ===")
    job_id = "job-case-c-unseen"
    goal = (
        "Evaluate the unseen vendor bids against Project Alpha specification "
        "($450,000 max budget, 2027-03-15 deadline), flag exclusions, and recommend "
        "the compliant winner for PO award."
    )

    state = conductor.start_or_resume_job(
        job_id=job_id,
        goal=goal,
        project_dir="data/unseen_test_case",
    )
    if state.status == "AWAITING_APPROVAL":
        action_id = state.pending_actions[0].action_id
        state = conductor.resolve_and_resume(job_id, action_id, approved=True)

    assert state.status == "COMPLETED", f"Expected COMPLETED, got {state.status}"

    report = state.final_report or {}
    rec_vendor = str(report.get("recommended_vendor") or "")
    rec_equip = str(report.get("recommended_equipment") or "")
    assert "Cascade" in rec_vendor, f"Expected Cascade recommended, got {rec_vendor}"
    assert "Siemens Type WL" in rec_equip, f"Expected Siemens Type WL, got {rec_equip}"

    conflicts_text = " ".join(c.issue for c in state.conflicts)
    disq_text = " ".join(str(d) for d in (report.get("disqualified_vendors") or []))
    assert "Vanguard" in conflicts_text or "Vanguard" in disq_text, (
        f"Expected Vanguard exclusions flagged! conflicts={conflicts_text}, disq={disq_text}"
    )

    print(
        f"Case C PASSED | Recommended: {rec_vendor} ({rec_equip}) | "
        f"Cost: ${state.total_cost_usd:.6f} | Latency: {state.total_latency_ms} ms"
    )
    return state.total_cost_usd, state.total_latency_ms


def main() -> None:
    _cleanup_test_artifacts()
    conductor = AmberConductor(db_path=TEST_DB)

    cost_a, lat_a = run_case_a(conductor)
    cost_b, lat_b = run_case_b(conductor)
    cost_c, lat_c = run_case_c(conductor)

    total_cost = cost_a + cost_b + cost_c
    total_lat = lat_a + lat_b + lat_c
    print("\n=== ALL 3 CASES PASSED ===")
    print(f"Total Live Cost (USD): ${total_cost:.6f}")
    print(f"Total Live Latency (ms): {total_lat}")


if __name__ == "__main__":
    main()
