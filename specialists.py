"""Procurement specialist agents and external action executor for Amber Conductor."""

from __future__ import annotations

import csv
import json
import os
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pypdf import PdfReader

from schemas import Citation, SpecialistResult, Telemetry

load_dotenv()

DEFAULT_MODEL = "gemini-3.5-flash-lite"

# Standard pricing per 1M tokens (USD)
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.00),
}


def _get_model_name() -> str:
    return os.getenv("GEMINI_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL


def _get_client() -> genai.Client:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set in environment or .env")
    return genai.Client(api_key=api_key)


def _compute_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_rate, out_rate = _MODEL_PRICING_PER_1M.get(model, (0.30, 2.50))
    return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0, 8)


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _call_llm_json(
    prompt: str,
    response_schema_desc: str,
    *,
    max_retries: int = 5,
    base_delay_s: float = 1.5,
) -> tuple[dict[str, Any], Telemetry]:
    """Call Gemini expecting JSON output with exponential backoff on 429 rate limits."""
    model = _get_model_name()
    client = _get_client()

    full_prompt = (
        f"{prompt}\n\n"
        "Return ONLY valid JSON (no markdown fences, no commentary) matching this schema:\n"
        f"{response_schema_desc}"
    )

    last_exc: Exception | None = None
    t0 = time.perf_counter()

    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model=model,
                contents=full_prompt,
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    response_mime_type="application/json",
                ),
            )
            latency_ms = max(0, int((time.perf_counter() - t0) * 1000))

            usage = getattr(response, "usage_metadata", None)
            input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
            output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
            est_cost_usd = _compute_cost_usd(model, input_tokens, output_tokens)

            raw_text = response.text or "{}"
            parsed = json.loads(_strip_json_fences(raw_text))
            if not isinstance(parsed, dict):
                parsed = {"data": parsed}

            telemetry = Telemetry(
                model=model,
                latency_ms=latency_ms,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                est_cost_usd=est_cost_usd,
            )
            return parsed, telemetry

        except Exception as exc:
            last_exc = exc
            err_str = str(exc).lower()
            is_rate_limit = "429" in err_str or "resource_exhausted" in err_str or "quota" in err_str
            is_transient = is_rate_limit or "503" in err_str or "timeout" in err_str or isinstance(exc, json.JSONDecodeError)
            if not is_transient or attempt == max_retries - 1:
                raise
            delay = base_delay_s * (2**attempt) + random.uniform(0.1, 0.6)
            time.sleep(delay)

    raise RuntimeError(f"LLM call failed after {max_retries} attempts: {last_exc}")


def _extract_pdf_with_pages(pdf_path: Path) -> str:
    """Extract text from a PDF with explicit [Page N] headers."""
    reader = PdfReader(str(pdf_path))
    parts: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        parts.append(f"[Page {idx}]\n{text}")
    return "\n\n".join(parts)


def _read_document_text(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        return _extract_pdf_with_pages(path)
    return path.read_text(encoding="utf-8")


def _resolve_bids_dir(bids_dir: str | Path) -> Path:
    p = Path(bids_dir)
    if p.is_dir():
        pdfs = sorted(p.glob("*.pdf"))
        if pdfs:
            return p
        sub = p / "bids"
        if sub.is_dir() and sorted(sub.glob("*.pdf")):
            return sub
    return p


def _load_all_bid_pdfs(bids_dir: str | Path) -> list[tuple[str, str]]:
    resolved = _resolve_bids_dir(bids_dir)
    pdf_files = sorted(resolved.glob("*.pdf"))
    if not pdf_files:
        raise FileNotFoundError(f"No PDF bid files found in {resolved}")
    return [(pdf.name, _extract_pdf_with_pages(pdf)) for pdf in pdf_files]


def _make_citations(raw_list: list[dict[str, Any]], default_source: str = "document") -> list[Citation]:
    citations: list[Citation] = []
    seen: set[tuple[str, str, str]] = set()
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        source = str(item.get("source") or default_source).strip()
        location = str(item.get("location") or "Page 1").strip()
        quote = str(item.get("quote") or "").strip()
        if not quote:
            continue
        key = (source, location, quote)
        if key not in seen:
            seen.add(key)
            citations.append(Citation(source=source, location=location, quote=quote))
    return citations


# ---------------------------------------------------------------------------
# Specialist 1: Bid Leveler
# ---------------------------------------------------------------------------


def run_bid_leveler(
    bids_dir: str,
    max_budget: float,
    required_delivery_date: str,
) -> SpecialistResult:
    """Extract bid pricing/exclusions via Gemini and compute deterministic all-in rankings."""
    bid_docs = _load_all_bid_pdfs(bids_dir)
    docs_block = "\n\n" + "=" * 60 + "\n\n".join(
        f"FILE: {name}\n{text}" for name, text in bid_docs
    )

    prompt = (
        "You are a senior construction procurement cost engineer.\n"
        "Extract commercial pricing, equipment models, itemized exclusions/adders, and lead times "
        "from EVERY vendor bid PDF below. Never invent vendors, products, or prices.\n"
        "Rules:\n"
        "- base_price: the headline or base quoted price in USD (float).\n"
        "- excluded_adders: ONLY items explicitly EXCLUDED from the base_price or listed as extra-cost "
        "adders (e.g., +$18,500 freight adder, +$28,000 NEMA 3R conversion, +$11,500 seismic adder). "
        "Do NOT double-count items already marked '(Included)' in an all-in total.\n"
        "- unpriced_exclusions: exclusions explicitly stated without a dollar amount (e.g. 'adder TBD').\n"
        "- Every vendor must include exact verbatim quotes and page/footnote locations.\n\n"
        f"DOCUMENTS:{docs_block}"
    )

    schema_desc = """{
  "vendors": [
    {
      "vendor": "exact vendor name",
      "source_file": "filename.pdf",
      "quote_id": "quote number",
      "equipment_model": "exact manufacturer & model quoted",
      "base_price": 0.0,
      "excluded_adders": [
        {
          "item": "description of excluded item",
          "amount_usd": 0.0,
          "location": "Page N, Footnote X or Section Y",
          "quote": "verbatim quote from PDF"
        }
      ],
      "unpriced_exclusions": [
        {
          "item": "description of unpriced exclusion",
          "location": "Page N, Footnote X",
          "quote": "verbatim quote from PDF"
        }
      ],
      "lead_time_weeks": 0,
      "projected_delivery_date": "YYYY-MM-DD or null",
      "citations": [
        {
          "source": "filename.pdf",
          "location": "Page N or Page N, Footnote X",
          "quote": "verbatim quote"
        }
      ]
    }
  ]
}"""

    parsed, telemetry = _call_llm_json(prompt, schema_desc)
    raw_vendors = parsed.get("vendors", [])

    leveled_vendors: list[dict[str, Any]] = []
    all_citations: list[Citation] = []

    for v in raw_vendors:
        source_file = str(v.get("source_file") or "bid.pdf")
        base_price = float(v.get("base_price") or 0.0)
        adders = v.get("excluded_adders") or []
        unpriced = v.get("unpriced_exclusions") or []

        excluded_costs = 0.0
        for adder in adders:
            amt = adder.get("amount_usd")
            if amt is not None:
                excluded_costs += float(amt)

        all_in_cost = round(base_price + excluded_costs, 2)
        has_unpriced = len(unpriced) > 0
        within_budget = (all_in_cost <= float(max_budget)) and (not has_unpriced)

        v_citations = _make_citations(v.get("citations") or [], default_source=source_file)
        for adder in adders:
            if adder.get("quote"):
                v_citations.extend(
                    _make_citations(
                        [
                            {
                                "source": source_file,
                                "location": adder.get("location") or "Page 2",
                                "quote": adder.get("quote"),
                            }
                        ],
                        default_source=source_file,
                    )
                )
        for unp in unpriced:
            if unp.get("quote"):
                v_citations.extend(
                    _make_citations(
                        [
                            {
                                "source": source_file,
                                "location": unp.get("location") or "Page 2",
                                "quote": unp.get("quote"),
                            }
                        ],
                        default_source=source_file,
                    )
                )

        # Deduplicate vendor citations
        dedup_cits = _make_citations([c.model_dump() for c in v_citations], default_source=source_file)
        all_citations.extend(dedup_cits)

        leveled_vendors.append(
            {
                "vendor": v.get("vendor"),
                "source_file": source_file,
                "quote_id": v.get("quote_id"),
                "equipment_model": v.get("equipment_model"),
                "base_price": base_price,
                "excluded_costs": round(excluded_costs, 2),
                "all_in_landed_cost": all_in_cost,
                "excluded_adders": adders,
                "unpriced_exclusions": unpriced,
                "has_unpriced_exclusions": has_unpriced,
                "within_budget": within_budget,
                "budget_delta_usd": round(float(max_budget) - all_in_cost, 2),
                "lead_time_weeks": v.get("lead_time_weeks"),
                "projected_delivery_date": v.get("projected_delivery_date"),
                "citations": [c.model_dump() for c in dedup_cits],
            }
        )

    rank_by_headline = [
        v["vendor"] for v in sorted(leveled_vendors, key=lambda x: x["base_price"])
    ]
    rank_by_all_in = [
        v["vendor"]
        for v in sorted(
            leveled_vendors,
            key=lambda x: (x["has_unpriced_exclusions"], x["all_in_landed_cost"]),
        )
    ]

    cheapest_headline = rank_by_headline[0] if rank_by_headline else None
    cheapest_all_in = rank_by_all_in[0] if rank_by_all_in else None

    summary = (
        f"Leveled {len(leveled_vendors)} bids against ${max_budget:,.0f} budget "
        f"(deadline {required_delivery_date}). "
        f"Cheapest headline: {cheapest_headline}; "
        f"Lowest known all-in landed cost: {cheapest_all_in}."
    )

    all_citations = _make_citations([c.model_dump() for c in all_citations])

    return SpecialistResult(
        agent_name="bid_leveler",
        summary=summary,
        structured_data={
            "max_budget_usd": float(max_budget),
            "required_delivery_date": required_delivery_date,
            "vendors": leveled_vendors,
            "rank_by_headline": rank_by_headline,
            "rank_by_all_in": rank_by_all_in,
            "cheapest_headline_vendor": cheapest_headline,
            "cheapest_all_in_vendor": cheapest_all_in,
        },
        confidence=0.95 if leveled_vendors else 0.4,
        needs_human_review=False if leveled_vendors else True,
        citations=all_citations,
        telemetry=telemetry,
    )


# ---------------------------------------------------------------------------
# Specialist 2: Spec Checker
# ---------------------------------------------------------------------------


def run_spec_checker(spec_path: str, bids_dir: str) -> SpecialistResult:
    """Check every vendor bid against mandatory specification requirements with citations."""
    spec_file = Path(spec_path)
    if not spec_file.exists():
        raise FileNotFoundError(f"Spec file not found: {spec_file}")
    spec_text = _read_document_text(spec_file)
    bid_docs = _load_all_bid_pdfs(bids_dir)

    docs_block = "\n\n" + "=" * 60 + "\n\n".join(
        f"FILE: {name}\n{text}" for name, text in bid_docs
    )

    prompt = (
        "You are a senior electrical & structural compliance engineer.\n"
        "Compare EVERY vendor bid against the Project Specification below.\n"
        "Mandatory requirements to verify for every vendor:\n"
        "1. 480V electrical rating\n"
        "2. 3000A continuous main bus/breaker rating\n"
        "3. UL 1066 drawout power circuit breakers\n"
        "4. NEMA 3R outdoor weatherproof enclosure (NEMA 1 or NEMA 12 indoor is NON_COMPLIANT)\n"
        "5. Seismic Design Category D qualification/bracing/PE cert (excluding it is NON_COMPLIANT)\n"
        "Flag EVERY deviation, substitution, or footnote exclusion with exact page and footnote "
        "citations (e.g., 'Page 2, Footnote 3' or 'Page 2, Section 4') and verbatim quotes.\n"
        "Set status to 'COMPLIANT' only if ALL mandatory requirements are met in base scope, "
        "otherwise 'NON_COMPLIANT'. Never invent vendors or products.\n\n"
        f"PROJECT SPECIFICATION ({spec_file.name}):\n{spec_text}\n\n"
        f"VENDOR BIDS:{docs_block}"
    )

    schema_desc = """{
  "vendors": [
    {
      "vendor": "exact vendor name",
      "source_file": "filename.pdf",
      "equipment_model": "exact quoted model",
      "status": "COMPLIANT or NON_COMPLIANT",
      "deviations": [
        {
          "requirement": "e.g. NEMA 3R Outdoor Enclosure or Seismic Design Category D",
          "issue": "clear explanation of deviation/exclusion",
          "location": "Page N, Footnote X or Section Y",
          "quote": "verbatim quote from PDF"
        }
      ],
      "citations": [
        {
          "source": "filename.pdf",
          "location": "Page N or Page N, Footnote X",
          "quote": "verbatim quote"
        }
      ]
    }
  ]
}"""

    parsed, telemetry = _call_llm_json(prompt, schema_desc)
    raw_vendors = parsed.get("vendors", [])

    checked_vendors: list[dict[str, Any]] = []
    all_citations: list[Citation] = []

    for v in raw_vendors:
        source_file = str(v.get("source_file") or "bid.pdf")
        deviations = v.get("deviations") or []
        raw_status = str(v.get("status") or "").upper()
        status = "NON_COMPLIANT" if (deviations or raw_status == "NON_COMPLIANT") else "COMPLIANT"

        cit_dicts = list(v.get("citations") or [])
        for dev in deviations:
            if dev.get("quote"):
                cit_dicts.append(
                    {
                        "source": source_file,
                        "location": dev.get("location") or "Page 2",
                        "quote": dev.get("quote"),
                    }
                )
        v_citations = _make_citations(cit_dicts, default_source=source_file)
        all_citations.extend(v_citations)

        checked_vendors.append(
            {
                "vendor": v.get("vendor"),
                "source_file": source_file,
                "equipment_model": v.get("equipment_model"),
                "status": status,
                "deviations": deviations,
                "citations": [c.model_dump() for c in v_citations],
            }
        )

    compliant = [v["vendor"] for v in checked_vendors if v["status"] == "COMPLIANT"]
    non_compliant = [v["vendor"] for v in checked_vendors if v["status"] == "NON_COMPLIANT"]

    summary = (
        f"Checked {len(checked_vendors)} bids against {spec_file.name}. "
        f"Compliant: {compliant or 'None'}. Non-compliant: {non_compliant or 'None'}."
    )
    all_citations = _make_citations([c.model_dump() for c in all_citations])

    return SpecialistResult(
        agent_name="spec_checker",
        summary=summary,
        structured_data={
            "spec_file": spec_file.name,
            "vendors": checked_vendors,
            "compliant_vendors": compliant,
            "non_compliant_vendors": non_compliant,
        },
        confidence=0.95 if checked_vendors else 0.4,
        needs_human_review=False if checked_vendors else True,
        citations=all_citations,
        telemetry=telemetry,
    )


# ---------------------------------------------------------------------------
# Specialist 3: Schedule Risk (Bids & Submittals)
# ---------------------------------------------------------------------------


def _run_schedule_risk_bids(data_dir: str, required_delivery_date: str) -> SpecialistResult:
    bid_docs = _load_all_bid_pdfs(data_dir)
    docs_block = "\n\n" + "=" * 60 + "\n\n".join(
        f"FILE: {name}\n{text}" for name, text in bid_docs
    )

    prompt = (
        "You are a construction schedule & logistics analyst.\n"
        "Extract each vendor's quote/award baseline date, factory lead time in weeks (both base and "
        "any upgraded/compliant configuration if noted), and projected site delivery date (YYYY-MM-DD) "
        "from the bid PDFs below, with verbatim quotes and page numbers.\n\n"
        f"Required On-Site Delivery Date: {required_delivery_date}\n\n"
        f"VENDOR BIDS:{docs_block}"
    )

    schema_desc = """{
  "vendors": [
    {
      "vendor": "exact vendor name",
      "source_file": "filename.pdf",
      "baseline_award_date": "YYYY-MM-DD",
      "lead_time_weeks": 0,
      "compliant_upgrade_lead_time_weeks": null,
      "projected_delivery_date": "YYYY-MM-DD or null",
      "compliant_upgrade_delivery_date": null,
      "citations": [
        {
          "source": "filename.pdf",
          "location": "Page N",
          "quote": "verbatim quote"
        }
      ]
    }
  ]
}"""

    parsed, telemetry = _call_llm_json(prompt, schema_desc)
    req_dt = datetime.strptime(required_delivery_date, "%Y-%m-%d").date()

    assessed_vendors: list[dict[str, Any]] = []
    all_citations: list[Citation] = []
    late_vendors: list[str] = []

    for v in parsed.get("vendors", []):
        source_file = str(v.get("source_file") or "bid.pdf")
        base_str = v.get("baseline_award_date") or "2026-09-14"
        try:
            base_dt = datetime.strptime(base_str, "%Y-%m-%d").date()
        except ValueError:
            base_dt = datetime.strptime("2026-09-14", "%Y-%m-%d").date()

        max_weeks = (req_dt - base_dt).days / 7.0
        lead_weeks = float(v.get("lead_time_weeks") or 0)
        upgrade_weeks = v.get("compliant_upgrade_lead_time_weeks")
        effective_weeks = float(upgrade_weeks) if upgrade_weeks is not None else lead_weeks

        proj_str = v.get("compliant_upgrade_delivery_date") or v.get("projected_delivery_date")
        days_late = 0
        if proj_str:
            try:
                proj_dt = datetime.strptime(str(proj_str), "%Y-%m-%d").date()
                days_late = (proj_dt - req_dt).days
            except ValueError:
                days_late = int(round((effective_weeks - max_weeks) * 7))
        else:
            days_late = int(round((effective_weeks - max_weeks) * 7))

        on_time = (days_late <= 0) and (effective_weeks <= max_weeks)
        if not on_time:
            late_vendors.append(str(v.get("vendor")))

        v_cits = _make_citations(v.get("citations") or [], default_source=source_file)
        all_citations.extend(v_cits)

        assessed_vendors.append(
            {
                "vendor": v.get("vendor"),
                "source_file": source_file,
                "lead_time_weeks": lead_weeks,
                "effective_lead_time_weeks": effective_weeks,
                "projected_delivery_date": proj_str,
                "required_delivery_date": required_delivery_date,
                "on_time": on_time,
                "days_late": max(0, days_late),
                "weeks_late": round(max(0.0, days_late / 7.0), 1),
                "risk_level": "HIGH" if not on_time else "LOW",
                "citations": [c.model_dump() for c in v_cits],
            }
        )

    summary = (
        f"Evaluated {len(assessed_vendors)} vendor delivery schedules against "
        f"{required_delivery_date}. Late/at-risk vendors: {late_vendors or 'None'}."
    )
    all_citations = _make_citations([c.model_dump() for c in all_citations])

    return SpecialistResult(
        agent_name="schedule_risk_bids",
        summary=summary,
        structured_data={
            "mode": "bids",
            "required_delivery_date": required_delivery_date,
            "vendors": assessed_vendors,
            "late_vendors": late_vendors,
        },
        confidence=0.95 if assessed_vendors else 0.4,
        needs_human_review=False if assessed_vendors else True,
        citations=all_citations,
        telemetry=telemetry,
    )


def _run_schedule_risk_submittals(data_dir: str) -> SpecialistResult:
    t0 = time.perf_counter()
    p = Path(data_dir)
    csv_path = p if p.is_file() else p / "submittal_log.csv"
    if not csv_path.exists():
        raise FileNotFoundError(f"Submittal log not found: {csv_path}")

    flagged_submittals: list[dict[str, Any]] = []
    critical_path_risks: list[dict[str, Any]] = []
    all_submittals: list[dict[str, Any]] = []
    citations: list[Citation] = []

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row_num, row in enumerate(reader, start=2):
            sub_id = (row.get("submittal_id") or "").strip()
            vendor = (row.get("vendor") or "").strip()
            title = (row.get("submittal_title") or "").strip()
            equip = (row.get("equipment_category") or "").strip()
            crit = (row.get("critical_path") or "").strip().lower() == "true"
            days_overdue = int(row.get("days_overdue") or 0)
            status = (row.get("status") or "").strip()
            notes = (row.get("notes") or "").strip()

            entry = {
                "row_number": row_num,
                "submittal_id": sub_id,
                "equipment_category": equip,
                "submittal_title": title,
                "vendor": vendor,
                "critical_path": crit,
                "due_date": (row.get("due_date") or "").strip(),
                "as_of_date": (row.get("as_of_date") or "").strip(),
                "days_overdue": days_overdue,
                "status": status,
                "notes": notes,
            }
            all_submittals.append(entry)

            if days_overdue > 7:
                quote = (
                    f"{sub_id} | {title} | {vendor} | critical_path={row.get('critical_path')} | "
                    f"due_date={row.get('due_date')} | days_overdue={days_overdue} | "
                    f"status={status} | notes={notes}"
                )
                cit = Citation(
                    source=csv_path.name,
                    location=f"Row {row_num}",
                    quote=quote,
                )
                citations.append(cit)
                flagged_submittals.append(entry)
                if crit:
                    critical_path_risks.append(entry)

    latency_ms = max(0, int((time.perf_counter() - t0) * 1000))
    flagged_ids = [s["submittal_id"] for s in flagged_submittals]
    crit_ids = [s["submittal_id"] for s in critical_path_risks]

    summary = (
        f"Audited {len(all_submittals)} submittals in {csv_path.name}. "
        f"Flagged {len(flagged_submittals)} submittals >7 days late ({flagged_ids}); "
        f"critical-path schedule risks: {crit_ids}."
    )

    return SpecialistResult(
        agent_name="schedule_risk_submittals",
        summary=summary,
        structured_data={
            "mode": "submittals",
            "csv_file": csv_path.name,
            "total_submittals": len(all_submittals),
            "flagged_submittals": flagged_submittals,
            "flagged_ids": flagged_ids,
            "critical_path_risk_ids": crit_ids,
            "all_submittals": all_submittals,
        },
        confidence=0.98,
        needs_human_review=False,
        citations=citations,
        telemetry=Telemetry(
            model="deterministic-csv",
            latency_ms=latency_ms,
            input_tokens=0,
            output_tokens=0,
            est_cost_usd=0.0,
        ),
    )


def run_schedule_risk(
    data_dir: str,
    required_delivery_date: str,
    mode: str = "bids",
) -> SpecialistResult:
    """Assess schedule risk for either vendor bids ('bids') or submittal logs ('submittals')."""
    if mode == "submittals":
        return _run_schedule_risk_submittals(data_dir)
    if mode == "bids":
        return _run_schedule_risk_bids(data_dir, required_delivery_date)
    raise ValueError(f"Unsupported schedule_risk mode: {mode!r}")


# ---------------------------------------------------------------------------
# Specialist 4: External Action Executor (Only runs after human approval)
# ---------------------------------------------------------------------------


def execute_external_action(
    action_type: str,
    target: str,
    payload: dict[str, Any],
    data_dir: str,
) -> dict[str, Any]:
    """Simulate an approved external action (vendor email/PO or submittal log update)."""
    data_path = Path(data_dir)
    data_path.mkdir(parents=True, exist_ok=True)
    executed_at = datetime.now(timezone.utc).isoformat()

    if action_type in {"SEND_VENDOR_EMAIL", "ISSUE_PO"}:
        log_path = data_path / "sent_emails_log.json"
        if log_path.exists():
            try:
                entries = json.loads(log_path.read_text(encoding="utf-8"))
                if not isinstance(entries, list):
                    entries = []
            except json.JSONDecodeError:
                entries = []
        else:
            entries = []

        record = {
            "action_type": action_type,
            "target": target,
            "payload": payload,
            "executed_at": executed_at,
        }
        entries.append(record)
        log_path.write_text(json.dumps(entries, indent=2), encoding="utf-8")
        return {
            "status": "EXECUTED",
            "action_type": action_type,
            "target": target,
            "log_path": str(log_path),
            "executed_at": executed_at,
        }

    if action_type == "UPDATE_SUBMITTAL_LOG":
        csv_path = data_path / "submittal_log.csv"
        if not csv_path.exists():
            raise FileNotFoundError(f"Cannot update missing CSV: {csv_path}")
        submittal_id = payload.get("submittal_id") or target
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            fieldnames = list(reader.fieldnames or [])
            rows = list(reader)

        updated = False
        for row in rows:
            if row.get("submittal_id") == submittal_id:
                for k, v in payload.items():
                    if k in row and k != "submittal_id":
                        row[k] = str(v)
                updated = True

        with csv_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

        return {
            "status": "EXECUTED",
            "action_type": action_type,
            "target": target,
            "updated": updated,
            "csv_path": str(csv_path),
            "executed_at": executed_at,
        }

    raise ValueError(f"Unsupported external action_type: {action_type!r}")
