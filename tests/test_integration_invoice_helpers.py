"""Offline tests for invoice attribution and billing periods."""

from datetime import date
from pathlib import Path
import unittest

from custom_components.tauron.invoice_helpers import billing_period, match_corrected_invoice, match_usage_points


class InvoiceHelperTests(unittest.TestCase):
    def test_integration_uses_the_verified_cost_parser(self):
        root = Path(__file__).parents[1]
        self.assertEqual((root / "scripts" / "invoice_costs.py").read_bytes(),
                         (root / "custom_components" / "tauron" / "invoice_costs.py").read_bytes())

    def test_usage_point_matching_is_exact_and_handles_spaces(self):
        numbers = ["590123456789012345", "590987654321098765"]
        self.assertEqual(match_usage_points("PPE 590 123 456 789 012 345", numbers), {numbers[0]})
        self.assertEqual(match_usage_points("15901234567890123450", numbers), set())
        self.assertEqual(match_usage_points("590123456789012345 590987654321098765", numbers), set(numbers))

    def test_corrected_invoice_needs_one_complete_number(self):
        original, other = "E/AB/123456/0003/26", "E/AB/123456/0004/26"
        correction = f"{original}/1"
        numbers = [original, other, correction]
        self.assertIsNone(match_corrected_invoice(f"Korekta {correction}", correction, numbers))
        self.assertEqual(match_corrected_invoice(f"Korekta {correction} do {original}", correction, numbers), original)
        self.assertEqual(match_corrected_invoice("E/AB/123456/\n0003/26.", correction, numbers), original)
        self.assertIsNone(match_corrected_invoice(f"{original} {other}", correction, numbers))

    def test_only_one_valid_unique_period_is_selected(self):
        self.assertEqual(billing_period("01.01.2026 - 31.01.2026 01/01/2026 do 31/01/2026"),
                         (date(2026, 1, 1), date(2026, 1, 31)))
        self.assertIsNone(billing_period("01.01.2026 - 31.01.2026 01.02.2026 - 28.02.2026"))
        self.assertIsNone(billing_period("31.02.2026 - 01.03.2026"))