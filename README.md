# AutoLedger — AI Invoice-to-Reconciled-Ledger

**Invoices in → reconciled ledger out.**

AutoLedger ingests invoice PDFs, extracts structured data with Google Gemini (free
tier), auto-categorizes expenses, reconciles invoices against bank transactions
(fuzzy vendor matching + amount tolerance + date window), and produces a clean
Excel/CSV ledger plus an on-screen summary — with a Streamlit web UI for demos.

> Portfolio demo project. 100% free tooling: Python, Gemini free tier, pdfplumber,
> pandas, rapidfuzz, openpyxl, Streamlit.

---

## Project structure

```
AutoLedger
├── data/
│   ├── invoices/                 # sample invoice PDFs (generated)
│   └── bank_transactions.csv     # sample bank feed (generated)
├── output/                       # ledger .xlsx / .csv land here
├── src/
│   ├── ingest.py                 # PDF → raw text (pdfplumber)
│   ├── extract.py                # raw text → structured JSON (Gemini)
│   ├── categorize.py             # expense category (Gemini + keyword fallback)
│   ├── reconcile.py              # invoices ↔ bank txns (pandas + rapidfuzz)
│   └── report.py                 # Excel/CSV ledger + console summary
├── scripts/
│   └── generate_sample_data.py   # creates the fake invoices + bank CSV
├── main.py                       # CLI pipeline runner
├── app.py                        # Streamlit demo UI
├── .env.example
└── requirements.txt
```

## Setup

1. **Python 3.10+** required.

2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

3. **Get a free Gemini API key** (takes ~1 minute):
   - Go to https://aistudio.google.com/apikey
   - Sign in with any Google account, click **Create API key**
   - Copy the key

4. Configure the key:
   ```bash
   # Windows (PowerShell)
   copy .env.example .env
   # then edit .env and paste your key:
   # GEMINI_API_KEY=AIza...
   ```
   > No key? The pipeline still runs: it falls back to a built-in offline parser
   > (regex extraction + keyword categorization) so the demo never blocks. You'll
   > see a warning in the log. For the real AI demo, set the key.

5. Generate the sample dataset (18 invoice PDFs + a bank CSV with matched, unpaid,
   discrepant, and orphan transactions):
   ```bash
   python scripts/generate_sample_data.py
   ```

## Run it

**CLI (full pipeline, writes output/ files):**
```bash
python main.py
```

**Web UI (for screen recording):**
```bash
streamlit run app.py
```
Then open http://localhost:8501, click **Run AutoLedger**, and watch the pipeline
process invoices live. Results appear as metric cards, color-coded tables in
Ledger / Reconciliation / Summary tabs, and a spend-by-category chart.

## Outputs

- `output/categorized_ledger.xlsx` — 3 sheets:
  - **Ledger** — every invoice + category + reconciliation status
  - **Reconciliation** — matched / unpaid / discrepancy / orphan bank txns
  - **Summary** — totals by category, match stats, invoiced vs paid
- `output/categorized_ledger.csv` — flat ledger for quick imports
- Console summary — invoices processed, matched, flagged, total value, timing

## Architecture (short version)

The pipeline is five small, independently reusable modules chained by `main.py`.
**Ingest** reads every PDF with pdfplumber and hands raw text to **Extract**, which
prompts Gemini for strict JSON (vendor, invoice number, dates, total, line items)
with safe parsing and one retry. **Categorize** asks Gemini to pick one category
from a fixed list, with a keyword fallback so an API hiccup never breaks the run.
**Reconcile** is pure pandas + rapidfuzz — it scores each invoice against bank
transactions on amount (with tolerance), fuzzy payee similarity, and a date window,
labeling each invoice Matched / Unpaid / Discrepancy and flagging orphan bank
debits. **Report** writes the Excel workbook, CSV, and console summary. Because
each stage takes and returns plain Python/pandas structures, any module can be
lifted into a client project on its own — e.g. point `reconcile.py` at a real bank
export without touching the rest.
