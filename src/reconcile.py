"""
reconcile.py — Stage 5: match invoices to bank transactions.

What this does
--------------
Pure pandas + rapidfuzz — no LLM here, because reconciliation must be
deterministic and auditable. For each invoice we score every candidate bank
transaction on three signals:

  1. AMOUNT      — exact within a small tolerance, or "close" (possible
                   discrepancy) within a wider percentage band
  2. PAYEE       — fuzzy similarity between the invoice vendor name and the
                   bank description (rapidfuzz token_set_ratio, so
                   "Sterling Property Management LLC" matches
                   "STERLING PROP MGMT ACH")
  3. DATE WINDOW — payment must land 0..DATE_WINDOW_DAYS days after the
                   invoice date (payments before the invoice are suspicious)

Each invoice gets a status:
  * Matched      — amount within tolerance + payee & date agree
  * Discrepancy  — payee & date agree but the amount is off by a small margin
  * Unpaid       — no plausible transaction found

Bank transactions claimed by no invoice are returned separately as "orphans"
(fees, unknown card payments — things a bookkeeper should look at).

Reusable: pass any invoices DataFrame-able list and any bank CSV with
[txn_id, date, description, amount] columns; thresholds are keyword args.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import pandas as pd
from rapidfuzz import fuzz

logger = logging.getLogger(__name__)

# --- Matching thresholds (tune per client) ---------------------------------
AMOUNT_TOLERANCE = 0.01        # dollars — treat as "exact" within a cent
DISCREPANCY_BAND = 0.10        # fraction — flag as discrepancy within +/-10%
FUZZY_THRESHOLD = 60           # 0-100 rapidfuzz score to accept a payee match
DATE_WINDOW_DAYS = 45          # payment may come up to N days after invoice


# Real-world bank exports name columns all sorts of ways. Headers are
# normalized (strip + lowercase) first, then mapped to our canonical names.
COLUMN_ALIASES: dict[str, list[str]] = {
    "date": ["date", "transaction date", "posting date", "value date",
             "txn date"],
    "amount": ["amount", "debit", "debit amount", "withdrawal", "paid out",
               "value"],
    "description": ["description", "payee", "narration", "details",
                    "particulars", "memo"],
}


def _parse_amount(value) -> float:
    """'$1,234.56' / '1 234,56'-style junk / '(500.00)' -> float.

    Strips currency symbols, thousands separators, and spaces; a leading
    minus sign or accounting-style parentheses mean negative.
    """
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    negative = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    s = re.sub(r"[^\d.]", "", s)  # keep only digits and the decimal point
    if not s:
        raise ValueError(f"Could not parse amount value: {value!r}")
    return -float(s) if negative else float(s)


def load_bank_transactions(csv_path: str | Path) -> pd.DataFrame:
    """Read a bank feed CSV into the typed frame reconcile() expects.

    Tolerant of real-world exports: headers are matched case-insensitively
    after stripping whitespace, common alias names are mapped to our
    canonical [txn_id, date, description, amount], and amounts may carry
    currency symbols, commas, or accounting parentheses. Raises a clear
    ValueError (never a raw KeyError) if a required column can't be found.
    """
    df = pd.read_csv(csv_path)
    df.columns = [str(c).strip().lower() for c in df.columns]

    # map alias headers onto canonical names (first alias present wins)
    rename: dict[str, str] = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        if canonical in df.columns:
            continue
        for alias in aliases:
            if alias in df.columns and alias not in rename:
                rename[alias] = canonical
                break
    df = df.rename(columns=rename)

    missing = [c for c in ("date", "amount") if c not in df.columns]
    if missing:
        raise ValueError(
            f"Bank CSV is missing required column(s): {', '.join(missing)}. "
            f"Headers found: {', '.join(df.columns)}. "
            f"Accepted names — date: {', '.join(COLUMN_ALIASES['date'])}; "
            f"amount: {', '.join(COLUMN_ALIASES['amount'])}."
        )

    # optional columns: degrade gracefully instead of failing
    if "description" not in df.columns:
        logger.warning("Bank CSV has no description/payee column — vendor "
                       "matching will rely on amount + date only.")
        df["description"] = ""
    if "txn_id" not in df.columns:
        df["txn_id"] = [f"TXN-{i + 1}" for i in range(len(df))]

    df["date"] = pd.to_datetime(df["date"])
    df["amount"] = df["amount"].map(_parse_amount)
    return df


def _payee_score(vendor: str, description: str) -> float:
    """Fuzzy similarity between an invoice vendor and a bank description.

    token_set_ratio ignores word order and extra tokens, which is exactly
    what bank descriptions need ("ACH", "PMT" etc. shouldn't hurt the score).
    """
    return fuzz.token_set_ratio(str(vendor).upper(), str(description).upper())


def reconcile(invoices: list[dict],
              bank_df: pd.DataFrame,
              amount_tolerance: float = AMOUNT_TOLERANCE,
              discrepancy_band: float = DISCREPANCY_BAND,
              fuzzy_threshold: float = FUZZY_THRESHOLD,
              date_window_days: int = DATE_WINDOW_DAYS) -> dict:
    """Match invoices to bank transactions.

    Returns {"invoices": DataFrame, "orphans": DataFrame} where the invoices
    frame carries: status, matched_txn_id, paid_amount, paid_date,
    amount_diff, match_score.
    """
    inv_df = pd.DataFrame(invoices)
    inv_df["invoice_date"] = pd.to_datetime(inv_df["invoice_date"], errors="coerce")

    bank = bank_df.copy()
    bank["claimed"] = False  # each bank txn can pay at most one invoice

    results = []
    # process highest-value invoices first so the best candidates aren't
    # "stolen" by small invoices when amounts are ambiguous
    for idx in inv_df.sort_values("total_amount", ascending=False).index:
        inv = inv_df.loc[idx]
        best = None  # (priority, score, txn) — lower priority = better

        for t_idx, txn in bank[~bank["claimed"]].iterrows():
            # --- signal 1: date window --------------------------------------
            if pd.notna(inv["invoice_date"]):
                days = (txn["date"] - inv["invoice_date"]).days
                if not (0 <= days <= date_window_days):
                    continue

            # --- signal 2: fuzzy payee --------------------------------------
            score = _payee_score(inv["vendor_name"], txn["description"])
            if score < fuzzy_threshold:
                continue

            # --- signal 3: amount -------------------------------------------
            diff = abs(txn["amount"] - inv["total_amount"])
            if diff <= amount_tolerance:
                priority = 0                       # exact match
            elif diff <= inv["total_amount"] * discrepancy_band:
                priority = 1                       # close — possible discrepancy
            else:
                continue                           # amount too far off

            candidate = (priority, -score, t_idx)  # prefer exact, then best payee
            if best is None or candidate < best:
                best = candidate

        if best is None:
            results.append({"_idx": idx, "status": "Unpaid",
                            "matched_txn_id": None, "paid_amount": None,
                            "paid_date": None, "amount_diff": None,
                            "match_score": None})
            continue

        priority, neg_score, t_idx = best
        txn = bank.loc[t_idx]
        bank.loc[t_idx, "claimed"] = True
        signed_diff = round(txn["amount"] - inv["total_amount"], 2)
        results.append({
            "_idx": idx,
            "status": "Matched" if priority == 0 else "Discrepancy",
            "matched_txn_id": txn["txn_id"],
            "paid_amount": txn["amount"],
            "paid_date": txn["date"],
            "amount_diff": signed_diff,
            "match_score": -neg_score,
        })

    res_df = pd.DataFrame(results).set_index("_idx")
    out = inv_df.join(res_df).sort_values("invoice_date").reset_index(drop=True)

    orphans = bank[~bank["claimed"]].drop(columns=["claimed"]).reset_index(drop=True)

    logger.info("Reconciled %d invoices: %d matched, %d discrepancy, %d unpaid; "
                "%d orphan bank txns",
                len(out),
                (out["status"] == "Matched").sum(),
                (out["status"] == "Discrepancy").sum(),
                (out["status"] == "Unpaid").sum(),
                len(orphans))
    return {"invoices": out, "orphans": orphans}
