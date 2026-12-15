# DuoGuard — System Architecture & Hardware Wiring

## 1. End-to-End System Architecture

```mermaid
flowchart LR
    subgraph HW["Hardware Layer (ESP8266 NodeMCU)"]
        FP["AS608 Optical Sensor\n(D6 RX / D5 TX @ 57600)"]
        MCU["NodeMCU ESP8266\n(CH9102X / 3.3V Logic)"]
        OLED["I2C OLED 0x3C\n(D2 SDA / D1 SCL)"]
        FP -->|"Local Match ID #4 / #5 / -1"| MCU
        MCU -->|"Neutral Status Text"| OLED
    end

    subgraph API["Flask Backend (Python)"]
        CH["Challenge Engine\n(/api/challenges)"]
        HMAC["HMAC-SHA256 + Replay Guard\n(/api/device/*)"]
        SOC["Admin & SOC APIs\n(/api/dashboard/*)"]
        NOTIF["Background Notifier\n(SMTP Email / Telegram)"]
    end

    DB[("SQLite DB\ninstance/duoguard.db")]
    UI["Web Browser\n(Login UI + Admin SOC)"]

    UI <-->|"Create & Poll Challenge"| CH
    MCU <-->|"Signed HTTPS/HTTP + Nonce"| HMAC
    HMAC -->|"Save Events & Incidents"| DB
    HMAC -->|"Async on Duress #5"| NOTIF
    CH <--> DB
    SOC <--> DB
    UI <-->|"Admin Session"| SOC
```

---

## 2. Verified Hardware Wiring Table

| Hardware Component | Component Pin | Wire Color (Observed) | NodeMCU Pin | ESP8266 GPIO | Verified Spec |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **AS608 Optical Sensor** | Pin 1 (VCC) | Red | `3V3` | Power | 3.3V supply |
| **AS608 Optical Sensor** | Pin 2 (GND) | Black → Grey | `GND` | Ground | Common GND |
| **AS608 Optical Sensor** | Pin 3 / 4 (TX) | Green / Yellow | `D6` | `GPIO12` | `SoftwareSerial RX` @ 57600 |
| **AS608 Optical Sensor** | Pin 4 / 3 (RX) | Yellow / Green | `D5` | `GPIO14` | `SoftwareSerial TX` @ 57600 |
| **I2C OLED Display** | `GND` | — | `GND` | Ground | Common GND |
| **I2C OLED Display** | `VDD` | — | `3V3` / `Vin` | Power | 3.3V compatible |
| **I2C OLED Display** | `SCK` (`SCL`) | Blue | `D1` | `GPIO5` | Hardware I2C Clock |
| **I2C OLED Display** | `SDA` | Purple | `D2` | `GPIO4` | Hardware I2C Data (`0x3C`) |

> **Safety Notes:**
> * ESP8266 GPIOs are strictly **3.3V logic**. Never apply 5V directly to `D5`, `D6`, `D1`, or `D2`.
> * Do not connect an external DC barrel-jack adapter while debugging via USB (`COM24`).
> * Sensor slots `#2`, `#3`, `#6`, and `#12` held pre-existing templates and were left untouched; DuoGuard uses `#4` (Normal) and `#5` (Duress).

---

## 3. Authentication Sequence Workflows

### A. Normal Authentication (`ID #4`)
1. User clicks **Start Fingerprint Login** on `/` → `POST /api/challenges` creates a 60s `PENDING` challenge.
2. NodeMCU polls `GET /api/device/pending-challenge` → OLED shows `Ready to Scan`.
3. User scans Finger `#4` → AS608 matches `#4` locally → NodeMCU sends HMAC-signed `POST /api/device/fingerprint-event`.
4. Flask verifies signature, nonce, challenge, and `finger_roles` (`NORMAL`) → sets `AUTHENTICATED`, returns `oled_message: "Access Granted"`.
5. Browser poll (`GET /api/challenges/<id>`) grants `session["biometric_user"]` and redirects to `/portal`.

### B. Silent Duress Authentication (`ID #5`)
1. User clicks **Start Fingerprint Login** → NodeMCU shows `Ready to Scan`.
2. User under pressure scans Finger `#5` → AS608 matches `#5` → NodeMCU sends signed event to Flask.
3. Flask classifies `#5` as `DURESS` → denies normal access (`DENY_NORMAL_ACCESS`), inserts `CRITICAL` `OPEN` incident in `duress_incidents`, triggers background Email/Telegram alerts, and returns calm `oled_message: "Scan Complete"`.
4. Browser poll receives neutral `DENIED` message (`"Verification could not be completed. Please try again."`) and `/portal` stays blocked (`302`).

### C. Unknown / Unregistered Finger (`-1` or non-DuoGuard ID)
1. AS608 returns `FINGERPRINT_NOTFOUND` (sent as `finger_id: -1`) or a non-mapped ID.
2. Flask classifies as `UNKNOWN` (`DENY`), returns `oled_message: "Access Denied"`, and increments `failed_attempts`.

