"""
categorize.py — Stage 4: assign each invoice an expense category.

What this does
--------------
Given an extracted invoice (vendor + line items), picks ONE category from a
FIXED list using Gemini. The fixed list matters: free-text categories drift
("Software" vs "SaaS" vs "IT subscriptions") and wreck reporting.

Resilience:
  * Gemini's answer is accepted only if it's exactly one of the allowed
    categories (case-insensitive) — anything else triggers one retry.
  * If the API is unavailable or both attempts fail, a keyword-based
    fallback categorizer takes over, so a quota error never stops the run.
"""

from __future__ import annotations

import logging
import os
import time

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

load_dotenv()

CATEGORIES = ["Software", "Rent", "Utilities", "Professional Fees",
              "Marketing", "Travel", "Maintenance", "Other"]

# Keyword fallback: first category whose keyword appears in the invoice text.
# Order matters — more specific buckets first, "Other" as the implicit default.
_KEYWORD_RULES: list[tuple[str, list[str]]] = [
    ("Software", ["software", "saas", "subscription", "license", "crm",
                  "cloud", "it services", "it solutions", "firewall",
                  "managed it"]),
    ("Rent", ["rent", "lease payment", "office suite", "realty"]),
    ("Utilities", ["utility", "electric", "water", "sewer", "power", "gas bill"]),
    ("Professional Fees", ["legal", "attorney", "llp", "accounting",
                           "bookkeeping", "consulting", "advisory", "escrow",
                           "title", "insurance", "brokers", "filing"]),
    ("Marketing", ["marketing", "advertising", "campaign", "listing", "photo",
                   "sign", "print", "banner", "branding"]),
    ("Travel", ["travel", "airfare", "hotel", "flight", "conference", "lodging"]),
    ("Maintenance", ["maintenance", "repair", "hvac", "cleaning", "janitorial",
                     "landscap", "elevator", "roof", "plumbing", "grounds",
                     "property management"]),
]

CATEGORIZE_PROMPT = """You are an expense-coding assistant for a finance team.
Assign ONE category to this invoice. You MUST answer with exactly one of:
{categories}

Respond with the category name ONLY — no punctuation, no explanation.

Invoice:
  Vendor: {vendor}
  Line items: {items}"""


def _keyword_category(text: str) -> str:
    """Deterministic fallback: match keywords against vendor + line items."""
    text = text.lower()
    for category, keywords in _KEYWORD_RULES:
        if any(kw in text for kw in keywords):
            return category
    return "Other"


def _get_model():
    """Reuse extract.py's lazily-created Gemini client (one key, one client)."""
    from src.extract import _get_model as shared
    return shared()


def categorize_invoice(invoice: dict, max_retries: int = 1) -> str:
    """Return a category for one extracted invoice record."""
    items_text = "; ".join(it["description"] for it in invoice.get("line_items", []))
    searchable = f"{invoice.get('vendor_name', '')} {items_text}"

    model = _get_model()
    if model is not None:
        prompt = CATEGORIZE_PROMPT.format(
            categories=", ".join(CATEGORIES),
            vendor=invoice.get("vendor_name", "Unknown"),
            items=items_text or "(none listed)",
        )
        from src.extract import _check_daily_quota, _retry_delay
        for attempt in range(1 + max_retries):
            delay = 1.5
            try:
                answer = model.generate_content(prompt).text.strip().strip(".")
                # accept only an exact (case-insensitive) category name
                for cat in CATEGORIES:
                    if answer.lower() == cat.lower():
                        return cat
                logger.warning("Gemini gave a non-listed category %r (attempt %d)",
                               answer, attempt + 1)
            except Exception as exc:
                logger.warning("Gemini categorize call failed (attempt %d): %s",
                               attempt + 1, str(exc)[:200])
                if _check_daily_quota(exc):
                    break  # daily quota gone — fall back immediately
                delay = _retry_delay(exc)  # honor 429 backoff hints
            if attempt < max_retries:
                time.sleep(delay)

    return _keyword_category(searchable)


BATCH_PROMPT = """You are an expense-coding assistant for a finance team.
Assign ONE category to EACH invoice below. Allowed categories (use exactly
these strings): {categories}

Respond with STRICT JSON only — no markdown, no commentary — mapping each
invoice's number (the leading integer) to its category, e.g. {{"1": "Software"}}.

Invoices:
{invoice_lines}"""


def _categorize_batch(invoices: list[dict], max_retries: int = 1) -> dict[int, str]:
    """One Gemini call for the whole batch (free-tier friendly: 1 call vs N).

    Returns {index: category} for every invoice Gemini coded validly;
    callers fill the gaps with the keyword fallback.
    """
    from src.extract import (_check_daily_quota, _clean_json_text,
                             _get_model, _retry_delay)
    import json

    model = _get_model()
    if model is None or not invoices:
        return {}

    lines = "\n".join(
        f"{i + 1}. Vendor: {inv.get('vendor_name', 'Unknown')} | Items: "
        + ("; ".join(it["description"] for it in inv.get("line_items", []))
           or "(none listed)")
        for i, inv in enumerate(invoices)
    )
    prompt = BATCH_PROMPT.format(categories=", ".join(CATEGORIES),
                                 invoice_lines=lines)
    valid = {c.lower(): c for c in CATEGORIES}

    for attempt in range(1 + max_retries):
        delay = 1.5
        try:
            raw = json.loads(_clean_json_text(model.generate_content(prompt).text))
            return {int(k) - 1: valid[str(v).strip().lower()]
                    for k, v in raw.items()
                    if str(v).strip().lower() in valid}
        except Exception as exc:
            logger.warning("Batch categorize failed (attempt %d): %s",
                           attempt + 1, str(exc)[:200])
            if _check_daily_quota(exc):
                break
            delay = _retry_delay(exc)
        if attempt < max_retries:
            time.sleep(delay)
    return {}


def categorize_all(invoices: list[dict]) -> list[dict]:
    """Add a 'category' key to every invoice record (in place, also returned).

    Strategy: one batched Gemini call for everything, then the keyword
    fallback for any invoice the batch missed or miscoded.
    """
    from_gemini = _categorize_batch(invoices)
    for i, inv in enumerate(invoices):
        items_text = "; ".join(it["description"]
                               for it in inv.get("line_items", []))
        inv["category"] = from_gemini.get(
            i, _keyword_category(f"{inv.get('vendor_name', '')} {items_text}"))
        logger.info("Categorized %s -> %s%s",
                    inv.get("vendor_name", "?"), inv["category"],
                    "" if i in from_gemini else " (keyword fallback)")
    return invoices
