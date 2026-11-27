import argparse
from getpass import getpass
from importlib import import_module
from io import BytesIO
from itertools import islice
import logging
from pathlib import Path
import sys

from pypdf import PdfReader
from pypdf.errors import PyPdfError
from requests import RequestException
from tauron_api import AuthenticationError, TauronClient, TauronError

invoice_analysis = import_module("scripts.show_invoice" if __package__ else "show_invoice")
invoice_costs = invoice_analysis.invoice_costs


def nonnegative_int(value: str) -> int:
    result = int(value)
    if result < 0:
        raise argparse.ArgumentTypeError("Limit nie moze byc ujemny.")
    return result


def invoice_documents(client, payer_number: str, limit: int):
    documents = client.iter_documents(payer_number, kind="invoice", page_size=min(limit, 100) if limit else 100)
    return islice(documents, limit) if limit else documents


def load_pdf_text(client, document) -> tuple[str | None, str | None]:
    if not document.url:
        return None, "brak PDF"
    error = "blad PDF"
    for _attempt in range(4):
        try:
            pdf = client.download_document(document)
            if not pdf.content.startswith(b"%PDF"):
                error = "bledny PDF"
                continue
            reader = PdfReader(BytesIO(pdf.content))
            text = invoice_costs.extract_pdf_text(reader)
            if not text.strip():
                error = "brak tekstu"
                continue
            return text, None
        except AuthenticationError:
            raise
        except (TauronError, RequestException, PyPdfError, OSError, ValueError):
            error = "blad PDF"
    return None, error


def days_from_text(text: str) -> str:
    ranges = invoice_analysis.extract_date_ranges(text)
    if not ranges:
        return "brak zakresu"
    if len(ranges) != 1:
        return "wiele zakresow"
    start, end = next(iter(ranges))
    return str((end - start).days + 1)


def invoice_days(client, document) -> str:
    text, error = load_pdf_text(client, document)
    return error if error is not None else days_from_text(text)


def print_table(rows: list[tuple[str, ...]]) -> None:
    headers = ("Number faktury", "Zużycie (kWh)", "Ogółem (PLN)", "Stala (PLN)", "Zmienna (PLN)",
               "Średnia (PLN/kWh)", "Data faktury", "Dni wlacznie")
    widths = [max(len(header), *(len(row[index]) for row in rows)) if rows else len(header)
              for index, header in enumerate(headers)]
    print(" | ".join(header.ljust(widths[index]) for index, header in enumerate(headers)))
    print("-+-".join("-" * width for width in widths))
    for row in rows:
        print(" | ".join(value.ljust(widths[index]) for index, value in enumerate(row)))


def main() -> None:
    parser = argparse.ArgumentParser(description="Podsumowanie faktur z archiwum Taurona.")
    parser.add_argument("--limit", type=nonnegative_int, default=5, help="Liczba faktur (domyslnie 5, 0 = wszystkie)")
    parser.add_argument("--payer", help="Numer platnika; wymagany, jesli konto ma kilku platnikow")
    arguments = parser.parse_args()

    print("Uwaga: wynik zawiera dane finansowe i numery faktur. Nie udostepniaj go publicznie.")
    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    username = input("Tauron login: ").strip()
    password = getpass("Tauron password: ")
    session_file = Path(__file__).resolve().parents[1] / ".cache/tauron/session.json"
    with TauronClient(username, password, session_file=session_file) as client:
        payers = client.get_payers()
        if not payers:
            raise SystemExit("Nie znaleziono platnikow.")
        if not arguments.payer and len(payers) > 1:
            print("Dostepni platnicy:")
            for payer in payers:
                print(f"  {payer.number}: {payer.medium}, {payer.address}")
            raise SystemExit("Wybierz platnika za pomoca --payer.")
        payer = client.get_payer(arguments.payer)
        rows = []
        for document in invoice_documents(client, payer.number, arguments.limit):
            print(f"Analiza faktury {len(rows) + 1}...", file=sys.stderr)
            text, error = load_pdf_text(client, document)
            days = error if error is not None else days_from_text(text)
            costs = invoice_costs.extract_costs(text, document.amount_gross) if text is not None else None
            average = invoice_costs.average_price(costs, document.consumption_kwh)
            estimate_mark = "*" if costs is not None and costs.estimated_vat else ""
            rows.append((str(document.number),
                         str(document.consumption_kwh) if document.consumption_kwh is not None else "brak danych",
                         str(document.amount_gross), f"{costs.fixed}{estimate_mark}" if costs else "brak danych",
                         f"{costs.variable}{estimate_mark}" if costs else "brak danych",
                         f"{average}{estimate_mark}" if average is not None else "brak danych",
                         str(document.issue_date) if document.issue_date else "brak daty", days))
        print_table(rows)
        if not rows:
            print("Nie znaleziono faktur.")
        print("Dni to kandydat obliczony z jedynego zakresu dat w PDF, nie potwierdzony okres rozliczeniowy.")
        print("* VAT w czesci stalej i zmiennej rozdzielono proporcjonalnie: wartosci szacunkowe.")
        print("  Przy roznych stawkach VAT szacunek moze odbiegac od faktycznego podzialu.")


def report_exception(exception_type, _exception, _traceback) -> None:
    print(f"Nie udalo sie pobrac faktur ({exception_type.__name__}).", file=sys.stderr)


if __name__ == "__main__":
    sys.excepthook = report_exception
    main()