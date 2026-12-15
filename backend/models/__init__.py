"""SQLAlchemy 2.0 ORM models and engine/session management for SQLite & PostgreSQL."""

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    create_engine,
    inspect,
    select,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, scoped_session, sessionmaker
from werkzeug.security import generate_password_hash


def utc_now_iso() -> str:
    """Return UTC ISO-8601 timestamp."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def utc_now_ts() -> int:
    """Return UTC Unix epoch seconds."""
    return int(datetime.now(timezone.utc).timestamp())


class Base(DeclarativeBase):
    """Declarative base for all DuoGuard models."""


class Administrator(Base):
    __tablename__ = "administrators"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "role IN ('NORMAL_ADMIN', 'DURESS_ADMIN', 'SUPER_ADMIN')",
            name="ck_admin_role",
        ),
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    user_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    department: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    device_name: Mapped[str] = mapped_column(String(120), nullable=False)
    device_secret: Mapped[str] = mapped_column(String(255), nullable=False)
    sensor_capacity: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    site_latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    site_longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    site_location_label: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    site_location_updated_at: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class Fingerprint(Base):
    __tablename__ = "fingerprints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    internal_identifier: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    finger_id: Mapped[int] = mapped_column(Integer, nullable=False)
    classification: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE", nullable=False)
    enrolled_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        CheckConstraint("classification IN ('NORMAL', 'DURESS')", name="ck_fp_class"),
        CheckConstraint("status IN ('ACTIVE', 'DISABLED', 'REMOVED')", name="ck_fp_status"),
        Index("ix_fp_device_slot", "device_id", "finger_id"),
        Index("ix_fp_class_status", "classification", "status"),
    )


class AuthenticationEvent(Base):
    __tablename__ = "authentication_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_uuid: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    challenge_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    finger_id: Mapped[int] = mapped_column(Integer, nullable=False)
    auth_type: Mapped[str] = mapped_column(String(16), nullable=False)
    result: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    lock_authorized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    client_ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        CheckConstraint("auth_type IN ('NORMAL', 'DURESS', 'UNKNOWN')", name="ck_event_type"),
        Index("ix_events_created", "created_at"),
    )


class DuressIncident(Base):
    __tablename__ = "duress_incidents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    event_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("authentication_events.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    device_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False
    )
    finger_id: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    location_source: Mapped[str] = mapped_column(String(32), default="UNAVAILABLE", nullable=False)
    location_timestamp: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    maps_url: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    review_status: Mapped[str] = mapped_column(String(16), default="NEW", nullable=False)
    reviewed_by: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    review_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reviewed_at: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        CheckConstraint("review_status IN ('NEW', 'REVIEWED')", name="ck_inc_review"),
    )


class NotificationLog(Base):
    __tablename__ = "notification_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("duress_incidents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    recipient: Mapped[str] = mapped_column(String(160), nullable=False)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_response: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)

    __table_args__ = (
        CheckConstraint("channel IN ('SMS', 'EMAIL')", name="ck_notif_channel"),
        CheckConstraint("status IN ('PENDING', 'DELIVERED', 'FAILED')", name="ck_notif_status"),
    )


class DeviceStatus(Base):
    __tablename__ = "device_status"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), unique=True, nullable=False
    )
    nodemcu_status: Mapped[str] = mapped_column(String(32), default="OFFLINE", nullable=False)
    sensor_status: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    oled_status: Mapped[str] = mapped_column(String(32), default="unknown", nullable=False)
    lock_mechanism_status: Mapped[str] = mapped_column(
        String(40), default="SIMULATED_NO_ACTUATOR", nullable=False
    )
    sensor_capacity: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    occupied_slots_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    firmware_version: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False)
    ip_address: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    wifi_status: Mapped[str] = mapped_column(String(24), default="DISCONNECTED", nullable=False)
    wifi_ssid: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    wifi_rssi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sensor_detail: Mapped[str] = mapped_column(String(160), default="Waiting for ESP8266 heartbeat", nullable=False)
    scan_stage: Mapped[str] = mapped_column(String(32), default="IDLE", nullable=False)
    scan_message: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    locker_status: Mapped[str] = mapped_column(String(24), default="LOCKED", nullable=False)
    last_scan_at: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    last_scan_result: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    last_heartbeat_ts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_heartbeat_at: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    last_communication_at: Mapped[str] = mapped_column(String(40), default="", nullable=False)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_type: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(80), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ip_address: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class LoginChallenge(Base):
    __tablename__ = "login_challenges"

    challenge_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    device_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), default="PENDING", nullable=False)
    result: Mapped[str] = mapped_column(String(32), default="NONE", nullable=False)
    matched_role: Mapped[str] = mapped_column(String(16), default="NONE", nullable=False)
    matched_user_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    lock_authorized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    browser_latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    browser_longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    browser_location_ts: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    scan_stage: Mapped[str] = mapped_column(String(32), default="WAITING_FOR_FINGER", nullable=False)
    scan_message: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    client_ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    created_ts: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_ts: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    expires_at: Mapped[str] = mapped_column(String(40), nullable=False)
    completed_at: Mapped[str] = mapped_column(String(40), default="", nullable=False)


class EnrollmentJob(Base):
    __tablename__ = "enrollment_jobs"

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    device_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("devices.device_id", ondelete="CASCADE"), nullable=False
    )
    requested_by: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    internal_identifier: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    finger_id: Mapped[int] = mapped_column(Integer, nullable=False)
    classification: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="PENDING", nullable=False)
    progress_step: Mapped[str] = mapped_column(String(32), default="QUEUED", nullable=False)
    progress_message: Mapped[str] = mapped_column(String(160), default="Waiting for ESP8266 sensor...", nullable=False)
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_ts: Mapped[int] = mapped_column(Integer, nullable=False)
    expires_ts: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    completed_at: Mapped[str] = mapped_column(String(40), default="", nullable=False)


class UsedNonce(Base):
    __tablename__ = "used_nonces"

    nonce_key: Mapped[str] = mapped_column(String(192), primary_key=True)
    expires_ts: Mapped[int] = mapped_column(Integer, nullable=False)


class SystemSetting(Base):
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)


def setup_database(app) -> None:
    """Create engine, bind scoped session, create tables, and seed defaults."""
    db_url = app.config["DATABASE_URL"]
    connect_args = {"check_same_thread": False} if db_url.startswith("sqlite") else {"connect_timeout": 10}
    engine = create_engine(
        db_url,
        echo=app.config.get("SQLALCHEMY_ECHO", False),
        pool_pre_ping=True,
        connect_args=connect_args,
    )
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db_session = scoped_session(session_factory)
    app.extensions["sa_engine"] = engine
    app.extensions["sa_session"] = db_session

    Base.metadata.create_all(bind=engine)
    _ensure_columns(engine)
    seed_defaults(app, db_session)


def _ensure_columns(engine) -> None:
    """Safely add any new columns to an existing local SQLite or PostgreSQL database."""
    migrations = {
        "device_status": [
            ("wifi_status", "VARCHAR(24) NOT NULL DEFAULT 'DISCONNECTED'"),
            ("wifi_ssid", "VARCHAR(64) NOT NULL DEFAULT ''"),
            ("wifi_rssi", "INTEGER"),
            ("sensor_detail", "VARCHAR(160) NOT NULL DEFAULT 'Waiting for ESP8266 heartbeat'"),
            ("scan_stage", "VARCHAR(32) NOT NULL DEFAULT 'IDLE'"),
            ("scan_message", "VARCHAR(160) NOT NULL DEFAULT ''"),
            ("locker_status", "VARCHAR(24) NOT NULL DEFAULT 'LOCKED'"),
            ("last_scan_at", "VARCHAR(40) NOT NULL DEFAULT ''"),
            ("last_scan_result", "VARCHAR(40) NOT NULL DEFAULT ''"),
        ],
        "login_challenges": [
            ("scan_stage", "VARCHAR(32) NOT NULL DEFAULT 'WAITING_FOR_FINGER'"),
            ("scan_message", "VARCHAR(160) NOT NULL DEFAULT ''"),
        ],
        "enrollment_jobs": [
            ("progress_step", "VARCHAR(32) NOT NULL DEFAULT 'QUEUED'"),
            ("progress_message", "VARCHAR(160) NOT NULL DEFAULT 'Waiting for ESP8266 sensor...'"),
        ],
    }
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table_name, cols in migrations.items():
            if not inspector.has_table(table_name):
                continue
            existing = {c["name"] for c in inspector.get_columns(table_name)}
            for col_name, col_ddl in cols:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))


def seed_defaults(app, db_session) -> None:
    """Seed initial administrators, default device, and runtime settings idempotently."""
    now_iso = utc_now_iso()
    try:
        admins_to_seed = [
            (
                app.config["DEFAULT_SOC_ADMIN_USERNAME"],
                app.config["DEFAULT_SOC_ADMIN_PASSWORD"],
                "Security Operations Administrator",
                "SUPER_ADMIN",
            ),
            (
                app.config["DEFAULT_NORMAL_ADMIN_USERNAME"],
                app.config["DEFAULT_NORMAL_ADMIN_PASSWORD"],
                "Normal Fingerprint Registrar",
                "NORMAL_ADMIN",
            ),
            (
                app.config["DEFAULT_DURESS_ADMIN_USERNAME"],
                app.config["DEFAULT_DURESS_ADMIN_PASSWORD"],
                "Secret Duress Registrar",
                "DURESS_ADMIN",
            ),
        ]
        for username, pwd, full_name, role in admins_to_seed:
            exists = db_session.scalar(
                select(Administrator).where(Administrator.username == username)
            )
            if not exists:
                db_session.add(
                    Administrator(
                        username=username,
                        password_hash=generate_password_hash(pwd),
                        full_name=full_name,
                        role=role,
                        is_active=True,
                        created_at=now_iso,
                    )
                )
            elif pwd:
                exists.password_hash = generate_password_hash(pwd)
                exists.is_active = True

        dev_id = app.config["DEFAULT_DEVICE_ID"]
        device = db_session.scalar(select(Device).where(Device.device_id == dev_id))
        if not device:
            lat = _parse_float(app.config.get("SITE_LATITUDE", ""))
            lon = _parse_float(app.config.get("SITE_LONGITUDE", ""))
            device = Device(
                device_id=dev_id,
                device_name=app.config["DEFAULT_DEVICE_NAME"],
                device_secret=app.config["DEFAULT_DEVICE_SECRET"],
                sensor_capacity=300,
                is_active=True,
                site_latitude=lat,
                site_longitude=lon,
                site_location_label=app.config.get("SITE_LOCATION_LABEL", ""),
                site_location_updated_at=now_iso if (lat is not None and lon is not None) else "",
                created_at=now_iso,
            )
            db_session.add(device)
            db_session.flush()
        elif app.config.get("DEFAULT_DEVICE_SECRET"):
            device.device_secret = app.config["DEFAULT_DEVICE_SECRET"]

        dev_stat = db_session.scalar(
            select(DeviceStatus).where(DeviceStatus.device_id == dev_id)
        )
        if not dev_stat:
            db_session.add(
                DeviceStatus(
                    device_id=dev_id,
                    nodemcu_status="OFFLINE",
                    sensor_status="unknown",
                    oled_status="unknown",
                    lock_mechanism_status="SIMULATED_NO_ACTUATOR",
                    sensor_capacity=300,
                    occupied_slots_json="[]",
                )
            )

        defaults = {
            "challenge_ttl_seconds": str(app.config["CHALLENGE_TTL_SECONDS"]),
            "device_online_window_seconds": str(app.config["DEVICE_ONLINE_WINDOW_SECONDS"]),
            "duress_cooldown_seconds": str(app.config["DURESS_COOLDOWN_SECONDS"]),
            "sms_alerts_enabled": "true",
            "email_alerts_enabled": "true",
            "alert_sms_to": app.config["ALERT_SMS_TO"],
            "alert_email_to": app.config["ALERT_EMAIL_TO"],
            "neutral_locker_message": "Verification incomplete. Please try again or contact support.",
        }
        for k, v in defaults.items():
            if not db_session.get(SystemSetting, k):
                db_session.add(SystemSetting(key=k, value=v, updated_at=now_iso))

        db_session.commit()
    except Exception:
        db_session.rollback()
        raise
    finally:
        db_session.remove()


def _parse_float(raw: str) -> float | None:
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def get_db_session():
    """Return current scoped SQLAlchemy session from active Flask app."""
    from flask import current_app
    return current_app.extensions["sa_session"]

