"""Manual refresh buttons for Tauron payers."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN


async def async_setup_entry(_hass, entry, async_add_entities):
    """Register a refresh button for each current and future payer."""
    coordinator = entry.runtime_data
    seen = set()

    @callback
    def add_new_entities():
        entities = []
        for payer_number in coordinator.data:
            if payer_number not in seen:
                seen.add(payer_number)
                entities.append(TauronRefreshButton(coordinator, entry.entry_id, payer_number))
        if entities:
            async_add_entities(entities)

    add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(add_new_entities))


class TauronRefreshButton(CoordinatorEntity, ButtonEntity):
    """Immediately refresh the shared account data."""

    _attr_has_entity_name = True
    _attr_translation_key = "force_refresh"
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator, entry_id, payer_number):
        super().__init__(coordinator)
        self._payer_number = payer_number
        self._attr_unique_id = f"{entry_id}:{payer_number}:payer:force_refresh"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"{entry_id}:payer:{payer_number}")})

    @property
    def available(self):
        return self._payer_number in (self.coordinator.data or {})

    async def async_press(self):
        await self.coordinator.async_refresh()