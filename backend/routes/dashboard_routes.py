"""SOC Dashboard, Authentication History, Duress Incidents, Device Status & Settings APIs."""

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import desc, func, or_, select
from backend.models import (
    AuditLog,
    AuthenticationEvent,
    Device,
    DeviceStatus,
    DuressIncident,
    Fingerprint,
    NotificationLog,
    SystemSetting,
    User,
    get_db_session,
    utc_now_iso,
    utc_now_ts,
)
from backend.services.location_service import is_valid_coordinates
from backend.services.notification_service import (
    format_email_message,
    format_sms_message,
    is_email_configured,
    is_sms_configured,
    send_email_configured,
    send_sms_fast2sms,
    send_sms_twilio,
)
from backend.services.security_service import (
    get_live_device_snapshot,
    get_setting_int,
    get_setting_str,
    record_audit_log,
    require_roles,
)

dashboard_bp = Blueprint("dashboard_routes", __name__, url_prefix="/api")


@dashboard_bp.get("/system/live-status")
@dashboard_bp.get("/device/status")
def system_live_status():
    """Real-time hardware, Wi-Fi, AS608 sensor, database, and locker telemetry."""
    device_id = request.args.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]
    db = get_db_session()
    return jsonify(get_live_device_snapshot(db, device_id))


@dashboard_bp.get("/dashboard/stats")
@require_roles("SUPER_ADMIN")
def dashboard_stats():
    db = get_db_session()
    now_ts = utc_now_ts()
    online_win = get_setting_int(
        "device_online_window_seconds", current_app.config["DEVICE_ONLINE_WINDOW_SECONDS"]
    )

    total_users = db.scalar(select(func.count(User.id)).where(User.is_active == True)) or 0
    normal_fps = (
        db.scalar(
            select(func.count(Fingerprint.id)).where(
                Fingerprint.classification == "NORMAL", Fingerprint.status != "REMOVED"
            )
        )
        or 0
    )
    duress_fps = (
        db.scalar(
            select(func.count(Fingerprint.id)).where(
                Fingerprint.classification == "DURESS", Fingerprint.status != "REMOVED"
            )
        )
        or 0
    )
    successful_access = (
        db.scalar(
            select(func.count(AuthenticationEvent.id)).where(
                AuthenticationEvent.auth_type == "NORMAL",
                AuthenticationEvent.result == "ACCESS_GRANTED",
            )
        )
        or 0
    )
    invalid_attempts = (
        db.scalar(
            select(func.count(AuthenticationEvent.id)).where(
                AuthenticationEvent.auth_type == "UNKNOWN"
            )
        )
        or 0
    )
    total_duress_alerts = db.scalar(select(func.count(DuressIncident.id))) or 0
    new_duress_alerts = (
        db.scalar(
            select(func.count(DuressIncident.id)).where(DuressIncident.review_status == "NEW")
        )
        or 0
    )

    statuses = db.scalars(select(DeviceStatus)).all()
    online_devices = sum(
        1
        for s in statuses
        if s.last_heartbeat_ts and (now_ts - s.last_heartbeat_ts) <= online_win
    )

    latest_incidents = db.scalars(
        select(DuressIncident).order_by(desc(DuressIncident.id)).limit(5)
    ).all()
    system_health = get_live_device_snapshot(db)

    return jsonify(
        {
            "total_users": total_users,
            "total_normal_fingerprints": normal_fps,
            "total_duress_fingerprints": duress_fps,
            "successful_locker_access": successful_access,
            "invalid_fingerprint_attempts": invalid_attempts,
            "total_duress_alerts": total_duress_alerts,
            "new_duress_alerts": new_duress_alerts,
            "online_devices": online_devices,
            "total_devices": len(statuses),
            "system_health": system_health,
            "latest_incidents": [
                {
                    "id": inc.id,
                    "incident_code": inc.incident_code,
                    "device_id": inc.device_id,
                    "finger_id": inc.finger_id,
                    "latitude": inc.latitude,
                    "longitude": inc.longitude,
                    "location_source": inc.location_source,
                    "maps_url": inc.maps_url,
                    "review_status": inc.review_status,
                    "created_at": inc.created_at,
                }
                for inc in latest_incidents
            ],
        }
    )


@dashboard_bp.get("/events")
@dashboard_bp.get("/fingerprint/events")
@require_roles("SUPER_ADMIN")
def list_events():
    filter_type = request.args.get("filter", "all").strip().lower()
    search = request.args.get("search", "").strip()
    limit = min(max(request.args.get("limit", default=100, type=int), 1), 300)

    db = get_db_session()
    stmt = (
        select(AuthenticationEvent, User, Device)
        .outerjoin(User, AuthenticationEvent.user_id == User.id)
        .outerjoin(Device, AuthenticationEvent.device_id == Device.device_id)
    )

    if filter_type == "normal":
        stmt = stmt.where(
            AuthenticationEvent.auth_type == "NORMAL",
            AuthenticationEvent.result == "ACCESS_GRANTED",
        )
    elif filter_type == "invalid":
        stmt = stmt.where(AuthenticationEvent.result == "INVALID_FINGERPRINT")
    elif filter_type == "denied":
        stmt = stmt.where(AuthenticationEvent.lock_authorized == False)
    elif filter_type == "duress":
        stmt = stmt.where(AuthenticationEvent.auth_type == "DURESS")

    if search:
        like = f"%{search}%"
        stmt = stmt.where(
            or_(
                AuthenticationEvent.challenge_id.ilike(like),
                AuthenticationEvent.device_id.ilike(like),
                AuthenticationEvent.event_uuid.ilike(like),
                User.full_name.ilike(like),
            )
        )

    rows = db.execute(stmt.order_by(desc(AuthenticationEvent.id)).limit(limit)).all()
    return jsonify(
        {
            "events": [
                {
                    "id": ev.id,
                    "event_uuid": ev.event_uuid,
                    "challenge_id": ev.challenge_id,
                    "device_id": ev.device_id,
                    "device_name": dev.device_name if dev else ev.device_id,
                    "user_id": ev.user_id,
                    "user_identifier": u.full_name if u else ("Unregistered" if ev.finger_id == -1 else f"Slot #{ev.finger_id}"),
                    "finger_id": ev.finger_id,
                    "auth_type": ev.auth_type,
                    "result": ev.result,
                    "confidence": ev.confidence,
                    "lock_authorized": ev.lock_authorized,
                    "created_at": ev.created_at,
                }
                for ev, u, dev in rows
            ]
        }
    )


@dashboard_bp.get("/incidents")
@require_roles("DURESS_ADMIN", "SUPER_ADMIN")
def list_incidents():
    category = request.args.get("category", "all").strip().lower()
    db = get_db_session()
    stmt = (
        select(DuressIncident, Device)
        .outerjoin(Device, DuressIncident.device_id == Device.device_id)
    )
    if category == "new":
        stmt = stmt.where(DuressIncident.review_status == "NEW")
    elif category == "reviewed":
        stmt = stmt.where(DuressIncident.review_status == "REVIEWED")

    rows = db.execute(stmt.order_by(desc(DuressIncident.id))).all()
    items = []
    for inc, dev in rows:
        logs = db.scalars(
            select(NotificationLog).where(NotificationLog.incident_id == inc.id)
        ).all()
        sms_log = next((l for l in logs if l.channel == "SMS"), None)
        email_log = next((l for l in logs if l.channel == "EMAIL"), None)
        items.append(
            {
                "id": inc.id,
                "incident_code": inc.incident_code,
                "device_id": inc.device_id,
                "device_name": dev.device_name if dev else inc.device_id,
                "finger_id": inc.finger_id,
                "latitude": inc.latitude,
                "longitude": inc.longitude,
                "location_source": inc.location_source,
                "location_timestamp": inc.location_timestamp,
                "maps_url": inc.maps_url,
                "review_status": inc.review_status,
                "reviewed_by": inc.reviewed_by,
                "review_note": inc.review_note,
                "reviewed_at": inc.reviewed_at,
                "sms_status": sms_log.status if sms_log else "PENDING",
                "sms_detail": sms_log.provider_response if sms_log else "",
                "email_status": email_log.status if email_log else "PENDING",
                "email_detail": email_log.provider_response if email_log else "",
                "created_at": inc.created_at,
            }
        )

    return jsonify({"incidents": items})


@dashboard_bp.post("/incidents/<int:incident_id>/review")
@require_roles("DURESS_ADMIN", "SUPER_ADMIN")
def review_incident(incident_id: int):
    data = request.get_json(silent=True) or {}
    note = str(data.get("note", "")).strip()[:500]
    db = get_db_session()
    inc = db.get(DuressIncident, incident_id)
    if not inc:
        return jsonify({"error": "Incident not found."}), 404

    inc.review_status = "REVIEWED"
    inc.reviewed_by = g.admin.username
    inc.review_note = note
    inc.reviewed_at = utc_now_iso()
    record_audit_log(
        actor_type="ADMIN",
        actor_id=g.admin.username,
        action="INCIDENT_REVIEWED",
        target=inc.incident_code,
        details=note,
        commit=False,
    )
    db.commit()
    return jsonify({"id": inc.id, "incident_code": inc.incident_code, "review_status": inc.review_status})


@dashboard_bp.get("/devices")
@require_roles("SUPER_ADMIN")
def list_devices():
    db = get_db_session()
    now_ts = utc_now_ts()
    online_win = get_setting_int(
        "device_online_window_seconds", current_app.config["DEVICE_ONLINE_WINDOW_SECONDS"]
    )
    rows = db.execute(
        select(Device, DeviceStatus).outerjoin(
            DeviceStatus, Device.device_id == DeviceStatus.device_id
        )
    ).all()

    devices = []
    for dev, stat in rows:
        snap = get_live_device_snapshot(db, dev.device_id)
        devices.append(
            {
                "device_id": dev.device_id,
                "device_name": dev.device_name,
                "nodemcu_status": snap["esp8266_status"],
                "wifi_status": snap["wifi_status"],
                "wifi_ssid": snap["wifi_ssid"],
                "wifi_rssi": snap["wifi_rssi"],
                "sensor_status": snap["sensor_status"],
                "sensor_detail": snap["sensor_detail"],
                "scan_stage": snap["scan_stage"],
                "locker_status": snap["locker_status"],
                "oled_status": snap["oled_status"],
                "lock_mechanism_status": snap["lock_mechanism_status"],
                "sensor_capacity": snap["sensor_capacity"],
                "firmware_version": snap["firmware_version"],
                "ip_address": snap["ip_address"],
                "last_heartbeat_at": snap["last_heartbeat_at"],
                "last_communication_at": snap["last_communication_at"],
                "last_scan_at": snap["last_scan_at"],
                "last_scan_result": snap["last_scan_result"],
                "site_latitude": dev.site_latitude,
                "site_longitude": dev.site_longitude,
                "site_location_label": dev.site_location_label,
                "site_location_updated_at": dev.site_location_updated_at,
            }
        )

    return jsonify({"devices": devices})


@dashboard_bp.get("/audit-logs")
@require_roles("SUPER_ADMIN")
def list_audit_logs():
    limit = min(max(request.args.get("limit", default=100, type=int), 1), 300)
    db = get_db_session()
    logs = db.scalars(select(AuditLog).order_by(desc(AuditLog.id)).limit(limit)).all()
    return jsonify(
        {
            "audit_logs": [
                {
                    "id": l.id,
                    "actor_type": l.actor_type,
                    "actor_id": l.actor_id,
                    "action": l.action,
                    "target": l.target,
                    "details": l.details,
                    "ip_address": l.ip_address,
                    "created_at": l.created_at,
                }
                for l in logs
            ]
        }
    )


@dashboard_bp.get("/settings")
@require_roles("SUPER_ADMIN")
def get_settings():
    cfg = current_app.config
    db = get_db_session()
    settings = {s.key: s.value for s in db.scalars(select(SystemSetting)).all()}
    dev = db.scalar(
        select(Device).where(Device.device_id == cfg["DEFAULT_DEVICE_ID"])
    )
    sms_ok, sms_provider = is_sms_configured(cfg)
    email_ok, email_provider = is_email_configured(cfg)
    return jsonify(
        {
            "settings": settings,
            "location": {
                "device_id": dev.device_id if dev else "",
                "site_latitude": dev.site_latitude if dev else None,
                "site_longitude": dev.site_longitude if dev else None,
                "site_location_label": dev.site_location_label if dev else "",
                "site_location_updated_at": dev.site_location_updated_at if dev else "",
            },
            "providers": {
                "sms_configured": sms_ok,
                "sms_provider": sms_provider,
                "smtp_configured": email_ok,
                "email_provider": email_provider,
            },
        }
    )


@dashboard_bp.put("/settings")
@require_roles("SUPER_ADMIN")
def update_settings():
    data = request.get_json(silent=True) or {}
    db = get_db_session()
    now_iso = utc_now_iso()

    allowed_keys = {
        "challenge_ttl_seconds",
        "device_online_window_seconds",
        "duress_cooldown_seconds",
        "sms_alerts_enabled",
        "email_alerts_enabled",
        "alert_sms_to",
        "alert_email_to",
        "neutral_locker_message",
    }
    for k in allowed_keys:
        if k in data:
            val = str(data[k]).strip()[:200]
            if k in {"challenge_ttl_seconds", "device_online_window_seconds", "duress_cooldown_seconds"}:
                try:
                    num = int(val)
                    if num < 5 or num > 600:
                        return jsonify({"error": f"{k} must be between 5 and 600."}), 400
                except ValueError:
                    return jsonify({"error": f"{k} must be an integer."}), 400
            row = db.get(SystemSetting, k)
            if row:
                row.value = val
                row.updated_at = now_iso
            else:
                db.add(SystemSetting(key=k, value=val, updated_at=now_iso))

    # Optional fixed site location configuration
    if "site_latitude" in data or "site_longitude" in data:
        dev_id = str(data.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]).strip()
        dev = db.scalar(select(Device).where(Device.device_id == dev_id))
        if not dev:
            return jsonify({"error": "Device not found for location update."}), 404

        raw_lat = data.get("site_latitude")
        raw_lon = data.get("site_longitude")
        if raw_lat in (None, "") and raw_lon in (None, ""):
            dev.site_latitude = None
            dev.site_longitude = None
            dev.site_location_label = ""
            dev.site_location_updated_at = ""
        else:
            try:
                f_lat = float(raw_lat)
                f_lon = float(raw_lon)
            except (TypeError, ValueError):
                return jsonify({"error": "site_latitude and site_longitude must be numbers."}), 400
            if not is_valid_coordinates(f_lat, f_lon):
                return jsonify({"error": "Coordinates out of valid range (-90..90, -180..180)."}), 400
            dev.site_latitude = f_lat
            dev.site_longitude = f_lon
            dev.site_location_label = str(data.get("site_location_label", "")).strip()[:160]
            dev.site_location_updated_at = now_iso

    record_audit_log(
        actor_type="ADMIN",
        actor_id=g.admin.username,
        action="SETTINGS_UPDATED",
        target="system_settings",
        commit=False,
    )
    db.commit()
    return get_settings()


@dashboard_bp.post("/settings/test-alerts")
@require_roles("SUPER_ADMIN")
def test_alert_channels():
    """Run an explicit administrator test of configured SMS and Email notification providers."""
    cfg = current_app.config
    sms_to = get_setting_str("alert_sms_to", cfg.get("ALERT_SMS_TO", "+919441282219"))
    email_to = get_setting_str("alert_email_to", cfg.get("ALERT_EMAIL_TO", "resivedalertinformation@gmail.com"))
    info = {
        "incident_code": "DIAG-TEST-01",
        "device_id": cfg.get("DEFAULT_DEVICE_ID", "duoguard-locker-01"),
        "device_name": cfg.get("DEFAULT_DEVICE_NAME", "DuoGuard Locker 01"),
        "date_str": utc_now_iso()[:10],
        "time_str": utc_now_iso()[11:19] + " UTC",
        "latitude": None,
        "longitude": None,
        "location_source": "DIAGNOSTIC_TEST",
        "maps_url": "",
    }

    sms_ok, sms_provider = is_sms_configured(cfg)
    if not sms_ok:
        sms_res = {"status": "FAILED", "detail": f"Missing {sms_provider.upper()} credentials in environment variables."}
    else:
        try:
            txt = format_sms_message(info)
            detail = send_sms_fast2sms(cfg, sms_to, txt) if sms_provider == "fast2sms" else send_sms_twilio(cfg, sms_to, txt)
            sms_res = {"status": "DELIVERED", "detail": detail}
        except Exception as exc:
            sms_res = {"status": "FAILED", "detail": f"{type(exc).__name__}: {str(exc)[:220]}"}

    email_ok, _ = is_email_configured(cfg)
    if not email_ok:
        email_res = {"status": "FAILED", "detail": "Missing EMAIL_WEBHOOK_URL / RESEND_API_KEY / SMTP credentials in environment variables."}
    else:
        try:
            subj, body = format_email_message(info)
            detail = send_email_configured(cfg, email_to, subj, body)
            email_res = {"status": "DELIVERED", "detail": detail}
        except Exception as exc:
            email_res = {"status": "FAILED", "detail": f"{type(exc).__name__}: {str(exc)[:220]}"}

    record_audit_log(
        actor_type="ADMIN",
        actor_id=g.admin.username,
        action="TEST_ALERTS_EXECUTED",
        target="notification_channels",
        details=f"SMS={sms_res['status']}, EMAIL={email_res['status']}",
    )
    return jsonify({"sms": sms_res, "email": email_res})

