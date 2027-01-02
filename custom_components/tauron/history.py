"""Build and import the long-term statistics of invoice sensors."""

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import partial

from .const import DOMAIN
from .sensor_data import correction_values, invoice_values

AVERAGED_KEYS = frozenset({"invoice_period_days", "invoice_average_price"})
HOUR = timedelta(hours=1)
INVOICE_KEYS = ("invoice", "invoice_amount_net", "invoice_consumption", "invoice_period_days", "invoice_fixed",
                "invoice_variable", "invoice_sales", "invoice_distribution", "invoice_average_price",
                "invoice_to_pay", "invoice_deposit_used", "invoice_exported")
CORRECTION_KEYS = ("correction",)
HISTORY_KEYS = frozenset((*INVOICE_KEYS, *CORRECTION_KEYS))


@dataclass(frozen=True)
class DocumentValue:
    """A sensor value that applies from the document issue date until the next document."""

    start: datetime
    value: float | None


def document_values(documents: Iterable[tuple[date, object]], day_start: Callable) -> list[DocumentValue]:
    """Convert dated values, oldest first, keeping the last document issued on each day."""
    by_day = dict(documents)
    return [DocumentValue(day_start(day), float(value) if value is not None else None)
            for day, value in sorted(by_day.items())]


def unknown_periods(values: list[DocumentValue], now: datetime) -> list[tuple[datetime, datetime]]:
    """Return the periods of documents without a value, where stored statistics are no longer valid."""
    ends = [item.start for item in values[1:]] + [now]
    return [(item.start, min(end, now)) for item, end in zip(values, ends)
            if item.value is None and item.start < now]


def sum_at_newest(newest: DocumentValue, last: dict | None) -> float:
    """Return the sum the recorder has, or will have, for the newest document.

    Imported sums end at this value, so the recorder continues them without a jump.
    """
    if last is None or last.get("sum") is None or last.get("state") is None:
        return 0.0
    if last.get("last_reset") == newest.start.timestamp():
        return last["sum"] + newest.value - last["state"]
    return last["sum"] + newest.value


def statistic_rows(values: list[DocumentValue], now: datetime, day_start: Callable, averaged: bool,
                   existing: Iterable[float] = (), last: dict | None = None) -> list[dict]:
    """Return the statistics of the hours covered by the documents.

    Averages need every hour, as the recorder stores, because longer periods weigh all rows equally.
    Sums need only a row for every day and for every hour already stored, whose value may be corrected.
    An hour in which a new document starts belongs to that document, like the recorder's last state.
    """
    known = [item for item in values if item.value is not None]
    if not known:
        return []
    current_hour = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    hours = {datetime.fromtimestamp(timestamp, timezone.utc) for timestamp in existing}
    if averaged:
        hour = values[0].start.astimezone(timezone.utc).replace(minute=0)
        while hour < current_hour:
            hours.add(hour)
            hour += HOUR
    else:
        day = values[0].start.date()
        while (start := day_start(day)) < current_hour:
            hours.add(start.astimezone(timezone.utc).replace(minute=0))
            day += timedelta(days=1)

    total = sum_at_newest(known[-1], last) - sum(item.value for item in known)
    rows = []
    index = -1
    for hour in sorted(hours):
        if hour >= current_hour:
            break
        while index + 1 < len(values) and values[index + 1].start < hour + HOUR:
            index += 1
            total += values[index].value or 0.0
        if index < 0 or values[index].value is None:
            continue
        value = values[index].value
        if averaged:
            rows.append({"start": hour, "mean": value, "min": value, "max": value})
        else:
            rows.append({"start": hour, "state": value, "sum": total, "last_reset": values[index].start})
    return rows


async def async_clear_periods(hass, recorder, entity_id: str, periods: list[tuple[datetime, datetime]]) -> None:
    """Delete the statistics of the periods and wait until the recorder has done it."""
    for start, end in periods:
        done = asyncio.Event()
        recorder.async_clear_statistics([entity_id], start_time=start, end_time=end,
                                        on_done=partial(hass.loop.call_soon_threadsafe, done.set))
        await done.wait()


async def async_import_statistics_history(hass, entry, history) -> int:
    """Write archived values to the statistics of enabled sensors and return the number of sensors."""
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.models import StatisticMeanType
    from homeassistant.components.recorder.statistics import (
        async_import_statistics,
        get_last_short_term_statistics,
        get_last_statistics,
        get_metadata,
        statistics_during_period,
    )
    from homeassistant.const import UnitOfEnergy, UnitOfTime
    from homeassistant.helpers import entity_registry as er
    from homeassistant.util import dt as dt_util
    from homeassistant.util.unit_conversion import DurationConverter, EnergyConverter

    recorder = get_instance(hass)
    registry = er.async_get(hass)
    units = {"invoice_consumption": (UnitOfEnergy.KILO_WATT_HOUR, EnergyConverter),
             "invoice_exported": (UnitOfEnergy.KILO_WATT_HOUR, EnergyConverter),
             "invoice_period_days": (UnitOfTime.DAYS, DurationConverter),
             "invoice_average_price": ("PLN/kWh", None)}
    imported = 0
    for (payer_number, point_number), documents in history.points.items():
        dated = [(item.document.issue_date, invoice_values(item)) for item in documents.invoices]
        corrections = [(item.document.issue_date, correction_values(item)) for item in documents.corrections]
        for key in (*INVOICE_KEYS, *CORRECTION_KEYS):
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{entry.entry_id}:{payer_number}:{point_number}:{key}")
            if entity_id is None or registry.async_get(entity_id).disabled:
                continue
            source = corrections if key in CORRECTION_KEYS else dated
            values = document_values(((day, item.get(key)) for day, item in source), dt_util.start_of_local_day)
            if not values:
                continue

            unit, converter = units.get(key, ("PLN", None))
            stored = await recorder.async_add_executor_job(partial(get_metadata, hass, statistic_ids={entity_id}))
            if entity_id in stored:
                await async_clear_periods(hass, recorder, entity_id, unknown_periods(values, dt_util.utcnow()))
            if not any(item.value is not None for item in values):
                continue
            stored_unit = stored[entity_id][1]["unit_of_measurement"] if entity_id in stored else unit
            if converter is not None and stored_unit != unit:
                values = [DocumentValue(item.start, None if item.value is None
                                        else converter.convert(item.value, unit, stored_unit)) for item in values]
                unit = stored_unit

            averaged = key in AVERAGED_KEYS
            types = {"mean"} if averaged else {"state", "sum", "last_reset"}
            existing = await recorder.async_add_executor_job(
                statistics_during_period, hass, values[0].start, None, {entity_id}, "hour", None, types)
            last = None
            if not averaged:
                for query in (get_last_short_term_statistics, get_last_statistics):
                    found = await recorder.async_add_executor_job(query, hass, 1, entity_id, False, types)
                    if found.get(entity_id):
                        last = found[entity_id][0]
                        break
            rows = statistic_rows(values, dt_util.utcnow(), dt_util.start_of_local_day, averaged,
                                  (row["start"] for row in existing.get(entity_id, [])), last)
            if not rows:
                continue
            async_import_statistics(hass, {
                "mean_type": StatisticMeanType.ARITHMETIC if averaged else StatisticMeanType.NONE,
                "has_sum": not averaged, "name": None, "source": "recorder", "statistic_id": entity_id,
                "unit_class": converter.UNIT_CLASS if converter else None, "unit_of_measurement": unit,
            }, rows)
            imported += 1
    return imported
