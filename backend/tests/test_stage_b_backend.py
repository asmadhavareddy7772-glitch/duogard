"""Comprehensive Stage B test suite for DuoGuard v2 Flask backend & SQLAlchemy DB."""

import json
import time
import uuid
import pytest
from backend.app import create_app
from backend.services import notification_service
from backend.services.security_service import compute_device_signature, rate_limiter

DEVICE_ID = "duoguard-locker-01"
DEVICE_SECRET = "stage-b-device-secret-01"


@pytest.fixture()
def client(tmp_path):
    rate_limiter.reset()
    db_file = tmp_path / "stage_b.db"
    app = create_app(
        {
            "TESTING": True,
            "TESTING_SYNC_ALERTS": True,
            "TESTING_DISABLE_RATE_LIMIT": True,
            "REQUIRE_ADMIN_LOGIN": True,
            "DATABASE_URL": f"sqlite:///{db_file.as_posix()}",
            "SECRET_KEY": "stage-b-test-secret",
            "DEFAULT_DEVICE_ID": DEVICE_ID,
            "DEFAULT_DEVICE_SECRET": DEVICE_SECRET,
            "DEFAULT_SOC_ADMIN_USERNAME": "admin",
            "DEFAULT_SOC_ADMIN_PASSWORD": "SocPass!2026",
            "DEFAULT_NORMAL_ADMIN_USERNAME": "normal_admin",
            "DEFAULT_NORMAL_ADMIN_PASSWORD": "NormalPass!2026",
            "DEFAULT_DURESS_ADMIN_USERNAME": "duress_admin",
            "DEFAULT_DURESS_ADMIN_PASSWORD": "DuressPass!2026",
            "TWILIO_ACCOUNT_SID": "AC_TEST_123",
            "TWILIO_AUTH_TOKEN": "tok_test_123",
            "TWILIO_FROM_NUMBER": "+15005550006",
            "SMTP_HOST": "smtp.example.com",
            "SMTP_PORT": 587,
            "SMTP_USE_TLS": True,
            "SMTP_USERNAME": "sender@example.com",
            "SMTP_PASSWORD": "smtp-password",
            "ALERT_SMS_TO": "+919441282219",
            "ALERT_EMAIL_TO": "resivedalertinformation@gmail.com",
        }
    )
    with app.test_client() as test_client:
        yield test_client


def device_headers(method: str, path: str, body: str = "", ts: int | None = None, nonce: str | None = None):
    ts_str = str(ts if ts is not None else int(time.time()))
    nonce_str = nonce or uuid.uuid4().hex
    sig = compute_device_signature(DEVICE_SECRET, method, path, ts_str, nonce_str, body)
    return {
        "Content-Type": "application/json",
        "X-Device-ID": DEVICE_ID,
        "X-Device-Timestamp": ts_str,
        "X-Device-Nonce": nonce_str,
        "X-Device-Signature": sig,
    }


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_separate_logins_and_rbac_isolation(client):
    # Login 1: Normal registration admin
    r1 = client.post(
        "/api/auth/normal/login",
        json={"username": "normal_admin", "password": "NormalPass!2026"},
    )
    assert r1.status_code == 200
    normal_tok = r1.get_json()["token"]

    # Normal admin cannot log in to Secret Duress portal or view duress/SOC APIs
    assert (
        client.post(
            "/api/auth/duress/login",
            json={"username": "normal_admin", "password": "NormalPass!2026"},
        ).status_code
        == 403
    )
    assert client.get("/api/duress/fingerprints", headers=bearer(normal_tok)).status_code == 403
    assert client.get("/api/dashboard/stats", headers=bearer(normal_tok)).status_code == 403
    assert client.get("/api/normal/slots", headers=bearer(normal_tok)).status_code == 200

    # Login 2: Secret duress registration admin
    r2 = client.post(
        "/api/auth/duress/login",
        json={"username": "duress_admin", "password": "DuressPass!2026"},
    )
    assert r2.status_code == 200
    duress_tok = r2.get_json()["token"]
    assert client.get("/api/normal/users", headers=bearer(duress_tok)).status_code == 403
    assert client.get("/api/duress/fingerprints", headers=bearer(duress_tok)).status_code == 200


def test_multi_user_enrollment_and_normal_locker_unlock(client):
    # Device reports existing AS608 slots [2, 3, 6, 12] & capacity 300
    hb = json.dumps(
        {
            "sensor_status": "OK",
            "oled_status": "OK",
            "lock_mechanism_status": "SIMULATED_NO_ACTUATOR",
            "sensor_capacity": 300,
            "occupied_slots": [2, 3, 6, 12],
            "firmware_version": "stage-b-test",
        }
    )
    assert client.post("/api/device/heartbeat", data=hb, headers=device_headers("POST", "/api/device/heartbeat", hb)).status_code == 200

    normal_tok = client.post(
        "/api/auth/normal/login",
        json={"username": "normal_admin", "password": "NormalPass!2026"},
    ).get_json()["token"]

    # Cannot enroll onto already-occupied slot #2
    u1 = client.post(
        "/api/normal/users",
        json={"full_name": "User A", "user_code": "EMP-01"},
        headers=bearer(normal_tok),
    ).get_json()["user"]
    assert (
        client.post(
            "/api/normal/enroll",
            json={"user_id": u1["id"], "finger_id": 2},
            headers=bearer(normal_tok),
        ).status_code
        == 409
    )

    # Enroll unused slot #5 for User A
    job_res = client.post(
        "/api/normal/enroll",
        json={"user_id": u1["id"], "finger_id": 5},
        headers=bearer(normal_tok),
    )
    assert job_res.status_code == 201
    job_id = job_res.get_json()["job"]["job_id"]

    # Device polls & completes enrollment
    work = client.get("/api/device/pending-work", headers=device_headers("GET", "/api/device/pending-work")).get_json()
    assert work["work_type"] == "ENROLL" and work["job_id"] == job_id

    done_body = json.dumps({"job_id": job_id, "status": "COMPLETED", "occupied_slots": [2, 3, 5, 6, 12]})
    assert (
        client.post(
            "/api/device/enrollment-result",
            data=done_body,
            headers=device_headers("POST", "/api/device/enrollment-result", done_body),
        ).status_code
        == 200
    )

    fps = client.get("/api/normal/fingerprints", headers=bearer(normal_tok)).get_json()["fingerprints"]
    assert len(fps) == 1 and fps[0]["finger_id"] == 5 and fps[0]["user_name"] == "User A"

    # Normal authentication authorizes locker unlock
    ch_id = client.post("/api/challenges", json={"device_id": DEVICE_ID}).get_json()["challenge_id"]
    ev_body = json.dumps({"challenge_id": ch_id, "finger_id": 5, "confidence": 190, "event_uuid": uuid.uuid4().hex})
    ev_res = client.post(
        "/api/device/fingerprint-event",
        data=ev_body,
        headers=device_headers("POST", "/api/device/fingerprint-event", ev_body),
    ).get_json()
    assert ev_res["lock_command"] == "UNLOCK"
    assert ev_res["oled_message"] == "ACCESS GRANTED"

    poll = client.get(f"/api/challenges/{ch_id}").get_json()
    assert poll["access_granted"] is True and poll["lock_authorized"] is True and poll["user_name"] == "User A"

    # Disabling fingerprint #5 immediately blocks locker unlock
    fp_id = fps[0]["id"]
    client.patch(f"/api/normal/fingerprints/{fp_id}", json={"status": "DISABLED"}, headers=bearer(normal_tok))
    ch2 = client.post("/api/challenges", json={"device_id": DEVICE_ID}).get_json()["challenge_id"]
    ev2_body = json.dumps({"challenge_id": ch2, "finger_id": 5, "confidence": 190, "event_uuid": uuid.uuid4().hex})
    ev2_res = client.post(
        "/api/device/fingerprint-event",
        data=ev2_body,
        headers=device_headers("POST", "/api/device/fingerprint-event", ev2_body),
    ).get_json()
    assert ev2_res["lock_command"] == "KEEP_LOCKED"


def test_silent_duress_location_sms_email_and_cooldown(client, monkeypatch):
    sms_calls = []
    email_calls = []

    class FakeResp:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"sid": "SM_TEST_999"}'

    def fake_urlopen(req, timeout=10):
        sms_calls.append({"url": req.full_url, "body": req.data.decode("utf-8")})
        return FakeResp()

    class FakeSMTP:
        def __init__(self, host, port, timeout=10):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            pass

        def login(self, u, p):
            pass

        def send_message(self, msg):
            email_calls.append({"to": msg["To"], "subject": msg["Subject"], "body": msg.get_content()})
            return {}

    monkeypatch.setattr(notification_service.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(notification_service.smtplib, "SMTP", FakeSMTP)

    # Login 2: Enroll secret duress finger on unused slot #7
    duress_tok = client.post(
        "/api/auth/duress/login",
        json={"username": "duress_admin", "password": "DuressPass!2026"},
    ).get_json()["token"]
    job_id = client.post(
        "/api/duress/enroll",
        json={"internal_identifier": "Vault Operator Secret", "finger_id": 7},
        headers=bearer(duress_tok),
    ).get_json()["job"]["job_id"]
    done_body = json.dumps({"job_id": job_id, "status": "COMPLETED", "occupied_slots": [2, 3, 6, 7, 12]})
    client.post("/api/device/enrollment-result", data=done_body, headers=device_headers("POST", "/api/device/enrollment-result", done_body))

    # Create challenge with explicit browser coordinates (e.g. Hyderabad verified coords)
    ch1 = client.post(
        "/api/challenges",
        json={"device_id": DEVICE_ID, "latitude": 17.385044, "longitude": 78.486671},
    ).get_json()["challenge_id"]
    ev1_body = json.dumps({"challenge_id": ch1, "finger_id": 7, "confidence": 195, "event_uuid": uuid.uuid4().hex})
    ev1_res = client.post(
        "/api/device/fingerprint-event",
        data=ev1_body,
        headers=device_headers("POST", "/api/device/fingerprint-event", ev1_body),
    ).get_json()
    assert ev1_res["lock_command"] == "KEEP_LOCKED"
    assert "duress" not in ev1_res["oled_message"].lower()

    # Locker screen stays neutral
    poll1 = client.get(f"/api/challenges/{ch1}").get_json()
    assert poll1["lock_authorized"] is False
    assert "duress" not in poll1["message"].lower()

    # Verify SMS (+919441282219) & Email (resivedalertinformation@gmail.com) contain Maps link
    assert len(sms_calls) == 1
    assert "%2B919441282219" in sms_calls[0]["body"]
    assert "https%3A%2F%2Fwww.google.com%2Fmaps%3Fq%3D17.385044%2C78.486671" in sms_calls[0]["body"]

    assert len(email_calls) == 1
    assert email_calls[0]["to"] == "resivedalertinformation@gmail.com"
    assert "https://www.google.com/maps?q=17.385044,78.486671" in email_calls[0]["body"]

    # Second scan within cooldown suppresses duplicate SMS/Email alerts
    ch2 = client.post("/api/challenges", json={"device_id": DEVICE_ID}).get_json()["challenge_id"]
    ev2_body = json.dumps({"challenge_id": ch2, "finger_id": 7, "confidence": 195, "event_uuid": uuid.uuid4().hex})
    client.post(
        "/api/device/fingerprint-event",
        data=ev2_body,
        headers=device_headers("POST", "/api/device/fingerprint-event", ev2_body),
    )
    assert len(sms_calls) == 1 and len(email_calls) == 1

    # SOC Admin views incident & notification delivery statuses
    soc_tok = client.post("/api/auth/admin/login", json={"username": "admin", "password": "SocPass!2026"}).get_json()["token"]
    incidents = client.get("/api/incidents?category=new", headers=bearer(soc_tok)).get_json()["incidents"]
    assert len(incidents) == 1
    assert incidents[0]["sms_status"] == "DELIVERED"
    assert incidents[0]["email_status"] == "DELIVERED"
    assert incidents[0]["maps_url"] == "https://www.google.com/maps?q=17.385044,78.486671"


def test_honest_failure_logging_and_unavailable_location(client):
    # Enroll duress finger #8 with NO browser GPS and NO site coordinates configured
    duress_tok = client.post(
        "/api/auth/duress/login",
        json={"username": "duress_admin", "password": "DuressPass!2026"},
    ).get_json()["token"]
    job_id = client.post(
        "/api/duress/enroll",
        json={"internal_identifier": "Backup Duress", "finger_id": 8},
        headers=bearer(duress_tok),
    ).get_json()["job"]["job_id"]
    done_body = json.dumps({"job_id": job_id, "status": "COMPLETED", "occupied_slots": [2, 3, 6, 8, 12]})
    client.post("/api/device/enrollment-result", data=done_body, headers=device_headers("POST", "/api/device/enrollment-result", done_body))

    ch = client.post("/api/challenges", json={"device_id": DEVICE_ID}).get_json()["challenge_id"]
    ev_body = json.dumps({"challenge_id": ch, "finger_id": 8, "confidence": 185, "event_uuid": uuid.uuid4().hex})
    client.post("/api/device/fingerprint-event", data=ev_body, headers=device_headers("POST", "/api/device/fingerprint-event", ev_body))

    # Without real network provider in sandbox, SMS/Email fail and MUST honestly record FAILED
    incidents = client.get("/api/incidents", headers=bearer(duress_tok)).get_json()["incidents"]
    assert len(incidents) == 1
    assert incidents[0]["location_source"] == "UNAVAILABLE"
    assert incidents[0]["maps_url"] == ""
    assert incidents[0]["sms_status"] == "FAILED"
    assert incidents[0]["email_status"] == "FAILED"

