# DuoGuard — Testing, Security Analysis & Deployment Report

## 1. Cybersecurity Threat Model & Controls

| Threat | Mitigation Implemented in DuoGuard | Verification |
| :--- | :--- | :--- |
| **Biometric Template Theft** | Templates stay inside AS608 flash; backend rejects `raw_image`/`template_data` fields with `400`. | `test_unknown_finger_and_security_protections` |
| **Coercer Sees Emergency Alert** | OLED displays neutral `"Scan Complete"`; login page shows neutral `"DENIED"` message; `/portal` remains `302` blocked. | `test_silent_duress_authentication_flow`, `test_stage9_dual_auth_and_legacy_id_rejection` |
| **Rogue / Spoofed IoT Device** | All `/api/device/*` routes require `HMAC-SHA256` signature using per-device secret in `.env`/DB. | `test_unknown_finger_and_security_protections` |
| **Request Replay Attack** | `X-Device-Timestamp` must be within `±300s` and `X-Device-Nonce` is single-use (`used_nonces` table). | `test_unknown_finger_and_security_protections`, `test_stale_timestamp_and_sql_injection_resilience` |
| **Duplicate Event Processing** | Unique `event_uuid` constraint (`409 Conflict`) + single-use `PENDING` challenge lock. | `test_unknown_finger_and_security_protections` |
| **Privilege Escalation (User → Admin)** | Separate `biometric_user` and `admin_id` session keys; normal biometric login returns `401` on all `/api/dashboard/*` & `/api/incidents` routes. | `test_privilege_separation_biometric_user_cannot_access_admin_apis` |
| **Brute Force / API Flood** | Sliding-window rate limiter (`429`) on `/api/admin/login`, `/api/challenges`, `/api/device/fingerprint-event`, `/api/settings/test-alert`. | `test_rate_limiting_enforced` |
| **SQL Injection & XSS** | Parameterized SQLite queries (`?`) across all routes; `escapeHtml()` in frontend JS; `HttpOnly` + `SameSite=Lax` cookies; `nosniff`, `DENY`, `no-store` headers. | `test_stale_timestamp_and_sql_injection_resilience`, `test_security_headers_and_cookie_flags` |

---

## 2. Observed Verification Results

### A. Live Physical Hardware Tests (`COM24` @ `115200` baud)
* **Stage 3 AS608 Diagnostics:** Verified `verifyPassword()`, `Capacity: 300`, `Security Level: 3`, `Packet Length: 128 bytes`, `Baud Rate: 57600`, `Enrolled Templates Stored: 4 / 300` on `RX=D6 (GPIO12) / TX=D5 (GPIO14)`.
* **Stage 4 Slot Audit:** Verified occupied slots `#2, #3, #6, #12` untouched; unused slots `#4` and `#5` selected.
* **Stage 5 OLED Test:** Verified I2C address `0x3C` on `SDA=D2 (GPIO4) / SCL=D1 (GPIO5)` and displayed all 6 status screens (`DuoGuard Starting...` → `Ready to Scan`).

### B. Automated Software & Integration Suite (`pytest -v`)
Command executed after final edits:
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
**Observed Result:** **`13 passed in 5.92s`** across:
* `tests/test_stage6_api.py` (5 tests — API, auth, duress, replay/dedup, rate limit)
* `tests/test_stage7_web.py` (1 test — public/protected web pages & redirects)
* `tests/test_stage9_dual_auth.py` (1 test — `#4` Normal, `#5` Duress, `#2` legacy rejection)
* `tests/test_stage10_notifications.py` (1 test — mocked SMTP Email & Telegram dispatch)
* `tests/test_stage11_integration.py` (1 test — real TCP/HTTP WSGI server end-to-end flow)
* `tests/test_stage12_security.py` (4 tests — security headers, privilege separation, stale timestamps, SQLi, secret redaction)

*(Note: Physical finger scans `#4`/`#5` and live ESP8266-over-Wi-Fi runs are ready to execute after setting 2.4 GHz Wi-Fi credentials in `DuoGuardConfig.h` and enrolling fingers `#4` and `#5`.)*

---

## 3. Deployment & Production Hardening Checklist

1. Generate fresh `SECRET_KEY`, `DEFAULT_ADMIN_PASSWORD`, and `DEFAULT_DEVICE_SECRET` in `.env` (never commit `.env` to Git).
2. Run behind a TLS reverse proxy (e.g., Nginx / Caddy / Cloudflare Tunnel) with `SESSION_COOKIE_SECURE=true` so browser cookies and ESP8266 traffic are encrypted in transit.
3. For Windows/Linux production serving, run [wsgi.py](wsgi.py) with a WSGI server (e.g. `waitress-serve --host=0.0.0.0 --port=5000 wsgi:application` or `gunicorn -w 2 -b 0.0.0.0:5000 wsgi:application`).
4. Restrict firewall access on port `5000` to your local trusted LAN subnet when running locally.

