"""Config flow for Moj Tauron."""

from datetime import timedelta
import math
from pathlib import Path

import probatio as vol
from requests import RequestException
from tauron_api import AuthenticationError, TauronClient, TauronError

from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from . import pdf_archive
from .const import (
    CONF_IMPORT_HISTORY,
    CONF_PDF_FOLDER,
    CONF_PDF_SINCE,
    CONF_SAVE_PDF,
    CONF_UPDATE_INTERVAL_HOURS,
    DEFAULT_UPDATE_INTERVAL_HOURS,
    DOMAIN,
    session_path,
)

SCHEMA = vol.Schema({
    vol.Required(CONF_USERNAME): str,
    vol.Required(CONF_PASSWORD): selector.TextSelector(
        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
    ),
})


class AccountMismatch(Exception):
    """The new login does not identify the existing payers."""


def validate_credentials(username: str, password: str, path: str, expected_payers=None) -> None:
    """Validate credentials and persist the authenticated session for setup."""
    with TauronClient(username, password) as client:
        client.login()
        payers = client.get_payers()
        if not payers:
            raise TauronError("No payers found")
        if expected_payers is not None and {payer.number for payer in payers} != expected_payers:
            raise AccountMismatch
        client.session_file = Path(path)
        client.save_session()


def valid_interval(value) -> bool:
    """Accept only positive whole-hour values supported by timedelta."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        if not math.isfinite(value) or value < 1 or value % 1:
            return False
        timedelta(hours=value)
    except OverflowError:
        return False
    return True


class TauronConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Configure or reauthenticate a Tauron account."""

    VERSION = 1

    @staticmethod
    def async_get_options_flow(_config_entry):
        return TauronOptionsFlow()

    async def async_step_user(self, user_input=None):
        errors = {}
        import_history = bool((user_input or {}).get(CONF_IMPORT_HISTORY, False))
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            await self.async_set_unique_id(username.lower())
            self._abort_if_unique_id_configured()
            try:
                await self.hass.async_add_executor_job(
                    validate_credentials, username, user_input[CONF_PASSWORD], session_path(self.hass, username)
                )
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except (TauronError, RequestException, OSError, ValueError):
                errors["base"] = "cannot_connect"
            else:
                return self.async_create_entry(title=username,
                                               data={CONF_USERNAME: username, CONF_PASSWORD: user_input[CONF_PASSWORD]},
                                               options={CONF_IMPORT_HISTORY: import_history})
        schema = SCHEMA.extend({vol.Required(CONF_IMPORT_HISTORY, default=import_history): bool})
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_reauth(self, _entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        errors = {}
        entry = self._get_reauth_entry()
        schema = vol.Schema({vol.Required(CONF_PASSWORD): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        )})
        if user_input is not None:
            username = entry.data[CONF_USERNAME]
            try:
                await self.hass.async_add_executor_job(
                    validate_credentials, username, user_input[CONF_PASSWORD], session_path(self.hass, username)
                )
            except AuthenticationError:
                errors["base"] = "invalid_auth"
            except (TauronError, RequestException, OSError, ValueError):
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]})
        return self.async_show_form(step_id="reauth_confirm", data_schema=schema, errors=errors)

    async def async_step_reconfigure(self, user_input=None):
        """Update credentials of the existing account without recreating entities."""
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            unique_id = username.lower()
            old_unique_id = entry.data[CONF_USERNAME].strip().lower()
            expected_payers = None
            if unique_id != old_unique_id:
                existing = self.hass.config_entries.async_entry_for_domain_unique_id(DOMAIN, unique_id)
                if existing is not None and existing.entry_id != entry.entry_id:
                    errors["base"] = "already_configured"
                else:
                    coordinator = getattr(entry, "runtime_data", None)
                    expected_payers = set(coordinator.data) if coordinator and coordinator.data else set()
                    if not expected_payers:
                        errors["base"] = "cannot_verify_account"
            if not errors:
                try:
                    await self.hass.async_add_executor_job(
                        validate_credentials, username, user_input[CONF_PASSWORD],
                        session_path(self.hass, username), expected_payers,
                    )
                except AccountMismatch:
                    errors["base"] = "account_mismatch"
                except AuthenticationError:
                    errors["base"] = "invalid_auth"
                except (TauronError, RequestException, OSError, ValueError):
                    errors["base"] = "cannot_connect"
                else:
                    return self.async_update_reload_and_abort(
                        entry, title=username, unique_id=unique_id,
                        data_updates={CONF_USERNAME: username, CONF_PASSWORD: user_input[CONF_PASSWORD]},
                    )
        schema = self.add_suggested_values_to_schema(SCHEMA, {CONF_USERNAME: entry.data[CONF_USERNAME]})
        return self.async_show_form(step_id="reconfigure", data_schema=schema, errors=errors)


class TauronOptionsFlow(config_entries.OptionsFlowWithReload):
    """Configure the polling interval and history import on an existing entry."""

    async def async_step_init(self, user_input=None):
        errors = {}
        if user_input is not None:
            value = user_input[CONF_UPDATE_INTERVAL_HOURS]
            if valid_interval(value):
                self._options = {
                    **self.config_entry.options, CONF_UPDATE_INTERVAL_HOURS: int(value),
                    CONF_IMPORT_HISTORY: user_input.get(CONF_IMPORT_HISTORY, False),
                    CONF_SAVE_PDF: user_input.get(CONF_SAVE_PDF, False),
                }
                if self._options[CONF_SAVE_PDF]:
                    return await self.async_step_pdf()
                return self.async_create_entry(data=self._options)
            errors["base"] = "invalid_interval"
        current = self.config_entry.options.get(CONF_UPDATE_INTERVAL_HOURS, DEFAULT_UPDATE_INTERVAL_HOURS)
        schema = vol.Schema({
            vol.Required(CONF_UPDATE_INTERVAL_HOURS, default=current): selector.NumberSelector(
                selector.NumberSelectorConfig(min=1, step=1, unit_of_measurement="h",
                                              mode=selector.NumberSelectorMode.BOX)
            ),
            vol.Required(CONF_IMPORT_HISTORY,
                         default=(user_input or self.config_entry.options).get(CONF_IMPORT_HISTORY, False)): bool,
            vol.Required(CONF_SAVE_PDF,
                         default=(user_input or self.config_entry.options).get(CONF_SAVE_PDF, False)): bool,
        })
        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)

    async def async_step_pdf(self, user_input=None):
        """Choose the folder for invoice PDFs; shown only when saving is on."""
        errors = {}
        if user_input is not None:
            folder = user_input[CONF_PDF_FOLDER].strip().rstrip("/")
            if not await self.hass.async_add_executor_job(pdf_archive.is_allowed, self.hass, folder):
                errors[CONF_PDF_FOLDER] = "folder_not_allowed"
            elif error := await self.hass.async_add_executor_job(pdf_archive.prepare_folder, folder):
                errors[CONF_PDF_FOLDER] = error
            else:
                return self.async_create_entry(data={**self._options, **user_input, CONF_PDF_FOLDER: folder})
        folders = await self.hass.async_add_executor_job(
            lambda: pdf_archive.list_folders(pdf_archive.folder_roots(self.hass)))
        schema = vol.Schema({
            vol.Required(CONF_PDF_FOLDER): selector.SelectSelector(selector.SelectSelectorConfig(
                options=folders, custom_value=True, mode=selector.SelectSelectorMode.DROPDOWN)),
            vol.Required(CONF_PDF_SINCE): selector.DateSelector(),
        })
        suggested = {CONF_PDF_SINCE: dt_util.now().date().isoformat(), **self._options, **(user_input or {})}
        return self.async_show_form(step_id="pdf", errors=errors, last_step=True,
                                    data_schema=self.add_suggested_values_to_schema(schema, suggested))