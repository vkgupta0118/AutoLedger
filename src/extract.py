"""
extract.py — Stage 3: raw invoice text -> structured data (Gemini).

What this does
--------------
For each invoice's raw text, asks Google Gemini for STRICT JSON with the fields
a ledger needs: vendor_name, invoice_number, invoice_date, due_date,
total_amount, currency, line_items[]. Parsing is defensive:

  * the prompt demands JSON only, and we still strip ``` fences if they appear
  * malformed JSON -> retry the API call once -> then skip that invoice and log it
  * numbers arrive as "4,750.00" sometimes -> normalized to float

If no GEMINI_API_KEY is configured (or the client can't be created), we fall
back to a small regex-based offline parser so the demo pipeline still runs
end-to-end — a warning is logged so it's obvious which mode you're in.

Reusable: `extract_invoice_fields(raw_text)` works on any invoice text, not
just our generated samples.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

load_dotenv()  # pick up GEMINI_API_KEY / GEMINI_MODEL from .env

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")

REQUIRED_FIELDS = ["vendor_name", "invoice_number", "invoice_date", "due_date",
                   "total_amount", "currency", "line_items"]

EXTRACTION_PROMPT = """You are an accounts-payable data extraction engine.
Extract the following fields from the invoice text below and respond with
STRICT JSON only — no markdown, no code fences, no commentary.

Required JSON schema:
{{
  "vendor_name": string,            // the company ISSUING the invoice (not the bill-to)
  "invoice_number": string,
  "invoice_date": "YYYY-MM-DD",
  "due_date": "YYYY-MM-DD",
  "total_amount": number,           // grand total due, numeric, no currency symbol
  "currency": string,               // ISO code, e.g. "USD"
  "line_items": [
    {{"description": string, "amount": number}}
  ]
}}

If a field is missing in the text, use null. Dates must be ISO YYYY-MM-DD.

INVOICE TEXT:
---
{invoice_text}
---"""


# ---------------------------------------------------------------------------
# Gemini client (created lazily, once)
# ---------------------------------------------------------------------------
_model = None
_gemini_unavailable = False
_forced_offline = False


def force_offline(flag: bool = True) -> None:
    """Skip Gemini entirely (drives the app's "Offline mode" toggle).

    categorize.py shares _get_model(), so forcing here covers both stages.
    """
    global _forced_offline
    _forced_offline = flag
    if flag:
        logger.info("Gemini forced OFFLINE — deterministic fallbacks in use.")


def gemini_configured() -> bool:
    """True if a real-looking API key is present in the environment."""
    key = os.getenv("GEMINI_API_KEY", "").strip()
    return bool(key) and key != "your_api_key_here"


def _get_model():
    """Create the Gemini model client once; return None if unavailable."""
    global _model, _gemini_unavailable
    if _forced_offline or _gemini_unavailable:  # toggle / circuit breaker
        return None
    if _model is not None:
        return _model
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or api_key == "your_api_key_here":
        logger.warning("GEMINI_API_KEY not set — extract.py will use the "
                       "OFFLINE fallback parser. Add your free key to .env "
                       "for real AI extraction.")
        _gemini_unavailable = True
        return None
    try:
        import google.generativeai as genai
        genai.configure(api_key=api_key)
        _model = genai.GenerativeModel(GEMINI_MODEL)
    except Exception as exc:
        logger.warning("Could not initialise Gemini client (%s) — using "
                       "OFFLINE fallback parser.", exc)
        _gemini_unavailable = True
    return _model


# ---------------------------------------------------------------------------
# JSON parsing helpers
# ---------------------------------------------------------------------------
def _clean_json_text(text: str) -> str:
    """Strip markdown fences / stray text around the JSON object."""
    text = text.strip()
    # remove ```json ... ``` fences if the model added them anyway
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    # keep only the outermost {...} block if there is leading/trailing prose
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start:end + 1]
    return text


def _to_float(value) -> float | None:
    """'4,750.00' / '$4750' / 4750 -> 4750.0 (None if hopeless)."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = re.sub(r"[^0-9.\-]", "", str(value))
    try:
        return float(cleaned)
    except ValueError:
        return None


def _retry_delay(exc: Exception, default: float = 1.5) -> float:
    """How long to wait before retrying a failed Gemini call.

    Free-tier rate limits (429 RESOURCE_EXHAUSTED) tell us how long to back
    off ("Please retry in 20.07s") — honor that instead of a fixed 1.5s,
    otherwise the retry fails too and we fall back needlessly.
    """
    msg = str(exc)
    if "429" in msg or "quota" in msg.lower() or "exhausted" in msg.lower():
        m = re.search(r"retry in (\d+(?:\.\d+)?)", msg, flags=re.IGNORECASE)
        return min(float(m.group(1)) + 1.0 if m else 25.0, 60.0)
    return default


def _check_daily_quota(exc: Exception) -> bool:
    """True if this error means the DAILY quota is gone (waiting won't help).

    When that happens we flip the module-level circuit breaker so the rest of
    the run goes straight to the fallback path instead of sleeping through
    pointless retries on every remaining invoice.
    """
    global _gemini_unavailable
    if "PerDay" in str(exc):
        logger.warning("Gemini DAILY free-tier quota exhausted — switching to "
                       "the offline fallback for the rest of this run.")
        _gemini_unavailable = True
        return True
    return False


def _validate(data: dict) -> dict | None:
    """Normalize types and make sure the essentials are present."""
    if not isinstance(data, dict):
        return None
    out = {field: data.get(field) for field in REQUIRED_FIELDS}
    out["total_amount"] = _to_float(out["total_amount"])
    out["currency"] = (out["currency"] or "USD").upper()
    items = out["line_items"] if isinstance(out["line_items"], list) else []
    out["line_items"] = [
        {"description": str(it.get("description", "")),
         "amount": _to_float(it.get("amount"))}
        for it in items if isinstance(it, dict)
    ]
    # an invoice we can't identify or price is useless downstream
    if not out["vendor_name"] or out["total_amount"] is None:
        return None
    return out


# ---------------------------------------------------------------------------
# Offline fallback parser (keeps the demo runnable without an API key)
# ---------------------------------------------------------------------------
_MONTHS = {m: i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July",
     "August", "September", "October", "November", "December"], start=1)}


def _parse_long_date(s: str) -> str | None:
    """'June 05, 2025' -> '2025-06-05'."""
    m = re.match(r"([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})", s.strip())
    if not m or m.group(1) not in _MONTHS:
        return None
    return f"{int(m.group(3)):04d}-{_MONTHS[m.group(1)]:02d}-{int(m.group(2)):02d}"


def _offline_extract(raw_text: str) -> dict | None:
    """Regex extraction tuned to common invoice layouts (incl. our samples)."""
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    if not lines:
        return None

    def find(pattern: str) -> str | None:
        m = re.search(pattern, raw_text, flags=re.IGNORECASE)
        return m.group(1).strip() if m else None

    inv_num = find(r"Invoice\s*(?:Number|No\.?|#)\s*:?\s*([A-Z0-9\-]+)")
    inv_date = find(r"Invoice\s*Date\s*:?\s*([A-Za-z]+\s+\d{1,2},\s*\d{4}|\d{4}-\d{2}-\d{2})")
    due_date = find(r"Due\s*Date\s*:?\s*([A-Za-z]+\s+\d{1,2},\s*\d{4}|\d{4}-\d{2}-\d{2})")
    total = find(r"TOTAL\s*(?:DUE)?\s*\(?[A-Z]{0,3}\)?\s*:?\s*\$?\s*([0-9][0-9,]*\.?\d{0,2})")

    def norm_date(s: str | None) -> str | None:
        if not s:
            return None
        return s if re.match(r"\d{4}-\d{2}-\d{2}", s) else _parse_long_date(s)

    return _validate({
        "vendor_name": lines[0],          # our layout: vendor is the first line
        "invoice_number": inv_num,
        "invoice_date": norm_date(inv_date),
        "due_date": norm_date(due_date),
        "total_amount": total,
        "currency": "USD",
        "line_items": [],                 # fallback keeps it simple
    })


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def extract_invoice_fields(raw_text: str, max_retries: int = 1) -> dict | None:
    """Extract structured fields from one invoice's raw text.

    Tries Gemini (with `max_retries` retries on malformed JSON or API error),
    then the offline parser. Returns None if nothing worked.
    """
    model = _get_model()
    if model is not None:
        prompt = EXTRACTION_PROMPT.format(invoice_text=raw_text[:8000])
        for attempt in range(1 + max_retries):
            delay = 1.5
            try:
                response = model.generate_content(prompt)
                data = json.loads(_clean_json_text(response.text))
                validated = _validate(data)
                if validated:
                    return validated
                logger.warning("Gemini returned incomplete JSON (attempt %d)",
                               attempt + 1)
            except json.JSONDecodeError as exc:
                logger.warning("Malformed JSON from Gemini (attempt %d): %s",
                               attempt + 1, exc)
            except Exception as exc:  # network / quota / safety block
                logger.warning("Gemini call failed (attempt %d): %s",
                               attempt + 1, str(exc)[:200])
                if _check_daily_quota(exc):
                    break  # daily quota gone — no point retrying
                delay = _retry_delay(exc)  # 429s ask for ~20s — honor it
            if attempt < max_retries:
                time.sleep(delay)

    # Gemini unavailable or failed twice -> offline best-effort
    return _offline_extract(raw_text)


def extract_all(ingested: list[dict]) -> list[dict]:
    """Run extraction over ingest.py output.

    Returns records shaped {"filename", **fields}. Invoices that fail
    extraction are skipped and logged (never crash the batch).
    """
    extracted: list[dict] = []
    for doc in ingested:
        fields = extract_invoice_fields(doc["raw_text"])
        if fields is None:
            logger.error("SKIPPED %s — could not extract structured data",
                         doc["filename"])
            continue
        extracted.append({"filename": doc["filename"], **fields})
        logger.info("Extracted %s: %s / %s / %.2f",
                    doc["filename"], fields["vendor_name"],
                    fields["invoice_number"], fields["total_amount"])
    return extracted
