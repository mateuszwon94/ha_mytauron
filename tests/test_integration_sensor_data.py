"""Tests for Home Assistant sensor values and invoice attributes."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
import unittest

from custom_components.tauron.data import InvoiceAnalysis, InvoiceData, PayerData
from custom_components.tauron.invoice_costs import CostBreakdown, ProsumerSummary
from custom_components.tauron.sensor_data import invoice_values, payer_values, point_values


class SensorDataTests(unittest.TestCase):
    def test_payer_and_point_values_preserve_money_and_dates(self):
        breakdown = SimpleNamespace(total=Decimal("4"), receivable=Decimal("3"), interest_note=Decimal("1"))
        balance = SimpleNamespace(total=Decimal("9"), overdue=breakdown, current=None, combined=breakdown)
        payer = SimpleNamespace(next_payment_amount=Decimal("5"), next_payment_due=date(2026, 1, 1))
        point = SimpleNamespace(number="590123456789012345", address="Address", medium="Power", tariff="G11",
                                contracted_power="5 kW", meter_number="1234")
        document = SimpleNamespace(amount_gross=Decimal("120"), number="FV/1", issue_date=date(2026, 1, 1),
                                   due_date=None, status="Paid", doc_type="FV", amount_net=Decimal("100"),
                                   consumption_kwh=Decimal("100"))
        costs = CostBreakdown(Decimal("20"), Decimal("100"), Decimal("60"), Decimal("60"), True)
        analysis = InvoiceAnalysis(frozenset({point.number}), date(2026, 1, 1), date(2026, 1, 31), costs)
        invoice = InvoiceData(document, analysis)
        data = PayerData(payer, balance, [SimpleNamespace(amount_to_pay=Decimal("2.50"))], 1,
                         {point.number: point}, invoice, {point.number: invoice})
        payer_result = payer_values(data)
        point_result = point_values(data, point.number)
        self.assertEqual(payer_result["overdue_receivable"], Decimal("3"))
        self.assertIsNone(payer_result["current"])
        self.assertEqual(payer_result["open_amount"], Decimal("2.50"))
        self.assertFalse(any(key.startswith("invoice") for key in payer_result))
        self.assertEqual(point_result["invoice_period_days"], 31)
        self.assertEqual(point_result["invoice_average_price"], Decimal("1.0000"))
        self.assertEqual(point_result["invoice_vat_method"], "estimated")
        self.assertEqual(point_result["point_tariff"], "G11")

    def test_prosumer_invoice_shows_the_amount_before_the_deposit(self):
        document = SimpleNamespace(amount_gross=Decimal("10"), number="FV/1", issue_date=None, due_date=None,
                                   status="", doc_type="FV", amount_net=None, consumption_kwh=None)
        settlement = ProsumerSummary(Decimal("30"), Decimal("10"), Decimal("20"), Decimal("40"), Decimal("5"))
        values = invoice_values(InvoiceData(document, InvoiceAnalysis(frozenset(), None, None, None, settlement)))
        self.assertEqual((values["invoice"], values["invoice_to_pay"], values["invoice_deposit_used"]),
                         (Decimal("30"), Decimal("10"), Decimal("20")))
        self.assertEqual((values["invoice_consumption"], values["invoice_exported"]), (Decimal("40"), Decimal("5")))

    def test_missing_invoice_does_not_invent_zero_values(self):
        payer = SimpleNamespace(next_payment_amount=None, next_payment_due=None)
        balance = SimpleNamespace(total=Decimal("0"), overdue=None, current=None, combined=None)
        data = PayerData(payer, balance, [], 0, {}, None, {})
        values = payer_values(data)
        self.assertNotIn("invoice", values)
        self.assertEqual(values["open_amount"], Decimal("0"))