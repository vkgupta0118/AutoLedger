"""
ingest.py — Stage 2: PDF -> raw text.

What this does
--------------
Reads every PDF in a folder with pdfplumber and returns a list of
{"filename": ..., "raw_text": ...} dicts. That's it — extraction of *meaning*
from the text is the next stage's job (extract.py). Keeping ingestion dumb and
separate means you can later swap in OCR (for scanned invoices) or an email
inbox source without touching the rest of the pipeline.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pdfplumber

logger = logging.getLogger(__name__)


def ingest_invoices(invoice_dir: str | Path) -> list[dict]:
    """Read all PDFs in `invoice_dir`; return [{"filename", "raw_text"}, ...].

    Files that can't be opened or contain no extractable text are skipped
    with a warning rather than crashing the whole run.
    """
    invoice_dir = Path(invoice_dir)
    results: list[dict] = []

    pdf_paths = sorted(invoice_dir.glob("*.pdf"))
    if not pdf_paths:
        logger.warning("No PDF files found in %s", invoice_dir)
        return results

    for path in pdf_paths:
        try:
            with pdfplumber.open(path) as pdf:
                # join text from all pages (invoices are usually 1 page,
                # but multi-page statements shouldn't break us)
                text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        except Exception as exc:  # corrupt/locked file — skip, don't crash
            logger.warning("Could not read %s: %s", path.name, exc)
            continue

        if not text.strip():
            logger.warning("No extractable text in %s (scanned image? needs OCR)",
                           path.name)
            continue

        results.append({"filename": path.name, "raw_text": text})

    logger.info("Ingested %d of %d PDFs from %s",
                len(results), len(pdf_paths), invoice_dir)
    return results
