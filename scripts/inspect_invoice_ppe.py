import argparse
from datetime import datetime
from getpass import getpass
from io import BytesIO
from itertools import islice
import logging
from pathlib import Path
import re
import sys

from pypdf import PdfReader
from pypdf.errors import PyPdfError
from requests import RequestException
from tauron_api import TauronClient, TauronError


DATE_RANGE = re.compile(
    r"(?<!\d)(\d{2}[./-]\d{2}[./-]\d{4})\s*(?:-|–|—|do)\s*"
    r"(\d{2}[./-]\d{2}[./-]\d{4})(?!\d)",
    re.IGNORECASE,
)
PPE_LABEL = re.compile(r"\bp\s*\.?\s*p\s*\.?\s*e\.?\b|punkt\w*\s+poboru", re.IGNORECASE)


def matching_points(text: str, numbers: list[str | None]) -> list[int]:
    matches = []
    for index, number in enumerate(numbers, start=1):
        if not number:
            continue
        normalized = re.sub(r"[\s./-]", "", number)
        if len(normalized) < 8 or not normalized.isalnum():
            continue
        pattern = r"(?<![\w])" + r"[\s./-]*".join(map(re.escape, normalized)) + r"(?![\w])"
        if re.search(pattern, text, re.IGNORECASE):
            matches.append(index)
    return matches


def date_range_count(text: str) -> int:
    count = 0
    for match in DATE_RANGE.finditer(text):
        try:
            start = datetime.strptime(re.sub(r"[/-]", ".", match[1]), "%d.%m.%Y")
            end = datetime.strptime(re.sub(r"[/-]", ".", match[2]), "%d.%m.%Y")
        except ValueError:
            continue
        if start <= end:
            count += 1
    return count


def nonnegative_int(value: str) -> int:
    result = int(value)
    if result < 0:
        raise argparse.ArgumentTypeError("Must be nonnegative.")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect recent invoice PDFs without printing personal data.")
    parser.add_argument("--limit", type=nonnegative_int, default=5, help="Invoices per payer (default: 5; 0: all).")
    arguments = parser.parse_args()

    logging.getLogger("pypdf").setLevel(logging.CRITICAL)
    username = input("Tauron login: ").strip()
    password = getpass("Tauron password: ")
    session_file = Path(__file__).resolve().parents[1] / ".cache/tauron/session.json"
    with TauronClient(username, password, session_file=session_file) as client:
        payers = client.get_payers()
        if not payers:
            print("No payers found; no invoices inspected.")
            return

        for payer_index, payer in enumerate(payers, start=1):
            try:
                points = client.get_usage_points(payer.number)
            except (TauronError, RequestException, OSError, ValueError) as error:
                print(f"\nPayer {payer_index}: usage point lookup failed ({type(error).__name__})")
                continue
            numbers = [point.number for point in points]
            print(f"\nPayer {payer_index}: {len(points)} usage point(s); "
                  f"{sum(bool(number) for number in numbers)} with an identifier")
            documents = client.iter_documents(
                payer.number, kind="invoice", page_size=min(arguments.limit, 100) if arguments.limit else 100
            )
            if arguments.limit:
                documents = islice(documents, arguments.limit)
            print(f"Inspecting {'all invoices' if arguments.limit == 0 else f'up to {arguments.limit} recent invoices'}")

            for document_index, document in enumerate(documents, start=1):
                label = f"  Invoice {document_index} ({document.doc_type})"
                if not document.url:
                    print(f"{label}: no PDF URL")
                    continue
                try:
                    pdf = client.download_document(document)
                    if not pdf.content.startswith(b"%PDF"):
                        raise ValueError("invalid PDF signature")
                    reader = PdfReader(BytesIO(pdf.content))
                    text = "\n".join(page.extract_text() or "" for page in reader.pages)
                except (TauronError, RequestException, PyPdfError, OSError, ValueError) as error:
                    print(f"{label}: PDF inspection failed ({type(error).__name__})")
                    continue

                matches = matching_points(text, numbers)
                match_label = ", ".join(str(index) for index in matches) or "none"
                print(f"{label}: pages={len(reader.pages)}, text={'yes' if text.strip() else 'no'}, "
                      f"PPE label={'yes' if PPE_LABEL.search(text) else 'no'}, "
                      f"matched point indices={match_label}, date ranges={date_range_count(text)}")
                if len(matches) > 1:
                    print("    Multiple points matched; the document cannot be assigned uniquely.")


def report_exception(exception_type, _exception, _traceback) -> None:
    print(f"Investigation failed ({exception_type.__name__}); no sensitive error details shown.", file=sys.stderr)


if __name__ == "__main__":
    sys.excepthook = report_exception
    main()