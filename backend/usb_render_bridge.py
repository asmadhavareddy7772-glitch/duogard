"""DuoGuard USB-to-Render Hardware Bridge.

Connects a USB-tethered NodeMCU ESP8266 (running DuoGuard_Main with USB_BRIDGE_MODE=true)
to the live Render Flask backend (or local Flask server) over HTTPS with HMAC-SHA256 signing.
Zero Wi-Fi configuration required on the ESP8266.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")

DEFAULT_CLOUD_URL = "https://duoguard-backend.onrender.com"


def detect_serial_port(preferred: str = "") -> str:
    """Find preferred COM port or auto-detect USB-UART adapter (CH340/CP210x/NodeMCU)."""
    import serial.tools.list_ports

    ports = list(serial.tools.list_ports.comports())
    if preferred:
        for p in ports:
            if p.device.upper() == preferred.upper():
                return p.device
    for p in ports:
        desc = f"{p.description or ''} {p.manufacturer or ''}".upper()
        if any(tag in desc for tag in ("CH340", "CP210", "USB-SERIAL", "SILICON", "FTDI", "NODEMCU")):
            return p.device
    return ports[0].device if ports else (preferred or "COM24")


class RenderBridgeClient:
    """Thread-safe HTTPS + HMAC-SHA256 client for DuoGuard device endpoints."""

    def __init__(self, base_url: str, device_id: str, device_secret: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.device_id = device_id
        self.device_secret = device_secret
        self.server_offset_s = 0.0
        self.synced = False
        self.ssl_ctx = ssl.create_default_context()

    def _request_raw(
        self, method: str, path: str, body: str = "", headers: dict | None = None, timeout: float = 20.0
    ) -> tuple[int, str]:
        url = f"{self.base_url}{path}"
        req_headers = dict(headers or {})
        data_bytes = body.encode("utf-8") if method.upper() != "GET" else None
        req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=self.ssl_ctx) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8", errors="replace")
        except Exception as exc:
            return 0, str(exc)

    def sync_clock(self, timeout: float = 60.0) -> bool:
        """Wake backend (handles Render free-tier cold start) and sync server_ts."""
        code, body = self._request_raw("GET", "/api/health", timeout=timeout)
        if code != 200:
            print(f"[CLOUD] Health check failed (HTTP {code}): {body}", flush=True)
            return False
        try:
            parsed = json.loads(body)
            server_ts = int(parsed.get("server_ts", 0))
            if server_ts > 0:
                self.server_offset_s = server_ts - time.time()
                self.synced = True
                print(
                    f"[CLOUD] Connected to {self.base_url} | DB={parsed.get('database')} | status={parsed.get('status')}",
                    flush=True,
                )
                return True
        except Exception as exc:
            print(f"[CLOUD] Health JSON parse error: {exc}", flush=True)
        return False

    def signed_call(self, method: str, path: str, body: str = "", timeout: float = 15.0) -> tuple[int, str]:
        if not self.synced:
            self.sync_clock()
        ts = str(int(time.time() + self.server_offset_s))
        nonce = uuid.uuid4().hex
        canonical = f"{method.upper()}\n{path}\n{ts}\n{nonce}\n{body}"
        sig = hmac.new(self.device_secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "X-Device-ID": self.device_id,
            "X-Device-Timestamp": ts,
            "X-Device-Nonce": nonce,
            "X-Device-Signature": sig,
        }
        code, resp = self._request_raw(method, path, body=body, headers=headers, timeout=timeout)
        if code == 401 and "timestamp" in resp.lower():
            if self.sync_clock():
                ts = str(int(time.time() + self.server_offset_s))
                nonce = uuid.uuid4().hex
                canonical = f"{method.upper()}\n{path}\n{ts}\n{nonce}\n{body}"
                sig = hmac.new(
                    self.device_secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256
                ).hexdigest()
                headers["X-Device-Timestamp"] = ts
                headers["X-Device-Nonce"] = nonce
                headers["X-Device-Signature"] = sig
                code, resp = self._request_raw(method, path, body=body, headers=headers, timeout=timeout)
        return code, resp


def run_bridge(port: str, baud: int, base_url: str, device_id: str, device_secret: str) -> None:
    import serial

    if not device_secret or device_secret.startswith("replace-with"):
        print("[ERROR] Set DEFAULT_DEVICE_SECRET in .env before starting bridge.", file=sys.stderr)
        sys.exit(1)

    client = RenderBridgeClient(base_url, device_id, device_secret)
    print(f"[BRIDGE] Target backend: {base_url} | Device ID: {device_id}", flush=True)
    print("[BRIDGE] Waking Render backend / syncing UTC clock (up to 60s on cold start)...", flush=True)
    client.sync_clock(timeout=60.0)

    last_poll = 0.0
    last_work_type = "IDLE"
    last_work_id = ""
    sig_error_warned = False

    while True:
        target_port = detect_serial_port(port)
        ser = None
        try:
            print(f"[USB] Opening {target_port} @ {baud} baud...", flush=True)
            ser = serial.Serial(target_port, baud, timeout=0.25)
            # Clear boot noise and ask firmware to emit a fresh heartbeat right away
            time.sleep(0.3)
            ser.reset_input_buffer()
            ser.write(b"@@DG_PING\n")
            print(f"[USB] Linked to NodeMCU on {target_port}. Place finger or start scan on website!", flush=True)

            while True:
                raw_bytes = ser.readline()
                if raw_bytes:
                    line = raw_bytes.decode("utf-8", errors="replace").strip()
                    if line.startswith("@@DG:"):
                        frame_text = line[5:].strip()
                        try:
                            frame = json.loads(frame_text)
                        except json.JSONDecodeError:
                            continue
                        msg_type = frame.get("type")
                        data = frame.get("data")
                        if not isinstance(data, dict):
                            continue
                        body_str = json.dumps(data, separators=(",", ":"))

                        if msg_type == "heartbeat":
                            code, resp = client.signed_call("POST", "/api/device/heartbeat", body_str)
                            if code == 200:
                                sig_error_warned = False
                                print(
                                    f"[HEARTBEAT -> CLOUD OK] sensor={data.get('sensor_status')} "
                                    f"slots={data.get('occupied_slots')}",
                                    flush=True,
                                )
                            elif code == 401 and not sig_error_warned:
                                sig_error_warned = True
                                print(
                                    f"[AUTH ERROR HTTP 401] {resp} -> Ensure Render DEFAULT_DEVICE_SECRET matches .env",
                                    flush=True,
                                )
                            elif code != 200:
                                print(f"[HEARTBEAT ERROR HTTP {code}] {resp}", flush=True)

                        elif msg_type == "scan_status":
                            code, resp = client.signed_call("POST", "/api/device/scan-status", body_str)
                            print(
                                f"[SCAN_STATUS HTTP {code}] stage={data.get('scan_stage')} msg={data.get('scan_message')}",
                                flush=True,
                            )

                        elif msg_type == "fingerprint_event":
                            code, resp = client.signed_call("POST", "/api/device/fingerprint-event", body_str)
                            print(
                                f"[FINGER_EVENT HTTP {code}] finger_id={data.get('finger_id')} -> {resp}",
                                flush=True,
                            )
                            if code == 200:
                                ser.write((f"@@DG_EVENT_RESP:{resp}\n").encode("utf-8"))

                        elif msg_type == "enrollment_result":
                            code, resp = client.signed_call("POST", "/api/device/enrollment-result", body_str)
                            print(
                                f"[ENROLL_RESULT HTTP {code}] job={data.get('job_id')} status={data.get('status')} -> {resp}",
                                flush=True,
                            )
                    elif line:
                        print(f"[NODEMCU] {line}", flush=True)

                now = time.monotonic()
                if now - last_poll >= 1.2:
                    last_poll = now
                    code, work_text = client.signed_call("GET", "/api/device/pending-work")
                    if code == 200:
                        sig_error_warned = False
                        try:
                            w = json.loads(work_text)
                        except json.JSONDecodeError:
                            w = {}
                        wtype = str(w.get("work_type", "IDLE"))
                        wid = str(w.get("job_id") or w.get("challenge_id") or "")
                        # Send immediately when ENROLL/SCAN is active, or once when returning to IDLE
                        if wtype != "IDLE" or last_work_type != "IDLE":
                            if wtype != last_work_type or wid != last_work_id or wtype == "IDLE":
                                print(f"[CLOUD -> USB WORK] {work_text}", flush=True)
                            ser.write((f"@@DG_WORK:{work_text}\n").encode("utf-8"))
                            last_work_type = wtype
                            last_work_id = wid
                    elif code == 401 and not sig_error_warned:
                        sig_error_warned = True
                        print(
                            f"[AUTH ERROR HTTP 401] {work_text} -> Update Render DEFAULT_DEVICE_SECRET to match .env",
                            flush=True,
                        )
        except KeyboardInterrupt:
            print("\n[BRIDGE] Stopped by user.", flush=True)
            break
        except Exception as exc:
            print(f"[USB] {target_port} waiting/reconnecting ({exc})", flush=True)
            time.sleep(2.5)
        finally:
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass


def main() -> None:
    parser = argparse.ArgumentParser(description="DuoGuard USB-to-Render Cloud Bridge")
    parser.add_argument("--port", default=os.getenv("SERIAL_BRIDGE_PORT", "COM24"), help="Serial COM port (e.g. COM24)")
    parser.add_argument("--baud", type=int, default=115200, help="USB baud rate")
    parser.add_argument(
        "--url",
        default=os.getenv("RENDER_BACKEND_URL", DEFAULT_CLOUD_URL),
        help="Backend URL (default: https://duoguard-backend.onrender.com)",
    )
    args = parser.parse_args()

    device_id = os.getenv("DEFAULT_DEVICE_ID", "duoguard-locker-01").strip()
    device_secret = os.getenv("DEFAULT_DEVICE_SECRET", "").strip()
    run_bridge(args.port, args.baud, args.url, device_id, device_secret)


if __name__ == "__main__":
    main()
