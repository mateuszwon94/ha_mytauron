"""Offline tests of the Tauron data collector."""

from datetime import date
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tauron_api import AuthenticationError, ParseError, TauronError
from tauron_api.models import OpenInvoice

from custom_components.tauron import pdf_archive
from custom_components.tauron.data import TauronDataClient, explicitly_empty_invoices
from custom_components.tauron.invoice_costs import CostBreakdown, ProsumerSummary
from custom_components.tauron.sensor_data import payer_values


class TauronDataTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.payer = SimpleNamespace(number="123")
        self.points = [SimpleNamespace(number="590123456789012345"),
                       SimpleNamespace(number="590987654321098765")]
        self.client.get_payers.return_value = [self.payer]
        self.client.iter_messages.return_value = []
        self.client.get_balance.return_value = object()
        self.client.get_open_invoices.return_value = []
        self.client.get_usage_points.return_value = self.points
        self.document = SimpleNamespace(id="1", number="FV/1", sod_id="a", amount_gross=Decimal("10"),
                                        doc_type="FV", is_correction=False, url="/pdf")
        self.documents = [self.document]
        self.client.iter_documents.side_effect = lambda *args, **kwargs: iter(self.documents)
        self.client.download_document.return_value.content = b"%PDF fake"

    def test_shared_pypdf_package_is_not_used(self):
        code = ("import sys; sys.modules['pypdf'] = None; import custom_components.tauron.data as data; "
                "from io import BytesIO; from custom_components.tauron._vendor.pypdf import PdfWriter; "
                "writer = PdfWriter(); writer.add_blank_page(10, 10); output = BytesIO(); writer.write(output); "
                "assert len(data.PdfReader(output).pages) == 1")
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_ppe_attribution_and_cached_pdf(self):
        page = SimpleNamespace(extract_text=lambda: "PPE 590123456789012345 01.01.2026 - 31.01.2026")
        collector = TauronDataClient(self.client)
        costs = CostBreakdown(Decimal("2"), Decimal("8"), Decimal("5"), Decimal("5"))
        with patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])), \
             patch("custom_components.tauron.data.extract_costs", return_value=costs):
            first = collector.fetch()["123"]
            second = collector.fetch()["123"]
        self.assertIn(self.points[0].number, first.point_invoices)
        self.assertNotIn(self.points[1].number, first.point_invoices)
        self.assertEqual(second.invoice.analysis.period_start.isoformat(), "2026-01-01")
        self.client.download_document.assert_called_once()
        restored = TauronDataClient(self.client, dict(collector.cache))
        self.assertIn(self.points[0].number, restored.fetch()["123"].point_invoices)
        self.client.download_document.assert_called_once()

    def test_prosumer_settlement_is_used_for_costs_and_cached(self):
        settlement = ProsumerSummary(Decimal("30"), Decimal("10"), Decimal("20"), Decimal("40"), None)
        costs = CostBreakdown(Decimal("10"), Decimal("20"), Decimal("15"), Decimal("15"))
        page = SimpleNamespace(extract_text=lambda: "PPE 590123456789012345")
        collector = TauronDataClient(self.client)
        with patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])), \
             patch("custom_components.tauron.data.extract_prosumer", return_value=settlement), \
             patch("custom_components.tauron.data.extract_costs", return_value=costs) as extract:
            collector.fetch()
        self.assertEqual(extract.call_args.args[1], Decimal("30"))
        restored = TauronDataClient(self.client, json.loads(json.dumps(collector.cache))).fetch()["123"]
        self.assertEqual(restored.point_invoices[self.points[0].number].analysis.prosumer, settlement)
        self.client.download_document.assert_called_once()

    def test_incomplete_cached_costs_are_recomputed(self):
        key = "2:123:1:a:10"
        cache = {key: {"point_numbers": sorted(point.number for point in self.points),
                       "matches": [self.points[0].number], "period_start": None,
                       "period_end": None, "costs": None}}
        collector = TauronDataClient(self.client, cache)
        page = SimpleNamespace(extract_text=lambda: "PPE 590123456789012345")
        costs = CostBreakdown(Decimal("2"), Decimal("8"), Decimal("5"), Decimal("5"))
        with patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])), \
             patch("custom_components.tauron.data.extract_costs", return_value=costs):
            result = collector.fetch()["123"]
        self.assertEqual(result.point_invoices[self.points[0].number].analysis.costs, costs)
        self.assertEqual(collector.cache[key]["costs"]["fixed"], "2")
        self.client.download_document.assert_called_once()

    def test_unparseable_costs_are_not_downloaded_again_on_every_update(self):
        collector = TauronDataClient(self.client)
        page = SimpleNamespace(extract_text=lambda: "PPE 590123456789012345")
        with patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])), \
             patch("custom_components.tauron.data.extract_costs", return_value=None):
            first = collector.fetch()["123"]
            second = collector.fetch()["123"]
        self.assertIsNone(first.point_invoices[self.points[0].number].analysis.costs)
        self.assertIsNone(second.point_invoices[self.points[0].number].analysis.costs)
        self.client.download_document.assert_called_once()

    def test_expired_incomplete_costs_are_recomputed(self):
        key = "2:123:1:a:10"
        cache = {key: {"point_numbers": sorted(point.number for point in self.points),
                       "matches": [self.points[0].number], "period_start": None,
                       "period_end": None, "costs": None,
                       "costs_checked_at": "2000-01-01T00:00:00+00:00"}}
        collector = TauronDataClient(self.client, cache)
        page = SimpleNamespace(extract_text=lambda: "PPE 590123456789012345")
        costs = CostBreakdown(Decimal("2"), Decimal("8"), Decimal("5"), Decimal("5"))
        with patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])), \
             patch("custom_components.tauron.data.extract_costs", return_value=costs):
            result = collector.fetch()["123"]
        self.assertEqual(result.point_invoices[self.points[0].number].analysis.costs, costs)
        self.client.download_document.assert_called_once()

    def test_failed_or_ambiguous_pdf_does_not_assign_older_invoice(self):
        older = SimpleNamespace(id="2", number="FV/2", sod_id="b", amount_gross=Decimal("10"),
                                doc_type="FV", is_correction=False, url="/pdf")
        self.documents = [self.document, older]
        self.client.download_document.return_value.content = b"invalid"
        result = TauronDataClient(self.client).fetch()["123"]
        self.assertEqual(result.invoice.document, self.document)
        self.assertEqual(result.point_invoices, {})
        self.client.download_document.assert_called_once()

    def test_missing_open_invoice_context_keeps_balance_without_inventing_zero(self):
        self.client.get_open_invoices.side_effect = ParseError("missing context")
        self.client.get_balance.return_value = SimpleNamespace(total=Decimal("0"), overdue=None,
                                                               current=None, combined=None)
        self.payer.next_payment_amount = None
        self.payer.next_payment_due = None
        self.documents = []
        with patch("custom_components.tauron.data.explicitly_empty_invoices", return_value=False):
            result = TauronDataClient(self.client).fetch()["123"]
        values = payer_values(result)
        self.assertEqual(values["balance"], Decimal("0"))
        self.assertIsNone(values["open_invoice_count"])
        self.assertIsNone(values["open_amount"])

    def test_explicit_empty_portal_table_is_zero_but_other_responses_are_not(self):
        payer = SimpleNamespace(number="12345678", system="T18")
        client = Mock()
        response = {
            "ResultHtml": '<div class="invoice-row">Numer adresata: 12345678</div>'
                          '<div class="row-table-container"><div>Brak faktur</div>'
                          '<a>Sprawdź historię</a></div>'
        }
        client.request.return_value.json.return_value = response
        with patch("custom_components.tauron.data.parsers.extract_view_model", return_value={}):
            self.assertTrue(explicitly_empty_invoices(client, payer))
            response["ResultHtml"] = response["ResultHtml"].replace("Brak faktur", "Błąd serwera")
            self.assertFalse(explicitly_empty_invoices(client, payer))

    def open_invoice(self, number, day, **kwargs):
        return OpenInvoice(**{"number": number, "type": "Faktura", "issue_date": date(2026, 2, day), "info": None,
                              "due_date": None, "amount_to_pay": Decimal("7"), "charge_id": None,
                              "document_url": "/new", **kwargs})

    def test_open_invoice_missing_from_the_archive_is_the_latest_one(self):
        self.document.issue_date = date(2026, 2, 5)
        self.client.get_usage_points.return_value = self.points[:1]
        self.client.get_open_invoices.return_value = [
            self.open_invoice("OLD", 1), self.open_invoice(" FV/1 ", 5), self.open_invoice("NOTE", 9, type="Nota"),
            self.open_invoice("FK/1", 9, type="Faktura korekta"), self.open_invoice("NO PDF", 9, document_url=None),
            self.open_invoice("FV/2", 8),
        ]
        page = SimpleNamespace(extract_text=lambda: "PPE 590123456789012345")
        collector = TauronDataClient(self.client)
        with patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])):
            latest = collector.fetch()["123"].point_invoices[self.points[0].number].document
            self.assertEqual((latest.number, latest.url, latest.amount_gross), ("FV/2", "/new", Decimal("7")))
            history = collector.fetch_history().points[("123", self.points[0].number)]
        self.assertEqual([item.document.number for item in history.invoices], ["FV/1", "FV/2"])

    def test_pdfs_are_saved_once_since_the_chosen_date(self):
        def invoice(number, day, **kwargs):
            return SimpleNamespace(**{**vars(self.document), "number": number, "issue_date": date(2026, 2, day),
                                      **kwargs})

        self.client.iter_documents.side_effect = lambda *args, **kwargs: iter(
            [self.correction("FK/1", issue_date=date(2026, 2, 9))] if kwargs["kind"] == "correction"
            else [invoice("FV/3", 8), invoice("FV/2", 5), invoice("FV/1", 1)])
        page = SimpleNamespace(extract_text=lambda: "PPE 590123456789012345 01.01.2026 - 31.01.2026")
        with TemporaryDirectory() as directory, \
             patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])):
            folder = Path(directory)
            (folder / "my name FV_2.pdf").touch()
            collector = TauronDataClient(self.client, None, directory, date(2026, 2, 5))
            collector.fetch()
            self.assertEqual(sorted(path.name for path in folder.iterdir()),
                             ["2026-01 Tauron FV_3.pdf", "2026-02 Tauron korekta FK_1.pdf", "my name FV_2.pdf"])
            self.assertEqual((folder / "2026-01 Tauron FV_3.pdf").read_bytes(), b"%PDF fake")
            downloads = self.client.download_document.call_count
            collector.fetch()
            self.assertEqual(self.client.download_document.call_count, downloads)

    def test_one_failed_download_does_not_stop_the_others(self):
        self.documents = [SimpleNamespace(**{**vars(self.document), "number": number, "issue_date": date(2026, 2, 5)})
                          for number in ("FV/2", "FV/1")]
        pdf = self.client.download_document.return_value

        def download(document):
            if document.number == "FV/2":
                raise TauronError("no image")
            return pdf

        self.client.download_document.side_effect = download
        with TemporaryDirectory() as directory:
            TauronDataClient(self.client, None, directory).fetch()
            self.assertEqual([path.name for path in Path(directory).iterdir()], ["2026-02 Tauron FV_1.pdf"])

    def test_read_only_pdf_folder_is_unavailable(self):
        self.document.issue_date = date(2026, 2, 5)
        with TemporaryDirectory() as directory, \
             patch("custom_components.tauron.pdf_archive.TemporaryFile", side_effect=OSError("read-only")):
            collector = TauronDataClient(self.client, None, directory)
            self.assertIn("123", collector.fetch())
            self.assertFalse(collector.pdf_folder_available)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_share_lost_while_writing_does_not_raise(self):
        with TemporaryDirectory() as directory, patch.object(Path, "write_bytes", side_effect=OSError("lost")), \
             patch.object(Path, "unlink", side_effect=OSError("lost")):
            self.assertFalse(pdf_archive.save(Path(directory), "Tauron.pdf", b"%PDF fake"))

    def test_missing_pdf_folder_keeps_the_data_and_is_not_created(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory) / "nas"
            collector = TauronDataClient(self.client, None, str(folder))
            self.document.issue_date = date(2026, 2, 5)
            self.assertIn("123", collector.fetch())
            self.assertFalse(collector.pdf_folder_available)
            self.assertFalse(folder.exists())

    def correction(self, number, **kwargs):
        return SimpleNamespace(**{"id": number, "number": number, "sod_id": "c", "amount_gross": Decimal("-5"),
                                  "doc_type": "FK", "is_correction": True, "url": "/pdf", **kwargs})

    def test_latest_correction_is_assigned_and_cached(self):
        original = "E/AB/123456/0003/26"
        self.document.number = original
        self.document.url = None
        corrections = [self.correction("NB/1", doc_type="NB"), self.correction(f"{original}/1"),
                       self.correction("OLDER")]
        self.client.iter_documents.side_effect = (
            lambda *args, **kwargs: iter(corrections if kwargs["kind"] == "correction" else [self.document]))
        self.client.get_usage_points.return_value = self.points[:1]
        page = SimpleNamespace(extract_text=lambda: f"{original}/1 do faktury {original} PPE 590123456789012345")
        collector = TauronDataClient(self.client)
        with patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])):
            collector.fetch()
            result = collector.fetch()["123"]
        correction = result.point_corrections[self.points[0].number]
        self.assertIs(correction.document, corrections[1])
        self.assertEqual(correction.original_number, original)
        self.assertEqual(result.point_invoices, {})
        self.client.download_document.assert_called_once()

    def test_correction_failure_keeps_other_data_but_auth_errors_propagate(self):
        error = TauronError("unavailable")

        def documents(*args, **kwargs):
            if kwargs["kind"] == "correction":
                raise error
            return iter([])

        self.client.iter_documents.side_effect = documents
        self.assertEqual(TauronDataClient(self.client).fetch()["123"].point_corrections, {})
        error = AuthenticationError("expired")
        with self.assertRaises(AuthenticationError):
            TauronDataClient(self.client).fetch()

    def test_history_reads_whole_archive_and_retries_downloads(self):
        def invoice(number, month, **kwargs):
            return SimpleNamespace(**{**vars(self.document), "id": number, "number": number,
                                      "issue_date": date(2026, month, 1), **kwargs})

        newest, unreadable, oldest = invoice("3", 3), invoice("2", 2, url=None), invoice("1", 1)
        correction = self.correction("FK/1", issue_date=date(2026, 2, 5))
        self.client.iter_documents.side_effect = (
            lambda *args, **kwargs: iter([correction] if kwargs["kind"] == "correction"
                                         else [newest, unreadable, oldest]))
        pdf = self.client.download_document.return_value
        self.client.download_document.side_effect = [TauronError("temporary"), pdf, pdf, pdf]
        page = SimpleNamespace(extract_text=lambda: "PPE 590123456789012345")
        collector = TauronDataClient(self.client)
        with patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])), \
             patch("custom_components.tauron.data.extract_costs", return_value=None):
            result = collector.fetch_history()
            history = result.points[("123", self.points[0].number)]
            self.assertEqual([item.document for item in history.invoices], [oldest, newest])
            self.assertEqual([item.document for item in history.corrections], [correction])
            self.assertEqual((result.invoices, result.corrections, result.skipped, result.missing_costs), (2, 1, 1, 2))
            self.client.download_document.reset_mock(side_effect=True)
            collector.fetch_history()
            self.client.download_document.assert_not_called()
            collector.fetch_history(force=True)
            self.assertEqual(self.client.download_document.call_count, 3)
            collector.stopped = True
            with self.assertRaises(TauronError):
                collector.fetch_history()

    def test_no_payers_is_an_update_failure(self):
        self.client.get_payers.return_value = []
        with self.assertRaises(TauronError):
            TauronDataClient(self.client).fetch()

    def test_unread_messages_are_counted_once_for_all_payers(self):
        self.client.get_payers.return_value = [self.payer, SimpleNamespace(number="456")]
        self.client.iter_messages.return_value = [SimpleNamespace(unread=True), SimpleNamespace(unread=False),
                                                  SimpleNamespace(unread=True)]
        self.documents = []
        result = TauronDataClient(self.client).fetch()
        self.assertEqual(result["123"].unread_message_count, 2)
        self.assertEqual(result["456"].unread_message_count, 2)
        self.client.iter_messages.assert_called_once_with()

    def test_unknown_message_status_or_fetch_failure_does_not_invent_zero(self):
        self.documents = []
        self.assertEqual(TauronDataClient(self.client).fetch()["123"].unread_message_count, 0)
        self.client.iter_messages.return_value = [SimpleNamespace(unread=None)]
        self.assertIsNone(TauronDataClient(self.client).fetch()["123"].unread_message_count)

        def interrupted_messages():
            yield SimpleNamespace(unread=True)
            raise TauronError("unavailable")

        self.client.iter_messages.side_effect = interrupted_messages
        self.assertIsNone(TauronDataClient(self.client).fetch()["123"].unread_message_count)
        self.client.iter_messages.side_effect = AuthenticationError("expired")
        with self.assertRaises(AuthenticationError):
            TauronDataClient(self.client).fetch()

    def test_multiple_point_matches_are_not_attributed(self):
        page = SimpleNamespace(extract_text=lambda: "590123456789012345 590987654321098765")
        with patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])):
            result = TauronDataClient(self.client).fetch()["123"]
        self.assertIsNotNone(result.invoice)
        self.assertEqual(result.point_invoices, {})

    def test_corrupt_cached_analysis_is_reloaded(self):
        key = "2:123:1:a:10"
        collector = TauronDataClient(self.client, {key: {"point_numbers": sorted(p.number for p in self.points)}})
        page = SimpleNamespace(extract_text=lambda: "590123456789012345")
        with patch("custom_components.tauron.data.PdfReader", return_value=SimpleNamespace(pages=[page])):
            result = collector.fetch()["123"]
        self.assertIn(self.points[0].number, result.point_invoices)
        self.client.download_document.assert_called_once()

    def test_scans_more_than_one_page_to_find_other_point(self):
        self.documents = [SimpleNamespace(id=str(index), number=f"FV/{index}", sod_id=str(index),
                                          amount_gross=Decimal("10"), doc_type="FV", is_correction=False,
                                          url="/pdf") for index in range(21)]
        pages = [SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: self.points[0].number)])] * 20
        pages.append(SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: self.points[1].number)]))
        with patch("custom_components.tauron.data.PdfReader", side_effect=pages):
            result = TauronDataClient(self.client).fetch()["123"]
        self.assertEqual(set(result.point_invoices), {point.number for point in self.points})
        self.assertEqual(result.point_invoices[self.points[1].number].document.id, "20")
        self.client.iter_documents.assert_any_call("123", kind="invoice", page_size=20)