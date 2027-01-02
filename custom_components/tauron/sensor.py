"""Sensors for Tauron payers and usage points."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfTime
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .history import AVERAGED_KEYS, HISTORY_KEYS
from .sensor_data import payer_values, point_values

PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class SensorSpec:
    """Sensor key, value type and default registry state."""

    key: str
    kind: str = "text"
    enabled: bool = True


PAYER_SENSORS = (
    SensorSpec("balance", "money"), SensorSpec("overdue", "money"),
    SensorSpec("current", "money"), SensorSpec("combined", "money"),
    *(SensorSpec(f"{name}_{part}", "money", False)
      for name in ("overdue", "current", "combined") for part in ("receivable", "interest")),
    SensorSpec("next_payment", "money"), SensorSpec("next_payment_due", "date"),
    SensorSpec("open_invoice_count", "number"), SensorSpec("open_amount", "money"),
    SensorSpec("unread_message_count", "number"),
)
POINT_SENSORS = (
    SensorSpec("point_number"), SensorSpec("point_address", enabled=False),
    SensorSpec("point_medium", enabled=False), SensorSpec("point_tariff", enabled=False),
    SensorSpec("point_power", enabled=False), SensorSpec("point_meter", enabled=False),
)
INVOICE_SENSORS = (
    SensorSpec("invoice", "money"), SensorSpec("invoice_issue_date", "date"),
    SensorSpec("invoice_due_date", "date", False), SensorSpec("invoice_number", enabled=False),
    SensorSpec("invoice_status", enabled=False), SensorSpec("invoice_type", enabled=False),
    SensorSpec("invoice_amount_net", "money", False), SensorSpec("invoice_consumption", "energy"),
    SensorSpec("invoice_period_start", "date"), SensorSpec("invoice_period_end", "date"),
    SensorSpec("invoice_period_days", "days"), SensorSpec("invoice_fixed", "money"),
    SensorSpec("invoice_variable", "money"), SensorSpec("invoice_sales", "money"),
    SensorSpec("invoice_distribution", "money"), SensorSpec("invoice_average_price", "price"),
    SensorSpec("invoice_vat_method", enabled=False),
    SensorSpec("invoice_to_pay", "money", False), SensorSpec("invoice_deposit_used", "money", False),
    SensorSpec("invoice_exported", "energy", False),
)
CORRECTION_SENSORS = (
    SensorSpec("correction", "money", False), SensorSpec("correction_issue_date", "date", False),
    SensorSpec("correction_number", enabled=False), SensorSpec("correction_original_number", enabled=False),
)


def serializable(value):
    """Convert sensor attributes to JSON-safe values."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


async def async_setup_entry(hass, entry, async_add_entities):
    """Register current and subsequently discovered payers and points."""
    coordinator = entry.runtime_data
    registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    invoice_keys = {spec.key for spec in INVOICE_SENSORS}
    for registered in er.async_entries_for_config_entry(entity_registry, entry.entry_id):
        parts = registered.unique_id.split(":")
        if (registered.platform == DOMAIN and registered.entity_id.startswith("sensor.")
                and len(parts) == 4 and parts[0] == entry.entry_id and parts[1]
                and parts[2] == "payer" and parts[3] in invoice_keys):
            entity_registry.async_remove(registered.entity_id)
    seen = set()

    @callback
    def add_new_entities():
        entities = []
        for payer_number, data in coordinator.data.items():
            payer_id = f"{entry.entry_id}:payer:{payer_number}"
            payer_device = registry.async_get_or_create(
                config_entry_id=entry.entry_id, identifiers={(DOMAIN, payer_id)}, manufacturer="TAURON",
                name=data.payer.custom_name or f"TAURON {payer_number}",
                configuration_url="https://moj.tauron.pl/",
            )
            payer_key = (payer_number, None)
            if payer_key not in seen:
                seen.add(payer_key)
                entities.extend(TauronSensor(coordinator, entry.entry_id, payer_number, None, spec,
                                             DeviceInfo(identifiers={(DOMAIN, payer_id)}))
                                for spec in PAYER_SENSORS)
            for point_number, point in data.points.items():
                point_key = (payer_number, point_number)
                if point_key in seen:
                    continue
                point_id = f"{entry.entry_id}:point:{payer_number}:{point_number}"
                device_info = DeviceInfo(identifiers={(DOMAIN, point_id)}, manufacturer="TAURON",
                                         name=point.address or f"PPE {point_number}",
                                         via_device_id=payer_device.id)
                registry.async_get_or_create_from_info(config_entry_id=entry.entry_id, device_info=device_info)
                seen.add(point_key)
                entities.extend(TauronSensor(coordinator, entry.entry_id, payer_number, point_number, spec, device_info)
                                for spec in (*POINT_SENSORS, *INVOICE_SENSORS, *CORRECTION_SENSORS))
        if entities:
            async_add_entities(entities)

    add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(add_new_entities))


class TauronSensor(CoordinatorEntity, SensorEntity):
    """A single read-only value from the shared coordinator."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, entry_id, payer_number, point_number, spec, device_info):
        super().__init__(coordinator)
        self._payer_number = payer_number
        self._point_number = point_number
        self._key = spec.key
        self._attr_translation_key = spec.key
        self._attr_unique_id = f"{entry_id}:{payer_number}:{point_number or 'payer'}:{spec.key}"
        self._attr_device_info = device_info
        self._attr_entity_registry_enabled_default = spec.enabled
        if spec.kind == "money":
            self._attr_device_class = SensorDeviceClass.MONETARY
            self._attr_native_unit_of_measurement = "PLN"
        elif spec.kind == "date":
            self._attr_device_class = SensorDeviceClass.DATE
        elif spec.kind == "energy":
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            if spec.key in ("invoice_consumption", "invoice_exported"):
                self._attr_suggested_display_precision = 0
        elif spec.kind == "days":
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.DAYS
        elif spec.kind == "price":
            self._attr_native_unit_of_measurement = "PLN/kWh"
            self._attr_suggested_display_precision = 4
        if point_number is not None and spec.key in HISTORY_KEYS:
            self._attr_state_class = (SensorStateClass.MEASUREMENT if spec.key in AVERAGED_KEYS
                                      else SensorStateClass.TOTAL)

    @property
    def available(self):
        """Keep removed payers and points unavailable."""
        data = self.coordinator.data.get(self._payer_number)
        return (super().available and data is not None
                and (self._point_number is None or self._point_number in data.points))

    def _values(self):
        data = self.coordinator.data.get(self._payer_number)
        if data is None:
            return {}
        if self._point_number is None:
            return payer_values(data)
        if self._point_number not in data.points:
            return {}
        return point_values(data, self._point_number)

    @property
    def native_value(self):
        return self._values().get(self._key)

    @property
    def last_reset(self):
        """Start a new statistics cycle with every document, because its values replace the previous ones."""
        if getattr(self, "_attr_state_class", None) != SensorStateClass.TOTAL:
            return None
        prefix = "correction" if self._key == "correction" else "invoice"
        issued = self._values().get(f"{prefix}_issue_date")
        return dt_util.start_of_local_day(issued) if issued else None

    @property
    def extra_state_attributes(self):
        values = self._values()
        if self._key in ("invoice", "correction"):
            prefix = f"{self._key}_"
            return {key.removeprefix(prefix): serializable(value)
                    for key, value in values.items() if key.startswith(prefix)}
        if self._key in ("overdue", "current", "combined"):
            return {part: serializable(values.get(f"{self._key}_{part}")) for part in ("receivable", "interest")}
        if self._key == "next_payment":
            return {"due_date": serializable(values.get("next_payment_due"))}
        if self._key == "point_number":
            return {key.removeprefix("point_"): serializable(value)
                    for key, value in values.items() if key.startswith("point_") and key != "point_number"}
        if self._key in ("invoice_fixed", "invoice_variable", "invoice_sales", "invoice_distribution",
                         "invoice_average_price"):
            return {"vat_method": values.get("invoice_vat_method")}
        return None