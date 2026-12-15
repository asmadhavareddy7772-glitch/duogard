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



