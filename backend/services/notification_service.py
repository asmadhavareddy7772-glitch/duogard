"""SMS (Twilio / Fast2SMS) and Email (SMTP) silent duress alert service with retries & DB logs."""

import base64
import json
import smtplib
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from backend.models import NotificationLog, get_db_session, utc_now_iso
from backend.services.security_service import get_setting_str, record_audit_log


def is_smtp_configured(cfg) -> bool:
    return bool(
        cfg.get("SMTP_HOST")
        and cfg.get("SMTP_USERNAME")
        and cfg.get("SMTP_PASSWORD")
    )


def is_sms_configured(cfg) -> tuple[bool, str]:
    provider = (cfg.get("SMS_PROVIDER") or "twilio").lower()
    if provider == "fast2sms":
        return bool(cfg.get("FAST2SMS_API_KEY")), "fast2sms"
    return (
        bool(
            cfg.get("TWILIO_ACCOUNT_SID")
            and cfg.get("TWILIO_AUTH_TOKEN")
            and cfg.get("TWILIO_FROM_NUMBER")
        ),
        "twilio",
    )


def format_sms_message(info: dict) -> str:
    has_coords = info.get("latitude") is not None and info.get("longitude") is not None
    loc_line = (
        f"{info['latitude']:.6f}, {info['longitude']:.6f}"
        if has_coords
        else "LOCATION UNAVAILABLE"
    )
    map_line = info.get("maps_url") or "LOCATION UNAVAILABLE"
    return (
        "DUOGUARD SECURITY ALERT\n"
        "A duress authentication event has been detected.\n"
        f"Device: {info.get('device_name', info.get('device_id'))}\n"
        f"Date: {info.get('date_str')}\n"
        f"Time: {info.get('time_str')}\n"
        f"Location: {loc_line}\n"
        f"View Location:\n{map_line}\n"
        f"Incident ID: {info.get('incident_code')}"
    )


def format_email_message(info: dict) -> tuple[str, str]:
    has_coords = info.get("latitude") is not None and info.get("longitude") is not None
    lat_str = f"{info['latitude']:.6f}" if has_coords else "LOCATION UNAVAILABLE"
    lon_str = f"{info['longitude']:.6f}" if has_coords else "LOCATION UNAVAILABLE"
    map_line = info.get("maps_url") or "LOCATION UNAVAILABLE"
    subject = "URGENT - DuoGuard Silent Security Alert"
    body = (
        "DUOGUARD SECURITY NOTIFICATION\n"
        "A secret fingerprint authentication event has been detected.\n"
        f"Device: {info.get('device_name', info.get('device_id'))}\n"
        "Event Type: DURESS\n"
        f"Date: {info.get('date_str')}\n"
        f"Time: {info.get('time_str')}\n"
        f"Latitude: {lat_str}\n"
        f"Longitude: {lon_str}\n"
        f"Location Source: {info.get('location_source', 'UNAVAILABLE')}\n"
        f"Location Map:\n{map_line}\n"
        f"Incident ID: {info.get('incident_code')}\n"
        "Please investigate this incident."
    )
    return subject, body


def send_sms_twilio(cfg, recipient: str, text: str) -> str:
    sid = cfg["TWILIO_ACCOUNT_SID"]
    token = cfg["TWILIO_AUTH_TOKEN"]
    from_num = cfg["TWILIO_FROM_NUMBER"]
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    form_data = urllib.parse.urlencode(
        {"To": recipient, "From": from_num, "Body": text}
    ).encode("utf-8")
    auth_bytes = base64.b64encode(f"{sid}:{token}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        url,
        data=form_data,
        headers={
            "Authorization": f"Basic {auth_bytes}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            if resp.status not in (200, 201):
                raise RuntimeError(f"Twilio HTTP {resp.status}: {body[:180]}")
            parsed = json.loads(body) if body else {}
            return f"Twilio SID={parsed.get('sid', 'accepted')}"
    except urllib.error.HTTPError as err:
        err_body = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Twilio HTTP {err.code}: {err_body[:180]}") from err


def send_sms_fast2sms(cfg, recipient: str, text: str) -> str:
    digits = "".join(c for c in recipient if c.isdigit())
    if digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    url = "https://www.fast2sms.com/dev/bulkV2"
    payload = json.dumps(
        {"route": "q", "message": text, "language": "english", "numbers": digits}
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "authorization": cfg["FAST2SMS_API_KEY"],
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            if resp.status != 200:
                raise RuntimeError(f"Fast2SMS HTTP {resp.status}: {body[:180]}")
            parsed = json.loads(body) if body else {}
            if parsed.get("return") is not True:
                raise RuntimeError(f"Fast2SMS rejected: {parsed.get('message', body[:140])}")
            return f"Fast2SMS request_id={parsed.get('request_id', 'ok')}"
    except urllib.error.HTTPError as err:
        err_body = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Fast2SMS HTTP {err.code}: {err_body[:180]}") from err


def send_email_smtp(cfg, recipient: str, subject: str, body_text: str) -> str:
    msg = EmailMessage()
    sender = cfg.get("ALERT_EMAIL_FROM") or cfg.get("SMTP_USERNAME")
    recipients = [r.strip() for r in recipient.split(",") if r.strip()]
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg.set_content(body_text)

    port = int(cfg.get("SMTP_PORT", 587))
    use_tls = bool(cfg.get("SMTP_USE_TLS", True))
    ctx = ssl.create_default_context()

    if port == 465:
        with smtplib.SMTP_SSL(cfg["SMTP_HOST"], port, context=ctx, timeout=12) as srv:
            srv.login(cfg["SMTP_USERNAME"], cfg["SMTP_PASSWORD"])
            refused = srv.send_message(msg)
    else:
        with smtplib.SMTP(cfg["SMTP_HOST"], port, timeout=12) as srv:
            if use_tls:
                srv.starttls(context=ctx)
            srv.login(cfg["SMTP_USERNAME"], cfg["SMTP_PASSWORD"])
            refused = srv.send_message(msg)

    if refused:
        raise RuntimeError(f"SMTP refused recipients: {list(refused.keys())}")
    return "SMTP accepted"


def _attempt_with_retry(fn, max_attempts: int = 2) -> tuple[str, int, str]:
    last_err = ""
    for attempt in range(1, max_attempts + 1):
        try:
            detail = fn()
            return "DELIVERED", attempt, detail
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {str(exc)[:180]}"
    return "FAILED", max_attempts, last_err


def execute_duress_notifications(app, info: dict) -> dict:
    """Deliver SMS & Email alerts and persist honest notification_logs entries."""
    with app.app_context():
        cfg = app.config
        db = get_db_session()
        now_iso = utc_now_iso()
        incident_id = info["incident_id"]

        sms_enabled = get_setting_str("sms_alerts_enabled", "true") == "true"
        email_enabled = get_setting_str("email_alerts_enabled", "true") == "true"
        sms_to = get_setting_str("alert_sms_to", cfg.get("ALERT_SMS_TO", "+919441282219"))
        email_to = get_setting_str(
            "alert_email_to", cfg.get("ALERT_EMAIL_TO", "resivedalertinformation@gmail.com")
        )

        results = {}

        # 1. SMS Channel
        sms_ok, sms_provider = is_sms_configured(cfg)
        if not sms_enabled:
            sms_status, sms_attempts, sms_resp = "FAILED", 0, "SMS disabled in system settings"
        elif not sms_ok:
            sms_status, sms_attempts, sms_resp = (
                "FAILED",
                0,
                f"SMS provider ({sms_provider}) credentials not configured in environment",
            )
        else:
            sms_text = format_sms_message(info)
            sender_fn = (
                (lambda: send_sms_fast2sms(cfg, sms_to, sms_text))
                if sms_provider == "fast2sms"
                else (lambda: send_sms_twilio(cfg, sms_to, sms_text))
            )
            sms_status, sms_attempts, sms_resp = _attempt_with_retry(sender_fn)

        db.add(
            NotificationLog(
                incident_id=incident_id,
                channel="SMS",
                recipient=sms_to,
                provider=sms_provider,
                attempt_count=sms_attempts,
                status=sms_status,
                provider_response=sms_resp,
                created_at=now_iso,
                updated_at=now_iso,
            )
        )
        results["sms"] = {"status": sms_status, "detail": sms_resp}

        # 2. Email Channel
        if not email_enabled:
            em_status, em_attempts, em_resp = "FAILED", 0, "Email disabled in system settings"
        elif not is_smtp_configured(cfg):
            em_status, em_attempts, em_resp = (
                "FAILED",
                0,
                "SMTP credentials not configured in environment",
            )
        else:
            subject, body = format_email_message(info)
            em_status, em_attempts, em_resp = _attempt_with_retry(
                lambda: send_email_smtp(cfg, email_to, subject, body)
            )

        db.add(
            NotificationLog(
                incident_id=incident_id,
                channel="EMAIL",
                recipient=email_to,
                provider="smtp",
                attempt_count=em_attempts,
                status=em_status,
                provider_response=em_resp,
                created_at=now_iso,
                updated_at=now_iso,
            )
        )
        results["email"] = {"status": em_status, "detail": em_resp}

        record_audit_log(
            actor_type="SYSTEM",
            actor_id="notifier",
            action="DURESS_NOTIFICATIONS_PROCESSED",
            target=info["incident_code"],
            details=f"SMS={sms_status}, EMAIL={em_status}",
            ip_address=info.get("client_ip", ""),
            commit=False,
        )
        db.commit()
        return results


def dispatch_duress_notifications(app, info: dict) -> None:
    """Dispatch SMS & Email alerts asynchronously (or synchronously during pytest)."""
    if app.config.get("TESTING_SYNC_ALERTS"):
        execute_duress_notifications(app, info)
        return

    worker = threading.Thread(
        target=execute_duress_notifications,
        args=(app, info),
        daemon=True,
    )
    worker.start()

