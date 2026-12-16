"""Environment-backed settings for local SQLite and production PostgreSQL deployment."""

import os
from pathlib import Path
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent
load_dotenv(BACKEND_DIR / ".env")
load_dotenv(ROOT_DIR / ".env")


def normalize_database_url(raw_url: str | None) -> str:
    """Normalize SQLite or PostgreSQL DATABASE_URL for SQLAlchemy + psycopg3."""
    if not raw_url:
        db_file = ROOT_DIR / "database" / "duoguard.db"
        db_file.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{db_file.as_posix()}"
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://") and "+psycopg" not in url:
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class Settings:
    """Flask application configuration loaded strictly from environment variables."""

    FLASK_ENV = os.getenv("FLASK_ENV", "development").strip().lower()
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-insecure-fallback-change-me")
    DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL"))
    SQLALCHEMY_ECHO = os.getenv("SQLALCHEMY_ECHO", "false").lower() == "true"

    # Cross-origin origins for React frontend (local Vite + GitHub Pages)
    CORS_ORIGINS = [
        o.strip()
        for o in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000",
        ).split(",")
        if o.strip()
    ]

    # Separate administrator roles (seeded only when missing)
    DEFAULT_SOC_ADMIN_USERNAME = os.getenv("DEFAULT_SOC_ADMIN_USERNAME", "admin")
    DEFAULT_SOC_ADMIN_PASSWORD = os.getenv("DEFAULT_SOC_ADMIN_PASSWORD", "DuoGuard@Admin2026!")
    DEFAULT_NORMAL_ADMIN_USERNAME = os.getenv("DEFAULT_NORMAL_ADMIN_USERNAME", "normal_admin")
    DEFAULT_NORMAL_ADMIN_PASSWORD = os.getenv("DEFAULT_NORMAL_ADMIN_PASSWORD", "NormalReg@2026!")
    DEFAULT_DURESS_ADMIN_USERNAME = os.getenv("DEFAULT_DURESS_ADMIN_USERNAME", "duress_admin")
    DEFAULT_DURESS_ADMIN_PASSWORD = os.getenv("DEFAULT_DURESS_ADMIN_PASSWORD", "SecretDuress@2026!")

    # Default hardware device credentials
    DEFAULT_DEVICE_ID = os.getenv("DEFAULT_DEVICE_ID", "duoguard-locker-01")
    DEFAULT_DEVICE_NAME = os.getenv("DEFAULT_DEVICE_NAME", "DuoGuard Locker 01")
    DEFAULT_DEVICE_SECRET = os.getenv("DEFAULT_DEVICE_SECRET", "dg-device-secret-change-me")

    # Security timings
    CHALLENGE_TTL_SECONDS = int(os.getenv("CHALLENGE_TTL_SECONDS", "60"))
    ENROLL_JOB_TTL_SECONDS = int(os.getenv("ENROLL_JOB_TTL_SECONDS", "120"))
    REPLAY_WINDOW_SECONDS = int(os.getenv("REPLAY_WINDOW_SECONDS", "300"))
    DEVICE_ONLINE_WINDOW_SECONDS = int(os.getenv("DEVICE_ONLINE_WINDOW_SECONDS", "30"))
    DURESS_COOLDOWN_SECONDS = int(os.getenv("DURESS_COOLDOWN_SECONDS", "30"))
    TOKEN_TTL_SECONDS = int(os.getenv("TOKEN_TTL_SECONDS", "28800"))

    # Auth toggle (false = direct local access without login passwords; true = full RBAC login)
    REQUIRE_ADMIN_LOGIN = os.getenv("REQUIRE_ADMIN_LOGIN", "false").lower() == "true"

    # Optional local USB serial bridge fallback (set true only when testing tethered over USB without Wi-Fi)
    SERIAL_BRIDGE_ENABLED = os.getenv("SERIAL_BRIDGE_ENABLED", "false").lower() == "true"
    SERIAL_BRIDGE_PORT = os.getenv("SERIAL_BRIDGE_PORT", "COM24")

    # LAN UDP broadcast auto-discovery for ESP8266 (works on any Wi-Fi subnet/IP)
    UDP_DISCOVERY_ENABLED = os.getenv("UDP_DISCOVERY_ENABLED", "true").lower() == "true"
    UDP_DISCOVERY_PORT = int(os.getenv("UDP_DISCOVERY_PORT", "5005"))
    PUBLIC_BACKEND_PORT = int(os.getenv("PUBLIC_BACKEND_PORT", os.getenv("PORT", "5000")))

    # Cookie & HTTPS security
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAMESITE", "Lax")
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"

    # Configured alert recipients
    ALERT_SMS_TO = os.getenv("ALERT_SMS_TO", "+919441282219").strip()
    ALERT_EMAIL_TO = os.getenv("ALERT_EMAIL_TO", "resivedalertinformation@gmail.com").strip()

    # SMS Gateway (Twilio or Fast2SMS)
    SMS_PROVIDER = os.getenv("SMS_PROVIDER", "twilio").strip().lower()
    TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    TWILIO_FROM_NUMBER = os.getenv("TWILIO_FROM_NUMBER", "").strip()
    TWILIO_TRIAL_TEMPLATE_FALLBACK = os.getenv("TWILIO_TRIAL_TEMPLATE_FALLBACK", "true").lower() == "true"
    FAST2SMS_API_KEY = os.getenv("FAST2SMS_API_KEY", "").strip()

    # Email Delivery (HTTPS Webhook / Resend / Brevo for Render Free Tier, or SMTP locally)
    EMAIL_WEBHOOK_URL = os.getenv("EMAIL_WEBHOOK_URL", "").strip()
    EMAIL_WEBHOOK_SECRET = os.getenv("EMAIL_WEBHOOK_SECRET", "").strip()
    RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
    BREVO_API_KEY = os.getenv("BREVO_API_KEY", "").strip()
    SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
    SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").lower() == "true"
    SMTP_USERNAME = os.getenv("SMTP_USERNAME", "").strip()
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
    ALERT_EMAIL_FROM = os.getenv("ALERT_EMAIL_FROM", "").strip()

    # Optional fixed installation coordinates (never invented!)
    SITE_LATITUDE = os.getenv("SITE_LATITUDE", "").strip()
    SITE_LONGITUDE = os.getenv("SITE_LONGITUDE", "").strip()
    SITE_LOCATION_LABEL = os.getenv("SITE_LOCATION_LABEL", "").strip()

