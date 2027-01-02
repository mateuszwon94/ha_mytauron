"""Isolated tests for Home Assistant config flow and coordinator errors."""

import asyncio
from datetime import datetime
import importlib
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from requests import ConnectionError as RequestsConnectionError
from tauron_api import AuthenticationError, TauronError

from custom_components import tauron


def load_config_flow():
    probatio = ModuleType("probatio")
    probatio.Required = lambda value, **kwargs: value

    class Schema(dict):
        def extend(self, values):
            return Schema({**self, **values})

    probatio.Schema = Schema
    entries = ModuleType("homeassistant.config_entries")

    class ConfigFlow:
        def __init__(self):
            self.unique_id = None
            self.entry = SimpleNamespace()
            self.suggested_values = {}

        def __init_subclass__(cls, domain=None):
            super().__init_subclass__()

        async def async_set_unique_id(self, value):
            self.unique_id = value

        def _abort_if_unique_id_configured(self):
            return None

        def async_create_entry(self, **kwargs):
            return {"type": "create_entry", **kwargs}

        def async_show_form(self, **kwargs):
            return {"type": "form", **kwargs}

        def _get_reauth_entry(self):
            return self.entry

        def _get_reconfigure_entry(self):
            return self.entry

        def add_suggested_values_to_schema(self, schema, values):
            self.suggested_values = values
            return schema

        def async_update_reload_and_abort(self, entry, **kwargs):
            return {"type": "abort", "entry": entry, **kwargs}

    entries.ConfigFlow = ConfigFlow

    class OptionsFlowWithReload:
        def __init__(self):
            self.config_entry = SimpleNamespace(options={})

        def async_create_entry(self, **kwargs):
            return {"type": "create_entry", **kwargs}

        def async_show_form(self, **kwargs):
            return {"type": "form", **kwargs}

        def add_suggested_values_to_schema(self, schema, values):
            self.suggested_values = values
            return schema

    entries.OptionsFlowWithReload = OptionsFlowWithReload
    const = ModuleType("homeassistant.const")
    const.CONF_USERNAME = "username"
    const.CONF_PASSWORD = "password"
    selector = ModuleType("homeassistant.helpers.selector")
    selector.TextSelectorType = SimpleNamespace(PASSWORD="password")
    selector.TextSelectorConfig = lambda **kwargs: kwargs
    selector.TextSelector = lambda config: config
    selector.NumberSelectorMode = SimpleNamespace(BOX="box")
    selector.NumberSelectorConfig = lambda **kwargs: kwargs
    selector.NumberSelector = lambda config: config
    selector.BooleanSelector = selector.DateSelector = lambda: None
    selector.SelectSelectorMode = SimpleNamespace(DROPDOWN="dropdown")
    selector.SelectSelectorConfig = lambda **kwargs: kwargs
    selector.SelectSelector = lambda config: config
    util = ModuleType("homeassistant.util")
    util.dt = SimpleNamespace(now=lambda: datetime(2026, 2, 1))
    modules = {
        "probatio": probatio, "homeassistant": ModuleType("homeassistant"), "homeassistant.util": util,
        "homeassistant.config_entries": entries, "homeassistant.const": const,
        "homeassistant.helpers": ModuleType("homeassistant.helpers"),
        "homeassistant.helpers.selector": selector,
    }
    with patch.dict(sys.modules, modules):
        sys.modules.pop("custom_components.tauron.config_flow", None)
        return importlib.import_module("custom_components.tauron.config_flow")


class ConfigFlowTests(unittest.TestCase):
    def test_options_flow_validates_whole_hours(self):
        module = load_config_flow()
        flow = module.TauronConfigFlow.async_get_options_flow(None)
        form = asyncio.run(flow.async_step_init())
        self.assertEqual(form["data_schema"]["update_interval_hours"]["step"], 1)
        for value in (0, -1, 1.5, True, float("nan"), float("inf"), 10**1000):
            with self.subTest(value=value):
                result = asyncio.run(flow.async_step_init({"update_interval_hours": value}))
                self.assertEqual(result["errors"]["base"], "invalid_interval")
        for value in (1, 6, 24.0):
            with self.subTest(value=value):
                result = asyncio.run(flow.async_step_init({"update_interval_hours": value}))
                self.assertEqual(result["data"], {"update_interval_hours": int(value), "import_history": False,
                                                  "save_pdf": False})

    def test_options_flow_preserves_other_options(self):
        module = load_config_flow()
        flow = module.TauronConfigFlow.async_get_options_flow(None)
        flow.config_entry.options = {"other": "preserved"}
        result = asyncio.run(flow.async_step_init({"update_interval_hours": 12, "import_history": True}))
        self.assertEqual(result["data"], {"other": "preserved", "update_interval_hours": 12, "import_history": True,
                                          "save_pdf": False})

    def test_options_flow_checks_the_pdf_folder(self):
        module = load_config_flow()

        async def executor(function, *args):
            return function(*args)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "media" / "nas").mkdir(parents=True)
            (root / "www").mkdir()
            flow = module.TauronConfigFlow.async_get_options_flow(None)
            flow.hass = SimpleNamespace(
                async_add_executor_job=executor,
                config=SimpleNamespace(path=root.joinpath, allowlist_external_dirs={str(root / "media")},
                                       is_allowed_path=lambda path: Path(path).is_relative_to(root)))
            form = asyncio.run(flow.async_step_init({"update_interval_hours": 6, "save_pdf": True}))
            self.assertEqual(form["step_id"], "pdf")
            self.assertEqual(form["data_schema"]["pdf_folder"]["options"], [str(root / "media" / "nas")])
            self.assertEqual(flow.suggested_values["pdf_since"], "2026-02-01")
            for folder, error in (("/etc", "folder_not_allowed"), (str(root / "www"), "folder_not_allowed"),
                                  (str(root / "media" / "missing" / "power"), "folder_not_found")):
                with self.subTest(error=error):
                    form = asyncio.run(flow.async_step_pdf({"pdf_folder": folder, "pdf_since": "2026-01-01"}))
                    self.assertEqual(form["errors"], {"pdf_folder": error})
            folder = root / "media" / "nas" / "power"
            result = asyncio.run(flow.async_step_pdf({"pdf_folder": f"{folder}/", "pdf_since": "2026-01-01"}))
            self.assertEqual(result["data"], {"update_interval_hours": 6, "import_history": False, "save_pdf": True,
                                              "pdf_folder": str(folder), "pdf_since": "2026-01-01"})
            self.assertTrue(folder.is_dir())

    def test_validate_credentials_closes_client_and_rejects_empty_account(self):
        flow = load_config_flow()
        client = Mock()
        client.get_payers.return_value = [object()]
        with patch.object(flow, "TauronClient") as factory:
            factory.return_value.__enter__.return_value = client
            flow.validate_credentials("user", "secret", "path")
            client.login.assert_called_once()
            client.save_session.assert_called_once()
            factory.return_value.__exit__.assert_called_once()
            client.get_payers.return_value = []
            with self.assertRaises(TauronError):
                flow.validate_credentials("user", "secret", "path")
            client.save_session.assert_called_once()

    def test_user_flow_success_and_errors(self):
        module = load_config_flow()
        flow = module.TauronConfigFlow()

        async def executor(function, *args):
            return function(*args)

        flow.hass = SimpleNamespace(config=SimpleNamespace(path=lambda *args: "/storage/session"),
                                    async_add_executor_job=executor)
        data = {"username": " USER@example.com ", "password": "secret"}
        with patch.object(module, "validate_credentials") as validate:
            result = asyncio.run(flow.async_step_user(data))
            self.assertEqual(result["type"], "create_entry")
            self.assertEqual(result["data"], {"username": "USER@example.com", "password": "secret"})
            self.assertEqual(result["options"], {"import_history": False})
            result = asyncio.run(flow.async_step_user({**data, "import_history": True}))
            self.assertEqual(result["options"], {"import_history": True})
            self.assertEqual(flow.unique_id, "user@example.com")
            validate.side_effect = AuthenticationError("bad")
            self.assertEqual(asyncio.run(flow.async_step_user(data))["errors"]["base"], "invalid_auth")
            validate.side_effect = RequestsConnectionError("offline")
            self.assertEqual(asyncio.run(flow.async_step_user(data))["errors"]["base"], "cannot_connect")

    def test_reauthentication_updates_password(self):
        module = load_config_flow()
        flow = module.TauronConfigFlow()

        async def executor(function, *args):
            return function(*args)

        flow.hass = SimpleNamespace(config=SimpleNamespace(path=lambda *args: "/storage/session"),
                                    async_add_executor_job=executor)
        flow.entry = SimpleNamespace(data={"username": "user"})
        with patch.object(module, "validate_credentials"):
            result = asyncio.run(flow.async_step_reauth_confirm({"password": "new"}))
        self.assertEqual(result["data_updates"], {"password": "new"})

    def test_validate_changed_login_preserves_only_matching_payers(self):
        module = load_config_flow()
        client = Mock()
        client.get_payers.return_value = [SimpleNamespace(number="123")]
        with patch.object(module, "TauronClient") as factory:
            factory.return_value.__enter__.return_value = client
            module.validate_credentials("new-user", "secret", "path", {"123"})
            client.save_session.assert_called_once()
            with self.assertRaises(module.AccountMismatch):
                module.validate_credentials("other-user", "secret", "path", {"456"})
            client.save_session.assert_called_once()

    def test_reconfigure_updates_existing_entry_and_rejects_other_accounts(self):
        module = load_config_flow()
        flow = module.TauronConfigFlow()

        async def executor(function, *args):
            return function(*args)

        registry = SimpleNamespace(async_entry_for_domain_unique_id=Mock(return_value=None))
        flow.hass = SimpleNamespace(config=SimpleNamespace(path=lambda *args: "/storage/session"),
                                    config_entries=registry, async_add_executor_job=executor)
        flow.entry = SimpleNamespace(entry_id="entry", data={"username": "old@example.com"},
                                     runtime_data=SimpleNamespace(data={"123": object()}))
        asyncio.run(flow.async_step_reconfigure())
        self.assertEqual(flow.suggested_values, {"username": "old@example.com"})
        with patch.object(module, "validate_credentials") as validate:
            same = asyncio.run(flow.async_step_reconfigure({"username": "old@example.com", "password": "new"}))
            self.assertEqual(same["type"], "abort")
            self.assertIs(same["entry"], flow.entry)
            self.assertEqual(same["data_updates"], {"username": "old@example.com", "password": "new"})
            changed = asyncio.run(flow.async_step_reconfigure({"username": "new@example.com", "password": "new"}))
            self.assertEqual(changed["unique_id"], "new@example.com")
            self.assertEqual(validate.call_args.args[-1], {"123"})
            validate.side_effect = module.AccountMismatch()
            result = asyncio.run(flow.async_step_reconfigure({"username": "other@example.com", "password": "new"}))
            self.assertEqual(result["errors"]["base"], "account_mismatch")
            validate.side_effect = AuthenticationError("bad")
            result = asyncio.run(flow.async_step_reconfigure({"username": "old@example.com", "password": "bad"}))
            self.assertEqual(result["errors"]["base"], "invalid_auth")
            validate.side_effect = RequestsConnectionError("offline")
            result = asyncio.run(flow.async_step_reconfigure({"username": "old@example.com", "password": "new"}))
            self.assertEqual(result["errors"]["base"], "cannot_connect")
            registry.async_entry_for_domain_unique_id.return_value = SimpleNamespace(entry_id="other")
            result = asyncio.run(flow.async_step_reconfigure({"username": "duplicate@example.com", "password": "new"}))
            self.assertEqual(result["errors"]["base"], "already_configured")
            registry.async_entry_for_domain_unique_id.return_value = None
            flow.entry.runtime_data = None
            result = asyncio.run(flow.async_step_reconfigure({"username": "new@example.com", "password": "new"}))
            self.assertEqual(result["errors"]["base"], "cannot_verify_account")


def load_coordinator():
    const = ModuleType("homeassistant.const")
    const.CONF_USERNAME = "username"
    const.CONF_PASSWORD = "password"
    exceptions = ModuleType("homeassistant.exceptions")
    exceptions.ConfigEntryAuthFailed = type("ConfigEntryAuthFailed", (Exception,), {})

    class HomeAssistantError(Exception):
        def __init__(self, translation_domain=None, translation_key=None):
            super().__init__(translation_key)

    exceptions.HomeAssistantError = HomeAssistantError
    update = ModuleType("homeassistant.helpers.update_coordinator")
    update.UpdateFailed = type("UpdateFailed", (Exception,), {})

    class DataUpdateCoordinator:
        def __init__(self, hass, _logger, **_kwargs):
            self.hass = hass
            self.update_interval = _kwargs["update_interval"]

    update.DataUpdateCoordinator = DataUpdateCoordinator
    helpers = ModuleType("homeassistant.helpers")
    helpers.issue_registry = SimpleNamespace(async_create_issue=Mock(), async_delete_issue=Mock(),
                                             IssueSeverity=SimpleNamespace(WARNING="warning"))
    storage = ModuleType("homeassistant.helpers.storage")
    storage.Store = Mock(return_value=SimpleNamespace(async_load=AsyncMock(return_value={}), async_save=AsyncMock()))
    modules = {
        "homeassistant": ModuleType("homeassistant"), "homeassistant.const": const,
        "homeassistant.exceptions": exceptions, "homeassistant.helpers": helpers,
        "homeassistant.helpers.storage": storage, "homeassistant.helpers.update_coordinator": update,
    }
    with patch.dict(sys.modules, modules):
        sys.modules.pop("custom_components.tauron.coordinator", None)
        return importlib.import_module("custom_components.tauron.coordinator")


class CoordinatorTests(unittest.TestCase):
    def test_close_cleans_old_session_after_login_change(self):
        module = load_coordinator()

        async def executor(function, *args):
            return function(*args)

        with TemporaryDirectory() as directory:
            old_path = Path(directory) / "old-session.json"
            old_path.touch()
            hass = SimpleNamespace(config=SimpleNamespace(path=lambda *args: str(Path(directory).joinpath(*args))),
                                   async_add_executor_job=executor)
            entry = SimpleNamespace(entry_id="entry", data={"username": "new", "password": "secret"}, options={})
            coordinator = module.TauronCoordinator(hass, entry)
            client = SimpleNamespace(close=Mock(), session_file=old_path, username="old", password="secret",
                                     session=SimpleNamespace(close=Mock()))
            coordinator.collector = SimpleNamespace(client=client)
            asyncio.run(coordinator.async_close())
            client.close.assert_not_called()
            client.session.close.assert_called_once()
            self.assertFalse(old_path.exists())

    def test_close_after_password_change_keeps_new_session(self):
        module = load_coordinator()

        async def executor(function, *args):
            return function(*args)

        with TemporaryDirectory() as directory:
            hass = SimpleNamespace(config=SimpleNamespace(path=lambda *args: str(Path(directory).joinpath(*args))),
                                   async_add_executor_job=executor)
            entry = SimpleNamespace(entry_id="entry", data={"username": "user", "password": "new"}, options={})
            coordinator = module.TauronCoordinator(hass, entry)
            session_file = Path(module.session_path(hass, "user"))
            session_file.parent.mkdir()
            session_file.write_text("new session", encoding="utf-8")
            client = SimpleNamespace(close=Mock(), session_file=session_file, username="user", password="old",
                                     session=SimpleNamespace(close=Mock()))
            coordinator.collector = SimpleNamespace(client=client)
            asyncio.run(coordinator.async_close())
            client.close.assert_not_called()
            client.session.close.assert_called_once()
            self.assertEqual(session_file.read_text(encoding="utf-8"), "new session")

    def test_close_without_credential_change_persists_session(self):
        module = load_coordinator()

        async def executor(function, *args):
            return function(*args)

        with TemporaryDirectory() as directory:
            hass = SimpleNamespace(config=SimpleNamespace(path=lambda *args: str(Path(directory).joinpath(*args))),
                                   async_add_executor_job=executor)
            entry = SimpleNamespace(entry_id="entry", data={"username": "user", "password": "secret"}, options={})
            coordinator = module.TauronCoordinator(hass, entry)
            client = SimpleNamespace(close=Mock(), session_file=Path(module.session_path(hass, "user")),
                                     username="user", password="secret", session=SimpleNamespace(close=Mock()))
            coordinator.collector = SimpleNamespace(client=client)
            asyncio.run(coordinator.async_close())
            client.close.assert_called_once()
            client.session.close.assert_not_called()

    def test_close_waits_for_running_job_of_cancelled_import(self):
        module = load_coordinator()

        async def scenario():
            loop = asyncio.get_running_loop()
            started, release = threading.Event(), threading.Event()
            events = []

            def fetch_history(_force):
                started.set()
                release.wait(5)
                events.append("job finished")

            hass = SimpleNamespace(config=SimpleNamespace(path=lambda *args: "session", components={"recorder"}),
                                   async_add_executor_job=lambda function, *args: loop.run_in_executor(
                                       None, function, *args))
            entry = SimpleNamespace(entry_id="entry", data={"username": "user", "password": "secret"}, options={})
            coordinator = module.TauronCoordinator(hass, entry)
            client = SimpleNamespace(close=lambda: events.append("closed"), session_file=None,
                                     username="user", password="secret")
            coordinator.collector = SimpleNamespace(client=client, fetch_history=fetch_history, stopped=False)
            task = asyncio.create_task(coordinator.async_import_history())
            await asyncio.to_thread(started.wait, 5)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            closing = asyncio.create_task(coordinator.async_close())
            await asyncio.sleep(0.05)
            self.assertTrue(coordinator.collector.stopped)
            self.assertEqual(events, [])
            release.set()
            await closing
            self.assertEqual(events, ["job finished", "closed"])
            with self.assertRaises(module.HomeAssistantError):
                await coordinator.async_import_history()

        asyncio.run(scenario())

    def test_update_success_and_error_mapping(self):
        module = load_coordinator()

        async def executor(function, *args):
            return function(*args)

        hass = SimpleNamespace(config=SimpleNamespace(path=lambda *args: "/storage/session"),
                               async_add_executor_job=executor)
        entry = SimpleNamespace(entry_id="entry", data={"username": "user", "password": "secret"}, options={})
        coordinator = module.TauronCoordinator(hass, entry)
        self.assertEqual(coordinator.update_interval.total_seconds(), 6 * 3600)
        entry.options = {"update_interval_hours": 3}
        self.assertEqual(module.TauronCoordinator(hass, entry).update_interval.total_seconds(), 3 * 3600)
        with patch.object(module, "TauronClient"):
            asyncio.run(getattr(coordinator, "_async_setup")())
        coordinator.collector.fetch = Mock(return_value={"payer": object()})
        self.assertIn("payer", asyncio.run(getattr(coordinator, "_async_update_data")()))
        coordinator.store.async_save.assert_awaited_once()
        coordinator.collector.fetch.side_effect = AuthenticationError("bad")
        with self.assertRaises(module.ConfigEntryAuthFailed):
            asyncio.run(getattr(coordinator, "_async_update_data")())
        coordinator.collector.fetch.side_effect = RequestsConnectionError("offline")
        with self.assertRaises(module.UpdateFailed):
            asyncio.run(getattr(coordinator, "_async_update_data")())

    def test_unavailable_pdf_folder_is_reported_until_it_returns(self):
        module = load_coordinator()
        coordinator = module.TauronCoordinator(SimpleNamespace(), SimpleNamespace(entry_id="entry", options={}))
        coordinator.collector = SimpleNamespace(pdf_folder="/media/nas", pdf_folder_available=False)
        coordinator._report_pdf_folder()
        self.assertEqual(module.ir.async_create_issue.call_args.args[2], "pdf_folder_entry")
        module.ir.async_delete_issue.assert_not_called()
        coordinator.collector.pdf_folder_available = True
        coordinator._report_pdf_folder()
        module.ir.async_delete_issue.assert_called_once()
        module.ir.async_create_issue.assert_called_once()

    def test_history_is_imported_once_and_retried_after_failure(self):
        module = load_coordinator()

        async def executor(function, *args):
            return function(*args)

        hass = SimpleNamespace(config=SimpleNamespace(components={"recorder"}), async_add_executor_job=executor)
        entry = SimpleNamespace(entry_id="entry", data={}, options={}, async_start_reauth=Mock())
        coordinator = module.TauronCoordinator(hass, entry)
        history = SimpleNamespace(invoices=2, corrections=1, skipped=0, missing_costs=0)
        fetch = Mock(side_effect=TauronError("offline"))
        coordinator.collector = SimpleNamespace(cache={}, fetch_history=fetch)
        with patch.object(module, "async_import_statistics_history", AsyncMock(return_value=9)) as write:
            asyncio.run(coordinator.async_import_history_once())
            write.assert_not_awaited()
            fetch.side_effect = AuthenticationError("expired")
            asyncio.run(coordinator.async_import_history_once())
            entry.async_start_reauth.assert_called_once_with(hass)
            fetch.side_effect = None
            fetch.return_value = history
            asyncio.run(coordinator.async_import_history_once())
            asyncio.run(coordinator.async_import_history_once())
            write.assert_awaited_once()
            result = asyncio.run(coordinator.async_import_history(force=True))
        fetch.assert_called_with(True)
        self.assertEqual(result["sensors"], 9)

    def test_removal_clears_the_pdf_folder_issue(self):
        const = ModuleType("homeassistant.const")
        const.CONF_USERNAME = "username"
        helpers = ModuleType("homeassistant.helpers")
        helpers.issue_registry = SimpleNamespace(async_delete_issue=Mock())
        storage = ModuleType("homeassistant.helpers.storage")
        storage.Store = Mock(return_value=SimpleNamespace(async_remove=AsyncMock()))

        async def executor(function):
            return function()

        with TemporaryDirectory() as directory:
            hass = SimpleNamespace(async_add_executor_job=executor,
                                   config=SimpleNamespace(path=lambda *args: str(Path(directory).joinpath(*args))))
            entry = SimpleNamespace(entry_id="entry", data={"username": "user"})
            modules = {"homeassistant": ModuleType("homeassistant"), "homeassistant.const": const,
                       "homeassistant.helpers": helpers, "homeassistant.helpers.storage": storage}
            with patch.dict(sys.modules, modules):
                asyncio.run(tauron.async_remove_entry(hass, entry))
        helpers.issue_registry.async_delete_issue.assert_called_once_with(hass, "tauron", "pdf_folder_entry")

    def test_setup_unload_and_failed_platform_cleanup(self):
        const = ModuleType("homeassistant.const")
        const.Platform = SimpleNamespace(SENSOR="sensor", BUTTON="button")
        coordinator_module = ModuleType("custom_components.tauron.coordinator")
        coordinator = SimpleNamespace(async_config_entry_first_refresh=AsyncMock(), async_close=AsyncMock())
        coordinator_module.TauronCoordinator = Mock(return_value=coordinator)
        entries = SimpleNamespace(async_forward_entry_setups=AsyncMock(),
                                  async_unload_platforms=AsyncMock(return_value=True))
        hass = SimpleNamespace(config_entries=entries)
        entry = SimpleNamespace(options={})
        modules = {"homeassistant": ModuleType("homeassistant"), "homeassistant.const": const,
                   "custom_components.tauron.coordinator": coordinator_module}
        with patch.dict(sys.modules, modules):
            self.assertTrue(asyncio.run(tauron.async_setup_entry(hass, entry)))
            entries.async_forward_entry_setups.assert_awaited_once_with(entry, ["sensor", "button"])
            self.assertIs(entry.runtime_data, coordinator)
            self.assertTrue(asyncio.run(tauron.async_unload_entry(hass, entry)))
            entries.async_unload_platforms.assert_awaited_once_with(entry, ["sensor", "button"])
            coordinator.async_close.assert_awaited_once()
            coordinator.async_close.reset_mock()
            entries.async_forward_entry_setups.side_effect = RuntimeError("failed")
            with self.assertRaises(RuntimeError):
                asyncio.run(tauron.async_setup_entry(hass, entry))
            coordinator.async_close.assert_awaited_once()