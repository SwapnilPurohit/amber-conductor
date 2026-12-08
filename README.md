# ⚡ Amber Conductor — Durable Construction Procurement Orchestrator

**Track:** Track 01: Amber General Intelligence — Challenges 1.1, 1.2, 1.3  
**Division:** Students  

## Team

- **Swapnil** — IIT Bombay
- **Sandipan** — IIT Bombay
- **Parth** — IIT Bombay

Amber Conductor is a crash-recoverable, idempotent, multi-specialist construction procurement engine built for **Amber** via **FastMCP** and **Gemini 3.5 Flash-Lite**. It decomposes plain-English procurement goals into durable SQLite-WAL checkpoints, detects cross-specialist conflicts with verbatim page/footnote citations, gates irreversible external actions behind human approval, and replays multi-day vendor event streams without duplicate execution.

---

## Architecture Overview

```mermaid
flowchart LR
    Client["Kaya Amber / MCP Client"] <-->|"stdio / Streamable HTTP"| MCP["FastMCP Server (mcp_server.py)"]
    MCP <-->|"run / resume / approve / replay"| Conductor["Dynamic Planner + Deterministic Verifier (conductor.py)"]
    Conductor <-->|"Bid, Spec & Schedule Analysis"| Specialists["Specialists (specialists.py)"]
    Conductor <-->|"Durable Checkpoints & Idempotency"| Ledger[("SQLite WAL Ledger (db.py)")]
```

- **`schemas.py`** — Strict Pydantic v2 contracts (`JobState`, `SpecialistResult`, `Conflict`, `PendingAction`, `Citation`, `Telemetry`).
- **`db.py`** — SQLite (WAL mode) persistence for `jobs`, `action_ledger` (SHA-256 idempotency keys), `approvals`, and `events`.
- **`specialists.py`** — Procurement specialists (`run_bid_leveler`, `run_spec_checker`, `run_schedule_risk`, `execute_external_action`) powered by `google-genai` + deterministic Python verification.
- **`conductor.py`** — `AmberConductor` orchestrator with dynamic Gemini planning, mid-job crash recovery, cross-specialist conflict detection, human-in-the-loop gates, and multi-day event replay.
- **`mcp_server.py`** — FastMCP (`amber-conductor`) server exposing 6 structured JSON tools over `stdio` (default) or `--http` (Streamable HTTP).
- **`app.py`** — Dark-accented Streamlit Control Room for live demos, crash injection/recovery, human approval, and ledger inspection.

---

## 1-Command Setup & Run

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure environment (never commit .env)
copy .env.example .env   # On macOS/Linux: cp .env.example .env
# Edit .env and set GEMINI_API_KEY=your_key_here

# 3. Generate synthetic Project Alpha & unseen test case data
python sample_data.py

# 4. Launch the Streamlit Control Room
streamlit run app.py

# 5. (Optional) Start the FastMCP server for Amber
python mcp_server.py          # stdio (default)
python mcp_server.py --http   # Streamable HTTP on 127.0.0.1:8000
```

### MCP Client Configuration Snippet

Connect Amber or any MCP-compatible host to `amber-conductor` using:

```json
{
  "mcpServers": {
    "amber-conductor": {
      "command": "python",
      "args": ["mcp_server.py"],
      "env": {
        "GEMINI_API_KEY": "your_key_here",
        "GEMINI_MODEL": "gemini-3.5-flash-lite"
      }
    }
  }
}
```

### Exposed MCP Tools (`mcp_server.py`)

1. `run_construction_job(job_id, goal, project_dir="data", simulate_crash_at_step=None)`
2. `get_job_status(job_id)`
3. `resolve_human_approval(job_id, action_id, approved)`
4. `replay_project_events(job_id, up_to_day, events_path="data/simulated_events.json")`
5. `call_bid_leveler(bids_dir="data/bids", max_budget=450000.0, required_delivery_date="2027-03-15")`
6. `call_spec_checker(spec_path="data/project_spec.txt", bids_dir="data/bids")`

---

## AI Model, Cost & Latency Benchmarks

- **Model:** `gemini-3.5-flash-lite` via official `google-genai` SDK + deterministic Python verification.
- **Verified End-to-End Run (`verify_step2.py`):**

| Benchmark Case | Scenario | Est. Cost (USD) | Total Latency |
| :--- | :--- | :---: | :---: |
| **Case A** | Switchgear Procurement + Step 1 Crash Recovery + Conflict Detection + Approval + 5-Day Event Replay | **$0.0115** | **22.1s** |
| **Case B** | Late Submittals Chase (`>7 days`, CSV Row Citations + Critical-Path Escalation) | **$0.0009** | **6.3s** |
| **Case C** | Unseen ABB vs. Siemens Bids (Zero-Hardcoding Generalization Test) | **$0.0083** | **14.7s** |

---

## Data Provenance

`sample_data.py` generates synthetic Project Alpha wrapper PDFs and CSVs grounded in **real manufacturer equipment models** — with **zero invented hardware** — alongside an unseen test folder (`data/unseen_test_case/`) to prove zero hardcoded answers:

- **Switchgear & Electrical Distribution:** `Eaton Magnum DS`, `Eaton Metal-Enclosed CSI 26 23 00`, `Schneider Electric Square D Power-Zone 4`, `ABB MNS-SG / SACE Emax 2`, `Siemens Type WL / 3WA3`, `Eaton Pow-R-Way III`
- **HVAC, Fire Protection & Critical Power:** `Trane CenTraVac CVHH`, `Peerless 4AEF10`, `Vertiv Liebert EXL S1`, `Caterpillar 3516C`

---

## Verification

```bash
# Verify end-to-end orchestration (Cases A, B, C)
python verify_step2.py

# Verify FastMCP tool registration & live MCP protocol calls
python verify_mcp.py
```
