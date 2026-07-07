"""
generate_sample_data.py — creates the demo dataset for AutoLedger.

What this does
--------------
Generates 18 realistic fake invoice PDFs (finance / real-estate flavored vendors)
into data/invoices/, and a matching data/bank_transactions.csv designed so the
reconciliation stage has real cases to flag:

  * 12 invoices  -> paid exactly (near-matching payee text, a few days later)
  *  2 invoices  -> paid with a SMALL AMOUNT DISCREPANCY (short-paid / overpaid)
  *  4 invoices  -> left UNPAID (no bank transaction at all)
  *  2 bank debits -> have NO matching invoice ("orphan" transactions)

Everything is seeded, so re-running produces the same dataset (nice for demos).

Run:  python scripts/generate_sample_data.py
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

from fpdf import FPDF

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
random.seed(42)  # deterministic output

ROOT = Path(__file__).resolve().parents[1]
INVOICE_DIR = ROOT / "data" / "invoices"
BANK_CSV = ROOT / "data" / "bank_transactions.csv"

COMPANY = {  # the fictional company being billed ("Bill To" on every invoice)
    "name": "Integrow Asset Management LLC",
    "addr1": "1200 Harborview Plaza, Suite 850",
    "addr2": "Charlotte, NC 28202",
}

# Each vendor: display name, address lines, the *bank statement* payee text
# (deliberately abbreviated/uppercased so matching requires fuzzy logic),
# and the kind of line items it bills for.
VENDORS = [
    {
        "name": "Sterling Property Management LLC",
        "addr": ("450 Commerce Ave", "Charlotte, NC 28203"),
        "payee": "STERLING PROP MGMT ACH",
        "items": [("Monthly property management fee - Harborview", 2450.00),
                  ("Tenant screening services (3 units)", 285.00)],
    },
    {
        "name": "Hartwell & Grange Legal LLP",
        "addr": ("18 Meridian Tower, Floor 22", "Charlotte, NC 28202"),
        "payee": "HARTWELL GRANGE LLP PMT",
        "items": [("Lease agreement review - 12.5 hrs @ $320/hr", 4000.00),
                  ("Regulatory filing preparation", 750.00)],
    },
    {
        "name": "CloudLedger Software Inc.",
        "addr": ("PO Box 91011", "Austin, TX 78701"),
        "payee": "CLOUDLEDGER SW SUBSCR",
        "items": [("CloudLedger Pro - annual subscription (10 seats)", 3588.00)],
    },
    {
        "name": "Apex HVAC & Mechanical Services",
        "addr": ("77 Industrial Loop Rd", "Concord, NC 28025"),
        "payee": "APEX HVAC MECH SVC",
        "items": [("Quarterly HVAC preventive maintenance", 1150.00),
                  ("Replacement air filters (24 units)", 336.00)],
    },
    {
        "name": "Metro Power & Water Utility",
        "addr": ("Utility Payments Center, PO Box 300", "Charlotte, NC 28201"),
        "payee": "METRO PWR WATER UTIL",
        "items": [("Commercial electricity - Harborview Plaza", 1876.40),
                  ("Water & sewer service", 412.30)],
    },
    {
        "name": "BrightSpace Marketing Group",
        "addr": ("2200 Innovation Dr, Suite 40", "Raleigh, NC 27606"),
        "payee": "BRIGHTSPACE MKTG GRP",
        "items": [("Property listing campaign - digital ads", 2200.00),
                  ("Drone photography package (2 properties)", 890.00)],
    },
    {
        "name": "Keystone Title & Escrow Services",
        "addr": ("910 Fairmont Blvd", "Charlotte, NC 28204"),
        "payee": "KEYSTONE TITLE ESCROW",
        "items": [("Title search - 1420 Brookline Ave", 425.00),
                  ("Escrow administration fee", 350.00)],
    },
    {
        "name": "Summit Elevator Company",
        "addr": ("35 Gateway Park", "Greensboro, NC 27409"),
        "payee": "SUMMIT ELEVATOR CO",
        "items": [("Monthly elevator maintenance contract", 680.00)],
    },
    {
        "name": "UrbanEdge Landscaping & Grounds",
        "addr": ("1580 Greenway Ct", "Matthews, NC 28105"),
        "payee": "URBANEDGE LNDSCP",
        "items": [("Grounds maintenance - June", 1340.00),
                  ("Irrigation system repair", 475.00)],
    },
    {
        "name": "SecureNet IT Solutions",
        "addr": ("400 Techpointe Way, Suite 210", "Charlotte, NC 28206"),
        "payee": "SECURENET IT SOL",
        "items": [("Managed IT services - monthly", 1950.00),
                  ("Firewall license renewal", 540.00)],
    },
    {
        "name": "Cornerstone Insurance Brokers",
        "addr": ("6 Colonial Square", "Charlotte, NC 28207"),
        "payee": "CORNERSTONE INS BRK",
        "items": [("Commercial property insurance - Q3 premium", 5240.00)],
    },
    {
        "name": "Pinnacle Accounting Advisors",
        "addr": ("300 Ledger Lane, Suite 12", "Charlotte, NC 28202"),
        "payee": "PINNACLE ACCTG ADV",
        "items": [("Monthly bookkeeping & close", 1600.00),
                  ("Sales tax filing (2 states)", 300.00)],
    },
    {
        "name": "Riverstone Facility Cleaning Co.",
        "addr": ("88 Service Rd East", "Charlotte, NC 28208"),
        "payee": "RIVERSTONE FAC CLEAN",
        "items": [("Janitorial services - common areas (monthly)", 980.00)],
    },
    {
        "name": "Trellis CRM Technologies",
        "addr": ("PO Box 4457", "San Mateo, CA 94402"),
        "payee": "TRELLIS CRM TECH",
        "items": [("Trellis CRM - Team plan (monthly)", 349.00)],
    },
    {
        "name": "Beacon Travel Partners",
        "addr": ("52 Skyway Blvd", "Charlotte, NC 28214"),
        "payee": "BEACON TRAVEL PTNRS",
        "items": [("Airfare - investor conference, Chicago (2 pax)", 1128.00),
                  ("Hotel - 3 nights, conference block", 927.00)],
    },
    {
        "name": "Granite Roof & Exterior Repair",
        "addr": ("14 Quarry Rd", "Gastonia, NC 28052"),
        "payee": "GRANITE ROOF EXT RPR",
        "items": [("Roof leak repair - Building C", 2875.00)],
    },
    {
        "name": "Fairway Office Realty LP",
        "addr": ("500 Fairway Center", "Charlotte, NC 28277"),
        "payee": "FAIRWAY OFC REALTY",
        "items": [("Office rent - Suite 850 (monthly)", 6800.00)],
    },
    {
        "name": "Lumen Sign & Print Studio",
        "addr": ("221 Craft District Ln", "Charlotte, NC 28205"),
        "payee": "LUMEN SIGN PRINT",
        "items": [("Leasing banners & window decals (3 sites)", 745.00),
                  ("Business cards - 4 agents", 96.00)],
    },
]

TAX_RATE = 0.0  # keep totals clean; services often untaxed — simpler demo math

# Reconciliation scenario assignment (indices into VENDORS / invoice list):
PAID_EXACT = list(range(0, 12))       # 12 invoices paid to the cent
PAID_DISCREPANCY = [12, 13]           # 2 paid with a small amount difference
UNPAID = [14, 15, 16, 17]             # 4 never paid
# plus 2 orphan bank debits appended at the end (no invoice at all)

ORPHAN_TXNS = [
    ("BANK SERVICE CHARGE - ANALYSIS FEE", 125.00),
    ("AMEX EPAYMENT - CORPORATE CARD", 3412.77),
]


# ---------------------------------------------------------------------------
# Invoice PDF rendering
# ---------------------------------------------------------------------------
class InvoicePDF(FPDF):
    """Small helper around fpdf2 for a clean, realistic single-page invoice."""

    def render(self, inv: dict) -> None:
        self.add_page()
        self.set_auto_page_break(auto=True, margin=15)

        # --- Vendor header -------------------------------------------------
        self.set_font("helvetica", "B", 16)
        self.cell(0, 8, inv["vendor"], new_x="LMARGIN", new_y="NEXT")
        self.set_font("helvetica", "", 9)
        self.set_text_color(90, 90, 90)
        for line in inv["vendor_addr"]:
            self.cell(0, 4.5, line, new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)

        # --- Big INVOICE title + metadata block -----------------------------
        self.ln(6)
        self.set_font("helvetica", "B", 22)
        self.cell(0, 10, "INVOICE", new_x="LMARGIN", new_y="NEXT")
        self.set_font("helvetica", "", 10)
        self.ln(2)
        meta = [
            ("Invoice Number:", inv["number"]),
            ("Invoice Date:", inv["date"].strftime("%B %d, %Y")),
            ("Due Date:", inv["due"].strftime("%B %d, %Y")),
            ("Payment Terms:", "Net 30"),
        ]
        for label, value in meta:
            self.set_font("helvetica", "B", 10)
            self.cell(38, 6, label)
            self.set_font("helvetica", "", 10)
            self.cell(0, 6, value, new_x="LMARGIN", new_y="NEXT")

        # --- Bill To ---------------------------------------------------------
        self.ln(4)
        self.set_font("helvetica", "B", 10)
        self.cell(0, 6, "Bill To:", new_x="LMARGIN", new_y="NEXT")
        self.set_font("helvetica", "", 10)
        for line in (COMPANY["name"], COMPANY["addr1"], COMPANY["addr2"]):
            self.cell(0, 5, line, new_x="LMARGIN", new_y="NEXT")

        # --- Line items table ------------------------------------------------
        self.ln(6)
        self.set_font("helvetica", "B", 10)
        self.set_fill_color(235, 238, 245)
        self.cell(130, 8, "Description", border=1, fill=True)
        self.cell(0, 8, "Amount (USD)", border=1, fill=True,
                  align="R", new_x="LMARGIN", new_y="NEXT")
        self.set_font("helvetica", "", 10)
        for desc, amount in inv["items"]:
            self.cell(130, 8, desc, border=1)
            self.cell(0, 8, f"{amount:,.2f}", border=1,
                      align="R", new_x="LMARGIN", new_y="NEXT")

        # --- Totals ----------------------------------------------------------
        subtotal = sum(a for _, a in inv["items"])
        tax = round(subtotal * TAX_RATE, 2)
        total = round(subtotal + tax, 2)
        self.set_font("helvetica", "", 10)
        self.cell(130, 8, "Subtotal", align="R")
        self.cell(0, 8, f"{subtotal:,.2f}", border=1,
                  align="R", new_x="LMARGIN", new_y="NEXT")
        self.cell(130, 8, "Tax", align="R")
        self.cell(0, 8, f"{tax:,.2f}", border=1,
                  align="R", new_x="LMARGIN", new_y="NEXT")
        self.set_font("helvetica", "B", 11)
        self.cell(130, 9, "TOTAL DUE (USD)", align="R")
        self.cell(0, 9, f"{total:,.2f}", border=1,
                  align="R", new_x="LMARGIN", new_y="NEXT")

        # --- Footer ----------------------------------------------------------
        self.ln(8)
        self.set_font("helvetica", "I", 9)
        self.set_text_color(110, 110, 110)
        self.multi_cell(0, 5, "Please remit payment by the due date. "
                              "Make checks payable to " + inv["vendor"] + ".")


# ---------------------------------------------------------------------------
# Dataset builders
# ---------------------------------------------------------------------------
def build_invoices() -> list[dict]:
    """Create the in-memory invoice records (one per vendor)."""
    invoices = []
    base = date(2025, 6, 2)  # invoices spread across ~4 weeks of June 2025
    for i, v in enumerate(VENDORS):
        inv_date = base + timedelta(days=random.randint(0, 26))
        invoices.append({
            "vendor": v["name"],
            "vendor_addr": v["addr"],
            "payee": v["payee"],
            "number": f"INV-2025-{1001 + i}",
            "date": inv_date,
            "due": inv_date + timedelta(days=30),
            "items": v["items"],
            "total": round(sum(a for _, a in v["items"]), 2),
        })
    return invoices


def write_invoice_pdfs(invoices: list[dict]) -> None:
    INVOICE_DIR.mkdir(parents=True, exist_ok=True)
    for inv in invoices:
        pdf = InvoicePDF()
        pdf.render(inv)
        out = INVOICE_DIR / f"{inv['number']}_{inv['vendor'].split()[0].lower()}.pdf"
        pdf.output(str(out))
    print(f"  wrote {len(invoices)} invoice PDFs -> {INVOICE_DIR}")


def write_bank_csv(invoices: list[dict]) -> None:
    """Build the bank feed implementing the matched/discrepant/unpaid/orphan mix."""
    rows = []

    def add_txn(txn_date: date, description: str, amount: float) -> None:
        rows.append({
            "txn_id": f"TXN-{9000 + len(rows) + 1}",
            "date": txn_date.isoformat(),
            "description": description,
            "amount": f"{amount:.2f}",   # positive = money leaving the account
        })

    for idx in PAID_EXACT:
        inv = invoices[idx]
        pay_date = inv["date"] + timedelta(days=random.randint(2, 9))
        add_txn(pay_date, inv["payee"], inv["total"])

    for j, idx in enumerate(PAID_DISCREPANCY):
        inv = invoices[idx]
        pay_date = inv["date"] + timedelta(days=random.randint(2, 9))
        # small, realistic discrepancies: a short-pay and a fat-finger overpay
        delta = -35.00 if j == 0 else +18.90
        add_txn(pay_date, inv["payee"], round(inv["total"] + delta, 2))

    for desc, amount in ORPHAN_TXNS:
        add_txn(date(2025, 6, 20) + timedelta(days=len(rows) % 5), desc, amount)

    rows.sort(key=lambda r: r["date"])  # bank feeds arrive date-ordered
    BANK_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(BANK_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["txn_id", "date", "description", "amount"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"  wrote {len(rows)} bank transactions -> {BANK_CSV}")


def main() -> None:
    print("Generating AutoLedger sample dataset...")
    invoices = build_invoices()
    write_invoice_pdfs(invoices)
    write_bank_csv(invoices)
    unpaid = [invoices[i]["number"] for i in UNPAID]
    disc = [invoices[i]["number"] for i in PAID_DISCREPANCY]
    print(f"  scenario: 12 paid exactly, 2 discrepancies ({', '.join(disc)}), "
          f"4 unpaid ({', '.join(unpaid)}), 2 orphan bank debits")
    print("Done.")


if __name__ == "__main__":
    main()
