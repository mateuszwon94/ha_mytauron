"""Offline tests of the statistics built from archived invoices."""

from datetime import date, datetime, timezone
from decimal import Decimal
import unittest

from custom_components.tauron.history import document_values, statistic_rows


def day_start(day):
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 1, 8, 10, 30, tzinfo=timezone.utc)
        self.values = document_values([(date(2026, 1, 1), Decimal("100")), (date(2026, 1, 3), None),
                                       (date(2026, 1, 5), Decimal("40"))], day_start)

    def rows(self, **kwargs):
        return {row["start"]: row for row in
                statistic_rows(self.values, self.now, day_start, kwargs.pop("averaged", False), **kwargs)}

    def test_values_last_until_next_document_and_unknown_ones_leave_a_gap(self):
        rows = self.rows()
        self.assertEqual([(start.day, row["state"]) for start, row in rows.items()],
                         [(1, 100), (2, 100), (5, 40), (6, 40), (7, 40), (8, 40)])
        self.assertEqual(rows[day_start(date(2026, 1, 6))]["last_reset"], day_start(date(2026, 1, 5)))
        self.assertEqual(self.rows(averaged=True)[day_start(date(2026, 1, 2))],
                         {"start": day_start(date(2026, 1, 2)), "mean": 100, "min": 100, "max": 100})

    def test_sums_join_the_recorded_ones(self):
        newest = day_start(date(2026, 1, 5))
        first, last = day_start(date(2026, 1, 1)), day_start(date(2026, 1, 8))
        cases = (
            (None, 0),
            ({"state": 40, "sum": 500, "last_reset": newest.timestamp()}, 500),
            ({"state": 30, "sum": 500, "last_reset": newest.timestamp()}, 510),
            ({"state": 100, "sum": 500, "last_reset": first.timestamp()}, 540),
        )
        for recorded, expected in cases:
            with self.subTest(recorded=recorded):
                rows = self.rows(last=recorded)
                self.assertEqual(rows[last]["sum"], expected)
                self.assertEqual(rows[first]["sum"], expected - 40)

    def test_recorded_hours_are_corrected_except_the_current_one(self):
        recorded = datetime(2026, 1, 2, 7, tzinfo=timezone.utc)
        current = datetime(2026, 1, 8, 10, tzinfo=timezone.utc)
        rows = self.rows(existing=[recorded.timestamp(), current.timestamp()])
        self.assertEqual(rows[recorded]["state"], 100)
        self.assertNotIn(current, rows)

    def test_last_document_of_a_day_wins(self):
        values = document_values([(date(2026, 1, 1), 1), (date(2026, 1, 1), 2)], day_start)
        self.assertEqual([item.value for item in values], [2])
