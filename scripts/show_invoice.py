import argparse
from collections import Counter
from dataclasses import fields
from datetime import datetime
from getpass import getpass
from importlib import import_module
from io import BytesIO
import logging
from pathlib import Path
import re
import sys

from pypdf import PdfReader
from tauron_api import TauronClient

inspection = import_module("scripts.inspect_invoice_ppe" if __package__ else "inspect_invoice_ppe")
invoice_costs = import_module("scripts.invoice_costs" if __package__ else "invoice_costs")
DATE_RANGE = inspection.DATE_RANGE
matching_points = inspection.matching_points


def extract_date_ranges(text: str) -> Counter:
    ranges = Counter()
    for match in DATE_RANGE.finditer(text):
        try:
            start, end = (
                datetime.strptime(re.sub(r"[/-]", ".", part), "%d.%m.%Y").date()
                for part in match.groups()
            )
        except ValueError:
            continue
        if start <= end:
            ranges[(start, end)] += 1
    return ranges


def display_document(document) -> None:
    print("\nDane z archiwum Taurona:")
    for field in fields(document):
        if field.name not in {"url", "details_url"}:
            value = getattr(document, field.name)
            print(f"  {field.name}: {value if value is not None else 'brak danych'}")
    print(f"  PDF dostepny: {'tak' if document.url else 'nie'}")
    print(f"  Zestawienie dostepne: {'tak' if document.details_url else 'nie'}")


def display_pdf_analysis(text: str, points) -> None:
    matches = matching_points(text, [point.number for point in points])
    print("\nPunkty poboru dopasowane do tekstu PDF:")
    if not matches:
        print("  Brak dopasowania; nie przypisano faktury do PPE.")
    for index in matches:
        point = points[index - 1]
        print(f"  PPE: {point.number}; medium: {point.medium}; adres: {point.address}")
        print(f"    taryfa: {point.tariff}; moc umowna: {point.contracted_power}; licznik: {point.meter_number}")
    if len(matches) > 1:
        print("  Uwaga: wiele punktow pasuje do faktury; przypisanie jest niejednoznaczne.")

    ranges = extract_date_ranges(text)
    print("\nZakresy dat z PDF (kandydaci, nie potwierdzony okres rozliczeniowy):")
    if not ranges:
        print("  Brak rozpoznanych zakresow.")
    for (start, end), count in sorted(ranges.items()):
        print(f"  {start} - {end}; dni wlacznie: {(end - start).days + 1}; wystapienia: {count}")
    if len(ranges) > 1:
        print("  Uwaga: wiele roznych zakresow; sprawdz wlasciwy okres na fakturze.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Pokaz dane jednej faktury z archiwum i PDF Taurona.")
    parser.add_argument("--number", help="Pelny numer faktury albo jej numeryczny identyfikator w archiwum")
    parser.add_argument("--payer", help="Numer platnika; wymagany, jesli konto ma kilku platnikow")
    parser.add_argument("--show-pdf-text", action="store_true", help="Wyswietl pelny tekst PDF, w tym dane osobowe")
    arguments = parser.parse_args()

    print("Uwaga: wynik zawiera dane osobowe i finansowe. Nie udostepniaj go publicznie.")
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

        if arguments.number:
            document = client.find_document(arguments.number, payer.number)
        else:
            page = client.get_documents(payer.number, kind="invoice", limit=1)
            document = page.items[0] if page.items else None
        if document is None:
            raise SystemExit("Nie znaleziono wskazanej faktury.")

        display_document(document)
        if not document.url:
            raise SystemExit("Faktura nie ma dostepnego PDF-u; analizy PPE i dat nie wykonano.")
        pdf = client.download_document(document)
        if not pdf.content.startswith(b"%PDF"):
            raise SystemExit("Pobrany dokument nie jest PDF-em.")
        reader = PdfReader(BytesIO(pdf.content))
        text = invoice_costs.extract_pdf_text(reader)
        print(f"\nPDF: {len(reader.pages)} stron; tekst: {'tak' if text.strip() else 'brak'}")
        points = client.get_usage_points(payer.number)
        display_pdf_analysis(text, points)
        costs = invoice_costs.extract_costs(text, document.amount_gross)
        print("\nKoszty brutto z PDF:")
        if costs is None:
            print("  Brak wiarygodnego podzialu: nieznany uklad, pozycje lub niezgodne sumy.")
        else:
            print(f"  Czesc stala: {costs.fixed} PLN")
            print(f"  Czesc zmienna: {costs.variable} PLN")
            print(f"  Sprzedaz: {costs.sales} PLN")
            print(f"  Dystrybucja: {costs.distribution} PLN")
            if costs.estimated_vat:
                print("  Czesc stala i zmienna: VAT rozdzielony proporcjonalnie, wartosci szacunkowe.")
                print("  Przy roznych stawkach VAT szacunek moze odbiegac od faktycznego podzialu.")
        average = invoice_costs.average_price(costs, document.consumption_kwh)
        print(f"  Srednia cena zmienna: {str(average) + ' PLN/kWh' if average is not None else 'brak danych'}")
        if arguments.show_pdf_text:
            print("\nPelny tekst PDF (dane wrazliwe):\n")
            print(text.replace(invoice_costs.PAGE_BREAK, "\n"))


def report_exception(exception_type, _exception, _traceback) -> None:
    print(f"Nie udalo sie pobrac lub przeanalizowac faktury ({exception_type.__name__}).", file=sys.stderr)


if __name__ == "__main__":
    sys.excepthook = report_exception
    main()