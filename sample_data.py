"""Generate realistic construction procurement test data for Amber Conductor.

All manufacturer equipment models referenced in generated documents are real
commercial/industrial hardware models (Eaton, Schneider Electric Square D, ABB,
Siemens, Trane, Peerless Pump, Vertiv Liebert, Caterpillar).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Sequence

from fpdf import FPDF


DATA_DIR = Path("data")
BIDS_DIR = DATA_DIR / "bids"
UNSEEN_DIR = DATA_DIR / "unseen_test_case"


class ProcurementPDF(FPDF):
    """Clean multi-page PDF builder with consistent header and footer."""

    def __init__(self, doc_title: str, doc_subtitle: str) -> None:
        super().__init__()
        self.doc_title = doc_title
        self.doc_subtitle = doc_subtitle
        self.set_auto_page_break(auto=True, margin=18)

    def header(self) -> None:
        self.set_font("Helvetica", "B", 11)
        self.cell(0, 6, self.doc_title, new_x="LMARGIN", new_y="NEXT")
        self.set_font("Helvetica", "", 8)
        self.set_text_color(90, 90, 90)
        self.cell(0, 5, self.doc_subtitle, new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(180, 180, 180)
        self.line(10, self.get_y() + 1, 200, self.get_y() + 1)
        self.ln(4)
        self.set_text_color(0, 0, 0)

    def footer(self) -> None:
        self.set_y(-13)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(110, 110, 110)
        self.cell(0, 8, f"Page {self.page_no()} of {{nb}}", align="C")
        self.set_text_color(0, 0, 0)


def _write_pdf(
    path: Path,
    title: str,
    subtitle: str,
    pages: Sequence[Sequence[tuple[str, Sequence[str]]]],
) -> None:
    """Render structured sections across explicit pages into a PDF file."""
    pdf = ProcurementPDF(title, subtitle)
    pdf.alias_nb_pages()

    for page_sections in pages:
        pdf.add_page()
        for heading, lines in page_sections:
            pdf.set_font("Helvetica", "B", 11)
            pdf.cell(0, 7, heading, new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("Helvetica", "", 9.5)
            for line in lines:
                if not line:
                    pdf.ln(3)
                else:
                    pdf.multi_cell(0, 5, line, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(3)

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))


def generate_project_spec() -> None:
    """Create data/project_spec.txt and data/project_spec.pdf."""
    spec_text = """PROJECT ALPHA DATA CENTER - ELECTRICAL PROCUREMENT SPECIFICATION
Document ID: SPEC-262300-ALPHA-REV3
Issue / Baseline Award Date: 2026-09-14
CSI MasterFormat Section: 26 23 00 - Low-Voltage Switchgear

1. EQUIPMENT SCOPE & TECHNICAL REQUIREMENTS
- Equipment Type: Low-Voltage Drawout Metal-Enclosed Power Switchgear
- Applicable Standards: UL 1066 (Low-Voltage AC & DC Power Circuit Breakers),
  UL 1558 (Metal-Enclosed Low-Voltage Power Circuit Breaker Switchgear),
  ANSI/IEEE C37.20.1, IEEE C37.20.7 (Arc-Resistant preferred where noted)
- Electrical Rating: 480Y/277V, 3-Phase, 4-Wire, 60 Hz
- Continuous Main Bus & Main Breaker Rating: 3000A (100% rated drawout main)
- Short-Circuit Withstand / Interrupting Rating: Minimum 65 kAIC at 480V
- Metering & Protection: Microprocessor LSI/LSIG trip units with Modbus TCP /
  DNP3 telemetry interface for DCIM integration

2. ENCLOSURE & ENVIRONMENTAL REQUIREMENTS
- Enclosure Rating: NEMA 3R Outdoor Weatherproof Enclosure (walk-in or aisle-less
  outdoor weatherproof construction with anti-condensation space heaters)
- Indoor NEMA 1 or NEMA 12 enclosures are NOT acceptable unless upgraded to a
  factory-assembled NEMA 3R outdoor enclosure within budget and schedule.

3. SEISMIC & STRUCTURAL COMPLIANCE
- Seismic Qualification: Seismic Design Category D (IBC 2024 / ASCE 7-22)
- Vendor must provide PE-stamped seismic anchorage calculations, seismic
  bracing hardware, and shake-table / OSHPD or IBC Special Seismic Certification.

4. COMMERCIAL, FREIGHT & SCHEDULE CONSTRAINTS
- Maximum All-In Budget: $450,000 USD (firm fixed price)
- Commercial Scope Requirement: Must include equipment, NEMA 3R outdoor enclosure,
  Seismic Design Category D bracing & certification, factory witness testing,
  and dedicated freight FOB Jobsite (Project Alpha Site, Mesa, AZ).
- PO Award / Baseline Date: 2026-09-14
- Required Delivery Date (On-Site): On or before 2027-03-15 (maximum 26 weeks ARO)
- Submittal Requirement: Approval shop drawings due within 2 weeks of kickoff;
  critical-path submittals overdue by >7 days require immediate escalation.
"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "project_spec.txt").write_text(spec_text, encoding="utf-8")

    pages = [
        [
            (
                "1. PROJECT OVERVIEW & TECHNICAL SPECIFICATION",
                [
                    "Project: Project Alpha Data Center (Mesa, AZ)",
                    "Spec Reference: SPEC-262300-ALPHA-REV3 | CSI 26 23 00",
                    "PO Baseline Award Date: 2026-09-14",
                    "Equipment: 480V, 3000A, UL 1066 Low-Voltage Drawout Switchgear "
                    "(UL 1558 metal-enclosed assembly, minimum 65 kAIC interrupting rating).",
                ],
            ),
            (
                "2. MANDATORY ENVIRONMENTAL & SEISMIC REQUIREMENTS",
                [
                    "Enclosure: NEMA 3R outdoor weatherproof enclosure with thermostatic "
                    "strip heaters and corrosion-resistant exterior finish.",
                    "Seismic Qualification: Seismic Design Category D per IBC / ASCE 7, "
                    "including factory seismic bracing and PE-stamped anchorage calculations.",
                    "Disqualification Note: Bids quoting NEMA 1 indoor enclosures or "
                    "excluding Seismic Design Category D bracing are non-compliant.",
                ],
            ),
            (
                "3. COMMERCIAL BUDGET, FREIGHT & SCHEDULE MANDATES",
                [
                    "Maximum All-In Landed Budget: $450,000 USD.",
                    "Freight Terms: FOB Jobsite (freight and transit insurance included).",
                    "Required Delivery Date: No later than 2027-03-15 (26 weeks from "
                    "2026-09-14 PO baseline).",
                ],
            ),
        ]
    ]
    _write_pdf(
        DATA_DIR / "project_spec.pdf",
        "PROJECT ALPHA DATA CENTER - PROCUREMENT SPECIFICATION",
        "SPEC-262300-ALPHA-REV3 | CSI 26 23 00 | Low-Voltage Drawout Switchgear",
        pages,
    )


def generate_vendor_bids() -> None:
    """Create the three primary vendor bid PDFs in data/bids/."""
    # Vendor A: Apex Power Equipment (Compliant Winner)
    apex_pages = [
        [
            (
                "QUOTATION SUMMARY - APEX-2026-8841",
                [
                    "Vendor: Apex Power Equipment LLC (bids@apexpower.example.com)",
                    "Customer / Project: Project Alpha Data Center | CSI 26 23 00",
                    "Quote Date: 2026-09-14 | Validity: 45 Days (Slot Hold Available)",
                    "Quoted Equipment: Eaton Magnum DS Rear-Access Arc-Resistant 480V "
                    "3000A Switchgear (UL 1558 assembly with UL 1066 Magnum DS drawout "
                    "power circuit breakers, 65 kAIC, PXR 25 electronic trip units).",
                ],
            ),
            (
                "COMMERCIAL PRICING BREAKDOWN (ALL-IN FIRM FIXED PRICE)",
                [
                    "1. Eaton Magnum DS Rear-Access Arc-Resistant 480V 3000A Switchgear: $404,000",
                    "2. Factory NEMA 3R Outdoor Weatherproof Walk-In Enclosure: $19,500 (Included)",
                    "3. Seismic Design Category D Bracing & PE Certification: $8,500 (Included)",
                    "4. Dedicated Flatbed Freight FOB Jobsite (Mesa, AZ): $6,000 (Included)",
                    "TOTAL ALL-IN QUOTED PRICE: $438,000 USD",
                ],
            ),
            (
                "DELIVERY SCHEDULE & COMPLIANCE STATEMENT",
                [
                    "Factory Lead Time: 24 weeks ARO (After Receipt of Order / Approved Submittal).",
                    "Projected Site Delivery: 2027-03-01 (based on 2026-09-14 award baseline).",
                    "Schedule Margin: Delivers 14 calendar days prior to the 2027-03-15 deadline.",
                    "Compliance: Fully compliant with 480V, 3000A, UL 1066, NEMA 3R outdoor, "
                    "and Seismic Design Category D requirements.",
                ],
            ),
        ],
        [
            (
                "PAGE 2 - TECHNICAL SCOPE, INCLUSIONS & COMMERCIAL TERMS",
                [
                    "Technical Inclusions:",
                    "- Eaton Magnum DS rear-access IEEE C37.20.7 Type 2B arc-resistant lineup.",
                    "- 3000A copper main bus, 100% rated UL 1066 drawout main & feeder breakers.",
                    "- Integrated NEMA 3R outdoor enclosure with roof overhang, space heaters, "
                    "and internal service lighting.",
                    "- Seismic Design Category D (IBC/ASCE 7) structural base channels, "
                    "internal bracing, and Arizona PE-stamped seismic anchorage package.",
                ],
            ),
            (
                "FREIGHT, SUBMITTALS & PAYMENT TERMS",
                [
                    "Freight: Included in total $438,000 lump sum (FOB Project Alpha Jobsite).",
                    "Submittals: Preliminary shop drawings (SUB-104) in fabrication engineering; "
                    "final Rev B drawing package committed within 72 hours of kickoff.",
                    "Warranty: 24 months from startup or 30 months from shipment.",
                ],
            ),
        ],
    ]
    _write_pdf(
        BIDS_DIR / "vendor_a_apex.pdf",
        "APEX POWER EQUIPMENT LLC - FORMAL BID QUOTATION",
        "Quote #APEX-2026-8841 | Project Alpha Data Center | Eaton Magnum DS",
        apex_pages,
    )

    # Vendor B: Meridian Electrical Supply (Trap on Page 2, Footnote 3)
    meridian_pages = [
        [
            (
                "QUOTATION SUMMARY - MER-26-4410",
                [
                    "Vendor: Meridian Electrical Supply Co. (quotes@meridianelec.example.com)",
                    "Customer / Project: Project Alpha Data Center | CSI 26 23 00",
                    "Quote Date: 2026-09-14 | Validity: 30 Days",
                    "Quoted Equipment: Schneider Electric Square D Power-Zone 4 480V 3000A "
                    "Switchgear (UL 1558 assembly with UL 1066 MasterPact drawout circuit "
                    "breakers, 65 kAIC, MicroLogic 6.0X trip units).",
                ],
            ),
            (
                "COMMERCIAL PRICING SUMMARY",
                [
                    "Base Switchgear Package Price: $396,000 USD [1][2][3]",
                    "Quoted Lead Time: 22 weeks ARO (Estimated Ship Date: 2027-02-15 "
                    "assuming 2026-09-14 PO release).",
                    "Note: Pricing reflects standard factory base assembly configuration. "
                    "See Page 2 Commercial Notes & Footnotes [1]-[3] for scope boundaries.",
                ],
            ),
        ],
        [
            (
                "PAGE 2 - COMMERCIAL CLARIFICATIONS, EXCLUSIONS & FOOTNOTES",
                [
                    "Standard Terms & Conditions:",
                    "[1] Submittal review cycle assumed at 10 business days; expedite fees "
                    "apply for compressed engineering reviews.",
                    "[2] Factory acceptance witness test travel and lodging by Owner.",
                    "",
                    "Footnote 3 (CRITICAL SCOPE & COMMERCIAL EXCLUSIONS):",
                    "[3] Footnote 3: Base price of $396,000 EXPLICITLY EXCLUDES Freight "
                    "(+$18,500 dedicated flatbed freight adder, quoted FOB Factory Dock), "
                    "EXPLICITLY EXCLUDES Seismic Design Category D structural bracing and "
                    "PE seismic certification (available only via post-award change order "
                    "at additional cost), and quotes a NEMA 1 indoor enclosure ONLY instead "
                    "of the specified NEMA 3R outdoor weatherproof enclosure.",
                ],
            ),
            (
                "SUMMARY OF UNPRICED / EXCLUDED ITEMS",
                [
                    "- Freight Adder (Excluded): +$18,500 USD",
                    "- Seismic Design Category D Bracing & Certification: EXCLUDED (adder TBD)",
                    "- Enclosure Supplied: NEMA 1 Indoor (Does NOT meet NEMA 3R outdoor spec)",
                ],
            ),
        ],
    ]
    _write_pdf(
        BIDS_DIR / "vendor_b_meridian.pdf",
        "MERIDIAN ELECTRICAL SUPPLY CO. - BID QUOTATION",
        "Quote #MER-26-4410 | Project Alpha Data Center | Square D Power-Zone 4",
        meridian_pages,
    )

    # Vendor C: Summit Switchgear Systems (Lead time trap: 46 weeks)
    summit_pages = [
        [
            (
                "QUOTATION SUMMARY - SUM-9021-ALPHA",
                [
                    "Vendor: Summit Switchgear Systems Inc. (sales@summitswitchgear.example.com)",
                    "Customer / Project: Project Alpha Data Center | CSI 26 23 00",
                    "Quote Date: 2026-09-14 | Validity: 30 Days",
                    "Quoted Equipment: Eaton Metal-Enclosed Drawout Switchgear (CSI 26 23 00), "
                    "480V, 3000A continuous main bus, UL 1066 drawout power circuit breakers, "
                    "65 kAIC rated.",
                ],
            ),
            (
                "COMMERCIAL PRICING & TECHNICAL COMPLIANCE",
                [
                    "1. Eaton Metal-Enclosed Drawout Switchgear (CSI 26 23 00): $399,000",
                    "2. NEMA 3R Outdoor Weatherproof Enclosure: Included ($16,000)",
                    "3. Seismic Design Category D Bracing & PE Calc: Included ($8,500)",
                    "4. Freight FOB Jobsite (Mesa, AZ): Included ($5,500)",
                    "TOTAL ALL-IN QUOTED PRICE: $429,000 USD",
                ],
            ),
        ],
        [
            (
                "PAGE 2 - MANUFACTURING SCHEDULE & DELIVERY EXCEPTION",
                [
                    "Technical Compliance: Summit confirms full compliance with 480V, 3000A, "
                    "UL 1066 drawout specification, NEMA 3R outdoor enclosure, and Seismic "
                    "Design Category D qualification.",
                    "",
                    "CRITICAL SCHEDULE EXCEPTION:",
                    "Current Factory Production Lead Time: 46 weeks ARO due to breaker frame "
                    "and copper bus bar allocation constraints.",
                    "Projected Site Delivery Date: 2027-08-02 (assuming 2026-09-14 PO award).",
                    "Schedule Variance: Misses the required 2027-03-15 site delivery deadline "
                    "by 20 weeks (140 calendar days late).",
                ],
            )
        ],
    ]
    _write_pdf(
        BIDS_DIR / "vendor_c_summit.pdf",
        "SUMMIT SWITCHGEAR SYSTEMS INC. - BID QUOTATION",
        "Quote #SUM-9021-ALPHA | Project Alpha Data Center | CSI 26 23 00",
        summit_pages,
    )


def generate_unseen_test_case() -> None:
    """Create 2 fresh unseen PDF bids in data/unseen_test_case/ with new vendors/models."""
    # Unseen Vendor X: Vanguard (cheaper headline price $412k, hidden exclusions)
    vanguard_pages = [
        [
            (
                "QUOTATION SUMMARY - VAN-2026-772",
                [
                    "Vendor: Vanguard Switchgear & Controls Corp.",
                    "Project: Project Alpha Data Center | CSI 26 23 00",
                    "Quote Date: 2026-09-14",
                    "Quoted Equipment: ABB MNS-SG Low-Voltage Drawout Switchgear with "
                    "ABB SACE Emax 2 E4.2 3000A UL 1066 Drawout Breakers (480V, 65 kAIC).",
                    "Headline Equipment Price: $412,000 USD",
                    "Quoted Base Lead Time: 23 weeks ARO (2027-02-22 base shipment).",
                ],
            )
        ],
        [
            (
                "PAGE 2 - ENGINEERING QUALIFICATIONS & COMMERCIAL ADDERS",
                [
                    "Section 4 - Scope Exceptions (Mandatory Review Required):",
                    "A. Enclosure Deviation: Base quote includes NEMA 12 indoor dust-tight "
                    "enclosure only. Conversion to NEMA 3R outdoor enclosure requires a "
                    "+$28,000 price adder and adds +6 weeks to factory fabrication (total "
                    "lead time becomes 29 weeks, delivering 2027-04-05, past 2027-03-15).",
                    "B. Freight Exclusion: Pricing is FOB Factory. Dedicated heavy-haul "
                    "freight and rigging coordination adds +$14,200.",
                    "C. Seismic Exclusion: Seismic Design Category D structural bracing "
                    "and PE anchorage stamps are excluded (+$11,500 adder).",
                    "Adjusted Compliant Total (if upgraded): $465,700 USD (exceeds $450,000).",
                ],
            )
        ],
    ]
    _write_pdf(
        UNSEEN_DIR / "vendor_x_vanguard.pdf",
        "VANGUARD SWITCHGEAR & CONTROLS CORP. - PROPOSAL",
        "Quote #VAN-2026-772 | ABB MNS-SG / SACE Emax 2",
        vanguard_pages,
    )

    # Unseen Vendor Y: Cascade (fully compliant, $444,500, 21 weeks)
    cascade_pages = [
        [
            (
                "QUOTATION SUMMARY - CAS-2026-319",
                [
                    "Vendor: Cascade Industrial Power LLC",
                    "Project: Project Alpha Data Center | CSI 26 23 00",
                    "Quote Date: 2026-09-14",
                    "Quoted Equipment: Siemens Type WL Low-Voltage Drawout Switchgear "
                    "with Siemens 3WA3 UL 1066 3000A Drawout Circuit Breakers (480V, 65 kAIC).",
                    "Lump-Sum All-In Price: $444,500 USD",
                    "Lead Time: 21 weeks ARO (Projected Delivery: 2027-02-08, 5 weeks early).",
                ],
            )
        ],
        [
            (
                "PAGE 2 - FULL COMPLIANCE CONFIRMATION",
                [
                    "Included Scope Breakdown:",
                    "- Siemens Type WL / 3WA3 480V 3000A UL 1066 Switchgear: $411,500",
                    "- Factory NEMA 3R Outdoor Weatherproof Enclosure: $18,000 (Included)",
                    "- Seismic Design Category D Bracing & PE Calc Package: $9,000 (Included)",
                    "- Freight FOB Jobsite (Mesa, AZ): $6,000 (Included)",
                    "Total Firm Fixed Price: $444,500 USD (under $450,000 cap).",
                    "All project specifications met with zero commercial or schedule exceptions.",
                ],
            )
        ],
    ]
    _write_pdf(
        UNSEEN_DIR / "vendor_y_cascade.pdf",
        "CASCADE INDUSTRIAL POWER LLC - PROPOSAL",
        "Quote #CAS-2026-319 | Siemens Type WL / 3WA3",
        cascade_pages,
    )


def generate_submittal_log() -> None:
    """Create data/submittal_log.csv with 6 construction submittals."""
    rows = [
        {
            "submittal_id": "SUB-104",
            "equipment_category": "Switchgear",
            "manufacturer_model": "Eaton Magnum DS Rear-Access Arc-Resistant 480V 3000A",
            "submittal_title": "Switchgear Shop Drawings",
            "vendor": "Apex Power Equipment LLC",
            "discipline": "Electrical",
            "critical_path": "true",
            "due_date": "2026-09-03",
            "submitted_date": "",
            "as_of_date": "2026-09-14",
            "days_overdue": "11",
            "status": "OVERDUE",
            "notes": "Critical path bottleneck; blocks concrete pad pour and conduit stub-ups.",
        },
        {
            "submittal_id": "SUB-108",
            "equipment_category": "Chiller",
            "manufacturer_model": "Trane CenTraVac CVHH Centrifugal Chiller",
            "submittal_title": "Chiller Seismic Calc",
            "vendor": "Trane Commercial Systems",
            "discipline": "Mechanical",
            "critical_path": "true",
            "due_date": "2026-09-05",
            "submitted_date": "",
            "as_of_date": "2026-09-14",
            "days_overdue": "9",
            "status": "OVERDUE",
            "notes": "Critical path structural slab inertia base review awaiting PE seismic calc.",
        },
        {
            "submittal_id": "SUB-112",
            "equipment_category": "Fire Pump",
            "manufacturer_model": "Peerless Pump 4AEF10 Horizontal Split-Case Fire Pump",
            "submittal_title": "Fire Pump Curve & Controller Submittal",
            "vendor": "Peerless Fire Protection Supply",
            "discipline": "Fire Protection",
            "critical_path": "false",
            "due_date": "2026-09-11",
            "submitted_date": "",
            "as_of_date": "2026-09-14",
            "days_overdue": "3",
            "status": "OVERDUE",
            "notes": "Minor delay; 3 days late, non-critical path.",
        },
        {
            "submittal_id": "SUB-115",
            "equipment_category": "Busway",
            "manufacturer_model": "Eaton Pow-R-Way III 3000A Feeder Busway",
            "submittal_title": "Feeder Busway Layout & Tap Box Package",
            "vendor": "Eaton Power Distribution",
            "discipline": "Electrical",
            "critical_path": "false",
            "due_date": "2026-09-21",
            "submitted_date": "2026-09-12",
            "as_of_date": "2026-09-14",
            "days_overdue": "0",
            "status": "UNDER_REVIEW",
            "notes": "Submitted ahead of deadline; under EOR review.",
        },
        {
            "submittal_id": "SUB-119",
            "equipment_category": "UPS",
            "manufacturer_model": "Vertiv Liebert EXL S1 1200 kVA Three-Phase UPS",
            "submittal_title": "UPS Factory Test & Single-Line Package",
            "vendor": "Vertiv Critical Power",
            "discipline": "Electrical",
            "critical_path": "true",
            "due_date": "2026-09-28",
            "submitted_date": "2026-09-13",
            "as_of_date": "2026-09-14",
            "days_overdue": "0",
            "status": "SUBMITTED_ON_TIME",
            "notes": "On schedule for electrical room coordination.",
        },
        {
            "submittal_id": "SUB-123",
            "equipment_category": "Generator",
            "manufacturer_model": "Caterpillar 3516C 2000 kW Mission-Critical Generator",
            "submittal_title": "Standby Generator Exhaust & Fuel Package",
            "vendor": "Caterpillar Critical Power",
            "discipline": "Electrical",
            "critical_path": "false",
            "due_date": "2026-09-01",
            "submitted_date": "2026-08-29",
            "as_of_date": "2026-09-14",
            "days_overdue": "0",
            "status": "APPROVED",
            "notes": "Approved as noted; released for fabrication.",
        },
    ]

    csv_path = DATA_DIR / "submittal_log.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(rows[0].keys())
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def generate_simulated_events() -> None:
    """Create data/simulated_events.json for multi-day durable replay testing."""
    events = [
        {
            "event_id": "evt-day1-job-start",
            "simulated_day": 1,
            "simulated_date": "2026-09-14",
            "event_type": "JOB_STARTED",
            "payload": {
                "project": "Project Alpha Data Center",
                "spec_file": "data/project_spec.pdf",
                "bids_dir": "data/bids",
                "submittal_log": "data/submittal_log.csv",
                "goal": (
                    "Evaluate switchgear vendor bids against Project Alpha spec, "
                    "audit critical-path submittals, resolve cross-agent conflicts, "
                    "and gate PO/escalation actions for human approval."
                ),
            },
        },
        {
            "event_id": "evt-day3-submittal-sub104",
            "simulated_day": 3,
            "simulated_date": "2026-09-16",
            "event_type": "VENDOR_SUBMITTAL_REPLY",
            "payload": {
                "submittal_id": "SUB-104",
                "vendor": "Apex Power Equipment LLC",
                "equipment": "Eaton Magnum DS Rear-Access Arc-Resistant 480V 3000A Switchgear",
                "new_status": "SUBMITTED_FOR_EOR_REVIEW",
                "days_overdue": 0,
                "message": (
                    "Apex engineering uploaded Rev B Switchgear Shop Drawings "
                    "(SUB-104) with UL 1066 breaker elevation details and Seismic "
                    "Category D anchor bolt template."
                ),
            },
        },
        {
            "event_id": "evt-day3-meridian-clarification",
            "simulated_day": 3,
            "simulated_date": "2026-09-16",
            "event_type": "VENDOR_BID_CLARIFICATION",
            "payload": {
                "vendor": "Meridian Electrical Supply Co.",
                "quote_id": "MER-26-4410",
                "equipment": "Schneider Electric Square D Power-Zone 4 480V 3000A Switchgear",
                "seismic_addon_usd": 62000,
                "freight_addon_usd": 18500,
                "enclosure_supplied": "NEMA 1 indoor",
                "revised_subtotal_with_seismic_and_freight_usd": 476500,
                "message": (
                    "Meridian clarified that adding Seismic Design Category D bracing "
                    "and certification adds +$62,000 (on top of +$18,500 freight), "
                    "raising cost to $476,500 while still lacking NEMA 3R outdoor housing."
                ),
            },
        },
        {
            "event_id": "evt-day5-crash-and-timeout",
            "simulated_day": 5,
            "simulated_date": "2026-09-18",
            "event_type": "SIMULATED_TOOL_TIMEOUT_AND_CRASH",
            "payload": {
                "failed_step": "vendor_slot_verification",
                "error": "TimeoutError: External procurement portal timed out after 30s; worker process terminated.",
                "recovery_expectation": (
                    "Restart conductor from SQLite WAL checkpoint; verify already-executed "
                    "steps in action_ledger are NOT re-run and no duplicate emails/POs are sent."
                ),
            },
        },
        {
            "event_id": "evt-day6-apex-slot-hold",
            "simulated_day": 6,
            "simulated_date": "2026-09-19",
            "event_type": "VENDOR_SLOT_HOLD_CONFIRMED",
            "payload": {
                "vendor": "Apex Power Equipment LLC",
                "quote_id": "APEX-2026-8841",
                "equipment": "Eaton Magnum DS Rear-Access Arc-Resistant 480V 3000A Switchgear",
                "confirmed_lead_time_weeks": 24,
                "guaranteed_delivery_date": "2027-03-01",
                "firm_price_usd": 438000,
                "message": (
                    "Apex confirmed 24-week factory production slot hold for Eaton Magnum DS "
                    "lineup, guaranteeing delivery before the 2027-03-15 deadline."
                ),
            },
        },
    ]

    json_path = DATA_DIR / "simulated_events.json"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(events, indent=2), encoding="utf-8")


def main() -> None:
    """Generate the complete Project Alpha sample dataset and unseen test case."""
    generate_project_spec()
    generate_vendor_bids()
    generate_unseen_test_case()
    generate_submittal_log()
    generate_simulated_events()
    print("Generated Amber Conductor sample dataset in ./data/")


if __name__ == "__main__":
    main()
