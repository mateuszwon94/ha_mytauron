"""Home Assistant coordinator for the synchronous Tauron SDK."""

import asyncio
from datetime import date, timedelta
import logging
from pathlib import Path

from requests import RequestException
from tauron_api import AuthenticationError, TauronClient, TauronError

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_PDF_FOLDER,
    CONF_PDF_SINCE,
    CONF_SAVE_PDF,
    CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_UPDATE_INTERVAL_HOURS,
    DOMAIN,
    session_path,
)
from .data import TauronDataClient
from .history import async_import_statistics_history

_LOGGER = logging.getLogger(__name__)
HISTORY_IMPORTED = "history_imported"


class TauronCoordinator(DataUpdateCoordinator):
    """Update all entities using one SDK session."""

    def __init__(self, hass, entry):
        interval = timedelta(hours=entry.options.get(CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS))
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=interval)
        self.entry = entry
        self.store = Store(hass, 1, f"{DOMAIN}_invoices_{entry.entry_id}", private=True)
        self.collector = None
        self._client_lock = asyncio.Lock()
        self._client_job = None
        self._closed = False

    async def _async_setup(self):
        cache = await self.store.async_load() or {}
        username = self.entry.data[CONF_USERNAME]
        path = session_path(self.hass, username)
        client = await self.hass.async_add_executor_job(
            lambda: TauronClient(username, self.entry.data[CONF_PASSWORD], session_file=path)
        )
        options = self.entry.options
        folder = options.get(CONF_PDF_FOLDER) if options.get(CONF_SAVE_PDF) else None
        since = options.get(CONF_PDF_SINCE)
        self.collector = TauronDataClient(client, cache, folder, date.fromisoformat(since) if since else None)

    async def _async_wait_for_client(self):
        """Wait for a job that kept running in its thread after its caller was cancelled."""
        if self._client_job is not None and not self._client_job.done():
            await asyncio.wait({self._client_job})

    async def _async_run_client(self, function, *args):
        """Run one SDK operation at a time, because all of them share a session."""
        async with self._client_lock:
            await self._async_wait_for_client()
            if self._closed:
                raise TauronError("The Tauron session is closed")
            self._client_job = asyncio.ensure_future(self.hass.async_add_executor_job(function, *args))
            return await asyncio.shield(self._client_job)

    async def _async_update_data(self):
        try:
            data = await self._async_run_client(self.collector.fetch)
        except AuthenticationError as error:
            raise ConfigEntryAuthFailed("Tauron authentication failed") from error
        except (TauronError, RequestException, OSError, ValueError) as error:
            raise UpdateFailed("Tauron data update failed") from error
        await self.store.async_save(self.collector.cache)
        self._report_pdf_folder()
        return data

    def _report_pdf_folder(self):
        """Show a repair issue while the folder for invoices is unavailable."""
        issue_id = f"pdf_folder_{self.entry.entry_id}"
        if self.collector.pdf_folder and not self.collector.pdf_folder_available:
            ir.async_create_issue(self.hass, DOMAIN, issue_id, is_fixable=False, severity=ir.IssueSeverity.WARNING,
                                  translation_key="pdf_folder_unavailable",
                                  translation_placeholders={"folder": self.collector.pdf_folder})
        else:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)

    async def async_import_history(self, force: bool = False) -> dict[str, int]:
        """Import all archived documents into the statistics of the invoice sensors."""
        if "recorder" not in self.hass.config.components:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="recorder_unavailable")
        try:
            history = await self._async_run_client(self.collector.fetch_history, force)
        except AuthenticationError as error:
            self.entry.async_start_reauth(self.hass)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="history_auth_failed") from error
        except (TauronError, RequestException, OSError, ValueError) as error:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="history_failed") from error
        sensors = await async_import_statistics_history(self.hass, self.entry, history)
        self.collector.cache[HISTORY_IMPORTED] = True
        await self.store.async_save(self.collector.cache)
        return {"invoices": history.invoices, "corrections": history.corrections, "skipped": history.skipped,
                "missing_costs": history.missing_costs, "sensors": sensors}

    async def async_import_history_once(self):
        """Import the history selected in the options, unless it has already been imported."""
        if self.collector.cache.get(HISTORY_IMPORTED):
            return
        try:
            result = await self.async_import_history()
        except HomeAssistantError:
            _LOGGER.warning("Unable to import the invoice history; will retry on the next start")
        else:
            _LOGGER.info("Imported the invoice history: %s", result)

    async def async_close(self):
        self._closed = True
        if self.collector is not None:
            self.collector.stopped = True
            async with self._client_lock:
                await self._async_wait_for_client()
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