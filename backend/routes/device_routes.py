"""HMAC-authenticated ESP8266 hardware communication APIs."""

import json
import secrets
from datetime import datetime, timezone
from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import desc, select, update
from backend.models import (
    AuthenticationEvent,
    DeviceStatus,
    DuressIncident,
    EnrollmentJob,
    Fingerprint,
    LoginChallenge,
    User,
    get_db_session,
    utc_now_iso,
    utc_now_ts,
)
from backend.routes.challenge_routes import expire_stale_challenges
from backend.services.location_service import resolve_incident_location
from backend.services.notification_service import dispatch_duress_notifications
from backend.services.security_service import (
    get_client_ip,
    get_setting_int,
    rate_limit,
    record_audit_log,
    reject_biometric_payload,
    require_device_auth,
)

device_bp = Blueprint("device_routes", __name__, url_prefix="/api/device")


@device_bp.get("/pending-work")
@require_device_auth
def get_pending_work():
    """Return active remote enrollment job (priority) or pending biometric login challenge."""
    db = get_db_session()
    now_ts = utc_now_ts()
    device_id = g.device.device_id

    # Expire old enrollment jobs & challenges
    db.execute(
        update(EnrollmentJob)
        .where(EnrollmentJob.status == "PENDING", EnrollmentJob.expires_ts < now_ts)
        .values(status="FAILED", error_message="Enrollment timed out", completed_at=utc_now_iso())
    )
    expire_stale_challenges(db, now_ts)
    db.commit()

    job = db.scalar(
        select(EnrollmentJob)
        .where(
            EnrollmentJob.device_id == device_id,
            EnrollmentJob.status == "PENDING",
            EnrollmentJob.expires_ts >= now_ts,
        )
        .order_by(EnrollmentJob.created_ts.asc())
    )
    if job:
        job.status = "IN_PROGRESS"
        db.commit()
        return jsonify(
            {
                "work_type": "ENROLL",
                "job_id": job.job_id,
                "finger_id": job.finger_id,
                "classification": job.classification,
            }
        )

    ch = db.scalar(
        select(LoginChallenge)
        .where(
            LoginChallenge.device_id == device_id,
            LoginChallenge.status == "PENDING",
            LoginChallenge.expires_ts >= now_ts,
        )
        .order_by(LoginChallenge.created_ts.desc())
    )
    if ch:
        return jsonify(
            {
                "work_type": "SCAN",
                "challenge_id": ch.challenge_id,
                "expires_in_seconds": max(0, ch.expires_ts - now_ts),
            }
        )

    return jsonify({"work_type": "IDLE"})


@device_bp.post("/heartbeat")
@require_device_auth
def device_heartbeat():
    """Update live hardware telemetry, sensor capacity, and occupied slot numbers (never templates)."""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    forbidden = reject_biometric_payload(data)
    if forbidden:
        return jsonify({"error": forbidden}), 400

    db = get_db_session()
    now_ts = utc_now_ts()
    now_iso = utc_now_iso()
    client_ip = get_client_ip()
    device_id = g.device.device_id

    stat = db.scalar(select(DeviceStatus).where(DeviceStatus.device_id == device_id))
    if not stat:
        stat = DeviceStatus(device_id=device_id)
        db.add(stat)

    stat.nodemcu_status = "ONLINE"
    stat.sensor_status = str(data.get("sensor_status", stat.sensor_status))[:32]
    stat.oled_status = str(data.get("oled_status", stat.oled_status))[:32]
    stat.lock_mechanism_status = str(
        data.get("lock_mechanism_status", stat.lock_mechanism_status)
    )[:40]
    stat.firmware_version = str(data.get("firmware_version", stat.firmware_version))[:64]
    stat.ip_address = str(data.get("local_ip") or client_ip)[:64]
    stat.wifi_status = str(data.get("wifi_status", "CONNECTED"))[:24].upper()
    stat.wifi_ssid = str(data.get("wifi_ssid", stat.wifi_ssid))[:64]
    if isinstance(data.get("wifi_rssi"), int):
        stat.wifi_rssi = data["wifi_rssi"]
    if data.get("sensor_detail") is not None:
        stat.sensor_detail = str(data.get("sensor_detail"))[:160]
    if data.get("scan_stage") is not None:
        stat.scan_stage = str(data.get("scan_stage"))[:32].upper()
    if data.get("scan_message") is not None:
        stat.scan_message = str(data.get("scan_message"))[:160]
    if data.get("locker_status") is not None:
        stat.locker_status = str(data.get("locker_status"))[:24].upper()
    stat.last_heartbeat_ts = now_ts
    stat.last_heartbeat_at = now_iso
    stat.last_communication_at = now_iso

    if isinstance(data.get("sensor_capacity"), int) and 1 <= data["sensor_capacity"] <= 2000:
        stat.sensor_capacity = data["sensor_capacity"]
        g.device.sensor_capacity = data["sensor_capacity"]

    if isinstance(data.get("occupied_slots"), list):
        clean_slots = sorted(
            {int(x) for x in data["occupied_slots"] if isinstance(x, int) and 1 <= x <= 2000}
        )
        stat.occupied_slots_json = json.dumps(clean_slots)

    db.commit()
    return jsonify({"ok": True, "device_id": device_id, "server_time": now_iso})


@device_bp.post("/scan-status")
@require_device_auth
def report_scan_status():
    """Update real-time sensor & finger-detection state for active challenge or enrollment job."""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400
    forbidden = reject_biometric_payload(data)
    if forbidden:
        return jsonify({"error": forbidden}), 400

    db = get_db_session()
    now_ts = utc_now_ts()
    now_iso = utc_now_iso()
    device_id = g.device.device_id

    stat = db.scalar(select(DeviceStatus).where(DeviceStatus.device_id == device_id))
    if not stat:
        stat = DeviceStatus(device_id=device_id)
        db.add(stat)

    stat.nodemcu_status = "ONLINE"
    stat.wifi_status = str(data.get("wifi_status", stat.wifi_status or "CONNECTED"))[:24].upper()
    stat.last_heartbeat_ts = now_ts
    stat.last_heartbeat_at = now_iso
    stat.last_communication_at = now_iso
    if data.get("sensor_status"):
        stat.sensor_status = str(data["sensor_status"])[:32].upper()
    if data.get("sensor_detail") is not None:
        stat.sensor_detail = str(data["sensor_detail"])[:160]
    if data.get("scan_stage"):
        stat.scan_stage = str(data["scan_stage"])[:32].upper()
    if data.get("scan_message") is not None:
        stat.scan_message = str(data["scan_message"])[:160]

    ch_id = str(data.get("challenge_id", "")).strip()
    if ch_id:
        ch = db.get(LoginChallenge, ch_id)
        if ch and ch.device_id == device_id and ch.status == "PENDING":
            if data.get("scan_stage"):
                ch.scan_stage = str(data["scan_stage"])[:32].upper()
            if data.get("scan_message") is not None:
                ch.scan_message = str(data["scan_message"])[:160]

    job_id = str(data.get("job_id", "")).strip()
    if job_id:
        job = db.get(EnrollmentJob, job_id)
        if job and job.device_id == device_id and job.status in {"PENDING", "IN_PROGRESS"}:
            job.status = "IN_PROGRESS"
            if data.get("scan_stage"):
                job.progress_step = str(data["scan_stage"])[:32].upper()
            if data.get("scan_message") is not None:
                job.progress_message = str(data["scan_message"])[:160]

    db.commit()
    return jsonify({"ok": True})


@device_bp.post("/enrollment-result")
@require_device_auth
def report_enrollment_result():
    """Record result of an AS608 two-scan enrollment executed on ESP8266."""
    data = request.get_json(silent=True) or {}
    forbidden = reject_biometric_payload(data)
    if forbidden:
        return jsonify({"error": forbidden}), 400

    job_id = str(data.get("job_id", "")).strip()
    status = str(data.get("status", "")).strip().upper()
    if not job_id or status not in {"COMPLETED", "FAILED"}:
        return jsonify({"error": "Valid job_id and status (COMPLETED/FAILED) required."}), 400

    db = get_db_session()
    job = db.get(EnrollmentJob, job_id)
    if not job or job.device_id != g.device.device_id:
        return jsonify({"error": "Enrollment job not found for this device."}), 404

    now_iso = utc_now_iso()
    job.status = status
    job.completed_at = now_iso
    job.error_message = str(data.get("error_message", ""))[:300]
    job.progress_step = "COMPLETED" if status == "COMPLETED" else "FAILED"
    job.progress_message = (
        f"Slot #{job.finger_id} stored and verified on sensor."
        if status == "COMPLETED"
        else (job.error_message or "Enrollment failed")
    )[:160]

    # Update device occupied slots snapshot if sent
    stat = db.scalar(select(DeviceStatus).where(DeviceStatus.device_id == g.device.device_id))
    if stat and isinstance(data.get("occupied_slots"), list):
        clean_slots = sorted(
            {int(x) for x in data["occupied_slots"] if isinstance(x, int) and 1 <= x <= 2000}
        )
        stat.occupied_slots_json = json.dumps(clean_slots)
        stat.last_communication_at = now_iso

    fp_record = None
    if status == "COMPLETED":
        fp_record = Fingerprint(
            device_id=job.device_id,
            user_id=job.user_id,
            internal_identifier=job.internal_identifier,
            finger_id=job.finger_id,
            classification=job.classification,
            status="ACTIVE",
            enrolled_at=now_iso,
            updated_at=now_iso,
        )
        db.add(fp_record)
        record_audit_log(
            actor_type="DEVICE",
            actor_id=g.device.device_id,
            action=f"{job.classification}_FINGERPRINT_ENROLLED",
            target=f"slot#{job.finger_id}",
            details=f"job_id={job.job_id}, user_id={job.user_id}",
            commit=False,
        )
    else:
        record_audit_log(
            actor_type="DEVICE",
            actor_id=g.device.device_id,
            action="ENROLLMENT_FAILED",
            target=f"slot#{job.finger_id}",
            details=job.error_message,
            commit=False,
        )

    db.commit()
    return jsonify({"ok": True, "job_id": job.job_id, "status": job.status})


def process_fingerprint_scan_event(
    db,
    device,
    *,
    challenge_id: str,
    raw_finger_id: int,
    raw_confidence: int,
    event_uuid: str,
    client_ip: str,
    browser_lat: float | None = None,
    browser_lon: float | None = None,
):
    """Shared scan classification, locker decision, incident creation, and alert dispatch."""
    device_id = device.device_id
    now_ts = utc_now_ts()
    now_iso = utc_now_iso()

    if db.scalar(select(AuthenticationEvent).where(AuthenticationEvent.event_uuid == event_uuid)):
        return None, ({"error": "Duplicate event_uuid rejected."}, 409)

    if challenge_id == "AUTO":
        auto_ch_id = f"AUTO-{event_uuid[:24]}"
        challenge = LoginChallenge(
            challenge_id=auto_ch_id,
            device_id=device_id,
            status="PENDING",
            result="NONE",
            matched_role="NONE",
            lock_authorized=False,
            browser_latitude=browser_lat,
            browser_longitude=browser_lon,
            browser_location_ts=now_iso if (browser_lat is not None and browser_lon is not None) else "",
            client_ip=client_ip,
            created_ts=now_ts,
            expires_ts=now_ts + 60,
            created_at=now_iso,
            expires_at=now_iso,
        )
        db.add(challenge)
        db.flush()
        challenge_id = auto_ch_id
    else:
        challenge = db.get(LoginChallenge, challenge_id)
        if not challenge or challenge.device_id != device_id:
            return None, ({"error": "Challenge not found for this device."}, 404)
        if challenge.status != "PENDING":
            return None, ({"error": f"Challenge is already {challenge.status}."}, 409)
        if now_ts > challenge.expires_ts:
            challenge.status = "EXPIRED"
            challenge.result = "EXPIRED"
            challenge.completed_at = now_iso
            db.commit()
            return None, ({"error": "Challenge expired."}, 410)
        if browser_lat is not None and browser_lon is not None and challenge.browser_latitude is None:
            challenge.browser_latitude = browser_lat
            challenge.browser_longitude = browser_lon
            challenge.browser_location_ts = now_iso

    fp = None
    if raw_finger_id >= 1:
        fp = db.scalar(
            select(Fingerprint).where(
                Fingerprint.device_id == device_id,
                Fingerprint.finger_id == raw_finger_id,
                Fingerprint.status != "REMOVED",
            )
        )

    matched_user_name = ""
    user_id = fp.user_id if fp else None
    if user_id:
        u = db.get(User, user_id)
        if u:
            matched_user_name = u.full_name

    if fp and fp.status == "DISABLED":
        auth_type = "UNKNOWN"
        result = "DISABLED_FINGERPRINT"
        ch_status = "DENIED"
        lock_authorized = False
        lock_command = "KEEP_LOCKED"
        oled_message = "Access Denied"
    elif fp and fp.classification == "NORMAL" and fp.status == "ACTIVE":
        auth_type = "NORMAL"
        result = "ACCESS_GRANTED"
        ch_status = "AUTHENTICATED"
        lock_authorized = True
        lock_command = "UNLOCK"
        oled_message = "ACCESS GRANTED"
    elif fp and fp.classification == "DURESS" and fp.status == "ACTIVE":
        auth_type = "DURESS"
        result = "DENIED_SILENT_DURESS"
        ch_status = "DENIED"
        lock_authorized = False
        lock_command = "KEEP_LOCKED"
        oled_message = "Scan Complete"
    else:
        auth_type = "UNKNOWN"
        result = "INVALID_FINGERPRINT"
        ch_status = "DENIED"
        lock_authorized = False
        lock_command = "KEEP_LOCKED"
        oled_message = "Access Denied"

    stat = db.scalar(select(DeviceStatus).where(DeviceStatus.device_id == device_id))
    if stat:
        stat.nodemcu_status = "ONLINE"
        stat.last_heartbeat_ts = now_ts
        stat.last_heartbeat_at = now_iso
        stat.last_communication_at = now_iso
        stat.ip_address = client_ip
        stat.last_scan_at = now_iso
        stat.last_scan_result = result
        stat.scan_stage = "IDENTIFIED" if lock_authorized else ("NOT_REGISTERED" if result == "INVALID_FINGERPRINT" else "COMPLETED")
        stat.scan_message = "Access Granted" if lock_authorized else ("Invalid Fingerprint" if result == "INVALID_FINGERPRINT" else "Verification Complete")
        stat.locker_status = "UNLOCKED" if lock_authorized else "LOCKED"

    challenge.status = ch_status
    challenge.result = result
    challenge.matched_role = auth_type
    challenge.matched_user_name = matched_user_name
    challenge.lock_authorized = lock_authorized
    challenge.scan_stage = "IDENTIFIED" if lock_authorized else ("NOT_REGISTERED" if result == "INVALID_FINGERPRINT" else "DENIED")
    challenge.scan_message = "Access Granted" if lock_authorized else ("Invalid Fingerprint" if result == "INVALID_FINGERPRINT" else "Verification incomplete")
    challenge.completed_at = now_iso

    event = AuthenticationEvent(
        event_uuid=event_uuid,
        challenge_id=challenge_id,
        device_id=device_id,
        user_id=user_id,
        finger_id=raw_finger_id,
        auth_type=auth_type,
        result=result,
        confidence=raw_confidence,
        lock_authorized=lock_authorized,
        client_ip=client_ip,
        created_at=now_iso,
    )
    db.add(event)
    db.flush()

    alert_payload = None
    if auth_type == "DURESS":
        cooldown_sec = get_setting_int(
            "duress_cooldown_seconds", current_app.config["DURESS_COOLDOWN_SECONDS"]
        )
        recent_inc = db.scalar(
            select(DuressIncident)
            .where(DuressIncident.device_id == device_id, DuressIncident.finger_id == raw_finger_id)
            .order_by(desc(DuressIncident.id))
        )
        in_cooldown = False
        if recent_inc:
            try:
                prev_ts = int(datetime.fromisoformat(recent_inc.created_at).timestamp())
                in_cooldown = (now_ts - prev_ts) < cooldown_sec
            except Exception:
                in_cooldown = False

        if not in_cooldown:
            loc = resolve_incident_location(device, challenge)
            dt = datetime.now(timezone.utc)
            inc_code = f"INC-{dt.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2).upper()}"
            inc = DuressIncident(
                incident_code=inc_code,
                event_id=event.id,
                device_id=device_id,
                finger_id=raw_finger_id,
                user_id=user_id,
                latitude=loc["latitude"],
                longitude=loc["longitude"],
                location_source=loc["location_source"],
                location_timestamp=loc["location_timestamp"],
                maps_url=loc["maps_url"],
                review_status="NEW",
                created_at=now_iso,
            )
            db.add(inc)
            db.flush()
            record_audit_log(
                actor_type="DEVICE",
                actor_id=device_id,
                action="DURESS_INCIDENT_CREATED",
                target=inc_code,
                details=f"finger_id={raw_finger_id}, loc_source={loc['location_source']}",
                ip_address=client_ip,
                commit=False,
            )
            alert_payload = {
                "incident_id": inc.id,
                "incident_code": inc.incident_code,
                "device_id": device_id,
                "device_name": device.device_name,
                "date_str": dt.strftime("%Y-%m-%d"),
                "time_str": dt.strftime("%H:%M:%S UTC"),
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "location_source": loc["location_source"],
                "maps_url": loc["maps_url"],
                "client_ip": client_ip,
            }
        else:
            record_audit_log(
                actor_type="DEVICE",
                actor_id=device_id,
                action="DURESS_COOLDOWN_SUPPRESSED",
                target=f"slot#{raw_finger_id}",
                details="Duplicate rapid scan inside cooldown; alert suppressed",
                ip_address=client_ip,
                commit=False,
            )
    else:
        record_audit_log(
            actor_type="DEVICE",
            actor_id=device_id,
            action=f"AUTH_{auth_type}_{result}",
            target=challenge_id,
            details=f"finger_id={raw_finger_id}, lock_authorized={lock_authorized}",
            ip_address=client_ip,
            commit=False,
        )

    db.commit()

    if alert_payload:
        dispatch_duress_notifications(current_app._get_current_object(), alert_payload)

    return {
        "challenge_id": challenge_id,
        "auth_type": auth_type,
        "result": result,
        "matched_user_name": matched_user_name or "Authorized User",
        "lock_authorized": lock_authorized,
        "lock_command": lock_command,
        "oled_message": oled_message,
    }, None


@device_bp.post("/fingerprint-event")
@rate_limit(max_requests=30, window_seconds=60, scope="device_fingerprint_event")
@require_device_auth
def ingest_fingerprint_event():
    """Authorize normal locker opening OR trigger silent duress incident & alerts."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    forbidden = reject_biometric_payload(data)
    if forbidden:
        record_audit_log(
            actor_type="DEVICE",
            actor_id=g.device.device_id,
            action="FORBIDDEN_BIOMETRIC_PAYLOAD_REJECTED",
            target="/api/device/fingerprint-event",
            details=forbidden,
        )
        return jsonify({"error": forbidden}), 400

    challenge_id = str(data.get("challenge_id", "")).strip()
    event_uuid = str(data.get("event_uuid", "")).strip()
    raw_finger_id = data.get("finger_id")
    raw_confidence = data.get("confidence", 0)

    if not challenge_id or len(challenge_id) > 128:
        return jsonify({"error": "Valid challenge_id required."}), 400
    if not event_uuid or len(event_uuid) < 8 or len(event_uuid) > 64:
        return jsonify({"error": "Valid event_uuid (8-64 chars) required."}), 400
    if isinstance(raw_finger_id, bool) or not isinstance(raw_finger_id, int):
        return jsonify({"error": "finger_id must be an integer (-1 or 1..2000)."}), 400
    if raw_finger_id != -1 and not (1 <= raw_finger_id <= 2000):
        return jsonify({"error": "finger_id out of valid range."}), 400
    if isinstance(raw_confidence, bool) or not isinstance(raw_confidence, int) or not (0 <= raw_confidence <= 1000):
        return jsonify({"error": "confidence must be integer 0..1000."}), 400

    outcome, err = process_fingerprint_scan_event(
        get_db_session(),
        g.device,
        challenge_id=challenge_id,
        raw_finger_id=raw_finger_id,
        raw_confidence=raw_confidence,
        event_uuid=event_uuid,
        client_ip=get_client_ip(),
    )
    if err:
        return jsonify(err[0]), err[1]

    return jsonify(
        {
            "ok": True,
            "ack": "EVENT_RECORDED",
            "lock_command": outcome["lock_command"],
            "oled_message": outcome["oled_message"],
        }
    )

