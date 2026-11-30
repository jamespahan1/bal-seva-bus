"""Configuration, read from the environment (and a local .env file in development)."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _sqlite_url_absolute(url: str) -> str:
    """sqlite:///relative/path.db -> absolute against the project root, so the
    CLI and the web server always open the same file regardless of cwd."""
    prefix = "sqlite:///"
    if url.startswith(prefix) and not url.startswith(prefix + "/") and ":memory:" not in url:
        path = BASE_DIR / url[len(prefix):]
        path.parent.mkdir(parents=True, exist_ok=True)
        return prefix + str(path)
    return url


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY") or None
    SQLALCHEMY_DATABASE_URI = _sqlite_url_absolute(
        os.environ.get("DATABASE_URL", "sqlite:///instance/balseva.db"))
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_DIR = str((BASE_DIR / os.environ.get("UPLOAD_DIR", "uploads")).resolve())
    BACKUP_DIR = str((BASE_DIR / os.environ.get("BACKUP_DIR", "backups")).resolve())
    MAX_CONTENT_LENGTH = 25 * 1024 * 1024  # two photos per fuel submission

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE")
    REMEMBER_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE")
    REMEMBER_COOKIE_HTTPONLY = True
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 12
    TRUST_PROXY = _bool("TRUST_PROXY")
    WTF_CSRF_TIME_LIMIT = None

    SCHOOL_NAME = os.environ.get("SCHOOL_NAME", "Bal Seva Transport Services")
    SCHOOL_ADDRESS = os.environ.get("SCHOOL_ADDRESS", "Swami Vivekanand Nagar, Kalakhadak, Wakad, 411057")
    SCHOOL_PHONE = os.environ.get("SCHOOL_PHONE", "")

    MAX_LOGIN_ATTEMPTS = int(os.environ.get("MAX_LOGIN_ATTEMPTS", 5))
    ACCOUNT_LOCKOUT_MINUTES = int(os.environ.get("ACCOUNT_LOCKOUT_MINUTES", 15))
    IP_RATE_LIMIT = int(os.environ.get("IP_RATE_LIMIT", 20))
    IP_RATE_LIMIT_WINDOW_MINUTES = int(os.environ.get("IP_RATE_LIMIT_WINDOW_MINUTES", 15))

    STORAGE_BACKEND = os.environ.get("STORAGE_BACKEND", "local")
    MAX_UPLOAD_BYTES = 10 * 1024 * 1024
    OCR_PROVIDER = os.environ.get("OCR_PROVIDER", "claude")  # claude | none
    OCR_MODEL = os.environ.get("OCR_MODEL", "claude-haiku-5-5")
    # ANTHROPIC_API_KEY is read straight from the environment by services/ocr.py, never stored.

    AI_MODEL = os.environ.get("AI_MODEL", "claude-sonnet-5-5")
    WHATSAPP_API_VERSION = os.environ.get("WHATSAPP_API_VERSION", "v21.0")
    WHATSAPP_RATE_PER_SEC = float(os.environ.get("WHATSAPP_RATE_PER_SEC", 5))
    FEE_DUE_DAY = int(os.environ.get("FEE_DUE_DAY", 10))

    # Lets tests pin "today" so as-of-today dues are deterministic.
    FIXED_TODAY = os.environ.get("FIXED_TODAY") or None
