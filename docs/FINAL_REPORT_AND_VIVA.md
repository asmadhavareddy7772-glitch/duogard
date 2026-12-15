# DuoGuard — Final-Year Project Documentation, Presentation & Viva Guide

## 1. Recommended Final-Year Project Report Outline

1. **Chapter 1 – Introduction:** Problem of coercion/forced biometric authentication; project objective; scope of DuoGuard.
2. **Chapter 2 – Literature & Existing Systems:** Traditional single-finger locks vs. PIN duress codes in ATMs/alarms; why silent biometric duress is safer.
3. **Chapter 3 – System Architecture & Hardware Design:** Block diagram, ESP8266 NodeMCU (`CH9102X`), AS608 optical sensor (`3.3V` UART), I2C OLED (`0x3C`), verified pin table.
4. **Chapter 4 – Software & Database Design:** Flask modular blueprints, 9-table SQLite schema, non-blocking Email/Telegram notifications, dark-navy Bootstrap SOC UI.
5. **Chapter 5 – Cybersecurity Implementation:** Zero-template server architecture, HMAC-SHA256 device authentication, anti-replay nonces, challenge TTLs, rate limiting, privilege separation.
6. **Chapter 6 – Testing & Results:** Hardware UART/I2C diagnostics, 13 automated pytest checks (including live HTTP socket integration & security tests), end-to-end demo scenarios.
7. **Chapter 7 – Conclusion & Future Scope:** HTTPS/TLS (`esp8266` v3.x BearSSL), multi-user multi-terminal fleet support, PostgreSQL migration.

---

## 2. Demonstration Presentation Outline (10 Slides)

1. **Title Slide:** DuoGuard — Dual-Fingerprint Authentication & Silent Cybersecurity Alert System
2. **Problem Statement:** What happens when an authorized user is forced to unlock a system?
3. **Proposed Solution:** Dual-role fingerprints (`#4` Normal vs. `#5` Silent Duress)
4. **Hardware Architecture & Pinout:** NodeMCU + AS608 + OLED (`D6/D5` UART, `D2/D1` I2C)
5. **Software & Database Architecture:** 4-layer stack + 9 SQLite tables (zero raw biometric storage)
6. **Security Design:** HMAC-SHA256 signing, nonces, short-lived challenges, silent UI concealment
7. **Live Demo Flow 1 (Normal):** Web challenge → Scan `#4` → OLED `Access Granted` → `/portal`
8. **Live Demo Flow 2 (Duress):** Web challenge → Scan `#5` → OLED `Scan Complete` → Silent Email/Telegram + `/admin/incidents`
9. **SOC Dashboard Showcase:** Real-time stats, device monitor, audit trail, incident review
10. **Testing Summary & Future Enhancements:** 13 automated checks + TLS/multi-device roadmap

---

## 3. Viva Questions & Answers (Beginner-Friendly)

1. **Q: Why use two fingerprints instead of one?**  
   **A:** Fingerprint #1 (`#4`) performs normal authentication, while Fingerprint #2 (`#5`) acts as a covert duress signal that denies privileged access and silently alerts security without alarming an attacker.

2. **Q: Are raw fingerprint images or templates ever sent to or stored on the Flask server?**  
   **A:** No. The AS608 sensor extracts and stores templates internally inside its own flash memory. The ESP8266 only sends the matched slot ID (`#4` or `#5`) and confidence score, and the backend explicitly rejects any payload containing raw template/image fields.

3. **Q: Why doesn't the OLED display show "DURESS DETECTED"?**  
   **A:** Displaying an emergency warning on the screen or website would immediately alert an attacker watching the victim. DuoGuard displays a calm, neutral `"Scan Complete"` on the OLED and `"Verification could not be completed"` on the login page.

4. **Q: How do you prevent an attacker on the same Wi-Fi from sending fake fingerprint events to Flask?**  
   **A:** Every ESP8266 request is signed with `HMAC-SHA256` using a device-specific secret (`X-Device-Signature`), includes a UTC timestamp (`±300s` window), and uses a unique single-use `X-Device-Nonce` stored in `used_nonces` to block replay attacks.

5. **Q: What happens if the same HTTP request is accidentally sent twice?**  
   **A:** Two layers block it: first, `used_nonces` blocks replaying the same signed request (`401`), and second, `event_uuid` has a `UNIQUE` database constraint (`409 Conflict`) and challenges can only transition out of `PENDING` once.

6. **Q: Why did you create a short-lived challenge before scanning?**  
   **A:** A 60-second challenge binds a physical scan to an active browser login session, preventing old or unrequested scans from logging anyone in.

7. **Q: How does the ESP8266 get the accurate UTC time required for HMAC timestamp validation?**  
   **A:** On startup, the ESP8266 fetches `server_ts` from Flask's `GET /api/health` endpoint and tracks elapsed `millis()`, so it stays synchronized even on an offline hotspot without internet NTP access.

8. **Q: Why does the ESP8266 use `SoftwareSerial` on `D6`/`D5` instead of `TX`/`RX`?**  
   **A:** The hardware `TX`/`RX` (`UART0`) pins are shared with the USB-to-Serial chip (`CH9102X`) used for programming and Serial Monitor debugging. Using `D6` (`GPIO12`) and `D5` (`GPIO14`) keeps USB debugging clean and prevents upload conflicts.

9. **Q: What issue did you discover on `esp8266` core `2.0.0` `SoftwareSerial` and how did you solve it?**  
   **A:** Because the legacy 2.0.0 `SoftwareSerial` ISR is not in IRAM, the first byte of each AS608 reply shifted from `0xEF` to `0xF7`. Wrapping `SoftwareSerial` in `DuoGuardFingerStream` restored `0xF7 → 0xEF` (when followed by `0x01`) without modifying any library or core files.

10. **Q: Why does DuoGuard send Email/Telegram alerts in a background thread?**  
    **A:** Network calls to SMTP/Telegram can take several seconds. Running them in a background thread keeps the ESP8266 and login page response instantaneous (<50ms) with no suspicious lag.

11. **Q: What happens if someone scans an unregistered finger or a legacy template (`#2`, `#3`, `#6`, `#12`)?**  
    **A:** Only active IDs mapped in `finger_roles` (`#4` Normal, `#5` Duress) are recognized as DuoGuard roles. Unregistered scans (`-1`) and unmapped IDs are classified as `UNKNOWN` (`DENY`) and logged under failed attempts.

12. **Q: How is the admin dashboard protected from a normal biometric user?**  
    **A:** Normal biometric login sets `session["biometric_user"]`, whereas admin routes require `session["admin_id"]`. Even an authenticated normal user gets `401` on all admin APIs.

13. **Q: How did you prevent SQL injection in Flask?**  
    **A:** Every SQLite query uses parameterized `?` placeholders rather than string formatting, tested explicitly against SQL injection payloads.

14. **Q: Why did the OLED use I2C (`D2`/`D1`)?**  
    **A:** I2C only requires two data pins (`SDA` on `D2`, `SCL` on `D1`) to address the OLED at `0x3C`, leaving other GPIOs free for the fingerprint sensor.

15. **Q: How would you deploy DuoGuard safely outside a local lab?**  
    **A:** Serve Flask via `wsgi.py` behind an HTTPS reverse proxy (Nginx/Caddy) with `SESSION_COOKIE_SECURE=true`, upgrade ESP8266 core to `3.x` for TLS (`WiFiClientSecure`), rotate `.env` secrets, and move SQLite to PostgreSQL if scaling to multiple terminals.

