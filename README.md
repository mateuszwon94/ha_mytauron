# Tauron Home Assistant integration

Initial development setup for validating the read-only `tauron-api` client against a Tauron eBOK account.

## Home Assistant custom integration

Copy `custom_components/tauron` to the `custom_components/tauron` directory in the Home Assistant configuration directory and restart Home Assistant. Then select **Settings > Devices & services > Add integration > Mój Tauron** and enter the portal credentials. This is an unofficial integration that depends on the structure of `moj.tauron.pl` and has been developed against Home Assistant Core 2026.11.3.

Home Assistant needs to install `tauron-api==0.1.0` in its own environment. pypdf 6.21.4 is bundled in `custom_components/tauron/_vendor` because all integrations share one environment, and another integration may require an incompatible version. To update the copy, run `python -m pip download --no-deps pypdf==VERSION`, then `python scripts/vendor_pypdf.py WHEEL_FILE`. The local Windows venv is separate from Home Assistant's runtime.

Each payer has sensors for all four balances, the next payment and its due date, open-invoice count, and the sum of open documents. The unread-message count is for the account inbox and is shown on every payer device; messages are never opened or marked as read. If a message's read status is unknown or the inbox cannot be retrieved, the count is unknown. A force refresh button on each payer updates the entire account immediately, without clearing the PDF cache. Each known usage point has its own device connected to the payer and its own invoice sensors when a PDF can be matched unambiguously. Invoice metadata, candidate billing dates and costs are also available as attributes of the latest-invoice sensor; corresponding individual sensors can be enabled in the entity registry. Invoices that cannot be matched are not exposed on the payer device. Four additional usage point sensors, disabled by default, show the latest correction invoice (FK): its amount, issue date, number, and the number of the corrected invoice. Correction amounts are not included in the latest-invoice values or costs. The corrected invoice number is unknown unless the PDF references exactly one archived invoice. Obsolete payer invoice entities from earlier versions are removed; update any automations that used them to reference the appropriate usage point entities. The list of open documents is queried separately from the invoice count; if the portal does not provide usable data, these sensors are unknown rather than incorrectly reporting zero.

Updates run every six hours by default. Change the interval in the integration's **Configure** options, in whole hours with a minimum of one hour. Reconfiguring the entry from its menu updates the login and password without removing entities; a changed login must have the same set of payers, verified against the loaded account, to avoid attaching existing entities to a different account. Recent invoices are inspected newest-first, across archive pages, until the newest identifiable invoice for every point is found. The first update may download many PDFs if several points have different invoice dates. A PDF that cannot be read, does not identify a known point, or refers to several points is not assigned speculatively; unresolved points remain unknown. A billing period is exposed only when the PDF contains one unique date range, which is a candidate rather than a guaranteed billing period. Older invoices may use estimated VAT allocation, identified by the `vat_method` attribute. Session cookies and parsed PDF results are cached in `.storage`; no PDF files are retained. When costs cannot be parsed, the partial result is cached and analysis retried after one day. The integration does not import historical invoice statistics.

After installation, verify the payer balances and next payment against the portal, then compare the latest invoice number, amount, dates, usage point and cost breakdown with the PDF. Enable additional disabled sensors in the entity settings as needed. Protect Home Assistant configuration and backups: config entries contain credentials and the session cache grants account access.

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