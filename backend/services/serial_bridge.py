"""Optional USB Serial bridge ('@@DG:' JSON lines) between ESP8266 and Flask endpoints."""

import json
import threading
import time
import uuid
from backend.services.security_service import compute_device_signature


def _signed_call(app, device_id: str, device_secret: str, method: str, path: str, body: str = "") -> tuple[int, str]:
    """Execute an internal signed device API request via Flask test client."""
    ts = str(int(time.time()))
    nonce = uuid.uuid4().hex
    sig = compute_device_signature(device_secret, method, path, ts, nonce, body)
    headers = {
        "Content-Type": "application/json",
        "X-Device-ID": device_id,
        "X-Device-Timestamp": ts,
        "X-Device-Nonce": nonce,
        "X-Device-Signature": sig,
    }
    with app.test_client() as client:
        if method.upper() == "GET":
            resp = client.get(path, headers=headers)
        else:
            resp = client.post(path, data=body, headers=headers)
        return resp.status_code, resp.get_data(as_text=True)


def run_serial_bridge_loop(app, port_name: str, stop_event: threading.Event | None = None) -> None:
    """Poll COM port for '@@DG:' JSON frames and forward replies back over serial."""
    try:
        import serial  # type: ignore
    except ImportError:
        return

    device_id = str(app.config.get("DEFAULT_DEVICE_ID", "duoguard-locker-01"))
    device_secret = str(app.config.get("DEFAULT_DEVICE_SECRET", ""))
    last_poll = 0.0

    while not (stop_event and stop_event.is_set()):
        ser = None
        try:
            ser = serial.Serial(port_name, 115200, timeout=0.4)
            while not (stop_event and stop_event.is_set()):
                raw_line = ser.readline().decode("utf-8", errors="ignore").strip()
                if raw_line.startswith("@@DG:"):
                    payload_text = raw_line[5:].strip()
                    try:
                        msg = json.loads(payload_text)
                    except json.JSONDecodeError:
                        continue
                    msg_type = msg.get("type")
                    data = msg.get("data", {})
                    if not isinstance(data, dict):
                        continue
                    body_str = json.dumps(data)
                    if msg_type == "heartbeat":
                        _signed_call(app, device_id, device_secret, "POST", "/api/device/heartbeat", body_str)
                    elif msg_type == "fingerprint_event":
                        code, resp_text = _signed_call(
                            app, device_id, device_secret, "POST", "/api/device/fingerprint-event", body_str
                        )
                        if code == 200:
                            ser.write((f"@@DG_EVENT_RESP:{resp_text}\n").encode("utf-8"))
                    elif msg_type == "enrollment_result":
                        _signed_call(
                            app, device_id, device_secret, "POST", "/api/device/enrollment-result", body_str
                        )

                now = time.monotonic()
                if now - last_poll >= 1.5:
                    last_poll = now
                    code, work_text = _signed_call(
                        app, device_id, device_secret, "GET", "/api/device/pending-work"
                    )
                    if code == 200:
                        ser.write((f"@@DG_WORK:{work_text}\n").encode("utf-8"))
        except Exception:
            time.sleep(3.0)
        finally:
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass


def start_serial_bridge_if_enabled(app) -> None:
    if app.config.get("TESTING"):
        return
    if not app.config.get("SERIAL_BRIDGE_ENABLED", False):
        return
    port_name = str(app.config.get("SERIAL_BRIDGE_PORT", "COM24")).strip()
    if not port_name:
        return
    t = threading.Thread(
        target=run_serial_bridge_loop,
        args=(app, port_name),
        daemon=True,
    )
    t.start()

