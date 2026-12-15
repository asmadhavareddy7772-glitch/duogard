# DuoGuard — Smart Fingerprint Locker with Silent Duress Alert System

**DuoGuard** is a full-stack IoT + cybersecurity smart locker application combining an **ESP8266 NodeMCU**, **AS608 optical fingerprint sensor**, **I2C OLED display**, **React.js frontend**, **Python Flask REST API**, and **SQLite / PostgreSQL** database.

---

## Core Capabilities

* **Two Separate Fingerprint Registration Portals:**
  * **Login 1 (`Normal Registration`):** Authorized administrators add multiple users, inspect AS608 capacity and free/occupied slots, remotely queue two-scan enrollment, and enable/disable/remove Normal fingerprints.
  * **Login 2 (`Secret Duress Registration`):** Isolated administrator login for registering and managing covert Duress fingerprints. Secret fingerprints can never unlock the locker and are never exposed on public screens.
* **Normal Locker Unlocking:** Verified backend authorization triggers `lock_command: "UNLOCK"`, pulses the optional `D7` relay/solenoid output, displays `ACCESS GRANTED` on the OLED, and plays a 3D smart locker opening animation on the web UI.
* **Silent Duress Protection:** Keeps the locker locked (`KEEP_LOCKED`), shows a calm neutral status on both the OLED and web UI, applies duplicate-alert cooldown, resolves verified location (`Browser GPS` or `Fixed Site Coordinates` or `LOCATION UNAVAILABLE`), and dispatches **SMS (`+919441282219`)** and **Email (`resivedalertinformation@gmail.com`)** alerts with a Google Maps link.
* **SOC Admin Console:** Live metrics, filterable authentication history, duress incident management with SMS/Email delivery logs, device health monitor, system settings, and immutable audit logs.

---

## Directory Structure

```text
FINGER/
├── frontend/                   # React.js + Vite + Bootstrap 5 SPA (GitHub Pages ready)
├── backend/                    # Modular Flask + SQLAlchemy REST API (SQLite dev / PostgreSQL prod)
│   ├── app.py
│   ├── config/settings.py
│   ├── models/__init__.py
│   ├── routes/
│   ├── services/
│   ├── tests/
│   └── requirements.txt
├── firmware/
│   ├── DuoGuard_Main/          # ESP8266 Wi-Fi + HMAC + remote enrollment + lock control
│   ├── DuoGuard_Enrollment/    # Standalone USB Serial enrollment helper
│   └── DuoGuard_Identification/# Standalone USB Serial identification test
├── database/
│   ├── schema.sql
│   └── init_db.py
├── docs/
│   ├── ARCHITECTURE_AND_WIRING.md
│   ├── DATABASE_AND_API.md
│   ├── DEPLOYMENT.md
│   ├── TESTING_AND_SECURITY_REPORT.md
│   └── FINAL_REPORT_AND_VIVA.md
├── .github/workflows/deploy-frontend.yml
├── render.yaml
├── .env.example
└── .gitignore
```

---

## Local Quick Start

### 1. Backend (Flask + SQLite)
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe database\init_db.py
.\.venv\Scripts\python.exe -m backend.app
```

### 2. Frontend (React + Vite)
```powershell
cd frontend
npm install
Copy-Item .env.example .env
npm run dev
```

### 3. Hardware Firmware (`firmware/DuoGuard_Main`)
1. Open [firmware/DuoGuard_Main/DuoGuardConfig.h](firmware/DuoGuard_Main/DuoGuardConfig.h).
2. Set your 2.4 GHz Wi-Fi credentials, local Flask IPv4 (`FLASK_HOST`), and matching `DEVICE_SECRET`.
3. Upload `DuoGuard_Main.ino` to `NodeMCU 1.0 (ESP-12E Module)` at `115200` upload speed.

### 4. Automated Verification Tests
```powershell
.\.venv\Scripts\python.exe -m pytest backend\tests -v
cd frontend; npm run build
```

---

## Deployment

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for **GitHub Pages** (React static frontend) + **Render** (Flask + PostgreSQL backend) instructions and free-tier limitations.
