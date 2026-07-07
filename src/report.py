"""
report.py — Stage 6: write the ledger outputs + console summary.

What this does
--------------
Takes the reconciliation result and produces:

  * output/categorized_ledger.xlsx with three sheets:
      - "Ledger"          every invoice + category + reconciliation status
      - "Reconciliation"  matched / unpaid / discrepancy invoices AND orphan
                          bank transactions, stacked with section labels
      - "Summary"         totals by category, match stats, invoiced vs paid
  * output/categorized_ledger.csv (flat Ledger sheet, for quick imports)
  * a console summary (counts, totals, processing time)

Column widths are auto-sized via openpyxl so the workbook opens ready to read.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

LEDGER_COLUMNS = ["invoice_number", "invoice_date", "vendor_name", "category",
                  "total_amount", "currency", "due_date", "status",
                  "matched_txn_id", "paid_amount", "paid_date", "amount_diff",
                  "filename"]


def _fmt_dates(df: pd.DataFrame) -> pd.DataFrame:
    """Render datetime columns as YYYY-MM-DD strings for clean cells."""
    out = df.copy()
    for col in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[col]):
            out[col] = out[col].dt.strftime("%Y-%m-%d")
    return out


def build_summary(inv_df: pd.DataFrame, orphans: pd.DataFrame) -> pd.DataFrame:
    """One tidy key/value table: category totals + reconciliation stats."""
    rows: list[tuple[str, object]] = []

    rows.append(("— SPEND BY CATEGORY —", ""))
    by_cat = (inv_df.groupby("category")["total_amount"]
              .sum().sort_values(ascending=False))
    for cat, total in by_cat.items():
        rows.append((f"Category: {cat}", round(total, 2)))

    rows.append(("— RECONCILIATION —", ""))
    counts = inv_df["status"].value_counts()
    rows.append(("Invoices processed", len(inv_df)))
    rows.append(("Matched", int(counts.get("Matched", 0))))
    rows.append(("Discrepancy", int(counts.get("Discrepancy", 0))))
    rows.append(("Unpaid", int(counts.get("Unpaid", 0))))
    rows.append(("Orphan bank transactions", len(orphans)))

    rows.append(("— TOTALS —", ""))
    rows.append(("Total invoiced", round(inv_df["total_amount"].sum(), 2)))
    rows.append(("Total paid (matched txns)",
                 round(inv_df["paid_amount"].fillna(0).sum(), 2)))
    rows.append(("Outstanding (unpaid invoices)",
                 round(inv_df.loc[inv_df["status"] == "Unpaid",
                                  "total_amount"].sum(), 2)))
    rows.append(("Net discrepancy amount",
                 round(inv_df["amount_diff"].fillna(0).sum(), 2)))

    return pd.DataFrame(rows, columns=["Metric", "Value"])


def _autosize(worksheet) -> None:
    """Widen each column to fit its longest value (capped for sanity)."""
    for column_cells in worksheet.columns:
        width = max(len(str(c.value)) if c.value is not None else 0
                    for c in column_cells)
        letter = column_cells[0].column_letter
        worksheet.column_dimensions[letter].width = min(width + 2, 60)


def write_reports(recon: dict, output_dir: str | Path,
                  elapsed_seconds: float | None = None) -> dict:
    """Write xlsx + csv; print the console summary; return file paths + stats."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    inv_df: pd.DataFrame = recon["invoices"]
    orphans: pd.DataFrame = recon["orphans"]

    # --- Ledger sheet: fixed column order, drop noisy internals -------------
    ledger = _fmt_dates(inv_df)[[c for c in LEDGER_COLUMNS
                                 if c in inv_df.columns]]

    # --- Reconciliation sheet: sections stacked with a label column ---------
    sections = []
    for label in ("Matched", "Discrepancy", "Unpaid"):
        part = _fmt_dates(inv_df[inv_df["status"] == label])
        if not part.empty:
            part = part[[c for c in LEDGER_COLUMNS if c in part.columns]]
            part.insert(0, "section", label.upper())
            sections.append(part)
    if not orphans.empty:
        orph = _fmt_dates(orphans).copy()
        orph.insert(0, "section", "ORPHAN BANK TXN")
        sections.append(orph)
    recon_sheet = pd.concat(sections, ignore_index=True) if sections else pd.DataFrame()

    summary = build_summary(inv_df, orphans)

    # --- Write Excel ---------------------------------------------------------
    xlsx_path = output_dir / "categorized_ledger.xlsx"
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        ledger.to_excel(writer, sheet_name="Ledger", index=False)
        recon_sheet.to_excel(writer, sheet_name="Reconciliation", index=False)
        summary.to_excel(writer, sheet_name="Summary", index=False)
        for sheet in writer.sheets.values():
            _autosize(sheet)

    # --- Write CSV ------------------------------------------------------------
    csv_path = output_dir / "categorized_ledger.csv"
    ledger.to_csv(csv_path, index=False)

    # --- Console summary --------------------------------------------------------
    counts = inv_df["status"].value_counts()
    matched = int(counts.get("Matched", 0))
    flagged = int(counts.get("Discrepancy", 0)) + int(counts.get("Unpaid", 0))
    total_value = inv_df["total_amount"].sum()

    print()
    print("=" * 58)
    print("  AUTOLEDGER RUN SUMMARY")
    print("=" * 58)
    print(f"  Invoices processed : {len(inv_df)}")
    print(f"  Matched            : {matched}")
    print(f"  Flagged            : {flagged} "
          f"({int(counts.get('Discrepancy', 0))} discrepancy, "
          f"{int(counts.get('Unpaid', 0))} unpaid)")
    print(f"  Orphan bank txns   : {len(orphans)}")
    print(f"  Total invoiced     : ${total_value:,.2f}")
    if elapsed_seconds is not None:
        print(f"  Processing time    : {elapsed_seconds:.1f}s")
    print(f"  Excel ledger       : {xlsx_path}")
    print(f"  CSV ledger         : {csv_path}")
    print("=" * 58)

    return {"xlsx": xlsx_path, "csv": csv_path,
            "matched": matched, "flagged": flagged,
            "total_value": total_value, "count": len(inv_df)}
