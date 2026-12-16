"""Additional security, RBAC, CORS, replay, rate-limit, and live HTTP socket tests for DuoGuard v2."""

import json
import threading
import time
import urllib.error
import urllib.request
import uuid
from werkzeug.serving import make_server
import pytest
from backend.app import create_app
from backend.services.discovery_service import run_udp_discovery_server
from backend.services.security_service import compute_device_signature, rate_limiter

DEVICE_ID = "duoguard-locker-01"
DEVICE_SECRET = "v2-integration-secret"


class LiveServer(threading.Thread):
    def __init__(self, app):
        super().__init__(daemon=True)
        self.srv = make_server("127.0.0.1", 0, app)
        self.port = self.srv.server_port

    def run(self):
        self.srv.serve_forever()

    def stop(self):
        self.srv.shutdown()


@pytest.fixture()
def live_url(tmp_path):
    rate_limiter.reset()
    app = create_app(
        {
            "TESTING": True,
            "TESTING_SYNC_ALERTS": True,
            "TESTING_DISABLE_RATE_LIMIT": True,
            "DATABASE_URL": f"sqlite:///{(tmp_path / 'v2_live.db').as_posix()}",
            "SECRET_KEY": "v2-live-secret",
            "DEFAULT_DEVICE_ID": DEVICE_ID,
            "DEFAULT_DEVICE_SECRET": DEVICE_SECRET,
            "CORS_ORIGINS": ["https://example.github.io"],
        }
    )
    t = LiveServer(app)
    t.start()
    yield f"http://127.0.0.1:{t.port}"
    t.stop()


def test_security_headers_cors_replay_and_sqli(live_url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    # 1. CORS & security headers on /api/health
    req = urllib.request.Request(f"{live_url}/api/health", headers={"Origin": "https://example.github.io"})
    with opener.open(req, timeout=5) as resp:
        assert resp.status == 200
        assert resp.headers.get("Access-Control-Allow-Origin") == "https://example.github.io"
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert resp.headers.get("X-Frame-Options") == "DENY"

    # 2. Replay attack blocked on live HTTP socket
    ts = str(int(time.time()))
    nonce = uuid.uuid4().hex
    path = "/api/device/pending-work"
    sig = compute_device_signature(DEVICE_SECRET, "GET", path, ts, nonce, "")
    headers = {
        "X-Device-ID": DEVICE_ID,
        "X-Device-Timestamp": ts,
        "X-Device-Nonce": nonce,
        "X-Device-Signature": sig,
    }
    with opener.open(urllib.request.Request(f"{live_url}{path}", headers=headers), timeout=5) as r1:
        assert r1.status == 200

    with pytest.raises(urllib.error.HTTPError) as exc:
        opener.open(urllib.request.Request(f"{live_url}{path}", headers=headers), timeout=5)
    assert exc.value.code == 401

    # 3. Forbidden biometric template field rejected with HTTP 400
    ts2 = str(int(time.time()))
    nonce2 = uuid.uuid4().hex
    ev_path = "/api/device/fingerprint-event"
    bad_body = json.dumps({"challenge_id": "x", "finger_id": 5, "event_uuid": uuid.uuid4().hex, "template_data": "RAW"})
    sig2 = compute_device_signature(DEVICE_SECRET, "POST", ev_path, ts2, nonce2, bad_body)
    bad_req = urllib.request.Request(
        f"{live_url}{ev_path}",
        data=bad_body.encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Device-ID": DEVICE_ID,
            "X-Device-Timestamp": ts2,
            "X-Device-Nonce": nonce2,
            "X-Device-Signature": sig2,
        },
    )
    with pytest.raises(urllib.error.HTTPError) as exc2:
        opener.open(bad_req, timeout=5)
    assert exc2.value.code == 400


def test_rate_limit_enforced_v2(tmp_path):
    rate_limiter.reset()
    app = create_app(
        {
            "TESTING": True,
            "TESTING_DISABLE_RATE_LIMIT": False,
            "DATABASE_URL": f"sqlite:///{(tmp_path / 'rl2.db').as_posix()}",
        }
    )
    with app.test_client() as c:
        for _ in range(10):
            r = c.post("/api/auth/admin/login", json={"username": "admin", "password": "wrong"})
            assert r.status_code == 401
        assert c.post("/api/auth/admin/login", json={"username": "admin", "password": "wrong"}).status_code == 429


def test_udp_discovery_server_replies_to_esp8266():
    import socket

    # Pick an ephemeral free UDP port first
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    udp_port = probe.getsockname()[1]
    probe.close()

    stop_event = threading.Event()
    t = threading.Thread(target=run_udp_discovery_server, args=(udp_port, 5000, stop_event), daemon=True)
    t.start()
    time.sleep(0.15)

    cli = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    cli.settimeout(2.0)
    try:
        cli.sendto(b"DUOGUARD_DISCOVER", ("127.0.0.1", udp_port))
        data, _ = cli.recvfrom(128)
        assert data.decode("utf-8") == "DUOGUARD_SERVER:5000"
    finally:
        cli.close()
        stop_event.set()
        t.join(timeout=2.0)


def test_direct_local_access_when_login_not_required(tmp_path):
    rate_limiter.reset()
    app = create_app(
        {
            "TESTING": True,
            "REQUIRE_ADMIN_LOGIN": False,
            "DATABASE_URL": f"sqlite:///{(tmp_path / 'direct.db').as_posix()}",
        }
    )
    with app.test_client() as c:
        assert c.get("/api/normal/slots").status_code == 200
        assert c.get("/api/duress/fingerprints").status_code == 200
        assert c.get("/api/dashboard/stats").status_code == 200


def test_live_status_seven_states_and_unknown_invalid_fingerprint(tmp_path):
    rate_limiter.reset()
    app = create_app(
        {
            "TESTING": True,
            "TESTING_SYNC_ALERTS": True,
            "TESTING_DISABLE_RATE_LIMIT": True,
            "REQUIRE_ADMIN_LOGIN": False,
            "DEFAULT_DEVICE_ID": DEVICE_ID,
            "DEFAULT_DEVICE_SECRET": DEVICE_SECRET,
            "DATABASE_URL": f"sqlite:///{(tmp_path / 'live_states.db').as_posix()}",
        }
    )

    def sign(method, path, body=""):
        ts = str(int(time.time()))
        nonce = uuid.uuid4().hex
        return {
            "Content-Type": "application/json",
            "X-Device-ID": DEVICE_ID,
            "X-Device-Timestamp": ts,
            "X-Device-Nonce": nonce,
            "X-Device-Signature": compute_device_signature(DEVICE_SECRET, method, path, ts, nonce, body),
        }

    with app.test_client() as c:
        # Before any heartbeat: must report OFFLINE / DISCONNECTED, never fake CONNECTED
        s0 = c.get("/api/system/live-status").get_json()
        assert s0["backend_status"] == "ONLINE"
        assert s0["database_status"] == "CONNECTED"
        assert s0["esp8266_status"] == "OFFLINE"
        assert s0["wifi_status"] == "DISCONNECTED"
        assert s0["sensor_status"] == "DISCONNECTED"

        # Sensor communication error heartbeat
        hb_err = json.dumps({"sensor_status": "COMM_ERROR", "sensor_detail": "UART framing error", "wifi_status": "CONNECTED", "wifi_ssid": "LabWiFi"})
        assert c.post("/api/device/heartbeat", data=hb_err, headers=sign("POST", "/api/device/heartbeat", hb_err)).status_code == 200
        s1 = c.get("/api/system/live-status").get_json()
        assert s1["esp8266_status"] == "ONLINE"
        assert s1["sensor_status"] == "COMM_ERROR"

        # Healthy sensor heartbeat
        hb_ok = json.dumps({"sensor_status": "CONNECTED", "sensor_detail": "AS608 ready (cap=300)", "wifi_status": "CONNECTED", "wifi_ssid": "LabWiFi", "sensor_capacity": 300, "occupied_slots": [2, 3, 6, 12]})
        assert c.post("/api/device/heartbeat", data=hb_ok, headers=sign("POST", "/api/device/heartbeat", hb_ok)).status_code == 200
        s2 = c.get("/api/system/live-status").get_json()
        assert s2["sensor_status"] == "CONNECTED"
        assert s2["wifi_ssid"] == "LabWiFi"

        # Challenge live finger-detection stage + Unknown fingerprint -> "Invalid Fingerprint"
        ch_id = c.post("/api/challenges", json={"device_id": DEVICE_ID}).get_json()["challenge_id"]
        st_body = json.dumps({"challenge_id": ch_id, "sensor_status": "CONNECTED", "scan_stage": "FINGER_DETECTED", "scan_message": "Finger detected"})
        assert c.post("/api/device/scan-status", data=st_body, headers=sign("POST", "/api/device/scan-status", st_body)).status_code == 200
        p1 = c.get(f"/api/challenges/{ch_id}").get_json()
        assert p1["scan_stage"] == "FINGER_DETECTED"

        unk_body = json.dumps({"challenge_id": ch_id, "finger_id": -1, "confidence": 0, "event_uuid": uuid.uuid4().hex})
        assert c.post("/api/device/fingerprint-event", data=unk_body, headers=sign("POST", "/api/device/fingerprint-event", unk_body)).status_code == 200
        p2 = c.get(f"/api/challenges/{ch_id}").get_json()
        assert p2["status"] == "DENIED"
        assert p2["lock_authorized"] is False
        assert p2["message"] == "Invalid Fingerprint"

        stats = c.get("/api/dashboard/stats").get_json()
        assert stats["system_health"]["database_status"] == "CONNECTED"
        assert stats["system_health"]["last_scan_result"] == "INVALID_FINGERPRINT"

        # New endpoints & AUTO always-ready scan support
        assert c.get("/api/device/status").status_code == 200
        auto_ev = json.dumps({"challenge_id": "AUTO", "finger_id": -1, "confidence": 0, "event_uuid": uuid.uuid4().hex})
        assert c.post("/api/device/fingerprint-event", data=auto_ev, headers=sign("POST", "/api/device/fingerprint-event", auto_ev)).status_code == 200
        events_resp = c.get("/api/fingerprint/events").get_json()
        assert len(events_resp["events"]) == 2
        latest_pub = c.get("/api/device/status").get_json()["latest_public_event"]
        assert latest_pub["message"] == "Invalid Fingerprint"


def test_usb_web_serial_flow_and_rbac(tmp_path):
    """Verify USB Web Serial telemetry, RBAC slot registration, normal unlock, and silent duress alert."""
    app = create_app(
        {
            "TESTING": True,
            "TESTING_DISABLE_RATE_LIMIT": True,
            "REQUIRE_ADMIN_LOGIN": True,
            "SECRET_KEY": "test-secret",
            "DEFAULT_DEVICE_ID": "duoguard-locker-01",
            "DEFAULT_DEVICE_SECRET": "test-dev-sec",
            "DATABASE_URL": f"sqlite:///{(tmp_path / 'usb_flow.db').as_posix()}",
        }
    )

    with app.test_client() as c:
        # 1. USB telemetry rejects raw templates & updates real device status
        bad_tel = c.post("/api/challenges/usb-telemetry", json={"device_id": "duoguard-locker-01", "template": "raw"})
        assert bad_tel.status_code == 400

        ok_tel = c.post(
            "/api/challenges/usb-telemetry",
            json={"device_id": "duoguard-locker-01", "sensor_connected": True, "sensor_capacity": 300, "occupied_slots": [2, 3, 6, 12]},
        )
        assert ok_tel.status_code == 200
        assert ok_tel.get_json()["live_status"]["sensor_status"] == "CONNECTED"
        assert ok_tel.get_json()["live_status"]["wifi_status"] == "USB_SERIAL"

        # 2. USB slot registration enforces separate Login 1 & Login 2 RBAC
        assert c.post("/api/normal/usb-register", json={"finger_id": 1, "full_name": "Unauth"}).status_code == 401
        assert c.post("/api/duress/usb-register", json={"finger_id": 4, "internal_identifier": "Unauth"}).status_code == 401

        n_tok = c.post("/api/auth/normal/login", json={"username": "normal_admin", "password": "NormalReg@2026!"}).get_json()["token"]
        d_tok = c.post("/api/auth/duress/login", json={"username": "duress_admin", "password": "SecretDuress@2026!"}).get_json()["token"]
        a_tok = c.post("/api/auth/admin/login", json={"username": "admin", "password": "DuoGuard@Admin2026!"}).get_json()["token"]

        # Cross-portal isolation: normal_admin cannot register duress slots
        assert (
            c.post(
                "/api/duress/usb-register",
                headers={"Authorization": f"Bearer {n_tok}"},
                json={"finger_id": 4, "internal_identifier": "WrongRole"},
            ).status_code
            == 403
        )

        r_norm = c.post(
            "/api/normal/usb-register",
            headers={"Authorization": f"Bearer {n_tok}"},
            json={"finger_id": 1, "full_name": "Madhav"},
        )
        assert r_norm.status_code == 201

        r_dur = c.post(
            "/api/duress/usb-register",
            headers={"Authorization": f"Bearer {d_tok}"},
            json={"finger_id": 4, "internal_identifier": "Secret-Index"},
        )
        assert r_dur.status_code == 201

        # 3. Normal USB scan -> ACCESS GRANTED & lock_authorized=True
        res_norm = c.post(
            "/api/challenges/usb-scan",
            json={"device_id": "duoguard-locker-01", "finger_id": 1, "confidence": 180, "event_uuid": "usb-ev-norm-001"},
        ).get_json()
        assert res_norm["lock_authorized"] is True
        assert res_norm["headline"] == "ACCESS GRANTED"
        assert res_norm["user_name"] == "Madhav"

        # 4. Secret USB scan -> stays LOCKED, neutral UI, creates DuressIncident with browser GPS coords
        res_dur = c.post(
            "/api/challenges/usb-scan",
            json={
                "device_id": "duoguard-locker-01",
                "finger_id": 4,
                "confidence": 175,
                "event_uuid": "usb-ev-dur-001",
                "latitude": 17.385044,
                "longitude": 78.486671,
            },
        ).get_json()
        assert res_dur["lock_authorized"] is False
        assert "DURESS" not in json.dumps(res_dur).upper()
        assert "SECRET" not in json.dumps(res_dur).upper()

        # 5. Unknown USB scan -> Invalid Fingerprint
        res_unk = c.post(
            "/api/challenges/usb-scan",
            json={"device_id": "duoguard-locker-01", "finger_id": -1, "confidence": 0, "event_uuid": "usb-ev-unk-001"},
        ).get_json()
        assert res_unk["lock_authorized"] is False
        assert res_unk["message"] == "Invalid Fingerprint"

        # 6. Admin console shows persistent events & incident with verified Maps URL
        incs = c.get("/api/incidents", headers={"Authorization": f"Bearer {a_tok}"}).get_json()["incidents"]
        assert len(incs) == 1
        assert incs[0]["maps_url"] == "https://www.google.com/maps?q=17.385044,78.486671"
        assert incs[0]["location_source"] == "BROWSER_GPS"


def test_settings_test_alerts_endpoint(tmp_path):
    """Verify POST /api/settings/test-alerts executes cleanly without missing imports."""
    app = create_app(
        {
            "TESTING": True,
            "TESTING_DISABLE_RATE_LIMIT": True,
            "REQUIRE_ADMIN_LOGIN": False,
            "SECRET_KEY": "test-secret",
            "DEFAULT_DEVICE_ID": "duoguard-locker-01",
            "DEFAULT_DEVICE_SECRET": "test-dev-sec",
            "DATABASE_URL": f"sqlite:///{(tmp_path / 'test_alerts.db').as_posix()}",
        }
    )

    with app.test_client() as c:
        res = c.post("/api/settings/test-alerts", json={})
        assert res.status_code == 200
        body = res.get_json()
        assert body["sms"]["status"] in ("DELIVERED", "FAILED")
        assert body["email"]["status"] in ("DELIVERED", "FAILED")


def test_twilio_572006_fallback_and_https_email_webhook(tmp_path, monkeypatch):
    """Verify Twilio Trial 572006 fallback and HTTPS Email Webhook delivery on Render Free Tier."""
    import io
    import urllib.error
    from backend.services import notification_service

    sent_requests = []

    class FakeResp:
        def __init__(self, status, body_bytes):
            self.status = status
            self._body = body_bytes

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return self._body

    def fake_urlopen(req, timeout=10):
        raw = req.data.decode("utf-8") if req.data else ""
        sent_requests.append({"url": req.full_url, "body": raw})
        if "api.twilio.com" in req.full_url:
            if "Body=sms_internal_alerts" in raw:
                return FakeResp(201, b'{"sid": "SM_TRIAL_OK"}')
            raise urllib.error.HTTPError(
                req.full_url,
                400,
                "Bad Request",
                None,
                io.BytesIO(b'{"code":572006,"message":"Trial accounts can only use predefined SMS templates."}'),
            )
        if "script.google.com" in req.full_url:
            return FakeResp(200, b'{"ok": true}')
        raise AssertionError(f"Unexpected URL: {req.full_url}")

    monkeypatch.setattr(notification_service.urllib.request, "urlopen", fake_urlopen)

    app = create_app(
        {
            "TESTING": True,
            "TESTING_DISABLE_RATE_LIMIT": True,
            "REQUIRE_ADMIN_LOGIN": False,
            "SECRET_KEY": "test-secret",
            "DEFAULT_DEVICE_ID": "duoguard-locker-01",
            "DEFAULT_DEVICE_SECRET": "test-dev-sec",
            "SMS_PROVIDER": "twilio",
            "TWILIO_ACCOUNT_SID": "AC_TEST",
            "TWILIO_AUTH_TOKEN": "tok_test",
            "TWILIO_FROM_NUMBER": "+17372508034",
            "TWILIO_TRIAL_TEMPLATE_FALLBACK": True,
            "EMAIL_WEBHOOK_URL": "https://script.google.com/macros/s/demo/exec",
            "EMAIL_WEBHOOK_SECRET": "sec123",
            "DATABASE_URL": f"sqlite:///{(tmp_path / 'https_alerts.db').as_posix()}",
        }
    )

    with app.test_client() as c:
        s_res = c.get("/api/settings").get_json()
        assert s_res["providers"]["smtp_configured"] is True
        assert s_res["providers"]["email_provider"] == "email_webhook"

        t_res = c.post("/api/settings/test-alerts", json={}).get_json()
        assert t_res["sms"]["status"] == "DELIVERED"
        assert "sms_internal_alerts" in t_res["sms"]["detail"]
        assert t_res["email"]["status"] == "DELIVERED"
        assert any("script.google.com" in r["url"] for r in sent_requests)






