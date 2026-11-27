from getpass import getpass
from pathlib import Path

from tauron_api import TauronClient


def main() -> None:
    username = input("Tauron login: ").strip()
    password = getpass("Tauron password: ")
    session_file = Path(".cache/tauron/session.json")

    with TauronClient(username, password, session_file=session_file) as client:
        payers = client.get_payers()
        if not payers:
            raise RuntimeError("No payers were found for this account.")

        print(f"Found {len(payers)} payer(s).")
        pdf_downloaded = False
        for index, payer in enumerate(payers, start=1):
            balance = client.get_balance(payer.number)
            print(f"\nPayer {index} ({payer.medium})")
            print(f"  Total balance: {balance.total} PLN")
            for name in ("overdue", "current", "combined"):
                breakdown = getattr(balance, name)
                amount = breakdown.total if breakdown is not None else "unavailable"
                print(f"  {name.capitalize()}: {amount} PLN")

            documents = client.get_documents(payer.number, kind="invoice", limit=100)
            print(f"  Invoice archive: {documents.total} invoice(s)")
            if pdf_downloaded:
                continue
            invoice = next((document for document in documents.items if document.url), None)
            if invoice is None:
                continue

            print(f"  Latest invoice date: {invoice.issue_date or 'unavailable'}")
            print(f"  Latest invoice gross amount: {invoice.amount_gross} PLN")
            pdf = client.download_document(invoice)
            if not pdf.content.startswith(b"%PDF"):
                raise RuntimeError("Downloaded invoice does not have a PDF signature.")
            print(f"  PDF download: OK ({len(pdf.content)} bytes)")
            pdf_downloaded = True

        if not pdf_downloaded:
            print("No downloadable invoice found; PDF check skipped.")


if __name__ == "__main__":
    main()