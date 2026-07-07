"""
main.py — Stage 7: run the full AutoLedger pipeline end-to-end.

What this does
--------------
Chains the five modules on the sample data:

    ingest (PDF->text) -> extract (Gemini JSON) -> categorize (Gemini/keywords)
    -> reconcile (pandas + rapidfuzz) -> report (xlsx/csv + console summary)

Run:  python main.py
Prereq: python scripts/generate_sample_data.py  (creates the sample dataset)
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

from src.ingest import ingest_invoices
from src.extract import extract_all
from src.categorize import categorize_all
from src.reconcile import load_bank_transactions, reconcile
from src.report import write_reports

ROOT = Path(__file__).resolve().parent
INVOICE_DIR = ROOT / "data" / "invoices"
BANK_CSV = ROOT / "data" / "bank_transactions.csv"
OUTPUT_DIR = ROOT / "output"

logging.basicConfig(level=logging.INFO,
                    format="%(levelname)-7s %(name)s: %(message)s")
logger = logging.getLogger("autoledger")


def run_pipeline(invoice_dir=INVOICE_DIR, bank_csv=BANK_CSV,
                 output_dir=OUTPUT_DIR) -> dict:
    """Full pipeline; returns the report stats dict (used by app.py too)."""
    start = time.time()

    logger.info("[1/5] Ingesting PDFs from %s ...", invoice_dir)
    ingested = ingest_invoices(invoice_dir)
    if not ingested:
        logger.error("No invoices found. Run scripts/generate_sample_data.py first.")
        sys.exit(1)

    logger.info("[2/5] Extracting structured data with Gemini ...")
    extracted = extract_all(ingested)
    if not extracted:
        logger.error("Extraction produced no usable invoices — aborting.")
        sys.exit(1)

    logger.info("[3/5] Categorizing expenses ...")
    categorized = categorize_all(extracted)

    logger.info("[4/5] Reconciling against %s ...", bank_csv)
    bank_df = load_bank_transactions(bank_csv)
    recon = reconcile(categorized, bank_df)

    logger.info("[5/5] Writing reports ...")
    stats = write_reports(recon, output_dir, elapsed_seconds=time.time() - start)
    return stats


if __name__ == "__main__":
    run_pipeline()
