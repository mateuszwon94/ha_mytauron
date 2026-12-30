"""Offline tests of the statistics built from archived invoices."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import unittest

from custom_components.tauron.history import document_values, statistic_rows, unknown_periods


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

    def test_averages_have_every_hour(self):
        rows = self.rows(averaged=True)
        self.assertEqual(len(rows), 2 * 24 + 3 * 24 + 10)
        hour = datetime(2026, 1, 2, 7, tzinfo=timezone.utc)
        self.assertEqual(rows[hour], {"start": hour, "mean": 100, "min": 100, "max": 100})

    def test_rows_start_on_full_hours_in_fractional_timezones(self):
        zone = timezone(timedelta(hours=5, minutes=30))

        def local_start(day):
            return datetime(day.year, day.month, day.day, tzinfo=zone)

        values = document_values([(date(2026, 1, 1), 100), (date(2026, 1, 3), 40)], local_start)
        boundary = datetime(2026, 1, 2, 18, tzinfo=timezone.utc)
        for averaged in (False, True):
            with self.subTest(averaged=averaged):
                rows = {row["start"]: row for row in statistic_rows(values, self.now, local_start, averaged)}
                self.assertTrue(all(start.minute == 0 for start in rows))
                self.assertEqual(rows[boundary]["mean" if averaged else "state"], 40)
        self.assertEqual({row["last_reset"] for row in statistic_rows(values, self.now, local_start, False)},
                         {item.start for item in values})

    def test_unknown_periods_end_at_the_next_document_or_now(self):
        self.assertEqual(unknown_periods(self.values, self.now),
                         [(day_start(date(2026, 1, 3)), day_start(date(2026, 1, 5)))])
        values = document_values([(date(2026, 1, 5), None), (date(2026, 1, 9), None)], day_start)
        self.assertEqual(unknown_periods(values, self.now), [(day_start(date(2026, 1, 5)), self.now)])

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
