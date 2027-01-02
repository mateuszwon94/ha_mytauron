"""Synchronous Tauron data collection and invoice analysis."""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import chain, islice
from io import BytesIO
import logging

from requests import RequestException
from tauron_api import AuthenticationError, ParseError, PayerNotFoundError, TauronError, parsers
from tauron_api.client import EP_INVOICE_LIST, PAGE_INVOICES
from tauron_api.models import Document

from ._vendor.pypdf import PdfReader
from ._vendor.pypdf.errors import PyPdfError
from . import pdf_archive
from .invoice_costs import CostBreakdown, ProsumerSummary, extract_costs, extract_pdf_text, extract_prosumer
from .invoice_helpers import billing_period, match_corrected_invoice, match_usage_points

_LOGGER = logging.getLogger(__name__)
# Every read of a Tauron PDF logs long warnings about a missing optional font package.
logging.getLogger(f"{__package__}._vendor.pypdf").setLevel(logging.ERROR)
ARCHIVE_PAGE_SIZE = 20
HISTORY_ATTEMPTS = 3
PARSER_VERSION = 2
FAILED_COST_RETRY_INTERVAL = timedelta(days=1)


def explicitly_empty_invoices(client, payer) -> bool:
    """Recognize the portal's explicit empty table when the SDK has no context."""
    params = {"sid": payer.system, "pp": payer.number}
    page = client.request("GET", PAGE_INVOICES, params=params).text
    view_model = parsers.extract_view_model(page)
    body = [("startingIndex", "0"), ("searchTerm", ""), ("PickupMediumType", "")]
    body += parsers.jquery_params(view_model, "parentViewModel")
    response = client.request("POST", EP_INVOICE_LIST, data=body, params=params).json()
    if not isinstance(response, dict):
        return False
    html = response.get("ResultHtml") or ""
    balances = parsers.parse_balances(html)
    soup = parsers.soup_of(html)
    rows = soup.select("div.invoice-row")
    if len(rows) != 1 or len(balances) != 1 or balances[0][0].payer_number != payer.number:
        return False
    table = rows[0].find_next_sibling("div", class_="row-table-container")
    return bool(table is not None and table.select_one("[data-invoices]") is None
                and " ".join(table.stripped_strings).casefold() == "brak faktur sprawdź historię")


@dataclass(frozen=True)
class InvoiceAnalysis:
    """PDF-derived values and matching usage-point identifiers."""

    matches: frozenset[str]
    period_start: date | None
    period_end: date | None
    costs: CostBreakdown | None
    prosumer: ProsumerSummary | None = None


@dataclass(frozen=True)
class InvoiceData:
    """An archive document and its optional PDF analysis."""

    document: object
    analysis: InvoiceAnalysis | None


@dataclass(frozen=True)
class CorrectionData:
    """A correction invoice and the number of the invoice it corrects."""

    document: object
    original_number: str | None


@dataclass(frozen=True)
class PayerData:
    """Account data for one payer."""

    payer: object
    balance: object
    open_invoices: list | None
    open_invoice_count: int | None
    points: dict
    invoice: InvoiceData | None
    point_invoices: dict[str, InvoiceData]
    unread_message_count: int | None = None
    point_corrections: dict[str, CorrectionData] = field(default_factory=dict)


@dataclass
class InvoiceHistory:
    """Archived invoices and corrections of one usage point, oldest first."""

    invoices: list[InvoiceData] = field(default_factory=list)
    corrections: list[CorrectionData] = field(default_factory=list)


@dataclass
class HistoryResult:
    """Archived documents by payer and usage point, with counts of omitted ones."""

    points: dict[tuple[str, str], InvoiceHistory] = field(default_factory=dict)
    invoices: int = 0
    corrections: int = 0
    skipped: int = 0
    missing_costs: int = 0


class TauronDataClient:
    """Collect data with a single synchronous SDK session."""

    def __init__(self, client, cache: dict | None = None, pdf_folder: str | None = None, pdf_since: date | None = None):
        self.pdf_folder = pdf_folder
        self.pdf_since = pdf_since or date.min
        self.pdf_folder_available = True
        self.client = client
        self.cache = cache if cache is not None else {}
        self.stopped = False

    def _download_text(self, document) -> str | None:
        """Return the text of a document PDF, or None when it has none."""
        downloaded = self.client.download_document(document)
        if not downloaded.content.startswith(b"%PDF"):
            return None
        text = extract_pdf_text(PdfReader(BytesIO(downloaded.content)))
        return text if text.strip() else None

    def _analyze(self, payer_number: str, document, point_numbers: list[str],
                 force: bool = False) -> InvoiceAnalysis | None:
        if not document.url:
            return None
        key = f"{PARSER_VERSION}:{payer_number}:{document.id}:{document.sod_id}:{document.amount_gross}"
        cached = None if force else self.cache.get(key)
        if cached is not None:
            try:
                costs_checked_at = cached.get("costs_checked_at")
                retry_costs = (cached.get("costs") is None and
                               (not costs_checked_at or datetime.now(timezone.utc) -
                                datetime.fromisoformat(costs_checked_at) >= FAILED_COST_RETRY_INTERVAL))
                if cached.get("point_numbers") == sorted(point_numbers) and not retry_costs:
                    costs_data = cached.get("costs")
                    costs = CostBreakdown(
                        Decimal(costs_data["fixed"]), Decimal(costs_data["variable"]),
                        Decimal(costs_data["sales"]), Decimal(costs_data["distribution"]), costs_data["estimated_vat"],
                    ) if costs_data else None
                    return InvoiceAnalysis(
                        frozenset(cached["matches"]),
                        date.fromisoformat(cached["period_start"]) if cached["period_start"] else None,
                        date.fromisoformat(cached["period_end"]) if cached["period_end"] else None,
                        costs,
                        ProsumerSummary(**{name: Decimal(value) if value is not None else None
                                           for name, value in cached["prosumer"].items()})
                        if cached.get("prosumer") else None,
                    )
            except (AttributeError, KeyError, TypeError, ValueError):
                self.cache.pop(key, None)
        try:
            text = self._download_text(document)
            if text is None:
                return None
            matches = match_usage_points(text, point_numbers)
            period = billing_period(text)
            prosumer = extract_prosumer(text)
            costs = extract_costs(text, prosumer.gross if prosumer else document.amount_gross)
        except AuthenticationError:
            raise
        except (TauronError, RequestException, PyPdfError, OSError, ValueError):
            _LOGGER.warning("Unable to analyze an invoice PDF; will retry on the next update")
            return None
        analysis = InvoiceAnalysis(frozenset(matches), period[0] if period else None,
                                   period[1] if period else None, costs, prosumer)
        self.cache[key] = {
            "point_numbers": sorted(point_numbers), "matches": sorted(matches),
            "period_start": analysis.period_start.isoformat() if analysis.period_start else None,
            "period_end": analysis.period_end.isoformat() if analysis.period_end else None,
            "costs": {
                "fixed": str(costs.fixed), "variable": str(costs.variable), "sales": str(costs.sales),
                "distribution": str(costs.distribution), "estimated_vat": costs.estimated_vat,
            } if costs else None,
            "costs_checked_at": datetime.now(timezone.utc).isoformat() if costs is None else None,
            "prosumer": {name: str(value) if value is not None else None
                         for name, value in vars(prosumer).items()} if prosumer else None,
        }
        return analysis

    def _analyze_correction(self, payer_number: str, document, point_numbers: list[str],
                            force: bool = False) -> dict | None:
        """Return the cached usage points and original invoice number of a correction."""
        key = f"correction:{PARSER_VERSION}:{payer_number}:{document.id}:{document.sod_id}:{document.amount_gross}"
        cached = None if force else self.cache.get(key)
        if (isinstance(cached, dict) and cached.get("point_numbers") == sorted(point_numbers)
                and isinstance(cached.get("matches"), list) and "original_number" in cached):
            return cached
        if not document.url:
            return None
        text = self._download_text(document)
        if text is None:
            return None
        invoice_numbers = [invoice.number for invoice in self.client.iter_documents(payer_number, kind="invoice")]
        self.cache[key] = {
            "point_numbers": sorted(point_numbers),
            "matches": sorted(match_usage_points(text, point_numbers)),
            "original_number": match_corrected_invoice(text, document.number, invoice_numbers),
        }
        return self.cache[key]

    def _invoice_documents(self, payer_number: str, open_invoices: list | None):
        """Return invoices, newest first, including open ones that the archive does not list yet."""
        archived = self.client.iter_documents(payer_number, kind="invoice", page_size=ARCHIVE_PAGE_SIZE)
        if not open_invoices:
            return archived
        # The archive is read lazily: a new invoice can only be missing from its first page.
        first = list(islice(archived, ARCHIVE_PAGE_SIZE))
        known = {document.number.strip() for document in first}
        newest = max((document.issue_date for document in first if document.issue_date), default=date.min)
        pending = []
        for item in open_invoices:
            kind = item.type.casefold()
            if (not kind.startswith("faktura") or "korekt" in kind or not item.document_url
                    or item.number.strip() in known or item.issue_date is None or item.issue_date < newest):
                continue
            pending.append(Document(
                id=item.number, number=item.number.strip(), doc_type="FV", doc_group=None, kind=0,
                kind_label=item.type, is_correction=False, amount_gross=item.amount_to_pay, amount_net=None,
                issue_date=item.issue_date, due_date=item.due_date, consumption_kwh=None, status="Do zapłaty",
                customer_number=payer_number, sod_id=None, url=item.document_url, details_url=None,
            ))
        pending.sort(key=lambda document: document.issue_date, reverse=True)
        return chain(pending, first, archived)

    def _save_pdfs(self, payer_number: str, open_invoices: list | None, point_numbers: list[str]) -> None:
        """Save new invoices and corrections to the folder chosen in the options."""
        if not self.pdf_folder:
            return
        folder = pdf_archive.available_folder(self.pdf_folder)
        self.pdf_folder_available = folder is not None
        if folder is None:
            return
        try:
            documents = [document for document in chain(
                self._invoice_documents(payer_number, open_invoices),
                self.client.iter_documents(payer_number, kind="correction"),
            ) if document.url and document.issue_date and document.issue_date >= self.pdf_since]
        except AuthenticationError:
            raise
        except (TauronError, RequestException, OSError, ValueError) as error:
            _LOGGER.warning("Unable to list invoices to save (%s); will retry on the next update", type(error).__name__)
            return
        for document in documents:
            try:
                if pdf_archive.is_saved(folder, document.number):
                    continue
                analysis = None if document.is_correction else self._analyze(payer_number, document, point_numbers)
                name = pdf_archive.file_name(
                    "Tauron korekta" if document.is_correction else "Tauron", document.number,
                    analysis.period_start if analysis else None, analysis.period_end if analysis else None,
                    document.issue_date)
                pdf_archive.save(folder, name, self.client.download_document(document).content)
            except AuthenticationError:
                raise
            except (TauronError, RequestException, OSError, ValueError) as error:
                _LOGGER.warning("Unable to save an invoice PDF (%s); will retry on the next update", type(error).__name__)

    def _latest_corrections(self, payer_number: str, points: dict) -> dict[str, CorrectionData]:
        """Find the newest correction invoice of every point without failing the whole update."""
        result = {}
        unresolved = set(points)
        if not unresolved:
            return result
        try:
            for document in self.client.iter_documents(payer_number, kind="correction", page_size=ARCHIVE_PAGE_SIZE):
                if document.doc_type.upper() != "FK":
                    continue
                analysis = self._analyze_correction(payer_number, document, list(points))
                if analysis is None or not analysis["matches"]:
                    break
                matches = set(analysis["matches"])
                if len(matches) == 1 and matches <= unresolved:
                    result[next(iter(matches))] = CorrectionData(document, analysis["original_number"])
                unresolved -= matches
                if not unresolved:
                    break
        except AuthenticationError:
            raise
        except (TauronError, RequestException, PyPdfError, OSError, ValueError):
            _LOGGER.warning("Unable to retrieve correction invoices; will retry on the next update")
        return result

    def _analyze_archived(self, analyze, payer_number: str, document, point_numbers: list[str], force: bool):
        """Analyze an archived document, retrying because one failure would leave a gap in the history."""
        if not document.url:
            return None
        for _attempt in range(HISTORY_ATTEMPTS):
            if self.stopped:
                raise TauronError("The invoice history import was stopped")
            try:
                analysis = analyze(payer_number, document, point_numbers, force)
            except AuthenticationError:
                raise
            except (TauronError, RequestException, PyPdfError, OSError, ValueError):
                continue
            if analysis is not None:
                return analysis
        return None

    def fetch_history(self, force: bool = False) -> HistoryResult:
        """Read every archived invoice and correction that belongs to exactly one usage point."""
        result = HistoryResult()
        for payer in self.client.get_payers(refresh=True):
            point_numbers = [point.number for point in self.client.get_usage_points(payer.number) if point.number]
            if not point_numbers:
                continue
            try:
                open_invoices = self.client.get_open_invoices(payer.number)
            except (ParseError, PayerNotFoundError):
                open_invoices = None
            for document in reversed(list(self._invoice_documents(payer.number, open_invoices))):
                if document.doc_type.upper() != "FV" or document.is_correction:
                    continue
                analysis = self._analyze_archived(self._analyze, payer.number, document, point_numbers, force)
                if analysis is None or len(analysis.matches) != 1 or document.issue_date is None:
                    result.skipped += 1
                    continue
                key = (payer.number, next(iter(analysis.matches)))
                result.points.setdefault(key, InvoiceHistory()).invoices.append(InvoiceData(document, analysis))
                result.invoices += 1
                result.missing_costs += analysis.costs is None
            for document in reversed(list(self.client.iter_documents(payer.number, kind="correction"))):
                if document.doc_type.upper() != "FK":
                    continue
                analysis = self._analyze_archived(self._analyze_correction, payer.number, document,
                                                  point_numbers, force)
                if analysis is None or len(analysis["matches"]) != 1 or document.issue_date is None:
                    result.skipped += 1
                    continue
                key = (payer.number, analysis["matches"][0])
                result.points.setdefault(key, InvoiceHistory()).corrections.append(
                    CorrectionData(document, analysis["original_number"]))
                result.corrections += 1
        return result

    def fetch(self) -> dict[str, PayerData]:
        """Read payer balances, open documents, points and recent invoices."""
        result = {}
        payers = self.client.get_payers(refresh=True)
        if not payers:
            raise TauronError("No payers returned")
        try:
            unread_message_count = 0
            for message in self.client.iter_messages():
                if message.unread is None:
                    _LOGGER.warning("Unread message count is unavailable: a message has no read status")
                    unread_message_count = None
                    break
                if message.unread:
                    unread_message_count += 1
        except AuthenticationError:
            raise
        except (TauronError, RequestException, OSError, ValueError):
            _LOGGER.warning("Unread message count is unavailable: could not retrieve messages")
            unread_message_count = None
        for payer in payers:
            balance = self.client.get_balance(payer.number)
            try:
                open_invoices = self.client.get_open_invoices(payer.number)
                open_invoice_count = len(self.client.get_open_invoices(payer.number, type="fv"))
            except (ParseError, PayerNotFoundError):
                try:
                    empty = explicitly_empty_invoices(self.client, payer)
                except AuthenticationError:
                    raise
                except (TauronError, RequestException, OSError, ValueError):
                    empty = False
                if empty:
                    open_invoices = []
                    open_invoice_count = 0
                else:
                    _LOGGER.warning("Open-document details are unavailable for a Tauron payer")
                    open_invoices = None
                    open_invoice_count = None
            try:
                usage_points = self.client.get_usage_points(payer.number)
            except (ParseError, PayerNotFoundError):
                _LOGGER.warning("Usage-point details are unavailable for a Tauron payer")
                usage_points = []
            points = {point.number: point for point in usage_points if point.number}
            self._save_pdfs(payer.number, open_invoices, list(points))
            documents = self._invoice_documents(payer.number, open_invoices)
            invoice = None
            point_invoices = {}
            unresolved = set(points)
            for document in documents:
                if document.doc_type.upper() != "FV" or document.is_correction:
                    continue
                analysis = self._analyze(payer.number, document, list(points))
                entry = InvoiceData(document, analysis)
                if invoice is None:
                    invoice = entry
                if analysis is None or not analysis.matches:
                    break
                if len(analysis.matches) == 1:
                    point_number = next(iter(analysis.matches))
                    if point_number in unresolved:
                        point_invoices[point_number] = entry
                unresolved -= analysis.matches
                if not unresolved:
                    break
            result[payer.number] = PayerData(payer, balance, open_invoices, open_invoice_count,
                                             points, invoice, point_invoices, unread_message_count,
                                             self._latest_corrections(payer.number, points))
        return result