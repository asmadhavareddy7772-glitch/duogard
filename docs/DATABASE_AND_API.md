# DuoGuard — SQLite Database & REST API Reference

## 1. SQLite Schema (`instance/duoguard.db`)

*(No table stores raw fingerprint images or biometric templates.)*

| Table | Purpose | Key Columns |
| :--- | :--- | :--- |
| `admins` | SOC administrator accounts | `id`, `username` (UNIQUE), `password_hash`, `full_name`, `created_at` |
| `devices` | Registered ESP8266 terminals & health | `device_id` (UNIQUE), `device_name`, `device_secret`, `firmware_version`, `ip_address`, `sensor_status`, `oled_status`, `last_seen_ts` |
| `finger_roles` | Maps sensor slot IDs to roles | `(device_id, finger_id)` UNIQUE, `role` (`NORMAL` \| `DURESS`), `label`, `is_active` |
| `login_challenges` | Short-lived 60s login challenges | `challenge_id` (PK), `device_id`, `status` (`PENDING` \| `AUTHENTICATED` \| `DENIED` \| `EXPIRED`), `decision`, `matched_role`, `expires_ts` |
| `auth_events` | Immutable authentication log | `id`, `event_uuid` (UNIQUE), `challenge_id`, `device_id`, `finger_id`, `auth_type`, `decision`, `confidence`, `client_ip`, `created_at` |
| `duress_incidents` | Silent duress emergency records | `id`, `event_id` (UNIQUE), `severity`, `status` (`OPEN` \| `ACKNOWLEDGED` \| `RESOLVED`), `alert_channel_status`, `acknowledged_by`, `acknowledgement_note` |
| `used_nonces` | Anti-replay nonce store | `nonce_key` (`device_id:nonce` PK), `expires_ts` |
| `audit_logs` | Security traceability log | `id`, `actor_type`, `actor_id`, `action`, `target`, `details`, `ip_address`, `created_at` |
| `system_settings` | Configurable runtime parameters | `key` (PK), `value`, `updated_at` |

---

## 2. Device HMAC-SHA256 Authentication Specification

Every request to `/api/device/*` must include 4 headers:

* `X-Device-ID`: e.g. `duoguard-nodemcu-01`
* `X-Device-Timestamp`: Current UTC Unix epoch seconds (must be within `±300s` of server UTC)
* `X-Device-Nonce`: Unique 8–128 char string per request (single-use)
* `X-Device-Signature`: Lowercase hex `HMAC-SHA256(device_secret, canonical_string)`

Canonical string format (newline-separated):
```text
<METHOD>\n<PATH>\n<TIMESTAMP>\n<NONCE>\n<RAW_BODY>
```

---

## 3. REST API Endpoints

### Public & Biometric Challenge APIs
| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/health` | Public | Health check & UTC `server_ts` for ESP8266 clock sync |
| `POST` | `/api/challenges` | Public (Rate-limited) | Creates 60s one-time biometric challenge |
| `GET` | `/api/challenges/<id>` | Public | Polls challenge result (never leaks duress) |
| `GET` | `/api/user/session` | User session | Confirms active Normal biometric session |
| `POST` | `/api/user/logout` | User session | Signs out Normal biometric user |

### IoT Device APIs
| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/device/pending-challenge` | Device HMAC | Checks if a `PENDING` challenge is active |
| `POST` | `/api/device/heartbeat` | Device HMAC | Updates device `ONLINE` telemetry |
| `POST` | `/api/device/fingerprint-event` | Device HMAC (Rate-limited) | Submits `{challenge_id, finger_id, confidence, event_uuid}` |

### Administrator & SOC APIs
| Method | Endpoint | Auth | Description |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/admin/login` | Public (Rate-limited) | Verifies admin credentials & sets `HttpOnly` cookie |
| `POST` | `/api/admin/logout` | Admin session | Terminates admin session |
| `GET` | `/api/admin/me` | Admin session | Returns current admin profile |
| `GET` | `/api/dashboard/stats` | Admin session | Aggregated KPIs + 10 recent events |
| `GET` | `/api/events` | Admin session | Filterable event history (`auth_type`, `decision`, `search`) |
| `GET` | `/api/incidents` | Admin session | Lists duress incidents (`status` filter) |
| `POST` | `/api/incidents/<id>/acknowledge` | Admin session | Marks incident `ACKNOWLEDGED` / `RESOLVED` with notes |
| `GET` | `/api/devices` | Admin session | Lists device statuses (secrets omitted) |
| `GET` | `/api/audit-logs` | Admin session | Lists security audit entries |
| `GET` / `PUT` | `/api/settings` | Admin session | View/update finger slot mappings, TTLs & alert toggles |
| `POST` | `/api/settings/test-alert` | Admin session (Rate-limited) | Triggers a test Email/Telegram alert |

