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