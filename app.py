"""
app.py — Stage 8: AutoLedger Streamlit demo UI.

What this does
--------------
A screen-recordable, finance-credible front end over the same pipeline that
main.py runs. Design system (via ui-ux-pro-max): Swiss minimalism — IBM Plex
Sans, deep blue primary (#1D4ED8) on a near-white surface, semantic status
colors (green Matched / amber Discrepancy / red Unpaid), subtle 200ms
transitions, no decorative noise.

Run:  streamlit run app.py
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from src.ingest import ingest_invoices
from src.extract import extract_invoice_fields, force_offline, gemini_configured
from src.categorize import categorize_all
from src.reconcile import load_bank_transactions, reconcile
from src.report import build_summary, write_reports

ROOT = Path(__file__).resolve().parent
SAMPLE_INVOICES = ROOT / "data" / "invoices"
SAMPLE_BANK = ROOT / "data" / "bank_transactions.csv"
OUTPUT_DIR = ROOT / "output"

# --- Design tokens (kept in one place so the whole app stays consistent) ----
BLUE = "#1D4ED8"        # primary
INK = "#0F172A"         # slate-900 text
MUTED = "#64748B"       # slate-500 secondary text
BORDER = "#E2E8F0"      # slate-200 hairlines
GREEN_BG, GREEN_INK = "#DCFCE7", "#14532D"   # Matched
AMBER_BG, AMBER_INK = "#FEF3C7", "#78350F"   # Discrepancy
RED_BG, RED_INK = "#FEE2E2", "#7F1D1D"       # Unpaid / orphan

# ---------------------------------------------------------------------------
# Page setup + global CSS
# ---------------------------------------------------------------------------
st.set_page_config(page_title="AutoLedger", page_icon="🧾", layout="wide")

st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap');

/* App font — but NEVER touch Material icon spans: they render icons via
   font ligatures, so overriding their font shows raw text like "upload". Icon
   spans carry translate="no" / data-testid="stIconMaterial" — exclude both. */
html, body,
[data-testid="stAppViewContainer"] *:not([data-testid="stIconMaterial"]):not([translate="no"]):not(.material-icons):not([class*="material-symbols"]) {{
    font-family: 'Plus Jakarta Sans', 'Segoe UI', sans-serif;
}}

/* hide default Streamlit chrome for a clean recording */
#MainMenu, footer {{ visibility: hidden; }}
header[data-testid="stHeader"] {{ background: transparent; height: 0; }}

/* metric cards */
div[data-testid="stMetric"] {{
    background: #FFFFFF;
    border: 1px solid {BORDER};
    border-top: 3px solid {BLUE};
    border-radius: 12px;
    padding: 18px 20px 14px 20px;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
    transition: box-shadow 200ms ease;
}}
div[data-testid="stMetric"]:hover {{
    box-shadow: 0 4px 12px rgba(15, 23, 42, 0.08);
}}
div[data-testid="stMetric"] [data-testid="stMetricLabel"] p {{
    color: {MUTED}; font-size: 0.82rem; font-weight: 600;
    text-transform: uppercase; letter-spacing: 0.04em;
}}
div[data-testid="stMetric"] [data-testid="stMetricValue"] {{
    color: {INK}; font-weight: 700; font-variant-numeric: tabular-nums;
}}

/* tabs: quiet by default, blue underline when active */
button[data-baseweb="tab"] {{
    font-weight: 600; color: {MUTED};
}}
button[data-baseweb="tab"][aria-selected="true"] {{ color: {BLUE}; }}

/* primary button */
div.stButton > button[kind="primary"] {{
    font-weight: 600; border-radius: 8px; padding: 0.55rem 1.6rem;
    transition: filter 200ms ease;
}}
div.stButton > button[kind="primary"]:hover {{ filter: brightness(1.08); }}

/* section headers */
h3 {{ color: {INK}; font-weight: 700; letter-spacing: -0.01em; }}

@media (prefers-reduced-motion: reduce) {{
    * {{ transition: none !important; animation: none !important; }}
}}
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Header — wordmark + tagline
# ---------------------------------------------------------------------------
st.markdown(f"""
<div style="display:flex; align-items:center; gap:14px; padding: 4px 0 2px 0;">
  <svg width="40" height="40" viewBox="0 0 40 40" fill="none" aria-hidden="true">
    <rect width="40" height="40" rx="9" fill="{BLUE}"/>
    <path d="M11 26 L17 13 L23 26" stroke="white" stroke-width="2.6"
          stroke-linecap="round" stroke-linejoin="round" fill="none"/>
    <path d="M22 20 H29 M22 24 H29" stroke="#93C5FD" stroke-width="2.2"
          stroke-linecap="round"/>
  </svg>
  <div>
    <div style="font-size:1.7rem; font-weight:700; color:{INK};
                letter-spacing:-0.02em; line-height:1.1;">AutoLedger</div>
    <div style="color:{MUTED}; font-size:0.95rem;">
      Invoices in &rarr; reconciled ledger out</div>
  </div>
</div>
<hr style="margin: 14px 0 18px 0; border: none; border-top: 1px solid {BORDER};">
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Inputs — upload your own files or run on the bundled sample data
# ---------------------------------------------------------------------------
st.markdown("### 1 &nbsp;Data source")
col_pdf, col_csv, col_run = st.columns([3, 3, 2], gap="large")

with col_pdf:
    up_pdfs = st.file_uploader("Invoice PDFs", type="pdf",
                               accept_multiple_files=True,
                               help="Leave empty to use the 18 bundled sample invoices.")
with col_csv:
    up_bank = st.file_uploader("Bank transactions CSV", type="csv",
                               help="Leave empty to use the bundled sample bank feed.")
with col_run:
    st.markdown("<div style='height:1.85rem'></div>", unsafe_allow_html=True)
    run_clicked = st.button("Run AutoLedger", type="primary", width="stretch")
    source = "uploaded files" if (up_pdfs or up_bank) else "bundled sample data"
    st.caption(f"Will process: **{source}**")
    offline = st.toggle("Offline mode (no API calls)",
                        value=not gemini_configured())


def _resolve_inputs() -> tuple[Path, Path]:
    """Persist uploads to a temp dir (if any); otherwise use the sample data."""
    invoice_dir, bank_csv = SAMPLE_INVOICES, SAMPLE_BANK
    if up_pdfs:
        tmp = Path(tempfile.mkdtemp(prefix="autoledger_"))
        for f in up_pdfs:
            (tmp / f.name).write_bytes(f.getvalue())
        invoice_dir = tmp
    if up_bank:
        tmp_csv = Path(tempfile.mkdtemp(prefix="autoledger_")) / up_bank.name
        tmp_csv.write_bytes(up_bank.getvalue())
        bank_csv = tmp_csv
    return invoice_dir, bank_csv


def run_pipeline_with_progress(invoice_dir: Path, bank_csv: Path) -> dict:
    """Same pipeline as main.py, but stepped so the UI can show live progress."""
    progress = st.progress(0, text="Starting...")
    start = time.time()

    progress.progress(5, text="Reading invoice PDFs...")
    ingested = ingest_invoices(invoice_dir)
    if not ingested:
        st.error("No readable invoice PDFs found. Generate the sample data first: "
                 "`python scripts/generate_sample_data.py`")
        st.stop()

    extracted = []
    for i, doc in enumerate(ingested):
        progress.progress(5 + int(55 * (i + 1) / len(ingested)),
                          text=f"Extracting invoice fields... {doc['filename']}")
        fields = extract_invoice_fields(doc["raw_text"])
        if fields:
            extracted.append({"filename": doc["filename"], **fields})
    if not extracted:
        st.error("Extraction produced no usable invoices.")
        st.stop()

    progress.progress(72, text="Categorizing expenses...")
    categorize_all(extracted)

    progress.progress(88, text="Reconciling against bank transactions...")
    recon = reconcile(extracted, load_bank_transactions(bank_csv))

    progress.progress(96, text="Writing Excel / CSV ledger...")
    elapsed = time.time() - start
    stats = write_reports(recon, OUTPUT_DIR, elapsed_seconds=elapsed)

    progress.progress(100, text="Done.")
    time.sleep(0.4)
    progress.empty()
    return {"recon": recon, "stats": stats, "elapsed": elapsed}


if run_clicked:
    force_offline(offline)
    invoice_dir, bank_csv = _resolve_inputs()
    st.session_state["results"] = run_pipeline_with_progress(invoice_dir, bank_csv)

# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------
if "results" not in st.session_state:
    st.info("Upload files (or use the bundled sample data) and click "
            "**Run AutoLedger** to process invoices.")
    st.stop()

res = st.session_state["results"]
inv_df: pd.DataFrame = res["recon"]["invoices"]
orphans: pd.DataFrame = res["recon"]["orphans"]
stats = res["stats"]

# --- Metric cards -----------------------------------------------------------
st.markdown("### 2 &nbsp;Results")
m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Invoices Processed", stats["count"])
m2.metric("Matched", stats["matched"])
m3.metric("Flagged", stats["flagged"],
          help="Discrepancies + unpaid invoices needing review")
m4.metric("Total Invoiced", f"${stats['total_value']:,.0f}")
m5.metric("Processing Time", f"{res['elapsed']:.1f}s")

st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)


# --- Table styling helpers ---------------------------------------------------
STATUS_STYLE = {
    "Matched": f"background-color:{GREEN_BG}; color:{GREEN_INK}; font-weight:600;",
    "Discrepancy": f"background-color:{AMBER_BG}; color:{AMBER_INK}; font-weight:600;",
    "Unpaid": f"background-color:{RED_BG}; color:{RED_INK}; font-weight:600;",
}

DISPLAY_COLS = {  # ledger column -> friendly header
    "invoice_number": "Invoice #", "invoice_date": "Invoice Date",
    "vendor_name": "Vendor", "category": "Category",
    "total_amount": "Amount", "status": "Status",
    "paid_amount": "Paid", "paid_date": "Paid Date",
    "amount_diff": "Difference", "matched_txn_id": "Bank Txn",
}


def styled_table(df: pd.DataFrame):
    """Friendly headers + $ formatting + color-coded Status column."""
    view = df[[c for c in DISPLAY_COLS if c in df.columns]].rename(columns=DISPLAY_COLS)
    for col in ("Invoice Date", "Paid Date"):
        if col in view.columns:
            view[col] = pd.to_datetime(view[col]).dt.strftime("%Y-%m-%d")
    styler = (view.style
              .format({"Amount": "${:,.2f}", "Paid": "${:,.2f}",
                       "Difference": "${:+,.2f}"}, na_rep="—")
              .map(lambda s: STATUS_STYLE.get(s, ""), subset=["Status"]))
    return styler


# --- Tabs ---------------------------------------------------------------------
tab_ledger, tab_recon, tab_summary = st.tabs(["Ledger", "Reconciliation", "Summary"])

with tab_ledger:
    st.dataframe(styled_table(inv_df.sort_values("invoice_date")),
                 width="stretch", hide_index=True, height=560)
    st.caption(f"Full ledger also saved to `{stats['xlsx']}`")

with tab_recon:
    n_match = int((inv_df["status"] == "Matched").sum())
    n_disc = int((inv_df["status"] == "Discrepancy").sum())
    n_unpaid = int((inv_df["status"] == "Unpaid").sum())

    st.markdown(f"#### ✓ Matched &nbsp;<span style='color:{MUTED};font-size:0.9rem;"
                f"font-weight:400'>({n_match} invoices paid as billed)</span>",
                unsafe_allow_html=True)
    st.dataframe(styled_table(inv_df[inv_df["status"] == "Matched"]),
                 width="stretch", hide_index=True)

    st.markdown(f"#### ⚠ Discrepancies &nbsp;<span style='color:{MUTED};"
                f"font-size:0.9rem;font-weight:400'>({n_disc} paid a different "
                f"amount than invoiced)</span>", unsafe_allow_html=True)
    st.dataframe(styled_table(inv_df[inv_df["status"] == "Discrepancy"]),
                 width="stretch", hide_index=True)

    st.markdown(f"#### ✕ Unpaid &nbsp;<span style='color:{MUTED};font-size:0.9rem;"
                f"font-weight:400'>({n_unpaid} invoices with no bank payment "
                f"found)</span>", unsafe_allow_html=True)
    st.dataframe(styled_table(inv_df[inv_df["status"] == "Unpaid"]),
                 width="stretch", hide_index=True)

    st.markdown(f"#### ? Orphan bank transactions &nbsp;<span style='color:{MUTED};"
                f"font-size:0.9rem;font-weight:400'>({len(orphans)} debits with no "
                f"matching invoice)</span>", unsafe_allow_html=True)
    if orphans.empty:
        st.caption("None — every bank debit was accounted for.")
    else:
        orph_view = orphans.copy()
        orph_view["date"] = pd.to_datetime(orph_view["date"]).dt.strftime("%Y-%m-%d")
        orph_view = orph_view.rename(columns={"txn_id": "Txn ID", "date": "Date",
                                              "description": "Description",
                                              "amount": "Amount"})
        st.dataframe(orph_view.style.format({"Amount": "${:,.2f}"})
                     .map(lambda _: f"background-color:{RED_BG}; color:{RED_INK};",
                          subset=["Amount"]),
                     width="stretch", hide_index=True)

with tab_summary:
    chart_col, table_col = st.columns([3, 2], gap="large")

    with chart_col:
        st.markdown("#### Spend by category")
        by_cat = (inv_df.groupby("category")["total_amount"]
                  .sum().sort_values())  # ascending -> largest bar on top
        fig = go.Figure(go.Bar(
            x=by_cat.values, y=by_cat.index, orientation="h",
            marker=dict(color=BLUE, cornerradius=4),
            text=[f"${v:,.0f}" for v in by_cat.values],
            textposition="outside", textfont=dict(color=MUTED, size=12),
            hovertemplate="%{y}: $%{x:,.2f}<extra></extra>",
        ))
        fig.update_layout(
            height=380, margin=dict(l=0, r=10, t=8, b=0),
            plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)",
            font=dict(family="Plus Jakarta Sans, sans-serif", color=INK, size=13),
            xaxis=dict(gridcolor=BORDER, zeroline=False, tickprefix="$",
                       tickformat=",.0f",
                       range=[0, float(by_cat.max()) * 1.18]),  # room for labels
            yaxis=dict(showgrid=False),
            bargap=0.35,
        )
        st.plotly_chart(fig, width="stretch",
                        config={"displayModeBar": False})

    with table_col:
        st.markdown("#### Run summary")
        summary = build_summary(inv_df, orphans)
        is_money = summary["Metric"].str.startswith(("Category", "Total",
                                                     "Outstanding", "Net"))
        # stringify the whole column: mixed int/str breaks Arrow serialization
        summary["Value"] = [
            f"${v:,.2f}" if money and isinstance(v, (int, float)) else str(v)
            for v, money in zip(summary["Value"], is_money)
        ]
        st.dataframe(summary, width="stretch", hide_index=True, height=520)

st.markdown(f"<hr style='margin:24px 0 10px 0; border:none; "
            f"border-top:1px solid {BORDER};'>"
            f"<div style='color:{MUTED}; font-size:0.85rem;'>AutoLedger demo — "
            f"outputs saved to <code>output/</code></div>",
            unsafe_allow_html=True)
