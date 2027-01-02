import argparse
import contextlib
import unittest
from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from requests import ConnectionError as RequestsConnectionError
from tauron_api import AuthenticationError, TauronClient

from scripts import inspect_invoice_ppe, summarize_invoices
from scripts.invoice_costs import (
    PAGE_BREAK, ProsumerSummary, average_price, extract_costs, extract_prosumer, parse_legacy_section, parse_section,
)
from scripts.inspect_invoice_ppe import date_range_count, matching_points
from scripts.show_invoice import extract_date_ranges
from scripts.summarize_invoices import invoice_days, invoice_documents, nonnegative_int


class InspectInvoiceTests(unittest.TestCase):
    def test_extract_modern_invoice_costs_and_average(self):
        text = "\n".join([
            "Sprzedaż energii elektrycznej",
            "Szczegóły rozliczenia",
            "Nazwa Ilość Jednostka Cena netto Wartość netto VAT Kwota VAT Wartość brutto",
            "Energia elektryczna czynna",
            "całodobowa 155 kWh 0,50200 77,81 23 17,90 95,71",
            "Razem za sprzedaż energii 77,81 17,90 95,71",
            "Dystrybucja energii elektrycznej",
            "Szczegóły rozliczenia",
            "Nazwa Ilość Jednostka Cena netto Wartość netto VAT Kwota VAT Wartość brutto",
            "Składnik zmienny stawki sieciowej całodobowa 155 kWh 0,24640 38,19 23 8,78 46,97",
            "Stawka jakościowa całodobowa 155 kWh 0,03320 5,15 23 1,18 6,33",
            "Opłata OZE całodobowa 155 kWh 0,00730 1,13 23 0,26 1,39",
            "Opłata kogeneracyjna całodobowa 155 kWh 0,00300 0,47 23 0,11 0,58",
            "Opłata mocowa 1 mc 17,18000 17,18 23 3,95 21,13",
            "Stawka opłaty abonamentowej 1 mc 0,00000 0,00 23 0,00 0,00",
            "Składnik stały stawki sieciowej 1 mc 10,86000 10,86 23 2,50 13,36",
            "Razem za dystrybucję energii 72,98 16,78 89,76",
            "",
        ])
        costs = extract_costs(text + text, Decimal("185.47"))
        self.assertIsNotNone(costs)
        assert costs is not None
        self.assertEqual((costs.fixed, costs.variable, costs.sales, costs.distribution),
                         tuple(map(Decimal, ("34.49", "150.98", "95.71", "89.76"))))
        self.assertEqual(average_price(costs, Decimal("155")), Decimal("0.9741"))
        self.assertEqual(extract_costs(text.replace(" 1 mc ", " 1 zł/mc "), Decimal("185.47")), costs)
        self.assertIsNone(average_price(costs, Decimal("0")))
        self.assertIsNone(average_price(costs, None))
        self.assertIsNone(extract_costs(text.replace("Opłata OZE", "Opłata nieznana"), Decimal("185.47")))
        self.assertIsNone(extract_costs(text.replace("Opłata OZE", "Opłata OZE dodatkowa"), Decimal("185.47")))
        self.assertIsNone(extract_costs(text + text.replace("Opłata OZE", "Opłata nieznana"), Decimal("185.47")))
        self.assertIsNone(extract_costs(text, Decimal("185.48")))

    def test_multiple_continuation_rows_require_known_variable_charge(self):
        text = ("Opłata OZE całodobowa 1 kWh 0,00730 1,00 23 0,23 1,23\n"
                "całodobowa 1 kWh 0,00730 2,00 23 0,46 2,46")
        self.assertEqual(parse_section(text, "distribution"), (Decimal("0"), Decimal("3.69")))
        self.assertIsNone(parse_section(text.split("\n")[1], "distribution"))

    def test_extract_two_zone_invoice_with_fixed_sales_charge(self):
        text = "\n".join([
            "Sprzedaż energii elektrycznej",
            "Nazwa Ilość Jednostka Cena netto Wartość netto VAT Kwota VAT Wartość brutto",
            "Energia czynna szczytowa 100 kWh 0,60000 60,00 23 13,80 73,80",
            "pozaszczytowa 200 kWh 0,40000 80,00 23 18,40 98,40",
            "Opłata handlowa 1 mc 10,00000 10,00 23 2,30 12,30",
            "Razem za sprzedaż energii 150,00 34,50 184,50",
            "Dystrybucja energii elektrycznej",
            "Nazwa Ilość Jednostka Cena netto Wartość netto VAT Kwota VAT Wartość brutto",
            "Składnik zmienny stawki sieciowej szczytowa 100 kWh 0,30000 30,00 23 6,90 36,90",
            "pozaszczytowa 200 kWh 0,10000 20,00 23 4,60 24,60",
            "Opłata kogeneracyjna szczyt 100 kWh 0,01000 1,00 23 0,23 1,23",
            "pozaszczyt 200 kWh 0,01000 2,00 23 0,46 2,46",
            "Opłata mocowa 1 mc 20,00000 20,00 23 4,60 24,60",
            "Razem za dystrybucję energii 73,00 16,79 89,79", "",
        ])
        costs = extract_costs(text, Decimal("274.29"))
        self.assertIsNotNone(costs)
        assert costs is not None
        self.assertEqual((costs.fixed, costs.variable, costs.sales, costs.distribution),
                         tuple(map(Decimal, ("36.90", "237.39", "184.50", "89.79"))))
        self.assertIsNone(extract_costs(text.replace("Opłata handlowa", "Opłata nieznana"), Decimal("274.29")))

    def test_extract_prosumer_settlement_only_when_amounts_add_up(self):
        text = "\n".join([
            "Pobrano z sieci 1 300 kWh", "Wprowadzono do sieci 50 kWh",
            "3. Wynik rozliczenia (1+2) 1 274,29 zł",
            "4. Rozliczenie depozytu Nota nr ND/1/26 (4) 200,00 zł",
            "Wartość za energię elektryczną i usługi dystrybucji Do zapłaty 1 074,29 zł",
        ])
        self.assertEqual(extract_prosumer(text), ProsumerSummary(
            *map(Decimal, ("1274.29", "1074.29", "200.00", "1300", "50"))))
        self.assertIsNone(extract_prosumer(text.replace("200,00", "200,01")))
        self.assertIsNone(extract_prosumer(text.replace("3. Wynik", "3. Inny wynik")))
        without_energy = extract_prosumer(text.replace("kWh", ""))
        assert without_energy is not None
        self.assertIsNone(without_energy.exported)

    def test_legacy_reading_types_include_estimated_and_customer_reads(self):
        text = "\n".join(["Energia elektryczna czynna", "całodobowa", "1(S)", "2(O)", "0,30360", "0,30"])
        self.assertEqual(parse_legacy_section(text, "sales"), (Decimal("0"), Decimal("0.30")))

    def test_extract_legacy_invoice_costs_with_estimated_vat(self):
        text = "\n".join([
            "Sprzedaż energii", "Energia elektryczna czynna", "całodobowa", "0,40970", "63,50",
            "Dystrybucja energii", "Opłata dystr. zm. całodobowa", "0,19190", "29,74",
            "Opłata OZE całodobowa", "0,00090", "0,14", "Opłata kogeneracyjna całodobowa", "0,00406", "0,63",
            "Opłata dystrybucyjna stała", "6,43000", "6,43", "Opłata przejściowa", "0,33000", "0,33",
            "Opłata mocowa", "9,46000", "9,46", "Opłata abonamentowa", "4,56000", "4,56",
            "Razem", "155", "114,79", "Podsumowanie zużycia", "Netto VAT Brutto",
            "w tym sprzedaż energii", "63,50", "3,18", "66,68",
            "w tym dystrybucja energii", "51,29", "2,56", "53,85", "Razem", "120,53",
        ])
        costs = extract_costs(text, Decimal("120.53"))
        self.assertIsNotNone(costs)
        assert costs is not None
        self.assertTrue(costs.estimated_vat)
        self.assertEqual((costs.fixed, costs.variable, costs.sales, costs.distribution),
                         tuple(map(Decimal, ("21.82", "98.71", "66.68", "53.85"))))
        self.assertIsNone(extract_costs(text.replace("Opłata przejściowa", "Opłata nieznana"), Decimal("120.53")))

    def test_legacy_zero_consumption_and_split_rate_periods(self):
        empty_text = "\n".join([
            "Sprzedaż energii", "Energia elektryczna czynna", "całodobowa", "0(I)", "0,30360", "0,00",
            "Dystrybucja energii", "Opłata dystr. zm. całodobowa", "0,18290", "0,00",
            "Opłata OZE całodobowa", "0,00220", "0,00", "Opłata kogeneracyjna całodobowa", "0,00000", "0,00",
            "Opłata dystrybucyjna stała", "5,93000", "7,29", "Opłata przejściowa", "0,02000", "0,02",
            "Opłata mocowa", "1,87000", "2,30", "Opłata abonamentowa", "4,56000", "9,12",
            "Razem", "0", "18,73", "Podsumowanie zużycia",
            "w tym sprzedaż energii", "0,00", "0,00", "0,00",
            "w tym dystrybucja energii", "18,73", "4,31", "23,04", "Razem",
        ])
        costs = extract_costs(empty_text, Decimal("23.04"))
        self.assertIsNotNone(costs)
        assert costs is not None
        self.assertEqual((costs.fixed, costs.variable), (Decimal("23.04"), Decimal("0.00")))
        self.assertIsNone(average_price(costs, Decimal("0")))

        split_text = "\n".join([
            "Sprzedaż energii", "Energia elektryczna czynna", "całodobowa", "1(S)", "0,30360", "0,30",
            "Energia elektryczna czynna", "całodobowa", "1(I)", "0,40970", "0,00",
            "Dystrybucja energii", "Opłata dystr. zm. całodobowa", "1(S)", "0,18290", "0,18",
            "Opłata OZE całodobowa", "0,00220", "0,00",
            "Opłata kogeneracyjna całodobowa", "0,00000", "0,00",
            "Opłata dystrybucyjna stała", "6,43000", "6,43", "Opłata przejściowa", "0,02000", "0,02",
            "Opłata mocowa", "2,37000", "2,37", "Opłata abonamentowa", "4,56000", "4,56",
            "Razem", "1", "13,86", "Podsumowanie zużycia",
            "w tym sprzedaż energii", "0,30", "0,07", "0,37",
            "w tym dystrybucja energii", "13,56", "0,71", "14,27", "Razem",
        ])
        costs = extract_costs(split_text, Decimal("14.64"))
        self.assertIsNotNone(costs)
        assert costs is not None
        self.assertTrue(costs.estimated_vat)
        self.assertEqual(costs.fixed + costs.variable, Decimal("14.64"))
        self.assertEqual((costs.sales, costs.distribution), (Decimal("0.37"), Decimal("14.27")))

    def test_extract_2024_invoice_costs_with_optional_coefficient(self):
        text = "\n".join([
            "Rozliczenie Sprzedaży Energii Elektrycznej za okres od 14/01/2024 do 08/02/2024",
            "Opis Strefa Jednostka miary Ilość Cena netto Wartość brutto (zł)",
            "Energia elektryczna czynna", "całodobowa kWh 120 0,41470 49,76 23 11,44 61,20",
            "Ogółem wartość : 49,76 11,44 61,20",
            "Rozliczenie opłat za usługi dystrybucji za okres od 14/01/2024 do 08/02/2024",
            "Opis Jednostka Ilość współczynnik Cena Wartość brutto (zł)",
            "Składnik stały stawki", "sieciowej mc 1 6,43000 6,43 23 1,48 7,91",
            "Stawka opłaty przejściowej mc 1 0,33000 0,33 23 0,08 0,41",
            "Stawka jakościowa", "całodobowa kWh 120 0,00950 1,14 23 0,26 1,40",
            "Składnik zmienny stawki sieciowej całodobowa kWh 120 0,18240 21,89 23 5,03 26,92",
            "Opłata OZE całodobowa kWh 120 1 0,00000 0,00 23 0,00 0,00",
            "Opłata kogeneracyjna całodobowa kWh 120 1 0,00618 0,74 23 0,17 0,91",
            "Stawka opłaty abonamentowej zł/mc 1 4,56000 4,56 23 1,05 5,61",
            "Opłata mocowa zł/mc 1 10,64000 10,64 23 2,45 13,09",
            "Ogółem wartość : 45,73 10,52 56,25", "",
        ])
        costs = extract_costs(text, Decimal("117.45"))
        self.assertIsNotNone(costs)
        assert costs is not None
        self.assertEqual((costs.fixed, costs.variable, costs.sales, costs.distribution),
                         tuple(map(Decimal, ("27.02", "90.43", "61.20", "56.25"))))
        self.assertFalse(costs.estimated_vat)
        split_headers = text.replace("Wartość brutto (zł)", "Wartość\nbrutto (zł)")
        self.assertEqual(extract_costs(split_headers, Decimal("117.45")), costs)
        continuation = (PAGE_BREAK + "Footer metadata\nOpis / strefa Jednostka Ilość Wartość brutto (zł)\n"
                "Opłata mocowa zł/mc 1 10,64000 10,64 23 2,45 13,09")
        multipage = text.replace("Opłata mocowa zł/mc 1 10,64000 10,64 23 2,45 13,09", continuation)
        self.assertEqual(extract_costs(multipage, Decimal("117.45")), costs)
        unknown_before_header = multipage.replace("Footer metadata", "Nieznana oplata mc 1 2,00")
        self.assertIsNone(extract_costs(unknown_before_header, Decimal("117.45")))
        unknown_after_header = multipage.replace("Opłata mocowa", "Nieznana opłata")
        self.assertIsNone(extract_costs(unknown_after_header, Decimal("117.45")))

    def test_exact_and_spaced_identifiers_match_without_duplicates(self):
        points = ["590123456789012345", "590987654321098765", None]
        text = "PPE 590 123 456 789 012 345; again 590123456789012345"
        self.assertEqual(matching_points(text, points), [1])

    def test_multiple_matches_are_reported(self):
        points: list[str | None] = ["590123456789012345", "590987654321098765"]
        self.assertEqual(matching_points("590123456789012345 / 590987654321098765", points), [1, 2])

    def test_partial_number_and_short_identifier_do_not_match(self):
        self.assertEqual(matching_points("15901234567890123450 1234", ["590123456789012345", "1234"]), [])

    def test_date_range_count_rejects_invalid_and_reversed_ranges(self):
        text = "01.01.2026 - 31.01.2026; 31.02.2026 - 01.03.2026; 10.02.2026 - 01.02.2026"
        self.assertEqual(date_range_count(text), 1)

    def test_extract_date_ranges_deduplicates_and_counts(self):
        text = "01.01.2026 - 31.01.2026; 01/01/2026 do 31/01/2026; 31.02.2026 - 01.03.2026"
        ranges = extract_date_ranges(text)
        self.assertEqual(len(ranges), 1)
        (start, end), count = next(iter(ranges.items()))
        self.assertEqual((end - start).days + 1, 31)
        self.assertEqual(count, 2)

    def test_extracts_identifier_and_range_from_generated_pdf(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=600, height=800)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
        })
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 50 700 Td (PPE 590123456789012345 01.01.2026 - 31.01.2026) Tj ET")
        page[NameObject("/Contents")] = stream
        content = BytesIO()
        writer.write(content)
        content.seek(0)
        text = PdfReader(content).get_page(0).extract_text()
        self.assertEqual(matching_points(text, ["590123456789012345"]), [1])
        self.assertEqual(date_range_count(text), 1)

    def test_summary_limit_and_all(self):
        client = Mock()
        client.iter_documents.side_effect = lambda *args, **kwargs: iter(range(8))
        self.assertEqual(list(invoice_documents(client, "payer", 5)), list(range(5)))
        self.assertEqual(list(invoice_documents(client, "payer", 0)), list(range(8)))
        self.assertEqual(nonnegative_int("0"), 0)
        with self.assertRaises(argparse.ArgumentTypeError):
            nonnegative_int("-1")

    def test_summary_displays_consumption_zero_and_missing(self):
        documents = [
            SimpleNamespace(id="1", number="FV/1", consumption_kwh=Decimal("0"),
                            amount_gross=Decimal("12.00"), issue_date=None, url=None),
            SimpleNamespace(id="2", number="FV/2", consumption_kwh=None,
                            amount_gross=Decimal("10.00"), issue_date=None, url=None),
        ]
        client = Mock()
        client.get_payers.return_value = [SimpleNamespace(number="123")]
        client.get_payer.return_value = SimpleNamespace(number="123")
        client.iter_documents.return_value = iter(documents)
        output = StringIO()
        with patch.object(summarize_invoices, "TauronClient") as client_class, \
             patch.object(summarize_invoices, "getpass", return_value=""), \
             patch("builtins.input", return_value=""), \
             patch("sys.argv", ["summarize_invoices"]), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(StringIO()):
            client_class.return_value.__enter__.return_value = client
            summarize_invoices.main()
        lines = [line.split(" | ") for line in output.getvalue().splitlines() if " | " in line]
        self.assertEqual([column.strip() for column in lines[0]], [
            "Number faktury", "Zużycie (kWh)", "Ogółem (PLN)", "Stala (PLN)",
            "Zmienna (PLN)", "Średnia (PLN/kWh)", "Data faktury", "Dni wlacznie",
        ])
        self.assertEqual([column.strip() for column in lines[1]], [
            "FV/1", "0", "12.00", "brak danych", "brak danych", "brak danych", "brak daty", "brak PDF",
        ])
        self.assertEqual([column.strip() for column in lines[2]], [
            "FV/2", "brak danych", "10.00", "brak danych", "brak danych", "brak danych", "brak daty", "brak PDF",
        ])

    def test_summary_displays_calculated_values_in_requested_columns(self):
        document = SimpleNamespace(number="FV/3", consumption_kwh=Decimal("10"),
                                   amount_gross=Decimal("12.00"), issue_date=date(2026, 1, 15), url="/pdf")
        client = Mock()
        client.get_payers.return_value = [SimpleNamespace(number="123")]
        client.get_payer.return_value = SimpleNamespace(number="123")
        client.iter_documents.return_value = iter([document])
        costs = SimpleNamespace(fixed=Decimal("2.00"), variable=Decimal("10.00"), estimated_vat=False)
        output = StringIO()
        with patch.object(summarize_invoices, "TauronClient") as client_class, \
             patch.object(summarize_invoices, "getpass", return_value=""), \
             patch.object(summarize_invoices, "load_pdf_text", return_value=("text", None)), \
             patch.object(summarize_invoices, "days_from_text", return_value="31"), \
             patch.object(summarize_invoices.invoice_costs, "extract_costs", return_value=costs), \
             patch("builtins.input", return_value=""), \
             patch("sys.argv", ["summarize_invoices"]), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(StringIO()):
            client_class.return_value.__enter__.return_value = client
            summarize_invoices.main()
        rows = [line.split(" | ") for line in output.getvalue().splitlines() if " | " in line]
        self.assertEqual([column.strip() for column in rows[1]],
                         ["FV/3", "10", "12.00", "2.00", "10.00", "1.0000", "2026-01-15", "31"])

    def test_inspection_all_invoices_and_default_limit(self):
        for limit, expected in [("0", 8), ("5", 5)]:
            client = Mock()
            client.get_payers.return_value = [SimpleNamespace(number="123")]
            client.get_usage_points.return_value = []
            client.iter_documents.return_value = iter(
                [SimpleNamespace(doc_type="FV", url=None) for _ in range(8)]
            )
            output = StringIO()
            with self.subTest(limit=limit), \
                 patch.object(inspect_invoice_ppe, "TauronClient") as client_class, \
                 patch.object(inspect_invoice_ppe, "getpass", return_value=""), \
                 patch("builtins.input", return_value=""), \
                 patch("sys.argv", ["inspect_invoice_ppe", "--limit", limit]), \
                 contextlib.redirect_stdout(output):
                client_class.return_value.__enter__.return_value = client
                inspect_invoice_ppe.main()
            self.assertEqual(output.getvalue().count("no PDF URL"), expected)
            client.iter_documents.assert_called_once_with("123", kind="invoice", page_size=100 if limit == "0" else 5)

    def test_inspection_all_fetches_multiple_archive_pages(self):
        client = TauronClient()
        document = SimpleNamespace(doc_type="FV", url=None)
        pages = [SimpleNamespace(items=[document] * 100, total=101),
                 SimpleNamespace(items=[document], total=101)]
        output = StringIO()
        with patch.object(inspect_invoice_ppe, "TauronClient") as client_class, \
             patch.object(client, "get_payers", return_value=[SimpleNamespace(number="123")]), \
             patch.object(client, "get_usage_points", return_value=[]), \
             patch.object(client, "get_documents", side_effect=pages) as get_documents, \
             patch.object(inspect_invoice_ppe, "getpass", return_value=""), \
             patch("builtins.input", return_value=""), \
             patch("sys.argv", ["inspect_invoice_ppe", "--limit", "0"]), \
             contextlib.redirect_stdout(output):
            client_class.return_value.__enter__.return_value = client
            inspect_invoice_ppe.main()
        self.assertEqual(output.getvalue().count("no PDF URL"), 101)
        self.assertEqual([call.kwargs["offset"] for call in get_documents.call_args_list], [0, 100])

    def test_summary_days_with_pdf_and_missing_pdf(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=600, height=800)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                 NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
        })
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 50 700 Td (01.01.2026 - 31.01.2026) Tj ET")
        page[NameObject("/Contents")] = stream
        content = BytesIO()
        writer.write(content)
        client = Mock()
        client.download_document.return_value.content = content.getvalue()
        self.assertEqual(invoice_days(client, SimpleNamespace(url="/pdf")), "31")
        self.assertEqual(invoice_days(client, SimpleNamespace(url=None)), "brak PDF")

    def test_summary_retries_pdf_download_and_extraction(self):
        client = Mock()
        client.download_document.side_effect = [SimpleNamespace(content=b"bad")] * 3 + [
            SimpleNamespace(content=b"%PDF fake")
        ]
        page = Mock()
        page.extract_text.return_value = "01.01.2026 - 31.01.2026"
        with patch.object(summarize_invoices, "PdfReader", return_value=SimpleNamespace(pages=[page])):
            self.assertEqual(invoice_days(client, SimpleNamespace(url="/pdf")), "31")
        self.assertEqual(client.download_document.call_count, 4)

    def test_summary_stops_after_three_retries(self):
        client = Mock()
        client.download_document.return_value.content = b"bad"
        self.assertEqual(invoice_days(client, SimpleNamespace(url="/pdf")), "bledny PDF")
        self.assertEqual(client.download_document.call_count, 4)

    def test_summary_retries_network_errors_but_not_authentication(self):
        client = Mock()
        client.download_document.side_effect = RequestsConnectionError("offline")
        self.assertEqual(invoice_days(client, SimpleNamespace(url="/pdf")), "blad PDF")
        self.assertEqual(client.download_document.call_count, 4)
        client.reset_mock()
        client.download_document.side_effect = AuthenticationError("expired")
        with self.assertRaises(AuthenticationError):
            invoice_days(client, SimpleNamespace(url="/pdf"))
        self.assertEqual(client.download_document.call_count, 1)

    def test_summary_retries_download_after_pdf_extraction_error(self):
        client = Mock()
        client.download_document.return_value.content = b"%PDF fake"
        page = Mock()
        page.extract_text.side_effect = [OSError("invalid"), "01.01.2026 - 31.01.2026"]
        with patch.object(summarize_invoices, "PdfReader", return_value=SimpleNamespace(pages=[page])):
            self.assertEqual(invoice_days(client, SimpleNamespace(url="/pdf")), "31")
        self.assertEqual(client.download_document.call_count, 2)


if __name__ == "__main__":
    unittest.main()