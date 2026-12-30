"""Home Assistant coordinator for the synchronous Tauron SDK."""

from datetime import timedelta
import logging
from pathlib import Path

from requests import RequestException
from tauron_api import AuthenticationError, TauronClient, TauronError

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS, DOMAIN, session_path
from .data import TauronDataClient

_LOGGER = logging.getLogger(__name__)


class TauronCoordinator(DataUpdateCoordinator):
    """Update all entities using one SDK session."""

    def __init__(self, hass, entry):
        interval = timedelta(hours=entry.options.get(CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS))
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=interval)
        self.entry = entry
        self.store = Store(hass, 1, f"{DOMAIN}_invoices_{entry.entry_id}", private=True)
        self.collector = None

    async def _async_setup(self):
        cache = await self.store.async_load() or {}
        username = self.entry.data[CONF_USERNAME]
        path = session_path(self.hass, username)
        client = await self.hass.async_add_executor_job(
            lambda: TauronClient(username, self.entry.data[CONF_PASSWORD], session_file=path)
        )
        self.collector = TauronDataClient(client, cache)

    async def _async_update_data(self):
        try:
            data = await self.hass.async_add_executor_job(self.collector.fetch)
        except AuthenticationError as error:
            raise ConfigEntryAuthFailed("Tauron authentication failed") from error
        except (TauronError, RequestException, OSError, ValueError) as error:
            raise UpdateFailed("Tauron data update failed") from error
        await self.store.async_save(self.collector.cache)
        return data

    async def async_close(self):
        if self.collector is not None:
            client = self.collector.client
            credentials_changed = (client.username != self.entry.data[CONF_USERNAME]
                                   or client.password != self.entry.data[CONF_PASSWORD])
            if credentials_changed:
                await self.hass.async_add_executor_job(client.session.close)
            else:
                await self.hass.async_add_executor_job(client.close)
            old_path = client.session_file
            current_path = Path(session_path(self.hass, self.entry.data[CONF_USERNAME]))
            if old_path is not None and Path(old_path) != current_path:
                await self.hass.async_add_executor_job(lambda: Path(old_path).unlink(missing_ok=True))