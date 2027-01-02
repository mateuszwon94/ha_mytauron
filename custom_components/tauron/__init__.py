"""Moj Tauron custom integration."""

from .const import CONF_IMPORT_HISTORY, DOMAIN, SERVICE_IMPORT_HISTORY, session_path


async def async_setup(hass, _config):
    """Register the action that imports the invoice history."""
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.core import SupportsResponse
    from homeassistant.exceptions import ServiceValidationError
    import probatio as vol

    async def import_history(call):
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entry_not_loaded")
        result = await entry.runtime_data.async_import_history(force=True)
        await entry.runtime_data.async_request_refresh()
        return result

    hass.services.async_register(DOMAIN, SERVICE_IMPORT_HISTORY, import_history,
                                 schema=vol.Schema({vol.Required("config_entry_id"): str}),
                                 supports_response=SupportsResponse.OPTIONAL)
    return True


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
    if entry.options.get(CONF_IMPORT_HISTORY):
        entry.async_create_background_task(hass, coordinator.async_import_history_once(), f"{DOMAIN}_import_history")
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
    from homeassistant.helpers import issue_registry as ir
    from homeassistant.helpers.storage import Store

    ir.async_delete_issue(hass, DOMAIN, f"pdf_folder_{entry.entry_id}")
    await Store(hass, 1, f"{DOMAIN}_invoices_{entry.entry_id}", private=True).async_remove()
    path = Path(session_path(hass, entry.data[CONF_USERNAME]))
    await hass.async_add_executor_job(lambda: path.unlink(missing_ok=True))