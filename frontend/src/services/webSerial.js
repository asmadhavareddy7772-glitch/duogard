// Browser Web Serial singleton for DuoGuard USB JSON-lines communication (115200 baud, no Wi-Fi).
import { apiRequest } from "./api";

const STORAGE_NAMES_KEY = "dg_offline_names";
const STORAGE_EVENTS_KEY = "dg_offline_events";
const STORAGE_INCIDENTS_KEY = "dg_offline_incidents";

function loadJson(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function saveJson(key, val) {
  try {
    localStorage.setItem(key, JSON.stringify(val));
  } catch {
    // ignore storage quota errors
  }
}

class DuoGuardWebSerial {
  constructor() {
    this.port = null;
    this.reader = null;
    this.writer = null;
    this.connected = false;
    this.connecting = false;
    this.error = "";
    this.deviceState = "DISCONNECTED";
    this.deviceMessage = "Not connected to NodeMCU USB";
    this.status = {
      sensor_connected: false,
      capacity: 300,
      occupied: [],
      normal_slots: [],
      secret_slots: [],
      counts: { normal: 0, secret: 0, invalid: 0 },
    };
    this.scanStage = "DISCONNECTED";
    this.lastScanResult = null;
    this.enrollProgress = null;
    this.enrollResult = null;
    this.lastTestEvent = null;
    this.serialLines = [];
    this.slotNames = loadJson(STORAGE_NAMES_KEY, {});
    this.events = loadJson(STORAGE_EVENTS_KEY, []);
    this.incidents = loadJson(STORAGE_INCIDENTS_KEY, []);
    this.listeners = new Set();
    this._readLoopActive = false;
    this._lastOutcomeAt = 0;

    if (typeof navigator !== "undefined" && navigator.serial) {
      navigator.serial.addEventListener("disconnect", (ev) => {
        if (this.port && ev.target === this.port) {
          this.handleUnexpectedDisconnect("USB cable unplugged or COM port disconnected.");
        }
      });
    }
  }

  isSupported() {
    return typeof navigator !== "undefined" && "serial" in navigator;
  }

  subscribe(fn) {
    this.listeners.add(fn);
    fn(this.getSnapshot());
    return () => this.listeners.delete(fn);
  }

  notify() {
    const snap = this.getSnapshot();
    console.debug("[DuoGuard USB] React state updated:", snap.deviceState, snap.deviceMessage);
    this.listeners.forEach((fn) => fn(snap));
  }

  setSlotName(fingerId, name) {
    this.slotNames = { ...this.slotNames, [String(fingerId)]: name };
    saveJson(STORAGE_NAMES_KEY, this.slotNames);
    this.notify();
  }

  appendEvent(ev) {
    this.events = [ev, ...this.events].slice(0, 100);
    saveJson(STORAGE_EVENTS_KEY, this.events);
  }

  appendIncident(inc) {
    this.incidents = [inc, ...this.incidents].slice(0, 100);
    saveJson(STORAGE_INCIDENTS_KEY, this.incidents);
  }

  getSnapshot() {
    return {
      supported: this.isSupported(),
      connected: this.connected,
      connecting: this.connecting,
      error: this.error,
      deviceState: this.deviceState,
      deviceMessage: this.deviceMessage,
      status: this.status,
      scanStage: this.scanStage,
      lastScanResult: this.lastScanResult,
      enrollProgress: this.enrollProgress,
      enrollResult: this.enrollResult,
      lastTestEvent: this.lastTestEvent,
      serialLines: this.serialLines,
      slotNames: this.slotNames,
      events: this.events,
      incidents: this.incidents,
    };
  }

  async connect() {
    if (!this.isSupported()) {
      this.error = "Web Serial is not supported in this browser. Open this app in Chrome or Edge.";
      this.notify();
      return false;
    }
    if (this.connected) return true;

    this.error = "";
    this.connecting = true;
    this.notify();

    try {
      const port = await navigator.serial.requestPort();
      if (!port.readable || !port.writable) {
        await port.open({ baudRate: 115200 });
      }
      try {
        await port.setSignals({ dataTerminalReady: false, requestToSend: false });
      } catch {
        // Not all adapters support setSignals
      }

      this.port = port;
      this.writer = port.writable.getWriter();
      this.connected = true;
      this.connecting = false;
      this.deviceState = "CONNECTED";
      this.scanStage = "CONNECTED";
      this.deviceMessage = "USB connected at 115200 baud — checking AS608 sensor...";
      console.debug("[DuoGuard USB] USB connection established (115200 baud)");
      this.notify();

      this._startReadLoop();
      setTimeout(() => {
        if (this.connected) this.sendCommand("STATUS");
      }, 300);
      return true;
    } catch (err) {
      this.connecting = false;
      this.connected = false;
      this.deviceState = "DISCONNECTED";
      this.scanStage = "DISCONNECTED";
      this.error = err?.message || "Could not open NodeMCU COM port. Close Arduino Serial Monitor if open.";
      this.notify();
      return false;
    }
  }

  async disconnect() {
    this._readLoopActive = false;
    try {
      if (this.reader) await this.reader.cancel();
    } catch {
      // ignore
    }
    try {
      if (this.writer) {
        this.writer.releaseLock();
        this.writer = null;
      }
    } catch {
      // ignore
    }
    try {
      if (this.port) {
        await this.port.close();
        this.port = null;
      }
    } catch {
      // ignore
    }
    this.connected = false;
    this.deviceState = "DISCONNECTED";
    this.scanStage = "DISCONNECTED";
    this.deviceMessage = "USB disconnected";
    this.status = { ...this.status, sensor_connected: false };
    this.notify();
  }

  handleUnexpectedDisconnect(msg) {
    this._readLoopActive = false;
    this.port = null;
    this.reader = null;
    this.writer = null;
    this.connected = false;
    this.deviceState = "DISCONNECTED";
    this.scanStage = "DISCONNECTED";
    this.deviceMessage = msg;
    this.error = msg;
    this.status = { ...this.status, sensor_connected: false };
    this.notify();
  }

  async sendCommand(cmd) {
    if (!this.connected || !this.writer) return false;
    try {
      const encoded = new TextEncoder().encode(`${cmd.trim()}\n`);
      await this.writer.write(encoded);
      console.debug("[DuoGuard USB] Sent command:", cmd.trim());
      return true;
    } catch (err) {
      this.handleUnexpectedDisconnect(err?.message || "USB write error.");
      return false;
    }
  }

  async _startReadLoop() {
    if (!this.port?.readable) return;
    this._readLoopActive = true;
    const decoder = new TextDecoder();
    let buffer = "";
    this.reader = this.port.readable.getReader();

    try {
      while (this._readLoopActive) {
        const { value, done } = await this.reader.read();
        if (done) break;
        if (value) {
          const chunk = decoder.decode(value, { stream: true });
          console.debug("[DuoGuard USB] Raw serial data received:", chunk);
          buffer += chunk;
          const lines = buffer.split(/\r?\n/);
          buffer = lines.pop() || "";
          for (const raw of lines) {
            const line = raw.trim();
            if (line) this._handleLine(line);
          }
        }
      }
    } catch (err) {
      if (this._readLoopActive) {
        this.handleUnexpectedDisconnect(err?.message || "USB serial connection lost.");
      }
    } finally {
      try {
        this.reader?.releaseLock();
      } catch {
        // ignore
      }
      this.reader = null;
    }
  }

  _handleLine(line) {
    this.serialLines = [line, ...this.serialLines].slice(0, 40);

    // Support both pure JSON-lines (`{"event":...}`) and legacy `@@DGO:{...}` frames
    const jsonText = line.startsWith("@@DGO:") ? line.slice(6).trim() : line;
    if (!jsonText.startsWith("{")) {
      return;
    }

    console.debug("[DuoGuard USB] Complete JSON line received:", jsonText);
    let msg;
    try {
      msg = JSON.parse(jsonText);
    } catch {
      return;
    }
    console.debug("[DuoGuard USB] JSON parsed successfully:", msg);

    if (msg.event) {
      this._handleJsonEvent(msg);
    } else if (msg.type) {
      this._handleLegacyEvent(msg);
    }
    this.notify();
  }

  _handleJsonEvent(msg) {
    const ev = String(msg.event || "").toUpperCase();
    const nowIso = new Date().toISOString();

    switch (ev) {
      case "SENSOR_INITIALIZING":
        this.deviceState = "SENSOR_INITIALIZING";
        this.scanStage = "SENSOR_INITIALIZING";
        this.deviceMessage = "Initializing AS608 fingerprint sensor...";
        break;

      case "SENSOR_CONNECTED":
        this.status = {
          sensor_connected: true,
          capacity: msg.capacity ?? this.status.capacity ?? 300,
          occupied: Array.isArray(msg.occupied) ? msg.occupied : this.status.occupied,
          normal_slots: Array.isArray(msg.normal_slots) ? msg.normal_slots : this.status.normal_slots,
          secret_slots: Array.isArray(msg.secret_slots) ? msg.secret_slots : this.status.secret_slots,
          counts: msg.counts || this.status.counts,
        };
        if (this.deviceState === "CONNECTED" || this.deviceState === "SENSOR_INITIALIZING" || this.deviceState === "SENSOR_ERROR") {
          this.deviceState = "WAITING_FOR_FINGER";
          this.scanStage = "WAITING_FOR_FINGER";
          this.deviceMessage = "AS608 ready — waiting for finger";
        }
        apiRequest("/api/challenges/usb-telemetry", {
          method: "POST",
          body: {
            device_id: "duoguard-locker-01",
            sensor_connected: true,
            sensor_capacity: this.status.capacity,
            occupied_slots: this.status.occupied,
          },
        }).catch(() => {});
        break;

      case "SENSOR_ERROR":
      case "SENSOR_DISCONNECTED":
        this.status = { ...this.status, sensor_connected: false };
        this.deviceState = "SENSOR_ERROR";
        this.scanStage = "SENSOR_ERROR";
        this.deviceMessage = msg.message || "AS608 communication error (check D6/D5/3.3V/GND)";
        apiRequest("/api/challenges/usb-telemetry", {
          method: "POST",
          body: {
            device_id: "duoguard-locker-01",
            sensor_connected: false,
            sensor_detail: this.deviceMessage,
          },
        }).catch(() => {});
        break;

      case "WAITING_FOR_FINGER":
        if (this.status.sensor_connected && Date.now() - this._lastOutcomeAt > 3000) {
          this.deviceState = "WAITING_FOR_FINGER";
          this.scanStage = "WAITING_FOR_FINGER";
          this.deviceMessage = "Waiting for finger on AS608 sensor...";
        }
        break;

      case "FINGER_DETECTED":
        this.deviceState = "FINGER_DETECTED";
        this.scanStage = "FINGER_DETECTED";
        this.deviceMessage = "Finger detected!";
        break;

      case "CAPTURING":
        this.deviceState = "CAPTURING";
        this.scanStage = "CAPTURING";
        this.deviceMessage = "Capturing fingerprint image...";
        break;

      case "CAPTURE_SUCCESS":
        this.deviceState = "CAPTURING";
        this.deviceMessage = "Fingerprint captured — processing...";
        break;

      case "CAPTURE_FAILED":
        this.deviceState = "WAITING_FOR_FINGER";
        this.scanStage = "WAITING_FOR_FINGER";
        this.deviceMessage = msg.message || "Unclear print — place finger flat";
        break;

      case "VERIFYING":
        this.deviceState = "VERIFYING";
        this.scanStage = "VERIFYING";
        this.deviceMessage = "Verifying fingerprint against AS608 templates...";
        break;

      case "FINGER_MATCHED": {
        const fid = msg.finger_id;
        const role = String(msg.role || (this.status.secret_slots.includes(fid) ? "SECRET" : this.status.normal_slots.includes(fid) ? "NORMAL" : "UNASSIGNED")).toUpperCase();
        const unlocked = Boolean(msg.unlocked ?? (role === "NORMAL"));
        const matchedName = fid && this.slotNames[String(fid)] ? this.slotNames[String(fid)] : `Slot #${fid}`;

        this._lastOutcomeAt = Date.now();
        this.deviceState = "FINGER_MATCHED";
        this.scanStage = "FINGER_MATCHED";
        this.deviceMessage = unlocked ? `Access granted (${matchedName})` : `Matched Slot #${fid}`;
        this.lastScanResult = {
          result: role,
          finger_id: fid,
          confidence: msg.confidence ?? 0,
          unlocked,
          event_uuid: `usb-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`,
          user_name: matchedName,
          headline: unlocked ? "ACCESS GRANTED" : "DUOGUARD",
          message: unlocked
            ? `Fingerprint recognized. Welcome, ${matchedName}.`
            : role === "UNASSIGNED"
            ? `Matched Slot #${fid} (checking backend registry...).`
            : "Verification incomplete. Please try again.",
          ts: Date.now(),
          created_at: nowIso,
        };

        if (role === "SECRET") {
          this.appendEvent({
            id: Date.now(),
            user_identifier: matchedName,
            finger_id: fid,
            auth_type: "DURESS",
            result: "DENIED_SILENT_DURESS",
            lock_authorized: false,
            device_name: "DuoGuard Offline USB",
            created_at: nowIso,
          });
          this.appendIncident({
            id: Date.now(),
            incident_code: `OFFLINE-INC-${this.incidents.length + 1}`,
            device_id: "duoguard-offline-usb",
            finger_id: fid,
            maps_url: "",
            sms_status: "OFFLINE",
            email_status: "OFFLINE",
            review_status: "NEW",
            created_at: nowIso,
            note: "Silent duress slot detected over offline USB.",
          });
        } else {
          this.appendEvent({
            id: Date.now(),
            user_identifier: matchedName,
            finger_id: fid,
            auth_type: role === "NORMAL" ? "NORMAL" : "UNKNOWN",
            result: unlocked ? "ACCESS_GRANTED" : "UNASSIGNED_SLOT",
            lock_authorized: unlocked,
            device_name: "DuoGuard Offline USB",
            created_at: nowIso,
          });
        }
        break;
      }

      case "UNKNOWN_FINGER":
        this._lastOutcomeAt = Date.now();
        this.deviceState = "UNKNOWN_FINGER";
        this.scanStage = "UNKNOWN_FINGER";
        this.deviceMessage = msg.message || "Invalid Fingerprint (not registered)";
        this.lastScanResult = {
          result: "INVALID",
          finger_id: -1,
          confidence: 0,
          unlocked: false,
          event_uuid: `usb-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`,
          headline: "INVALID FINGERPRINT",
          message: "Invalid Fingerprint",
          ts: Date.now(),
          created_at: nowIso,
        };
        this.appendEvent({
          id: Date.now(),
          user_identifier: "Unregistered",
          finger_id: -1,
          auth_type: "UNKNOWN",
          result: "INVALID_FINGERPRINT",
          lock_authorized: false,
          device_name: "DuoGuard Offline USB",
          created_at: nowIso,
        });
        break;

      case "ENROLL_ACK":
        this.deviceState = "ENROLLMENT_STEP_1";
        this.enrollResult = null;
        this.enrollProgress = {
          finger_id: msg.finger_id,
          role: msg.role || "NORMAL",
          step: "ENROLLMENT_STEP_1",
          message: `Starting enrollment for Slot #${msg.finger_id}...`,
        };
        this.deviceMessage = `Enrollment acknowledged for Slot #${msg.finger_id}`;
        break;

      case "ENROLL_PROGRESS": {
        const step = String(msg.step || "ENROLLMENT_STEP_1").toUpperCase();
        this.deviceState = step;
        this.scanStage = step;
        this.enrollResult = null;
        this.enrollProgress = {
          finger_id: msg.finger_id,
          role: msg.role || "NORMAL",
          step,
          message: msg.message || step,
        };
        this.deviceMessage = msg.message || step;
        break;
      }

      case "ENROLL_SUCCESS":
        this._lastOutcomeAt = Date.now();
        this.deviceState = "ENROLL_SUCCESS";
        this.scanStage = "ENROLL_SUCCESS";
        this.enrollProgress = null;
        this.enrollResult = {
          ok: true,
          finger_id: msg.finger_id,
          role: msg.role || "NORMAL",
          message: `Slot #${msg.finger_id} enrolled and verified inside AS608 sensor.`,
          ts: Date.now(),
        };
        this.deviceMessage = `Enrollment succeeded (Slot #${msg.finger_id})`;
        break;

      case "ENROLL_FAILED":
        this._lastOutcomeAt = Date.now();
        this.deviceState = "ENROLL_FAILED";
        this.scanStage = "ENROLL_FAILED";
        this.enrollProgress = null;
        this.enrollResult = {
          ok: false,
          finger_id: msg.finger_id || 0,
          role: msg.role || "NORMAL",
          error: msg.message || "Enrollment failed.",
          ts: Date.now(),
        };
        this.deviceMessage = msg.message || "Enrollment failed.";
        break;

      case "TEST_EVENT":
        this.lastTestEvent = { ...msg, ts: Date.now() };
        this.deviceMessage = msg.message || "TEST_EVENT received";
        break;

      default:
        break;
    }
  }

  _handleLegacyEvent(msg) {
    const nowIso = new Date().toISOString();
    if (msg.type === "status") {
      this.status = {
        sensor_connected: Boolean(msg.sensor_connected),
        capacity: msg.capacity ?? 300,
        occupied: Array.isArray(msg.occupied) ? msg.occupied : [],
        normal_slots: Array.isArray(msg.normal_slots) ? msg.normal_slots : [],
        secret_slots: Array.isArray(msg.secret_slots) ? msg.secret_slots : [],
        counts: msg.counts || { normal: 0, secret: 0, invalid: 0 },
      };
      this.deviceState = this.status.sensor_connected ? "WAITING_FOR_FINGER" : "SENSOR_ERROR";
    } else if (msg.type === "scan_progress") {
      this.deviceState = msg.stage || "WAITING_FOR_FINGER";
      this.scanStage = this.deviceState;
      this.deviceMessage = msg.message || this.deviceState;
    } else if (msg.type === "scan_result") {
      this._handleJsonEvent({
        event: msg.result === "INVALID" || msg.result === "UNASSIGNED" ? "UNKNOWN_FINGER" : "FINGER_MATCHED",
        finger_id: msg.finger_id,
        role: msg.result,
        unlocked: msg.unlocked,
      });
    } else if (msg.type === "enroll_progress") {
      this._handleJsonEvent({
        event: "ENROLL_PROGRESS",
        finger_id: msg.finger_id,
        role: msg.role,
        step: msg.step,
        message: msg.message,
      });
    } else if (msg.type === "enroll_result") {
      this._handleJsonEvent({
        event: msg.ok ? "ENROLL_SUCCESS" : "ENROLL_FAILED",
        finger_id: msg.finger_id,
        role: msg.role,
        message: msg.error || msg.message,
      });
    }
  }
}

export const webSerial = new DuoGuardWebSerial();
