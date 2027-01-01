"""Constants for the Tauron integration."""

from datetime import timedelta
from hashlib import sha256

DOMAIN = "tauron"
CONF_IMPORT_HISTORY = "import_history"
CONF_SAVE_PDF = "save_pdf"
CONF_PDF_FOLDER = "pdf_folder"
CONF_PDF_SINCE = "pdf_since"
CONF_UPDATE_INTERVAL_HOURS = "update_interval_hours"
DEFAULT_UPDATE_INTERVAL_HOURS = 6
SERVICE_IMPORT_HISTORY = "import_history"
UPDATE_INTERVAL = timedelta(hours=DEFAULT_UPDATE_INTERVAL_HOURS)


def session_path(hass, username: str) -> str:
    """Use an account-specific path without exposing the login in the filename."""
    digest = sha256(username.strip().lower().encode()).hexdigest()
    return hass.config.path(".storage", f"{DOMAIN}_session_{digest}.json")