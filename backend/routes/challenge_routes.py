"""Biometric locker login challenge creation & polling APIs."""

import json
import secrets
from datetime import datetime, timezone
from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import select, update
from backend.models import Device, DeviceStatus, LoginChallenge, get_db_session, utc_now_iso, utc_now_ts
from backend.services.location_service import is_valid_coordinates
from backend.services.security_service import (
    get_client_ip,
    get_live_device_snapshot,
    get_setting_int,
    get_setting_str,
    rate_limit,
    record_audit_log,
    reject_biometric_payload,
)

challenge_bp = Blueprint("challenge_routes", __name__, url_prefix="/api/challenges")


def expire_stale_challenges(db, now_ts: int) -> None:
    db.execute(
        update(LoginChallenge)
        .where(LoginChallenge.status == "PENDING", LoginChallenge.expires_ts < now_ts)
        .values(status="EXPIRED", result="EXPIRED", completed_at=utc_now_iso())
    )


@challenge_bp.post("")
@rate_limit(max_requests=25, window_seconds=60, scope="create_challenge")
def create_challenge():
    """Create a short-lived locker scan challenge with optional explicit browser GPS."""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    device_id = str(data.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]).strip()
    db = get_db_session()
    device = db.scalar(select(Device).where(Device.device_id == device_id, Device.is_active == True))
    if not device:
        return jsonify({"error": "Device not registered or inactive."}), 404

    # Optional explicit browser geolocation (only recorded if user granted browser permission)
    lat = data.get("latitude")
    lon = data.get("longitude")
    browser_lat = None
    browser_lon = None
    browser_loc_ts = ""
    if lat is not None and lon is not None:
        try:
            f_lat = float(lat)
            f_lon = float(lon)
            if is_valid_coordinates(f_lat, f_lon):
                browser_lat = f_lat
                browser_lon = f_lon
                browser_loc_ts = utc_now_iso()
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid latitude/longitude format."}), 400

    now_ts = utc_now_ts()
    expire_stale_challenges(db, now_ts)

    ttl = max(15, min(get_setting_int("challenge_ttl_seconds", current_app.config["CHALLENGE_TTL_SECONDS"]), 300))
    expires_ts = now_ts + ttl
    created_iso = utc_now_iso()
    expires_iso = datetime.fromtimestamp(expires_ts, tz=timezone.utc).replace(microsecond=0).isoformat()
    challenge_id = secrets.token_urlsafe(24)
    client_ip = get_client_ip()

    db.add(
        LoginChallenge(
            challenge_id=challenge_id,
            device_id=device_id,
            status="PENDING",
            result="NONE",
            matched_role="NONE",
            lock_authorized=False,
            browser_latitude=browser_lat,
            browser_longitude=browser_lon,
            browser_location_ts=browser_loc_ts,
            client_ip=client_ip,
            created_ts=now_ts,
            expires_ts=expires_ts,
            created_at=created_iso,
            expires_at=expires_iso,
        )
    )
    record_audit_log(
        actor_type="USER",
        actor_id=client_ip,
        action="CHALLENGE_CREATED",
        target=challenge_id,
        details=f"device={device_id}, browser_gps={browser_lat is not None}",
        ip_address=client_ip,
        commit=False,
    )
    db.commit()

    live = get_live_device_snapshot(db, device_id)
    return (
        jsonify(
            {
                "challenge_id": challenge_id,
                "device_id": device_id,
                "status": "PENDING",
                "expires_in_seconds": ttl,
                "expires_at": expires_iso,
                "live_status": live,
            }
        ),
        201,
    )


@challenge_bp.get("/<challenge_id>")
def get_challenge_status(challenge_id: str):
    """Poll challenge outcome & live hardware diagnostics; conceals DURESS from locker UI."""
    if not challenge_id or len(challenge_id) > 128:
        return jsonify({"error": "Invalid challenge_id."}), 400

    db = get_db_session()
    now_ts = utc_now_ts()
    expire_stale_challenges(db, now_ts)
    db.commit()

    ch = db.get(LoginChallenge, challenge_id)
    if not ch:
        return jsonify({"error": "Challenge not found."}), 404

    live = get_live_device_snapshot(db, ch.device_id)

    if ch.status == "PENDING":
        return jsonify(
            {
                "challenge_id": ch.challenge_id,
                "status": "PENDING",
                "access_granted": False,
                "lock_authorized": False,
                "expires_in_seconds": max(0, ch.expires_ts - now_ts),
                "scan_stage": ch.scan_stage or live["scan_stage"],
                "scan_message": ch.scan_message or live["scan_message"],
                "live_status": live,
                "message": "Place your registered finger on the sensor.",
            }
        )

    if ch.status == "AUTHENTICATED" and ch.matched_role == "NORMAL" and ch.lock_authorized:
        return jsonify(
            {
                "challenge_id": ch.challenge_id,
                "status": "AUTHENTICATED",
                "access_granted": True,
                "lock_authorized": True,
                "verification_status": "IDENTIFIED",
                "user_name": ch.matched_user_name or "Authorized User",
                "headline": "ACCESS GRANTED",
                "message": f"Fingerprint recognized. Welcome, {ch.matched_user_name or 'Authorized User'}.",
                "live_status": live,
            }
        )

    if ch.status == "EXPIRED":
        return jsonify(
            {
                "challenge_id": ch.challenge_id,
                "status": "EXPIRED",
                "access_granted": False,
                "lock_authorized": False,
                "verification_status": "EXPIRED",
                "headline": "SCAN TIMED OUT",
                "message": "Scan window expired. Start a new fingerprint scan.",
                "live_status": live,
            }
        )

    # Unregistered / disabled finger explicitly shows "Invalid Fingerprint";
    # DURESS stays calm and neutral with zero duress hints on the public screen.
    if ch.result == "INVALID_FINGERPRINT":
        return jsonify(
            {
                "challenge_id": ch.challenge_id,
                "status": "DENIED",
                "access_granted": False,
                "lock_authorized": False,
                "verification_status": "NOT_REGISTERED",
                "headline": "INVALID FINGERPRINT",
                "message": "Invalid Fingerprint",
                "live_status": live,
            }
        )

    neutral_msg = get_setting_str(
        "neutral_locker_message",
        "Verification incomplete. Please try again or contact support.",
    )
    return jsonify(
        {
            "challenge_id": ch.challenge_id,
            "status": "DENIED",
            "access_granted": False,
            "lock_authorized": False,
            "verification_status": "DENIED",
            "headline": "DUOGUARD",
            "message": neutral_msg,
            "live_status": live,
        }
    )


@challenge_bp.post("/usb-telemetry")
@rate_limit(max_requests=40, window_seconds=60, scope="usb_telemetry")
def sync_usb_telemetry():
    """Update live hardware & AS608 telemetry when browser connects over USB Web Serial."""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400
    forbidden = reject_biometric_payload(data)
    if forbidden:
        return jsonify({"error": forbidden}), 400

    device_id = str(data.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]).strip()
    db = get_db_session()
    device = db.scalar(select(Device).where(Device.device_id == device_id, Device.is_active == True))
    if not device:
        return jsonify({"error": "Device not registered or inactive."}), 404

    now_ts = utc_now_ts()
    now_iso = utc_now_iso()
    stat = db.scalar(select(DeviceStatus).where(DeviceStatus.device_id == device_id))
    if not stat:
        stat = DeviceStatus(device_id=device_id)
        db.add(stat)

    sensor_ok = bool(data.get("sensor_connected", False))
    stat.nodemcu_status = "ONLINE"
    stat.wifi_status = "USB_SERIAL"
    stat.wifi_ssid = "Web Serial 115200"
    stat.oled_status = "OK"
    stat.sensor_status = "CONNECTED" if sensor_ok else "DISCONNECTED"
    stat.sensor_detail = str(
        data.get("sensor_detail") or ("AS608 ready via USB Web Serial (115200 baud)" if sensor_ok else "AS608 disconnected")
    )[:160]
    stat.firmware_version = "duoguard-usb-serial"
    stat.ip_address = get_client_ip()[:64]
    stat.last_heartbeat_ts = now_ts
    stat.last_heartbeat_at = now_iso
    stat.last_communication_at = now_iso

    cap = data.get("sensor_capacity")
    if isinstance(cap, int) and 1 <= cap <= 2000:
        stat.sensor_capacity = cap
        device.sensor_capacity = cap

    if isinstance(data.get("occupied_slots"), list):
        clean_slots = sorted({int(x) for x in data["occupied_slots"] if isinstance(x, int) and 1 <= x <= 2000})
        stat.occupied_slots_json = json.dumps(clean_slots)

    db.commit()
    return jsonify({"ok": True, "live_status": get_live_device_snapshot(db, device_id)})


@challenge_bp.post("/usb-scan")
@rate_limit(max_requests=30, window_seconds=60, scope="usb_scan")
def submit_usb_scan_event():
    """Classify a genuine AS608 USB Web Serial scan, trigger silent duress alerts & log DB history."""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400
    forbidden = reject_biometric_payload(data)
    if forbidden:
        return jsonify({"error": forbidden}), 400

    device_id = str(data.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]).strip()
    challenge_id = str(data.get("challenge_id") or "AUTO").strip()[:128]
    event_uuid = str(data.get("event_uuid") or secrets.token_hex(12)).strip()[:64]
    raw_finger_id = data.get("finger_id")
    raw_confidence = data.get("confidence", 0)

    if isinstance(raw_finger_id, bool) or not isinstance(raw_finger_id, int):
        return jsonify({"error": "finger_id must be an integer (-1 or 1..2000)."}), 400
    if raw_finger_id != -1 and not (1 <= raw_finger_id <= 2000):
        return jsonify({"error": "finger_id out of valid range."}), 400
    if isinstance(raw_confidence, bool) or not isinstance(raw_confidence, int) or not (0 <= raw_confidence <= 1000):
        raw_confidence = 0

    browser_lat = None
    browser_lon = None
    lat = data.get("latitude")
    lon = data.get("longitude")
    if lat is not None and lon is not None:
        try:
            f_lat = float(lat)
            f_lon = float(lon)
            if is_valid_coordinates(f_lat, f_lon):
                browser_lat = f_lat
                browser_lon = f_lon
        except (TypeError, ValueError):
            pass

    db = get_db_session()
    device = db.scalar(select(Device).where(Device.device_id == device_id, Device.is_active == True))
    if not device:
        return jsonify({"error": "Device not registered or inactive."}), 404

    from backend.routes.device_routes import process_fingerprint_scan_event

    outcome, err = process_fingerprint_scan_event(
        db,
        device,
        challenge_id=challenge_id,
        raw_finger_id=raw_finger_id,
        raw_confidence=raw_confidence,
        event_uuid=event_uuid,
        client_ip=get_client_ip(),
        browser_lat=browser_lat,
        browser_lon=browser_lon,
    )
    if err:
        return jsonify(err[0]), err[1]

    # Public-safe response: NEVER reveal SECRET/DURESS classification on public locker UI
    if outcome["lock_authorized"]:
        return jsonify(
            {
                "ok": True,
                "access_granted": True,
                "lock_authorized": True,
                "verification_status": "IDENTIFIED",
                "user_name": outcome["matched_user_name"],
                "headline": "ACCESS GRANTED",
                "message": f"Fingerprint recognized. Welcome, {outcome['matched_user_name']}.",
            }
        )

    if outcome["result"] == "INVALID_FINGERPRINT":
        return jsonify(
            {
                "ok": True,
                "access_granted": False,
                "lock_authorized": False,
                "verification_status": "NOT_REGISTERED",
                "headline": "INVALID FINGERPRINT",
                "message": "Invalid Fingerprint",
            }
        )

    neutral_msg = get_setting_str(
        "neutral_locker_message",
        "Verification incomplete. Please try again or contact support.",
    )
    return jsonify(
        {
            "ok": True,
            "access_granted": False,
            "lock_authorized": False,
            "verification_status": "DENIED",
            "headline": "DUOGUARD",
            "message": neutral_msg,
        }
    )

