"""Runtime configuration, read once from environment variables."""
import os


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in {"1", "true", "yes", "on"}


DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql+psycopg://wcs:wcs@localhost:5432/wcs")

# Sessions: sliding inactivity timeout + absolute lifetime, both enforced server-side.
SESSION_IDLE_MINUTES = int(os.environ.get("SESSION_IDLE_MINUTES", "15"))
SESSION_MAX_HOURS = int(os.environ.get("SESSION_MAX_HOURS", "12"))
SESSION_COOKIE = "wcs_session"
# Keep true in any real deployment (HTTPS). Browsers accept Secure cookies on http://localhost,
# so the local demo works with true in Chrome/Firefox.
COOKIE_SECURE = _bool("COOKIE_SECURE", True)

# Login throttling (per username and per client IP, in-process)
LOGIN_MAX_FAILURES = int(os.environ.get("LOGIN_MAX_FAILURES", "5"))
LOGIN_LOCK_MINUTES = int(os.environ.get("LOGIN_LOCK_MINUTES", "15"))

# Bootstrap admin. If no admin exists and ADMIN_PASSWORD is unset, a random password is generated and logged once.
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD") or None

# Password for the fake demo clinicians (used only by `python -m app.seed`, dev compose).
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "demo-clinician-2026")

STATIC_DIR = os.environ.get("STATIC_DIR", "")  # built frontend; empty in dev (Vite serves it)

# Open Wearables (the external service that holds device connections and normalised data).
# The API key is a secret: read from the environment only, never logged or returned by the API.
OPEN_WEARABLES_BASE_URL = os.environ.get("OPEN_WEARABLES_BASE_URL", "").rstrip("/")
OPEN_WEARABLES_API_KEY = os.environ.get("OPEN_WEARABLES_API_KEY", "")
OPEN_WEARABLES_TIMEOUT_SECONDS = float(os.environ.get("OPEN_WEARABLES_TIMEOUT_SECONDS", "20"))
OW_SYNC_INTERVAL_HOURS = float(os.environ.get("OW_SYNC_INTERVAL_HOURS", "6"))   # scheduled pull per connected patient
OW_HISTORY_DAYS = int(os.environ.get("OW_HISTORY_DAYS", "90"))                    # first pull after connecting
OW_WAIT_FOR_PROVIDER_SECONDS = int(os.environ.get("OW_WAIT_FOR_PROVIDER_SECONDS", "240"))  # wait for OW's own sync run
# Where a patient's browser can reach Open Wearables' web pages (its pairing "connected" page).
OPEN_WEARABLES_FRONTEND_URL = os.environ.get("OPEN_WEARABLES_FRONTEND_URL", "http://localhost:3000").rstrip("/")
# Public address of this app for patient invite links. Empty: taken from the clinician's request.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
# Patients' local time when the data itself carries no offset (Open Wearables' Polar continuous HR has none).
DEFAULT_UTC_OFFSET = os.environ.get("DEFAULT_UTC_OFFSET", "+00:00")
# Open Wearables stores Polar's local clock times (continuous HR, per-minute steps) as if they were UTC.
# True: this app shifts them back by the patient's UTC offset. Set false once Open Wearables is fixed.
OW_POLAR_LOCAL_TIME_FIX = _bool("OW_POLAR_LOCAL_TIME_FIX", True)
