# Tauron Home Assistant integration

Initial development setup for validating the read-only `tauron-api` client against a Tauron eBOK account.

## Environment

The virtual environment uses Python 3.14.3, which meets the current Home Assistant Core requirement (Python 3.14.2 or newer) and `tauron-api`'s Python 3.10+ requirement.

Do not put Tauron credentials or session cookies in this repository.

In PowerShell, from this repository:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## First live smoke test

This test contacts the real `moj.tauron.pl` portal. It is read-only: it checks payer discovery, balance breakdowns, recent invoice metadata, and downloads one invoice PDF. It prompts for the username and password without writing them to disk. A session cookie cache is saved under `.cache\tauron\` and is excluded from Git.

```powershell
.\.venv\Scripts\python.exe .\scripts\smoke_test.py
```

Review the printed balance and invoice values, then confirm the PDF test reports a valid `%PDF` file. If no invoice is available in the archive, the script reports that and skips only the PDF check.

## Investigate invoices and usage points

Install the requirements as described above, then run:

```powershell
.\.venv\Scripts\python.exe .\scripts\inspect_invoice_ppe.py --limit 5
```

This read-only investigation lists usage points and checks up to five recent archive entries per payer. It downloads PDFs into memory only, extracts their text, and reports anonymous payer, invoice and point indices, whether a PPE label appears, which known point identifiers match, and the number of date ranges found. It does not print identifiers, document text, amounts, dates or credentials. The existing session cookie cache is reused. Set `--limit 0` to inspect all invoices across archive pages, or use another positive limit for a larger sample.

Matches are evidence of an identifier appearing in a PDF, not proof of an exclusive invoice-to-point relationship or that a date range is the billing period. No match can mean a missing identifier, absent/extraction-resistant text, or an unsupported document layout. Multiple matching points indicate an ambiguous assignment. Test different document types and a multi-point account before relying on the result.

Run the offline matching checks with:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

## Verify one invoice

Print the newest invoice's archive data, matching usage points and distinct PDF date ranges:

```powershell
.\.venv\Scripts\python.exe .\scripts\show_invoice.py
```

To inspect another document, add `--number "FULL/INVOICE/NUMBER"` (or its numeric archive ID). If the login has several payers, add `--payer NUMBER`; otherwise the script lists the available payer numbers. Add `--show-pdf-text` only when the complete PDF text is needed. The output contains personal and financial data; do not share it publicly. PDF contents remain in memory. Dates are candidates, not a confirmed billing period, and multiple PPE matches are ambiguous. Technical document URLs and checksums are not printed.

## Summarize invoices

```powershell
.\.venv\Scripts\python.exe .\scripts\summarize_invoices.py
.\.venv\Scripts\python.exe .\scripts\summarize_invoices.py --limit 0
```

The first command summarizes the five newest invoices; `--limit 0` processes all archive pages and downloads every available invoice PDF. For multiple payers, select one with `--payer NUMBER`. Output contains sensitive invoice numbers and amounts. Inclusive days are calculated only if the PDF contains exactly one distinct date range; it is a candidate period, not a confirmed billing period. Missing PDFs, unreadable text and multiple date ranges are reported in the table rather than guessed. On download or PDF-reading errors the entire download and extraction is retried up to three times. The PDFs are held in memory only.

Both invoice scripts report fixed and variable gross costs, and the variable cost per kWh, rounded to four decimal places, using the archive's invoice consumption. The single-invoice script also reports gross sales and distribution costs. Costs are available only for recognized line items whose subtotals reconcile with the archived invoice amount. For older invoices with VAT reported only by section, VAT is allocated proportionally to the fixed and variable net amounts; those estimates are marked with `*` in the table. This estimate can differ from the actual allocation, particularly when multiple VAT rates apply. An unknown layout, an unrecognized charge, ambiguous matching tables, mismatched totals, or missing/zero consumption is reported as unavailable instead of guessed.