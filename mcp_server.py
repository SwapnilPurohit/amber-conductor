"""FastMCP server exposing Amber Conductor and its procurement specialists."""

from __future__ import annotations

import argparse
from typing import Any

from fastmcp import FastMCP

import db
from conductor import AmberConductor
from specialists import run_bid_leveler, run_spec_checker

mcp = FastMCP("amber-conductor")


def _conductor() -> AmberConductor:
    return AmberConductor(db_path=str(db.DEFAULT_DB_PATH))


@mcp.tool
def run_construction_job(
    job_id: str,
    goal: str,
    project_dir: str = "data",
    simulate_crash_at_step: int | None = None,
) -> dict[str, Any]:
    """Run or resume a durable construction procurement job via AmberConductor."""
    state = _conductor().start_or_resume_job(
        job_id=job_id,
        goal=goal,
        project_dir=project_dir,
        simulate_crash_at_step=simulate_crash_at_step,
    )
    return state.model_dump()


@mcp.tool
def get_job_status(job_id: str) -> dict[str, Any]:
    """Return full saved JobState, action_ledger rows, and approvals from SQLite."""
    db_path = db.DEFAULT_DB_PATH
    state = db.load_job(job_id, db_path)
    actions = db.list_actions(job_id, db_path)
    approvals = db.list_approvals(job_id, db_path)
    return {
        "found": state is not None,
        "job_id": job_id,
        "job_state": state.model_dump() if state is not None else None,
        "action_ledger": actions,
        "approvals": approvals,
    }


@mcp.tool
def resolve_human_approval(
    job_id: str,
    action_id: str,
    approved: bool,
) -> dict[str, Any]:
    """Approve or reject a pending irreversible action and resume the job cleanly."""
    state = _conductor().resolve_and_resume(
        job_id=job_id,
        action_id=action_id,
        approved=approved,
    )
    return state.model_dump()


@mcp.tool
def replay_project_events(
    job_id: str,
    up_to_day: int,
    events_path: str = "data/simulated_events.json",
) -> dict[str, Any]:
    """Replay multi-day vendor replies and price updates up to up_to_day."""
    state = _conductor().replay_events(
        job_id=job_id,
        events_path=events_path,
        up_to_day=up_to_day,
    )
    return state.model_dump()


@mcp.tool
def call_bid_leveler(
    bids_dir: str = "data/bids",
    max_budget: float = 450000.0,
    required_delivery_date: str = "2027-03-15",
) -> dict[str, Any]:
    """Direct specialist call to level vendor bids and compute all-in landed cost."""
    result = run_bid_leveler(
        bids_dir=bids_dir,
        max_budget=max_budget,
        required_delivery_date=required_delivery_date,
    )
    return result.model_dump()


@mcp.tool
def call_spec_checker(
    spec_path: str = "data/project_spec.txt",
    bids_dir: str = "data/bids",
) -> dict[str, Any]:
    """Direct specialist call to check vendor bids against project specifications."""
    result = run_spec_checker(
        spec_path=spec_path,
        bids_dir=bids_dir,
    )
    return result.model_dump()


def main() -> None:
    parser = argparse.ArgumentParser(description="Amber Conductor MCP Server")
    parser.add_argument(
        "--http",
        action="store_true",
        help="Serve over Streamable HTTP instead of stdio.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind host.")
    parser.add_argument("--port", type=int, default=8000, help="HTTP bind port.")
    args = parser.parse_args()

    if args.http:
        mcp.run(transport="streamable-http", host=args.host, port=args.port)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
