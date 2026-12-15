"""Security services: RBAC tokens/sessions, HMAC device auth, anti-replay, rate limit, audit logs."""

import hashlib
import hmac
import time
from collections import defaultdict, deque
from functools import wraps
from flask import current_app, g, jsonify, request, session
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import delete, desc, select, text
from backend.models import (
    Administrator,
    AuditLog,
    AuthenticationEvent,
    Device,
    DeviceStatus,
    SystemSetting,
    UsedNonce,
    User,
    get_db_session,
    utc_now_iso,
    utc_now_ts,
)

FORBIDDEN_BIOMETRIC_KEYS = {
    "raw_image",
    "fingerprint_image",
    "image",
    "template",
    "templates",
    "template_data",
    "raw_template",
}


class SlidingWindowRateLimiter:
    """In-memory sliding-window rate limiter per client IP and endpoint scope."""

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def allow(self, scope: str, key: str, max_requests: int, window_seconds: int) -> bool:
        now = time.monotonic()
        bucket = self._hits[(scope, key)]
        cutoff = now - window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= max_requests:
            return False
        bucket.append(now)
        return True

    def reset(self) -> None:
        self._hits.clear()


rate_limiter = SlidingWindowRateLimiter()


def get_client_ip() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return forwarded or (request.remote_addr or "unknown")


def rate_limit(max_requests: int, window_seconds: int, scope: str):
    """Enforce sliding-window rate limit per IP."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if current_app.config.get("TESTING_DISABLE_RATE_LIMIT"):
                return fn(*args, **kwargs)
            ip = get_client_ip()
            if not rate_limiter.allow(scope, ip, max_requests, window_seconds):
                record_audit_log(
                    actor_type="SYSTEM",
                    actor_id=ip,
                    action="RATE_LIMIT_EXCEEDED",
                    target=scope,
                    details=f"Exceeded {max_requests} req/{window_seconds}s",
                    ip_address=ip,
                )
                return jsonify({"error": "Too many requests. Please slow down."}), 429
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def record_audit_log(
    actor_type: str,
    actor_id: str,
    action: str,
    target: str = "",
    details: str = "",
    ip_address: str | None = None,
    commit: bool = True,
) -> None:
    """Persist an immutable security audit entry."""
    db = get_db_session()
    db.add(
        AuditLog(
            actor_type=actor_type,
            actor_id=actor_id,
            action=action,
            target=target,
            details=details,
            ip_address=ip_address if ip_address is not None else get_client_ip(),
            created_at=utc_now_iso(),
        )
    )
    if commit:
        db.commit()


def reject_biometric_payload(payload: dict) -> str | None:
    """Reject any request attempting to transmit raw fingerprint images or templates."""
    for key in payload.keys():
        if str(key).strip().lower() in FORBIDDEN_BIOMETRIC_KEYS:
            return f"Field '{key}' is forbidden: raw fingerprint templates/images cannot be sent to the server."
    return None


def _serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="duoguard-admin-v2")


def issue_admin_token(admin: Administrator) -> str:
    """Issue a signed time-limited Bearer token carrying admin ID and role."""
    return _serializer().dumps(
        {"admin_id": admin.id, "username": admin.username, "role": admin.role}
    )


def verify_admin_token(token: str) -> dict | None:
    """Validate signed Bearer token and return payload or None."""
    try:
        data = _serializer().loads(
            token, max_age=current_app.config.get("TOKEN_TTL_SECONDS", 28800)
        )
        return data if isinstance(data, dict) else None
    except (BadSignature, SignatureExpired):
        return None


def get_current_admin() -> Administrator | None:
    """Resolve authenticated administrator from Bearer header or Flask session cookie."""
    auth_header = request.headers.get("Authorization", "").strip()
    admin_id = None
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        payload = verify_admin_token(token)
        if payload:
            admin_id = payload.get("admin_id")
    if admin_id is None:
        admin_id = session.get("admin_id")
    if not admin_id:
        return None

    db = get_db_session()
    admin = db.get(Administrator, admin_id)
    if not admin or not admin.is_active:
        return None
    return admin


def require_roles(*allowed_roles: str):
    """Enforce authenticated administrator session/token when REQUIRE_ADMIN_LOGIN is enabled."""

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            admin = get_current_admin()
            if not admin:
                if current_app.config.get("REQUIRE_ADMIN_LOGIN", False):
                    return jsonify({"error": "Administrator authentication required."}), 401
                db = get_db_session()
                admin = db.scalar(
                    select(Administrator).where(
                        Administrator.role == "SUPER_ADMIN",
                        Administrator.is_active == True,
                    )
                ) or db.scalar(select(Administrator).where(Administrator.is_active == True))
                if not admin:
                    return jsonify({"error": "No active administrator profile configured."}), 401
                g.admin = admin
                return fn(*args, **kwargs)
            if allowed_roles and admin.role not in allowed_roles:
                record_audit_log(
                    actor_type="ADMIN",
                    actor_id=admin.username,
                    action="RBAC_ACCESS_DENIED",
                    target=request.path,
                    details=f"role={admin.role}, required={','.join(allowed_roles)}",
                )
                return jsonify({"error": "Insufficient role permissions for this area."}), 403
            g.admin = admin
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def compute_device_signature(
    device_secret: str,
    method: str,
    path: str,
    timestamp: str,
    nonce: str,
    raw_body: str,
) -> str:
    """Compute canonical HMAC-SHA256 hex digest for IoT device requests."""
    canonical = f"{method.upper()}\n{path}\n{timestamp}\n{nonce}\n{raw_body}"
    return hmac.new(
        device_secret.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def require_device_auth(fn):
    """Authenticate IoT hardware requests with HMAC-SHA256 + timestamp + single-use nonce."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        device_id = request.headers.get("X-Device-ID", "").strip()
        ts_header = request.headers.get("X-Device-Timestamp", "").strip()
        nonce = request.headers.get("X-Device-Nonce", "").strip()
        signature = request.headers.get("X-Device-Signature", "").strip().lower()

        if not device_id or not ts_header or not nonce or not signature:
            record_audit_log(
                actor_type="DEVICE",
                actor_id=device_id or "missing",
                action="DEVICE_AUTH_REJECTED",
                target=request.path,
                details="Missing authentication headers",
            )
            return jsonify({"error": "Missing device authentication headers."}), 401

        if len(nonce) < 8 or len(nonce) > 128:
            return jsonify({"error": "Invalid device nonce format."}), 401

        try:
            req_ts = int(ts_header)
        except ValueError:
            return jsonify({"error": "Invalid device timestamp."}), 401

        now_ts = utc_now_ts()
        replay_window = current_app.config["REPLAY_WINDOW_SECONDS"]
        if abs(now_ts - req_ts) > replay_window:
            record_audit_log(
                actor_type="DEVICE",
                actor_id=device_id,
                action="DEVICE_AUTH_REJECTED",
                target=request.path,
                details="Timestamp outside replay window",
            )
            return jsonify({"error": "Request timestamp expired."}), 401

        db = get_db_session()
        device = db.scalar(
            select(Device).where(Device.device_id == device_id, Device.is_active == True)
        )
        if not device:
            record_audit_log(
                actor_type="DEVICE",
                actor_id=device_id,
                action="DEVICE_AUTH_REJECTED",
                target=request.path,
                details="Unknown or inactive device_id",
            )
            return jsonify({"error": "Unauthorized device."}), 401

        raw_body = request.get_data(as_text=True) or ""
        expected_sig = compute_device_signature(
            device.device_secret, request.method, request.path, ts_header, nonce, raw_body
        )
        if not hmac.compare_digest(expected_sig, signature):
            record_audit_log(
                actor_type="DEVICE",
                actor_id=device_id,
                action="DEVICE_AUTH_REJECTED",
                target=request.path,
                details="Invalid HMAC signature",
            )
            return jsonify({"error": "Invalid device signature."}), 401

        # Clean expired nonces & enforce single-use nonce replay guard
        db.execute(delete(UsedNonce).where(UsedNonce.expires_ts < now_ts))
        nonce_key = f"{device_id}:{nonce}"
        if db.get(UsedNonce, nonce_key):
            record_audit_log(
                actor_type="DEVICE",
                actor_id=device_id,
                action="REPLAY_ATTACK_BLOCKED",
                target=request.path,
                details=f"Reused nonce rejected: {nonce[:24]}",
            )
            return jsonify({"error": "Replay attack detected: nonce already used."}), 401

        db.add(UsedNonce(nonce_key=nonce_key, expires_ts=now_ts + replay_window))
        db.commit()

        g.device = device
        return fn(*args, **kwargs)

    return wrapper


def get_setting_str(key: str, fallback: str) -> str:
    db = get_db_session()
    row = db.get(SystemSetting, key)
    return row.value if row else fallback


def get_setting_int(key: str, fallback: int) -> int:
    raw = get_setting_str(key, str(fallback))
    try:
        return int(raw)
    except (TypeError, ValueError):
        return fallback


def check_database_connected(db) -> bool:
    """Verify live SQL database connectivity via a lightweight probe."""
    try:
        db.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def get_live_device_snapshot(db, device_id: str | None = None) -> dict:
    """Return real-time ESP8266, Wi-Fi, AS608 sensor, locker, and database status."""
    target_id = device_id or current_app.config["DEFAULT_DEVICE_ID"]
    now_ts = utc_now_ts()
    online_win = get_setting_int(
        "device_online_window_seconds", current_app.config["DEVICE_ONLINE_WINDOW_SECONDS"]
    )
    dev = db.scalar(select(Device).where(Device.device_id == target_id))
    stat = db.scalar(select(DeviceStatus).where(DeviceStatus.device_id == target_id))
    db_ok = check_database_connected(db)

    is_online = bool(stat and stat.last_heartbeat_ts and (now_ts - stat.last_heartbeat_ts) <= online_win)
    raw_sensor = (stat.sensor_status if stat else "unknown").strip().upper()
    if not is_online:
        esp_status = "OFFLINE"
        wifi_status = "DISCONNECTED"
        sensor_status = "DISCONNECTED"
        sensor_detail = (
            "ESP8266 offline — no recent heartbeat received. "
            "Check NodeMCU power, Wi-Fi (DuoGuard-Setup), and Flask server IP/firewall."
        )
        scan_stage = "OFFLINE"
        scan_message = "ESP8266 hardware is offline."
    else:
        esp_status = "ONLINE"
        wifi_status = (stat.wifi_status or "CONNECTED").strip().upper()
        if raw_sensor in ("OK", "CONNECTED", "READY"):
            sensor_status = "CONNECTED"
            sensor_detail = stat.sensor_detail or "AS608 optical fingerprint sensor ready"
        elif raw_sensor in ("COMM_ERROR", "UART_ERROR"):
            sensor_status = "COMM_ERROR"
            sensor_detail = stat.sensor_detail or "AS608 UART communication/packet error (check D6/D5 wiring & 57600 baud)"
        else:
            sensor_status = "DISCONNECTED"
            sensor_detail = stat.sensor_detail or "AS608 fingerprint sensor disconnected (check 3.3V, GND, D6/D5 wires)"
        scan_stage = (stat.scan_stage or "IDLE").strip().upper()
        scan_message = stat.scan_message or ""

    latest_public_event = None
    last_ev = db.scalar(
        select(AuthenticationEvent)
        .where(AuthenticationEvent.device_id == target_id)
        .order_by(desc(AuthenticationEvent.id))
    )
    if last_ev:
        matched_name = "Authorized User"
        if last_ev.user_id and last_ev.lock_authorized:
            u = db.get(User, last_ev.user_id)
            if u:
                matched_name = u.full_name
        if last_ev.lock_authorized and last_ev.auth_type == "NORMAL":
            pub_headline = "ACCESS GRANTED"
            pub_msg = f"Fingerprint recognized. Welcome, {matched_name}."
            pub_verify = "IDENTIFIED"
        elif last_ev.result == "INVALID_FINGERPRINT":
            pub_headline = "INVALID FINGERPRINT"
            pub_msg = "Invalid Fingerprint"
            pub_verify = "NOT_REGISTERED"
        else:
            pub_headline = "DUOGUARD"
            pub_msg = get_setting_str(
                "neutral_locker_message",
                "Verification incomplete. Please try again or contact support.",
            )
            pub_verify = "DENIED"

        latest_public_event = {
            "id": last_ev.id,
            "challenge_id": last_ev.challenge_id,
            "verification_status": pub_verify,
            "lock_authorized": last_ev.lock_authorized,
            "headline": pub_headline,
            "message": pub_msg,
            "user_name": matched_name if last_ev.lock_authorized else "",
            "created_at": last_ev.created_at,
        }

    return {
        "device_id": target_id,
        "device_name": dev.device_name if dev else target_id,
        "backend_status": "ONLINE",
        "database_status": "CONNECTED" if db_ok else "ERROR",
        "device_online": is_online,
        "esp8266_status": esp_status,
        "wifi_status": wifi_status,
        "wifi_ssid": stat.wifi_ssid if (stat and is_online) else "",
        "wifi_rssi": stat.wifi_rssi if (stat and is_online) else None,
        "ip_address": stat.ip_address if (stat and is_online) else (stat.ip_address if stat else ""),
        "sensor_status": sensor_status,
        "sensor_detail": sensor_detail,
        "sensor_capacity": stat.sensor_capacity if stat else (dev.sensor_capacity if dev else 300),
        "oled_status": stat.oled_status if (stat and is_online) else "unknown",
        "locker_status": stat.locker_status if stat else "LOCKED",
        "lock_mechanism_status": stat.lock_mechanism_status if stat else "unknown",
        "scan_stage": scan_stage,
        "scan_message": scan_message,
        "last_heartbeat_at": stat.last_heartbeat_at if stat else "",
        "last_communication_at": stat.last_communication_at if stat else "",
        "last_scan_at": stat.last_scan_at if stat else "",
        "last_scan_result": stat.last_scan_result if stat else "",
        "firmware_version": stat.firmware_version if stat else "unknown",
        "latest_public_event": latest_public_event,
    }

