"""Isolated tests for Home Assistant sensor registration."""

import asyncio
import importlib
import json
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from custom_components.tauron.data import CorrectionData, InvoiceAnalysis, InvoiceData, PayerData
from custom_components.tauron.invoice_costs import CostBreakdown


def load_sensor_module():
    """Load the sensor platform with small Home Assistant API doubles."""
    sensor = ModuleType("homeassistant.components.sensor")
    class SensorEntity:
        @property
        def translation_key(self):
            return getattr(self, "_attr_translation_key")

        @property
        def device_info(self):
            return getattr(self, "_attr_device_info")

        @property
        def entity_registry_enabled_default(self):
            return getattr(self, "_attr_entity_registry_enabled_default")

        @property
        def suggested_display_precision(self):
            return getattr(self, "_attr_suggested_display_precision")

    sensor.SensorEntity = SensorEntity
    sensor.SensorDeviceClass = SimpleNamespace(MONETARY="monetary", DATE="date", ENERGY="energy", DURATION="duration")
    sensor.SensorStateClass = SimpleNamespace(TOTAL="total", MEASUREMENT="measurement")
    const = ModuleType("homeassistant.const")
    const.UnitOfEnergy = SimpleNamespace(KILO_WATT_HOUR="kWh")
    const.UnitOfTime = SimpleNamespace(DAYS="d")
    core = ModuleType("homeassistant.core")
    core.callback = lambda function: function
    registry = ModuleType("homeassistant.helpers.device_registry")
    registry.DeviceInfo = lambda **kwargs: kwargs
    registry.async_get = lambda hass: hass.registry
    entity_registry = ModuleType("homeassistant.helpers.entity_registry")
    entity_registry.async_get = lambda hass: hass.entity_registry
    entity_registry.async_entries_for_config_entry = lambda registry, entry_id: registry.entries
    coordinator_module = ModuleType("homeassistant.helpers.update_coordinator")

    class CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator

        @property
        def available(self):
            return self.coordinator.last_update_success

    coordinator_module.CoordinatorEntity = CoordinatorEntity
    util = ModuleType("homeassistant.util")
    util.dt = SimpleNamespace(start_of_local_day=lambda day: datetime(day.year, day.month, day.day, tzinfo=timezone.utc))
    modules = {
        "homeassistant": ModuleType("homeassistant"),
        "homeassistant.util": util,
        "homeassistant.components": ModuleType("homeassistant.components"),
        "homeassistant.components.sensor": sensor,
        "homeassistant.const": const,
        "homeassistant.core": core,
        "homeassistant.helpers": ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.device_registry": registry,
        "homeassistant.helpers.entity_registry": entity_registry,
        "homeassistant.helpers.update_coordinator": coordinator_module,
    }
    with patch.dict(sys.modules, modules):
        sys.modules.pop("custom_components.tauron.sensor", None)
        return importlib.import_module("custom_components.tauron.sensor")


def load_button_module():
    button = ModuleType("homeassistant.components.button")

    class ButtonEntity:
        @property
        def device_info(self):
            return getattr(self, "_attr_device_info")

    button.ButtonEntity = ButtonEntity
    core = ModuleType("homeassistant.core")
    core.callback = lambda function: function
    registry = ModuleType("homeassistant.helpers.device_registry")
    registry.DeviceInfo = lambda **kwargs: kwargs
    coordinator_module = ModuleType("homeassistant.helpers.update_coordinator")

    class CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator

    coordinator_module.CoordinatorEntity = CoordinatorEntity
    modules = {
        "homeassistant": ModuleType("homeassistant"),
        "homeassistant.components": ModuleType("homeassistant.components"),
        "homeassistant.components.button": button,
        "homeassistant.core": core,
        "homeassistant.helpers": ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.device_registry": registry,
        "homeassistant.helpers.update_coordinator": coordinator_module,
    }
    with patch.dict(sys.modules, modules):
        sys.modules.pop("custom_components.tauron.button", None)
        return importlib.import_module("custom_components.tauron.button")


class SensorPlatformTests(unittest.TestCase):
    def test_refresh_button_remains_available_after_update_failure_and_adds_new_payers(self):
        platform = load_button_module()
        coordinator = SimpleNamespace(data={"123": object()}, last_update_success=False,
                                      async_add_listener=Mock(), async_refresh=AsyncMock())
        entry = SimpleNamespace(entry_id="entry", runtime_data=coordinator, async_on_unload=Mock())
        added = []
        asyncio.run(platform.async_setup_entry(None, entry, added.extend))
        self.assertEqual(len(added), 1)
        button = added[0]
        self.assertTrue(button.available)
        self.assertEqual(button.device_info["identifiers"], {("tauron", "entry:payer:123")})
        asyncio.run(button.async_press())
        coordinator.async_refresh.assert_awaited_once_with()
        callback = coordinator.async_add_listener.call_args.args[0]
        callback()
        self.assertEqual(len(added), 1)
        coordinator.data["456"] = object()
        callback()
        self.assertEqual(len(added), 2)
        del coordinator.data["123"]
        self.assertFalse(button.available)

    def test_all_sensor_keys_have_runtime_translations(self):
        platform = load_sensor_module()
        keys = {spec.key for spec in (*platform.PAYER_SENSORS, *platform.POINT_SENSORS, *platform.INVOICE_SENSORS,
                                      *platform.CORRECTION_SENSORS)}
        translations = Path(__file__).parents[1] / "custom_components" / "tauron" / "translations"
        for language in ("en", "pl"):
            with self.subTest(language=language):
                data = json.loads((translations / f"{language}.json").read_text(encoding="utf-8"))
                self.assertEqual(keys, set(data["entity"]["sensor"]))
                self.assertIn("force_refresh", data["entity"]["button"])

    def test_registration_attributes_and_new_usage_points(self):
        platform = load_sensor_module()
        payer = SimpleNamespace(number="123", custom_name="Home", next_payment_amount=Decimal("15"),
                                next_payment_due=date(2026, 2, 1))
        breakdown = SimpleNamespace(total=Decimal("5"), receivable=Decimal("4"), interest_note=Decimal("1"))
        balance = SimpleNamespace(total=Decimal("5"), overdue=breakdown, current=None, combined=breakdown)
        point = SimpleNamespace(number="590123456789012345", address="Home", medium="Power", tariff="G11",
                                contracted_power="5 kW", meter_number="1234")
        document = SimpleNamespace(amount_gross=Decimal("120"), number="FV/1", issue_date=date(2026, 1, 1),
                                   due_date=None, status="Paid", doc_type="FV", amount_net=Decimal("100"),
                                   consumption_kwh=Decimal("100.25"))
        analysis = InvoiceAnalysis(frozenset({point.number}), date(2026, 1, 1), date(2026, 1, 31),
                                   CostBreakdown(Decimal("20"), Decimal("100"), Decimal("60"), Decimal("60")))
        invoice = InvoiceData(document, analysis)
        correction = SimpleNamespace(amount_gross=Decimal("-7.50"), number="FV/1/1", issue_date=date(2026, 1, 5))
        data = PayerData(payer, balance, [], 0, {point.number: point}, invoice, {point.number: invoice}, 2,
                         {point.number: CorrectionData(correction, "FV/1")})
        coordinator = SimpleNamespace(data={payer.number: data}, last_update_success=True, async_add_listener=Mock())
        registry = SimpleNamespace(async_get_or_create=Mock(return_value=SimpleNamespace(id="parent-id")),
                                   async_get_or_create_from_info=Mock())
        old_invoice = SimpleNamespace(platform="tauron", entity_id="sensor.old_invoice",
                          unique_id="entry:123:payer:invoice")
        point_invoice = SimpleNamespace(platform="tauron", entity_id="sensor.point_invoice",
                        unique_id=f"entry:123:{point.number}:invoice")
        unrelated = SimpleNamespace(platform="other", entity_id="sensor.other_invoice",
                        unique_id="entry:123:payer:invoice")
        entity_registry = SimpleNamespace(entries=[old_invoice, point_invoice, unrelated], async_remove=Mock())
        hass = SimpleNamespace(registry=registry, entity_registry=entity_registry)
        entry = SimpleNamespace(entry_id="entry", runtime_data=coordinator, async_on_unload=Mock())
        added = []
        asyncio.run(platform.async_setup_entry(hass, entry, added.extend))
        entity_registry.async_remove.assert_called_once_with("sensor.old_invoice")
        payer_entities = [entity for entity in added if "via_device_id" not in entity.device_info]
        self.assertEqual({entity.translation_key for entity in payer_entities},
                 {spec.key for spec in platform.PAYER_SENSORS})
        unread = next(entity for entity in payer_entities if entity.translation_key == "unread_message_count")
        self.assertEqual(unread.native_value, 2)
        invoice_sensor = next(entity for entity in added if entity.translation_key == "invoice"
                      and "via_device_id" in entity.device_info)
        self.assertEqual(invoice_sensor.native_value, Decimal("120"))
        self.assertEqual(invoice_sensor.extra_state_attributes["period_days"], 31)
        self.assertEqual(invoice_sensor.extra_state_attributes["number"], "FV/1")
        self.assertEqual(invoice_sensor.last_reset, datetime(2026, 1, 1, tzinfo=timezone.utc))
        price = next(entity for entity in added if entity.translation_key == "invoice_average_price")
        self.assertIsNone(price.last_reset)
        consumption = next(entity for entity in added if entity.translation_key == "invoice_consumption")
        self.assertEqual(consumption.suggested_display_precision, 0)
        self.assertEqual(consumption.native_value, Decimal("100.25"))
        self.assertTrue(invoice_sensor.available)
        self.assertEqual(invoice_sensor.device_info["via_device_id"], "parent-id")
        disabled = next(entity for entity in added if entity.translation_key == "invoice_number")
        self.assertFalse(disabled.entity_registry_enabled_default)
        corrections = [entity for entity in added if entity.translation_key.startswith("correction")]
        self.assertEqual(len(corrections), 4)
        self.assertFalse(any(entity.entity_registry_enabled_default for entity in corrections))
        self.assertEqual(corrections[0].last_reset, datetime(2026, 1, 5, tzinfo=timezone.utc))
        self.assertEqual(corrections[0].native_value, Decimal("-7.50"))
        self.assertEqual(corrections[0].extra_state_attributes,
                         {"issue_date": "2026-01-05", "number": "FV/1/1", "original_number": "FV/1"})
        count = len(added)
        callback = coordinator.async_add_listener.call_args.args[0]
        callback()
        self.assertEqual(len(added), count)
        new_point = SimpleNamespace(number="590987654321098765", address="Other", medium="Power", tariff="G11",
                                    contracted_power="5 kW", meter_number="5678")
        data.points[new_point.number] = new_point
        callback()
        self.assertEqual(len(added), count + len(platform.POINT_SENSORS) + len(platform.INVOICE_SENSORS)
                         + len(platform.CORRECTION_SENSORS))