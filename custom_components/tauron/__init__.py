"""Moj Tauron custom integration."""

from .const import DOMAIN, session_path


async def async_setup_entry(hass, entry):
    """Set up the account and its sensor platform."""
    from homeassistant.const import Platform

    from .coordinator import TauronCoordinator

    coordinator = TauronCoordinator(hass, entry)
    try:
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, [Platform.SENSOR, Platform.BUTTON])
    except BaseException:
        await coordinator.async_close()
        raise
    return True


async def async_unload_entry(hass, entry):
    """Unload sensors and release the SDK session."""
    from homeassistant.const import Platform

    unloaded = await hass.config_entries.async_unload_platforms(entry, [Platform.SENSOR, Platform.BUTTON])
    if unloaded:
        await entry.runtime_data.async_close()
    return unloaded


async def async_remove_entry(hass, entry):
    """Remove cached invoice data and account session after integration removal."""
    from pathlib import Path

    from homeassistant.const import CONF_USERNAME
    from homeassistant.helpers.storage import Store

    await Store(hass, 1, f"{DOMAIN}_invoices_{entry.entry_id}", private=True).async_remove()
    path = Path(session_path(hass, entry.data[CONF_USERNAME]))
    await hass.async_add_executor_job(lambda: path.unlink(missing_ok=True))