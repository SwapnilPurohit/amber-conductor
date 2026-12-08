"""In-memory FastMCP verification script for Amber Conductor MCP server."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastmcp import Client

from mcp_server import mcp

EXPECTED_TOOLS = {
    "run_construction_job",
    "get_job_status",
    "resolve_human_approval",
    "replay_project_events",
    "call_bid_leveler",
    "call_spec_checker",
}


def _extract_json_payload(result: Any) -> dict[str, Any]:
    """Extract structured dict from FastMCP CallToolResult."""
    if getattr(result, "structured_content", None):
        sc = result.structured_content
        if isinstance(sc, dict):
            return sc
    if getattr(result, "data", None) is not None and isinstance(result.data, dict):
        return result.data
    content = getattr(result, "content", None) or []
    for block in content:
        text = getattr(block, "text", None)
        if text:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
    raise AssertionError(f"Could not extract JSON dict from MCP result: {result!r}")


async def main() -> None:
    async with Client(mcp) as client:
        tools = await client.list_tools()
        tool_names = {t.name for t in tools}
        print(f"Registered MCP tools ({len(tool_names)}): {sorted(tool_names)}")
        missing = EXPECTED_TOOLS - tool_names
        assert not missing, f"Missing expected MCP tools: {missing}"

        # 1. Verify get_job_status via MCP protocol
        status_res = await client.call_tool(
            "get_job_status",
            {"job_id": "verify-mcp-probe-nonexistent"},
        )
        status_json = _extract_json_payload(status_res)
        assert status_json.get("found") is False, f"Unexpected status payload: {status_json}"
        assert status_json.get("job_id") == "verify-mcp-probe-nonexistent"
        assert isinstance(status_json.get("action_ledger"), list)
        assert isinstance(status_json.get("approvals"), list)
        print("get_job_status MCP call PASSED (structured JSON returned).")

        # 2. Verify call_spec_checker via MCP protocol
        spec_res = await client.call_tool(
            "call_spec_checker",
            {"spec_path": "data/project_spec.txt", "bids_dir": "data/bids"},
        )
        spec_json = _extract_json_payload(spec_res)
        assert spec_json.get("agent_name") == "spec_checker", f"Unexpected agent: {spec_json}"
        vendors = spec_json.get("structured_data", {}).get("vendors", [])
        citations = spec_json.get("citations", [])
        assert len(vendors) >= 1, f"Expected vendors in spec_checker output: {spec_json}"
        assert len(citations) >= 1, f"Expected citations in spec_checker output: {spec_json}"
        print(
            f"call_spec_checker MCP call PASSED | Vendors checked: {len(vendors)} | "
            f"Citations: {len(citations)} | Cost: ${spec_json['telemetry']['est_cost_usd']:.6f} | "
            f"Latency: {spec_json['telemetry']['latency_ms']} ms"
        )

        print("\n=== MCP VERIFICATION PASSED ===")


if __name__ == "__main__":
    asyncio.run(main())
