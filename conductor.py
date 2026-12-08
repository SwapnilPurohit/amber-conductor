"""Amber Conductor: Durable, idempotent, multi-specialist procurement engine."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import db
from schemas import Citation, Conflict, JobState, PendingAction
from specialists import (
    _call_llm_json,
    execute_external_action,
    run_bid_leveler,
    run_schedule_risk,
    run_spec_checker,
)

AVAILABLE_TOOLS = [
    "bid_leveler",
    "spec_checker",
    "schedule_risk_bids",
    "schedule_risk_submittals",
    "propose_vendor_action",
    "synthesize_report",
]


def _sha256_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _dedupe_citations(citations: list[Any]) -> list[Any]:
    """Deduplicate Citation objects or dicts on (source, location, quote[:60].lower())."""
    seen: set[tuple[str, str, str]] = set()
    deduped: list[Any] = []
    for c in citations:
        if isinstance(c, Citation):
            src = c.source.strip()
            loc = c.location.strip()
            q_key = c.quote.strip()[:60].lower()
        elif isinstance(c, dict):
            src = str(c.get("source") or "").strip()
            loc = str(c.get("location") or "").strip()
            q_key = str(c.get("quote") or "").strip()[:60].lower()
        else:
            continue
        key = (src, loc, q_key)
        if key not in seen:
            seen.add(key)
            deduped.append(c)
    return deduped


def _step_idempotency_key(
    job_id: str, step_idx: int, step_name: str, step_args: dict[str, Any]
) -> str:
    json_args = json.dumps(step_args, sort_keys=True, ensure_ascii=False)
    return _sha256_key(f"{job_id}:{step_idx}:{step_name}:{json_args}")


def _resolve_project_paths(project_dir: str) -> dict[str, str]:
    """Resolve bids_dir, spec_path, and data_dir cleanly for any project folder."""
    p = Path(project_dir)
    bids_dir = p / "bids" if (p / "bids").is_dir() else p

    spec_candidates = [
        p / "project_spec.txt",
        p / "project_spec.pdf",
        Path("data") / "project_spec.txt",
        Path("data") / "project_spec.pdf",
    ]
    spec_path = next((str(c) for c in spec_candidates if c.exists()), str(p / "project_spec.txt"))

    return {
        "data_dir": str(p),
        "bids_dir": str(bids_dir),
        "spec_path": spec_path,
    }


def _describe_workspace(project_dir: str) -> str:
    p = Path(project_dir)
    if not p.exists():
        return f"Directory {project_dir} does not exist."
    items: list[str] = []
    for child in sorted(p.iterdir()):
        if child.is_dir():
            sub_files = [f.name for f in sorted(child.iterdir()) if f.is_file()]
            items.append(f"{child.name}/ ({', '.join(sub_files)})")
        else:
            items.append(child.name)
    return ", ".join(items)


class AmberConductor:
    """Durable, crash-recoverable, human-gated procurement orchestrator."""

    def __init__(self, db_path: str = "amber_state.db") -> None:
        self.db_path = db_path
        db.init_db(self.db_path)

    def _plan_job(
        self, goal: str, project_dir: str
    ) -> tuple[list[dict[str, Any]], float, int]:
        """Use Gemini to dynamically build an execution plan tailored to the goal."""
        workspace_desc = _describe_workspace(project_dir)
        paths = _resolve_project_paths(project_dir)

        prompt = (
            "You are the Amber Conductor, a generalist construction procurement orchestrator.\n"
            "Given the user's plain-English goal and the available files in project_dir, "
            "create an ordered execution plan using ONLY the allowed tools:\n"
            "1. 'bid_leveler': Extract pricing, exclusions, and all-in landed cost from vendor bid PDFs.\n"
            "2. 'spec_checker': Check vendor bid PDFs against project_spec for technical/code compliance.\n"
            "3. 'schedule_risk_bids': Check vendor bid lead times & delivery dates against required deadline.\n"
            "4. 'schedule_risk_submittals': Audit submittal_log.csv for submittals >7 days late and critical-path risks.\n"
            "5. 'propose_vendor_action': Propose an irreversible external action (ISSUE_PO or SEND_VENDOR_EMAIL) "
            "gated by human approval.\n"
            "6. 'synthesize_report': Produce the final cited procurement/audit report (ALWAYS the final step).\n\n"
            "Planning rules:\n"
            "- If the goal is about evaluating/selecting/awarding vendor bids or quotes, include: "
            "bid_leveler, spec_checker, schedule_risk_bids, propose_vendor_action, synthesize_report.\n"
            "- If the goal is about chasing/auditing late submittals or submittal_log.csv, include: "
            "schedule_risk_submittals, propose_vendor_action, synthesize_report.\n"
            "- If the goal asks for both bids and submittals, include all relevant specialists.\n"
            "- Always end with synthesize_report.\n\n"
            f"GOAL: {goal}\n"
            f"PROJECT_DIR: {project_dir}\n"
            f"FILES IN PROJECT_DIR: {workspace_desc}\n"
            f"DEFAULT BUDGET: 450000\n"
            f"DEFAULT REQUIRED DELIVERY DATE: 2027-03-15\n"
        )

        schema_desc = """{
  "steps": [
    {
      "tool": "one of: bid_leveler | spec_checker | schedule_risk_bids | schedule_risk_submittals | propose_vendor_action | synthesize_report",
      "reason": "short why",
      "args": {
        "max_budget": 450000,
        "required_delivery_date": "2027-03-15"
      }
    }
  ]
}"""

        parsed, telemetry = _call_llm_json(prompt, schema_desc)
        raw_steps = parsed.get("steps", [])
        clean_plan: list[dict[str, Any]] = []

        for item in raw_steps:
            tool = str(item.get("tool") or "").strip()
            if tool not in AVAILABLE_TOOLS:
                continue
            args = dict(item.get("args") or {})
            args.setdefault("data_dir", paths["data_dir"])
            args.setdefault("bids_dir", paths["bids_dir"])
            args.setdefault("spec_path", paths["spec_path"])
            args.setdefault("max_budget", 450000.0)
            args.setdefault("required_delivery_date", "2027-03-15")
            clean_plan.append(
                {
                    "tool": tool,
                    "reason": str(item.get("reason") or ""),
                    "args": args,
                }
            )

        if not clean_plan or clean_plan[-1]["tool"] != "synthesize_report":
            clean_plan.append(
                {
                    "tool": "synthesize_report",
                    "reason": "Compile final cited recommendation report.",
                    "args": {
                        "data_dir": paths["data_dir"],
                        "bids_dir": paths["bids_dir"],
                        "spec_path": paths["spec_path"],
                        "max_budget": 450000.0,
                        "required_delivery_date": "2027-03-15",
                    },
                }
            )

        return clean_plan, telemetry.est_cost_usd, telemetry.latency_ms

    def _detect_conflicts(
        self, state: JobState, step_outputs: dict[str, dict[str, Any]]
    ) -> None:
        """Deterministically detect cross-specialist conflicts (e.g. cheapest bid non-compliant/late)."""
        bid_out = step_outputs.get("bid_leveler")
        spec_out = step_outputs.get("spec_checker")
        sched_out = step_outputs.get("schedule_risk_bids")

        if not bid_out:
            return

        bid_data = bid_out.get("structured_data", {})
        cheapest_headline = bid_data.get("cheapest_headline_vendor")
        bid_vendors = {v["vendor"]: v for v in bid_data.get("vendors", []) if v.get("vendor")}

        existing_issues = {c.issue for c in state.conflicts}

        # 1. Check cheapest headline vendor vs spec_checker
        if spec_out and cheapest_headline:
            spec_vendors = {
                v["vendor"]: v
                for v in spec_out.get("structured_data", {}).get("vendors", [])
                if v.get("vendor")
            }
            spec_entry = spec_vendors.get(cheapest_headline)
            if spec_entry and spec_entry.get("status") == "NON_COMPLIANT":
                bid_cits = [
                    Citation(**c)
                    for c in (bid_vendors.get(cheapest_headline, {}).get("citations") or [])
                ]
                spec_cits = [Citation(**c) for c in (spec_entry.get("citations") or [])]
                devs = "; ".join(
                    d.get("issue", "") for d in (spec_entry.get("deviations") or [])
                )
                issue = (
                    f"Cheapest headline vendor '{cheapest_headline}' "
                    f"(${bid_vendors[cheapest_headline]['base_price']:,.0f}) is NON_COMPLIANT "
                    f"with mandatory specifications ({devs}). Award blocked."
                )
                if issue not in existing_issues:
                    state.conflicts.append(
                        Conflict(
                            agents=["bid_leveler", "spec_checker"],
                            issue=issue,
                            severity="HIGH",
                            citations=_dedupe_citations(bid_cits + spec_cits)[:8],
                        )
                    )
                    existing_issues.add(issue)

        # 2. Check any vendor in schedule_risk_bids that misses deadline
        if sched_out:
            sched_vendors = {
                v["vendor"]: v
                for v in sched_out.get("structured_data", {}).get("vendors", [])
                if v.get("vendor")
            }
            for vendor_name, sched_entry in sched_vendors.items():
                if not sched_entry.get("on_time", True):
                    bid_cits = [
                        Citation(**c)
                        for c in (bid_vendors.get(vendor_name, {}).get("citations") or [])
                    ]
                    sched_cits = [Citation(**c) for c in (sched_entry.get("citations") or [])]
                    issue = (
                        f"Vendor '{vendor_name}' fails schedule deadline "
                        f"({sched_entry.get('effective_lead_time_weeks')} weeks ARO, "
                        f"projected {sched_entry.get('projected_delivery_date')} vs required "
                        f"{sched_entry.get('required_delivery_date')}). Award blocked."
                    )
                    if issue not in existing_issues:
                        state.conflicts.append(
                            Conflict(
                                agents=["bid_leveler", "schedule_risk_bids"],
                                issue=issue,
                                severity="HIGH",
                                citations=_dedupe_citations(bid_cits + sched_cits)[:8],
                            )
                        )
                        existing_issues.add(issue)

    def _select_compliant_winner(
        self, step_outputs: dict[str, dict[str, Any]]
    ) -> dict[str, Any] | None:
        """Select the lowest all-in cost vendor that is both spec-compliant and on-time."""
        bid_out = step_outputs.get("bid_leveler")
        if not bid_out:
            return None

        bid_vendors = bid_out.get("structured_data", {}).get("vendors", [])
        spec_vendors = {
            v["vendor"]: v
            for v in (step_outputs.get("spec_checker", {}).get("structured_data", {}).get("vendors", []))
            if v.get("vendor")
        }
        sched_vendors = {
            v["vendor"]: v
            for v in (
                step_outputs.get("schedule_risk_bids", {})
                .get("structured_data", {})
                .get("vendors", [])
            )
            if v.get("vendor")
        }

        eligible: list[dict[str, Any]] = []
        for v in bid_vendors:
            name = v.get("vendor")
            spec_ok = (spec_vendors.get(name, {}).get("status", "COMPLIANT") == "COMPLIANT")
            sched_ok = bool(sched_vendors.get(name, {}).get("on_time", True))
            budget_ok = bool(v.get("within_budget", False))
            if spec_ok and sched_ok and budget_ok:
                eligible.append(v)

        if not eligible:
            return None
        eligible.sort(key=lambda x: x["all_in_landed_cost"])
        return eligible[0]

    def _build_proposed_action(
        self,
        job_id: str,
        step_idx: int,
        step_outputs: dict[str, dict[str, Any]],
    ) -> PendingAction:
        """Build a concrete, grounded PendingAction for human approval."""
        winner = self._select_compliant_winner(step_outputs)
        sub_out = step_outputs.get("schedule_risk_submittals")

        if winner is not None:
            spec_vendors = {
                v["vendor"]: v
                for v in step_outputs.get("spec_checker", {}).get("structured_data", {}).get("vendors", [])
                if v.get("vendor")
            }
            equip_model = (winner.get("equipment_model") or "").strip() or (
                (spec_vendors.get(winner["vendor"], {}).get("equipment_model") or "").strip()
            ) or None
            action_type = "ISSUE_PO"
            target = str(winner["vendor"])
            payload = {
                "vendor": winner["vendor"],
                "quote_id": winner.get("quote_id"),
                "equipment_model": equip_model,
                "all_in_landed_cost_usd": winner.get("all_in_landed_cost"),
                "lead_time_weeks": winner.get("lead_time_weeks"),
                "projected_delivery_date": winner.get("projected_delivery_date"),
            }
            reason = (
                f"Issue PO / Award Notification to {winner['vendor']} for "
                f"{equip_model} at ${winner['all_in_landed_cost']:,.2f} all-in "
                f"(compliant with all technical specs and schedule deadline)."
            )
        elif sub_out is not None:
            flagged = sub_out.get("structured_data", {}).get("flagged_submittals", [])
            action_type = "SEND_VENDOR_EMAIL"
            targets = [f"{s['submittal_id']} ({s['vendor']})" for s in flagged]
            target = ", ".join(targets) if targets else "Submittal Vendors"
            payload = {
                "flagged_submittals": [
                    {
                        "submittal_id": s["submittal_id"],
                        "vendor": s["vendor"],
                        "days_overdue": s["days_overdue"],
                        "critical_path": s["critical_path"],
                        "row_number": s["row_number"],
                    }
                    for s in flagged
                ],
                "subject": "URGENT: Overdue Critical-Path Submittal Escalation (>7 Days Late)",
            }
            reason = (
                f"Send escalation emails to vendors for {len(flagged)} submittals >7 days late: "
                f"{[s['submittal_id'] for s in flagged]}."
            )
        else:
            action_type = "SEND_VENDOR_EMAIL"
            target = "Procurement Review Team"
            payload = {"note": "No fully compliant vendor within budget/schedule; request clarification."}
            reason = "No eligible vendor passed all compliance, budget, and schedule gates."

        idem_key = _sha256_key(f"{job_id}:approval:{step_idx}:{action_type}:{target}")
        action_id = f"act-{idem_key[:12]}"
        return PendingAction(
            action_id=action_id,
            idempotency_key=idem_key,
            action_type=action_type,
            target=target,
            payload=payload,
            reason=reason,
            status="PENDING",
        )

    def _synthesize_report(
        self,
        state: JobState,
        step_outputs: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Compile the final cited JobState.final_report dictionary."""
        winner = self._select_compliant_winner(step_outputs)
        sub_out = step_outputs.get("schedule_risk_submittals")

        all_citations: list[dict[str, Any]] = []
        for out in step_outputs.values():
            all_citations.extend(out.get("citations", []))
        all_citations = _dedupe_citations(all_citations)

        disqualified: list[dict[str, Any]] = []
        spec_vendors = {
            v["vendor"]: v
            for v in step_outputs.get("spec_checker", {}).get("structured_data", {}).get("vendors", [])
            if v.get("vendor")
        }
        sched_vendors = {
            v["vendor"]: v
            for v in step_outputs.get("schedule_risk_bids", {}).get("structured_data", {}).get("vendors", [])
            if v.get("vendor")
        }
        for v in step_outputs.get("bid_leveler", {}).get("structured_data", {}).get("vendors", []):
            name = v.get("vendor")
            if winner and name == winner.get("vendor"):
                continue
            reasons = []
            if spec_vendors.get(name, {}).get("status") == "NON_COMPLIANT":
                reasons.append("NON_COMPLIANT with mandatory spec")
            if not sched_vendors.get(name, {}).get("on_time", True):
                reasons.append(
                    f"Schedule miss ({sched_vendors[name].get('effective_lead_time_weeks')} weeks)"
                )
            if not v.get("within_budget", True):
                reasons.append("Exceeds budget or has unpriced exclusions")
            if reasons:
                disqualified.append({"vendor": name, "reasons": reasons})

        recommended_equipment: str | None = None
        if winner:
            recommended_equipment = (winner.get("equipment_model") or "").strip() or None
            if not recommended_equipment:
                recommended_equipment = (
                    (spec_vendors.get(winner.get("vendor"), {}).get("equipment_model") or "").strip()
                    or None
                )

        report: dict[str, Any] = {
            "job_id": state.job_id,
            "goal": state.goal,
            "recommended_vendor": winner["vendor"] if winner else None,
            "recommended_equipment": recommended_equipment,
            "recommended_all_in_cost_usd": winner.get("all_in_landed_cost") if winner else None,
            "disqualified_vendors": disqualified,
            "conflicts_detected": [c.model_dump() for c in state.conflicts],
            "approved_actions": [
                a.model_dump() for a in state.pending_actions if a.status == "APPROVED"
            ],
            "submittal_audit": sub_out.get("structured_data") if sub_out else None,
            "specialist_summaries": {
                name: out.get("summary") for name, out in step_outputs.items()
            },
            "citations": all_citations,
            "event_updates": (state.final_report or {}).get("event_updates", []),
        }
        return report

    def _rehydrate_step_outputs(self, state: JobState) -> dict[str, dict[str, Any]]:
        """Load completed step outputs from SQLite action_ledger."""
        outputs: dict[str, dict[str, Any]] = {}
        for idx, step in enumerate(state.plan):
            step_name = step["tool"]
            step_args = step.get("args", {})
            idem_key = _step_idempotency_key(state.job_id, idx, step_name, step_args)
            if db.has_executed(idem_key, self.db_path):
                rec = db.get_action(idem_key, self.db_path)
                if rec and isinstance(rec.get("output"), dict):
                    outputs[step_name] = rec["output"]
        return outputs

    def _run_plan_loop(
        self,
        state: JobState,
        simulate_crash_at_step: int | None = None,
    ) -> JobState:
        step_outputs = self._rehydrate_step_outputs(state)

        for idx in range(state.current_step, len(state.plan)):
            step = state.plan[idx]
            step_name = step["tool"]
            step_args = dict(step.get("args") or {})
            idem_key = _step_idempotency_key(state.job_id, idx, step_name, step_args)

            # Idempotency check: never re-run a COMPLETED step
            if db.has_executed(idem_key, self.db_path):
                rec = db.get_action(idem_key, self.db_path)
                if rec and isinstance(rec.get("output"), dict):
                    step_outputs[step_name] = rec["output"]
                state.current_step = idx + 1
                db.save_job(state, self.db_path)
                continue

            # Simulated crash injection before execution
            if simulate_crash_at_step is not None and simulate_crash_at_step == idx:
                db.record_action(
                    idem_key,
                    state.job_id,
                    step_name,
                    step_name,
                    input_data=step_args,
                    output_data={"error": "Simulated mid-job crash"},
                    status="FAILED",
                    db_path=self.db_path,
                )
                state.status = "CRASHED"
                state.current_step = idx
                db.save_job(state, self.db_path)
                raise RuntimeError("Simulated mid-job crash")

            # Execute step
            if step_name == "bid_leveler":
                res = run_bid_leveler(
                    bids_dir=step_args["bids_dir"],
                    max_budget=float(step_args.get("max_budget", 450000.0)),
                    required_delivery_date=str(step_args.get("required_delivery_date", "2027-03-15")),
                )
                out_dict = res.model_dump()
                step_outputs[step_name] = out_dict
                state.total_cost_usd = round(state.total_cost_usd + res.telemetry.est_cost_usd, 8)
                state.total_latency_ms += res.telemetry.latency_ms
                db.record_action(
                    idem_key,
                    state.job_id,
                    step_name,
                    res.agent_name,
                    input_data=step_args,
                    output_data=out_dict,
                    status="COMPLETED",
                    latency_ms=res.telemetry.latency_ms,
                    cost_usd=res.telemetry.est_cost_usd,
                    db_path=self.db_path,
                )

            elif step_name == "spec_checker":
                res = run_spec_checker(
                    spec_path=step_args["spec_path"],
                    bids_dir=step_args["bids_dir"],
                )
                out_dict = res.model_dump()
                step_outputs[step_name] = out_dict
                state.total_cost_usd = round(state.total_cost_usd + res.telemetry.est_cost_usd, 8)
                state.total_latency_ms += res.telemetry.latency_ms
                db.record_action(
                    idem_key,
                    state.job_id,
                    step_name,
                    res.agent_name,
                    input_data=step_args,
                    output_data=out_dict,
                    status="COMPLETED",
                    latency_ms=res.telemetry.latency_ms,
                    cost_usd=res.telemetry.est_cost_usd,
                    db_path=self.db_path,
                )

            elif step_name == "schedule_risk_bids":
                res = run_schedule_risk(
                    data_dir=step_args["bids_dir"],
                    required_delivery_date=str(step_args.get("required_delivery_date", "2027-03-15")),
                    mode="bids",
                )
                out_dict = res.model_dump()
                step_outputs[step_name] = out_dict
                state.total_cost_usd = round(state.total_cost_usd + res.telemetry.est_cost_usd, 8)
                state.total_latency_ms += res.telemetry.latency_ms
                db.record_action(
                    idem_key,
                    state.job_id,
                    step_name,
                    res.agent_name,
                    input_data=step_args,
                    output_data=out_dict,
                    status="COMPLETED",
                    latency_ms=res.telemetry.latency_ms,
                    cost_usd=res.telemetry.est_cost_usd,
                    db_path=self.db_path,
                )

            elif step_name == "schedule_risk_submittals":
                res = run_schedule_risk(
                    data_dir=step_args["data_dir"],
                    required_delivery_date=str(step_args.get("required_delivery_date", "2027-03-15")),
                    mode="submittals",
                )
                out_dict = res.model_dump()
                step_outputs[step_name] = out_dict
                state.total_cost_usd = round(state.total_cost_usd + res.telemetry.est_cost_usd, 8)
                state.total_latency_ms += res.telemetry.latency_ms
                db.record_action(
                    idem_key,
                    state.job_id,
                    step_name,
                    res.agent_name,
                    input_data=step_args,
                    output_data=out_dict,
                    status="COMPLETED",
                    latency_ms=res.telemetry.latency_ms,
                    cost_usd=res.telemetry.est_cost_usd,
                    db_path=self.db_path,
                )

            elif step_name == "propose_vendor_action":
                self._detect_conflicts(state, step_outputs)
                pending = self._build_proposed_action(state.job_id, idx, step_outputs)
                persisted = db.request_approval(
                    job_id=state.job_id,
                    action=pending,
                    db_path=self.db_path,
                )
                if not any(a.action_id == persisted.action_id for a in state.pending_actions):
                    state.pending_actions.append(persisted)

                db.record_action(
                    idem_key,
                    state.job_id,
                    step_name,
                    "conductor",
                    input_data=step_args,
                    output_data=persisted.model_dump(),
                    status="COMPLETED",
                    db_path=self.db_path,
                )
                state.status = "AWAITING_APPROVAL"
                state.current_step = idx + 1
                db.save_job(state, self.db_path)
                return state

            elif step_name == "synthesize_report":
                self._detect_conflicts(state, step_outputs)
                report = self._synthesize_report(state, step_outputs)
                state.final_report = report
                db.record_action(
                    idem_key,
                    state.job_id,
                    step_name,
                    "conductor",
                    input_data=step_args,
                    output_data=report,
                    status="COMPLETED",
                    db_path=self.db_path,
                )

            # Check low-confidence / needs_human_review gate on specialists
            if step_name in step_outputs:
                s_out = step_outputs[step_name]
                if float(s_out.get("confidence", 1.0)) < 0.80 or bool(
                    s_out.get("needs_human_review", False)
                ):
                    rev_key = _sha256_key(f"{state.job_id}:review:{idx}:{step_name}")
                    rev_action = db.request_approval(
                        job_id=state.job_id,
                        action_id=f"rev-{rev_key[:12]}",
                        idempotency_key=rev_key,
                        action_type="SEND_VENDOR_EMAIL",
                        target="Human Reviewer",
                        payload={"step": step_name, "summary": s_out.get("summary")},
                        reason=f"Specialist {step_name} flagged low confidence or needs_human_review.",
                        db_path=self.db_path,
                    )
                    if not any(a.action_id == rev_action.action_id for a in state.pending_actions):
                        state.pending_actions.append(rev_action)
                    state.status = "AWAITING_APPROVAL"
                    state.current_step = idx + 1
                    db.save_job(state, self.db_path)
                    return state

            # Run conflict detection after specialists
            self._detect_conflicts(state, step_outputs)

            state.current_step = idx + 1
            db.save_job(state, self.db_path)

        state.status = "COMPLETED"
        db.save_job(state, self.db_path)
        return state

    def start_or_resume_job(
        self,
        job_id: str,
        goal: str,
        project_dir: str = "data",
        simulate_crash_at_step: int | None = None,
    ) -> JobState:
        """Start a new job with dynamic Gemini planning, or resume an existing job from SQLite."""
        existing = db.load_job(job_id, self.db_path)
        if existing is not None:
            if existing.status == "AWAITING_APPROVAL" and db.get_pending_approvals(
                job_id, self.db_path
            ):
                return existing
            if existing.status == "COMPLETED":
                return existing
            existing.status = "RUNNING"
            db.save_job(existing, self.db_path)
            return self._run_plan_loop(existing, simulate_crash_at_step=simulate_crash_at_step)

        plan, plan_cost, plan_latency = self._plan_job(goal, project_dir)
        state = JobState(
            job_id=job_id,
            goal=goal,
            status="RUNNING",
            plan=plan,
            current_step=0,
            total_cost_usd=plan_cost,
            total_latency_ms=plan_latency,
        )
        db.save_job(state, self.db_path)
        return self._run_plan_loop(state, simulate_crash_at_step=simulate_crash_at_step)

    def resolve_and_resume(
        self, job_id: str, action_id: str, approved: bool
    ) -> JobState:
        """Resolve a human approval gate, execute approved action idempotently, and finish job."""
        resolved = db.resolve_approval(action_id, approved, self.db_path)
        if resolved is None:
            raise ValueError(f"Approval action_id not found: {action_id}")

        state = db.load_job(job_id, self.db_path)
        if state is None:
            raise ValueError(f"Job not found: {job_id}")

        for idx, act in enumerate(state.pending_actions):
            if act.action_id == action_id:
                state.pending_actions[idx] = resolved

        data_dir = "data"
        if state.plan and isinstance(state.plan[0].get("args"), dict):
            data_dir = str(state.plan[0]["args"].get("data_dir") or "data")

        if approved:
            if not db.has_executed(resolved.idempotency_key, self.db_path):
                exec_out = execute_external_action(
                    action_type=resolved.action_type,
                    target=resolved.target,
                    payload=resolved.payload,
                    data_dir=data_dir,
                )
                db.record_action(
                    resolved.idempotency_key,
                    job_id,
                    "execute_external_action",
                    "external_executor",
                    input_data=resolved.payload,
                    output_data=exec_out,
                    status="COMPLETED",
                    db_path=self.db_path,
                )
        else:
            state.status = "REJECTED"
            db.save_job(state, self.db_path)
            return state

        state.status = "RUNNING"
        db.save_job(state, self.db_path)
        return self._run_plan_loop(state)

    def replay_events(
        self, job_id: str, events_path: str, up_to_day: int
    ) -> JobState:
        """Ingest simulated events, process unseen events <= up_to_day, and update report."""
        ev_file = Path(events_path)
        if not ev_file.exists():
            raise FileNotFoundError(f"No multi-day event stream found at: {ev_file}")
        events = json.loads(ev_file.read_text(encoding="utf-8"))
        for ev in events:
            db.record_event(
                event_id=ev["event_id"],
                job_id=job_id,
                simulated_day=int(ev["simulated_day"]),
                event_type=ev["event_type"],
                payload=ev.get("payload", {}),
                db_path=self.db_path,
            )

        state = db.load_job(job_id, self.db_path)
        if state is None:
            raise ValueError(f"Job not found for event replay: {job_id}")

        report = dict(state.final_report or {})
        event_updates = list(report.get("event_updates") or [])
        citations = list(report.get("citations") or [])

        unprocessed = db.get_unprocessed_events(
            job_id, up_to_day=up_to_day, db_path=self.db_path
        )
        for ev in unprocessed:
            ev_id = ev["event_id"]
            day = ev["simulated_day"]
            ev_type = ev["event_type"]
            payload = ev["payload"]
            quote = str(
                payload.get("message")
                or payload.get("recovery_expectation")
                or payload.get("goal")
                or json.dumps(payload)
            )
            cit = Citation(
                source=ev_file.name,
                location=f"Day {day} ({ev_id})",
                quote=quote,
            )
            event_updates.append(
                {
                    "event_id": ev_id,
                    "simulated_day": day,
                    "event_type": ev_type,
                    "summary": quote,
                    "payload": payload,
                }
            )
            citations.append(cit.model_dump())
            db.mark_event_processed(ev_id, db_path=self.db_path)

        report["event_updates"] = event_updates
        report["citations"] = _dedupe_citations(citations)
        state.final_report = report
        db.save_job(state, self.db_path)
        return state
